"""Срок поверки СИ: «до DD.MM.YYYY» — включительно, по московской дате; список показывает статус по дате."""

from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.modules.production.domain import ProductionValidationError
from app.modules.production.instrument_validity import due_day, is_expired, shown_status, stored_due, validity_of
from app.modules.production.traceability import InstrumentKind, InstrumentStatus, MeasurementInstrument
from app.shared.clock import MOSCOW

DUE = datetime(2026, 12, 9)  # хранится как 00:00 дня «до»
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
    (datetime(2026, 12, 8, 23, 59, tzinfo=MOSCOW), False),      # накануне
    (datetime(2026, 12, 9, 0, 0, 1, tzinfo=MOSCOW), False),     # сразу после полуночи последнего дня — было «истекла»
    (datetime(2026, 12, 9, 12, 0, tzinfo=MOSCOW), False),       # сам день «до»
    (datetime(2026, 12, 9, 23, 59, 59, tzinfo=MOSCOW), False),
    (datetime(2026, 12, 10, 0, 0, tzinfo=MOSCOW), True),        # следующий день
    (datetime(2026, 12, 10, 12, 0, tzinfo=MOSCOW), True),
])
def test_due_day_is_inclusive_on_the_moscow_calendar(moment, expired):
    assert refused(moment) is expired


def test_utc_server_clock_uses_the_moscow_date():
    # 23:30 МСК последнего дня = 20:30 UTC того же дня: годен
    assert refused(datetime(2026, 12, 9, 20, 30, tzinfo=UTC)) is False
    # 21:00 UTC = 00:00 МСК следующего дня: истёк (по UTC календарь ещё 9-е)
    assert refused(datetime(2026, 12, 9, 21, 0, tzinfo=UTC)) is True
    assert refused(datetime(2026, 12, 9, 23, 30, tzinfo=UTC)) is True


def test_timezone_aware_due_is_compared_by_its_moscow_date():
    # 2026-12-09T00:00+03:00 — 21:00 UTC 8-го, но срок «до 9-го» по Москве: 9-го ещё действует, 10-го уже нет.
    aware = datetime(2026, 12, 9, tzinfo=MOSCOW)
    assert is_expired(aware, datetime(2026, 12, 9, 23, 30, tzinfo=MOSCOW)) is False
    assert is_expired(aware, datetime(2026, 12, 10, 0, 30, tzinfo=MOSCOW)) is True
    # тот же момент в UTC (8-е 21:00) — всё равно 9-е по Москве
    assert is_expired(datetime(2026, 12, 8, 21, tzinfo=UTC), datetime(2026, 12, 9, 12, tzinfo=MOSCOW)) is False
    assert due_day(datetime(2026, 12, 8, 21, tzinfo=UTC)) == date(2026, 12, 9)


@pytest.mark.parametrize("sent,stored", [
    (datetime(2026, 12, 9, tzinfo=MOSCOW), datetime(2026, 12, 9)),
    (datetime(2026, 12, 8, 21, tzinfo=UTC), datetime(2026, 12, 9)),
    (datetime(2026, 12, 9, 15, 45), datetime(2026, 12, 9)),
    (None, None)])
def test_due_is_stored_as_a_calendar_date(sent, stored):
    assert stored_due(sent) == stored


@pytest.mark.parametrize("days,state", [(-1, "expired"), (0, "soon"), (1, "soon"), (30, "soon"), (31, "valid"), (400, "valid")])
def test_validity_states(days, state):
    today = datetime(2026, 12, 8, 15, 0, tzinfo=MOSCOW)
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
    assert shown_status(status, due, datetime(2026, 12, 8, 12, tzinfo=MOSCOW)) == shown


def test_undated_record_keeps_its_status():
    assert shown_status("Действует", date(2020, 1, 1), datetime(2026, 12, 8), dated=False) == "Действует"
