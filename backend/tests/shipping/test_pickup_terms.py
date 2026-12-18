"""Самовывоз не хранит перевозчика и адрес доставки (INT-02, прогон 17–18.12.2026): отправка, карточка проекта, КБ."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

from app.modules.shipping.api import _addressee_result, _shipment_result
from app.modules.shipping.domain import (
    DeliveryTerms, ItemAddressee, ProjectAddressee, is_pickup, item_delivery,
)
from tests.shipping.test_api import _queued_good, permit_fixture_goods, shipping_api  # noqa: F401
from tests.shipping.test_domain import good, shipment

PICKUP, CARRIER = DeliveryTerms.PICKUP, DeliveryTerms.CARRIER


def _carrier_shipment(**own):
    item = good().accept(Decimal("10"), __import__("datetime").date(2026, 9, 22), "ГП.26.0000001")
    return shipment(item, terms=CARRIER, carrier="СДЭК", shipping_point="г. Тула, ул. Оружейная, 12", **own)


def test_a_pickup_is_created_without_carrier_and_address():
    made = shipment(good(), terms=PICKUP, carrier="СДЭК", shipping_point="г. Тула, ул. Оружейная, 12")
    assert (made.carrier, made.shipping_point) == ("", "")


def test_switching_to_pickup_clears_both_and_a_later_edit_cannot_bring_them_back():
    carrying = _carrier_shipment()
    pickup = carrying.edit_head({"terms": PICKUP}, None)
    assert (pickup.terms, pickup.carrier, pickup.shipping_point) == (PICKUP, "", "")
    again = pickup.edit_head({"carrier": "СДЭК", "shipping_point": "Тула"}, None)
    assert (again.carrier, again.shipping_point) == ("", "")
    assert again.edit_head({"terms": CARRIER, "carrier": "СДЭК", "shipping_point": "Тула"}, None).carrier == "СДЭК"


def test_a_pickup_head_follows_a_carrier_card_without_taking_its_carrier_or_address():
    card = ProjectAddressee("591К.3", terms=CARRIER, carrier="СДЭК", shipping_point="Тула")
    inheriting = replace(_carrier_shipment(), terms=PICKUP, carrier="", shipping_point="", inherited=frozenset({"carrier", "shipping_point"}))
    followed = inheriting.follow(card)
    assert (followed.terms, followed.carrier, followed.shipping_point) == (PICKUP, "", "")


def test_the_project_card_and_the_kb_never_store_a_pickup_with_carrier_or_address():
    card = ProjectAddressee.empty("591К.3").edit({"terms": "ДОСТАВКА ТК", "carrier": "СДЭК", "shipping_point": "Тула"})
    assert (card.carrier, card.shipping_point) == ("СДЭК", "Тула")
    pickup = card.edit({"terms": "САМОВЫВОЗ"})
    assert (pickup.carrier, pickup.shipping_point) == ("", "")
    assert pickup.edit({"carrier": "ПЭК", "shipping_point": "Калуга"}).carrier == ""
    assert pickup.remember(shipping_point="Калуга", contact="Иванов", phone="").shipping_point == ""
    item = ItemAddressee("591К.3", "КБ1").edit({"terms": "САМОВЫВОЗ", "carrier": "СДЭК", "shipping_point": "Тула"}, ())
    assert (item.carrier, item.shipping_point) == ("", "")


def test_a_legacy_row_with_a_pickup_and_an_address_is_read_as_empty_but_stays_stored():
    legacy = ProjectAddressee("591К.3", terms=PICKUP, carrier="СДЭК", shipping_point="Тула")
    values, provenance = item_delivery(legacy, None)
    assert (values["carrier"], values["shipping_point"]) == ("", "")
    assert provenance["carrier"] == provenance["shipping_point"] == "empty"
    result = _addressee_result(legacy)
    assert (result["carrier"], result["shipping_point"]) == (None, None)
    old = replace(_carrier_shipment(), terms=PICKUP)
    head = _shipment_result(old)
    assert (head["carrier"], head["shipping_point"]) == (None, None)
    assert old.carrier == "СДЭК"  # хранимое читалка не переписывает; чистку данных делает отдельный прогон
    assert is_pickup(PICKUP, "СДЭК") and is_pickup(CARRIER, "Самовывоз")


def test_pickup_through_the_api_keeps_carrier_and_address_empty(shipping_api):
    client = shipping_api
    item = _queued_good(client)
    card = client.put("/api/shipping/project-addressee", json={
        "project": "591К.3", "terms": "САМОВЫВОЗ", "carrier": "СДЭК", "shipping_point": "Тула", "phone": "+7 900 000-00-00"})
    assert card.status_code == 200, card.text
    assert (card.json()["addressee"]["carrier"], card.json()["addressee"]["shipping_point"]) == (None, None)
    permit_fixture_goods(client)
    made = client.post("/api/shipping/shipments", json={
        "terms": "САМОВЫВОЗ", "carrier": "СДЭК", "shipping_point": "Тула, ул. Оружейная, 12", "no_docs": True,
        "lines": [{"good_id": item["id"], "quantity": "1"}]})
    assert made.status_code == 200, made.text
    head = made.json()["shipment"]
    assert (head["terms"], head["carrier"], head["shipping_point"]) == ("САМОВЫВОЗ", None, None)
    edited = client.put(f"/api/shipping/shipments/{head['id']}/head", json={"version": head["version"], "carrier": "ПЭК"})
    assert edited.status_code == 200, edited.text
    assert edited.json()["shipment"]["carrier"] is None
