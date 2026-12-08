"""«Вернуть на склад» против производства (владелец 08.12.2026): вернуть можно только то, что цех ещё не отчитал и не держит
в идущей сессии; читатель `kit_consumed` работает в транзакции возврата."""

from decimal import Decimal

import pytest

from app.modules.fulfillment.application import ReturnDisposition, ReturnToStockCommand, return_to_stock
from app.modules.fulfillment.domain import FulfillmentStatus, FulfillmentValidationError
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentUnitOfWork
from app.modules.production.execution import StartWorkCommand, SubmitWorkCommand, start_work, submit_work
from app.modules.production.traceability import MaterialInput
from app.workflows.kit_consumed import production_line_use
from tests.factories import Actor
from tests.production.test_materials_finished_goods import _set_kit, stage_three_setup

STORE = Actor(name="Кладовщик", department="Склад")


def _defect_back(fulfillment, request_id, line_id, quantity: str, now):
    with fulfillment() as uow:
        version = uow.fulfillment.get(request_id).version
    return return_to_stock(ReturnToStockCommand(
        request_id=request_id, expected_version=version, actor=STORE, now=now,
        lines=(ReturnDisposition(line_id, Decimal("0"), Decimal(quantity), Decimal("0")),),
    ), fulfillment())


def test_held_and_consumed_material_is_not_returnable():
    engine, sessions, factory, _master, operator, task, line_id, now = stage_three_setup(fulfillment=True)  # 10 м issued
    request_id = task.fulfillment_request_id
    _set_kit(sessions, request_id, line_id, status=FulfillmentStatus.DONE)
    fulfillment = lambda: SqlAlchemyFulfillmentUnitOfWork(sessions, line_use_factory=production_line_use)  # noqa: E731

    work = start_work(StartWorkCommand(
        task_id=task.id, operation_id=task.operations[0].id, box_numbers=(), actor=operator, now=now,
        materials=(MaterialInput(line_id, Decimal("8")),),
    ), factory())
    with fulfillment() as uow:
        assert uow.line_use.used([line_id]) == {line_id: Decimal("8")}  # held by the running session
    with pytest.raises(FulfillmentValidationError, match="не больше 2 м: остальное цех уже израсходовал"):
        _defect_back(fulfillment, request_id, line_id, "5", now)
    returned = _defect_back(fulfillment, request_id, line_id, "2", now)
    assert returned.lines[0].defective_returned == Decimal("2")

    submit_work(SubmitWorkCommand(
        session_id=work.id, actor=operator, now=now, good_quantity=Decimal("8"), defect_quantity=Decimal("0"),
    ), factory())
    with fulfillment() as uow:
        assert uow.line_use.used([line_id]) == {line_id: Decimal("8")}  # consumed now, no longer held
    with factory() as uow:
        assert uow.materials.source(request_id, line_id).available == Decimal("0")
    with pytest.raises(FulfillmentValidationError, match="не больше 0 м"):
        _defect_back(fulfillment, request_id, line_id, "1", now)
    engine.dispose()


def test_a_line_production_never_touched_reads_as_unused():
    engine, sessions, _factory, _master, _operator, task, line_id, now = stage_three_setup(fulfillment=True)
    _set_kit(sessions, task.fulfillment_request_id, line_id, status=FulfillmentStatus.DONE)
    fulfillment = lambda: SqlAlchemyFulfillmentUnitOfWork(sessions, line_use_factory=production_line_use)  # noqa: E731
    with fulfillment() as uow:
        assert uow.line_use.used([line_id]) == {}
    after = _defect_back(fulfillment, task.fulfillment_request_id, line_id, "10", now)
    assert after.lines[0].defective_returned == Decimal("10")
    engine.dispose()


def test_the_app_wires_the_reader_into_every_fulfillment_unit_of_work():
    from sqlalchemy import create_engine

    from app.database import build_fulfillment_uow_factory

    engine = create_engine("sqlite+pysqlite:///:memory:")
    assert build_fulfillment_uow_factory(engine)().line_use_factory is production_line_use
    engine.dispose()


def test_production_reads_a_line_fresh_under_its_lock_after_a_concurrent_return():
    """Review 08.12 (PostgreSQL lock order): production's transaction may have loaded a line before «Вернуть на склад»
    committed on it; `source()` must read the locked row anew, not the identity map's copy."""
    from sqlalchemy import update

    from app.modules.fulfillment.infrastructure import FulfillmentLineRow
    from app.modules.production.infrastructure import SqlAlchemyMaterialRepository

    engine, sessions, _factory, _master, _operator, task, line_id, _now = stage_three_setup(fulfillment=True)  # 10 м
    request_id = task.fulfillment_request_id
    production = sessions()
    materials = SqlAlchemyMaterialRepository(production)
    assert materials.source(request_id, line_id).available == Decimal("10")
    # the transaction keeps the loaded line (as any object it still references), so the identity map holds the old copy
    kept = production.get(FulfillmentLineRow, line_id)
    with sessions() as other:  # a «Вернуть на склад» committing meanwhile
        other.execute(update(FulfillmentLineRow).where(FulfillmentLineRow.id == line_id).values(returned_good=Decimal("4")))
        other.commit()
    assert materials.source(request_id, line_id).available == Decimal("6")
    assert materials.list_sources(request_id)[0].available == Decimal("6")
    assert kept.returned_good == Decimal("4")
    production.close()
    engine.dispose()


def test_the_legacy_settle_of_an_issued_kit_has_the_same_cap_as_return_to_stock():
    """Until the bulk close, a legacy «КБ Выдана» is settled the old way («Комплект вернулся…» → «Разнести…»); what
    production holds cannot come back there either (review 08.12)."""
    from app.modules.fulfillment.application import CompleteReturnCommand, MarkReturnedCommand, complete_return, mark_returned

    engine, sessions, factory, _master, operator, task, line_id, now = stage_three_setup(fulfillment=True)  # 10 м issued
    request_id = task.fulfillment_request_id
    _set_kit(sessions, request_id, line_id, status=FulfillmentStatus.ISSUED)
    fulfillment = lambda: SqlAlchemyFulfillmentUnitOfWork(sessions, line_use_factory=production_line_use)  # noqa: E731
    start_work(StartWorkCommand(
        task_id=task.id, operation_id=task.operations[0].id, box_numbers=(), actor=operator, now=now,
        materials=(MaterialInput(line_id, Decimal("8")),),
    ), factory())
    with fulfillment() as uow:
        version = uow.fulfillment.get(request_id).version
    back = mark_returned(MarkReturnedCommand(
        request_id=request_id, expected_version=version, actor=STORE, now=now, return_location="Стеллаж возврата",
    ), fulfillment())
    with pytest.raises(FulfillmentValidationError, match="не больше 2 м"):
        complete_return(CompleteReturnCommand(
            request_id=request_id, expected_version=back.version, actor=STORE, now=now,
            lines=(ReturnDisposition(line_id, Decimal("0"), Decimal("3"), Decimal("0")),),
        ), fulfillment())
    done = complete_return(CompleteReturnCommand(
        request_id=request_id, expected_version=back.version, actor=STORE, now=now,
        lines=(ReturnDisposition(line_id, Decimal("0"), Decimal("2"), Decimal("0")),),
    ), fulfillment())
    assert done.status is FulfillmentStatus.DONE and done.lines[0].defective_returned == Decimal("2")
    engine.dispose()
