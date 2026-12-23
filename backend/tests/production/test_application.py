from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID

import pytest

from app.modules.production.application import (
    Absence,
    AssignProductionCommand,
    LaunchProductionCommand,
    Operator,
    SetProductionCancelledCommand,
    assign_production,
    launch_production,
    set_production_cancelled,
)
from app.modules.production.domain import ProductionOperation, ProductionStatus, ProductionValidationError
from tests.factories import Actor


OPERATOR = UUID("10000000-0000-0000-0000-000000000001")


class ProductionRepo:
    def __init__(self):
        self.items = {}
        self.sequence = 0
        self.seqs = {}

    def get(self, task_id): return self.items.get(task_id)
    def lock_projects(self, task_ids=(), *, projects=(), planned_since=None): pass
    def by_idempotency_key(self, key): return next((item for item in self.items.values() if item.source_idempotency_key == key), None)
    def list(self, limit=200, after_id=None): return list(self.items.values())[:limit]
    def reserve_number(self):
        self.sequence += 1
        return f"ПЗ-{self.sequence:04d}"
    def last_launch_seqs(self, techcard_ids):
        return {key: value for key, value in self.seqs.items() if key in set(techcard_ids)}
    def add(self, task, launch_seq=None):
        if task.id not in self.items and launch_seq is not None:
            self.seqs[task.techcard_id] = max(self.seqs.get(task.techcard_id, 0), launch_seq)
        self.items[task.id] = task
    def for_project(self, project): return [item for item in self.items.values() if item.project == project]
    def worked(self, task_ids): return set()
    def marks_issued(self, task_ids): return set()
    def mark_events(self, task_ids): return []
    def lock(self, task_id): pass


class Operators:
    def __init__(self): self.items = {OPERATOR: Operator(OPERATOR, "Оператор", "ЦАР", True, shop_worker=True)}
    def get(self, operator_id): return self.items.get(operator_id)
    def list(self): return list(self.items.values())


class Calendar:
    def holidays(self): return frozenset({date(2026, 9, 23)})
    def absences(self): return [Absence(UUID("60000000-0000-0000-0000-000000000001"), OPERATOR, date(2026, 9, 24), date(2026, 9, 24), "Отпуск")]
    def replace(self, holidays, absences): pass


class Audit:
    def __init__(self): self.items = []
    def add(self, item): self.items.append(item)


class Serials:
    """Изделия заданий и заводские номера, выданные при запуске (01.12.2026), — без БД."""
    def __init__(self): self.tasks, self.numbers = {}, {}
    def ensure_task(self, task_id, task_number, quantity):
        changed = task_id not in self.tasks
        self.tasks[task_id] = (task_number, quantity)
        return changed
    def stored_ranges(self, task_ids):
        return {task_id: (min(k for k, _n in rows.values()), max(k for k, _n in rows.values()), designation)
                for task_id, (designation, rows) in self.numbers.items() if task_id in set(task_ids)}
    def archive_last_serial(self, project, designation): return 0
    def assign_factory_numbers(self, task_id, designation, numbers):
        if task_id in self.numbers:
            return []
        self.numbers[task_id] = (designation, dict(numbers))
        return [SimpleNamespace(position=p, item_serial=k, factory_number=n) for p, (k, n) in sorted(numbers.items())]
    def list_for_task(self, task_id):
        number, quantity = self.tasks[task_id]
        rows = self.numbers.get(task_id, (None, {}))[1]
        return [SimpleNamespace(position=p, serial_number=f"{number}-{p:04d}", item_serial=rows.get(p, (None, None))[0],
                                factory_number=rows.get(p, (None, None))[1]) for p in range(1, quantity + 1)]


class Skills:
    def __init__(self): self.rows = []
    def list(self): return list(self.rows)


class Uow:
    def __init__(self):
        self.skills = Skills()
        self.production = ProductionRepo()
        self.operators = Operators()
        self.calendar = Calendar()
        self.audit = Audit()
        self.serials = Serials()
        self.commits = 0
    def __enter__(self): return self
    def __exit__(self, exc_type, exc, tb): return False
    def commit(self): self.commits += 1


def route(quantity=10):
    return (ProductionOperation.create(
        position=1, code="OP-01", stage="Разделка", description="",
        seconds_per_unit=Decimal("60"), setup_seconds=Decimal("120"), quantity=quantity,
    ),)


def launch(uow, actor, now, key="task-1"):
    return launch_production(LaunchProductionCommand(
        idempotency_key=key, project="591K.3", item="591K.3.КБ1", name="Жгут",
        quantity=10, fulfillment_request_id=None, deadline=date(2026, 10, 1),
        operations=route(), actor=actor, now=now,
    ), uow)


def test_launch_is_idempotent_and_route_snapshot_is_not_rebuilt():
    uow = Uow(); actor = Actor(name="Мастер", department="Производство")
    created = launch(uow, actor, datetime(2026, 9, 22, 8, 0))
    retry = launch(uow, actor, datetime(2026, 9, 22, 8, 0))

    assert retry == created
    assert created.number == "ПЗ-0001"
    assert uow.commits == 1
    assert [event.event_type for event in uow.audit.items] == ["production.launched", "production.factory_numbers_issued"]
    with pytest.raises(ProductionValidationError, match="другого задания"):
        launch_production(
            LaunchProductionCommand(
                idempotency_key="task-1", project="591K.3", item="Другое", name="",
                quantity=10, fulfillment_request_id=None, deadline=None,
                operations=route(), actor=actor, now=datetime(2026, 9, 22, 8, 0),
            ), uow,
        )


@pytest.mark.parametrize(("operator", "installer"), [
    (Operator(OPERATOR, "Монтажник", "ЦАР", True, shop_worker=True), True),
    # Флаг решает, а не площадка или отдел: монтажник без площадки и не из «Монтажа» — всё равно монтажник.
    (Operator(OPERATOR, "Монтажник", "", True, "Офис", shop_worker=True), True),
    (Operator(OPERATOR, "Мастер", "ЦАР", True, "Монтаж", site_master=True), False),
    (Operator(OPERATOR, "Сотрудник без флага", "ЦАР", True, "Монтаж"), False),
    (Operator(OPERATOR, "Уволенный", "ЦАР", False, shop_worker=True), False),
    # Владелец 29.10: «ЖУК — планировать как ЦАР» — монтажник ЖУК тоже монтажник (до того, с 30.09, — нет).
    (Operator(OPERATOR, "Монтажник ЖУК", "ЖУК", True, shop_worker=True), True),
])
def test_installer_is_an_active_shop_worker_of_any_site(operator, installer):
    assert operator.installer is installer


def test_assignment_refuses_a_person_without_the_shop_flag():
    uow = Uow(); actor = Actor(name="Мастер", department="Производство")
    uow.operators.items[OPERATOR] = Operator(OPERATOR, "Оператор", "ЦАР", True, "Монтаж")
    created = launch(uow, actor, datetime(2026, 9, 22, 16, 0))

    with pytest.raises(ProductionValidationError, match="Оператор не монтажник"):
        assign_production(AssignProductionCommand(
            task_id=created.id, expected_version=created.version,
            operation_id=created.operations[0].id, operator_ids=(OPERATOR,),
            requested_start=None, actor=actor, now=datetime(2026, 9, 22, 16, 0),
        ), uow)


def test_assignment_uses_calendar_and_cancel_keeps_history():
    uow = Uow(); actor = Actor(name="Мастер", department="Производство")
    created = launch(uow, actor, datetime(2026, 9, 22, 16, 0))
    assigned, plan = assign_production(AssignProductionCommand(
        task_id=created.id, expected_version=created.version,
        operation_id=created.operations[0].id, operator_ids=(OPERATOR,),
        requested_start=None, actor=actor, now=datetime(2026, 9, 22, 16, 0),
    ), uow)
    cancelled = set_production_cancelled(SetProductionCancelledCommand(
        assigned.id, assigned.version, True, actor, datetime(2026, 9, 22, 16, 1),
    ), uow)

    assert plan.start == datetime(2026, 9, 22, 16, 0)
    assert plan.finish == datetime(2026, 9, 22, 16, 14)
    assert assigned.operations[0].operator_ids == (OPERATOR,)
    assert cancelled.status is ProductionStatus.CANCELLED
    assert cancelled.operations == assigned.operations
    with pytest.raises(ProductionValidationError, match="отменено"):
        assign_production(AssignProductionCommand(
            task_id=cancelled.id, expected_version=cancelled.version,
            operation_id=cancelled.operations[0].id, operator_ids=(OPERATOR,),
            requested_start=None, actor=actor, now=datetime(2026, 9, 22, 16, 2),
        ), uow)


def test_requested_start_with_a_zone_is_planned_by_the_shop_clock():
    """Смотрящий в Нью-Йорке вводит 04:00 (UTC−5) — это 10:00 по цеху (смена уже идёт): старт не сдвигается на начало
    смены по его часам, результат тот же, что у наивного «10:00» и у «09:00 UTC»."""
    def plan_for(requested):
        uow = Uow(); actor = Actor(name="Мастер", department="Производство")
        created = launch(uow, actor, datetime(2026, 12, 10, 7, 0))
        _, plan = assign_production(AssignProductionCommand(
            task_id=created.id, expected_version=created.version,
            operation_id=created.operations[0].id, operator_ids=(OPERATOR,),
            requested_start=requested, actor=actor, now=datetime(2026, 12, 10, 7, 0),
        ), uow)
        return plan.start, plan.finish

    naive = plan_for(datetime(2026, 12, 10, 10, 0))
    new_york = plan_for(datetime(2026, 12, 10, 4, 0, tzinfo=timezone(timedelta(hours=-5))))
    utc = plan_for(datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc))
    assert naive == new_york == utc
    assert naive[0] == datetime(2026, 12, 10, 10, 0)
