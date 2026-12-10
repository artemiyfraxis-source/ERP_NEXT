"""Нужное операции считается сверху вниз (PB-2a-B2 п. 2, ревью #1344): нужное = ⌈Σ по потребителям нужное потребителя ×
штук на одну⌉ от финального этапа вверх, целые штуки — только у штучной операции. Не тираж × произведение долей: цепочка
A →(2 на одну) B →(0,5 на одну) C, тираж 15 — B целыми 8, восьмой B нужно 16 A (а не 15)."""

from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

from app.main import app
from app.modules.production.application import LaunchProductionCommand, launch_production
from app.modules.production.dispatch import Progress, nodes_of
from app.modules.production.domain import OperationShare, ProductionOperation, link_inputs
from app.workflows.project_track import _production_entries
from tests.factories import Actor
from tests.production.test_api import production_api  # noqa: F401 — фикстура
from tests.production.test_autoplan_api import MASTER, client, preview  # noqa: F401 — фикстура client
from tests.production.test_stage_after_defects import _boxes, _done, _graph_task, _listed, _op, _task, _work


def _ops(count: int) -> tuple[ProductionOperation, ...]:
    return tuple(ProductionOperation.create(position=position, code=f"OP-{position}", stage=f"Этап {position}", description="",
                                            seconds_per_unit=Decimal(1), setup_seconds=Decimal(0), quantity=10)
                 for position in range(1, count + 1))


def _required(task) -> list[Decimal]:
    return [task.required_units(operation.id) for operation in task.operations]


def test_two_then_half_needs_sixteen_of_the_first_stage_for_fifteen():
    task = _task(link_inputs(_ops(3), {2: ((1, Decimal(2)),), 3: ((2, Decimal("0.5")),)}), quantity=15)
    # Снизу вверх было бы 15 × 0,5 × 2 = 15 у A — восьмому B не хватает двух A.
    assert _required(task) == [16, 8, 15]


def test_a_diamond_sums_what_each_consumer_takes_in_whole_pieces():
    """A кормит B (1 на одну) и C (2 на одну), B и C кормят D (по 0,5): B и C — по 8, A = 8 + 16 = 24 (не ⌈22,5⌉ = 23)."""
    task = _task(link_inputs(_ops(4), {
        2: ((1, Decimal(1)),), 3: ((1, Decimal(2)),), 4: ((2, Decimal("0.5")), (3, Decimal("0.5"))),
    }), quantity=15)
    assert _required(task) == [24, 8, 8, 15]


def test_integer_shares_keep_run_times_factor():
    """Целые доли — числа те же, что тираж × штук на изделие (п. 2: целые цепочки не сдвигаются)."""
    graphs = (
        {2: ((1, Decimal(1)),), 3: ((2, Decimal(1)),)},
        {2: ((1, Decimal(2)),), 3: ((2, Decimal(3)),)},
        {3: ((1, Decimal(2)), (2, Decimal(1)))},
        {2: ((1, Decimal(1)),), 3: ((1, Decimal(4)), (2, Decimal(2)))},
    )
    for links in graphs:
        for quantity in (1, 7, 15, 100):
            task = _task(link_inputs(_ops(3), links), quantity=quantity)
            assert _required(task) == [task.operation_units(operation.id) for operation in task.operations], (links, quantity)


def test_kit_thirds_still_snap_to_the_whole_run():
    third = Decimal("0.333333")
    task = _task(link_inputs(_ops(5), {
        2: ((1, third),), 3: ((1, third),), 4: ((1, third),), 5: ((2, 1), (3, 1), (4, 1)),
    }))
    assert _required(task) == [10] * 5


def test_the_chain_two_then_half_completes_the_whole_run(production_api):  # noqa: F811
    client, operator_id = production_api
    task = _graph_task(client, operator_id, ("Нарезка", "Опрессовка", "Сборка"),
                       {2: ((1, Decimal(2)),), 3: ((2, Decimal("0.5")),)}, 15)
    assert [_op(task, position)["required_quantity"] for position in (1, 2, 3)] == ["16", "8", "15"]
    _work(client, operator_id, task, 1, 16)
    _work(client, operator_id, task, 2, 8, boxes=[item["number"] for item in _boxes(client, task, 1)])
    _work(client, operator_id, task, 3, 15, boxes=[item["number"] for item in _boxes(client, task, 2)])
    listed = _listed(client)[task["id"]]
    assert [(item["state"], item["fact"]["good"]) for item in listed["operations"]] == [
        ("выполнена", "16"), ("выполнена", "8"), ("выполнена", "15")]
    closed = _done(client, listed)
    assert closed.status_code == 200 and closed.json()["task"]["finished_short"] == 0, closed.text


def test_already_done_on_the_last_stage_fills_the_chain_with_whole_pieces(production_api):  # noqa: F811
    client, operator_id = production_api
    task = _graph_task(client, operator_id, ("Нарезка", "Опрессовка", "Сборка"),
                       {2: ((1, Decimal(2)),), 3: ((2, Decimal("0.5")),)}, 15)
    from tests.production.test_walk_execution_facts import _as_master
    _as_master()
    entered = client.post(f"/api/production/tasks/{task['id']}/operations/{_op(task, 3)['id']}/manual-output",
                          json={"good_quantity": 15, "fill_inputs": True})
    assert entered.status_code == 200, entered.text
    listed = _listed(client)[task["id"]]
    assert [(item["fact"]["good"], item["state"]) for item in listed["operations"]] == [
        ("16", "выполнена"), ("8", "выполнена"), ("15", "выполнена")]


# --- «выполнена» везде по нужному сверху вниз (ревью #1359 п. 5): цепочка A →(2) B →(0,5) C, тираж 15, A сдал 15 из 16 ---


CHAIN = {2: ((1, Decimal(2)),), 3: ((2, Decimal("0.5")),)}
AT = datetime(2026, 9, 22, 9, 0)


def test_stage_done_and_the_rule_switch_follow_one_function(monkeypatch):
    from app.modules.production import domain

    task = _task(link_inputs(_ops(3), CHAIN), quantity=15)
    first = task.operations[0].id
    assert not task.stage_done(first, 15) and task.stage_done(first, 16)
    # Переключатель правила (п. 9): прежнее «тираж × доля» — A нужно 15, и 15 сданных его закрывают.
    monkeypatch.setattr(domain, "NEED_RULE", domain.need_by_run)
    old = _task(link_inputs(_ops(3), CHAIN), quantity=15)
    assert _required(old) == [15, 8, 15] and old.stage_done(old.operations[0].id, 15)


def test_dispatch_keeps_a_stage_short_of_the_top_down_need_movable():
    task = _task(link_inputs(_ops(3), CHAIN), quantity=15)
    share = OperationShare(operator_id=uuid4(), planned_start=AT, planned_finish=AT + timedelta(hours=1))
    first = replace(task.operations[0], shares=(share,))
    task = replace(task, operations=(first, *task.operations[1:]))

    def fixed(handed_in: int) -> bool:
        return nodes_of((task,), Progress({first.id: Decimal(handed_in)}, {}))[(first.id, None)].fixed

    assert fixed(15) is False  # 15 из 16 — этап не сделан, доска двигает его как прежде
    assert fixed(16) is True


def test_project_track_marks_the_stage_done_only_at_the_top_down_need():
    task = _task(link_inputs(_ops(3), CHAIN), quantity=15)
    first = task.operations[0]

    def done_stages(handed_in: int) -> list:
        output = SimpleNamespace(operation_id=first.id, good_quantity=handed_in, defect_quantity=0, finished_at=AT)
        uow = SimpleNamespace(
            production=SimpleNamespace(for_project=lambda project: [task]),
            outputs=SimpleNamespace(active_for_tasks=lambda ids: [output]),
        )
        return [entry for entry in _production_entries(uow, task.project) if entry.kind == "Операция выполнена"]

    assert done_stages(15) == []
    assert len(done_stages(16)) == 1


def test_autoplan_does_not_skip_a_stage_short_of_the_top_down_need(client):  # noqa: F811
    """A сдал 15 из 16 без назначения: автоплан не считает его сделанным (прежде 15 ≥ 15 — пропускал молча), а просит
    назначить вручную."""
    http, _ = client
    operations = link_inputs(tuple(
        ProductionOperation.create(position=position, code=f"OP-{position}", stage=stage, description="",
                                   seconds_per_unit=Decimal(10), setup_seconds=Decimal(0), quantity=15)
        for position, stage in enumerate(("Нарезка", "Опрессовка", "Сборка"), 1)
    ), CHAIN)
    task = launch_production(LaunchProductionCommand(
        idempotency_key=f"chain-{uuid4()}", project="708К", item="КБ-ЦЕП", name="Кабель", quantity=15,
        fulfillment_request_id=None, deadline=date(2026, 10, 2), operations=operations,
        actor=Actor(id=MASTER, name="Мастер", department="Производство"), now=AT,
    ), app.state.production_uow_factory())
    first = task.operations[0]
    entered = http.post(f"/api/production/tasks/{task.id}/operations/{first.id}/manual-output", json={"good_quantity": 15})
    assert entered.status_code == 200, entered.text

    planned = preview(http)

    assert [item["reason"] for item in planned["unplaced"] if item["operation_id"] == str(first.id)] == [
        "Работа уже начата без назначения — назначьте вручную"]
