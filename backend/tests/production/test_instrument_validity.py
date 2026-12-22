"""Срок поверки СИ: «до DD.MM.YYYY» — включительно, по дате цеха (Берлин); список показывает статус по дате."""

from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.modules.production.domain import ProductionValidationError
from app.modules.production.instrument_validity import day_text, due_day, is_expired, shown_status, stored_day, validity_of
from app.modules.production.traceability import InstrumentKind, InstrumentStatus, MeasurementInstrument
from app.shared.clock import SHOP_TZ, as_utc

DUE = datetime(2026, 12, 9)  # SQLite: дата без пояса, как записана
UTC = timezone.utc


def instrument(due=DUE, status=InstrumentStatus.ACTIVE) -> MeasurementInstrument:
    return MeasurementInstrument(
        id=uuid4(), version=1, inventory_number="СИ.001", name="Анализатор", instrument_type="",
        verification_number="С-1", verified_at=datetime(2025, 12, 10), verification_due=due, status=status,
        kind=InstrumentKind.MEASURING)


def refused(moment) -> bool:
    try:
        instrument().validate_for(moment)
    except ProductionValidationError as error:
        assert "истекла" in str(error)
        return True
    return False


@pytest.mark.parametrize("moment,expired", [
    (datetime(2026, 12, 8, 23, 59, tzinfo=SHOP_TZ), False),      # накануне
    (datetime(2026, 12, 9, 0, 0, 1, tzinfo=SHOP_TZ), False),     # сразу после полуночи последнего дня — было «истекла»
    (datetime(2026, 12, 9, 12, 0, tzinfo=SHOP_TZ), False),       # сам день «до»
    (datetime(2026, 12, 9, 23, 59, 59, tzinfo=SHOP_TZ), False),
    (datetime(2026, 12, 10, 0, 0, tzinfo=SHOP_TZ), True),        # следующий день
    (datetime(2026, 12, 10, 12, 0, tzinfo=SHOP_TZ), True),
])
def test_due_day_is_inclusive_on_the_shop_calendar(moment, expired):
    assert refused(moment) is expired


def test_utc_server_clock_uses_the_shop_date():
    # Берлин зимой UTC+1: 23:30 последнего дня = 22:30 UTC того же дня — годен
    assert refused(datetime(2026, 12, 9, 22, 30, tzinfo=UTC)) is False
    # 23:00 UTC = 00:00 следующего дня по Берлину — истёк (по UTC календарь ещё 9-е)
    assert refused(datetime(2026, 12, 9, 23, 0, tzinfo=UTC)) is True
    assert refused(datetime(2026, 12, 9, 23, 30, tzinfo=UTC)) is True


def test_timezone_aware_due_is_compared_by_its_shop_date():
    # 2026-12-09T00:00+01:00 — 23:00 UTC 8-го, но срок «до 9-го» по Берлину: 9-го ещё действует, 10-го уже нет.
    aware = datetime(2026, 12, 9, tzinfo=SHOP_TZ)
    assert is_expired(aware, datetime(2026, 12, 9, 23, 30, tzinfo=SHOP_TZ)) is False
    assert is_expired(aware, datetime(2026, 12, 10, 0, 30, tzinfo=SHOP_TZ)) is True
    # тот же момент в UTC (8-е 23:00) — всё равно 9-е
    assert is_expired(datetime(2026, 12, 8, 23, tzinfo=UTC), datetime(2026, 12, 9, 12, tzinfo=SHOP_TZ)) is False
    assert due_day(datetime(2026, 12, 8, 23, tzinfo=UTC)) == date(2026, 12, 9)


# Срок, записанный ДО перехода: «2026-12-09» без пояса легло в timestamptz полуночью сессии базы прежнего пояса (UTC+3) —
# 21:00 UTC 8-го; PostgreSQL с поясом цеха отдаёт его как 22:00 8-го (летом 23:00). Записанный ПОСЛЕ — полдень цеха.
OLD_WINTER = datetime(2026, 12, 8, 21, tzinfo=UTC)          # «до 09.12.2026»
OLD_SUMMER = datetime(2027, 6, 30, 21, tzinfo=UTC)          # «до 01.07.2027»
OLD_SPRING_SWITCH = datetime(2027, 3, 27, 21, tzinfo=UTC)   # «до 28.03.2027» — день перевода часов на летнее
OLD_AUTUMN_SWITCH = datetime(2027, 10, 30, 21, tzinfo=UTC)  # «до 31.10.2027» — день перевода на зимнее


@pytest.mark.parametrize("old,day", [
    (OLD_WINTER, date(2026, 12, 9)), (OLD_SUMMER, date(2027, 7, 1)),
    (OLD_SPRING_SWITCH, date(2027, 3, 28)), (OLD_AUTUMN_SWITCH, date(2027, 10, 31)),
])
def test_a_due_written_before_and_after_the_switch_reads_the_same_calendar_day(old, day):
    shown_by_postgres = old.astimezone(SHOP_TZ)                 # 22:00 / 23:00 предыдущего дня по Берлину
    assert shown_by_postgres.date() == day - timedelta(days=1)  # голая .date() ошиблась бы на день
    assert due_day(old) == due_day(shown_by_postgres) == day
    new = stored_day(shown_by_postgres)                         # пересохранили карточку — полдень того же дня
    assert new == datetime.combine(day, datetime.min.time().replace(hour=12), SHOP_TZ)
    assert due_day(new) == day and due_day(new.astimezone(UTC)) == day and day_text(new) == day.isoformat()
    assert as_utc(new) > as_utc(old)                            # момент другой, дата та же


# Три вида «даты моментом», которые есть или будут в базе: полночь прежнего пояса (UTC+3, записана до перехода), полночь
# цеха и полдень цеха (новая запись) — зимой, летом, в оба дня перевода часов и на следующий день: день читается тот же.
SHAPES = {
    "old midnight UTC+3": lambda day: datetime.combine(day, datetime.min.time(), UTC) - timedelta(hours=3),
    "shop midnight": lambda day: datetime.combine(day, datetime.min.time(), SHOP_TZ),
    "shop noon (stored now)": lambda day: stored_day(day),
}
DAYS = [date(2026, 12, 9), date(2027, 7, 1), date(2027, 3, 28), date(2027, 3, 29), date(2027, 10, 31), date(2027, 11, 1)]


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("day", DAYS, ids=str)
def test_every_stored_shape_reads_its_written_day(shape, day):
    value = SHAPES[shape](day)
    for seen in (value, value.astimezone(UTC), value.astimezone(SHOP_TZ)):   # как отдаст PostgreSQL в любом поясе
        assert due_day(seen) == day and day_text(seen) == day.isoformat()
    assert due_day(stored_day(value)) == day                                 # пересохранение не сдвигает день


@pytest.mark.parametrize("due", [OLD_WINTER, stored_day(date(2026, 12, 9))])
def test_expiry_does_not_move_by_a_day_for_old_or_new_values(due):
    assert validity_of(due, datetime(2026, 12, 9, 23, 59, tzinfo=SHOP_TZ)) == "soon"     # последний день — ещё действует
    assert validity_of(due, datetime(2026, 12, 10, 0, 0, tzinfo=SHOP_TZ)) == "expired"   # следующий день — просрочена
    assert shown_status("Действует", due, datetime(2026, 12, 9, 8, 0, tzinfo=SHOP_TZ)) == "До 30 дней"
    assert shown_status("Действует", due, datetime(2026, 12, 10, 8, 0, tzinfo=SHOP_TZ)) == "Просрочена"


@pytest.mark.parametrize("sent,day", [
    (datetime(2026, 12, 9, tzinfo=SHOP_TZ), date(2026, 12, 9)),
    (datetime(2026, 12, 8, 21, tzinfo=UTC), date(2026, 12, 9)),               # прежний клиент: полночь UTC+3 в UTC
    (datetime(2026, 12, 8, 23, tzinfo=UTC), date(2026, 12, 9)),               # полночь цеха в UTC
    (datetime(2026, 12, 9), date(2026, 12, 9)),                                # «2026-12-09» из поля даты
    (datetime(2026, 12, 9, 19, 45), date(2026, 12, 9)),                        # без пояса — дата как записана
    (date(2026, 12, 9), date(2026, 12, 9)),
])
def test_due_is_stored_as_noon_of_its_calendar_day_in_shop_time(sent, day):
    stored = stored_day(sent)
    assert stored == datetime(day.year, day.month, day.day, 12, tzinfo=SHOP_TZ) and due_day(stored) == day


def test_nothing_stored_for_no_date():
    assert stored_day(None) is None and day_text(None) is None


@pytest.mark.parametrize("days,state", [(-1, "expired"), (0, "soon"), (1, "soon"), (30, "soon"), (31, "valid"), (400, "valid")])
def test_validity_states(days, state):
    today = datetime(2026, 12, 8, 15, 0, tzinfo=SHOP_TZ)
    assert validity_of(today.date() + timedelta(days=days), today) == state


def test_no_due_has_no_state():
    assert validity_of(None, datetime(2026, 12, 8)) is None and is_expired(None, datetime(2026, 12, 8)) is False


@pytest.mark.parametrize("status,due,shown", [
    ("Действует", date(2026, 12, 7), "Просрочена"), ("Действует", date(2026, 12, 8), "До 30 дней"),
    ("Действует", date(2027, 6, 1), "Действует"),
    ("Не используется", date(2026, 12, 7), "Не используется"),      # состояние не по дате остаётся
    ("Поверка не подтверждена", None, "Поверка не подтверждена"),
])
def test_shown_status_derives_from_the_date_only_for_active(status, due, shown):
    assert shown_status(status, due, datetime(2026, 12, 8, 12, tzinfo=SHOP_TZ)) == shown


def test_undated_record_keeps_its_status():
    assert shown_status("Действует", date(2020, 1, 1), datetime(2026, 12, 8), dated=False) == "Действует"
