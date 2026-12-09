"""«Очередь резки» по станку (owner 20.11): open cable cuts of all projects, ordered by setup, «Готово» posts output."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.main import app
from app.modules.production.cutting_infrastructure import CuttingGroupRow
from app.modules.production.infrastructure import ProductionOutputRow
from app.modules.techcards.project_cards import ProjectTechcard
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_cutting_groups import NOW, batch, document, groups

URL = "/api/production/cutting-queue"


@pytest.fixture(autouse=True)
def _no_stale_references():
    """Tests that seed БД.ОБ set the references factory on the shared app; none must leak into the next test."""
    if hasattr(app.state, "references_uow_factory"):
        del app.state.references_uow_factory
    yield
    if hasattr(app.state, "references_uow_factory"):
        del app.state.references_uow_factory


def issue(project, index, doc=None):
    card = ProjectTechcard.create(project=project, item_index=index, product_name=f"Сборка {index}",
        source_calculation="", deadline=None, now=NOW).rebuild(doc or document(), NOW).issue(NOW)
    with app.state.techcards_uow_factory() as uow:
        uow.techcards.save(card)
        uow.commit()
    return card


def with_cable(doc, cable):
    doc["build_config"]["coax"]["cableArt"] = cable
    return doc


def standalone(doc=None):
    """Empty label layout: grouping is refused, the КБ launches with an ordinary (ungrouped) cut PF."""
    doc = doc or document()
    doc["build_config"]["ops"][1]["marks"] = []
    return doc


def on_machine(doc, inventory):
    doc["operations"][0]["card"]["tooling"] = [{"section": "Оборудование", "inventory_number": inventory,
                                                "name": f"Станок {inventory}"}]
    return doc


def queue(client, machine="ОБ.1"):
    response = client.get(URL, params={"machine_id": machine})
    assert response.status_code == 200, response.text
    return response.json()


def done(client, row, quantity, *, key=None, operator=None):
    params = {"on_behalf_of": str(operator)} if operator else {}
    return client.post(f"{URL}/done", params=params, headers={"Idempotency-Key": key or str(uuid4())},
                       json={"task_id": row["task_id"], "operation_id": row["operation_id"], "quantity": quantity})


def test_rows_of_all_projects_ordered_by_wire_then_length_with_setup_banner(production_api):
    client, _ = production_api
    batch(client, [issue("708К.", "КБ1", document(length=2000)), issue("709К.", "КБ1", document(length=1000)),
                   issue("708К.", "КБ2", with_cable(document(length=500), "RG 316"))])
    rows = queue(client)["rows"]
    assert [(row["project"], row["item"], row["wire"], row["length_mm"]) for row in rows] == [
        ("708К.", "КБ2", "RG 316", "500"), ("709К.", "КБ1", "RTK 031", "1000"), ("708К.", "КБ1", "RTK 031", "2000")]
    # Same wire across projects: no setup change between them; a new wire starts a setup.
    assert [row["setup_change"] for row in rows] == [True, True, False]
    assert rows[1]["setup_text"] == ("Заправьте RTK 031 · зачистка А: 3/7,6/12,7 мм, полная · "
                                     "зачистка Б: 3/7,6/12,7 мм, полная")
    first = rows[1]
    assert (first["strip_a"], first["strip_a_mode"], first["strip_a_program"]) == ("3/7,6/12,7", "full", "confirmed")
    assert first["diameters"] == "0,81/2,1/3,2"
    assert first["laser_mark"] is False and first["warnings"] == [] and first["blocked"] is None
    assert (first["planned"], first["done"], first["left"]) == ("10", "0", "10")
    assert first["group_number"] and first["task_number"] and first["machine_id"] == "ОБ.1"


def test_missing_etk_value_keeps_the_row_with_a_warning(production_api):
    client, _ = production_api
    doc = standalone()
    doc["build_config"]["coax"].pop("cableLength")
    no_mode = document(length=300)
    no_mode["operations"][0]["fields"]["coax"].pop("stripMode")
    result = batch(client, [issue("708К.", "КБ1", doc), issue("708К.", "КБ2"), issue("708К.", "КБ3", no_mode)])
    assert result["grouping_refused"]
    rows = queue(client)["rows"]
    assert [row["item"] for row in rows] == ["КБ3", "КБ2", "КБ1"]  # unknown length after the known ones of its setup
    missing = rows[-1]
    assert missing["group_id"] is None and missing["length_mm"] is None
    assert missing["warnings"] == ["нет в ЭТК: длина"]
    assert rows[0]["warnings"] == ["нет в ЭТК: режим зачистки А"] and rows[0]["strip_a_mode"] is None
    assert rows[0]["setup_change"] and rows[1]["setup_change"] and not rows[2]["setup_change"]


def test_machine_filter_and_machine_list(production_api):
    client, _ = production_api
    batch(client, [issue("708К.", "КБ1"), issue("708К.", "КБ2", on_machine(document(), "ОБ.095"))])
    assert [row["item"] for row in queue(client)["rows"]] == ["КБ1"]
    other = queue(client, "ОБ.095")["rows"]
    assert [(row["item"], row["machine_name"]) for row in other] == [("КБ2", "Станок ОБ.095")]
    response = client.get(f"{URL}/machines")
    assert response.status_code == 200, response.text
    assert response.json()["machines"] == [
        {"machine_id": "all", "machine_name": "Все станки", "rows": 2, "left": "20", "projects": 1},
        {"machine_id": "ОБ.095", "machine_name": "Станок ОБ.095", "rows": 1, "left": "10", "projects": 1},
        {"machine_id": "ОБ.1", "machine_name": "", "rows": 1, "left": "10", "projects": 1}]


def several_machines(doc=None):
    """708К. tooling as issued today: the BZW-886+Q2 first (the default), the BZW-50X also listed."""
    doc = on_machine(doc or document(), "ОБ.094")
    doc["operations"][0]["card"]["tooling"][0]["name"] = "BZW-886+Q2"
    doc["operations"][0]["card"]["tooling"].append({"section": "Оборудование", "inventory_number": "ОБ.095",
                                                    "name": "BZW-50X"})
    return doc


def test_card_without_machine_gets_its_own_bucket_and_a_row_is_on_every_machine_its_etk_names(production_api):
    client, _ = production_api
    doc = document()
    doc["operations"][0]["card"]["tooling"] = [{"section": "Инструмент", "name": "Линейка"}]
    batch(client, [issue("708К.", "КБ1", standalone(doc)), issue("709К.", "КБ1", standalone(several_machines()))])
    for machine, name in (("ОБ.094", "BZW-886+Q2"), ("ОБ.095", "BZW-50X")):
        rows = queue(client, machine)["rows"]
        assert [(row["project"], row["machine_id"], row["machine_name"], row["warnings"]) for row in rows] == [
            ("709К.", machine, name, [])]
        assert rows[0]["machines"] == [{"machine_id": "ОБ.094", "machine_name": "BZW-886+Q2"},
                                       {"machine_id": "ОБ.095", "machine_name": "BZW-50X"}]
    unknown = queue(client, "none")
    assert unknown["machine_id"] is None
    assert [(row["project"], row["machine_id"], row["machines"], row["warnings"]) for row in unknown["rows"]] == [
        ("708К.", None, [], ["нет в ЭТК: станок"])]
    machines = client.get(f"{URL}/machines").json()["machines"]
    assert [(item["machine_id"], item["machine_name"], item["rows"]) for item in machines] == [
        ("all", "Все станки", 2), ("ОБ.094", "BZW-886+Q2", 1), ("ОБ.095", "BZW-50X", 1), (None, "Станок не указан", 1)]


def test_default_machine_is_the_first_the_etk_names(production_api):
    client, _ = production_api
    batch(client, [issue("708К.", "КБ1", standalone(several_machines()))])
    row = queue(client, "all")["rows"][0]
    assert (row["machine_id"], row["machine_name"]) == ("ОБ.094", "BZW-886+Q2")


def test_row_under_two_machines_leaves_both_lists_after_done(production_api):
    client, operator = production_api
    batch(client, [issue("708К.", "КБ1", standalone(several_machines()))])
    row = queue(client, "ОБ.095")["rows"][0]
    assert queue(client, "ОБ.094")["rows"][0]["key"] == row["key"]
    assert done(client, row, 10, operator=operator).status_code == 200
    assert queue(client, "ОБ.094")["rows"] == queue(client, "ОБ.095")["rows"] == queue(client, "all")["rows"] == []
    assert client.get(f"{URL}/machines").json()["machines"] == []


def test_all_machines_lists_every_row_once_in_setup_order(production_api):
    client, _ = production_api
    no_machine = document(length=700)
    no_machine["operations"][0]["card"]["tooling"] = []
    batch(client, [issue("708К.", "КБ1", standalone(several_machines(document(length=2000)))),
                   issue("709К.", "КБ1", standalone(on_machine(document(length=1000), "ОБ.095"))),
                   issue("710К.", "КБ1", standalone(with_cable(document(length=500), "RG 316"))),
                   issue("711К.", "КБ1", standalone(no_machine))])
    body = queue(client, "all")
    assert body["machine_id"] == "all"
    assert [(row["project"], row["machine_id"], row["setup_change"]) for row in body["rows"]] == [
        ("710К.", "ОБ.1", True), ("711К.", None, True), ("709К.", "ОБ.095", False), ("708К.", "ОБ.094", False)]
    assert len({row["key"] for row in body["rows"]}) == 4
    total = client.get(f"{URL}/machines").json()["machines"][0]
    assert total == {"machine_id": "all", "machine_name": "Все станки", "rows": 4, "left": "40", "projects": 4}


def test_done_on_a_grouped_row_assigns_the_operator_and_posts_output_to_its_kb(production_api):
    client, operator = production_api
    batch(client, [issue("708К.", "КБ1"), issue("708К.", "КБ3", document(length=1500))])
    row = next(row for row in queue(client)["rows"] if row["item"] == "КБ3")
    assert row["operator_ids"] == []
    response = done(client, row, 4, operator=operator)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["notice"] == "Готово: 708К. · КБ3 · 4 шт"
    assert body["assigned"] is True
    assert body["row"]["done"] == "4" and body["row"]["left"] == "6"
    after = next(item for item in queue(client)["rows"] if item["item"] == "КБ3")
    assert after["left"] == "6" and after["operator_ids"] == [str(operator)]
    assert after["group_state"] == "frozen"  # the first manual output freezes the group, as on the group card
    with app.state.production_uow_factory() as uow:
        outputs = uow.session.scalars(select(ProductionOutputRow)).all()
        assert [(o.task_id, o.operation_id, o.operator_id, o.good_quantity) for o in outputs] == [
            (UUID(row["task_id"]), UUID(row["operation_id"]), operator, 4)]
    # The rest of the КБ closes the row.
    assert done(client, after, 6, operator=operator).status_code == 200
    assert [item["item"] for item in queue(client)["rows"]] == ["КБ1"]


def test_done_on_a_standalone_row_posts_output_and_refuses_more_than_left(production_api):
    client, operator = production_api
    batch(client, [issue("708К.", "КБ1", standalone())])
    row = queue(client)["rows"][0]
    assert row["group_id"] is None
    too_many = done(client, row, 11, operator=operator)
    assert too_many.status_code == 422
    assert "осталось 10" in too_many.json()["detail"]
    response = done(client, row, 10, operator=operator)
    assert response.status_code == 200, response.text
    assert response.json()["notice"] == "Готово: 708К. · КБ1 · 10 шт"
    assert response.json()["assigned"] is True
    assert queue(client)["rows"] == []


def test_done_by_a_non_fitter_posts_like_manual_output_without_assignment(production_api):
    client, operator = production_api
    master = UUID("10000000-0000-0000-0000-000000000001")
    batch(client, [issue("708К.", "КБ1", standalone())])
    row = queue(client)["rows"][0]
    response = done(client, row, 4)  # the master himself, not a монтажник
    assert response.status_code == 200, response.text
    assert response.json()["assigned"] is False and response.json()["row"]["left"] == "6"
    with app.state.production_uow_factory() as uow:
        outputs = uow.session.scalars(select(ProductionOutputRow)).all()
        assert [(o.operator_id, o.good_quantity) for o in outputs] == [(master, 4)]
        task = uow.production.get(UUID(row["task_id"]))
        assert task.operation(UUID(row["operation_id"])).operator_ids == ()  # nobody was assigned
    # A монтажник pressing (or worked for) still joins the PF.
    assert done(client, row, 2, operator=operator).json()["assigned"] is True
    assert queue(client)["rows"][0]["operator_ids"] == [str(operator)]


def test_done_receipt_is_the_journal_line_of_the_press(production_api):
    from app.shared.persistence import AuditEventRow
    from app.modules.production.cutting_queue import RECEIPT

    client, operator = production_api
    batch(client, [issue("708К.", "КБ1", standalone())])
    row = queue(client)["rows"][0]
    assert done(client, row, 3, operator=operator).status_code == 200
    with app.state.production_uow_factory() as uow:
        event = uow.session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == RECEIPT)).one()
        details, actor_name = event.details, event.actor_name
    assert actor_name == "Мастер"
    assert {name: details[name] for name in ("project", "item_index", "task_number", "quantity", "performer",
                                             "pressed_by", "operator_id")} == {
        "project": "708К.", "item_index": "КБ1", "task_number": row["task_number"], "quantity": 3,
        "performer": "Оператор", "pressed_by": "Мастер", "operator_id": str(operator)}


def receipt_details():
    from app.shared.persistence import AuditEventRow
    from app.modules.production.cutting_queue import RECEIPT

    with app.state.production_uow_factory() as uow:
        return [event.details for event in uow.session.scalars(
            select(AuditEventRow).where(AuditEventRow.event_type == RECEIPT))]


def test_non_fitter_done_on_a_grouped_row_posts_without_assignment_and_journals_the_presser(production_api):
    client, _ = production_api
    master = UUID("10000000-0000-0000-0000-000000000001")
    batch(client, [issue("708К.", "КБ1"), issue("708К.", "КБ2")])
    row = queue(client)["rows"][0]
    assert row["group_id"] is not None
    response = done(client, row, 3)
    assert response.status_code == 200, response.text
    assert response.json()["assigned"] is False
    after = next(item for item in queue(client)["rows"] if item["key"] == row["key"])
    assert after["group_state"] == "frozen" and after["operator_ids"] == [] and after["left"] == "7"
    with app.state.production_uow_factory() as uow:
        assert [(o.operator_id, o.good_quantity) for o in uow.session.scalars(select(ProductionOutputRow))] == [(master, 3)]
    [details] = receipt_details()
    assert (details["performer"], details["pressed_by"], details["operator_id"]) == ("Мастер", "Мастер", str(master))


def test_done_on_behalf_of_a_non_fitter_is_refused(production_api):
    from app.modules.identity.infrastructure import IdentityUserRow

    client, _ = production_api
    clerk = uuid4()
    with app.state.production_uow_factory() as uow:
        uow.session.add(IdentityUserRow(id=clerk, login="clerk", email="clerk@example.test", name="Кладовщик",
                                        department="Производство", role="staff", site="ЦАР", active=True, shop_worker=False))
        uow.commit()
    batch(client, [issue("708К.", "КБ1", standalone())])
    row = queue(client)["rows"][0]
    refused = done(client, row, 1, operator=clerk)
    assert refused.status_code == 422 and "не монтажник" in refused.json()["detail"]
    with app.state.production_uow_factory() as uow:
        assert uow.session.scalars(select(ProductionOutputRow)).all() == []
    assert receipt_details() == []


@pytest.mark.parametrize(("record", "refusal"), [(False, "нет в справочнике"), (True, "не указана площадка")])
def test_done_without_a_site_to_limit_the_presser_needs_production_edit(production_api, record, refusal):
    """No employee record, or a record with an empty site: «Готово» only with production edit («Ввод готовых»)."""
    from app.modules.identity.infrastructure import IdentityUserRow
    from app.shared.http_auth import Principal, authenticated_principal
    from tests.factories import Actor

    client, _ = production_api
    stranger = uuid4()
    if record:
        with app.state.production_uow_factory() as uow:
            uow.session.add(IdentityUserRow(id=stranger, login="guest", email="guest@example.test", name="Гость",
                                            department="Производство", role="staff", site="", active=True,
                                            shop_worker=False))
            uow.commit()
    batch(client, [issue("708К.", "КБ1", standalone())])
    row = queue(client)["rows"][0]
    previous = app.dependency_overrides[authenticated_principal]

    def as_stranger(permissions):
        app.dependency_overrides[authenticated_principal] = lambda: Principal(
            actor=Actor(id=stranger, name="Гость", department=""), email="guest@example.test",
            roles=frozenset({"staff"}), permissions=permissions)

    try:
        as_stranger({"myops": "edit"})
        refused = done(client, row, 1)
        assert refused.status_code == 403 and refusal in refused.json()["detail"]
        as_stranger({"myops": "edit", "production": "edit"})
        accepted = done(client, row, 1)
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["assigned"] is False
    finally:
        app.dependency_overrides[authenticated_principal] = previous
    [details] = receipt_details()
    assert (details["performer"], details["pressed_by"]) == ("Гость", "Гость")


def test_repeated_key_does_not_post_twice_and_a_reused_key_is_refused(production_api):
    client, operator = production_api
    batch(client, [issue("708К.", "КБ1", standalone())])
    row = queue(client)["rows"][0]
    first = done(client, row, 3, key="press-1", operator=operator)
    again = done(client, row, 3, key="press-1", operator=operator)
    assert first.status_code == again.status_code == 200, first.text
    assert again.json() == first.json()
    assert done(client, row, 2, key="press-1", operator=operator).status_code == 409
    with app.state.production_uow_factory() as uow:
        assert len(uow.session.scalars(select(ProductionOutputRow)).all()) == 1
    assert queue(client)["rows"][0]["left"] == "7"


def test_row_of_a_group_running_on_the_group_card_is_listed_but_refused(production_api):
    client, operator = production_api
    batch(client, [issue("708К.", "КБ1"), issue("708К.", "КБ2")])
    group = groups(client)[0]
    assigned = client.post(f"/api/production/cutting-groups/{group['id']}/assign",
                           json={"version": group["version"], "operator_ids": [str(operator)]})
    assert assigned.status_code == 200, assigned.text
    started = client.post(f"/api/production/cutting-groups/{group['id']}/start", params={"on_behalf_of": str(operator)},
                          headers={"Idempotency-Key": "start"}, json={"version": assigned.json()["group"]["version"]})
    assert started.status_code == 200, started.text
    rows = queue(client)["rows"]
    assert len(rows) == 2
    assert rows[0]["blocked"] == f"Группа {group['number']} начата на карточке группы (Оператор) — сдают там"
    refused = done(client, rows[0], 1, operator=operator)
    assert refused.status_code == 422
    assert refused.json()["detail"] == f"Группа {group['number']} начата на карточке — сдайте там"
    with app.state.production_uow_factory() as uow:
        assert not uow.session.scalars(select(ProductionOutputRow)).all()
        assert uow.session.scalars(select(CuttingGroupRow)).one().state == "frozen"


def test_done_refuses_labels_and_tubes_pfs_grouped_or_standalone(production_api):
    from tests.production.test_cutting_groups import split_document

    client, operator = production_api
    batch(client, [issue("708К.", "КБ1", split_document())])
    by_kind = {group["kind"]: group for group in groups(client)}
    assert [row["operation_id"] for row in queue(client)["rows"]] == [by_kind["cut"]["rows"][0]["operation_id"]]
    labels = by_kind["labels"]["rows"][0]
    refused = done(client, labels, 1, operator=operator)
    assert refused.status_code == 422 and "только резка кабеля" in refused.json()["detail"]
    tubes = by_kind["tubes"]
    split = client.post(f"/api/production/cutting-groups/{tubes['id']}/split",
                        json={"version": tubes["version"], "member_ids": [tubes["rows"][0]["id"]]})
    assert split.status_code == 200, split.text
    refused = done(client, tubes["rows"][0], 1, operator=operator)  # now a standalone tubes PF
    assert refused.status_code == 422 and "только резка кабеля" in refused.json()["detail"]
    with app.state.production_uow_factory() as uow:
        assert not uow.session.scalars(select(ProductionOutputRow)).all()
        operations = [op for task in uow.production.list() for op in task.operations]
        assert all(op.operator_ids == () for op in operations)  # nobody was self-assigned


def test_running_cut_without_readable_etk_is_kept_unconfirmed(production_api):
    from app.modules.production.api import techcards_uow_factory

    client, operator = production_api
    batch(client, [issue("708К.", "КБ1", standalone())])
    app.dependency_overrides[techcards_uow_factory] = lambda: None
    try:
        unknown = queue(client, "none")["rows"]
        assert [(row["machine_id"], row["warnings"], row["length_mm"]) for row in unknown] == [
            (None, ["нет в ЭТК: выданная карта"], None)]
        assert unknown[0]["blocked"].startswith("Нет ЭТК задания")
        assert queue(client)["rows"] == []
        refused = done(client, unknown[0], 1, operator=operator)
        assert refused.status_code == 422 and refused.json()["detail"] == unknown[0]["blocked"]
    finally:
        app.dependency_overrides.pop(techcards_uow_factory, None)
    assert len(queue(client)["rows"]) == 1


def test_finished_frozen_groups_are_not_checked_or_read(production_api, monkeypatch):
    from app.modules.production import cutting_queue

    client, operator = production_api
    batch(client, [issue("708К.", "КБ1"), issue("708К.", "КБ2")])
    finished = groups(client)[0]
    for row in queue(client)["rows"]:
        assert done(client, row, 10, operator=operator).status_code == 200
    batch(client, [issue("709К.", "КБ1")])
    visited = []
    original = cutting_queue.check_group_sites
    monkeypatch.setattr(cutting_queue, "check_group_sites",
                        lambda group, *args: (visited.append(str(group.id)), original(group, *args)))
    rows = queue(client)["rows"]
    assert [row["project"] for row in rows] == ["709К."]
    assert finished["id"] not in visited and visited == [rows[0]["group_id"]]


@pytest.mark.parametrize("status", ["В работе", "Пауза"])
def test_done_is_refused_while_the_pf_has_an_open_work_session(production_api, status):
    from datetime import timedelta

    from app.modules.production.cutting_queue import WORK_OPEN
    from app.modules.production.infrastructure import ProductionWorkSessionRow

    client, operator = production_api
    batch(client, [issue("708К.", "КБ1", standalone())])
    row = queue(client)["rows"][0]
    assert row["blocked"] is None
    with app.state.production_uow_factory() as uow:
        uow.session.add(ProductionWorkSessionRow(id=uuid4(), task_id=UUID(row["task_id"]), operation_id=UUID(row["operation_id"]),
                                                 operator_id=operator, started_at=NOW - timedelta(minutes=5), status=status,
                                                 pause_started_at=NOW - timedelta(minutes=1) if status == "Пауза" else None,
                                                 pause_seconds=0))
        uow.commit()
    # Listed but blocked with the refusal's own text, so the screen keeps the PF's card where it is submitted.
    [listed] = queue(client)["rows"]
    assert listed["blocked"] == WORK_OPEN
    refused = done(client, row, 1, operator=operator)
    assert refused.status_code == 422 and refused.json()["detail"] == WORK_OPEN
    with app.state.production_uow_factory() as uow:
        assert uow.session.scalars(select(ProductionOutputRow)).all() == []


POOL = "ОБ.100.X"


def seed_units():
    """БД.ОБ: three BZW-D2.0S (ЦАР, ЦАР, ЖУК), another model ОБ.101.1, and the pool row «ОБ.100.X» (R)."""
    from app.modules.references.domain import TechOperationRecord, TechOperationTab
    from app.modules.references.infrastructure import SqlAlchemyReferencesUnitOfWork

    sessions = app.state.techcards_uow_factory().session_factory
    app.state.references_uow_factory = lambda: SqlAlchemyReferencesUnitOfWork(sessions)
    ids = {}
    with app.state.references_uow_factory() as references:
        for number, name, article, site in (("ОБ.100.1", "Автомат", "BZW-D2.0S", "ЦАР"), ("ОБ.100.2", "Автомат", "BZW-D2.0S", "ЦАР"),
                                            ("ОБ.100.3", "Автомат", "BZW-D2.0S", "ЖУК"), ("ОБ.101.1", "Другой", "XYZ-1", "ЦАР"),
                                            (POOL, "Автомат", "BZW-D2.0S(R)", "")):
            record = TechOperationRecord.create(tab=TechOperationTab.EQUIPMENT, display_text=number, search_text=number,
                source_sheet="БД.ОБ", sort_key=number, fields={"Тип": "Оборудование", "Инв. номер": number, "Наименование": name,
                                                              "Артикул": article, "Расположение": site})
            references.tech_operations.save(record)
            ids[number] = record.id
        references.commit()
    return ids


def pooled(doc, inventory=POOL):
    doc["operations"][0]["card"]["tooling"] = [{"section": "Оборудование", "inventory_number": inventory,
                                                "name": "BZW-D2.0S(R) | автомат"}]
    return doc


def test_pool_row_is_keyed_by_the_model_and_labelled_any_free(production_api):
    client, _ = production_api
    ids = seed_units()
    batch(client, [issue("708К.", "КБ1", standalone(pooled(document()))),
                   issue("709К.", "КБ1", standalone(on_machine(document(), "ОБ.100.2")))])
    machines = client.get(f"{URL}/machines").json()["machines"]
    pool = next(item for item in machines if item["machine_name"].endswith("любой свободный (3)"))
    assert pool["machine_name"] == "ОБ.100 BZW-D2.0S · любой свободный (3)" and pool["rows"] == 1
    assert pool["machine_id"] != POOL
    assert queue(client, pool["machine_id"])["rows"][0]["project"] == "708К."
    # A single-unit row keeps its inventory number as the key.
    assert [row["project"] for row in queue(client, "ОБ.100.2")["rows"]] == ["709К."]
    # The unit filter: its own rows plus its model's pool rows, nothing of other units.
    response = client.get(URL, params={"equipment_id": str(ids["ОБ.100.2"])})
    assert response.status_code == 200, response.text
    assert sorted(row["project"] for row in response.json()["rows"]) == ["708К.", "709К."]
    other = client.get(URL, params={"equipment_id": str(ids["ОБ.100.1"])}).json()["rows"]
    assert [row["project"] for row in other] == ["708К."]
    assert client.get(URL, params={"equipment_id": str(ids[POOL])}).status_code == 422
    assert client.get(URL).status_code == 422


def test_done_with_a_unit_checks_model_and_site_and_stamps_the_receipt(production_api):
    client, operator = production_api
    ids = seed_units()
    batch(client, [issue("708К.", "КБ1", standalone(pooled(document())))])
    row = next(item for item in client.get(URL, params={"equipment_id": str(ids["ОБ.100.1"])}).json()["rows"])

    def post(unit, key, quantity=4):
        return client.post(f"{URL}/done", params={"on_behalf_of": str(operator)}, headers={"Idempotency-Key": key},
                           json={"task_id": row["task_id"], "operation_id": row["operation_id"], "quantity": quantity,
                                 "equipment_id": str(unit)})

    wrong_model = post(ids["ОБ.101.1"], "k-model")
    assert wrong_model.status_code == 422 and "другой модели" in wrong_model.json()["detail"]
    assert post(ids[POOL], "k-calc").status_code == 422
    with app.state.production_uow_factory() as uow:
        assert uow.session.scalars(select(ProductionOutputRow)).all() == []
    first = post(ids["ОБ.100.1"], "k-ok")
    assert first.status_code == 200, first.text
    # The PF now carries its ЦАР operator, so the site is known: a ЖУК unit is refused.
    wrong_site = post(ids["ОБ.100.3"], "k-site", 2)
    assert wrong_site.status_code == 422 and "площадки" in wrong_site.json()["detail"]
    assert post(ids["ОБ.100.1"], "k-ok").json() == first.json()  # idempotent replay
    from app.shared.persistence import AuditEventRow

    from app.modules.production.cutting_queue import receipt_id
    with app.state.production_uow_factory() as uow:
        details = uow.session.get(AuditEventRow, receipt_id("k-ok")).details
        assert (details["equipment_id"], details["inventory_number"]) == (str(ids["ОБ.100.1"]), "ОБ.100.1")
        assert len(uow.session.scalars(select(ProductionOutputRow)).all()) == 1


def test_done_in_a_unit_queue_binds_that_unit_when_the_worker_joins_the_pf(production_api):
    """09.12.2026: «Готово» in ОБ.094's queue answered 409 «Явно выберите физический станок…» — the worker joined the PF
    without a machine. The unit of the queue is now the PF's machine; without a unit the refusal says what to do."""
    from app.modules.production.cutting_queue import QUEUE_NO_MACHINE
    from app.modules.production.resource_assignment_infrastructure import ResourceAllocationMachineRow
    from app.workflows.production_resource_context import MachineUnit
    from tests.production.test_cutting_batch import MODEL, real_check, with_resources

    client, operator = production_api
    ids = seed_units()
    batch(client, [issue("708К.", "КБ1", standalone(pooled(document()))),
                   issue("709К.", "КБ1", standalone(pooled(document())))])
    rows = sorted(client.get(URL, params={"equipment_id": str(ids["ОБ.100.1"])}).json()["rows"], key=lambda row: row["project"])
    resolver = real_check("ЦАР")("ЦАР")
    resolver.units = (MachineUnit(ids["ОБ.100.1"], "ОБ.100.1", "Автомат", "BZW-D2.0S", "ЦАР", MODEL),
                      MachineUnit(ids["ОБ.100.2"], "ОБ.100.2", "Автомат", "BZW-D2.0S", "ЦАР", MODEL))
    sessions = with_resources(resolver)
    without = done(client, rows[1], 1, operator=operator)
    assert without.status_code == 409 and without.json()["detail"] == QUEUE_NO_MACHINE
    response = client.post(f"{URL}/done", params={"on_behalf_of": str(operator)}, headers={"Idempotency-Key": "k-unit"},
                           json={"task_id": rows[0]["task_id"], "operation_id": rows[0]["operation_id"], "quantity": 5,
                                 "equipment_id": str(ids["ОБ.100.1"])})
    assert response.status_code == 200, response.text
    with sessions() as db:
        assert {str(item) for item in db.scalars(select(ResourceAllocationMachineRow.machine_id))} == {str(ids["ОБ.100.1"])}
        assert len(db.scalars(select(ProductionOutputRow)).all()) == 1
    # The next worker joining that PF from ОБ.100.2's queue is bound to .2, the machine that did the work, not to the
    # PF's older .1 (review of #1299); without a queue machine the PF's current one is kept.
    with app.state.production_uow_factory() as uow:
        task = uow.production.get(UUID(rows[0]["task_id"]))
        operation_id = UUID(rows[0]["operation_id"])
        assert {item.machine_id for item in uow.resources.machines_for(task, operation_id, ids["ОБ.100.2"])} == {
            str(ids["ОБ.100.2"])}
        assert {item.machine_id for item in uow.resources.machines_for(task, operation_id)} == {str(ids["ОБ.100.1"])}


def test_single_unit_model_is_not_a_pool_and_a_row_with_a_pool_and_a_unit_is_on_both(production_api):
    client, _ = production_api
    ids = seed_units()
    several = pooled(document())
    several["operations"][0]["card"]["tooling"].append({"section": "Оборудование", "inventory_number": "ОБ.095", "name": "BZW-50X"})
    one = on_machine(document(), "ОБ.101.X")
    batch(client, [issue("708К.", "КБ1", standalone(several)), issue("709К.", "КБ1", standalone(one))])
    bzw = queue(client, "ОБ.095")["rows"]
    assert [(row["project"], row["warnings"]) for row in bzw] == [("708К.", [])]
    # Owner 20.11 (final): no preferred machine — the row is on the pool's list too, the pool (first in the card) its default.
    pool = next(item for item in bzw[0]["machines"] if item["machine_id"] != "ОБ.095")
    assert pool["machine_name"] == "ОБ.100 BZW-D2.0S · любой свободный (3)"
    assert [row["key"] for row in queue(client, pool["machine_id"])["rows"]] == [bzw[0]["key"]]
    everything = {row["project"]: row["machine_id"] for row in queue(client, "all")["rows"]}
    assert everything == {"708К.": pool["machine_id"], "709К.": "ОБ.101.1"}
    unit_rows = client.get(URL, params={"equipment_id": str(ids["ОБ.100.2"])}).json()["rows"]
    assert [(row["project"], row["machine_id"]) for row in unit_rows] == [("708К.", pool["machine_id"])]
    # ОБ.101 has one physical unit: the row is that unit, not «любой свободный (1)».
    assert [row["project"] for row in queue(client, "ОБ.101.1")["rows"]] == ["709К."]
    machines = client.get(f"{URL}/machines").json()["machines"]
    assert [item["machine_id"] for item in machines] == ["all", "ОБ.095", pool["machine_id"], "ОБ.101.1"]


def test_row_with_only_a_model_id_is_a_pool_and_pools_sort_by_code(production_api):
    client, _ = production_api
    ids = seed_units()
    with app.state.references_uow_factory() as references:
        model = str(references.tech_operations.get(ids["ОБ.100.1"]).equipment_model_id)
    doc = document()
    doc["operations"][0]["card"]["tooling"] = [{"section": "Оборудование", "equipment_model_id": model, "name": "Автомат"}]
    batch(client, [issue("708К.", "КБ1", standalone(doc)), issue("709К.", "КБ1", standalone(on_machine(document(), "ОБ.1")))])
    machines = client.get(f"{URL}/machines").json()["machines"]
    assert [item["machine_id"] for item in machines] == ["all", "ОБ.1", model]
    assert machines[2]["machine_name"] == "ОБ.100 BZW-D2.0S · любой свободный (3)"


def test_done_with_a_unit_on_a_grouped_row(production_api):
    client, operator = production_api
    ids = seed_units()
    batch(client, [issue("708К.", "КБ1", pooled(document())), issue("708К.", "КБ2", pooled(document(length=1500)))])
    row = next(item for item in client.get(URL, params={"equipment_id": str(ids["ОБ.100.2"])}).json()["rows"] if item["item"] == "КБ2")
    assert row["group_id"]
    body = {"task_id": row["task_id"], "operation_id": row["operation_id"], "quantity": 3}
    refused = client.post(f"{URL}/done", params={"on_behalf_of": str(operator)}, headers={"Idempotency-Key": "g-1"},
                          json={**body, "equipment_id": str(ids["ОБ.101.1"])})
    assert refused.status_code == 422 and "другой модели" in refused.json()["detail"]
    ok = client.post(f"{URL}/done", params={"on_behalf_of": str(operator)}, headers={"Idempotency-Key": "g-2"},
                     json={**body, "equipment_id": str(ids["ОБ.100.2"])})
    assert ok.status_code == 200, ok.text
    from app.modules.production.cutting_queue import receipt_id
    from app.shared.persistence import AuditEventRow
    with app.state.production_uow_factory() as uow:
        assert uow.session.get(AuditEventRow, receipt_id("g-2")).details["inventory_number"] == "ОБ.100.2"


def test_first_done_is_refused_when_the_worker_is_on_another_site_than_the_unit(production_api):
    from app.modules.identity.infrastructure import IdentityUserRow

    client, operator = production_api
    ids = seed_units()
    batch(client, [issue("708К.", "КБ1", standalone(pooled(document())))])
    row = queue(client, next(item["machine_id"] for item in client.get(f"{URL}/machines").json()["machines"]))["rows"][0]
    with app.state.production_uow_factory() as uow:
        for person in (operator, UUID("10000000-0000-0000-0000-000000000001")):  # the worker and the acting master
            uow.session.get(IdentityUserRow, person).site = "ЖУК"
        uow.commit()
    body = {"task_id": row["task_id"], "operation_id": row["operation_id"], "quantity": 2}
    params = {"on_behalf_of": str(operator)}
    refused = client.post(f"{URL}/done", params=params, headers={"Idempotency-Key": "s-1"},
                          json={**body, "equipment_id": str(ids["ОБ.100.1"])})
    assert refused.status_code == 422 and "площадки" in refused.json()["detail"]
    # A unit with an unknown site is allowed.
    with app.state.references_uow_factory() as references:
        from dataclasses import replace
        record = references.tech_operations.get(ids["ОБ.100.1"])
        references.tech_operations.save(replace(record, fields={**record.fields, "Расположение": ""}))
        references.commit()
    ok = client.post(f"{URL}/done", params=params, headers={"Idempotency-Key": "s-2"},
                     json={**body, "equipment_id": str(ids["ОБ.100.1"])})
    assert ok.status_code == 200, ok.text


def test_the_worker_site_decides_the_unit(production_api):
    """The worker's site decides which units fit; the actor's own access is checked by the site gate, not here."""
    from app.modules.identity.infrastructure import IdentityUserRow

    client, operator = production_api
    ids = seed_units()
    batch(client, [issue("708К.", "КБ1", standalone(pooled(document())))])
    row = queue(client, next(item["machine_id"] for item in client.get(f"{URL}/machines").json()["machines"]))["rows"][0]
    with app.state.production_uow_factory() as uow:
        for person in (operator, UUID("10000000-0000-0000-0000-000000000001")):  # the worker and his master
            uow.session.get(IdentityUserRow, person).site = "ЖУК"
        uow.commit()
    ok = client.post(f"{URL}/done", params={"on_behalf_of": str(operator)}, headers={"Idempotency-Key": "m-1"},
                     json={"task_id": row["task_id"], "operation_id": row["operation_id"], "quantity": 2,
                           "equipment_id": str(ids["ОБ.100.3"])})
    assert ok.status_code == 200, ok.text


def test_a_hand_tool_with_an_ob_number_is_no_machine(production_api):
    from app.modules.references.domain import TechOperationRecord, TechOperationTab

    client, _ = production_api
    seed_units()
    with app.state.references_uow_factory() as references:
        record = TechOperationRecord.create(tab=TechOperationTab.EQUIPMENT, display_text="ОБ.048", search_text="ОБ.048",
            source_sheet="БД.ОБ", sort_key="ОБ.048", fields={"Тип": "Инструмент", "Инв. номер": "ОБ.048",
                                                             "Наименование": "Мультиметр", "Артикул": "DT-8920", "Расположение": "ЦАР"})
        references.tech_operations.save(record)
        references.commit()
    response = client.get(URL, params={"equipment_id": str(record.id)})
    assert response.status_code == 422 and "не физический станок" in response.json()["detail"]


def test_without_the_reference_catalog_pool_rows_keep_the_raw_key_and_a_unit_gets_503(production_api):
    client, operator = production_api
    batch(client, [issue("708К.", "КБ1", standalone(pooled(document())))])
    assert [row["project"] for row in queue(client, POOL)["rows"]] == ["708К."]
    unit = str(uuid4())
    response = client.get(URL, params={"equipment_id": unit})
    assert response.status_code == 503 and "Справочник" in response.json()["detail"]
    row = queue(client, POOL)["rows"][0]
    posted = client.post(f"{URL}/done", params={"on_behalf_of": str(operator)}, headers={"Idempotency-Key": "e-1"},
                         json={"task_id": row["task_id"], "operation_id": row["operation_id"], "quantity": 1, "equipment_id": unit})
    assert posted.status_code == 503


LONG_TEXT = ("Компания Крокс. Разработка, производство и продажа антенн, кабельных сборок и радиочастотных компонентов "
             "для систем связи")


def test_long_supplier_description_is_never_the_wire_name(production_api):
    client, _ = production_api
    long_named = document(length=100)
    long_named["build_config"]["coax"]["cableName"] = LONG_TEXT
    no_article = document(length=200)
    no_article["build_config"]["coax"].update(cableArt="", cableName=LONG_TEXT)
    short = document(length=300)
    short["build_config"]["coax"].update(cableArt="RTK 031", cableName="LMR-100")
    batch(client, [issue("708К.", "КБ1", long_named), issue("708К.", "КБ2", no_article), issue("708К.", "КБ3", short)])
    rows = {row["item"]: row for row in queue(client)["rows"]}
    assert rows["КБ1"]["wire_name"] == "RTK 031"
    assert rows["КБ3"]["wire_name"] == "LMR-100"
    assert rows["КБ2"]["wire"] == "" and rows["КБ2"]["wire_name"].startswith("Компания Крокс") and len(rows["КБ2"]["wire_name"]) <= 41
    for row in rows.values():
        assert "антенн" not in row["wire_name"] and "антенн" not in row["setup_text"]
        assert len(row["setup_text"].split(" · ")[0]) < 60


def test_rows_are_grouped_by_the_full_wire_name_and_the_article_is_never_cut(production_api):
    client, _ = production_api
    first = "Компания Крокс. Разработка, производство и продажа антенн, версия А"
    second = "Компания Крокс. Разработка, производство и продажа антенн, версия Б"
    docs = []
    for length, text in ((100, first), (200, second), (300, first)):
        doc = document(length=length)
        doc["build_config"]["coax"].update(cableArt="", cableName=text)
        docs.append(doc)
    long_art = document(length=400)
    long_art["build_config"]["coax"].update(cableArt="RTK 031-ARTICLE-WITH-A-VERY-LONG-SUFFIX-123456", cableName=LONG_TEXT)
    batch(client, [issue("708К.", f"КБ{n}", doc) for n, doc in enumerate(docs + [long_art], 1)])
    rows = {row["item"]: row for row in queue(client)["rows"]}
    # Same shortened text, different full names: two setups, not one.
    assert rows["КБ1"]["wire_name"] == rows["КБ2"]["wire_name"] and rows["КБ1"]["wire_title"] != rows["КБ2"]["wire_title"]
    ordered = [row for row in queue(client)["rows"] if row["item"] in ("КБ1", "КБ2", "КБ3")]
    assert [row["setup_change"] for row in ordered] == [True, False, True]  # the two «версия А» rows share one setup
    by_wire = [row["wire_title"] for row in ordered]
    assert by_wire == sorted(by_wire) and by_wire.count(first) == 2
    article = rows["КБ4"]
    assert article["wire_name"] == article["wire"] == "RTK 031-ARTICLE-WITH-A-VERY-LONG-SUFFIX-123456"
    assert article["setup_text"].startswith("Заправьте RTK 031-ARTICLE-WITH-A-VERY-LONG-SUFFIX-123456")


def derived(snapshot, machine_id):
    """What the screen makes of the snapshot for one machine (cuttingQueueApi.ts `rowsOf`): the rows naming it (none —
    the rows naming no machine) with it as their own, setup changes marked again over the filtered list."""
    rows, previous = [], None
    for row in snapshot["rows"]:
        named = {item["machine_id"]: item["machine_name"] for item in row["machines"]}
        if machine_id == "all":
            shown = dict(row)
        elif machine_id is None:
            if named:
                continue
            shown = dict(row)
        elif machine_id in named:
            shown = {**row, "machine_id": machine_id, "machine_name": named[machine_id]}
        else:
            continue
        shown["setup_change"] = shown["setup_key"] != previous
        previous = shown["setup_key"]
        rows.append(shown)
    return rows


def snapshot(client):
    response = client.get(URL, params={"machine_id": "all", "snapshot": "true"})
    assert response.status_code == 200, response.text
    return response.json()


def test_snapshot_equals_the_machine_list_and_every_machine_route(production_api):
    """One read for the screen: the snapshot's rows, choices and version are what /machines and each machine route
    return — several machines per row, the «Станок не указан» bucket, pools, grouped and standalone rows."""
    client, _ = production_api
    seed_units()
    no_machine = document(length=700)
    no_machine["operations"][0]["card"]["tooling"] = []
    batch(client, [issue("708К.", "КБ1", standalone(several_machines(document(length=2000)))),
                   issue("709К.", "КБ1", standalone(on_machine(document(length=1000), "ОБ.095"))),
                   issue("710К.", "КБ1", standalone(with_cable(document(length=500), "RG 316"))),
                   issue("711К.", "КБ1", standalone(no_machine)),
                   issue("712К.", "КБ1", standalone(pooled(document(length=900)))),
                   issue("713К.", "КБ1", standalone(on_machine(document(length=300), "ОБ.100.2"))),
                   issue("714К.", "КБ1", document(length=800)), issue("714К.", "КБ2", document(length=600))])
    body = snapshot(client)
    everything = queue(client, "all")
    assert (body["machine_id"], body["equipment_id"]) == ("all", None)
    assert body["rows"] == everything["rows"] and body["version"] == everything["version"]
    assert body["machines"] == client.get(f"{URL}/machines").json()["machines"]
    assert len(body["machines"]) >= 6 and any(item["machine_id"] is None for item in body["machines"])
    assert any(row["group_id"] for row in body["rows"]) and any(not row["group_id"] for row in body["rows"])
    for machine in body["machines"]:
        route = queue(client, machine["machine_id"] or "none")["rows"]
        assert derived(body, machine["machine_id"]) == route, machine
        assert len(route) == machine["rows"]
    # Only «Все станки» has a snapshot.
    for params in ({"machine_id": "ОБ.1", "snapshot": "true"}, {"machine_id": "none", "snapshot": "true"},
                   {"equipment_id": str(uuid4()), "snapshot": "true"}):
        assert client.get(URL, params=params).status_code == 422


def test_version_changes_with_any_shown_value_and_only_then(production_api):
    """The screen keeps its rows while the version is unchanged, so the version covers every shown field —
    an assignee's name too, which changes no task version."""
    from app.modules.identity.infrastructure import IdentityUserRow

    client, operator = production_api
    batch(client, [issue("708К.", "КБ1", standalone())])
    first = snapshot(client)
    assert snapshot(client)["version"] == first["version"]
    row = first["rows"][0]
    assert done(client, row, 1, operator=operator).status_code == 200
    assigned = snapshot(client)
    assert assigned["version"] != first["version"] and assigned["rows"][0]["operator_names"] == ["Оператор"]
    with app.state.production_uow_factory() as uow:
        uow.session.get(IdentityUserRow, operator).name = "Оператор Иванов"
        uow.commit()
    renamed = snapshot(client)
    assert renamed["rows"][0]["operator_names"] == ["Оператор Иванов"] and renamed["version"] != assigned["version"]


def statements_of(client, requests):
    """SQL statements each request runs (all modules share one database in the test app)."""
    from sqlalchemy import event

    with app.state.production_uow_factory() as uow:
        engine = uow.session.get_bind()
    seen = []

    def capture(*args):
        seen.append(args[2])

    event.listen(engine, "before_cursor_execute", capture)
    try:
        counts = []
        for path, params in requests:
            seen.clear()
            response = client.get(path, params=params)
            assert response.status_code == 200, response.text
            counts.append(len(seen))
        return counts
    finally:
        event.remove(engine, "before_cursor_execute", capture)


def test_queue_reads_are_bounded_by_shape_not_by_the_number_of_tasks(production_api):
    """Owner 23.11 «почему это так висит»: 40 rows cost 371 statements (four child reads and an access re-read per
    task). The reads are batched now: 1, 40 and 80 tasks cost the same handful, for a viewer with a site — whose group
    check also reads a handed-over member's task — on every route the screen uses."""
    from app.modules.production.infrastructure import ProductionTaskRow

    client, _ = production_api
    requests = [(f"{URL}/machines", None), (URL, {"machine_id": "ОБ.1"}), (URL, {"machine_id": "all"}),
                (URL, {"machine_id": "all", "snapshot": "true"})]
    counts, made = {}, 0
    for total in (1, 40, 80):
        batch(client, [issue(f"7{index // 30:02d}К.", f"КБ{index % 30 + 1}", document(length=500 + index))
                       for index in range(made, total)])
        made = total
        if total == 40:  # a handed-over member: its task is outside the running ones the queue lists
            with app.state.production_uow_factory() as uow:
                task = uow.session.scalars(select(ProductionTaskRow).where(ProductionTaskRow.item == "КБ2")).first()
                task.handed_to = "ЦАР"
                uow.commit()
        rows = queue(client, "all")["rows"]
        assert len(rows) == total - (1 if total > 1 else 0)
        counts[total] = statements_of(client, requests)
    assert all(count <= 40 for values in counts.values() for count in values), counts
    assert counts[80] == counts[40], counts


def test_queue_group_visibility_is_check_access_for_every_viewer_site(production_api):
    """The batched group check of the queue sees exactly the groups `check_access` lets the viewer see: a group of
    another site, a member handed over to another site, an inactive assignee of another site; viewer of ЦАР, ЖУК, none.
    The ЖУК viewer sees only the ЖУК group: its members are unassigned and not handed over."""
    from app.modules.identity.infrastructure import IdentityUserRow
    from app.modules.production import cutting_queue
    from app.modules.production.cutting_application import check_access
    from app.modules.production.infrastructure import ProductionOperationOperatorRow, ProductionTaskRow
    from tests.factories import Actor

    client, _ = production_api
    batch(client, [issue(project, item) for project in ("708К.", "709К.", "710К.", "711К.") for item in ("КБ1", "КБ2")])
    found = {group["project"]: group for group in groups(client)}
    stranger = uuid4()
    with app.state.production_uow_factory() as uow:
        uow.session.add(IdentityUserRow(id=stranger, login="zhuk", email="zhuk@example.test", name="Жуковский",
                                        department="Производство", role="staff", site="ЖУК", active=False,
                                        shop_worker=True))
        uow.session.get(ProductionTaskRow, UUID(found["708К."]["rows"][0]["task_id"])).handed_to = "ЖУК"
        uow.session.get(CuttingGroupRow, UUID(found["709К."]["id"])).site = "ЖУК"
        uow.session.flush()
        uow.session.add(ProductionOperationOperatorRow(operation_id=UUID(found["710К."]["rows"][0]["operation_id"]),
                                                       operator_id=stranger, position=0))
        uow.commit()
    master = UUID("10000000-0000-0000-0000-000000000001")
    actor = Actor(id=master, name="Мастер", department="Производство")
    seen = {}
    for site in ("ЦАР", "ЖУК", ""):
        with app.state.production_uow_factory() as uow:
            uow.session.get(IdentityUserRow, master).site = site
            uow.commit()
        with app.state.production_uow_factory() as uow:
            listed = {item["group"]["id"] for item in cutting_queue.collect(uow, actor) if item["group"]}
            expected = set()
            for group in uow.session.scalars(select(CuttingGroupRow)):
                try:
                    check_access(group, uow, actor)
                except PermissionError:
                    continue
                expected.add(str(group.id))
        assert listed == expected, site
        seen[site] = {project for project, group in found.items() if group["id"] in listed}
    assert seen == {"ЦАР": {"711К."}, "ЖУК": {"709К."}, "": {"708К.", "709К.", "710К.", "711К."}}
