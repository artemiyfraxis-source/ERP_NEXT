"""Этап после этапа с браком, доработка обратно, целые штуки, закрытие с недостачей (обход 08.12, полоса PB-2a, часть B).

Примеры плана: цепочка 97 + 3 брака (этап дальше «выполнена» на 97, задание закрывается с подтверждённой недостачей 3,
«сделано» КБ — 97), доработка 2 из 3 обратно, резка кормит X1 и X2 (брак X2 не уменьшает X1), доли комплекта по трети
(10 из 10 — «выполнена»), отказ без подтверждения со списком нерешённого брака, устаревшая форма."""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest

from app.main import app
from app.modules.production.application import LaunchProductionCommand, launch_production
from app.modules.production.domain import (
    FinishBasis, OperationFlow, ProductionOperation, ProductionTask, ProductionValidationError, link_inputs, reachable_units,
)
from app.modules.production.execution import operation_quantity
from app.workflows.finished_goods import read_delivered
from app.workflows.production_plan import _made_runs
from tests.factories import Actor
from tests.production.test_api import production_api  # noqa: F401 — фикстура
from tests.production.test_walk_execution_facts import _as_master, _as_operator, _chain, _tasks

NOW = datetime(2026, 9, 22, 9, 0)


def _listed(client) -> dict:
    """Список заданий глазами мастера (монтажнику «Ресурсное планирование» не открыто)."""
    _as_master()
    return _tasks(client)


def _op(task: dict, position: int) -> dict:
    return next(item for item in task["operations"] if item["position"] == position)


def _work(client, operator_id, task: dict, position: int, good, defect=0, boxes=()) -> dict:
    """Монтажник начинает этап с коробками входов и сдаёт годные + брак; ответ сдачи."""
    _as_operator(operator_id)
    operation = _op(task, position)
    started = client.post(f"/api/production/tasks/{task['id']}/operations/{operation['id']}/work/start",
                          json={"inputs": list(boxes)})
    assert started.status_code == 200, started.text
    submitted = client.post(f"/api/production/work/{started.json()['session']['id']}/submit", json={
        "good_quantity": str(good), "defect_quantity": str(defect),
        **({"defect_character": "Обрыв", "defect_description": "обрыв жилы"} if defect else {}),
    })
    assert submitted.status_code == 200, submitted.text
    return submitted.json()


def _done(client, task: dict, **extra):
    _as_master()
    return client.post(f"/api/production/tasks/{task['id']}/status", json={"version": task["version"], "done": True, **extra})


# --- цепочка 97 + 3 (myops-01): этап дальше выполняется на 97, задание закрывается с недостачей ----------------------


def test_stage_after_a_defect_stage_finishes_on_what_it_can_get_and_the_task_closes_with_a_confirmed_shortfall(
        production_api):  # noqa: F811
    client, operator_id = production_api
    task = _chain(client, operator_id, "short-97", quantity=100, stages=("Резка", "Монтаж", "Опрессовка"))
    first = _work(client, operator_id, task, 1, 97, 3)
    defect_number = first["defect"]["number"]
    _as_operator(operator_id)
    card = next(item["operations"][0] for item in client.get("/api/production/my").json()["tasks"]
                if item["operations"][0]["position"] == 3)
    # Этап 3 ждёт этап 2: нужное входа — его достижимое 97, а не тираж 100; потеря названа.
    assert card["readiness"]["need"] == "97"
    assert card["readiness"]["losses"] == "3 шт ушли в брак на этапе 1 — решает мастер"
    assert card["readiness"]["text"].endswith("сдано 0 из 97 · 3 шт ушли в брак на этапе 1 — решает мастер")
    assert (card["reachable_quantity"], card["lost"], card["remaining"]) == ("97", "3", "97")
    _work(client, operator_id, task, 2, 60, boxes=[first["box"]["number"]])

    _work(client, operator_id, task, 2, 37, boxes=[first["box"]["number"]])
    stage2 = _op(_listed(client)[task["id"]], 2)
    assert (stage2["state"], stage2["reachable_quantity"], stage2["lost"]) == ("выполнена", "97", "3")
    _work(client, operator_id, task, 3, 97, boxes=[item["number"] for item in _boxes(client, task, 2)])
    listed = _listed(client)[task["id"]]
    assert [(item["state"], item["reachable_quantity"]) for item in listed["operations"]] == [
        ("выполнена", "100"), ("выполнена", "97"), ("выполнена", "97")]

    refused = _done(client, listed)
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"] == (
        f"Задание {listed['number']}: закрыть с недостачей 3 шт: брак не решён по {defect_number}")
    stale = _done(client, listed, confirm_short=2)
    assert stale.status_code == 409 and "недостача теперь 3 шт" in stale.json()["detail"]

    closed = _done(client, listed, confirm_short=3)
    assert closed.status_code == 200, closed.text
    assert (closed.json()["task"]["status"], closed.json()["task"]["finished_short"]) == ("Выполнено", 3)
    with app.state.production_uow_factory() as uow:
        stored = uow.production.get(UUID(task["id"]))
        kb = next(iter(read_delivered(uow, [stored]).values()))
    # «Из производства» / план: сдано 97 из 100, КБ не «Готово».
    assert (kb.delivered, kb.tasks[0].short) == (Decimal(97), 3)
    assert _made_runs((stored,), (), frozenset(), {}) == set()

    reopened = client.post(f"/api/production/tasks/{task['id']}/status",
                           json={"version": closed.json()["task"]["version"], "done": False})
    assert reopened.status_code == 200 and reopened.json()["task"]["finished_short"] == 0


def _boxes(client, task: dict, position: int) -> list[dict]:
    with app.state.production_uow_factory() as uow:
        return [{"number": box.number, "available": box.available}
                for box in uow.boxes.list(task_id=UUID(task["id"]), limit=1000)
                if box.operation_position == position and box.available > 0]


def test_a_task_without_shortfall_closes_without_confirmation_and_nothing_made_cannot_close(production_api):  # noqa: F811
    client, operator_id = production_api
    task = _chain(client, operator_id, "full-5", quantity=5, stages=("Монтаж",))
    nothing = _done(client, _listed(client)[task["id"]], confirm_short=5)
    assert nothing.status_code == 422 and "не сдал ни одной годной" in nothing.json()["detail"]
    _work(client, operator_id, task, 1, 5)
    closed = _done(client, _listed(client)[task["id"]])
    assert closed.status_code == 200 and closed.json()["task"]["finished_short"] == 0


def test_closing_short_refuses_while_work_is_started(production_api):  # noqa: F811
    client, operator_id = production_api
    task = _chain(client, operator_id, "short-open", quantity=5, stages=("Монтаж",))
    _work(client, operator_id, task, 1, 3)
    _as_operator(operator_id)
    started = client.post(f"/api/production/tasks/{task['id']}/operations/{task['operations'][0]['id']}/work/start", json={})
    assert started.status_code == 200, started.text
    refused = _done(client, _listed(client)[task["id"]], confirm_short=2)
    assert refused.status_code == 409 and "начатую работу" in refused.json()["detail"]


# --- доработка обратно ------------------------------------------------------------------------------------------------


def _decide(client, defect: dict, disposition="Доработка") -> dict:
    _as_master()
    decided = client.post(f"/api/production/defects/{defect['id']}/decide", json={
        "version": defect["version"], "disposition": disposition, "act_reference": "Акт 1"})
    assert decided.status_code == 200, decided.text
    return decided.json()["defect"]


def test_rework_comes_back_as_good_of_the_same_stage_up_to_the_defect_and_never_over_the_run(production_api):  # noqa: F811
    client, operator_id = production_api
    task = _chain(client, operator_id, "rework-97", quantity=100, stages=("Резка", "Монтаж"))
    first = _work(client, operator_id, task, 1, 97, 3)
    defect = first["defect"]
    _as_master()
    undecided = client.post(f"/api/production/defects/{defect['id']}/rework", json={"version": defect["version"], "quantity": 1})
    assert undecided.status_code == 422 and "нет решения «Доработка»" in undecided.json()["detail"]
    defect = _decide(client, defect)

    _as_operator(operator_id)
    half = client.post(f"/api/production/defects/{defect['id']}/rework", json={"version": defect["version"], "quantity": "1.5"})
    assert half.status_code == 422 and half.json()["detail"] == "Годные и брак — целое число штук"
    back = client.post(f"/api/production/defects/{defect['id']}/rework", json={"version": defect["version"], "quantity": 2})
    assert back.status_code == 200, back.text
    # Вторая сдача по той же загрузке формы (двойное нажатие, напарник) — устаревшая версия.
    again = client.post(f"/api/production/defects/{defect['id']}/rework", json={"version": defect["version"], "quantity": 1})
    assert again.status_code == 409, again.text
    fresh = back.json()["defect"]
    over = client.post(f"/api/production/defects/{defect['id']}/rework", json={"version": fresh["version"], "quantity": 2})
    assert over.status_code == 422 and over.json()["detail"] == f"По браку {defect['number']} доработать можно ещё 1 шт из 3 — 2 шт больше"

    stage1 = _op(_listed(client)[task["id"]], 1)
    assert stage1["fact"] == {"good": "99", "defect": "3", "processed": "100", "reworked": "2"}
    assert stage1["defects"][0]["reworked"] == "2" and stage1["defects"][0]["rework_left"] == "1"
    assert stage1["state"] == "выполнена"
    # Тираж этапа не превысить: сдано 100 из 100 вместе с доработанными.
    _as_operator(operator_id)
    started = client.post(f"/api/production/tasks/{task['id']}/operations/{stage1['id']}/work/start", json={})
    more = client.post(f"/api/production/work/{started.json()['session']['id']}/submit", json={"good_quantity": "1"})
    assert more.status_code == 422 and "Больше, чем в задании" in more.json()["detail"]
    client.post(f"/api/production/work/{started.json()['session']['id']}/cancel")

    boxes = [item["number"] for item in _boxes(client, task, 1)]
    _work(client, operator_id, task, 2, 99, boxes=boxes)
    listed = _listed(client)[task["id"]]
    assert (_op(listed, 2)["state"], _op(listed, 2)["reachable_quantity"]) == ("выполнена", "99")
    closed = _done(client, listed, confirm_short=1)
    assert closed.status_code == 200 and closed.json()["task"]["finished_short"] == 1


def test_a_master_hands_in_rework_for_the_fitter_and_a_scrapped_defect_cannot_come_back(production_api):  # noqa: F811
    client, operator_id = production_api
    task = _chain(client, operator_id, "rework-master", quantity=10, stages=("Монтаж",))
    first = _work(client, operator_id, task, 1, 8, 2)
    defect = _decide(client, first["defect"])
    back = client.post(f"/api/production/defects/{defect['id']}/rework",
                       json={"version": defect["version"], "quantity": 2, "operator_id": str(operator_id)})
    assert back.status_code == 200, back.text
    assert back.json()["output"]["rework_of_defect_id"] == defect["id"]
    assert back.json()["box"]["quantity"] == "2"

    other = _chain(client, operator_id, "rework-scrap", quantity=10, stages=("Монтаж",))
    scrapped = _decide(client, _work(client, operator_id, other, 1, 9, 1)["defect"], "Списание")
    refused = client.post(f"/api/production/defects/{scrapped['id']}/rework", json={"version": scrapped["version"], "quantity": 1})
    assert refused.status_code == 422, refused.text


# --- резка кормит X1 и X2: потеря по потребителю ------------------------------------------------------------------------


def _branch_task(client, operator_id, quantity=10) -> dict:
    """Резка (1) → X1 (2) и X2 (3) по 1 на изделие → сборка (4). Все этапы — на монтажника."""
    def op(position, stage):
        return ProductionOperation.create(position=position, code=f"OP-{position}", stage=stage, description="",
                                          seconds_per_unit=Decimal(10), setup_seconds=Decimal(0), quantity=quantity)
    operations = link_inputs((op(1, "Резка"), op(2, "X1"), op(3, "X2"), op(4, "Сборка")), {
        2: ((1, Decimal(1)),), 3: ((1, Decimal(1)),), 4: ((2, Decimal(1)), (3, Decimal(1))),
    })
    created = launch_production(LaunchProductionCommand(
        idempotency_key=f"branch-{uuid4()}", project="708К.2", item="КБ1", name="Кабель", quantity=quantity,
        fulfillment_request_id=None, deadline=date(2026, 10, 20), operations=operations,
        actor=Actor(name="Мастер", department="Производство"), now=NOW,
    ), app.state.production_uow_factory())
    task = _listed(client)[str(created.id)]
    for operation in task["operations"]:
        assigned = client.post(f"/api/production/tasks/{task['id']}/operations/{operation['id']}/assign",
                               json={"version": task["version"], "operator_ids": [str(operator_id)]})
        assert assigned.status_code == 200, assigned.text
        task = assigned.json()["task"]
    return task


def test_cut_feeding_two_branches_loses_only_on_the_branch_that_did_not_get_pieces(production_api):  # noqa: F811
    client, operator_id = production_api
    _as_master()
    task = _branch_task(client, operator_id)
    assert _op(task, 1)["required_quantity"] == "20"
    cut = _work(client, operator_id, task, 1, 18, 2)
    x1 = _work(client, operator_id, task, 2, 10, boxes=[cut["box"]["number"]])
    x2 = _work(client, operator_id, task, 3, 8, boxes=[cut["box"]["number"]])
    listed = _listed(client)[task["id"]]
    assert [(item["position"], item["state"], item["reachable_quantity"], item["lost"]) for item in listed["operations"]] == [
        (1, "выполнена", "20", "0"), (2, "выполнена", "10", "0"), (3, "выполнена", "8", "2"), (4, "не начата", "8", "2")]
    _work(client, operator_id, task, 4, 8, boxes=[x1["box"]["number"], x2["box"]["number"]])
    listed = _listed(client)[task["id"]]
    assert _op(listed, 4)["state"] == "выполнена"
    closed = _done(client, listed, confirm_short=2)
    assert closed.status_code == 200 and closed.json()["task"]["finished_short"] == 2


# --- чистая арифметика: достижимое по рёбрам расхода, доли комплекта -----------------------------------------------------


def _task(operations, quantity=10) -> ProductionTask:
    return ProductionTask.create(
        number="ПЗ-0001", source_idempotency_key="k", source_fingerprint="f", project="708К.2", item="КБ1", name="",
        quantity=quantity, fulfillment_request_id=None, deadline=None, launched_by="Мастер", operations=operations,
        created_at=NOW,
    )


def _ops(count: int) -> tuple[ProductionOperation, ...]:
    return tuple(ProductionOperation.create(position=position, code=f"OP-{position}", stage=f"Этап {position}", description="",
                                            seconds_per_unit=Decimal(1), setup_seconds=Decimal(0), quantity=10)
                 for position in range(1, count + 1))


def test_reachable_per_consumer_uses_what_each_took_plus_what_is_left_in_the_source_boxes():
    cut, x1, x2, final = _ops(4)
    task = _task(link_inputs((cut, x1, x2, final), {2: ((1, Decimal(1)),), 3: ((1, Decimal(1)),), 4: ((2, 1), (3, 1))}))
    cut, x1, x2, final = task.operations
    flows = {cut.id: OperationFlow(good=Decimal(18), processed=Decimal(20), available=Decimal(3))}
    reach = reachable_units(task, flows, {(cut.id, x1.id): Decimal(10), (cut.id, x2.id): Decimal(5)})
    # X2 взял 5 и ещё 3 лежат в коробках резки: достижимо 8; X1 — свои 10.
    assert (reach[x1.id], reach[x2.id], reach[final.id]) == (10, 8, 8)
    # Резка ещё не закрыта (сделано 15 из 20) — потерь ниже нет: X2 ждёт.
    open_cut = {cut.id: OperationFlow(good=Decimal(13), processed=Decimal(15), available=Decimal(0))}
    assert reachable_units(task, open_cut, {(cut.id, x1.id): Decimal(10), (cut.id, x2.id): Decimal(3)})[x2.id] == 10


def test_kit_thirds_snap_to_the_whole_run_and_count_as_done():
    kit, a, b, c, final = _ops(5)
    third = Decimal("0.333333")
    task = _task(link_inputs((kit, a, b, c, final), {
        2: ((1, third),), 3: ((1, third),), 4: ((1, third),), 5: ((2, 1), (3, 1), (4, 1)),
    }))
    kit = task.operations[0]
    assert task.operation_units(kit.id) == Decimal("9.99999")
    assert operation_quantity(task, kit) == 10 == task.required_units(kit.id)
    flows = {kit.id: OperationFlow(good=Decimal(10), processed=Decimal(10), available=Decimal(10))}
    assert all(value == 10 for value in reachable_units(task, flows, {}).values())


def test_hand_in_refuses_fractional_pieces(production_api):  # noqa: F811
    client, operator_id = production_api
    task = _chain(client, operator_id, "half", quantity=5, stages=("Монтаж",))
    _as_operator(operator_id)
    started = client.post(f"/api/production/tasks/{task['id']}/operations/{task['operations'][0]['id']}/work/start", json={})
    half = client.post(f"/api/production/work/{started.json()['session']['id']}/submit", json={"good_quantity": "0.5"})
    assert half.status_code == 422 and half.json()["detail"] == "Годные и брак — целое число штук"


def test_complete_needs_the_short_to_cover_what_is_missing():
    task = _task(_ops(1))
    with pytest.raises(ProductionValidationError, match="сдано 7 из 10"):
        task.complete(Decimal(7), Decimal(10), basis=FinishBasis.STAGES, at=NOW, by="Мастер", short=2)
    with pytest.raises(ProductionValidationError, match="недостача"):
        task.complete(Decimal(7), Decimal(10), basis=FinishBasis.DELIVERY, at=NOW, by="Мастер", short=3)
    closed = task.complete(Decimal(7), Decimal(10), basis=FinishBasis.STAGES, at=NOW, by="Мастер", short=3)
    assert (closed.finished_short, closed.reopen().finished_short) == (3, 0)


def _returned(client, box: dict) -> dict:
    """ОТК возвращает коробку монтажнику на исправление."""
    from tests.production.test_api import _as
    _as(uuid4(), "Контролёр", {"qc"}, {"quality": "edit"})
    returned = client.post(f"/api/production/boxes/{box['id']}/return", json={"version": box["version"], "reason": "пересчитать"})
    assert returned.status_code == 200, returned.text
    return returned.json()["box"]


def test_corrections_keep_rework_within_the_defect(production_api):  # noqa: F811
    client, operator_id = production_api
    task = _chain(client, operator_id, "rework-fix", quantity=10, stages=("Монтаж",))
    first = _work(client, operator_id, task, 1, 7, 3)
    defect = _decide(client, first["defect"])
    back = client.post(f"/api/production/defects/{defect['id']}/rework",
                       json={"version": defect["version"], "quantity": 2, "operator_id": str(operator_id)})
    assert back.status_code == 200, back.text

    # Брак исходной сдачи меньше доработанного — нельзя: доработанные штуки стали бы новыми сверх тиража.
    original = _returned(client, first["box"])
    _as_operator(operator_id)
    lowered = client.post(f"/api/production/boxes/{original['id']}/correct", json={
        "version": original["version"], "output_id": first["output_id"], "good_quantity": "9", "defect_quantity": "1",
        "defect_character": "Обрыв", "defect_description": "обрыв жилы"})
    assert lowered.status_code == 422 and "уже сдано после доработки 2 шт" in lowered.json()["detail"]

    # Сдачу после доработки исправляют только годными и не сверх брака; связь с браком остаётся.
    rework_box = _returned(client, back.json()["box"])
    _as_operator(operator_id)
    too_many = client.post(f"/api/production/boxes/{rework_box['id']}/correct", json={
        "version": rework_box["version"], "output_id": back.json()["output"]["id"], "good_quantity": "4"})
    assert too_many.status_code == 422 and "доработать можно 3 шт" in too_many.json()["detail"]
    fixed = client.post(f"/api/production/boxes/{rework_box['id']}/correct", json={
        "version": rework_box["version"], "output_id": back.json()["output"]["id"], "good_quantity": "3"})
    assert fixed.status_code == 200, fixed.text
    assert fixed.json()["output"]["rework_of_defect_id"] == defect["id"]
    stage = _op(_listed(client)[task["id"]], 1)
    assert stage["fact"] == {"good": "10", "defect": "3", "processed": "10", "reworked": "3"}
    assert stage["state"] == "выполнена"
