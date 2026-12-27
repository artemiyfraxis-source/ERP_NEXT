"""Заказчики сами не заводятся; названия, за которыми никого нет, собраны списком, и человек решает, чьи они.
Все заказчики выдуманы."""

from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event, select, update

from app.modules.shipping.application import QueueProjectCommand, queue_project
from app.modules.shipping.customers_backfill import backfill
from app.modules.shipping.customers_infrastructure import CustomerProjectRow, CustomerRow, CustomerUseRow, SqlAlchemyCustomerDirectory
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


def write_customer(sessions, project, customer):
    """Другой заказчик в готовой продукции проекта — прямо в базе: команды, которая его меняет, в отгрузке нет."""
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
    if "terms" in fields:
        save_card(client, **fields)
        head(client, ship(client, stock), **fields)
    else:  # «самовывоз» текстом сервер больше не принимает — таким его записали раньше
        save_card(client, note="карточка")
        with sessions() as session:
            session.execute(update(ProjectAddresseeRow).values(**fields))
            session.commit()
        save_card(client, note="правка")
        head(client, ship(client, stock), note="правка")
    (customer,) = client.get(URL).json()["customers"]
    assert customer["unsorted"] == [] and customer["projects"] == [PROJECT]


# ------------------------------------------------------------------ у проекта сменился заказчик

def suggested(client, project):
    return [(row["source"], row["project"], row["customer"])
            for row in client.get(f"/api/shipping/projects/{project}/addressee-suggestions").json()["suggestions"]]


def test_a_project_whose_text_names_somebody_unknown_leaves_the_old_customer(env):
    client, sessions = env
    mine = create(client, NAME)
    for project in (PROJECT, OTHER):
        good(client, project)
        save_card(client, project, contact=f"Иванов {project}", shipping_point="г. Тула, ул. Мира, д. 1")
    assert {project for _, project, _ in suggested(client, PROJECT)} == {OTHER}
    write_customer(sessions, PROJECT, "ООО «Клевер»")
    before = rows(sessions, CustomerUseRow)
    save_card(client, note="правка")
    assert links(sessions) == {OTHER: mine["id"]} and rows(sessions, CustomerUseRow) == before
    history = client.get(f"{URL}/{mine['id']}/history").json()["events"]
    assert (history[0]["event_type"], history[0]["actor"], history[0]["details"]) == (
        "shipping.customer_project_unlinked", "Администратор", {"customer": NAME, "project": PROJECT, "source": "ООО «Клевер»"})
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
    write_customer(sessions, PROJECT, own_name)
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
    ("Клевер завод, ИНН 7700000016", INN), ("ИП Клеверов К.К., ИНН 500000000100", INN_IP), ("ООО Клевер ИНН: 7700000016", INN),
    ("ИНН 7700000016", INN)])
@pytest.mark.parametrize("way", ["create", "same"])
def test_the_list_gives_the_text_and_the_command_takes_it_back(env, source, inn, way):
    """Название с ИНН (или один ИНН): в списке — как написано, проект найден по нему, из списка оно уходит, следующая
    карточка копит у заказчика. «Это тот же» — у заказчика, которому человек этот ИНН уже вписал."""
    client, sessions = env
    good(client, PROJECT, source)
    (row,) = loose(client).values()
    assert (row["name"], row["reason"]) == (source, "unknown")
    if way == "create":
        made = ok(from_name(client, row["name"], name="ООО «Большой Клевер»"))
        before = rows(sessions, CustomerRow, CustomerProjectRow, AuditEventRow)
        refused(from_name(client, row["name"]), 409, "Название уже отнесено к заказчику «ООО «Большой Клевер»»")
    else:
        mine = create(client, NAME, inn=inn)
        assert loose(client) == {}  # узнаётся по ИНН уже теперь
        made = ok(same_as(client, mine, row["name"]))
        before = rows(sessions, CustomerRow, CustomerProjectRow, AuditEventRow)
        assert ok(same_as(client, mine, row["name"])) == made
    assert rows(sessions, CustomerRow, CustomerProjectRow, AuditEventRow) == before
    assert (made["inn"], made["projects"]) == (inn, [PROJECT]) and loose(client) == {}
    save_card(client, contact="Иванов Иван")
    assert ok(client.get(f"{URL}/{made['id']}"))["contacts"][0]["value"] == "Иванов Иван"


def test_a_name_that_is_only_an_inn_needs_a_name(env):
    client, _ = env
    good(client, PROJECT, "ИНН 7700000016")
    refused(from_name(client, "ИНН 7700000016"), 422, "вместо названия стоит ИНН")
    assert ok(from_name(client, "ИНН 7700000016", name="ООО «Клевер»"))["projects"] == [PROJECT]


def test_a_click_never_writes_an_inn(env):
    """ИНН из текста не приписывается ни щелчком, ни карточкой: его пишет человек в карточке заказчика."""
    client, sessions = env
    bare = create(client, NAME, verified=True)
    other = create(client, "АО «Василёк»", inn=INN_2)
    good(client, PROJECT, "Клевер, ИНН 7700000016")
    good(client, OTHER, "ООО Ромашка, ИНН 7700000016")  # то же название, ИНН у заказчика не записан
    save_card(client, OTHER, contact="Иванов Иван")
    before = rows(sessions, CustomerRow, CustomerProjectRow, AuditEventRow)
    detail = refused(same_as(client, bare, "Клевер, ИНН 7700000016"), 409)
    assert detail == f"В названии стоит ИНН {INN}, у заказчика «{NAME}» он не записан — впишите ИНН в карточке заказчика, если это он"
    detail = refused(same_as(client, other, "Клевер, ИНН 7700000016"), 409)
    assert detail == f"В названии стоит ИНН {INN}, а у заказчика «АО «Василёк»» записан ИНН {INN_2}: изменить его можно только в его карточке"
    refused(same_as(client, bare, "ООО Ромашка, ИНН 7700000016"), 409, "он не записан")
    assert rows(sessions, CustomerRow, CustomerProjectRow, AuditEventRow) == before
    now = ok(client.get(f"{URL}/{bare['id']}"))
    assert (now["inn"], now["version"], now["verified_by"]) == (None, bare["version"], bare["verified_by"]) and now["projects"] == [OTHER]
    ok(edit(client, now, inn=INN))  # вписал человек — название узнаётся само
    assert loose(client) == {} and ok(same_as(client, bare, "Клевер, ИНН 7700000016"))["projects"] == [PROJECT, OTHER]


def test_an_archived_customers_inn_is_copied_to_nobody(env):
    client, sessions = env
    gone, mine = create(client, "ООО «Лютик»", inn=INN), create(client, NAME)
    ok(client.post(f"{URL}/{gone['id']}/archive", json={"version": 1}))
    good(client, PROJECT, "ООО Ромашка, ИНН 7700000016")
    save_card(client, contact="Иванов Иван")
    refused(same_as(client, mine, "ООО Ромашка, ИНН 7700000016"), 409, "он не записан")
    assert ok(client.get(f"{URL}/{mine['id']}"))["inn"] is None
    ok(client.post(f"{URL}/{gone['id']}/restore", json={"version": 2}))


def test_the_inn_of_the_text_is_not_replaced(env):
    client, sessions = env
    good(client, PROJECT, "Клевер, ИНН 7700000016")
    before = rows(sessions)
    refused(from_name(client, "Клевер, ИНН 7700000016", inn=INN_2), 422, INN)
    refused(from_name(client, "Клевер, ИНН 7700000016", inn=""), 422, INN)
    assert rows(sessions) == before
    assert ok(from_name(client, "Клевер, ИНН 7700000016", inn=INN))["inn"] == INN


@pytest.mark.parametrize("source", ["Лютик, ИНН 7700000017", "Лютик, ИНН 5040191181", "ИНН 7700000017"])  # с ошибкой; наш собственный
@pytest.mark.parametrize("way", ["create", "same"])
def test_a_bad_inn_in_the_text_is_no_dead_end(env, source, way):
    """Исправить текст расчёта здесь некому: ИНН с ошибкой не в счёт, название целиком отдаётся обеими командами."""
    client, _ = env
    mine = create(client, NAME)
    good(client, PROJECT, source)
    assert set(loose(client)) == {source}
    answer = from_name(client, source, name="ООО «Лютик»") if way == "create" else same_as(client, mine, source)
    made = ok(answer)
    assert (made["inn"], made["projects"]) == (None, [PROJECT]) and loose(client) == {}
    assert answer.json()["notice"] == ("В названии наш собственный ИНН — не записан" if "5040191181" in source
                                       else "ИНН в названии не проходит проверку — не записан")
    save_card(client, contact="Иванов Иван")
    assert ok(client.get(f"{URL}/{made['id']}"))["contacts"][0]["value"] == "Иванов Иван"


# ------------------------------------------------------------------ чей проект — одно правило

SEVERAL = {"item": ("КБ1", "КБ2"), "names": ("Ромашка", "Клевер")}


@pytest.mark.parametrize("known", ["nobody", "first", "second", "both"])
@pytest.mark.parametrize("command", ["list", "from_name_first", "from_name_second", "names_first", "names_second", "card", "goods"])
def test_a_project_with_two_customer_texts_belongs_to_the_first(env, known, command):
    """КБ1 — «Ромашка», КБ2 — «Клевер»: проект Ромашкин везде — в списке, в обеих командах, при сохранении и приходе."""
    client, sessions = env
    made = {}
    if known in ("first", "both"):
        made["first"] = create(client, "Ромашка")["id"]
    if known in ("second", "both"):
        made["second"] = create(client, "Клевер")["id"]
    third = create(client, "АО «Василёк»")
    good(client, PROJECT, "Ромашка", "КБ1")
    good(client, PROJECT, "Клевер", "КБ2")
    linked = {PROJECT: made["first"]} if "first" in made else {}
    assert links(sessions) == linked
    assert set(loose(client)) == (set() if "first" in made else {"Ромашка"})
    if command == "list":
        return
    if command == "card":
        save_card(client, contact="Иванов Иван")
    elif command == "goods":
        good(client, PROJECT, "Клевер", "КБ3")
    else:
        which = command.rsplit("_", 1)[1]
        source = "Ромашка" if which == "first" else "Клевер"
        answer = from_name(client, source) if command.startswith("from_name") else same_as(client, third, source)
        if which in made:
            refused(answer, 409, "Название уже отнесено")
        elif which == "first":
            linked = {PROJECT: ok(answer)["id"]}
        else:
            assert ok(answer)["projects"] == []  # «завести Клевер» чужого проекта не берёт
    assert links(sessions) == linked


def test_a_shipment_to_somebody_else_does_not_move_the_project(env):
    """В отправке вписан другой заказчик: копится у него, а проект остаётся за своим."""
    client, sessions = env
    mine, other = create(client, "Ромашка"), create(client, "Клевер")
    stock = good(client, PROJECT, "Ромашка")
    head(client, ship(client, stock, customer="Клевер"), contact="Петров Пётр")
    assert links(sessions) == {PROJECT: mine["id"]}
    assert ok(client.get(f"{URL}/{other['id']}"))["contacts"][0]["value"] == "Петров Пётр"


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
    ambiguous = "Так называются несколько заказчиков: их различает только ИНН"
    assert refused(same_as(client, mine, "Клевер"), 409) == ambiguous
    assert refused(from_name(client, "Клевер"), 409) == ambiguous
    assert refused(from_name(client, "Клевер", name="Клевер Сервис"), 409) == ambiguous  # третий тёзка проектов не уводит
    refused(same_as(client, gone, "Лютик завод"), 409, "архиве")
    refused(from_name(client, "Лютик"), 409, "архиве", "верните")
    refused(from_name(client, "Самовывоз"), 422, "Самовывоз")
    refused(same_as(client, mine, " "), 422, "название")
    assert rows(sessions, CustomerRow, CustomerProjectRow, AuditEventRow) == before
    ok(same_as(client, mine, "Лютик"))  # архивный названия не держит
    assert "Лютик" not in loose(client)


def notice(response):
    assert response.status_code == 200, response.text
    return response.json()["notice"]


@pytest.mark.parametrize("queued", [False, True])  # проект завёл расчёт: связи ещё нет, а название уже за заказчиком
def test_a_second_customer_of_one_name_leaves_the_first_his_projects(env, queued):
    """Вторая «Клевер» — другая организация, другой ИНН. Проекты и отправки первой в «Названия без заказчика» не уходят; новый
    проект с одним этим названием — уходит: чей он, сказать нечем."""
    client, sessions = env
    first = create(client, "ООО «Клевер»", inn=INN)
    if queued:
        queue_project(QueueProjectCommand(PROJECT, "Клевер", (ProjectAssembly("КБ1", "Жгут", Decimal(5), "A-1"),), ADMIN.actor, NOW),
                      SqlAlchemyShippingUnitOfWork(sessions))
        assert links(sessions) == {}
        stock = client.get("/api/shipping/goods").json()["goods"][0]
    else:
        stock = good(client, PROJECT, "Клевер")
    ship(client, stock, customer="Клевер")

    def stands():
        row = ok(client.get(f"{URL}/{first['id']}"))
        return row["projects"], row["shipments_count"], loose(client)

    assert stands() == ([PROJECT], 1, {})
    answer = client.post(URL, json={"name": "Клевер", "inn": INN_2})
    second = ok(answer)
    assert notice(answer) is None and (second["projects"], second["shipments_count"]) == ([], 0) and stands() == ([PROJECT], 1, {})
    for step, version in (("archive", 1), ("restore", 2)):
        assert notice(client.post(f"{URL}/{second['id']}/{step}", json={"version": version})) is None
        assert stands() == ([PROJECT], 1, {})
    third = ok(edit(client, create(client, "АО «Василёк»", inn=INN_IP), name="Клевер"))  # и третий, переименованный
    assert stands() == ([PROJECT], 1, {}) and links(sessions) == {PROJECT: first["id"]}
    good(client, OTHER, "Клевер")
    row = loose(client)["Клевер"]
    assert (row["projects"], row["shipments"], row["reason"]) == ([OTHER], 0, "ambiguous")
    assert {item["id"] for item in row["candidates"]} == {first["id"], second["id"], third["id"]}


def test_giving_an_inn_leaves_the_bare_name_projects_where_they_were(env):
    """«ИП Клеверов» без ИНН владел названием рядом с тёзкой, у которого ИНН есть; вписали и ему — название ничьё, проекты его."""
    client, sessions = env
    with sessions() as session:
        directory = SqlAlchemyCustomerDirectory(session)
        directory.ensure("ИП Клеверов", NOW)
        directory.ensure("ИП Клеверов, ИНН 500000000100", NOW)
        session.add(FinishedGoodRow(id=uuid4(), version=1, project=PROJECT, item_index="КБ1", customer="ИП Клеверов", article="", name="Жгут",
                                    ordered=5, unit="шт", accepted=0, shipped=0, note=""))
        session.commit()
    bare = next(row for row in client.get(URL).json()["customers"] if row["inn"] is None)
    assert loose(client) == {} and bare["projects"] == [PROJECT]
    answer = edit(client, bare, inn=INN)
    assert ok(answer)["projects"] == [PROJECT] and notice(answer) is None and loose(client) == {}
    # А проект, где вписан прежний ИНН, больше не его — об этом сказано, и он в списке.
    good(client, OTHER, "ИП Клеверов, ИНН 7700000016")
    answer = edit(client, ok(answer), inn=INN_2)
    assert notice(answer) == f"ИНН заменён, прежний — {INN}. Больше не у этого заказчика — в «Названиях без заказчика»: {OTHER}"
    assert ok(answer)["projects"] == [PROJECT] and set(links(sessions)) == {PROJECT}  # в списке — значит, уже не в карточке
    history = client.get(f"{URL}/{bare['id']}/history").json()["events"]
    assert [row["details"]["project"] for row in history if row["event_type"] == "shipping.customer_project_unlinked"] == [OTHER]
    assert loose(client)["ИП Клеверов, ИНН 7700000016"]["reason"] == "another_inn"


@pytest.mark.parametrize("source,theirs", [("Клевер, ИНН 7700000023", INN), ("ИП Клеверов, ИНН 500000000100", None)])
def test_a_namesake_without_the_inn_of_the_text_is_another_reason(env, source, theirs):
    """Тёзка есть, но ИНН из текста у него не записан. Не записан никакой — впишите ему; записан другой — другая организация."""
    client, _ = env
    namesake = create(client, source.split(",")[0], **({"inn": theirs} if theirs else {}))
    good(client, PROJECT, source)
    (row,) = loose(client).values()
    assert (row["reason"], row["candidates"]) == ("another_inn" if theirs else "other_inn", [{"id": namesake["id"], "name": namesake["name"]}])
    words = ("записан ИНН", "изменить его можно только в его карточке") if theirs else ("впишите ИНН в карточке заказчика",)
    assert ("впишите" in refused(same_as(client, namesake, source), 409, *words)) is not bool(theirs)
    if theirs:
        assert ok(from_name(client, source))["inn"] == INN_2  # другая организация с тем же названием
    else:
        refused(from_name(client, source), 409, "укажите ИНН у обеих")
        ok(edit(client, namesake, inn=INN_IP))
    assert loose(client) == {}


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


# ------------------------------------------------------------------ проект не пропадает, что бы ни сделали с заказчиком

SPELLED = "ООО «Клевер», ИНН 7700000016"
PLACE, PERSON = "г. Тула, ул. Мира, д. 1", "Иванов Иван"


def _typed_name(client):
    return client.post(URL, json={"name": "ООО «Клевер»"})


def _typed_inn(client):
    return edit(client, create(client, "АО «Василёк»"), inn=INN)


def _renamed(client):
    return edit(client, create(client, "АО «Василёк»"), name="ООО «Клевер»")


def _restored(client):
    made = create(client, "ООО «Клевер»", inn=INN)
    ok(client.post(f"{URL}/{made['id']}/archive", json={"version": 1}))
    return lambda: client.post(f"{URL}/{made['id']}/restore", json={"version": 2})


def _from_another_spelling(client):
    good(client, THIRD, "Клевер завод, ИНН 7700000016")
    return from_name(client, "Клевер завод, ИНН 7700000016", name="ООО «Клевер»")


WAYS = {"create": _typed_name, "inn": _typed_inn, "rename": _renamed, "restore": _restored, "from_name": _from_another_spelling}


@pytest.mark.parametrize("beside", ["nobody", "archived", "twins"])
@pytest.mark.parametrize("way", WAYS)
def test_no_way_loses_a_project(env, way, beside):
    """Завели «+ Заказчик», переименовали, вписали ИНН, вернули из архива — проект, отправка и то, что в них вписано, стоят у
    заказчика сразу; кому название всё-таки не досталось, те остались в «Названиях без заказчика»."""
    client, sessions = env
    prepared = WAYS[way](client) if way == "restore" else None
    if beside == "archived":
        gone = create(client, "ООО «Клевер»", inn=INN_IP)
        ok(client.post(f"{URL}/{gone['id']}/archive", json={"version": 1}))
    if beside == "twins":  # два заказчика, которых так звали раньше: название ничьё, пока так не назовут третьего
        for inn, name in ((INN_IP, "АО «Тёзка раз»"), (INN_2, "АО «Тёзка два»")):
            ok(edit(client, create(client, "ООО «Клевер»", inn=inn), name=name))
    text = SPELLED if way in ("inn", "from_name") else "Клевер"
    stock = good(client, PROJECT, text)
    save_card(client, PROJECT, shipping_point=PLACE, contact=PERSON, carrier="СДЭК")
    ship(client, stock, customer=text)
    good(client, OTHER, "Кто-то ещё")
    if beside == "twins" and way not in ("inn", "from_name"):
        assert loose(client)["Клевер"]["reason"] == "ambiguous"
    before = loose(client)
    answer = prepared() if prepared else WAYS[way](client)
    if way == "create" and beside == "archived":  # отказ — и ничего не пропало
        refused(answer, 409, "архиве")
        assert loose(client) == before and set(before) == {"Клевер", "Кто-то ещё"}
        return
    made = ok(answer)
    assert set(loose(client)) == {"Кто-то ещё"}
    assert PROJECT in made["projects"] and OTHER not in made["projects"] and links(sessions)[PROJECT] == made["id"]
    assert made["shipments_count"] == 1
    assert {(item["kind"], item["value"], item["uses"]) for item in made["unsorted"]} == {
        ("address", PLACE, 2), ("contact", PERSON, 2), ("carrier", "СДЭК", 2)}  # карточка и отправка
    assert ok(client.get(f"{URL}/{made['id']}")) == made
    assert "По названию или ИНН отнесено" in notice(answer)
    event = events(sessions, "shipping.customer_created", "shipping.customer_edited", "shipping.customer_restored")[-1]
    assert event[1]["projects"] == (2 if way == "from_name" else 1)


def test_a_project_from_a_calculation_stands_at_its_customer_from_the_first_day(env):
    """Очередь ГП заказчика не ищет и связи не пишет: в списке без заказчика проекта нет — значит, он в карточке заказчика."""
    client, sessions = env
    mine = create(client, NAME)
    queue_project(QueueProjectCommand(PROJECT, "Ромашка", (ProjectAssembly("КБ1", "Жгут", Decimal(5), "A-1"),), ADMIN.actor, NOW),
                  SqlAlchemyShippingUnitOfWork(sessions))
    assert loose(client) == {} and links(sessions) == {}
    assert ok(client.get(f"{URL}/{mine['id']}"))["projects"] == client.get(URL).json()["customers"][0]["projects"] == [PROJECT]


def test_a_project_held_by_the_archive_stands_at_whose_name_it_is(env):
    """Так разошлось до этой правки: проект привязан к архивному, а название уже записано за действующим."""
    client, sessions = env
    gone = create(client, "ООО «Клевер»")
    good(client, PROJECT, "Клевер")
    ok(client.post(f"{URL}/{gone['id']}/archive", json={"version": 1}))
    assert loose(client)["Клевер"]["reason"] == "archived"
    mine = create(client, NAME)
    with sessions() as session:
        SqlAlchemyCustomerDirectory(session).claim_name(session.get(CustomerRow, UUID(mine["id"])), NOW, "Клевер")
        session.commit()
    assert loose(client) == {} and links(sessions) == {PROJECT: gone["id"]}
    assert ok(client.get(f"{URL}/{mine['id']}"))["projects"] == [PROJECT]


def test_a_link_under_another_name_is_read_by_the_name(env):
    """Старая связь не со своим названием (так разошлось до этой правки): проект только в списке, а не ещё и в карточке."""
    client, sessions = env
    mine = create(client, NAME)
    good(client)
    write_customer(sessions, PROJECT, "ООО «Клевер»")
    assert links(sessions) == {PROJECT: mine["id"]} and loose(client)["ООО «Клевер»"]["projects"] == [PROJECT]
    assert ok(client.get(f"{URL}/{mine['id']}"))["projects"] == []
    assert client.get(f"{URL}/of-project", params={"project": PROJECT}).json()["customer"] is None


def test_many_projects_are_counted_not_listed(env):
    client, _ = env
    for number in range(8):
        good(client, f"9{number}0К.1", "Клевер")
    old = ok(edit(client, create(client, "ООО «Клевер»"), name="ООО «Большой Клевер»"))
    answer = same_as(client, create(client, "ООО «Клевер»"), "Клевер")
    assert notice(answer) == ("Раньше были у заказчика «ООО «Большой Клевер»»: 900К.1, 910К.1, 920К.1, 930К.1, 940К.1 и ещё 3")


def test_a_shipment_alone_stands_at_its_customer_too(env):
    """Название есть только на отправке: завели — отправка и вписанное в неё у заказчика, проект остался у своего."""
    client, _ = env
    mine = create(client, NAME)
    stock = good(client)
    head(client, ship(client, stock, customer="Клевер"), shipping_point=PLACE, contact=PERSON)
    assert (loose(client)["Клевер"]["projects"], loose(client)["Клевер"]["shipments"]) == ([], 1)
    made = ok(from_name(client, "Клевер"))
    assert loose(client) == {} and (made["projects"], made["shipments_count"]) == ([], 1)
    assert {item["value"] for item in made["unsorted"]} == {PLACE, PERSON}
    mine = ok(client.get(f"{URL}/{mine['id']}"))
    assert (mine["projects"], mine["shipments_count"]) == ([PROJECT], 1)  # отправка его проекта — видна у обоих


def test_a_new_holder_of_a_former_name_takes_nothing(env):
    """C назван так, как раньше звали E: проекты E остаются у E — и в карточке, и для адресов, и после сохранения доставки. К C
    они перейдут, только если человек скажет «это тот же, что…»; об этом — ответ и история обоих."""
    client, sessions = env
    good(client, PROJECT, "Клевер")
    old = ok(edit(client, create(client, "ООО «Клевер»"), name="ООО «Большой Клевер»"))
    answer = client.post(URL, json={"name": "Клевер"})
    fresh = ok(answer)
    assert notice(answer) == "Так раньше назывался заказчик «ООО «Большой Клевер»»: проверьте, что это не он"
    save_card(client, contact=PERSON)
    assert links(sessions) == {PROJECT: old["id"]} and loose(client) == {}
    old, fresh = (ok(client.get(f"{URL}/{row['id']}")) for row in (old, fresh))
    assert (old["projects"], [item["value"] for item in old["contacts"]]) == ([PROJECT], [PERSON])
    assert (fresh["projects"], fresh["unsorted"]) == ([], [])
    offered = client.get(f"{URL}/of-project", params={"project": PROJECT}).json()
    assert offered["customer"]["id"] == old["id"]
    answer = same_as(client, fresh, "Клевер")
    assert links(sessions) == {PROJECT: fresh["id"]} and notice(answer) == f"Раньше были у заказчика «ООО «Большой Клевер»»: {PROJECT}"
    for customer in (old, fresh):
        moved = [row["details"] for row in client.get(f"{URL}/{customer['id']}/history").json()["events"]
                 if row["event_type"] == "shipping.customer_projects_moved"]
        assert moved == [{"project": PROJECT, "moved_from": "ООО «Большой Клевер»", "moved_to": "Клевер"}]


def test_a_name_left_to_one_twin_shows_him_the_unowned_project(env):
    """«Подходит нескольким»: второго убрали в архив — проект стоит у первого, вернули — снова в списке. Связей архив не пишет."""
    client, sessions = env
    twins = [create(client, "ООО «Клевер»", inn=INN), create(client, "ООО «Клевер»", inn=INN_2)]
    good(client, PROJECT, "Клевер")
    assert loose(client)["Клевер"]["reason"] == "ambiguous" and links(sessions) == {}
    answer = client.post(f"{URL}/{twins[1]['id']}/archive", json={"version": 1})
    assert notice(answer) == f"Пока он в архиве, у заказчика «ООО «Клевер»» стоят проекты: {PROJECT}"
    assert loose(client) == {} and links(sessions) == {}
    assert ok(client.get(f"{URL}/{twins[0]['id']}"))["projects"] == [PROJECT]


def test_archiving_the_holder_lends_the_projects_and_restoring_returns_them(env):
    """A держит проекты, B — его тёзка с другим ИНН. A в архиве — проекты и отправки видны у B, но связь, адреса и получатели A
    остаются за A: ни подсказка, ни накопленное B их не получают. Вернули — всё как было."""
    client, sessions = env
    first = create(client, "ООО «Клевер»", inn=INN)
    stock = good(client, PROJECT, "Клевер")
    save_card(client, shipping_point=PLACE, contact=PERSON, carrier="СДЭК")
    ship(client, stock, customer="Клевер")
    twin = create(client, "ООО «Клевер»", inn=INN_2)
    good(client, OTHER, "Клевер, ИНН 7700000023")

    def card(customer):
        row = ok(client.get(f"{URL}/{customer['id']}"))
        return {key: row[key] for key in ("projects", "shipments", "shipments_count", "unsorted", "address_records", "contact_records")}

    first = ok(client.get(f"{URL}/{first['id']}"))
    before = card(first), card(twin), links(sessions), suggested(client, OTHER)
    assert before[0]["projects"] == [PROJECT] and before[0]["shipments_count"] == 1 and before[3] == []
    answer = client.post(f"{URL}/{first['id']}/archive", json={"version": first["version"]})
    assert notice(answer) == f"Пока он в архиве, у заказчика «ООО «Клевер»» стоят проекты: {PROJECT}"
    lent = card(twin)
    assert (lent["projects"], lent["shipments_count"], loose(client)) == ([PROJECT, OTHER], 1, {})
    good(client, THIRD, "Клевер завод")
    ok(same_as(client, twin, "Клевер завод"))  # команда, которая собирает накопленное B
    with sessions() as session:
        backfill(session, NOW)
        session.commit()
    assert card(twin)["unsorted"] == [] and suggested(client, OTHER) == [] and links(sessions)[PROJECT] == first["id"]
    answer = client.post(f"{URL}/{first['id']}/restore", json={"version": first["version"] + 1})
    assert notice(answer) == f"По названию или ИНН отнесено проектов: 1. Раньше были у заказчика «ООО «Клевер»»: {PROJECT}"
    assert {**card(first), "unsorted": None} == {**before[0], "unsorted": None} and card(twin)["projects"] == [OTHER, THIRD]
    assert {(item["kind"], item["value"]) for item in card(first)["unsorted"]} == {(item["kind"], item["value"]) for item in before[0]["unsorted"]}
    assert {key: value for key, value in links(sessions).items() if key != THIRD} == before[2] and loose(client) == {}


def test_sorting_at_a_namesake_marks_nothing_of_the_archived_customer(env):
    """A в архиве, у тёзки B разбирают ровно такой же адрес: в карточку проекта A ссылка на запись B не встаёт."""
    client, sessions = env
    first = create(client, "ООО «Клевер»", inn=INN)
    good(client, PROJECT, "Клевер")
    save_card(client, shipping_point=PLACE)
    twin = create(client, "ООО «Клевер»", inn=INN_2)
    good(client, OTHER, "Клевер, ИНН 7700000023")
    save_card(client, OTHER, shipping_point=PLACE)
    first = ok(client.get(f"{URL}/{first['id']}"))
    ok(client.post(f"{URL}/{first['id']}/archive", json={"version": first["version"]}))
    twin = ok(client.get(f"{URL}/{twin['id']}"))
    assert twin["projects"] == [PROJECT, OTHER]
    item = next(item for item in twin["unsorted"] if item["kind"] == "address")
    ok(client.post(f"{URL}/{twin['id']}/values/{item['id']}/add", json={"version": item["version"]}))
    with sessions() as session:
        marked = {row.project: (row.address_id is not None, row.shipping_point) for row in session.scalars(select(ProjectAddresseeRow))}
    assert marked == {PROJECT: (False, PLACE), OTHER: (True, PLACE)}


def test_a_link_under_another_name_brings_no_suggestion(env):
    """На проекте написан уже другой заказчик, а связь ещё с прежним: ни ему карточек прежнего, ни прежнему — его карточки."""
    client, sessions = env
    create(client, NAME)
    for project in (PROJECT, OTHER):
        good(client, project)
        save_card(client, project, contact=f"Иванов {project}", shipping_point=PLACE)
    write_customer(sessions, PROJECT, "ООО «Клевер»")
    assert set(links(sessions)) == {PROJECT, OTHER}
    assert suggested(client, PROJECT) == []
    assert [project for source, project, _ in suggested(client, OTHER) if source == "project"] == []
    write_customer(sessions, PROJECT, "")  # названия нет нигде — остаётся связь
    assert {project for _, project, _ in suggested(client, PROJECT)} == {OTHER}


def test_the_suggestion_follows_the_customer_the_project_stands_with(env):
    """A переименован, тёзка B остался с прежним названием: проекту A предлагают карточки и записи A, а не B. Проект без связи —
    как раньше: чьё название."""
    client, sessions = env
    first = create(client, "ООО «Клевер»", inn=INN)
    for project, person in ((PROJECT, PERSON), (OTHER, "Петров Пётр")):
        good(client, project, "Клевер")
        save_card(client, project, contact=person, shipping_point=PLACE)
    twin = create(client, "ООО «Клевер»", inn=INN_2)
    good(client, THIRD, "Клевер, ИНН 7700000023")
    save_card(client, THIRD, contact="Сидоров Сидор", shipping_point="г. Клин, Опытный пр-д, д. 14")
    ok(edit(client, first, name="ООО «Большой Клевер»"))

    def persons(project):
        found = client.get(f"/api/shipping/projects/{project}/addressee-suggestions", params={"customer": "Клевер"}).json()["suggestions"]
        return {row["customer"] for row in found}, {row["project"] for row in found if row["source"] == "project"}

    assert persons(PROJECT) == ({"ООО «Большой Клевер»"}, {OTHER})
    assert persons("999К.1") == ({"ООО «Клевер»"}, {THIRD})
    assert client.get(f"{URL}/of-project", params={"project": PROJECT, "name": "Клевер"}).json()["customer"]["id"] == first["id"]
    save_card(client, note="первое сохранение")  # карточка A к B не уводит
    assert links(sessions) == {PROJECT: first["id"], OTHER: first["id"], THIRD: twin["id"]}


def test_a_customer_that_receives_projects_gets_what_is_written_on_them(env):
    """Проект отвязан от A (сменился его ИНН) и встал к B, чей это ИНН: собрано у B."""
    client, sessions = env
    first = create(client, "ООО «Клевер»", inn=INN)
    good(client, PROJECT, "Клевер, ИНН 7700000016")
    save_card(client, contact=PERSON)
    first = ok(edit(client, first, inn=INN_IP))
    assert loose(client)["Клевер, ИНН 7700000016"]["projects"] == [PROJECT] and links(sessions) == {}
    answer = edit(client, create(client, "АО «Василёк»"), inn=INN)
    assert ok(answer)["projects"] == [PROJECT] and [item["value"] for item in ok(answer)["unsorted"]] == [PERSON]


def test_a_namesake_that_receives_a_project_gets_what_is_written_on_it_too(env):
    """Проект был «подходит нескольким»; первого тёзку переименовали — проект встал ко второму, и собрано у второго."""
    client, sessions = env
    first, twin = create(client, "ООО «Клевер»", inn=INN), create(client, "ООО «Клевер»", inn=INN_2)
    good(client, PROJECT, "Клевер")
    save_card(client, contact=PERSON)
    assert loose(client)["Клевер"]["projects"] == [PROJECT]
    answer = edit(client, first, name="ООО «Лютик»")
    assert notice(answer) == f"К заказчику «ООО «Клевер»» перешли проекты: {PROJECT}" and ok(answer)["unsorted"] == []
    twin = ok(client.get(f"{URL}/{twin['id']}"))
    assert (twin["projects"], [item["value"] for item in twin["unsorted"]]) == ([PROJECT], [PERSON]) and links(sessions) == {PROJECT: twin["id"]}


def test_the_backfill_of_one_customer_run_twice_gives_the_same(env):
    """Счётчики задаются, а не прибавляются, и считают то же, что дозаполнение всего справочника."""
    client, sessions = env
    stock = good(client, PROJECT, "Клевер")
    save_card(client, shipping_point=PLACE, contact=PERSON, phone="+7 900 000-00-01", carrier="СДЭК")
    head(client, ship(client, stock), terms="САМОВЫВОЗ")
    made = ok(from_name(client, "Клевер"))
    before = rows(sessions)
    for only in (True, True, False):
        with sessions() as session:
            backfill(session, NOW, only=session.get(CustomerRow, UUID(made["id"])) if only else None)
            session.commit()
        assert rows(sessions) == before


def test_what_came_from_the_directory_is_not_gathered_again(env):
    """Текст карточки взят из записи заказчика: ни команда, ни дозаполнение не копят его второй раз как «не разобрано»."""
    client, sessions = env
    mine = create(client, NAME)
    good(client)
    mine = ok(client.post(f"{URL}/{mine['id']}/addresses", json={"text": PLACE}))
    save_card(client, address_id=mine["address_records"][0]["id"])
    good(client, OTHER, "Клевер завод")
    assert ok(same_as(client, mine, "Клевер завод"))["unsorted"] == []
    with sessions() as session:
        backfill(session, NOW)
        session.commit()
    assert ok(client.get(f"{URL}/{mine['id']}"))["unsorted"] == []


def test_the_backfill_leaves_a_project_with_its_own_customer(env):
    """В отправке вписан другой заказчик: проект дозаполнение к нему не уводит — как и сохранение."""
    client, sessions = env
    mine = create(client, "Ромашка")
    create(client, "Клевер")
    ship(client, good(client, PROJECT, "Ромашка"), customer="Клевер")
    with sessions() as session:
        backfill(session, NOW)
        session.commit()
    assert links(sessions) == {PROJECT: mine["id"]}


# ------------------------------------------------------------------ «проверен» — только то, что проверяли

@pytest.mark.parametrize("fields,said", [
    ({"name": "ООО «Лютик»"}, "Отметка «проверен» снята, проверьте снова: изменилось название"),
    ({"inn": INN_2}, "ИНН заменён, прежний — 7700000016. КПП 770001001 стёрт: он был у прежнего ИНН. Отметка «проверен» снята, проверьте снова: изменились ИНН, КПП"),
    ({"kpp": "770001002"}, "Отметка «проверен» снята, проверьте снова: изменился КПП"),
    ({"inn": INN_2, "kpp": "770001002"}, "ИНН заменён, прежний — 7700000016. Отметка «проверен» снята, проверьте снова: изменились ИНН, КПП"),
    ({"comment": "Звонить заранее", "default_carrier": "СДЭК"}, None),
    ({"name": NAME, "inn": INN, "kpp": "770001001", "comment": "x"}, None),  # прислано всё, изменён один комментарий
])
def test_the_checked_mark_covers_only_what_was_checked(env, fields, said):
    client, sessions = env
    made = create(client, NAME, inn=INN, kpp="770001001", verified=True)
    answer = edit(client, made, **fields)
    after = ok(answer)
    assert notice(answer) == said
    said = said and "Отметка" in said
    assert (after["verified_at"], after["verified_by"]) == ((None, "") if said else (made["verified_at"], made["verified_by"]))
    assert after["kpp"] == fields.get("kpp", None if "inn" in fields else "770001001")
    (_, details), = events(sessions, "shipping.customer_edited")
    assert (details.get("before_verified_by"), details.get("after_verified_by")) == (("Администратор", "") if said else (None, None))


def test_a_mark_sent_with_the_change_is_put_anew(env):
    client, _ = env
    made = create(client, NAME, inn=INN, verified=True)
    answer = edit(client, made, name="ООО «Лютик»", verified=True)
    after = ok(answer)
    assert after["verified_at"] > made["verified_at"] and notice(answer) is None  # проверено то, что записано теперь
    assert ok(edit(client, after, name=NAME, verified=False))["verified_at"] is None
