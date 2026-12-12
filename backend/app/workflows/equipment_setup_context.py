"""Server-owned setup context; exact issued-operation resolution is provided by production."""

from sqlalchemy import select

from app.modules.equipment_setup.application import IssuedSetupOperation, SetupMachine, SetupOperationUnavailable, SetupPerson
from app.modules.equipment_setup.domain import IssuedOperationRef
from app.modules.equipment_setup.recipe_infrastructure import SqlAlchemyRecipes
from app.modules.equipment_setup.queries import ExecutorChoice, MachineChoice
from app.modules.identity.infrastructure import IdentityUserRow
from app.shared.identity import Actor

from app.modules.production.domain import ProductionStatus, ProductionValidationError
from app.modules.production.infrastructure import ProductionTaskRow
from app.modules.production.resource_claims import ResourceConflict
from app.modules.references.infrastructure import EquipmentMachineRow

from .production_resource_context import SqlAlchemyProductionResourceContext, machine_units

# How many running production tasks «Назначить наладку» looks through (newest first).
OPERATION_TASK_SCAN = 200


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

    def describe_operation(self, operation):
        """project, item, operation name and the full label of an issued ETK operation; the label is the one
        `operation_text` gives («Проект · изделие · операция · ЭТК n»), plus the issued revision."""
        from .equipment_setup_model import operation_text
        label = operation_text(self.session, {"operation": {
            "production_task_id": str(operation.production_task_id), "production_operation_id": str(operation.production_operation_id),
            "etk_position": operation.etk_position}})
        task = self.session.get(ProductionTaskRow, operation.production_task_id)
        project, item = (task.project, task.item) if task else ("", "")
        head = " · ".join(part for part in (project, item) if part)
        rest = label[len(head):].lstrip(" ·") if head and label.startswith(head) else label
        tail = f"ЭТК {operation.etk_position}"
        name = rest[:-len(tail)].rstrip(" ·") if rest.endswith(tail) else rest
        return {"label": f"{label}, рев. {operation.card_revision}", "project": project, "item": item, "operation": name,
                "etk_position": operation.etk_position, "card_revision": operation.card_revision}

    def setup_operations(self, *, site, limit, offset):
        """Issued ETK operations that need a machine (an «Оборудование» row), newest tasks first: what setup can be assigned to."""
        source = SqlAlchemyProductionResourceContext(self.session)
        found = []
        ids = self.session.scalars(select(ProductionTaskRow.id).where(
            ProductionTaskRow.status == ProductionStatus.RUNNING.value, ProductionTaskRow.techcard_id.is_not(None),
            ProductionTaskRow.techcard_revision.is_not(None),
        ).order_by(ProductionTaskRow.created_at.desc(), ProductionTaskRow.id.desc()).limit(OPERATION_TASK_SCAN)).all()
        for task_id in ids:
            task = source._task(task_id)
            for operation in task.operations:
                try:
                    needs = [position for position, models in source.requirements(task, operation).items() if models]
                    fixed = source._fixed_site(task, operation.operator_ids)
                except (ResourceConflict, ProductionValidationError, SetupOperationUnavailable, ValueError):
                    continue
                if site is not None and fixed and fixed != site:
                    continue
                for position in sorted(needs):
                    reference = IssuedOperationRef(task.techcard_id, task.techcard_revision, task.id, operation.id, position)
                    found.append({**self.describe_operation(reference), "card_id": str(task.techcard_id), "production_task_id": str(task.id),
                                  "production_operation_id": str(operation.id)})
            if len(found) >= offset + limit:
                break
        return tuple(found[offset:offset + limit])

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
