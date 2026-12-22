"""Перевод календаря смен при смене пояса цеха (`app.workflows.shift_zone_move`): часы без пояса сдвигаются на разницу
поясов в день перехода, один раз, с записью в журнал; сохранённые окна плана — моменты — остаются внутри смены."""

from datetime import UTC, date, datetime, time, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.modules.production.domain import DEFAULT_SHIFT, WorkShift, next_working_moment
from app.modules.production.infrastructure import ProductionHolidayRow, ProductionShiftRow, SqlAlchemyProductionUnitOfWork
from app.modules.production.scheduling import work_seconds_between
from app.modules.production.workload import in_shift
from app.shared.clock import SHOP_TZ, as_utc
from app.shared.persistence import AuditEventRow, create_schema
from app.workflows.shift_zone_move import CONVERTED, MoveRefused, main, move_shift, moved_shift, offset_minutes, report
from tests.factories import Actor

OLD = ZoneInfo("Asia/Istanbul")          # UTC+3 без летнего времени — как прежний пояс сервера
CUTOVER = date(2026, 12, 23)
NOW = datetime(2026, 12, 23, 0, 30, tzinfo=SHOP_TZ)
ACTOR = Actor(name="Выпуск", department="")
MOVED = WorkShift(start=time(7), finish=time(15, 30), breaks=((time(11), time(11, 30)),))


@pytest.fixture
def factory():
    engine = create_engine("sqlite+pysqlite:///:memory:", poolclass=StaticPool, connect_args={"check_same_thread": False})
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    yield lambda: SqlAlchemyProductionUnitOfWork(sessions)
    engine.dispose()


def shift_of(factory):
    with factory() as uow:
        return uow.calendar.shift()


def journal(factory):
    with factory() as uow:
        return [row.details for row in uow.session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == CONVERTED))]


def test_the_offset_is_the_one_of_the_cutover_day():
    assert offset_minutes(OLD, CUTOVER) == -120                       # зимой Берлин UTC+1
    assert offset_minutes(OLD, date(2027, 7, 1)) == -60               # летом UTC+2
    assert offset_minutes(OLD, date(2027, 3, 28)) == -60 and offset_minutes(OLD, date(2027, 10, 31)) == -120
    assert moved_shift(DEFAULT_SHIFT, -120) == MOVED
    with pytest.raises(MoveRefused, match="выходит за сутки"):
        moved_shift(WorkShift(start=time(1), finish=time(9), breaks=()), -120)


def test_the_dry_run_shows_both_and_writes_nothing(factory):
    move = move_shift(OLD, CUTOVER, factory, ACTOR, NOW, apply=False)
    assert (move.before, move.after, move.minutes, move.applied) == (DEFAULT_SHIFT, MOVED, -120, False)
    text = report(move, OLD, CUTOVER)
    assert "было:  09:00–17:30, перерывы: 13:00–13:30" in text and "стало: 07:00–15:30, перерывы: 11:00–11:30" in text
    assert "-120 мин" in text and "Проверка без записи" in text
    with factory() as uow:
        assert uow.session.get(ProductionShiftRow, 1) is None
    assert journal(factory) == []


def test_the_conversion_is_journaled_once_and_never_runs_twice(factory):
    with factory() as uow:
        uow.calendar.replace(frozenset({date(2027, 1, 1)}), (), WorkShift(
            weekdays=(0, 1, 2, 3, 4, 5), start=time(9), finish=time(18), breaks=((time(12), time(12, 30)), (time(15), time(15, 10))),
            effective_seconds=7 * 3600))
        uow.commit()
    assert move_shift(OLD, CUTOVER, factory, ACTOR, NOW, apply=True).applied is True
    after = shift_of(factory)
    assert after == WorkShift(weekdays=(0, 1, 2, 3, 4, 5), start=time(7), finish=time(16),
                              breaks=((time(10), time(10, 30)), (time(13), time(13, 10))), effective_seconds=7 * 3600)
    with factory() as uow:   # праздники — даты, их перевод не трогает
        assert uow.session.scalars(select(ProductionHolidayRow.day)).all() == [date(2027, 1, 1)]
    [details] = journal(factory)
    assert details == {
        "before": {"start": "09:00", "finish": "18:00", "breaks": ["12:00–12:30", "15:00–15:10"]},
        "after": {"start": "07:00", "finish": "16:00", "breaks": ["10:00–10:30", "13:00–13:10"]},
        "minutes": -120, "from_zone": OLD.key, "to_zone": SHOP_TZ.key, "cutover": "2026-12-23"}
    for again in (True, False):
        with pytest.raises(MoveRefused, match="уже переведены"):
            move_shift(OLD, date(2027, 7, 1), factory, ACTOR, NOW + timedelta(days=200), apply=again)
    assert shift_of(factory) == after and len(journal(factory)) == 1


def test_the_same_zone_is_refused(factory):
    with pytest.raises(MoveRefused, match="переводить нечего"):
        move_shift(ZoneInfo(SHOP_TZ.key), CUTOVER, factory, ACTOR, NOW, apply=True)
    assert main(["--from-zone", "Нет/Такого", "--dry-run"]) == 2


@pytest.mark.parametrize("start,finish", [
    ((23, 9, 0), (23, 11, 0)),      # начало смены: 09:00 прежних часов
    ((23, 12, 30), (23, 14, 30)),   # через обед
    ((23, 16, 0), (24, 10, 0)),     # через ночь
    ((25, 15, 0), (28, 12, 0)),     # через выходные
])
def test_a_saved_window_keeps_its_work_seconds_after_the_conversion(start, finish):
    """Окно плана хранится моментом. По прежним часам и прежней смене в нём столько же рабочих секунд, сколько по часам
    цеха и переведённой смене; без перевода — нет."""
    window = [datetime(2026, 12, day, hour, minute, tzinfo=OLD) for day, hour, minute in (start, finish)]
    before = work_seconds_between(*window, frozenset(), DEFAULT_SHIFT)
    stored = [as_utc(value).astimezone(SHOP_TZ) for value in window]     # как отдаст база с поясом цеха
    assert before > 0 and work_seconds_between(*stored, frozenset(), MOVED) == before
    assert work_seconds_between(*stored, frozenset(), DEFAULT_SHIFT) != before
    assert as_utc(next_working_moment(stored[0], frozenset(), MOVED)) == as_utc(next_working_moment(window[0], frozenset()))


def test_the_first_hour_of_the_shop_is_working_time_only_after_the_conversion():
    morning = datetime(2026, 12, 23, 6, 15, tzinfo=UTC)                  # 09:15 прежних часов, 07:15 по Берлину
    assert in_shift(morning, MOVED, frozenset()) and not in_shift(morning, DEFAULT_SHIFT, frozenset())


def test_the_command_line_shows_then_writes(tmp_path, monkeypatch, capsys):
    url = f"sqlite+pysqlite:///{(tmp_path / 'shift.db').as_posix()}"
    engine = create_engine(url)
    create_schema(engine)
    engine.dispose()
    monkeypatch.setenv("ERP_DATABASE_URL", url)
    argv = ["--from-zone", OLD.key, "--cutover", "2026-12-23"]
    assert main([*argv, "--dry-run"]) == 0 and "Проверка без записи" in capsys.readouterr().out
    assert main([*argv, "--apply"]) == 0 and "Записано." in capsys.readouterr().out
    assert main([*argv, "--apply"]) == 1 and "ОТКАЗ: Часы смены уже переведены" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        main(argv)   # ни проверки, ни записи без явного режима
