"""«Сохранить раскладку» as one transaction (STK-03): lock the layout, read the lots, refuse a layout that would leave
lots on removed places, write the layout and its journal line — all in the warehouse unit of work's session, so no
lot can land on a removed place between the check and the save of this transaction."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from sqlalchemy import select, text

from app.shared.events import AuditEvent
from app.shared.persistence import OutboxMessageRow
from app.shared.warehouse_location import (
    RackLayout, current_rack_layout, forget_rack_layout, rack_layout_from_config, rack_layout_in_force,
)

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


def _saved_layout(session) -> RackLayout | None:
    """The saved layout as this transaction sees it (no identity-map copy), None — never saved."""
    row = session.get(WarehouseRackLayoutRow, 1, populate_existing=True)
    if row is None:
        return None
    return rack_layout_from_config({"racks": row.racks, "shelves": row.shelves, "perRack": row.per_rack or {}})


@contextmanager
def rack_layout_held(uow, enabled: bool = True) -> Iterator[None]:
    """A writer of lot places, inside its open unit of work, around the code that checks a place: on PostgreSQL take
    the layout lock shared (until the transaction ends; many writers together, only a layout save waits), then read the
    layout with the writer's own session and put it in force for every place check of this block — past the process
    cache, which another thread without the lock may have filled with a layout older than the last save. Never saved —
    the configured layout as before. A unit of work without a database session (test doubles) checks against the
    cached layout as before."""
    session = getattr(uow, "session", None)
    if not enabled or session is None:
        yield
        return
    if _postgres(session):
        session.execute(text("SELECT pg_advisory_xact_lock_shared(:key)"), {"key": RACK_LAYOUT_LOCK_KEY})
    with rack_layout_in_force(_saved_layout(session) or current_rack_layout()):
        yield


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
        orphans = orphaned_lots(uow.warehouse.every(), layout)  # read after the lock, in the same transaction
        waiting = orphaned_receiving(receiving_places(session), layout) if receiving_places is not None else []
        arriving = orphaned_receiving(pending_arrivals(session), layout)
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
