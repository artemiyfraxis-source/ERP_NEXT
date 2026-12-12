"""Server-owned setup context; exact issued-operation resolution is provided by production."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import and_, or_, select

from app.modules.equipment_setup.application import IssuedSetupOperation, SetupMachine, SetupOperationUnavailable, SetupPerson
from app.modules.equipment_setup.domain import IssuedOperationRef
from app.modules.equipment_setup.recipe_infrastructure import SqlAlchemyRecipes
from app.modules.equipment_setup.queries import ExecutorChoice, MachineChoice
from app.modules.identity.infrastructure import IdentityUserRow
from app.shared.identity import Actor

from app.modules.production.domain import ProductionStatus, ProductionValidationError
from app.modules.production.cutting_queue import _sites
from app.modules.production.infrastructure import (
    ProductionOperationRow, ProductionTaskRow, SqlAlchemyOperatorRepository, SqlAlchemyProductionRepository, open_read_only_session,
)
from app.modules.production.resource_claims import ResourceConflict
from app.modules.references.infrastructure import EquipmentMachineRow

from .production_resource_context import SqlAlchemyProductionResourceContext, machine_units

# How many running production tasks one page of «Назначить наладку» looks through (newest first); the cursor goes on.
OPERATION_TASK_SCAN = 100


class _Operators:
    """Assignees read on demand for the machine queue's site rule."""

    def __init__(self, session):
        self.repository = SqlAlchemyOperatorRepository(session)
        self.known = {operator.id: operator for operator in self.repository.list()}

    def get(self, identifier):
        if identifier not in self.known:
            self.known[identifier] = self.repository.get(identifier)
        return self.known[identifier]


class SqlAlchemySetupContext:
    def __init__(self, session, *, resolve_issued_operation):
        self.session = session
        # Must resolve the exact revision, operation and ETK position in this same Session;
        # unknown revision/machine applicability must return None, never latest fallback; an existing
        # operation that can't take setup raises SetupOperationUnavailable with its reason.
        self.resolve_issued_operation = resolve_issued_operation

    def person(self, user_id):
        row = self.session.get(IdentityUserRow, user_id, populate_existing=True)
        if row is None:
            return None
        return SetupPerson(Actor(row.id, row.name, row.department), row.site or "", bool(row.active), bool(row.site_master))

    def machine(self, machine_id):
        machines = self._machines()
        machine = next((item for item in machines if item.id == machine_id), None)
        if machine is None or machine.site not in {"ЦАР", "ЖУК"}:
            return None
        return SetupMachine(machine.id, machine.site, machine.inventory_number, machine.operational)

    def _machines(self):
        """БД.ОБ units by record id (owner 05.11.2026): an inventory number is only their display copy."""
        return machine_units(self.session)

    def machine_ids_for_site(self, site):
        if site not in {"ЦАР", "ЖУК"}:
            return ()
        return tuple(machine.id for machine in self._machines() if machine.site == site)

    def machine_choices(self, *, site, eligible_ids=None, limit, offset):
        machines = (item for item in self._machines() if item.site in {"ЦАР", "ЖУК"} and item.operational
            and (site is None or item.site == site) and (eligible_ids is None or item.id in eligible_ids))
        page = sorted(machines, key=lambda item: (item.inventory_number, str(item.id)))[offset:offset + limit]
        # «Кто налаживает» (БД.ОБ): «Сам оператор» is the default of every machine, only «Наладчик» is a technician's.
        technicians = set(self.session.scalars(select(EquipmentMachineRow.id).where(
            EquipmentMachineRow.id.in_([item.id for item in page]), EquipmentMachineRow.setup_by == "technician")))
        return tuple(MachineChoice(item.id, item.name, item.model, item.site, item.inventory_number, item.id not in technicians)
            for item in page)

    def describe_operations(self, operations):
        """project, item, operation name and the full label («… · ЭТК n, рев. r») of each issued ETK operation, in ONE
        batched read of the tasks and operation rows; the label is `operation_label`, the parts come from `operation_parts`."""
        from .equipment_setup_model import operation_label, operation_parts
        task_ids = {item.production_task_id for item in operations}
        step_ids = {item.production_operation_id for item in operations}
        tasks = {row.id: row for row in self.session.scalars(select(ProductionTaskRow).where(ProductionTaskRow.id.in_(task_ids)))} if task_ids else {}
        steps = {row.id: row for row in self.session.scalars(select(ProductionOperationRow).where(ProductionOperationRow.id.in_(step_ids)))} if step_ids else {}
        result = []
        for item in operations:
            parts = operation_parts(tasks.get(item.production_task_id), steps.get(item.production_operation_id), item.etk_position)
            result.append({"label": f"{operation_label(parts, item.etk_position)}, рев. {item.card_revision}", "project": parts["project"],
                           "item": parts["item"], "operation": parts["name"], "etk_position": item.etk_position, "card_revision": item.card_revision})
        return tuple(result)

    def setup_operations(self, *, site, limit, after=None):
        """Issued ETK operations that need a machine (an «Оборудование» row), newest tasks first, as a keyset page:
        {"items", "next_cursor"}. The viewer's site is applied BEFORE the page is cut, by the machine queue's own rule
        (`cutting_queue._sites`): a task belongs to the sites of `handed_to` and of its assignees; it is visible when it
        belongs to no site yet or to exactly the viewer's one; the full level (`site` None) sees everything. A task whose
        ETK cannot be read is skipped (it cannot take setup)."""
        from .equipment_setup_model import operation_label
        source = SqlAlchemyProductionResourceContext(self.session)
        repository = SqlAlchemyProductionRepository(self.session)
        people = _Operators(self.session)
        statement = select(ProductionTaskRow.id, ProductionTaskRow.created_at).where(
            ProductionTaskRow.status == ProductionStatus.RUNNING.value, ProductionTaskRow.techcard_id.is_not(None),
            ProductionTaskRow.techcard_revision.is_not(None))
        if site is not None:
            statement = statement.where(or_(ProductionTaskRow.handed_to.is_(None), ProductionTaskRow.handed_to == "", ProductionTaskRow.handed_to == site))
        if after:
            try:
                moment, identifier = after.split("|", 1)
                cursor = (datetime.fromisoformat(moment), UUID(identifier))
            except ValueError as error:
                raise ValueError("Неверный курсор страницы") from error
            statement = statement.where(or_(ProductionTaskRow.created_at < cursor[0],
                and_(ProductionTaskRow.created_at == cursor[0], ProductionTaskRow.id < cursor[1])))
        rows = self.session.execute(statement.order_by(ProductionTaskRow.created_at.desc(), ProductionTaskRow.id.desc()).limit(OPERATION_TASK_SCAN + 1)).all()
        found, last = [], -1
        for index, (task_id, _created) in enumerate(rows[:OPERATION_TASK_SCAN]):
            last = index
            task = repository.get(task_id)
            for operation in task.operations:
                sites = _sites(task, operation, people)
                if site is not None and sites and sites != {site}:
                    continue
                try:
                    needs = sorted(position for position, models in source.requirements(task, operation).items() if models)
                except (ResourceConflict, ProductionValidationError, SetupOperationUnavailable, ValueError):
                    continue
                found.extend((task, operation, position) for position in needs)
            if len(found) >= limit:
                break
        batch = [IssuedOperationRef(task.techcard_id, task.techcard_revision, task.id, operation.id, position) for task, operation, position in found]
        items = [{**info, "card_id": str(ref.card_id), "production_task_id": str(ref.production_task_id),
                  "production_operation_id": str(ref.production_operation_id)} for ref, info in zip(batch, self.describe_operations(tuple(batch)), strict=True)]
        more = last >= 0 and len(rows) > last + 1
        cursor = f"{rows[last][1].isoformat()}|{rows[last][0]}" if more else None
        return {"items": tuple(items), "next_cursor": cursor}

    def executor_choices(self, *, site, own_id=None, limit, offset):
        if site not in {"ЦАР", "ЖУК"}:
            return ()
        statement = select(IdentityUserRow.id, IdentityUserRow.name, IdentityUserRow.site).where(
            IdentityUserRow.active.is_(True), IdentityUserRow.site == site)
        if own_id is not None:
            statement = statement.where(IdentityUserRow.id == own_id)
        rows = self.session.execute(statement.order_by(IdentityUserRow.name, IdentityUserRow.id).offset(offset).limit(limit))
        return tuple(ExecutorChoice(row.id, row.name, row.site) for row in rows)

    def issued_operation(self, reference):
        result = self.resolve_issued_operation(reference)
        # "" = the task fixes no site yet (no handed_to, no executors): the chosen machine's site decides.
        if not isinstance(result, IssuedSetupOperation) or result.operation != reference or result.site not in {"", "ЦАР", "ЖУК"}:
            return None
        return result

    def recipe_exists(self, reference, machine_id):
        recipe = SqlAlchemyRecipes(self.session).get(reference.recipe_id, reference.version)
        return recipe is not None and recipe.machine_id == machine_id


def equipment_setup_uow_factory(session_factory, *, integration_ready: bool = False):
    """Explicit composition root hook; importing this module does not activate setup routes."""
    from app.modules.equipment_setup.infrastructure import SqlAlchemySetupUnitOfWork
    from .equipment_setup_resources import SetupResourceReservations
    from .production_resource_context import SqlAlchemyProductionResourceContext

    def context(session):
        source = SqlAlchemyProductionResourceContext(session)
        return SqlAlchemySetupContext(session, resolve_issued_operation=source.issued_operation)

    def reservations(session):
        source = SqlAlchemyProductionResourceContext(session)
        return SetupResourceReservations(session, assert_legacy_available=source.assert_legacy_setup_available,
            integration_ready=integration_ready)

    return lambda: SqlAlchemySetupUnitOfWork(session_factory, context_factory=context, reservations_factory=reservations)


class SqlAlchemySetupReadUnitOfWork:
    """The reading unit of work of every GET of the setup module: a READ ONLY snapshot (PostgreSQL) / query_only (SQLite),
    no `production-resources` advisory lock (`reservations.acquire()` of the writing unit takes it and holds it to the end
    of the transaction — prod 23.11), no BEGIN IMMEDIATE, no flush; `commit()` refuses and exit always rolls back."""

    def __init__(self, session_factory, *, context_factory):
        self.session_factory = session_factory
        self.context_factory = context_factory

    def __enter__(self):
        from app.modules.equipment_setup.infrastructure import SqlAlchemySetupTasks
        from app.shared.persistence import SqlAlchemyAuditRepository
        self.session = open_read_only_session(self.session_factory)
        self.tasks = SqlAlchemySetupTasks(self.session)
        self.recipes = SqlAlchemyRecipes(self.session)
        self.audit = SqlAlchemyAuditRepository(self.session)
        self.context = self.context_factory(self.session)
        return self

    def __exit__(self, exc_type, exc, traceback):
        try:
            self.session.rollback()
        finally:
            self.session.close()

    def commit(self):
        raise RuntimeError("Чтение наладки не фиксирует изменений — нужна пишущая единица работы")


def equipment_setup_read_uow_factory(session_factory):
    """Composition root hook of the setup GETs (see `SqlAlchemySetupReadUnitOfWork`)."""
    def context(session):
        return SqlAlchemySetupContext(session, resolve_issued_operation=SqlAlchemyProductionResourceContext(session).issued_operation)
    return lambda: SqlAlchemySetupReadUnitOfWork(session_factory, context_factory=context)
