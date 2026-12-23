from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from app.modules.production.resource_assignments import MachineBinding, PhysicalAllocation
from app.modules.production.resource_claims import ResourceConflict, ResourceKey, ResourceKind, ResourceWindow
from app.modules.techcards.project_cards import TechcardStatus
from app.shared.clock import SHOP_TZ
from app.workflows.production_resource_context import MachineUnit, SqlAlchemyProductionResourceContext
from tests.production.test_execution_persistence import execution_setup
from tests.production.test_machine_load import etk, make_task, single
from app.modules.production.execution import StartWorkCommand, start_work


# БД.ОБ units by record id (0172): ОБ.027.2 / ОБ.027.3 are one model, ОБ.098.1 another, a compressor supporting.
U2, U3, U98, AIR = (str(uuid4()) for _ in range(4))
M27, M98 = uuid4(), uuid4()


class Context(SqlAlchemyProductionResourceContext):
    def __init__(self, document):
        self.document = document

    def _document(self, task):
        return self.document

    def site(self, task, operators, machine_sites=()):
        return "ЦАР"

    def catalog(self):
        return (MachineUnit(UUID(U2), "ОБ.027.2", "Станок", "Модель", "ЦАР", M27),
            MachineUnit(UUID(U3), "ОБ.027.3", "Станок", "Модель", "ЖУК", M27),
            MachineUnit(UUID(U98), "ОБ.098.1", "Пресс", "P", "ЦАР", M98),
            MachineUnit(UUID(AIR), "ОБ.060.1", "Компрессор", "K", "ЦАР", uuid4(), "supporting"))


def data(machine="ОБ.027"):
    operation = single(1, "OP", "Резка")
    task = make_task(1, [operation])
    return task, operation, etk({"code": "OP", "stage": "Резка", "machine": machine})


def test_matching_family_is_not_a_license_to_choose_first_or_other_site():
    task, operation, document = data()
    context = Context(document)
    def allocation(identifier):
        return PhysicalAllocation(task.id, operation.id, (uuid4(),), (MachineBinding(1, identifier),))
    context.validate(task, allocation(U2))
    for identifier in (U3, U98, str(uuid4())):  # other site, other model, no such unit
        with pytest.raises(ResourceConflict):
            context.validate(task, allocation(identifier))
    with pytest.raises(ResourceConflict, match="Обеспечивающее оборудование"):
        context.validate(task, allocation(AIR))


def test_old_etk_family_must_name_one_model_or_the_etk_is_rebuilt():
    task, operation, document = data()
    context = Context(document)
    assert context.requirements(task, operation) == {1: frozenset({M27})}
    document = data(machine="ОБ.027")[2]
    document["operations"][0]["card"]["tooling"][1]["equipment_model_id"] = str(M98)
    assert Context(document).requirements(task, operation) == {1: frozenset({M98})}  # the model id wins over the number


def test_ambiguous_family_of_an_old_etk_is_a_conflict():
    task, operation, document = data()

    class Ambiguous(Context):
        def catalog(self):
            return (*super().catalog(), MachineUnit(uuid4(), "ОБ.027.5", "Другой", "X", "ЦАР", uuid4()))

    with pytest.raises(ResourceConflict, match="пересоберите ЭТК"):
        Ambiguous(document).requirements(task, operation)


def test_several_machine_models_of_one_operation_are_alternatives():
    """663К.2 CUT_COAX+2strip lists ОБ.094 «до 5,5 мм» and ОБ.095 «свыше 5,5»: a unit of either does the work."""
    task, operation, document = data()
    document["operations"][0]["card"]["tooling"].append({"section": "Оборудование", "inventory_number": "ОБ.098"})
    M_OTHER, OTHER_UNIT = uuid4(), str(uuid4())

    class Wider(Context):
        def catalog(self):
            return (*super().catalog(), MachineUnit(UUID(OTHER_UNIT), "ОБ.100.1", "Третий", "Z", "ЦАР", M_OTHER))

    context = Wider(document)
    assert context.requirements(task, operation) == {1: frozenset({M27, M98})}

    def allocation(*identifiers):
        return PhysicalAllocation(task.id, operation.id, (uuid4(),), tuple(MachineBinding(1, item) for item in identifiers))
    context.validate(task, allocation(U2))  # the first row's model
    context.validate(task, allocation(U98))  # the alternative
    with pytest.raises(ResourceConflict, match="не соответствует"):
        context.validate(task, allocation(OTHER_UNIT))  # a model the ETK does not name
    with pytest.raises(ResourceConflict, match="Явно выберите"):
        context.validate(task, allocation())  # the machine position still needs exactly one unit
    with pytest.raises(ResourceConflict, match="дважды"):
        context.validate(task, allocation(U2, U98))


def test_no_unit_of_the_etk_models_on_the_site_warns_and_assigns_without_a_machine():
    """РЗ-0035 Cat5e: the ETK lists ОБ.094 and ОБ.095, the site has neither — a warning, not a refusal (owner 29.10)."""
    task, operation, document = data()
    document["operations"][0]["card"]["tooling"].append({"section": "Оборудование", "inventory_number": "ОБ.098"})

    class Zhuk(Context):  # ЖУК: no ОБ.098 unit, and its ОБ.027.3 is written off here
        def site(self, task, operators, machine_sites=()):
            return "ЖУК"

        def catalog(self):
            return tuple(unit for unit in super().catalog() if str(unit.id) != U3)

    allocation = PhysicalAllocation(task.id, operation.id, (uuid4(),), ())
    warnings = Zhuk(document).validate(task, allocation, allow_missing=True)
    assert warnings == ("Операция ЭТК №1: на площадке ЖУК нет действующего станка ОБ.027, ОБ.098 из ЭТК"
                        " — назначено без станка",)
    # Opt-in only: a caller that cannot show the warning (auto-schedule, the queue's «Готово») is refused as before.
    with pytest.raises(ResourceConflict, match="Явно выберите"):
        Zhuk(document).validate(task, allocation)
    with pytest.raises(ResourceConflict, match="Явно выберите"):  # ЦАР has both models: the master must choose
        Context(document).validate(task, allocation, allow_missing=True)
    bound = PhysicalAllocation(task.id, operation.id, (uuid4(),), (MachineBinding(1, U2),))
    assert Context(document).validate(task, bound, allow_missing=True) == ()
    extra = PhysicalAllocation(task.id, operation.id, (uuid4(),), (MachineBinding(1, U2), MachineBinding(2, U98)))
    for allow in (False, True):  # a position the ETK does not have
        with pytest.raises(ResourceConflict, match="Явно выберите"):
            Context(document).validate(task, extra, allow_missing=allow)


def test_the_default_refusal_keeps_its_text_before_the_site_is_known():
    """Without `allow_missing` the missing machine is refused first, as before #1248: not «площадка не определена»."""
    task, operation, document = data()

    class Unknown(Context):
        def site(self, task, operators, machine_sites=()):
            raise ResourceConflict("Уточните площадку исполнителей операции")

    with pytest.raises(ResourceConflict, match="Явно выберите физический станок"):
        Unknown(document).validate(task, PhysicalAllocation(task.id, operation.id, (uuid4(),), ()))


def test_single_model_operation_still_refuses_another_model():
    task, operation, document = data()
    context = Context(document)
    with pytest.raises(ResourceConflict, match="не соответствует"):
        context.validate(task, PhysicalAllocation(task.id, operation.id, (uuid4(),), (MachineBinding(1, U98),)))


def test_cable_diameter_picks_the_fitting_alternative_only_when_it_decides():
    task, operation, document = data()
    tooling = document["operations"][0]["card"]["tooling"]
    tooling[1]["name"] = "BZW-886+Q2 | Станок резки провода с роторной зачисткой мал. — кабель Ø до 5,5 мм"
    tooling.append({"section": "Оборудование", "inventory_number": "ОБ.098",
                    "name": "BZW-50X | Станок резки провода с роторной зачисткой больш. — кабель Ø свыше 5,5 мм"})
    context = Context(document)
    assert context.fitting_models(task, operation) == {}  # Ø unknown: the master chooses
    document["operations"][0]["fields"] = {"wires": [{"outerDiameter": 5.2}]}
    assert context.fitting_models(task, operation) == {1: M27}
    document["operations"][0]["fields"] = {"wires": [{"outerDiameter": 6.1}]}
    assert context.fitting_models(task, operation) == {1: M98}
    document["operations"][0]["fields"] = {"wires": [{"outerDiameter": 5.2}, {"outerDiameter": 6.1}]}
    assert context.fitting_models(task, operation) == {}  # no one model fits every cable
    tooling[2]["name"] = "BZW-50X"  # a row without a range never fits by Ø
    document["operations"][0]["fields"] = {"wires": [{"outerDiameter": 5.2}]}
    assert context.fitting_models(task, operation) == {1: M27}


def test_cable_range_reads_the_row_text():
    from decimal import Decimal

    from app.workflows.production_resource_context import cable_range, fits

    assert cable_range("кабель Ø до 5,5 мм") == ("до", Decimal("5.5"))
    assert cable_range("кабель Ø свыше 5,5 мм") == ("свыше", Decimal("5.5"))
    assert cable_range("BZW-50X (большой) Ø свыше 5,5") == ("свыше", Decimal("5.5"))
    assert cable_range("BZW-50X") is None and cable_range("до 3 шт") is None
    assert fits(("до", Decimal("5.5")), Decimal("5.5")) and not fits(("свыше", Decimal("5.5")), Decimal("5.5"))


def test_missing_tooling_is_unknown_not_manual():
    task, operation, document = data()
    document["operations"][0]["card"] = {}
    with pytest.raises(ResourceConflict, match="Оборудование операции не определено"):
        Context(document).requirements(task, operation)
    document["operations"][0]["card"]["tooling"] = []
    assert Context(document).requirements(task, operation) == {1: frozenset()}


def test_missing_pinned_revision_never_falls_forward_to_current():
    task, _, document = data()
    task = replace(task, techcard_id=uuid4(), techcard_revision=2)
    card = SimpleNamespace(status=TechcardStatus.ISSUED.value, revision=3, document=document)
    session = SimpleNamespace(get=lambda *args: card, scalar=lambda *args: None)
    with pytest.raises(ResourceConflict, match="не подставляется"):
        SqlAlchemyProductionResourceContext(session)._document(task)
    card.revision = 2
    assert SqlAlchemyProductionResourceContext(session)._document(task) is document


def test_unknown_legacy_machine_blocks_but_completed_interval_does_not():
    engine, sessions, _, _, operator, task, _, now = execution_setup()
    try:
        with sessions() as session:
            context = SqlAlchemyProductionResourceContext(session)
            begin = now.replace(tzinfo=SHOP_TZ)
            machine = ResourceKey(ResourceKind.MACHINE, U2)
            with pytest.raises(ResourceConflict, match="неуточнённым"):
                context.assert_legacy_available(machine, ResourceWindow(begin, begin + timedelta(hours=1)))
            context.assert_legacy_available(machine, ResourceWindow(begin + timedelta(days=20), begin + timedelta(days=21)))
    finally:
        engine.dispose()


def test_legacy_active_work_without_plan_still_blocks_resources_after_plan_end():
    engine, sessions, factory, _, operator, task, _, now = execution_setup()
    try:
        start_work(StartWorkCommand(task.id, task.operations[0].id, (), operator, now), factory())
        with factory() as uow:
            current = uow.production.get(task.id)
            uow.production.add(current.with_operations((current.operations[0].with_shares((), "Мастер"),)))
            uow.commit()
        with sessions() as session:
            context = SqlAlchemyProductionResourceContext(session)
            begin = (now + timedelta(days=20)).replace(tzinfo=SHOP_TZ)
            for resource in (ResourceKey(ResourceKind.MACHINE, U2), ResourceKey(ResourceKind.PERSON, str(operator.id))):
                with pytest.raises(ResourceConflict):
                    context.assert_legacy_available(resource, ResourceWindow(begin, begin + timedelta(hours=1)))
    finally:
        engine.dispose()


def test_cable_range_reads_the_diameter_not_other_sizes():
    from decimal import Decimal
    from app.workflows.production_resource_context import cable_range

    assert cable_range("длина реза до 9999 мм, кабель Ø до 5,5 мм") == ("до", Decimal("5.5"))
    assert cable_range("сечение до 6 мм2, Ø свыше 5,5") == ("свыше", Decimal("5.5"))
    assert cable_range("кабель свыше 5,5 мм") == ("свыше", Decimal("5.5"))
    assert cable_range("поворот 90 мм") is None
