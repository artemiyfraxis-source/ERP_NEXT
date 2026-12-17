"""Доска мастера: порядок ПФ при назначении (обход 17.12, PROD-04). Потребитель раньше входа и вход без плана —
предупреждения в ответе (на время испытаний не запрет), выполненный вход готов."""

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
    notes = [line for line in response.json()["warnings"] if "ПФ 2 уже стоит раньше конца ПФ 1" in line]
    # Вход встаёт с «сейчас», потребитель уже стоит с «сейчас»: потребитель раньше конца входа.
    assert notes, response.json()["warnings"]


def test_ordered_chain_has_no_precedence_warning(library):
    http, _ = library
    body = place(http, ANNA, "КБ1", 1, 2)
    assert not [line for line in body["warnings"] if "ПФ" in line and ("раньше" in line or "ещё не назначен" in line)], body["warnings"]
