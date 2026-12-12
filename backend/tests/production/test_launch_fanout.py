"""Запуск задания по схеме ПФ: стрелка, которая несёт ту же деталь дальше, в количество не входит (PF-QTY, 12.12.2026,
правило после ревью #1434). 663К.2 КБ1: ветвь X2 идёт в сросток и дальше в изделие — задание на 4 просило 8 ветвей,
теперь 4, и мастер видит предупреждение. Некомплектный ПФ с несколькими потребителями суммирует их, как раньше
(демо 708К.2: сросток 80 на 40), с предупреждением «отметьте его комплектом». Доли комплекта — вниз: последний
потребитель всегда находит свои штуки в коробке комплекта. Задание, запущенное до правила, считает по своим входам."""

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
# 663К.2 КБ1 по форме: ветвь X2 (со своим проводом из комплекта) → сросток → изделие, и ещё раз ветвь → изделие.
CARRIED = {
    "source": "generated",
    "blocks": [{"key": "pf-cut", "name": "Резка", "ops": [1], "kit": True},
               {"key": "pf-A2", "name": "Ветвь X2", "ops": [2]}, {"key": "pf-spl1", "name": "Пайка ответвления", "ops": [3]},
               {"key": "pf-final", "name": "Жгут", "ops": [4], "final": True}],
    "edges": [{"from": "pf-cut", "to": "pf-A2", "item": "провод"}, {"from": "pf-A2", "to": "pf-spl1", "item": "Ветвь X2"},
              {"from": "pf-spl1", "to": "pf-final"}, {"from": "pf-A2", "to": "pf-final", "item": "Ветвь X2"}],
}
# Комплект с долей 1/6: s → x1, x2, x3 → y, y — 2 на изделие (ревью #1434: вверх 0,166667 × 60 = 10,00002 > 10).
SIXTHS = {
    "source": "manual",
    "blocks": [{"key": "s", "name": "Комплект", "ops": [1], "kit": True},
               *({"key": f"x{i}", "name": f"Провод {i}", "ops": [i + 1]} for i in (1, 2, 3)),
               {"key": "y", "name": "Узел", "ops": [5]}, {"key": "final", "name": "Жгут", "ops": [6], "final": True}],
    "edges": [*({"from": "s", "to": f"x{i}"} for i in (1, 2, 3)), *({"from": f"x{i}", "to": "y"} for i in (1, 2, 3)),
              {"from": "y", "to": "final", "per_unit": 2}],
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


def _required(task: ProductionTask) -> dict[str, Decimal]:
    return {item.stage_key: task.required_units(item.id) for item in task.operations}


def test_a_carried_branch_is_one_piece_and_the_master_is_told():
    planned = launch_route(_document(CARRIED, 4))
    task = _task(launch_operations(planned.steps, 4), 4)

    assert _required(task) == {"pf-cut": 4, "pf-A2": 4, "pf-spl1": 4, "pf-final": 4}
    final = next(item for item in task.operations if item.stage_key == "pf-final")
    assert [edge.input_operation_id for edge in final.inputs] == [
        next(item.id for item in task.operations if item.stage_key == "pf-spl1")]
    assert planned.warnings == ("ПФ «Ветвь X2» идёт в «Пайка ответвления» и дальше в «Жгут» — считается одним "
                                "экземпляром (стрелка в «Жгут» в количество не входит)",)
    # Предпросмотр запуска (launch_ready.planned_operations) — те же штуки на изделие.
    assert set(unit_factors(preview_operations(planned.steps, 4)).values()) == {1}


def test_the_demo_708k2_splice_still_sums_its_two_branches_with_a_warning():
    planned = launch_route(_document(ROUTE_708K2, 16))
    task = _task(launch_operations(planned.steps, 40), 40)

    assert _required(task) == {"cut": 40, "tubes": 40, "s1": 80, "x1": 40, "x2": 40, "final": 40}
    assert planned.warnings == ("ПФ «Сросток С1» нужен в 2 следующих ПФ — в задании ×2; если это набор разных деталей на "
                                "изделие, отметьте его комплектом",)
    # Нарезка — комплект: на изделие один (pf_per_assembly групп резки не меняется).
    assert task.unit_factors[next(item.id for item in task.operations if item.stage_key == "cut")] == 1


def test_a_task_launched_before_the_rule_keeps_its_stored_quantities():
    """Задание, запущенное до PF-QTY, хранит вход ветви в изделие: его нужное считается по нему — 8, как было."""
    def op(position):
        return ProductionOperation.create(position=position, code=f"OP-{position}", stage=f"Этап {position}", description="",
                                          seconds_per_unit=Decimal(10), setup_seconds=Decimal(0), quantity=4)
    stored = link_inputs(tuple(op(position) for position in range(1, 5)), {
        2: ((1, Decimal(1)),), 3: ((2, Decimal(1)),), 4: ((3, Decimal(1)), (2, Decimal(1)))})
    old = _task(stored, 4)
    assert [old.required_units(item.id) for item in old.operations] == [8, 8, 4, 4]


def test_a_stored_old_task_reads_back_its_doubled_quantity(production_api):  # noqa: F811
    client, _ = production_api
    def op(position):
        return ProductionOperation.create(position=position, code=f"OP-{position}", stage=f"Этап {position}", description="",
                                          seconds_per_unit=Decimal(10), setup_seconds=Decimal(0), quantity=4)
    created = launch_production(LaunchProductionCommand(
        idempotency_key=f"old-{uuid4()}", project="663К.2", item="КБ-old", name="Жгут", quantity=4,
        fulfillment_request_id=None, deadline=date(2026, 12, 30),
        operations=link_inputs(tuple(op(position) for position in range(1, 5)), {
            2: ((1, Decimal(1)),), 3: ((2, Decimal(1)),), 4: ((3, Decimal(1)), (2, Decimal(1)))}),
        actor=Actor(name="Мастер", department="Производство"), now=NOW,
    ), app.state.production_uow_factory())
    listed = _listed(client)[str(created.id)]
    assert [_op(listed, position)["required_quantity"] for position in (1, 2, 3, 4)] == ["8", "8", "4", "4"]


def test_a_kit_split_in_sixths_hands_over_completely_and_the_task_closes(production_api):  # noqa: F811
    client, operator_id = production_api
    created = launch_production(LaunchProductionCommand(
        idempotency_key=f"sixths-{uuid4()}", project="708К.2", item=f"КБ-{uuid4().hex[:6]}", name="Жгут", quantity=10,
        fulfillment_request_id=None, deadline=date(2026, 12, 30),
        operations=launch_operations(launch_route(_document(SIXTHS, 6)).steps, 10),
        actor=Actor(name="Мастер", department="Производство"), now=NOW,
    ), app.state.production_uow_factory())
    task = _listed(client)[str(created.id)]
    for operation in task["operations"]:
        assigned = client.post(f"/api/production/tasks/{task['id']}/operations/{operation['id']}/assign",
                               json={"version": task["version"], "operator_ids": [str(operator_id)]})
        assert assigned.status_code == 200, assigned.text
        task = assigned.json()["task"]
    # Доля вниз 0,166666: комплекту нужно 9,99996 → целые 10 (допуск долей), проводам — по 20, узлу 20, изделию 10.
    assert [_op(task, position)["required_quantity"] for position in range(1, 7)] == ["10", "20", "20", "20", "20", "10"]

    kits = _work(client, operator_id, task, 1, 10)["box"]["number"]
    for position in (2, 3, 4):  # третий (последний) потребитель тоже находит свои 3,33332
        _work(client, operator_id, task, position, 20, boxes=[kits])
    # Остаток доли — 0,00004 комплекта в коробке (меньше миллионной на штуку); его никто не ждёт.
    assert [item["available"] for item in _boxes(client, task, 1)] == [Decimal("0.00004")]
    _work(client, operator_id, task, 5, 20,
          boxes=[item["number"] for position in (2, 3, 4) for item in _boxes(client, task, position)])
    _work(client, operator_id, task, 6, 10, boxes=[item["number"] for item in _boxes(client, task, 5)])

    listed = _listed(client)[task["id"]]
    assert [item["state"] for item in listed["operations"]] == ["выполнена"] * 6
    closed = _done(client, listed)
    assert closed.status_code == 200 and closed.json()["task"]["finished_short"] == 0, closed.text
    with app.state.production_uow_factory() as uow:
        made = [box for box in uow.boxes.list(task_id=UUID(task["id"]), limit=1000) if box.operation_position == 1]
    assert sum((box.quantity for box in made), Decimal(0)) == 10
