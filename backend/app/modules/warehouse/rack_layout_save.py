"""«Сохранить раскладку» as one transaction (STK-03): lock the layout, read the lots, refuse a layout that would leave
lots on removed places, write the layout and its journal line — all in the warehouse unit of work's session, so no
lot can land on a removed place between the check and the save of this transaction."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from sqlalchemy import select, text

from app.shared.events import AuditEvent
from app.shared.persistence import OutboxMessageRow
# The shared lock and the layout in force live in app/shared («Приёмка» takes them too); re-exported for the warehouse.
from app.shared.rack_layout_lock import RACK_LAYOUT_LOCK_KEY, is_postgres, rack_layout_held  # noqa: F401
from app.shared.warehouse_location import RackLayout, forget_rack_layout

from .domain import WarehouseValidationError
from .infrastructure import WarehouseRackLayoutRow
from .rack_check import orphaned_lots, orphaned_receiving, orphaned_text

def lock_rack_layout(session) -> WarehouseRackLayoutRow | None:
    """Serialize layout saves: on PostgreSQL the advisory lock plus the row lock; SQLite has one writer anyway."""
    if is_postgres(session):
        session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": RACK_LAYOUT_LOCK_KEY})
    return session.get(WarehouseRackLayoutRow, 1, with_for_update=True)


@dataclass(frozen=True)
class PendingArrival:
    grn: str
    package: str
    warehouse: str
    storage_location: str


def pending_arrivals(session) -> list[PendingArrival]:
    """Places of `warehouse.received` messages still in the outbox: the «Приёмка» line is handed over, its lot is not
    created yet. `dispatch_next_warehouse_received` checks the place against the layout, so a layout save must keep
    it (a dead-lettered message is not retried and does not count)."""
    rows = session.scalars(select(OutboxMessageRow.payload).where(
        OutboxMessageRow.topic == "warehouse.received",
        OutboxMessageRow.published_at.is_(None),
        OutboxMessageRow.dead_lettered_at.is_(None),
    ))
    return [PendingArrival(str(payload.get("grn") or ""), str(payload.get("package") or ""),
                           str(payload.get("warehouse") or ""), str(payload.get("storage_location") or ""))
            for payload in rows if str((payload or {}).get("storage_location") or "").strip()]


def save_rack_layout_checked(
    uow, layout: RackLayout, event: AuditEvent, receiving_places: Callable[[object], Iterable[object]] | None = None,
) -> None:
    """`receiving_places(session)` — «Приёмка» lines with a place not on stock yet (`workflows.stock_receipt`), read in
    the same transaction; None — no receiving module wired."""
    with uow:
        session = uow.session
        row = lock_rack_layout(session)
        # Read after the lock, in the same transaction, along the flow of goods: «Приёмка» lines, then their messages
        # in the outbox, then the lots. A line handed over between two reads, or a message turned into a lot, is then
        # seen in the later list (each read sees what committed before it), never in neither.
        waiting = orphaned_receiving(receiving_places(session), layout) if receiving_places is not None else []
        arriving = orphaned_receiving(pending_arrivals(session), layout)
        orphans = orphaned_lots(uow.warehouse.every(), layout)
        if orphans or waiting or arriving:
            raise WarehouseValidationError(orphaned_text(orphans, waiting, arriving))
        if row is None:
            row = WarehouseRackLayoutRow(id=1)
            session.add(row)
        row.racks = layout.racks
        row.shelves = layout.shelves
        row.per_rack = {str(rack): count for rack, count in sorted(layout.per_rack.items())}
        row.updated_at = event.occurred_at
        row.updated_by = event.actor.name
        uow.audit.add(event)
        uow.commit()
    forget_rack_layout()
