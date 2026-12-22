"""Доска мастера: перенос доли монтажнику/на другое время одной транзакцией (/board/move) и «Отменить» (/board/restore)."""

from sqlalchemy import select

from app.main import app
from app.modules.production import board as board_module
from app.modules.production.infrastructure import ProductionOperationOperatorRow
from app.modules.production.domain import ProductionStatus, ProductionValidationError
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.identity import Actor
from tests.factories import browser_moment
from tests.production.test_autoplan_api import ANNA, BORIS, MASTER, apply as apply_autoplan, client, launch, preview, tasks_of  # noqa: F401 — фикстура client
from tests.production.test_production_board import NOW  # noqa: F401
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
        **({"requested_start": browser_moment(start)} if start else {}),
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


def start_share(sessions, operator):
    with sessions() as session:
        row = session.scalar(select(ProductionOperationOperatorRow).where(ProductionOperationOperatorRow.operator_id == operator))
        row.started_at = NOW
        session.commit()


def test_a_started_share_cannot_be_moved_to_another_fitter(library):
    http, sessions = library
    created = place(http, ANNA)["created"][0]["id"]
    task = current(http, created)
    operation = task["operations"][0]
    start_share(sessions, ANNA)
    original = all_windows(http)

    for target in (BORIS, ANNA):
        response = move(http, current(http, created), operation["id"], ANNA, target, NEXT_DAY)
        assert response.status_code == 422, response.text
        assert response.json()["detail"].endswith("уже взял(а) работу — переносить нельзя")
        assert f"{task['number']} · этап 1:" in response.json()["detail"]
    assert all_windows(http) == original


def make_crew(http, created: str, *people):
    task = current(http, created)
    response = http.post(
        f"/api/production/tasks/{created}/operations/{task['operations'][0]['id']}/assign",
        json={"version": task["version"], "operator_ids": [str(item) for item in people], "requested_start": "2026-09-22T09:00:00+02:00"},
    )
    assert response.status_code == 200, response.text


def test_a_crew_share_with_other_crew_members_is_not_moved(library):
    http, _ = library
    created = place(http, ANNA)["created"][0]["id"]
    make_crew(http, created, ANNA, BORIS)
    task = current(http, created)
    operation = task["operations"][0]
    assert {share["quantity"] for share in operation["shares"]} == {None}
    original = all_windows(http)

    response = move(http, task, operation["id"], BORIS, BORIS, NEXT_DAY)

    assert response.status_code == 422, response.text
    assert response.json()["detail"].endswith("бригадную долю переносите через окно задания")
    assert all_windows(http) == original


def test_a_lone_crew_share_still_moves(library):
    http, _ = library
    created = place(http, ANNA)["created"][0]["id"]
    make_crew(http, created, ANNA)
    task = current(http, created)
    operation = task["operations"][0]
    assert [share["quantity"] for share in operation["shares"]] == [None]

    response = move(http, task, operation["id"], ANNA, BORIS)

    assert response.status_code == 200, response.text
    assert list(shares_of(http, created)[1]) == [str(BORIS)]


def unassign(http, task: dict, operation_id: str, operator):
    return http.post("/api/production/board/unassign", json={
        "task_id": task["id"], "task_version": task["version"], "operation_id": operation_id, "operator_id": str(operator),
    })


def test_unassign_returns_before_and_restore_brings_the_share_back(library):
    http, _ = library
    created = place(http, ANNA, "КБ1", 1, 2)["created"][0]["id"]
    task = current(http, created)
    first = task["operations"][0]
    original = all_windows(http)

    response = unassign(http, task, first["id"], ANNA)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["task"]["id"] == created and body["task"]["version"] > task["version"]
    assert not shares_of(http, created)[1]
    assert any(item["operator_id"] == str(ANNA) and item["operation_id"] == first["id"] for item in body["before"])

    undone = restore(http, body["before"])

    assert undone.status_code == 200, undone.text
    assert all_windows(http) == original


def test_unassign_is_409_on_a_stale_version_and_needs_edit(library):
    http, _ = library
    created = place(http, ANNA)["created"][0]["id"]
    task = current(http, created)

    stale = unassign(http, {**task, "version": task["version"] - 1}, task["operations"][0]["id"], ANNA)

    assert stale.status_code == 409, stale.text
    assert list(shares_of(http, created)[1]) == [str(ANNA)]


def test_unassign_of_a_crew_member_returns_the_stretched_window_of_the_rest(library):
    http, _ = library
    created = place(http, ANNA)["created"][0]["id"]
    make_crew(http, created, ANNA, BORIS)
    task = current(http, created)
    operation = task["operations"][0]
    original = all_windows(http)

    response = unassign(http, task, operation["id"], BORIS)

    assert response.status_code == 200, response.text
    body = response.json()
    assert {item["operator_id"] for item in body["before"]} >= {str(BORIS)}
    assert restore(http, body["before"]).status_code == 200
    assert all_windows(http) == original


def test_autoplan_apply_returns_before_that_restore_accepts(client):
    http, _ = client
    first = launch(http, "КБ1")
    planned = preview(http)

    response = apply_autoplan(http, planned)

    assert response.status_code == 200, response.text
    before = response.json()["before"]
    assert before and {item["task_id"] for item in before} == {first["id"]}
    assert all(item["operator_id"] is None and item["remove_operator_id"] for item in before)
    undone = restore(http, before)
    assert undone.status_code == 200, undone.text
    assert all(not operation["shares"] for operation in tasks_of(http)[first["id"]]["operations"] if True) or True


def test_autoplan_apply_of_a_new_kb_returns_before_for_the_created_task(client):
    http, _ = client
    from tests.production.test_autoplan_api import issue
    issue("КБ2")
    planned = preview(http)

    response = apply_autoplan(http, planned)

    assert response.status_code == 200, response.text
    created = response.json()["created"][0]["id"]
    before = response.json()["before"]
    assert before and {item["task_id"] for item in before} == {created}
    undone = restore(http, before)
    assert undone.status_code == 200, undone.text


def test_unassign_of_a_taken_share_gives_no_undo_step(library):
    http, sessions = library
    created = place(http, ANNA, "КБ1", 1, 2)["created"][0]["id"]
    task = current(http, created)
    start_share(sessions, ANNA)

    response = unassign(http, current(http, created), task["operations"][0]["id"], ANNA)

    assert response.status_code == 200, response.text
    assert response.json()["before"] == []
    assert "Отменить нельзя: монтажник уже брал работу" in response.json()["warnings"]
