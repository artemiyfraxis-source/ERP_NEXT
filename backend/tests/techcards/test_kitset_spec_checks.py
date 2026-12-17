"""Обход 17.12.2026, lane PJ-SPEC: «Спецификация» refuses wrong numbers instead of storing 0, a missing cell means
«unchanged», a save that met another save of the card is applied again, an edit under an open kit request says so,
a ГРН picked in the spec counts for its position in «Снабжение», and a past purchase deadline is refused."""

from decimal import Decimal

import pytest

from app.main import app
from app.modules.warehouse.domain import StockLot
from app.shared.http_auth import authenticated_principal
from app.workflows import kitset_reserve
from tests.techcards.test_kitset_api import _load, _principal, kitset_api  # noqa: F401 — fixture

LINES = "/api/techcards/kitsets/708К.4/lines"
WIRE = "UL1007 22AWG"  # КБ1: 1,5 м × тираж 10 → на партию 15 м


def _wire(client):
    return next(item for item in client.get("/api/techcards/kitsets/708К.4").json()["assemblies"][0]["components"]
                if item["art"] == WIRE)


def _edit(client, **cells):
    return client.put(LINES, json={"edits": [{"index": "КБ1", "art": WIRE, **cells}]})


@pytest.mark.parametrize(("cells", "field"), [
    ({"per": "-2"}, "per"), ({"per": "abc"}, "per"), ({"per": "1e3"}, "per"), ({"per": "999999999"}, "per"),
    ({"per": ""}, "per"), ({"per": "1,2,3"}, "per"), ({"per": "NaN"}, "per"), ({"per": "Infinity"}, "per"),
    ({"scrap": "150"}, "scrap"), ({"scrap": "-10"}, "scrap"), ({"scrap": "5%"}, "scrap"),
])
def test_a_wrong_number_is_refused_at_its_cell_and_nothing_is_stored(kitset_api, cells, field):
    client, _lot = kitset_api
    _load(client)
    version = client.get("/api/techcards/kitsets/708К.4").json()["version"]
    before = _wire(client)

    refused = _edit(client, **cells)

    assert refused.status_code == 422, refused.text
    detail = refused.json()["detail"]
    assert detail["field"] == field
    assert detail["message"] == (
        "Количество на 1 шт — число от 0 до 10000." if field == "per" else "% брака — число от 0 до 100."
    )
    assert _wire(client) == before
    assert client.get("/api/techcards/kitsets/708К.4").json()["version"] == version


def test_a_comma_number_is_read_and_a_missing_cell_is_left_as_it_was(kitset_api):
    client, _lot = kitset_api
    _load(client)
    assert _edit(client, per="2,5", scrap="3").status_code == 200
    assert (_wire(client)["per"], _wire(client)["scrap"], _wire(client)["batch"]) == ("2.5", "3", "25")

    assert _edit(client, per=" 1.2 ").status_code == 200  # no «% брака» in the edit: it stays 3
    assert (_wire(client)["per"], _wire(client)["scrap"]) == ("1.2", "3")
    assert _edit(client, scrap="0").status_code == 200  # no «На 1 шт»: it stays 1,2, never 0
    assert (_wire(client)["per"], _wire(client)["scrap"]) == ("1.2", "0")
    assert _edit(client, name="Провод красный").status_code == 200
    assert (_wire(client)["per"], _wire(client)["scrap"], _wire(client)["name"]) == ("1.2", "0", "Провод красный")
    assert _edit(client, per="0", scrap="100").status_code == 200  # the bounds themselves are accepted
    assert (_wire(client)["per"], _wire(client)["scrap"]) == ("0", "100")


def test_a_save_that_met_another_save_of_the_card_is_applied_over_it(kitset_api, monkeypatch):
    """Two fast autosaves (обход 17.12, PRJ-02): the second read the card before the first wrote it — it is applied
    again over the fresh card instead of «Карточка проекта изменена конкурентно»."""
    client, _lot = kitset_api
    _load(client)
    original = kitset_reserve._store
    calls = []

    def first_meets_a_neighbour(current, updated, *args, **kwargs):
        calls.append(current.version)
        if len(calls) == 1:  # the neighbour row's save lands between our read and our write
            with app.state.techcards_uow_factory() as uow:
                fresh = uow.kitsets.get("708К.4")
                neighbour, _ = fresh.with_edits([{"index": "КБ1", "art": "43025-0400", "per": "3"}], who="Т", now=fresh.updated_at)
                uow.kitsets.save(neighbour)
                uow.commit()
        return original(current, updated, *args, **kwargs)

    monkeypatch.setattr(kitset_reserve, "_store", first_meets_a_neighbour)
    saved = _edit(client, per="4")

    assert saved.status_code == 200, saved.text
    assert calls == [calls[0], calls[0] + 1]
    components = {item["art"]: item["per"] for item in client.get("/api/techcards/kitsets/708К.4").json()["assemblies"][0]["components"]}
    assert (components[WIRE], components["43025-0400"]) == ("4", "3")


def test_a_save_that_keeps_meeting_other_saves_is_409(kitset_api, monkeypatch):
    client, _lot = kitset_api
    _load(client)

    def always_stale(*_args, **_kwargs):
        raise kitset_reserve.ConcurrentKitsetUpdate("Карточка проекта изменена конкурентно — обновите")

    monkeypatch.setattr(kitset_reserve, "_store", always_stale)
    refused = _edit(client, per="4")
    assert refused.status_code == 409
    assert refused.json()["detail"] == "Карточка проекта изменена конкурентно — обновите"


def test_an_edit_under_an_open_kit_request_names_it_and_the_same_run_recounts_it(kitset_api):
    """Prod 17.12: 312 м requested, 1248 м needed, request «К выдаче» — a composition edit never resizes the request;
    the answer names it, and the same run again (`PUT /run`) brings it in line."""
    client, _lot = kitset_api
    _load(client)
    assert client.post("/api/techcards/kitsets/708К.4/issue", json={"deadline": "2026-10-10", "indexes": ["КБ1"]}).status_code == 200

    renamed = _edit(client, name="Провод красный").json()["res"]
    assert renamed["kits"] == []  # the quantity did not change
    edited = _edit(client, per="6").json()["res"]
    assert edited["kits"] == [{"index": "КБ1", "no": "REQ.26.0000001", "status": "Новая"}]
    other_kb = client.put(LINES, json={"edits": [{"index": "КБ2", "art": "43030-0007", "per": "9"}]}).json()["res"]
    assert other_kb["kits"] == []  # КБ2 was not sent

    with app.state.fulfillment_uow_factory() as uow:
        kb1 = next(request for request in uow.fulfillment.list(limit=10) if "КБ1" in request.purpose)
    assert sum(line.requirement for line in kb1.lines if line.article == WIRE) == Decimal("15")  # still old

    card = client.get("/api/techcards/kitsets/708К.4").json()
    again = client.put("/api/techcards/kitsets/708К.4/run", json={
        "index": "КБ1", "run": card["assemblies"][0]["run"], "version": card["version"], "reason": "",
    })
    assert again.status_code == 200, again.text
    with app.state.fulfillment_uow_factory() as uow:
        kb1 = next(request for request in uow.fulfillment.list(limit=10) if "КБ1" in request.purpose)
    assert sum(line.requirement for line in kb1.lines if line.article == WIRE) == Decimal("60")


def _wire_lot():
    """The wire accepted under another article and name than the spec row's."""
    lot = StockLot.create(
        warehouse="ЦАР", grn="PPM.26.000003", package="", name="Провод НВ-4 0.5 мм² красный",
        item_type="Провод", purpose="Склад", unit="м", quantity=Decimal("148"), storage_location="2A1",
        source_receiving_ids=("receiving-wire",), article="НВ-4 0,5 кр",
    )
    with app.state.fulfillment_uow_factory() as uow:
        uow.warehouse.add(lot)
        uow.commit()
    return lot


def test_a_lot_picked_in_the_spec_covers_its_position_and_is_not_ordered_again(kitset_api):
    client, _lot = kitset_api
    app.dependency_overrides[authenticated_principal] = _principal({"projects": "edit", "newrequest": "edit"})
    _load(client, deadline="2026-10-20")
    lot = _wire_lot()
    before = {line["art"]: line for line in client.get("/api/techcards/kitsets/708К.4/supply").json()["lines"]}
    assert (before[WIRE]["free"], before[WIRE]["short"]) == ("0", "15")  # not matched by article or name

    picked = _edit(client, lot={"lot_id": str(lot.id), "warehouse": "ЦАР", "grn": lot.grn, "package": ""})
    assert picked.status_code == 200, picked.text
    supply = {line["art"]: line for line in client.get("/api/techcards/kitsets/708К.4/supply").json()["lines"]}
    # 133 м free + the project's own reserve of 15 м on it
    assert (supply[WIRE]["free"], supply[WIRE]["short"], supply[WIRE]["grn"]) == ("148", "0", "PPM.26.000003")

    ordered = client.post("/api/techcards/kitsets/708К.4/order-missing", json={"articles": [WIRE], "deadline": "2026-10-15"}).json()
    assert ordered["created"] == []
    assert [item["kind"] for item in ordered["skipped"]] == ["хватает на складе"]
    everything = client.post("/api/techcards/kitsets/708К.4/order-missing", json={"deadline": "2026-10-15"}).json()
    assert WIRE not in {item["art"] for item in everything["created"]}


def test_a_lot_in_another_unit_stays_in_the_common_pool(kitset_api):
    client, _lot = kitset_api
    _load(client)
    lot = StockLot.create(
        warehouse="ЦАР", grn="PPM.26.000004", package="", name="Провод НВ-4 бухта", item_type="Провод",
        purpose="Склад", unit="шт", quantity=Decimal("2"), storage_location="2A2",
        source_receiving_ids=("receiving-coil",), article="НВ-4 бухта",
    )
    with app.state.fulfillment_uow_factory() as uow:
        uow.warehouse.add(lot)
        uow.commit()
    assert _edit(client, lot={"lot_id": str(lot.id), "warehouse": "ЦАР", "grn": lot.grn, "package": ""}).status_code == 200
    supply = {line["art"]: line for line in client.get("/api/techcards/kitsets/708К.4/supply").json()["lines"]}
    assert (supply[WIRE]["free"], supply[WIRE]["short"]) == ("0", "15")


@pytest.mark.parametrize(("deadline", "status"), [("2026-09-28", 422), ("2026-09-29", 200)])
def test_a_purchase_deadline_in_the_past_is_refused(kitset_api, deadline, status):
    client, _lot = kitset_api  # the shop's today: 29.09.2026
    app.dependency_overrides[authenticated_principal] = _principal({"projects": "edit", "newrequest": "edit"})
    _load(client)
    answer = client.post("/api/techcards/kitsets/708К.4/order-missing", json={"articles": [WIRE], "deadline": deadline})
    assert answer.status_code == status, answer.text
    if status == 422:
        assert answer.json()["detail"] == "Срок закупки уже прошёл — укажите сегодняшнюю или более позднюю дату."
        with app.state.uow_factory() as uow:
            assert uow.requests.recent(10) == []


def test_a_past_project_deadline_is_not_used_as_the_purchase_deadline(kitset_api):
    client, _lot = kitset_api
    app.dependency_overrides[authenticated_principal] = _principal({"projects": "edit", "newrequest": "edit"})
    _load(client, deadline="2026-09-01")
    answer = client.post("/api/techcards/kitsets/708К.4/order-missing", json={"articles": [WIRE]})
    assert answer.status_code == 422
    assert "Дедлайн проекта уже прошёл" in answer.json()["detail"]
