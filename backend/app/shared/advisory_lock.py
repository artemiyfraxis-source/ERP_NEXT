"""One holder at a time across every process that shares the database: the API's worker processes
(ERP_API_WORKERS > 1, deploy/README.md «Ядра и память»), the outbox worker and the one-off CLIs.

PostgreSQL: a session-level advisory lock on a connection of its own, in AUTOCOMMIT, so nothing stays «idle in
transaction» while the holder works; the server drops the lock by itself when the connection dies. Elsewhere (SQLite:
tests, the local preview, the shop PC — always a single process) a process lock per key stands in."""

from __future__ import annotations

import hashlib
import logging
import threading
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Connection, Engine, text
from sqlalchemy.orm import Session

from app.shared.project_number import normalize_project_number

log = logging.getLogger(__name__)
_guard = threading.Lock()
_local: dict[int, tuple[threading.Lock, int]] = {}  # key → (lock, holders and waiters)


def lock_key(namespace: str, value: object) -> int:
    """A stable signed 64-bit key (PostgreSQL bigint) for `namespace:value`."""
    digest = hashlib.sha256(f"{namespace}:{value}".encode("utf-8")).digest()
    return int.from_bytes(digest[:8], byteorder="big", signed=True)


def lock_project_run(session: Session, project: str) -> None:
    """Serialize run-source writes and progress reads until THIS session commits or rolls back.

    SQLite has no advisory locks: the progress writer must start BEGIN IMMEDIATE before reading sources;
    its database write lock then excludes the other SQLite writers. No process-local lock stands in for this.
    """
    if session.get_bind().dialect.name == "postgresql":
        with session.no_autoflush:
            session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {
                "key": lock_key("project-kb-run", normalize_project_number(project)),
            })


def try_lock_project_run(session: Session, project: str) -> bool:
    """`lock_project_run` that does not queue: False when another transaction holds the project now."""
    if session.get_bind().dialect.name != "postgresql":
        return True
    with session.no_autoflush:
        return bool(session.scalar(text("SELECT pg_try_advisory_xact_lock(:key)"), {
            "key": lock_key("project-kb-run", normalize_project_number(project)),
        }))


def engine_of(bind: Engine | Connection) -> Engine:
    return bind.engine if isinstance(bind, Connection) else bind


@contextmanager
def advisory_lock(bind: Engine | Connection, key: int, *, wait: bool = True) -> Iterator[bool]:
    """Hold `key` for the block. `wait=False` does not queue: the block gets False when someone else holds it."""
    engine = engine_of(bind)
    if engine.dialect.name == "postgresql":
        with engine.connect() as connection:
            connection.execution_options(isolation_level="AUTOCOMMIT")
            if wait:
                connection.execute(text("SELECT pg_advisory_lock(:key)"), {"key": key})
                got = True
            else:
                got = bool(connection.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": key}).scalar())
            try:
                yield got
            finally:
                if got:
                    try:
                        connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})
                    except Exception:  # noqa: BLE001 — a dead connection has released the lock already
                        log.exception("pg_advisory_unlock(%s) failed", key)
        return
    with _guard:
        lock, users = _local.get(key, (threading.Lock(), 0))
        _local[key] = (lock, users + 1)
    try:
        got = lock.acquire(blocking=wait)
        try:
            yield got
        finally:
            if got:
                lock.release()
    finally:
        with _guard:
            lock, users = _local[key]
            if users <= 1:
                del _local[key]
            else:
                _local[key] = (lock, users - 1)


def advisory_lock_held(session: Session, key: int) -> bool:
    """Does anybody hold `key` now. Only looks, on the session's own connection: taking the lock to find out would turn
    away a holder that comes at that very moment with `wait=False`."""
    if session.get_bind().dialect.name == "postgresql":
        # A bigint key is shown as two unsigned halves (objsubid 1).
        return bool(session.scalar(text(
            "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND objsubid = 1 AND granted "
            "AND database = (SELECT oid FROM pg_database WHERE datname = current_database()) "
            "AND ((classid::bigint << 32) | objid::bigint) = :key)"), {"key": key}))
    with _guard:
        entry = _local.get(key)
        return entry is not None and entry[0].locked()
