"""Kitting data integrity (owner's warehouse walk 09.12.2026): a lot never changes the unit of a need, and «Закрыть
остаток» keeps the original КБ with who / when / why, out of «КБ набрана»."""

from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.modules.fulfillment.application import (
    BindArrivedLotCommand,
    BindLotCommand,
    BindProjectLotsCommand,
    CloseRemainderCommand,
    CreateFulfillmentCommand,
    IssuePortionCommand,
    bind_arrived_lot,
    bind_lot,
    bind_project_lots,
    close_remainder,
    create_fulfillment,
    issue_portion,
)
from app.modules.fulfillment.domain import (
    FulfillmentLine,
    FulfillmentRequest,
    FulfillmentStatus,
    FulfillmentValidationError,
    ItemNeed,
    LotSnapshot,
    Receiver,
    RemainderClosed,
    unit_mismatch,
)
from app.modules.fulfillment.application import ConcurrentFulfillmentUpdate, CorrectLineUnitCommand, correct_line_unit, same_unit
from app.modules.procurement.domain import same_unit as procurement_same_unit
from app.shared.units import UNIT_SPELLINGS, unit_key
from app.modules.fulfillment.infrastructure import FulfillmentRequestRow, SqlAlchemyFulfillmentUnitOfWork
from app.modules.warehouse.domain import StockLot
from app.shared.persistence import AuditEventRow, create_schema
from app.workflows.production_plan import kit_stage_facts
from tests.factories import Actor

NOW = datetime(2026, 12, 9, 10, 0)
ACTOR = Actor(name="Кладовщик", department="Склад")
PROJECT = "713К.4"
PURPOSE = f"{PROJECT} · КБ1 · Жгут"
REASON = "Производство остановлено"


def _snapshot() -> LotSnapshot:
    return LotSnapshot(lot_id=uuid4(), warehouse="ЦАР", grn="PPM.26.000015", package="", storage_location="2B5")


def _wire(need: str = "24", unit: str = "м") -> FulfillmentLine:
    return FulfillmentLine.create(article="НВ4 0,5", name="Провод НВ4 0,5 мм²", unit=unit, requirement=Decimal(need))


def _request(*lines: FulfillmentLine, kb: int | None = 20) -> FulfillmentRequest:
    return FulfillmentRequest.create(
        number="REQ.26.0000005", source_idempotency_key=str(uuid4()), source_fingerprint="f", requester="Мастер",
        purpose=PURPOSE, deadline=date(2026, 12, 20), lines=lines, created_at=NOW, kb_quantity=kb,
    )


# ── unit: domain ─────────────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("lot_unit, need_unit, refused", [
    ("шт", "м", True), ("м", "шт", True), ("упак", "шт", True),
    ("м", "м", False), ("m", "м", False), ("Шт.", "шт", False), ("метр", "м", False),
    ("", "м", False), ("шт", "", False),
])
def test_unit_mismatch_folds_spellings_and_refuses_only_two_different_units(lot_unit, need_unit, refused):
    assert bool(unit_mismatch(lot_unit, need_unit)) is refused


def test_a_lot_in_pieces_is_refused_for_a_need_in_metres_and_the_need_keeps_its_unit():
    request = _request(_wire())
    line = request.lines[0]
    with pytest.raises(FulfillmentValidationError, match="Партия в шт, потребность в м: единица заявки неверна → «Исправить единицу позиции»; единица партии неверна → карточка партии на Складе"):
        request.bind_line(line.id, _snapshot(), Decimal("24"), "шт")
    bound = request.bind_line(line.id, _snapshot(), Decimal("10"), "m")  # «m» is «м»: bound, spelling not copied
    assert [(row.unit, row.requirement) for row in bound.lines] == [("м", Decimal("10")), ("м", Decimal("14"))]


# ── unit: application over the database ──────────────────────────────────────────────────────────────────────────


@pytest.fixture()
def shop():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    factory = lambda: SqlAlchemyFulfillmentUnitOfWork(sessions)  # noqa: E731
    lots = {}
    with factory() as uow:
        for grn, unit in (("PPM.26.000015", "шт"), ("PPM.26.000016", "м")):
            lot = StockLot.create(
                warehouse="ЦАР", grn=grn, package="", name="Провод НВ4 0,5 мм²", item_type="Провод", purpose="Склад",
                unit=unit, quantity=Decimal("200"), storage_location="2B5", source_receiving_ids=(f"r-{grn}",),
                article="НВ4 0,5",
            )
            uow.warehouse.add(lot)
            lots[unit] = lot
        uow.commit()
    yield factory, lots, sessions
    engine.dispose()


def _kit(factory, lot_ids=(), kb: int | None = 20) -> FulfillmentRequest:
    return create_fulfillment(CreateFulfillmentCommand(
        idempotency_key=str(uuid4()), purpose=PURPOSE, deadline=date(2026, 12, 20), lines=(_wire(),),
        actor=ACTOR, now=NOW, lot_ids=lot_ids, kb_quantity=kb,
    ), factory())


def _reserved(factory, lot) -> Decimal:
    with factory() as uow:
        return uow.warehouse.get(lot.id).reserved


def test_bind_lot_refuses_a_lot_in_another_unit_and_reserves_nothing(shop):
    factory, lots, _ = shop
    request = _kit(factory)
    with pytest.raises(FulfillmentValidationError, match="Партия в шт, потребность в м"):
        bind_lot(BindLotCommand(request.id, request.version, ACTOR, NOW, request.lines[0].id, lots["шт"].id), factory())
    with factory() as uow:
        stored = uow.fulfillment.get(request.id)
    assert [(line.unit, line.requirement, line.lot) for line in stored.lines] == [("м", Decimal("24"), None)]
    assert _reserved(factory, lots["шт"]) == 0

    bound = bind_lot(BindLotCommand(request.id, request.version, ACTOR, NOW, request.lines[0].id, lots["м"].id), factory())
    assert [(line.unit, line.reserved) for line in bound.lines] == [("м", Decimal("24"))]


def test_grn_for_every_kb_refuses_a_lot_in_another_unit(shop):
    factory, lots, _ = shop
    request = _kit(factory)
    with pytest.raises(FulfillmentValidationError, match="PPM.26.000015: Партия в шт, потребность в м"):
        bind_project_lots(BindProjectLotsCommand(
            project=PROJECT, article="НВ4 0,5", name="Провод НВ4 0,5 мм²", lot_ids=(lots["шт"].id,), off_book=False,
            versions={request.id: request.version}, actor=ACTOR, now=NOW,
        ), factory())
    with factory() as uow:
        assert uow.fulfillment.get(request.id).lines[0].unit == "м"
    assert _reserved(factory, lots["шт"]) == 0


def test_a_lot_picked_at_creation_in_another_unit_leaves_the_line_waiting_with_a_note(shop):
    factory, lots, _ = shop
    request = _kit(factory, lot_ids=(lots["шт"].id,))
    assert [(line.unit, line.lot) for line in request.lines] == [("м", None)]
    assert "Партия в шт, потребность в м" in request.shortfall
    assert _reserved(factory, lots["шт"]) == 0


def test_an_arrival_in_another_unit_binds_no_line(shop):
    factory, lots, _ = shop
    request = _kit(factory)
    with factory() as uow:
        result = bind_arrived_lot(BindArrivedLotCommand(
            project=PROJECT, lot_id=lots["шт"].id, quantity=Decimal("200"), articles=("НВ4 0,5",), names=(),
            actor=ACTOR, now=NOW,
        ), uow)
        uow.commit()
    assert result.bound == ()
    with factory() as uow:
        stored = uow.fulfillment.get(request.id)
    assert [(line.unit, line.lot) for line in stored.lines] == [("м", None)]
    # only НЕДОБОР changed: no version step (no 409 for whoever edits the kit), no arrival reported for it
    assert (stored.version, result.kits) == (request.version, ())
    # not silence: НЕДОБОР says why the arrived lot was passed over
    assert "есть партия PPM.26.000015 в шт — единица заявки м" in stored.shortfall


def test_a_need_without_a_unit_takes_the_lot_unit_on_bind():
    request = _request(replace(_wire(), unit=""))
    bound = request.bind_line(request.lines[0].id, _snapshot(), Decimal("24"), "м")
    assert bound.lines[0].unit == "м"


@pytest.mark.parametrize("left, right", [
    ("уп", "упак"), ("упаковка", "уп"), ("м", "пог. м"), ("метров", "м"), ("м.п.", "п.м"), ("Шт.", "шт"), ("m", "М."),
])
def test_one_spelling_table_folds_the_same_units(left, right):
    assert unit_key(left) == unit_key(right)
    assert unit_mismatch(left, right) == ""
    assert same_unit(left, right) and procurement_same_unit(left, right)


@pytest.mark.parametrize("left, right", [("компл", "шт"), ("кг", "г"), ("уп", "шт"), ("м", "шт")])
def test_different_units_never_fold(left, right):
    assert unit_key(left) != unit_key(right)
    assert unit_mismatch(left, right) and not same_unit(left, right) and not procurement_same_unit(left, right)


def test_the_frontend_unit_table_mirrors_the_backend_one():
    """`frontend/src/format.ts` UNIT_NAMES shows every backend spelling as the same unit (review of #1297)."""
    import re
    from pathlib import Path
    source = (Path(__file__).parents[3] / "frontend" / "src" / "format.ts").read_text(encoding="utf-8")
    block = source[source.index("const UNIT_NAMES"):source.index("};", source.index("const UNIT_NAMES"))]
    names = dict(re.findall(r'"([^"]+)":\s*"([^"]+)"', block))
    for key, spellings in UNIT_SPELLINGS.items():
        for spelling in spellings:
            folded = " ".join(spelling.split()).casefold().rstrip(".")
            assert names.get(folded) == names[key], (spelling, names.get(folded), names[key])


# ── «Исправить единицу позиции» ──────────────────────────────────────────────────────────────────────────────────


def test_correct_line_unit_changes_unit_and_quantity_together_and_journals_before_after(shop):
    factory, lots, sessions = shop
    request = _kit(factory)
    line = request.lines[0]
    command = lambda **kw: CorrectLineUnitCommand(**{  # noqa: E731
        "request_id": request.id, "expected_version": request.version, "actor": ACTOR, "now": NOW, "line_id": line.id,
        "unit": "шт", "quantity": Decimal("200"), "reason": "в спецификации ошибка", **kw})
    with pytest.raises(FulfillmentValidationError, match="Укажите количество в новой единице"):
        correct_line_unit(command(quantity=None), factory())
    with pytest.raises(FulfillmentValidationError, match="Укажите причину"):
        correct_line_unit(command(reason=" "), factory())
    with pytest.raises(FulfillmentValidationError, match="уже в «м»"):
        correct_line_unit(command(unit="пог. м"), factory())

    corrected = correct_line_unit(command(), factory())

    assert [(row.unit, row.requirement) for row in corrected.lines] == [("шт", Decimal("200"))]
    with pytest.raises(ConcurrentFulfillmentUpdate):  # the same version twice
        correct_line_unit(command(), factory())
    with sessions() as session:
        event = session.scalars(select(AuditEventRow).where(
            AuditEventRow.event_type == "fulfillment.line_unit_corrected")).one()
    assert (event.details["unit_before"], event.details["unit_after"], event.details["quantity_before"],
            event.details["quantity_after"], event.details["reason"], event.actor_name) == (
        "м", "шт", "24", "200", "в спецификации ошибка", "Кладовщик")
    # now the lot in pieces binds
    bound = bind_lot(BindLotCommand(request.id, corrected.version, ACTOR, NOW, line.id, lots["шт"].id), factory())
    assert [(row.unit, row.reserved) for row in bound.lines] == [("шт", Decimal("200"))]


def test_correct_line_unit_only_for_a_line_without_lot_reserve_or_issue_and_never_mixes_a_position(shop):
    factory, lots, _ = shop
    request = _kit(factory)
    request = bind_lot(BindLotCommand(request.id, request.version, ACTOR, NOW, request.lines[0].id, lots["м"].id), factory())
    with pytest.raises(FulfillmentValidationError, match="только у позиции без партии, резерва и выдачи"):
        correct_line_unit(CorrectLineUnitCommand(request.id, request.version, ACTOR, NOW, request.lines[0].id, "шт",
                                                 Decimal("1"), "причина"), factory())
    split = replace(_request(_wire()), status=FulfillmentStatus.UNDERFILLED)
    split = split.bind_line(split.lines[0].id, _snapshot(), Decimal("10"), "м")
    waiting = next(line for line in split.lines if line.lot is None)
    with pytest.raises(FulfillmentValidationError, match="другая часть позиции в «м» — снимите партию с другой части, "
                                                         "части сольются, затем исправьте единицу"):
        split.correct_line_unit(waiting.id, "шт", Decimal("14"))


def test_a_position_split_by_a_mark_names_the_step_that_folds_it_back():
    """Two free parts in the old unit: the refusal says which mark to clear — then the parts merge and the fix works."""
    request = _request(_wire())
    marked = request.mark_off_book(request.lines[0].id, Decimal("10"))
    rest = next(line for line in marked.lines if not line.off_book)
    with pytest.raises(FulfillmentValidationError, match="снимите отметку «есть, но не заведено» с другой части"):
        marked.correct_line_unit(rest.id, "шт", Decimal("14"))
    absent = request.bind_line(request.lines[0].id, _snapshot(), Decimal("10"), "м")
    free = next(line for line in absent.lines if line.lot is None)
    absent = absent.mark_absent(free.id, "Кладовщик", NOW).unbind_line(absent.lines[0].id)
    waiting = next(line for line in absent.lines if not line.absent)
    with pytest.raises(FulfillmentValidationError, match="снимите отметку «нет на складе» с другой части"):
        absent.correct_line_unit(waiting.id, "шт", Decimal("24"))
    cleared = absent.clear_absent(next(line for line in absent.lines if line.absent).id)
    assert len(cleared.lines) == 1  # the parts merged
    fixed, _ = cleared.correct_line_unit(cleared.lines[0].id, "шт", Decimal("24"))
    assert [(line.unit, line.requirement) for line in fixed.lines] == [("шт", Decimal("24"))]


@pytest.mark.parametrize("start, corrected, need", [
    (("МС16-13 0,12 белый", "шт", "100"), ("м", "170"), "120"),   # run 10 → 12: 120 шт would cut 50 м
    (("Компаунд", "шт", "1"), ("кг", "0.3"), "2"),               # 2 шт would be added to a кг line
])
def test_a_hand_corrected_position_is_left_alone_on_a_run_change_with_a_visible_note(start, corrected, need):
    name, unit, quantity = start
    request = _request(FulfillmentLine.create(article=name, name=name, unit=unit, requirement=Decimal(quantity)))
    request, _ = request.correct_line_unit(request.lines[0].id, corrected[0], Decimal(corrected[1]))
    resized = request.resized((ItemNeed(article=name, name=name, unit=unit, need=Decimal(need)),))
    assert [(line.unit, line.requirement) for line in resized.lines] == [(corrected[0], Decimal(corrected[1]))]
    assert (f"{name}: единица позиции ({corrected[0]}) отличается от спецификации ({unit}) — пересчитайте количество сами"
            in resized.shortfall)
    assert resized.resized((ItemNeed(article=name, name=name, unit=unit, need=Decimal(need)),)) is resized  # once


@pytest.mark.parametrize("need", ["3", "1"])  # growth and shrink
def test_a_legacy_mixed_position_is_left_alone_on_a_run_change(need):
    """REQ.26.0000146 «Компаунд»: 1 кг bound (the old rewrite) + 1 шт waiting, marked «нет на складе». Neither growth
    («+2 шт» would become «+2 кг») nor shrink (a difference including кг) touches it — the note says why."""
    bound = replace(FulfillmentLine.create(article="КОМПАУНД", name="Компаунд", unit="кг", requirement=Decimal("1")),
                    reserved=Decimal("1"), lot=_snapshot())
    waiting = replace(FulfillmentLine.create(article="КОМПАУНД", name="Компаунд", unit="шт", requirement=Decimal("1")),
                      requirement_id=bound.requirement_id)
    request = replace(_request(_wire()), lines=(bound, waiting), status=FulfillmentStatus.UNDERFILLED)
    request = request.mark_absent(waiting.id, "Кладовщик", NOW)
    resized = request.resized((ItemNeed(article="КОМПАУНД", name="Компаунд", unit="шт", need=Decimal(need)),))
    assert [(line.unit, line.requirement) for line in resized.lines] == [("кг", Decimal("1")), ("шт", Decimal("1"))]
    assert "Компаунд: единица позиции (кг, шт) отличается от спецификации (шт) — пересчитайте количество сами" in resized.shortfall


# ── «Закрыть остаток» ────────────────────────────────────────────────────────────────────────────────────────────


def _partly(factory, lots) -> FulfillmentRequest:
    request = _kit(factory)
    request = bind_lot(BindLotCommand(request.id, request.version, ACTOR, NOW, request.lines[0].id, lots["м"].id), factory())
    return issue_portion(IssuePortionCommand(
        request_id=request.id, expected_version=request.version, actor=ACTOR, now=NOW, pieces=5,
        received_by=Receiver(name="Смирнова Е."),
    ), factory())


def test_close_remainder_needs_a_reason():
    request = replace(_request(_wire()), status=FulfillmentStatus.PARTLY_ISSUED)
    with pytest.raises(FulfillmentValidationError, match="Укажите причину"):
        request.close_remainder("  ", "Кладовщик", NOW)


def test_close_remainder_keeps_the_original_kb_who_when_why_and_journals_old_to_new(shop):
    factory, lots, sessions = shop
    request = _partly(factory, lots)
    assert (request.status, request.pieces_issued, request.kb_quantity) == (FulfillmentStatus.PARTLY_ISSUED, 5, 20)
    with pytest.raises(FulfillmentValidationError, match="Укажите причину"):
        close_remainder(CloseRemainderCommand(request.id, request.version, ACTOR, NOW, ""), factory())

    closed = close_remainder(CloseRemainderCommand(request.id, request.version, ACTOR, NOW, f"  {REASON} "), factory())

    with factory() as uow:
        stored = uow.fulfillment.get(request.id)
    assert (stored.status, stored.kb_quantity, stored.pieces_issued) == (FulfillmentStatus.DONE, 5, 5)
    assert stored.remainder_closed == closed.request.remainder_closed
    assert (stored.remainder_closed.kb_quantity, stored.remainder_closed.by, stored.remainder_closed.reason) == (
        20, "Кладовщик", REASON)
    assert stored.remainder_closed.at.replace(tzinfo=None) == NOW
    with sessions() as session:
        event = session.scalars(select(AuditEventRow).where(
            AuditEventRow.event_type == "fulfillment.remainder_closed")).one()
    assert (event.details["kb_before"], event.details["kb_after"], event.details["reason"]) == (20, 5, REASON)
    assert event.details["kb_quantity"] == "20 → 5"


def test_the_database_refuses_a_closed_remainder_without_a_reason_or_below_the_kb(shop):
    factory, lots, sessions = shop
    request = _partly(factory, lots)
    close_remainder(CloseRemainderCommand(request.id, request.version, ACTOR, NOW, REASON), factory())
    for change in ({"remainder_closed_reason": ""}, {"remainder_closed_kb": 5}, {"remainder_closed_by": None}):
        with sessions() as session:
            row = session.get(FulfillmentRequestRow, request.id)
            for key, value in change.items():
                setattr(row, key, value)
            with pytest.raises(IntegrityError):
                session.flush()


def test_a_kit_with_a_closed_remainder_is_not_kitted_for_the_project():
    done = replace(_request(_wire()), status=FulfillmentStatus.DONE, kb_quantity=5)
    closed = replace(done, remainder_closed=RemainderClosed(kb_quantity=20, by="Кладовщик", at=NOW, reason=REASON))
    facts, _ = kit_stage_facts(cards=(), tasks=(), fulfillment=(done,), goods=(), marks={})
    assert facts["kit"]
    facts, _ = kit_stage_facts(cards=(), tasks=(), fulfillment=(closed,), goods=(), marks={})
    assert not facts["kit"]
