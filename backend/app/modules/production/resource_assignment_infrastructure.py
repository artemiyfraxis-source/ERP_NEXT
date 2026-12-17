"""Production allocations and crew membership, inside the command's existing transaction.

The UoW acquires the shared resource lock before reading tasks and calls flush before commit.
There are no SQLAlchemy listeners, commits, automatic physical-machine choices or elapsed-time releases.
"""

from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Index, Integer, Uuid, delete, select, text
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.shared.clock import MOSCOW
from app.shared.persistence import Base

from .resource_assignments import MachineBinding, PhysicalAllocation
from .resource_claims import ResourceConflict, ResourceKey, ResourceKind, ResourceOwner, ResourceWindow
from .resource_infrastructure import ResourceReservationRow, SqlAlchemyResourceClaims


class ResourceAllocationRow(Base):
    __tablename__ = "production_resource_allocations"
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    task_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("production_tasks.id", ondelete="RESTRICT"), nullable=False, index=True)
    operation_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("production_operations.id", ondelete="RESTRICT"), nullable=False, index=True)
    crew: Mapped[bool] = mapped_column(Boolean, nullable=False)


class ResourceAllocationMachineRow(Base):
    """The БД.ОБ unit chosen for one ETK position of an allocation (0172): by the unit's id, never its inventory
    number, so renumbering a unit keeps the allocation and an allocated unit can't be deleted."""
    __tablename__ = "production_resource_allocation_machines"
    __table_args__ = (CheckConstraint("etk_position > 0", name="ck_resource_allocation_machine_position"),)
    allocation_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("production_resource_allocations.id", ondelete="RESTRICT"), primary_key=True)
    etk_position: Mapped[int] = mapped_column(Integer, primary_key=True)
    machine_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("equipment_units.id", ondelete="RESTRICT"), nullable=False, index=True)


class ResourceAllocationMemberRow(Base):
    __tablename__ = "production_resource_allocation_members"
    __table_args__ = (Index("ux_resource_member_operation_person", "operation_id", "operator_id", unique=True,
        postgresql_where=text("current = true"), sqlite_where=text("current = 1")),)
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    allocation_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("production_resource_allocations.id", ondelete="RESTRICT"), nullable=False, index=True)
    operation_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("production_operations.id", ondelete="RESTRICT"), nullable=False)
    operator_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("identity_users.id", ondelete="RESTRICT"), nullable=False)
    current: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class ResourceGroupRunRow(Base):
    __tablename__ = "production_resource_group_runs"
    __table_args__ = (Index("ux_resource_group_open_run", "allocation_id", unique=True,
        postgresql_where=text("closed = false"), sqlite_where=text("closed = 0")),)
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    allocation_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("production_resource_allocations.id", ondelete="RESTRICT"), nullable=False, index=True)
    closed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class ResourceSessionMemberRow(Base):
    __tablename__ = "production_resource_session_members"
    session_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("production_work_sessions.id", ondelete="RESTRICT"), primary_key=True)
    member_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("production_resource_allocation_members.id", ondelete="RESTRICT"), nullable=False, index=True)
    run_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("production_resource_group_runs.id", ondelete="RESTRICT"), nullable=False, index=True)
    closed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


def _owner(identifier):
    return ResourceOwner("production", identifier)


def _bindings(allocation):
    return [{"etk_position": item.etk_position, "machine_id": item.machine_id} for item in allocation.machines]


def _utc(value: datetime):
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _moment(value: datetime):
    # Production's legacy naive wall times are shop times, not fabricated UTC timestamps.
    return value.replace(tzinfo=MOSCOW) if value.tzinfo is None else value


class SqlAlchemyProductionResources:
    def __init__(self, session: Session, resolver):
        self.session = session
        self.resolver = resolver
        self.claims = SqlAlchemyResourceClaims(session)
        self.tasks = {}
        self.sessions = {}
        self.warnings = []  # warnings of the allocations validated in this unit of work; the caller takes them

    def take_warnings(self) -> tuple[str, ...]:
        taken, self.warnings = tuple(dict.fromkeys(self.warnings)), []
        return taken

    def acquire(self):
        self.claims.acquire()

    def record_task(self, task):
        self.tasks[task.id] = None

    def record_session(self, work):
        self.sessions[work.id] = work

    def describe(self, task, operation_id, operator_ids=None):
        operation = task.operation(operation_id)
        current = []
        rows = self.session.scalars(select(ResourceAllocationRow).where(ResourceAllocationRow.operation_id == operation_id))
        for row in rows:
            members = [member for member in self._members(row.id) if member.current]
            if members:
                current.append({"id": str(row.id), "crew": row.crew,
                    "operator_ids": [str(member.operator_id) for member in members], "machine_bindings": self._machines(row.id)})
        try:
            required = self.resolver.requirements(task, operation)
            site = self.resolver.site(task, tuple(operator_ids) if operator_ids is not None else operation.operator_ids)
            catalog = self.resolver.catalog()
            # Several models of one position are alternatives (one unit of any of them); `equipment_model_id` stays
            # for a single-model position.
            choices = []
            for position, models in required.items():
                if not models:
                    continue
                ordered = sorted(models, key=str)
                choices.append({"etk_position": position,
                    "equipment_model_id": str(ordered[0]) if len(ordered) == 1 else None,
                    "equipment_model_ids": [str(model) for model in ordered],
                    "family": " / ".join(sorted({label for model in ordered
                                                 if (label := self.resolver.family_label(model, catalog))})),
                    "machines": [{"id": str(machine.id), "inventory_number": machine.inventory_number, "name": machine.name,
                                  "model": machine.model, "site": machine.site}
                        for machine in catalog if any(self.resolver.matches(machine, model, site) for model in ordered)]})
            error = None
        except ResourceConflict as failure:
            choices, site, error = [], None, str(failure)
        return {"enabled": True, "task_version": task.version, "site": site, "requirements": choices,
            "allocations": current, "blocked_reason": error,
            "occupancy_rule": "Все выбранные станки заняты до завершения всей работы операции; пауза не освобождает станок"}

    def remove_task(self, task_id):
        self.acquire()
        rows = list(self.session.scalars(select(ResourceAllocationRow).where(ResourceAllocationRow.task_id == task_id)))
        for row in rows:
            members = self._members(row.id)
            history = self.session.scalar(select(ResourceSessionMemberRow.session_id).where(
                ResourceSessionMemberRow.member_id.in_([member.id for member in members]),
            ).limit(1))
            if history is not None:
                raise ResourceConflict("Назначение имеет историю работы; удалять задание нельзя")
        for row in rows:
            for member in self._members(row.id):
                self.claims.release_plan(_owner(member.id))
                self.session.delete(member)
            self.claims.release_plan(_owner(row.id))
            self.session.execute(delete(ResourceGroupRunRow).where(ResourceGroupRunRow.allocation_id == row.id))
            self.session.execute(delete(ResourceAllocationMachineRow).where(ResourceAllocationMachineRow.allocation_id == row.id))
            self.session.flush()
            self.session.delete(row)
        self.session.flush()
        self.tasks.pop(task_id, None)

    def ensure_assignment(self, task, operation_id, operator_ids, machines=None, *, crew=False, allow_missing=False):
        """`allow_missing` — the caller shows warnings: a machine position without a unit passes when the site has no
        unit of its models («назначено без станка», `take_warnings`); otherwise it is refused as before."""
        from .cutting_infrastructure import SqlAlchemyCuttingRepository
        SqlAlchemyCuttingRepository(self.session).assert_standalone(operation_id)
        if not operator_ids:
            self.record_task(task)
            return
        if machines is None:
            existing = set(self.session.scalars(select(ResourceAllocationMemberRow.operator_id).where(
                ResourceAllocationMemberRow.operation_id == operation_id,
                ResourceAllocationMemberRow.operator_id.in_(operator_ids), ResourceAllocationMemberRow.current.is_(True),
            )))
            if existing == set(operator_ids):
                self.record_task(task)
                return
            # Empty means positively validated manual work, never the first matching machine.
            machines = ()
        self.configure(task, PhysicalAllocation(task.id, operation_id, tuple(operator_ids), tuple(machines), crew=crew),
                       allow_missing=allow_missing)

    def machines_for(self, task, operation_id, unit_id=None):
        """Machines for a worker who joins the PF by «Готово» in a cutting queue: every ETK machine position the unit that
        did the work serves (the queue's machine — 09.12.2026: a PF assigned to ОБ.100.1 and done on ОБ.100.2 is
        accounted on .2), else the PF's current allocation (its other assignees' machines). None — nothing known (the
        assignment then asks for an explicit machine, as before)."""
        unit = next((item for item in self.resolver.catalog() if unit_id is not None and str(item.id) == str(unit_id)), None)
        if unit is not None:
            requirements = self.resolver.requirements(task, task.operation(operation_id))
            served = tuple(MachineBinding(position, str(unit.id)) for position, models in sorted(requirements.items())
                           if unit.model_id in models)
            if served:
                return served
        current = self.session.scalar(select(ResourceAllocationMemberRow.allocation_id).where(
            ResourceAllocationMemberRow.operation_id == operation_id, ResourceAllocationMemberRow.current.is_(True)).limit(1))
        if current is not None and (machines := self._machines(current)):
            return tuple(MachineBinding(item["etk_position"], item["machine_id"]) for item in machines)
        return None

    def machine_keys(self, operation_ids=None):
        """Read-only planning view of machines (PB-PAST): the machines each current allocation member holds, by
        (operation, person) (`operation_ids` — only these operations; None — all), and every machine reservation — the very rows
        `SqlAlchemyResourceClaims.replace_plans` checks at commit — with the operation of its production owner (None —
        not a production allocation, e.g. a setup). Planning treats them as obstacles so a window it moves can't fail at
        commit. Two reads for the command; nothing is written."""
        from .dispatch import MachineOccupancy
        query = (select(ResourceAllocationMemberRow.operation_id, ResourceAllocationMemberRow.operator_id,
                        ResourceAllocationMachineRow.machine_id, ResourceAllocationMemberRow.allocation_id)
                 .join(ResourceAllocationMachineRow,
                       ResourceAllocationMachineRow.allocation_id == ResourceAllocationMemberRow.allocation_id)
                 .where(ResourceAllocationMemberRow.current.is_(True)))
        if operation_ids is not None:
            query = query.where(ResourceAllocationMemberRow.operation_id.in_(tuple(operation_ids)))
        by_operation = {}
        groups = {}
        for operation_id, operator_id, machine_id, allocation_id in self.session.execute(query):
            by_operation.setdefault((operation_id, operator_id), set()).add(str(machine_id))
            groups[(operation_id, operator_id)] = allocation_id
        rows = self.session.execute(
            select(ResourceReservationRow.resource_key, ResourceReservationRow.start, ResourceReservationRow.finish,
                   ResourceReservationRow.owner_kind, ResourceAllocationRow.operation_id)
            .outerjoin(ResourceAllocationRow, ResourceAllocationRow.id == ResourceReservationRow.owner_id)
            .where(ResourceReservationRow.resource_kind == ResourceKind.MACHINE.value))
        reservations = tuple(
            (key, _utc(start), _utc(finish), operation_id if kind == "production" else None)
            for key, start, finish, kind, operation_id in rows
        )
        try:
            names = {str(unit.id): " ".join(part for part in (unit.inventory_number, unit.name) if part)
                     for unit in self.resolver.catalog()}
        except Exception:  # noqa: BLE001 — names only label messages; planning does not depend on them
            names = {}
        return MachineOccupancy({key: frozenset(value) for key, value in by_operation.items()}, reservations, names, groups)

    def _named(self, error: ResourceConflict) -> ResourceConflict:
        """Отказ ресурса с именами (PB-PAST): станок или человек, задание и этап, чьё окно мешает, и кто сейчас работает."""
        from .infrastructure import ProductionWorkSessionRow, SqlAlchemyProductionRepository, SqlAlchemyOperatorRepository

        operators = SqlAlchemyOperatorRepository(self.session)

        resource, owner = error.resource, error.owner
        if resource is None:
            return error
        if resource.kind is ResourceKind.MACHINE:
            try:
                names = {str(unit.id): " ".join(part for part in (unit.inventory_number, unit.name) if part)
                         for unit in self.resolver.catalog()}
            except Exception:  # noqa: BLE001 — имя станка только подписывает отказ
                names = {}
            what = f"станок {names.get(resource.key) or resource.key[:8]}"
        else:
            person = operators.get(UUID(resource.key))
            what = person.name if person is not None else "монтажник"
        holder = ""
        if owner is not None and owner.kind == "production":
            allocation = self.session.get(ResourceAllocationRow, owner.id)
            if allocation is None:
                member = self.session.get(ResourceAllocationMemberRow, owner.id)
                allocation = self.session.get(ResourceAllocationRow, member.allocation_id) if member is not None else None
            if allocation is not None:
                task = SqlAlchemyProductionRepository(self.session).get(allocation.task_id)
                operation = next((item for item in task.operations if item.id == allocation.operation_id), None) if task else None
                people = [operators.get(member.operator_id) for member in self._members(allocation.id) if member.current]
                working = self.session.scalars(select(ProductionWorkSessionRow.operator_id).where(
                    ProductionWorkSessionRow.operation_id == allocation.operation_id,
                    ProductionWorkSessionRow.status.in_(("В работе", "Пауза")),
                ))
                busy = [operators.get(value) for value in working]
                holder = (f"{task.number if task else 'задание'} · этап {operation.position if operation else '?'}"
                          f" ({', '.join(item.name for item in people if item is not None) or 'без исполнителей'})")
                if busy:
                    holder += f", работает: {', '.join(item.name for item in busy if item is not None)}"
        elif owner is not None:
            holder = "наладка"
        if owner is not None:
            held = self.session.get(ResourceReservationRow, (owner.kind, owner.id, resource.kind.value, resource.key))
            if held is not None:
                since, until = _moment(_utc(held.start)).astimezone(MOSCOW), _moment(_utc(held.finish)).astimezone(MOSCOW)
                holder += f", {since:%d.%m %H:%M}–{until:%H:%M}" if since.date() == until.date() else f", {since:%d.%m %H:%M}–{until:%d.%m %H:%M}"
        text = f"{error}: {what}" + (f" — {holder}" if holder else "")
        return ResourceConflict(text, resource=resource, owner=owner, active=error.active)

    def _machines(self, allocation_id):
        """[{etk_position, machine_id: canonical unit UUID}] of an allocation, by ETK position."""
        rows = self.session.scalars(select(ResourceAllocationMachineRow).where(
            ResourceAllocationMachineRow.allocation_id == allocation_id).order_by(ResourceAllocationMachineRow.etk_position))
        return [{"etk_position": row.etk_position, "machine_id": str(row.machine_id)} for row in rows]

    def _machine_keys(self, allocation_id):
        return tuple(ResourceKey(ResourceKind.MACHINE, key) for key in sorted({item["machine_id"] for item in self._machines(allocation_id)}))

    def _members(self, allocation_id):
        return list(self.session.scalars(select(ResourceAllocationMemberRow).where(
            ResourceAllocationMemberRow.allocation_id == allocation_id,
        )))

    def _open_memberships(self, member_id):
        return list(self.session.scalars(select(ResourceSessionMemberRow).where(
            ResourceSessionMemberRow.member_id == member_id, ResourceSessionMemberRow.closed.is_(False),
        )))

    def configure(self, task, allocation: PhysicalAllocation, *, allow_missing=False):
        """Explicit new allocation only. Completed allocations remain as execution provenance."""
        self.acquire()
        if task.id != allocation.task_id:
            raise ResourceConflict("Назначение относится к другому заданию")
        operation = task.operation(allocation.operation_id)
        if not set(allocation.operator_ids).issubset(operation.operator_ids):
            raise ResourceConflict("Сотрудники не назначены на операцию")
        if allow_missing:
            self.warnings.extend(self.resolver.validate(task, allocation, allow_missing=True) or ())
        else:
            self.resolver.validate(task, allocation)
        from .infrastructure import ProductionWorkSessionRow
        legacy_work = self.session.scalar(select(ProductionWorkSessionRow.id).where(
            ProductionWorkSessionRow.operation_id == operation.id,
            ProductionWorkSessionRow.operator_id.in_(allocation.operator_ids),
            ProductionWorkSessionRow.status.in_(("В работе", "Пауза")),
            ~ProductionWorkSessionRow.id.in_(select(ResourceSessionMemberRow.session_id)),
        ).limit(1))
        if legacy_work is not None:
            raise ResourceConflict("Сначала завершите прежнюю работу без точного назначения станка")
        existing = list(self.session.scalars(select(ResourceAllocationMemberRow).where(
            ResourceAllocationMemberRow.operation_id == allocation.operation_id,
            ResourceAllocationMemberRow.operator_id.in_(allocation.operator_ids),
            ResourceAllocationMemberRow.current.is_(True),
        )))
        if existing and len({member.allocation_id for member in existing}) == 1:
            old = self.session.get(ResourceAllocationRow, existing[0].allocation_id)
            current = {member.operator_id for member in self._members(old.id) if member.current}
            expected = sorted(_bindings(allocation), key=lambda item: item["etk_position"])
            if current == set(allocation.operator_ids) and self._machines(old.id) == expected and old.crew == allocation.crew:
                self.record_task(task)
                return old.id
        if any(self._open_memberships(member.id) for member in existing):
            raise ResourceConflict("Сначала завершите работу на назначенном станке")
        # Retire current links without deleting historical work membership.
        for member in existing:
            member.current = False
            self.claims.release_plan(_owner(member.id))
        self.session.flush()
        row = ResourceAllocationRow(id=uuid4(), task_id=task.id, operation_id=operation.id, crew=allocation.crew)
        self.session.add(row)
        self.session.flush()
        for item in allocation.machines:
            self.session.add(ResourceAllocationMachineRow(allocation_id=row.id, etk_position=item.etk_position,
                                                          machine_id=UUID(item.machine_id)))
        for operator in allocation.operator_ids:
            self.session.add(ResourceAllocationMemberRow(id=uuid4(), allocation_id=row.id,
                operation_id=operation.id, operator_id=operator, current=True))
        self.record_task(task)
        return row.id

    def _plans(self):
        from .infrastructure import SqlAlchemyProductionRepository
        plans = []
        releases = []
        repository = SqlAlchemyProductionRepository(self.session)
        for task_id in self.tasks:
            # A failed best-effort reflow can roll back a savepoint. Read the actual transaction state,
            # not a Python object queued before that savepoint rolled back.
            task = repository.get(task_id)
            if task is None:
                continue
            rows = self.session.scalars(select(ResourceAllocationRow).where(ResourceAllocationRow.task_id == task.id))
            for row in rows:
                operation = task.operation(row.operation_id)
                windows = []
                hull = []
                for member in self._members(row.id):
                    share = operation.share_of(member.operator_id)
                    if not member.current or task.status.value != "Запущено" or share is None or share.finished_at is not None or share.planned_start is None:
                        releases.append(_owner(member.id))
                        if share is None and not self._open_memberships(member.id):
                            member.current = False
                        continue
                    window = ResourceWindow(_moment(share.planned_start), _moment(share.planned_finish))
                    windows.append(window)
                    hull.append((window, share.started_at is not None))
                    plans.append((_owner(member.id), (ResourceKey(ResourceKind.PERSON, str(member.operator_id)),), window))
                machines = self._machine_keys(row.id)
                # Совместное окно станка — по работе впереди: доли, которые уже взяли («взял»), его не растягивают,
                # если у назначения есть ещё не взятые доли (взятая работа держит станок сама — открытой работой).
                ahead = [window for window, taken in hull if not taken]
                if ahead:
                    windows = ahead
                if windows and machines:
                    window = ResourceWindow(min(item.start for item in windows), max(item.finish for item in windows))
                    plans.append((_owner(row.id), machines, window))
                else:
                    releases.append(_owner(row.id))
        changed = []
        for owner, resources, window in plans:
            stored = list(self.session.scalars(select(ResourceReservationRow).where(
                ResourceReservationRow.owner_kind == owner.kind, ResourceReservationRow.owner_id == owner.id,
            )))
            def utc(value):
                return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
            if ({(row.resource_kind, row.resource_key) for row in stored} == {(key.kind.value, key.key) for key in resources}
                and all(utc(row.start) == window.start and utc(row.finish) == window.finish for row in stored)):
                continue
            changed.append((owner, resources, window))
        return changed, releases

    def _activate(self, work):
        membership = self.session.get(ResourceSessionMemberRow, work.id)
        if membership is not None:
            if membership.closed:
                raise ResourceConflict("Закрытое исполнение нельзя занять повторно")
            return  # Pause/resume retain the exact same live membership, including machine holds.
        member = self.session.scalar(select(ResourceAllocationMemberRow).where(
            ResourceAllocationMemberRow.operation_id == work.operation_id,
            ResourceAllocationMemberRow.operator_id == work.operator_id,
            ResourceAllocationMemberRow.current.is_(True),
        ))
        if member is None:
            raise ResourceConflict("Сначала явно назначьте оборудование операции; для ручной операции подтвердите отсутствие станков")
        allocation = self.session.get(ResourceAllocationRow, member.allocation_id)
        run = self.session.scalar(select(ResourceGroupRunRow).where(
            ResourceGroupRunRow.allocation_id == allocation.id, ResourceGroupRunRow.closed.is_(False),
        ))
        if run is not None and not allocation.crew:
            raise ResourceConflict("Это назначение не является общей бригадой")
        if run is None:
            run = ResourceGroupRunRow(id=uuid4(), allocation_id=allocation.id, closed=False)
            self.session.add(run)
            self.session.flush()
        machines = self._machine_keys(allocation.id)
        now = _moment(work.started_at)
        try:
            if machines:
                self.claims.activate(_owner(allocation.id), run.id, machines, now)
            self.claims.activate(_owner(member.id), work.id, (ResourceKey(ResourceKind.PERSON, str(work.operator_id)),), now)
        except ResourceConflict as error:
            named = self._named(error)
            # Текст читает монтажник у станка: кто держит станок и что делать.
            who = str(named).split("работает: ", 1)[1].split(",")[0] if "работает: " in str(named) else "работающего"
            advice = (f" — сдать или снять работу должен тот, кто работает: {who}" if error.active
                      else " — дождитесь своего окна или попросите мастера переставить работу")
            raise ResourceConflict(f"{named}{advice}", resource=named.resource, owner=named.owner, active=named.active) from error
        self.session.add(ResourceSessionMemberRow(session_id=work.id, member_id=member.id, run_id=run.id, closed=False))
        self.session.flush()

    def _close(self, work):
        membership = self.session.get(ResourceSessionMemberRow, work.id)
        if membership is None or membership.closed:
            return  # Legacy completion is always allowed; never invent a historical physical assignment.
        member = self.session.get(ResourceAllocationMemberRow, membership.member_id)
        run = self.session.get(ResourceGroupRunRow, membership.run_id)
        self.claims.release_active(_owner(member.id), work.id, kinds=(ResourceKind.PERSON,))
        membership.closed = True
        self.session.flush()
        another = self.session.scalar(select(ResourceSessionMemberRow.session_id).where(
            ResourceSessionMemberRow.run_id == run.id, ResourceSessionMemberRow.closed.is_(False),
        ).limit(1))
        if another is None:
            self.claims.release_active(_owner(run.allocation_id), run.id, kinds=(ResourceKind.MACHINE,))
            run.closed = True

    def checkpoint(self):
        """Queues are Python state, so SQL savepoint rollback cannot restore them."""
        return self.tasks.copy(), self.sessions.copy()

    def restore(self, checkpoint):
        self.tasks, self.sessions = checkpoint

    def sync_reflow(self):
        """Validate plan changes inside their savepoint without acquiring new actual work."""
        self.acquire()
        self.session.flush()
        # Release closed actual executions first; a reflow may legitimately move the freed resources.
        for work in self.sessions.values():
            if work.status.value not in {"В работе", "Пауза"}:
                self._close(work)
        plans, releases = self._plans()
        starting = tuple((work.operation_id, work.operator_id) for work in self.sessions.values()
            if work.status.value in {"В работе", "Пауза"})
        for _, resources, window in plans:
            for resource in resources:
                self.resolver.assert_legacy_available(resource, window, excluding=starting)
        for owner in releases:
            self.claims.release_plan(owner)
        if plans:
            try:
                self.claims.replace_plans(tuple(plans))
            except ResourceConflict as error:
                raise self._named(error) from error
        self.session.flush()

    def flush(self):
        """Enforce actual occupancy before the enclosing transaction commits."""
        self.sync_reflow()
        for work in self.sessions.values():
            if work.status.value in {"В работе", "Пауза"}:
                self._activate(work)
        self.session.flush()
        self.tasks.clear()
        self.sessions.clear()
