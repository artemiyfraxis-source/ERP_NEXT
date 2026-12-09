"""The rack layout lock every writer of a storage place shares (STK-03): the warehouse layout save takes it
exclusively; a writer of places — the warehouse's own commands, the outbox handler that puts a delivery on stock, and
«Приёмка» placing a line — takes it shared, then reads the saved layout with its own session and checks places against
that, past the process cache. Here in `app/shared` so «Приёмка» uses it without importing the warehouse module; the
warehouse registers the reader of its layout table (`set_saved_rack_layout_reader`)."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager

from sqlalchemy import inspect, text

from app.shared.warehouse_location import RackLayout, current_rack_layout, rack_layout_in_force

# pg_advisory_xact_lock key of the rack layout («RACK»).
RACK_LAYOUT_LOCK_KEY = 0x5241434B


def is_postgres(session) -> bool:
    return session.get_bind().dialect.name == "postgresql"


# The warehouse registers how a session reads its saved layout (`SqlAlchemyRackLayoutStore.read`) at start, next to
# `set_rack_layout_loader`: the table and its shape stay the warehouse's alone. None — nothing registered (a test
# without the warehouse wiring): the cached layout applies.
_saved_layout_reader: Callable[[object], RackLayout | None] | None = None


def set_saved_rack_layout_reader(reader: Callable[[object], RackLayout | None] | None) -> None:
    global _saved_layout_reader
    _saved_layout_reader = reader


def saved_rack_layout(session) -> RackLayout | None:
    """The saved layout as this transaction sees it, by the registered reader; None — never saved, no reader, or a
    SQLite schema of one module (tests) without the warehouse table. PostgreSQL always has it (migrations)."""
    if _saved_layout_reader is None:
        if is_postgres(session):
            # A new entry point without the reader would silently reopen the race the lock closes.
            raise RuntimeError("rack layout reader is not registered")
        return None
    # The session's own connection: an inspector on the engine would check a pooled connection out and back in, and a
    # shared SQLite connection (StaticPool) would roll back the open transaction on check-in.
    if not is_postgres(session) and not inspect(session.connection()).has_table("warehouse_rack_layout"):
        return None
    return _saved_layout_reader(session)


@contextmanager
def rack_layout_held(uow, enabled: bool = True) -> Iterator[None]:
    """A writer of places, inside its open unit of work, around the code that checks a place: on PostgreSQL take the
    layout lock shared (until the transaction ends; many writers together, only a layout save waits), then put the
    layout read with the writer's own session in force for every place check of the block. Never saved — the
    configured layout as before. A unit of work without a database session (test doubles) uses the cached layout."""
    session = getattr(uow, "session", None)
    if not enabled or session is None:
        yield
        return
    if is_postgres(session):
        session.execute(text("SELECT pg_advisory_xact_lock_shared(:key)"), {"key": RACK_LAYOUT_LOCK_KEY})
    with rack_layout_in_force(saved_rack_layout(session) or current_rack_layout()):
        yield
