"""Заводские номера изделий без печати этикеток (владелец 01.12.2026: «в паспорте должны быть понятные номера», «вообще
все теперь должны иметь такой номер вместо ПЗ»): запуск выдаёт их сразу, кнопка «Выдать заводские номера» — заданиям,
запущенным раньше; тот же распределитель, что у печати; повтор ничего не меняет; печать потом берёт выданные номера;
паспорт и стенд ВАЦ видят номер FRX."""

from dataclasses import replace
from decimal import Decimal

import pytest

from app.main import app
from app.modules.production.domain import link_inputs
from app.shared.http_auth import authenticated_principal
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_my_readiness import _launch
from tests.production.test_network_execution import _op
from tests.workflows.test_factory_number_print import KB, _issued_events, _mark_text, _numbers
from tests.workflows.test_marking_labels import enqueue, marking  # noqa: F401


@pytest.fixture
def legacy_launch(monkeypatch):
    """Задание запущено до 01.12.2026: номеров при запуске нет — их выдаёт кнопка."""
    from app.modules.production import application
    monkeypatch.setattr(application, "issue_factory_numbers_at_launch", lambda *args, **kwargs: None)


def _version(factory, task_id):
    with factory() as uow:
        return uow.production.get(task_id).version


def _issue(client, factory, task_id, version=None):
    return client.post(f"/api/production/tasks/{task_id}/factory-numbers",
                       json={"version": version if version is not None else _version(factory, task_id)})


def _permissions(**permissions):
    principal = app.dependency_overrides[authenticated_principal]()
    app.dependency_overrides[authenticated_principal] = lambda: replace(principal, permissions=permissions)


def test_issue_gives_every_item_its_number_once_and_a_repeat_changes_nothing(legacy_launch, marking):
    client, factory, _payload, task, *_ = marking
    response = _issue(client, factory, task.id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["issued"] == 5
    assert [(row["position"], row["factory_number"]) for row in body["serials"]] == [(k, KB[k - 1]) for k in range(1, 6)]
    stored = _numbers(factory, task.id)
    assert stored == [(k, k, "КБ1", KB[k - 1]) for k in range(1, 6)]
    assert _issued_events(factory) == [{"first": KB[0], "last": KB[-1], "count": 5}]
    again = _issue(client, factory, task.id)
    assert again.status_code == 200 and again.json()["issued"] == 0
    assert _numbers(factory, task.id) == stored and len(_issued_events(factory)) == 1


def test_a_second_task_of_the_same_item_continues_the_count(legacy_launch, marking):
    client, factory, _payload, task, *_rest, operator = marking
    assert _issue(client, factory, task.id).status_code == 200
    route = link_inputs((_op(1, "Нарезка"), _op(2, "Маркировка")), {2: ((1, Decimal(1)),)})
    second = _launch(factory, operator, "second", route, item=task.item)
    assert _issue(client, factory, second.id).status_code == 200
    assert [number for *_r, number in _numbers(factory, second.id)] == [f"FRX.591К.3.КБ1.{k}" for k in range(6, 11)]


def test_a_cancelled_task_is_refused_and_gets_no_numbers(legacy_launch, marking):
    client, factory, _payload, task, *_ = marking
    cancelled = client.post(f"/api/production/tasks/{task.id}/cancel",
                            json={"version": _version(factory, task.id), "cancelled": True})
    assert cancelled.status_code == 200, cancelled.text
    refused = _issue(client, factory, task.id)
    assert refused.status_code == 422 and "отменено" in refused.json()["detail"], refused.text
    assert all(number is None for *_r, number in _numbers(factory, task.id))


def test_a_stale_version_and_a_view_only_user_are_refused(legacy_launch, marking):
    client, factory, _payload, task, *_ = marking
    assert _issue(client, factory, task.id, version=_version(factory, task.id) + 1).status_code == 409
    _permissions(production="view", quality="view")
    assert _issue(client, factory, task.id).status_code == 403
    _permissions(quality="edit")
    assert _issue(client, factory, task.id).status_code == 200


def test_a_print_after_the_issue_reuses_the_numbers(legacy_launch, marking):
    client, factory, _payload, task, *_ = marking
    assert _issue(client, factory, task.id).status_code == 200
    stored = _numbers(factory, task.id)
    _batch, _request, shown = enqueue(marking)
    assert _numbers(factory, task.id) == stored and len(_issued_events(factory)) == 1
    assert [row["text"] for row in shown["labels"] if row["serial"] is not None] == [f"КБ-00{k}" for k in range(1, 6)]


def test_the_etk_template_names_the_product_and_the_print_matches(legacy_launch, marking):
    client, factory, _payload, task, *_ = marking
    _mark_text(marking, "FRX.591К.3.34.226.{№}")
    assert _issue(client, factory, task.id).status_code == 200
    expected = [f"FRX.591К.3.34.226.{k}" for k in range(1, 6)]
    assert [number for *_r, number in _numbers(factory, task.id)] == expected
    _batch, _request, shown = enqueue(marking)
    assert [row["text"] for row in shown["labels"] if row["serial"] is not None] == expected
    assert len(_issued_events(factory)) == 1


def test_the_vna_bench_resolves_a_freshly_issued_number(legacy_launch, marking):
    client, factory, _payload, task, *_ = marking
    _permissions(production="edit", quality="edit")
    assert _issue(client, factory, task.id).status_code == 200
    found = client.post("/api/production/vna-bench/resolve", json={"query": "FRX.591K.3.KB1.4"})
    assert found.status_code == 200, found.text
    [candidate] = found.json()["candidates"]
    assert (candidate["task_id"], candidate["position"], candidate["serial"]) == (str(task.id), 4, KB[3])


def test_the_passport_and_the_vswr_screen_show_the_factory_number(legacy_launch, production_api):
    from tests.workflows.test_coax_vswr_api import _setup

    client, _ = production_api
    _card, task, _instrument = _setup(client)
    passport = f"/api/production/vswr/tasks/{task['id']}/serials/2/passport"
    before = client.get(passport)
    assert before.status_code == 200, before.text
    assert before.json()["product"]["factory_number"] is None   # паспорт работает и без номера
    overview = client.get(f"/api/production/vswr/tasks/{task['id']}").json()
    assert [row["factory_number"] for row in overview["serials"]] == [None, None, None]
    issued = client.post(f"/api/production/tasks/{task['id']}/factory-numbers",
                         json={"version": overview["task"]["version"]})
    assert issued.status_code == 200, issued.text
    product = client.get(passport).json()["product"]
    assert product["factory_number"] == "FRX.591К.3.КБ1.2" and product["serial_number"].endswith("-0002")
    overview = client.get(f"/api/production/vswr/tasks/{task['id']}").json()
    assert [row["factory_number"] for row in overview["serials"]] == [f"FRX.591К.3.КБ1.{k}" for k in (1, 2, 3)]


# ── Запуск выдаёт номера сразу (01.12.2026) ─────────────────────────────────────────────────────────────────────────

ROUTE = link_inputs((_op(1, "Нарезка"), _op(2, "Маркировка")), {2: ((1, Decimal(1)),)})


def test_launch_issues_every_item_its_number_and_the_button_then_changes_nothing(marking):
    client, factory, _payload, task, *_ = marking
    assert _numbers(factory, task.id) == [(k, k, "КБ1", KB[k - 1]) for k in range(1, 6)]
    assert _issued_events(factory) == [{"first": KB[0], "last": KB[-1], "count": 5}]
    again = _issue(client, factory, task.id)
    assert again.status_code == 200 and again.json()["issued"] == 0
    _batch, _request, shown = enqueue(marking)   # печать берёт выданные при запуске
    assert [row["text"] for row in shown["labels"] if row["serial"] is not None] == [f"КБ-00{k}" for k in range(1, 6)]
    assert len(_issued_events(factory)) == 1 and _numbers(factory, task.id)[-1][-1] == KB[-1]


def test_two_launches_of_the_same_item_continue_the_count(marking):
    _client, factory, _payload, task, *_rest, operator = marking
    second = _launch(factory, operator, "second", ROUTE, item=task.item)
    assert [number for *_r, number in _numbers(factory, second.id)] == [f"FRX.591К.3.КБ1.{k}" for k in range(6, 11)]


def test_a_cancelled_then_relaunched_item_never_reuses_numbers(marking):
    client, factory, _payload, task, *_rest, operator = marking
    cancelled = client.post(f"/api/production/tasks/{task.id}/cancel",
                            json={"version": _version(factory, task.id), "cancelled": True})
    assert cancelled.status_code == 200, cancelled.text
    again = _launch(factory, operator, "after-cancel", ROUTE, item=task.item)
    assert [number for *_r, number in _numbers(factory, again.id)] == [f"FRX.591К.3.КБ1.{k}" for k in range(6, 11)]
    assert [number for *_r, number in _numbers(factory, task.id)] == KB


def _coax_operations(fields):
    from tests.production.test_job_flow_api import OPS
    return [{"code": f"OP-{i}", "connector": str(i), "side": "", **({"fields": fields} if i == 1 else {})}
            for i, *_ in enumerate(OPS, 1)]


def test_a_launch_by_the_etk_takes_the_product_from_its_template(production_api):
    from tests.workflows.test_coax_vswr_api import _as, _card, _launch as launch_api

    client, _ = production_api
    _as({"quality": "edit", "production": "edit"})
    card = _card({"operations": _coax_operations({"serial": {"template": "FRX.591K.3.34.226.{№}"}})})
    task = launch_api(client, card, quantity=2)
    serials = client.get(f"/api/production/tasks/{task['id']}/serials").json()["serials"]
    assert [item["factory_number"] for item in serials] == ["FRX.591К.3.34.226.1", "FRX.591К.3.34.226.2"]


def test_a_refused_allocation_launches_without_numbers_and_says_why(production_api):
    from sqlalchemy import select

    from app.modules.production.application import FACTORY_NUMBERS_DEFERRED_EVENT
    from app.shared.persistence import AuditEventRow
    from tests.workflows.test_coax_vswr_api import _as, _card

    client, _ = production_api
    _as({"quality": "edit", "production": "edit"})
    card = _card({"operations": _coax_operations({"serial": {"template": "FRX.591K.3.А.{№}"},
                                                  "marks": [{"text": "FRX.591K.3.Б.{№}", "qty": "1"}]})})
    response = client.post("/api/production/tasks", headers={"Idempotency-Key": "two-templates"},
                           json={"techcard_id": str(card.id), "quantity": 2})
    assert response.status_code == 200, response.text   # запуск не сорван отказом номеров
    task = response.json()["task"]
    assert any("Заводские номера" in warning for warning in response.json()["warnings"])
    serials = client.get(f"/api/production/tasks/{task['id']}/serials").json()["serials"]
    assert [item["factory_number"] for item in serials] == [None, None]
    with app.state.production_uow_factory() as uow:
        [reason] = [row.details["reason"] for row in uow.session.scalars(
            select(AuditEventRow).where(AuditEventRow.event_type == FACTORY_NUMBERS_DEFERRED_EVENT))]
    assert "разные шаблоны" in reason
    refused = client.post(f"/api/production/tasks/{task['id']}/factory-numbers", json={"version": task["version"]})
    assert refused.status_code == 422 and "разные шаблоны" in refused.json()["detail"]
