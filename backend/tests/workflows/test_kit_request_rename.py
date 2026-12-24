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
from app.modules.fulfillment.application import BindLotCommand, VersionedFulfillmentCommand, bind_lot, return_to_kitting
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


def card(sessions, *components: KitComponent, run: str = "10", kbs: int = 1) -> Kitset:
    kitset = Kitset(
        project=PROJECT, customer="АО «Новый»", calc_source="",
        assemblies=tuple(KitAssembly(f"КБ{n}", "Жгут", Decimal(run), tuple(components)) for n in range(1, kbs + 1)),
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


def edit(sessions, *cells: tuple[int, dict]):
    """Одно сохранение нескольких строк состава КБ1: (место, ячейки)."""
    with techcards(sessions)() as uow:
        rows = uow.kitsets.get(PROJECT).assembly("КБ1").components
    return kitset_reserve.save_rows(
        PROJECT, [{"index": "КБ1", "art": rows[pos].article, "pos": pos, **values} for pos, values in cells], BY, NOW,
        techcards(sessions), fulfillment(sessions),
    )


def bound(sessions, kit: FulfillmentRequest, name: str, stock: StockLot) -> FulfillmentRequest:
    now_ = stored(sessions, kit)
    position = next(item for item in now_.lines if item.name == name)
    return bind_lot(BindLotCommand(request_id=kit.id, expected_version=now_.version, line_id=position.id, lot_id=stock.id,
                                   actor=BY, now=NOW), fulfillment(sessions)())


def under_lots(sessions, kit: FulfillmentRequest) -> list[tuple[str, bool]]:
    return [(item.name, item.lot is not None) for item in stored(sessions, kit).lines]


def stale(sessions, kit: FulfillmentRequest) -> list[dict]:
    with techcards(sessions)() as uow:
        return kitset_reserve.open_stale_kits(uow.kitsets.get(PROJECT), [stored(sessions, kit)])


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
    assert [item.lots for item in outcome] == [(stock.grn,)]  # что проверить: партию брали под прежним именем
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


def test_a_request_one_name_behind_waits_for_the_recount(sessions):
    """Имя в заявке старше состава (правили до этого правила или фон): какая это строка, по имени не видно — не трогаем."""
    card(sessions, part(WIRE, OLD), part("XHP-4", "Колодка"))
    kit = request(line(WIRE, WIRE, "20"), line("XHP-4", "Колодка", "20"))
    put(sessions, kit)
    before = stored(sessions, kit)
    (left,) = rename(sessions, 0, NEW)[3]
    assert (left.positions, left.reason, left.unclear) == (
        (WIRE,), f"в заявке артикул {WIRE} назван иначе — пересчитайте заявку", True)
    assert stored(sessions, kit) == before


# ── (3): где менять нельзя — заявка как была, человеку сказано почему ───────────────────────────────────────────────


@pytest.mark.parametrize(("status", "extra", "reason"), [
    (FulfillmentStatus.READY, {"handout_location": "Зона выдачи"}, "комплект на полке выдачи — верните его в комплектацию и пересчитайте заявку"),
    (FulfillmentStatus.PARTLY_ISSUED, {"pieces_issued": 4}, "комплект уже выдан частично"),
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


@pytest.mark.parametrize("status", [
    FulfillmentStatus.ISSUED, FulfillmentStatus.RETURNED, FulfillmentStatus.DONE, FulfillmentStatus.CANCELLED,
])
def test_a_closed_request_is_history_and_is_not_mentioned(sessions, status):
    card(sessions, part(WIRE, OLD))
    kit = request(line(WIRE, OLD, "20"), status=status)
    put(sessions, kit)
    before = stored(sessions, kit)
    assert rename(sessions, 0, NEW)[3] == () and stored(sessions, kit) == before


def test_a_name_put_back_has_nothing_left_to_say(sessions):
    card(sessions, part(WIRE, OLD))
    kit = request(line(WIRE, OLD, "20"), status=FulfillmentStatus.READY, handout_location="Зона выдачи")
    put(sessions, kit)
    before = stored(sessions, kit)
    assert [item.positions for item in rename(sessions, 0, NEW)[3]] == [(OLD,)]
    assert rename(sessions, 0, OLD)[3] == () and stored(sessions, kit) == before


def test_a_name_and_a_quantity_in_one_save_rename_now_and_recount_later(sessions):
    card(sessions, part(WIRE, OLD))
    kit = request(line(WIRE, OLD, "20"))
    put(sessions, kit)
    before = facts(sessions)
    *_, outcome = edit(sessions, (0, {"name": NEW, "per": "3"}))
    assert [item.reason for item in outcome] == [""] and names(sessions, kit) == [(WIRE, NEW)]
    assert facts(sessions) == before
    assert stale(sessions, kit) == [{"index": "КБ1", "no": kit.number, "status": "Новая"}]  # старое только количество


# ── (5): одинаковый артикул КД, разные строки ───────────────────────────────────────────────────────────────────────


def test_two_rows_of_one_article_never_follow_a_save(sessions):
    """Провода одного артикула КД в нескольких цветах (случай владельца): строка заявки не знает, какая из них её, — имена
    остаются, человек видит предупреждение, ждущее заменит пересчёт."""
    card(sessions, part(WIRE, "Красный"), part(WIRE, "Синий", per="3"))
    kit = request(line(WIRE, "Красный", "20"), line(WIRE, "Синий", "30"))
    put(sessions, kit)
    before = stored(sessions, kit)
    (left,) = rename(sessions, 1, "Зелёный")[3]
    assert (left.unclear, left.reason) == (True, f"у артикула {WIRE} несколько строк — пересчитайте заявку")
    assert stored(sessions, kit) == before and events(sessions) == []
    assert change_run(sessions, "10").kit_error == ""
    assert [(item.name, item.requirement) for item in stored(sessions, kit).lines] == [
        ("Красный", Decimal("20")), ("Зелёный", Decimal("30"))]


def test_a_row_that_no_longer_shares_the_name_is_not_guessed(sessions):
    """Две строки «Провод красный», одну переименовали: прежнее имя в составе осталось — какая часть заявки чья, не видно."""
    card(sessions, part(WIRE, OLD), part(WIRE, OLD, per="3"))
    for number, lines in enumerate(((line(WIRE, OLD, "20"), line(WIRE, OLD, "30")), (line(WIRE, OLD, "50"),)), start=1):
        kit = request(*lines, number=number, kb="КБ1", kind=FulfillmentKind.MAIN if number == 1 else FulfillmentKind.EXTRA)
        put(sessions, kit)
    before = facts(sessions)
    *_, outcome = rename(sessions, 1, NEW)
    assert facts(sessions) == before and events(sessions) == []
    assert [(item.positions, "несколько строк" in item.reason, "довыдачу не меняет" in item.reason) for item in outcome] == [
        ((OLD,), True, False), ((OLD,), False, True)]


def test_two_rows_that_swap_names_are_not_guessed(sessions):
    card(sessions, part(WIRE, "Красный"), part(WIRE, "Синий", per="3"))
    kit = request(line(WIRE, "Красный", "20"), line(WIRE, "Синий", "30"))
    put(sessions, kit)
    before = stored(sessions, kit)
    *_, outcome = edit(sessions, (0, {"name": "Синий"}), (1, {"name": "Красный"}))
    assert stored(sessions, kit) == before
    assert [item.positions for item in outcome] == [("Красный", "Синий")]


def test_a_row_renamed_to_its_neighbour_is_not_guessed(sessions):
    card(sessions, part(WIRE, "Красный"), part(WIRE, "Синий", per="3"))
    kit = request(line(WIRE, "Красный", "20"), line(WIRE, "Синий", "30"))
    put(sessions, kit)
    *_, outcome = rename(sessions, 1, "Красный")
    assert names(sessions, kit) == [(WIRE, "Красный"), (WIRE, "Синий")]
    assert [item.positions for item in outcome] == [("Красный", "Синий")]


@pytest.mark.parametrize("extra", [{"per": "0"}, {"tolling": True}])
def test_a_row_the_kit_never_lists_counts_as_a_row(sessions, extra):
    """Строка с нулём или давальческая в заявку не идёт, но у артикула в КБ она вторая: имя соседа за правкой не следует."""
    card(sessions, part(WIRE, "Красный"), part(WIRE, "Синий", **extra))
    kit, stock = request(line(WIRE, "Красный", "20")), lot("20")
    put(sessions, stock, kit)
    kit = bound(sessions, kit, "Красный", stock)
    assert rename(sessions, 1, "Зелёный")[3] == ()  # такой позиции в заявке нет — и говорить не о чем
    assert [item.unclear for item in rename(sessions, 0, "Бордовый")[3]] == [True]
    assert stored(sessions, kit) == kit


def test_no_rename_at_all_a_lot_never_moves_to_the_other_wire(sessions):
    """Ревью #1674, 1a: «Красный» обнулили, «Синий» включили — обе строки в составе, ни одно имя не ушло."""
    card(sessions, part(WIRE, "Красный"), part(WIRE, "Синий", per="0"))
    kit, stock = request(line(WIRE, "Красный", "20")), lot("20")
    put(sessions, stock, kit)
    bound(sessions, kit, "Красный", stock)
    before = stored(sessions, kit)
    edit(sessions, (0, {"per": "0"}), (1, {"per": "2"}))

    assert stale(sessions, kit) == [{"index": "КБ1", "no": kit.number, "status": before.status.value}]  # «старое количество»
    assert "сначала снимите ГРН" in change_run(sessions, "10").kit_error
    assert stored(sessions, kit) == before


def test_a_rename_of_the_other_wire_leaves_the_reserved_line_alone(sessions):
    """Ревью #1674, 1b: то же до пересчёта, «Синий» → «Зелёный»."""
    card(sessions, part(WIRE, "Красный"), part(WIRE, "Синий", per="0"))
    kit, stock = request(line(WIRE, "Красный", "20")), lot("20")
    put(sessions, stock, kit)
    bound(sessions, kit, "Красный", stock)
    edit(sessions, (0, {"per": "0"}), (1, {"per": "2"}))
    before = stored(sessions, kit)
    rename(sessions, 1, "Зелёный")
    assert stored(sessions, kit) == before
    assert "сначала снимите ГРН" in change_run(sessions, "10").kit_error
    assert stored(sessions, kit) == before


def test_two_renamed_rows_are_never_paired_by_their_order(sessions):
    """Ревью #1674: позиция, вернувшаяся в состав, стоит в заявке последней — порядок не тот, что в составе."""
    card(sessions, part(WIRE, "Красный"), part(WIRE, "Синий"))
    kit, stock = request(line(WIRE, "Красный", "20"), line(WIRE, "Синий", "20")), lot("20")
    put(sessions, stock, kit)
    for per in ("0", "2"):
        edit(sessions, (0, {"per": per}))
        assert change_run(sessions, "10").kit_error == ""
    assert names(sessions, kit) == [(WIRE, "Синий"), (WIRE, "Красный")]
    bound(sessions, kit, "Синий", stock)
    before = stored(sessions, kit)
    *_, outcome = edit(sessions, (0, {"name": "Бордовый"}), (1, {"name": "Голубой"}))
    assert [item.unclear for item in outcome] == [True] and stored(sessions, kit) == before
    (told,) = stale(sessions, kit)
    assert (told["old_quantities"], told["other_names"]) == (False, ["Синий", "Красный"])
    assert "сначала снимите ГРН" in change_run(sessions, "10").kit_error
    assert stored(sessions, kit) == before


def test_a_run_increase_with_two_renamed_rows_goes_as_before_the_rename_rule(sessions):
    card(sessions, part(WIRE, "Бордовый"), part(WIRE, "Голубой"))
    kit = request(line(WIRE, "Красный", "20"), line(WIRE, "Синий", "20"))
    put(sessions, kit)
    result = change_run(sessions, "15")  # ничего не набрано: старые позиции уходят, новые встают на свои количества
    assert result.kit_error == "" and events(sessions) == []
    assert [(item.name, item.requirement) for item in stored(sessions, kit).lines] == [
        ("Бордовый", Decimal("30")), ("Голубой", Decimal("30"))]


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
    assert [(item.number, bool(item.reason)) for item in outcome] == [(extra.number, False)]


def test_the_card_names_the_requests_no_recount_reaches(sessions):
    """Довыдача, полка выдачи, выдано частично: карточка говорит о них после каждого открытия, а не только при правке."""
    kitset = card(sessions, part(WIRE, NEW), part("XHP-4", "Колодка"))
    told = kitset_reserve.requests_with_other_names
    lines = (line(WIRE, OLD, "3"), line("XHP-4", "Колодка", "3"))
    extra = request(*lines, number=2, kind=FulfillmentKind.EXTRA)
    main = request(*lines, status=FulfillmentStatus.READY)
    said = {"index": "КБ1", "positions": [OLD]}
    alone = {**said, "no": extra.number, "kind": "extra", "reason": "пересчёт по спецификации довыдачу не меняет"}
    assert told(kitset, [main, extra]) == [
        {**said, "no": main.number, "status": "К выдаче", "kind": "main",
         "reason": "комплект на полке выдачи — верните его в комплектацию и пересчитайте заявку"},
        {**alone, "status": "Не начата"}]
    assert [item["reason"] for item in told(kitset, [replace(main, status=FulfillmentStatus.PARTLY_ISSUED, pieces_issued=4)])] == [
        "комплект уже выдан частично"]
    silent = [replace(main, status=FulfillmentStatus.DONE), replace(main, status=FulfillmentStatus.CANCELLED),
              replace(extra, status=FulfillmentStatus.DONE), replace(extra, purpose="729К.1 · КБ1 · Довыдача: брак"),
              replace(main, status=FulfillmentStatus.NEW),  # открытая — рядом с «Пересчитать» (`open_stale_kits`)
              request(line(WIRE, NEW, "3"), kind=FulfillmentKind.EXTRA)]
    assert told(kitset, silent) == []


# ── Отправка на комплектацию и правка имени в одно время ───────────────────────────────────────────────────────────


def sent_card(sessions, kbs: int = 2) -> tuple[Kitset, StockLot]:
    from app.modules.techcards.kitsets import KitLot

    stock = lot("100")
    put(sessions, stock)
    binding = KitLot(stock.id, "ЦАР", stock.grn)
    return card(sessions, part(WIRE, OLD, lot=binding), kbs=kbs), stock


def interrupted(sessions, times: int):
    """Фабрика заявок: перед каждой из первых ``times`` привязок ГРН кто-то правит имя строки КБ1."""
    left, opened = [times], []

    def factory():
        opened.append(1)
        if len(opened) > 2 and left[0]:  # 1 — чтение живых заявок, 2 — создание заявки КБ1, дальше — привязка
            left[0] -= 1
            rename(sessions, 0, f"{NEW} {left[0]}")
        return fulfillment(sessions)()

    return factory


def test_a_rename_between_the_request_and_its_lot_repeats_the_bind(sessions):
    kitset, _stock = sent_card(sessions)
    result = flow.issue_from_kitset(kitset, date(2026, 12, 30), BY, NOW, interrupted(sessions, 1))
    assert [(item["index"], item["shortfall"]) for item in result.created] == [("КБ1", []), ("КБ2", [])]
    with fulfillment(sessions)() as uow:
        kits = uow.fulfillment.list()
    assert [[(item.name, item.reserved) for item in kit.lines] for kit in kits] == [
        [(f"{NEW} 0", Decimal("20"))], [(OLD, Decimal("20"))]]


def test_a_second_conflict_stops_the_send_and_names_what_was_sent(sessions, monkeypatch):
    kitset, stock = sent_card(sessions)

    def busy(*_args):
        raise flow.ConcurrentFulfillmentUpdate("Заявка изменилась после загрузки формы")

    monkeypatch.setattr(flow, "bind_lot", busy)
    with pytest.raises(flow.KitBindInterrupted) as stopped:
        flow.issue_from_kitset(kitset, date(2026, 12, 30), BY, NOW, fulfillment(sessions))
    assert str(stopped.value) == (
        "Созданы: REQ.26.0000001 (КБ1). Заявку REQ.26.0000001 одновременно меняют — ГРН привязаны не все: проверьте её в "
        "«Комплектации»; не обработаны: КБ2.")
    assert [item["index"] for item in stopped.value.created] == ["КБ1"]
    with fulfillment(sessions)() as uow:
        assert uow.warehouse.get(stock.id).reserved == 0


@pytest.mark.parametrize("cells", [{"name": NEW}, {"per": "3"}])
def test_a_send_computed_from_an_old_card_is_refused(sessions, cells):
    kitset, _stock = sent_card(sessions)
    edit(sessions, (0, cells))
    with pytest.raises(flow.KbChangedMeanwhile) as refused:
        flow.issue_from_kitset(kitset, date(2026, 12, 30), BY, NOW, fulfillment(sessions))
    assert str(refused.value) == (
        "Заявки не созданы. Не отправлена КБ1: состав изменился — откройте отправку заново; не обработаны: КБ2.")
    with fulfillment(sessions)() as uow:
        assert uow.fulfillment.list() == []


# ── (4): смена тиража видит переименованную позицию одной ───────────────────────────────────────────────────────────


def test_a_run_change_after_a_rename_grows_the_same_position(sessions):
    """Имя дошло до заявки при правке — смена тиража видит одну позицию: ни «нужно 0», ни отказа из-за ГРН."""
    card(sessions, part(WIRE, OLD))
    wire, stock = line(WIRE, OLD, "20"), lot("20")
    kit = request(wire)
    put(sessions, stock, kit)
    kit = bound(sessions, kit, OLD, stock)
    rename(sessions, 0, NEW)

    result = change_run(sessions, "15")

    assert result.kit_error == "" and result.kit["items"] == {NEW: "20 → 30"}
    after = stored(sessions, kit)
    assert [(item.name, item.requirement, item.reserved, item.requirement_id) for item in after.lines] == [
        (NEW, Decimal("20"), Decimal("20"), wire.requirement_id), (NEW, Decimal("10"), Decimal("0"), wire.requirement_id),
    ]
    assert after.lines[0].lot == kit.lines[0].lot


def test_a_recount_replaces_what_waits_under_an_old_name_and_refuses_what_is_picked(sessions):
    """Пересчёт сверяет артикул и имя, как раньше: ждущая строка уходит, новая встаёт; под ГРН — отказ, имя у партии своё."""
    card(sessions, part(WIRE, NEW))
    waiting, stock = request(line(WIRE, OLD, "20")), lot("20")
    put(sessions, stock, waiting)
    kit = bound(sessions, waiting, OLD, stock)
    assert "сначала снимите ГРН" in change_run(sessions, "10").kit_error
    assert stored(sessions, kit) == kit
    with fulfillment(sessions)() as uow:
        uow.fulfillment.add(uow.fulfillment.get(kit.id).unbind_line(kit.lines[0].id))
        uow.commit()
    result = change_run(sessions, "10")
    assert result.kit["items"] == {OLD: "20 → 0", NEW: "0 → 20"}
    assert under_lots(sessions, kit) == [(NEW, False)] and events(sessions) == []


@pytest.mark.parametrize("cells", [{"name": NEW}, {"per": "3"}])
def test_a_recount_that_met_an_edit_reads_the_card_again(sessions, monkeypatch, cells):
    """Ревью #1674, D: правка успела между чтением и записью пересчёта — повтор считает по новой карточке, прежнее имя и
    прежнее количество в заявку не возвращаются."""
    card(sessions, part(WIRE, OLD))
    kit = request(line(WIRE, OLD, "20"))
    put(sessions, kit)
    resize, calls = flow.resize_to_run, []

    def raced(command, uow):
        calls.append(command.needs)
        if len(calls) == 1:
            edit(sessions, (0, cells))
            now_ = stored(sessions, kit)
            if now_.version == command.expected_version:  # правка количества заявку не трогает — её трогает сборщик
                put(sessions, replace(now_, version=now_.version + 1))
        return resize(command, uow)

    monkeypatch.setattr(flow, "resize_to_run", raced)
    assert change_run(sessions, "15").kit_error == "" and len(calls) == 2
    (only,) = stored(sessions, kit).lines
    assert (only.name, only.requirement) == ((NEW, Decimal("30")) if "name" in cells else (OLD, Decimal("45")))


def test_a_name_filled_by_the_background_job_waits_for_the_next_recount(sessions):
    """Решение координатора 24.12: сразу идёт только правка человека; заголовок сайта, вписанный фоном в пустое
    «Наименование», доходит до заявки с пересчётом: ждущая строка заменяется, количество — по новому тиражу."""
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
    assert (only.name, only.requirement, only.waiting) == (filled, Decimal("30"), True)


# ── Карточка проекта и ответ сервера ────────────────────────────────────────────────────────────────────────────────


def test_the_card_tells_old_names_from_old_quantities(sessions):
    kitset = card(sessions, part(WIRE, NEW))
    named = {"index": "КБ1", "no": "REQ.26.0000001", "status": "Новая"}
    other = {**named, "old_quantities": False, "other_names": [OLD]}
    assert kitset_reserve.open_stale_kits(kitset, [request(line(WIRE, OLD, "20"))]) == [other]
    assert kitset_reserve.open_stale_kits(kitset, [request(line(WIRE, OLD, "10"))]) == [other]  # по имени не сравнить
    assert kitset_reserve.open_stale_kits(kitset, [request(line(WIRE, NEW, "10"))]) == [named]
    assert kitset_reserve.open_stale_kits(kitset, [request(line(WIRE, NEW, "20"))]) == []


def test_a_failed_rename_saves_neither_the_composition_nor_the_request(sessions, monkeypatch):
    card(sessions, part(WIRE, OLD))
    kit = request(line(WIRE, OLD, "20"))
    put(sessions, kit)

    def broken(*_args, **_kwargs):
        raise RuntimeError("журнал недоступен")

    monkeypatch.setattr("app.modules.fulfillment.application._audit", broken)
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
    assert (followed["index"], followed["no"], followed["reason"], followed["kind"], followed["lots"]) == (
        "КБ1", "REQ.26.0000001", "", "main", [])
    with app.state.fulfillment_uow_factory() as uow:
        (kit,) = uow.fulfillment.list()
        uow.fulfillment.add(replace(kit, status=FulfillmentStatus.READY, handout_location="Зона выдачи", version=kit.version + 1))
        uow.commit()
    (left,) = edit("Корпус ещё новее")
    assert (left["status"], left["positions"], left["reason"]) == ("К выдаче", ["Корпус новый"], "комплект на полке выдачи — верните его в комплектацию и пересчитайте заявку")
    assert edit("Корпус ещё новее") == []


# ── Встречные записи: карточка и заявка ────────────────────────────────────────────────────────────────────────────


def test_a_save_the_database_stopped_goes_again(sessions, monkeypatch):
    """Взаимная блокировка с массовой привязкой (40P01): наша транзакция откатилась целиком — сохранение повторяется."""
    from sqlalchemy.exc import OperationalError

    class Deadlock(Exception):
        sqlstate = "40P01"

    card(sessions, part(WIRE, OLD))
    kit = request(line(WIRE, OLD, "20"))
    put(sessions, kit)
    follow, calls = kitset_reserve.rename_positions_in, []

    def stopped(command, uow):
        calls.append(command)
        done = follow(command, uow)
        if len(calls) <= stops:
            raise OperationalError("UPDATE", {}, Deadlock())
        return done

    monkeypatch.setattr(kitset_reserve, "rename_positions_in", stopped)
    stops = 1
    assert [item.reason for item in rename(sessions, 0, NEW)[3]] == [""] and len(calls) == 2
    assert names(sessions, kit) == [(WIRE, NEW)] and len(events(sessions)) == 1

    stops = 99
    with pytest.raises(kitset_reserve.ConcurrentKitsetUpdate):  # 409 «изменена конкурентно — обновите»
        rename(sessions, 0, OLD)
    assert names(sessions, kit) == [(WIRE, NEW)]


def test_a_broken_database_is_not_taken_for_a_conflict(sessions, monkeypatch):
    from sqlalchemy.exc import OperationalError

    card(sessions, part(WIRE, OLD))

    def broken(*_args):
        raise OperationalError("UPDATE", {}, Exception("server closed the connection"))

    monkeypatch.setattr(kitset_reserve, "_follow_names", broken)
    with pytest.raises(OperationalError):
        rename(sessions, 0, NEW)
