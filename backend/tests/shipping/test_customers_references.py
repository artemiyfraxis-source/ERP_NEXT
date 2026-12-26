"""Карточка проекта, доставка КБ и отправка берут адрес и получателя из справочника заказчиков; сами заказчики не заводятся.
Перебор «что правят × что выбрали × состояние отправки», разбор накопленного и возврат, правка записи, названия без
заказчика. Все заказчики выдуманы."""

from uuid import uuid4

import pytest
from sqlalchemy import select, update

from app.modules.shipping.application import QueueProjectCommand, queue_project
from app.modules.shipping.customers_infrastructure import CustomerProjectRow, CustomerRow, CustomerUseRow
from app.modules.shipping.domain import ProjectAssembly
from app.modules.shipping.infrastructure import (
    FinishedGoodRow, ItemAddresseeRow, ProjectAddresseeRow, ShipmentRow, SqlAlchemyShippingUnitOfWork,
)
from app.shared.persistence import AuditEventRow
from decimal import Decimal
from tests.shipping.test_customers_master import (  # noqa: F401
    INN, NOW, URL, address, contact, create, edit, env, events, ok, refused, remember, sort, value,
)
from tests.shipping.test_project_ship import ADMIN

PROJECT, OTHER = "901К.1", "902К.1"
NAME = "ООО «Ромашка»"
TABLES = (ProjectAddresseeRow, ItemAddresseeRow, ShipmentRow)


def rows(sessions, *tables):
    with sessions() as session:
        return {table.__tablename__: sorted(repr([getattr(row, column.key) for column in table.__table__.columns])
                                            for row in session.scalars(select(table))) for table in tables or TABLES}


def good(client, project=PROJECT, customer=NAME, item="КБ1"):
    response = client.post("/api/shipping/goods", json={
        "project": project, "item_index": item, "customer": customer, "name": "Жгут", "ordered": "40", "unit": "шт"})
    assert response.status_code == 200, response.text
    return response.json()["good"]


def save_card(client, project=PROJECT, **fields):
    return client.put("/api/shipping/project-addressee", json={"project": project, **fields})


def card_of(client, project=PROJECT):
    return client.get("/api/shipping/project-addressee", params={"project": project}).json()["addressee"]


def save_item(client, version=0, project=PROJECT, item="КБ1", inherit=(), **fields):
    return client.put("/api/shipping/item-addressee", json={
        "project": project, "item_index": item, "version": version, "fields": fields, "inherit": list(inherit)})


def item_of(client, project=PROJECT, item="КБ1"):
    found = client.get("/api/shipping/item-addressees", params={"project": project}).json()["items"]
    return next(row for row in found if row["item_index"] == item)


def ship(client, stock, **fields):
    return client.post("/api/shipping/shipments", json={
        "receiver": "Склад", "lines": [{"good_id": stock["id"], "quantity": "2"}], "confirm_beyond_order": True, **fields})


def shipment_of(client, shipment_id):
    return client.get("/api/shipping/shipments", params={"shipment": shipment_id}).json()["shipments"][0]


def head(client, shipment, **fields):
    return client.put(f"/api/shipping/shipments/{shipment['id']}/head", json={"version": shipment["version"], **fields})


def put_status(sessions, status):
    with sessions() as session:
        session.execute(update(ShipmentRow).values(status=status))
        session.commit()


@pytest.fixture()
def world(env):
    """Два заказчика со своими записями, проект первого с карточкой, доставкой КБ и отправкой."""
    client, sessions = env
    mine = create(client, NAME)
    mine = address(client, address(client, mine, "г. Тула, ул. Мира, д. 1", consignee="ООО «Склад»"), "г. Тула, ул. Полевая, д. 3")
    mine = contact(client, contact(client, mine, "Иванов Иван", "+7 900 000-00-01"), "Петров Пётр", "+7 900 000-00-02")
    base = f"{URL}/{mine['id']}"
    ok(client.post(f"{base}/addresses/{mine['address_records'][1]['id']}/archive", json={"version": 1}))
    mine = ok(client.post(f"{base}/contacts/{mine['contact_records'][1]['id']}/archive", json={"version": 1}))
    foreign = contact(client, address(client, create(client, "АО «Василёк»"), "г. Тула, ул. Чужая, д. 7"), "Чужой Человек")
    stock = good(client)
    assert save_card(client, shipping_point="г. Тула, ул. Старая, д. 5", contact="Прежний", phone="+7 900 000-00-09").status_code == 200
    assert save_item(client, shipping_point="г. Тула, ул. Своя, д. 6", contact="Свой", phone="+7 900 000-00-08").status_code == 200
    shipment = ship(client, stock, shipping_point="г. Тула, ул. Старая, д. 5", contact="Прежний", phone="+7 900 000-00-09").json()["shipment"]
    return client, sessions, mine, foreign, shipment


CHOICES = {
    "none": (None, None), "address": ("mine", None), "contact": (None, "mine"), "both": ("mine", "mine"),
    "foreign_address": ("foreign", None), "foreign_contact": (None, "foreign"),
    "archived_address": ("archived", None), "archived_contact": (None, "archived"),
}


def chosen(mine, foreign, choice):
    def record(whose, records):
        return (foreign if whose == "foreign" else mine)[records][1 if whose == "archived" else 0]
    of_address, of_contact = CHOICES[choice]
    return (record(of_address, "address_records") if of_address else None, record(of_contact, "contact_records") if of_contact else None)


@pytest.mark.parametrize("status", ["Новая", "Отгружена", "Закрыта", "Отменена"])
@pytest.mark.parametrize("choice", CHOICES)
@pytest.mark.parametrize("target", ["card", "item", "shipment"])
def test_what_is_edited_by_what_is_chosen_by_state(world, target, choice, status):
    client, sessions, mine, foreign, shipment = world
    put_status(sessions, status)
    place, person = chosen(mine, foreign, choice)
    ids = {**({"address_id": place["id"]} if place else {}), **({"contact_id": person["id"]} if person else {})}
    read = {"card": lambda: card_of(client), "item": lambda: {**item_of(client)["overrides"], **item_of(client)},
            "shipment": lambda: shipment_of(client, shipment["id"])}[target]
    was, before = read(), rows(sessions)
    response = {"card": lambda: save_card(client, version=was["version"], note="правка", **ids),
                "item": lambda: save_item(client, was["version"], carrier="СДЭК", **ids),
                "shipment": lambda: head(client, was, note="правка", **ids)}[target]()
    if target == "shipment" and status != "Новая":
        refused(response, 422, "исправление истории")
        assert rows(sessions) == before
        return
    if choice.startswith("foreign"):
        refused(response, 422, "другого заказчика", "АО «Василёк»", NAME)
        assert rows(sessions) == before
        return
    if choice.startswith("archived"):
        refused(response, 422, "в архиве", "верните", NAME)
        assert rows(sessions) == before
        return
    assert response.status_code == 200, response.text
    now = read()
    assert (now["address_id"], now["contact_id"]) == (place and place["id"], person and person["id"])
    assert now["shipping_point"] == (place["text"] if place else was["shipping_point"])
    assert (now["contact"], now["phone"]) == ((person["person"], person["phone"]) if person else (was["contact"], was["phone"]))
    assert now["version"] == was["version"] + 1
    if target == "shipment":
        assert now["customer_id"] == (mine["id"] if ids else None)
    else:  # отправка — снимок: правка карточки и КБ её не касается ни в каком состоянии
        assert rows(sessions, ShipmentRow)["shipments"] == before["shipments"]


def test_a_choice_brings_the_consignee_unless_one_is_typed(world):
    client, _, mine, _, shipment = world
    place = mine["address_records"][0]["id"]
    assert save_card(client, version=1, address_id=place).json()["addressee"]["receiver"] == "ООО «Склад»"
    answer = head(client, shipment, address_id=place, receiver="ООО «Другой склад»").json()["shipment"]
    assert (answer["receiver"], answer["address_id"]) == ("ООО «Другой склад»", place)


def test_the_reference_lives_as_long_as_its_text(world):
    client, sessions, mine, _, _ = world
    ids = {"address_id": mine["address_records"][0]["id"], "contact_id": mine["contact_records"][0]["id"]}
    card = save_card(client, version=1, **ids).json()["addressee"]
    # Тот же текст, другая запись вида, та же ссылка ещё раз — ссылка остаётся; повтор без изменений не пишет ничего.
    before = rows(sessions)
    assert save_card(client, version=card["version"], **ids, shipping_point=card["shipping_point"]).json()["addressee"] == card
    assert rows(sessions) == before
    card = save_card(client, version=card["version"], shipping_point="г Тула ,ул Мира, д 1", note="x").json()["addressee"]
    assert card["address_id"] == ids["address_id"]
    card = save_card(client, version=card["version"], shipping_point="г. Тула, ул. Мира, д. 11").json()["addressee"]
    assert (card["address_id"], card["contact_id"]) == (None, ids["contact_id"])  # переписали руками — уже не из справочника
    card = save_card(client, version=card["version"], phone="+7 900 000-00-77").json()["addressee"]
    assert card["contact_id"] is None
    card = save_card(client, version=card["version"], **ids).json()["addressee"]
    card = save_card(client, version=card["version"], address_id=None).json()["addressee"]
    assert (card["address_id"], card["shipping_point"]) == (None, "г. Тула, ул. Мира, д. 1")  # ссылку сняли, текст остался
    card = save_card(client, version=card["version"], address_id=ids["address_id"], terms="САМОВЫВОЗ").json()
    assert (card["addressee"]["address_id"], card["addressee"]["shipping_point"]) == (None, "")


def test_an_item_that_inherits_again_drops_its_reference(world):
    client, _, mine, _, _ = world
    ids = {"address_id": mine["address_records"][0]["id"], "contact_id": mine["contact_records"][0]["id"]}
    assert save_item(client, 1, **ids).status_code == 200
    assert item_of(client)["effective_records"] == ids
    assert save_item(client, 2, inherit=["shipping_point", "phone"]).status_code == 200
    row = item_of(client)
    assert (row["address_id"], row["contact_id"], row["effective_records"]) == (None, None, {"address_id": None, "contact_id": None})


def test_a_new_shipment_takes_the_references_with_the_text(world):
    client, sessions, mine, foreign, _ = world
    stock = good(client, item="КБ2")
    ids = {"address_id": mine["address_records"][0]["id"], "contact_id": mine["contact_records"][0]["id"]}
    save_card(client, version=1, **ids)
    taken = ship(client, stock).json()["shipment"]
    assert (taken["address_id"], taken["contact_id"], taken["customer_id"]) == (ids["address_id"], ids["contact_id"], mine["id"])
    typed = ship(client, stock, shipping_point="г. Тула, ул. Новая, д. 9").json()["shipment"]  # свой адрес — своя строка
    assert (typed["address_id"], typed["contact_id"], typed["customer_id"]) == (None, ids["contact_id"], mine["id"])
    own = ship(client, stock, address_id=ids["address_id"], shipping_point="что угодно").json()["shipment"]
    assert (own["address_id"], own["shipping_point"]) == (ids["address_id"], "г. Тула, ул. Мира, д. 1")
    before = rows(sessions)
    refused(ship(client, stock, address_id=foreign["address_records"][0]["id"]), 422, "другого заказчика")
    assert rows(sessions) == before
    # Проект отдали другому заказчику: заведение отправки не останавливается, чужие ссылки не перенимаются.
    with sessions() as session:
        session.execute(update(FinishedGoodRow).values(customer="АО «Василёк»"))
        session.commit()
    moved = ship(client, stock).json()["shipment"]
    assert (moved["shipping_point"], moved["address_id"], moved["customer_id"]) == ("г. Тула, ул. Мира, д. 1", None, None)


def test_a_repeated_request_with_a_choice_is_the_same_request(world):
    client, _, mine, _, _ = world
    stock, place = good(client, item="КБ2"), mine["address_records"][0]["id"]
    body = {"receiver": "Склад", "lines": [{"good_id": stock["id"], "quantity": "2"}], "confirm_beyond_order": True, "address_id": place}
    answers = [client.post("/api/shipping/shipments", json=body, headers={"Idempotency-Key": "k"}).json()["shipment"]["id"] for _ in range(2)]
    assert answers[0] == answers[1]
    other = client.post("/api/shipping/shipments", json={**body, "address_id": None}, headers={"Idempotency-Key": "k"})
    assert other.status_code == 409


def test_a_project_whose_customer_is_not_in_the_directory_is_told_where_to_act(world):
    client, _, mine, _, _ = world
    good(client, OTHER, "ООО «Клевер»")
    refused(save_card(client, OTHER, address_id=mine["address_records"][0]["id"]), 422, "ООО «Клевер»", "не найден в справочнике", "свяжите")
    refused(save_card(client, OTHER, address_id=str(uuid4())), 422, "не найден")
    assert save_card(client, OTHER, shipping_point="г. Тула, ул. Новая, д. 9").status_code == 200  # текст — всегда


# ------------------------------------------------------------------ запись исправили

@pytest.mark.parametrize("status,follows", [("Новая", True), ("Собрана", True), ("Упакована", True), ("Отгружена", False),
                                            ("Закрыта", False), ("Отменена", False)])
def test_open_texts_follow_their_record(world, status, follows):
    client, sessions, mine, _, shipment = world
    ids = {"address_id": mine["address_records"][0]["id"], "contact_id": mine["contact_records"][0]["id"]}
    save_card(client, version=1, **ids)
    save_item(client, 1, **ids)
    assert head(client, shipment, **ids).status_code == 200
    put_status(sessions, status)
    with sessions() as session:
        session.execute(update(ShipmentRow).values(pl_number="PL901К.1-1"))
        session.commit()
    frozen = rows(sessions, ShipmentRow)
    base = f"{URL}/{mine['id']}"
    answer = client.put(f"{base}/addresses/{ids['address_id']}", json={
        "version": 1, "text": "г. Тула, ул. Мира, д. 100", "consignee": "ООО «Новый склад»"})
    ok(answer)
    ok(client.put(f"{base}/contacts/{ids['contact_id']}", json={"version": 1, "phone": "+7 900 000-00-55"}))
    card, item, now = card_of(client), item_of(client), shipment_of(client, shipment["id"])
    assert (card["shipping_point"], card["receiver"], card["phone"]) == ("г. Тула, ул. Мира, д. 100", "ООО «Новый склад»", "+7 900 000-00-55")
    assert item["overrides"]["shipping_point"] == "г. Тула, ул. Мира, д. 100" and item["overrides"]["phone"] == "+7 900 000-00-55"
    assert all(row["address_id"] == ids["address_id"] and row["contact_id"] == ids["contact_id"] for row in (card, item, now))
    if follows:
        assert (now["shipping_point"], now["phone"]) == ("г. Тула, ул. Мира, д. 100", "+7 900 000-00-55")
        assert "PL901К.1-1" in answer.json()["notice"]
    else:
        assert rows(sessions, ShipmentRow) == frozen and answer.json()["notice"] is None
    with sessions() as session:
        written = {row.event_type: row.details for row in session.scalars(select(AuditEventRow)) if row.event_type.endswith("_followed_record")}
    assert ("shipping.head_followed_record" in written) == follows
    assert {"shipping.addressee_followed_record", "shipping.item_addressee_followed_record"} <= set(written)
    assert written["shipping.addressee_followed_record"]["after_phone"] == "+7 900 000-00-55"


def test_a_finished_project_and_a_comment_change_nothing(world):
    client, sessions, mine, _, _ = world
    place = mine["address_records"][0]
    save_card(client, version=1, address_id=place["id"])
    before = rows(sessions)
    base = f"{URL}/{mine['id']}/addresses/{place['id']}"
    ok(client.put(base, json={"version": 1, "comment": "Въезд со двора"}))
    assert rows(sessions) == before
    with sessions() as session:
        session.execute(update(FinishedGoodRow).values(accepted=40, shipped=40, sent=40))  # уехало всё заказанное
        session.commit()
    ok(client.put(base, json={"version": 2, "text": "г. Тула, ул. Мира, д. 100"}))
    assert rows(sessions) == before


# ------------------------------------------------------------------ разобрали накопленное

def gathered(client, sessions):
    """Проект с карточкой, доставкой КБ и отправкой, где руками вписано одно и то же; заказчик это накопил."""
    create(client, NAME)
    stock = good(client)
    text = {"contact": "Иванов Иван", "phone": "+7 900 000-00-01"}
    save_card(client, shipping_point="г Тула, ул Мира, д 1", **text)
    save_item(client, shipping_point="г. Тула, ул. Мира, д. 1", **text)
    shipment = ship(client, stock, shipping_point="г. Тула, ул. Мира, д. 1", **text).json()["shipment"]
    (customer,) = client.get(URL).json()["customers"]
    return customer, shipment


@pytest.mark.parametrize("status", ["Новая", "Отгружена", "Закрыта", "Отменена"])
@pytest.mark.parametrize("decision", ["add", "same"])
@pytest.mark.parametrize("kind", ["address", "contact"])
def test_a_decision_links_the_same_texts_and_undo_removes_exactly_them(env, kind, decision, status):
    client, sessions = env
    customer, shipment = gathered(client, sessions)
    put_status(sessions, status)
    column = f"{kind}_id"
    record_id = None
    if decision == "same":
        made = address(client, customer, "г. Тула, ул. Садовая, д. 2") if kind == "address" else contact(client, customer, "Другой Иван")
        record_id = made[f"{kind}_records"][0]["id"]
    before = rows(sessions)
    customer = ok(sort(client, customer, value(customer, kind), decision, **({"record_id": record_id} if record_id else {})))
    record_id = value(customer, kind, "sorted")["record_id"]
    card, item, now = card_of(client), item_of(client), shipment_of(client, shipment["id"])
    assert card[column] == item[column] == record_id and now[column] == (record_id if status == "Новая" else None)
    assert (card["shipping_point"], card["version"]) == ("г Тула, ул Мира, д 1", 1)  # текст и версия прежние
    # Человек сам выбрал эту же запись в другой карточке — возврат её не касается.
    good(client, OTHER)
    save_card(client, OTHER, **{column: record_id})
    customer = ok(sort(client, customer, value(customer, kind, "sorted"), "return"))
    assert card_of(client, OTHER)[column] == record_id
    with sessions() as session:
        session.delete(session.get(ProjectAddresseeRow, OTHER))
        session.commit()
    assert rows(sessions) == before
    record = next(row for row in customer[f"{kind}_records"] if row["id"] == record_id)
    assert record["archived_at"] is None  # на записи стоит чужой выбор — возврат её не убирает


def test_a_decision_leaves_other_texts_and_other_customers_alone(env):
    client, sessions = env
    customer, _ = gathered(client, sessions)
    create(client, "АО «Василёк»")
    good(client, OTHER, "АО «Василёк»")
    save_card(client, OTHER, shipping_point="г. Тула, ул. Мира, д. 1")
    good(client, "903К.1")
    save_card(client, "903К.1", shipping_point="г. Тула, ул. Мира, д. 12")
    customer = next(row for row in client.get(URL).json()["customers"] if row["id"] == customer["id"])
    customer = ok(sort(client, customer, next(item for item in customer["unsorted"] if item["value"] == "г. Тула, ул. Мира, д. 1"), "add"))
    assert card_of(client)["address_id"] and card_of(client, OTHER)["address_id"] is card_of(client, "903К.1")["address_id"] is None
    ok(sort(client, customer, value(customer, "address", "sorted"), "return"))
    assert card_of(client)["address_id"] is None
    (name, details), = events(sessions, "shipping.customer_value_returned")
    assert details["released"] == "3" and details["record_archived"]


def test_text_taken_from_the_directory_is_not_gathered_again(world):
    client, sessions, mine, _, shipment = world
    before = ok(client.get(f"{URL}/{mine['id']}"))["unsorted"]
    ids = {"address_id": mine["address_records"][0]["id"], "contact_id": mine["contact_records"][0]["id"]}
    save_card(client, version=1, **ids)
    head(client, shipment, **ids)
    after = ok(client.get(f"{URL}/{mine['id']}"))["unsorted"]
    assert {(item["kind"], item["value"]) for item in after} == {(item["kind"], item["value"]) for item in before}


# ------------------------------------------------------------------ никто не заводится сам

def directory(sessions):
    return rows(sessions, CustomerRow, CustomerProjectRow, CustomerUseRow)


def test_a_calculation_and_the_partner_feed_create_nobody(env):
    """Обе дороги ведут через `queue_project`; ни она, ни следующие правки проекта заказчика не заводят."""
    client, sessions = env
    empty = directory(sessions)
    for project in (PROJECT, OTHER):
        queue_project(QueueProjectCommand(project, "ООО «Клевер»", (ProjectAssembly("КБ1", "Жгут", Decimal(5), "A-1"),), ADMIN.actor, NOW),
                      SqlAlchemyShippingUnitOfWork(sessions))
    assert save_card(client, shipping_point="г. Тула, ул. Мира, д. 1", contact="Иванов Иван", carrier="СДЭК").status_code == 200
    stock = client.get("/api/shipping/goods").json()["goods"][0]
    shipment = ship(client, stock, customer="ООО «Клевер»").json()["shipment"]
    assert head(client, shipment, contact="Петров Пётр").status_code == 200
    good(client, "903К.1", "ИП Новый, ИНН 500000000100")
    assert directory(sessions) == empty


@pytest.mark.parametrize("fields", [
    {"terms": "САМОВЫВОЗ", "shipping_point": "г. Тула, ул. Мира, д. 1", "carrier": "СДЭК"},
    {"carrier": "Самовывоз"}, {"shipping_point": "самовывоз"}, {"shipping_point": "сами заберут в пятницу"}, {"contact": "Самовывоз"},
])
def test_pickup_gathers_neither_address_nor_carrier(env, fields):
    client, sessions = env
    create(client, NAME)
    stock = good(client)
    assert save_card(client, **fields).status_code == 200
    shipment = ship(client, stock).json()["shipment"]
    assert head(client, shipment, **fields).status_code == 200
    (customer,) = client.get(URL).json()["customers"]
    assert customer["unsorted"] == [] and customer["projects"] == [PROJECT]


# ------------------------------------------------------------------ названия без заказчика

def loose(client):
    return {row["name"]: row for row in client.get(f"{URL}/names-without-customer").json()["names"]}


def test_names_without_a_customer_and_both_ways_to_settle_them(env):
    client, sessions = env
    mine = create(client, NAME)
    good(client)
    stock = good(client, OTHER, 'ООО "Клевер"')
    good(client, "903К.1", "Клевер")
    ship(client, stock, customer="Клевер")
    save_card(client, OTHER, contact="Иванов Иван")
    found = loose(client)
    (row,) = found.values()
    assert (row["projects"], row["shipments"], row["reason"], row["candidates"]) == ([OTHER, "903К.1"], 1, "unknown", [])
    assert row["last_used_at"]
    answer = client.post(f"{URL}/from-name", json={"source": row["name"], "comment": "из проекта"})
    made = ok(answer)
    assert (made["name"], made["projects"], made["comment"]) == (row["name"], [OTHER, "903К.1"], "из проекта")
    assert loose(client) == {}
    (_, details), = [event for event in events(sessions, "shipping.customer_created") if event[1].get("source")]
    assert details["projects"] == 2
    refused(client.post(f"{URL}/from-name", json={"source": "Клевер"}), 409, "уже есть")
    good(client, "904К.1", "Ромашка завод")
    joined = ok(client.post(f"{URL}/{mine['id']}/names", json={"source": "Ромашка завод"}))
    assert "Ромашка завод" in joined["names"] and "904К.1" in joined["projects"] and joined["version"] == mine["version"]
    assert loose(client) == {}
    before = rows(sessions, CustomerProjectRow, AuditEventRow)
    assert ok(client.post(f"{URL}/{mine['id']}/names", json={"source": "Ромашка завод"})) == joined  # повтор не пишет ничего
    assert rows(sessions, CustomerProjectRow, AuditEventRow) == before
    save_card(client, "904К.1", contact="Петров Пётр")
    assert ok(client.get(f"{URL}/{mine['id']}"))["contacts"][0]["value"] == "Петров Пётр"


def test_from_name_reads_the_inn_and_keeps_the_spelling(env):
    client, _ = env
    good(client, PROJECT, "Клевер завод, ИНН 7700000016")
    made = ok(client.post(f"{URL}/from-name", json={"source": "Клевер завод, ИНН 7700000016", "name": "ООО «Клевер»"}))
    assert (made["name"], made["inn"], made["projects"]) == ("ООО «Клевер»", INN, [PROJECT])
    assert "Клевер завод" in made["names"] and loose(client) == {}


def test_names_that_cannot_be_given_away(env):
    client, sessions = env
    mine, other = create(client, NAME), create(client, "АО «Василёк»")
    twins = [create(client, "ООО «Клевер»", inn=INN), create(client, "ООО «Клевер»", inn="7700000023")]
    gone = create(client, "ООО «Лютик»")
    ok(client.post(f"{URL}/{gone['id']}/archive", json={"version": 1}))
    good(client, PROJECT, "Клевер")
    good(client, OTHER, "Лютик")
    found = loose(client)
    assert (found["Клевер"]["reason"], {row["id"] for row in found["Клевер"]["candidates"]}) == ("ambiguous", {row["id"] for row in twins})
    assert (found["Лютик"]["reason"], found["Лютик"]["candidates"]) == ("archived", [{"id": gone["id"], "name": "ООО «Лютик»"}])
    before = rows(sessions, CustomerRow, CustomerProjectRow, AuditEventRow)
    refused(client.post(f"{URL}/{mine['id']}/names", json={"source": "АО Василёк"}), 409, "уже у заказчика", other["name"])
    refused(client.post(f"{URL}/{mine['id']}/names", json={"source": "Клевер"}), 409, "несколько заказчиков")
    refused(client.post(f"{URL}/{twins[0]['id']}/names", json={"source": "Клевер завод, ИНН 7700000023"}), 409, "другая организация")
    refused(client.post(f"{URL}/{gone['id']}/names", json={"source": "Лютик завод"}), 409, "архиве")
    refused(client.post(f"{URL}/from-name", json={"source": "Лютик"}), 409, "архиве", "верните")
    refused(client.post(f"{URL}/from-name", json={"source": "Самовывоз"}), 422, "Самовывоз")
    refused(client.post(f"{URL}/{mine['id']}/names", json={"source": " "}), 422, "название")
    assert rows(sessions, CustomerRow, CustomerProjectRow, AuditEventRow) == before
    ok(client.post(f"{URL}/{mine['id']}/names", json={"source": "Лютик"}))  # архивный названия не держит
    assert "Лютик" not in loose(client)


def test_whose_records_to_offer_a_project(env):
    client, _ = env
    mine = create(client, NAME)
    good(client)
    good(client, OTHER, "ООО «Клевер»")

    def of(**params):
        answer = client.get(f"{URL}/of-project", params=params).json()
        return answer["customer"] and answer["customer"]["id"], answer["name"], answer["reason"]

    assert of(project=PROJECT) == (mine["id"], NAME, None)
    assert of(project=OTHER) == (None, "ООО «Клевер»", "unknown")
    assert of(name="Ромашка") == (mine["id"], "Ромашка", None)
    assert of(project="999К.1") == (None, "", None)


# ------------------------------------------------------------------ без новых действий — как раньше

def test_answers_only_gain_empty_fields(env):
    client, _ = env
    stock = good(client)
    card = save_card(client, shipping_point="г. Тула, ул. Мира, д. 1", contact="Иванов Иван").json()["addressee"]
    shipment = ship(client, stock).json()["shipment"]
    assert (card["address_id"], card["contact_id"]) == (None, None)
    assert (shipment["address_id"], shipment["contact_id"], shipment["customer_id"]) == (None, None, None)
    assert shipment["shipping_point"] == card["shipping_point"]
