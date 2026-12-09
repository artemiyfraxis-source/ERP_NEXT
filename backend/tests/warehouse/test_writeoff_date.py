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
from app.shared.clock import MOSCOW
from app.shared.events import AuditEvent
from tests.factories import Actor
from tests.warehouse.test_api import warehouse_api  # noqa: F401 — fixture

TODAY = date(2026, 9, 21)  # the warehouse_api clock: 21.09.2026 12:00


def _received(lot: StockLot, at: datetime) -> None:
    """The lot's arrival event, as the quick entry / «Приёмка» writes it."""
    with app.state.warehouse_uow_factory() as uow:
        uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=lot.id, event_type="warehouse.manually_received",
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
    _received(lot, datetime(2026, 9, 8, 10, 0, tzinfo=MOSCOW))

    response = _write_off(client, lot, day)

    assert response.status_code == 422
    assert response.json()["detail"] == detail
    assert _journal_days() == []


@pytest.mark.parametrize("day", ["2026-09-08", "2026-09-15", "2026-09-21", None])
def test_a_date_from_the_receipt_day_to_today_is_written(warehouse_api, day):  # noqa: F811
    client, lot = warehouse_api
    _received(lot, datetime(2026, 9, 8, 10, 0, tzinfo=MOSCOW))

    response = _write_off(client, lot, day)

    assert response.status_code == 200, response.text
    assert _journal_days() == [date.fromisoformat(day) if day else TODAY]


@pytest.mark.parametrize(("moment", "day"), [
    (datetime(2026, 9, 7, 22, 30, tzinfo=UTC), date(2026, 9, 8)),  # 01:30 in Moscow
    (datetime(2026, 9, 7, 20, 30, tzinfo=UTC), date(2026, 9, 7)),
    (datetime(2026, 9, 8, 1, 30), date(2026, 9, 8)),  # SQLite keeps the wall clock it was written with
    (None, None),
])
def test_the_receipt_day_is_the_moscow_day(moment, day):
    uow = SimpleNamespace(warehouse=SimpleNamespace(received_at=lambda lot_id: moment))

    assert _received_day(uow, uuid4()) == day
    assert _received_day(SimpleNamespace(warehouse=SimpleNamespace()), uuid4()) is None  # a repository without it


def test_a_lot_without_an_arrival_event_is_bounded_by_today_only(warehouse_api):  # noqa: F811
    client, lot = warehouse_api  # the fixture's lot is put on stock directly: no arrival event

    assert _write_off(client, lot, (TODAY + timedelta(days=1)).isoformat()).status_code == 422
    assert _write_off(client, lot, "2026-01-02").status_code == 200


def test_without_a_date_a_workflow_write_off_is_dated_now(warehouse_api):  # noqa: F811
    """Workflow write-offs (kitting, misreceipt) send no ДАТА: the row is dated now, nothing to check."""
    _, lot = warehouse_api
    _received(lot, datetime(2026, 9, 21, 11, 0, tzinfo=MOSCOW))
    command = WriteOffCommand(lot_id=lot.id, expected_version=lot.version, quantity=Decimal("1"), purpose="713К.4",
                              reason="", actor=Actor(name="Кладовщик", department="Склад"),
                              now=datetime(2026, 9, 21, 12, 0))

    updated = write_off(command, app.state.warehouse_uow_factory())

    assert updated.written_off == Decimal("1")
    with pytest.raises(WarehouseValidationError, match="позже сегодняшней"):
        write_off(replace(command, expected_version=updated.version, entry_date=date(2026, 9, 22), writeoff_id=uuid4()),
                  app.state.warehouse_uow_factory())
