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
    LotSnapshot,
    Receiver,
    RemainderClosed,
    unit_mismatch,
)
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
    with pytest.raises(FulfillmentValidationError, match="Партия в шт, потребность в м — исправьте единицу партии"):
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
        assert [(line.unit, line.lot) for line in uow.fulfillment.get(request.id).lines] == [("м", None)]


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
