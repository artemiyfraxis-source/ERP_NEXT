"""Штуки — только целым числом на сервере (INT-01, прогон 17–18.12.2026): приёмка, заявка, упаковка, «отгрузить», запас.
Метры и прочие единицы остаются дробными."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from app.modules.shipping.domain import (
    FinishedGood, LotOrigin, PackedItem, ShipmentLine, ShippingValidationError, StockLot, check_boxes, require_whole, weight_warnings,
)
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


# ------------------------------------------------------------------ короба (обход 26.12.2026, INT-03)

def _boxes(*quantities, unit="шт", total=None, **box):
    packed = [PackedItem("КБ1", sum(map(Decimal, quantities)) if total is None else Decimal(total), "А", "Жгут", unit, "")]
    return check_boxes(packed, [{"items": [{"item_index": "КБ1", "quantity": quantity}], **box} for quantity in quantities])


def test_a_box_holds_whole_pieces_and_any_metres():
    with pytest.raises(ShippingValidationError, match="Место 1: КБ1: штуки — только целым числом"):
        _boxes("5.5", "4.5")
    assert [box.items[0].quantity for box in _boxes("5,5", "4.5", unit="м", total="10")] == [Decimal("5.5"), Decimal("4.5")]
    assert len(_boxes("6", "4")) == 2


def test_an_old_fractional_remainder_can_still_be_laid_out():
    assert len(_boxes("10", "2.5")) == 2 and len(_boxes("2.5")) == 1
    with pytest.raises(ShippingValidationError, match="целым"):
        _boxes("3.25", "9.25")


def test_a_word_instead_of_a_quantity_is_refused_not_counted_as_nothing():
    with pytest.raises(ShippingValidationError, match="Место 2: КБ1 — количество числом"):
        _boxes("10", "abc", total="10")


def test_gross_below_net_is_a_warning_with_the_place():
    assert weight_warnings(_boxes("10", net="5", gross="4")) == ["Место 1: брутто 4 кг меньше нетто 5 кг — проверьте вес"]
    assert weight_warnings(_boxes("10", net="4,2", gross="4,2")) == weight_warnings(_boxes("10", net="5")) == []


def test_boxes_through_the_api(shipping_api):
    client = shipping_api
    item = _stocked_good(client, "КБ1", "5")
    permit_fixture_goods(client)
    made = client.post("/api/shipping/shipments", json={"receiver": "П", "lines": [{"good_id": item["id"], "quantity": "5"}]}).json()["shipment"]
    assert made["status"] == "Упакована", made
    url = f"/api/shipping/shipments/{made['id']}/boxes"

    def boxes(*quantities, **box):
        return client.put(url, json={"version": made["version"], "boxes": [
            {"items": [{"item_index": item["item_index"], "quantity": quantity}], **box} for quantity in quantities]})

    refused = boxes("2.5", "2.5")
    assert refused.status_code == 422 and "целым числом" in refused.json()["detail"]
    laid = boxes("5", net="5", gross="4")
    assert laid.status_code == 200 and laid.json()["warnings"] == ["Место 1: брутто 4 кг меньше нетто 5 кг — проверьте вес"]
