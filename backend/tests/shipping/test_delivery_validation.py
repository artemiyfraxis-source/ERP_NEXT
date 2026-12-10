"""Телефон и трек-номер доставки (INT-2, 10.12.2026): одна каноническая форма при записи, мусор — отказ с русским текстом,
сохранённое старое значение не переписывается и не мешает правке других полей."""

import pytest

from app.modules.shipping.domain import (
    ItemAddressee, ProjectAddressee, ShippingValidationError, normalize_phone_input, normalize_track_input,
)
from tests.shipping.test_addressee_suggestions import good
from tests.shipping.test_api import shipping_api  # noqa: F401 — fixture
from tests.shipping.test_project_ship import env  # noqa: F401


@pytest.mark.parametrize("raw", [
    "+7 900 555-01-91", "8 (900) 555 01 91", "89005550191", "9005550191", "+7(900)5550191", "7 900 555 01 91",
])
def test_russian_phone_has_one_canonical_form(raw):
    assert normalize_phone_input(raw) == "+7 900 555-01-91"


def test_extension_is_kept_and_foreign_numbers_are_not_refused():
    assert normalize_phone_input("+7 495 123-45-67 доб. 123") == "+7 495 123-45-67 доб. 123"
    assert normalize_phone_input("8 495 1234567 доб 5") == "+7 495 123-45-67 доб. 5"
    assert normalize_phone_input("+49 30 1234567") == "+49 30 1234567"
    assert normalize_phone_input("") == "" and normalize_phone_input(" — ") == "—"


@pytest.mark.parametrize("raw", ["Самовывоз", "12-34-56", "+7 900 555", "+1234567", "позвонить 8 900 555 01 91", "+0000000000"])
def test_phone_garbage_is_refused_with_a_reason(raw):
    with pytest.raises(ShippingValidationError, match="10 цифр после \\+7"):
        normalize_phone_input(raw)


def test_track_is_trimmed_upper_cased_and_checked():
    assert normalize_track_input(" rb 1234 5678 9ru ") == "RB123456789RU"
    assert normalize_track_input("самовывоз") == "САМОВЫВОЗ"
    assert normalize_track_input("—") == "—" and normalize_track_input("") == ""
    assert normalize_track_input("0000") == "0000"  # короткий принимается, экран предупреждает
    for raw in ("AB#12345", "1" * 41, "12.34.56"):
        with pytest.raises(ShippingValidationError, match="не длиннее 40"):
            normalize_track_input(raw)


def test_card_edit_normalizes_a_changed_phone_and_leaves_the_stored_one_alone():
    stored = ProjectAddressee("591К.3", phone="Самовывоз")
    assert stored.edit({"phone": "Самовывоз", "contact": "Иван"}).phone == "Самовывоз"
    assert stored.edit({"phone": "8 900 555 01 91"}).phone == "+7 900 555-01-91"
    with pytest.raises(ShippingValidationError):
        stored.edit({"phone": "Тула"})


def test_item_edit_does_not_reject_the_unchanged_legacy_phone():
    item = ItemAddressee("591К.3", "КБ1", phone="123")
    assert item.edit({"phone": "123", "contact": "Иван"}, []).contact == "Иван"
    with pytest.raises(ShippingValidationError):
        item.edit({"phone": "456"}, [])


def test_api_refuses_a_garbage_phone_and_stores_the_canonical_one(env):  # noqa: F811
    client, _sessions = env
    good(client, "533К.12", "ООО МЕГАТРОН")
    refused = client.put("/api/shipping/project-addressee", json={"project": "533К.12", "version": 0, "phone": "Самовывоз"})
    assert refused.status_code == 422 and "10 цифр после +7" in refused.json()["detail"]
    saved = client.put("/api/shipping/project-addressee", json={"project": "533К.12", "version": 0, "phone": "8 (900) 555 01 91"})
    assert saved.status_code == 200 and saved.json()["addressee"]["phone"] == "+7 900 555-01-91"


def test_phone_refusal_hints():
    with pytest.raises(ShippingValidationError, match="начинается с \\+7"):
        normalize_phone_input("+8 900 555 01 91")
    for raw in ("+7 900 555-01-91, +7 900 555-01-92", "8 900 555 01 91 / 8 900 555 01 92", "+7 900 555-01-91 +7 900 555-01-92"):
        with pytest.raises(ShippingValidationError, match="один номер в поле"):
            normalize_phone_input(raw)


def test_track_cyrillic_lookalikes_become_latin_and_other_cyrillic_is_refused():
    assert normalize_track_input("RА123456789RU") == "RA123456789RU"  # кириллическая А
    assert normalize_track_input("срк-12345") == "CPK-12345"
    for raw in ("ЖУК12345", "Привет"):
        with pytest.raises(ShippingValidationError, match="латинские буквы"):
            normalize_track_input(raw)
    assert normalize_track_input("самовывоз") == "САМОВЫВОЗ"


def test_a_track_on_a_shipped_shipment_without_one_is_checked_too():
    from dataclasses import replace
    from app.modules.shipping.domain import ShipmentStatus
    from tests.shipping.test_pack_decision_no_upd import _packed

    shipped = replace(_packed(), status=ShipmentStatus.SHIPPED, track_number="")
    fields = dict(upd_type=shipped.upd_type, upd_number=shipped.upd_number, upd_date=shipped.upd_date, upd_url=shipped.upd_url)
    with pytest.raises(ShippingValidationError, match="латинские буквы"):
        shipped.update_documents(**fields, track_number="ab 12#")
    assert shipped.update_documents(**fields, track_number=" ab 12 ").track_number == "AB12"


def test_new_shipment_request_phone_is_normalized_or_refused(shipping_api):
    from tests.shipping.test_api import _queued_good, permit_fixture_goods

    client = shipping_api
    good = _queued_good(client)
    permit_fixture_goods(client)
    line = [{"good_id": good["id"], "quantity": "2"}]
    refused = client.post("/api/shipping/shipments", json={"receiver": "П", "phone": "Самовывоз", "lines": line})
    assert refused.status_code == 422 and "10 цифр после +7" in refused.json()["detail"]
    made = client.post("/api/shipping/shipments", json={"receiver": "П", "phone": "8 (900) 555 01 91", "lines": line})
    assert made.status_code == 200, made.text
    assert made.json()["shipment"]["phone"] == "+7 900 555-01-91"
