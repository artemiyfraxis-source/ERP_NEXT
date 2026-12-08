"""«Сохранить раскладку» as one transaction (STK-03): lock the layout, read the lots, refuse a layout that would leave
lots on removed places, write the layout and its journal line — all in the warehouse unit of work's session, so no
lot can land on a removed place between the check and the save of this transaction."""

from __future__ import annotations

from sqlalchemy import text

from app.shared.events import AuditEvent
from app.shared.warehouse_location import RackLayout, forget_rack_layout

from .domain import WarehouseValidationError
from .infrastructure import WarehouseRackLayoutRow
from .rack_check import orphaned_lots, orphaned_text

# pg_advisory_xact_lock key of the rack layout. The save takes it exclusively; a writer of places (receipt, quick
# entry, move) that takes it shared (pg_advisory_xact_lock_shared) cannot interleave with a layout save.
RACK_LAYOUT_LOCK_KEY = 0x5241434B  # «RACK»


def lock_rack_layout(session) -> WarehouseRackLayoutRow | None:
    """Serialize layout saves: on PostgreSQL the advisory lock plus the row lock; SQLite has one writer anyway."""
    if session.get_bind().dialect.name == "postgresql":
        session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": RACK_LAYOUT_LOCK_KEY})
    return session.get(WarehouseRackLayoutRow, 1, with_for_update=True)


def save_rack_layout_checked(uow, layout: RackLayout, event: AuditEvent) -> None:
    with uow:
        session = uow.session
        row = lock_rack_layout(session)
        orphans = orphaned_lots(uow.warehouse.every(), layout)  # read after the lock, in the same transaction
        if orphans:
            raise WarehouseValidationError(orphaned_text(orphans))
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
