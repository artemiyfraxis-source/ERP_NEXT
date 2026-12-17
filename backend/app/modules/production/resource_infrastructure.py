"""Production-owned resources. The caller owns the transaction and exact identity resolution.

Not activated until all production writers use this store. SQLite callers must begin an
IMMEDIATE transaction before reading; PostgreSQL uses transaction advisory locks.
"""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String, Uuid, delete, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.shared.advisory_lock import lock_key
from app.shared.persistence import Base

from .resource_claims import (
    ResourceConflict, ResourceKey, ResourceKind, ResourceOwner, ResourceWindow, ResourcesBusy, instant,
)


# A machine resource is a БД.ОБ unit (0172): its key is the unit's canonical UUID and `machine_id` the same unit as a
# foreign key, so a held or planned unit can't be deleted and renumbering it changes nothing here.
UNIT_TABLE = "equipment_units.id"
MACHINE_UNIT_CHECK = ("(resource_kind = 'machine' AND machine_id IS NOT NULL)"
                      " OR (resource_kind <> 'machine' AND machine_id IS NULL)")


class ResourceReservationRow(Base):
    __tablename__ = "production_resource_reservations"
    __table_args__ = (
        CheckConstraint("resource_kind IN ('machine', 'person')", name="ck_resource_reservation_kind"),
        CheckConstraint("owner_kind IN ('setup', 'production')", name="ck_resource_reservation_owner"),
        CheckConstraint("finish > start", name="ck_resource_reservation_window"),
        CheckConstraint(MACHINE_UNIT_CHECK, name="ck_resource_reservation_unit"),
    )
    owner_kind: Mapped[str] = mapped_column(String(16), primary_key=True)
    owner_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    resource_kind: Mapped[str] = mapped_column(String(16), primary_key=True)
    resource_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finish: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    machine_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey(UNIT_TABLE, ondelete="RESTRICT", name="fk_resource_reservation_unit"), nullable=True, index=True)


def _aware(value):
    """SQLite отдаёт момент без пояса — это UTC (так пишет replace_plans)."""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class ActiveResourceRow(Base):
    __tablename__ = "production_active_resources"
    __table_args__ = (
        CheckConstraint("resource_kind IN ('machine', 'person')", name="ck_active_resource_kind"),
        CheckConstraint("owner_kind IN ('setup', 'production')", name="ck_active_resource_owner"),
        CheckConstraint(MACHINE_UNIT_CHECK, name="ck_active_resource_unit"),
    )
    # Database uniqueness prevents two owners from holding the same physical resource.
    resource_kind: Mapped[str] = mapped_column(String(16), primary_key=True)
    resource_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    owner_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    owner_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    execution_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    activated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    machine_id: Mapped[UUID | None] = mapped_column(
        Uuid, ForeignKey(UNIT_TABLE, ondelete="RESTRICT", name="fk_active_resource_unit"), nullable=True, index=True)


class ResourceGenerationRow(Base):
    __tablename__ = "production_resource_generation"
    __table_args__ = (
        CheckConstraint("id = 1", name="ck_resource_generation_singleton"),
        CheckConstraint("version >= 0", name="ck_resource_generation_version"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)


# Longest legitimate hold: autoplan preview/apply runs the planner inside the production UoW (~3 s on 90 operations,
# before any DB work). Far past that, the holder is stuck (prod 23.11: a request waiting for itself) — answer 503.
LOCK_WAIT = "30s"
BUSY = "Производство занято другим запросом — повторите позже"
LOCK_NOT_AVAILABLE = "55P03"


def _owned(model, owner):
    return (model.owner_kind == owner.kind, model.owner_id == owner.id)


class SqlAlchemyResourceClaims:
    """No commits, no machine guessing, and no implicit release on replan.

    The transaction-wide global generation lock serializes every resource mutation. This
    intentionally simple lock also makes multi-resource reassignment deadlock-free, covers
    absent keys, and lets an optimizer reject a stale resource-generation snapshot.
    """

    def __init__(self, session: Session):
        self.session = session
        self._held_in = None  # the session transaction that already holds the lock: no repeated round-trips

    def acquire(self):
        """Call at command transaction entry, before any production task/session row locks.

        All writers follow this ordering. Internal calls only retain the already held lock.
        Do not hold it across network requests. SQLite UOWs begin IMMEDIATE before reads.
        A wait longer than LOCK_WAIT raises ResourcesBusy (HTTP 503) instead of queueing every production request
        behind a stuck holder; the caller's transaction is then aborted. The limit covers only this lock: the
        transaction's previous lock_timeout is restored for its row locks.
        """
        if self.session.get_bind().dialect.name == "postgresql":
            if self._held_in is not None and self._held_in is self.session.get_transaction():
                return  # the transaction-level lock lasts until this transaction ends
            with self.session.no_autoflush:
                previous = self.session.scalar(text("SELECT current_setting('lock_timeout')"))
                self.session.execute(text("SELECT set_config('lock_timeout', :wait, true)"), {"wait": LOCK_WAIT})
                try:
                    self.session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {
                        "key": lock_key("production-resources", "generation"),
                    })
                except DBAPIError as error:
                    if getattr(error.orig, "sqlstate", None) == LOCK_NOT_AVAILABLE:
                        raise ResourcesBusy(BUSY) from error
                    raise
                self.session.execute(text("SELECT set_config('lock_timeout', :value, true)"), {"value": previous})
            self._held_in = self.session.get_transaction()

    def generation(self) -> int:
        self.acquire()
        row = self.session.get(ResourceGenerationRow, 1, populate_existing=True)
        if row is None:
            raise ResourceConflict("Реестр занятости ещё не инициализирован")
        return row.version

    def _changed(self):
        row = self.session.get(ResourceGenerationRow, 1, populate_existing=True)
        if row is None:
            raise ResourceConflict("Реестр занятости ещё не инициализирован")
        row.version += 1
        self.session.flush()

    @staticmethod
    def _resources(resources):
        values = tuple(resources)
        if not values or any(not isinstance(item, ResourceKey) for item in values) or len(set(values)) != len(values):
            raise ValueError("Нужен непустой список разных точных ресурсов")
        return values

    def replace_plan(self, owner: ResourceOwner, resources: tuple[ResourceKey, ...], window: ResourceWindow):
        self.replace_plans(((owner, resources, window),))

    def replace_plans(self, plans):
        """Atomically replace a batch, permitting swaps but never dropping active occupancy."""
        plans = tuple((owner, self._resources(resources), window) for owner, resources, window in plans)
        if not plans or any(not isinstance(owner, ResourceOwner) or not isinstance(window, ResourceWindow)
                            for owner, _, window in plans):
            raise ValueError("Нужны владельцы и окна назначений")
        owners = {owner for owner, _, _ in plans}
        if len(owners) != len(plans):
            raise ValueError("Владелец повторяется в пакете назначений")
        self.generation()
        planned = {}
        batch = {(owner, resource): window for owner, resources, window in plans for resource in resources}
        for owner, resources, window in plans:
            for resource in resources:
                active = self.session.get(ActiveResourceRow, (resource.kind.value, resource.key))
                if active is not None and (active.owner_kind, active.owner_id) != (owner.kind, owner.id):
                    # Незавершённая работа держит ресурс от своего начала до конца своего окна (в этом пакете или
                    # записанного), а не навсегда: окно до или после неё разрешено, поверх — отказ (PB-PAST, ревью #1470).
                    holder = ResourceOwner(active.owner_kind, active.owner_id)
                    until = batch.get((holder, resource))
                    if until is None:
                        held = self.session.get(ResourceReservationRow, (active.owner_kind, active.owner_id,
                                                                          resource.kind.value, resource.key))
                        until = ResourceWindow(_aware(held.start), _aware(held.finish)) if held is not None else None
                    # Занят с начала открытой работы до конца её окна: окно, кончившееся до её начала, ей не мешает.
                    if until is None or (window.start < until.finish and window.finish > _aware(active.activated_at)):
                        raise ResourceConflict("Ресурс занят незавершённой работой", resource=resource, owner=holder, active=True)
                others = self.session.scalars(select(ResourceReservationRow).where(
                    ResourceReservationRow.resource_kind == resource.kind.value,
                    ResourceReservationRow.resource_key == resource.key,
                    ResourceReservationRow.start < window.finish,
                    ResourceReservationRow.finish > window.start,
                ))
                busy = next((row for row in others if ResourceOwner(row.owner_kind, row.owner_id) not in owners), None)
                if busy is not None:
                    raise ResourceConflict("Окно ресурса уже занято", resource=resource,
                                           owner=ResourceOwner(busy.owner_kind, busy.owner_id))
                clash = next((other for other, item in planned.get(resource, ()) if window.overlaps(item)), None)
                if clash is not None:
                    raise ResourceConflict("Окна ресурса пересекаются внутри пакета", resource=resource, owner=clash)
                planned.setdefault(resource, []).append((owner, window))
        # Validate the whole batch before touching any reservation.
        for owner in owners:
            self.session.execute(delete(ResourceReservationRow).where(*_owned(ResourceReservationRow, owner)))
        for owner, resources, window in plans:
            for resource in resources:
                self.session.add(ResourceReservationRow(owner_kind=owner.kind, owner_id=owner.id,
                    resource_kind=resource.kind.value, resource_key=resource.key, start=window.start, finish=window.finish,
                    machine_id=resource.unit_id))
        self._changed()

    def activate(self, owner: ResourceOwner, execution_id: UUID, resources: tuple[ResourceKey, ...], now: datetime):
        resources = self._resources(resources)
        if not isinstance(execution_id, UUID) or not execution_id.int:
            raise ValueError("Нужен UUID исполнения")
        now = instant(now)
        self.generation()
        missing = []
        for resource in resources:
            row = self.session.get(ActiveResourceRow, (resource.kind.value, resource.key), populate_existing=True)
            if row is not None:
                if (row.owner_kind, row.owner_id, row.execution_id) != (owner.kind, owner.id, execution_id):
                    raise ResourceConflict("Ресурс уже занят другим исполнением", resource=resource,
                                           owner=ResourceOwner(row.owner_kind, row.owner_id), active=True)
            else:
                missing.append(resource)
            # Activation must correspond to an explicit assignment. No first-machine fallback.
            assigned = self.session.get(ResourceReservationRow, (owner.kind, owner.id, resource.kind.value, resource.key))
            if assigned is None:
                raise ResourceConflict("Сначала назначьте точный ресурс")
            overlaps_now = self.session.scalars(select(ResourceReservationRow).where(
                ResourceReservationRow.resource_kind == resource.kind.value,
                ResourceReservationRow.resource_key == resource.key,
                ResourceReservationRow.start <= now, ResourceReservationRow.finish > now,
            ))
            other = next((item for item in overlaps_now if (item.owner_kind, item.owner_id) != (owner.kind, owner.id)), None)
            if other is not None:
                raise ResourceConflict("Текущее окно ресурса назначено другой работе", resource=resource,
                                       owner=ResourceOwner(other.owner_kind, other.owner_id))
        if missing:
            for resource in missing:
                self.session.add(ActiveResourceRow(resource_kind=resource.kind.value, resource_key=resource.key,
                    owner_kind=owner.kind, owner_id=owner.id, execution_id=execution_id, activated_at=now,
                    machine_id=resource.unit_id))
            self._changed()

    def release_active(self, owner: ResourceOwner, execution_id: UUID, *, kinds: tuple[ResourceKind, ...]):
        if not isinstance(execution_id, UUID) or not execution_id.int:
            raise ValueError("Нужен UUID исполнения")
        if not kinds or any(not isinstance(kind, ResourceKind) for kind in kinds):
            raise ValueError("Укажите освобождаемые виды ресурсов")
        self.generation()
        result = self.session.execute(delete(ActiveResourceRow).where(
            *_owned(ActiveResourceRow, owner), ActiveResourceRow.execution_id == execution_id,
            ActiveResourceRow.resource_kind.in_([kind.value for kind in kinds]),
        ))
        if result.rowcount:
            self._changed()

    def release_plan(self, owner: ResourceOwner, *, kinds: tuple[ResourceKind, ...] | None = None):
        if kinds is not None and (not kinds or any(not isinstance(kind, ResourceKind) for kind in kinds)):
            raise ValueError("Укажите освобождаемые виды ресурсов")
        self.generation()
        statement = delete(ResourceReservationRow).where(*_owned(ResourceReservationRow, owner))
        if kinds is not None:
            statement = statement.where(ResourceReservationRow.resource_kind.in_([kind.value for kind in kinds]))
        result = self.session.execute(statement)
        if result.rowcount:
            self._changed()
