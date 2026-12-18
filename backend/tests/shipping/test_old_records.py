"""Старые записи не застревают (ревью #1508): дробный остаток закрывается одним шагом, имя, которого не трогали, не
переписывается, самовывоз с адресом в старой строке одинаково читается на экране и в печати; самовывоз с набранным
адресом отвечает видимым предупреждением."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest

from app.main import app
from app.modules.shipping.documents import _as_issued, _delivery_fields, build_box_labels, build_delivery_note
from app.modules.shipping.domain import (
    DeliveryTerms, FinishedGood, LotOrigin, ProjectAddressee, ShipmentStatus, ShippingValidationError, StockLot,
)
from app.modules.shipping.infrastructure import FinishedGoodRow
from tests.shipping.test_api import _queued_good, permit_fixture_goods, shipping_api  # noqa: F401
from tests.shipping.test_domain import good, shipment


def _make_old(good_id: str, ordered: str):
    """Старая запись с дробным заказом — как до правила; записывается напрямую, API её не создаст."""
    with app.state.shipping_uow_factory() as uow:
        row = uow.session.get(FinishedGoodRow, UUID(good_id))
        row.ordered = Decimal(ordered)
        uow.commit()


def _goods(client):
    return {item["id"]: item for item in client.get("/api/shipping/goods").json()["goods"]}


def test_new_fractional_orders_are_refused_for_pieces_only():
    base = dict(project="591К.3", item_index="КБ1", customer="З", article="", name="Ж")
    with pytest.raises(ShippingValidationError, match="целым"):
        FinishedGood.create(ordered=Decimal("2.5"), unit="шт", **base)
    assert FinishedGood.create(ordered=Decimal("2.5"), unit="м", **base).ordered == Decimal("2.5")
    with pytest.raises(ShippingValidationError, match="целым"):
        FinishedGood.create(ordered=Decimal("10"), unit="шт", **base).reorder(Decimal("7.5"))


def test_a_derived_surplus_is_never_refused_for_being_fractional():
    lot = StockLot.create(id=uuid4(), origin=LotOrigin.SURPLUS, origin_good_id=uuid4(), article="А", name="Н", unit="шт",
                          quantity=Decimal("0.5"), reason="р", received_at=date(2026, 12, 18), actor="К", actor_id=uuid4(),
                          created_at=datetime(2026, 12, 18, 10))
    assert lot.quantity == Decimal("0.5")


def test_an_old_2_5_record_is_accepted_packed_and_shipped_down_to_zero(shipping_api):
    client = shipping_api
    item = _queued_good(client)
    _make_old(item["id"], "2.5")
    version = _goods(client)[item["id"]]["version"]
    # новая дробь — отказ; весь недопринятый остаток — можно
    refused = client.post(f"/api/shipping/goods/{item['id']}/accept", json={"confirm_beyond_tasks": True, "version": version, "quantity": "0.5"})
    assert refused.status_code == 422 and "целым" in refused.text
    accepted = client.post(f"/api/shipping/goods/{item['id']}/accept", json={"confirm_beyond_tasks": True, "version": version, "quantity": "2.5"})
    assert accepted.status_code == 200, accepted.text
    good_now = _goods(client)[item["id"]]
    assert good_now["accepted"] == "2.5"
    permit = client.post("/api/shipping/project-pack-permissions", json={"project": "591К.3", "lines": [
        {"item_index": "КБ1", "quantity": "2.5", "version": 0}]})
    assert permit.status_code == 200, permit.text
    # часть целиком, остаток 0,5 — весь остаток записи, ему можно
    first = client.post("/api/shipping/project-ship", headers={"Idempotency-Key": "old-1"}, json={
        "project": "591К.3", "addressee_version": 0, "lines": [{"good_id": item["id"], "version": good_now["version"], "quantity": "2"}]})
    assert first.status_code == 200, first.text
    good_now = _goods(client)[item["id"]]
    assert good_now["remaining"] == "0.5"
    refused = client.post("/api/shipping/project-ship", headers={"Idempotency-Key": "old-2"}, json={
        "project": "591К.3", "addressee_version": 0, "lines": [{"good_id": item["id"], "version": good_now["version"], "quantity": "0.3"}]})
    assert refused.status_code == 422 and "целым" in refused.text
    last = client.post("/api/shipping/project-ship", headers={"Idempotency-Key": "old-3"}, json={
        "project": "591К.3", "addressee_version": 0, "lines": [{"good_id": item["id"], "version": good_now["version"], "quantity": "0.5"}]})
    assert last.status_code == 200, last.text
    assert _goods(client)[item["id"]]["remaining"] == "0"


def test_a_fractional_requested_can_be_lowered_to_what_is_picked():
    item = good().accept(Decimal("10"), date(2026, 9, 22), "ГП.26.0000001")
    base = shipment(item)
    line = replace(base.lines[0], requested=Decimal("5"), picked=Decimal("2.5"))
    old = replace(base, lines=(line,))
    assert old.set_requested(line.id, Decimal("2.5")).lines[0].requested == Decimal("2.5")
    with pytest.raises(ShippingValidationError, match="целым"):
        old.set_requested(line.id, Decimal("3.5"))


def test_a_name_the_person_did_not_touch_is_not_rewritten():
    legacy = ProjectAddressee("591К.3", receiver='ООО "Мега"', contact="иванов иван")
    assert legacy.edit({"receiver": 'ООО "Мега"', "contact": "иванов иван", "terms": "ДОСТАВКА ТК"}).receiver == 'ООО "Мега"'
    assert legacy.edit({"receiver": 'ООО "Мега"', "contact": "иванов иван"}).contact == "иванов иван"
    assert legacy.edit({"contact": "петров пётр"}).contact == "Петров Пётр"
    assert legacy.remember(shipping_point="", contact="иванов иван", phone="").contact == "иванов иван"


def _legacy_pickup(**changes):
    item = good().accept(Decimal("10"), date(2026, 9, 22), "ГП.26.0000001")
    picked, _ = shipment(item, terms=DeliveryTerms.CARRIER, carrier="СДЭК", shipping_point="г. Тула, ул. Оружейная, 12").pick(
        {item.id: item.remaining}, {item.id: item.grn or ""})
    return replace(picked, terms=DeliveryTerms.PICKUP, **changes)


def test_an_issued_pickup_reprints_as_it_was_on_paper():
    """Документы уже у клиента: PL/DN и этикетки старого самовывоза печатаются с адресом и ТК, как были выданы."""
    # выдан давно, ещё до правила: в строке остались ТК и адрес (сейчас `pack` их бы очистил)
    packed = replace(_legacy_pickup().pack("PL1", "DN1", date(2026, 9, 22)), carrier="СДЭК", shipping_point="г. Тула, ул. Оружейная, 12")
    for old in (packed, replace(packed, status=ShipmentStatus.SHIPPED), replace(packed, status=ShipmentStatus.CLOSED),
                replace(_legacy_pickup(), pl_number="PL1", dn_number="DN1", status=ShipmentStatus.NEW)):
        assert "Оружейная" in str(build_delivery_note(old, "Заказчик", "Кладовщик", None))
        assert any("Оружейная" in label.address for label in build_box_labels(old))
        assert "СДЭК" in str(build_delivery_note(old, "Заказчик", "Кладовщик", None))


def test_a_pickup_not_yet_packed_prints_no_address_or_carrier():
    fresh = _legacy_pickup()  # «Собрана», без PL: документов ещё нет — читается как экран
    assert fresh.pl_number == "" and fresh.status != ShipmentStatus.PACKED
    fields = _delivery_fields(fresh, "Заказчик", None)
    assert fields["address"] == "" and fields["carrier"] == ""
    assert _as_issued(fresh, DeliveryTerms.PICKUP, "СДЭК", "Тула") == ("", "")
    assert _as_issued(fresh.pack("PL1", "DN1", date(2026, 9, 22)), DeliveryTerms.PICKUP, "СДЭК", "Тула") == ("СДЭК", "Тула")


def test_the_api_warns_when_a_carrier_or_address_is_typed_on_a_pickup(shipping_api):
    client = shipping_api
    item = _queued_good(client)
    card = client.put("/api/shipping/project-addressee", json={
        "project": "591К.3", "terms": "САМОВЫВОЗ", "carrier": "СДЭК", "phone": "+7 900 000-00-00"})
    assert card.json()["warnings"] == ["Самовывоз: перевозчик и адрес не сохраняются"]
    clean = client.put("/api/shipping/project-addressee", json={"project": "591К.3", "version": card.json()["addressee"]["version"], "contact": "Иванов"})
    assert clean.json()["warnings"] == []
    permit_fixture_goods(client)
    made = client.post("/api/shipping/shipments", json={"terms": "САМОВЫВОЗ", "shipping_point": "Тула", "no_docs": True,
                                                         "lines": [{"good_id": item["id"], "quantity": "1"}]})
    assert made.json()["warnings"] == ["Самовывоз: перевозчик и адрес не сохраняются"]


def test_the_screens_own_pickup_marker_in_the_carrier_field_is_not_a_warning(shipping_api):
    client = shipping_api
    _queued_good(client)
    card = client.put("/api/shipping/project-addressee", json={
        "project": "591К.3", "terms": "САМОВЫВОЗ", "carrier": "Самовывоз", "phone": "+7 900 000-00-00"})
    assert card.status_code == 200 and card.json()["warnings"] == []


def test_an_old_open_pickup_is_cleared_when_its_documents_are_issued_so_the_paper_matches_the_screen():
    old = _legacy_pickup()  # «Собрана», самовывоз, в строке ещё СДЭК и адрес
    assert (old.carrier, old.shipping_point) == ("СДЭК", "г. Тула, ул. Оружейная, 12")
    packed = old.pack("PL1", "DN1", date(2026, 9, 22))
    assert (packed.carrier, packed.shipping_point) == ("", "")
    assert "Оружейная" not in str(build_delivery_note(packed, "Заказчик", "Кладовщик", None))
    assert "СДЭК" not in str(build_delivery_note(packed, "Заказчик", "Кладовщик", None))
    assert all("Оружейная" not in label.address for label in build_box_labels(packed))
    dn_only = old.issue_dn("DN1")
    assert (dn_only.carrier, dn_only.shipping_point) == ("", "")
    # уже отгруженный печатает то, что было выдано
    shipped = replace(_legacy_pickup().pack("PL1", "DN1", date(2026, 9, 22)), status=ShipmentStatus.SHIPPED, carrier="СДЭК",
                      shipping_point="г. Тула, ул. Оружейная, 12")
    assert "Оружейная" in str(build_delivery_note(shipped, "Заказчик", "Кладовщик", None))


def test_a_repacked_old_pickup_with_an_issued_pl_keeps_its_address_on_the_reprint():
    """add_pieces вернул «Упакована» в «Собрана» с PL/DN: бумага уже у клиента, повторная упаковка адрес не стирает."""
    issued = replace(_legacy_pickup().pack("PL1", "DN1", date(2026, 9, 22)), carrier="СДЭК", shipping_point="г. Тула, ул. Оружейная, 12")
    back = replace(issued, status=ShipmentStatus.ASSEMBLED)
    assert back.has_documents
    again = back.pack("PL1", "", date(2026, 9, 23))
    assert (again.carrier, again.shipping_point) == ("СДЭК", "г. Тула, ул. Оружейная, 12")
    assert "Оружейная" in str(build_delivery_note(again, "Заказчик", "Кладовщик", None))
    assert any("Оружейная" in label.address for label in build_box_labels(again))
    only_dn = replace(_legacy_pickup(), dn_number="DN1")
    assert only_dn.has_documents and only_dn.pack("PL2", "", date(2026, 9, 23)).carrier == "СДЭК"
