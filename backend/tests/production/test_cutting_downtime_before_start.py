"""Простой группы резки до «Начать» (walk 17.12, MYOPS-14): один простой на группу, сессию не создаёт."""

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.main import app
from app.modules.production.downtime import Downtime, DowntimeConflict
from app.modules.production.downtime_infrastructure import SqlAlchemyDowntimeRepository
from app.modules.production.infrastructure import ProductionWorkSessionRow
from app.shared.clock import moscow_now
from app.shared.persistence import AuditEventRow
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_cutting_execution import action, assigned, quantities  # noqa: F401
from tests.production.test_cutting_groups import NOW


def _open():
    with app.state.production_uow_factory() as uow:
        items = [item for item in SqlAlchemyDowntimeRepository(uow.session).open_all() if item.equipment_id is None]
        sessions = uow.session.scalar(select(func.count()).select_from(ProductionWorkSessionRow))
    return items, sessions


def _events():
    with app.state.production_uow_factory() as uow:
        return [row.event_type for row in uow.session.scalars(select(AuditEventRow))
                if row.event_type.startswith("production.downtime")]


def _at(minutes):
    app.dependency_overrides[moscow_now] = lambda: NOW + timedelta(minutes=minutes)


@pytest.mark.usefixtures("stats_from_start")
def test_one_downtime_for_the_whole_group_without_a_session(assigned):
    client, operator, group = assigned
    assert len(group["rows"]) == 2
    _at(0)
    try:
        started = action(client, operator, group, "downtime/start", reason="no_material", comment="Нет провода")
        assert started.status_code == 200, started.text
        group = started.json()["group"]
        assert group["session"] is None
        items, sessions = _open()
        assert sessions == 0
        # One row (not one per КБ): on the first КБ not handed in, marked as the group's.
        assert len(items) == 1
        item = items[0]
        assert (str(item.task_id), str(item.operation_id)) == (group["rows"][0]["task_id"], group["rows"][0]["operation_id"])
        assert (item.item, item.task_number, item.operator_id, item.reason.value, item.comment) == (
            "Группа резки", group["number"], operator, "no_material", "Нет провода")
        assert _events() == ["production.downtime_started"]
        again = action(client, operator, group, "downtime/start", reason="other", comment="ещё")
        assert again.status_code == 422 and "уже открыт" in again.text
        _at(60)
        stopped = action(client, operator, group, "downtime/stop")
        assert stopped.status_code == 200, stopped.text
        assert _open() == ([], 0)
        assert _events() == ["production.downtime_started", "production.downtime_ended"]
        assert action(client, operator, stopped.json()["group"], "downtime/stop").status_code == 422
        # The report counts one case of one hour for the person — not one per КБ of the group.
        report = client.get("/api/production/downtime/report",
                            params={"date_from": "2026-09-22", "date_to": "2026-09-22", "by": "operator"}).json()
        person = next(row for row in report["rows"] if row["key"] == str(operator))
        assert (person["count"], person["seconds"]) == (1, 3600)
    finally:
        app.dependency_overrides.pop(moscow_now, None)


def test_start_ends_the_downtime_before_start(assigned):
    client, operator, group = assigned
    started = action(client, operator, group, "downtime/start", reason="no_material")
    assert started.status_code == 200, started.text
    running = action(client, operator, started.json()["group"], "start")
    assert running.status_code == 200, running.text
    assert _open()[0] == []
    assert running.json()["group"]["session"]["status"] == "В работе"


def test_stop_from_the_shop_downtime_screens(assigned):
    client, operator, group = assigned
    group = action(client, operator, group, "downtime/start", reason="equipment").json()["group"]
    item = _open()[0][0]
    stopped = client.post(f"/api/production/downtime/{item.id}/stop", params={"on_behalf_of": str(operator)})
    assert stopped.status_code == 200, stopped.text
    assert _open()[0] == []
    assert action(client, operator, group, "downtime/stop").status_code == 422


def test_group_stop_finds_its_downtime_after_the_kb_left_the_group(assigned):
    client, operator, group = assigned
    group = action(client, operator, group, "downtime/start", reason="no_material").json()["group"]
    item = _open()[0][0]
    assert str(item.task_id) == group["rows"][0]["task_id"]
    split = client.post(f"/api/production/cutting-groups/{group['id']}/split",
                        json={"version": group["version"], "member_ids": [group["rows"][0]["id"]]})
    assert split.status_code == 200, split.text
    stopped = action(client, operator, split.json()["group"], "downtime/stop")
    assert stopped.status_code == 200, stopped.text
    assert _open()[0] == []


def test_another_downtime_on_a_member_task_names_its_holder_and_does_not_block_the_rest(assigned):
    client, operator, group = assigned
    whole = lambda task_id: client.post("/api/production/downtime", json={"task_id": task_id, "reason": "no_drawing", "whole_task": True})
    assert whole(group["rows"][0]["task_id"]).status_code == 200
    # The first КБ is held by the master's whole-task downtime: the group downtime goes to the next КБ.
    started = action(client, operator, group, "downtime/start", reason="no_material")
    assert started.status_code == 200, started.text
    mine = [item for item in _open()[0] if item.operator_id == operator]
    assert len(mine) == 1 and str(mine[0].task_id) == group["rows"][1]["task_id"]
    group = action(client, operator, started.json()["group"], "downtime/stop").json()["group"]
    # Every КБ held: refused, saying whose downtime it is and who ends it.
    assert whole(group["rows"][1]["task_id"]).status_code == 200
    refused = action(client, operator, group, "downtime/start", reason="no_material")
    assert refused.status_code == 422
    assert "мастер отметил простой всего задания" in refused.json()["detail"]
    assert "закончит мастер" in refused.json()["detail"]


def test_downtime_closed_by_another_tap_at_the_same_moment_is_409(assigned, monkeypatch):
    client, operator, group = assigned
    group = action(client, operator, group, "downtime/start", reason="no_material").json()["group"]

    def closed_elsewhere(self, at, by_id, by_name):
        raise DowntimeConflict("Простой уже закончен")
    monkeypatch.setattr(Downtime, "close", closed_elsewhere)
    response = action(client, operator, group, "downtime/stop")
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "Простой уже закончен"


def test_downtime_before_start_replays_by_key_and_keeps_submit_closed(assigned):
    client, operator, group = assigned
    key = str(uuid4())
    first = action(client, operator, group, "downtime/start", key=key, reason="no_material")
    second = action(client, operator, group, "downtime/start", key=key, reason="no_material")
    assert first.status_code == second.status_code == 200
    assert len(_open()[0]) == 1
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
