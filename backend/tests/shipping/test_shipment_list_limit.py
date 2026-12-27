"""Список отправок: предел — только у закрытых и отменённых. «Открытые» и «Мои действия» обещают все незакрытые, сколько бы
времени ни прошло. Прогон — на SQLite и на PostgreSQL (без ERP_TEST_POSTGRES_URL вторая половина пропускается)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from uuid import UUID

from app.modules.shipping.domain import ShipmentStatus
from app.modules.shipping.infrastructure import ShipmentRow, SqlAlchemyShippingUnitOfWork
from tests.shipping.test_customers_postgres import engine, sessions  # noqa: F401

LIMIT = 4
OPEN = [ShipmentStatus.NEW, ShipmentStatus.ASSEMBLED, ShipmentStatus.PACKED, ShipmentStatus.SHIPPED]
DONE = [ShipmentStatus.CLOSED, ShipmentStatus.CANCELLED]


def test_every_unclosed_shipment_is_returned_and_only_the_finished_ones_are_cut(sessions):  # noqa: F811
    """Незакрытых больше предела, и самые давние отправки — среди них; порядок прежний: свежие по дню отправки первыми."""
    specs = [(index, OPEN[index % 4]) for index in range(1, 9)] + [(index, DONE[index % 2]) for index in range(9, 19)] + [(19, ShipmentStatus.SHIPPED)]
    with sessions.begin() as session:
        for index, status in specs:
            created = datetime(2026, 1, 1, 9) + timedelta(days=index)
            session.add(ShipmentRow(
                id=UUID(int=index), number=f"ОТГ-{index}", version=1, created_at=created, status=status.value,
                shipped_at=created.date() if status in (ShipmentStatus.SHIPPED, ShipmentStatus.CLOSED) else None,
                # срок важнее дня заведения: у незакрытой № 2 он раньше всех
                deadline=date(2025, 6, 1) if index == 2 else None,
                customer="ООО «Ромашка»", receiver="", shipping_point="", contact="", phone="", carrier="", upd_number="", upd_url="",
                pl_number="", dn_number="", track_number="", manager="", note="", tk_note="",
            ))
    with SqlAlchemyShippingUnitOfWork(sessions) as uow:
        found = [shipment.id.int for shipment in uow.shipments.list(LIMIT)]
        assert [shipment.id.int for shipment in uow.shipments.list(500)] == [19, *range(18, 2, -1), 1, 2]
    assert found == [19, 18, 17, 16, 15, 8, 7, 6, 5, 4, 3, 1, 2]
