from dataclasses import replace
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from app.shared.persistence import create_schema

from app.modules.equipment_setup.application import IssuedSetupOperation, SetupOperationUnavailable
from app.modules.equipment_setup.domain import IssuedOperationRef
from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.references.domain import TechOperationTab, TechOperationRecord
from app.modules.references.infrastructure import EquipmentModelRow, EquipmentRecordRow, SqlAlchemyTechOperationRepository
from app.modules.techcards.infrastructure import RefreshRequestRow
from app.modules.production.resource_claims import ResourceConflict
from app.workflows.equipment_setup_context import SqlAlchemySetupContext
from app.workflows.production_resource_context import MachineUnit, SqlAlchemyProductionResourceContext
from tests.production.test_machine_load import etk, make_task, single

# БД.ОБ units by record id (0172); ОБ.027.2 and ОБ.027.3 are one model, the press another, the compressor supporting.
U2, U3, U98, AIR = uuid4(), uuid4(), uuid4(), uuid4()
M27, M98, MAIR = uuid4(), uuid4(), uuid4()
CATALOG = (MachineUnit(U2, "ОБ.027.2", "Автомат резки", "EW", "ЦАР", M27),
           MachineUnit(U3, "ОБ.027.3", "Автомат резки", "EW", "ЖУК", M27),
           MachineUnit(U98, "ОБ.098.1", "Пресс", "P", "ЦАР", M98),
           MachineUnit(AIR, "ОБ.060.1", "Компрессор", "K1", "ЦАР", MAIR, "supporting"))


def _record(db, number, site, **fields):
    identifier = uuid4()
    SqlAlchemyTechOperationRepository(db)._put(TechOperationRecord(id=identifier, tab=TechOperationTab.EQUIPMENT, display_text="Станок",
        normalized_search="станок", source_sheet="test", sort_key=number, fields={"Тип": "Оборудование",
        "Инв. номер": number, "Наименование": "Станок", "Расположение": site, **fields}))
    db.flush()
    return identifier


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    create_schema(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def test_context_uses_real_person_activity_and_site(db):
    user_id = uuid4()
    db.add(IdentityUserRow(id=user_id, login="test", email="test@example.test", name="Сотрудник", department="Цех",
        role="admin", site="ЖУК", active=False, site_master=True))
    context = SqlAlchemySetupContext(db, resolve_issued_operation=lambda reference: None)
    person = context.person(user_id)
    assert person.actor.id == user_id
    assert person.site == "ЖУК"
    assert not person.active
    assert person.site_master
    assert context.person(uuid4()) is None


@pytest.mark.parametrize("site", ["ЦАР", "", "Неизвестно"])
def test_physical_machine_exact_identity_and_known_site_only(db, site):
    unit = _record(db, "ОБ.027.2", site)
    context = SqlAlchemySetupContext(db, resolve_issued_operation=lambda reference: None)
    machine = context.machine(unit)
    assert (machine is not None) is (site == "ЦАР")
    if machine is not None:
        assert (machine.id, machine.inventory_number, machine.operational) == (unit, "ОБ.027.2", True)
    assert context.machine(uuid4()) is None
    assert context.machine("ОБ.027.2") is None  # an inventory number is not an identity


@pytest.mark.parametrize("kind", ["missing", "unknown_site", "wrong_revision"])
def test_unresolved_or_fallback_operation_rejected(db, kind):
    reference = IssuedOperationRef(uuid4(), 2, uuid4(), uuid4(), 1)
    value = None if kind == "missing" else IssuedSetupOperation(
        replace(reference, card_revision=3) if kind == "wrong_revision" else reference,
        "Неизвестно" if kind == "unknown_site" else "ЦАР", (U2,))
    context = SqlAlchemySetupContext(db, resolve_issued_operation=lambda reference: value)
    assert context.issued_operation(reference) is None


def test_operation_without_fixed_site_passes_through_for_the_machine_to_decide(db):
    reference = IssuedOperationRef(uuid4(), 2, uuid4(), uuid4(), 1)
    value = IssuedSetupOperation(reference, "", (U2, U3))
    assert SqlAlchemySetupContext(db, resolve_issued_operation=lambda reference: value).issued_operation(reference) == value


class Resolver(SqlAlchemyProductionResourceContext):
    """Real resolution rules over an in-memory task, ETK document and catalog; executors come from the db."""

    def __init__(self, session, task, document):
        super().__init__(session)
        self.task, self.document = task, document

    def _task(self, task_id):
        return self.task if task_id == self.task.id else None

    def _document(self, task):
        if self.document is None:
            raise ResourceConflict("Точная ревизия ЭТК не найдена; текущая ревизия не подставляется")
        return self.document

    def catalog(self):
        return CATALOG


def issued(machine="ОБ.027", **changes):
    task = replace(make_task(1, [single(1, "OP", "Резка")]), techcard_id=uuid4(), techcard_revision=2, **changes)
    reference = IssuedOperationRef(task.techcard_id, 2, task.id, task.operations[0].id, 1)
    return task, reference, etk({"code": "OP", "stage": "Резка", "machine": machine})


def test_operation_without_executor_or_handed_to_resolves_and_machine_decides_site(db):
    task, reference, document = issued()
    assert not task.operations[0].operator_ids and not task.handed_to
    result = Resolver(db, task, document).issued_operation(reference)
    assert result == IssuedSetupOperation(reference, "", (U2, U3))
    assert SqlAlchemySetupContext(db, resolve_issued_operation=lambda reference: result).issued_operation(reference) == result


def test_site_order_handed_to_then_executors(db):
    task, reference, document = issued(handed_to="ЖУК")
    assert Resolver(db, task, document).issued_operation(reference).eligible_machine_ids == (U3,)
    person = uuid4()
    db.add(IdentityUserRow(id=person, login="op", email="op@example.test", name="Оператор", department="Цех",
        role="staff", site="ЦАР", active=True))
    task, reference, document = issued()
    task = task.with_operations((replace(task.operations[0], operator_ids=(person,), shares=()),))
    result = Resolver(db, task, document).issued_operation(reference)
    assert (result.site, result.eligible_machine_ids) == ("ЦАР", (U2,))


@pytest.mark.parametrize("kind, message", [
    ("revision", "Ревизия ЭТК задания изменилась — обновите список операций"),
    ("no_equipment", "В ЭТК нет оборудования для операции"),
    ("unknown_executor", "Уточните площадку исполнителей операции"),
])
def test_existing_operation_failure_names_its_own_reason(db, kind, message):
    task, reference, document = issued(machine="" if kind == "no_equipment" else "ОБ.027")
    if kind == "revision":
        reference = replace(reference, card_revision=1)
    if kind == "unknown_executor":
        task = task.with_operations((replace(task.operations[0], operator_ids=(uuid4(),), shares=()),))
    with pytest.raises(SetupOperationUnavailable) as error:
        Resolver(db, task, document).issued_operation(reference)
    assert str(error.value) == message


@pytest.mark.parametrize("kind", ["task", "card", "operation", "position", "revision_document"])
def test_not_found_only_when_task_or_revision_really_missing(db, kind):
    task, reference, document = issued()
    reference = {
        "task": replace(reference, production_task_id=uuid4()), "card": replace(reference, card_id=uuid4()),
        "operation": replace(reference, production_operation_id=uuid4()), "position": replace(reference, etk_position=5),
    }.get(kind, reference)
    assert Resolver(db, task, None if kind == "revision_document" else document).issued_operation(reference) is None


def test_production_site_falls_back_to_chosen_machine_only_without_executors(db):
    task, _, document = issued()
    resolver = Resolver(db, task, document)
    assert resolver.site(task, (), {"ЖУК"}) == "ЖУК"
    for machines in ((), {"ЦАР", "ЖУК"}):
        with pytest.raises(ResourceConflict, match="^Площадка не определена — назначьте исполнителя или выберите станок$"):
            resolver.site(task, (), machines)


def test_executor_choices_filter_activity_site_and_identity_before_page(db):
    ids = [uuid4() for _ in range(4)]
    for index, (site, active) in enumerate((("ЦАР", True), ("ЖУК", True), ("ЦАР", False), ("ЦАР", True))):
        db.add(IdentityUserRow(id=ids[index], login=f"test{index}", email=f"test{index}@example.test",
            name=f"Сотрудник {index}", department="Цех", role="staff", site=site, active=active))
    context = SqlAlchemySetupContext(db, resolve_issued_operation=lambda reference: None)
    result = context.executor_choices(site="ЦАР", limit=1, offset=1)
    assert [item.id for item in result] == [ids[3]]
    assert not hasattr(result[0], "email")
    assert context.executor_choices(site="", limit=100, offset=0) == ()
    assert context.executor_choices(site="ЦАР", own_id=ids[1], limit=100, offset=0) == ()


def test_machine_choices_filter_site_and_eligibility_before_page(db):
    units = [_record(db, f"ОБ.027.{index}", site) for index, site in enumerate(("ЖУК", "", "ЦАР", "ЦАР"), start=1)]
    context = SqlAlchemySetupContext(db, resolve_issued_operation=lambda reference: None)
    [choice] = context.machine_choices(site="ЦАР", limit=1, offset=1)
    assert (choice.id, choice.inventory_number) == (units[3], "ОБ.027.4")
    assert [item.id for item in context.machine_choices(site=None, eligible_ids=(units[3],), limit=1, offset=0)] == [units[3]]
    assert len(context.machine_choices(site=None, limit=100, offset=0)) == 3


def tooling(*rows):
    task, reference, document = issued()
    document["operations"][0]["card"]["tooling"] = [{"section": "Оборудование", **row} for row in rows]
    return task, reference, document


def test_model_id_of_the_etk_decides_eligibility_not_the_inventory_number(db):
    task, reference, document = tooling({"inventory_number": "ОБ.098", "equipment_model_id": str(M27)})
    assert Resolver(db, task, document).issued_operation(reference).eligible_machine_ids == (U2, U3)


@pytest.mark.parametrize("rows", [
    [{"inventory_number": "ОБ.060", "equipment_model_id": str(MAIR)}],  # supporting by its model
    [{"inventory_number": "ОБ.060"}],  # supporting by the one model of the family
])
def test_supporting_equipment_is_never_the_machine_of_an_operation(db, rows):
    task, reference, document = tooling(*rows, {"inventory_number": "ОБ.027"})
    assert Resolver(db, task, document).requirements(task, task.operations[0]) == {1: frozenset({M27})}
    task, reference, document = tooling(*rows)
    with pytest.raises(SetupOperationUnavailable, match="нет оборудования"):
        Resolver(db, task, document).issued_operation(reference)


def test_alternative_models_make_units_of_each_eligible(db):
    task, reference, document = tooling({"inventory_number": "ОБ.027", "equipment_model_id": str(M27)},
                                        {"inventory_number": "ОБ.098", "equipment_model_id": str(M98)})
    assert Resolver(db, task, document).issued_operation(reference).eligible_machine_ids == (U2, U3, U98)


def test_old_etk_family_of_several_models_asks_to_rebuild_the_etk(db):
    class Ambiguous(Resolver):
        def catalog(self):
            return (*CATALOG, MachineUnit(uuid4(), "ОБ.027.9", "Другой автомат", "EW2", "ЦАР", uuid4()))

    task, reference, document = issued()
    with pytest.raises(ResourceConflict, match="ОБ.027 — несколько моделей БД.ОБ: пересоберите ЭТК"):
        Ambiguous(db, task, document).requirements(task, task.operations[0])
    with pytest.raises(SetupOperationUnavailable, match="пересоберите ЭТК"):
        Ambiguous(db, task, document).issued_operation(reference)
    task, reference, document = tooling({"inventory_number": "ОБ.027", "equipment_model_id": str(M27)})
    assert Ambiguous(db, task, document).issued_operation(reference).eligible_machine_ids == (U2, U3)


def test_unknown_model_or_family_is_a_conflict_not_manual_work(db):
    task, _, document = tooling({"inventory_number": "ОБ.027", "equipment_model_id": str(uuid4())})
    with pytest.raises(ResourceConflict, match="пересоберите ЭТК"):
        Resolver(db, task, document).requirements(task, task.operations[0])
    task, _, document = tooling({"inventory_number": "ОБ.555"})
    with pytest.raises(ResourceConflict, match="ОБ.555 из ЭТК нет среди единиц"):
        Resolver(db, task, document).requirements(task, task.operations[0])


def test_catalog_reads_the_model_and_role_of_each_unit(db):
    unit = _record(db, "ОБ.060.1", "ЦАР", **{"Наименование": "Компрессор"})
    row = db.get(EquipmentRecordRow, unit)
    db.get(EquipmentModelRow, row.equipment_model_id).role = "supporting"
    db.flush()
    [found] = SqlAlchemyProductionResourceContext(db).catalog()
    assert (found.id, found.model_id, found.operational) == (unit, row.equipment_model_id, False)
    context = SqlAlchemySetupContext(db, resolve_issued_operation=lambda reference: None)
    assert context.machine(unit).operational is False
    assert context.machine_choices(site=None, limit=100, offset=0) == ()


def test_one_number_two_models_resolves_by_the_article_in_the_row_name():
    ew, wl = uuid4(), uuid4()
    catalog = (MachineUnit(uuid4(), "ОБ.027.1", "Автомат", "EW-50A", "ЦАР", ew),
               MachineUnit(uuid4(), "ОБ.027.4", "Автомат", "WL-2.0ВТ", "ЦАР", wl))
    tool = SqlAlchemyProductionResourceContext._tool_model
    assert tool({"inventory_number": "ОБ.027.X", "name": "EW-50A(R) | автомат"}, catalog) == ew
    assert tool({"inventory_number": "ОБ.027.X", "name": "wl-2.0вт(R)"}, catalog) == wl
    with pytest.raises(ResourceConflict, match="несколько моделей"):
        tool({"inventory_number": "ОБ.027.X", "name": "Автомат"}, catalog)


def test_exact_unit_number_decides_before_the_article():
    ew, wl = uuid4(), uuid4()
    catalog = (MachineUnit(uuid4(), "ОБ.027.1", "Автомат", "EW-50A", "ЦАР", ew, model_article="EW-50A"),
               MachineUnit(uuid4(), "ОБ.027.4", "Автомат", "WL-2.0ВТ", "ЦАР", wl, model_article="WL-2.0ВТ"))
    tool = SqlAlchemyProductionResourceContext._tool_model
    assert tool({"inventory_number": "ОБ.027.4", "name": "Автомат"}, catalog) == wl
    assert tool({"inventory_number": "ОБ.027.X", "name": "EW-50A(R)"}, catalog) == ew


def test_machine_choices_say_who_sets_the_machine_up(db):
    from app.modules.references.infrastructure import EquipmentMachineRow
    by_technician, by_operator = _record(db, "ОБ.094", "ЦАР"), _record(db, "ОБ.095", "ЦАР")
    db.get(EquipmentMachineRow, by_technician).setup_by = "technician"
    db.flush()
    context = SqlAlchemySetupContext(db, resolve_issued_operation=lambda reference: None)
    assert {item.inventory_number: item.operator_set for item in context.machine_choices(site="ЦАР", limit=10, offset=0)} == {
        "ОБ.094": False, "ОБ.095": True}


# --- the real `describe_operations` / `setup_operations` over real production rows (only the ETK document and the БД.ОБ
# catalog are supplied; the task, site, requirement and paging logic run for real) ---

from datetime import datetime, timedelta, timezone

from app.modules.production.infrastructure import SqlAlchemyProductionRepository


@pytest.fixture
def production(db, monkeypatch):
    """persist(number, ...) stores a running task with a machine step and a hand step; the issued ETK is one document."""
    document = etk({"code": "OP", "stage": "Резка", "machine": "ОБ.027"}, {"code": "MAN", "stage": "Ручная сборка"})
    monkeypatch.setattr(SqlAlchemyProductionResourceContext, "_document", lambda self, task: document)
    monkeypatch.setattr(SqlAlchemyProductionResourceContext, "catalog", lambda self: CATALOG)
    base = datetime(2026, 12, 1, 8, tzinfo=timezone.utc)

    def persist(number, *, handed_to="", project="708К", item=None):
        task = make_task(number, [single(1, "OP", "Резка"), single(2, "MAN", "Ручная сборка")])
        task = replace(task, techcard_id=uuid4(), techcard_revision=1, handed_to=handed_to, project=project,
                       item=item or f"КБ{number}", created_at=base + timedelta(minutes=number))
        SqlAlchemyProductionRepository(db).add(task)
        db.flush()
        return task
    return persist


def _context(db):
    return SqlAlchemySetupContext(db, resolve_issued_operation=lambda reference: None)


def test_describe_operations_keeps_the_parts_apart_even_when_the_project_holds_a_separator(db, production):
    task = production(1, project="7 · 16К", item="КБ · 1")
    step = task.operations[0]
    info = _context(db).describe_operations((IssuedOperationRef(task.techcard_id, 2, task.id, step.id, 1),))[0]
    assert (info["project"], info["item"], info["operation"]) == ("7 · 16К", "КБ · 1", "Резка")
    assert info["label"] == "7 · 16К · КБ · 1 · Резка · ЭТК 1, рев. 2"


def test_describe_operations_is_one_batched_read_not_one_per_task(db, production):
    tasks = [production(number) for number in range(1, 6)]
    refs = tuple(IssuedOperationRef(task.techcard_id, 1, task.id, task.operations[0].id, 1) for task in tasks)
    statements = []
    event.listen(db.get_bind(), "before_cursor_execute", lambda *args: statements.append(args[2]))
    result = _context(db).describe_operations(refs)
    assert [item["item"] for item in result] == [f"КБ{number}" for number in range(1, 6)]
    assert len(statements) == 2  # one read of the tasks, one of the operations


def test_setup_operations_offers_machine_operations_only(db, production):
    task = production(1)
    page = _context(db).setup_operations(site=None, limit=10)
    assert [(item["production_operation_id"], item["etk_position"], item["operation"]) for item in page["items"]] == [(str(task.operations[0].id), 1, "Резка")]
    assert page["next_cursor"] is None  # the hand step «Ручная сборка» needs no machine, so it is never offered


def test_setup_operations_filters_the_site_before_paging_by_the_machine_queue_rule(db, production, monkeypatch):
    own = production(1, handed_to="ЦАР")       # oldest: the viewer's site
    free = production(2)                        # no site yet: visible to everyone (the machine queue's rule)
    for number in range(3, 7):                  # four newer tasks of the other site: they must not push `own` off the page
        production(number, handed_to="ЖУК")
    monkeypatch.setattr("app.workflows.equipment_setup_context.OPERATION_TASK_SCAN", 2)
    context = _context(db)
    seen, cursor = [], None
    while True:
        page = context.setup_operations(site="ЦАР", limit=10, after=cursor)
        seen += [item["item"] for item in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert seen == [free.item, own.item]  # newest first, the ЖУК tasks never listed, nothing lost
    monkeypatch.setattr("app.workflows.equipment_setup_context.OPERATION_TASK_SCAN", 100)
    assert len(context.setup_operations(site=None, limit=50)["items"]) == 6  # the full level sees every site


def test_setup_operations_pages_by_a_cursor_without_rescanning(db, production):
    for number in range(1, 5):
        production(number)
    context = _context(db)
    first = context.setup_operations(site=None, limit=2)
    second = context.setup_operations(site=None, limit=2, after=first["next_cursor"])
    assert [item["item"] for item in first["items"]] == ["КБ4", "КБ3"]
    assert [item["item"] for item in second["items"]] == ["КБ2", "КБ1"]
    assert second["next_cursor"] is None
    with pytest.raises(ValueError, match="курсор"):
        context.setup_operations(site=None, limit=2, after="мусор")


def test_setup_operations_skips_a_task_whose_etk_cannot_be_read(db, production, monkeypatch):
    broken, fine = production(1), production(2)
    original = SqlAlchemyProductionResourceContext._document

    def document(self, task):
        if task.id == broken.id:
            raise ResourceConflict("Точная ревизия ЭТК не найдена")
        return original(self, task)
    monkeypatch.setattr(SqlAlchemyProductionResourceContext, "_document", document)
    assert [item["item"] for item in _context(db).setup_operations(site=None, limit=10)["items"]] == [fine.item]
