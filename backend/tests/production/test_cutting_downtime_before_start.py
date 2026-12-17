"""Простой группы резки до «Начать» (walk 17.12, MYOPS-14): пишется на задания группы, сессию не создаёт."""

from datetime import timedelta
from uuid import uuid4

from sqlalchemy import func, select

from app.main import app
from app.modules.production.downtime_infrastructure import SqlAlchemyDowntimeRepository
from app.modules.production.infrastructure import ProductionWorkSessionRow
from app.shared.clock import moscow_now
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_cutting_execution import action, assigned, quantities  # noqa: F401
from tests.production.test_cutting_groups import NOW


def _open(group):
    with app.state.production_uow_factory() as uow:
        operations = {row["operation_id"] for row in group["rows"]}
        items = [item for item in SqlAlchemyDowntimeRepository(uow.session).open_all() if str(item.operation_id) in operations]
        sessions = uow.session.scalar(select(func.count()).select_from(ProductionWorkSessionRow))
    return items, sessions


def test_downtime_before_start_is_recorded_on_every_task_without_a_session(assigned):
    client, operator, group = assigned
    app.dependency_overrides[moscow_now] = lambda: NOW
    try:
        started = action(client, operator, group, "downtime/start", reason="no_material", comment="Нет провода")
        assert started.status_code == 200, started.text
        group = started.json()["group"]
        assert group["session"] is None
        items, sessions = _open(group)
        assert sessions == 0
        assert {str(item.task_id) for item in items} == {row["task_id"] for row in group["rows"]}
        assert all(item.reason.value == "no_material" and item.comment == "Нет провода" and item.operator_id == operator
                   and item.task_number == group["number"] for item in items)
        # Второй простой поверх открытого — отказ, ничего не пишется.
        again = action(client, operator, group, "downtime/start", reason="other", comment="ещё")
        assert again.status_code == 422, again.text
        assert len(_open(group)[0]) == len(items)
        app.dependency_overrides[moscow_now] = lambda: NOW + timedelta(minutes=5)
        stopped = action(client, operator, group, "downtime/stop")
        assert stopped.status_code == 200, stopped.text
        assert _open(group) == ([], 0)
        assert action(client, operator, stopped.json()["group"], "downtime/stop").status_code == 422
    finally:
        app.dependency_overrides.pop(moscow_now, None)


def test_start_ends_the_downtime_before_start(assigned):
    client, operator, group = assigned
    started = action(client, operator, group, "downtime/start", reason="no_material")
    assert started.status_code == 200, started.text
    group = started.json()["group"]
    running = action(client, operator, group, "start")
    assert running.status_code == 200, running.text
    assert _open(group)[0] == []
    assert running.json()["group"]["session"]["status"] == "В работе"


def test_downtime_before_start_replays_by_key_and_keeps_submit_closed(assigned):
    client, operator, group = assigned
    key = str(uuid4())
    first = action(client, operator, group, "downtime/start", key=key, reason="no_material")
    second = action(client, operator, group, "downtime/start", key=key, reason="no_material")
    assert first.status_code == second.status_code == 200
    assert len(_open(group)[0]) == len(group["rows"])
    # Сдать без «Начать» нельзя и во время простоя.
    assert action(client, operator, first.json()["group"], "submit", rows=quantities(group)).status_code == 422


def test_group_hand_in_returns_the_box_code_and_quantity(assigned):
    client, operator, group = assigned
    group = action(client, operator, group, "start").json()["group"]
    response = action(client, operator, group, "submit", rows=quantities(group))
    assert response.status_code == 200, response.text
    outputs = response.json()["outputs"]
    assert len(outputs) == 2
    assert [output["quantity"] for output in outputs] == ["3", "7"]
    assert all(output["box_number"] and "box_code" in output and output["item"] for output in outputs)
