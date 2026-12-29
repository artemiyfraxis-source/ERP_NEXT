"""«Ждёт поставки»: общий список того, чего не хватает набираемым КБ (владелец 29.12.2026). Склад раздаётся один раз на все
проекты по сроку заявки; что лежит — не нехватка; цвет, единица и размер не складываются."""

import json
import random
from collections import defaultdict
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import event

from app.main import app
from app.modules.fulfillment.domain import FulfillmentLine, FulfillmentRequest, FulfillmentStatus, LotSnapshot
from app.modules.fulfillment.pick_found import _Holders
from app.modules.fulfillment.shortage import being_picked, item_of, lacking
from app.modules.warehouse.domain import StockLot
from app.shared.http_auth import Principal, authenticated_principal
from tests.fulfillment.test_pick_api import KEEPER, env, lot, reserved_on  # noqa: F401
from tests.fulfillment.test_pick_regressions import _cover

ITEM = "XHP-4"
CASES = json.loads((Path(__file__).parents[3] / "frontend/src/fulfillmentColumn.cases.json").read_text(encoding="utf-8"))


def order(client, purpose: str, *lines: tuple, deadline: str = "2026-12-20") -> dict:
    """`lines`: (артикул, наименование, сколько, единица). Первой идёт позиция, которая есть на складе: взяли — заявка в
    «Набирается»."""
    rows = [(f"ЕСТЬ-{uuid4().hex[:6]}", "Взятая деталь", "1", "шт"), *lines]
    response = client.post("/api/issues", headers={"Idempotency-Key": f"t-{uuid4()}"}, json={
        "purpose": purpose, "deadline": deadline,
        "lines": [{"article": article, "name": name, "requirement": need, "unit": unit} for article, name, need, unit in rows]})
    assert response.status_code == 200, response.text
    body = response.json()["request"]
    taken = client.post(f"/api/issues/{body['id']}/lines/{body['lines'][0]['id']}/off-book", json={"version": body["version"]})
    assert taken.status_code == 200, taken.text
    return taken.json()["request"]


def shortage(client) -> list[tuple]:
    answer = client.get("/api/issues/shortage")
    assert answer.status_code == 200, answer.text
    return [(row["request_id"], row["article"], row["colour"], row["quantity"], row["unit"]) for row in answer.json()["lines"]]


def test_the_stock_is_given_out_once_by_the_deadline_overdue_first(env):
    """200 на складе, двум проектам нужно по 200: каждому в отдельности хватает, вместе — нет."""
    client, factory, _sessions = env
    later = order(client, "728К.2 · КБ1 · Жгут", (ITEM, "Корпус", "200", "шт"), deadline="2026-12-25")
    overdue = order(client, "901К.1 · КБ1 · Жгут", (ITEM, "Корпус", "200", "шт"), deadline="2026-12-01")
    lot(factory, "FRX.26.0000001", "200", article=ITEM, name="Корпус")
    assert shortage(client) == [(later["id"], ITEM, "", "200", "шт")]
    for project in ("728К.2", "901К.1"):  # окно проекта считает его одного
        found = client.get(f"/api/issues/projects/{project}/found").json()["items"]
        assert [item["group"] for item in found if item["article"] == ITEM] == ["found"]
    assert overdue["id"] not in {row[0] for row in shortage(client)}


def test_the_same_deadline_goes_to_the_older_request(env):
    client, factory, _sessions = env
    order(client, "728К.2 · КБ1 · Жгут", (ITEM, "Корпус", "10", "шт"))
    second = order(client, "615К.1 · КБ1 · Жгут", (ITEM, "Корпус", "10", "шт"))
    lot(factory, "FRX.26.0000001", "14", article=ITEM, name="Корпус")
    assert shortage(client) == [(second["id"], ITEM, "", "6", "шт")]


def test_what_lies_on_stock_is_no_shortage_and_partial_stock_leaves_the_rest(env):
    client, factory, _sessions = env
    one = order(client, "728К.2 · КБ1 · Жгут", (ITEM, "Корпус", "10", "шт"), ("PHR-6", "Корпус", "10", "шт"), ("SMA", "Вилка", "3", "шт"))
    lot(factory, "FRX.26.0000001", "10", article=ITEM, name="Корпус")
    lot(factory, "FRX.26.0000002", "4", article="PHR-6", name="Корпус")
    assert shortage(client) == [(one["id"], "PHR-6", "", "6", "шт"), (one["id"], "SMA", "", "3", "шт")]


def test_another_unit_a_lookalike_and_a_quarantined_lot_close_nothing(env):
    client, factory, _sessions = env
    order(client, "728К.2 · КБ1 · Жгут", (ITEM, "Корпус", "10", "шт"), ("НВ-4 0,5", "Провод НВ-4 0,5 красный", "10", "м"))
    lot(factory, "FRX.26.0000001", "100", article=ITEM, name="Корпус", unit="м")
    lot(factory, "FRX.26.0000002", "100", article="НВ-4 0,5", name="Провод НВ-4 0,5 синий", unit="м")
    held = replace(lot(factory, "FRX.26.0000003", "100", article="ДРУГОЙ-1", name="Другая деталь"), id=uuid4(), article=ITEM, name="Корпус", grn="PPM.26.0000004",
                   grn_contract_version=1, grn_id=uuid4(), grn_category="PPM", grn_context={}, quality_state="QTN", quality_version=1,
                   expiry_required=False, source_receiving_ids=("r-4",))
    with factory() as uow:  # в карантине — не выдаётся
        uow.warehouse.add(held)
        uow.commit()
    assert [row[1:] for row in shortage(client)] == [(ITEM, "", "10", "шт"), ("НВ-4 0,5", "красный", "10", "м")]


def test_the_projects_own_stock_serves_it_first_and_nobody_else(env):
    client, factory, sessions = env
    early = order(client, "901К.1 · КБ1 · Жгут", (ITEM, "Корпус", "10", "шт"), deadline="2026-12-01")
    order(client, "728К.2 · КБ1 · Жгут", (ITEM, "Корпус", "10", "шт"))
    stock = lot(factory, "FRX.26.0000001", "10", article=ITEM, name="Корпус")
    _cover(sessions, factory, stock, "10", project="728К.2")
    assert shortage(client) == [(early["id"], ITEM, "", "10", "шт")]


def test_a_line_marked_absent_lacks_everything_and_takes_no_stock(env):
    client, factory, _sessions = env
    first = order(client, "728К.2 · КБ1 · Жгут", (ITEM, "Корпус", "10", "шт"), deadline="2026-12-01")
    order(client, "901К.1 · КБ1 · Жгут", (ITEM, "Корпус", "10", "шт"))
    lot(factory, "FRX.26.0000001", "10", article=ITEM, name="Корпус")
    marked = client.post(f"/api/issues/{first['id']}/lines/{first['lines'][1]['id']}/absent", json={"version": first["version"]})
    assert marked.status_code == 200, marked.text
    assert shortage(client) == [(first["id"], ITEM, "", "10", "шт")]  # заявка ждёт целиком, 901К.1 получает партию


def test_a_kit_not_started_waits_for_nobody_and_takes_nothing(env):
    client, factory, _sessions = env
    client.post("/api/issues", headers={"Idempotency-Key": "t-new"}, json={
        "purpose": "615К.1 · КБ1 · Жгут", "deadline": "2026-12-01",
        "lines": [{"article": ITEM, "name": "Корпус", "requirement": "10", "unit": "шт"}]})
    order(client, "728К.2 · КБ1 · Жгут", (ITEM, "Корпус", "10", "шт"))
    lot(factory, "FRX.26.0000001", "10", article=ITEM, name="Корпус")
    assert shortage(client) == []


def test_who_only_looks_at_the_board_sees_the_list_and_nothing_is_written(env):
    client, factory, _sessions = env
    order(client, "728К.2 / КБ1", (ITEM, "Корпус", "10", "шт"))  # заявка без проекта — тоже набор
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=KEEPER, email="look@example.test", roles=frozenset({"staff"}), permissions={"fulfillment": "view"})
    before = client.get("/api/issues").json()
    assert [row[1:] for row in shortage(client)] == [(ITEM, "", "10", "шт")]
    assert client.get("/api/issues").json() == before


def test_the_number_of_queries_does_not_grow_with_the_requests(env):
    client, factory, sessions = env
    engine = sessions.kw["bind"]

    def queries() -> int:
        seen = []
        listen = lambda *args: seen.append(args[2])  # noqa: E731
        event.listen(engine, "before_cursor_execute", listen)
        try:
            shortage(client)
        finally:
            event.remove(engine, "before_cursor_execute", listen)
        return len(seen)

    order(client, "728К.2 · КБ1 · Жгут", (ITEM, "Корпус", "10", "шт"))
    lot(factory, "FRX.26.0000001", "3", article=ITEM, name="Корпус")
    one = queries()
    for index in range(8):
        order(client, f"9{index}1К.1 · КБ1 · Жгут", (ITEM, "Корпус", "10", "шт"), (f"PHR-{index}", "Корпус", "1", "шт"))
        lot(factory, f"FRX.26.00001{index:02d}", "3", article=f"PHR-{index}", name="Корпус")
    assert queries() == one <= 8


def _line(article: str, name: str, need: str = "1", unit: str = "шт") -> FulfillmentLine:
    return FulfillmentLine.create(article=article, name=name, unit=unit, requirement=Decimal(need))


@pytest.mark.parametrize("left, right, same", [
    (("XHP-4", "Корпус XHP-4", "шт"), ("xhp 4", "Колодка JST, 4 конт.", "Шт."), True),  # артикул — код, слова не важны
    (("SMA-male", "Разъём SMA", "шт"), ("SMA-male", "Вилка SMA", "шт"), True),
    (("НВ-4 0,5", "Провод красный", "м"), ("НВ-4 0,5", "Провод крас.", "м"), True),
    (("НВ-4 0,5", "Провод красный", "м"), ("НВ-4 0,5", "Провод синий", "м"), False),
    (("НВ-4 0,5", "Провод красный", "м"), ("НВ-4 0,5", "Провод", "м"), False),
    (("XHP-4", "Корпус", "шт"), ("XHP-4", "Корпус", "м"), False),
    (("ПВАМ", "Провод ПВАМ 0,5", "м"), ("ПВАМ", "Провод ПВАМ 0,75", "м"), False),
    (("UL1007", "Провод UL1007 24AWG", "м"), ("UL1007", "Провод UL1007 26AWG", "м"), False),
    (("ПВАМ 0,50", "Провод", "м"), ("ПВАМ 0,50", "Провод ПВАМ 0,5 мм²", "м"), True),
    (("НВ4 2,5", "Провод", "м"), ("НВ4 25", "Провод", "м"), False),
    (("", "Стяжка 100", "шт"), ("—", " стяжка  100 ", "шт"), True), (("", "Стяжка 100", "шт"), ("", "Стяжка 200", "шт"), False),
])
def test_one_part_is_one_row_and_different_parts_are_never_summed(left, right, same):
    rows = [item_of(_line(article, name, unit=unit)) for article, name, unit in (left, right)]
    assert (rows[0] == rows[1]) is same, rows


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["name"])
def test_the_columns_are_the_boards(case):
    """«Набирается» и «Ждёт поставки» сервера — те же, что у доски (`columnOf`)."""
    held = LotSnapshot(uuid4(), "ЦАР", "FRX.26.0000001", "", "1F4")
    lines = tuple(replace(
        _line(ITEM, "Корпус"), off_book=line.get("off_book", False), absent_at=datetime(2026, 12, 1) if line.get("absent") else None,
        lot=held if line.get("lot") else None, reserved=Decimal("1") if line.get("lot") else Decimal("0"),
    ) for line in case["lines"])
    request = replace(_request("728К.2", 0, [_line(ITEM, "Корпус")]), status=FulfillmentStatus(case["status"]), lines=lines)
    assert being_picked(request) is (case["column"] in ("picking", "waiting"))


def _request(project: str, day: int, lines) -> FulfillmentRequest:
    return FulfillmentRequest.create(
        number=f"REQ-{uuid4().hex[:6]}", source_idempotency_key=uuid4().hex, source_fingerprint="f", requester="Мастер",
        purpose=f"{project} · КБ1 · Жгут", deadline=date(2026, 12, 1) + timedelta(days=day), lines=tuple(lines),
        created_at=datetime(2026, 11, 1))


@pytest.mark.parametrize("seed", range(20))
def test_never_more_than_the_stock_has_and_all_of_it_is_accounted_for(seed):
    """Отдано = остаток строк − не хватает; отдано не больше свободного; не хватает — значит свободного этой детали нет."""
    rng = random.Random(seed)
    parts = {"XHP-4": "Корпус", "PHR-6": "Корпус", "НВ-4 0,5": "Провод красный", "ТУТ 4/2": "Трубка"}
    lots = [replace(StockLot.create(
        warehouse="ЦАР", grn=f"FRX.26.{index:07d}", package="", name=parts[article], item_type="Комплектующие", purpose="Склад",
        unit="шт", quantity=Decimal(rng.randint(1, 60)), storage_location="1F4", source_receiving_ids=(f"r{index}",), article=article,
    )) for index, article in enumerate(rng.choices(list(parts), k=rng.randint(0, 8)))]
    lots = [item.reserve(Decimal(rng.randint(1, int(item.balance)))) if rng.random() < .4 else item for item in lots]
    requests = [_request(f"{700 + rng.randint(0, 4)}К.1", rng.randint(0, 3), [
        replace(_line(article, parts[article], str(rng.randint(1, 50))), absent_at=datetime(2026, 12, 1) if rng.random() < .15 else None)
        for article in rng.sample(list(parts), rng.randint(1, 4))]) for _ in range(rng.randint(1, 9))]

    rows = lacking(requests, lots, _Holders(SimpleNamespace(), lots), lambda *_: True)

    need, absent, short, free = (defaultdict(Decimal) for _ in range(4))
    for request in requests:
        for line in request.lines:
            (absent if line.absent else need)[line.article] += line.requirement
    marked = {line.id for request in requests for line in request.lines if line.absent}
    for row in rows:
        if row.line_id not in marked:
            short[row.article] += row.quantity
    for item in lots:
        free[item.article] += item.available
    for article in parts:
        given = need[article] - short[article]
        assert 0 <= given <= free[article]
        assert short[article] == max(need[article] - free[article], 0)
    assert sum(row.quantity for row in rows) == sum(need.values()) + sum(absent.values()) - sum(
        min(need[article], free[article]) for article in parts)
    assert all(row.quantity > 0 for row in rows)
