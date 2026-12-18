"""Заявка и «отгрузить» сверх остатка заказа — предупреждение, не молчаливое создание (INT-07): 409 `beyond_order`,
повтор с `confirm_beyond_order`; в строках КБ — «в отправках» (упаковано, не уехало) рядом с «уехало»."""

from __future__ import annotations

from tests.shipping.test_api import _stocked_good, permit_fixture_goods, shipping_api  # noqa: F401


def _request(client, good, quantity, **extra):
    return client.post("/api/shipping/shipments", json={
        "receiver": "Получатель", "shipping_point": "Москва", "phone": "+7 900 000-00-00", "terms": "САМОВЫВОЗ",
        "upd_type": "ЭДО", "upd_number": "УПД-1", "no_docs": True,
        "lines": [{"good_id": good["id"], "quantity": quantity}], **extra})


def _good(client, good_id):
    return next(item for item in client.get("/api/shipping/goods").json()["goods"] if item["id"] == good_id)


def test_a_request_above_the_order_remainder_is_refused_with_the_numbers_until_confirmed(shipping_api):
    client = shipping_api
    good = _stocked_good(client, "КБ2", "5")  # заказано 40
    permit_fixture_goods(client)
    first = _request(client, good, "20")  # 20 не выше остатка 40
    assert first.status_code == 200, first.text
    before = client.get("/api/shipping/shipments").json()["shipments"]

    warned = _request(client, good, "999")
    assert warned.status_code == 409, warned.text
    body = warned.json()
    assert (body["kind"], body["remainder"], body["requested"]) == ("beyond_order", "20", "999")  # заказано 40 − набрано 5 − обещано ещё 15
    assert body["rows"][0]["item_index"] == "КБ2" and "больше заказа" in body["detail"]
    assert client.get("/api/shipping/shipments").json()["shipments"] == before  # ничего не записано

    confirmed = _request(client, good, "999", confirm_beyond_order=True)
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["shipment"]["lines"][0]["requested"] == "999"


def test_the_remainder_counts_what_is_already_packed_not_only_what_left(shipping_api):
    client = shipping_api
    good = _stocked_good(client, "КБ2", "30")
    permit_fixture_goods(client)
    assert _request(client, good, "30").status_code == 200  # упаковано 30, не отгружено
    row = _good(client, good["id"])
    assert (row["sent"], row["in_shipments"]) == ("0", "30")
    warned = _request(client, good, "11")
    assert warned.status_code == 409 and warned.json()["remainder"] == "10"
    assert _request(client, good, "10").status_code == 200


def test_project_ship_has_the_same_warning(shipping_api):
    client = shipping_api
    good = _stocked_good(client, "КБ2", "5")
    permit_fixture_goods(client)
    body = {"project": "591К.3", "addressee_version": 0,
            "lines": [{"good_id": good["id"], "version": good["version"], "quantity": "999"}]}
    warned = client.post("/api/shipping/project-ship", headers={"Idempotency-Key": "o-1"}, json=body)
    assert warned.status_code == 409 and warned.json()["kind"] == "beyond_order", warned.text
    assert (warned.json()["remainder"], warned.json()["requested"]) == ("40", "999")
    # С подтверждением заказ больше не держит; остаток склада по-прежнему: 5 штук.
    still = client.post("/api/shipping/project-ship", headers={"Idempotency-Key": "o-2"},
                        json={**body, "confirm_beyond_order": True})
    assert still.status_code == 409 and "на складе ГП только 5" in still.json()["detail"]


def test_two_unpacked_requests_cannot_both_take_the_whole_order_without_a_question(shipping_api):
    client = shipping_api
    good = client.post("/api/shipping/goods", json={
        "project": "591К.3", "item_index": "КБ7", "customer": "З", "name": "Жгут", "ordered": "40", "unit": "шт"}).json()["good"]
    permit_fixture_goods(client)
    assert _request(client, good, "40").status_code == 200  # на складе пусто: заявка не набрана, но обещана
    second = _request(client, good, "40")
    assert second.status_code == 409 and second.json()["remainder"] == "0"
    assert _request(client, good, "40", confirm_beyond_order=True).status_code == 200


def test_a_caller_that_does_not_map_beyond_order_gets_words_not_a_server_error():
    from app.modules.shipping.api import _run
    from app.modules.shipping.domain import BeyondOrder, ShippingValidationError
    import pytest
    from fastapi import HTTPException
    assert issubclass(BeyondOrder, ShippingValidationError)

    def refuse():
        raise BeyondOrder([{"project": "П", "item_index": "КБ1", "ordered": "40", "remainder": "5", "requested": "9"}])
    with pytest.raises(HTTPException) as caught:
        _run(refuse)
    assert caught.value.status_code == 409 and "больше заказа" in caught.value.detail


def test_packing_into_a_shipment_does_not_count_that_shipments_own_shortage(shipping_api):
    """Заказ 40, заявка на 40 не набрана (на складе 5): докладывать в неё же ещё 5 — не «сверх заказа»."""
    client = shipping_api
    good = _stocked_good(client, "КБ2", "5")
    permit_fixture_goods(client)
    made = _request(client, good, "40")
    assert made.status_code == 200, made.text
    head = made.json()["shipment"]
    body = {"project": "591К.3", "addressee_version": 0, "shipment_id": head["id"], "shipment_version": head["version"],
            "lines": [{"good_id": good["id"], "version": _good(client, good["id"])["version"], "quantity": "1"}]}
    answer = client.post("/api/shipping/project-ship", headers={"Idempotency-Key": "into-1"}, json=body)
    assert answer.status_code != 409 or answer.json().get("kind") != "beyond_order", answer.text


def test_the_projects_shipments_are_read_once_per_request_not_once_per_kb():
    from decimal import Decimal
    from types import SimpleNamespace
    from app.modules.shipping.application import check_beyond_order
    from app.modules.shipping.domain import FinishedGood
    reads = []
    uow = SimpleNamespace(shipments=SimpleNamespace(for_project=lambda project: reads.append(project) or []))
    goods = [FinishedGood.create(project=project, item_index=index, customer="З", article="", name="Ж", ordered=Decimal("40"), unit="шт")
             for project, index in (("П1", "КБ1"), ("П1", "КБ2"), ("П1", "КБ3"), ("П2", "КБ1"))]
    check_beyond_order(uow, [(good, Decimal("1")) for good in goods], False)
    assert reads == ["П1", "П2"]
