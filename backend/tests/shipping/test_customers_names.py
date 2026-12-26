"""Заказчики сами не заводятся; названия, за которыми никого нет, собраны списком, и человек решает, чьи они.
Все заказчики выдуманы."""

from decimal import Decimal

import pytest
from sqlalchemy import event, select

from app.modules.shipping.application import QueueProjectCommand, queue_project
from app.modules.shipping.customers_infrastructure import CustomerProjectRow, CustomerRow, CustomerUseRow
from app.modules.shipping.domain import ProjectAssembly
from app.modules.shipping.infrastructure import FinishedGoodRow, ProjectAddresseeRow, SqlAlchemyShippingUnitOfWork
from app.shared.persistence import AuditEventRow
from tests.shipping.test_customers_master import (  # noqa: F401
    INN, INN_2, INN_IP, NOW, URL, create, edit, env, events, links, ok, refused,
)
from tests.shipping.test_project_ship import ADMIN

PROJECT, OTHER, THIRD = "901К.1", "902К.1", "903К.1"
NAME = "ООО «Ромашка»"


def good(client, project=PROJECT, customer=NAME, item="КБ1"):
    response = client.post("/api/shipping/goods", json={
        "project": project, "item_index": item, "customer": customer, "name": "Жгут", "ordered": "40", "unit": "шт"})
    assert response.status_code == 200, response.text
    return response.json()["good"]


def save_card(client, project=PROJECT, **fields):
    response = client.put("/api/shipping/project-addressee", json={"project": project, **fields})
    assert response.status_code == 200, response.text
    return response.json()["addressee"]


def ship(client, stock, **fields):
    response = client.post("/api/shipping/shipments", json={
        "receiver": "Склад", "lines": [{"good_id": stock["id"], "quantity": "2"}], "confirm_beyond_order": True, **fields})
    assert response.status_code == 200, response.text
    return response.json()["shipment"]


def head(client, shipment, **fields):
    response = client.put(f"/api/shipping/shipments/{shipment['id']}/head", json={"version": shipment["version"], **fields})
    assert response.status_code == 200, response.text
    return response.json()["shipment"]


def rename_customer(sessions, project, customer):
    """«Обновить из расчёта»: у проекта другой заказчик."""
    with sessions() as session:
        for row in session.scalars(select(FinishedGoodRow).where(FinishedGoodRow.project == project)):
            row.customer = customer
        session.commit()


def rows(sessions, *tables):
    with sessions() as session:
        return [sorted(repr([getattr(row, column.key) for column in table.__table__.columns]) for row in session.scalars(select(table)))
                for table in tables or (CustomerRow, CustomerProjectRow, CustomerUseRow)]


def loose(client):
    return {row["name"]: row for row in client.get(f"{URL}/names-without-customer").json()["names"]}


def from_name(client, source, **fields):
    return client.post(f"{URL}/from-name", json={"source": source, **fields})


def same_as(client, customer, source):
    return client.post(f"{URL}/{customer['id']}/names", json={"source": source})


# ------------------------------------------------------------------ никто не заводится сам

def test_a_calculation_and_the_partner_feed_create_nobody(env):
    """Обе дороги ведут через `queue_project`; ни она, ни следующие правки проекта заказчика не заводят."""
    client, sessions = env
    empty = rows(sessions)
    for project in (PROJECT, OTHER):
        queue_project(QueueProjectCommand(project, "ООО «Клевер»", (ProjectAssembly("КБ1", "Жгут", Decimal(5), "A-1"),), ADMIN.actor, NOW),
                      SqlAlchemyShippingUnitOfWork(sessions))
    save_card(client, shipping_point="г. Тула, ул. Мира, д. 1", contact="Иванов Иван", carrier="СДЭК")
    shipment = ship(client, client.get("/api/shipping/goods").json()["goods"][0], customer="ООО «Клевер»")
    head(client, shipment, contact="Петров Пётр")
    good(client, THIRD, "ИП Новый, ИНН 500000000100")
    assert rows(sessions) == empty


@pytest.mark.parametrize("fields", [
    {"terms": "САМОВЫВОЗ", "shipping_point": "г. Тула, ул. Мира, д. 1", "carrier": "СДЭК"},
    {"carrier": "Самовывоз"}, {"shipping_point": "самовывоз"}, {"shipping_point": "сами заберут в пятницу"}, {"contact": "Самовывоз"},
])
def test_pickup_gathers_neither_address_nor_carrier(env, fields):
    client, sessions = env
    create(client, NAME)
    stock = good(client)
    save_card(client, **fields)
    head(client, ship(client, stock), **fields)
    (customer,) = client.get(URL).json()["customers"]
    assert customer["unsorted"] == [] and customer["projects"] == [PROJECT]


# ------------------------------------------------------------------ у проекта сменился заказчик

def suggested(client, project):
    return [(row["source"], row["project"], row["customer"])
            for row in client.get(f"/api/shipping/projects/{project}/addressee-suggestions").json()["suggestions"]]


def test_a_project_given_to_somebody_unknown_leaves_the_old_customer(env):
    client, sessions = env
    mine = create(client, NAME)
    for project in (PROJECT, OTHER):
        good(client, project)
        save_card(client, project, contact=f"Иванов {project}", shipping_point="г. Тула, ул. Мира, д. 1")
    assert {project for _, project, _ in suggested(client, PROJECT)} == {OTHER}
    rename_customer(sessions, PROJECT, "ООО «Клевер»")
    before = rows(sessions, CustomerUseRow)
    save_card(client, note="правка")
    assert links(sessions) == {OTHER: mine["id"]} and rows(sessions, CustomerUseRow) == before
    assert suggested(client, PROJECT) == []  # проекту «Клевера» — ни карточек, ни сводки «Ромашки»
    assert ok(client.get(f"{URL}/{mine['id']}"))["projects"] == [OTHER]
    made = ok(from_name(client, "ООО «Клевер»"))
    assert links(sessions) == {OTHER: mine["id"], PROJECT: made["id"]}


@pytest.mark.parametrize("own_name", ["ООО «Ромашка»", "Ромашка старая", "ООО «Ромашка», ИНН 7700000016"])
def test_the_customers_own_name_keeps_the_link_whatever_its_state(env, own_name):
    """Архивный заказчик и заказчик с тёзкой: карточка не пишет ему, но и связь с ним не рвёт — вернут, и всё как было."""
    client, sessions = env
    mine = ok(edit(client, create(client, "Ромашка старая", inn=INN), name=NAME))
    good(client)
    assert links(sessions) == {PROJECT: mine["id"]}
    rename_customer(sessions, PROJECT, own_name)
    ok(client.post(f"{URL}/{mine['id']}/archive", json={"version": mine["version"]}))
    save_card(client, note="правка")
    assert links(sessions) == {PROJECT: mine["id"]}


# ------------------------------------------------------------------ список и две команды

def test_names_without_a_customer_and_both_ways_to_settle_them(env):
    client, sessions = env
    mine = create(client, NAME)
    good(client)
    stock = good(client, OTHER, 'ООО "Клевер"')
    good(client, THIRD, "Клевер")
    ship(client, stock, customer="Клевер")
    save_card(client, OTHER, contact="Иванов Иван")
    (row,) = loose(client).values()
    assert (row["name"], row["projects"], row["shipments"], row["reason"], row["candidates"]) == (
        'ООО "Клевер"', [OTHER, THIRD], 1, "unknown", [])
    assert row["last_used_at"]
    made = ok(from_name(client, row["name"], comment="из проекта"))
    assert (made["name"], made["projects"], made["comment"], made["inn"]) == ("ООО «Клевер»", [OTHER, THIRD], "из проекта", None)
    assert loose(client) == {}
    (_, details), = [event for event in events(sessions, "shipping.customer_created") if event[1].get("source")]
    assert (details["source"], details["projects"]) == ('ООО "Клевер"', 2)
    good(client, "904К.1", "Ромашка завод")
    joined = ok(same_as(client, mine, "Ромашка завод"))
    assert "Ромашка завод" in joined["names"] and "904К.1" in joined["projects"] and joined["version"] == mine["version"]
    assert loose(client) == {}
    save_card(client, "904К.1", contact="Петров Пётр")
    assert ok(client.get(f"{URL}/{mine['id']}"))["contacts"][0]["value"] == "Петров Пётр"


@pytest.mark.parametrize("source,inn", [
    ("Клевер завод, ИНН 7700000016", INN), ("ИП Клеверов К.К., ИНН 500000000100", INN_IP), ("ООО Клевер ИНН: 7700000016", INN)])
@pytest.mark.parametrize("way", ["create", "same"])
def test_the_list_gives_the_text_and_the_command_takes_it_back(env, source, inn, way):
    """Название с ИНН: в списке — как написано, проект найден по нему, ИНН остаётся за заказчиком, из списка оно уходит;
    повтор ничего не пишет, и следующая карточка копит у него."""
    client, sessions = env
    mine = create(client, "ИП Клеверов К.К." if source.startswith("ИП") else NAME)
    good(client, PROJECT, source)
    (row,) = loose(client).values()
    assert row["name"] == source
    made = ok(from_name(client, row["name"], name="ООО «Большой Клевер»") if way == "create" else same_as(client, mine, row["name"]))
    assert (made["inn"], made["projects"]) == (inn, [PROJECT]) and loose(client) == {}
    before = rows(sessions, CustomerRow, CustomerProjectRow, AuditEventRow)
    if way == "same":
        assert ok(same_as(client, mine, row["name"])) == made
    else:
        refused(from_name(client, row["name"]), 409, "Название уже отнесено к заказчику «ООО «Большой Клевер»»")
    assert rows(sessions, CustomerRow, CustomerProjectRow, AuditEventRow) == before
    save_card(client, contact="Иванов Иван")
    assert ok(client.get(f"{URL}/{made['id']}"))["contacts"][0]["value"] == "Иванов Иван"


def test_the_inn_of_the_text_is_not_replaced(env):
    client, sessions = env
    good(client, PROJECT, "Клевер, ИНН 7700000016")
    good(client, OTHER, "Лютик, ИНН 7700000017")
    before = rows(sessions)
    refused(from_name(client, "Клевер, ИНН 7700000016", inn=INN_2), 422, INN)
    refused(from_name(client, "Клевер, ИНН 7700000016", inn=""), 422, INN)
    refused(from_name(client, "Лютик, ИНН 7700000017"), 422, "контрольные цифры", "Исправьте название на проекте")
    assert rows(sessions) == before
    assert ok(from_name(client, "Клевер, ИНН 7700000016", inn=INN))["inn"] == INN


def test_a_name_that_is_somebodys_is_refused_naming_whose(env):
    client, sessions = env
    mine = create(client, NAME)
    renamed = ok(edit(client, create(client, "ООО «Клевер»"), name="ООО «Большой Клевер»"))
    good(client, PROJECT, "Клевер")
    good(client, OTHER)
    before = rows(sessions, CustomerRow, CustomerProjectRow, AuditEventRow)
    refused(from_name(client, "Ромашка"), 409, f"Название уже отнесено к заказчику «{NAME}»")
    refused(from_name(client, "Клевер"), 409, renamed["name"])  # так его называли раньше — название его
    refused(same_as(client, mine, "Клевер"), 409, renamed["name"])
    refused(same_as(client, renamed, NAME), 409, NAME)
    assert rows(sessions, CustomerRow, CustomerProjectRow, AuditEventRow) == before


def test_names_that_cannot_be_given_away(env):
    client, sessions = env
    mine = create(client, NAME)
    twins = [create(client, "ООО «Клевер»", inn=INN), create(client, "ООО «Клевер»", inn=INN_2)]
    gone = create(client, "ООО «Лютик»")
    ok(client.post(f"{URL}/{gone['id']}/archive", json={"version": 1}))
    good(client, PROJECT, "Клевер")
    good(client, OTHER, "Лютик")
    found = loose(client)
    assert (found["Клевер"]["reason"], {row["id"] for row in found["Клевер"]["candidates"]}) == ("ambiguous", {row["id"] for row in twins})
    assert (found["Лютик"]["reason"], found["Лютик"]["candidates"]) == ("archived", [{"id": gone["id"], "name": "ООО «Лютик»"}])
    before = rows(sessions, CustomerRow, CustomerProjectRow, AuditEventRow)
    refused(same_as(client, mine, "Клевер"), 409, "несколько заказчиков")
    refused(same_as(client, twins[0], "Клевер завод, ИНН 500000000100"), 409, "другая организация")
    refused(same_as(client, gone, "Лютик завод"), 409, "архиве")
    refused(from_name(client, "Лютик"), 409, "архиве", "верните")
    refused(from_name(client, "Самовывоз"), 422, "Самовывоз")
    refused(same_as(client, mine, " "), 422, "название")
    assert rows(sessions, CustomerRow, CustomerProjectRow, AuditEventRow) == before
    ok(same_as(client, mine, "Лютик"))  # архивный названия не держит
    assert "Лютик" not in loose(client)


def test_the_list_asks_the_database_the_same_number_of_times(env):
    client, sessions = env
    counted = []

    def count(*_args):
        counted.append(1)

    def queries():
        counted.clear()
        found = loose(client)
        return len(found), len(counted)

    engine = sessions.kw["bind"]
    event.listen(engine, "before_cursor_execute", count)
    try:
        good(client, "900К.1", "Клевер номер 0")
        few = queries()
        for number in range(1, 25):
            create(client, f"ООО «Ромашка {number}»")
            good(client, f"9{number:02d}К.2", f"Клевер номер {number}")
            save_card(client, f"9{number:02d}К.2", contact="Иванов Иван")
        many = queries()
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert (few[0], many[0]) == (1, 25) and few[1] == many[1]


def test_the_list_agrees_with_what_a_card_would_find(env):
    """Список читает справочник целиком, карточка — по одному названию: ответ об одном и том же названии один."""
    client, sessions = env
    create(client, NAME, inn=INN)
    ok(edit(client, create(client, "ООО «Клевер»"), name="ООО «Большой Клевер»"))
    gone = create(client, "ООО «Лютик»", inn=INN_2)
    ok(client.post(f"{URL}/{gone['id']}/archive", json={"version": 1}))
    names = ["Ромашка", "Ромашка, ИНН 7700000016", "Ромашка, ИНН 500000000100", "Клевер", "Большой Клевер", "Лютик", "Другой, ИНН 7700000023",
             "ИП Иванов", "ИП Иванов, ИНН 500000000100", "Неизвестный завод"]
    for number, name in enumerate(names):
        good(client, f"9{number:02d}К.3", name)
    with sessions() as session:
        directory = SqlAlchemyShippingUnitOfWork(lambda: session).__enter__().customers
        unknown = {name for name in names if directory.find(name) is None}
    assert set(loose(client)) == unknown


def test_reading_needs_the_view_right_and_settling_the_edit_right(env):
    from dataclasses import replace

    from tests.shipping.test_project_ship import MANAGER, _as

    client, _ = env
    mine = create(client, NAME)
    good(client, PROJECT, "Клевер")
    _as(replace(MANAGER, permissions={"shipping": "view"}))
    assert client.get(f"{URL}/names-without-customer").status_code == 200
    assert from_name(client, "Клевер").status_code == same_as(client, mine, "Клевер").status_code == 403
    _as(replace(MANAGER, permissions={"warehouse": "edit"}))
    assert client.get(f"{URL}/names-without-customer").status_code == 403


def test_a_card_is_never_refused_and_stays_as_typed(env):
    client, sessions = env
    good(client, PROJECT, "ООО «Клевер»")
    card = save_card(client, shipping_point="г. Тула, ул. Мира, д. 1", contact="Иванов Иван", carrier="СДЭК")
    assert (card["shipping_point"], card["contact"], card["carrier"]) == ("г. Тула, ул. Мира, д. 1", "Иванов Иван", "СДЭК")
    with sessions() as session:
        assert session.get(ProjectAddresseeRow, PROJECT).address_id is None


def test_the_customers_history_shows_where_its_names_came_from(env):
    client, _ = env
    good(client, PROJECT, "Клевер")
    made = ok(from_name(client, "Клевер"))
    good(client, OTHER, "Клевер завод")
    ok(same_as(client, made, "Клевер завод"))
    history = client.get(f"{URL}/{made['id']}/history").json()["events"]
    assert [(row["event_type"], row["details"]["source"], row["details"]["projects"]) for row in history] == [
        ("shipping.customer_name_added", "Клевер завод", 1), ("shipping.customer_created", "Клевер", 1)]
