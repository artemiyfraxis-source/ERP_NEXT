"""Планируемый момент с экрана несёт пояс. Вкладка, открытая до перехода цеха с Москвы на Берлин, шлёт прежние часы без
пояса: «12:00» значило 10:00 нынешних — такой старт отклоняется 422 одной фразой «Обновите страницу…» на каждом входе, а
моменты «+01:00», «+02:00» и «Z» одного мгновения дают одно и то же место в плане. «Отменить» доски (/board/restore)
возвращает строки самого сервера и пояса не требует."""

from datetime import datetime
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.shared.clock import shop_now
from app.shared.zoned_moment import STALE_PAGE
from tests.production import test_cutting_groups as cutting
from tests.production import test_machine_load_api as load
from tests.production.test_autoplan_api import ANNA, BORIS, client  # noqa: F401 — фикстура client под library
from tests.production.test_board_move import place, restore, shares_of
from tests.production.test_dispatch import at, launch_from_card
from tests.production.test_production_board import board, future_items, issue_route, library  # noqa: F401
from tests.production.test_api import production_api  # noqa: F401 — фикстура
from tests.production.test_machine_load_api import client as press_client  # noqa: F401 — фикстура: пресс с двумя единицами

OLD_TAB = "2026-09-22T12:00"                                    # часы прежнего пояса, без пояса в строке
SAME = ["2026-09-22T11:00:00+01:00", "2026-09-22T12:00:00+02:00", "2026-09-22T10:00:00Z"]   # 12:00 по времени цеха
SHOWN = "2026-09-22T12:00"
T, O, P = uuid4(), uuid4(), uuid4()

NAIVE = {
    "assign, проверка": (f"/api/production/tasks/{T}/operations/{O}/assign",
                         {"version": 1, "operator_ids": [str(P)], "dry": True, "requested_start": OLD_TAB}),
    "assign, запись": (f"/api/production/tasks/{T}/operations/{O}/assign",
                       {"version": 1, "operator_ids": [str(P)], "requested_start": OLD_TAB}),
    "share": (f"/api/production/tasks/{T}/operations/{O}/share",
              {"version": 1, "operator_id": str(P), "requested_start": OLD_TAB}),
    "board/assign": ("/api/production/board/assign",
                     {"operator_id": str(P), "requested_start": OLD_TAB, "items": [
                         {"task_id": str(T), "task_version": 1, "operation_id": str(O)}]}),
    "board/move": ("/api/production/board/move",
                   {"operation_id": str(O), "task_id": str(T), "task_version": 1, "from_operator_id": str(P),
                    "to_operator_id": str(uuid4()), "requested_start": OLD_TAB}),
    "cutting": (f"/api/production/cutting-groups/{T}/assign",
                {"version": 1, "operator_ids": [str(P)], "requested_start": OLD_TAB}),
    "check, начало": ("/api/production/machine-load/check",
                      {"task_id": str(T), "operation_id": str(O), "start": OLD_TAB, "finish": SAME[1]}),
    "check, конец": ("/api/production/machine-load/check",
                     {"task_id": str(T), "operation_id": str(O), "start": SAME[1], "finish": "2026-09-22T15:00"}),
}


@pytest.mark.parametrize("case", NAIVE)
def test_a_zone_less_planned_moment_asks_to_reload_the_page(production_api, case):
    http, _ = production_api
    path, body = NAIVE[case]
    response = http.post(path, json=body)
    assert response.status_code == 422 and response.json() == {"detail": STALE_PAGE}, response.text
    assert STALE_PAGE == "Обновите страницу: версия системы изменилась"


def test_the_refusal_never_comes_before_the_right_to_plan():
    path, body = NAIVE["assign, запись"]
    assert TestClient(app).post(path, json=body).status_code == 401


@pytest.mark.parametrize("sent", SAME)
def test_stage_assign_and_share_read_one_instant(production_api, sent):
    http, operator = production_api
    app.dependency_overrides[shop_now] = lambda: at(22, 9)
    task = launch_from_card(http, "zone", "П3-0001", "КБ1", 10, [("OP-01", "Резка", 60, 0)]).json()["task"]
    url = f"/api/production/tasks/{task['id']}/operations/{task['operations'][0]['id']}"
    dry = http.post(url + "/assign", json={"version": task["version"], "operator_ids": [str(operator)], "dry": True,
                                           "requested_start": sent})
    assert dry.status_code == 200 and dry.json()["plan"]["start"].startswith(SHOWN), dry.text
    saved = http.post(url + "/assign", json={"version": task["version"], "operator_ids": [str(operator)],
                                             "requested_start": sent})
    assert saved.status_code == 200 and saved.json()["plan"]["start"].startswith(SHOWN), saved.text
    share = http.post(url + "/share", json={"version": saved.json()["task"]["version"], "operator_id": str(operator),
                                            "requested_start": sent})
    assert share.status_code == 200 and share.json()["plan"]["start"].startswith(SHOWN), share.text


@pytest.mark.parametrize("sent", SAME)
def test_board_assign_and_move_read_one_instant_and_undo_needs_no_zone(library, sent):  # noqa: F811
    http, _ = library
    issue_route("КБ7")
    future = next(item for item in board(http)["future"] if item["item"] == "КБ7")
    placed = http.post("/api/production/board/assign", json={
        "operator_id": str(ANNA), "items": future_items(future, 1), "requested_start": sent})
    assert placed.status_code == 200 and placed.json()["placed"][0]["start"].startswith(SHOWN), placed.text

    created = place(http, BORIS)["created"][0]["id"]
    task = next(item for item in http.get("/api/production/tasks").json()["tasks"] if item["id"] == created)
    operation = task["operations"][0]["id"]
    original = shares_of(http, created)[1][str(BORIS)]
    moved = http.post("/api/production/board/move", json={
        "operation_id": operation, "task_id": created, "task_version": task["version"],
        "from_operator_id": str(BORIS), "to_operator_id": str(BORIS), "requested_start": sent})
    assert moved.status_code == 200, moved.text
    assert shares_of(http, created)[1][str(BORIS)][0].startswith(SHOWN)
    before = moved.json()["before"]
    assert datetime.fromisoformat(before[0]["start"]).tzinfo is None   # SQLite: «было» самого сервера — без пояса
    undone = restore(http, before)
    assert undone.status_code == 200, undone.text
    assert shares_of(http, created)[1][str(BORIS)][:2] == original[:2]


@pytest.mark.parametrize("sent", SAME)
def test_a_cutting_group_reads_one_instant(production_api, sent):
    http, operator = production_api
    cutting.batch(http, [cutting.issue("КБ1")])
    group = cutting.groups(http)[0]
    assigned = http.post(f"/api/production/cutting-groups/{group['id']}/assign", json={
        "version": group["version"], "operator_ids": [str(operator)], "requested_start": sent})
    assert assigned.status_code == 200, assigned.text
    starts = [share["planned_start"] for task in http.get("/api/production/tasks").json()["tasks"]
              for item in task["operations"] for share in item["shares"] if share["planned_start"]]
    assert starts and min(starts).startswith(SHOWN)


@pytest.mark.parametrize("sent", SAME)
def test_the_machine_check_reads_one_instant(press_client, sent):
    http = press_client
    load.put(http, load.launch(http, "КБ1"), load.ANNA, "2026-09-22T12:00")
    load.put(http, load.launch(http, "КБ2"), load.BORIS, "2026-09-22T12:00")
    third = load.launch(http, "КБ3")
    operation = next(item for item in third["operations"] if item["code"] == "PRS")
    body = {"task_id": third["id"], "operation_id": operation["id"], "operator_id": str(load.VERA), "quantity": 50,
            "start": sent, "finish": "2026-09-22T12:05:00+02:00"}
    answer = http.post("/api/production/machine-load/check", json=body)
    assert answer.status_code == 200 and "22.09 12:00–" in answer.json()["conflicts"][0]["text"], answer.text
