"""PL/DN, короба, «Заказано», «Отгружено» с авто-закрытием и «Упаковать» из карточки проекта."""

from dataclasses import replace
from datetime import date
from decimal import Decimal
from uuid import UUID

import pytest

from app.main import app
from app.modules.shipping.domain import ShipmentStatus, ShippingValidationError
from app.shared.http_auth import Principal, authenticated_principal
from tests.factories import Actor
from tests.shipping.test_api import permit_fixture_goods, decide_pack, shipping_api  # noqa: F401 — fixture
from tests.shipping.test_domain import good as domain_good, shipment as domain_shipment


def _stocked(client, *, item_index="КБ1", ordered="40", accepted="6", project="591К.3"):
    good = client.post("/api/shipping/goods", json={
        "project": project, "item_index": item_index, "customer": "Заказчик", "article": "A-" + item_index,
        "name": "Жгут " + item_index, "ordered": ordered, "unit": "шт",
    }).json()["good"]
    if accepted:
        good = client.post(f"/api/shipping/goods/{good['id']}/accept", json={"confirm_beyond_tasks": True, "version": good["version"], "quantity": accepted}).json()["good"]
    return good


def _shipment(client, lines, **extra):
    body = {"receiver": "Получатель", "shipping_point": "Москва", "phone": "+7 900 000-00-00", "terms": "ДОСТАВКА ТК", "carrier": "СДЭК",
            "upd_type": "ЭДО", "upd_number": "УПД-1", "lines": lines}
    body.update(extra)
    permit_fixture_goods(client)
    response = client.post("/api/shipping/shipments", json=body)
    assert response.status_code == 200, response.text
    return response.json()["shipment"]


def test_requested_quantity_changes_after_creation_but_never_below_picked(shipping_api):
    client = shipping_api
    good = _stocked(client)
    shipment = _shipment(client, [{"good_id": good["id"], "quantity": "10"}], no_docs=True)
    line = shipment["lines"][0]
    url = f"/api/shipping/shipments/{shipment['id']}/lines/{line['id']}"
    below = client.put(url, json={"version": shipment["version"], "quantity": "5"})
    changed = client.put(url, json={"version": shipment["version"], "quantity": "8"})

    assert below.status_code == 422
    assert "уже набрано 6" in below.json()["detail"]
    assert changed.status_code == 200
    assert changed.json()["shipment"]["lines"][0]["requested"] == "8"
    assert changed.json()["shipment"]["lines"][0]["shortage"] == "2"


def test_requested_quantity_is_refused_on_cancelled_shipment_and_stock_stays(shipping_api):
    client = shipping_api
    good = _stocked(client)
    shipment = _shipment(client, [{"good_id": good["id"], "quantity": "4"}], no_docs=True)
    cancelled = client.post(f"/api/shipping/shipments/{shipment['id']}/cancel", json={"version": shipment["version"]}).json()["shipment"]
    line = cancelled["lines"][0]
    changed = client.put(f"/api/shipping/shipments/{shipment['id']}/lines/{line['id']}", json={"version": cancelled["version"], "quantity": "9"})
    goods = client.get("/api/shipping/goods").json()["goods"]

    # INT-CARD (21.12.2026): уехавшая, закрытая и отменённая отправка — история, «Заказано» в ней не меняется.
    assert changed.status_code == 422
    assert changed.json()["detail"] == "Отправка отменена — «Заказано» не меняется"
    assert goods[0]["remaining"] == "6"


def test_ship_closes_at_once_when_upd_is_filled_and_is_refused_otherwise(shipping_api):
    client = shipping_api
    good = _stocked(client, accepted="10")
    ready = _shipment(client, [{"good_id": good["id"], "quantity": "3"}], terms="САМОВЫВОЗ",
                      upd_number="УПД-1", upd_url="https://files.example/upd.pdf")
    bare = _shipment(client, [{"good_id": good["id"], "quantity": "3"}], no_docs=True, upd_number="")

    closed = client.post(f"/api/shipping/shipments/{ready['id']}/ship", json={"version": ready["version"]}).json()
    refused = client.post(f"/api/shipping/shipments/{bare['id']}/ship", json={"version": bare["version"]})

    assert closed["closed"] is True and closed["shipment"]["status"] == "Закрыта"
    assert closed["shipment"]["shipped_at"] == "2026-09-22"
    # «Собрана» без данных не уезжает (владелец 28.10.2026): сервер называет, чего не хватает.
    assert refused.status_code == 422
    assert "не хватает — № УПД, трек-номер" in refused.json()["detail"]


def test_boxes_are_checked_pack_the_shipment_and_print_pl_per_box_and_one_dn(shipping_api):
    client = shipping_api
    first = _stocked(client, item_index="КБ1", accepted="10")
    second = _stocked(client, item_index="КБ2", accepted="5")
    client.put("/api/shipping/project-addressee", json={"project": "591К.3", "po": "PO-7", "hours": "9-18"})
    shipment = _shipment(client, [{"good_id": first["id"], "quantity": "10"}, {"good_id": second["id"], "quantity": "5"}], no_docs=True)
    url = f"/api/shipping/shipments/{shipment['id']}/boxes"
    short = client.put(url, json={"version": shipment["version"], "boxes": [{"items": [{"item_index": "КБ1", "quantity": "10"}]}]})
    bad_weight = client.put(url, json={"version": shipment["version"], "boxes": [
        {"gross": "тяжёлый", "items": [{"item_index": "КБ1", "quantity": "10"}, {"item_index": "КБ2", "quantity": "5"}]}]})
    laid = client.put(url, json={"version": shipment["version"], "tk_note": "Не кантовать", "boxes": [
        {"kind": "Короб", "dims": "30х30х30", "net": "12", "gross": "12.5", "items": [{"item_index": "КБ1", "quantity": "10"}]},
        {"kind": "Пакет", "gross": "1,5", "items": [{"item_index": "КБ2", "quantity": "5"}]},
    ]})
    packed = laid.json()["shipment"]
    pl = client.get(f"/api/shipping/shipments/{shipment['id']}/print", params={"document": "pl"}).json()["forms"]
    dn = client.get(f"/api/shipping/shipments/{shipment['id']}/print", params={"document": "dn"}).json()["forms"]

    assert "Разложено не всё упакованное: КБ2 — 0 из 5" in short.json()["detail"]
    assert "вес брутто" in bad_weight.json()["detail"]
    assert packed["status"] == "Упакована" and packed["pl_number"] == "PL591К.3-1"
    assert packed["places"] == 2 and packed["weight"] == "14" and packed["tk_note"] == "Не кантовать"
    assert [box["gross"] for box in packed["boxes"]] == ["12,5", "1,5"]
    assert len(pl) == 2
    assert [(row["part"], row["quantity"], row["batch"]) for row in pl[0]["rows"]] == [("КБ1 A-КБ1", "10", "FRX.26.000001")]
    assert (pl[1]["place"], pl[1]["places"], pl[1]["package"]) == ("2", "2", "Пакет")
    assert [(row["part"], row["boxes"]) for row in dn[0]["rows"]] == [("КБ1 A-КБ1", "BXN 1"), ("КБ2 A-КБ2", "BXN 2")]
    assert (dn[0]["places"], dn[0]["gross"], dn[0]["tk_note"]) == ("2", "14", "Не кантовать")
    # Реквизиты формы 04.1 — из карточки проекта.
    assert (dn[0]["po"], dn[0]["hours"]) == ("PO-7", "9-18")

    # Перевыпуск: номера сохраняются, короба заменяются.
    again = client.put(url, json={"version": packed["version"], "boxes": [
        {"items": [{"item_index": "КБ1", "quantity": "10"}, {"item_index": "КБ2", "quantity": "5"}]}]}).json()["shipment"]
    assert again["pl_number"] == "PL591К.3-1" and again["places"] == 1 and again["weight"] == ""


def test_print_needs_documents_and_defaults_to_one_box(shipping_api):
    client = shipping_api
    good = _stocked(client, accepted="4")
    assembled = _shipment(client, [{"good_id": good["id"], "quantity": "3"}], no_docs=True)
    packed = _shipment(client, [{"good_id": good["id"], "quantity": "1"}])

    refused = client.get(f"/api/shipping/shipments/{assembled['id']}/print", params={"document": "pl"})
    default = client.get(f"/api/shipping/shipments/{packed['id']}/print", params={"document": "pl"})

    assert refused.status_code == 409
    assert refused.json()["detail"] == "Сначала сформируйте отгрузочные документы"
    assert default.status_code == 200
    assert (default.json()["forms"][0]["place"], default.json()["forms"][0]["places"]) == ("1", "1")


def test_project_pack_requires_explicit_quantity_within_stock_and_permission(shipping_api):
    client = shipping_api
    good = _stocked(client, accepted="6")
    empty = _stocked(client, item_index="КБ2", accepted="")
    client.put("/api/shipping/project-addressee", json={
        "project": "591К.3", "shipping_point": "Склад заказчика",
    })
    undecided = client.post("/api/shipping/project-pack", json={"project": "591К.3", "lines": [{"good_id": good["id"], "quantity": "9"}]})
    decide_pack(client)
    nothing = client.post("/api/shipping/project-pack", json={"project": "591К.3", "lines": [{"good_id": empty["id"], "quantity": "4"}]})
    excessive = client.post("/api/shipping/project-pack", json={"project": "591К.3", "lines": [{"good_id": good["id"], "quantity": "9"}]})
    assert excessive.status_code == 422 and "превышает остаток" in excessive.json()["detail"]
    assert client.get("/api/shipping/shipments").json()["shipments"] == []
    packed = client.post("/api/shipping/project-pack", json={"project": "591К.3", "lines": [{"good_id": good["id"], "quantity": "6"}]})
    addressees = client.get("/api/shipping/project-addressees").json()["addressees"]

    assert undecided.status_code == 422 and "разреш" in undecided.json()["detail"]
    assert nothing.status_code == 422 and "превышает остаток" in nothing.json()["detail"]
    shipment = packed.json()["shipment"]
    assert shipment["status"] == "Собрана" and shipment["pl_number"] == ""
    assert shipment["receiver"] == "Заказчик" and shipment["shipping_point"] == "Склад заказчика"
    # shipPackProject_: условий доставки и типа УПД в карточке нет — отправка встаёт с пустыми.
    assert (shipment["terms"], shipment["upd_type"]) == (None, None)
    assert shipment["lines"][0]["requested"] == "6" and shipment["lines"][0]["picked"] == "6"
    assert [row["project"] for row in addressees] == ["591К.3"]
    assert addressees[0]["po"] == ""


def test_dn_print_and_shipping_wait_for_the_managers_data_then_only_the_track_is_left(shipping_api):
    client = shipping_api
    good = _stocked(client, accepted="6")
    # Упаковали без телефона получателя: PL печатается, DN и «Отгрузить» ждут менеджера.
    made = _shipment(client, [{"good_id": good["id"], "quantity": "6"}], phone="")
    url = f"/api/shipping/shipments/{made['id']}"
    pl = client.get(url + "/print", params={"document": "pl"})
    dn = client.get(url + "/print", params={"document": "dn"})
    ship = client.post(url + "/ship", json={"version": made["version"]})

    assert made["status"] == "Упакована" and made["missing_data"] == ["телефон получателя"]
    assert made["missing_ship"] == ["телефон получателя", "трек-номер"]
    assert pl.status_code == 200
    assert dn.status_code == 409 and dn.json()["detail"] == "Нельзя печатать DN: не хватает — телефон получателя"
    assert ship.status_code == 422 and ship.json()["detail"] == "Нельзя отгрузить: не хватает — телефон получателя, трек-номер"

    headed = client.put(url + "/head", json={"version": made["version"], "phone": "+7 900 111-22-33"}).json()["shipment"]
    assert (headed["missing_data"], headed["missing_ship"]) == ([], ["трек-номер"])
    assert client.get(url + "/print", params={"document": "dn"}).status_code == 200
    # Кладовщику остаётся трек-номер.
    still = client.post(url + "/ship", json={"version": headed["version"]})
    assert still.status_code == 422 and still.json()["detail"].endswith("не хватает — трек-номер")
    tracked = client.put(url + "/documents", json={
        "version": headed["version"], "upd_type": "ЭДО", "upd_number": "УПД-1", "track_number": "TRK-1",
    }).json()["shipment"]
    shipped = client.post(url + "/ship", json={"version": tracked["version"]})
    assert shipped.status_code == 200 and shipped.json()["shipment"]["status"] == "Отгружена"  # закрыть не даёт файл УПД
    # Уехавшую DN печатает по-прежнему и без перепроверки.
    assert client.get(url + "/print", params={"document": "dn"}).status_code == 200


def test_manager_without_the_warehouse_key_fills_the_data_but_cannot_ship(shipping_api):
    client = shipping_api
    good = _stocked(client, accepted="6")
    made = _shipment(client, [{"good_id": good["id"], "quantity": "6"}], phone="")
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=UUID("10000000-0000-0000-0000-000000000009"), name="Ульяна Ладутько", department="Продажи"),
        email="ladutko@example.test", roles=frozenset({"pm"}), permissions={"shipping": "edit"},
    )
    url = f"/api/shipping/shipments/{made['id']}"
    headed = client.put(url + "/head", json={"version": made["version"], "phone": "+7 900 000-00-00"})
    documented = client.put(url + "/documents", json={"version": headed.json()["shipment"]["version"], "upd_type": "БУМАГА", "upd_number": "7"})
    shipped = client.post(url + "/ship", json={"version": documented.json()["shipment"]["version"]})
    stale = client.put(url + "/head", json={"version": made["version"], "phone": "+7 900 111-00-00"})

    assert headed.status_code == 200 and documented.status_code == 200
    assert documented.json()["shipment"]["missing_data"] == ["файл УПД"]
    assert shipped.status_code == 403
    assert stale.status_code == 409


def test_pl_and_dn_are_formed_separately(shipping_api):
    """«Сформировать» в колонках PL и DN (владелец 20.11.2026): DN — без смены статуса, PL — упаковка; общий хвост номера."""
    client = shipping_api
    good = _stocked(client, accepted="4")
    assembled = _shipment(client, [{"good_id": good["id"], "quantity": "3"}], no_docs=True)
    url = f"/api/shipping/shipments/{assembled['id']}/issue-document"

    dn = client.post(url, json={"version": assembled["version"], "document": "dn"})
    assert dn.status_code == 200, dn.text
    dn_shipment = dn.json()["shipment"]
    assert dn_shipment["status"] == "Собрана" and dn_shipment["dn_number"].startswith("DN") and not dn_shipment["pl_number"]
    assert client.post(url, json={"version": dn_shipment["version"], "document": "dn"}).status_code == 422

    pl = client.post(url, json={"version": dn_shipment["version"], "document": "pl"})
    assert pl.status_code == 200, pl.text
    packed = pl.json()["shipment"]
    assert packed["status"] == "Упакована" and packed["dn_number"] == dn_shipment["dn_number"]
    assert packed["pl_number"] == "PL" + dn_shipment["dn_number"][2:]
    assert client.post(url, json={"version": packed["version"], "document": "pl"}).status_code == 422


def test_pl_alone_leaves_dn_for_later(shipping_api):
    client = shipping_api
    good = _stocked(client, accepted="4")
    assembled = _shipment(client, [{"good_id": good["id"], "quantity": "3"}], no_docs=True)
    url = f"/api/shipping/shipments/{assembled['id']}/issue-document"

    pl = client.post(url, json={"version": assembled["version"], "document": "pl"}).json()["shipment"]
    assert pl["status"] == "Упакована" and pl["pl_number"] and not pl["dn_number"]
    printable = client.get(f"/api/shipping/shipments/{assembled['id']}/print", params={"document": "pl"})
    refused = client.get(f"/api/shipping/shipments/{assembled['id']}/print", params={"document": "dn"})
    assert printable.status_code == 200 and refused.status_code == 409 and "DN" in refused.json()["detail"]

    dn = client.post(url, json={"version": pl["version"], "document": "dn"}).json()["shipment"]
    assert dn["dn_number"] == "DN" + pl["pl_number"][2:] and dn["status"] == "Упакована"


def test_pl_only_shipment_waits_for_dn_before_shipping(shipping_api):
    """PL выдан, DN нет: не «На отгрузку» и «Отгрузить» отказывает с «DN»; после «Сформировать» DN — можно."""
    client = shipping_api
    good = _stocked(client, accepted="4")
    assembled = _shipment(client, [{"good_id": good["id"], "quantity": "3"}], no_docs=True)
    url = f"/api/shipping/shipments/{assembled['id']}/issue-document"

    pl = client.post(url, json={"version": assembled["version"], "document": "pl"}).json()["shipment"]
    assert pl["ready_to_ship"] is False and "DN не сформирован" in pl["missing_ship"]
    refused = client.post(f"/api/shipping/shipments/{pl['id']}/ship", json={"version": pl["version"]})
    assert refused.status_code == 422 and "DN" in refused.json()["detail"]

    dn = client.post(url, json={"version": pl["version"], "document": "dn"}).json()["shipment"]
    assert "DN не сформирован" not in dn["missing_ship"]


def test_joint_shipment_of_two_projects_gets_pl_dn_tail_without_the_internal_number(shipping_api):
    client = shipping_api
    first = _stocked(client, project="828К.", accepted="4")
    second = _stocked(client, project="533К.11", accepted="4")
    assembled = _shipment(client, [{"good_id": first["id"], "quantity": "2"}, {"good_id": second["id"], "quantity": "2"}])
    url = f"/api/shipping/shipments/{assembled['id']}/issue-document"
    packed = assembled if assembled["pl_number"] else client.post(url, json={"version": assembled["version"], "document": "pl"}).json()["shipment"]
    assert packed["pl_number"] == "PL828К.+533К.11-1" and "ОТГ" not in packed["pl_number"]
    assert packed["dn_number"] in ("", "DN828К.+533К.11-1")


@pytest.mark.parametrize("status", [ShipmentStatus.SHIPPED, ShipmentStatus.CLOSED])
def test_requested_quantity_is_refused_after_shipping(status):
    item = domain_good().accept(Decimal("10"), date(2026, 12, 1), "ГП.26.0000001")
    base = domain_shipment(item)
    gone = replace(base, status=status)
    with pytest.raises(ShippingValidationError, match="^Отправка уже отгружена — «Заказано» не меняется$"):
        gone.set_requested(base.lines[0].id, Decimal("3"))
    # До отгрузки — как раньше.
    assert replace(base, status=ShipmentStatus.PACKED).set_requested(base.lines[0].id, Decimal("3")).lines[0].requested == Decimal("3")
