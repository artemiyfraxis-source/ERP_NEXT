"""Одно написание заказчика, получателя и контакта при записи (INT-13, код) и без времени в уведомлении (SH-09)."""

from __future__ import annotations

from datetime import datetime

from app.main import app
from app.modules.shipping.domain import ProjectAddressee, normalized_name
from app.shared.persistence import OutboxMessageRow
from tests.shipping.test_api import _queued_good, _stocked_good, permit_fixture_goods, shipping_api  # noqa: F401
from tests.shipping.test_domain import good, shipment


def test_names_get_one_spelling_when_saved():
    assert normalized_name("receiver", 'ООО "Байтерг"') == "ООО «Байтерг»"
    assert normalized_name("customer", "ООО НПК РТС") == "ООО НПК РТС"
    assert normalized_name("contact", "николай") == "Николай"
    assert normalized_name("contact", "иванов иван") == "Иванов Иван"
    # Что правила не берутся менять, остаётся как набрано.
    assert normalized_name("receiver", 'ООО "Мега') == 'ООО "Мега'
    assert normalized_name("receiver", "самовывоз") == "самовывоз"
    assert normalized_name("shipping_point", "  Тула ") == "Тула"


def test_the_card_and_the_shipment_head_are_normalised_on_save():
    card = ProjectAddressee.empty("591К.3").edit({"receiver": 'ООО "Байтерг"', "contact": "николай"})
    assert (card.receiver, card.contact) == ("ООО «Байтерг»", "Николай")
    made = shipment(good(), receiver='ООО "НПК РТС"', contact="петров пётр")
    assert (made.receiver, made.contact) == ("ООО «НПК РТС»", "Петров Пётр")
    edited = made.edit_head({"receiver": 'ООО "Хохланд Руссланд"', "contact": "николай"}, None)
    assert (edited.receiver, edited.contact) == ("ООО «Хохланд Руссланд»", "Николай")
    assert made.edit_head({"receiver": 'ООО "НПК РТС"'}, None) is made  # то же имя другими кавычками — не правка


def test_normalised_through_the_api(shipping_api):
    client = shipping_api
    item = _queued_good(client)
    card = client.put("/api/shipping/project-addressee", json={
        "project": "591К.3", "receiver": 'ООО "Байтерг"', "contact": "николай", "terms": "САМОВЫВОЗ", "phone": "+7 900 000-00-00"})
    assert (card.json()["addressee"]["receiver"], card.json()["addressee"]["contact"]) == ("ООО «Байтерг»", "Николай")
    permit_fixture_goods(client)
    made = client.post("/api/shipping/shipments", json={
        "customer": 'ООО "НПК РТС"', "receiver": 'ООО "Хохланд Руссланд"', "contact": "иванов иван", "no_docs": True,
        "lines": [{"good_id": item["id"], "quantity": "1"}]}).json()["shipment"]
    assert (made["receiver"], made["contact"]) == ("ООО «Хохланд Руссланд»", "Иванов Иван")


def test_the_pack_permission_notification_names_the_shipment_without_a_time(shipping_api):
    client = shipping_api
    item = _stocked_good(client, "КБ3", "5")
    made = client.post("/api/shipping/shipments", json={
        "receiver": "Получатель", "terms": "САМОВЫВОЗ", "phone": "+7 900 000-00-00", "no_docs": True,
        "lines": [{"good_id": item["id"], "quantity": "2"}]})
    assert made.status_code == 200, made.text
    with app.state.shipping_uow_factory() as uow:
        bodies = [row.payload for row in uow.session.query(OutboxMessageRow) if "pack-permissions" in row.idempotency_key]
    assert bodies, "разрешение упаковки отправкой менеджера должно дать уведомление"
    text = str(bodies)
    assert "отправкой 591К.3 · КБ3" in text
    import re
    assert not re.search(r"\d{2}:\d{2}", text) and " от " not in text
