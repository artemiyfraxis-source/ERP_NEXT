"""«Маркировка» leaves the kits sent before #1604: what goes, what stays, the journal, the repeat and the undo."""

from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.modules.fulfillment.domain import (
    FulfillmentKind, FulfillmentLine, FulfillmentRequest, FulfillmentStatus, LotSnapshot,
)
from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.kitsets import KitAssembly, KitComponent, KitLot
from app.shared.persistence import AuditEventRow
from app.workflows import kit_marks_cleanup as cleanup
from tests.workflows.test_kitset_issue_once import ACTOR, DEADLINE, NOW, factory, kitset  # noqa: F401

MARK = "Маркировка 2/1мм"
LATER = datetime(2026, 12, 22, 12, 0)


def line(name: str, quantity: str = "40", **extra) -> FulfillmentLine:
    return replace(FulfillmentLine.create(article=name, name=name, unit="шт", requirement=Decimal(quantity)), **extra)


def picked(name: str, quantity: str = "20", **extra) -> FulfillmentLine:
    lot = LotSnapshot(lot_id=uuid4(), warehouse="ЦАР", grn="FRX.26.0000001", package="", storage_location="1A1")
    return line(name, quantity, lot=lot, reserved=Decimal(quantity), **extra)


def put(factory, number: int, *lines, status=FulfillmentStatus.NEW, purpose="", **extra) -> FulfillmentRequest:  # noqa: F811
    request = FulfillmentRequest.create(
        number=f"REQ.26.{number:07d}", source_idempotency_key=f"k{number}", source_fingerprint="f", requester="Т",
        purpose=purpose or f"820К.1 · КБ{number} · Жгут", deadline=DEADLINE, lines=(line("заготовка"),), created_at=NOW,
        kind=extra.pop("kind", FulfillmentKind.MAIN),
    )
    request = replace(request, status=status, lines=lines, **extra)
    with factory() as uow:
        uow.fulfillment.add(request)
        uow.commit()
    return stored(factory, request)


def stored(factory, request) -> FulfillmentRequest:  # noqa: F811
    with factory() as uow:
        return uow.fulfillment.get(request.id)


def events(factory) -> list[AuditEventRow]:  # noqa: F811
    with factory() as uow:
        rows = list(uow.session.scalars(select(AuditEventRow).order_by(AuditEventRow.event_type)))
        uow.session.expunge_all()  # read after the unit of work is closed
        return rows


def run(factory, **extra):  # noqa: F811
    return cleanup.run(factory, ACTOR, LATER, **extra)


def test_only_waiting_marks_leave_and_the_undo_puts_the_kit_back_as_it_was(factory):  # noqa: F811
    touched = [
        line("Маркировка кабеля", off_book=True), picked("Маркировка XS5"),
        line("Маркировка A3", "5", lot=None, issued=Decimal("5"), off_book=True),
    ]
    kit = put(
        factory, 1, line("DB-9M"), line(MARK, absent_at=NOW, absent_by="Склад"), *touched, line("Маркировка клемм WAGO"),
        line("Лента Vell VL-S641", "3"), status=FulfillmentStatus.UNDERFILLED, shortfall_note="написано при создании",
    )

    dry = run(factory)
    assert stored(factory, kit) == kit and events(factory) == [] and not dry.applied
    (plan,) = dry.plans
    assert (plan.number, plan.project, plan.kb, plan.status_before, plan.status_after, plan.lines) == (
        "REQ.26.0000001", "820К.1", "КБ1", "Недоукомплектован", "Недоукомплектован",
        ("Маркировка 2/1мм · 40 шт", "Лента Vell VL-S641 · 3 шт"),
    )
    text = cleanup.format_result(dry, apply=False)
    assert "REQ.26.0000001 · 820К.1 КБ1 · Недоукомплектован → Недоукомплектован" in text and "--apply" in text

    applied = run(factory, apply=True)
    after = stored(factory, kit)
    assert applied.applied and applied.plans == dry.plans
    assert [item.name for item in after.lines] == ["DB-9M", *(item.name for item in touched), "Маркировка клемм WAGO"]
    assert (after.status, after.version) == (kit.status, kit.version + 1)
    (event,) = events(factory)
    assert (event.event_type, event.aggregate_id, event.details["run_id"]) == (cleanup.REMOVED, kit.id, str(applied.run_id))

    again = run(factory, apply=True)
    assert (again.plans, again.applied) == ([], False) and stored(factory, kit) == after and len(events(factory)) == 1

    undone = run(factory, apply=True, undo=applied.run_id)
    assert undone.applied and stored(factory, kit) == replace(kit, version=kit.version + 2)
    repeat = run(factory, apply=True, undo=applied.run_id)
    assert (repeat.plans, repeat.applied) == ([], False) and len(events(factory)) == 2


def test_the_status_never_rises_and_the_storekeeper_completes_the_kit(factory):  # noqa: F811
    kit = put(factory, 1, picked("DB-9M"), line(MARK), status=FulfillmentStatus.UNDERFILLED)
    applied = run(factory, apply=True)
    after = stored(factory, kit)
    assert after.status is FulfillmentStatus.UNDERFILLED
    with factory() as uow:
        uow.fulfillment.add(after.mark_complete())
        uow.commit()
    # Completed since: an open line is not put back.
    undone = run(factory, apply=True, undo=applied.run_id)
    assert not undone.applied and "не возвращают" in undone.plans[0].skipped
    assert [item.name for item in stored(factory, kit).lines] == ["DB-9M"]


@pytest.mark.parametrize("status", [
    FulfillmentStatus.DONE, FulfillmentStatus.ISSUED, FulfillmentStatus.RETURNED, FulfillmentStatus.CANCELLED,
])
def test_closed_and_issued_kits_are_never_read(factory, status):  # noqa: F811
    kit = put(factory, 1, picked("DB-9M"), line(MARK), status=status)
    assert run(factory, apply=True).plans == [] and stored(factory, kit) == kit


def test_partly_issued_and_marks_only_kits_are_reported_not_touched(factory):  # noqa: F811
    partly = put(factory, 1, line("DB-9M", "20", issued=Decimal("10"), off_book=True), line(MARK),
                 status=FulfillmentStatus.PARTLY_ISSUED, kb_quantity=2, pieces_issued=1)
    only = put(factory, 2, line(MARK))
    ready = put(factory, 3, picked("DB-9M"), line(MARK), status=FulfillmentStatus.READY)
    result = run(factory, apply=True)
    assert [(plan.kb, bool(plan.skipped)) for plan in result.plans] == [("КБ1", True), ("КБ2", True), ("КБ3", False)]
    assert "отмените её" in result.plans[1].skipped
    assert stored(factory, partly) == partly and stored(factory, only) == only
    assert (stored(factory, ready).status, len(stored(factory, ready).lines)) == (FulfillmentStatus.READY, 1)
    assert "не тронуто комплектов: 2" in cleanup.format_result(result, apply=True)


def test_a_mark_with_a_grn_in_the_specification_of_its_kb_stays(factory):  # noqa: F811
    bound = KitComponent(article=MARK, type="Др", name=MARK, lot=KitLot(None, "ЦАР", "FRX.26.0000009"))
    card = replace(kitset("820К.1", 2), assemblies=(
        KitAssembly("КБ1", "Жгут", Decimal("10"), (bound,)), KitAssembly("КБ2", "Жгут", Decimal("10"), (replace(bound, lot=None),)),
    ))
    with SqlAlchemyTechcardsUnitOfWork(factory().session_factory) as uow:
        uow.kitsets.save(card)
        uow.commit()
    for number in (1, 2):
        put(factory, number, line("DB-9M"), line(MARK))
    manual = put(factory, 3, line("DB-9M"), line(MARK), purpose="Для стенда")  # no project and КБ: not a kit
    assert [plan.kb for plan in run(factory, apply=True).plans] == ["КБ2"]
    assert len(stored(factory, manual).lines) == 2


def test_an_unknown_run_is_named_and_writes_nothing(factory):  # noqa: F811
    result = run(factory, apply=True, undo=uuid4())
    assert not result.applied and "в журнале нет" in result.error
