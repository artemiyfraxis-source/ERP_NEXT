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


# ── возраст и длительности: на стене через перевод часов ошибка ровно в час ──

SPRING_GAP = (shop(SPRING, 1, 50), shop(SPRING, 3, 10))                       # 20 минут, на стене 1 ч 20 мин
AUTUMN_LONG = (shop(AUTUMN, 1, 50), shop(AUTUMN, 3, 10))                      # 2 ч 20 мин, на стене 1 ч 20 мин
GAPS = [(*SPRING_GAP, 20 * 60), (*AUTUMN_LONG, 140 * 60)]


@pytest.mark.parametrize("then,now,seconds", GAPS)
def test_ages_of_machine_reports_and_of_a_lot_event_are_real_time(then, now, seconds):
    from app.modules.production.machines import since
    from app.modules.warehouse.application import _age

    assert since(then, now) == _age(now, then) == timedelta(seconds=seconds)


def test_the_background_verdict_counts_real_silence():
    from app.modules.operations.background import JOB_GROUPS, Heartbeat, assess

    group = min(JOB_GROUPS, key=lambda item: item.max_silence)
    beats = {item.key: Heartbeat(item.key, success_at=SPRING_GAP[1]) for item in JOB_GROUPS}
    quiet = shop(SPRING, 3, 10) - timedelta(hours=1, minutes=0)              # 02:10 по стене — такого часа нет
    assert quiet.hour == 2
    # Последний успех за минуту до перевода, сейчас — минута после: тишина 2 минуты, на стене — 1 ч 2 мин.
    beats[group.key] = Heartbeat(group.key, success_at=shop(SPRING, 1, 59))
    fresh = assess(beats, [], shop(SPRING, 3, 1))
    assert timedelta(minutes=2) < group.max_silence < timedelta(hours=1, minutes=2)
    assert next(item for item in fresh.groups if item.key == group.key).status == "ok" and not fresh.problems
    # Осенью час проходит дважды: молчание заметно, хотя по стене прошло две минуты.
    late = {item.key: Heartbeat(item.key, success_at=shop(AUTUMN, 1, 59)) for item in JOB_GROUPS}
    seen = assess(late, [], shop(AUTUMN, 3, 1) - timedelta(minutes=60))      # 02:01, первый проход: 2 минуты
    assert next(item for item in seen.groups if item.key == group.key).status == "ok"
    again = assess(late, [], (shop(AUTUMN, 2, 1)).replace(fold=1))           # 02:01, второй проход: 62 минуты
    assert next(item for item in again.groups if item.key == group.key).status == "red"
    assert any("1 ч 2 мин" in text for text in again.problems)


@pytest.mark.parametrize("then,now,seconds", GAPS)
def test_machine_speed_intervals_and_setup_time_are_real_seconds(then, now, seconds):
    from types import SimpleNamespace

    from app.modules.production import machine_speed as speed

    machine, run = uuid4(), uuid4()

    def row(number, at, counter, **fields):
        return SimpleNamespace(**{"id": number, "equipment_id": machine, "recorded_at": at, "boot": "b", "counter_total": counter,
                                  "state_code": speed.RUNNING, "alarm_code": 0, "run_write_id": run, "run_kind": "cutting",
                                  "setup_key": "k", "reason": "run", **fields})

    assert speed.interval(row(1, then, 0), row(2, now, 5), cap=1e9) == ("running", float(seconds), 5)
    # Наладка длится до первой детали: от строки «run» до последней перед ней.
    rows = [row(1, then, 0), row(2, now, 0), row(3, now + timedelta(seconds=10), 1)]
    [segment] = speed.segments(rows, {(machine, "k"): Decimal(100_000)})
    assert segment.setup_seconds == float(seconds) and segment.running_seconds == seconds + 10


@pytest.mark.parametrize("then,now,seconds", GAPS)
def test_a_submission_before_the_journal_counts_its_real_work_seconds(then, now, seconds):
    from types import SimpleNamespace

    from app.modules.production.norm_fact_api import _before_log

    operator, operation = uuid4(), uuid4()
    output = SimpleNamespace(operation_id=operation, operator_id=operator, good_quantity=5, defect_quantity=0, session_id=uuid4(),
                             task_id=uuid4(), started_at=then, finished_at=now, pause_seconds=60)
    stage = SimpleNamespace(position=1, code="OP-01", stage="Резка", seconds_per_unit=60, setup_seconds=0)

    class Rows(list):
        def all(self):
            return self

    answers = iter([Rows([(output, stage, "ПЗ-0001", "П3-0001", "КБ1")]), Rows([(operation, operator, then)])])
    uow = SimpleNamespace(session=SimpleNamespace(execute=lambda _query: next(answers)),
                          operators=SimpleNamespace(get=lambda _id: SimpleNamespace(name="Анна")))
    [row] = _before_log(uow, then, now)
    assert row.actual_seconds == seconds - 60


def test_closed_cutting_runs_sort_by_their_instants_not_by_the_text():
    from app.modules.production.machine_runs import _closed_instant

    before, after = "2026-12-23T00:30:00+03:00", "2026-12-22T23:10:00+01:00"   # 21:30 и 22:10 UTC
    assert before > after and _closed_instant(before) < _closed_instant(after)
    first, second = "2027-10-31T02:40:00+02:00", "2027-10-31T02:10:00+01:00"     # повторный час осенью
    assert first > second and _closed_instant(first) < _closed_instant(second)
    assert _closed_instant("2026-12-22T23:10:00") == _closed_instant(after)      # SQLite: без пояса — время цеха
