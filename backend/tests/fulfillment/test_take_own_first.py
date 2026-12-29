"""«Взять», «Набрать найденное» и список «Ждёт поставки» тратят склад одинаково (29.12.2026): сначала резерв самой заявки —
на какой бы партии он ни лежал, — потом свободное по ГРН. Иначе «Взять» забирало свободную партию, резерв простаивал, и список
тут же писал другому проекту «не хватает», хотя склада хватало обоим."""

import random
from decimal import Decimal
from uuid import uuid4

import pytest

from app.modules.fulfillment.application import own_first
from tests.fulfillment.test_pick_api import env, lot  # noqa: F401
from tests.fulfillment.test_pick_regressions import _cover, _hold
from tests.fulfillment.test_shortage import ITEM, order

MINE, OTHER = "728К.2", "901К.1"
WAYS = ("take-items", "take-lines", "bind-found")


def lines(client, project: str = "") -> list[tuple[dict, dict]]:
    return [(request, line) for request in client.get("/api/issues").json()["requests"] for line in request["lines"]
            if line["article"] == ITEM and request["purpose"].startswith(project)]


def pick(client, way: str, project: str):
    versions = {request["id"]: request["version"] for request, _line in lines(client)}
    if way == "bind-found":
        return client.post(f"/api/issues/projects/{project}/bind-found", json={"versions": versions})
    if way == "take-items":
        return client.post(f"/api/issues/projects/{project}/take-items", json={
            "items": [{"article": ITEM, "name": "Корпус", "unit": "шт"}], "versions": versions})
    return client.post("/api/issues/take-lines", json={"versions": versions, "lines": [
        {"request_id": request["id"], "line_id": line["id"]} for request, line in lines(client, project) if not line["lot"]]})


def held(client, project: str) -> dict[str, Decimal]:
    result: dict[str, Decimal] = {}
    for _request, line in lines(client, project):
        if line["lot"]:
            result[line["lot"]["grn"]] = result.get(line["lot"]["grn"], Decimal(0)) + Decimal(line["reserved"])
    return result


def lacking(client) -> dict[str, Decimal]:
    """Проект → сколько ему не хватает."""
    names = {request["id"]: request["purpose"].split(" · ")[0] for request, _line in lines(client)}
    result = dict.fromkeys(names.values(), Decimal(0))
    for row in client.get("/api/issues/shortage").json()["lines"]:
        if row["article"] == ITEM:
            result[names[row["request_id"]]] += Decimal(row["quantity"])
    return result


@pytest.mark.parametrize("own", ["cover", "kit"])
@pytest.mark.parametrize("way", WAYS)
def test_the_own_reserve_on_the_second_lot_is_taken_before_the_free_first(env, way, own):
    client, factory, sessions = env
    order(client, f"{MINE} · КБ1 · Жгут", (ITEM, "Корпус", "10", "шт"), deadline="2026-12-01")
    order(client, f"{OTHER} · КБ1 · Жгут", (ITEM, "Корпус", "10", "шт"))
    lot(factory, "FRX.26.0000001", "10", article=ITEM, name="Корпус")
    mine = lot(factory, "FRX.26.0000002", "10", article=ITEM, name="Корпус")
    _cover(sessions, factory, mine, "10", project=MINE) if own == "cover" else _hold(factory, mine.id, "КБ1", "10", project=MINE)
    assert lacking(client) == {MINE: 0, OTHER: 0}
    shown = next(item for item in client.get(f"/api/issues/projects/{MINE}/found").json()["items"] if item["article"] == ITEM)
    assert {row["grn"]: Decimal(row["take"]) for row in shown["lots"] if Decimal(row["take"])} == {"FRX.26.0000002": 10}

    assert pick(client, way, MINE).status_code == 200
    assert held(client, MINE) == {"FRX.26.0000002": 10}
    assert lacking(client) == {MINE: 0, OTHER: 0}
    assert pick(client, way, OTHER).status_code == 200
    assert held(client, OTHER) == {"FRX.26.0000001": 10}


@pytest.mark.parametrize("way", WAYS)
def test_the_free_lots_still_go_by_grn_after_the_own_reserve(env, way):
    """Своих 4 на третьей партии, остальное — свободное: первая до конца, потом вторая, у третьей свободное не тронуто."""
    client, factory, _sessions = env
    order(client, f"{MINE} · КБ1 · Жгут", (ITEM, "Корпус", "12", "шт"))
    for grn, quantity in (("FRX.26.0000001", "5"), ("FRX.26.0000002", "5"), ("FRX.26.0000003", "20")):
        last = lot(factory, grn, quantity, article=ITEM, name="Корпус")
    _hold(factory, last.id, "КБ1", "4", project=MINE)
    assert pick(client, way, MINE).status_code == 200
    assert held(client, MINE) == {"FRX.26.0000003": 4, "FRX.26.0000001": 5, "FRX.26.0000002": 3}


def test_the_printed_sheet_names_the_lots_the_pick_will_take(env):
    client, factory, _sessions = env
    request = order(client, f"{MINE} · КБ1 · Жгут", (ITEM, "Корпус", "12", "шт"))
    lot(factory, "FRX.26.0000001", "10", article=ITEM, name="Корпус")
    _hold(factory, lot(factory, "FRX.26.0000002", "10", article=ITEM, name="Корпус").id, "КБ1", "10", project=MINE)
    sheet = client.get(f"/api/issues/{request['id']}/print").json()["sheet"]
    grn, count = sheet["columns"].index("ГРН"), sheet["columns"].index("Набрать")
    printed = {row[grn]: Decimal(row[count].split()[0]) for row in sheet["rows"] if row[grn].startswith("FRX")}
    assert pick(client, "take-items", MINE).status_code == 200
    assert printed == held(client, MINE) == {"FRX.26.0000001": 2, "FRX.26.0000002": 10}


def test_a_lot_a_person_chose_is_taken_whatever_is_reserved_elsewhere(env):
    client, factory, _sessions = env
    order(client, f"{MINE} · КБ1 · Жгут", (ITEM, "Корпус", "10", "шт"))
    first = lot(factory, "FRX.26.0000001", "10", article=ITEM, name="Корпус")
    _hold(factory, lot(factory, "FRX.26.0000002", "10", article=ITEM, name="Корпус").id, "КБ1", "10", project=MINE)
    request, _line = lines(client, MINE)[0]
    taken = client.post(f"/api/issues/projects/{MINE}/take-items", json={
        "items": [{"article": ITEM, "name": "Корпус", "unit": "шт", "lot_id": str(first.id), "only_lot": True}],
        "versions": {request["id"]: request["version"]}})
    assert taken.status_code == 200, taken.text
    assert held(client, MINE) == {"FRX.26.0000001": 10}


def test_the_projects_reserve_is_left_to_the_kb_that_has_no_own(env):
    """У КБ1 на одной партии резерв техкарты и «Со склада» проекта: КБ1 берёт свой, «Со склада» остаётся КБ2."""
    client, factory, sessions = env
    order(client, f"{MINE} · КБ1 · Жгут", (ITEM, "Корпус", "5", "шт"))
    order(client, f"{MINE} · КБ2 · Жгут", (ITEM, "Корпус", "5", "шт"))
    item = lot(factory, "FRX.26.0000001", "10", article=ITEM, name="Корпус")
    _cover(sessions, factory, item, "5", project=MINE)
    _hold(factory, item.id, "КБ1", "5", project=MINE)
    assert pick(client, "take-items", MINE).status_code == 200
    assert held(client, MINE) == {"FRX.26.0000001": 10} and lacking(client) == {MINE: 0}


@pytest.mark.parametrize("way", ["take-lines", "bind-found"])
def test_a_kb_taken_alone_gets_the_lots_counted_for_it(env, way):
    """Партия А — 5 свободно, Б — 5 «Со склада» и 5 свободно: «Со склада» посчитано КБ1, а КБ2 — партия А; карточка КБ2
    («Набрать найденное» с доски) и её «Взять» берут А, а не Б."""
    client, factory, sessions = env
    order(client, f"{MINE} · КБ1 · Жгут", (ITEM, "Корпус", "5", "шт"))
    second = order(client, f"{MINE} · КБ2 · Жгут", (ITEM, "Корпус", "5", "шт"))
    lot(factory, "FRX.26.0000001", "5", article=ITEM, name="Корпус")
    _cover(sessions, factory, lot(factory, "FRX.26.0000002", "10", article=ITEM, name="Корпус"), "5", project=MINE)
    versions, line_id = {second["id"]: second["version"]}, second["lines"][1]["id"]
    if way == "bind-found":
        taken = client.post(f"/api/issues/projects/{MINE}/bind-found", json={"line_ids": [line_id], "versions": versions})
    else:
        taken = client.post("/api/issues/take-lines", json={"versions": versions, "lines": [
            {"request_id": second["id"], "line_id": line_id}]})
    assert taken.status_code == 200, taken.text
    assert held(client, MINE) == {"FRX.26.0000001": 5}
    assert pick(client, way, MINE).status_code == 200
    assert held(client, MINE) == {"FRX.26.0000001": 5, "FRX.26.0000002": 5}


def test_a_scanned_box_goes_first_and_the_rest_comes_from_the_own_reserve(env):
    client, factory, _sessions = env
    order(client, f"{MINE} · КБ1 · Жгут", (ITEM, "Корпус", "10", "шт"))
    lot(factory, "FRX.26.0000001", "10", article=ITEM, name="Корпус")
    box = lot(factory, "FRX.26.0000002", "4", article=ITEM, name="Корпус")
    _hold(factory, lot(factory, "FRX.26.0000003", "10", article=ITEM, name="Корпус").id, "КБ1", "6", project=MINE)
    request, line = lines(client, MINE)[0]
    taken = client.post("/api/issues/take-lines", json={"versions": {request["id"]: request["version"]}, "lines": [
        {"request_id": request["id"], "line_id": line["id"], "lots": [{"lot_id": str(box.id), "quantity": "4"}]}]})
    assert taken.status_code == 200, taken.text
    assert held(client, MINE) == {"FRX.26.0000002": 4, "FRX.26.0000003": 6}


@pytest.mark.parametrize("seed", range(36))
def test_a_pick_never_makes_the_list_say_more_is_lacking(env, seed):
    """Склад, резервы и заявки — любые. После «Взять» не хватает в сумме столько же; а если проект взял не больше, чем список
    ему отводил, — у каждого другого проекта столько же, сколько было."""
    client, factory, sessions = env
    rng = random.Random(seed)
    projects = [MINE, OTHER, "615К.1"]
    for project in projects:
        for kb in ("КБ1", "КБ2")[:rng.randint(1, 2)]:
            order(client, f"{project} · {kb} · Жгут", (ITEM, "Корпус", str(rng.randint(1, 12)), "шт"),
                  deadline=f"2026-12-{rng.randint(1, 5):02d}")
    for index in range(rng.randint(1, 4)):
        left = rng.randint(1, 16)
        item = lot(factory, f"FRX.26.{index + 1:07d}", str(left), article=ITEM, name="Корпус")
        for project in rng.sample(projects, rng.randint(0, 2)):
            amount = rng.randint(1, 8)
            if amount <= left:
                left -= amount
                if rng.random() < .5:
                    _cover(sessions, factory, item, str(amount), project=project)
                else:
                    _hold(factory, item.id, rng.choice(("КБ1", "КБ2")), str(amount), project=project)
    for project in rng.sample(projects, 3):
        before = lacking(client)
        answer = pick(client, rng.choice(WAYS), project)
        assert answer.status_code < 500, answer.text
        after = lacking(client)
        assert sum(after.values()) == sum(before.values()), (project, before, after)
        if after[project] >= before[project]:
            assert after == before


def test_own_first_plan():
    a, b, c = uuid4(), uuid4(), uuid4()
    kit, covers, free = {c: Decimal(2)}, {b: Decimal(3)}, {a: Decimal(4), b: Decimal(4), c: Decimal(4)}
    plan = lambda need, **more: own_first(Decimal(need), more.pop("stages", [(a, b, c)]), (kit, covers, free), **more)  # noqa: E731
    assert plan(1) == {c: 1}
    assert plan(4) == {c: 2, b: 2}
    assert plan(10) == {c: 2, b: 4, a: 4}
    assert plan(99) == {c: 6, b: 7, a: 4}
    assert plan(5, stages=[(a,), (b, c)]) == {a: 4, c: 1}  # партию назвал человек или скан: сначала она
    assert plan(9, limits={a: Decimal(4), b: Decimal(1), c: Decimal(1)}) == {c: 1, b: 1, a: 4}
    assert plan(0) == {} == own_first(Decimal(5), [()], (kit, covers, free))
