"""«Запросы на комплектацию» (owner 05.10.2026): one or several ГРН for one item across every КБ of the project,
«есть, но не заведено», techcard reserves taken over by the kit of the same project + КБ."""

from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.fulfillment.domain import KitReserve
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentUnitOfWork
from app.modules.procurement.domain import ProcurementStatus, StockCover
from app.modules.procurement.infrastructure import SqlAlchemyProcurementUnitOfWork
from app.modules.requests.infrastructure import SqlAlchemyUnitOfWork
from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.kitsets import manual_kitset
from app.modules.warehouse.domain import StockLot
from app.modules.warehouse.infrastructure import WriteOffEntryRow
from app.shared.clock import shop_now
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import AuditEventRow, create_schema
from tests.factories import Actor
from tests.workflows.test_project_supply import _line, _request

# «Получил» (migration 0249): every handout names its receiver.
RECEIVED = {"received_by": {"name": "Мастер Иванов"}}


NOW = datetime(2026, 10, 5, 12, 0)


def stock(grn: str, quantity: str, name: str = "Разъём") -> StockLot:
    return StockLot.create(
        warehouse="ЦАР", grn=grn, package="", name=name, item_type="Комплектующие", purpose="Склад",
        unit="шт", quantity=Decimal(quantity), storage_location="1F4", source_receiving_ids=(f"receiving-{grn}",),
    )


@pytest.fixture()
def api():
    engine = create_engine(
        "sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    factory = lambda: SqlAlchemyFulfillmentUnitOfWork(sessions)
    app.state.fulfillment_uow_factory = factory
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(name="Кладовщик", department="Склад"),
        email="receiver@example.test",
        roles=frozenset({"receiver"}),
        permissions={"fulfillment": "edit", "handout": "edit"},
    )
    app.dependency_overrides[shop_now] = lambda: NOW
    yield TestClient(app), factory
    app.dependency_overrides.pop(authenticated_principal, None)
    app.dependency_overrides.pop(shop_now, None)
    del app.state.fulfillment_uow_factory
    engine.dispose()


def put_lots(factory, *lots: StockLot) -> None:
    with factory() as uow:
        for lot in lots:
            uow.warehouse.add(lot)
        uow.commit()


def create(client, purpose: str, *lines: tuple[str, str, str], unit: str = "шт") -> dict:
    response = client.post(
        "/api/issues",
        headers={"Idempotency-Key": f"test-{uuid4()}"},
        json={
            "purpose": purpose,
            "deadline": "2026-10-20",
            "lines": [{"article": article, "name": name, "unit": unit, "requirement": need}
                      for article, name, need in lines],
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["request"]


def fetch(client, request_id: str) -> dict:
    return next(item for item in client.get("/api/issues").json()["requests"] if item["id"] == request_id)


def bind_lots(client, project: str, versions: dict, **body):
    return client.post(
        f"/api/issues/projects/{project}/bind-lots",
        json={"article": "КД-1", "name": "Разъём", "versions": versions, **body},
    )


def item_lines(request: dict) -> list[dict]:
    return [line for line in request["lines"] if line["article"] == "КД-1"]


@pytest.mark.parametrize("issued", [False, True], ids=["в комплектации", "выдано"])
@pytest.mark.parametrize("cover_quantity", ["0", "75", "100", "125"])
def test_supply_counts_partial_off_book_once_and_does_not_order_it_again(api, monkeypatch, issued, cover_quantity):
    client, factory = api
    sessions = factory().session_factory
    monkeypatch.setattr(app.state, "techcards_uow_factory", lambda: SqlAlchemyTechcardsUnitOfWork(sessions), raising=False)
    monkeypatch.setattr(app.state, "uow_factory", lambda: SqlAlchemyUnitOfWork(sessions), raising=False)
    monkeypatch.setattr(app.state, "procurement_uow_factory", lambda: SqlAlchemyProcurementUnitOfWork(sessions), raising=False)
    monkeypatch.setitem(app.dependency_overrides, authenticated_principal, lambda: Principal(
        actor=Actor(name="Кладовщик", department="Склад"), email="receiver@example.test",
        roles=frozenset({"receiver"}),
        permissions={"fulfillment": "edit", "handout": "edit", "projects": "edit", "newrequest": "edit"},
    ))
    kitset = manual_kitset(project="728К.2", customer="З", who="Т", now=NOW, assemblies=[
        {"index": "КБ2", "run": "1", "components": [
            {"art": "КД-1", "name": "Разъём", "type": "Комплектующие", "per": "270"},
        ]},
    ])
    with app.state.techcards_uow_factory() as uow:
        uow.kitsets.save(kitset)
        uow.commit()
    if Decimal(cover_quantity) > 0:
        source = _request("Разъём", cover_quantity, article="КД-1", project="728К.2")
        procurement = replace(_line(source, cover_quantity, ProcurementStatus.DONE), stock_covered=Decimal(cover_quantity))
        with app.state.procurement_uow_factory() as uow:
            uow.procurement.add(procurement)
            uow.stock_covers.add(StockCover(
                id=uuid4(), line_id=procurement.id, legacy_id=procurement.legacy_id, project_reference="728К.2",
                lot_id=None, warehouse="", grn="", package="", storage_location="", unit="шт",
                quantity=Decimal(cover_quantity), created_at=NOW, created_by="Закупщик",
            ))
            uow.commit()

    lot = stock("FRX.26.0000001", "170")
    put_lots(factory, lot)
    request = create(client, "728К.2 · КБ2 · Жгут", ("КД-1", "Разъём", "270"))
    marked = bind_lots(client, "728К.2", {request["id"]: request["version"]},
                       off_book=True, off_book_quantity="100")
    assert marked.status_code == 200, marked.text
    request = fetch(client, request["id"])
    assert [(line["requirement"], line["off_book"]) for line in request["lines"]] == [("100", True), ("170", False)]
    bound = bind_lots(client, "728К.2", {request["id"]: request["version"]}, lot_ids=[str(lot.id)])
    assert bound.status_code == 200, bound.text
    if issued:
        request = fetch(client, request["id"])
        ready = client.post(f"/api/issues/{request['id']}/ready", json={
            "version": request["version"], "handout_location": "Полка 1",
        })
        assert ready.status_code == 200, ready.text
        request = ready.json()["request"]
        handed = client.post(f"/api/issues/{request['id']}/issue", json={"version": request["version"], **RECEIVED})
        assert handed.status_code == 200, handed.text

    response = client.get("/api/techcards/kitsets/728К.2/supply")
    assert response.status_code == 200, response.text
    (line,) = response.json()["lines"]
    assert (line["need"], line["free"], line["kitted"], line["ordered"], line["short"]) == ("270", "0", "270", "0", "0")
    assert Decimal(line["off_book"]) == max(Decimal(cover_quantity) - Decimal("100"), Decimal("0"))
    assert line["state_label"] == ("Выдано в производство" if issued else "В комплектации")
    if not issued:
        assert "выдано 0, к выдаче 270 из 270" in line["state_hint"]
    if cover_quantity == "0":
        assert line["stage"] == "со склада"

    for articles in ([], ["КД-1"]):
        ordered = client.post("/api/techcards/kitsets/728К.2/order-missing", json={
            "articles": articles, "deadline": "2026-10-20",
        })
        assert ordered.status_code == 200, ordered.text
        assert ordered.json()["created"] == []
        assert ordered.json()["skipped"] == [
            {"art": "КД-1", "kind": "уже в комплектации", "reason": "уже в комплектации: 270"},
        ]
    with app.state.uow_factory() as uow:
        assert uow.requests.for_project("728К.2") == []


def test_two_lots_go_to_three_kb_in_natural_order_fifo_by_grn_with_a_split_and_a_short(api):
    client, factory = api
    newer, older = stock("FRX.26.0000010", "4"), stock("FRX.26.0000009", "5")
    put_lots(factory, newer, older)
    kb10 = create(client, "728К.2 · КБ10 · Жгут", ("КД-1", "Разъём", "4"))
    kb2 = create(client, "728К.2 · КБ2 · Жгут", ("КД-1", "Разъём", "4"), ("КД-2", "Провод", "3"))
    kb1 = create(client, "728К.2 · КБ1 · Жгут", ("КД-1", "Разъём", "4"))
    other = create(client, "729К.1 · КБ1 · Жгут", ("КД-1", "Разъём", "4"))
    versions = {item["id"]: item["version"] for item in (kb10, kb2, kb1)}

    response = bind_lots(client, "728К.2", versions, lot_ids=[str(newer.id), str(older.id)])

    assert response.status_code == 200, response.text
    body = response.json()
    assert [(row["kb"], row["grn"], row["quantity"]) for row in body["bound"]] == [
        ("КБ1", "FRX.26.0000009", "4"),
        ("КБ2", "FRX.26.0000009", "1"),
        ("КБ2", "FRX.26.0000010", "3"),
        ("КБ10", "FRX.26.0000010", "1"),
    ]
    assert body["short"] == "3"
    assert "Не хватает 3 шт" in body["message"]
    assert {item["id"]: item["version"] for item in body["requests"]} == {
        kb1["id"]: kb1["version"] + 1, kb2["id"]: kb2["version"] + 1, kb10["id"]: kb10["version"] + 1,
    }

    first, second, tenth = fetch(client, kb1["id"]), fetch(client, kb2["id"]), fetch(client, kb10["id"])
    assert [(line["lot"]["grn"], line["reserved"]) for line in item_lines(first)] == [("FRX.26.0000009", "4")]
    assert [(line["lot"]["grn"], line["requirement"]) for line in item_lines(second)] == [
        ("FRX.26.0000009", "1"), ("FRX.26.0000010", "3"),
    ]
    assert [((line["lot"] or {}).get("grn"), line["requirement"], line["reserved"]) for line in item_lines(tenth)] == [
        ("FRX.26.0000010", "1", "1"), (None, "3", "0"),
    ]
    # G1-T3: КБ1 had only this item — its last open line closed, «Укомплектован» by itself; КБ2 and КБ10 still wait.
    assert first["status"] == "Укомплектован"
    assert second["status"] == "Недоукомплектован" and tenth["status"] == "Недоукомплектован"
    provod = next(line for line in second["lines"] if line["article"] == "КД-2")
    assert provod["lot"] is None and provod["reserved"] == "0"  # another item of the КБ is not touched
    assert fetch(client, other["id"])["version"] == other["version"]  # another project is not touched
    with factory() as uow:
        assert uow.warehouse.get(older.id).reserved == Decimal("5")
        assert uow.warehouse.get(newer.id).reserved == Decimal("4")


def test_lines_that_already_have_a_lot_stay_and_only_waiting_need_is_filled(api):
    client, factory = api
    picked, fresh = stock("FRX.26.0000001", "2"), stock("FRX.26.0000002", "10")
    put_lots(factory, picked, fresh)
    kb1 = create(client, "728К.2 · КБ1 · Жгут", ("КД-1", "Разъём", "5"))
    line = kb1["lines"][0]
    bound = client.post(
        f"/api/issues/{kb1['id']}/lines/{line['id']}/bind", json={"version": kb1["version"], "lot_id": str(picked.id)},
    ).json()["request"]

    response = bind_lots(client, "728К.2", {bound["id"]: bound["version"]}, lot_ids=[str(picked.id), str(fresh.id)])

    assert response.status_code == 200, response.text
    assert [(row["grn"], row["quantity"]) for row in response.json()["bound"]] == [("FRX.26.0000002", "3")]
    assert response.json()["short"] == "0"
    lines = fetch(client, kb1["id"])["lines"]
    assert [(item["lot"]["grn"], item["reserved"]) for item in lines] == [
        ("FRX.26.0000001", "2"), ("FRX.26.0000002", "3"),
    ]


def test_stale_version_is_refused_with_409_and_nothing_moves(api):
    client, factory = api
    lot = stock("FRX.26.0000001", "10")
    put_lots(factory, lot)
    kb1 = create(client, "728К.2 · КБ1 · Жгут", ("КД-1", "Разъём", "4"))
    kb2 = create(client, "728К.2 · КБ2 · Жгут", ("КД-1", "Разъём", "4"))

    stale = bind_lots(client, "728К.2", {kb1["id"]: kb1["version"], kb2["id"]: kb2["version"] + 5},
                      lot_ids=[str(lot.id)])
    unseen = bind_lots(client, "728К.2", {kb1["id"]: kb1["version"]}, lot_ids=[str(lot.id)])

    assert stale.status_code == 409, stale.text
    assert unseen.status_code == 409, unseen.text
    assert kb2["number"] in unseen.json()["detail"]
    with factory() as uow:
        assert uow.warehouse.get(lot.id).reserved == Decimal("0")
    assert fetch(client, kb1["id"])["version"] == kb1["version"]


def test_bulk_bind_refuses_without_lots_without_waiting_lines_and_with_empty_lots(api):
    client, factory = api
    empty = stock("FRX.26.0000001", "3")
    put_lots(factory, empty.reserve(Decimal("3")))
    kb1 = create(client, "728К.2 · КБ1 · Жгут", ("КД-1", "Разъём", "4"))
    versions = {kb1["id"]: kb1["version"]}

    assert bind_lots(client, "728К.2", versions).status_code == 422
    assert bind_lots(client, "728К.2", versions, lot_ids=[str(empty.id)], off_book=True).status_code == 422
    assert bind_lots(client, "728К.2", versions, lot_ids=[str(empty.id)]).status_code == 422  # nothing available
    assert bind_lots(client, "728К.2", versions, lot_ids=[str(uuid4())]).status_code == 404
    assert bind_lots(client, "999К.1", {}, lot_ids=[str(empty.id)]).status_code == 422  # no waiting lines
    assert fetch(client, kb1["id"])["version"] == kb1["version"]


def test_off_book_for_the_whole_project_then_issue_writes_nothing_to_writeoffs(api):
    client, factory = api
    lot = stock("FRX.26.0000001", "10", name="Провод")
    put_lots(factory, lot)
    kb1 = create(client, "728К.2 · КБ1 · Жгут", ("КД-1", "Разъём", "4"), ("КД-2", "Провод", "2"))
    kb2 = create(client, "728К.2 · КБ2 · Жгут", ("КД-1", "Разъём", "3"))

    marked = bind_lots(client, "728К.2", {kb1["id"]: kb1["version"], kb2["id"]: kb2["version"]}, off_book=True)

    assert marked.status_code == 200, marked.text
    assert [(row["kb"], row["quantity"], row["off_book"], row["lot_id"]) for row in marked.json()["bound"]] == [
        ("КБ1", "4", True, None), ("КБ2", "3", True, None),
    ]
    request = fetch(client, kb1["id"])
    assert item_lines(request)[0]["off_book"] is True
    assert "Разъём" not in request["shortfall"]
    provod = next(line for line in request["lines"] if line["article"] == "КД-2")
    request = client.post(
        f"/api/issues/{request['id']}/lines/{provod['id']}/bind", json={"version": request["version"], "lot_id": str(lot.id)},
    ).json()["request"]
    assert request["fully_reserved"] is True
    request = client.post(f"/api/issues/{request['id']}/complete", json={"version": request["version"]}).json()["request"]
    request = client.post(
        f"/api/issues/{request['id']}/ready", json={"version": request["version"], "handout_location": "Полка 1"},
    ).json()["request"]
    sheet = client.get(f"/api/issues/{request['id']}/print").json()["sheet"]
    issued = client.post(f"/api/issues/{request['id']}/issue", json={"version": request["version"], **RECEIVED})

    assert issued.status_code == 200, issued.text
    off_book_line = item_lines(issued.json()["request"])[0]
    assert off_book_line["issued"] == "4" and off_book_line["lot"] is None
    assert any("есть, не заведено" in row for row in sheet["rows"])
    assert "Разъём" not in sheet["note"]
    with factory() as uow:
        rows = list(uow.session.scalars(select(WriteOffEntryRow)))
        assert [(row.grn, row.quantity) for row in rows] == [("FRX.26.0000001", Decimal("2"))]
        assert uow.warehouse.get(lot.id).balance == Decimal("8")


def test_off_book_line_mark_unmark_and_return_refuses_good_back(api):
    client, factory = api
    kb1 = create(client, "728К.2 · КБ1 · Жгут", ("КД-1", "Разъём", "4"))
    line = kb1["lines"][0]
    url = f"/api/issues/{kb1['id']}/lines/{line['id']}/off-book"

    marked = client.post(url, json={"version": kb1["version"]})
    stale = client.post(url, json={"version": kb1["version"]})
    again = client.post(url, json={"version": marked.json()["request"]["version"]})
    cleared = client.request("DELETE", url, json={"version": marked.json()["request"]["version"]})

    assert marked.status_code == 200, marked.text
    assert marked.json()["request"]["lines"][0]["off_book"] is True
    assert marked.json()["request"]["status"] == "Укомплектован"  # the only line closed by the mark (G1-T3)
    assert stale.status_code == 409
    assert again.status_code == 422
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["request"]["lines"][0]["off_book"] is False
    assert cleared.json()["request"]["status"] == "Недоукомплектован"  # the mark removed: rolled back

    request = client.post(url, json={"version": cleared.json()["request"]["version"]}).json()["request"]
    request = client.post(f"/api/issues/{request['id']}/complete", json={"version": request["version"]}).json()["request"]
    request = client.post(
        f"/api/issues/{request['id']}/ready", json={"version": request["version"], "handout_location": "Полка 1"},
    ).json()["request"]
    request = client.post(f"/api/issues/{request['id']}/issue", json={"version": request["version"], **RECEIVED}).json()["request"]
    assert request["status"] == "Готово"  # a full issue closes the kit; the return is one step
    good_back = client.post(f"/api/issues/{request['id']}/return-to-stock", json={
        "version": request["version"], "lines": [{"line_id": request["lines"][0]["id"], "returned_good": "1"}],
    })
    defect_only = client.post(f"/api/issues/{request['id']}/return-to-stock", json={
        "version": request["version"], "lines": [{"line_id": request["lines"][0]["id"], "defective_returned": "1"}],
    })

    assert good_back.status_code == 422
    assert "есть, не заведено" in good_back.json()["detail"]
    assert defect_only.status_code == 200, defect_only.text
    assert defect_only.json()["request"]["lines"][0]["consumed"] == "3"
    with factory() as uow:
        events = list(uow.session.scalars(
            select(AuditEventRow.event_type).where(AuditEventRow.event_type.like("fulfillment.off_book%"))
        ))
    assert sorted(events) == [
        "fulfillment.off_book_cleared", "fulfillment.off_book_marked", "fulfillment.off_book_marked",
    ]


def test_off_book_quantity_covering_the_whole_wait_marks_every_line(api):
    client, factory = api
    kb1 = create(client, "728К.2 · КБ1 · Жгут", ("КД-1", "Разъём", "4"))
    kb2 = create(client, "728К.2 · КБ2 · Жгут", ("КД-1", "Разъём", "3"))

    marked = bind_lots(client, "728К.2", {kb1["id"]: kb1["version"], kb2["id"]: kb2["version"]},
                       off_book=True, off_book_quantity="7")

    assert marked.status_code == 200, marked.text
    body = marked.json()
    assert [(row["kb"], row["quantity"], row["off_book"]) for row in body["bound"]] == [
        ("КБ1", "4", True), ("КБ2", "3", True),
    ]
    assert body["short"] == "0"
    assert body["message"] == "«Разъём»: есть, но не заведено — 7 шт в 2 КБ."
    for kit in (kb1, kb2):
        request = fetch(client, kit["id"])
        assert [line["off_book"] for line in item_lines(request)] == [True]
        assert request["status"] == "Укомплектован"


def test_off_book_quantity_splits_the_line_where_it_runs_out_and_the_rest_waits(api):
    client, factory = api
    # Метры: дробь отмечают только у них, штуки — целым числом.
    kb3 = create(client, "728К.2 · КБ3 · Жгут", ("КД-1", "Разъём", "5"), unit="м")
    kb2 = create(client, "728К.2 · КБ2 · Жгут", ("КД-1", "Разъём", "3"), ("КД-2", "Провод", "2"), unit="м")
    kb1 = create(client, "728К.2 · КБ1 · Жгут", ("КД-1", "Разъём", "4"), unit="м")
    versions = {item["id"]: item["version"] for item in (kb1, kb2, kb3)}

    marked = bind_lots(client, "728К.2", versions, off_book=True, off_book_quantity="6")

    assert marked.status_code == 200, marked.text
    body = marked.json()
    assert [(row["kb"], row["quantity"], row["off_book"], row["lot_id"]) for row in body["bound"]] == [
        ("КБ1", "4", True, None), ("КБ2", "2", True, None),
    ]
    assert body["short"] == "6"
    assert body["message"] == (
        "«Разъём»: есть, но не заведено — 6 м в 2 КБ; не хватает 6 м — эти позиции ждут поставки."
    )
    assert {item["id"]: item["version"] for item in body["requests"]} == {
        kb1["id"]: kb1["version"] + 1, kb2["id"]: kb2["version"] + 1,
    }
    second = fetch(client, kb2["id"])
    assert [(line["requirement"], line["off_book"], line["lot"], line["reserved"]) for line in item_lines(second)] == [
        ("2", True, None, "0"), ("1", False, None, "0"),
    ]
    assert second["status"] == "Недоукомплектован"
    assert "Разъём (ГРН не выбран): −1" in second["shortfall"]
    third = fetch(client, kb3["id"])
    assert third["version"] == kb3["version"]  # the quantity ran out before КБ3: untouched
    assert [(line["requirement"], line["off_book"]) for line in item_lines(third)] == [("5", False)]

    # The split remainder is an ordinary waiting line: the next press covers it (КБ2 first, then КБ3).
    versions = {kb2["id"]: second["version"], kb3["id"]: third["version"]}
    rest = bind_lots(client, "728К.2", versions, off_book=True, off_book_quantity="1.5")
    assert rest.status_code == 200, rest.text
    assert [(row["kb"], row["quantity"]) for row in rest.json()["bound"]] == [("КБ2", "1"), ("КБ3", "0.5")]
    assert [(line["requirement"], line["off_book"]) for line in item_lines(fetch(client, kb3["id"]))] == [
        ("0.5", True), ("4.5", False),
    ]


def test_off_book_quantity_over_the_wait_or_not_positive_is_refused_and_nothing_moves(api):
    client, factory = api
    lot = stock("FRX.26.0000001", "10")
    put_lots(factory, lot)
    kb1 = create(client, "728К.2 · КБ1 · Жгут", ("КД-1", "Разъём", "4"))
    kb2 = create(client, "728К.2 · КБ2 · Жгут", ("КД-1", "Разъём", "3"))
    versions = {kb1["id"]: kb1["version"], kb2["id"]: kb2["version"]}

    over = bind_lots(client, "728К.2", versions, off_book=True, off_book_quantity="7.5")
    zero = bind_lots(client, "728К.2", versions, off_book=True, off_book_quantity="0")
    negative = bind_lots(client, "728К.2", versions, off_book=True, off_book_quantity="-2")
    with_lots = bind_lots(client, "728К.2", versions, lot_ids=[str(lot.id)], off_book_quantity="2")

    assert over.status_code == 422, over.text
    assert over.json()["detail"] == "Есть 7,5 шт, а ждут только 7 шт — укажите не больше"
    assert zero.status_code == 422 and "больше нуля" in zero.json()["detail"]
    assert negative.status_code == 422 and "больше нуля" in negative.json()["detail"]
    assert with_lots.status_code == 422, with_lots.text
    assert fetch(client, kb1["id"])["version"] == kb1["version"]
    assert fetch(client, kb2["id"])["version"] == kb2["version"]


def test_off_book_quantity_on_one_line_splits_it_and_keeps_the_version_check(api):
    client, factory = api
    kb1 = create(client, "728К.2 · КБ1 · Жгут", ("КД-1", "Разъём", "4"), unit="м")
    url = f"/api/issues/{kb1['id']}/lines/{kb1['lines'][0]['id']}/off-book"

    over = client.post(url, json={"version": kb1["version"], "quantity": "5"})
    marked = client.post(url, json={"version": kb1["version"], "quantity": "2.5"})
    stale = client.post(url, json={"version": kb1["version"], "quantity": "1"})

    assert over.status_code == 422, over.text
    assert marked.status_code == 200, marked.text
    lines = marked.json()["request"]["lines"]
    assert [(line["requirement"], line["off_book"]) for line in lines] == [("2.5", True), ("1.5", False)]
    assert marked.json()["request"]["status"] == "Недоукомплектован"
    assert stale.status_code == 409
    with factory() as uow:
        details = list(uow.session.scalars(
            select(AuditEventRow.details).where(AuditEventRow.event_type == "fulfillment.off_book_marked")
        ))
    assert [item["quantity"] for item in details] == ["2.5"]


def kit_reserve(lot: StockLot, project: str, item_index: str, quantity: str) -> KitReserve:
    return KitReserve(
        id=uuid4(), project=project, item_index=item_index, article="КД-1", lot_id=lot.id,
        warehouse=lot.warehouse, grn=lot.grn, package=lot.package, unit=lot.unit, quantity=Decimal(quantity),
        created_at=NOW, created_by="Технолог",
    )


def test_kit_of_the_same_project_and_kb_takes_the_techcard_reserve_over_first(api):
    client, factory = api
    lot = stock("FRX.26.0000001", "10")
    reserve = kit_reserve(lot, "728К.2", "КБ1", "6")
    with factory() as uow:
        uow.warehouse.add(lot.reserve(Decimal("6")))
        uow.kit_reserves.add(reserve)
        uow.commit()
        # the warehouse row edit may not go under the techcard reserve either
    with factory() as uow:
        assert uow.fulfillment.reserved_on_lot(lot.id) == Decimal("6")

    picker_all = client.get("/api/issues/lots", params={"project": "728К.2"}).json()["lots"]
    picker_other = client.get("/api/issues/lots", params={"project": "729К.1"}).json()["lots"]
    assert [(row["lot_id"], row["available"], row["reserved"]) for row in picker_all] == [(str(lot.id), "10", "6")]
    assert [(row["available"], "reserved" in row) for row in picker_other] == [("4", False)]

    kb2 = create(client, "728К.2 · КБ2 · Жгут", ("КД-1", "Разъём", "5"))
    kb1 = create(client, "728К.2 · КБ1 · Жгут", ("КД-1", "Разъём", "8"))
    response = bind_lots(client, "728К.2", {kb1["id"]: kb1["version"], kb2["id"]: kb2["version"]},
                         lot_ids=[str(lot.id)])

    assert response.status_code == 200, response.text
    # КБ1 gets its 6 reserved + 2 of ДОСТУПНО; КБ2 the last 2 free — never КБ1's reserve.
    assert [(row["kb"], row["quantity"]) for row in response.json()["bound"]] == [("КБ1", "8"), ("КБ2", "2")]
    assert response.json()["short"] == "3"
    with factory() as uow:
        taken = uow.kit_reserves.get(reserve.id)
        assert (taken.quantity, taken.consumed, taken.consumed_by) == (Decimal("0"), Decimal("6"), kb1["number"])
        stored = uow.warehouse.get(lot.id)
        assert (stored.reserved, stored.available) == (Decimal("10"), Decimal("0"))
        assert uow.fulfillment.reserved_on_lot(lot.id) == Decimal("10")


def test_single_bind_takes_only_its_own_kb_reserve(api):
    client, factory = api
    lot = stock("FRX.26.0000001", "5")
    reserve = kit_reserve(lot, "728К.2", "КБ1", "5")
    with factory() as uow:
        uow.warehouse.add(lot.reserve(Decimal("5")))
        uow.kit_reserves.add(reserve)
        uow.commit()
    kb2 = create(client, "728К.2 · КБ2 · Жгут", ("КД-1", "Разъём", "2"))
    refused = client.post(
        f"/api/issues/{kb2['id']}/lines/{kb2['lines'][0]['id']}/bind",
        json={"version": kb2["version"], "lot_id": str(lot.id)},
    )
    kb1 = create(client, "728К.2 · КБ1 · Жгут", ("КД-1", "Разъём", "2"))
    taken = client.post(
        f"/api/issues/{kb1['id']}/lines/{kb1['lines'][0]['id']}/bind",
        json={"version": kb1["version"], "lot_id": str(lot.id)},
    )

    assert refused.status_code == 422
    assert taken.status_code == 200, taken.text
    with factory() as uow:
        assert uow.kit_reserves.get(reserve.id).quantity == Decimal("3")
        assert uow.warehouse.get(lot.id).reserved == Decimal("5")
        assert uow.session.scalar(select(func.count()).select_from(WriteOffEntryRow)) == 0


def test_picker_shows_lots_other_projects_hold_in_full_only_to_see_them(api):
    client, factory = api
    lot = stock("FRX.26.0000002", "200")
    reserve = kit_reserve(lot, "591К.4", "КБ2", "200")
    with factory() as uow:
        uow.warehouse.add(lot.reserve(Decimal("200")))
        uow.kit_reserves.add(reserve)
        uow.commit()

    other = client.get("/api/issues/lots", params={"project": "719К.2"}).json()
    own = client.get("/api/issues/lots", params={"project": "591К.4"}).json()
    plain = client.get("/api/issues/lots").json()

    assert other["lots"] == []
    assert [(row["grn"], row["available"], row["reserved"], row["held_by"]) for row in other["reserved_lots"]] == [
        ("FRX.26.0000002", "0", "200", "591К.4 КБ2")]
    assert [row["available"] for row in own["lots"]] == ["200"] and own["reserved_lots"] == []
    assert "reserved_lots" not in plain
