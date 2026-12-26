"""Shared SQLAlchemy metadata and append-only persistence adapters."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from datetime import datetime, timedelta
import sqlite3
from typing import Any
from uuid import UUID

from sqlalchemy import JSON, DateTime, Integer, String, Text, Uuid, event, inspect, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError, IntegrityError, InvalidRequestError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, SessionTransaction, mapped_column
from sqlalchemy.orm.exc import StaleDataError

from .clock import SHOP_TZ, shop_ahead, shop_wall
from .events import AuditEvent, OutboxMessage
from .identity import Actor


class Base(DeclarativeBase):
    pass


def shop_zone_session(dbapi_connection, _record) -> None:
    """The session zone is the shop zone, set on every new PostgreSQL connection: it reads naive values written into
    timestamptz (a verification date) and hands timestamptz back in it, so neither may depend on the server's
    `postgresql.conf` (initdb wrote the host zone there) nor on a `PGTZ` left in the container — libpq applies that after
    the startup options. Autocommit, so a later rollback of the first transaction cannot undo it."""
    autocommit = dbapi_connection.autocommit
    dbapi_connection.autocommit = True
    try:
        with dbapi_connection.cursor() as cursor:
            cursor.execute("SELECT set_config('TimeZone', %s, false)", (SHOP_TZ.key,))
    finally:
        dbapi_connection.autocommit = autocommit


def wall_stamp_of(moment: str) -> Callable[[Any], datetime | None]:
    """Column default of an issued document's stamp (0271): the shop wall clock of the row's own `moment` at insert (none —
    not issued), so no writer can forget it. A row is stamped once — the default never runs on update."""
    def stamp(context: Any) -> datetime | None:
        value = context.get_current_parameters().get(moment)
        return shop_wall(value) if value is not None else None
    return stamp


class AuditEventRow(Base):
    __tablename__ = "audit_events"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    aggregate_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    actor_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    actor_name: Mapped[str] = mapped_column(String(255), nullable=False)
    actor_department: Mapped[str] = mapped_column(String(255), nullable=False)
    occurred_at: Mapped[Any] = mapped_column(DateTime(timezone=True), nullable=False)
    details: Mapped[dict] = mapped_column(JSON, nullable=False)


class OutboxMessageRow(Base):
    __tablename__ = "outbox_messages"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    topic: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    created_at: Mapped[Any] = mapped_column(DateTime(timezone=True), nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    published_at: Mapped[Any | None] = mapped_column(DateTime(timezone=True))
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_attempt_at: Mapped[Any | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    dead_lettered_at: Mapped[Any | None] = mapped_column(DateTime(timezone=True))


class StockVersionConflict(StaleDataError):
    """A stock row (procurement line, «Со склада» cover, warehouse lot) changed after this transaction read it.

    The compare-and-swap of `add()` lost: nothing of the command may be written, the caller rolls back and the API
    answers 409 (after its single retry). It subclasses StaleDataError only so the existing 409 / retry / outbox
    handlers keep catching it; callers name this type, never the SQLAlchemy one."""


RETRY_SQLSTATES = frozenset({"40P01", "40001"})  # deadlock_detected, serialization_failure


def lost_race(error: Exception) -> bool:
    """Of two operations at once the database itself stopped this one: a unique key, a row version, a deadlock or a
    serialization failure. Its transaction is rolled back, nothing of it was written, and a repeat can succeed."""
    if isinstance(error, (IntegrityError, StaleDataError)):
        return True
    origin = getattr(error, "orig", None)
    return isinstance(error, DBAPIError) and (
        getattr(origin, "sqlstate", None) or getattr(origin, "pgcode", None)) in RETRY_SQLSTATES


_READ_VERSIONS = "erp_read_versions"


def track_read_versions(row_class: type) -> None:
    """Remember, per database transaction, the version each `row_class` row had when the session first read it.

    `get()` hands out a domain snapshot and lets the ORM row go; `add()` fetches the row again. Without this record a
    commit by someone else in between would be the version `add()` checks against, and the stale snapshot would
    overwrite it (audit F01). The record outlives the row in the identity map and is dropped when the transaction
    ends."""

    def remember(row: Any, session: Session | None) -> None:
        version = inspect(row).dict.get("version")
        if session is not None and version is not None:
            session.info.setdefault(_READ_VERSIONS, {}).setdefault((type(row), row.id), version)

    @event.listens_for(row_class, "load")
    def _loaded(row, context):
        remember(row, context.session)

    @event.listens_for(row_class, "refresh")
    def _refreshed(row, context, attrs):
        if attrs is None or "version" in attrs:
            remember(row, context.session)


def check_read_version(session: Session, stored: Any, incoming_version: int) -> None:
    """Compare-and-swap before `add()` copies a snapshot onto its stored row: the row must still have the version this
    transaction read it at, and the snapshot may not carry an older version than the row (a stale snapshot written
    after a newer one). A concurrent commit that lands after this check is refused by the ORM's version-guarded
    UPDATE at flush."""
    read = session.info.get(_READ_VERSIONS, {}).get((type(stored), stored.id))
    if (read is not None and stored.version != read) or incoming_version < stored.version:
        raise StockVersionConflict(
            f"{stored.__tablename__} {stored.id}: прочитана версия {read}, сейчас {stored.version}, "
            f"записывается {incoming_version}"
        )


def note_written_version(session: Session, stored: Any) -> None:
    """After `add()`: the transaction's own write is the version its later reads and writes compare against."""
    session.info.setdefault(_READ_VERSIONS, {})[(type(stored), stored.id)] = stored.version


@event.listens_for(Session, "after_transaction_end")
def _forget_read_versions(session: Session, transaction: SessionTransaction) -> None:
    if transaction.parent is None:
        session.info.pop(_READ_VERSIONS, None)


_PURGE_REASON = "erp.allow_purge"  # the setting the delete guards of migration 0273 read


@event.listens_for(Engine, "connect")
def _purge_reason_for_sqlite(dbapi_connection, record) -> None:
    """SQLite has no session settings: there the guards ask the connection itself, through a function."""
    if isinstance(dbapi_connection, sqlite3.Connection):
        info = record.info
        dbapi_connection.create_function("erp_allow_purge", 0, lambda: info.get(_PURGE_REASON))


@contextmanager
def purge_allowed(session: Session, reason: str) -> Iterator[None]:
    """The only way past the delete guards of a project's journal, the work-time log and the baseline lines (0273): rows
    deleted inside the block pass, in this transaction and nowhere else. It opens no UPDATE and no other evidence table.
    `reason` names the purge; what was removed the caller writes to the audit journal. Blocks do not nest."""
    if not reason.strip():
        raise ValueError("A purge of history rows needs its reason")
    if session.get_bind().dialect.name == "postgresql":
        setting = text(f"SELECT set_config('{_PURGE_REASON}', :reason, true)")  # true — SET LOCAL
        session.execute(setting, {"reason": reason})
        try:
            yield
        except BaseException:
            # A failed statement has broken the transaction: it can only roll back, and the setting goes with it.
            with suppress(DBAPIError, InvalidRequestError):
                session.execute(setting, {"reason": ""})
            raise
        session.execute(setting, {"reason": ""})
        return
    info = session.connection().info
    info[_PURGE_REASON] = reason
    try:
        yield
    finally:
        del info[_PURGE_REASON]


class SqlAlchemyAuditRepository:
    def __init__(self, session: Session):
        self.session = session

    def add(self, event: AuditEvent) -> None:
        self.session.add(
            AuditEventRow(
                id=event.id,
                aggregate_id=event.aggregate_id,
                event_type=event.event_type,
                actor_id=event.actor.id,
                actor_name=event.actor.name,
                actor_department=event.actor.department,
                occurred_at=event.occurred_at,
                details=event.details,
            )
        )

    def for_aggregate(self, aggregate_id: UUID, event_types: tuple[str, ...]) -> list[AuditEvent]:
        """The events of one aggregate of these types, oldest first — read in the caller's transaction, so what this
        unit of work wrote is seen too."""
        rows = self.session.scalars(
            select(AuditEventRow)
            .where(AuditEventRow.aggregate_id == aggregate_id, AuditEventRow.event_type.in_(event_types))
            .order_by(AuditEventRow.occurred_at, AuditEventRow.id)
        )
        return [
            AuditEvent(
                id=row.id, aggregate_id=row.aggregate_id, event_type=row.event_type,
                actor=Actor(id=row.actor_id, name=row.actor_name, department=row.actor_department),
                occurred_at=row.occurred_at, details=dict(row.details or {}),
            )
            for row in rows
        ]


class SqlAlchemyOutboxRepository:
    def __init__(self, session: Session):
        self.session = session

    def add(self, message: OutboxMessage) -> None:
        self.session.add(
            OutboxMessageRow(
                id=message.id,
                topic=message.topic,
                idempotency_key=message.idempotency_key,
                created_at=message.created_at,
                payload=message.payload,
            )
        )

    def by_idempotency_key(self, idempotency_key: str) -> OutboxMessage | None:
        row = self.session.scalar(
            select(OutboxMessageRow).where(
                OutboxMessageRow.idempotency_key == idempotency_key,
            )
        )
        return _outbox_domain(row) if row is not None else None

    def next_unpublished(self, topic: str, now: datetime) -> OutboxMessage | None:
        statement = (
            select(OutboxMessageRow)
            .where(
                OutboxMessageRow.topic == topic,
                OutboxMessageRow.published_at.is_(None),
                OutboxMessageRow.dead_lettered_at.is_(None),
                (
                    OutboxMessageRow.next_attempt_at.is_(None)
                    | (OutboxMessageRow.next_attempt_at <= now)
                ),
            )
            .order_by(OutboxMessageRow.created_at, OutboxMessageRow.id)
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        row = self.session.scalar(statement)
        return _outbox_domain(row) if row is not None else None

    def mark_published(self, message_id: UUID, published_at: datetime) -> None:
        row = self.session.get(OutboxMessageRow, message_id)
        if row is None:
            raise KeyError(f"Outbox message not found: {message_id}")
        row.published_at = published_at
        row.last_error = None
        row.next_attempt_at = None

    def mark_failed(
        self,
        message_id: UUID,
        failed_at: datetime,
        error: str,
        *,
        max_attempts: int = 5,
    ) -> None:
        row = self.session.get(OutboxMessageRow, message_id)
        if row is None:
            raise KeyError(f"Outbox message not found: {message_id}")
        row.attempt_count += 1
        row.last_error = error[:1000]
        if row.attempt_count >= max_attempts:
            row.dead_lettered_at = failed_at
            row.next_attempt_at = None
            return
        delay_seconds = min(2 ** row.attempt_count, 300)
        row.next_attempt_at = shop_ahead(failed_at, timedelta(seconds=delay_seconds))


def _outbox_domain(row: OutboxMessageRow) -> OutboxMessage:
    return OutboxMessage(
        id=row.id,
        topic=row.topic,
        idempotency_key=row.idempotency_key,
        created_at=row.created_at,
        payload=row.payload,
    )


def create_schema(engine: Engine) -> None:
    # Import table owners before materializing the shared metadata.
    from app.modules.identity import infrastructure as _identity  # noqa: F401
    from app.modules.procurement import infrastructure as _procurement  # noqa: F401
    from app.modules.requests import infrastructure as _requests  # noqa: F401
    from app.modules.receiving import infrastructure as _receiving  # noqa: F401
    from app.modules.warehouse import infrastructure as _warehouse  # noqa: F401
    from app.modules.fulfillment import infrastructure as _fulfillment  # noqa: F401
    from app.modules.production import infrastructure as _production  # noqa: F401
    from app.modules.production import downtime_infrastructure as _production_downtime  # noqa: F401
    from app.modules.production import machines as _production_machines  # noqa: F401
    from app.modules.production import marking_outside as _production_marking_outside  # noqa: F401
    from app.modules.production import vna_check_infrastructure as _production_vna_checks  # noqa: F401
    from app.modules.production import vna_session_infrastructure as _production_vna_sessions  # noqa: F401
    from app.modules.production import vna_port_cables as _production_vna_port_cables  # noqa: F401
    from app.modules.production import instrument_concession_infrastructure as _production_concessions  # noqa: F401
    from app.modules.shipping import infrastructure as _shipping  # noqa: F401
    from app.modules.references import infrastructure as _references  # noqa: F401
    from app.modules.operations import infrastructure as _operations  # noqa: F401
    from app.modules.techcards import assembly_drafts_infrastructure as _assembly_drafts  # noqa: F401
    from app.modules.techcards import generator_drafts_infrastructure as _generator_drafts  # noqa: F401

    Base.metadata.create_all(engine)
