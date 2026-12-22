"""Этап после этапа с браком, доработка обратно, целые штуки, закрытие с недостачей (обход 08.12, полоса PB-2a, часть B).

Примеры плана: цепочка 97 + 3 брака (этап дальше «выполнена» на 97, задание закрывается с подтверждённой недостачей 3,
«сделано» КБ — 97), доработка 2 из 3 обратно, резка кормит X1 и X2 (брак X2 не уменьшает X1), доли комплекта по трети
(10 из 10 — «выполнена»), отказ без подтверждения со списком нерешённого брака, устаревшая форма."""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest

from app.main import app
from app.modules.production.application import LaunchProductionCommand, SetTaskDoneCommand, launch_production, set_task_done
from app.modules.production.domain import (
    FinishBasis, OperationFlow, ProductionOperation, ProductionTask, ProductionValidationError, link_inputs, reachable_units,
)
from app.modules.production.execution import operation_quantity
from app.modules.production.launchable import kit_stage_key, launched_quantity
from app.modules.production.qc_pieces import BoxJournal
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
    assert _made_runs((stored,), (), frozenset(), {}, BoxJournal()) == set()

    reopened = client.post(f"/api/production/tasks/{task['id']}/status",
                           json={"version": closed.json()["task"]["version"], "done": False})
    assert reopened.status_code == 200 and reopened.json()["task"]["finished_short"] == 0, reopened.text


def _boxes(client, task: dict, position: int) -> list[dict]:
    with app.state.production_uow_factory() as uow:
        return [{"number": box.number, "available": box.available}
                for box in uow.boxes.list(task_id=UUID(task["id"]), limit=1000)
                if box.operation_position == position and box.available > 0]


def test_a_task_without_shortfall_closes_without_confirmation_and_nothing_made_cannot_close(production_api):  # noqa: F811
    client, operator_id = production_api
    task = _chain(client, operator_id, "full-5", quantity=5, stages=("Монтаж",))
    nothing = _done(client, _listed(client)[task["id"]], confirm_short=5)
    assert nothing.status_code == 422 and "сдано 0 из 5 шт" in nothing.json()["detail"]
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


# --- ревью #1344: брак с доработкой не исправляется, тираж этапа не превысить ------------------------------------------


def _stage_good(client, task: dict, position: int = 1) -> Decimal:
    """Годные этапа вместе со сданными после доработки — их не больше тиража этапа."""
    return Decimal(_op(_listed(client)[task["id"]], position)["fact"]["good"])


def _correct(client, operator_id, box: dict, output_id: str, good, defect=0):
    """Исправление коробки — тем, кто её сдавал."""
    _as_operator(operator_id)
    return client.post(f"/api/production/boxes/{box['id']}/correct", json={
        "version": box["version"], "output_id": output_id, "good_quantity": str(good), "defect_quantity": str(defect),
        **({"defect_character": "Обрыв", "defect_description": "обрыв жилы"} if defect else {})})


def _rework(client, defect: dict, quantity, key: str | None = None, **extra):
    return client.post(f"/api/production/defects/{defect['id']}/rework", headers={"Idempotency-Key": key} if key else {},
                       json={"version": defect["version"], "quantity": quantity, **extra})


def _stage_defect(client, task: dict, position: int = 1) -> dict:
    return _op(_listed(client)[task["id"]], position)["defects"][0]


def test_a_defect_with_rework_handed_in_is_not_corrected_and_the_stage_never_exceeds_the_run(production_api):  # noqa: F811
    client, operator_id = production_api
    task = _chain(client, operator_id, "rework-chain", quantity=10, stages=("Монтаж",))
    first = _work(client, operator_id, task, 1, 7, 3)
    defect = _decide(client, first["defect"])
    _as_operator(operator_id)
    back = _rework(client, defect, 2)
    assert back.status_code == 200, back.text
    assert _stage_good(client, task) == 9

    # Брак исходной сдачи — ни вверх (7+3 → 6+4), ни вниз (3 → 2): иначе новая запись брака дала бы доработать заново.
    original = _returned(client, first["box"])
    for good, bad in ((6, 4), (8, 2)):
        refused = _correct(client, operator_id, original, first["output_id"], good, bad)
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"] == (
            f"По браку {defect['number']} уже сдано после доработки 2 шт — брак этой сдачи не изменить: исправьте только"
            " годные, новый брак сдайте отдельной сдачей")
        assert _stage_good(client, task) == 9
    # Годные той же сдачи исправляются: брак и его запись прежние.
    fixed = _correct(client, operator_id, original, first["output_id"], 6, 3)
    assert fixed.status_code == 200, fixed.text
    assert _stage_good(client, task) == 8
    assert _stage_defect(client, task)["id"] == defect["id"]

    # Сначала исправляют сдачу после доработки, потом исходную — в этом порядке всё проходит, тираж не превышен.
    rework_box = _returned(client, back.json()["box"])
    lowered = _correct(client, operator_id, rework_box, back.json()["output"]["id"], 1)
    assert lowered.status_code == 200, lowered.text
    assert _stage_good(client, task) == 7
    again = _returned(client, fixed.json()["box"])
    restored = _correct(client, operator_id, again, fixed.json()["output"]["id"], 7, 3)
    assert restored.status_code == 200, restored.text
    assert _stage_good(client, task) == 8
    still = _returned(client, restored.json()["box"])
    assert _correct(client, operator_id, still, restored.json()["output"]["id"], 6, 4).status_code == 422
    assert _stage_good(client, task) == 8

    # Доработать можно только остаток брака: 3 − 1 = 2, затем этап ровно на тираже.
    _as_operator(operator_id)
    rest = _rework(client, _stage_defect(client, task), 2)
    assert rest.status_code == 200, rest.text
    assert _stage_good(client, task) == 10
    _as_operator(operator_id)
    over = _rework(client, _stage_defect(client, task), 1)
    assert over.status_code == 422 and "доработать можно ещё 0 шт из 3" in over.json()["detail"]
    stage = _op(_listed(client)[task["id"]], 1)
    assert stage["fact"] == {"good": "10", "defect": "3", "processed": "10", "reworked": "3"}
    assert stage["state"] == "выполнена"


def test_a_defect_without_rework_is_corrected_into_a_new_record(production_api):  # noqa: F811
    client, operator_id = production_api
    task = _chain(client, operator_id, "rework-none", quantity=10, stages=("Монтаж",))
    first = _work(client, operator_id, task, 1, 7, 3)
    _decide(client, first["defect"])
    corrected = _correct(client, operator_id, _returned(client, first["box"]), first["output_id"], 6, 4)
    assert corrected.status_code == 200, corrected.text
    fresh = _stage_defect(client, task)
    assert (fresh["quantity"], fresh["disposition"], fresh["rework_left"]) == ("4", None, "0")
    assert fresh["number"] != first["defect"]["number"]


def test_rework_reworked_is_counted_over_the_whole_defect_chain(production_api):  # noqa: F811
    """Доработанное по записи брака, которую заменило исправление, считается и за новую запись (защита по построению:
    обычным путём такой записи не получить — исправление с доработкой отказывает)."""
    from app.modules.production.infrastructure import ProductionDefectRow, ProductionOutputRow

    client, operator_id = production_api
    task = _chain(client, operator_id, "rework-legacy", quantity=10, stages=("Монтаж",))
    first = _work(client, operator_id, task, 1, 7, 3)
    defect = _decide(client, first["defect"])
    _as_operator(operator_id)
    back = _rework(client, defect, 2)
    assert back.status_code == 200, back.text
    # Запись брака заменяется новой в обход правила (как если бы исправление прошло): доработанное по старой — за новую.
    corrected = _correct(client, operator_id, _returned(client, first["box"]), first["output_id"], 6, 3)
    assert corrected.status_code == 200, corrected.text
    with app.state.production_uow_factory() as uow:
        old = uow.session.get(ProductionDefectRow, UUID(defect["id"]))
        assert old.replaced_by_output_id is None  # брак тот же — запись не менялась
        new = ProductionDefectRow(**{column.name: getattr(old, column.name) for column in ProductionDefectRow.__table__.columns})
        new.id, new.number, new.output_id = uuid4(), "Б-ЦЕПЬ", UUID(corrected.json()["output"]["id"])
        old.replaced_by_output_id = new.output_id
        uow.session.add(new)
        uow.commit()
        assert uow.outputs.reworked(new.id) == 2 == uow.outputs.reworked(old.id)
        assert uow.session.get(ProductionOutputRow, UUID(back.json()["output"]["id"])).rework_of_defect_id == old.id
    listed = _stage_defect(client, task)
    assert (listed["number"], listed["reworked"]) == ("Б-ЦЕПЬ", "2")


def test_rework_replay_with_the_same_key_returns_the_same_hand_in(production_api):  # noqa: F811
    client, operator_id = production_api
    task = _chain(client, operator_id, "rework-key", quantity=10, stages=("Монтаж",))
    defect = _decide(client, _work(client, operator_id, task, 1, 7, 3)["defect"])
    _as_operator(operator_id)
    first = _rework(client, defect, 2, key="rework-key-1")
    assert first.status_code == 200, first.text
    # Ответ потерялся — повтор с тем же ключом и той же (уже устаревшей) версией формы: та же сдача, номер не новый.
    again = _rework(client, defect, 2, key="rework-key-1")
    assert again.status_code == 200, again.text
    assert again.json()["box"]["number"] == first.json()["box"]["number"]
    assert again.json()["output"]["id"] == first.json()["output"]["id"]
    other = _rework(client, defect, 1, key="rework-key-1")
    assert other.status_code == 422, other.text
    assert other.json()["detail"].startswith("Уже сдано после доработки: 2 шт в коробке ")
    assert _stage_good(client, task) == 9
    assert len(_boxes(client, task, 1)) == 2


def test_rework_is_refused_on_a_done_task_and_for_a_fitter_not_on_the_stage(production_api):  # noqa: F811
    client, operator_id = production_api
    task = _chain(client, operator_id, "rework-guard", quantity=10, stages=("Монтаж",))
    defect = _decide(client, _work(client, operator_id, task, 1, 8, 2)["defect"])
    _as_operator(uuid4())
    stranger = _rework(client, defect, 1)
    assert stranger.status_code == 422 and stranger.json()["detail"] == "Операция не назначена этому оператору"

    closed = _done(client, _listed(client)[task["id"]], confirm_short=2)
    assert closed.status_code == 200, closed.text
    _as_operator(operator_id)
    fitter = _rework(client, defect, 1)
    assert fitter.status_code == 422 and "выполнено — работа по нему закрыта" in fitter.json()["detail"]
    _as_master()
    master = _rework(client, defect, 1)
    assert master.status_code == 422 and "не в работе" in master.json()["detail"]
    assert _stage_good(client, task) == 8


# --- ревью #1344: штучная операция — нужное вверх до целого ------------------------------------------------------------


def _graph_task(client, operator_id, stages, links, quantity) -> dict:
    """Задание по графу (позиция → ((вход, штук на одну), …)), все этапы — на монтажника."""
    def op(position, stage):
        return ProductionOperation.create(position=position, code=f"OP-{position}", stage=stage, description="",
                                          seconds_per_unit=Decimal(10), setup_seconds=Decimal(0), quantity=quantity)
    operations = link_inputs(tuple(op(index + 1, stage) for index, stage in enumerate(stages)), links)
    created = launch_production(LaunchProductionCommand(
        idempotency_key=f"graph-{uuid4()}", project="708К.3", item=f"КБ-{uuid4().hex[:6]}", name="Кабель",
        quantity=quantity, fulfillment_request_id=None, deadline=date(2026, 10, 20), operations=operations,
        actor=Actor(name="Мастер", department="Производство"), now=NOW,
    ), app.state.production_uow_factory())
    task = _listed(client)[str(created.id)]
    for operation in task["operations"]:
        assigned = client.post(f"/api/production/tasks/{task['id']}/operations/{operation['id']}/assign",
                               json={"version": task["version"], "operator_ids": [str(operator_id)]})
        assert assigned.status_code == 200, assigned.text
        task = assigned.json()["task"]
    return task


def test_half_a_piece_per_product_rounds_the_input_stage_up_and_the_assembly_reaches_the_run(production_api):  # noqa: F811
    client, operator_id = production_api
    task = _graph_task(client, operator_id, ("Резка", "Сборка"), {2: ((1, Decimal("0.5")),)}, 15)
    assert (_op(task, 1)["required_quantity"], _op(task, 2)["required_quantity"]) == ("8", "15")
    _work(client, operator_id, task, 1, 7)
    eighth = _work(client, operator_id, task, 1, 1)
    assert eighth["box"]["quantity"] == "1"
    listed = _listed(client)[task["id"]]
    assert (_op(listed, 1)["state"], _op(listed, 1)["fact"]["good"]) == ("выполнена", "8")
    assert _op(listed, 2)["reachable_quantity"] == "15"
    _work(client, operator_id, task, 2, 15, boxes=[item["number"] for item in _boxes(client, task, 1)])
    listed = _listed(client)[task["id"]]
    assert (_op(listed, 2)["state"], _op(listed, 2)["fact"]["good"]) == ("выполнена", "15")
    closed = _done(client, listed)
    assert closed.status_code == 200 and closed.json()["task"]["finished_short"] == 0, closed.text


def test_already_done_fills_the_half_piece_input_with_whole_pieces(production_api):  # noqa: F811
    client, operator_id = production_api
    task = _graph_task(client, operator_id, ("Резка", "Сборка"), {2: ((1, Decimal("0.5")),)}, 15)
    _as_master()
    entered = client.post(f"/api/production/tasks/{task['id']}/operations/{_op(task, 2)['id']}/manual-output",
                          json={"good_quantity": 15, "fill_inputs": True})
    assert entered.status_code == 200, entered.text
    listed = _listed(client)[task["id"]]
    assert [(item["fact"]["good"], item["state"]) for item in listed["operations"]] == [("8", "выполнена"), ("15", "выполнена")]
    assert [item["available"] for item in _boxes(client, task, 1)] == [Decimal("0.5")]


# --- ревью #1344: недостачу можно запустить, «Вернуть в работу» не превысит тираж КБ ------------------------------------


def test_a_short_closed_task_counts_as_launched_without_its_shortfall():
    task = _task(_ops(1))
    closed = task.complete(Decimal(7), Decimal(10), basis=FinishBasis.STAGES, at=NOW, by="Мастер", short=3)
    key = kit_stage_key(task.project, task.item)
    assert launched_quantity((task,)) == {key: 10}
    assert launched_quantity((closed,)) == {key: 7}
    assert launched_quantity((closed.reopen(),)) == {key: 10}


def test_reopening_a_short_task_is_refused_while_its_top_up_is_launched(production_api):  # noqa: F811
    client, operator_id = production_api
    task = _chain(client, operator_id, "short-topup", quantity=10, stages=("Монтаж",))
    _work(client, operator_id, task, 1, 7, 3)
    closed = _done(client, _listed(client)[task["id"]], confirm_short=3)
    assert closed.status_code == 200, closed.text
    launchable = {item["item"]: item for item in client.get("/api/production/launchable").json()["items"]}
    card = next(item for item in launchable.values() if item["index"] == "short-topup")
    assert (card["run"], card["launched"]) == ("10", 7)

    _as_master()
    topup = client.post("/api/production/tasks", headers={"Idempotency-Key": "short-topup-2"},
                        json={"techcard_id": task["techcard_id"], "quantity": 3})
    assert topup.status_code == 200, topup.text
    refused = client.post(f"/api/production/tasks/{task['id']}/status",
                          json={"version": closed.json()["task"]["version"], "done": False})
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == (
        f"Задание {task['number']} не вернуть в работу: его недостачу 3 шт уже запустили — по 591K.3 short-topup "
        "запущено 10 из тиража 10 шт. Сначала отмените задание-добор")
    # Тираж КБ не известен: отказ, если по КБ запускали после закрытия.
    with pytest.raises(ProductionValidationError, match=f"запущено {topup.json()['task']['number']}"):
        set_task_done(SetTaskDoneCommand(UUID(task["id"]), closed.json()["task"]["version"], False,
                                         Actor(name="Мастер", department="Производство"), NOW),
                      app.state.production_uow_factory())

    cancelled = client.post(f"/api/production/tasks/{topup.json()['task']['id']}/cancel",
                            json={"version": topup.json()["task"]["version"], "cancelled": True})
    assert cancelled.status_code == 200, cancelled.text
    reopened = client.post(f"/api/production/tasks/{task['id']}/status",
                           json={"version": closed.json()["task"]["version"], "done": False})
    assert reopened.status_code == 200 and reopened.json()["task"]["finished_short"] == 0, reopened.text


# --- ревью #1344: всё сданное входом ушло в брак — этап дальше ждёт доработки ---------------------------------------------


def test_a_stage_whose_input_went_all_to_defects_waits_for_rework_not_done(production_api):  # noqa: F811
    client, operator_id = production_api
    task = _chain(client, operator_id, "all-defect", quantity=3, stages=("Резка", "Монтаж"))
    first = _work(client, operator_id, task, 1, 0, 3)
    stage2 = _op(_listed(client)[task["id"]], 2)
    assert (stage2["state"], stage2["reachable_quantity"], stage2["waiting_rework"]) == ("не начата", "0", "3")
    _as_operator(operator_id)
    card = next(item["operations"][0] for item in client.get("/api/production/my").json()["tasks"]
                if item["id"] == task["id"] and item["operations"][0]["position"] == 2)
    assert card["readiness"]["text"] == "ждёт доработки: 3 шт · 3 шт ушли в брак на этапе 1 — решает мастер"
    assert card["readiness"]["waiting_rework"] == "3"

    defect = _decide(client, first["defect"])
    assert _op(_listed(client)[task["id"]], 2)["waiting_rework"] == "3"
    _as_operator(operator_id)
    assert _rework(client, defect, 1).status_code == 200
    stage2 = _op(_listed(client)[task["id"]], 2)
    assert (stage2["state"], stage2["reachable_quantity"], stage2["waiting_rework"]) == ("не начата", "1", "0")


def test_a_stage_whose_input_defects_were_scrapped_is_done_with_nothing_reachable(production_api):  # noqa: F811
    client, operator_id = production_api
    task = _chain(client, operator_id, "all-scrap", quantity=3, stages=("Резка", "Монтаж"))
    first = _work(client, operator_id, task, 1, 0, 3)
    _decide(client, first["defect"], "Списание")
    stage2 = _op(_listed(client)[task["id"]], 2)
    assert (stage2["state"], stage2["reachable_quantity"], stage2["waiting_rework"]) == ("выполнена", "0", "0")
