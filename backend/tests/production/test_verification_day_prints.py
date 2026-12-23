"""Дата поверки там, где её печатают и показывают. PostgreSQL отдаёт запись, сделанную до 22.12.2026, моментом с поясом —
22:00 (летом 23:00) ПРЕДЫДУЩЕГО дня цеха; `.date()` напечатал бы поверку на день раньше. SQLite отдаёт время без пояса и этой
ошибки не показывает, поэтому сюда значения приходят с поясом."""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.modules.production.instrument_characterization import characterization
from app.modules.production.instrument_passport import passport_pdf
from app.modules.production.instrument_passport_sheet import card_sheet, verification_state
from app.modules.production.instrument_public import PublicVerification, public_passport
from app.modules.production.rf_interfaces import RfDetails
from app.modules.production.traceability import InstrumentCategory, InstrumentKind, InstrumentStatus, MeasurementInstrument
from app.shared.clock import SHOP_TZ
from tests.production.test_instrument_passport import _pdf_text, instrument, measured_file, rf

# (проведена, до) и их запись прежней сессией базы: полночь UTC+3 = 21:00 UTC накануне.
DATES = [(date(2025, 12, 10), date(2026, 12, 9)), (date(2026, 7, 2), date(2027, 7, 1)), (date(2026, 3, 29), date(2027, 3, 28))]


def stored(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, 21, tzinfo=UTC).astimezone(SHOP_TZ) - timedelta(days=1)


def meter(done: date, due: date) -> MeasurementInstrument:
    return MeasurementInstrument(
        id=uuid4(), version=1, inventory_number="СИ.900", name="Мультиметр цифровой", instrument_type="Мультиметр",
        verification_number="С-1", verified_at=stored(done), verification_due=stored(due), status=InstrumentStatus.ACTIVE,
        kind=InstrumentKind.MEASURING, category=InstrumentCategory.MEASURING, serial_number="700001")


@pytest.fixture(params=DATES, ids=lambda pair: str(pair[1]))
def case(request):
    done, due = request.param
    item = meter(done, due)
    assert item.verification_due.date() == due - timedelta(days=1)   # голая дата ошиблась бы на день
    return item, done, due


def test_the_label_prints_the_written_date(case):
    from app.workflows.instrument_labels import _content

    item, _done, due = case
    text = str(_content(item, today=due))
    assert f"Поверка до {due:%d.%m.%Y}" in text and f"{due - timedelta(days=1):%d.%m.%Y}" not in text
    assert "просрочена" not in text                                         # последний день — ещё действует


def test_the_public_passport_shows_the_written_dates(case):
    item, done, due = case
    assert public_passport(item, RfDetails(), None, today=due).verification == PublicVerification("С-1", done, due)


def test_the_registry_sheet_prints_the_written_dates_and_state(case):
    item, done, due = case
    text = repr(card_sheet(item, RfDetails(), generated=datetime(due.year, due.month, due.day, 23, 30, tzinfo=SHOP_TZ)))
    assert f"{done:%d.%m.%Y}" in text and f"действительна до {due:%d.%m.%Y}" in text
    assert f"{due - timedelta(days=1):%d.%m.%Y}" not in text
    assert (verification_state(item, due), verification_state(item, due + timedelta(days=1))) == ("Поверен", "Поверка просрочена")


def test_the_adapter_passport_prints_the_written_date_of_its_vna(case):
    _item, _done, due = case
    data = characterization(measured_file(header="! VNA serial=700002; ACM serial=700003\n! captured=2026-11-16T12:30:00+01:00\n",
                                          name="Замер ВАЦ S50180.s2p"))
    vna = replace(instrument(), id=uuid4(), inventory_number="СИ.901", name="Анализатор цепей векторный Планар S50180",
                  serial_number="700002", kind=InstrumentKind.MEASURING, verification_due=stored(due))
    text = _pdf_text(passport_pdf(instrument(), rf(), data, generated=datetime(2026, 12, 4, 14, 51), registry=(vna,)))
    assert f"Поверка ВАЦ до {due:%d.%m.%Y}" in text


def test_the_coax_passport_and_the_registry_api_name_the_written_dates(case):
    from app.modules.production.api import instrument_result
    from app.workflows.coax_passport_pdf import instrument_text
    from app.workflows.coax_vswr_api import _instrument_result

    item, done, due = case
    payload = _instrument_result(item)
    assert (payload["verified_at"], payload["verification_due"]) == (done.isoformat(), due.isoformat())
    assert f"поверка до {due:%d.%m.%Y}" in instrument_text(payload)
    shown = instrument_result(item, now=datetime(due.year, due.month, due.day, 23, 30, tzinfo=SHOP_TZ))
    assert (shown["verified_at"], shown["verification_due"], shown["validity"]) == (done.isoformat(), due.isoformat(), "soon")


def test_home_today_counts_and_names_the_written_date(case):
    from app.workflows.home_today_api import VERIFICATION_SOON_DAYS, _instruments

    item, _done, due = case
    rows = [SimpleNamespace(inventory_number=item.inventory_number, name=item.name, verification_due=item.verification_due)]
    session = SimpleNamespace(execute=lambda _query: SimpleNamespace(all=lambda: rows))
    found = _instruments(session, due)
    assert found["count"] == 1 and found["date"] == due.isoformat() and found["overdue"] is False
    assert _instruments(session, due + timedelta(days=1))["overdue"] is True
    assert _instruments(session, due - timedelta(days=VERIFICATION_SOON_DAYS + 1))["count"] == 0


def test_the_machine_card_names_the_written_dates(case):
    from app.workflows.equipment_instruments import instrument_passports

    item, done, due = case
    unit = uuid4()
    session = SimpleNamespace(execute=lambda _statement: [(unit, item)])
    shown = instrument_passports(session, [unit])[unit]
    assert (shown["verified_at"], shown["verification_due"]) == (done.isoformat(), due.isoformat())
