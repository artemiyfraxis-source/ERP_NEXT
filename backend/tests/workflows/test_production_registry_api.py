"""«Производство» → «Реестр изделий» v2: группы «проект → КБ», отменённые задания скрыты, карточка КБ с планом ОТК из
ЭТК и колонками по типу сборки."""

from uuid import UUID

from sqlalchemy import update

from app.main import app
from app.modules.production.infrastructure import ProductionTaskRow
from tests.production.test_api import production_api  # noqa: F401
from tests.workflows.test_coax_passport_pdf import _measured, configured  # noqa: F401
from tests.workflows.test_coax_vswr_api import _as, _card, _launch


def _cancel(task):
    with app.state.production_uow_factory() as uow:
        uow.session.execute(update(ProductionTaskRow).where(ProductionTaskRow.id == UUID(task["id"])).values(status="Отменено"))
        uow.commit()


def _harness(client, index="КБ2", key="registry-harness", quantity=2):
    """Жгут без коаксиальной сборки в ЭТК — плана КСВН нет."""
    _as({"quality": "edit", "production": "edit"})
    return _launch(client, _card(None, index=index), key=key, quantity=quantity)


def test_registry_groups_items_by_project_and_kb_freshest_first(production_api):  # noqa: F811
    client, _ = production_api
    task, passport, _pdf, _instrument = _measured(client)
    harness = _harness(client)
    _as({"quality": "view"})

    listed = client.get("/api/production/registry")
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["total"] == 2 and body["items"] == 5
    assert body["counts"]["Принято ОТК"] == 1 and body["counts"]["В работе"] == 4
    coax = next(group for group in body["groups"] if group["item"] == "КБ1")
    assert coax["project"] == body["groups"][0]["project"] and coax["tasks"][0]["number"] == task["number"]
    assert coax["quantity"] == 3 and coax["items"] == 3 and coax["passed"] == 1 and coax["passports"] == 1
    assert coax["measured"] == 1 and coax["controls"] == ["vswr"]
    assert coax["counts"]["Принято ОТК"] == 1 and coax["counts"]["В работе"] == 2 and coax["date_to"] == "2026-09-22"
    wired = next(group for group in body["groups"] if group["item"] == "КБ2")
    assert wired["tasks"][0]["number"] == harness["number"] and wired["measured"] == 0 and wired["controls"] == []
    # Свежие первыми — по последнему событию изделий группы.
    assert [group["last"] for group in body["groups"]] == sorted((group["last"] for group in body["groups"]), reverse=True)
    assert client.get("/api/production/registry", params={"q": passport["product"]["factory_number"]}).json()["total"] == 1


def test_cancelled_task_items_are_hidden_unless_asked_and_are_not_in_work(production_api):  # noqa: F811
    client, _ = production_api
    _measured(client)
    harness = _harness(client)
    _cancel(harness)
    _as({"production": "view"})

    default = client.get("/api/production/registry").json()
    assert [group["item"] for group in default["groups"]] == ["КБ1"] and default["items"] == 3
    shown = client.get("/api/production/registry", params={"cancelled": "true"}).json()
    cancelled = next(group for group in shown["groups"] if group["item"] == "КБ2")
    assert cancelled["cancelled"] is True and cancelled["quantity"] == 0
    assert cancelled["counts"]["Задание отменено"] == 2 and cancelled["counts"]["В работе"] == 0
    only = client.get("/api/production/registry", params={"cancelled": "true", "status": "Задание отменено"}).json()
    assert only["items"] == 2
    project = shown["groups"][0]["project"]
    assert client.get("/api/production/registry/kb", params={"project": project, "item": "КБ2"}).status_code == 404
    card = client.get("/api/production/registry/kb", params={"project": project, "item": "КБ2", "cancelled": "true"})
    assert card.status_code == 200, card.text
    assert {row["status"] for row in card.json()["rows"]} == {"Задание отменено"}


def test_kb_card_shows_the_etk_plan_and_columns_by_assembly_type(production_api):  # noqa: F811
    client, _ = production_api
    task, passport, _pdf, _instrument = _measured(client)
    _harness(client)
    _as({"quality": "view", "production": "view"})
    project = client.get("/api/production/registry").json()["groups"][0]["project"]

    coax = client.get("/api/production/registry/kb", params={"project": project, "item": "КБ1"})
    assert coax.status_code == 200, coax.text
    body = coax.json()
    assert "vswr" in body["columns"] and body["plan"]["task_number"] == task["number"]
    vswr = next(check for check in body["plan"]["checks"] if check["kind"] == "vswr")
    assert vswr["required"] and vswr["title"] == "КСВН"
    assert body["plan"]["vswr"]["mode"] == "all"
    first = next(row for row in body["rows"] if row["factory_number"] == passport["product"]["factory_number"])
    assert first["vswr"]["verdict"] == "pass" and first["passport"]["version"] == 1
    assert [row["position"] for row in body["rows"]] == [1, 2, 3]
    assert "task_quantity" not in first and "activity" not in first

    wired = client.get("/api/production/registry/kb", params={"project": project, "item": "КБ2"}).json()
    assert "vswr" not in wired["columns"] and wired["plan"]["vswr"] is None
    assert all(check["kind"] != "vswr" for check in wired["plan"]["checks"])


def test_registry_is_closed_without_production_or_quality(production_api):  # noqa: F811
    client, _ = production_api
    _as({"warehouse": "view"})
    assert client.get("/api/production/registry").status_code == 403
    assert client.get("/api/production/registry/kb", params={"project": "1", "item": "КБ1"}).status_code == 403


def test_kb_card_survives_a_broken_etk_plan_with_recorded_columns(production_api, monkeypatch):  # noqa: F811
    from app.workflows import qc_plan_api

    client, _ = production_api
    _measured(client)
    _as({"production": "view"})
    project = client.get("/api/production/registry").json()["groups"][0]["project"]

    def broken(*_args, **_kwargs):
        raise ValueError("справочник коаксиальных разъёмов недоступен")

    monkeypatch.setattr(qc_plan_api, "build_plan", broken)
    card = client.get("/api/production/registry/kb", params={"project": project, "item": "КБ1"})
    assert card.status_code == 200, card.text
    body = card.json()
    assert body["plan"] is None and "справочник коаксиальных разъёмов недоступен" in body["plan_error"]
    assert body["columns"] == ["vswr"] and len(body["rows"]) == 3


def test_kb_card_rows_follow_the_list_filters_and_columns_join_etk_revisions(production_api, monkeypatch):  # noqa: F811
    from app.workflows import production_registry_api as registry

    client, _ = production_api
    task, passport, _pdf, _instrument = _measured(client)
    _as({"production": "edit", "quality": "edit"})
    launched = client.post("/api/production/tasks", headers={"Idempotency-Key": "registry-second-revision"},
                           json={"techcard_id": task["techcard_id"], "quantity": 1})
    assert launched.status_code == 200, launched.text
    second = launched.json()["task"]
    _as({"production": "view"})
    project = client.get("/api/production/registry").json()["groups"][0]["project"]

    accepted = client.get("/api/production/registry/kb", params={"project": project, "item": "КБ1", "status": "Принято ОТК"}).json()
    assert accepted["shown"] == 1 and accepted["items"] >= 3
    assert [row["factory_number"] for row in accepted["rows"]] == [passport["product"]["factory_number"]]
    searched = client.get("/api/production/registry/kb", params={"project": project, "item": "КБ1", "q": "нет-такого"}).json()
    assert searched["shown"] == 0 and searched["rows"] == []

    # Задания КБ на разных ревизиях ЭТК: план — раз на ревизию, колонки — объединение видов проверок.
    plans = {}

    def fake(task_id, *_args):
        plans[task_id] = True
        if task_id == second["id"]:
            return {"task_number": second["number"], "etk": {}, "vswr": None, "instruments": [], "missing_instruments": [],
                    "checks": [{"kind": "continuity", "title": "Прозвонка", "criterion": "", "source": "", "tools": "", "required": True}]}
        return {"task_number": "старое", "etk": {}, "instruments": [], "missing_instruments": [],
                "vswr": {"mode": "all"}, "checks": [{"kind": "vswr", "title": "КСВН", "criterion": "", "source": "", "tools": "", "required": True}]}

    monkeypatch.setattr(registry, "_plan", fake)
    with app.state.production_uow_factory() as uow:
        uow.session.execute(update(ProductionTaskRow).where(ProductionTaskRow.id == UUID(second["id"])).values(techcard_revision=99))
        uow.commit()
    union = client.get("/api/production/registry/kb", params={"project": project, "item": "КБ1"}).json()
    assert union["columns"] == ["vswr", "continuity"] and len(plans) == 2
