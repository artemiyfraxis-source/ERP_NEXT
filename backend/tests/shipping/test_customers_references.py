"""Карточка проекта, доставка КБ и отправка берут адрес и получателя из справочника заказчиков: перебор «что правят × что
выбрали × состояние отправки», правка записи, разбор накопленного и возврат. Все заказчики выдуманы."""

from uuid import uuid4

import pytest
from sqlalchemy import select, update

from app.modules.shipping.infrastructure import FinishedGoodRow, ItemAddresseeRow, ProjectAddresseeRow, ShipmentRow
from app.shared.persistence import AuditEventRow
from tests.shipping.test_customers_master import (  # noqa: F401
    URL, address, contact, create, edit, env, events, ok, refused, sort, value,
)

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


def test_a_consignee_fills_only_an_empty_receiver(world):
    """Грузополучатель адреса ставится, только пока организация нигде не записана; записанную выбор адреса не меняет."""
    client, _, mine, _, shipment = world
    place = mine["address_records"][0]["id"]
    assert save_card(client, version=1, address_id=place).json()["addressee"]["receiver"] == "ООО «Склад»"
    assert head(client, shipment, address_id=place).json()["shipment"]["receiver"] == "Склад"
    card = save_card(client, version=2, receiver="ООО «Своя»").json()["addressee"]
    card = save_card(client, version=card["version"], address_id=None).json()["addressee"]
    assert save_card(client, version=card["version"], address_id=place).json()["addressee"]["receiver"] == "ООО «Своя»"
    assert "receiver" not in save_item(client, 1, address_id=place).json()["items"][0]["overrides"]  # организация есть у карточки
    stock = good(client, item="КБ2")
    lines = {"lines": [{"good_id": stock["id"], "quantity": "2"}], "confirm_beyond_order": True, "address_id": place}
    assert client.post("/api/shipping/shipments", json=lines).json()["shipment"]["receiver"] == "ООО «Своя»"
    other = good(client, "904К.1")
    lines["lines"][0]["good_id"] = other["id"]
    assert client.post("/api/shipping/shipments", json=lines).json()["shipment"]["receiver"] == "ООО «Склад»"


def test_an_id_sent_is_a_choice_even_when_it_already_stands(world):
    """Разбор поставил ссылку тексту в своём написании; ту же запись выбрали сами — встал её текст. Ссылка и текст те же —
    не меняется ничего."""
    client, sessions, mine, _, shipment = world
    place = mine["address_records"][0]
    for read, write in ((lambda: card_of(client), lambda row, **f: save_card(client, version=row["version"], **f).json()["addressee"]),
                        (lambda: shipment_of(client, shipment["id"]), lambda row, **f: head(client, row, **f).json()["shipment"])):
        row = write(read(), address_id=place["id"])
        with sessions() as session:
            session.execute(update(ProjectAddresseeRow).values(shipping_point="г Тула, ул Мира, д 1"))
            session.execute(update(ShipmentRow).values(shipping_point="г Тула, ул Мира, д 1"))
            session.commit()
        now = write(row, address_id=place["id"], shipping_point="что прислала старая форма")
        assert (now["shipping_point"], now["address_id"], now["version"]) == (place["text"], place["id"], row["version"] + 1)
        before = rows(sessions)
        assert write(now, address_id=place["id"]) == now and rows(sessions) == before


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
    card = save_card(client, version=card["version"], phone="8 900 000 00 01").json()["addressee"]
    assert card["contact_id"] == ids["contact_id"]  # тот же номер в другом виде
    card = save_card(client, version=card["version"], phone="+7 900 000-00-01 доб. 12").json()["addressee"]
    assert card["contact_id"] is None  # добавочный — другой телефон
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

def followed(sessions):
    with sessions() as session:
        return [(row.event_type, row.details) for row in session.scalars(select(AuditEventRow)) if row.event_type.endswith("_followed_record")]


NEW_TEXT, NEW_PHONE = "г. Тула, ул. Мира, д. 100", "+7 900 000-00-55"


@pytest.mark.parametrize("status,papers,follows", [
    ("Новая", {}, True), ("Собрана", {}, True),
    ("Упакована", {"pl_number": "PL901К.1-1"}, False), ("Упакована", {}, False),
    ("Собрана", {"dn_number": "DN901К.1-1"}, False), ("Собрана", {"track_number": "TRACK-1"}, False),
    ("Отгружена", {"pl_number": "PL901К.1-1"}, False), ("Закрыта", {}, False), ("Отменена", {}, False),
])
def test_open_texts_follow_their_record_and_papers_do_not(world, status, papers, follows):
    """Запись исправили: карточка, доставка КБ и не упакованная отправка берут новый текст, каждая — с «было → стало».
    Упакованная, с выданным документом или треком остаётся как на бумаге, и её называет ответ."""
    client, sessions, mine, _, shipment = world
    ids = {"address_id": mine["address_records"][0]["id"], "contact_id": mine["contact_records"][0]["id"]}
    save_card(client, version=1, receiver="ООО «Своя»", **ids)
    save_item(client, 1, **ids)
    assert head(client, shipment, **ids).status_code == 200
    with sessions() as session:
        session.execute(update(ShipmentRow).values(status=status, **papers))
        session.commit()
    frozen, base = rows(sessions, ShipmentRow), f"{URL}/{mine['id']}"
    places = client.put(f"{base}/addresses/{ids['address_id']}", json={"version": 1, "text": NEW_TEXT, "consignee": "ООО «Новый склад»"})
    people = client.put(f"{base}/contacts/{ids['contact_id']}", json={"version": 1, "phone": NEW_PHONE})
    ok(places), ok(people)
    card, item, now = card_of(client), item_of(client), shipment_of(client, shipment["id"])
    assert (card["shipping_point"], card["receiver"], card["phone"]) == (NEW_TEXT, "ООО «Своя»", NEW_PHONE)
    assert (item["overrides"]["shipping_point"], item["overrides"]["phone"]) == (NEW_TEXT, NEW_PHONE)
    assert all(row["address_id"] == ids["address_id"] and row["contact_id"] == ids["contact_id"] for row in (card, item, now))
    written = followed(sessions)
    assert [name for name, _ in written].count("shipping.head_followed_record") == (2 if follows else 0)
    assert len(written) == (6 if follows else 4)
    for _name, details in written:
        assert details["project"] == PROJECT
        assert (details.get("before_shipping_point"), details.get("after_shipping_point")) == ("г. Тула, ул. Мира, д. 1", NEW_TEXT) or (
            details.get("before_phone"), details.get("after_phone")) == ("+7 900 000-00-01", NEW_PHONE)
    if follows:
        assert (now["shipping_point"], now["phone"], places.json()["notice"]) == (NEW_TEXT, NEW_PHONE, None)
        return
    assert rows(sessions, ShipmentRow) == frozen
    if status in ("Упакована", "Собрана"):
        label = papers.get("pl_number") or papers.get("dn_number") or shipment["lines"][0]["project"]
        assert places.json()["notice"].startswith("Прежний адрес остался в упакованных отправках") and label in places.json()["notice"]
        assert people.json()["notice"].startswith("Прежний получатель остался") and label in people.json()["notice"]
    else:
        assert places.json()["notice"] is people.json()["notice"] is None


def test_a_person_puts_the_new_address_into_a_packed_shipment(world):
    """Сама упакованная не меняется; выбрали адрес в ней — меняется, и ответ говорит, что перепечатать."""
    client, sessions, mine, _, shipment = world
    place = mine["address_records"][0]["id"]
    shipment = head(client, shipment, address_id=place).json()["shipment"]
    with sessions() as session:
        session.execute(update(ShipmentRow).values(status="Упакована", pl_number="PL901К.1-1", dn_number="DN901К.1-1"))
        session.commit()
    ok(client.put(f"{URL}/{mine['id']}/addresses/{place}", json={"version": 1, "text": NEW_TEXT}))
    answer = head(client, shipment, address_id=place).json()
    assert (answer["shipment"]["shipping_point"], answer["warnings"]) == (NEW_TEXT, ["Данные доставки изменены: перепечатайте PL901К.1-1, DN901К.1-1"])
    assert head(client, answer["shipment"], address_id=place, note="x").json()["warnings"] == []  # адрес тот же — печатать нечего


@pytest.mark.parametrize("packed", [False, True])
def test_an_old_shipment_without_a_snapshot_follows_through_its_card(world, packed):
    """Отправка до снимка доставки: адрес и получатель идут за карточкой. Запись исправили — карточка и отправка меняются
    вместе, один раз, ссылка и заказчик остаются; упакованная — как на бумаге."""
    client, sessions, mine, _, shipment = world
    ids = {"address_id": mine["address_records"][0]["id"], "contact_id": mine["contact_records"][0]["id"]}
    save_card(client, version=1, **ids)
    now = head(client, shipment, **ids).json()["shipment"]
    with sessions() as session:
        session.execute(update(ShipmentRow).values(
            delivery_snapshot_at=None, inherited_fields="contact,phone,shipping_point", **({"status": "Упакована", "pl_number": "PL-1"} if packed else {})))
        session.commit()
    answer = client.put(f"{URL}/{mine['id']}/addresses/{ids['address_id']}", json={"version": 1, "text": NEW_TEXT})
    ok(answer)
    after = shipment_of(client, shipment["id"])
    assert (after["address_id"], after["contact_id"], after["customer_id"]) == (ids["address_id"], ids["contact_id"], mine["id"])
    if packed:
        assert after["shipping_point"] == now["shipping_point"] and after["version"] == now["version"] and "PL-1" in answer.json()["notice"]
        return
    assert (after["shipping_point"], after["version"], after["inherited"]) == (NEW_TEXT, now["version"] + 1, ["contact", "phone", "shipping_point"])
    (details,) = [details for name, details in followed(sessions) if name == "shipping.head_followed_record"]
    assert (details["before_shipping_point"], details["after_shipping_point"]) == ("г. Тула, ул. Мира, д. 1", NEW_TEXT)
    # Карточку переписали руками — отправка идёт за ней, как раньше, и уже не из справочника.
    save_card(client, version=card_of(client)["version"], shipping_point="г. Тула, ул. Другая, д. 4")
    after = shipment_of(client, shipment["id"])
    assert (after["shipping_point"], after["address_id"], after["contact_id"]) == ("г. Тула, ул. Другая, д. 4", None, ids["contact_id"])


def test_a_finished_project_and_a_comment_change_nothing(world):
    client, sessions, mine, _, _ = world
    place = mine["address_records"][0]
    good(client, item="КБ9")
    save_card(client, version=1, address_id=place["id"])
    before = rows(sessions)
    base = f"{URL}/{mine['id']}/addresses/{place['id']}"
    ok(client.put(base, json={"version": 1, "comment": "Въезд со двора", "consignee": "ООО «Новый склад»"}))
    assert rows(sessions) == before
    with sessions() as session:  # уехало всё заказанное; КБ с нулевым заказом ничего не ждёт
        session.execute(update(FinishedGoodRow).where(FinishedGoodRow.item_index == "КБ1").values(accepted=40, shipped=40, sent=40))
        session.execute(update(FinishedGoodRow).where(FinishedGoodRow.item_index == "КБ9").values(ordered=0))
        session.commit()
    ok(client.put(base, json={"version": 2, "text": NEW_TEXT}))
    assert rows(sessions) == before


def test_filling_an_empty_shipment_brings_no_foreign_customer(world):
    """У отправки свой адрес из справочника, получатель пуст; КБ с получателем другого заказчика доупакована: текст
    взят, а его ссылка — нет, заказчик отправки прежний."""
    from uuid import UUID

    from app.modules.shipping.domain import RECORD_FIELDS
    from app.modules.shipping.infrastructure import SqlAlchemyShippingUnitOfWork

    client, sessions, mine, foreign, shipment = world
    shipment = head(client, shipment, address_id=mine["address_records"][0]["id"], contact="", phone="").json()["shipment"]
    with SqlAlchemyShippingUnitOfWork(sessions) as uow:
        current = uow.shipments.get(UUID(shipment["id"]))
    theirs = {**dict.fromkeys(RECORD_FIELDS), "contact_id": UUID(foreign["contact_records"][0]["id"])}
    filled = current._delivery_filled({"contact": "Чужой Человек", "phone": "+7 900 000-00-03"}, theirs, UUID(foreign["id"]))
    assert (filled.contact, filled.contact_id, filled.address_id, filled.customer_id) == (
        "Чужой Человек", None, current.address_id, UUID(mine["id"]))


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
    # Возврат снимает только то, что поставил разбор: выбранное самим человеком — в другой карточке и заново здесь же — нет.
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


@pytest.mark.parametrize("kind", ["address", "contact"])
def test_undo_leaves_what_somebody_chose_again(env, kind):
    client, sessions = env
    customer, shipment = gathered(client, sessions)
    column = f"{kind}_id"
    customer = ok(sort(client, customer, value(customer, kind), "add"))
    record_id = value(customer, kind, "sorted")["record_id"]
    assert save_card(client, version=1, **{column: record_id}).status_code == 200  # ту же запись выбрали сами
    assert head(client, shipment_of(client, shipment["id"]), note="только комментарий").status_code == 200
    ok(sort(client, customer, value(customer, kind, "sorted"), "return"))
    assert card_of(client)[column] == record_id
    assert item_of(client)[column] is None and shipment_of(client, shipment["id"])[column] is None


def test_a_shipment_made_from_a_sorted_card_is_released_with_it(env):
    """Новая отправка переняла ссылку, поставленную разбором, — вместе с отметкой: решение отменили, и у неё её нет."""
    client, sessions = env
    customer, _ = gathered(client, sessions)
    customer = ok(sort(client, customer, value(customer, "address"), "add"))
    save_item(client, 1, inherit=["shipping_point", "contact", "phone"])
    fresh = client.post("/api/shipping/shipments", json={
        "lines": [{"good_id": good(client, item="КБ2")["id"], "quantity": "1"}], "confirm_beyond_order": True}).json()["shipment"]
    assert fresh["address_id"] == card_of(client)["address_id"]
    ok(sort(client, customer, value(customer, "address", "sorted"), "return"))
    fresh = shipment_of(client, fresh["id"])
    assert (fresh["address_id"], fresh["customer_id"], fresh["shipping_point"]) == (None, None, "г Тула, ул Мира, д 1")


def test_a_pickup_gets_no_reference_from_sorting(env):
    client, sessions = env
    customer, shipment = gathered(client, sessions)
    with sessions() as session:  # прежние строки: условие «самовывоз», а текст остался
        for row_class in (ProjectAddresseeRow, ShipmentRow):
            session.execute(update(row_class).values(terms="САМОВЫВОЗ"))
        session.commit()
    before = rows(sessions)
    for kind in ("address", "contact"):
        customer = ok(sort(client, customer, value(customer, kind), "add"))
    assert rows(sessions) == before  # и доставка КБ: её условие — от карточки
    assert not [details for _, details in events(sessions, "shipping.customer_value_added") if "linked" in details]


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


# ------------------------------------------------------------------ чьё предлагать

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
