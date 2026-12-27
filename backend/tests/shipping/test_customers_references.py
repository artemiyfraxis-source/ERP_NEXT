"""Карточка проекта, доставка КБ и отправка берут адрес и получателя из справочника заказчиков: перебор «что правят × что
выбрали × состояние отправки», правка записи, разбор накопленного и возврат. Все заказчики выдуманы."""

from uuid import UUID, uuid4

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


def frozen_events(sessions):
    with sessions() as session:
        return [row.details for row in session.scalars(select(AuditEventRow).order_by(AuditEventRow.occurred_at))
                if row.event_type == "shipping.head_frozen"]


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
    assert all(row["address_id"] == ids["address_id"] and row["contact_id"] == ids["contact_id"] for row in (card, item))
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
    if status not in ("Упакована", "Собрана"):
        assert rows(sessions, ShipmentRow) == frozen  # уехавшая, закрытая, отменённая — ни строчки
    else:  # на бумаге прежнее; запись с тех пор другая — ссылка снята, об этом сказано и в журнале
        assert (now["shipping_point"], now["phone"], now["receiver"]) == ("г. Тула, ул. Мира, д. 1", "+7 900 000-00-01", "Склад")
        assert (now["address_id"], now["contact_id"], now["customer_id"]) == (None, None, None)
        assert [details["kept"] for details in frozen_events(sessions)] == ["г. Тула, ул. Мира, д. 1", "+7 900 000-00-01"]
        assert [details["card_now"] for details in frozen_events(sessions)] == [NEW_TEXT, NEW_PHONE]
        label = papers.get("pl_number") or papers.get("dn_number") or shipment["lines"][0]["project"]
        assert places.json()["notice"].startswith("Прежний адрес остался в упакованных отправках") and label in places.json()["notice"]
        assert people.json()["notice"].startswith("Прежний получатель остался") and label in people.json()["notice"]
        return
    assert places.json()["notice"] is people.json()["notice"] is None


@pytest.mark.parametrize("kind", ["address", "contact"])
@pytest.mark.parametrize("pickup", ["own", "project"])
def test_a_record_edit_keeps_what_a_pickup_hides(world, kind, pickup):
    """На самовывозе с прежних времён лежат спрятанные адрес и ТК — у КБ1, а когда самовывоз у проекта, и у его карточки. Правка
    получателя до них доходит, а спрятанное остаётся до знака; правка адреса не меняет ничего, и ответ это говорит. КБ2 на
    самовывозе без спрятанного, КБ3 и карточка проекта с доставкой идут за записью, как всегда."""
    client, sessions, mine, _, _shipment = world
    ids = {"address_id": mine["address_records"][0]["id"], "contact_id": mine["contact_records"][0]["id"]}
    for item in ("КБ2", "КБ3"):
        good(client, item=item)
    assert save_card(client, version=1, carrier="СДЭК", **ids).status_code == 200
    assert save_item(client, 1, **ids).status_code == 200
    assert save_item(client, item="КБ2", contact_id=ids["contact_id"], terms="САМОВЫВОЗ").status_code == 200
    assert save_item(client, item="КБ3", terms="ДОСТАВКА ТК", **ids).status_code == 200
    with sessions() as session:  # такое записано до того, как самовывоз стал стирать адрес
        row = session.scalar(select(ItemAddresseeRow).where(ItemAddresseeRow.item_index == "КБ1"))
        row.carrier = "СДЭК"
        row.override_fields = ",".join(sorted({*row.override_fields.split(","), "carrier", *(["terms"] if pickup == "own" else [])}))
        (row if pickup == "own" else session.scalar(select(ProjectAddresseeRow))).terms = "САМОВЫВОЗ"
        session.commit()

    def stored():
        with sessions() as session:
            return {getattr(row, "item_index", "карточка"): {column.key: getattr(row, column.key) for column in table.__table__.columns}
                    for table in (ItemAddresseeRow, ProjectAddresseeRow) for row in session.scalars(select(table))}

    old, before, base = "г. Тула, ул. Мира, д. 1", stored(), f"{URL}/{mine['id']}"
    hiding = ["КБ1", *(["карточка"] if pickup == "project" else [])]
    assert {name: row["shipping_point"] for name, row in before.items()} == {"КБ1": old, "КБ2": "", "КБ3": old, "карточка": old}
    answer = client.put(f"{base}/addresses/{ids['address_id']}", json={"version": 1, "text": NEW_TEXT}) if kind == "address" \
        else client.put(f"{base}/contacts/{ids['contact_id']}", json={"version": 1, "person": "Сидоров Сидор", "phone": NEW_PHONE})
    ok(answer)
    after = stored()
    if kind == "address":
        for name, row in before.items():
            assert after[name] == row if name in (*hiding, "КБ2") else after[name]["shipping_point"] == NEW_TEXT, name
        where = "КБ1 (901К.1)" + (", проекта 901К.1" if pickup == "project" else "")
        assert answer.json()["notice"] == f"У {where} под самовывозом сохранён прежний адрес — не изменён"
        return
    moved = {"contact", "phone", "version", "updated_at", "updated_by"}
    for name, row in after.items():
        assert (row["contact"], row["phone"], row["version"]) == ("Сидоров Сидор", NEW_PHONE, before[name]["version"] + 1), name
        assert {key: value for key, value in row.items() if key not in moved} == {
            key: value for key, value in before[name].items() if key not in moved}, name  # адрес, ТК, ссылки, «своё» — до знака
    assert answer.json()["notice"] is None


HOLDERS = {"item": ItemAddresseeRow, "card": ProjectAddresseeRow, "shipment": ShipmentRow, "following_shipment": ShipmentRow}


@pytest.mark.parametrize("kind", ["address", "contact"])
@pytest.mark.parametrize("state", ["pickup_hiding", "pickup_clean", "delivery"])
@pytest.mark.parametrize("holder", HOLDERS)
def test_a_record_edit_changes_only_its_own_fields_everywhere(world, holder, state, kind):
    """Кто идёт за записью справочника × как он доставляется × какую запись правят: меняются только её поля, остальное — до знака.
    `following_shipment` — прежняя отправка без снимка: получателя и адрес берёт из карточки, а условие доставки у неё своё."""
    client, sessions, mine, _, _shipment = world
    ids = {"address_id": UUID(mine["address_records"][0]["id"]), "contact_id": UUID(mine["contact_records"][0]["id"])}
    old = {"shipping_point": "г. Тула, ул. Мира, д. 1", "contact": "Иванов Иван", "phone": "+7 900 000-00-01", "carrier": "СДЭК", **ids}
    hides, following = state == "pickup_hiding", holder == "following_shipment"
    text = old if state != "pickup_clean" else {**old, "shipping_point": "", "carrier": "", "address_id": None}
    with sessions() as session:  # состояние — прямо в базе: сегодня самовывоз спрятанного уже не сохраняет
        found = {table: session.scalar(select(table)) for table in TABLES}

        def put(row, **values):
            for name, value in values.items():
                setattr(row, name, value)

        put(found[HOLDERS[holder]], **text, terms="ДОСТАВКА ТК" if state == "delivery" else "САМОВЫВОЗ")
        if holder == "item":
            found[ItemAddresseeRow].override_fields = ",".join(
                sorted({"contact", "phone", "terms", *(() if state == "pickup_clean" else ("shipping_point", "carrier"))}))
        elif holder != "card":
            found[ShipmentRow].customer_id = UUID(mine["id"])
        if following:
            put(found[ShipmentRow], delivery_snapshot_at=None, inherited_fields="contact,phone,shipping_point")
            put(found[ProjectAddresseeRow], **old, terms="ДОСТАВКА ТК")
        session.commit()

    def stored():
        with sessions() as session:
            return {table: {column.key: getattr(session.scalar(select(table)), column.key) for column in table.__table__.columns} for table in TABLES}

    before, base = stored(), f"{URL}/{mine['id']}"
    answer = client.put(f"{base}/addresses/{ids['address_id']}", json={"version": 1, "text": NEW_TEXT}) if kind == "address" \
        else client.put(f"{base}/contacts/{ids['contact_id']}", json={"version": 1, "person": "Сидоров Сидор", "phone": NEW_PHONE})
    ok(answer)
    after = stored()
    new = {"shipping_point": NEW_TEXT} if kind == "address" else {"contact": "Сидоров Сидор", "phone": NEW_PHONE}
    moves = {HOLDERS[holder]} if kind == "contact" or state == "delivery" else set()
    moves |= {ProjectAddresseeRow} if following else set()
    for table in TABLES:
        changed = {key: value for key, value in after[table].items() if value != before[table][key] and key not in ("updated_at", "updated_by")}
        # Прежняя отправка идёт сперва за карточкой: тем же текстом, одной версией.
        assert changed == ({**new, "version": before[table]["version"] + 1} if table in moves else {}), table.__tablename__
    label = {"item": "КБ1 (901К.1)", "card": "проекта 901К.1"}.get(holder, "отправки 901К.1 · КБ1 · без PL")
    assert answer.json()["notice"] == (f"У {label} под самовывозом сохранён прежний адрес — не изменён" if hides and kind == "address" else None)


def test_a_person_puts_the_new_address_into_a_packed_shipment(world):
    """Сама упакованная не меняется; выбрали адрес в ней — меняется, и ответ говорит, что перепечатать."""
    client, sessions, mine, _, shipment = world
    place = mine["address_records"][0]["id"]
    shipment = head(client, shipment, address_id=place).json()["shipment"]
    with sessions() as session:
        session.execute(update(ShipmentRow).values(status="Упакована", pl_number="PL901К.1-1", dn_number="DN901К.1-1"))
        session.commit()
    ok(client.put(f"{URL}/{mine['id']}/addresses/{place}", json={"version": 1, "text": NEW_TEXT}))
    answer = head(client, shipment_of(client, shipment["id"]), address_id=place).json()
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
    if packed:  # снимок прежнего: за карточкой больше не идёт, ссылка на исправленную запись снята
        assert (after["shipping_point"], after["version"], after["inherited"]) == (now["shipping_point"], now["version"] + 1, [])
        assert after["delivery_snapshot_at"] and "PL-1" in answer.json()["notice"]
        assert (after["address_id"], after["contact_id"], after["customer_id"]) == (None, ids["contact_id"], mine["id"])
        return
    assert (after["address_id"], after["contact_id"], after["customer_id"]) == (ids["address_id"], ids["contact_id"], mine["id"])
    assert (after["shipping_point"], after["version"], after["inherited"]) == (NEW_TEXT, now["version"] + 1, ["contact", "phone", "shipping_point"])
    (details,) = [details for name, details in followed(sessions) if name == "shipping.head_followed_record"]
    assert (details["before_shipping_point"], details["after_shipping_point"]) == ("г. Тула, ул. Мира, д. 1", NEW_TEXT)
    # Карточку переписали руками — отправка идёт за ней, как раньше, и уже не из справочника.
    save_card(client, version=card_of(client)["version"], shipping_point="г. Тула, ул. Другая, д. 4")
    after = shipment_of(client, shipment["id"])
    assert (after["shipping_point"], after["address_id"], after["contact_id"]) == ("г. Тула, ул. Другая, д. 4", None, ids["contact_id"])


# ------------------------------------------------------------------ на бумаге — значит, на бумаге

KEPT = ("receiver", "shipping_point", "contact", "phone", "terms", "carrier")
PAPERS = {
    "new": {"status": "Новая"}, "collected": {"status": "Собрана"}, "packed": {"status": "Упакована", "pl_number": "PL901К.1-1"},
    "with_pl": {"status": "Собрана", "pl_number": "PL901К.1-1"}, "with_track": {"status": "Собрана", "track_number": "TRACK-1"},
}


def inheriting(sessions, **papers):
    """Отправка, какими они и бывают: без снимка доставки, идёт за карточкой."""
    with sessions() as session:
        session.execute(update(ShipmentRow).values(delivery_snapshot_at=None, inherited_fields="contact,phone,shipping_point", **papers))
        session.commit()


def documents(client, shipment, **fields):
    body = {"version": shipment["version"], "upd_type": shipment["upd_type"], "upd_number": shipment["upd_number"], "upd_url": shipment["upd_url"],
            "track_number": shipment["track_number"], **fields}
    return client.put(f"/api/shipping/shipments/{shipment['id']}/documents", json=body)


NEXT = {
    "track": lambda client, shipment: documents(client, shipment, track_number="TRACK-2"),
    "upd": lambda client, shipment: documents(client, shipment, upd_number="77"),
    "card_comment": lambda client, shipment: save_card(client, version=card_of(client)["version"], note="правка"),
    "head_field": lambda client, shipment: head(client, shipment, note="правка"),
    "tk_note": lambda client, shipment: client.put(f"/api/shipping/shipments/{shipment['id']}/tk-note", json={"version": shipment["version"], "tk_note": "x"}),
}


@pytest.mark.parametrize("step", NEXT)
@pytest.mark.parametrize("papers", PAPERS)
@pytest.mark.parametrize("cause", ["record_edit", "pick", "sorting", "undo"])
def test_what_is_on_paper_stays_after_the_directory_and_the_next_step(env, cause, papers, step):
    """Доставку карточки поменял справочник, затем с отправкой работают дальше: упакованная, с документом или треком
    остаётся с прежней — и после трека, УПД, правки карточки и шапки; ещё не упакованная идёт за карточкой."""
    client, sessions = env
    customer, shipment = gathered(client, sessions)
    text = {key: card_of(client)[key] for key in ("shipping_point", "contact", "phone")}
    with sessions() as session:
        # Трек вписывают, когда есть УПД и всё для отправки.
        session.execute(update(ShipmentRow).values(**text, terms="ДОСТАВКА ТК", carrier="СДЭК", upd_type="ЭДО", upd_number="5"))
        session.commit()
    if cause in ("record_edit", "undo"):
        customer = ok(sort(client, customer, value(customer, "address"), "add"))
    inheriting(sessions, **PAPERS[papers])
    before = shipment_of(client, shipment["id"])
    answer = None
    if cause == "record_edit":
        record = customer["address_records"][0]
        answer = client.put(f"{URL}/{customer['id']}/addresses/{record['id']}", json={"version": record["version"], "text": NEW_TEXT}).json()["notice"]
    elif cause == "pick":
        record = address(client, customer, NEW_TEXT)["address_records"][0]
        said = save_card(client, version=1, address_id=record["id"]).json()["warnings"]
        answer = " ".join(text for text in said if not text.startswith("Своя доставка остаётся у")) or None  # о своём адресе КБ — отдельно
    elif cause == "sorting":
        ok(sort(client, customer, value(customer, "address"), "add"))
    else:
        ok(sort(client, customer, value(customer, "address", "sorted"), "return"))
    moves = cause in ("record_edit", "pick")
    on_paper = papers not in ("new", "collected")
    if moves and on_paper:
        assert "осталась" in answer or "остался" in answer
        assert (PAPERS[papers].get("pl_number") or PROJECT) in answer
    else:
        assert answer is None  # ничего не разошлось — и говорить не о чем
    assert len(frozen_events(sessions)) == on_paper  # снимок — перед любой записью справочника в карточку, один раз
    expected = {key: before[key] for key in KEPT}
    if moves and not on_paper:
        expected["shipping_point"] = NEW_TEXT
    for _ in range(2):
        now = shipment_of(client, shipment["id"])
        assert {key: now[key] for key in KEPT} == expected, "сразу"
        response = NEXT[step](client, now)
        if step == "track" and papers != "packed":
            refused(response, 422, "когда отправка упакована")
        else:
            assert response.status_code == 200, response.text
    now = shipment_of(client, shipment["id"])
    assert {key: now[key] for key in KEPT} == expected, "после следующего шага"
    assert printed(client, shipment["id"]) == printed_as(expected)


def printed(client, shipment_id):
    from uuid import UUID

    from app.main import app
    from app.modules.shipping.documents import _delivery_fields

    with app.state.shipping_uow_factory() as uow:
        shipment = uow.shipments.get(UUID(shipment_id))
        fields = _delivery_fields(shipment, shipment.customer, uow.addressees.get(shipment.lines[0].project))
    return fields["address"], fields["contact"], fields["phone"]


def printed_as(text):
    return text["shipping_point"], text["contact"], text["phone"]


def test_a_blank_that_paper_took_from_the_card_is_frozen_with_it(env):
    """У отправки без снимка своё пусто — бумага печатает карточку. Карточку сменил справочник: в снимке то, что напечатано."""
    client, sessions = env
    customer, shipment = gathered(client, sessions)
    with sessions() as session:
        session.execute(update(ShipmentRow).values(contact="", phone="", inherited_fields="", delivery_snapshot_at=None, status="Упакована",
                                                   pl_number="PL901К.1-1"))
        session.commit()
    before = printed(client, shipment["id"])
    assert before[1:] == ("Иванов Иван", "+7 900 000-00-01")
    record = contact(client, customer, "Петров Пётр", "+7 900 000-00-02")["contact_records"][0]
    assert save_card(client, version=1, contact_id=record["id"]).json()["warnings"]
    assert printed(client, shipment["id"]) == before


def test_a_hand_edit_of_the_card_moves_a_packed_shipment_as_before(env):
    """Текст карточки переписали руками — отправка без снимка идёт за ней, как шла до справочника."""
    client, sessions = env
    _customer, shipment = gathered(client, sessions)
    inheriting(sessions, **PAPERS["packed"])
    answer = save_card(client, version=1, shipping_point="г. Тула, ул. Другая, д. 4")
    assert answer.json()["warnings"] == ["Своя доставка остаётся у КБ1 — адрес доставки"] and shipment_of(client, shipment["id"])["shipping_point"] == "г. Тула, ул. Другая, д. 4"


def test_packing_into_a_shipment_just_frozen_is_not_a_version_conflict(env):
    """«Упаковать» с выбранным адресом в отправку на бумаге: отказ называет разные адреса, а не чужую правку."""
    client, sessions = env
    customer, shipment = gathered(client, sessions)
    inheriting(sessions, **PAPERS["packed"])
    record = address(client, customer, NEW_TEXT)["address_records"][0]
    stock = good(client, item="КБ7")
    before = rows(sessions)
    answer = client.post("/api/shipping/project-ship", headers={"Idempotency-Key": "k"}, json={
        "project": PROJECT, "addressee_version": 1, "addressee": {"address_id": record["id"]}, "confirm_beyond_order": True,
        "lines": [{"good_id": stock["id"], "version": stock["version"], "quantity": "1"}],
        "shipment_id": shipment["id"], "shipment_version": shipment_of(client, shipment["id"])["version"]})
    assert answer.status_code in (409, 422) and "изменил" not in answer.json()["detail"], answer.text
    assert rows(sessions) == before


# ------------------------------------------------------------------ ссылка и текст говорят одно

def test_a_card_follows_its_record_when_the_project_is_done(world):
    """Карточка — не документ: у завершённого проекта она тоже идёт за записью, и КБ, добавленная позже, едет по новому
    адресу. Комментарий и грузополучатель записи текста не меняют."""
    client, sessions, mine, _, shipment = world
    place = mine["address_records"][0]
    save_card(client, version=1, address_id=place["id"])
    before = rows(sessions)
    base = f"{URL}/{mine['id']}/addresses/{place['id']}"
    ok(client.put(base, json={"version": 1, "comment": "Въезд со двора", "consignee": "ООО «Новый склад»"}))
    assert rows(sessions) == before
    with sessions() as session:
        session.execute(update(FinishedGoodRow).values(accepted=40, shipped=40, sent=40))
        session.execute(update(ShipmentRow).values(status="Закрыта"))
        session.commit()
    ok(client.put(base, json={"version": 2, "text": NEW_TEXT}))
    assert card_of(client)["shipping_point"] == NEW_TEXT and shipment_of(client, shipment["id"])["shipping_point"] != NEW_TEXT
    fresh = ship(client, good(client, item="КБ2")).json()["shipment"]
    assert (fresh["shipping_point"], fresh["address_id"]) == (NEW_TEXT, place["id"])


def test_a_card_done_or_with_nothing_ordered_gets_no_id_from_sorting(env):
    client, sessions = env
    customer, _ = gathered(client, sessions)
    good(client, item="КБ9")
    with sessions() as session:  # уехало всё заказанное; КБ с нулевым заказом ничего не ждёт
        session.execute(update(FinishedGoodRow).where(FinishedGoodRow.item_index == "КБ1").values(accepted=40, shipped=40, sent=40))
        session.execute(update(FinishedGoodRow).where(FinishedGoodRow.item_index == "КБ9").values(ordered=0))
        session.commit()
    ok(sort(client, customer, value(customer, "address"), "add"))
    assert card_of(client)["address_id"] is None


@pytest.mark.parametrize("snapshot", [True, False])
def test_a_shipment_back_from_the_road_keeps_its_text_as_typed(world, snapshot):
    """Уехала с Т1, запись стала Т2, отгрузку откатили: отправка снова в работе с Т1 — уже без ссылки, и следующий шаг её
    не меняет. Запись не меняли — ссылка остаётся."""
    client, sessions, mine, _, shipment = world
    ids = {"address_id": mine["address_records"][0]["id"], "contact_id": mine["contact_records"][0]["id"]}
    save_card(client, version=1, **ids)
    shipment = head(client, shipment, **ids).json()["shipment"]
    if not snapshot:
        inheriting(sessions)
    with sessions() as session:
        session.execute(update(ShipmentRow).values(status="Отгружена", pl_number="PL901К.1-1"))
        session.execute(update(FinishedGoodRow).values(accepted=2, shipped=2, sent=2))
        session.commit()
    ok(client.put(f"{URL}/{mine['id']}/addresses/{ids['address_id']}", json={"version": 1, "text": NEW_TEXT}))
    assert shipment_of(client, shipment["id"])["shipping_point"] == "г. Тула, ул. Мира, д. 1"
    version = shipment_of(client, shipment["id"])["version"]
    back = client.post(f"/api/shipping/shipments/{shipment['id']}/unship", json={"version": version, "reason": "нажали по ошибке"})
    assert back.status_code == 200, back.text
    now = shipment_of(client, shipment["id"])
    assert (now["status"], now["shipping_point"], now["address_id"], now["contact_id"]) == (
        "Упакована", "г. Тула, ул. Мира, д. 1", None, ids["contact_id"])
    written = frozen_events(sessions)  # без снимка — ещё и снимок, пока была в дороге
    assert len(written) == (1 if snapshot else 2)
    assert (written[-1]["kept"], written[-1]["card_now"]) == ("г. Тула, ул. Мира, д. 1", NEW_TEXT)
    assert documents(client, now, upd_number="77").status_code == 200
    assert shipment_of(client, shipment["id"])["shipping_point"] == "г. Тула, ул. Мира, д. 1"


def test_a_new_shipment_never_copies_an_id_whose_text_is_another(world):
    """«То же, что» отнесло к записи другое написание: карточка со своим текстом ссылку держит, отправка из неё — нет."""
    client, sessions, mine, _, _ = world
    customer = ok(client.get(f"{URL}/{mine['id']}"))
    old = next(item for item in customer["unsorted"] if item["value"] == "г. Тула, ул. Старая, д. 5")
    ok(sort(client, customer, old, "same", record_id=mine["address_records"][0]["id"]))
    assert card_of(client)["address_id"] == mine["address_records"][0]["id"]
    fresh = ship(client, good(client, item="КБ2")).json()["shipment"]
    assert (fresh["shipping_point"], fresh["address_id"], fresh["customer_id"]) == ("г. Тула, ул. Старая, д. 5", None, None)


# ------------------------------------------------------------------ чей проект, телефон, предупреждения

def test_a_stale_link_does_not_decide_whose_records_to_take(world):
    """На проекте написали другого заказчика, а карточку ещё не сохраняли: связь с прежним — не довод."""
    client, sessions, mine, _, _ = world
    with sessions() as session:
        session.execute(update(FinishedGoodRow).values(customer="ООО «Клевер»"))
        session.commit()
    answer = client.get(f"{URL}/of-project", params={"project": PROJECT}).json()
    assert (answer["customer"], answer["name"], answer["reason"]) == (None, "ООО «Клевер»", "unknown")
    refused(save_card(client, version=1, address_id=mine["address_records"][0]["id"]), 422, "ООО «Клевер»", "не найден в справочнике")
    for text in ("", "Ромашка"):  # названия нет или это его собственное — связь в счёт
        with sessions() as session:
            session.execute(update(FinishedGoodRow).values(customer=text))
            session.commit()
        assert client.get(f"{URL}/of-project", params={"project": PROJECT}).json()["customer"]["id"] == mine["id"]


@pytest.mark.parametrize("snapshot", [True, False])
def test_a_recipient_without_a_phone_brings_nobody_elses(world, snapshot):
    client, sessions, mine, _, shipment = world
    mine = contact(client, mine, "Без Телефона", "")
    person = next(row["id"] for row in mine["contact_records"] if row["person"] == "Без Телефона")
    if not snapshot:
        inheriting(sessions)
        shipment = shipment_of(client, shipment["id"])
    now = head(client, shipment, contact_id=person).json()["shipment"]
    assert (now["contact"], now["phone"], now["contact_id"]) == ("Без Телефона", "", person)
    assert printed(client, shipment["id"])[1:] == ("Без Телефона", "")
    made = ship(client, good(client, item="КБ2"), contact_id=person).json()["shipment"]
    assert (made["contact"], made["phone"], made["contact_id"]) == ("Без Телефона", "", person)


def test_changed_papers_are_named_for_a_track_and_for_a_refresh(world):
    client, sessions, mine, _, shipment = world
    place = mine["address_records"][0]["id"]
    with sessions() as session:
        session.execute(update(ShipmentRow).values(track_number="TRACK-1"))
        session.commit()
    answer = head(client, shipment, address_id=place).json()
    assert answer["warnings"] == ["Данные доставки изменены, а трек TRACK-1 записан по прежним: проверьте его"]
    with sessions() as session:
        session.execute(update(ShipmentRow).values(status="Упакована", pl_number="PL901К.1-1"))
        session.commit()
    answer = head(client, answer["shipment"], refresh_delivery=True).json()  # доставка КБ — своя
    assert answer["warnings"] == ["Данные доставки изменены: перепечатайте PL901К.1-1"]


def test_a_new_spelling_of_the_record_does_not_touch_a_packed_shipment(world):
    """У записи сменился только регистр: текст и ссылка упакованной отправки те же — ни версии, ни события, ни слова."""
    client, sessions, mine, _, shipment = world
    place = mine["address_records"][0]
    head(client, shipment, address_id=place["id"])
    with sessions() as session:
        session.execute(update(ShipmentRow).values(status="Упакована", pl_number="PL901К.1-1"))
        session.commit()
    before = rows(sessions, ShipmentRow)
    answer = client.put(f"{URL}/{mine['id']}/addresses/{place['id']}", json={"version": 1, "text": place["text"].upper()})
    assert ok(answer)["address_records"][0]["version"] == 2 and answer.json()["notice"] is None
    assert rows(sessions, ShipmentRow) == before and frozen_events(sessions) == []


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
