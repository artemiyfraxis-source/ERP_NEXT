"""Факты исполнения (обход 08.12, полоса PB-2a): простой кончается, когда начинается работа (операция, группа резки,
прогон станка); «Уже сделано» после смены не ставит остаток вне смены; отмена задания — замок до чтения и отказ при
начатой работе."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import select

from app.main import app
from app.modules.production.downtime_infrastructure import ProductionDowntimeRow
from app.modules.production.infrastructure import ProductionWorkSessionRow
from app.shared.clock import MOSCOW, moscow_now
from app.shared.persistence import AuditEventRow
from tests.production.test_api import MASTER_ID, _as, launch_from_card, production_api  # noqa: F401 — фикстура
from tests.production.test_board_handover import spied
from tests.production.test_cutting_execution import action, assigned  # noqa: F401 — фикстура группы резки


def own_downtime(sessions_or_factory, operator_id, *, project="591K.3") -> UUID:
    """Открытый простой сотрудника «Оборудование» (без задания — как отметка на чужой карточке давно закрытой работы)."""
    downtime_id = uuid4()
    with sessions_or_factory() as uow:
        session = getattr(uow, "session", uow)
        session.add(ProductionDowntimeRow(
            id=downtime_id, task_id=None, operation_id=None, operator_id=operator_id, operator_name="Оператор",
            reason="equipment", comment="", started_at=datetime(2026, 9, 22, 8, 0), started_by_id=operator_id,
            started_by_name="Оператор", project=project, task_number="ПЗ-0099", item="КБ9", stage="Монтаж",
        ))
        (uow.commit if hasattr(uow, "commit") else session.commit)()
    return downtime_id


def ended(sessions_or_factory, downtime_id):
    with sessions_or_factory() as uow:
        session = getattr(uow, "session", uow)
        row = session.get(ProductionDowntimeRow, downtime_id)
        return row.ended_at, row.ended_by_name


def _as_master():
    _as(MASTER_ID, "Мастер", {"foreman"}, {"production": "edit", "myops": "edit"})


def _as_operator(operator_id):
    _as(operator_id, "Оператор", {"operator"}, {"myops": "edit"})


def _tasks(client) -> dict:
    return {item["id"]: item for item in client.get("/api/production/tasks").json()["tasks"]}


def _chain(client, operator_id, key, quantity=5, stages=("Нарезка", "Сборка", "Маркировка")) -> dict:
    """Задание-цепочка из карты, все этапы — на монтажника."""
    _as_master()
    launched = launch_from_card(client, key, "591K.3", key, quantity, [("", stage, 60, 0) for stage in stages])
    assert launched.status_code == 200, launched.text
    task = launched.json()["task"]
    for index in range(len(task["operations"])):
        operation = task["operations"][index]
        assigned = client.post(
            f"/api/production/tasks/{task['id']}/operations/{operation['id']}/assign",
            json={"version": task["version"], "operator_ids": [str(operator_id)]},
        )
        assert assigned.status_code == 200, assigned.text
        task = _tasks(client)[task["id"]]
    return task


# --- простой и работа не идут одновременно (myops2:F4) ----------------------------------------------------------------


def test_starting_work_ends_the_fitters_own_downtime_but_not_the_masters_or_a_whole_task_stop(production_api):  # noqa: F811
    client, operator_id = production_api
    stopped = _chain(client, operator_id, "dt-a", stages=("Монтаж",))
    working = _chain(client, operator_id, "dt-b", stages=("Опрессовка",))
    masters = _chain(client, operator_id, "dt-c", stages=("Резка",))
    _as_master()
    whole = client.post("/api/production/downtime", json={"task_id": working["id"], "reason": "no_material", "whole_task": True})
    own_master = client.post("/api/production/downtime", json={"task_id": masters["id"], "reason": "other", "comment": "совещание"})
    assert whole.status_code == 200 and own_master.status_code == 200, (whole.text, own_master.text)
    _as_operator(operator_id)
    mine = client.post("/api/production/downtime", json={
        "task_id": stopped["id"], "operation_id": stopped["operations"][0]["id"], "reason": "equipment"})
    assert mine.status_code == 200, mine.text
    app.dependency_overrides[moscow_now] = lambda: datetime(2026, 9, 22, 10, 30)

    started = client.post(
        f"/api/production/tasks/{working['id']}/operations/{working['operations'][0]['id']}/work/start", json={})

    assert started.status_code == 200, started.text
    assert started.json()["warnings"] == [
        "Простой «Оборудование» (591K.3 · dt-a · Монтаж) закончен: начата работа.",
        f"Задание {working['number']} отмечено простоем целиком («Нет материала») — закончить его может мастер.",
    ]
    still_open = {item["id"]: item for item in client.get("/api/production/downtime/open").json()["downtimes"]}
    assert set(still_open) == {whole.json()["downtime"]["id"], own_master.json()["downtime"]["id"]}
    with app.state.production_uow_factory() as uow:
        from app.modules.production.downtime_infrastructure import SqlAlchemyDowntimeRepository
        ended = SqlAlchemyDowntimeRepository(uow.session).get(UUID(mine.json()["downtime"]["id"]))
        event = uow.session.scalars(select(AuditEventRow).where(
            AuditEventRow.event_type == "production.downtime_ended")).one().details
    assert (ended.ended_at.replace(tzinfo=None), ended.ended_by_name) == (datetime(2026, 9, 22, 10, 30), "Оператор")
    assert event["ended_by_work"] == working["id"]


def test_starting_a_cutting_group_ends_the_fitters_own_downtime(assigned):  # noqa: F811
    client, operator, group = assigned
    downtime_id = own_downtime(app.state.production_uow_factory, operator)

    started = action(client, operator, group, "start")

    assert started.status_code == 200, started.text
    assert started.json()["warnings"] == ["Простой «Оборудование» (591K.3 · КБ9 · Монтаж) закончен: начата работа."]
    assert ended(app.state.production_uow_factory, downtime_id)[0] is not None


# --- «Уже сделано» после смены (production1:F07, production2:PROD-22) ------------------------------------------------


def test_made_pieces_entered_after_the_shift_keep_the_rest_of_a_future_share_in_its_window(production_api):  # noqa: F811
    client, operator_id = production_api
    at = lambda day, hour, minute=0: datetime(2026, 9, day, hour, minute, tzinfo=MOSCOW)  # noqa: E731
    app.dependency_overrides[moscow_now] = lambda: at(22, 9)
    task = launch_from_card(client, "after-shift", "591K.3", "КБ1", 10, [("", "Монтаж", 360, 0)]).json()["task"]
    operation = task["operations"][0]
    shared = client.post(f"/api/production/tasks/{task['id']}/operations/{operation['id']}/share", json={
        "version": task["version"], "operator_id": str(operator_id), "quantity": None,
        "requested_start": "2026-09-23T12:00:00+03:00",
    })
    assert shared.status_code == 200, shared.text
    planned = _tasks(client)[task["id"]]["operations"][0]["shares"][0]
    app.dependency_overrides[moscow_now] = lambda: at(22, 18, 30)  # смена кончилась

    made = client.post(f"/api/production/tasks/{task['id']}/operations/{operation['id']}/manual-output",
                       json={"good_quantity": 3, "operator_id": str(operator_id)})

    assert made.status_code == 200, made.text
    share = _tasks(client)[task["id"]]["operations"][0]["shares"][0]
    # Остаток 7 из 10 — в своём окне с 23.09 12:00 (короче прежнего), а не «с 18:30» вне смены поверх другой работы.
    assert share["planned_start"][:16] == planned["planned_start"][:16] == "2026-09-23T12:00"
    assert "2026-09-23T12:00" < share["planned_finish"][:16] < planned["planned_finish"][:16], (planned, share)


# --- отмена задания: замок до чтения (ревью #1284) --------------------------------------------------------------------


def _cancel(client, task):
    return client.post(f"/api/production/tasks/{task['id']}/cancel", json={"version": task["version"], "cancelled": True})


def _session_row(task, operator_id):
    return ProductionWorkSessionRow(
        id=uuid4(), task_id=UUID(task["id"]), operation_id=UUID(task["operations"][0]["id"]), operator_id=operator_id,
        started_at=datetime(2026, 9, 22, 8, 59), status="В работе", pause_started_at=None, pause_seconds=0,
    )


def test_cancel_takes_the_task_lock_before_it_reads_the_task(production_api):  # noqa: F811
    client, operator_id = production_api
    task = _chain(client, operator_id, "cancel-lock", stages=("Монтаж",))
    factory, calls = spied(app.state.production_uow_factory().session_factory)
    app.state.production_uow_factory = factory

    cancelled = _cancel(client, task)

    assert cancelled.status_code == 200, cancelled.text
    assert calls[0] == "lock" and calls.index("lock") < calls.index("get") < calls.index("add"), calls


def test_a_task_with_started_work_is_not_cancelled_until_the_work_is_closed(production_api):  # noqa: F811
    client, operator_id = production_api
    task = _chain(client, operator_id, "cancel-open", stages=("Монтаж",))
    _as_operator(operator_id)
    started = client.post(
        f"/api/production/tasks/{task['id']}/operations/{task['operations'][0]['id']}/work/start", json={})
    assert started.status_code == 200, started.text
    _as_master()
    current = _tasks(client)[task["id"]]

    refused = _cancel(client, current)

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == "Сначала завершите или отмените начатую работу: Оператор — этап 1"
    _as_operator(operator_id)
    cancelled_work = client.post(f"/api/production/work/{started.json()['session']['id']}/cancel")
    assert cancelled_work.status_code == 200, cancelled_work.text
    _as_master()
    assert _cancel(client, _tasks(client)[task["id"]]).status_code == 200


def test_work_started_while_the_cancel_waited_for_the_lock_refuses_it(production_api):  # noqa: F811
    """Гонка: «Начать» монтажника закоммитило работу, пока отмена ждала замок, — версию задания оно может и не сдвинуть
    (у доли без плана или уже взятой `record_fact` задание не пишет). Проверка идёт после замка и видит работу: 409,
    задание «Запущено» (раньше отмена читала до замка и проходила мимо живой работы)."""
    client, operator_id = production_api
    task = _chain(client, operator_id, "cancel-race", stages=("Монтаж",))

    def operator_starts(uow):
        uow.session.add(_session_row(task, operator_id))
        uow.session.flush()

    factory, _ = spied(app.state.production_uow_factory().session_factory, on_lock=operator_starts)
    app.state.production_uow_factory = factory

    refused = _cancel(client, task)

    assert refused.status_code == 409, refused.text
    assert "Сначала завершите или отмените начатую работу" in refused.json()["detail"]
    after = _tasks(client)[task["id"]]
    assert (after["status"], after["version"]) == ("Запущено", task["version"])


def test_cancel_inside_another_transaction_refuses_a_task_with_started_work(production_api):  # noqa: F811
    """`cancel_task_in` (каскад этапов КБ, снятие последнего исполнителя) — тот же отказ, что у «Отменить»."""
    import pytest

    from app.modules.production.application import cancel_task_in
    from app.modules.production.resource_claims import ResourceConflict
    from tests.factories import Actor

    client, operator_id = production_api
    task = _chain(client, operator_id, "cancel-in", stages=("Монтаж",))
    _as_operator(operator_id)
    started = client.post(
        f"/api/production/tasks/{task['id']}/operations/{task['operations'][0]['id']}/work/start", json={})
    assert started.status_code == 200, started.text
    master = Actor(name="Мастер", department="Производство")

    with app.state.production_uow_factory() as uow:
        uow.production.lock(UUID(task["id"]))
        with pytest.raises(ResourceConflict, match="^Сначала завершите или отмените начатую работу: Оператор — этап 1$"):
            cancel_task_in(uow.production.get(UUID(task["id"])), master, datetime(2026, 9, 22, 9, 0), uow)
    _as_master()
    assert _tasks(client)[task["id"]]["status"] == "Запущено"


def test_a_scoped_start_ends_only_the_downtime_on_its_own_operations(production_api):  # noqa: F811
    """`within` (прогон станка): кончается простой исполнителя на этих операциях; его простой на другом задании —
    остаётся."""
    from app.modules.production.execution import end_own_downtime
    from tests.factories import Actor

    client, operator_id = production_api
    mine = _chain(client, operator_id, "scope-a", stages=("Резка",))
    other = _chain(client, operator_id, "scope-b", stages=("Монтаж",))
    _as_operator(operator_id)
    here = client.post("/api/production/downtime", json={
        "task_id": mine["id"], "operation_id": mine["operations"][0]["id"], "reason": "equipment"})
    there = client.post("/api/production/downtime", json={
        "task_id": other["id"], "operation_id": other["operations"][0]["id"], "reason": "no_material"})
    assert here.status_code == 200 and there.status_code == 200, (here.text, there.text)
    fitter = Actor(id=operator_id, name="Оператор", department="Производство")

    with app.state.production_uow_factory() as uow:
        notes = end_own_downtime(uow, fitter, fitter, datetime(2026, 9, 22, 10, 0), started="прогон станка ОБ.019",
                                 within=(frozenset({UUID(mine["id"])}), frozenset({UUID(mine["operations"][0]["id"])})))
        uow.commit()

    assert notes == ["Простой «Оборудование» (591K.3 · scope-a · Резка) закончен: начата работа."]
    still_open = {item["id"] for item in client.get("/api/production/downtime/open").json()["downtimes"]}
    assert still_open == {there.json()["downtime"]["id"]}
