"""SK-14: the item type dictionary — canonical list, the stock tail, aliases, saving and renaming a type."""

from tests.warehouse.test_api import quick_payload
import json
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.main import app
from app.modules.warehouse.domain import StockLot, WarehouseValidationError
from app.modules.warehouse.item_types import (
    ITEM_TYPES_CANON,
    canonical_item_type,
    merge_item_types,
    normalize_item_types,
)
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import AuditEventRow
from tests.factories import Actor
from tests.warehouse.test_api import warehouse_api  # noqa: F401 — fixture


@pytest.mark.parametrize(("typed", "canonical"), [
    ("Мультипровод", "Кабель"),
    ("  МУЛЬТИПРОВОД ", "Кабель"),
    ("ТуТ", "Термоусадочная трубка"),
    ("тут", "Термоусадочная трубка"),
    ("ТтК", "Термоусадочная трубка"),
    ("термоусадка", "Термоусадочная трубка"),
    ("Термоусадочная  трубка (ТуТ)", "Термоусадочная трубка"),
    ("Коаксиальный провод", "Коаксиальный кабель"),
    ("  Разъёмы  ", "Разъёмы"),  # unknown: kept as typed, only trimmed
    ("Тутовник", "Тутовник"),  # the whole value must match, not a prefix
    ("", ""),
    (None, ""),
])
def test_old_spellings_go_to_the_canonical_type(typed, canonical):
    assert canonical_item_type(typed) == canonical


def test_merge_keeps_the_list_order_and_adds_new_values_without_case_or_space_duplicates():
    assert merge_item_types(["Кабель", "Лента"], ["кабель", " ЛЕНТА ", "Разъём", "", "разъём", "Реле"]) == [
        "Кабель", "Лента", "Разъём", "Реле",
    ]


def test_saved_list_is_trimmed_deduplicated_and_capped():
    assert normalize_item_types("  Лента \r\nКабель\n\nкабель\nПровод   Монтажный\n" + "Я" * 81) == [
        "Лента", "Кабель", "Провод Монтажный",
    ]
    assert len(normalize_item_types([f"Тип {n}" for n in range(250)])) == 200


def _lot(grn, item_type, warehouse="ЦАР", package=""):
    return StockLot.create(
        warehouse=warehouse, grn=grn, package=package, name="Позиция", item_type=item_type, purpose="Склад",
        unit="шт", quantity=Decimal("1"), storage_location="1F4", source_receiving_ids=(f"test:{grn}",),
    )


def _put(*lots):
    with app.state.warehouse_uow_factory() as uow:
        for lot in lots:
            uow.warehouse.add(lot)
        uow.commit()


def _audit(event_type):
    with app.state.warehouse_uow_factory() as uow:
        return list(uow.session.execute(
            select(AuditEventRow.aggregate_id, AuditEventRow.details).where(AuditEventRow.event_type == event_type)
        ))


def _types_of_lots():
    with app.state.warehouse_uow_factory() as uow:
        return {lot.grn: (lot.item_type, lot.version) for lot in uow.warehouse.every()}


def test_dictionary_is_the_canon_until_saved_and_the_stock_types_are_its_canonical_tail(warehouse_api):  # noqa: F811
    client, _lot_fixture = warehouse_api  # «Комплектующие»
    _put(_lot("OLD.26.0000001", "ТуТ"), _lot("OLD.26.0000002", "тут", warehouse="ЖУК"), _lot("OLD.26.0000003", "кабель"))

    body = client.get("/api/stock/item-types").json()

    assert body["types"] == list(ITEM_TYPES_CANON)
    assert body["counts"] == {"Комплектующие": 1, "ТуТ": 1, "тут": 1, "кабель": 1}
    # The tail is canonical and without the case duplicates of the list («кабель» is «Кабель»).
    assert body["choices"] == [*ITEM_TYPES_CANON, "Комплектующие"]


def test_saving_the_dictionary_replaces_it_and_is_journaled(warehouse_api):  # noqa: F811
    client, _ = warehouse_api

    response = client.put("/api/stock/item-types", json={"types": [" Лента", "Кабель", "лента", ""]})

    assert response.status_code == 200, response.text
    assert response.json()["types"] == ["Лента", "Кабель"]
    assert response.json()["message"] == "Справочник типов сохранён: 2."
    assert client.get("/api/stock/item-types").json()["choices"] == ["Лента", "Кабель", "Комплектующие"]
    [(_, details)] = _audit("warehouse.item_types_saved")
    assert json.loads(details["types"]) == ["Лента", "Кабель"]

    empty = client.put("/api/stock/item-types", json={"types": ["", "  "]})
    assert empty.status_code == 422
    assert empty.json()["detail"] == "Список типов пуст — нужен хотя бы один."
    assert client.get("/api/stock/item-types").json()["types"] == ["Лента", "Кабель"]


def test_rename_changes_the_type_in_every_row_of_both_warehouses_and_journals_each(warehouse_api):  # noqa: F811
    client, _ = warehouse_api
    _put(_lot("OLD.26.0000001", "Разъёмы"), _lot("OLD.26.0000002", "Разъёмы", warehouse="ЖУК", package="П1"),
         _lot("OLD.26.0000003", "разъёмы"))

    response = client.post("/api/stock/item-types/rename", json={"source": " Разъёмы ", "target": "Соединитель"})

    assert response.status_code == 200, response.text
    assert response.json()["message"] == "Тип «Разъёмы» → «Соединитель». Переименовано: 2 строки."
    types = _types_of_lots()
    assert types["OLD.26.0000001"] == ("Соединитель", 2)
    assert types["OLD.26.0000002"] == ("Соединитель", 2)
    assert types["OLD.26.0000003"] == ("разъёмы", 1)  # exact match only, as stock05TypeRename_
    events = _audit("warehouse.row_edited")
    assert len(events) == 2
    assert {details["reason"] for _, details in events} == {"переименование типа «Разъёмы» → «Соединитель»"}
    assert {details["changes"] for _, details in events} == {"ТИП: «Разъёмы» → «Соединитель»"}


def test_rename_to_an_alias_writes_the_canonical_type_and_merges_into_an_existing_one(warehouse_api):  # noqa: F811
    client, _ = warehouse_api
    _put(_lot("OLD.26.0000001", "ТтК"), _lot("OLD.26.0000002", "Термоусадочная трубка"))

    response = client.post("/api/stock/item-types/rename", json={"source": "ТтК", "target": "ТуТ"})

    assert response.json()["message"] == "Тип «ТтК» → «ТуТ». Переименовано: 1 строка."
    assert _types_of_lots()["OLD.26.0000001"] == ("Термоусадочная трубка", 2)
    assert client.get("/api/stock/item-types").json()["counts"]["Термоусадочная трубка"] == 2


def test_rename_without_rows_or_names(warehouse_api):  # noqa: F811
    client, _ = warehouse_api

    none = client.post("/api/stock/item-types/rename", json={"source": "Реле", "target": "Кабель"})
    assert none.status_code == 200
    assert none.json()["message"] == "Строк с типом «Реле» на складе нет."
    same = client.post("/api/stock/item-types/rename", json={"source": "Комплектующие", "target": "Комплектующие"})
    assert same.json()["message"] == "Тип «Комплектующие» → «Комплектующие». Переименовано: 0 строк."
    assert _audit("warehouse.row_edited") == []

    blank = client.post("/api/stock/item-types/rename", json={"source": "Комплектующие", "target": " "})
    assert blank.status_code == 422
    assert blank.json()["detail"] == "Нужны оба названия: что меняем и на что."


def test_rename_of_a_listed_type_renames_it_in_the_dictionary_too(warehouse_api):  # noqa: F811
    """STK-18: «Расходники» → «Расходные материалы» leaves no «нет в справочнике» and no old name in the list."""
    client, _ = warehouse_api
    client.put("/api/stock/item-types", json={"types": ["Комплектующие", "Расходники", "Провод"]})
    _put(_lot("OLD.26.0000001", "Расходники"), _lot("OLD.26.0000002", "Расходники", warehouse="ЖУК"))

    response = client.post("/api/stock/item-types/rename", json={"source": "Расходники", "target": " Расходные материалы "})

    assert response.status_code == 200, response.text
    assert response.json()["errors"] == []
    assert response.json()["message"] == "Тип «Расходники» → «Расходные материалы». Переименовано: 2 строки."
    body = client.get("/api/stock/item-types").json()
    assert body["types"] == ["Комплектующие", "Расходные материалы", "Провод"]  # in the old one's place
    assert body["counts"] == {"Комплектующие": 1, "Расходные материалы": 2}
    assert body["choices"] == ["Комплектующие", "Расходные материалы", "Провод"]
    saved = _audit("warehouse.item_types_saved")
    assert [json.loads(details["types"]) for _, details in saved][-1] == ["Комплектующие", "Расходные материалы", "Провод"]


def test_rename_into_a_listed_type_drops_the_old_name_from_the_dictionary(warehouse_api):  # noqa: F811
    client, _ = warehouse_api
    client.put("/api/stock/item-types", json={"types": ["Лента", "Изолента", "Кабель"]})
    _put(_lot("OLD.26.0000001", "Изолента"))

    response = client.post("/api/stock/item-types/rename", json={"source": "Изолента", "target": "лента"})

    assert response.json()["errors"] == []
    assert _types_of_lots()["OLD.26.0000001"] == ("Лента", 2)
    assert client.get("/api/stock/item-types").json()["types"] == ["Лента", "Кабель"]


def test_rename_of_a_listed_type_without_rows_still_renames_it_in_the_dictionary(warehouse_api):  # noqa: F811
    client, _ = warehouse_api

    response = client.post("/api/stock/item-types/rename", json={"source": "Лента", "target": "Лента изоляционная"})

    assert response.status_code == 200
    assert response.json()["message"] == "Строк с типом «Лента» на складе нет."
    types = client.get("/api/stock/item-types").json()["types"]
    assert "Лента" not in types and types[ITEM_TYPES_CANON.index("Лента")] == "Лента изоляционная"


def test_rename_of_a_type_outside_the_dictionary_leaves_the_dictionary(warehouse_api):  # noqa: F811
    client, _ = warehouse_api  # «Комплектующие» is on the stock, not in the canonical list

    response = client.post("/api/stock/item-types/rename", json={"source": "Комплектующие", "target": "Соединитель"})

    assert response.json()["message"] == "Тип «Комплектующие» → «Соединитель». Переименовано: 1 строка."
    assert client.get("/api/stock/item-types").json()["types"] == list(ITEM_TYPES_CANON)
    assert _audit("warehouse.item_types_saved") == []


def _skip_rows_of(monkeypatch, grn):
    real = StockLot.edit_row

    def edit_row(lot, values):
        if lot.grn == grn:
            raise WarehouseValidationError("Строка занята")
        return real(lot, values)

    monkeypatch.setattr(StockLot, "edit_row", edit_row)


def test_a_rename_with_skipped_rows_keeps_the_old_name_in_the_dictionary(warehouse_api, monkeypatch):  # noqa: F811
    """The skipped row still carries «Расходники»: the old name stays listed, next to the new one."""
    client, _ = warehouse_api
    client.put("/api/stock/item-types", json={"types": ["Комплектующие", "Расходники", "Провод"]})
    _put(_lot("OLD.26.0000001", "Расходники"), _lot("OLD.26.0000002", "Расходники"))
    _skip_rows_of(monkeypatch, "OLD.26.0000002")

    response = client.post("/api/stock/item-types/rename", json={"source": "Расходники", "target": "Расходные материалы"})

    assert [row["grn"] for row in response.json()["errors"]] == ["OLD.26.0000002"]
    assert response.json()["message"] == "Тип «Расходники» → «Расходные материалы». Переименовано: 1 строка."
    assert _types_of_lots()["OLD.26.0000001"] == ("Расходные материалы", 2)
    assert _types_of_lots()["OLD.26.0000002"] == ("Расходники", 1)
    assert client.get("/api/stock/item-types").json()["types"] == ["Комплектующие", "Расходные материалы", "Расходники", "Провод"]


def test_a_rename_with_every_row_skipped_leaves_the_dictionary(warehouse_api, monkeypatch):  # noqa: F811
    client, _ = warehouse_api
    client.put("/api/stock/item-types", json={"types": ["Комплектующие", "Расходники"]})
    _put(_lot("OLD.26.0000002", "Расходники"))
    _skip_rows_of(monkeypatch, "OLD.26.0000002")

    response = client.post("/api/stock/item-types/rename", json={"source": "Расходники", "target": "Расходные материалы"})

    assert response.json()["message"] == "Тип «Расходники» → «Расходные материалы». Переименовано: 0 строк."
    assert client.get("/api/stock/item-types").json()["types"] == ["Комплектующие", "Расходники"]
    assert len(_audit("warehouse.item_types_saved")) == 1  # the save of the list only


def test_quick_entry_writes_the_canonical_type(warehouse_api):  # noqa: F811
    client, _ = warehouse_api

    response = client.post("/api/stock/batches", json=quick_payload({"items": [
        {"unit": "шт", "article": "A-1", "quantity": "1", "storage_location": "1F4", "item_type": " мультипровод "},
        {"unit": "шт", "article": "A-2", "quantity": "1", "storage_location": "1F4", "item_type": "Реле"},
    ]}))

    assert response.status_code == 200, response.text
    assert [lot["item_type"] for lot in response.json()["lots"]] == ["Кабель", "Реле"]


@pytest.mark.parametrize(("method", "path", "body"), [
    ("get", "/api/stock/item-types", None),
    ("put", "/api/stock/item-types", {"types": ["Кабель"]}),
    ("post", "/api/stock/item-types/rename", {"source": "Комплектующие", "target": "Кабель"}),
])
def test_the_dictionary_needs_warehouse_edit(warehouse_api, method, path, body):  # noqa: F811
    client, _ = warehouse_api
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(name="Сметчик", department="КБ"), email="estimator@example.test",
        roles=frozenset({"commercial"}), permissions={"warehouse": "view"},
    )

    response = getattr(client, method)(path, **({"json": body} if body is not None else {}))

    assert response.status_code == 403


def test_lugs_are_their_own_type_not_terminals():
    # owner 26.10.2026: «тип наконечник, а не терминал»
    from app.modules.warehouse.item_types import canonical_item_type
    assert "Наконечник" in ITEM_TYPES_CANON and "Терминал" in ITEM_TYPES_CANON
    assert canonical_item_type("наконечник кольцевой") == "Наконечник"
    assert canonical_item_type(" Наконечник втулочный ") == "Наконечник"
