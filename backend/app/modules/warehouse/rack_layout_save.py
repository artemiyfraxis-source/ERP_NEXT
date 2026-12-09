"""«Сохранить раскладку» as one transaction (STK-03): lock the layout, read the lots, refuse a layout that would leave
lots on removed places, write the layout and its journal line — all in the warehouse unit of work's session, so no
lot can land on a removed place between the check and the save of this transaction."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from sqlalchemy import text

from app.shared.events import AuditEvent
from app.shared.warehouse_location import RackLayout, forget_rack_layout

from .domain import WarehouseValidationError
from .infrastructure import WarehouseRackLayoutRow
from .rack_check import orphaned_lots, orphaned_receiving, orphaned_text

# pg_advisory_xact_lock key of the rack layout. The save takes it exclusively; a writer of places (receipt, quick
# entry, move) that takes it shared (pg_advisory_xact_lock_shared) cannot interleave with a layout save.
RACK_LAYOUT_LOCK_KEY = 0x5241434B  # «RACK»


def _postgres(session) -> bool:
    return session.get_bind().dialect.name == "postgresql"


def lock_rack_layout(session) -> WarehouseRackLayoutRow | None:
    """Serialize layout saves: on PostgreSQL the advisory lock plus the row lock; SQLite has one writer anyway."""
    if _postgres(session):
        session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": RACK_LAYOUT_LOCK_KEY})
    return session.get(WarehouseRackLayoutRow, 1, with_for_update=True)


def share_rack_layout_lock(uow) -> None:
    """A writer of lot places, inside its open unit of work and before it checks a place: on PostgreSQL take the
    layout lock shared (until the transaction ends), then drop this process's cached layout, so the place is checked
    against the layout as it is now — a save that committed a moment ago is read back, and no save can commit until
    this transaction has. Many writers hold it together; only a layout save waits. A unit of work without a database
    session (test doubles) or SQLite (one writer at a time) needs nothing."""
    session = getattr(uow, "session", None)
    if session is None or not _postgres(session):
        return
    session.execute(text("SELECT pg_advisory_xact_lock_shared(:key)"), {"key": RACK_LAYOUT_LOCK_KEY})
    forget_rack_layout()


def save_rack_layout_checked(
    uow, layout: RackLayout, event: AuditEvent, receiving_places: Callable[[object], Iterable[object]] | None = None,
) -> None:
    """`receiving_places(session)` — «Приёмка» lines with a place not on stock yet (`workflows.stock_receipt`), read in
    the same transaction; None — no receiving module wired."""
    with uow:
        session = uow.session
        row = lock_rack_layout(session)
        orphans = orphaned_lots(uow.warehouse.every(), layout)  # read after the lock, in the same transaction
        waiting = orphaned_receiving(receiving_places(session), layout) if receiving_places is not None else []
        if orphans or waiting:
            raise WarehouseValidationError(orphaned_text(orphans, waiting))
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
