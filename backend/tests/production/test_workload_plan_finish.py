"""«Сроки проектов»: конец плана проекта рядом с прогнозом «Загрузки»; нераспределённая работа не прогнозируется на сегодня
(PROD-10)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

from app.modules.production.domain import ProductionStatus
from app.workflows.project_deadlines_api import NO_FORECAST, forecast_of, planned_finish, unassigned_pf


def _op(finish: datetime | None = None, people: int = 0):
    return SimpleNamespace(id=uuid4(), planned_finish=finish, operator_ids=tuple(range(people)))


def _task(project: str, *operations, status=ProductionStatus.RUNNING, handed_to=""):
    return SimpleNamespace(project=project, operations=operations, status=status, handed_to=handed_to,
                           required_units=lambda _id: Decimal(10))


def test_planned_finish_is_the_latest_window_of_running_tasks_per_project():
    tasks = [
        _task("999К.2", _op(datetime(2026, 12, 21, 16, 0), 1), _op(datetime(2026, 12, 29, 12, 0), 1)),
        _task("999К.2", _op(datetime(2026, 12, 23, 9, 0), 1)),
        _task("999К.3", _op(None)),
        _task("999К.4", _op(datetime(2027, 1, 20, 9, 0), 1), status=ProductionStatus.CANCELLED),
    ]
    assert planned_finish(tasks) == {"999К.2": date(2026, 12, 29)}


def test_unassigned_counts_pf_and_not_operations():
    tasks = [
        _task("708К.2", _op(), _op()),  # две свободные операции одной ПФ — одна ПФ
        _task("708К.2", _op(), _op(None, 1)),
        _task("708К.2", _op(None, 1)),  # распределена
        _task("708К.2", _op(), handed_to="ЖУК"),  # отдана площадке
    ]
    assert unassigned_pf(tasks, {}, set()) == {"708К.2": 2}


def test_unassigned_work_never_forecasts_today():
    row = {"status": "в срок", "ready": "2026-12-17", "unknown_operations": 0}
    assert forecast_of(row, no_etk=False, stage="В работе", unassigned=2) == (NO_FORECAST, None, "не распределено 2 ПФ")
    assert forecast_of(row, no_etk=False, stage="В работе") == ("в срок", "2026-12-17", "")
