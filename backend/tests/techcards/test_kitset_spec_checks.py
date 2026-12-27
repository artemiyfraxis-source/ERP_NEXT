"""Обход 17.12.2026, lane PJ-SPEC: «Спецификация» refuses wrong numbers instead of storing 0, a missing cell means
«unchanged», a save that met another save of the card is applied again, an edit under an open kit request says so,
a ГРН picked in the spec counts for its position in «Снабжение», and a past purchase deadline is refused."""

from datetime import datetime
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
        "Количество на 1 шт — число от 0 до 100 000." if field == "per" else "% брака — число от 0 до 100."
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
    changes = [{"article": WIRE, "name": "Провод красный", "unit": "м", "was": "15", "need": "60"}]
    assert edited["kits"] == [
        {"index": "КБ1", "no": "REQ.26.0000001", "status": "Новая", "resizable": True, "changes": changes}]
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
    # The same run writes nothing to the card: no «вручную», no new version (ревью #1463, BLOCKER).
    after = client.get("/api/techcards/kitsets/708К.4").json()
    assert (after["version"], after["assemblies"][0]["run_manual"]) == (card["version"], False)
    assert again.json()["res"]["version"] == card["version"]
    assert after["kit_stale"] == []  # recounted: the card no longer warns


def test_the_card_warns_about_an_open_request_until_it_is_recounted_anywhere(kitset_api):
    client, _lot = kitset_api
    _load(client)
    assert client.post("/api/techcards/kitsets/708К.4/issue", json={"deadline": "2026-10-10", "indexes": ["КБ1"]}).status_code == 200
    assert client.get("/api/techcards/kitsets/708К.4").json()["kit_stale"] == []
    assert _edit(client, per="6").status_code == 200
    card = client.get("/api/techcards/kitsets/708К.4").json()
    ((stale,), made) = card["kit_stale"], card["kit_made"]
    assert {key: stale[key] for key in ("index", "no", "status")} == {
        "index": "КБ1", "no": "REQ.26.0000001", "status": "Новая"} and made == []
    assert [(item["was"], item["need"]) for item in stale["changes"]] == [("15", "60")]
    assert _edit(client, per="1,5").status_code == 200  # back to what the request holds
    assert client.get("/api/techcards/kitsets/708К.4").json()["kit_stale"] == []


def _store_rows(mutate):
    with app.state.techcards_uow_factory() as uow:
        kitset = uow.kitsets.get("708К.4")
        uow.kitsets.save(mutate(kitset))
        uow.commit()


def test_a_stored_value_outside_the_bounds_can_still_be_corrected(kitset_api):
    """An import stored «-2» and «150» (imports have no bounds): the screen shows them and must be able to fix them."""
    from dataclasses import replace

    client, _lot = kitset_api
    _load(client)

    def broken(kitset):
        kb1 = kitset.assembly("КБ1")
        rows = tuple(replace(row, per_unit=Decimal("-2"), scrap_pct=Decimal("150")) if row.article == WIRE else row
                     for row in kb1.components)
        return replace(kitset, assemblies=(replace(kb1, components=rows), *kitset.assemblies[1:]))

    _store_rows(broken)
    assert (_wire(client)["per"], _wire(client)["scrap"]) == ("-2", "150")
    fixed = _edit(client, per="1", scrap="5", base={"per": "-2", "scrap": "150"})
    assert fixed.status_code == 200, fixed.text
    assert (_wire(client)["per"], _wire(client)["scrap"]) == ("1", "5")


def test_two_rows_of_one_article_in_a_kb_are_edited_each_by_its_place(kitset_api):
    from dataclasses import replace

    client, _lot = kitset_api
    _load(client)

    def doubled(kitset):
        kb1 = kitset.assembly("КБ1")
        wire = next(row for row in kb1.components if row.article == WIRE)
        rows = (*kb1.components, replace(wire, per_unit=Decimal("4")))
        return replace(kitset, assemblies=(replace(kb1, components=rows), *kitset.assemblies[1:]))

    _store_rows(doubled)
    rows = [item for item in client.get("/api/techcards/kitsets/708К.4").json()["assemblies"][0]["components"] if item["art"] == WIRE]
    assert [(row["pos"], row["per"]) for row in rows] == [(0, "1.5"), (2, "4")]

    second = client.put(LINES, json={"edits": [{"index": "КБ1", "art": WIRE, "pos": 2, "per": "5", "base": {"per": "4"}}]})
    assert second.status_code == 200, second.text
    first = client.put(LINES, json={"edits": [{"index": "КБ1", "art": WIRE, "pos": 0, "per": "2", "base": {"per": "1,5"}}]})
    assert first.status_code == 200, first.text
    rows = [item for item in client.get("/api/techcards/kitsets/708К.4").json()["assemblies"][0]["components"] if item["art"] == WIRE]
    assert [row["per"] for row in rows] == ["2", "5"]

    moved = client.put(LINES, json={"edits": [{"index": "КБ1", "art": WIRE, "pos": 1, "per": "9"}]})
    assert moved.status_code == 409 and moved.json()["detail"]["conflict"] == "row"

    lot = _wire_lot()
    binding = {"lot_id": str(lot.id), "warehouse": "ЦАР", "grn": lot.grn, "package": ""}
    second_lot = client.put(LINES, json={"edits": [{"index": "КБ1", "art": WIRE, "pos": 2, "lot": binding}]})
    assert second_lot.status_code == 422
    assert second_lot.json()["detail"] == f"«{WIRE}» в КБ1 не одной строкой: ГРН выбирайте в первой строке этого артикула."
    assert _held(lot) == []
    first_lot = client.put(LINES, json={"edits": [{"index": "КБ1", "art": WIRE, "pos": 0, "lot": binding}]})
    assert first_lot.status_code == 200, first_lot.text
    assert _held(lot) == [Decimal("70")]  # «на партию» of both rows: (2 + 5) × 10


def test_a_position_in_another_unit_than_the_request_is_not_an_old_quantity(kitset_api):
    """Prod: ТВ-40 «шт» in the request against «м» in the composition — a unit question, not «осталась со старым
    количеством»."""
    from dataclasses import replace

    client, _lot = kitset_api
    _load(client)
    assert client.post("/api/techcards/kitsets/708К.4/issue", json={"deadline": "2026-10-10", "indexes": ["КБ1"]}).status_code == 200
    with app.state.fulfillment_uow_factory() as uow:
        request = uow.fulfillment.list(limit=10)[0]
        lines = tuple(replace(line, unit="шт") if line.article == WIRE else line for line in request.lines)
        uow.fulfillment.add(replace(request, lines=lines))
        uow.commit()

    assert _edit(client, per="6").json()["res"]["kits"] == []
    assert client.get("/api/techcards/kitsets/708К.4").json()["kit_stale"] == []
    assert _edit(client, index="КБ1", art="43025-0400", per="3").json()["res"]["kits"] != []  # same unit: still said


@pytest.mark.parametrize("status", ["PARTLY_ISSUED", "READY", "ISSUED", "RETURNED", "DONE"])
def test_a_kit_request_that_is_never_resized_is_named_without_a_recount(kitset_api, status):
    """`resized()` refuses these statuses — the answer says so (`resizable` False): the shortage goes as «Довыдача»."""
    from dataclasses import replace

    from app.modules.fulfillment.domain import FulfillmentStatus

    client, _lot = kitset_api
    _load(client)
    assert client.post("/api/techcards/kitsets/708К.4/issue", json={"deadline": "2026-10-10", "indexes": ["КБ1"]}).status_code == 200
    with app.state.fulfillment_uow_factory() as uow:
        request = uow.fulfillment.list(limit=10)[0]
        partly = {"pieces_issued": 1} if status == "PARTLY_ISSUED" else {}  # 1 of 10 handed out
        uow.fulfillment.add(replace(request, status=FulfillmentStatus[status], **partly))
        uow.commit()

    edited = _edit(client, per="6").json()["res"]
    ((said,), changes) = edited["kits"], edited["kits"][0].pop("changes")
    assert said == {
        "index": "КБ1", "no": "REQ.26.0000001", "status": FulfillmentStatus[status].value, "resizable": False,
    }
    assert [(item["was"], item["need"]) for item in changes] == [("15", "60")]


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


# ── ревью #1463: одна ячейка с двух экранов, выбор ГРН при повторе, общий и чужой резерв партии ──


def test_a_cell_changed_from_another_screen_is_not_overwritten_and_other_cells_merge(kitset_api):
    client, _lot = kitset_api
    _load(client)
    assert _edit(client, per="2", base={"per": "1,5"}).status_code == 200  # the other tab

    stale = _edit(client, per="3", base={"per": "1,5"})  # this tab still read 1,5
    assert stale.status_code == 409
    detail = stale.json()["detail"]
    assert (detail["conflict"], detail["current"]) == ("per", "2")
    assert detail["message"] == (
        "«На 1 шт» у UL1007 22AWG уже изменили (карточку последним сохранял(а) Технолог): сейчас «2». "
        "Ваше значение не записано."
    )
    assert _wire(client)["per"] == "2"

    merged = _edit(client, name="Провод красный", base={"name": _wire(client)["name"]})  # another cell of the row
    assert merged.status_code == 200
    assert (_wire(client)["per"], _wire(client)["name"]) == ("2", "Провод красный")
    assert _edit(client, per="3", base={"per": "2"}).status_code == 200  # read again — written
    assert _wire(client)["per"] == "3"


def test_a_lot_bound_from_another_screen_is_not_moved_back(kitset_api):
    client, _lot = kitset_api
    _load(client)
    lot = _wire_lot()
    binding = {"lot_id": str(lot.id), "warehouse": "ЦАР", "grn": lot.grn, "package": ""}
    assert _edit(client, lot=binding, base={"lot": None}).status_code == 200

    stale = _edit(client, lot={}, base={"lot": None})  # a tab that never saw the pick clears it
    assert stale.status_code == 409
    assert stale.json()["detail"]["conflict"] == "lot"
    assert stale.json()["detail"]["current"]["grn"] == "PPM.26.000003"
    assert _wire(client)["lot"]["grn"] == "PPM.26.000003"
    assert _held(lot) == [Decimal("15")]


def _held(lot):
    with app.state.fulfillment_uow_factory() as uow:
        return [reserve.quantity for reserve in uow.kit_reserves.for_project("708К.4") if reserve.active and reserve.lot_id == lot.id]


def test_a_lot_pick_that_met_another_save_is_held_on_the_retry(kitset_api, monkeypatch):
    """The first attempt held the reserve (the lot's version rose) and gave it back after the card conflict: the retry
    does not compare the picker's version again, takes the same lot and holds exactly once."""
    client, _lot = kitset_api
    _load(client)
    lot = _wire_lot()
    original = kitset_reserve._store
    calls = []

    def first_meets_a_neighbour(current, updated, *args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            with app.state.techcards_uow_factory() as uow:
                fresh = uow.kitsets.get("708К.4")
                neighbour, _ = fresh.with_edits([{"index": "КБ1", "art": "43025-0400", "per": "3"}], who="Т", now=fresh.updated_at)
                uow.kitsets.save(neighbour)
                uow.commit()
        return original(current, updated, *args, **kwargs)

    monkeypatch.setattr(kitset_reserve, "_store", first_meets_a_neighbour)
    picked = _edit(client, lot={"lot_id": str(lot.id), "warehouse": "ЦАР", "grn": lot.grn, "package": "",
                                "version": lot.version})

    assert picked.status_code == 200, picked.text
    assert len(calls) == 2
    assert _wire(client)["lot"]["grn"] == "PPM.26.000003"
    assert _held(lot) == [Decimal("15")]  # one reserve, not one per attempt
    with app.state.fulfillment_uow_factory() as uow:
        stock = uow.warehouse.get(lot.id)
    assert (stock.reserved, stock.available) == (Decimal("15"), Decimal("133"))


def test_a_stale_picker_version_is_still_refused_on_the_first_attempt(kitset_api):
    client, _lot = kitset_api
    _load(client)
    lot = _wire_lot()
    refused = _edit(client, lot={"lot_id": str(lot.id), "warehouse": "ЦАР", "grn": lot.grn, "package": "",
                                 "version": lot.version - 1})
    assert refused.status_code == 409
    assert _held(lot) == [] and _wire(client)["lot"] is None


def test_a_lot_bound_by_two_rows_counts_once_for_the_first(kitset_api):
    client, lot = kitset_api  # 15 шт of 43025-0400
    _load(client)
    binding = {"lot_id": str(lot.id), "warehouse": "ЦАР", "grn": lot.grn, "package": ""}
    assert client.put(LINES, json={"edits": [{"index": "КБ1", "art": "43025-0400", "lot": binding}]}).status_code == 200
    assert client.put(LINES, json={"edits": [{"index": "КБ2", "art": "43030-0007", "lot": binding}]}).status_code == 200
    supply = {line["art"]: line for line in client.get("/api/techcards/kitsets/708К.4/supply").json()["lines"]}
    assert (supply["43025-0400"]["free"], supply["43025-0400"]["short"]) == ("15", "5")
    assert (supply["43030-0007"]["free"], supply["43030-0007"]["short"]) == ("0", "32")


def test_a_lot_partly_held_by_another_project_counts_only_what_is_left(kitset_api):
    from app.modules.fulfillment.application import HoldKitReserveCommand, hold_kit_reserve
    from tests.factories import Actor

    client, _lot = kitset_api
    app.dependency_overrides[authenticated_principal] = _principal({"projects": "edit", "newrequest": "edit"})
    _load(client, deadline="2026-10-20")
    lot = _wire_lot()
    with app.state.fulfillment_uow_factory() as uow:
        hold_kit_reserve(HoldKitReserveCommand(
            project="999К.1", item_index="КБ1", article="X", lot_id=lot.id, quantity=Decimal("140"), unit="м",
            actor=Actor(name="Кладовщик", department="Склад"), now=datetime(2026, 9, 29, 9, 0),
        ), uow)
        uow.commit()
    assert _edit(client, lot={"lot_id": str(lot.id), "warehouse": "ЦАР", "grn": lot.grn, "package": ""}).status_code == 200
    assert _held(lot) == [Decimal("8")]  # what the other project left

    supply = {line["art"]: line for line in client.get("/api/techcards/kitsets/708К.4/supply").json()["lines"]}
    assert (supply[WIRE]["free"], supply[WIRE]["short"]) == ("8", "7")
    ordered = client.post("/api/techcards/kitsets/708К.4/order-missing", json={"articles": [WIRE], "deadline": "2026-10-15"}).json()
    assert [(item["art"], item["quantity"]) for item in ordered["created"]] == [(WIRE, "7")]
