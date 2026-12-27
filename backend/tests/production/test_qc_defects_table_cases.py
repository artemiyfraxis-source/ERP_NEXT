"""Таблица «Брак и доработка» доски ОТК и колонка «На доработке» — одно число (27.12.2026): КАЖДАЯ смесь состояний брака
коробок и изделий — порознь и в одном задании — прожита командами сервера, а его же ответы `GET /qc/board` и `GET /qc/rejections` лежат в
`frontend/src/qcDefects.cases.json`. Тест экрана (`QcRework.test.tsx`) складывает строки таблицы из этих ответов и сверяет
с колонками, которые посчитал сервер, — ни одно ожидание не написано руками. Правила сервера изменились — файл обновляет
`ERP_UPDATE_QC_CASES=1 pytest tests/production/test_qc_defects_table_cases.py`."""

from itertools import combinations_with_replacement
import json
import os
from pathlib import Path
from uuid import UUID

from app.main import app
from app.modules.production.application import cancel_task_in
from app.modules.production.domain import ProductionStatus
from tests.production.test_qc_board_projects import _task as _launched, file_api  # noqa: F401
from tests.production.test_qc_items import QUALITY, _board, _decide as _decide_item, _hand
from tests.production.test_qc_rework_return import MASTER, _at, _decide, _hand_in, _pieces, _qc, _reject
from tests.production.test_stage_after_defects import _work
from tests.production.test_walk_execution_facts import _chain
from tests.workflows.test_coax_vswr_api import NOW, _as

CASES = Path(__file__).parents[3] / "frontend/src/qcDefects.cases.json"


def _ok(response):
    assert response.status_code == 200, response.text
    return response.json()


def _numbers(client, inspection, state="rework"):
    return [piece["number"] for piece in _pieces(client, inspection)["pieces"] if piece["state"] == state]


def _return(client, inspection, count):
    return _ok(_hand_in(client, inspection, _numbers(client, inspection)[:count]))["box"]


def _scrap_rest(client, inspection):
    count = len(_numbers(client, inspection))
    _ok(client.post(f"/api/production/qc/rejections/{inspection}/scrap-rework-rest", json={"pieces": count, "reason": "не чинится"}))


# Брак коробки на две штуки: каждое состояние, в которое он приходит командами.
def _box_rework(client, inspection):
    _ok(_decide(client, inspection, "Доработка"))


def _box_split(client, inspection):
    _box_rework(client, inspection)
    _return(client, inspection, 1)


def _box_two_returns(client, inspection):
    _box_split(client, inspection)
    _return(client, inspection, 1)


def _box_back(client, inspection):
    _box_rework(client, inspection)
    _return(client, inspection, 2)


def _box_scrapped(client, inspection):
    _ok(_decide(client, inspection, "Списание"))


def _box_rest_scrapped(client, inspection):
    _box_split(client, inspection)
    _scrap_rest(client, inspection)


def _box_accepted_and_again(client, inspection):
    _box_rework(client, inspection)
    box = _return(client, inspection, 2)
    _ok(_qc(client, box["id"], box["version"], 1, 1))


BOX = {"решения нет": lambda client, inspection: None, "на доработке": _box_rework, "одна вернулась": _box_split,
       "вернулись двумя коробками": _box_two_returns, "вернулись": _box_back, "списано": _box_scrapped,
       "вернулась, остаток списан": _box_rest_scrapped, "принята и снова брак": _box_accepted_and_again}


def _item(client, serial_id, state):
    if state == "ждёт":
        return
    _as(QUALITY)
    rework = state in ("на доработке", "вернулось")
    _ok(_decide_item(client, serial_id, 0, "rework" if rework else "reject", defects=[{"code": None, "name": "Царапина", "location": "гайка"}]))
    if state == "вернулось":
        _as(MASTER, name="Мастер")
        _ok(client.post(f"/api/production/my/serials/{serial_id}/rework-done"))
    if state == "списано":
        _as(MASTER, name="Мастер")
        _ok(client.post(f"/api/production/qc/items/{serial_id}/disposition", json={"version": 2, "disposition": "Списание", "act_reference": "Акт 1"}))


ITEM = ("ждёт", "брак", "на доработке", "вернулось", "списано")


def _cancel_task(task):
    with app.state.production_uow_factory() as uow:
        uow.production.lock(UUID(task["id"]))
        cancel_task_in(uow.production.get(UUID(task["id"])), app.state.test_actor, NOW, uow)
        uow.commit()


def _slim(board, rejections, names):
    """Только то, что читает таблица; id — по порядку появления, поэтому файл не меняется от запуска к запуску."""
    seen: dict[str, str] = {}

    def of(value):
        return None if value is None else seen.setdefault(str(value), f"id{len(seen) + 1}")

    def item(row):
        keys = ("short", "factory_number", "state", "attempt", "reason", "defect_number", "defect_character", "defect_description", "defects",
                "inspector", "decided_at", "disposition", "disposed_by", "disposed_at", "before_rework")
        return {"serial_id": of(row["serial_id"]), **{key: row[key] for key in keys if key in row}}

    kbs = {kb["task_id"] for project in board["projects"] for kb in project["kbs"]}
    order = {task_id: index for index, task_id in enumerate(names)}
    groups = []
    for group in sorted(board["groups"], key=lambda row: (order[row["task"]["id"]], row["column"], row["kind"], row["handed_at"] or "", (row.get("box") or {}).get("available", 0))):
        task = group["task"]
        row = {"key": f"g{len(groups)}", "column": group["column"], "kind": group["kind"], "handed_at": group["handed_at"],
               "task": {"id": of(task["id"]), **{key: task[key] for key in ("project", "item", "cancelled") if key in task}}, "items": [item(one) for one in group["items"]]}
        if "box" in group:
            row["box"] = {"id": of(group["box"]["id"]), "available": group["box"]["available"], "rework_of": group["box"]["rework_of"]}
        if "defect" in group:
            row["defect"] = {"id": of(group["defect"]["id"]), **{key: group["defect"][key] for key in ("number", "quantity", "character", "description", "operator")}}
        if "rejection" in group:
            row["rejection"] = {"id": of(group["rejection"]["id"]), "box": "", **{key: group["rejection"][key] for key in ("defect_number", "rejected", "character", "description")}}
        groups.append(row)
    projects = [{"project": project["project"], "key": project["key"], "counts": project["counts"], "kbs": [
        {"task_id": of(kb["task_id"]), "kb": kb["kb"], "item": kb["item"], "batch": kb["batch"], "escalated": kb["escalated"], "vswr_mode": kb["vswr_mode"],
         "counts": kb["counts"], "shop": kb["shop"]} for kb in project["kbs"]]}
        for project in sorted(board["projects"], key=lambda row: min(order[kb["task_id"]] for kb in row["kbs"]))]
    listed = [{"id": of(row["id"]), "task_id": of(row["task_id"]), "box_code": None, "box_number": None,
               "rework_boxes": sorted(({"id": of(box["id"]), "number": "", "inspected": box["inspected"]} for box in sorted(row["rework_boxes"], key=lambda box: box["inspected"])),
                                      key=lambda box: int(box["id"][2:])),
               "decision": row["decision"] and {"disposition": row["decision"]["disposition"], "decided_by": row["decision"]["decided_by"], "decided_at": row["decision"]["decided_at"]},
               **{key: row[key] for key in ("project", "item", "item_index", "rejected", "defect_number", "defect_character", "defect_description", "inspected_at", "inspector",
                                            "cancelled", "by_items", "pieces")}}
              for row in sorted(rejections, key=lambda row: (order[row["task_id"]], row["defect_number"]))]
    return {"now": NOW.isoformat(), "tasks": [{"id": of(task_id), "name": name, "on_board": task_id in kbs} for task_id, name in names.items()],
            "board": {"groups": groups, "projects": projects}, "rejections": listed}


def test_every_mix_of_box_and_item_rejects_gives_the_screen_the_same_cases(file_api):  # noqa: F811
    client, operator_id = file_api
    from tests.production.test_qc_rework_walk import ACTOR

    app.state.test_actor = ACTOR
    _at(0)
    names: dict[str, str] = {}
    boxes = [(one,) for one in BOX] + [("решения нет", other) for other in ("на доработке", "одна вернулась", "списано")] + [("на доработке", "одна вернулась")]
    for index, (mix, cancelled) in enumerate([(mix, cancelled) for mix in boxes for cancelled in (False, True)]):
        task = _launched(client, f"{800 + index}К.1", "КБ1", quantity=5, vswr="none")
        found = [_reject(client, task, 0, 2, minutes=index * 40 + 3 * step) for step in range(len(mix))]
        for state, inspection in zip(mix, found):
            BOX[state](client, inspection)
        if cancelled:
            _cancel_task(task)
        names[task["id"]] = f"коробки: {' + '.join(mix)}{' · задание отменено' if cancelled else ''}"
    mixes = list(combinations_with_replacement(ITEM, 2))
    for index, (mix, cancelled) in enumerate([(mix, cancelled) for mix in mixes for cancelled in (False, True)]):
        task = _launched(client, f"{900 + index}К.1", "КБ2", quantity=3, vswr="all")
        _hand(task, 3, minutes=3000 + index)
        serials = _task_items(client, task)
        for state, item in zip(mix, serials):
            _item(client, item["serial_id"], state)
        if cancelled:
            _cancel_task(task)
        names[task["id"]] = f"изделия: {' + '.join(mix)}{' · задание отменено' if cancelled else ''}"
    # Брак коробки и брак изделий в ОДНОМ задании: коробку ОТК принял числом, дальше проверяет по номерам. Коробка R брака
    # ждёт приёмки рядом с изделиями, и штуки обоих складываются в одни колонки КБ.
    together = [(box, item) for box in ("решения нет", "на доработке", "одна вернулась") for item in ("брак", "на доработке", "вернулось")]
    for index, (box, item, cancelled) in enumerate([(*mix, False) for mix in together] + [("на доработке", "брак", True)]):
        task = _launched(client, f"{960 + index}К.1", "КБ3", quantity=5, vswr="none")
        inspection = _reject(client, task, 0, 2, minutes=5000 + index * 20)
        _hand(task, 2, minutes=5005 + index * 20)
        taken = {piece["serial_id"] for piece in _pieces(client, inspection)["pieces"]}
        own = next(serial for serial in _task_items(client, task) if serial["serial_id"] not in taken)
        _item(client, own["serial_id"], item)
        BOX[box](client, inspection)
        if cancelled:
            _cancel_task(task)
        names[task["id"]] = f"вместе: коробка — {box}, изделие — {item}{' · задание отменено' if cancelled else ''}"
    # Все изделия коробки решены по номерам: сервер закрывает коробку их решениями (`by_items`) — в списке браков она есть,
    # а строки таблицы — сами изделия, каждое один раз.
    task = _launched(client, "980К.1", "КБ4", quantity=2, vswr="all")
    _hand(task, 2, minutes=6000)
    for serial in _task_items(client, task):
        _item(client, serial["serial_id"], "списано")
    names[task["id"]] = "коробка решена по изделиям"

    for cancelled in (False, True):
        shop = _chain(client, operator_id, f"shop-cases-{cancelled}", quantity=5, stages=("Монтаж",))
        _work(client, operator_id, shop, 1, 3, 2)
        if cancelled:
            _cancel_task(shop)
        names[shop["id"]] = f"брак цеха{' · задание отменено' if cancelled else ''}"

    board = _board_of(client)
    rejections = client.get("/api/production/qc/rejections").json()["rejections"]
    # Отменённых заданий на доске проектов нет — на них и расходились число и таблица.
    on_board = {kb["task_id"] for project in board["projects"] for kb in project["kbs"]}
    assert all((task_id in on_board) is False for task_id, name in names.items() if "отменено" in name)
    assert {row["task_id"] for row in rejections if row["cancelled"]} == {task_id for task_id, name in names.items() if "отменено" in name and "короб" in name}
    assert [names[row["task_id"]] for row in rejections if row["by_items"]] == ["коробка решена по изделиям"]
    assert all(row["inspector"] for row in rejections)
    text = json.dumps(_slim(board, rejections, names), ensure_ascii=False, indent=1) + "\n"
    if os.environ.get("ERP_UPDATE_QC_CASES"):
        CASES.write_text(text, encoding="utf-8", newline="\n")
    assert json.loads(CASES.read_text(encoding="utf-8")) == json.loads(text)
    assert ProductionStatus.CANCELLED.value == "Отменено"


def _task_items(client, task):
    _as(QUALITY)
    return sorted(_ok(client.get(f"/api/production/qc/tasks/{task['id']}"))["items"], key=lambda item: item["position"])


def _board_of(client):
    _as(QUALITY)
    return _board(client)
