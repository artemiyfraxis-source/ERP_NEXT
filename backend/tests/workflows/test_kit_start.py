"""Когда КБ уходит в цех (доска набора): самое раннее плановое начало среди живых заданий КБ, номер задания и
исполнитель; отменённые и выполненные задания не считаются."""

from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production.application import LaunchProductionCommand, launch_production
from app.modules.production.domain import PlanResult, ProductionOperation, ProductionStatus, ProductionTask
from app.modules.production.infrastructure import SqlAlchemyProductionReadUnitOfWork, SqlAlchemyProductionUnitOfWork
from app.shared.persistence import create_schema
from app.workflows.kit_start import earliest_starts, kit_starts, kit_starts_many, task_start
from tests.factories import Actor

NOW = datetime(2026, 12, 8, 9, 0)
MASTER = Actor(name="Мастер", department="Производство")
ANNA, BORIS = uuid4(), uuid4()


def _operation(position: int) -> ProductionOperation:
    return ProductionOperation.create(
        position=position, code=f"OP-{position:02d}", stage="Сборка", description="",
        seconds_per_unit=Decimal("10"), setup_seconds=Decimal("0"), quantity=5,
    )


def _task(number: str, item: str, *plan: tuple[int, datetime, object], status=ProductionStatus.RUNNING) -> ProductionTask:
    operations = tuple(_operation(position) for position in range(1, 3))
    task = ProductionTask.create(
        number=number, source_idempotency_key=number, source_fingerprint="fp", project="180К.11", item=item,
        name="Жгут", quantity=5, fulfillment_request_id=None, deadline=date(2026, 12, 20), launched_by="Мастер",
        operations=operations, created_at=NOW,
    )
    for index, start, operator in plan:
        task = task.assign(task.operations[index].id, (operator,), PlanResult(start, start.replace(hour=17), ()), "Мастер")
    return replace(task, status=status)


def test_task_start_is_the_earliest_planned_share_and_its_executor():
    task = _task("ПЗ-1", "КБ1", (0, datetime(2026, 12, 10, 8), ANNA), (1, datetime(2026, 12, 9, 8), BORIS))
    assert task_start(task) == (datetime(2026, 12, 9, 8), BORIS)
    assert task_start(_task("ПЗ-2", "КБ1")) is None


def test_earliest_start_among_several_live_tasks_of_a_kb():
    late = _task("ПЗ-1", "КБ1", (0, datetime(2026, 12, 12, 8), ANNA))
    early = _task("ПЗ-2", "кб1", (0, datetime(2026, 12, 9, 8), BORIS))
    unplanned = _task("ПЗ-3", "КБ1")
    other = _task("ПЗ-4", "КБ2", (0, datetime(2026, 12, 15, 8), ANNA))

    result = earliest_starts([late, unplanned, early, other], {ANNA: "Анна", BORIS: "Борис"})

    assert set(result) == {"180К.11|КБ1", "180К.11|КБ2"}
    first = result["180К.11|КБ1"]
    assert (first.planned_start, first.task_number, first.task_id) == (datetime(2026, 12, 9, 8), "ПЗ-2", early.id)
    assert (first.executor_id, first.executor_name, first.item_index) == (BORIS, "Борис", "КБ1")
    assert result["180К.11|КБ2"].executor_name == "Анна"


def test_cancelled_and_closed_tasks_are_skipped():
    cancelled = _task("ПЗ-1", "КБ1", (0, datetime(2026, 12, 9, 8), ANNA), status=ProductionStatus.CANCELLED)
    done = _task("ПЗ-2", "КБ1", (0, datetime(2026, 12, 8, 8), ANNA), status=ProductionStatus.DONE)
    live = _task("ПЗ-3", "КБ1", (0, datetime(2026, 12, 11, 8), BORIS))
    only_cancelled = _task("ПЗ-4", "КБ2", (0, datetime(2026, 12, 9, 8), ANNA), status=ProductionStatus.CANCELLED)

    result = earliest_starts([cancelled, done, live, only_cancelled], {})

    assert list(result) == ["180К.11|КБ1"]
    assert (result["180К.11|КБ1"].task_number, result["180К.11|КБ1"].executor_name) == ("ПЗ-3", "")


def test_kb_with_live_tasks_but_no_plan_has_no_start():
    result = earliest_starts([_task("ПЗ-1", "КБ1"), _task("ПЗ-2", "КБ1")], {})
    start = result["180К.11|КБ1"]
    assert (start.planned_start, start.task_number, start.executor_id) == (None, "ПЗ-1", None)


@pytest.fixture()
def sessions():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    engine.dispose()


def _user(sessions, name: str):
    user_id = uuid4()
    with sessions() as session:
        session.add(IdentityUserRow(
            id=user_id, login=f"u{user_id.hex[:8]}", email=f"{user_id.hex[:8]}@example.test", name=name,
            department="Монтаж", role="staff", site="ЦАР", active=True, access_level="foreman",
            shop_worker=True, site_master=False,
        ))
        session.commit()
    return user_id


def _launch(sessions, item: str, key: str, start: datetime | None, operator=None, *, cancel=False, project="180К.11"):
    task = launch_production(LaunchProductionCommand(
        idempotency_key=key, project=project, item=item, name="Жгут", quantity=5,
        fulfillment_request_id=None, deadline=date(2026, 12, 20), operations=(_operation(1),), actor=MASTER, now=NOW,
    ), SqlAlchemyProductionUnitOfWork(sessions))
    if start is None and not cancel:
        return task
    with SqlAlchemyProductionUnitOfWork(sessions) as uow:
        task = uow.production.get(task.id)
        if start is not None:
            task = task.assign(task.operations[0].id, (operator,), PlanResult(start, start.replace(hour=17), ()), "Мастер")
        if cancel:
            task = task.set_cancelled(True)
        uow.production.add(task)
        uow.commit()
    return task


def test_kit_starts_reads_one_project_with_executor_names(sessions):
    anna, boris = _user(sessions, "Анна Монтажник"), _user(sessions, "Борис Монтажник")
    _launch(sessions, "КБ1", "a", datetime(2026, 12, 11, 8), anna)
    early = _launch(sessions, "КБ1", "b", datetime(2026, 12, 10, 8), boris)
    _launch(sessions, "КБ1", "c", datetime(2026, 12, 9, 8), anna, cancel=True)
    _launch(sessions, "КБ2", "d", None)

    result = kit_starts(lambda: SqlAlchemyProductionReadUnitOfWork(sessions), "180К.11")

    first = result["180К.11|КБ1"]
    assert (first.planned_start, first.task_id, first.task_number) == (datetime(2026, 12, 10, 8), early.id, early.number)
    assert (first.executor_id, first.executor_name) == (boris, "Борис Монтажник")
    assert result["180К.11|КБ2"].planned_start is None
    assert kit_starts(lambda: SqlAlchemyProductionReadUnitOfWork(sessions), "999К.1") == {}
    assert kit_starts(None, "180К.11") == {}


def test_kit_starts_many_reads_every_project_in_one_go_with_names_in_one_query(sessions):
    anna, boris = _user(sessions, "Анна Монтажник"), _user(sessions, "Борис Монтажник")
    _launch(sessions, "КБ1", "a", datetime(2026, 12, 11, 8), anna)
    _launch(sessions, "КБ3", "b", datetime(2026, 12, 10, 8), boris, project="900К.1")
    opened = []

    def factory():
        opened.append(1)
        return SqlAlchemyProductionReadUnitOfWork(sessions)

    result = kit_starts_many(factory, ["180К.11", "900К.1", "999К.1", ""])

    assert len(opened) == 1
    assert (result["180К.11|КБ1"].executor_name, result["900К.1|КБ3"].executor_name) == ("Анна Монтажник", "Борис Монтажник")
    assert kit_starts_many(factory, []) == {} and len(opened) == 1
