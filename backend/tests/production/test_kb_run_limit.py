"""Тираж КБ — жёсткий предел запуска (владелец 29.10: «больше тиража нет»; PB-2a-B2 п. 4, ревью #1344).

Запущено по КБ (не отменённые задания, «Выполнено» с недостачей — без неё) + новое ≤ тиража — проверка в `launch_task`
под замком проекта, для каждого пути: «Создать задание» (`POST /api/production/tasks`), назначение с доски, «Записать
готовыми», «Запустить готовые», автоплан. Тираж не известен — запуск разрешён с предупреждением. Уже запущенное сверх
тиража (старые данные) не трогается: отказывает только новый запуск."""

from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from app.main import app
from app.modules.production import autoplan_application, board as board_module, launch_ready
from app.modules.production.api import closed_kbs
from app.modules.production.application import KbRunExceeded, LaunchProductionCommand, launch_production
from app.modules.production.domain import FinishBasis, ProductionOperation
from app.modules.production.launchable import kb_runs, ready_cards
from app.modules.production.plan import kit_stage_key
from app.modules.techcards.project_cards import ProjectTechcard
from tests.factories import Actor
from tests.production.test_api import issue_card, production_api  # noqa: F401 — фикстура
from tests.production.test_autoplan_api import ANNA, apply, client, preview, tasks_of  # noqa: F401 — фикстура client
from tests.production.test_production_board import assign, board, board_output, future_items, issue_route, library  # noqa: F401
from tests.production.test_walk_execution_facts import _as_master

NOW = datetime(2026, 9, 22, 9, 0)
MASTER = Actor(name="Мастер", department="Производство")
OPS = [("OP-1", "Монтаж", 60, 0)]


def _command(quantity: int, run: int | None, *, project="591K.3", item="КБ-РУН", key=None) -> LaunchProductionCommand:
    return LaunchProductionCommand(
        idempotency_key=key or f"run-{uuid4()}", project=project, item=item, name="Жгут", quantity=quantity,
        fulfillment_request_id=None, deadline=date(2026, 10, 20),
        operations=(ProductionOperation.create(position=1, code="OP-1", stage="Монтаж", description="",
                                               seconds_per_unit=Decimal(10), setup_seconds=Decimal(0), quantity=quantity),),
        actor=MASTER, now=NOW, kb_run=run,
    )


def _launch(client, card, quantity, key=None):
    _as_master()
    return client.post("/api/production/tasks", headers={"Idempotency-Key": key or f"run-{uuid4()}"},
                       json={"techcard_id": str(card.id), "quantity": quantity})


# --- проверка в launch_task: одно правило для всех путей -----------------------------------------------------------------


def test_launch_within_the_run_passes_and_above_it_is_refused_with_what_is_left(production_api):  # noqa: F811
    factory = app.state.production_uow_factory
    launch_production(_command(6, 10), factory())
    with pytest.raises(KbRunExceeded, match=r"^По КБ 591K.3 КБ-РУН уже запущено 6 из 10 шт — можно запустить не больше 4 шт$"):
        launch_production(_command(5, 10), factory())
    launch_production(_command(4, 10), factory())
    with pytest.raises(KbRunExceeded, match="уже запущено 10 из 10 шт — запускать больше нечего"):
        launch_production(_command(1, 10), factory())


def test_a_cancelled_task_frees_its_run_and_a_short_closed_one_frees_its_shortfall(production_api):  # noqa: F811
    client, _ = production_api
    factory = app.state.production_uow_factory
    cancelled = launch_production(_command(10, 10), factory())
    _as_master()
    assert client.post(f"/api/production/tasks/{cancelled.id}/cancel",
                       json={"version": cancelled.version, "cancelled": True}).status_code == 200
    short = launch_production(_command(10, 10), factory())
    with factory() as uow:
        stored = uow.production.get(short.id)
        uow.production.add(stored.complete(Decimal(7), Decimal(10), basis=FinishBasis.STAGES, at=NOW, by="Мастер", short=3))
        uow.commit()
    with pytest.raises(KbRunExceeded, match="уже запущено 7 из 10 шт — можно запустить не больше 3 шт"):
        launch_production(_command(4, 10), factory())
    launch_production(_command(3, 10), factory())


def test_an_unknown_run_is_not_checked(production_api):  # noqa: F811
    factory = app.state.production_uow_factory
    launch_production(_command(50, None), factory())
    assert launch_production(_command(50, None), factory()).quantity == 50


def test_a_retry_of_the_same_launch_returns_the_task_and_is_not_counted_twice(production_api):  # noqa: F811
    factory = app.state.production_uow_factory
    first = launch_production(_command(10, 10, key="same-key"), factory())
    assert launch_production(_command(10, 10, key="same-key"), factory()).id == first.id


# --- «Создать задание» (POST /api/production/tasks) ----------------------------------------------------------------------


def test_the_endpoint_refuses_a_launch_above_the_run_with_409(production_api):  # noqa: F811
    client, _ = production_api
    card = issue_card("591K.3", "КБ-EP", OPS, run="10")
    assert _launch(client, card, 6).status_code == 200

    over = _launch(client, card, 5)

    assert over.status_code == 409, over.text
    assert over.json()["detail"] == "По КБ 591K.3 КБ-EP уже запущено 6 из 10 шт — можно запустить не больше 4 шт"
    assert _launch(client, card, 4).status_code == 200


def test_the_endpoint_launches_without_a_run_with_a_warning(production_api):  # noqa: F811
    client, _ = production_api
    card = issue_card("591K.3", "КБ-NR", OPS, run="")

    launched = _launch(client, card, 40)

    assert launched.status_code == 200, launched.text
    assert "Тираж КБ 591K.3 КБ-NR не задан — запуск не сверен с тиражом" in launched.json()["warnings"]


def test_a_kb_launched_above_its_run_before_the_rule_keeps_working_but_gets_no_new_launch(production_api):  # noqa: F811
    client, operator_id = production_api
    card = issue_card("591K.3", "КБ-OLD", OPS, run="10")
    # Старые данные: задание на 12 при тираже 10 (до проверки тиража при запуске).
    old = launch_production(_command(12, None, item="КБ-OLD"), app.state.production_uow_factory())

    refused = _launch(client, card, 1)

    assert refused.status_code == 409 and refused.json()["detail"].endswith("уже запущено 12 из 10 шт — запускать больше нечего")
    # Старое задание работает как прежде: назначается и сдаётся.
    assigned = client.post(f"/api/production/tasks/{old.id}/operations/{old.operations[0].id}/assign",
                           json={"version": old.version, "operator_ids": [str(operator_id)]})
    assert assigned.status_code == 200, assigned.text


# --- доска, «Записать готовыми», «Запустить готовые», автоплан: тираж доходит до проверки под замком ------------------------


def _spy(monkeypatch, module) -> list:
    """Подменяет `launch_task` в модуле пути запуска: записывает тираж КБ из команды, запускает как есть."""
    seen = []
    real = module.launch_task

    def spy(command, uow):
        seen.append(command.kb_run)
        return real(command, uow)

    monkeypatch.setattr(module, "launch_task", spy)
    return seen


def test_board_assign_passes_the_run_and_the_server_refuses_above_it_even_past_the_board_check(library, monkeypatch):
    http, _ = library
    issue_route("КБ7")
    [future] = board(http)["future"]
    seen = _spy(monkeypatch, board_module)
    # Проверка доски (`run_of`) обойдена — как если бы она прочитала устаревший остаток: отказывает проверка запуска.
    monkeypatch.setattr(board_module, "run_of", lambda card, run: run)

    over = assign(http, ANNA, [{**item, "run": 11} for item in future_items(future, 1)])

    assert over.status_code == 409, over.text
    assert over.json()["detail"] == "По КБ 708К КБ7 уже запущено 0 из 10 шт — можно запустить не больше 10 шт"
    assert seen == [10] and tasks_of(http) == {}


def test_board_ready_pieces_pass_the_run_and_the_server_refuses_above_it(library, monkeypatch):
    http, _ = library
    issue_route("КБ8")
    [future] = board(http)["future"]
    seen = _spy(monkeypatch, board_module)
    monkeypatch.setattr(board_module, "run_of", lambda card, run: run)

    over = board_output(http, future, 1, 2, run=12)

    assert over.status_code == 409, over.text
    assert over.json()["detail"] == "По КБ 708К КБ8 уже запущено 0 из 10 шт — можно запустить не больше 10 шт"
    assert seen == [10] and tasks_of(http) == {}


def test_launch_ready_passes_the_run_and_the_server_refuses_above_it(production_api, monkeypatch):  # noqa: F811
    from tests.production.test_launch_ready import _item, _rows, _seed

    client, _ = production_api
    _seed(client)
    row = next(item for item in _rows(client)["items"] if (item["project"], item["index"]) == ("901К.1", "КБ1"))
    seen = _spy(monkeypatch, launch_ready)
    monkeypatch.setattr(launch_ready, "run_of", lambda card, run: run)

    response = client.post("/api/production/launch-ready/launch", json={"items": [_item(row, quantity=11)]})

    assert response.status_code == 200, response.text
    assert [item["reason"] for item in response.json()["refused"]] == [
        "По КБ 901К.1 КБ1 уже запущено 0 из 10 шт — можно запустить не больше 10 шт"]
    assert seen == [10] and response.json()["created"] == []


def test_autoplan_launches_new_tasks_with_the_run_checked(library, monkeypatch):
    http, _ = library
    card = issue_route("КБ9")
    plan = {"mode": "project", "project": "708К", "people": [str(ANNA)], "runs": {str(card.id): 3}}
    planned = preview(http, **plan)
    seen = _spy(monkeypatch, autoplan_application)

    applied = apply(http, planned, **plan)

    assert applied.status_code == 200, applied.text
    assert seen == [10]


# --- один источник тиража (`kb_runs`) на всех путях запуска и при «Вернуть в работу» (ревью #1359 пп. 6, 7) -------------


def _card(index: str, run: str, at: datetime, ops=OPS) -> ProjectTechcard:
    """Выданная ЭТК КБ (без сохранения): партия run, выдана в at."""
    config = {"ops": [{"type": "assembly", "stage": stage, "opNumber": code, "tOp": t_op, "tPrep": t_prep}
                      for code, stage, t_op, t_prep in ops]}
    return ProjectTechcard.create(
        project="591K.3", item_index=index, product_name="Жгут", source_calculation="", deadline=None, now=at,
    ).rebuild({
        "operations": [{"code": code, "connector": str(i), "side": ""} for i, (code, *_rest) in enumerate(ops, 1)],
        "build_config": config, "kit": {"part_quantity": run},
    }, at).issue(at)


def test_two_issued_etk_with_different_batches_give_every_launch_path_one_run():
    """Две выданные ЭТК одной КБ с партиями 100 и 120, тиража в наборе нет: доска («Создать задание», «Запустить
    готовые», автоплан — `ready_cards`) и POST /tasks (`kb_runs`) сверяются с одним тиражом — партией последней выданной."""
    older = _card("КБ-ДВЕ", "100", datetime(2026, 9, 20, 9, 0))
    newer = _card("КБ-ДВЕ", "120", datetime(2026, 9, 21, 9, 0))
    for cards in ((older, newer), (newer, older)):
        ready = ready_cards(cards, ())
        assert len(ready) == 2
        assert {card.quantity for card in ready} == {120} == {kb_runs(cards, ())[kit_stage_key("591K.3", "КБ-ДВЕ")]}


def test_restoring_a_cancelled_task_of_a_closed_kb_checks_the_run(production_api):  # noqa: F811
    """«Вернуть в работу» сверяется с тиражом и у закрытой КБ (после склада / закрытый проект — к запуску не
    предлагается): тираж — из `kb_runs`, как у запуска, без фильтра «закрыто»."""
    client, _ = production_api
    issue_card("591K.3", "КБ-ЗАКР", OPS, run="10")
    factory = app.state.production_uow_factory
    cancelled = launch_production(_command(10, 10, item="КБ-ЗАКР"), factory())
    _as_master()
    gone = client.post(f"/api/production/tasks/{cancelled.id}/cancel", json={"version": cancelled.version, "cancelled": True})
    assert gone.status_code == 200, gone.text
    launch_production(_command(10, 10, item="КБ-ЗАКР"), factory())
    app.dependency_overrides[closed_kbs] = lambda: frozenset({kit_stage_key("591K.3", "КБ-ЗАКР")})
    try:
        assert "КБ-ЗАКР" not in {item["index"] for item in client.get("/api/production/launchable").json()["items"]}
        restored = client.post(f"/api/production/tasks/{cancelled.id}/cancel",
                               json={"version": gone.json()["task"]["version"], "cancelled": False})
    finally:
        app.dependency_overrides.pop(closed_kbs, None)

    assert restored.status_code == 422, restored.text
    assert restored.json()["detail"] == (
        f"Задание {cancelled.number} не вернуть в работу: по 591K.3 КБ-ЗАКР уже запущено 10 из тиража 10 шт, "
        "а в задании 10 шт")
