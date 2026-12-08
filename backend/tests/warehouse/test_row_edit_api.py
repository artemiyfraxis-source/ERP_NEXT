"""SK-7 over HTTP: PUT /api/stock/batches/{id}/row — the whole stock row by hand."""

import pytest
from sqlalchemy import select

from app.main import app
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import AuditEventRow
from tests.factories import Actor
from tests.warehouse.test_api import warehouse_api  # noqa: F401 — fixture


def _audit(event_type):
    with app.state.warehouse_uow_factory() as uow:
        rows = uow.session.execute(
            select(AuditEventRow.actor_name, AuditEventRow.details).where(AuditEventRow.event_type == event_type)
        )
        return [tuple(row) for row in rows]


def test_row_edit_sets_fields_and_journals_the_diff(warehouse_api):  # noqa: F811
    client, lot = warehouse_api

    response = client.put(f"/api/stock/batches/{lot.id}/row", json={
        "version": lot.version, "item_type": "соединитель", "storage_location": "Стеллаж у окна",
        "unit_mass_g": "0,5", "expiry_date": "2027-03-01", "manufacturer": "Molex",
    })

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["lot"] | {
        "item_type": "Соединитель", "storage_location": "Стеллаж у окна", "unit_mass_g": "0.5",
        "expiry_date": "2027-03-01", "manufacturer": "Molex", "inbound": "10", "written_off": "0",
        "reserved": "0", "balance": "10", "version": lot.version + 1, "grn": lot.grn,
    } == body["lot"]
    assert body["message"] == "Строка FRX.26.0000001 обновлена: 5 полей."
    assert [change["column"] for change in body["changes"]] == [
        "ТИП", "МЕСТО ХРАНЕНИЯ", "МАССА 1 ШТ, Г", "СРОК ГОДНОСТИ", "ПРОИЗВОДИТЕЛЬ",
    ]
    [(actor_name, details)] = _audit("warehouse.row_edited")
    assert details["changes"].startswith("ТИП: «Комплектующие» → «Соединитель»; МЕСТО ХРАНЕНИЯ: «1F4» → «Стеллаж у окна»")
    assert actor_name == "Кладовщик"


@pytest.mark.parametrize(("fields", "said"), [
    ({"manufacturer": "Molex"}, "1 поле"),
    ({"manufacturer": "Molex", "description": "Без коробки"}, "2 поля"),
])
def test_row_edit_counts_the_fields_in_russian(warehouse_api, fields, said):  # noqa: F811
    client, lot = warehouse_api

    response = client.put(f"/api/stock/batches/{lot.id}/row", json={"version": lot.version, **fields})

    assert response.json()["message"] == f"Строка FRX.26.0000001 обновлена: {said}."


def test_empty_numbers_are_not_touched_and_same_values_change_nothing(warehouse_api):  # noqa: F811
    client, lot = warehouse_api

    response = client.put(f"/api/stock/batches/{lot.id}/row", json={
        "version": lot.version, "article": lot.article, "inbound": " ", "written_off": None,
    })

    assert response.status_code == 200, response.text
    assert response.json()["message"] == "Изменений нет."
    assert response.json()["lot"]["version"] == lot.version
    assert response.json()["lot"]["inbound"] == "10"
    assert _audit("warehouse.row_edited") == []


@pytest.mark.parametrize(("extra", "detail"), [
    ({"grn": "FRX.26.0000002"}, None),
    ({"package": "P2"}, None),
    ({"warehouse": "ЖУК"}, None),
    ({"unit_mass_g": "abc"}, "Масса 1 шт — не число: «abc»"),
    ({"expiry_date": "31.12.2030"}, "Срок годности — дата ГГГГ-ММ-ДД, а не «31.12.2030»"),
    ({"article": ""}, "Артикул обязателен"),
])
def test_row_edit_refuses_key_fields_and_broken_quantities(warehouse_api, extra, detail):  # noqa: F811
    client, lot = warehouse_api

    response = client.put(f"/api/stock/batches/{lot.id}/row", json={"version": lot.version, **extra})

    assert response.status_code == 422, response.text
    if detail:
        assert response.json()["detail"] == detail
    assert client.get("/api/stock").json()["lots"][0]["version"] == lot.version


def test_row_edit_of_a_stale_form_is_a_conflict(warehouse_api):  # noqa: F811
    client, lot = warehouse_api
    first = client.put(f"/api/stock/batches/{lot.id}/row", json={"version": lot.version, "name": "A"})

    stale = client.put(f"/api/stock/batches/{lot.id}/row", json={"version": lot.version, "name": "B"})

    assert first.status_code == 200, first.text
    assert stale.status_code == 409


QUANTITY_REFUSAL = (
    "Количество правкой строки не меняется: ПРИХОД, СПИСАНО и РЕЗЕРВ меняются только операциями — "
    "приход, списание, возврат; резерв — через комплектацию."
)


@pytest.mark.parametrize("extra", [
    {"inbound": "12"}, {"inbound": "10"}, {"inbound": "-1"}, {"inbound": "abc"}, {"inbound": 0},
    {"written_off": "4"}, {"written_off": "0"},
    {"reserved": "3"}, {"reserved": "0"},
    {"name": "Разъём питания", "reserved": "1"},
])
def test_row_edit_refuses_every_quantity_with_one_message(warehouse_api, extra):  # noqa: F811
    # Warehouse audit (owner 23.11.2026): quantities move only by operations, never by the row edit — even the same
    # number as now, so a stale client cannot overwrite what an operation did meanwhile.
    client, lot = warehouse_api

    response = client.put(f"/api/stock/batches/{lot.id}/row", json={"version": lot.version, **extra})

    assert (response.status_code, response.json()["detail"]) == (422, QUANTITY_REFUSAL)
    stored = client.get("/api/stock").json()["lots"][0]
    assert (stored["version"], stored["name"], stored["inbound"], stored["written_off"], stored["reserved"]) == (
        lot.version, "Разъём", "10", "0", "0")
    assert _audit("warehouse.row_edited") == []


def test_quantity_refusal_does_not_hide_a_version_conflict_of_a_text_edit(warehouse_api):  # noqa: F811
    client, lot = warehouse_api
    assert client.put(f"/api/stock/batches/{lot.id}/row", json={"version": lot.version, "name": "A"}).status_code == 200

    stale = client.put(f"/api/stock/batches/{lot.id}/row", json={"version": lot.version, "name": "B"})
    stale_with_quantity = client.put(f"/api/stock/batches/{lot.id}/row",
                                     json={"version": lot.version, "reserved": "1"})

    assert stale.status_code == 409
    assert (stale_with_quantity.status_code, stale_with_quantity.json()["detail"]) == (422, QUANTITY_REFUSAL)
    assert client.get("/api/stock").json()["lots"][0]["name"] == "A"


TYPE_HINT = "Тип — из справочника типов склада (Ещё → Типы)."


@pytest.mark.parametrize(("typed", "stored"), [
    ("Кабель", "Кабель"), ("  кабель ", "Кабель"), ("ТУТ", "Термоусадочная трубка"),
])
def test_a_new_type_from_the_dictionary_is_set_as_the_list_spells_it(warehouse_api, typed, stored):  # noqa: F811
    client, lot = warehouse_api

    response = client.put(f"/api/stock/batches/{lot.id}/row", json={"version": lot.version, "item_type": typed})

    assert response.status_code == 200, response.text
    assert response.json()["lot"]["item_type"] == stored
    [(_, details)] = _audit("warehouse.row_edited")
    assert details["changes"] == f"ТИП: «Комплектующие» → «{stored}»"


def test_a_new_type_outside_the_dictionary_is_refused(warehouse_api):  # noqa: F811
    client, lot = warehouse_api

    response = client.put(f"/api/stock/batches/{lot.id}/row",
                          json={"version": lot.version, "item_type": "Разъёмы", "name": "Разъём питания"})

    assert (response.status_code, response.json()["detail"]) == (422, f"Тип «Разъёмы» не из справочника. {TYPE_HINT}")
    stored = client.get("/api/stock").json()["lots"][0]
    assert (stored["version"], stored["item_type"], stored["name"]) == (lot.version, "Комплектующие", "Разъём")
    assert _audit("warehouse.row_edited") == []


def test_the_saved_dictionary_replaces_the_canonical_one(warehouse_api):  # noqa: F811
    client, lot = warehouse_api
    saved = client.put("/api/stock/item-types", json={"types": ["Разъёмы", "Кабель"]})
    assert saved.status_code == 200, saved.text

    refused = client.put(f"/api/stock/batches/{lot.id}/row", json={"version": lot.version, "item_type": "Соединитель"})
    allowed = client.put(f"/api/stock/batches/{lot.id}/row", json={"version": lot.version, "item_type": "разъёмы"})

    assert refused.status_code == 422 and refused.json()["detail"].endswith(TYPE_HINT)
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["lot"]["item_type"] == "Разъёмы"


def test_a_legacy_off_dictionary_type_left_as_is_does_not_block_other_fields(warehouse_api):  # noqa: F811
    client, lot = warehouse_api  # «Комплектующие» is not in the dictionary

    unchanged = client.put(f"/api/stock/batches/{lot.id}/row",
                           json={"version": lot.version, "item_type": " Комплектующие ", "manufacturer": "Molex"})
    omitted = client.put(f"/api/stock/batches/{lot.id}/row",
                         json={"version": unchanged.json()["lot"]["version"], "name": "Разъём питания"})

    assert unchanged.status_code == 200, unchanged.text
    assert [change["column"] for change in unchanged.json()["changes"]] == ["ПРОИЗВОДИТЕЛЬ"]
    assert omitted.status_code == 200, omitted.text
    assert (omitted.json()["lot"]["item_type"], omitted.json()["lot"]["name"]) == ("Комплектующие", "Разъём питания")
    assert len(_audit("warehouse.row_edited")) == 2


def test_an_empty_type_still_clears_it(warehouse_api):  # noqa: F811
    client, lot = warehouse_api

    response = client.put(f"/api/stock/batches/{lot.id}/row", json={"version": lot.version, "item_type": ""})

    assert response.status_code == 200, response.text
    assert response.json()["lot"]["item_type"] == ""


def test_row_edit_needs_warehouse_edit(warehouse_api):  # noqa: F811
    client, lot = warehouse_api
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(name="Сметчик", department="КБ"),
        email="estimator@example.test",
        roles=frozenset({"commercial"}),
        permissions={"warehouse": "view"},
    )

    response = client.put(f"/api/stock/batches/{lot.id}/row", json={"version": lot.version, "name": "X"})

    assert response.status_code == 403


def test_expiry_required_can_be_switched_on_without_a_date_and_off_again_and_is_journaled(warehouse_api):  # noqa: F811
    client, lot = warehouse_api
    url = f"/api/stock/batches/{lot.id}/row"

    on = client.put(url, json={"version": lot.version, "expiry_required": True})
    assert on.status_code == 200, on.text
    assert on.json()["lot"]["expiry_required"] is True and on.json()["lot"]["expiry_date"] is None
    assert [change["column"] for change in on.json()["changes"]] == ["СРОК ГОДНОСТИ ОБЯЗАТЕЛЕН"]

    off = client.put(url, json={"version": on.json()["lot"]["version"], "expiry_required": False})
    assert off.status_code == 200, off.text
    assert off.json()["lot"]["expiry_required"] is False
    changes = [details["changes"] for _, details in _audit("warehouse.row_edited")]
    assert changes[0].endswith("СРОК ГОДНОСТИ ОБЯЗАТЕЛЕН: «—» → «да»") or "→ «да»" in changes[0]
    assert "«да» → «нет»" in changes[1]


def test_a_type_already_on_the_stock_is_accepted_as_the_form_offers_it(warehouse_api):  # noqa: F811
    # Coordinator review 08.12: the form offers the dictionary plus the types already on the stock
    # (`item_type_dictionary().choices`); the server takes the same list (`listed_item_type`).
    client, lot = warehouse_api  # «Комплектующие» lies on the stock, not in the saved dictionary below
    assert client.put("/api/stock/item-types", json={"types": ["Разъёмы", "Кабель"]}).status_code == 200

    response = client.put(f"/api/stock/batches/{lot.id}/row",
                          json={"version": lot.version, "item_type": " КОМПЛЕКТУЮЩИЕ ", "manufacturer": "Molex"})

    assert response.status_code == 200, response.text
    assert response.json()["lot"]["item_type"] == "Комплектующие"
