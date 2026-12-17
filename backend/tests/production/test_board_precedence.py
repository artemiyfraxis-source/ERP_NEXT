"""Доска мастера: порядок ПФ при назначении (обход 17.12, PROD-04). Потребитель раньше входа и вход без плана —
предупреждения в ответе (на время испытаний не запрет), выполненный вход готов."""

import pytest

from tests.production.test_autoplan_api import ANNA, BORIS, client  # noqa: F401 — фикстура client
from tests.production.test_board_move import current, place, shares_of  # noqa: F401
from tests.production.test_production_board import assign, board, future_items, issue_route, library  # noqa: F401


def test_consumer_without_planned_input_warns(library):
    http, _ = library
    body = place(http, ANNA, "КБ1", 2)
    assert any("Вход ПФ 1 ещё не назначен" in line for line in body["warnings"]), body["warnings"]


def test_input_placed_after_planned_consumer_warns_about_consumer(library):
    http, _ = library
    created = place(http, ANNA, "КБ1", 2)["created"][0]
    task = current(http, created["id"])
    first = next(item for item in task["operations"] if item["position"] == 1)
    response = http.post("/api/production/board/assign", json={
        "operator_id": str(BORIS),
        "items": [{"task_id": task["id"], "task_version": task["version"], "operation_id": first["id"]}],
    })
    assert response.status_code == 200, response.text
    notes = [line for line in response.json()["warnings"] if "ПФ 2 раньше входа: ПФ 1 будет готов" in line]
    # Вход встаёт с «сейчас», потребитель уже стоит с «сейчас»: потребитель раньше входа.
    assert notes, response.json()["warnings"]


def test_ordered_chain_has_no_precedence_warning(library):
    http, _ = library
    body = place(http, ANNA, "КБ1", 1, 2)
    assert not [line for line in body["warnings"] if "ПФ" in line and ("раньше" in line or "ещё не назначен" in line)], body["warnings"]


# --- Правило планировщика (`dispatch.ready_by_input`), а не «после конца входа» ---------------------------------------

from dataclasses import replace  # noqa: E402

from sqlalchemy import update  # noqa: E402

from app.modules.production.infrastructure import ProductionOperationInputRow  # noqa: E402
from datetime import timedelta  # noqa: E402
from decimal import Decimal  # noqa: E402
from uuid import UUID  # noqa: E402

from app.main import app  # noqa: E402
from app.modules.production.application import _dispatch_calendar, _progress, _skills  # noqa: E402
from app.modules.production.board import precedence_notes  # noqa: E402
from app.modules.production.dispatch import LoadClock, clock_seconds, nodes_of, ready_by_input, share_seconds  # noqa: E402
from tests.production.test_autoplan_api import NOW, apply as apply_autoplan, launch, preview  # noqa: E402


def planned_task(http, sessions, batch: int | None):
    """Задание после авторасчёта; с batch — партия на стрелке ставится ДО расчёта (авторасчёт берёт её же)."""
    task = launch(http, "КБ1", quantity=50)
    if batch is not None:
        with sessions() as session:
            session.execute(update(ProductionOperationInputRow).values(transfer_batch=Decimal(batch)))
            session.commit()
    assert apply_autoplan(http, preview(http)).status_code == 200
    return task["id"]


def notes_of(task_id: str, only=None) -> list[str]:
    with app.state.production_uow_factory() as uow:
        task = uow.production.get(UUID(task_id))
        calendar, skills = _dispatch_calendar(uow, NOW), _skills(uow)
        progress = _progress(uow, [task.id])
        placed = [op for op in task.operations if only is None or op.id == only]
        return precedence_notes(task, placed, NOW, calendar, skills, progress)


@pytest.mark.parametrize("batch", [None, 10])
def test_autoplan_gives_no_notes_with_and_without_transfer_batches(client, batch):
    http, sessions = client
    assert notes_of(planned_task(http, sessions, batch)) == []


def test_consumer_one_minute_before_the_planners_start_gives_exactly_one_note(client):
    http, sessions = client
    task_id = planned_task(http, sessions, 10)
    with app.state.production_uow_factory() as uow:
        task = uow.production.get(UUID(task_id))
        calendar, skills = _dispatch_calendar(uow, NOW), _skills(uow)
        progress = _progress(uow, [task.id])
        consumer = next(op for op in task.operations if op.inputs)
        edge = consumer.inputs[0]
        assert edge.transfer_batch == 10
        nodes = nodes_of([task], progress, LoadClock(NOW, calendar, skills, progress))
        windows = [(n, (n.start, n.finish)) for n in nodes.values() if n.operation.id == edge.input_operation_id]
        mine = next(n for n in nodes.values() if n.operation.id == consumer.id)
        span = clock_seconds(share_seconds(task, consumer, mine.quantity, mine.operator_ids, skills), calendar.shift)
        ready = ready_by_input(mine, span, edge, windows, calendar)
        # С партией 10 из 50 потребитель может начать раньше конца входа: это не нарушение.
        assert ready < max(w[1][1] for w in windows)

        def moved(start):
            shares = tuple(replace(s, planned_start=start, planned_finish=start + (s.planned_finish - s.planned_start))
                           for s in consumer.shares)
            return replace(task, operations=tuple(op if op.id != consumer.id else op.with_shares(shares, op.assigned_by)
                                                  for op in task.operations))
        assert precedence_notes(moved(ready), [consumer], NOW, calendar, skills, progress) == []
        notes = precedence_notes(moved(ready - timedelta(minutes=1)), [consumer], NOW, calendar, skills, progress)
        assert len(notes) == 1 and "раньше входа" in notes[0], notes


def test_input_handed_in_fully_but_not_closed_is_ready(client):
    """Сдано не меньше нужного (`stage_done`), доли не закрыты: вход готов — потребитель раньше него не помечается."""
    from app.modules.production.dispatch import Progress

    http, sessions = client
    task_id = planned_task(http, sessions, None)
    with app.state.production_uow_factory() as uow:
        task = uow.production.get(UUID(task_id))
        calendar, skills = _dispatch_calendar(uow, NOW), _skills(uow)
        consumer = next(op for op in task.operations if op.inputs)
        source = next(op for op in task.operations if op.id == consumer.inputs[0].input_operation_id)
        first = min(share.planned_start for share in source.shares)
        shares = tuple(replace(s, planned_start=first, planned_finish=first + (s.planned_finish - s.planned_start))
                       for s in consumer.shares)
        early = replace(task, operations=tuple(op if op.id != consumer.id else op.with_shares(shares, op.assigned_by)
                                               for op in task.operations))
        assert len(precedence_notes(early, [consumer], NOW, calendar, skills, Progress.empty())) == 1
        handed = Progress({source.id: task.required_units(source.id)}, {})
        assert precedence_notes(early, [consumer], NOW, calendar, skills, handed) == []
