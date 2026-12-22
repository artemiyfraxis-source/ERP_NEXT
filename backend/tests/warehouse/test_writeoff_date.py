"""STK-02: the ДАТА of a write-off is neither after today nor before the lot came on stock (server side)."""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.main import app
from app.modules.warehouse.application import WriteOffCommand, _received_day, write_off
from app.modules.warehouse.domain import StockLot, WarehouseValidationError
from app.modules.warehouse.infrastructure import WriteOffEntryRow
from app.shared.clock import SHOP_TZ
from app.shared.events import AuditEvent
from tests.factories import Actor
from tests.warehouse.test_api import warehouse_api  # noqa: F401 — fixture

TODAY = date(2026, 9, 21)  # the warehouse_api clock: 21.09.2026 12:00


def _received(lot: StockLot, at: datetime, event_type: str = "warehouse.manually_received") -> None:
    """The lot's arrival event, as the quick entry / «Приёмка» / the SUPPLYMAP transfer writes it."""
    with app.state.warehouse_uow_factory() as uow:
        uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=lot.id, event_type=event_type,
                                 actor=Actor(name="Кладовщик", department="Склад"), occurred_at=at,
                                 details={"grn": lot.grn, "quantity": "10"}))
        uow.commit()


def _write_off(client, lot, day: str | None):
    return client.post(f"/api/stock/batches/{lot.id}/writeoff", json={
        "version": lot.version, "quantity": "1", "purpose": "713К.4", **({"date": day} if day else {}),
    })


def _journal_days():
    with app.state.warehouse_uow_factory() as uow:
        return [row.occurred_at.date() for row in uow.session.scalars(select(WriteOffEntryRow))]


@pytest.mark.parametrize(("day", "detail"), [
    ("2026-09-22", "Дата списания 22.09.2026 позже сегодняшней (21.09.2026)."),
    ("2027-06-01", "Дата списания 01.06.2027 позже сегодняшней (21.09.2026)."),
    ("2026-09-07", "Дата списания 07.09.2026 раньше прихода партии (08.09.2026)."),
    ("1999-01-01", "Дата списания 01.01.1999 раньше прихода партии (08.09.2026)."),
])
def test_a_date_after_today_or_before_the_receipt_is_refused(warehouse_api, day, detail):  # noqa: F811
    client, lot = warehouse_api
    _received(lot, datetime(2026, 9, 8, 10, 0, tzinfo=SHOP_TZ))

    response = _write_off(client, lot, day)

    assert response.status_code == 422
    assert response.json()["detail"] == detail
    assert _journal_days() == []


@pytest.mark.parametrize("day", ["2026-09-08", "2026-09-15", "2026-09-21", None])
def test_a_date_from_the_receipt_day_to_today_is_written(warehouse_api, day):  # noqa: F811
    client, lot = warehouse_api
    _received(lot, datetime(2026, 9, 8, 10, 0, tzinfo=SHOP_TZ))

    response = _write_off(client, lot, day)

    assert response.status_code == 200, response.text
    assert _journal_days() == [date.fromisoformat(day) if day else TODAY]


@pytest.mark.parametrize(("moment", "day"), [
    (datetime(2026, 9, 7, 22, 30, tzinfo=UTC), date(2026, 9, 8)),  # 00:30 shop time (Berlin, summer UTC+2)
    (datetime(2026, 9, 7, 20, 30, tzinfo=UTC), date(2026, 9, 7)),
    (datetime(2026, 9, 8, 1, 30), date(2026, 9, 8)),  # SQLite keeps the wall clock it was written with
    (None, None),
])
def test_the_receipt_day_is_the_shop_day(moment, day):
    uow = SimpleNamespace(warehouse=SimpleNamespace(
        arrival=lambda lot_id: None if moment is None else (moment, "warehouse.received")))

    assert _received_day(uow, uuid4()) == day
    assert _received_day(SimpleNamespace(warehouse=SimpleNamespace()), uuid4()) is None  # a repository without it


def test_a_lot_without_an_arrival_event_is_bounded_by_today_only(warehouse_api):  # noqa: F811
    client, lot = warehouse_api  # the fixture's lot is put on stock directly: no arrival event

    assert _write_off(client, lot, (TODAY + timedelta(days=1)).isoformat()).status_code == 422
    assert _write_off(client, lot, "2026-01-02").status_code == 200


def test_without_a_date_a_workflow_write_off_is_dated_now(warehouse_api):  # noqa: F811
    """Workflow write-offs (kitting, misreceipt) send no ДАТА: the row is dated now, nothing to check."""
    _, lot = warehouse_api
    _received(lot, datetime(2026, 9, 21, 11, 0, tzinfo=SHOP_TZ))
    command = WriteOffCommand(lot_id=lot.id, expected_version=lot.version, quantity=Decimal("1"), purpose="713К.4",
                              reason="", actor=Actor(name="Кладовщик", department="Склад"),
                              now=datetime(2026, 9, 21, 12, 0))

    updated = write_off(command, app.state.warehouse_uow_factory())

    assert updated.written_off == Decimal("1")
    with pytest.raises(WarehouseValidationError, match="позже сегодняшней"):
        write_off(replace(command, expected_version=updated.version, entry_date=date(2026, 9, 22), writeoff_id=uuid4()),
                  app.state.warehouse_uow_factory())


def test_a_lot_carried_over_from_the_sheets_names_the_transfer(warehouse_api):  # noqa: F811
    client, lot = warehouse_api
    _received(lot, datetime(2026, 9, 5, 10, 0, tzinfo=SHOP_TZ), "warehouse.legacy_imported")

    response = _write_off(client, lot, "2026-09-01")

    assert response.status_code == 422
    assert response.json()["detail"] == "Дата списания 01.09.2026 раньше переноса партии в ERP (05.09.2026)."


def test_a_row_dated_the_receipt_day_is_never_journaled_before_the_receipt(warehouse_api):  # noqa: F811
    """Received 20.09 at 15:00, written off «20.09» on 21.09 at 12:00: the row is 20.09 15:00:01, not 20.09 12:00
    (a balance below zero at that moment), and the journal lists it above the receipt, not under it."""
    client, lot = warehouse_api
    _received(lot, datetime(2026, 9, 20, 15, 0, tzinfo=SHOP_TZ))

    assert _write_off(client, lot, "2026-09-20").status_code == 200
    with app.state.warehouse_uow_factory() as uow:
        [row] = uow.session.scalars(select(WriteOffEntryRow))
        assert row.occurred_at.replace(tzinfo=None) == datetime(2026, 9, 20, 15, 0, 1)
    rows = client.get("/api/stock/journal", params={"q": lot.grn}).json()["rows"]
    assert [row["kind"] for row in rows] == ["Списание", "Приход"]  # newest first: the write-off after the receipt


def test_a_receipt_in_the_last_second_keeps_the_row_on_its_day():
    """Received 20.09 at 23:59:59: «+1 s» would cross into 21.09 — the row stays at 20.09 23:59:59."""
    from app.modules.warehouse.application import _dated_back

    arrived = datetime(2026, 9, 20, 23, 59, 59, tzinfo=SHOP_TZ)
    assert _dated_back(date(2026, 9, 20), datetime(2026, 9, 21, 10, 0, tzinfo=SHOP_TZ), arrived) == datetime(
        2026, 9, 20, 23, 59, 59, 999999, tzinfo=SHOP_TZ)
    assert _dated_back(date(2026, 9, 20), datetime(2026, 9, 21, 10, 0, tzinfo=SHOP_TZ),
                       datetime(2026, 9, 20, 15, 0, tzinfo=SHOP_TZ)) == datetime(2026, 9, 20, 15, 0, 1, tzinfo=SHOP_TZ)


def test_a_receipt_a_fraction_before_midnight_is_never_written_off_before_itself():
    from app.modules.warehouse.application import _dated_back

    arrived = datetime(2026, 9, 20, 23, 59, 59, 300000, tzinfo=SHOP_TZ)
    moment = _dated_back(date(2026, 9, 20), datetime(2026, 9, 21, 10, 0, tzinfo=SHOP_TZ), arrived)
    assert moment >= arrived and moment.date() == date(2026, 9, 20)
