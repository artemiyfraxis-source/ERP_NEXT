"""«Сроки проектов»: конец плана проекта рядом с прогнозом «Загрузки»; нераспределённая работа не прогнозируется на сегодня
(PROD-10)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

from app.modules.production.domain import ProductionStatus
from app.workflows.project_deadlines_api import NO_FORECAST, finish_of, planned_finish, unassigned_pf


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


WEEK = frozenset({0, 1, 2, 3, 4})
TODAY = date(2026, 12, 17)  # четверг


def _finish(ready, plan_end, due, unassigned=0, state="в срок"):
    return finish_of(state, ready, "", plan_end, due, unassigned, TODAY, frozenset(), WEEK)


def test_unassigned_work_never_forecasts_today():
    state, ready, why, slack, bound, _basis = _finish("2026-12-17", None, date(2027, 1, 11), unassigned=2)
    assert (state, ready, why, slack, bound) == (NO_FORECAST, None, "не распределено 2 ПФ", None, False)


def test_overdue_project_with_unassigned_pf_stays_late_with_a_lower_bound():
    state, ready, why, slack, bound, _basis = _finish("2026-12-17", None, date(2026, 12, 10), unassigned=44)
    assert (state, ready, slack, bound) == ("не успевает", "2026-12-17", -5, True)
    assert why == "ещё не распределено 44 ПФ"


def test_unassigned_bound_is_never_earlier_than_today():
    # Срок прошёл, дат нет вовсе (нет строки «Загрузки», плана нет): не раньше сегодня — «не успевает».
    state, ready, _why, slack, bound, basis = _finish(None, None, date(2026, 12, 10), unassigned=3)
    assert (state, ready, slack, bound, basis) == ("не успевает", "2026-12-17", -5, True, "прогноз")
    # Единственная дата — уже прошедший конец плана: граница всё равно сегодня.
    state, ready, _why, slack, bound, basis = _finish(None, date(2026, 12, 9), date(2026, 12, 10), unassigned=3)
    assert (state, ready, slack, bound, basis) == ("не успевает", "2026-12-17", -5, True, "прогноз")
    # План позже сегодня и прогноза — он и основа.
    assert _finish("2026-12-18", date(2026, 12, 24), date(2026, 12, 21), unassigned=1)[5] == "план"


def test_unassigned_with_the_deadline_ahead_and_no_dates_stays_without_forecast():
    state, ready, why, slack, bound, _basis = _finish(None, None, date(2027, 1, 11), unassigned=3)
    assert (state, ready, why, slack, bound) == (NO_FORECAST, None, "не распределено 3 ПФ", None, False)


def test_plan_ending_after_the_deadline_is_not_in_time():
    state, ready, _why, slack, bound, basis = _finish("2026-12-24", date(2026, 12, 30), date(2026, 12, 28))
    assert (state, ready, slack, bound, basis) == ("не успевает", "2026-12-24", -2, False, "план")
    assert _finish("2026-12-24", date(2026, 12, 25), date(2027, 1, 20))[0] == "в срок"
    assert _finish("2026-12-24", None, date(2027, 1, 20))[5] == "прогноз"


def test_planned_finish_ignores_finished_operations():
    done, open_ = _op(datetime(2026, 12, 30, 9, 0), 1), _op(datetime(2026, 12, 22, 9, 0), 1)
    tasks = [_task("999К.2", done, open_)]
    assert planned_finish(tasks, {done.id: Decimal(10)}) == {"999К.2": date(2026, 12, 22)}
    assert planned_finish(tasks, {done.id: Decimal(10), open_.id: Decimal(10)}) == {}


def test_overdue_unfinished_project_without_any_date_is_late_from_today_and_keeps_its_reason():
    state, ready, why, slack, bound, basis = finish_of(
        "нет прогноза", None, "ЭТК не выдана — часов работы нет", None, date(2026, 12, 10), 0, TODAY, frozenset(), WEEK)
    assert (state, ready, why, slack, bound, basis) == ("не успевает", None, "ЭТК не выдана — часов работы нет", -5, False, "прогноз")


def test_deadline_ahead_and_no_date_stays_without_forecast():
    state, ready, why, slack, _bound, _basis = finish_of(
        "нет прогноза", None, "ЭТК не выдана — часов работы нет", None, date(2027, 1, 11), 0, TODAY, frozenset(), WEEK)
    assert (state, ready, slack, why) == ("нет прогноза", None, None, "ЭТК не выдана — часов работы нет")
    assert finish_of("нет прогноза", None, "x", None, None, 0, TODAY, frozenset(), WEEK)[0] == "нет прогноза"
