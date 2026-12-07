"""Доска мастера: перенос доли монтажнику/на другое время одной транзакцией (/board/move) и «Отменить» (/board/restore)."""

from app.main import app
from app.modules.production import board as board_module
from app.modules.production.domain import ProductionStatus, ProductionValidationError
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.identity import Actor
from tests.production.test_autoplan_api import ANNA, BORIS, MASTER, client, tasks_of  # noqa: F401 — фикстура client
from tests.production.test_production_board import assign, board, future_items, issue_route, library  # noqa: F401

NEXT_DAY = "2026-09-23T09:00:00"
STALE = "Доска изменилась, отменить нельзя — обновите"


def place(http, operator, index="КБ1", *positions):
    """Новое задание по КБ: операции positions (по умолчанию 1) встают монтажнику; возвращает ответ /assign."""
    issue_route(index)
    future = next(item for item in board(http)["future"] if item["item"] == index)
    response = assign(http, operator, future_items(future, *(positions or (1,))))
    assert response.status_code == 200, response.text
    return response.json()


def shares_of(http, task_id: str) -> dict[int, dict[str, tuple[str, str, int | None]]]:
    """position → {operator_id: (start, finish, quantity)}."""
    task = tasks_of(http)[task_id]
    return {
        operation["position"]: {
            share["operator_id"]: (share["planned_start"], share["planned_finish"], share["quantity"])
            for share in operation["shares"]
        } for operation in task["operations"]
    }


def all_windows(http) -> dict:
    return {
        (task_id, position, operator): window
        for task_id in tasks_of(http) for position, shares in shares_of(http, task_id).items()
        for operator, window in shares.items()
    }


def move(http, task: dict, operation_id: str, source, target, start=None):
    return http.post("/api/production/board/move", json={
        "operation_id": operation_id, "task_id": task["id"], "task_version": task["version"],
        "from_operator_id": str(source), "to_operator_id": str(target),
        **({"requested_start": start} if start else {}),
    })


def restore(http, before: list[dict]):
    versions = {item["task_id"]: item["task_version"] for item in before}
    return http.post("/api/production/board/restore", json={
        "items": before, "expected": [{"task_id": key, "task_version": value} for key, value in versions.items()],
    })


def current(http, task_id: str) -> dict:
    return tasks_of(http)[task_id]


def test_move_person_to_person_is_one_unit_and_keeps_pieces(library):
    http, _ = library
    created = place(http, ANNA, "КБ1", 1)["created"][0]["id"]
    task = current(http, created)
    operation = task["operations"][0]
    quantity = operation["shares"][0]["quantity"]

    response = move(http, task, operation["id"], ANNA, BORIS)

    assert response.status_code == 200, response.text
    body = response.json()
    [placed] = body["placed"]
    assert placed["operation_id"] == operation["id"] and placed["quantity"] == quantity
    shares = shares_of(http, created)[1]
    assert list(shares) == [str(BORIS)] and shares[str(BORIS)][2] == quantity
    # Задание не отменено, хотя Анна была единственной.
    assert current(http, created)["status"] == ProductionStatus.RUNNING.value
    # before: прежняя доля Анны и «доли Бориса не было» (при отмене её снимают).
    [old] = [item for item in body["before"] if item["operator_id"]]
    [new] = [item for item in body["before"] if not item["operator_id"]]
    assert old["operator_id"] == str(ANNA) and old["task_version"] == body["tasks"][0]["version"]
    assert old["quantity"] == quantity and new["remove_operator_id"] == str(BORIS)


def test_failed_place_step_keeps_the_original_share(library, monkeypatch):
    http, _ = library
    created = place(http, ANNA)["created"][0]["id"]
    task = current(http, created)
    original = all_windows(http)

    def broken(*args, **kwargs):
        raise ProductionValidationError("не встало")

    monkeypatch.setattr(board_module, "place_share", broken)
    response = move(http, task, task["operations"][0]["id"], ANNA, BORIS)

    assert response.status_code == 422 and "не встало" in response.text
    assert all_windows(http) == original
    assert current(http, created)["version"] == task["version"] and current(http, created)["status"] == ProductionStatus.RUNNING.value


def test_same_person_reschedule_moves_the_window(library):
    http, _ = library
    created = place(http, ANNA)["created"][0]["id"]
    task = current(http, created)
    first = shares_of(http, created)[1][str(ANNA)]

    response = move(http, task, task["operations"][0]["id"], ANNA, ANNA, NEXT_DAY)

    assert response.status_code == 200, response.text
    moved = shares_of(http, created)[1][str(ANNA)]
    assert moved[0].startswith("2026-09-23T09:00") and moved[2] == first[2]
    [before] = response.json()["before"]
    assert (before["start"], before["finish"], before["operator_id"]) == (first[0], first[1], str(ANNA))


def test_stale_task_version_is_409_and_nothing_changes(library):
    http, _ = library
    created = place(http, ANNA)["created"][0]["id"]
    task = current(http, created)
    original = all_windows(http)

    response = move(http, {**task, "version": task["version"] - 1}, task["operations"][0]["id"], ANNA, BORIS)

    assert response.status_code == 409, response.text
    assert all_windows(http) == original


def test_move_and_restore_need_production_edit(library):
    http, _ = library
    created = place(http, ANNA)["created"][0]["id"]
    task = current(http, created)
    master = app.dependency_overrides[authenticated_principal]
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=MASTER, name="Мастер", department="Производство"), email="master@example.test",
        roles=frozenset({"staff"}), permissions={"production": "view"},
    )
    try:
        moved = move(http, task, task["operations"][0]["id"], ANNA, BORIS)
        restored = http.post("/api/production/board/restore", json={
            "items": [{"task_id": created, "operation_id": task["operations"][0]["id"]}],
            "expected": [{"task_id": created, "task_version": task["version"]}],
        })
    finally:
        app.dependency_overrides[authenticated_principal] = master

    assert moved.status_code == 403 and restored.status_code == 403
    assert list(shares_of(http, created)[1]) == [str(ANNA)]


def test_restore_returns_every_reflowed_window(library):
    http, _ = library
    # У Анны стоит работа по КБ1; Борис держит КБ2. Перенос КБ2 Борис → Анна на то же время сдвигает работу Анны по КБ1.
    first = place(http, ANNA, "КБ1")["created"][0]["id"]
    second = place(http, BORIS, "КБ2")["created"][0]["id"]
    original = all_windows(http)
    task = current(http, second)

    response = move(http, task, task["operations"][0]["id"], BORIS, ANNA, "2026-09-22T09:00:00")

    assert response.status_code == 200, response.text
    body = response.json()
    assert all_windows(http) != original
    assert {item["task_id"] for item in body["before"]} == {first, second}

    undone = restore(http, body["before"])

    assert undone.status_code == 200, undone.text
    assert all_windows(http) == original
    # Отмена сама отменяема: её before — то, что было после переноса.
    assert {item["task_id"] for item in undone.json()["before"]} == {first, second}


def test_restore_is_409_after_a_later_change(library):
    http, _ = library
    created = place(http, ANNA)["created"][0]["id"]
    task = current(http, created)
    done = move(http, task, task["operations"][0]["id"], ANNA, BORIS)
    assert done.status_code == 200, done.text
    # Кто-то ещё поменял задание после переноса.
    again = move(http, current(http, created), task["operations"][0]["id"], BORIS, ANNA)
    assert again.status_code == 200, again.text
    after = all_windows(http)

    response = restore(http, done.json()["before"])

    assert response.status_code == 409 and response.json()["detail"] == STALE
    assert all_windows(http) == after


def test_restore_of_an_assign_removes_the_share(library):
    http, _ = library
    body = place(http, ANNA, "КБ1", 1, 2)
    created = body["created"][0]["id"]
    assert len(body["before"]) == 2 and all(item["operator_id"] is None for item in body["before"])
    assert {item["remove_operator_id"] for item in body["before"]} == {str(ANNA)}

    response = restore(http, body["before"])

    assert response.status_code == 200, response.text
    assert all(not shares for shares in shares_of(http, created).values())
    # Задание без исполнителей и без работы отменено, а не удалено: КБ снова к запуску.
    assert current(http, created)["status"] == ProductionStatus.CANCELLED.value
    assert [item["item"] for item in board(http)["future"]] == ["КБ1"]


def test_restore_recreates_a_removed_share_with_its_window(library):
    http, _ = library
    created = place(http, ANNA)["created"][0]["id"]
    task = current(http, created)
    original = all_windows(http)
    done = move(http, task, task["operations"][0]["id"], ANNA, BORIS)
    assert done.status_code == 200, done.text

    response = restore(http, done.json()["before"])

    assert response.status_code == 200, response.text
    assert all_windows(http) == original
    assert list(shares_of(http, created)[1]) == [str(ANNA)]
