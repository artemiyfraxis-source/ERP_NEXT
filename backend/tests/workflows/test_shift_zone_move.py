"""Перевод календаря смен при смене пояса цеха (`app.workflows.shift_zone_move`): часы без пояса сдвигаются на разницу
поясов в день перехода, один раз, с записью в журнал; сохранённые окна плана — моменты — остаются внутри смены."""

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.modules.production.domain import DEFAULT_SHIFT, ProductionOperation, ProductionTask, WorkShift, add_work_seconds, next_working_moment
from app.modules.production.infrastructure import (
    ProductionHolidayRow,
    ProductionOperationOperatorRow,
    ProductionOperationRow,
    ProductionShiftRow,
    ProductionTaskRow,
    SqlAlchemyProductionUnitOfWork,
)
from app.modules.production.machine_load import MachineStep, lay_out
from app.modules.production.scheduling import work_seconds_between
from app.modules.production.workload import in_shift
from app.shared.clock import SHOP_TZ, as_utc, shop_today
from app.shared.persistence import AuditEventRow, create_schema
from app.workflows.shift_zone_move import (
    CONVERTED,
    REALIGNED,
    REVERTED,
    MoveRefused,
    main,
    move_shift,
    moved_shift,
    next_clock_change,
    offset_minutes,
    report,
    revert_report,
    revert_shift,
)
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


def journal(factory, kind=CONVERTED):
    with factory() as uow:
        return [row.details for row in uow.session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == kind))]


def test_the_offset_is_the_one_of_the_cutover_day():
    assert offset_minutes(OLD, CUTOVER) == -120                       # зимой Берлин UTC+1
    assert offset_minutes(OLD, date(2027, 7, 1)) == -60               # летом UTC+2
    assert offset_minutes(OLD, date(2027, 3, 28)) == -60 and offset_minutes(OLD, date(2027, 10, 31)) == -120
    assert moved_shift(DEFAULT_SHIFT, -120) == MOVED
    # 01:00–09:00 стала бы 23:00–07:00 — такую смену календарь не хранит, руками её тоже не поставить.
    with pytest.raises(MoveRefused, match="01:00 после перевода выходит за сутки, а смену через полночь календарь цеха не хранит"):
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
            move_shift(OLD, date(2027, 7, 11), factory, ACTOR, NOW + timedelta(days=200), apply=again)
    assert shift_of(factory) == after and len(journal(factory)) == 1


@pytest.mark.parametrize("day,refused", [
    (date(2027, 7, 1), True), (date(2026, 12, 27), True), (date(2026, 12, 19), True),
    (date(2026, 12, 26), False), (date(2026, 12, 20), False),
])
def test_a_cutover_far_from_today_is_shown_but_not_written(factory, day, refused):
    """Летняя дата, набранная зимой, сдвинула бы смену на час и закрыла бы повтор отметкой."""
    assert move_shift(OLD, day, factory, ACTOR, NOW, apply=False).applied is False
    if refused:
        with pytest.raises(MoveRefused, match="дальше 3 дней от сегодня"):
            move_shift(OLD, day, factory, ACTOR, NOW, apply=True)
        assert shift_of(factory) == DEFAULT_SHIFT and journal(factory) == []
    else:
        assert move_shift(OLD, day, factory, ACTOR, NOW, apply=True).after == MOVED


def test_the_revert_restores_the_recorded_hours_and_lets_the_move_run_again(factory):
    saturday = WorkShift(weekdays=(0, 1, 2, 3, 4, 5), start=time(9), finish=time(18),
                         breaks=((time(12), time(12, 30)), (time(15), time(15, 10))), effective_seconds=7 * 3600)
    with factory() as uow:
        uow.calendar.replace(frozenset(), (), saturday)
        uow.commit()
    with pytest.raises(MoveRefused, match="Отменять нечего"):
        revert_shift(factory, ACTOR, NOW, apply=True)
    move_shift(OLD, CUTOVER, factory, ACTOR, NOW, apply=True)
    moved = shift_of(factory)

    shown = revert_shift(factory, ACTOR, NOW + timedelta(hours=1), apply=False)
    assert (shown.before, shown.after, shown.applied) == (moved, saturday, False)
    text = revert_report(shown)
    assert "сейчас: 07:00–16:00" in text and "станет: 09:00–18:00, перерывы: 12:00–12:30, 15:00–15:10" in text
    assert "Проверка без записи" in text and shift_of(factory) == moved and journal(factory, REVERTED) == []

    assert revert_shift(factory, ACTOR, NOW + timedelta(hours=1), apply=True).applied is True
    assert shift_of(factory) == saturday
    [undone] = journal(factory, REVERTED)
    assert (undone["before"]["start"], undone["after"]["start"]) == ("07:00", "09:00")
    assert (undone["from_zone"], undone["to_zone"]) == (SHOP_TZ.key, OLD.key) and UUID(undone["reverts"])
    with pytest.raises(MoveRefused, match="уже отменён"):
        revert_shift(factory, ACTOR, NOW + timedelta(hours=2), apply=True)

    # Повторный выпуск: перевод снова можно выполнить и снова отменить — по одному разу.
    assert move_shift(OLD, CUTOVER, factory, ACTOR, NOW + timedelta(hours=3), apply=True).after == moved
    with pytest.raises(MoveRefused, match="уже переведены"):
        move_shift(OLD, CUTOVER, factory, ACTOR, NOW + timedelta(hours=4), apply=True)
    revert_shift(factory, ACTOR, NOW + timedelta(hours=5), apply=True)
    assert shift_of(factory) == saturday and len(journal(factory)) == len(journal(factory, REVERTED)) == 2


def test_the_revert_after_a_code_rollback_only_clears_the_mark(factory):
    """Код откатили, часы 09:00–17:30 вернули руками: отмена снимает отметку, часы не трогает — перевод снова возможен."""
    move_shift(OLD, CUTOVER, factory, ACTOR, NOW, apply=True)
    with factory() as uow:
        uow.calendar.replace_shift(DEFAULT_SHIFT)
        uow.commit()
    move = revert_shift(factory, ACTOR, NOW + timedelta(hours=1), apply=True)
    assert move.before == move.after == DEFAULT_SHIFT and "снимается только отметка" in revert_report(move)
    assert move_shift(OLD, CUTOVER, factory, ACTOR, NOW + timedelta(hours=2), apply=True).after == MOVED


def test_the_revert_never_overwrites_hours_edited_after_the_move(factory):
    move_shift(OLD, CUTOVER, factory, ACTOR, NOW, apply=True)
    edited = WorkShift(start=time(8), finish=time(16, 30), breaks=((time(12), time(12, 30)),))
    with factory() as uow:
        uow.calendar.replace_shift(edited)
        uow.commit()
    for apply in (False, True):
        with pytest.raises(MoveRefused, match="после перевода правили: сейчас 08:00–16:30"):
            revert_shift(factory, ACTOR, NOW + timedelta(hours=1), apply=apply)
    assert shift_of(factory) == edited and journal(factory, REVERTED) == []


SPRING, AUTUMN = date(2027, 3, 28), date(2027, 10, 31)      # дни перевода часов в Берлине
SUMMER = WorkShift(start=time(8), finish=time(16, 30), breaks=((time(12), time(12, 30)),))


def on(day, hour=1):
    return datetime.combine(day, time(hour, 30), SHOP_TZ)


def saved_window(factory, number, start, share=None, *, hours=2, done=False):
    """Задание «708К · КБ<n>» с окном этапа и, если задана, доли монтажника."""
    task = ProductionTask.create(
        number=f"ПЗ-{number:04d}", source_idempotency_key=f"key-{number}", source_fingerprint="fp", project="708К",
        item=f"КБ{number}", name="Жгут", quantity=10, fulfillment_request_id=None, deadline=None, launched_by="Мастер",
        created_at=NOW, operations=(ProductionOperation.create(
            position=1, code="ЗМ-01", stage="Заготовка", description="", seconds_per_unit=Decimal(60),
            setup_seconds=Decimal(0), quantity=10),))
    with factory() as uow:
        uow.production.add(task)
        uow.session.flush()
        row = uow.session.scalar(select(ProductionOperationRow).where(ProductionOperationRow.task_id == task.id))
        row.planned_start, row.planned_finish = start, start + timedelta(hours=hours)
        if share is not None:
            uow.session.add(ProductionOperationOperatorRow(
                operation_id=row.id, operator_id=uuid4(), position=0, planned_start=share,
                planned_finish=share + timedelta(hours=hours)))
        if done:
            closed = uow.session.get(ProductionTaskRow, task.id)
            closed.status, closed.finished_at, closed.finished_by, closed.finish_basis = "Выполнено", NOW, "Мастер", "stages"
        uow.commit()


def test_the_shift_follows_the_clock_changes_and_comes_back(factory):
    """Зима → лето (28.03.2027) → зима (31.10.2027): настоящие часы цеха не меняются, круг возвращает те же часы смены."""
    move_shift(OLD, CUTOVER, factory, ACTOR, NOW, apply=True)
    winter = shift_of(factory)
    assert winter == MOVED
    shown = move_shift(OLD, SPRING, factory, ACTOR, on(SPRING), apply=False, realign=True)
    assert (shown.before, shown.after, shown.minutes, shown.applied) == (MOVED, SUMMER, 60, False)
    assert shift_of(factory) == MOVED and journal(factory, REALIGNED) == []

    assert move_shift(OLD, SPRING, factory, ACTOR, on(SPRING), apply=True, realign=True).after == SUMMER
    assert shift_of(factory) == SUMMER
    autumn = move_shift(OLD, AUTUMN, factory, ACTOR, on(AUTUMN), apply=True, realign=True)
    assert (autumn.minutes, shift_of(factory)) == (-60, winter)
    move_shift(OLD, date(2028, 3, 26), factory, ACTOR, on(date(2028, 3, 26)), apply=True, realign=True)
    assert shift_of(factory) == SUMMER
    assert [(row["minutes"], row["cutover"], row["from_zone"], row["to_zone"]) for row in journal(factory, REALIGNED)] == [
        (60, "2027-03-28", OLD.key, SHOP_TZ.key), (-60, "2027-10-31", OLD.key, SHOP_TZ.key), (60, "2028-03-26", OLD.key, SHOP_TZ.key)]
    # 09:00 настоящих часов цеха — начало смены и зимой, и летом.
    for day, shift in ((date(2027, 3, 26), MOVED), (date(2027, 3, 29), SUMMER), (date(2027, 10, 29), SUMMER), (date(2027, 11, 1), MOVED)):
        opened = datetime.combine(day, time(9), OLD)
        assert in_shift(opened, shift, frozenset()) and not in_shift(opened - timedelta(minutes=1), shift, frozenset())


def test_each_clock_change_is_applied_once_and_in_order(factory):
    with pytest.raises(MoveRefused, match="Первого перевода часов смены в журнале нет"):
        move_shift(OLD, SPRING, factory, ACTOR, on(SPRING), apply=True, realign=True)
    move_shift(OLD, CUTOVER, factory, ACTOR, NOW, apply=True)
    refusals = [
        (OLD, CUTOVER, "На 23.12.2026 часы смены уже переведены"),
        (OLD, date(2027, 1, 15), "разница поясов та же, что при последнем переводе"),
        (OLD, date(2026, 12, 20), "на более ранний день часы смены не переводятся"),
        (ZoneInfo("Asia/Baku"), SPRING, "Прежний перевод считался от пояса Asia/Istanbul, а не Asia/Baku"),
        (ZoneInfo(SHOP_TZ.key), SPRING, "переводить нечего"),
    ]
    for zone, day, text in refusals:
        for apply in (False, True):
            with pytest.raises(MoveRefused, match=text):
                move_shift(zone, day, factory, ACTOR, on(day), apply=apply, realign=True)
    with pytest.raises(MoveRefused, match="дальше 3 дней от сегодня"):          # весенний день, набранный зимой
        move_shift(OLD, SPRING, factory, ACTOR, NOW, apply=True, realign=True)
    assert shift_of(factory) == MOVED

    # Опоздали на неделю: день — сегодняшний, сдвиг тот же.
    late = date(2027, 4, 5)
    move_shift(OLD, late, factory, ACTOR, on(late), apply=True, realign=True)
    for apply in (False, True):
        with pytest.raises(MoveRefused, match="На 05.04.2027 часы смены уже переведены: 05.04.2027 01:30, Выпуск"):
            move_shift(OLD, late, factory, ACTOR, on(late, 2), apply=apply, realign=True)
    with pytest.raises(MoveRefused, match="на более ранний день"):
        move_shift(OLD, SPRING, factory, ACTOR, on(late, 2), apply=False, realign=True)
    assert shift_of(factory) == SUMMER and len(journal(factory, REALIGNED)) == 1
    with pytest.raises(MoveRefused, match="второй раз не переводятся"):          # первый перевод повторно — нет
        move_shift(OLD, date(2027, 6, 1), factory, ACTOR, on(date(2027, 6, 1)), apply=True)


def test_the_revert_undoes_only_the_last_move(factory):
    move_shift(OLD, CUTOVER, factory, ACTOR, NOW, apply=True)
    move_shift(OLD, SPRING, factory, ACTOR, on(SPRING), apply=True, realign=True)
    move = revert_shift(factory, ACTOR, on(SPRING, 2), apply=True)
    assert (move.before, move.after, move.cutover) == (SUMMER, MOVED, SPRING) and shift_of(factory) == MOVED
    assert "на 28.03.2027" in revert_report(move)
    # Отменённый день можно перевести снова: сумма сдвигов — без отменённого.
    assert move_shift(OLD, SPRING, factory, ACTOR, on(SPRING, 3), apply=True, realign=True).minutes == 60
    revert_shift(factory, ACTOR, on(SPRING, 4), apply=True)
    assert revert_shift(factory, ACTOR, on(SPRING, 5), apply=True).after == DEFAULT_SHIFT      # следующая отмена — первый перевод
    assert shift_of(factory) == DEFAULT_SHIFT


def test_hours_edited_between_the_changes_move_too_and_are_named(factory):
    move_shift(OLD, CUTOVER, factory, ACTOR, NOW, apply=True)
    with factory() as uow:
        uow.calendar.replace_shift(WorkShift(start=time(7, 30), finish=time(16), breaks=()))
        uow.commit()
    move = move_shift(OLD, SPRING, factory, ACTOR, on(SPRING), apply=True, realign=True)
    assert (move.after.start, move.after.finish, move.after.breaks) == (time(8, 30), time(17), ())
    assert "часы смены правили после последнего перевода (он ставил 07:00–15:30" in report(move, OLD, SPRING)


def test_windows_past_the_change_are_counted_and_named_and_never_moved(factory):
    assert next_clock_change(OLD, CUTOVER) == (SPRING, -60) and next_clock_change(OLD, SPRING) == (AUTUMN, -120)
    assert next_clock_change(ZoneInfo("Europe/Paris"), CUTOVER) is None
    empty = report(move_shift(OLD, CUTOVER, factory, ACTOR, NOW, apply=False), OLD, CUTOVER)
    assert "сохранённые окна плана считают столько же рабочего времени" in empty
    assert f"следующий перевод часов — 28.03.2027: --realign --anchor-zone {OLD.key} --cutover 2027-03-28" in empty

    # Поставлены по прежним часам, до первого перевода: 09:00 этих часов.
    saved_window(factory, 1, datetime(2027, 3, 25, 9, tzinfo=OLD))
    saved_window(factory, 2, datetime(2027, 3, 29, 9, tzinfo=OLD), datetime(2027, 3, 30, 15, 30, tzinfo=OLD))
    saved_window(factory, 3, datetime(2027, 3, 25, 9, tzinfo=OLD), datetime(2027, 4, 1, 15, 30, tzinfo=OLD))
    saved_window(factory, 4, datetime(2027, 4, 1, 15, 30, tzinfo=OLD), done=True)
    move = move_shift(OLD, CUTOVER, factory, ACTOR, NOW, apply=True)
    assert (move.windows.operations, move.windows.shares, move.windows.items) == (0, 2, ("708К · КБ2", "708К · КБ3"))
    text = report(move, OLD, CUTOVER)
    assert "окон плана после 28.03.2027: 2 (этапов 0, долей монтажников 2)" in text and "708К · КБ2, 708К · КБ3" in text

    # Поставлены после выпуска по часам цеха, на дни после перевода часов: 07:00 (станет до смены) и 10:00 (внутри).
    saved_window(factory, 5, datetime(2027, 3, 31, 7, tzinfo=SHOP_TZ), datetime(2027, 3, 31, 9, tzinfo=SHOP_TZ))
    with factory() as uow:
        stored = uow.session.execute(select(ProductionOperationRow.id, ProductionOperationRow.planned_start,
                                            ProductionOperationRow.planned_finish).order_by(ProductionOperationRow.id)).all()
    move = move_shift(OLD, SPRING, factory, ACTOR, on(SPRING), apply=True, realign=True)
    # КБ5 потеряло час; два окна прежних часов (до 16:30 цеха) сдвиг смены вернул внутрь.
    assert (move.windows.operations, move.windows.shares, move.windows.less) == (1, 2, 1)
    assert move.windows.items == ("708К · КБ2", "708К · КБ3", "708К · КБ5")
    text = report(move, OLD, SPRING)
    assert "окон после перевода: 3 — перепланировать (этапов 1, долей монтажников 2; рабочего времени в окне меньше — 1, больше — 2)" in text
    assert "следующий перевод часов — 31.10.2027" in text and "настоящие часы — Asia/Istanbul" in text
    with factory() as uow:   # окна — моменты: их никто не двигал
        assert uow.session.execute(select(ProductionOperationRow.id, ProductionOperationRow.planned_start,
                                          ProductionOperationRow.planned_finish).order_by(ProductionOperationRow.id)).all() == stored
        assert "708К" not in str([row.details for row in uow.session.scalars(select(AuditEventRow).where(
            AuditEventRow.event_type == REALIGNED))])    # имена — только на экран команды


def test_a_window_beyond_the_next_clock_change_loses_work_seconds_until_the_realign():
    """Сохранённые окна сходятся со сменой, пока разница поясов та же, что в день перехода; после перевода часов — со
    сдвинутой сменой (`--realign`)."""
    def seconds(day, start, finish, shift=MOVED):
        window = [datetime.combine(day, value, OLD) for value in (start, finish)]
        return (work_seconds_between(*window, frozenset(), DEFAULT_SHIFT),
                work_seconds_between(*(value.astimezone(SHOP_TZ) for value in window), frozenset(), shift))
    whole, last_hour = (time(9), time(17, 30)), (time(16, 30), time(17, 30))
    for day in (date(2026, 10, 26), date(2027, 3, 26)):
        for hours in (whole, last_hour):
            before, after = seconds(day, *hours)
            assert before == after > 0
    for day in (date(2026, 10, 15), date(2027, 4, 1)):
        before, after = seconds(day, *whole)
        assert after == before * 7 // 8                       # последний час окна — уже после смены
        assert seconds(day, *last_hour)[1] == 0
        for hours in (whole, last_hour):
            before, after = seconds(day, *hours, SUMMER)
            assert before == after > 0


def test_machine_work_is_laid_out_from_the_first_moved_hour():
    """Окно 09:00–11:00 прежних часов — 07:00–09:00 цеха: станок занят с начала окна, если смена переведена; без перевода
    смена начинается в 09:00, и работа в окно не встаёт."""
    step = MachineStep("ЗМ-01", 1, "ОБ.001", "Станок", Decimal(600), Decimal(60))
    start, finish = (datetime(2026, 12, 23, hour, tzinfo=OLD).astimezone(SHOP_TZ) for hour in (9, 11))
    assert (start.hour, finish.hour) == (7, 9)
    [(placed, begin, end)] = lay_out([step], start, finish, Decimal(50), frozenset(), MOVED)
    assert placed is step and (begin, end) == (start, add_work_seconds(start, 3600, frozenset(), MOVED)) and end < finish
    [(_, begin, end)] = lay_out([step], start, finish, Decimal(500), frozenset(), MOVED)      # не влезает — сжата до окна
    assert (begin, end) == (start, finish)
    assert lay_out([step], start, finish, Decimal(50), frozenset(), DEFAULT_SHIFT) == []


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
    argv = ["--from-zone", OLD.key, "--cutover", shop_today().isoformat()]
    assert main([*argv, "--dry-run"]) == 0 and "Проверка без записи" in capsys.readouterr().out
    assert main([*argv, "--apply"]) == 0 and "Записано." in capsys.readouterr().out
    assert main([*argv, "--apply"]) == 1 and "ОТКАЗ: Часы смены уже переведены" in capsys.readouterr().out
    assert main(["--revert", "--dry-run"]) == 0 and "Проверка без записи" in capsys.readouterr().out
    assert main(["--revert", "--apply"]) == 0 and "Отмена последнего перевода часов смены" in capsys.readouterr().out
    assert main(["--revert", "--apply"]) == 1 and "ОТКАЗ: Отменять нечего" in capsys.readouterr().out
    assert main(argv) == 0 and "Проверка без записи" in capsys.readouterr().out          # без --apply — только показать
    assert main(["--realign", "--anchor-zone", OLD.key]) == 1 and "Первого перевода" in capsys.readouterr().out
    assert main(["--realign", "--anchor-zone", "Нет/Такого"]) == 2
    # ровно одно действие; отмене пояс и день не нужны, сдвигу нужен свой пояс
    for wrong in ([], ["--dry-run"], ["--revert", *argv, "--apply"], ["--revert", "--cutover", "2027-03-28"], ["--realign"],
                  ["--anchor-zone", OLD.key], ["--realign", *argv], [*argv, "--anchor-zone", OLD.key],
                  [*argv, "--apply", "--dry-run"]):
        with pytest.raises(SystemExit):
            main(wrong)
