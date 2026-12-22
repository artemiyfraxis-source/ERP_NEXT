"""Главная закупщика, мастера и контролёра: строки и числа — те же, что показывает раздел, где дело делают."""

from datetime import date, datetime
from uuid import UUID, uuid4

import pytest

from app.main import app
from app.modules.fulfillment.infrastructure import FulfillmentRequestRow
from app.modules.procurement.domain import ProcurementStatus
from app.modules.procurement.infrastructure import ProcurementLineRow
from app.modules.production.infrastructure import ProductionDefectRow
from app.shared.clock import moscow_now
from app.shared.http_auth import Principal, authenticated_principal
from tests.factories import Actor
from tests.production.test_api import production_api  # noqa: F401  (fixture)
from tests.workflows.test_home_today_api import env, fill, rows  # noqa: F401  (fixture)

BUYER = Actor(name="Петров", department="Снабжение")
MASTER = {"production": "edit", "quality": "view", "myops": "edit"}


def _as(permissions, actor=None, level="foreman"):
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=actor or Actor(name="Мастер", department="Производство"), email="m@example.test", roles=frozenset({level}),
        permissions=permissions)


# --- Закупщик ---------------------------------------------------------------------------------------------------------


@pytest.fixture()
def buying(env):  # noqa: F811
    from app.database import build_procurement_uow_factory

    client, seed, _statements = env
    with app.state.production_read_uow_factory() as uow:
        engine = uow.session.get_bind()
    saved = getattr(app.state, "procurement_uow_factory", None)
    app.state.procurement_uow_factory = build_procurement_uow_factory(engine)
    yield client, seed
    if saved is None:
        del app.state.procurement_uow_factory
    else:
        app.state.procurement_uow_factory = saved


def _line(status, project="614К.1", **fields):
    values = dict(status=status, buyer_id=BUYER.id, buyer_name=BUYER.name, project_reference=project,
                  request_date=date(2026, 12, 4), planned_date=date(2027, 6, 1), created_at=datetime(2026, 12, 4, 9),
                  calculated_quantity=10, calculated_unit="шт", calculated_name="Разъём SMA", legacy_id=f"SM-{uuid4().hex[:8]}", version=1)
    return fill(ProcurementLineRow, **{**values, **fields})


def test_the_buyers_rows_are_the_sections_of_his_today_page(buying):
    client, seed = buying
    paid = datetime(2026, 12, 1, 10)
    seed(
        _line("В работе"), _line("В работе", project="708К.2"), _line("В работе", project="591К.3"),
        _line("В работе", project="621К.2"),
        _line(ProcurementStatus.IN_TRANSIT.value, order_number="PO-1", supplier="ООО Б", paid_at=paid, expected_arrival=date(2026, 12, 7)),
        _line(ProcurementStatus.IN_TRANSIT.value, order_number="PO-2", supplier="ООО Б", paid_at=paid, expected_arrival=date(2026, 12, 12)),
    )
    _as({"procurement": "edit"}, BUYER, level="tech_lead")
    page = client.get("/api/procurement/today")
    assert page.status_code == 200, page.text
    sections = {section["key"]: section for section in page.json()["sections"]}
    found = {key.removeprefix("buy_"): row for key, row in rows(client).items()}
    assert {"late", "arrive", "rfq"} <= set(sections)
    assert set(found) == set(sections)
    for key, section in sections.items():
        assert (found[key]["label"], found[key]["count"]) == (section["title"], section["count"])
        assert len(found[key]["items"]) + found[key]["more"] == section["count"]
    assert found["rfq"]["count"] == 4 and found["rfq"]["more"] == 1 and found["rfq"]["action"] == "Запросить КП"
    assert found["rfq"]["items"][0]["params"] == {"tab": "requests", "project": sections["rfq"]["items"][0]["link"]["project"]}
    [late] = found["late"]["items"]
    assert (late["params"], late["date"], late["overdue"]) == ({"tab": "orders", "order": "PO-1"}, "2026-12-07", True)
    # «Приедет» — ждать, а не делать: без кнопки, день прихода — в сроке.
    [coming] = found["arrive"]["items"]
    assert found["arrive"]["action"] == "" and coming["date"] == "2026-12-12"


def test_a_reader_of_procurement_gets_no_buyer_rows(buying):
    client, seed = buying
    seed(_line("В работе"))
    _as({"procurement": "view"}, BUYER)
    assert rows(client) == {}


# --- Мастер -----------------------------------------------------------------------------------------------------------


def test_the_masters_rows_match_the_shop_now_and_the_unassigned_pf(production_api):  # noqa: F811
    from tests.production.test_today import _assign, _launch, _staff

    client, operator_id = production_api
    _staff()
    late = _launch(client, "home-1", "801К.1", "КБ1", 10)
    _assign(client, _assign(client, late, 1, operator_id), 2, UUID("10000000-0000-0000-0000-000000000003"))
    _launch(client, "home-2", "802К.1", "КБ1", 5)
    with app.state.production_uow_factory() as uow:
        request = fill(FulfillmentRequestRow, number="REQ.26.0000007", status="Новая", project_key="802К.1", item_index="1",
                       purpose="802К.1 · КБ1", version=1)
        uow.session.add(request)
        uow.commit()
        request_id = str(request.id)
    app.dependency_overrides[moscow_now] = lambda: datetime(2026, 9, 25, 15, 0)
    # Мастер участка — сам сотрудник базы: его площадка решает, что он видит.
    master = Actor(name="Мастер", department="Производство", id=UUID("10000000-0000-0000-0000-000000000003"))
    _as(MASTER, master)

    shop = client.get("/api/production/shop-now")
    assert shop.status_code == 200, shop.text
    waiting = shop.json()["waiting"]
    found = rows(client)
    overdue = [item for item in waiting if item["kind"] in ("late", "task_late")]
    stuck = [item for item in waiting if item["kind"] not in ("late", "task_late", "downtime")]
    assert overdue and stuck
    assert found["shop_late"]["count"] == len(overdue) and found["shop_stuck"]["count"] == len(stuck)
    # Две просроченные операции одного задания — один предмет: кнопка у них одна и та же.
    [job] = found["shop_late"]["items"]
    assert len(overdue) == 2 and job["params"] == {"task": late["id"]} and job["overdue"]
    assert job["detail"].startswith("2 операции · первая — ")
    free = {row["project"]: row["unassigned"] for row in client.get("/api/production/deadlines").json()["rows"] if row["unassigned"]}
    assert {item["title"]: item["detail"] for item in found["shop_unassigned"]["items"]} == {
        project: f"{count} ПФ без исполнителя" for project, count in free.items()}
    assert found["shop_unassigned"]["items"][0]["params"].keys() == {"project"}
    # Комплекты ему не открыты — кнопка ведёт к заданию; открыты — к запросу, который держит работу.
    assert {item["action"] for item in found["shop_stuck"]["items"]} == {"К заданию"}
    _as({**MASTER, "fulfillment": "view"}, master)
    asked = [item for item in rows(client)["shop_stuck"]["items"] if item["action"] == "К запросу"]
    if app.state.fulfillment_uow_factory:
        assert asked and asked[0]["params"] == {"q": "REQ.26.0000007", "request": request_id}


def test_a_reader_of_production_gets_no_shop_rows(production_api):  # noqa: F811
    client, _operator = production_api
    _as({"production": "view", "quality": "view"})
    assert rows(client) == {}


def test_the_masters_defects_are_the_rejected_column_of_the_quality_board(production_api):  # noqa: F811
    from tests.production import test_qc_items as qc

    client, operator_id = production_api
    task = qc._coax_task(client, "home-qc", quantity=2)
    qc._hand(task, 2)
    caliper, analyser = qc._caliper(client), qc._instrument(client)
    _first, second = (item["serial_id"] for item in qc._items(qc._board(client), "waiting"))
    version = qc._pass_manual_checks(client, second, caliper)
    assert client.post("/api/production/vswr", json=qc._body(task, analyser, qc.BAD, position=2)).status_code == 200
    assert qc._decide(client, second, version, "reject", defect_character="КСВН вне нормы", defect_description="1,42").status_code == 200
    with app.state.production_uow_factory() as uow:
        uow.session.add(fill(ProductionDefectRow, number="Б-0901", task_id=UUID(task["id"]), quantity=1, status="Ожидает решения",
                             operation_id=UUID(task["operations"][-1]["id"]), operator_id=operator_id, character="Порез изоляции"))
        uow.commit()
    qc._as({"production": "edit", "quality": "view"})
    rejected = [group for group in qc._board(client)["groups"] if group["column"] == "rejected"]
    row = rows(client)["shop_defects"]
    assert row["count"] == len(rejected) == 2
    assert row["all_section"] == "quality" and row["section"] == "production"
    assert {tuple(item["params"].items()) for item in row["items"]} == {(("item", second),), (("task", task["id"]),)}
    # Без «ОТК» изделие не открыть: ведёт в задание.
    qc._as({"production": "edit"})
    assert {item["section"] for item in rows(client)["shop_defects"]["items"]} == {"production"}


# --- Контролёр ОТК ----------------------------------------------------------------------------------------------------


def test_the_controllers_boxes_open_their_task_and_match_the_board(production_api):  # noqa: F811
    from tests.production.test_qc_board_projects import _task
    from tests.production.test_qc_items import _as as qc_as, _board, _hand

    client, _operator = production_api
    task = _task(client, "706К.6", "КБ1", quantity=4, vswr="none")
    _hand(task, 3)
    _hand(task, 1, minutes=5)
    qc_as({"quality": "edit"})
    assert "qc_boxes" not in rows(client)  # доску ОТК ему не открыть
    qc_as({"quality": "edit", "production": "view"})
    waiting = [group for group in _board(client)["groups"] if group["column"] == "waiting"]
    row = rows(client)["qc_boxes"]
    [item] = row["items"]
    assert {group["task"]["id"] for group in waiting} == {task["id"]} and item["params"] == {"task": task["id"]}
    assert row["count"] == 2 and item["detail"].startswith("4 шт · 2 коробки · сдано ")
    assert item["date"] is None
