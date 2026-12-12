"""Запуск задания по схеме ПФ: полуфабрикат с несколькими потребителями не удваивается (PF-QTY, 12.12.2026).

Демо 708К.2 КБ1 (резка, трубки → сросток → ветви X1, X2 → изделие), задание на 40 просило сросток «18 / 80». Теперь
каждый ПФ нужен 40; оба потребителя сростка берут свои доли из его коробок, и 40 сростков хватает на 40 изделий.
Задание, запущенное до правила (входы 1 и 1 в задании), считает по своим входам, как раньше."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

from app.main import app
from app.modules.production.application import LaunchProductionCommand, launch_production
from app.modules.production.domain import ProductionOperation, ProductionTask, link_inputs, unit_factors
from app.modules.production.launchable import launch_operations, launch_route, preview_operations
from tests.factories import Actor
from tests.production.test_api import production_api  # noqa: F401 — фикстура
from tests.production.test_stage_after_defects import _boxes, _done, _listed, _op, _work

NOW = datetime(2026, 12, 12, 9, 0)

# scripts/demo/seed_demo.py `_branch_708`: 16 операций, схема ПФ «Сложной сборки».
ROUTE_708K2 = {
    "blocks": [
        {"key": "cut", "name": "Провода нарезаны", "ops": [1], "kit": True},
        {"key": "tubes", "name": "Трубки нарезаны", "ops": [2], "kit": True},
        {"key": "s1", "name": "Сросток С1", "ops": [3, 4, 5]},
        {"key": "x1", "name": "Ветвь X1 «I3», сторона А", "ops": [6, 7, 8, 9, 10, 11, 12, 13]},
        {"key": "x2", "name": "Ветвь X2, сторона Б", "ops": [14, 15]},
        {"key": "final", "ops": [16], "final": True}],
    "edges": [{"from": "cut", "to": "s1"}, {"from": "tubes", "to": "s1"}, {"from": "s1", "to": "x1"},
              {"from": "s1", "to": "x2"}, {"from": "x1", "to": "final"}, {"from": "x2", "to": "final"}],
}
# Сросток кормит две ветви, ветви — изделие (одна операция на ПФ).
DIAMOND = {
    "source": "manual",
    "blocks": [{"key": "s1", "name": "Сросток", "ops": [1]}, {"key": "x1", "name": "Ветвь X1", "ops": [2]},
               {"key": "x2", "name": "Ветвь X2", "ops": [3]}, {"key": "final", "name": "Жгут", "ops": [4], "final": True}],
    "edges": [{"from": "s1", "to": "x1"}, {"from": "s1", "to": "x2"}, {"from": "x1", "to": "final"},
              {"from": "x2", "to": "final"}],
}


def _document(route: dict, count: int) -> dict:
    ops = [(f"OP-{index}", f"Операция {index}", 10, 0) for index in range(1, count + 1)]
    return {
        "operations": [{"code": code, "connector": str(i), "side": ""} for i, (code, *_rest) in enumerate(ops, 1)],
        "build_config": {"ops": [{"type": "assembly", "stage": stage, "opNumber": code, "tOp": t_op, "tPrep": t_prep}
                                 for code, stage, t_op, t_prep in ops]},
        "kit": {"part_quantity": "10"},
        "route": route,
    }


def _task(operations, quantity: int) -> ProductionTask:
    return ProductionTask.create(
        number="ПЗ-0001", source_idempotency_key="key", source_fingerprint="fp", project="708К.2", item="КБ1",
        name="Жгут", quantity=quantity, fulfillment_request_id=None, deadline=None, launched_by="Мастер",
        operations=tuple(operations), created_at=NOW,
    )


def test_every_semifinished_of_the_demo_708k2_is_forty_for_a_task_of_forty():
    planned = launch_route(_document(ROUTE_708K2, 16))
    assert planned.warnings == ()
    preview = preview_operations(planned.steps, 40)
    task = _task(launch_operations(planned.steps, 40), 40)

    assert [item.stage_key for item in task.operations] == ["cut", "tubes", "s1", "x1", "x2", "final"]
    assert [task.required_units(item.id) for item in task.operations] == [40] * 6
    # Предпросмотр запуска (launch_ready.planned_operations) — те же штуки на изделие, что у задания.
    assert [unit_factors(preview)[item.id] for item in preview] == [1] * 6
    by_key = {item.stage_key: item for item in task.operations}
    s1 = by_key["s1"].id
    # Сросток делится между ветвями по половине; стрелки схемы ЭТК в задании не пропали.
    assert sorted((item.stage_key, edge.per_unit) for item in task.operations for edge in item.inputs
                  if edge.input_operation_id == s1) == [("x1", Decimal("0.5")), ("x2", Decimal("0.5"))]
    # Норма сростка — на 40 штук (3 операции × 10 с), а не на 80.
    assert by_key["s1"].norm_seconds == 40 * 30
    # Нарезка — комплект: на изделие один (pf_per_assembly групп резки не меняется).
    assert task.unit_factors[by_key["cut"].id] == 1


def test_a_task_launched_before_the_rule_keeps_its_stored_quantities():
    """Задание, запущенное до PF-QTY, хранит входы 1 и 1: его нужное считается по ним — 80, как было."""
    def op(position):
        return ProductionOperation.create(position=position, code=f"OP-{position}", stage=f"Этап {position}", description="",
                                          seconds_per_unit=Decimal(10), setup_seconds=Decimal(0), quantity=40)
    stored = link_inputs(tuple(op(position) for position in range(1, 5)), {
        2: ((1, Decimal(1)),), 3: ((1, Decimal(1)),), 4: ((2, Decimal(1)), (3, Decimal(1)))})
    old = _task(stored, 40)
    assert [old.required_units(item.id) for item in old.operations] == [80, 40, 40, 40]
    # Новый запуск той же схемы — 40.
    new = _task(launch_operations(launch_route(_document(DIAMOND, 4)).steps, 40), 40)
    assert [new.required_units(item.id) for item in new.operations] == [40, 40, 40, 40]


def test_a_stored_old_task_reads_back_its_doubled_quantity(production_api):  # noqa: F811
    client, _ = production_api
    def op(position):
        return ProductionOperation.create(position=position, code=f"OP-{position}", stage=f"Этап {position}", description="",
                                          seconds_per_unit=Decimal(10), setup_seconds=Decimal(0), quantity=40)
    created = launch_production(LaunchProductionCommand(
        idempotency_key=f"old-{uuid4()}", project="708К.2", item="КБ-old", name="Жгут", quantity=40,
        fulfillment_request_id=None, deadline=date(2026, 12, 30),
        operations=link_inputs(tuple(op(position) for position in range(1, 5)), {
            2: ((1, Decimal(1)),), 3: ((1, Decimal(1)),), 4: ((2, Decimal(1)), (3, Decimal(1)))}),
        actor=Actor(name="Мастер", department="Производство"), now=NOW,
    ), app.state.production_uow_factory())
    listed = _listed(client)[str(created.id)]
    assert [_op(listed, position)["required_quantity"] for position in (1, 2, 3, 4)] == ["80", "40", "40", "40"]


def test_both_branches_take_their_share_of_the_splice_boxes_and_forty_splices_make_forty(production_api):  # noqa: F811
    client, operator_id = production_api
    created = launch_production(LaunchProductionCommand(
        idempotency_key=f"fanout-{uuid4()}", project="708К.2", item=f"КБ-{uuid4().hex[:6]}", name="Жгут", quantity=40,
        fulfillment_request_id=None, deadline=date(2026, 12, 30),
        operations=launch_operations(launch_route(_document(DIAMOND, 4)).steps, 40),
        actor=Actor(name="Мастер", department="Производство"), now=NOW,
    ), app.state.production_uow_factory())
    task = _listed(client)[str(created.id)]
    for operation in task["operations"]:
        assigned = client.post(f"/api/production/tasks/{task['id']}/operations/{operation['id']}/assign",
                               json={"version": task["version"], "operator_ids": [str(operator_id)]})
        assert assigned.status_code == 200, assigned.text
        task = assigned.json()["task"]
    assert [_op(task, position)["required_quantity"] for position in (1, 2, 3, 4)] == ["40", "40", "40", "40"]

    splices = _work(client, operator_id, task, 1, 40)["box"]["number"]
    # X1 сдаёт частями (15 + 25 — полштуки сростка на ветвь), X2 — разом; каждая берёт 20 сростков.
    _work(client, operator_id, task, 2, 15, boxes=[splices])
    _work(client, operator_id, task, 2, 25, boxes=[splices])
    assert [item["available"] for item in _boxes(client, task, 1)] == [Decimal(20)]
    _work(client, operator_id, task, 3, 40, boxes=[splices])
    assert _boxes(client, task, 1) == []  # 40 сростков ушли в 40 изделий — ни остатка, ни нехватки
    _work(client, operator_id, task, 4, 40,
          boxes=[item["number"] for position in (2, 3) for item in _boxes(client, task, position)])

    listed = _listed(client)[task["id"]]
    assert [(item["state"], item["fact"]["good"]) for item in listed["operations"]] == [("выполнена", "40")] * 4
    closed = _done(client, listed)
    assert closed.status_code == 200 and closed.json()["task"]["finished_short"] == 0, closed.text
    with app.state.production_uow_factory() as uow:
        made = [box for box in uow.boxes.list(task_id=UUID(task["id"]), limit=1000) if box.operation_position == 1]
    assert (sum((box.quantity for box in made), Decimal(0)), sum((box.consumed for box in made), Decimal(0))) == (40, 40)
