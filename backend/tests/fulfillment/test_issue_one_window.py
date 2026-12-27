"""Что пишет выдача в цех (обход 26.12.2026, KIT-14). Окно на экране одно, а было четыре: «Выдать комплекты» (все КБ
заказа), «Выдать в цех» (одна КБ целиком), «Выдать на N шт» и «Выдать набранное». Тест держит то, что писало каждое из
четырёх, — партии, места, штуки, строки СПИСАНИЯ, журнал: экран меняется, списанное — нет."""

import json
import re
from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.fulfillment.application import (
    AbsentCommand, BindLotCommand, CreateExtraIssueCommand, CreateFulfillmentCommand, ExtraIssueLine, OffBookCommand,
    bind_lot, create_extra_issue, create_fulfillment, set_absent, set_off_book,
)
from app.modules.fulfillment.domain import FulfillmentLine, FulfillmentRequest
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentUnitOfWork
from app.modules.warehouse.domain import StockLot
from app.modules.warehouse.infrastructure import WriteOffEntryRow
from app.shared.clock import shop_now
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import AuditEventRow, Base, create_schema
from tests.factories import Actor

NOW = datetime(2026, 12, 27, 10, 0)
ACTOR = Actor(name="Кладовщик", department="Склад")
RECEIVED = {"received_by": {"name": "Мастер Иванов"}}
PROJECT = "800К.1"

HOUSING, TERMINAL, CABLE, PLUG = "Корпус", "Клемма", "Кабель", "Вилка"
LOTS = (  # ГРН, позиция, единица, количество, место: у корпуса две партии на разных местах
    ("FRX.26.0000013", HOUSING, "шт", "12", "1A2"),
    ("FRX.26.0000015", HOUSING, "шт", "40", "1A3"),
    ("FRX.26.0000016", TERMINAL, "шт", "2000", "3C2"),
    ("FRX.26.0000017", CABLE, "м", "50", "4B1"),
    ("FRX.26.0000018", PLUG, "шт", "6", "5A1"),
)
ISSUE_EVENTS = (
    "fulfillment.ready", "fulfillment.issued", "fulfillment.issued_portion", "fulfillment.issued_partial",
    "fulfillment.closed",
)


def _principal() -> Principal:
    return Principal(
        actor=ACTOR, email="receiver@example.test", roles=frozenset({"receiver"}),
        permissions={"fulfillment": "edit", "handout": "edit"},
    )


def _text(value: Decimal) -> str:
    return f"{value.normalize():f}"


class Shop:
    """Склад и заявки одной базы в памяти; `copy` — та же база с теми же id, чтобы сравнить два пути выдачи."""

    def __init__(self) -> None:
        self.engine = create_engine(
            "sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool,
        )
        self.sessions = sessionmaker(bind=self.engine, expire_on_commit=False)
        self.client = TestClient(app)

    def uow(self) -> SqlAlchemyFulfillmentUnitOfWork:
        return SqlAlchemyFulfillmentUnitOfWork(self.sessions)

    def fill(self) -> "Shop":
        create_schema(self.engine)
        with self.uow() as uow:
            for grn, name, unit, quantity, place in LOTS:
                uow.warehouse.add(StockLot.create(
                    warehouse="ЦАР", grn=grn, package="", name=name, item_type="Комплектующие", purpose="Склад",
                    unit=unit, quantity=Decimal(quantity), storage_location=place, source_receiving_ids=(f"r-{grn}",),
                ))
            uow.commit()
        return self

    def copy(self) -> "Shop":
        twin = Shop()
        source, target = self.engine.raw_connection(), twin.engine.raw_connection()
        source.driver_connection.backup(target.driver_connection)
        return twin

    def lots(self) -> dict[str, StockLot]:
        with self.uow() as uow:
            return {lot.grn: lot for lot in uow.warehouse.list(include_zero=True)}

    def request(self, request: FulfillmentRequest) -> FulfillmentRequest:
        with self.uow() as uow:
            return uow.fulfillment.get(request.id)

    def kit(
        self, purpose: str, needs: dict[str, str], *, kb_quantity: int | None = None, off_book: str = "", absent: str = "",
    ) -> FulfillmentRequest:
        units = {name: unit for _, name, unit, _, _ in LOTS}
        request = create_fulfillment(CreateFulfillmentCommand(
            idempotency_key=str(uuid4()), purpose=purpose, deadline=date(2026, 12, 29), actor=ACTOR, now=NOW,
            kb_quantity=kb_quantity,
            lines=tuple(
                FulfillmentLine.create(article=f"КД-{name}", name=name, unit=units.get(name, "шт"), requirement=Decimal(quantity))
                for name, quantity in needs.items()
            ),
        ), self.uow())
        for grn, name, *_ in LOTS:  # партии — по порядку ГРН, как их берёт набор
            waiting = next((line for line in request.lines if line.name == name and line.waiting), None)
            lot = self.lots()[grn]
            if waiting is None or lot.available <= 0 or name in (off_book, absent):
                continue
            request = bind_lot(BindLotCommand(request.id, request.version, ACTOR, NOW, waiting.id, lot.id), self.uow())
        for name, command, mark in ((off_book, OffBookCommand, set_off_book), (absent, AbsentCommand, set_absent)):
            if name:
                line = next(line for line in request.lines if line.name == name)
                request = mark(command(request.id, request.version, ACTOR, NOW, line.id), self.uow())
        return request

    def send(self, path: str, body: dict):
        app.state.fulfillment_uow_factory = self.uow
        return self.client.post(f"/api/issues/{path}", json={**body, **RECEIVED})

    def post(self, path: str, body: dict) -> dict:
        answer = self.send(path, body)
        assert answer.status_code == 200, answer.text
        return answer.json()

    def stock(self) -> dict[str, tuple[str, str, str]]:
        """ГРН → (место, в резерве, списано)."""
        return {grn: (lot.storage_location, _text(lot.reserved), _text(lot.written_off)) for grn, lot in self.lots().items()}

    def writeoffs(self) -> list[tuple[str, ...]]:
        """Строки СПИСАНИЯ: ГРН, позиция, списано, осталось на партии, основание."""
        with self.sessions() as session:
            return sorted(
                (row.grn, row.name, _text(row.quantity), _text(row.remaining_after), row.reason)
                for row in session.scalars(select(WriteOffEntryRow))
            )

    def journal(self, *requests: FulfillmentRequest) -> list[str]:
        """События выдачи с номером КБ впереди."""
        numbers = {request.id: number for number, request in enumerate(requests, 1)}
        with self.sessions() as session:
            rows = session.scalars(select(AuditEventRow).where(AuditEventRow.event_type.in_(ISSUE_EVENTS)))
            return sorted(f"{numbers.get(row.aggregate_id, 0)} {row.event_type}" for row in rows)


@pytest.fixture()
def shop():
    app.dependency_overrides[authenticated_principal] = _principal
    app.dependency_overrides[shop_now] = lambda: NOW
    yield Shop().fill()
    app.dependency_overrides.pop(authenticated_principal, None)
    app.dependency_overrides.pop(shop_now, None)
    if hasattr(app.state, "fulfillment_uow_factory"):
        del app.state.fulfillment_uow_factory


# ── Четыре прежних пути ──────────────────────────────────────────────────────────────────────────────────────────────


def _whole(shop: Shop, *requests: FulfillmentRequest) -> None:
    """«Выдать комплекты» (несколько КБ) и «Выдать в цех» (одна) — одна команда."""
    shop.post("issue-batch", {
        "requests": [{"id": str(item.id), "version": shop.request(item).version} for item in requests],
    })


def _portions(shop: Shop, *pieces: tuple[FulfillmentRequest, int]) -> None:
    """«Выдать на N шт»: у каждой КБ своё нажатие."""
    for request, count in pieces:
        shop.post(f"{request.id}/issue-portion", {"version": shop.request(request).version, "pieces": count})


def _picked(shop: Shop, request: FulfillmentRequest) -> None:
    """«Выдать набранное»."""
    shop.post(f"{request.id}/issue-picked", {"version": shop.request(request).version})


def _portioned(shop: Shop, kb: str = "КБ1") -> FulfillmentRequest:
    """КБ на 20 шт: корпус из двух партий, клемма 25 на изделие, кабель с дробной нормой, соединитель «есть, не заведено»."""
    return shop.kit(
        f"{PROJECT} · {kb} · Жгут", {HOUSING: "20", TERMINAL: "500", CABLE: "9.66", "Соединитель": "20"},
        kb_quantity=20, off_book="Соединитель",
    )


def _by_hand(shop: Shop) -> FulfillmentRequest:
    """Заявка без проекта: корпус набран, вилки 6 из 8, гильза «есть, не заведено», кабеля нет на складе."""
    return shop.kit("Ремонт стенда", {HOUSING: "14", PLUG: "8", "Гильза": "3", CABLE: "2"}, off_book="Гильза", absent=CABLE)


# ── Что они пишут ────────────────────────────────────────────────────────────────────────────────────────────────────


def test_whole_kit_with_two_lots_of_one_position(shop):
    kit = shop.kit(f"{PROJECT} · КБ10 · Жгут", {HOUSING: "15", PLUG: "2"})

    _whole(shop, kit)

    assert shop.stock() == {
        "FRX.26.0000013": ("1A2", "0", "12"), "FRX.26.0000015": ("1A3", "0", "3"), "FRX.26.0000016": ("3C2", "0", "0"),
        "FRX.26.0000017": ("4B1", "0", "0"), "FRX.26.0000018": ("5A1", "0", "2"),
    }
    why = f"Выдача {kit.number}"
    assert shop.writeoffs() == [
        ("FRX.26.0000013", HOUSING, "12", "0", why), ("FRX.26.0000015", HOUSING, "3", "37", why),
        ("FRX.26.0000018", PLUG, "2", "4", why),
    ]
    assert shop.journal(kit) == ["1 fulfillment.closed", "1 fulfillment.issued", "1 fulfillment.ready"]


def test_five_of_twenty_then_the_last_fifteen(shop):
    kit = _portioned(shop)
    why = f"Выдача {kit.number}"

    _portions(shop, (kit, 5))

    assert shop.stock() == {
        "FRX.26.0000013": ("1A2", "7", "5"), "FRX.26.0000015": ("1A3", "8", "0"), "FRX.26.0000016": ("3C2", "375", "125"),
        "FRX.26.0000017": ("4B1", "7.24", "2.42"), "FRX.26.0000018": ("5A1", "0", "0"),
    }
    first = [
        ("FRX.26.0000013", HOUSING, "5", "7", why), ("FRX.26.0000016", TERMINAL, "125", "1875", why),
        ("FRX.26.0000017", CABLE, "2.42", "47.58", why),
    ]
    assert shop.writeoffs() == first
    assert shop.journal(kit) == ["1 fulfillment.issued_portion"]

    _portions(shop, (kit, 15))

    assert shop.stock() == {
        "FRX.26.0000013": ("1A2", "0", "12"), "FRX.26.0000015": ("1A3", "0", "8"), "FRX.26.0000016": ("3C2", "0", "500"),
        "FRX.26.0000017": ("4B1", "0", "9.66"), "FRX.26.0000018": ("5A1", "0", "0"),
    }
    assert shop.writeoffs() == sorted(first + [
        ("FRX.26.0000013", HOUSING, "7", "0", why), ("FRX.26.0000015", HOUSING, "8", "32", why),
        ("FRX.26.0000016", TERMINAL, "375", "1500", why), ("FRX.26.0000017", CABLE, "7.24", "40.34", why),
    ])
    assert shop.journal(kit) == ["1 fulfillment.closed", "1 fulfillment.issued_portion", "1 fulfillment.issued_portion"]
    done = shop.request(kit)
    assert (done.status.value, done.pieces_issued) == ("Готово", 20)


def test_all_twenty_as_a_portion_and_as_a_whole_write_off_the_same(shop):
    """«Выдать на N шт» со всеми 20 и «Выдать целиком» списывают одно и то же; в журнале это разные события, и только
    «КБ выдана» заводит планированию «Задание можно запускать» (`arbiter.RULES`)."""
    kit = _portioned(shop)
    twin = shop.copy()

    _portions(shop, (kit, 20))
    _whole(twin, kit)

    assert shop.stock() == twin.stock()
    assert shop.writeoffs() == twin.writeoffs()
    assert shop.journal(kit) == ["1 fulfillment.closed", "1 fulfillment.issued_portion"]
    assert twin.journal(kit) == ["1 fulfillment.closed", "1 fulfillment.issued", "1 fulfillment.ready"]


def test_two_kits_on_the_same_lots(shop):
    """Две КБ на одних партиях: остаток в СПИСАНИИ идёт от КБ1 к КБ2."""
    first, second = _portioned(shop), shop.kit(f"{PROJECT} · КБ2 · Жгут", {HOUSING: "4", TERMINAL: "100"})

    _whole(shop, second, first)

    assert shop.stock()["FRX.26.0000015"] == ("1A3", "0", "12")
    assert shop.stock()["FRX.26.0000016"] == ("3C2", "0", "600")
    assert [row for row in shop.writeoffs() if row[1] == TERMINAL] == [
        ("FRX.26.0000016", TERMINAL, "100", "1400", f"Выдача {second.number}"),
        ("FRX.26.0000016", TERMINAL, "500", "1500", f"Выдача {first.number}"),
    ]
    assert shop.journal(first, second) == [
        f"{kb} fulfillment.{event}" for kb in (1, 2) for event in ("closed", "issued", "ready")
    ]


def test_the_picked_part_of_a_request_without_a_project(shop):
    kit = _by_hand(shop)
    why = f"Выдача {kit.number}"

    _picked(shop, kit)

    assert shop.stock() == {
        "FRX.26.0000013": ("1A2", "0", "12"), "FRX.26.0000015": ("1A3", "0", "2"), "FRX.26.0000016": ("3C2", "0", "0"),
        "FRX.26.0000017": ("4B1", "0", "0"), "FRX.26.0000018": ("5A1", "0", "6"),
    }
    assert shop.writeoffs() == [
        ("FRX.26.0000013", HOUSING, "12", "0", why), ("FRX.26.0000015", HOUSING, "2", "38", why),
        ("FRX.26.0000018", PLUG, "6", "0", why),
    ]
    assert shop.journal(kit) == [
        "1 fulfillment.closed", "1 fulfillment.issued", "1 fulfillment.issued_partial", "1 fulfillment.ready",
    ]
    with shop.uow() as uow:
        extra = next(item for item in uow.fulfillment.list() if item.id != kit.id)
    assert sorted((line.name, _text(line.requirement), line.absent) for line in extra.lines) == [
        (PLUG, "2", False), (CABLE, "2", True),
    ]


# ── Вся база целиком ─────────────────────────────────────────────────────────────────────────────────────────────────

UUID_TEXT = re.compile(r"[0-9a-f]{8}-?(?:[0-9a-f]{4}-?){3}[0-9a-f]{12}")


def _rows(shop: Shop) -> list[str]:
    with shop.engine.connect() as connection:
        return [
            f"{table.name} {json.dumps(dict(row), ensure_ascii=False, sort_keys=True, default=str)}"
            for table in Base.metadata.tables.values() for row in connection.execute(table.select()).mappings()
        ]


def ids(shop: Shop) -> set[str]:
    return {found.replace("-", "") for row in _rows(shop) for found in UUID_TEXT.findall(row)}


def dump(shop: Shop, known: set[str]) -> list[str]:
    """Все строки всех таблиц; id, которых не было до выдачи (`known`), случайны — «новый»."""
    def shown(found: re.Match) -> str:
        return found[0] if found[0].replace("-", "") in known else "новый"

    return sorted(UUID_TEXT.sub(shown, row) for row in _rows(shop))


def test_the_dump_sees_every_write(shop):
    """Сравнение баз не слепое: разная выдача даёт разные строки, одинаковая — одинаковые."""
    kit = _portioned(shop)
    known = ids(shop)
    same, other = shop.copy(), shop.copy()
    for base, pieces in ((shop, 5), (same, 5), (other, 6)):
        _portions(base, (kit, pieces))

    assert dump(shop, known) == dump(same, known)
    assert dump(shop, known) != dump(other, known)


# ── Одно окно ────────────────────────────────────────────────────────────────────────────────────────────────────────


def _item(shop: Shop, request: FulfillmentRequest, kind: str, pieces: int | None = None) -> dict:
    return {"id": str(request.id), "version": shop.request(request).version, "kind": kind,
            **({"pieces": pieces} if pieces is not None else {})}


def _window(shop: Shop, *items: tuple) -> dict:
    """Одно нажатие «Выдать» нового окна."""
    return shop.post("hand-out", {"requests": [_item(shop, *item) for item in items]})


def _both_ways(shop: Shop, old, *items: tuple) -> dict:
    """Прежние окна на одной базе, новое — на её копии: все строки всех таблиц одинаковы."""
    known, twin = ids(shop), shop.copy()
    before = dump(shop, known)
    old(shop)
    answer = _window(twin, *items)
    assert dump(shop, known) != before
    assert dump(twin, known) == dump(shop, known)
    return answer


def test_the_window_writes_a_whole_kit_as_before(shop):
    kit = shop.kit(f"{PROJECT} · КБ10 · Жгут", {HOUSING: "15", PLUG: "2"})
    answer = _both_ways(shop, lambda base: _whole(base, kit), (kit, "whole"))
    assert answer["message"] == "Выдано: 800К.1 · КБ10. Списано со склада: 2 позиции, 3 партии."


def test_the_window_writes_a_whole_kit_of_twenty_as_before(shop):
    kit = _portioned(shop)
    _both_ways(shop, lambda base: _whole(base, kit), (kit, "whole"))


def test_the_window_writes_five_of_twenty_and_the_last_portion_as_before(shop):
    kit = _portioned(shop)
    answer = _both_ways(shop, lambda base: _portions(base, (kit, 5)), (kit, "portion", 5))
    assert answer["message"] == "Выдано: 800К.1 · КБ1 — 5 шт (всего 5 из 20). Списано со склада: 3 позиции."
    answer = _both_ways(shop, lambda base: _portions(base, (kit, 15)), (kit, "portion", 15))
    # Корпус этой выдачи — из двух партий; пять, выданные раньше, в счёт не идут.
    assert answer["message"] == "Выдано: 800К.1 · КБ1 — 15 шт (всего 20 из 20). Списано со склада: 3 позиции, 4 партии."
    assert answer["requests"][0]["status"] == "Готово"


def test_the_window_writes_two_kits_by_pieces_as_two_presses_did(shop):
    first, second = _portioned(shop), _portioned(shop, "КБ2")
    _both_ways(shop, lambda base: _portions(base, (first, 5), (second, 20)), (second, "portion", 20), (first, "portion", 5))


def test_the_window_writes_the_picked_part_as_before(shop):
    kit = _by_hand(shop)
    answer = _both_ways(shop, lambda base: _picked(base, kit), (kit, "picked"))
    assert answer["message"] == (
        "Выдано: Ремонт стенда. Списано со склада: 2 позиции, 3 партии. Остальное по Ремонт стенда (2 позиции) — в довыдаче."
    )
    assert [extra["kind"] for extra in answer["extras"]] == ["extra"]


def test_one_press_of_three_kinds_writes_what_three_windows_wrote(shop):
    """КБ1 — 5 шт, КБ2 — целиком, КБ3 — набранное: одна партия корпуса на всех, остаток в СПИСАНИИ идёт по порядку КБ."""
    first = _portioned(shop)
    second = shop.kit(f"{PROJECT} · КБ2 · Жгут", {HOUSING: "4", TERMINAL: "100"})
    third = shop.kit(f"{PROJECT} · КБ3 · Жгут", {HOUSING: "3", CABLE: "1"}, absent=CABLE)

    def old(base: Shop) -> None:
        _portions(base, (first, 5))
        _whole(base, second)
        _picked(base, third)

    _both_ways(shop, old, (third, "picked"), (first, "portion", 5), (second, "whole"))


def test_a_double_press_writes_once(shop):
    kit = _portioned(shop)
    known = ids(shop)
    body = {"requests": [_item(shop, kit, "portion", 5)]}
    shop.post("hand-out", body)
    after = dump(shop, known)

    again = shop.send("hand-out", body)

    assert again.status_code == 409 and "заявка изменилась после загрузки" in again.json()["detail"]
    assert dump(shop, known) == after


def test_one_stale_or_refused_kit_issues_nothing(shop):
    """Другой человек уже выдал часть КБ2, или на КБ2 просят больше набранного: КБ1 той же кнопки тоже не выдаётся."""
    first, second = _portioned(shop), _portioned(shop, "КБ2")
    stale = _item(shop, second, "portion", 5)
    _portions(shop, (second, 5))
    known = ids(shop)
    before = dump(shop, known)

    cases = (
        ([_item(shop, first, "portion", 5), stale], 409, "КБ2 (", "заявка изменилась"),
        ([_item(shop, first, "whole"), _item(shop, second, "portion", 16)], 422, "КБ2 (", "Осталось выдать 15 шт из 20"),
        ([_item(shop, first, "portion", 5), _item(shop, second, "whole")], 422, "КБ2 (", "не выдают"),
        ([_item(shop, first, "picked")], 422, "КБ1 (", "«Выдать набранное»"),
        ([_item(shop, first, "portion")], 422, "КБ1 (", "целое число от 1"),
        ([_item(shop, first, "whole", 5)], 422, "КБ1 (", "штуки указывают только при выдаче по штукам"),
        ([_item(shop, first, "whole"), _item(shop, first, "portion", 5)], 422, "", "указана в выдаче дважды"),
    )
    for requests, status, label, reason in cases:
        refused = shop.send("hand-out", {"requests": requests})
        assert refused.status_code == status, refused.text
        detail = refused.json()["detail"]
        assert detail.startswith(label) and reason in detail and detail.count("Ничего не выдано") <= 1, detail
        assert dump(shop, known) == before


def test_the_window_takes_the_handout_right(shop):
    kit = _portioned(shop)
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=ACTOR, email="picker@example.test", roles=frozenset({"receiver"}), permissions={"fulfillment": "edit"},
    )
    assert shop.send("hand-out", {"requests": [_item(shop, kit, "portion", 5)]}).status_code == 403
    assert shop.writeoffs() == []


# ── Довыдача и комплект, уже отправленный на выдачу: что должно быть записано, строками ───────────────────────────────


def _written(shop: Shop, request: FulfillmentRequest) -> tuple:
    """Заявка после выдачи: статус, строки (выдано, в резерве) и записи «Получил»."""
    after = shop.request(request)
    return (
        after.status.value, after.pieces_issued, after.handout_location,
        [(line.name, line.lot.grn if line.lot else None, _text(line.issued), _text(line.reserved)) for line in after.lines],
        [(item.seq, item.kind.value, item.pieces, item.receiver.name, item.issued_by) for item in after.handouts],
    )


def _ready_place(shop: Shop, request: FulfillmentRequest) -> list[tuple]:
    with shop.sessions() as session:
        rows = session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == "fulfillment.ready"))
        return [(row.details["handout_location"], bool(row.details.get("with_issue"))) for row in rows if row.aggregate_id == request.id]


def test_an_extra_request_is_written_off_as_its_own_handout(shop):
    """Довыдача 3 корпусов и 2 вилок к выданной КБ: списывается она одна, комплект не трогается."""
    kit = shop.kit(f"{PROJECT} · КБ1 · Жгут", {HOUSING: "10", PLUG: "2"})
    _whole(shop, kit)
    before = shop.request(kit)
    extra = create_extra_issue(CreateExtraIssueCommand(
        request_id=kit.id, idempotency_key="extra", reason="брак при опрессовке", actor=ACTOR, now=NOW,
        lines=(ExtraIssueLine(f"КД-{HOUSING}", HOUSING, "шт", Decimal("3")), ExtraIssueLine(f"КД-{PLUG}", PLUG, "шт", Decimal("2"))),
    ), shop.uow())
    for grn, name in (("FRX.26.0000013", HOUSING), ("FRX.26.0000015", HOUSING), ("FRX.26.0000018", PLUG)):
        waiting = next((line for line in extra.lines if line.name == name and line.waiting), None)
        if waiting is not None:
            extra = bind_lot(BindLotCommand(extra.id, extra.version, ACTOR, NOW, waiting.id, shop.lots()[grn].id), shop.uow())

    answer = _window(shop, (extra, "whole"))

    # После комплекта на партии 13 осталось 2: третий корпус довыдачи — с партии 15.
    assert _written(shop, extra) == (
        "Готово", 0, None,
        [(HOUSING, "FRX.26.0000013", "2", "0"), (HOUSING, "FRX.26.0000015", "1", "0"), (PLUG, "FRX.26.0000018", "2", "0")],
        [(1, "extra", None, "Мастер Иванов", "Кладовщик")],
    )
    why = f"Выдача {extra.number}"
    assert [row for row in shop.writeoffs() if row[4] == why] == [
        ("FRX.26.0000013", HOUSING, "2", "0", why), ("FRX.26.0000015", HOUSING, "1", "39", why), ("FRX.26.0000018", PLUG, "2", "2", why),
    ]
    assert len(shop.writeoffs()) == 5  # две строки комплекта и три довыдачи
    assert shop.stock()["FRX.26.0000013"] == ("1A2", "0", "12")
    assert shop.journal(kit, extra) == [f"{number} fulfillment.{event}" for number in (1, 2) for event in ("closed", "issued", "ready")]
    assert shop.request(kit) == before
    assert answer["message"] == "Выдано: 800К.1 · КБ1. Списано со склада: 2 позиции, 3 партии."


def test_a_kit_already_at_the_handout_place_is_not_sent_there_again(shop):
    """«Готов к выдаче» на 1B3, 20 шт: одна отправка — та, что сделал человек; выдача добавляет только списание и закрытие."""
    kit = _portioned(shop)
    shop.post(f"{kit.id}/ready", {"version": shop.request(kit).version, "handout_location": "1B3"})
    sent = shop.request(kit)
    assert (sent.status.value, sent.handout_location) == ("Готов к выдаче", "1B3")

    _window(shop, (kit, "whole"))

    assert _written(shop, kit) == (
        "Готово", 20, None,
        [(HOUSING, "FRX.26.0000013", "12", "0"), (HOUSING, "FRX.26.0000015", "8", "0"), (TERMINAL, "FRX.26.0000016", "500", "0"),
         (CABLE, "FRX.26.0000017", "9.66", "0"), ("Соединитель", None, "20", "0")],
        [(1, "whole", None, "Мастер Иванов", "Кладовщик")],
    )
    assert shop.request(kit).version == sent.version + 1
    why = f"Выдача {kit.number}"
    assert shop.writeoffs() == [
        ("FRX.26.0000013", HOUSING, "12", "0", why), ("FRX.26.0000015", HOUSING, "8", "32", why),
        ("FRX.26.0000016", TERMINAL, "500", "1500", why), ("FRX.26.0000017", CABLE, "9.66", "40.34", why),
    ]
    assert shop.stock() == {
        "FRX.26.0000013": ("1A2", "0", "12"), "FRX.26.0000015": ("1A3", "0", "8"), "FRX.26.0000016": ("3C2", "0", "500"),
        "FRX.26.0000017": ("4B1", "0", "9.66"), "FRX.26.0000018": ("5A1", "0", "0"),
    }
    assert shop.journal(kit) == ["1 fulfillment.closed", "1 fulfillment.issued", "1 fulfillment.ready"]
    assert _ready_place(shop, kit) == [("1B3", False)]
