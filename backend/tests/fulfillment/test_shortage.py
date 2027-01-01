"""«Ждёт поставки»: общий список того, чего не хватает набираемым КБ (владелец 29.12.2026). Склад раздаётся один раз на все
проекты по сроку заявки; что лежит — не нехватка; цвет, единица и размер не складываются."""

import json
import random
from collections import defaultdict
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from itertools import combinations
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event

from app.main import app
from app.modules.fulfillment.domain import FulfillmentLine, FulfillmentRequest, FulfillmentStatus, LotSnapshot
from app.modules.fulfillment.domain import item_index_key
from app.modules.fulfillment.shortage import being_picked, item_of, lacking, serve
from app.modules.procurement.domain import project_key
from app.modules.warehouse.domain import StockLot
from app.shared.http_auth import Principal, authenticated_principal
from tests.fulfillment.test_pick_api import KEEPER, env, lot, reserved_on  # noqa: F401
from tests.fulfillment.test_pick_regressions import _cover, _hold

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
    tolling(factory, "CSM.26.0000001", "728К.2", "3")
    one = queries()
    for index in range(8):
        tolling(factory, f"CSM.26.00001{index:02d}", f"9{index}1К.1", "3")
        order(client, f"9{index}1К.1 · КБ1 · Жгут", (ITEM, "Корпус", "10", "шт"), (f"PHR-{index}", "Корпус", "1", "шт"))
        lot(factory, f"FRX.26.00001{index:02d}", "3", article=f"PHR-{index}", name="Корпус")
    assert queries() == one <= 8


def tolling(factory, grn: str, project: str, quantity: str) -> None:
    """Давальческая партия `project`: подходит позиции, но выдаётся только своему проекту."""
    owner = uuid4()
    item = replace(StockLot.create(
        warehouse="ЦАР", grn=grn, package="", name="Корпус", item_type="Комплектующие", purpose="Склад", unit="шт", quantity=Decimal(quantity),
        storage_location="1F4", source_receiving_ids=(f"r-{grn}",), article=ITEM,
    ), grn_contract_version=1, grn_id=uuid4(), grn_category="CSM", material_owner_id=owner, csm_project_id=project,
        grn_context={"owner_id": str(owner), "customer_order": project, "transfer_document": "Акт 1"}, quality_state="RELEASED",
        quality_version=1, quality_basis="Акт ВК", quality_decided_by=uuid4(), quality_decided_at=datetime(2026, 12, 1), expiry_required=False)
    with factory() as uow:
        uow.warehouse.add(item)
        uow.commit()


def test_a_tolling_lot_serves_its_own_project_only(env):
    client, factory, _sessions = env
    early = order(client, "901К.1 · КБ1 · Жгут", (ITEM, "Корпус", "10", "шт"), deadline="2026-12-01")
    order(client, "728К.2 · КБ1 · Жгут", (ITEM, "Корпус", "10", "шт"))
    tolling(factory, "CSM.26.0000001", "728К.2", "10")
    assert shortage(client) == [(early["id"], ITEM, "", "10", "шт")]


def _line(article: str, name: str, need: str = "1", unit: str = "шт") -> FulfillmentLine:
    return FulfillmentLine.create(article=article, name=name, unit=unit, requirement=Decimal(need))


PAIRS = [
    # Одна деталь, написанная по-разному.
    (("ПВАМ 0,50", "Провод", "м"), ("ПВАМ 0,50", "Провод ПВАМ 0,5 мм²", "м"), True),
    (("ПВАМ", "Провод ПВАМ 0,5 мм2", "м"), ("ПВАМ", "Провод ПВАМ 0,5 мм²", "м"), True),
    (("ПВАМ", "Провод ПВАМ 0,5 мм^2", "м"), ("ПВАМ", "Провод ПВАМ 0.50мм2", "м"), True),
    (("ПВАМ 0,5 мм2", "Провод", "м"), ("ПВАМ 0,5 мм²", "Провод", "м"), True),
    (("НВ-4 0,5", "Провод", "м"), ("НВ-4 0,50", "Провод", "м"), True), (("НВ–4 0,5", "Провод НВ–4 0,5", "м"), ("нв4 0.5", "провод нв4 0.50", "м"), True),
    (("DIN912", "Винт M3x10", "шт"), ("din 912", "винт  М3×10", "Шт."), True), (("DIN912", "Винт M3x10", "шт"), ("DIN912", "Винт M3 х 10,0", "шт"), True),
    (("НВ-4 0,5", "Провод красный", "м"), ("НВ-4 0,5", "Провод крас.", "м"), True), (("НВ-4 0,5 ж/з", "Провод", "м"), ("НВ-4 0,5 ж/з", "Провод НВ-4 0,5 жёлто-зелёный", "м"), True),
    (("SMA", "Вилка  SMA", "шт"), ("sma", "вилка SMA", "шт"), True), (("", "Стяжка 100×2,5", "шт"), ("—", " стяжка  100 х 2,50 ", "шт"), True),
    # Наименование говорит разное — строки разные, даже если деталь одна.
    (("DIN912", "Винт M3x10", "шт"), ("DIN912", "Винт M4x12", "шт"), False), (("DIN912", "Винт M3x10", "шт"), ("DIN912", "Винт", "шт"), False),
    (("DIN912", "Винт M3x10", "шт"), ("DIN912", "Винт M3 x 1,0", "шт"), False), (("DIN912", "Винт M3x10", "шт"), ("DIN912", "Болт M3x10", "шт"), False),
    (("M3", "Гайка M3", "шт"), ("M3", "Шайба M3", "шт"), False), (("M3/M4", "Винт M3", "шт"), ("M3/M4", "Винт M4", "шт"), False),
    (("M3", "Винт M3x10", "шт"), ("M3", "Винт M3", "шт"), False), (("4", "Кабель 44", "м"), ("4", "Кабель 4", "м"), False),
    (("SMA", "Вилка SMA", "шт"), ("SMA", "Розетка SMA", "шт"), False), (("XHP-4", "Корпус XHP-4", "шт"), ("XHP-4", "Корпус JST", "шт"), False),
    (("КММ", "Кабель 4x4", "м"), ("КММ", "Кабель 4", "м"), False), (("", "Кабель 4x4", "м"), ("", "Кабель 4", "м"), False),
    (("ПВАМ", "Провод ПВАМ 0,5", "м"), ("ПВАМ", "Провод ПВАМ 0,75", "м"), False), (("ПВАМ", "Провод ПВАМ 0,5 мм", "м"), ("ПВАМ", "Провод ПВАМ 0,5 мм²", "м"), False),
    (("RG316", "Жгут 5 м", "шт"), ("RG316", "Жгут 5 мм", "шт"), False), (("RG316", "Разъём M", "шт"), ("RG316", "Разъём", "шт"), False),
    (("НВ4 2,5", "Провод", "м"), ("НВ4 25", "Провод", "м"), False), (("НВ-4 5", "Провод", "м"), ("НВ-4 50", "Провод", "м"), False),
    (("", "Стяжка 100", "шт"), ("", "Стяжка 200", "шт"), False), (("", "Стяжка 100", "шт"), ("", "Хомут 100", "шт"), False),
    (("", "Датчик -40", "шт"), ("", "Датчик 40", "шт"), False),
    # Единица и цвет.
    (("XHP-4", "Корпус", "шт"), ("XHP-4", "Корпус", "м"), False), (("НВ-4 0,5", "Провод красный", "м"), ("НВ-4 0,5", "Провод", "м"), False),
    (("НВ-4 0,5", "Провод красный", "м"), ("НВ-4 0,5", "Провод синий", "м"), False),
    (("X-1 белый/синий", "Провод белый", "м"), ("X-1 белый/синий", "Провод синий", "м"), False),
    (("L-1", "Лента чёрный на белом", "м"), ("L-1", "Лента белый на чёрном", "м"), False),
]


@pytest.mark.parametrize("left, right, same", PAIRS)
def test_one_part_is_one_row_and_different_parts_are_never_summed(left, right, same):
    rows = [item_of(_line(article, name, unit=unit)) for article, name, unit in (left, right)]
    assert (rows[0] == rows[1]) is same, rows


# Смысл слова наименования → как его пишут; смысл «» — артикул строки: он ничего не добавляет.
SAID = {
    "винт": ("Винт", "винт"), "вилка": ("Вилка", "ВИЛКА"), "розетка": ("Розетка",), "щётка": ("Щётка", "щетка"), "M3": ("M3", "М3"),
    "M4": ("M4",), "M3x10": ("M3x10", "М3х10", "M3×10"), "M3x1": ("M3×1,0", "M3x1"), "0,5 мм²": ("0,5 мм2", "0,50 мм²", "0.5мм^2"),
    "0,5 мм": ("0,5 мм", "0.50мм"), "5 м": ("5 м", "5,0 м"), "5 мм": ("5 мм",), "4x4": ("4x4", "4 х 4"), "4": ("4", "4,0"), "24AWG": ("24AWG",),
}
ARTICLES = (("DIN912", "din 912"), ("SMA",), ("M3", "М3"), ("M3/M4",), ("НВ-4 0,5", "нв4 0.50", "НВ–4 0,5"), ("4",), ("—", ""))


@pytest.mark.parametrize("seed", range(20))
def test_lines_are_one_row_exactly_when_the_rest_of_the_name_says_the_same(seed):
    """Склеены — значит, равны артикул, единица, цвет и остаток наименования; то же самое другим написанием — склеено."""
    rng = random.Random(seed)
    meaning_of, row_of = {}, {}
    for _ in range(250):
        code = rng.choice(ARTICLES)
        article, unit = rng.choice(code), rng.choice(("шт", "м"))
        said = rng.sample(sorted(SAID), rng.randint(1, 2))
        words = [rng.choice(SAID[meaning]) for meaning in said]
        if "" not in code and rng.random() < .5:
            words.insert(rng.randint(0, len(words)), rng.choice(code))
        colour = rng.choice(("", "", "красный", "синий"))
        if colour:
            words.insert(rng.randint(0, len(words)), rng.choice({"красный": ("красный", "крас.", "Красная"), "синий": ("синий", "СИНИЙ")}[colour]))
        # Слово наименования, которое само и есть артикул, — тоже артикул.
        rest = tuple(meaning for meaning in said if meaning not in code)
        line = _line(article, " ".join(words), unit=unit)
        meaning, row = (code, unit, colour, rest), item_of(line)
        assert meaning_of.setdefault(row, meaning) == meaning, (line.article, line.name, row)
        assert row_of.setdefault(meaning, row) == row, (line.article, line.name, row_of[meaning], row)


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["name"])
def test_the_counted_requests_are_the_boards(case):
    """Заявки, которым есть чего ждать, — те же, что у доски (`columnOf`, `waitsAfterPortions`)."""
    held = LotSnapshot(uuid4(), "ЦАР", "FRX.26.0000001", "", "1F4")
    lines = tuple(replace(
        _line(ITEM, "Корпус"), off_book=line.get("off_book", False), absent_at=datetime(2026, 12, 1) if line.get("absent") else None,
        lot=held if line.get("lot") else None, reserved=Decimal("1") if line.get("lot") else Decimal("0"),
    ) for line in case["lines"])
    request = replace(_request("728К.2", 0, [_line(ITEM, "Корпус")]), status=FulfillmentStatus(case["status"]), lines=lines)
    assert being_picked(request) is case["counted"]


def _request(project: str, day: int, lines) -> FulfillmentRequest:
    return FulfillmentRequest.create(
        number=f"REQ-{uuid4().hex[:6]}", source_idempotency_key=uuid4().hex, source_fingerprint="f", requester="Мастер",
        purpose=f"{project} · КБ1 · Жгут", deadline=date(2026, 12, 1) + timedelta(days=day), lines=tuple(lines),
        created_at=datetime(2026, 11, 1))


def _most(wants, capacity) -> Decimal:
    """Сколько вообще можно раздать (теорема о минимальном разрезе, перебором): для любого набора строк — их потребность
    или всё, откуда они могут взять."""
    best = None
    for size in range(len(wants) + 1):
        for chosen in combinations(range(len(wants)), size):
            pools = {pool for index in chosen for pool in wants[index][1]}
            cut = sum((capacity[pool] for pool in pools), Decimal(0)) + sum(
                (need for index, (need, _pools) in enumerate(wants) if index not in chosen), Decimal(0))
            best = cut if best is None else min(best, cut)
    return best


@pytest.mark.parametrize("seed", range(40))
def test_the_stock_is_served_in_full_and_the_earlier_first(seed):
    """Кому какая партия подходит — как угодно: каждым первым k строкам вместе роздано столько, сколько им вообще можно
    раздать; значит, ранний не уступает позднему, а всего не хватает как можно меньше."""
    rng = random.Random(seed)
    capacity = {("free", index): Decimal(rng.randint(0, 12)) for index in range(rng.randint(1, 5))}
    wants = [(Decimal(rng.randint(1, 15)), rng.sample(list(capacity), rng.randint(0, len(capacity)))) for _ in range(rng.randint(1, 7))]
    got = serve(wants, capacity)
    assert all(0 <= given <= need for given, (need, _pools) in zip(got, wants))
    for count in range(1, len(wants) + 1):
        assert sum(got[:count]) == _most(wants[:count], capacity)


@pytest.mark.parametrize("seed", range(40))
def test_reserves_go_to_their_owner_and_everything_is_accounted_for(seed):
    """Отдано не больше свободного и своих резервов; чужой резерв не достаётся никому; не хватает — наименьшее возможное."""
    rng = random.Random(seed)
    parts = {"XHP-4": "Корпус", "PHR-6": "Корпус", "НВ-4 0,5": "Провод красный"}
    projects = ["700К.1", "701К.1", "702К.1"]
    lots, covers, kits = [], {}, {}
    for index, article in enumerate(rng.choices(list(parts), k=rng.randint(0, 6))):
        item = StockLot.create(
            warehouse="ЦАР", grn=f"FRX.26.{index:07d}", package="", name=parts[article], item_type="Комплектующие", purpose="Склад",
            unit="шт", quantity=Decimal(rng.randint(1, 40)), storage_location="1F4", source_receiving_ids=(f"r{index}",), article=article)
        for kind in ("cover", "kit", "somebody"):
            amount = Decimal(rng.randint(0, 12))
            if 0 < amount <= item.available and rng.random() < .6:
                item = item.reserve(amount)
                owner = project_key(rng.choice(projects))
                if kind == "cover":
                    covers[item.id, owner] = covers.get((item.id, owner), Decimal(0)) + amount
                elif kind == "kit":
                    kits[item.id, owner, item_index_key(rng.choice(["КБ1", "КБ2"]))] = amount
        lots.append(item)
    requests = [replace(request, purpose=f"{project} · {kb} · Жгут") for project in projects for kb in ("КБ1", "КБ2") if rng.random() < .6
                for request in [_request(project, rng.randint(0, 3), [
                    replace(_line(article, parts[article], str(rng.randint(1, 30))), absent_at=datetime(2026, 12, 1) if rng.random() < .1 else None)
                    for article in rng.sample(list(parts), rng.randint(1, 2))])]]
    requests.sort(key=lambda request: request.deadline)

    rows = {row.line_id: row.quantity for row in lacking(requests, lots, SimpleNamespace(covers=covers, kit=kits), lambda *_: True)}

    wants, capacity = [], {("free", item.id): item.available for item in lots}
    capacity |= {("cover", *key): amount for key, amount in covers.items()} | {("kit", *key): amount for key, amount in kits.items()}
    short = Decimal(0)
    for request in requests:
        project, kb = project_key(request.purpose.split(" · ")[0]), item_index_key(request.purpose.split(" · ")[1])
        for line in request.lines:
            if line.absent:
                assert rows[line.id] == line.requirement
                continue
            mine = [item.id for item in lots if item.article == line.article]
            wants.append((line.requirement, [pool for pool in capacity if pool[1] in mine and pool[2:] in ((), (project,), (project, kb))]))
            short += rows.get(line.id, Decimal(0))
    need = sum((amount for amount, _pools in wants), Decimal(0))
    assert need - short == _most(wants, capacity)
    assert all(amount > 0 for amount in rows.values())


def test_the_own_reserve_on_the_second_lot_is_used_before_the_free_stock_of_the_first(env):
    """Резерв 728К.2 лежит на второй партии: первая, свободная, достаётся 901К.1, и не хватает никому."""
    client, factory, sessions = env
    order(client, "728К.2 · КБ1 · Жгут", (ITEM, "Корпус", "10", "шт"), deadline="2026-12-01")
    order(client, "901К.1 · КБ1 · Жгут", (ITEM, "Корпус", "10", "шт"))
    lot(factory, "FRX.26.0000001", "10", article=ITEM, name="Корпус")
    _hold(factory, lot(factory, "FRX.26.0000002", "10", article=ITEM, name="Корпус").id, "КБ1", "10")
    assert shortage(client) == []


def test_a_kit_issued_in_part_still_waits_and_takes_stock_by_its_deadline(env):
    """«Выдана частично», «Ещё не набрано»: открытые строки в списке, и партия достаётся ей, а не позднему проекту."""
    client, factory, _sessions = env
    early = order(client, "901К.1 · КБ1 · Жгут", (ITEM, "Корпус", "10", "шт"), ("PHR-6", "Корпус", "5", "шт"), deadline="2026-12-01")
    later = order(client, "728К.2 · КБ1 · Жгут", (ITEM, "Корпус", "10", "шт"))
    with factory() as uow:
        stored = uow.fulfillment.get(UUID(early["id"]))
        uow.fulfillment.add(replace(stored, status=FulfillmentStatus.PARTLY_ISSUED, kb_quantity=4, pieces_issued=1, version=stored.version + 1))
        uow.commit()
    lot(factory, "FRX.26.0000001", "10", article=ITEM, name="Корпус")
    assert shortage(client) == [(early["id"], "PHR-6", "", "5", "шт"), (later["id"], ITEM, "", "10", "шт")]
