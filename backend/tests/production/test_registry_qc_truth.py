"""Реестр изделий и окно изделия ОТК говорят одно (обход 17–18.12.2026, REG-QC): принятое ОТК — «Принято ОТК», «принято»
считает только решение ОТК или приёмка коробкой, сданное на склад без ОТК — «без ОТК», брак из приёмки коробкой не
«Ждёт ОТК», паспорт «готов к печати» против «выпущен» — по документу."""

from uuid import UUID

from sqlalchemy import update

from app.main import app
from app.modules.production.infrastructure import ProductionSerialRow
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_qc_items import (
    QUALITY, _board, _caliper, _card, _coax_task, _decide, _hand, _items, _pass_manual_checks)
from tests.workflows.test_coax_vswr_api import GOOD, _as, _body, _instrument
from tests.workflows.test_production_registry_api import _goods


def _registry(client):
    _as(QUALITY)
    body = client.get("/api/production/registry")
    assert body.status_code == 200, body.text
    return body.json()


def _kb(client, project, **params):
    response = client.get("/api/production/registry/kb", params={"project": project, "item": "КБ7", **params})
    assert response.status_code == 200, response.text
    return response.json()


def _set(task, position, **values):
    with app.state.production_uow_factory() as uow:
        uow.session.execute(update(ProductionSerialRow).where(
            ProductionSerialRow.task_id == UUID(task["id"]), ProductionSerialRow.position == position).values(**values))
        uow.commit()


def _accept_first(client, task):
    """Первое изделие принято ОТК по изделию (чек-лист, годный замер, «Годно»); второе ещё ждёт — коробка не решена."""
    _hand(task, 2)
    caliper, analyser = _caliper(client), _instrument(client)
    first = _items(_board(client), "waiting")[0]["serial_id"]
    version = _pass_manual_checks(client, first, caliper)
    assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=1)).status_code == 200
    assert _decide(client, first, version, "accept").json()["state"] == "accepted"
    return first


def test_an_item_accepted_by_otk_reads_accepted_in_the_registry_tabs_and_card(production_api):  # noqa: F811
    client, _ = production_api
    task = _coax_task(client, "reg-qc-accept", quantity=2)
    first = _accept_first(client, task)

    body = _registry(client)
    group = body["groups"][0]
    assert body["counts"]["Принято ОТК"] == 1 and body["counts"]["В работе"] == 1
    assert group["counts"]["Принято ОТК"] == 1 and group["accepted_qc"] == 1 and group["handed_without_qc"] == 0
    tab = client.get("/api/production/registry", params={"status": "Принято ОТК"}).json()
    assert tab["items"] == 1 and tab["groups"][0]["counts"]["Принято ОТК"] == 1
    card = _kb(client, group["project"], status="Принято ОТК")
    assert [row["position"] for row in card["rows"]] == [1] and card["shown"] == 1
    row = card["rows"][0]
    assert row["status"] == "Принято ОТК" and row["stored_status"] == "В работе" and row["derived"] is False
    assert row["accepted_by"] == "review" and row["qc"]["state"] == "accepted"
    waiting = next(entry for entry in _kb(client, group["project"])["rows"] if entry["position"] == 2)
    assert waiting["status"] == "В работе" and waiting["accepted_by"] is None and waiting["passport_state"] is None
    # Паспорт: принято и замер годный, документа ещё нет — «готов к печати»; окно изделия говорит то же и не «выпущен».
    assert row["passport"] is None and row["passport_state"] == "ready"
    window = _card(client, first)["item"]
    assert window["passport_available"] is True and window["passport_issued_at"] is None


def test_only_a_otk_decision_or_a_box_acceptance_counts_as_accepted(production_api):  # noqa: F811
    client, _ = production_api
    task = _coax_task(client, "reg-qc-handed", quantity=3)
    box = _hand(task, 3)
    _set(task, 1, status="Сдано на ГП", current_box_id=box.id)   # приёмка коробкой ОТК, затем сдано на ГП
    _set(task, 2, status="Сдано на ГП")                          # склад принял сам: ни попытки, ни коробки ОТК

    group = _registry(client)["groups"][0]
    assert group["counts"]["Сдано на ГП"] == 2
    assert group["accepted_qc"] == 1 and group["passed"] == 1
    assert group["handed_without_qc"] == 0   # «без ОТК» — только то, что склад вывел сверх записанного (ниже)
    rows = {row["position"]: row for row in _kb(client, group["project"])["rows"]}
    assert rows[1]["accepted_by"] == "box" and rows[2]["accepted_by"] is None and rows[3]["accepted_by"] is None
    project = group["project"]
    _goods(project, "КБ7", accepted=3, packed=0, sent=0)
    group = _registry(client)["groups"][0]
    rows = {row["position"]: row for row in _kb(client, project)["rows"]}
    assert group["accepted_qc"] == 1 and group["handed_without_qc"] == 2
    assert [rows[position]["no_qc"] for position in (1, 2, 3)] == [False, True, True]
    assert group["counts"]["Сдано на ГП"] == 3


def test_a_box_reject_reads_as_such_and_the_warehouse_conflict_replaces_the_unnumbered_piece(production_api):  # noqa: F811
    client, _ = production_api
    task = _coax_task(client, "reg-qc-box-reject", quantity=3)
    box = _hand(task, 3)
    _set(task, 3, status="Брак", current_box_id=box.id)   # забракован приёмкой коробкой: решения по изделию нет
    project = _registry(client)["groups"][0]["project"]
    _goods(project, "КБ7", accepted=3, packed=0, sent=0)   # склад принял коробку целиком: 3 шт, годных 2

    group = _registry(client)["groups"][0]
    assert group["warehouse_conflict"] == {"accepted": 3, "good": 2}
    assert group["unnumbered"] == 0 and group["counts"]["Брак"] == 1 and group["counts"]["Сдано на ГП"] == 2
    assert _kb(client, project)["warehouse_conflict"] == {"accepted": 3, "good": 2}
    serial = next(row for row in _kb(client, project)["rows"] if row["position"] == 3)
    assert serial["status"] == "Брак" and serial["qc"] is None
    item = _card(client, serial["serial_id"])["item"]
    assert item["state"] == "rejected_batch" and item["state_name"] == "Брак — приёмка коробкой"
    assert item["can_check"] is False and item["blocked"] == ""
    task_items = client.get(f"/api/production/qc/tasks/{task['id']}").json()["items"]
    assert next(entry for entry in task_items if entry["position"] == 3)["state"] == "rejected_batch"


def test_surplus_beyond_the_defects_stays_unnumbered_and_a_whole_kb_reports_what_is_unaccounted(production_api):  # noqa: F811
    client, _ = production_api
    task = _coax_task(client, "reg-qc-surplus", quantity=3)
    box = _hand(task, 3)
    _set(task, 3, status="Брак", current_box_id=box.id)
    project = _registry(client)["groups"][0]["project"]
    _goods(project, "КБ7", ordered=3, accepted=4, packed=0, sent=0)

    group = _registry(client)["groups"][0]
    assert group["warehouse_conflict"] == {"accepted": 4, "good": 2} and group["unnumbered"] == 1
    # Склад принял 26 из 60, ничего больше о КБ не известно: 34 шт нигде не учтено; с отбором — не считается.
    _goods("663К.2", "КБ3", ordered=60, accepted=26, packed=10, sent=10)
    body = _registry(client)
    bare = next(entry for entry in body["groups"] if entry["project"] == "663К.2")
    assert bare["no_serials"] is True and bare["unaccounted"] == 34 and body["unaccounted"] == 34
    tab = client.get("/api/production/registry", params={"status": "Сдано на ГП"}).json()
    assert all(entry["unaccounted"] is None for entry in tab["groups"])
