"""Сводное задание (owner 07.12.2026): one group per kind and machine for a multi-КБ project, line «Готово», machine."""

from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.main import app
from app.modules.production.cutting import BATCH_RECIPE_VERSION, digest
from app.modules.production.cutting_batch import good_allowed
from app.modules.production.cutting_infrastructure import CuttingOutputRow
from app.modules.production.domain import ProductionValidationError
from app.modules.techcards.project_cards import ProjectTechcard
from app.workflows.production_resource_context import MachineUnit
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_cutting_batch_lines import harness

NOW = datetime(2026, 9, 22, 9)
PROJECT = "663К.2"


def issue(index, doc):
    card = ProjectTechcard.create(project=PROJECT, item_index=index, product_name=f"Жгут {index}",
                                  source_calculation="", deadline=None, now=NOW).rebuild(doc, NOW).issue(NOW)
    with app.state.techcards_uow_factory() as uow:
        uow.techcards.save(card)
        uow.commit()
    return card


def launch(client, cards, quantity=4):
    response = client.post("/api/production/launch-ready/launch", json={"items": [
        {"techcard_id": str(card.id), "techcard_version": card.version, "launched": 0, "quantity": quantity}
        for card in cards]})
    assert response.status_code == 200, response.text
    return response.json()


def groups(client):
    response = client.get("/api/production/cutting-groups")
    assert response.status_code == 200, response.text
    return [group for group in response.json()["groups"] if group["state"] != "cancelled"]


def wires(index):
    """A 663К.2-like mix: shared hook-up wires (one setup across КБ) and КБ-own cables."""
    colours = ["белый", "желтый", "синий", "красный"]
    found = [{"art": f"НВ4 0,75 {colours[index % 4]}", "name": f"Провод НВ4 0,75 {colours[index % 4]}",
              "length": 100 + 20 * index, "qty": 2},
             {"art": "НВ4 0,75 белый", "name": "Провод НВ4 0,75 белый", "length": 500 - 10 * index, "qty": 1}]
    if index % 5 == 0:
        found.append({"art": "ParLan Cat5e 4x2x0,60", "name": "ParLan Patch Cat5e", "length": 460, "qty": 1})
    return found


def test_663k2_seventeen_kb_make_one_group_per_kind_and_machine(production_api):
    client, _ = production_api
    cards = [issue(f"КБ{i}", harness(wires(i), marks=None if i % 3 else False, tubes=None if i % 2 else False))
             for i in range(1, 18)]
    result = launch(client, cards)
    assert not result["refused"] and not result["grouping_refused"]
    current = groups(client)
    assert sorted((g["kind"], len(g["rows"])) for g in current) == [
        ("cut", 17), ("labels", len([i for i in range(1, 18) if i % 3])), ("tubes", len([i for i in range(1, 18) if i % 2]))]
    assert all(g["recipe_version"] == BATCH_RECIPE_VERSION for g in current)
    with app.state.production_uow_factory() as uow:
        for group in uow.cutting.list():
            assert group.recipe_key == digest(group.recipe)
    cut = next(g for g in current if g["kind"] == "cut")
    assert cut["machine"] == {"model": "ОБ.019", "label": "Резка и зачистка ОБ.019", "unit_id": None, "unit_label": None}
    lines = cut["lines"]
    assert len(lines) == sum(len(wires(i)) for i in range(1, 18))
    assert cut["progress"] == {"kb_done": 0, "kb_total": 17, "pieces_done": 0,
                               "pieces_total": sum(sum(w["qty"] for w in wires(i)) * 4 for i in range(1, 18))}
    # Order: one block per wire (setup), lengths descending inside it; a separator only on the first line of a block.
    blocks = [line["art"] for line in lines if line["setup_change"]]
    assert len(blocks) == len(set(blocks)) == len({line["art"] for line in lines})
    for art in blocks:
        lengths = [line["length_mm"] for line in lines if line["art"] == art]
        assert lengths == sorted(lengths, reverse=True)
    first = lines[0]
    assert first["setup_change"] and first["setup_text"].startswith("Заправьте ")
    assert {"member_id", "task_id", "task_number", "item", "item_name", "key", "kind", "setup_key", "art", "name",
            "length_mm", "strip_a", "strip_b", "text", "place", "plan", "done", "left", "warnings"} <= set(first)
    assert first["strip_a"] == {"length_mm": 6, "mode": ""}
    row = next(r for r in cut["rows"] if r["item"] == "КБ5")
    assert len(row["lines"]) == 3 and row["kb_done"] is False
    assert {line["key"] for line in row["lines"]} <= {line["key"] for line in lines if line["item"] == "КБ5"}
    assert Decimal(row["blank_quantity"]) == 4 * 4
    labels = next(g for g in current if g["kind"] == "labels")
    assert labels["machine"]["model"] == "ОБ.057"
    assert [line["text"] for line in labels["lines"] if line["item"] == "КБ1"] == ["SA2.OUT", "FRX.663К.2.КБ1.{№}"]


def test_two_machine_models_make_two_groups(production_api):
    client, _ = production_api
    cards = [issue("КБ1", harness(wires(1), marks=False, tubes=False)),
             issue("КБ2", harness(wires(2), marks=False, tubes=False)),
             issue("КБ3", harness(wires(3), machine="ОБ.095", marks=False, tubes=False))]
    launch(client, cards)
    shape = sorted((g["machine"]["model"], sorted(r["item"] for r in g["rows"])) for g in groups(client))
    assert shape == [("ОБ.019", ["КБ1", "КБ2"]), ("ОБ.095", ["КБ3"])]


def action(client, operator, group, name, *, key=None, **payload):
    return client.post(f"/api/production/cutting-groups/{group['id']}/{name}", params={"on_behalf_of": str(operator)},
                       headers={"Idempotency-Key": key or str(uuid4())}, json={"version": group["version"], **payload})


@pytest.fixture
def started(production_api):
    client, operator = production_api
    launch(client, [issue("КБ1", harness(marks=False, tubes=False)), issue("КБ2", harness(marks=False, tubes=False))])
    group = groups(client)[0]
    assigned = client.post(f"/api/production/cutting-groups/{group['id']}/assign",
                           json={"version": group["version"], "operator_ids": [str(operator)]})
    assert assigned.status_code == 200, assigned.text
    response = action(client, operator, assigned.json()["group"], "start")
    assert response.status_code == 200, response.text
    return client, operator, response.json()["group"]


def line_of(group, item, key):
    return next(line for line in group["lines"] if line["item"] == item and line["key"] == key)


def post_line(client, operator, group, item, key, quantity, *, idempotency=None):
    line = line_of(group, item, key)
    return action(client, operator, group, "line", key=idempotency, member_id=line["member_id"], line_key=key,
                  quantity=quantity)


def outputs():
    with app.state.production_uow_factory() as uow:
        return len(uow.session.scalars(select(CuttingOutputRow)).all())


def test_line_progress_posts_the_kb_only_when_all_its_lines_are_done(started):
    client, operator, group = started
    assert line_of(group, "КБ1", "1:1")["plan"] == 8 and line_of(group, "КБ1", "1:2")["plan"] == 4
    first = post_line(client, operator, group, "КБ1", "1:1", 8)
    assert first.status_code == 200, first.text
    group = first.json()["group"]
    assert line_of(group, "КБ1", "1:1")["done"] == 8 and line_of(group, "КБ1", "1:1")["left"] == 0
    row = next(r for r in group["rows"] if r["item"] == "КБ1")
    assert row["good"] == "0" and row["kb_done"] is False and outputs() == 0
    second = post_line(client, operator, group, "КБ1", "1:2", 10, idempotency="kb1-last")  # capped at the plan (4)
    assert second.status_code == 200, second.text
    group = second.json()["group"]
    row = next(r for r in group["rows"] if r["item"] == "КБ1")
    assert Decimal(row["good"]) == 4 and row["kb_done"] is True and outputs() == 1
    assert group["progress"]["kb_done"] == 1 and group["progress"]["pieces_done"] == 12
    # The same key again: the recorded outcome, nothing posted twice.
    replay = action(client, operator, {**group, "version": started[2]["version"] + 1}, "line", key="kb1-last",
                    member_id=row["id"], line_key="1:2", quantity=10)
    assert replay.status_code == 200, replay.text
    assert outputs() == 1
    full = post_line(client, operator, group, "КБ1", "1:2", 1)
    assert full.status_code == 422 and "уже выполнена" in full.json()["detail"]
    back = post_line(client, operator, group, "КБ1", "1:1", -1)
    assert back.status_code == 422 and "уже сданы" in back.json()["detail"]


def test_partial_line_progress_can_be_returned_down_to_zero(started):
    client, operator, group = started
    some = post_line(client, operator, group, "КБ2", "1:1", 3)
    assert some.status_code == 200, some.text
    group = some.json()["group"]
    assert line_of(group, "КБ2", "1:1")["done"] == 3 and outputs() == 0
    back = post_line(client, operator, group, "КБ2", "1:1", -5)
    assert back.status_code == 200, back.text
    group = back.json()["group"]
    assert line_of(group, "КБ2", "1:1")["done"] == 0
    none = post_line(client, operator, group, "КБ2", "1:1", -1)
    assert none.status_code == 422 and "Нечего вернуть" in none.json()["detail"]


def test_line_needs_an_idempotency_key_and_a_started_group(production_api):
    client, operator = production_api
    launch(client, [issue("КБ1", harness(marks=False, tubes=False))])
    group = groups(client)[0]
    line = group["lines"][0]
    response = action(client, operator, group, "line", member_id=line["member_id"], line_key=line["key"], quantity=1)
    assert response.status_code in (403, 422), response.text
    missing = client.post(f"/api/production/cutting-groups/{group['id']}/line",
                          json={"version": group["version"], "member_id": line["member_id"], "line_key": line["key"],
                                "quantity": 1})
    assert missing.status_code == 422


def test_task_change_of_a_combined_member_compares_its_own_row(production_api):
    client, _ = production_api
    launch(client, [issue("КБ1", harness(marks=False, tubes=False)), issue("КБ2", harness(marks=False, tubes=False, lead=1))])
    with app.state.production_uow_factory() as uow:
        group = uow.cutting.list()[0]
        member = uow.cutting.members(group.id)[0]
        task = uow.production.get(member.task_id)
        uow.cutting.task_changed(task, previous_revision=task.techcard_revision)  # unchanged — no refusal
        with pytest.raises(ProductionValidationError, match="тираж"):
            uow.cutting.task_changed(replace(task, quantity=task.quantity + 1), previous_revision=task.techcard_revision)


MODEL, OTHER = uuid4(), uuid4()


class Resolver:
    """БД.ОБ stand-in: every ETK operation of a PF needs `models[item]` (default MODEL); two units on the group site."""

    def __init__(self, site, models=None):
        self.units = (MachineUnit(uuid4(), "ОБ.019", "Резка и зачистка", "BZW-D2.0S", site, MODEL),
                      MachineUnit(uuid4(), "ОБ.095", "Другой станок", "X", site, OTHER))
        self.models = models or {}

    def catalog(self):
        return self.units

    @staticmethod
    def matches(machine, model, site):
        return machine.site == site and machine.model_id == model and machine.operational

    def requirements(self, task, operation):
        models = self.models.get(task.item, MODEL)
        if isinstance(models, Exception):
            raise models
        allowed = frozenset(models) if isinstance(models, (set, frozenset)) else frozenset({models} - {None})
        return {position: allowed for position in operation.etk_positions}

    def site(self, task, operator_ids, machine_sites=()):
        return self.units[0].site

    def validate(self, task, allocation, *, allow_missing=False):
        pass

    def assert_legacy_available(self, resource, window, *, excluding=()):
        pass

    @staticmethod
    def family_label(model, catalog):
        return ""


def with_resources(resolver):
    from app.modules.production.infrastructure import SqlAlchemyProductionUnitOfWork
    from app.modules.production.resource_assignment_infrastructure import SqlAlchemyProductionResources
    from app.modules.production.resource_infrastructure import ResourceGenerationRow

    sessions = app.state.production_uow_factory().session_factory
    with sessions() as db:
        db.add(ResourceGenerationRow(id=1, version=0))
        db.commit()
    app.state.production_uow_factory = lambda: SqlAlchemyProductionUnitOfWork(
        sessions, lambda db: SqlAlchemyProductionResources(db, resolver))
    return sessions


def test_assign_one_machine_binds_each_kb_at_its_own_etk_position_and_starts(production_api):
    from app.modules.production.resource_assignment_infrastructure import (ResourceAllocationMachineRow,
                                                                           ResourceAllocationMemberRow)
    client, operator = production_api
    launch(client, [issue("КБ1", harness(marks=False, tubes=False)), issue("КБ2", harness(marks=False, tubes=False, lead=1))])
    group = groups(client)[0]
    resolver = Resolver(group["site"])
    sessions = with_resources(resolver)
    unit = resolver.units[0]
    options = client.get(f"/api/production/cutting-groups/{group['id']}/assign-options")
    assert options.status_code == 200, options.text
    assert options.json()["machines"] == [{"id": str(unit.id), "label": "ОБ.019 Резка и зачистка", "model": "BZW-D2.0S"}]
    assert options.json()["default_machine_id"] == str(unit.id)
    assert {item["id"] for item in options.json()["operators"]} >= {str(operator)}
    response = client.post(f"/api/production/cutting-groups/{group['id']}/assign", json={
        "version": group["version"], "operator_ids": [str(operator)], "machine_id": str(unit.id)})
    assert response.status_code == 200, response.text
    assigned = response.json()["group"]
    assert assigned["machine"]["unit_id"] == str(unit.id) and assigned["machine"]["unit_label"] == "ОБ.019 Резка и зачистка"
    with sessions() as db:
        bound = db.execute(select(ResourceAllocationMemberRow.operation_id, ResourceAllocationMachineRow.etk_position,
                                  ResourceAllocationMachineRow.machine_id)
                           .join(ResourceAllocationMachineRow, ResourceAllocationMachineRow.allocation_id
                                 == ResourceAllocationMemberRow.allocation_id)
                           .where(ResourceAllocationMemberRow.current.is_(True))).all()
    positions = {str(operation_id): (position, str(machine)) for operation_id, position, machine in bound}
    by_item = {row["item"]: positions[row["operation_id"]] for row in assigned["rows"]}
    assert by_item == {"КБ1": (1, str(unit.id)), "КБ2": (2, str(unit.id))}
    started = action(client, operator, assigned, "start")
    assert started.status_code == 200, started.text  # positions differ, the machine is the same


def test_assign_machine_of_another_model_is_refused_per_kb(production_api):
    client, operator = production_api
    launch(client, [issue("КБ1", harness(marks=False, tubes=False)), issue("КБ2", harness(marks=False, tubes=False))])
    group = groups(client)[0]
    resolver = Resolver(group["site"], models={"КБ2": OTHER})
    with_resources(resolver)
    response = client.post(f"/api/production/cutting-groups/{group['id']}/assign", json={
        "version": group["version"], "operator_ids": [str(operator)], "machine_id": str(resolver.units[0].id)})
    assert response.status_code == 422, response.text
    assert "КБ2" in response.json()["detail"] and "КБ1" not in response.json()["detail"]


THIRD = uuid4()


class Alternatives(Resolver):
    """663К.2 CUT_COAX+2strip: ОБ.094 «до 5,5 мм» or ОБ.095 «свыше 5,5» (both rows in the ETK), and a third model."""

    def __init__(self, site, models=None):
        super().__init__(site, {"КБ1": {MODEL, OTHER}, "КБ2": {MODEL, OTHER}, **(models or {})})
        self.units = (*self.units, MachineUnit(uuid4(), "ОБ.100", "Третий станок", "Y", site, THIRD))


def test_alternative_models_list_both_machines_and_bind_either(production_api):
    from app.modules.production.resource_assignment_infrastructure import (ResourceAllocationMachineRow,
                                                                           ResourceAllocationMemberRow)
    client, operator = production_api
    launch(client, [issue("КБ1", harness(marks=False, tubes=False)), issue("КБ2", harness(marks=False, tubes=False, lead=1))])
    group = groups(client)[0]
    resolver = Alternatives(group["site"])
    sessions = with_resources(resolver)
    options = client.get(f"/api/production/cutting-groups/{group['id']}/assign-options").json()
    assert [item["label"] for item in options["machines"]] == ["ОБ.019 Резка и зачистка", "ОБ.095 Другой станок"]
    assert options["default_machine_id"] is None and options["machines_error"] is None  # the master chooses
    third = client.post(f"/api/production/cutting-groups/{group['id']}/assign", json={
        "version": group["version"], "operator_ids": [str(operator)], "machine_id": str(resolver.units[2].id)})
    assert third.status_code == 422, third.text
    assert "ОБ.100 не подходит" in third.json()["detail"] and "КБ1" in third.json()["detail"]
    unit = resolver.units[1]  # the second alternative, not the card's first row
    response = client.post(f"/api/production/cutting-groups/{group['id']}/assign", json={
        "version": group["version"], "operator_ids": [str(operator)], "machine_id": str(unit.id)})
    assert response.status_code == 200, response.text
    with sessions() as db:
        bound = {str(machine) for machine in db.scalars(select(ResourceAllocationMachineRow.machine_id).join(
            ResourceAllocationMemberRow, ResourceAllocationMachineRow.allocation_id == ResourceAllocationMemberRow.allocation_id)
            .where(ResourceAllocationMemberRow.current.is_(True)))}
    assert bound == {str(unit.id)}


def test_alternatives_refuse_a_kb_whose_etk_excludes_the_chosen_model(production_api):
    client, operator = production_api
    launch(client, [issue("КБ1", harness(marks=False, tubes=False)), issue("КБ2", harness(marks=False, tubes=False))])
    group = groups(client)[0]
    resolver = Alternatives(group["site"], models={"КБ2": MODEL})
    with_resources(resolver)
    response = client.post(f"/api/production/cutting-groups/{group['id']}/assign", json={
        "version": group["version"], "operator_ids": [str(operator)], "machine_id": str(resolver.units[1].id)})
    assert response.status_code == 422, response.text
    assert "КБ2" in response.json()["detail"] and "КБ1" not in response.json()["detail"]


def test_alternatives_preselect_only_the_unit_whose_cable_range_fits(production_api):
    client, _ = production_api
    launch(client, [issue("КБ1", harness(marks=False, tubes=False)), issue("КБ2", harness(marks=False, tubes=False))])
    group = groups(client)[0]
    resolver = Alternatives(group["site"])
    resolver.fitting_models = lambda task, operation: {position: OTHER for position in operation.etk_positions}
    with_resources(resolver)
    options = client.get(f"/api/production/cutting-groups/{group['id']}/assign-options").json()
    assert options["default_machine_id"] == str(resolver.units[1].id)
    resolver.fitting_models = lambda task, operation: ({} if task.item == "КБ2"
                                                       else {position: OTHER for position in operation.etk_positions})
    options = client.get(f"/api/production/cutting-groups/{group['id']}/assign-options").json()
    assert options["default_machine_id"] is None  # КБ2's Ø does not decide


def test_assign_options_say_why_the_machines_of_a_kb_are_unknown(production_api):
    from app.modules.production.resource_claims import ResourceConflict

    client, _ = production_api
    launch(client, [issue("КБ1", harness(marks=False, tubes=False)), issue("КБ2", harness(marks=False, tubes=False))])
    group = groups(client)[0]
    resolver = Resolver(group["site"], models={"КБ2": ResourceConflict("Модели оборудования из ЭТК нет среди единиц БД.ОБ")})
    with_resources(resolver)
    options = client.get(f"/api/production/cutting-groups/{group['id']}/assign-options").json()
    assert [item["label"] for item in options["machines"]] == ["ОБ.019 Резка и зачистка"]
    assert options["machines_error"] == "КБ2: Модели оборудования из ЭТК нет среди единиц БД.ОБ"


def real_check(site):
    """Alternatives with the real `validate` of the БД.ОБ context; the task's site is `site`."""
    from app.workflows.production_resource_context import SqlAlchemyProductionResourceContext

    class RealCheck(Alternatives):
        validate = SqlAlchemyProductionResourceContext.validate

        def site(self, task, operator_ids, machine_sites=()):
            return site

    return RealCheck


def test_no_active_unit_of_the_etk_models_on_the_site_assigns_with_a_warning(production_api):
    """РЗ-0035 Cat5e: the ETK names ОБ.094 and ОБ.095, the group's site has no unit of either — the group is assigned
    without a machine and the answer warns; with a unit on the site the master still has to choose it (409)."""
    client, operator = production_api
    launch(client, [issue("КБ1", harness(marks=False, tubes=False)), issue("КБ2", harness(marks=False, tubes=False, lead=1)),
                    issue("КБ3", harness(marks=False, tubes=False))])
    group = groups(client)[0]
    elsewhere = "ЖУК" if group["site"] != "ЖУК" else "ЦАР"
    sessions = with_resources(real_check(group["site"])(elsewhere))  # both alternatives stand on the other site
    options = client.get(f"/api/production/cutting-groups/{group['id']}/assign-options").json()
    assert options["machines"] == [] and options["machines_error"] is None
    response = client.post(f"/api/production/cutting-groups/{group['id']}/assign", json={
        "version": group["version"], "operator_ids": [str(operator)]})
    assert response.status_code == 200, response.text
    assert response.json()["warnings"] == [  # one line per text; КБ2's cut is the second ETK operation (lead=1)
        f"{items}: Операция ЭТК №{position}: на площадке {group['site']} нет действующего станка из ЭТК — назначено без станка"
        for items, position in (("КБ1, КБ3", 1), ("КБ2", 2))]
    assert {row["state"] for row in response.json()["group"]["rows"]} == {"assigned"}
    with sessions() as db:
        from app.modules.production.resource_assignment_infrastructure import (ResourceAllocationMachineRow,
                                                                               ResourceAllocationMemberRow)
        assert db.scalars(select(ResourceAllocationMemberRow).where(ResourceAllocationMemberRow.current.is_(True))).all()
        assert not db.scalars(select(ResourceAllocationMachineRow)).all()
    # The card's line is read from the allocations, not kept from the POST: it is there on every load and after a
    # re-assign of the same operator (no new allocation, no new warning in that answer).
    derived = ["КБ1, КБ2, КБ3: назначено без станка"]
    assert response.json()["group"]["machine_warnings"] == derived
    [listed] = [item for item in groups(client) if item["id"] == group["id"]]
    assert listed["machine_warnings"] == derived
    again = client.post(f"/api/production/cutting-groups/{group['id']}/assign", json={
        "version": listed["version"], "operator_ids": [str(operator)]})
    assert again.status_code == 200, again.text
    assert again.json()["group"]["machine_warnings"] == derived


def test_a_unit_of_the_etk_models_on_the_site_must_still_be_chosen(production_api):
    client, operator = production_api
    launch(client, [issue("КБ1", harness(marks=False, tubes=False))])
    group = groups(client)[0]
    with_resources(real_check(group["site"])(group["site"]))
    refused = client.post(f"/api/production/cutting-groups/{group['id']}/assign", json={
        "version": group["version"], "operator_ids": [str(operator)]})
    assert refused.status_code == 409, refused.text
    assert "Явно выберите физический станок" in refused.json()["detail"]


def test_a_resource_conflict_reaches_the_master_with_its_own_text(production_api):
    from app.modules.production.resource_claims import ResourceConflict

    class Busy(Resolver):
        def validate(self, task, allocation, *, allow_missing=False):
            raise ResourceConflict("Станок ОБ.019 занят другим заданием")

    client, operator = production_api
    launch(client, [issue("КБ1", harness(marks=False, tubes=False))])
    group = groups(client)[0]
    resolver = Busy(group["site"])
    with_resources(resolver)
    response = client.post(f"/api/production/cutting-groups/{group['id']}/assign", json={
        "version": group["version"], "operator_ids": [str(operator)], "machine_id": str(resolver.units[0].id)})
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "Станок ОБ.019 занят другим заданием"


def test_combined_group_rows_stay_out_of_the_machine_queue(production_api):
    client, operator = production_api
    launch(client, [issue("КБ1", harness(marks=False, tubes=False))])
    group = groups(client)[0]
    queue = client.get("/api/production/cutting-queue", params={"machine_id": "all"})
    assert queue.status_code == 200, queue.text
    assert all(row["group_id"] != group["id"] for row in queue.json()["rows"])
    row = group["rows"][0]
    done = client.post("/api/production/cutting-queue/done", headers={"Idempotency-Key": str(uuid4())},
                       json={"task_id": row["task_id"], "operation_id": row["operation_id"], "quantity": 1})
    assert done.status_code == 422 and "Сводное задание" in done.json()["detail"]
    assert UUID(row["task_id"])


def test_grouping_existing_tasks_makes_combined_groups_with_a_line_summary(production_api):
    from app.modules.production.application import LaunchProductionCommand, launch_production
    from app.modules.production.launchable import launch_operations, launch_route
    from tests.factories import Actor
    from tests.production.test_api import MASTER_ID

    client, _ = production_api
    for index in ("КБ1", "КБ2"):
        card = issue(index, harness())
        launch_production(LaunchProductionCommand(
            idempotency_key=f"historical-{index}", project=card.project, item=card.item_index, name=card.product_name,
            quantity=4, fulfillment_request_id=None, deadline=None,
            operations=launch_operations(launch_route(card.document).steps, 4),
            actor=Actor(id=MASTER_ID, name="Мастер", department="Производство"), now=NOW,
            techcard_id=card.id, techcard_revision=card.revision), app.state.production_uow_factory())
    url = "/api/production/cutting-groups/from-existing"
    preview = client.post(url, json={"project": PROJECT})
    assert preview.status_code == 200, preview.text
    proposals = preview.json()["groups"]
    assert sorted((g["kind"], g["recipe_version"], len(g["members"])) for g in proposals) == [
        ("cut", 3, 2), ("labels", 3, 2), ("tubes", 3, 2)]
    cut = next(g for g in proposals if g["kind"] == "cut")
    assert cut["recipe_summary"]["machine"]["key"] == "ОБ.019" and cut["recipe_summary"]["lines"] == 2
    applied = client.post(url, json={"project": PROJECT, "dry_run": False})
    assert applied.status_code == 200, applied.text
    assert not applied.json()["refused"]
    assert sorted((g["kind"], len(g["rows"])) for g in groups(client)) == [("cut", 2), ("labels", 2), ("tubes", 2)]


def test_refresh_moves_an_unstarted_strict_group_into_the_combined_one(production_api, monkeypatch):
    from app.modules.production import cutting

    client, _ = production_api
    one = [{"art": "НВ4 0,75 белый", "name": "Провод НВ4 0,75 белый", "length": 220, "qty": 1}]
    strip = {"a": True, "b": True, "lenA": "6", "lenB": "6", "modeA": "full", "modeB": "full"}
    # Launched before the combined path existed: a single-wire cut PF grouped by the strict recipe (version 1).
    strict = cutting._pf_recipe
    monkeypatch.setattr(cutting, "_preferred_recipe", lambda *args, machine_row=None: strict(*args))
    launch(client, [issue("КБ1", harness(one, strip=strip, marks=False, tubes=False)),
                    issue("КБ2", harness(one, strip=strip, marks=False, tubes=False))])
    monkeypatch.undo()
    old = groups(client)
    assert [(g["recipe_version"], len(g["rows"])) for g in old] == [(1, 2)]
    refreshed = client.post(f"/api/production/cutting-groups/{old[0]['id']}/refresh-etk",
                            json={"version": old[0]["version"]})
    assert refreshed.status_code == 200, refreshed.text
    current = groups(client)
    assert [(g["id"], g["number"], g["recipe_version"], len(g["rows"])) for g in current] == [
        (old[0]["id"], old[0]["number"], BATCH_RECIPE_VERSION, 2)]
    assert len(current[0]["lines"]) == 2 and current[0]["lines"][0]["strip_a"] == {"length_mm": 6, "mode": "full"}


def submit_defect(client, operator, group, item, defects):
    row = next(r for r in group["rows"] if r["item"] == item)
    return action(client, operator, group, "submit", rows=[{
        "member_id": row["id"], "good_quantity": "0", "defect_quantity": str(defects),
        "defect_character": "Размер", "defect_description": "Короткий рез"}])


def test_a_defect_set_counts_as_made_pieces_on_every_line_and_the_rest_still_posts(started):
    client, operator, group = started
    response = submit_defect(client, operator, group, "КБ1", 1)
    assert response.status_code == 200, response.text
    group = response.json()["group"]
    assert [line_of(group, "КБ1", key)["done"] for key in ("1:1", "1:2")] == [2, 1]
    assert [line_of(group, "КБ1", key)["returnable"] for key in ("1:1", "1:2")] == [0, 0]
    back = post_line(client, operator, group, "КБ1", "1:1", -2)
    assert back.status_code == 422 and "уже сданы" in back.json()["detail"]
    first = post_line(client, operator, group, "КБ1", "1:1", 6)
    assert first.status_code == 200, first.text
    group = first.json()["group"]
    assert line_of(group, "КБ1", "1:1")["returnable"] == 6
    version = group["version"]
    rest = post_line(client, operator, group, "КБ1", "1:2", 3, idempotency="kb1-rest")
    assert rest.status_code == 200, rest.text
    group = rest.json()["group"]
    row = next(r for r in group["rows"] if r["item"] == "КБ1")
    assert (Decimal(row["good"]), Decimal(row["defects"]), row["kb_done"]) == (3, 1, True)
    assert [(line_of(group, "КБ1", key)["done"], line_of(group, "КБ1", key)["plan"]) for key in ("1:1", "1:2")] == [
        (8, 8), (4, 4)]
    assert outputs() == 2
    replay = action(client, operator, {**group, "version": version}, "line", key="kb1-rest",
                    member_id=row["id"], line_key="1:2", quantity=3)
    assert replay.status_code == 200, replay.text
    assert outputs() == 2


def test_the_kb_window_never_hands_in_good_beyond_the_ticked_cuts(started):
    """Walk 09.12: «Брак…» handed in a whole КБ with 3 of 14 cuts ticked. Good through the КБ window is refused beyond
    the sets the ticked lines cover; a defect alone still goes through."""
    client, operator, group = started
    one = post_line(client, operator, group, "КБ1", "1:1", 8)  # 1:2 untouched: no set is cut yet
    assert one.status_code == 200, one.text
    group = one.json()["group"]
    row = next(r for r in group["rows"] if r["item"] == "КБ1")
    refused = action(client, operator, group, "submit", rows=[{
        "member_id": row["id"], "good_quantity": "4", "defect_quantity": "0"}])
    assert refused.status_code == 422 and "годных больше, чем отмечено отрезков (0 шт)" in refused.json()["detail"]
    assert outputs() == 0
    two = post_line(client, operator, group, "КБ1", "1:2", 2)  # 2 sets covered → posted by the lines themselves
    assert two.status_code == 200, two.text
    group = two.json()["group"]
    assert Decimal(next(r for r in group["rows"] if r["item"] == "КБ1")["good"]) == 2
    more = action(client, operator, group, "submit", rows=[{
        "member_id": row["id"], "good_quantity": "1", "defect_quantity": "0"}])
    assert more.status_code == 422 and "КБ1" in more.json()["detail"]
    defect = submit_defect(client, operator, group, "КБ1", 1)
    assert defect.status_code == 200, defect.text
    assert outputs() == 2


def test_good_allowed_counts_only_sets_the_lines_cover_beyond_the_handed_in():
    lines = [{"key": "a", "per_unit": "2"}, {"key": "b", "per_unit": "1"}]
    assert good_allowed(lines, {"a": Decimal(8)}, Decimal(4), Decimal(0)) == 0
    assert good_allowed(lines, {"a": Decimal(8), "b": Decimal(3)}, Decimal(4), Decimal(1)) == 2
    assert good_allowed(lines, {"a": Decimal(8), "b": Decimal(4)}, Decimal(4), Decimal(4)) == 0
    assert good_allowed([], {}, Decimal(4), Decimal(0)) is None


def test_a_return_stops_at_what_the_kb_handed_in(started):
    client, operator, group = started
    some = post_line(client, operator, group, "КБ2", "1:1", 5)
    assert some.status_code == 200, some.text
    group = some.json()["group"]
    assert line_of(group, "КБ2", "1:1")["returnable"] == 5
    defect = submit_defect(client, operator, group, "КБ2", 1)
    assert defect.status_code == 200, defect.text
    group = defect.json()["group"]
    # The defect set was among the 5 pieces already ticked (line is ahead of the handed-in 1 set × 2 per set): the line
    # keeps 5, and may give back only what is above the handed-in set.
    assert line_of(group, "КБ2", "1:1")["done"] == 5 and line_of(group, "КБ2", "1:1")["returnable"] == 3
    back = post_line(client, operator, group, "КБ2", "1:1", -5)
    assert back.status_code == 200, back.text
    assert line_of(back.json()["group"], "КБ2", "1:1")["done"] == 2


def test_assign_without_a_machine_when_no_kb_needs_one(production_api):
    client, operator = production_api
    launch(client, [issue("КБ1", harness(marks=False, tubes=False)), issue("КБ2", harness(marks=False, tubes=False))])
    group = groups(client)[0]
    resolver = Resolver(group["site"], models={"КБ1": None, "КБ2": None})
    with_resources(resolver)
    options = client.get(f"/api/production/cutting-groups/{group['id']}/assign-options")
    assert options.status_code == 200, options.text
    assert options.json()["machines"] == [] and options.json()["default_machine_id"] is None
    needless = client.post(f"/api/production/cutting-groups/{group['id']}/assign", json={
        "version": group["version"], "operator_ids": [str(operator)], "machine_id": str(resolver.units[0].id)})
    assert needless.status_code == 422 and "не нужен" in needless.json()["detail"]
    response = client.post(f"/api/production/cutting-groups/{group['id']}/assign", json={
        "version": group["version"], "operator_ids": [str(operator)]})
    assert response.status_code == 200, response.text
    started = action(client, operator, response.json()["group"], "start")
    assert started.status_code == 200, started.text


def test_assign_machine_binds_the_kb_that_need_it_and_skips_the_kb_that_need_none(production_api):
    from app.modules.production.resource_assignment_infrastructure import (ResourceAllocationMachineRow,
                                                                           ResourceAllocationMemberRow)
    client, operator = production_api
    launch(client, [issue("КБ1", harness(marks=False, tubes=False)), issue("КБ2", harness(marks=False, tubes=False))])
    group = groups(client)[0]
    resolver = Resolver(group["site"], models={"КБ2": None})
    sessions = with_resources(resolver)
    unit = resolver.units[0]
    response = client.post(f"/api/production/cutting-groups/{group['id']}/assign", json={
        "version": group["version"], "operator_ids": [str(operator)], "machine_id": str(unit.id)})
    assert response.status_code == 200, response.text
    assigned = response.json()["group"]
    with sessions() as db:
        bound = db.execute(select(ResourceAllocationMemberRow.operation_id, ResourceAllocationMachineRow.machine_id)
                           .join(ResourceAllocationMachineRow, ResourceAllocationMachineRow.allocation_id
                                 == ResourceAllocationMemberRow.allocation_id)
                           .where(ResourceAllocationMemberRow.current.is_(True))).all()
    items = {row["operation_id"]: row["item"] for row in assigned["rows"]}
    assert {(items[str(operation_id)], str(machine)) for operation_id, machine in bound} == {("КБ1", str(unit.id))}
    started = action(client, operator, assigned, "start")
    assert started.status_code == 200, started.text


def test_supporting_equipment_never_names_the_group_machine():
    from app.modules.production.cutting_batch import pf_lines
    from tests.production.test_cutting_batch_lines import _tool, operations

    doc = harness(marks=False, tubes=False)
    doc["operations"][0]["card"]["tooling"].insert(0, _tool("ОБ.200", "Компрессор"))
    ops = operations(doc)
    cut = min(ops, key=lambda op: op.position)
    assert pf_lines(doc, ops, cut)[1]["key"] == "ОБ.200"  # without the resolver the first row counts
    machine_row = lambda tool: tool.get("inventory_number") != "ОБ.200"  # noqa: E731 — the resolver's reading
    assert pf_lines(doc, ops, cut, machine_row=machine_row)[1] == {"key": "ОБ.019", "label": "Резка и зачистка ОБ.019"}


def test_single_launch_reports_the_combined_group_of_a_multi_wire_pf(production_api):
    client, _ = production_api
    card = issue("КБ1", harness(marks=False, tubes=False))
    response = client.post("/api/production/tasks", headers={"Idempotency-Key": "single-multi-wire"},
                           json={"techcard_id": str(card.id), "quantity": 4})
    assert response.status_code == 200, response.text
    cutting = response.json()["cutting"]
    group = groups(client)[0]
    assert group["recipe_version"] == BATCH_RECIPE_VERSION
    assert cutting == {"eligible": True, "reason": "", "group_id": group["id"], "recipe_key": cutting["recipe_key"]}
    assert cutting["recipe_key"]


def test_renamed_combined_group_can_be_revalidated(production_api):
    from app.modules.production.cutting_infrastructure import CuttingMemberRow
    from app.modules.techcards.kitsets import Kitset
    from app.workflows.rename_project import rename_project
    from tests.production.test_cutting_batch_lines import MARKS

    client, _ = production_api
    marks = [{**MARKS[0], "text": f"{PROJECT} · КБ1"}, MARKS[1]]
    launch(client, [issue("КБ1", harness(marks=marks, tubes=False)), issue("КБ2", harness(marks=marks, tubes=False))])
    with app.state.techcards_uow_factory() as uow:
        uow.kitsets.save(Kitset(project=PROJECT, customer="", calc_source="", assemblies=(),
                                updated_at=NOW, updated_by="Технолог", created_at=NOW))
        uow.commit()
    with app.state.production_uow_factory() as uow:
        engine = uow.session.get_bind()
    rename_project(engine, PROJECT, "664К.2", apply=True)
    with app.state.production_uow_factory() as uow:
        for row in uow.session.scalars(select(CuttingMemberRow)):
            assert row.row_snapshot["line_recipe_key"] == digest(row.row_snapshot["lines"])
    labels = next(g for g in groups(client) if g["kind"] == "labels")
    assert [line["text"] for line in labels["lines"] if line["item"] == "КБ1"][0] == "664К.2 · КБ1"
    for group in groups(client):
        response = client.post(f"/api/production/cutting-groups/{group['id']}/revalidate",
                               json={"version": group["version"]})
        assert response.status_code == 200, (group["kind"], response.text)


def test_refresh_keeps_a_coax_etk_group_on_its_strict_recipe(production_api):
    from tests.production import test_cutting_groups as coax
    from tests.production.test_cutting_batch_lines import coax_with_plain_tube

    client, _ = production_api
    coax.batch(client, [coax.issue("КБ1", coax_with_plain_tube(split=True)),
                        coax.issue("КБ2", coax_with_plain_tube(split=True))])
    before = {g["kind"]: g for g in groups(client)}
    assert {kind: g["recipe_version"] for kind, g in before.items()} == {"cut": 1, "labels": 2, "tubes": 2}
    for group in before.values():
        refreshed = client.post(f"/api/production/cutting-groups/{group['id']}/refresh-etk",
                                json={"version": group["version"]})
        assert refreshed.status_code == 200, refreshed.text
    after = {g["kind"]: (g["id"], g["recipe_version"], len(g["rows"])) for g in groups(client)}
    assert after == {kind: (g["id"], g["recipe_version"], 2) for kind, g in before.items()}
