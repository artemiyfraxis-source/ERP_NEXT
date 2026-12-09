"""SK-10: «Внести позиции» row by row — a bad row is skipped and reported as {i, error}, the good ones are
entered (stock05Add_, Stock05.gs:734-794)."""

from tests.warehouse.test_api import quick_payload
from datetime import datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.main import app
from app.modules.warehouse.application import (
    AddManualStockCommand,
    ManualStockItem,
    add_manual_stock,
)
from app.modules.warehouse.domain import WarehouseValidationError
from app.modules.warehouse.infrastructure import SqlAlchemyWarehouseUnitOfWork
from app.modules.warehouse.grn_registry import GrnCounterRow
from app.shared.persistence import AuditEventRow
from tests.factories import Actor
from tests.warehouse.test_api import warehouse_api  # noqa: F401 — fixture
from tests.warehouse.test_application import Uow, message, manual_sessions  # noqa: F401

ROW = {"unit": "шт", "warehouse": "ЦАР", "article": "CON-001", "name": "Разъём", "item_type": "Соединитель", "quantity": "1",
       "storage_location": "2A1"}


def _command(*items):
    return AddManualStockCommand(
        operation_id=uuid4(),
        items=items, actor=Actor(name="Кладовщик", department="Склад"), now=datetime(2026, 9, 22, 12, 0),
    )


def _item(**fields):
    base = dict(warehouse="ЦАР", name="Разъём", item_type="Соединитель", purpose="", unit="шт", quantity="1",
                storage_location="1F4", article="CON-001", grn_category="PPM")
    return ManualStockItem(**{**base, **fields})


def test_bad_rows_are_skipped_and_the_good_ones_get_consecutive_numbers(manual_sessions):
    uow = SqlAlchemyWarehouseUnitOfWork(manual_sessions)

    result = add_manual_stock(_command(
        _item(article="A-1"),
        _item(article="", name=""),
        _item(quantity="0"),
        _item(quantity="abc"),
        _item(warehouse="СКЛ"),
        _item(storage_location=""),
        _item(storage_location="33A1"),
        _item(article="A-2", quantity="2,5"),
    ), uow)

    assert [(row.i, row.lot.grn, row.lot.article, row.lot.inbound) for row in result.assigned] == [
        (0, "PPM.26.000001", "A-1", Decimal("1")),
        (7, "PPM.26.000002", "A-2", Decimal("2.5")),
    ]
    assert [(row.i, row.error) for row in result.errors] == [
        (1, "Укажите наименование"),
        (2, "кол-во должно быть больше нуля"),
        (3, "кол-во должно быть больше нуля"),
        (4, "неизвестный склад «СКЛ»"),
        (5, "Укажите место"),
        (6, "Места 33A1 нет: проверь номер стеллажа и полку."),
    ]
    with manual_sessions() as session:
        assert len(session.scalars(select(AuditEventRow).where(
            AuditEventRow.event_type == "warehouse.manually_received")).all()) == 2
    assert uow.committed


def test_all_bad_rows_record_retry_fingerprint_but_reserve_no_number(manual_sessions):
    uow = SqlAlchemyWarehouseUnitOfWork(manual_sessions)

    result = add_manual_stock(_command(_item(quantity="-1"), _item(article="", name=" ")), uow)

    assert result.assigned == ()
    assert [row.i for row in result.errors] == [0, 1]
    with manual_sessions() as session:
        assert session.query(GrnCounterRow).count() == 0
        assert {row.event_type for row in session.scalars(select(AuditEventRow))} == {
            "grn.quick_acceptance", "grn.quick_accepted"}


def test_a_hand_entered_row_names_its_type_name_and_place(manual_sessions):
    """Owner's audit 23.11: no lot without «Тип», «Наименование» or «Место» — the rule «Приход на склад» already applies
    per line, now the quick entry too. Only the hand-entered paths: automatic arrivals keep what their source has."""
    result = add_manual_stock(_command(
        _item(item_type=" "), _item(name=""), _item(storage_location=""),
        _item(item_type="", name="", storage_location=""), _item(name="", item_type=""), _item(article="A-9"),
    ), SqlAlchemyWarehouseUnitOfWork(manual_sessions))

    assert [(row.i, row.error) for row in result.errors] == [
        (0, "Укажите тип"), (1, "Укажите наименование"), (2, "Укажите место"),
        (3, "Укажите тип, наименование и место"), (4, "Укажите тип и наименование"),
    ]
    assert [(row.i, row.lot.article, row.lot.item_type, row.lot.name) for row in result.assigned] == [
        (5, "A-9", "Соединитель", "Разъём")]


def test_empty_article_takes_the_name_and_empty_defaults_follow_supplymap(manual_sessions):
    result = add_manual_stock(_command(_item(article="  ", name=" Разъём ", warehouse="")),
                              SqlAlchemyWarehouseUnitOfWork(manual_sessions))

    [lot] = result.lots
    assert (lot.article, lot.name, lot.warehouse, lot.unit, lot.purpose) == ("Разъём", "Разъём", "ЦАР", "шт", "Склад")


def test_a_row_without_a_unit_is_the_row_error_never_a_silent_piece(manual_sessions):
    """Walk 09.12: «НВ4 0,5» entered without a unit went to stock in «шт» and later rewrote a «24 м» need."""
    result = add_manual_stock(_command(_item(article="НВ4 0,5", unit="  "), _item(article="CON-002")),
                              SqlAlchemyWarehouseUnitOfWork(manual_sessions))

    assert [(row.i, row.error) for row in result.errors] == [(0, "Укажите единицу")]
    assert [lot.article for lot in result.lots] == ["CON-002"]


def test_more_than_200_rows_refuse_the_whole_batch():
    uow = Uow(message())

    with pytest.raises(WarehouseValidationError, match="За раз не больше 200 позиций."):
        add_manual_stock(_command(*[_item()] * 201), uow)
    assert uow.commits == 0


def test_quantity_finer_than_the_stock_column_is_the_row_error(manual_sessions):
    result = add_manual_stock(_command(_item(quantity="0.0000001")), SqlAlchemyWarehouseUnitOfWork(manual_sessions))

    assert [row.error for row in result.errors] == ["кол-во — не больше 6 знаков после запятой"]


def _manual_audit():
    with app.state.warehouse_uow_factory() as uow:
        rows = uow.session.execute(
            select(AuditEventRow.details).where(AuditEventRow.event_type == "warehouse.manually_received")
        )
        return [row[0]["grn"] for row in rows]


def test_http_mixed_batch_returns_assigned_and_errors_and_journals_only_the_entered(warehouse_api):  # noqa: F811
    client, _ = warehouse_api

    response = client.post("/api/stock/batches", json=quick_payload({"items": [
        ROW,
        {**ROW, "article": "", "name": "", "item_type": ""},
        {**ROW, "article": "", "name": "Корпус", "quantity": 3},
        {**ROW, "storage_location": "99A1"},
    ]}))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["added"] == 2
    assert [(row["i"], row["grn"], row["article"], row["quantity"]) for row in body["assigned"]] == [
        (0, "PPM.26.000001", "CON-001", "1"),
        (2, "PPM.26.000002", "Корпус", "3"),
    ]
    assert body["errors"] == [
        {"i": 1, "error": "Укажите тип и наименование"},
        {"i": 3, "error": "Места 99A1 нет: проверь номер стеллажа и полку."},
    ]
    assert [lot["name"] for lot in body["lots"]] == ["Разъём", "Корпус"]
    assert _manual_audit() == ["PPM.26.000001", "PPM.26.000002"]


def test_http_all_bad_rows_answer_200_with_errors_only(warehouse_api):  # noqa: F811
    client, _ = warehouse_api

    response = client.post("/api/stock/batches", json=quick_payload({"items": [{**ROW, "quantity": "0"}]}))

    assert response.status_code == 200, response.text
    assert response.json() == {
        "added": 0, "lots": [], "assigned": [], "errors": [{"i": 0, "error": "кол-во должно быть больше нуля"}],
    }
    assert _manual_audit() == []


def test_http_more_than_200_rows_is_422(warehouse_api):  # noqa: F811
    client, _ = warehouse_api

    response = client.post("/api/stock/batches", json=quick_payload({"items": [ROW] * 201}))

    assert response.status_code == 422
    assert _manual_audit() == []


def test_http_200_rows_are_entered(warehouse_api):  # noqa: F811
    client, _ = warehouse_api

    response = client.post("/api/stock/batches", json=quick_payload({"items": [ROW] * 200}))

    assert response.status_code == 200, response.text
    assert response.json()["added"] == 200
    assert response.json()["assigned"][-1]["grn"] == "PPM.26.000200"


def test_http_whitespace_article_with_a_name_enters_the_name_as_article(warehouse_api):  # noqa: F811
    client, _ = warehouse_api

    response = client.post("/api/stock/batches", json=quick_payload({"items": [{**ROW, "article": "   ", "name": "Разъём"}]}))

    assert response.status_code == 200, response.text
    assert (response.json()["lots"][0]["article"], response.json()["lots"][0]["name"]) == ("Разъём", "Разъём")


def test_a_draft_whose_place_a_layout_save_removed_is_refused_when_placed(manual_sessions):
    """«Приход на склад» makes the draft before `place_manual_lots` takes the shared layout lock: the place of a new
    lot is checked again there, against the layout as it is under the lock."""
    from app.modules.warehouse.application import manual_lot, place_manual_lots
    from app.shared.warehouse_location import RackLayout, set_rack_layout_loader

    draft = manual_lot(_item(storage_location="4A1"))  # the default 32 × 26 layout has 4A1
    set_rack_layout_loader(lambda: RackLayout(racks=2, shelves=2))
    try:
        with SqlAlchemyWarehouseUnitOfWork(manual_sessions) as uow:
            with pytest.raises(WarehouseValidationError, match="Места 4A1 нет"):
                place_manual_lots(uow, [(0, draft)], Actor(name="Кладовщик", department="Склад"),
                                  datetime(2026, 9, 22, 12, 0), operation_ids={0: f"{uuid4()}:000"})
    finally:
        set_rack_layout_loader(None)
    with manual_sessions() as session:
        assert session.scalars(select(AuditEventRow).where(
            AuditEventRow.event_type == "warehouse.manually_received")).all() == []
