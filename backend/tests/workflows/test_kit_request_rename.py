"""«Наименование» строки состава изменили — открытая заявка на комплектацию показывает новое (владелец 24.12.2026: у
четырёх проводов в составе новое имя, а сборщик искал провод из КД). Меняется только имя: ни потребность, ни партия, ни
резерв, ни выданное, ни статус — сравнивается каждое поле каждой строки до и после."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.main  # noqa: F401 — вся схема
from app.modules.fulfillment.application import BindLotCommand, bind_lot
from app.modules.fulfillment.domain import (
    FulfillmentKind, FulfillmentLine, FulfillmentRequest, FulfillmentStatus,
)
from app.modules.fulfillment.infrastructure import FulfillmentLineRow, FulfillmentRequestRow, SqlAlchemyFulfillmentUnitOfWork
from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.kitsets import KitAssembly, KitComponent, Kitset
from app.modules.warehouse.domain import StockLot
from app.modules.warehouse.infrastructure import StockLotRow
from app.shared.persistence import AuditEventRow, create_schema
from app.workflows import kitset_reserve
from app.workflows import project_kitset as flow
from tests.factories import Actor

NOW = datetime(2026, 12, 24, 10, 0)
PROJECT = "728К.2"
WIRE = "НВ-4 0,08 красный"
OLD, NEW = "Провод красный", "UL1061/UL1571 28awg красный"
BY = Actor(name="Технолог", department="Производство")
RENAMED = "fulfillment.positions_renamed"


@pytest.fixture()
def sessions():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    engine.dispose()


def part(article: str, name: str = "", per: str = "2", **extra) -> KitComponent:
    return KitComponent(article, "Колодка", name=name, per_unit=Decimal(per), **extra)


def techcards(sessions):
    return lambda: SqlAlchemyTechcardsUnitOfWork(sessions)


def fulfillment(sessions):
    return lambda: SqlAlchemyFulfillmentUnitOfWork(sessions)


def card(sessions, *components: KitComponent, run: str = "10") -> Kitset:
    kitset = Kitset(
        project=PROJECT, customer="АО «Новый»", calc_source="",
        assemblies=(KitAssembly("КБ1", "Жгут", Decimal(run), tuple(components)),),
        updated_at=NOW, updated_by="Т", created_at=NOW,
    )
    with techcards(sessions)() as uow:
        uow.kitsets.save(kitset)
        uow.commit()
    return kitset


def line(article: str, name: str, need: str) -> FulfillmentLine:
    return FulfillmentLine.create(article=article, name=name or article, unit="шт", requirement=Decimal(need))


def request(
    *lines: FulfillmentLine, number: int = 1, kb: str = "КБ1", kind=FulfillmentKind.MAIN, note: str | None = None, **state,
) -> FulfillmentRequest:
    created = FulfillmentRequest.create(
        number=f"REQ.26.{number:07d}", source_idempotency_key=f"k{number}", source_fingerprint="f", requester="Т",
        purpose=f"{PROJECT} · {kb} · Жгут" + ("" if kind is FulfillmentKind.MAIN else " · Довыдача: брак"),
        deadline=date(2026, 12, 30), lines=tuple(lines), created_at=NOW, kind=kind,
        kb_quantity=10 if kind is FulfillmentKind.MAIN else None,
    )
    return replace(created, shortfall_note=note, **state)


def put(sessions, *items) -> None:
    with fulfillment(sessions)() as uow:
        for item in items:
            (uow.warehouse if isinstance(item, StockLot) else uow.fulfillment).add(item)
        uow.commit()


def stored(sessions, item: FulfillmentRequest) -> FulfillmentRequest:
    with fulfillment(sessions)() as uow:
        return uow.fulfillment.get(item.id)


def names(sessions, item: FulfillmentRequest) -> list[tuple[str, str]]:
    return [(position.article, position.name) for position in stored(sessions, item).lines]


def rename(sessions, pos: int, name: str, **cells):
    """Правка одной строки состава, как её шлёт «Спецификация»."""
    with techcards(sessions)() as uow:
        art = uow.kitsets.get(PROJECT).assembly("КБ1").components[pos].article
    return kitset_reserve.save_rows(
        PROJECT, [{"index": "КБ1", "art": art, "pos": pos, "name": name, **cells}], BY, NOW,
        techcards(sessions), fulfillment(sessions),
    )


def facts(sessions) -> dict:
    """Каждая колонка каждой заявки, её строк и партий склада, кроме имени позиции и того, что с ним меняется."""
    skip = {FulfillmentRequestRow: {"version", "shortfall_note"}, FulfillmentLineRow: {"name"}, StockLotRow: set()}
    with sessions() as session:
        return {
            (model.__tablename__, str(row.id)): {
                column.key: getattr(row, column.key) for column in model.__table__.columns if column.key not in skipped
            }
            for model, skipped in skip.items() for row in session.scalars(select(model))
        }


def events(sessions, event_type: str = RENAMED) -> list[AuditEventRow]:
    with sessions() as session:
        return list(session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == event_type)))


def lot(quantity: str, grn: str = "FRX.26.0000001") -> StockLot:
    return StockLot.create(
        warehouse="ЦАР", grn=grn, package="", name="Провод", item_type="Комплектующие", purpose="Склад", unit="шт",
        quantity=Decimal(quantity), storage_location="1F4", source_receiving_ids=(f"r-{grn}",), article=NEW,
    )


def change_run(sessions, run: str):
    with techcards(sessions)() as uow:
        version = uow.kitsets.get(PROJECT).version
    return flow.change_kitset_run(flow.ChangeRunCommand(
        project=PROJECT, index="КБ1", run=run, expected_version=version, actor=BY, now=NOW, reason="заказчик",
    ), techcards(sessions), None, fulfillment(sessions))


# ── (1), (2), (6): открытая заявка берёт имя, больше ничего не меняется ─────────────────────────────────────────────


def test_every_line_of_the_position_takes_the_name_and_no_number_moves(sessions):
    card(sessions, part(WIRE, OLD), part("XHP-4", "Колодка"))
    wire, housing, stock = line(WIRE, OLD, "20"), line("XHP-4", "Колодка", "20"), lot("5")
    kit = request(wire, housing)
    put(sessions, stock, kit)
    kit = bind_lot(BindLotCommand(request_id=kit.id, expected_version=1, line_id=wire.id, lot_id=stock.id, actor=BY, now=NOW),
                   fulfillment(sessions)())  # 5 под ГРН, 15 ждут
    waiting = next(item for item in kit.lines if item.article == WIRE and item.waiting)
    with fulfillment(sessions)() as uow:  # ещё 4 — «есть, но не заведено», остаток — «нет на складе»
        marked = uow.fulfillment.get(kit.id).mark_off_book(waiting.id, Decimal("4"))
        rest = next(item for item in marked.lines if item.article == WIRE and item.waiting)
        marked = replace(marked, lines=tuple(
            item.mark_absent("Кладовщик", NOW) if item.id == rest.id else item for item in marked.lines
        ))
        uow.fulfillment.add(marked)
        uow.commit()
    before, version = facts(sessions), stored(sessions, kit).version

    _saved, _count, _before, outcome = rename(sessions, 0, NEW)

    after = stored(sessions, kit)
    assert [(item.article, item.name, item.requirement) for item in after.lines] == [
        (WIRE, NEW, Decimal("5")), (WIRE, NEW, Decimal("4")), (WIRE, NEW, Decimal("11")), ("XHP-4", "Колодка", Decimal("20")),
    ]
    assert facts(sessions) == before
    assert after.version == version + 1
    assert [(item.number, item.positions, item.reason) for item in outcome] == [
        (kit.number, (f"{WIRE}: «{OLD}» → «{NEW}»",), ""),
    ]
    (event,) = events(sessions)
    assert (event.aggregate_id, event.actor_name, event.details["positions"]) == (
        kit.id, "Технолог", [f"{WIRE}: «{OLD}» → «{NEW}»"])


def test_an_issued_line_of_an_open_request_is_renamed_too(sessions):
    card(sessions, part(WIRE, OLD))
    first = line(WIRE, OLD, "8")
    issued = replace(first, issued=Decimal("8"), off_book=True)
    waiting = replace(line(WIRE, OLD, "12"), requirement_id=first.requirement_id)
    kit = replace(request(first), lines=(issued, waiting), status=FulfillmentStatus.UNDERFILLED)
    put(sessions, kit)
    before = facts(sessions)

    rename(sessions, 0, NEW)

    assert names(sessions, kit) == [(WIRE, NEW), (WIRE, NEW)] and facts(sessions) == before


def test_a_complete_kit_stays_complete_and_its_written_shortfall_names_the_new_wire(sessions):
    card(sessions, part(WIRE, OLD), part("XHP-4", "Колодка"))
    kit = replace(
        request(line(WIRE, OLD, "20"), note=f"{OLD}: ГРН не выбран (20); Колодка: ГРН не выбран (20)"),
        status=FulfillmentStatus.COMPLETE,
    )
    kit = replace(kit, lines=tuple(item.mark_off_book() for item in kit.lines))
    put(sessions, kit)

    rename(sessions, 0, NEW)

    after = stored(sessions, kit)
    assert after.status is FulfillmentStatus.COMPLETE
    assert after.shortfall_note == f"{NEW}: ГРН не выбран (20); Колодка: ГРН не выбран (20)"


def test_a_cleared_name_shows_the_article_as_a_new_request_would(sessions):
    card(sessions, part(WIRE, OLD))
    kit = request(line(WIRE, OLD, "20"))
    put(sessions, kit)
    rename(sessions, 0, "  ")
    assert names(sessions, kit) == [(WIRE, WIRE)]


@pytest.mark.parametrize("cells", [{"name": OLD}, {"name": f" {OLD} "}, {"per": "3"}, {"link": "https://example.test"}])
def test_an_edit_that_changes_no_name_writes_nothing_to_the_request(sessions, cells):
    card(sessions, part(WIRE, OLD))
    kit = request(line(WIRE, OLD, "20"))
    put(sessions, kit)
    before = stored(sessions, kit)
    *_, outcome = kitset_reserve.save_rows(
        PROJECT, [{"index": "КБ1", "art": WIRE, "pos": 0, **cells}], BY, NOW, techcards(sessions), fulfillment(sessions))
    assert (outcome, stored(sessions, kit), events(sessions)) == ((), before, [])


def test_another_kb_and_another_project_are_not_touched(sessions):
    card(sessions, part(WIRE, OLD))
    mine, other_kb = request(line(WIRE, OLD, "20")), request(line(WIRE, OLD, "20"), number=2, kb="КБ2")
    stranger = replace(request(line(WIRE, OLD, "20"), number=3), purpose="728К.21 · КБ1 · Жгут")
    put(sessions, mine, other_kb, stranger)
    rename(sessions, 0, NEW)
    assert [names(sessions, item) for item in (mine, other_kb, stranger)] == [[(WIRE, NEW)], [(WIRE, OLD)], [(WIRE, OLD)]]


def test_a_request_with_a_name_older_than_the_composition_is_found_by_its_article(sessions):
    """Боевой случай 24.12: заявка создана с названием из КД, в составе уже другое — и его правят ещё раз."""
    card(sessions, part(WIRE, OLD), part("XHP-4", "Колодка"))
    kit = request(line(WIRE, WIRE, "20"), line("XHP-4", "Колодка", "20"))
    put(sessions, kit)
    rename(sessions, 0, NEW)
    assert names(sessions, kit) == [(WIRE, NEW), ("XHP-4", "Колодка")]


# ── (3): где менять нельзя — заявка как была, человеку сказано почему ───────────────────────────────────────────────


@pytest.mark.parametrize(("status", "extra", "reason"), [
    (FulfillmentStatus.READY, {"handout_location": "Зона выдачи"}, "комплект на полке выдачи — верните его в комплектацию и пересчитайте заявку"),
    (FulfillmentStatus.PARTLY_ISSUED, {"pieces_issued": 4}, "комплект уже выдан частично"),
    (FulfillmentStatus.ISSUED, {}, "комплект уже выдан"),
    (FulfillmentStatus.RETURNED, {}, "комплект уже выдан"),
    (FulfillmentStatus.DONE, {}, "комплект уже выдан"),
    (FulfillmentStatus.CANCELLED, {}, "заявка отменена"),
])
def test_a_request_past_picking_keeps_the_old_name_and_the_save_says_so(sessions, status, extra, reason):
    card(sessions, part(WIRE, OLD))
    kit = request(line(WIRE, OLD, "20"), status=status, **extra)
    put(sessions, kit)
    before = stored(sessions, kit)

    saved, _count, _before, outcome = rename(sessions, 0, NEW)

    assert saved.assembly("КБ1").components[0].name == NEW  # состав сохранён: предупреждение, не отказ
    assert stored(sessions, kit) == before and events(sessions) == []
    assert [(item.number, item.status, item.positions, item.reason) for item in outcome] == [(kit.number, status, (OLD,), reason)]


def test_a_closed_request_without_the_position_is_not_mentioned(sessions):
    card(sessions, part(WIRE, OLD), part("XHP-4", "Колодка"))
    put(sessions, request(line("XHP-4", "Колодка", "20"), status=FulfillmentStatus.DONE))
    assert rename(sessions, 0, NEW)[3] == ()


# ── (5): одинаковый артикул КД, разные строки ───────────────────────────────────────────────────────────────────────


def test_two_rows_of_one_article_stay_two_positions(sessions):
    card(sessions, part(WIRE, "Красный"), part(WIRE, "Синий", per="3"))
    kit = request(line(WIRE, "Красный", "20"), line(WIRE, "Синий", "30"))
    put(sessions, kit)
    before = facts(sessions)
    rename(sessions, 1, "Зелёный")
    assert names(sessions, kit) == [(WIRE, "Красный"), (WIRE, "Зелёный")] and facts(sessions) == before
    rename(sessions, 0, "Зелёный 2")
    assert names(sessions, kit) == [(WIRE, "Зелёный 2"), (WIRE, "Зелёный")] and facts(sessions) == before


def test_rows_that_shared_a_name_are_told_apart_by_their_place(sessions):
    card(sessions, part(WIRE, OLD), part(WIRE, OLD, per="3"))
    kit = request(line(WIRE, OLD, "20"), line(WIRE, OLD, "30"))
    put(sessions, kit)
    rename(sessions, 1, NEW)
    assert [(item.name, item.requirement) for item in stored(sessions, kit).lines] == [(OLD, Decimal("20")), (NEW, Decimal("30"))]


def test_a_position_the_request_no_longer_tells_apart_is_left_with_a_warning(sessions):
    """Снятая партия слила ждущие строки двух мест в одну (FF-6): какая часть — какая строка состава, не видно."""
    card(sessions, part(WIRE, OLD), part(WIRE, OLD, per="3"))
    kit = request(line(WIRE, OLD, "50"))
    put(sessions, kit)
    before = stored(sessions, kit)
    *_, outcome = rename(sessions, 1, NEW)
    assert stored(sessions, kit) == before
    assert [item.positions for item in outcome] == [(OLD,)] and "не различает" in outcome[0].reason


def test_names_of_one_article_that_cannot_be_paired_are_left_with_a_warning(sessions):
    card(sessions, part(WIRE, OLD))
    kit = request(line(WIRE, "Красный", "10"), line(WIRE, "Синий", "10"))
    put(sessions, kit)
    *_, outcome = rename(sessions, 0, NEW)
    assert names(sessions, kit) == [(WIRE, "Красный"), (WIRE, "Синий")]
    assert [item.positions for item in outcome] == [("Красный", "Синий")]


# ── (7): «Довыдача» ─────────────────────────────────────────────────────────────────────────────────────────────────


def test_an_open_extra_follows_while_its_issued_main_kit_stays(sessions):
    card(sessions, part(WIRE, OLD))
    main = request(line(WIRE, OLD, "20"), status=FulfillmentStatus.DONE)
    extra = request(line(WIRE, OLD, "3"), number=2, kind=FulfillmentKind.EXTRA)
    put(sessions, main, extra)
    before = facts(sessions)

    *_, outcome = rename(sessions, 0, NEW)

    assert (names(sessions, main), names(sessions, extra)) == ([(WIRE, OLD)], [(WIRE, NEW)])
    assert facts(sessions) == before
    assert [(item.number, bool(item.reason)) for item in outcome] == [(main.number, True), (extra.number, False)]


# ── (4): смена тиража видит переименованную позицию одной ───────────────────────────────────────────────────────────


def test_a_run_change_after_a_rename_grows_the_same_position(sessions):
    """Заявка со старым именем и партией под ним: раньше — «нужно 0» по старому, новая строка и отказ из-за ГРН."""
    card(sessions, part(WIRE, NEW))
    wire, stock = line(WIRE, OLD, "20"), lot("20")
    kit = request(wire)
    put(sessions, stock, kit)
    kit = bind_lot(BindLotCommand(request_id=kit.id, expected_version=1, line_id=wire.id, lot_id=stock.id, actor=BY, now=NOW),
                   fulfillment(sessions)())

    result = change_run(sessions, "15")

    assert result.kit_error == "" and result.kit["items"] == {NEW: "20 → 30"}
    after = stored(sessions, kit)
    assert [(item.name, item.requirement, item.reserved, item.requirement_id) for item in after.lines] == [
        (NEW, Decimal("20"), Decimal("20"), wire.requirement_id), (NEW, Decimal("10"), Decimal("0"), wire.requirement_id),
    ]
    assert after.lines[0].lot == kit.lines[0].lot
    assert [event.details["positions"] for event in events(sessions)] == [[f"{WIRE}: «{OLD}» → «{NEW}»"]]


def test_the_same_run_again_only_renames(sessions):
    """«Пересчитать заявку»: количества те же — меняются одни имена, записи о тираже нет."""
    card(sessions, part(WIRE, NEW))
    kit = request(line(WIRE, OLD, "20"))
    put(sessions, kit)
    before = facts(sessions)
    result = change_run(sessions, "10")
    assert (result.kit["items"], result.kit["changed"]) == ({}, True)
    assert names(sessions, kit) == [(WIRE, NEW)] and facts(sessions) == before
    assert len(events(sessions)) == 1 and events(sessions, "fulfillment.resized_to_run") == []
    again = stored(sessions, kit)
    change_run(sessions, "10")
    assert stored(sessions, kit) == again and len(events(sessions)) == 1


def test_a_covered_mark_whose_row_became_a_real_part_is_that_part(sessions):
    card(sessions, part("поз. 3", "Разъём XS5"))
    mark = line("поз. 3", "Маркировка", "20").mark_off_book()
    kit = replace(request(line("поз. 3", "Маркировка", "20")), lines=(mark,), status=FulfillmentStatus.UNDERFILLED)
    put(sessions, kit)
    assert change_run(sessions, "15").kit_error == ""
    assert [(item.name, item.requirement, item.off_book) for item in stored(sessions, kit).lines] == [
        ("Разъём XS5", Decimal("20"), True), ("Разъём XS5", Decimal("10"), False)]


def test_a_name_filled_by_the_background_job_waits_for_the_next_recount(sessions):
    """Решение координатора 24.12: сразу идёт только правка человека; заголовок сайта, вписанный фоном в пустое
    «Наименование», доходит до заявки со сменой тиража — той же строкой, без «нужно 0» и второй позиции."""
    from app.workflows.kitset_names import fill_project_names

    card(sessions, part(WIRE, "", link="https://shop.example.test/1"))
    wire = line(WIRE, "", "20")
    kit = request(wire)
    put(sessions, kit)
    before = stored(sessions, kit)

    class Sites:
        def title(self, url):
            return "Провод НВ-4 0,08 красный, бухта 200 м"

    result = fill_project_names(PROJECT, techcards(sessions), Sites())

    with techcards(sessions)() as uow:
        filled = uow.kitsets.get(PROJECT).assembly("КБ1").components[0].name
    assert result.fills and filled
    assert stored(sessions, kit) == before and events(sessions) == []

    assert change_run(sessions, "15").kit_error == ""
    (only,) = stored(sessions, kit).lines
    assert (only.id, only.name, only.requirement) == (wire.id, filled, Decimal("30"))


# ── Карточка проекта и ответ сервера ────────────────────────────────────────────────────────────────────────────────


def test_the_card_tells_old_names_from_old_quantities(sessions):
    kitset = card(sessions, part(WIRE, NEW))
    named = {"index": "КБ1", "no": "REQ.26.0000001", "status": "Новая"}
    assert kitset_reserve.open_stale_kits(kitset, [request(line(WIRE, OLD, "20"))]) == [
        {**named, "old_quantities": False, "old_names": 1}]
    assert kitset_reserve.open_stale_kits(kitset, [request(line(WIRE, OLD, "10"))]) == [
        {**named, "old_quantities": True, "old_names": 1}]
    assert kitset_reserve.open_stale_kits(kitset, [request(line(WIRE, NEW, "20"))]) == []


def test_a_failed_rename_saves_neither_the_composition_nor_the_request(sessions, monkeypatch):
    card(sessions, part(WIRE, OLD))
    kit = request(line(WIRE, OLD, "20"))
    put(sessions, kit)

    def broken(*_args, **_kwargs):
        raise RuntimeError("журнал недоступен")

    monkeypatch.setattr("app.modules.fulfillment.application._audit_renamed", broken)
    with pytest.raises(RuntimeError):
        rename(sessions, 0, NEW)
    with techcards(sessions)() as uow:
        assert uow.kitsets.get(PROJECT).assembly("КБ1").components[0].name == OLD
    assert names(sessions, kit) == [(WIRE, OLD)]


from tests.workflows.test_kitset_reserve import ART, PROJECT as API_PROJECT, env  # noqa: E402, F401 — экран целиком


def test_the_api_answers_what_followed_and_what_did_not(env):  # noqa: F811
    from app.main import app

    client, _engine = env
    path = f"/api/techcards/kitsets/{API_PROJECT}"
    assert client.post(f"{path}/issue", json={"deadline": "2026-10-10", "indexes": ["КБ1"]}).status_code == 200

    def edit(name):
        answer = client.put(f"{path}/lines", json={"edits": [{"index": "КБ1", "art": ART, "name": name}]})
        assert answer.status_code == 200, answer.text
        return answer.json()["res"]["names"]

    (followed,) = edit("Корпус новый")
    assert (followed["index"], followed["no"], followed["reason"], followed["kind"]) == ("КБ1", "REQ.26.0000001", "", "main")
    with app.state.fulfillment_uow_factory() as uow:
        (kit,) = uow.fulfillment.list()
        uow.fulfillment.add(replace(kit, status=FulfillmentStatus.READY, handout_location="Зона выдачи", version=kit.version + 1))
        uow.commit()
    (left,) = edit("Корпус ещё новее")
    assert (left["status"], left["positions"], left["reason"]) == ("К выдаче", ["Корпус новый"], "комплект на полке выдачи — верните его в комплектацию и пересчитайте заявку")
    assert edit("Корпус ещё новее") == []
