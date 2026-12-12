from dataclasses import asdict, replace
from uuid import UUID, uuid4

from fastapi import FastAPI
from fastapi.encoders import jsonable_encoder
from fastapi.testclient import TestClient
import pytest

from app.modules.equipment_setup.api import router
from app.modules.equipment_setup.application import IssuedSetupOperation, SetupMachine, SetupOperationUnavailable, SetupResourceConflict
from tests.equipment_setup.test_application import U2, U3, env, principal
from tests.equipment_setup.test_recipe_application import Recipes


@pytest.fixture
def client(env):
    env[0].recipes = Recipes()
    env[0].PORTS = (*env[0].PORTS, "recipes")
    app = FastAPI()
    app.include_router(router)
    app.state.equipment_setup_uow_factory = lambda: env[0]
    app.state.equipment_setup_read_uow_factory = lambda: env[0]
    app.state.test_principal = principal(env[1])

    @app.middleware("http")
    async def session(request, call_next):
        request.state.principal = app.state.test_principal
        return await call_next(request)

    with TestClient(app) as client:
        yield client


def payload(env):
    return jsonable_encoder(asdict(env[4]))


def test_assign_and_replay_http_contract(client, env):
    response = client.post("/api/production/equipment-setup/tasks", json=payload(env))
    assert response.status_code == 200, response.text
    assert response.json()["machine_id"] == str(env[4].machine_id)
    again = client.post("/api/production/equipment-setup/tasks", json=payload(env))
    assert again.json() == response.json()
    assert len(env[0].tasks.items) == 1


def test_client_cannot_supply_actor_site_or_eligibility(client, env):
    data = payload(env)
    data.update(actor_id=str(env[2].actor.id), site="ЦАР", eligible_machine_ids=[str(env[4].machine_id)])
    assert client.post("/api/production/equipment-setup/tasks", json=data).status_code == 422
    assert not env[0].tasks.items


@pytest.mark.parametrize("kind", ["service", "view_as", "other_site", "not_manager"])
def test_forbidden_identity_cannot_assign(client, env, kind):
    value = principal(env[1])
    if kind == "service":
        value = replace(value, service=True)
    elif kind == "view_as":
        value = replace(value, viewer=env[3].actor)
    else:
        value = principal(env[3] if kind == "other_site" else env[2])
    client.app.state.test_principal = value
    assert client.post("/api/production/equipment-setup/tasks", json=payload(env)).status_code == 403
    assert not env[0].tasks.items


def test_unconfigured_runtime_returns_503(client, env):
    del client.app.state.equipment_setup_uow_factory
    assert client.post("/api/production/equipment-setup/tasks", json=payload(env)).status_code == 503


def test_transition_uses_session_actor_and_version(client, env):
    task = client.post("/api/production/equipment-setup/tasks", json=payload(env)).json()
    endpoint = f"/api/production/equipment-setup/tasks/{task['id']}/transition"
    data = {"idempotency_key": "start", "expected_version": 1, "action": "start"}
    assert client.post(endpoint, json=data).status_code == 403
    client.app.state.test_principal = principal(env[2])
    response = client.post(endpoint, json=data)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "InProgress"
    data["idempotency_key"] = "different-command"
    assert client.post(endpoint, json=data).status_code == 409


def test_recipe_publish_is_immutable_and_scoped(client, env):
    endpoint = f"/api/production/equipment-setup/recipes/{uuid4()}/versions"
    data = {"expected_version": 0, "machine_id": str(U2), "title": "Настройка",
        "panel_settings": [{"label": "Панель", "value": "12"}], "source": "Ручная запись"}
    response = client.post(endpoint, json=data)
    assert response.status_code == 200, response.text
    assert response.json()["version"] == 1
    assert client.post(endpoint, json=data).json() == response.json()
    data["title"] = "Другая настройка"
    assert client.post(endpoint, json=data).status_code == 409
    client.app.state.test_principal = principal(env[2])
    assert client.post(endpoint, json=data).status_code == 403


def test_trial_http_exact_value_and_no_client_recipe(client, env):
    task = client.post("/api/production/equipment-setup/tasks", json=payload(env)).json()
    client.app.state.test_principal = principal(env[2])
    client.post(f"/api/production/equipment-setup/tasks/{task['id']}/transition",
        json={"idempotency_key": "start", "expected_version": 1, "action": "start"})
    endpoint = f"/api/production/equipment-setup/tasks/{task['id']}/trials/{uuid4()}"
    data = {"expected_version": 2, "label": "Диаметр", "value": "2.0100", "unit": "мм"}
    result = client.put(endpoint, json=data)
    assert result.status_code == 200, result.text
    assert result.json()["value"] == "2.0100"
    assert result.json()["recipe_id"] == task["recipe"]["recipe_id"]
    assert client.put(endpoint, json=data).json() == result.json()
    data["recipe_id"] = str(uuid4())
    assert client.put(endpoint, json=data).status_code == 422


def test_task_reads_are_site_and_assignee_scoped_and_view_as_read_only(client, env):
    task = client.post("/api/production/equipment-setup/tasks", json=payload(env)).json()
    assert len(client.get("/api/production/equipment-setup/tasks").json()["items"]) == 1
    client.app.state.test_principal = principal(env[3])
    assert client.get("/api/production/equipment-setup/tasks").json()["items"] == []
    assert client.get(f"/api/production/equipment-setup/tasks/{task['id']}").status_code == 403
    client.app.state.test_principal = replace(principal(env[2]), viewer=env[3].actor)
    assert client.get(f"/api/production/equipment-setup/tasks/{task['id']}").status_code == 200
    assert client.post(f"/api/production/equipment-setup/tasks/{task['id']}/transition",
        json={"idempotency_key": "start", "expected_version": 1, "action": "start"}).status_code == 403


def test_catalog_reads_are_bounded_minimal_and_current_site_scoped(client, env):
    base = "/api/production/equipment-setup"
    assert client.get(base + "/machines", params={"limit": 201}).status_code == 422
    machines = client.get(base + "/machines").json()["items"]
    assert machines == [{"id": str(U2), "name": "ОБ.027.2", "model": "", "site": "ЦАР", "inventory_number": "ОБ.027.2", "operator_set": False}]
    params = {"machine_id": str(U2)}
    executors = client.get(base + "/executors", params=params).json()["items"]
    assert {item["id"] for item in executors} == {str(env[1].actor.id), str(env[2].actor.id)}
    assert all(set(item) == {"id", "name", "site"} for item in executors)
    client.app.state.test_principal = principal(env[2])
    assert [item["id"] for item in client.get(base + "/executors", params=params).json()["items"]] == [str(env[2].actor.id)]
    client.app.state.test_principal = principal(env[3])
    assert client.get(base + "/machines").json()["items"] == []
    assert client.get(base + "/executors", params=params).status_code == 403
    assert client.get(base + "/recipes", params=params).status_code == 403


def test_assignment_context_requires_exact_existing_issued_reference(client, env):
    endpoint = "/api/production/equipment-setup/assignment-context"
    params = jsonable_encoder(asdict(env[4].operation))
    result = client.get(endpoint, params=params)
    assert result.status_code == 200, result.text
    assert result.json()["items"][0]["id"] == str(env[4].machine_id)
    params["card_revision"] += 1
    assert client.get(endpoint, params=params).status_code == 404
    params = jsonable_encoder(asdict(env[4].operation))
    params["production_operation_id"] = str(uuid4())
    response = client.get(endpoint, params=params)
    assert (response.status_code, response.json()["detail"]) == (404, "Точная выданная операция не найдена")


CONTEXT = "/api/production/equipment-setup/assignment-context"


def unfixed_site(env):
    """Issued operation with no executor and no handed_to: the task fixes no site, the chosen machine will."""
    uow, _, _, _, command = env
    uow.context.machines[U3] = SetupMachine(U3, "ЖУК", "ОБ.027.3")
    uow.context.operations[command.operation] = IssuedSetupOperation(command.operation, "", (U2, U3))
    return jsonable_encoder(asdict(command.operation))


def test_operation_without_executor_lists_own_site_machines_and_assigns_on_chosen_machine(client, env):
    params = unfixed_site(env)
    response = client.get(CONTEXT, params=params)
    assert response.status_code == 200, response.text
    assert [item["id"] for item in response.json()["items"]] == [str(U2)]
    client.app.state.test_principal = principal(env[1], full_access=True)
    assert [item["id"] for item in client.get(CONTEXT, params=params).json()["items"]] == [str(U2), str(U3)]
    client.app.state.test_principal = principal(env[1])
    other = dict(payload(env), machine_id=str(U3), idempotency_key="other-site")
    assert client.post("/api/production/equipment-setup/tasks", json=other).status_code == 403
    response = client.post("/api/production/equipment-setup/tasks", json=payload(env))
    assert response.status_code == 200, response.text
    assert response.json()["machine_id"] == str(U2)


def test_operation_without_any_site_names_what_to_do(client, env):
    params = unfixed_site(env)
    env[0].context.people[env[1].actor.id] = replace(env[1], site="")
    response = client.get(CONTEXT, params=params)
    assert (response.status_code, response.json()["detail"]) == (409, "Площадка не определена — назначьте исполнителя или выберите станок")


@pytest.mark.parametrize("message", [
    "Ревизия ЭТК задания изменилась — обновите список операций",
    "В ЭТК нет оборудования для операции",
    "Площадка не определена — назначьте исполнителя или выберите станок",
])
def test_unavailable_operation_reason_reaches_the_screen_as_is(client, env, message):
    def unavailable(reference):
        raise SetupOperationUnavailable(message)
    env[0].context.issued_operation = unavailable
    response = client.get(CONTEXT, params=jsonable_encoder(asdict(env[4].operation)))
    assert (response.status_code, response.json()["detail"]) == (409, message)
    response = client.post("/api/production/equipment-setup/tasks", json=payload(env))
    assert (response.status_code, response.json()["detail"]) == (409, message)
    assert not env[0].tasks.items


def test_recipe_version_and_trial_reads_follow_machine_and_task_rights(client, env):
    base = "/api/production/equipment-setup"
    recipe_id = uuid4()
    data = {"expected_version": 0, "machine_id": str(U2), "title": "Настройка",
        "panel_settings": [{"label": "Панель", "value": "12"}], "source": "https://example.test/plain-text-only"}
    recipe = client.post(f"{base}/recipes/{recipe_id}/versions", json=data).json()
    assert client.get(base + "/recipes", params={"machine_id": str(U2)}).json()["items"] == [recipe]
    assert client.get(f"{base}/recipes/{recipe_id}/versions/1").json() == recipe
    assert client.get(f"{base}/recipes/{recipe_id}/versions/2").status_code == 404
    task = client.post(base + "/tasks", json=payload(env)).json()
    assert client.get(f"{base}/tasks/{task['id']}/trials").json()["items"] == []
    client.app.state.test_principal = principal(env[3])
    assert client.get(f"{base}/recipes/{recipe_id}/versions/1").status_code == 403
    assert client.get(f"{base}/tasks/{task['id']}/trials").status_code == 403


@pytest.mark.parametrize("endpoint", ["/machines", f"/executors?machine_id={U2}", f"/recipes?machine_id={U2}"])
def test_service_identity_cannot_read_setup_catalog(client, env, endpoint):
    client.app.state.test_principal = replace(principal(env[1]), service=True)
    assert client.get("/api/production/equipment-setup" + endpoint).status_code == 403


def test_viewer_uses_current_site_master_and_view_as_not_role_guess(client, env):
    endpoint = "/api/production/equipment-setup/viewer"
    assert client.get(endpoint).json() == {"actor_id": str(env[1].actor.id), "site": "ЦАР", "can_assign": True, "writable": True, "site_master": True}
    env[0].context.people[env[1].actor.id] = replace(env[1], site_master=False)
    assert client.get(endpoint).json()["can_assign"] is False
    client.app.state.test_principal = replace(principal(env[2]), viewer=env[3].actor)
    assert client.get(endpoint).json()["writable"] is False


def test_setup_resource_port_conflict_returns_409_without_saving_task(client, env, monkeypatch):
    def reject(self, task):
        raise SetupResourceConflict("Станок занят производством")
    monkeypatch.setattr(type(env[0].reservations), "reserve", reject)
    response = client.post("/api/production/equipment-setup/tasks", json=payload(env))
    assert response.status_code == 409
    assert response.json()["detail"] == "Станок занят производством"
    assert not env[0].tasks.items
    assert not env[0].audit.items


def test_machine_is_named_by_unit_id_not_inventory_number(client, env):
    data = dict(payload(env), machine_id="ОБ.027.2", idempotency_key="by-number")
    assert client.post("/api/production/equipment-setup/tasks", json=data).status_code == 422
    assert client.get("/api/production/equipment-setup/recipes", params={"machine_id": "ОБ.027.2"}).status_code == 422
    assert not env[0].tasks.items


# «Наладка оборудования» — its own section (eqsetup, owner 20.11.2026): without it every setup route is closed; on view
# the reads work and the writes do not; on edit — the rules as before (site master, assigned technician).
SETUP_READS = ["/viewer", "/tasks", "/machines", f"/executors?machine_id={U2}", f"/recipes?machine_id={U2}"]


@pytest.mark.parametrize("endpoint", SETUP_READS)
def test_without_eqsetup_no_setup_route_opens(client, env, endpoint):
    client.app.state.test_principal = principal(env[1], permissions={"production": "edit", "myops": "edit"})
    response = client.get("/api/production/equipment-setup" + endpoint)
    assert response.status_code == 403 and "Наладка оборудования" in response.json()["detail"]


def test_without_eqsetup_no_setup_write_passes_even_for_the_site_master(client, env):
    client.app.state.test_principal = principal(env[1], permissions={"production": "edit"})
    response = client.post("/api/production/equipment-setup/tasks", json=payload(env))
    assert response.status_code == 403 and "Наладка оборудования" in response.json()["detail"]
    assert not env[0].tasks.items


def test_eqsetup_on_view_reads_and_never_writes(client, env):
    task = client.post("/api/production/equipment-setup/tasks", json=payload(env)).json()
    client.app.state.test_principal = principal(env[1], permissions={"eqsetup": "view"})
    for endpoint in SETUP_READS:
        assert client.get("/api/production/equipment-setup" + endpoint).status_code == 200, endpoint
    assert client.get(f"/api/production/equipment-setup/tasks/{task['id']}").status_code == 200
    assert client.get("/api/production/equipment-setup/viewer").json()["writable"] is False
    cancel = {"idempotency_key": "cancel", "expected_version": 1, "action": "cancel", "reason": "не нужна"}
    response = client.post(f"/api/production/equipment-setup/tasks/{task['id']}/transition", json=cancel)
    assert response.status_code == 403 and "только на просмотр" in response.json()["detail"]


def test_a_full_level_passes_without_a_stored_eqsetup(client, env):
    client.app.state.test_principal = principal(env[1], full_access=True, permissions={})
    assert client.get("/api/production/equipment-setup/viewer").status_code == 200
    assert client.post("/api/production/equipment-setup/tasks", json=payload(env)).status_code == 200


def test_task_reads_carry_the_operation_label_for_a_technician_without_production_rights(client, env):
    """The technician has no production section: the setup API itself names the project, item and operation (walk 12.12, F-03)."""
    base = "/api/production/equipment-setup"
    task = client.post(base + "/tasks", json=payload(env)).json()
    assert task["operation_info"]["label"].startswith("999К.4 · КБ1 · Резка · ЭТК ")
    client.app.state.test_principal = principal(env[2])
    listed = client.get(base + "/tasks").json()["items"]
    assert [item["operation_info"]["project"] for item in listed] == ["999К.4"]
    assert listed[0]["operation_info"]["operation"] == "Резка"
    assert client.get(f"{base}/tasks/{task['id']}").json()["operation_info"]["item"] == "КБ1"


def test_operations_list_is_for_whoever_may_assign_and_holds_only_machine_operations(client, env):
    base = "/api/production/equipment-setup"
    item = {"label": "999К.4 · КБ1 · Резка · ЭТК 1, рев. 1", "project": "999К.4", "item": "КБ1", "operation": "Резка", "etk_position": 1,
            "card_revision": 1, "card_id": str(uuid4()), "production_task_id": str(uuid4()), "production_operation_id": str(uuid4())}
    env[0].context.operation_items = (item,)
    assert client.get(base + "/operations").json() == {"items": [item], "limit": 100, "next_cursor": None}
    client.app.state.test_principal = principal(env[2])
    assert client.get(base + "/operations").status_code == 403


def test_recipe_tolerance_round_trips_and_old_fields_have_none(client, env):
    endpoint = f"/api/production/equipment-setup/recipes/{uuid4()}/versions"
    data = {"expected_version": 0, "machine_id": str(U2), "title": "Резка", "source": "Ручная запись",
        "geometry": [{"label": "Длина", "value": "325,00", "unit": "мм", "tolerance": "0,5"}],
        "panel_settings": [{"label": "Панель", "value": "12"}]}
    result = client.post(endpoint, json=data).json()
    assert result["geometry"][0]["tolerance"] == "0.5"  # comma accepted, stored with a dot
    assert result["panel_settings"][0]["tolerance"] == ""


def test_trial_value_out_of_bounds_is_refused_with_a_reason(client, env):
    task = client.post("/api/production/equipment-setup/tasks", json=payload(env)).json()
    client.app.state.test_principal = principal(env[2])
    client.post(f"/api/production/equipment-setup/tasks/{task['id']}/transition",
        json={"idempotency_key": "start", "expected_version": 1, "action": "start"})
    data = {"expected_version": 2, "label": "Длина", "value": "99999999999999999999.123456", "unit": "мм"}
    response = client.put(f"/api/production/equipment-setup/tasks/{task['id']}/trials/{uuid4()}", json=data)
    assert response.status_code == 422
    assert "знаков" in response.json()["detail"]


def _checked_recipe(client, env, task):
    from datetime import UTC, datetime
    from app.modules.equipment_setup.recipes import ManualRecipeVersion, RecipeField
    env[0].recipes.versions[(UUID(task["recipe"]["recipe_id"]), task["recipe"]["version"])] = ManualRecipeVersion(
        UUID(task["recipe"]["recipe_id"]), task["recipe"]["version"], U2, "Резка", (RecipeField("Длина", "325,00", "мм", "0,5"),),
        (RecipeField("Скорость", "120"),), "Панель", uuid4(), datetime.now(UTC))


def _started(client, env):
    base = "/api/production/equipment-setup"
    task = client.post(base + "/tasks", json=payload(env)).json()
    _checked_recipe(client, env, task)
    client.app.state.test_principal = principal(env[2])
    version = client.post(f"{base}/tasks/{task['id']}/transition", json={"idempotency_key": "s", "expected_version": 1, "action": "start"}).json()["version"]
    return base, task, version


def _trial(client, base, task, version, value):
    response = client.put(f"{base}/tasks/{task['id']}/trials/{uuid4()}", json={"expected_version": version, "label": "Длина", "value": value, "unit": "мм"})
    assert response.status_code == 200, response.text
    return version + 1


def test_ready_over_http_refuses_without_trials_and_out_of_tolerance_without_override(client, env):
    base, task, version = _started(client, env)
    ready = {"idempotency_key": "r1", "expected_version": version, "action": "ready"}
    refused = client.post(f"{base}/tasks/{task['id']}/transition", json=ready)
    assert refused.status_code == 422 and "Нет проб: длина" in refused.json()["detail"]
    version = _trial(client, base, task, version, "326.1")
    refused = client.post(f"{base}/tasks/{task['id']}/transition", json={**ready, "idempotency_key": "r2", "expected_version": version})
    assert refused.status_code == 422 and "Вне допуска: длина" in refused.json()["detail"]
    nameless = client.post(f"{base}/tasks/{task['id']}/transition", json={**ready, "idempotency_key": "r3", "expected_version": version, "override": True})
    assert nameless.status_code == 422 and "причину" in nameless.json()["detail"]
    assert client.get(f"{base}/tasks/{task['id']}/readiness").json() is None


def test_ready_over_http_with_override_is_readable_back_with_who_and_why(client, env):
    base, task, version = _started(client, env)
    version = _trial(client, base, task, version, "326.1")
    done = client.post(f"{base}/tasks/{task['id']}/transition", json={"idempotency_key": "r", "expected_version": version, "action": "ready",
                                                                       "override": True, "reason": "Допуск КД шире"})
    assert done.status_code == 200 and done.json()["status"] == "Ready"
    record = client.get(f"{base}/tasks/{task['id']}/readiness").json()
    assert record["override"] is True and record["reason"] == "Допуск КД шире" and record["out_of_tolerance"] == ["Длина"]
    assert record["by"] == "trials" and record["who"] and record["at"] and record["verdicts"][0]["verdict"] == "bad" and record["without_trials"] == []


def test_the_trial_journal_carries_the_verdict_of_the_trials_own_recipe_version(client, env):
    base, task, version = _started(client, env)
    _trial(client, base, task, version, "325.2")
    [row] = client.get(f"{base}/tasks/{task['id']}/trials").json()["items"]
    assert (row["nominal"], row["tolerance"], row["deviation"], row["verdict"]) == ("325,00", "0.5", "+0.20", "ok")


def test_a_bad_tolerance_is_a_422_naming_the_parameter(client, env):
    endpoint = f"/api/production/equipment-setup/recipes/{uuid4()}/versions"
    data = {"expected_version": 0, "machine_id": str(U2), "title": "Резка", "source": "Панель",
            "geometry": [{"label": "Длина", "value": "325", "unit": "мм", "tolerance": "-1"}], "panel_settings": [{"label": "П", "value": "1"}]}
    response = client.post(endpoint, json=data)
    assert response.status_code == 422 and "Допуск «Длина»" in response.json()["detail"]


def test_a_failing_label_read_after_a_committed_write_is_not_a_500(client, env, monkeypatch):
    from app.modules.equipment_setup import api
    def broken(task, uow):
        raise RuntimeError("read failed")
    monkeypatch.setattr(api, "describe_task", broken)
    response = client.post("/api/production/equipment-setup/tasks", json=payload(env))
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "New" and body["operation_info"] is None and body["refresh"] is True
    assert len(env[0].tasks.items) == 1  # the write stands


def test_without_a_reading_factory_a_get_is_503_not_a_fallback_to_the_writing_unit(client, env):
    del client.app.state.equipment_setup_read_uow_factory
    assert client.get("/api/production/equipment-setup/tasks").status_code == 503
