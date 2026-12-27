"""Штуки — только целым числом на сервере (INT-01, прогон 17–18.12.2026): приёмка, заявка, упаковка, «отгрузить», запас.
Метры и прочие единицы остаются дробными."""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import update

from app.modules.shipping.domain import (
    BoxItem, FinishedGood, LotOrigin, PackedItem, ShipmentBox, ShipmentLine, ShippingValidationError, StockLot, check_boxes, require_whole, weight_warnings,
)
from app.modules.shipping.infrastructure import ShipmentBoxRow, composition_text
from tests.shipping.test_api import _queued_good, _stocked_good, permit_fixture_goods, shipping_api  # noqa: F401


def _good(unit: str = "шт") -> FinishedGood:
    return FinishedGood.create(project="591К.3", item_index="КБ2", customer="З", article="", name="Жгут",
                               ordered=Decimal("40"), unit=unit)


@pytest.mark.parametrize("unit", ["шт", "Шт.", "штук", "pcs"])
def test_pieces_refuse_a_fraction_in_every_spelling(unit):
    with pytest.raises(ShippingValidationError, match="штуки — только целым числом"):
        require_whole(unit, Decimal("0.5"), "КБ2")
    assert require_whole(unit, Decimal("3.000000")) == Decimal("3")


@pytest.mark.parametrize("unit", ["м", "кг", "уп"])
def test_other_units_stay_fractional(unit):
    assert require_whole(unit, Decimal("0.5")) == Decimal("0.5")


def test_a_shipment_line_and_a_stock_lot_refuse_fractional_pieces():
    with pytest.raises(ShippingValidationError, match="целым"):
        ShipmentLine.create(_good(), Decimal("2.5"))
    assert ShipmentLine.create(_good("м"), Decimal("2.5")).requested == Decimal("2.5")
    args = dict(id=uuid4(), origin=LotOrigin.STOCK, origin_good_id=None, article="А", name="Н", reason="р",
                received_at=date(2026, 12, 18), actor="К", actor_id=uuid4(), created_at=datetime(2026, 12, 18, 10))
    with pytest.raises(ShippingValidationError, match="целым"):
        StockLot.create(unit="шт", quantity=Decimal("0.5"), **args)
    assert StockLot.create(unit="м", quantity=Decimal("0.5"), **args).quantity == Decimal("0.5")


def _accept(client, good, quantity):
    return client.post(f"/api/shipping/goods/{good['id']}/accept", json={
        "confirm_beyond_tasks": True, "version": good["version"], "quantity": quantity})


def test_accept_refuses_half_a_piece_and_takes_half_a_metre(shipping_api):
    client = shipping_api
    pieces = _queued_good(client)
    refused = _accept(client, pieces, "0.5")
    assert refused.status_code == 422 and "целым числом" in refused.text
    assert client.get("/api/shipping/goods").json()["goods"][0]["accepted"] == "0"
    metres = client.post("/api/shipping/goods", json={
        "project": "591К.3", "item_index": "КБ9", "customer": "З", "name": "Провод", "ordered": "40", "unit": "м",
    }).json()["good"]
    assert _accept(client, metres, "0.5").status_code == 200


def test_pack_and_project_ship_refuse_a_fraction_but_nothing_is_written(shipping_api):
    client = shipping_api
    good = _stocked_good(client, "КБ2", "5")
    permit_fixture_goods(client)
    packed = client.post("/api/shipping/project-pack", json={
        "project": "591К.3", "lines": [{"good_id": good["id"], "quantity": "2.5"}]})
    assert packed.status_code == 422 and "целым" in packed.text
    shipped = client.post("/api/shipping/project-ship", headers={"Idempotency-Key": "k-1"}, json={
        "project": "591К.3", "addressee_version": 0, "lines": [{"good_id": good["id"], "version": good["version"], "quantity": "0.5"}]})
    assert shipped.status_code == 422 and "целым" in shipped.text
    request = client.post("/api/shipping/shipments", json={"lines": [{"good_id": good["id"], "quantity": "1.5"}]})
    assert request.status_code == 422 and "целым" in request.text
    assert client.get("/api/shipping/shipments").json()["shipments"] == []
    assert client.get("/api/shipping/goods").json()["goods"][0]["shipped"] == "0"


from tests.shipping.test_stock_lots import _post, client, shop  # noqa: E402,F401,F811


def test_stock_receipt_refuses_half_a_piece_and_takes_half_a_metre(shop, client):  # noqa: F811
    stock = dict(article="ФРКС 685611-001", name="Жгут", reason="Сделали впрок")
    refused = _post(client, unit="шт", quantity="0.5", idempotency_key="w-1", **{k: v for k, v in stock.items() if k != "reason"})
    assert refused.status_code == 422 and "целым" in refused.text
    assert _post(client, unit="м", quantity="0.5", idempotency_key="w-2", **{k: v for k, v in stock.items() if k != "reason"}).status_code == 200


# ------------------------------------------------------------------ вес коробов (обход 26.12.2026, INT-03)

def _boxes(quantity, **box):
    return check_boxes([PackedItem("КБ1", Decimal(quantity), "А", "Жгут", "шт", "")], [{"items": [{"item_index": "КБ1", "quantity": quantity}], **box}])


def test_gross_below_net_is_a_warning_with_the_place():
    assert weight_warnings(_boxes("10", net="5", gross="4")) == ["Место 1: брутто 4 кг меньше нетто 5 кг — проверьте вес"]
    assert weight_warnings(_boxes("10", net="4,2", gross="4,2")) == weight_warnings(_boxes("10", net="5")) == []


def test_the_weight_warning_comes_with_the_answer(shipping_api):
    client = shipping_api
    item = _stocked_good(client, "КБ1", "5")
    permit_fixture_goods(client)
    made = client.post("/api/shipping/shipments", json={"receiver": "П", "lines": [{"good_id": item["id"], "quantity": "5"}]}).json()["shipment"]
    assert made["status"] == "Упакована", made
    url = f"/api/shipping/shipments/{made['id']}/boxes"

    laid = client.put(url, json={"version": made["version"], "boxes": [
        {"items": [{"item_index": item["item_index"], "quantity": "5"}], "net": "5", "gross": "4"}]})
    assert laid.status_code == 200 and laid.json()["warnings"] == ["Место 1: брутто 4 кг меньше нетто 5 кг — проверьте вес"]


# ------------------------------------------------------------------ целые штуки в местах (обход 26.12.2026, INT-03)

PIECES = json.loads((Path(__file__).resolve().parents[3] / "frontend" / "src" / "__fixtures__" / "boxPieces.json").read_text(encoding="utf-8"))


def _layout(quantities):
    """Второе КБ — чтобы место не было пустым, когда проверяемого КБ в нём нет."""
    return [{"items": [{"item_index": "КБ1", "quantity": text}, {"item_index": "КБ2", "quantity": "1"}]} for text in quantities]


@pytest.mark.parametrize("case", PIECES, ids=lambda case: case["case"])
def test_the_server_and_the_pack_window_share_one_table_of_box_quantities(case):
    """Та же таблица проходит через `boxLayout.ts` (`boxLayout.test.ts`): экран не пропустит того, что сервер отвергнет."""
    packed = [PackedItem("КБ1", Decimal(case["total"]), "А", "Жгут", case["unit"], ""), PackedItem("КБ2", Decimal(len(case["boxes"])), "Б", "Жгут", "шт", "")]
    stored = tuple(ShipmentBox(place=place, items=(BoxItem("КБ1", Decimal(text)),)) for place, text in enumerate(case["stored"], start=1))
    if not case["refused"]:
        assert len(check_boxes(packed, _layout(case["boxes"]), stored)) == len(case["boxes"])
        return
    with pytest.raises(ShippingValidationError, match=f"^Место {case['refused'][0]}, КБ1: "):
        check_boxes(packed, _layout(case["boxes"]), stored)


def test_the_boxes_request_refuses_half_a_piece_and_writes_nothing(shipping_api):
    client = shipping_api
    item = _stocked_good(client, "КБ1", "5")
    permit_fixture_goods(client)
    made = client.post("/api/shipping/shipments", json={"receiver": "П", "lines": [{"good_id": item["id"], "quantity": "5"}]}).json()["shipment"]
    url = f"/api/shipping/shipments/{made['id']}/boxes"

    def put(version, *quantities, **box):
        return client.put(url, json={"version": version, "boxes": [{"items": [{"item_index": "КБ1", "quantity": text}], **box} for text in quantities]})

    refused = put(made["version"], "2.5", "2.5")
    assert refused.status_code == 422 and "Место 1, КБ1: штуки — только целым числом" in refused.text
    assert put(made["version"], "abc", "5").status_code == 422
    stored = next(row for row in client.get("/api/shipping/shipments").json()["shipments"] if row["id"] == made["id"])
    assert (stored["version"], stored["boxes"]) == (made["version"], made["boxes"])
    assert put(made["version"], "3", "2").status_code == 200


def test_an_old_fraction_in_the_boxes_does_not_hold_the_rest_of_the_layout(shipping_api):
    """Места записаны до правила: габариты и вес правятся, пока саму дробь не трогали; новая дробь — отказ."""
    client = shipping_api
    item = _stocked_good(client, "КБ1", "5")
    permit_fixture_goods(client)
    made = client.post("/api/shipping/shipments", json={"receiver": "П", "lines": [{"good_id": item["id"], "quantity": "5"}]}).json()["shipment"]
    url = f"/api/shipping/shipments/{made['id']}/boxes"
    two = client.put(url, json={"version": made["version"], "boxes": [{"items": [{"item_index": "КБ1", "quantity": text}]} for text in ("3", "2")]}).json()["shipment"]
    with client.app.state.shipping_uow_factory() as uow:
        for place, text in ((1, "2.5"), (2, "2.5")):
            uow.session.execute(update(ShipmentBoxRow).where(ShipmentBoxRow.place == place).values(
                composition=composition_text(ShipmentBox(place=place, items=(BoxItem("КБ1", Decimal(text)),)))))
        uow.commit()

    def put(version, *quantities):
        return client.put(url, json={"version": version, "boxes": [{"dims": "30х30х30", "items": [{"item_index": "КБ1", "quantity": text}]} for text in quantities]})

    kept = put(two["version"], "2.5", "2.5")
    assert kept.status_code == 200, kept.text
    assert [box["items"][0]["quantity"] for box in kept.json()["shipment"]["boxes"]] == ["2.5", "2.5"]
    assert put(kept.json()["shipment"]["version"], "1.5", "3.5").status_code == 422
