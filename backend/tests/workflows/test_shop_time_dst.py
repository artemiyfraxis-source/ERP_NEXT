"""Летнее время цеха (Берлин): 28.03.2027 длится 23 часа, 31.10.2027 — 25. Длительности идут по UTC, сутки — от полуночи
до полуночи цеха, смена — по часам цеха того дня. Значения из PostgreSQL приходят в поясе цеха (тот же объект ZoneInfo),
поэтому вычитание «по стене» здесь и было бы ошибкой на час."""

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from app.modules.production.api import _period
from app.modules.production.baseline import BaselineLine, TaskFact, deviation
from app.modules.production.domain import ProductionStatus, WorkShift
from app.modules.production.downtime import Downtime, DowntimeReason
from app.modules.production.downtime_api import _result as downtime_result
from app.modules.production.today import day_bounds
from app.modules.production.traceability import WorkSession, WorkStatus
from app.modules.production.workload import in_shift
from app.shared.clock import SHOP_TZ, as_utc, shop_midnight
from app.workflows.worktime import WorkSpan, worked_by_day

SPRING, AUTUMN = date(2027, 3, 28), date(2027, 10, 31)
HOUR = 3600
EVERY_DAY = WorkShift(weekdays=(0, 1, 2, 3, 4, 5, 6))   # оба дня перевода — воскресенья


def shop(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), SHOP_TZ)


@pytest.mark.parametrize("day,hours", [(SPRING, 23), (AUTUMN, 25)])
def test_worktime_splits_a_session_by_shop_days_of_23_and_25_hours(day, hours):
    before, after = day - timedelta(days=1), day + timedelta(days=1)
    begin, end = as_utc(shop(before, 22)), as_utc(shop(after, 2))     # 22:00 накануне → 02:00 после
    length = (end - begin).total_seconds()
    assert length == (hours + 4) * HOUR
    worked = worked_by_day([WorkSpan(begin, end, length)], before.replace(day=1), after + timedelta(days=1))
    assert worked == {before: 2 * HOUR, day: hours * HOUR, after: 2 * HOUR}


@pytest.mark.parametrize("day,hours", [(SPRING, 23), (AUTUMN, 25)])
def test_a_downtime_over_the_whole_switch_day_counts_its_real_hours(day, hours):
    item = Downtime(
        id=uuid4(), task_id=uuid4(), operation_id=None, operator_id=None, operator_name="",
        reason=DowntimeReason.NO_MATERIAL, comment="", started_at=shop_midnight(day), started_by_id=uuid4(),
        started_by_name="Мастер", project="П3-0007", task_number="ПЗ-0001", item="КБ1",
        ended_at=shop_midnight(day + timedelta(days=1)), ended_by_id=uuid4(), ended_by_name="Мастер",
    )
    since, until = _period(day, day)
    assert item.seconds_within(since, until, now=shop(day + timedelta(days=2), 12)) == hours * HOUR
    assert downtime_result(item, shop(day + timedelta(days=2), 12))["seconds"] == hours * HOUR
    # Открытый простой с 01:30 до 03:30 по часам цеха: весной это час, осенью — три.
    open_item = Downtime(
        id=uuid4(), task_id=uuid4(), operation_id=None, operator_id=None, operator_name="",
        reason=DowntimeReason.NO_MATERIAL, comment="", started_at=shop(day, 1, 30), started_by_id=uuid4(),
        started_by_name="Мастер", project="П3-0007", task_number="ПЗ-0001", item="КБ1",
    )
    assert downtime_result(open_item, shop(day, 3, 30))["seconds"] == (1 if hours == 23 else 3) * HOUR


@pytest.mark.parametrize("day,hours", [(SPRING, 23), (AUTUMN, 25)])
def test_the_plan_and_the_shop_board_bound_a_day_by_shop_midnights(day, hours):
    for start, end in (_period(day, day), day_bounds(day, shop(day, 12))):
        assert (start, end) == (shop_midnight(day), shop_midnight(day + timedelta(days=1)))
        assert as_utc(end) - as_utc(start) == timedelta(hours=hours)
    start, end = _period(day - timedelta(days=1), day + timedelta(days=1))
    assert as_utc(end) - as_utc(start) == timedelta(hours=48 + hours)


@pytest.mark.parametrize("utc_hour,minute,inside", [(7, 30, True), (6, 59, False), (15, 29, True), (15, 30, False)])
def test_the_shift_is_read_on_the_shop_clock_of_the_switch_day(utc_hour, minute, inside):
    # 28.03 после перевода UTC+2: смена 09:00–17:30 — это 07:00–15:30 UTC (при постоянном +1 было бы 08:00–16:30).
    assert in_shift(datetime(2027, 3, 28, utc_hour, minute, tzinfo=UTC), EVERY_DAY, frozenset()) is inside
    # 31.10 после перевода UTC+1: 09:00–17:30 — это 08:00–16:30 UTC.
    later = datetime(2027, 10, 31, utc_hour, minute, tzinfo=UTC) + timedelta(hours=1)
    assert in_shift(later, EVERY_DAY, frozenset()) is inside


def test_a_running_work_session_and_a_plan_delay_count_real_time_over_the_switch():
    started = shop(SPRING, 1, 30)                      # 01:30 зимнего, 00:30 UTC
    now = shop(SPRING, 3, 30)                          # 03:30 летнего, 01:30 UTC
    session = WorkSession(uuid4(), uuid4(), uuid4(), uuid4(), started, WorkStatus.ACTIVE)
    assert session.running_seconds(now) == HOUR
    paused = session.pause(shop(SPRING, 1, 45))
    assert paused.resume(shop(SPRING, 3, 15)).pause_seconds == 30 * 60
    line = BaselineLine(uuid4(), "ПЗ-0001", "591К.3", "591К.3.КБ1", started, shop(SPRING, 18), 10)
    late = deviation(line, TaskFact(ProductionStatus.RUNNING, now, None, Decimal(0)), now)
    assert late.start_delay == timedelta(hours=1)


@pytest.mark.parametrize("sent,wall", [
    ("2026-12-23T10:00+01:00", datetime(2026, 12, 23, 10, 0)),    # экран цеха зимой
    ("2026-12-23T09:00Z", datetime(2026, 12, 23, 10, 0)),          # тот же момент в UTC
    ("2026-12-23T12:00+03:00", datetime(2026, 12, 23, 10, 0)),     # смотрящий восточнее
    ("2027-03-28T01:30+01:00", datetime(2027, 3, 28, 1, 30)),      # до перевода на летнее
    ("2027-03-28T03:30+02:00", datetime(2027, 3, 28, 3, 30)),      # после: час 02:00–03:00 пропущен
    ("2027-10-31T02:30+02:00", datetime(2027, 10, 31, 2, 30)),     # первый проход повторного часа (летнее)
    ("2027-10-31T02:30+01:00", datetime(2027, 10, 31, 2, 30)),     # второй проход (зимнее)
])
def test_a_planned_time_with_an_offset_becomes_shop_time_and_keeps_its_instant(sent, wall):
    from app.modules.production.dispatch import shop_time

    value = datetime.fromisoformat(sent.replace("Z", "+00:00"))
    shown = shop_time(value)
    assert shown.tzinfo is SHOP_TZ and shown.replace(tzinfo=None) == wall
    assert as_utc(shown) == as_utc(value)                       # тот же момент, не сдвиг на час в дни перевода
    assert shop_time(wall) == wall and shop_time(wall).tzinfo is None   # без пояса — уже время цеха на стене
    assert shop_time(None) is None
