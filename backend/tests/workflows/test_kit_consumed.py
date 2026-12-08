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
