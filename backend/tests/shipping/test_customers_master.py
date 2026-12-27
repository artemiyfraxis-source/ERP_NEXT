"""Справочник заказчиков, который ведёт человек (0279): команды API, отказы по-русски, журнал, разбор накопленного,
перебор «команда × действующий / архивный заказчик / чужая запись». Все заказчики выдуманы."""

import re
from dataclasses import replace
from datetime import date, datetime, timedelta
from itertools import count
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.shipping import application, customers_application, customers_backfill
from app.modules.shipping.customers import customer_key
from app.modules.shipping.customers_api import HISTORY_EVENTS
from app.modules.shipping.customers_infrastructure import (
    CustomerAddressRow, CustomerNameRow, CustomerProjectRow, CustomerRow, CustomerUseRow, SqlAlchemyCustomerDirectory,
)
from app.modules.shipping.infrastructure import FinishedGoodRow, ShipmentLineRow, ShipmentRow, SqlAlchemyShippingUnitOfWork
from app.shared.clock import shop_now
from app.shared.http_auth import authenticated_principal
from app.shared.persistence import AuditEventRow, create_schema
from tests.shipping.test_project_ship import ADMIN, MANAGER, STOREKEEPER, _as, _body, _card, _decide, _ship, _stock

NOW = datetime(2026, 12, 25, 10, 0)
INN, INN_2, INN_IP = "7700000016", "7700000023", "500000000100"  # контрольные цифры верны, организаций таких нет
KPP = "770001001"
URL = "/api/shipping/customers"


@pytest.fixture()
def env():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    event.listen(engine, "connect", lambda connection, _record: connection.execute("PRAGMA foreign_keys = ON"))
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    app.state.shipping_uow_factory = lambda: SqlAlchemyShippingUnitOfWork(sessions)
    app.dependency_overrides[authenticated_principal] = lambda: ADMIN
    ticks = count(1)  # у каждой команды своё время: списки идут по порядку записи
    app.dependency_overrides[shop_now] = lambda: NOW + timedelta(seconds=next(ticks))
    yield TestClient(app, raise_server_exceptions=False), sessions
    app.dependency_overrides.pop(authenticated_principal, None)
    app.dependency_overrides.pop(shop_now, None)
    del app.state.shipping_uow_factory
    engine.dispose()


def ok(response):
    assert response.status_code == 200, response.text
    return response.json()["customer"]


def refused(response, status, *words):
    assert response.status_code == status, response.text
    detail = response.json()["detail"]
    assert isinstance(detail, str) and all(word in detail for word in words), detail
    return detail


def create(client, name="ООО «Ромашка»", **fields):
    return ok(client.post(URL, json={"name": name, **fields}))


def edit(client, customer, **fields):
    return client.put(f"{URL}/{customer['id']}", json={"version": customer["version"], **fields})


def address(client, customer, text="г. Тула, ул. Мира, д. 1", **fields):
    return ok(client.post(f"{URL}/{customer['id']}/addresses", json={"text": text, **fields}))


def contact(client, customer, person="Иванов Иван", phone="+7 900 000-00-01", **fields):
    return ok(client.post(f"{URL}/{customer['id']}/contacts", json={"person": person, "phone": phone, **fields}))


def remember(sessions, customer="ООО «Ромашка»", project="901К.1", *, created=True, **values):
    """Сохранение карточки заказчика; `created` — его сперва завели (карточка сама заказчика не заводит)."""
    with sessions() as session:
        if created:
            SqlAlchemyCustomerDirectory(session).ensure(customer, NOW)
        SqlAlchemyCustomerDirectory(session).remember(project=project, customer=customer, now=NOW, **values)
        session.commit()


def events(sessions, *types):
    with sessions() as session:
        return [(row.event_type, row.details) for row in session.scalars(select(AuditEventRow).order_by(AuditEventRow.occurred_at))
                if row.event_type.startswith("shipping.customer_") and (not types or row.event_type in types)]


def dump(sessions):
    """Всё, что команда могла записать."""
    with sessions() as session:
        return {row_class.__tablename__: sorted(
            repr([getattr(row, column.key) for column in row_class.__table__.columns]) for row in session.scalars(select(row_class)))
            for row_class in (CustomerRow, CustomerNameRow, CustomerAddressRow, CustomerUseRow, AuditEventRow, ShipmentRow)}


# ------------------------------------------------------------------ заказчик

def test_create_and_edit_a_customer_with_requisites(env):
    client, sessions = env
    made = create(client, 'ООО "Ромашка"', inn=" 7700 000016 ", kpp=KPP, comment="Звонить заранее",
                  default_terms="ДОСТАВКА ТК", default_carrier="сдек")
    assert (made["name"], made["inn"], made["kpp"], made["default_carrier"]) == ("ООО «Ромашка»", INN, KPP, "СДЭК")
    assert (made["version"], made["verified_at"], made["archived_at"], made["names"]) == (1, None, None, ["ООО «Ромашка»"])
    assert (made["addresses"], made["address_records"], made["unsorted"], made["sorted"]) == ([], [], [], [])
    changed = ok(edit(client, made, comment="", verified=True))
    assert (changed["version"], changed["comment"], changed["inn"], changed["verified_by"]) == (2, "", INN, "Администратор")
    assert changed["verified_at"] is not None
    changed = ok(edit(client, changed, verified=False))
    assert (changed["verified_at"], changed["verified_by"]) == (None, "")
    created, first, _second = events(sessions)
    assert created == ("shipping.customer_created", {
        "name": "ООО «Ромашка»", "inn": INN, "kpp": KPP, "comment": "Звонить заранее", "default_terms": "ДОСТАВКА ТК", "default_carrier": "СДЭК"})
    assert first[1]["before_comment"] == "Звонить заранее" and first[1]["after_comment"] == ""


@pytest.mark.parametrize("fields,words", [
    ({"name": "  "}, ("название",)), ({"name": None}, ("название",)), ({"name": "«»"}, ("название",)),
    ({"name": "Самовывоз"}, ("Самовывоз",)), ({"name": "ООО Ромашка ИНН 7700000016"}, ("ИНН", "своём поле")),
    ({"inn": "77000000"}, ("10 цифр",)), ({"inn": "770000001A"}, ("10 цифр",)), ({"inn": "7700000017"}, ("контрольные",)),
    ({"inn": "5040191181"}, ("наш собственный",)),
    ({"kpp": KPP}, ("ИНН из 10 цифр",)), ({"inn": INN_IP, "kpp": KPP}, ("ИНН из 10 цифр",)), ({"inn": INN, "kpp": "77"}, ("9 знаков",)),
    ({"default_carrier": "Голубиная почта"}, ("нет в списке",)), ({"default_carrier": "Самовывоз"}, ("Самовывоз",)),
    ({"default_terms": "САМОВЫВОЗ", "default_carrier": "СДЭК"}, ("самовывозе",)),
])
def test_bad_customer_fields_are_refused_in_russian_and_write_nothing(env, fields, words):
    client, sessions = env
    before = dump(sessions)
    refused(client.post(URL, json={"name": "ООО «Ромашка»", **fields}), 422, *words)
    assert dump(sessions) == before
    made = create(client, "АО «Василёк»")
    before = dump(sessions)
    refused(edit(client, made, **fields), 422, *words)
    assert dump(sessions) == before


def test_requisites_depend_on_each_other_on_edit_too(env):
    client, _ = env
    made = create(client, inn=INN, kpp=KPP)
    refused(edit(client, made, inn=None, kpp=KPP), 422, "КПП")  # КПП остался бы без ИНН организации
    refused(edit(client, made, inn=INN_IP, kpp=KPP), 422, "КПП")
    for inn in (None, INN_IP, INN_2):  # другой ИНН — другая организация: её КПП прежним не был
        answer = edit(client, made, inn=inn)
        assert ok(answer)["kpp"] is None and answer.json()["notice"] == f"КПП {KPP} стёрт: он был у прежнего ИНН"
        made = ok(edit(client, ok(answer), inn=INN, kpp=KPP))
    carrier = create(client, "АО «Василёк»", default_carrier="СДЭК")
    refused(edit(client, carrier, default_terms="САМОВЫВОЗ"), 422, "самовывозе")


def test_name_and_inn_are_taken_once(env):
    client, _ = env
    made = create(client, inn=INN)
    refused(client.post(URL, json={"name": 'ооо "РОМАШКА"'}), 409, "уже есть", "ООО «Ромашка»")
    refused(client.post(URL, json={"name": "АО «Василёк»", "inn": INN}), 409, INN, "ООО «Ромашка»")
    # Одно название у двух организаций — только когда их различает ИНН у обеих.
    twin = create(client, "ООО «Ромашка»", inn=INN_2)
    refused(edit(client, twin, inn=None), 409, "уже есть")
    refused(edit(client, twin, inn=INN), 409, INN)
    ok(client.post(f"{URL}/{made['id']}/archive", json={"version": 1}))
    refused(client.post(URL, json={"name": "Ромашка"}), 409, "уже есть")  # второй — действующий
    assert ok(edit(client, twin, inn=INN))["inn"] == INN  # архивный не держит ни названия, ни ИНН
    refused(client.post(f"{URL}/{made['id']}/restore", json={"version": 2}), 409, INN)


def test_a_renamed_customer_keeps_the_old_spelling(env):
    """Карточка со старым названием находит переименованного, а не заводит второго."""
    client, sessions = env
    made = create(client)
    changed = ok(edit(client, made, name="ООО «Ромашка Плюс»"))
    assert sorted(changed["names"]) == ["ООО «Ромашка Плюс»", "ООО «Ромашка»"]
    remember(sessions, "ООО «Ромашка»", contact="Иванов Иван")
    with sessions() as session:
        assert [row.name for row in session.scalars(select(CustomerRow))] == ["ООО «Ромашка Плюс»"]
    assert ok(edit(client, changed, name="ООО «Ромашка»"))["name"] == "ООО «Ромашка»"  # назад — своё же написание


def owner_of(sessions, name="ООО «Ромашка»"):
    """Кого находит карточка с одним названием, без ИНН."""
    with sessions() as session:
        row = SqlAlchemyCustomerDirectory(session).find(name)
        return str(row.id) if row else None


def test_renaming_one_twin_gives_the_bare_name_to_the_other_at_once(env):
    client, sessions = env
    first, second = create(client, inn=INN), create(client, inn=INN_2)
    assert owner_of(sessions) is None
    remember(sessions, "ООО «Ромашка»", project="905К.1", contact="Петров Пётр")  # ничьё: ни связи, ни нового заказчика
    assert len(client.get(URL).json()["customers"]) == 2
    second = ok(edit(client, second, name="ООО «Лютик»"))
    assert owner_of(sessions) == first["id"] and "ООО «Ромашка»" in second["names"]
    remember(sessions, "ООО «Ромашка»", project="905К.1", contact="Петров Пётр")
    assert ok(client.get(f"{URL}/{first['id']}"))["projects"] == ["905К.1"]


def test_archiving_a_namesake_returns_the_former_spelling_to_the_renamed_customer(env):
    client, sessions = env
    renamed = ok(edit(client, create(client, inn=INN), name="ООО «Лютик»"))
    assert owner_of(sessions) == renamed["id"]
    namesake = create(client, inn=INN_2)
    assert owner_of(sessions) == namesake["id"]  # так сейчас называют его
    ok(client.post(f"{URL}/{namesake['id']}/archive", json={"version": 1}))
    assert owner_of(sessions) == renamed["id"]  # никогда не архивного


def test_a_former_spelling_does_not_block_a_new_customer(env):
    client, sessions = env
    former = ok(edit(client, create(client), name="ООО «Лютик»"))
    answer = client.post(URL, json={"name": "Ромашка"})
    fresh = ok(answer)
    assert answer.json()["notice"] == "Так раньше назывался заказчик «ООО «Лютик»»: проверьте, что это не он"
    assert owner_of(sessions) == fresh["id"]
    refused(edit(client, former, name="Ромашка"), 409, "уже есть")  # нынешнее название занято
    assert client.post(URL, json={"name": "АО «Василёк»"}).json()["notice"] is None
    fresh = ok(edit(client, fresh, name="ООО «Клевер»"))
    renamed = edit(client, former, name="Ромашка")
    assert "ООО «Клевер»" in renamed.json()["notice"] and owner_of(sessions) == ok(renamed)["id"]


def brute_owner(client, name="ООО «Ромашка»"):
    """Модель без базы: по ответу API — кто действует, как называется, есть ли ИНН и какие написания были."""
    live = [row for row in client.get(URL, params={"archived": True}).json()["customers"] if row["archived_at"] is None]
    key = customer_key(name)
    now = {row["id"]: row["inn"] for row in live if customer_key(row["name"]) == key}
    ever = {row["id"] for row in live if key in {customer_key(spelling) for spelling in row["names"]}}
    assert set(now) <= ever  # нынешнее название — тоже среди написаний
    for deciding in ({row for row, inn in now.items() if inn is None}, set(now), ever):
        if deciding:
            return deciding.pop() if len(deciding) == 1 else None
    return None


def _by_cards(client, sessions):
    """Только сохранения карточек: «Мега» без ИНН, затем одно короткое слово с ИНН — другой заказчик."""
    remember(sessions, "ООО «Ромашка»", project="901К.1")
    remember(sessions, "Ромашка, ИНН 7700000016", project="902К.1")
    rows = client.get(URL).json()["customers"]
    assert sorted(str(row["inn"]) for row in rows) == [INN, "None"]
    return rows


CLAIMS = {
    "one": lambda client, _: [create(client, inn=INN)],
    "one_without_inn": lambda client, _: [create(client)],
    "twins": lambda client, _: [create(client, inn=INN), create(client, inn=INN_2)],
    "without_inn_beside_inn": _by_cards,
    "renamed": lambda client, _: [ok(edit(client, create(client, inn=INN), name="ООО «Лютик»"))],
    "renamed_and_namesake": lambda client, _: [ok(edit(client, create(client, inn=INN), name="ООО «Лютик»")), create(client)],
}
NAME_COMMANDS = {
    "create": lambda client, row: client.post(URL, json={"name": "ООО «Ромашка»", "inn": INN_IP}),
    "create_without_inn": lambda client, row: client.post(URL, json={"name": "ООО «Ромашка»"}),
    "rename_away": lambda client, row: edit(client, row, name="АО «Василёк»"),
    "rename_back": lambda client, row: edit(client, row, name="Ромашка"),
    "inn_set": lambda client, row: edit(client, row, inn=INN_IP),
    "inn_cleared": lambda client, row: edit(client, row, inn=None),
    "archive": lambda client, row: client.post(f"{URL}/{row['id']}/archive", json={"version": row["version"]}),
    "restore": lambda client, row: client.post(f"{URL}/{row['id']}/restore", json={"version": row["version"]}),
}


@pytest.mark.parametrize("claims", CLAIMS)
@pytest.mark.parametrize("second", NAME_COMMANDS)
@pytest.mark.parametrize("first", NAME_COMMANDS)
def test_the_owner_of_a_name_is_what_the_model_says_after_any_two_commands(env, claims, first, second):
    client, sessions = env
    queued = {"950К.1": "Ромашка", "951К.1": "ООО «Ромашка», ИНН 7700000016", "952К.1": "Ромашка, ИНН 500000000100"}
    with sessions() as session:  # проекты из расчёта: связи с заказчиком у них нет
        session.add_all([FinishedGoodRow(id=uuid4(), version=1, project=project, item_index="КБ1", customer=name, article="", name="Жгут",
                                         ordered=1, unit="шт", accepted=0, shipped=0, note="") for project, name in queued.items()])
        session.commit()
    rows = CLAIMS[claims](client, sessions)
    assert owner_of(sessions) == brute_owner(client)
    for name in (first, second):
        for row in rows:
            row = ok(client.get(f"{URL}/{row['id']}"))
            assert NAME_COMMANDS[name](client, row).status_code in (200, 409)  # отказ ничего не меняет — модель та же
            assert owner_of(sessions) == brute_owner(client), (name, row["name"])
            stand = {project for customer in client.get(URL).json()["customers"] for project in customer["projects"]} | {
                project for loose in client.get(f"{URL}/names-without-customer").json()["names"] for project in loose["projects"]}
            assert stand >= set(queued), (name, row["name"])  # ни один проект не «нигде»


def test_cards_alone_link_a_bare_name_as_before(env):
    """Заведены «ООО Мега» без ИНН и «Мега, ИНН …»: следующая «ООО Мега» снова привязывается к первому и копит у него —
    как до 0279."""
    client, sessions = env
    remember(sessions, "ООО Мега", project="901К.1", contact="Иванов Иван")
    remember(sessions, "Мега, ИНН 7700000016", project="902К.1", contact="Петров Пётр")
    remember(sessions, "ООО Мега", project="903К.1", contact="Иванов Иван")
    first, second = sorted(client.get(URL).json()["customers"], key=lambda row: row["inn"] or "")
    assert (first["inn"], first["projects"], first["contacts"][0]["uses"]) == (None, ["901К.1", "903К.1"], 2)
    assert (second["inn"], second["projects"], second["contacts"][0]["uses"]) == (INN, ["902К.1"], 1)


def test_an_archived_customers_inn_is_not_given_to_another(env):
    client, sessions = env
    archived, other = create(client, inn=INN), create(client, "АО «Василёк»")
    ok(client.post(f"{URL}/{archived['id']}/archive", json={"version": 1}))
    remember(sessions, "АО «Василёк», ИНН 7700000016", contact="Иванов Иван")
    after = ok(client.get(f"{URL}/{other['id']}"))
    assert (after["inn"], after["version"], after["projects"], after["contacts"][0]["uses"]) == (None, 1, ["901К.1"], 1)
    assert ok(client.post(f"{URL}/{archived['id']}/restore", json={"version": 2}))["inn"] == INN


def links(sessions):
    with sessions() as session:
        return {row.project_key: str(row.customer_id) for row in session.scalars(select(CustomerProjectRow))}


def gathered_rows(sessions):
    rows = dump(sessions)
    return rows["shipping_customers"], rows["shipping_customer_names"], rows["shipping_customer_uses"], links(sessions)


def test_saving_a_card_does_not_undo_the_archive(env):
    """Архивного заказчика называет ГП проекта: карточка сохраняется, заказчиков столько же, ничего не привязано и не
    накоплено; вернули из архива — следующее сохранение снова пишет ему."""
    client, sessions = env
    made = create(client, "Заказчик")
    ok(client.post(f"{URL}/{made['id']}/archive", json={"version": 1}))
    before = gathered_rows(sessions)
    _stock(client)  # регистрация ГП проекта с этим заказчиком
    card = _card(client, shipping_point="г. Тула, ул. Мира, д. 1", contact="Иванов Иван")
    assert card["shipping_point"] == "г. Тула, ул. Мира, д. 1"
    assert gathered_rows(sessions) == before and links(sessions) == {}
    answer = client.post(f"{URL}/{made['id']}/restore", json={"version": 2})
    restored = ok(answer)  # вернули — проект стоит у него сразу, и то, что вписали без него, ждёт разбора
    assert (restored["projects"], links(sessions)) == ([card["project"]], {card["project"]: made["id"]})
    assert {item["value"] for item in restored["unsorted"]} == {"г. Тула, ул. Мира, д. 1", "Иванов Иван", "Курьер (наш)"}
    assert answer.json()["notice"] == "По названию или ИНН отнесено проектов: 1"
    saved = client.put("/api/shipping/project-addressee", json={
        "project": card["project"], "version": card["version"], "contact": "Петров Пётр"})
    assert saved.status_code == 200, saved.text
    (row,) = client.get(URL).json()["customers"]
    assert (row["id"], row["projects"]) == (made["id"], [card["project"]])
    assert [item["value"] for item in row["contacts"]] == ["Петров Пётр", "Иванов Иван"]


@pytest.mark.parametrize("fields,text", [
    ({}, "ООО Ромашка"), ({"inn": INN}, "ООО Ромашка"),
    ({"inn": INN}, "АО Василёк, ИНН 7700000016"),  # тот же ИНН — тот же заказчик, он в архиве
    ({}, "ООО Ромашка, ИНН 7700000016"),  # ИНН у архивного не был известен
    ({"inn": INN}, "ООО Ромашка, ИНН 7700000023"),  # другая организация с тем же названием
    ({"inn": INN}, "АО Василёк"),  # такого не знает никто
])
def test_a_writer_creates_nobody(env, fields, text):
    client, sessions = env
    made = create(client, **fields)
    ok(client.post(f"{URL}/{made['id']}/archive", json={"version": 1}))
    before = gathered_rows(sessions)
    remember(sessions, text, contact="Иванов Иван", created=False)
    assert gathered_rows(sessions) == before


def test_a_namesake_that_took_the_name_blocks_only_the_return(env):
    client, _ = env
    made = create(client)
    ok(client.post(f"{URL}/{made['id']}/archive", json={"version": 1}))
    refused(client.post(URL, json={"name": "Ромашка"}), 409, "архиве", "верните")
    other = ok(edit(client, create(client, "АО «Василёк»"), name="Ромашка"))  # переименовать архивный не мешает
    refused(client.post(f"{URL}/{made['id']}/restore", json={"version": 2}), 409, "уже есть")
    other = ok(edit(client, other, inn=INN))
    ok(client.post(f"{URL}/{other['id']}/archive", json={"version": other["version"]}))
    ok(client.post(f"{URL}/{made['id']}/restore", json={"version": 2}))


def test_archive_hides_the_customer_and_restore_brings_it_back(env):
    client, sessions = env
    made = create(client)
    archived = ok(client.post(f"{URL}/{made['id']}/archive", json={"version": 1}))
    assert archived["archived_at"] and archived["version"] == 2
    assert client.get(URL).json()["customers"] == []
    assert [row["id"] for row in client.get(URL, params={"archived": True}).json()["customers"]] == [made["id"]]
    refused(client.post(URL, json={"name": "Ромашка"}), 409, "архиве", "верните")
    refused(client.post(f"{URL}/{made['id']}/archive", json={"version": 2}), 409, "уже в архиве")
    assert ok(client.post(f"{URL}/{made['id']}/restore", json={"version": 2}))["archived_at"] is None
    refused(client.post(f"{URL}/{made['id']}/restore", json={"version": 3}), 409, "не в архиве")


def test_stale_version_is_refused(env):
    client, sessions = env
    made = create(client)
    ok(edit(client, made, comment="первый"))
    before = dump(sessions)
    refused(edit(client, made, comment="второй"), 409, "изменился")
    refused(client.post(f"{URL}/{made['id']}/archive", json={"version": 1}), 409, "изменился")
    assert dump(sessions) == before


def test_an_unchanged_save_writes_nothing(env):
    client, sessions = env
    made = create(client, inn=INN, kpp=KPP, comment="к", default_carrier="СДЭК", verified=True)
    made = address(client, made, consignee="ООО «Ромашка»", main=True)
    made = contact(client, made, address_id=made["address_records"][0]["id"], main=True)
    before = dump(sessions)
    kept = {key: made[key] for key in ("name", "inn", "kpp", "comment", "default_terms", "default_carrier")}
    assert ok(edit(client, made, **kept, verified=True)) == made
    place, person = made["address_records"][0], made["contact_records"][0]
    base = f"{URL}/{made['id']}"
    assert ok(client.put(f"{base}/addresses/{place['id']}", json={
        "version": place["version"], "text": place["text"], "consignee": place["consignee"], "comment": ""})) == made
    assert ok(client.put(f"{base}/contacts/{person['id']}", json={
        "version": person["version"], "person": person["person"], "phone": person["phone"], "address_id": person["address_id"]})) == made
    assert ok(client.post(f"{base}/addresses/{place['id']}/main", json={"version": place["version"]})) == made
    assert dump(sessions) == before


def test_junk_gathered_before_does_not_block_the_other_fields(env):
    """ИНН с ошибкой записан раньше: комментарий править можно, а новый ИНН проверяется."""
    client, sessions = env
    with sessions() as session:
        session.add(CustomerRow(id=uuid4(), inn="7700000017", name_key="ромашка", name="Ромашка", created_at=NOW, updated_at=NOW))
        session.commit()
    (customer,) = client.get(URL).json()["customers"]
    customer = ok(edit(client, customer, name=customer["name"], inn=customer["inn"], comment="Проверить ИНН"))
    refused(edit(client, customer, inn="7700000018"), 422, "контрольные")
    assert ok(edit(client, customer, inn=INN))["inn"] == INN


# ------------------------------------------------------------------ адреса и получатели

def test_addresses_and_recipients(env):
    client, sessions = env
    made = create(client)
    made = address(client, made, "г Тула ,ул Мира д 1", consignee='ООО "Склад"', comment="Въезд со двора", main=True)
    place = made["address_records"][0]
    assert (place["text"], place["consignee"], place["main"]) == ("г. Тула, ул. Мира д. 1", "ООО «Склад»", True)
    refused(client.post(f"{URL}/{made['id']}/addresses", json={"text": "г. Тула, ул. Мира д. 1"}), 409, "уже есть")
    made = address(client, made, "г. Тула, ул. Садовая, д. 2", main=True)
    assert [(item["main"], item["version"]) for item in made["address_records"]] == [(True, 1), (False, 1)]  # основной уже есть
    made = ok(client.post(f"{URL}/{made['id']}/addresses/{made['address_records'][1]['id']}/main", json={"version": 1}))
    assert [(item["main"], item["version"]) for item in made["address_records"]] == [(False, 2), (True, 2)]  # сменила команда
    made = contact(client, made, "иванов иван", "8 900 000 00 01", address_id=place["id"])
    person = made["contact_records"][0]
    assert (person["person"], person["phone"], person["address_id"]) == ("Иванов Иван", "+7 900 000-00-01", place["id"])
    refused(client.post(f"{URL}/{made['id']}/contacts", json={"person": "Иванов Иван", "phone": "9000000001"}), 409, "уже есть")
    made = contact(client, made, "Иванов Иван", "+7 900 000-00-02")  # другой телефон — другой получатель
    second = made["contact_records"][1]
    refused(client.put(f"{URL}/{made['id']}/contacts/{second['id']}", json={"version": 1, "phone": "+7 900 000-00-01"}), 409, "уже есть")
    refused(client.post(f"{URL}/{made['id']}/addresses/{place['id']}/archive", json={"version": 2}), 409, "получатели", "Иванов Иван")
    ok(client.put(f"{URL}/{made['id']}/contacts/{person['id']}", json={"version": 1, "address_id": None}))
    made = ok(client.post(f"{URL}/{made['id']}/addresses/{place['id']}/archive", json={"version": 2}))
    refused(client.put(f"{URL}/{made['id']}/contacts/{second['id']}", json={"version": 1, "address_id": place["id"]}), 409, "архиве")
    names = [name for name, _ in events(sessions)]
    assert names.count("shipping.customer_address_added") == 2 and "shipping.customer_contact_edited" in names


@pytest.mark.parametrize("path,body,words", [
    ("addresses", {"text": " "}, ("адрес",)), ("addresses", {}, ("адрес",)), ("addresses", {"text": "—"}, ("адрес",)),
    ("addresses", {"text": "самовывоз"}, ("Самовывоз",)), ("addresses", {"text": "сами заберут в пятницу"}, ("Самовывоз",)),
    ("contacts", {"person": ""}, ("получателя",)), ("contacts", {"phone": "+7 900 000-00-01"}, ("получателя",)),
    ("contacts", {"person": "Самовывоз"}, ("Самовывоз",)), ("contacts", {"person": "Иванов", "phone": "позвонить"}, ("Телефон",)),
])
def test_bad_records_are_refused_in_russian(env, path, body, words):
    client, sessions = env
    made = create(client)
    before = dump(sessions)
    refused(client.post(f"{URL}/{made['id']}/{path}", json=body), 422, *words)
    assert dump(sessions) == before


def test_an_archived_record_leaves_its_key_and_main_free(env):
    client, _ = env
    made = address(client, create(client), main=True)
    first = made["address_records"][0]
    base = f"{URL}/{made['id']}/addresses"
    made = ok(client.post(f"{base}/{first['id']}/archive", json={"version": 1}))
    assert (made["address_records"][0]["main"], made["address_records"][0]["version"]) == (False, 2)
    refused(client.post(f"{base}/{first['id']}/main", json={"version": 2}), 409, "архиве")
    refused(client.put(f"{base}/{first['id']}", json={"version": 2, "comment": "x"}), 409, "архиве")
    refused(client.post(f"{base}/{first['id']}/archive", json={"version": 2}), 409, "уже в архиве")
    made = address(client, made)  # тот же адрес заведён снова
    refused(client.post(f"{base}/{first['id']}/restore", json={"version": 2}), 409, "уже есть")
    second = made["address_records"][1]
    ok(client.post(f"{base}/{second['id']}/archive", json={"version": 1}))
    assert ok(client.post(f"{base}/{first['id']}/restore", json={"version": 2}))["address_records"][0]["archived_at"] is None


@pytest.mark.parametrize("path,group,fields,word", [
    ("addresses", "address_records", [{"text": f"г. Тула, ул. Мира, д. {number}"} for number in (1, 2, 3)], "адрес"),
    ("contacts", "contact_records", [{"person": person} for person in ("Иванов Иван", "Петров Пётр", "Сидоров Сидор")], "получатель")])
def test_the_main_record_leaves_an_heir_or_says_there_is_none(env, path, group, fields, word):
    client, sessions = env
    customer, base = create(client), None
    for number, sent in enumerate(fields):
        customer = ok(client.post(f"{URL}/{customer['id']}/{path}", json={**sent, "main": number == 0}))
    base = f"{URL}/{customer['id']}/{path}"

    def step(index, action):
        nonlocal customer
        record = customer[group][index]
        answer = client.post(f"{base}/{record['id']}/{action}", json={"version": record["version"]})
        customer = ok(answer)
        return answer.json()["notice"], [row["main"] for row in customer[group]]

    other, more = ("другой", "других адресов нет") if word == "адрес" else ("другого", "других получателей нет")
    said, mains = step(0, "archive")  # осталось двое: основного выбирает человек
    assert mains == [False] * 3 and said.startswith(f"Основной {word} убран в архив: отметьте основным {other}")
    assert step(0, "restore") == (f"Основной {word} не отмечен", [False] * 3)
    step(0, "main")
    assert step(2, "archive") == (None, [True, False, False])  # не основной — говорить не о чем
    said, mains = step(0, "archive")  # остался один: он и основной
    label = fields[1].get("text") or fields[1]["person"]
    assert mains == [False, True, False] and said == f"Основной {word} убран в архив, основным стал «{label}»"
    assert events(sessions, f"shipping.customer_{'address' if word == 'адрес' else 'contact'}_archived")[-1][1]["main"] == label
    assert step(0, "restore") == (None, [False, True, False])  # основной есть
    step(0, "archive")
    said, mains = step(1, "archive")
    assert mains == [False] * 3 and said == f"Основной {word} убран в архив, {more}"


def test_a_recipient_returns_only_after_its_address(env):
    client, _ = env
    made = address(client, create(client))
    place = made["address_records"][0]
    made = contact(client, made, address_id=place["id"])
    person, base = made["contact_records"][0], f"{URL}/{made['id']}"
    ok(client.post(f"{base}/contacts/{person['id']}/archive", json={"version": 1}))
    ok(client.post(f"{base}/addresses/{place['id']}/archive", json={"version": 1}))
    refused(client.post(f"{base}/contacts/{person['id']}/restore", json={"version": 2}), 409, "верните адрес")
    ok(client.post(f"{base}/addresses/{place['id']}/restore", json={"version": 2}))
    ok(client.post(f"{base}/contacts/{person['id']}/restore", json={"version": 2}))


# ------------------------------------------------------------------ «не разобрано»

def value(customer, kind, group="unsorted"):
    return next(item for item in customer[group] if item["kind"] == kind)


def sort(client, customer, item, action, **body):
    return client.post(f"{URL}/{customer['id']}/values/{item['id']}/{action}", json={"version": item["version"], **body})


@pytest.fixture()
def gathered(env):
    """Заказчик, накопивший адрес, получателя и ТК из карточек."""
    client, sessions = env
    remember(sessions, address="г. Тула, ул. Мира, д. 1", contact="Иванов Иван", phone="+7 900 000-00-01", carrier="сдек")
    (customer,) = client.get(URL).json()["customers"]
    return client, sessions, customer


def test_an_old_value_becomes_a_record_and_can_be_put_back(gathered):
    client, sessions, customer = gathered
    assert len(customer["unsorted"]) == 3 and customer["address_records"] == customer["contact_records"] == []
    old = {key: customer[key] for key in ("addresses", "contacts", "carriers")}
    for kind, records in (("address", "address_records"), ("contact", "contact_records")):
        customer = ok(sort(client, customer, value(customer, kind), "add"))
        (record,) = customer[records]
        done = value(customer, kind, "sorted")
        assert (done["decision"], done["record_id"], done["decided_by"]) == ("added", record["id"], "Администратор")
        refused(sort(client, customer, done, "hide"), 409, "уже разобрано")
        customer = ok(sort(client, customer, done, "return"))
        assert customer[records][0]["archived_at"] and value(customer, kind)["decision"] is None
        customer = ok(sort(client, customer, value(customer, kind), "add"))  # снова — та же запись, не вторая
        assert [(item["id"], item["archived_at"]) for item in customer[records]] == [(record["id"], None)]
    customer = ok(sort(client, customer, value(customer, "carrier"), "add"))
    assert customer["default_carrier"] == "СДЭК" and customer["unsorted"] == []
    customer = ok(sort(client, customer, value(customer, "carrier", "sorted"), "return"))
    assert customer["default_carrier"] == ""
    assert {key: customer[key] for key in old} == old  # прежние поля окна те же
    assert [name for name, _ in events(sessions)].count("shipping.customer_value_added") == 5


def test_put_back_keeps_a_record_somebody_already_relies_on(gathered):
    client, _, customer = gathered
    customer = ok(sort(client, customer, value(customer, "address"), "add"))
    place = customer["address_records"][0]
    customer = ok(client.put(f"{URL}/{customer['id']}/addresses/{place['id']}", json={"version": 1, "comment": "Въезд со двора"}))
    customer = ok(sort(client, customer, value(customer, "address", "sorted"), "return"))
    assert customer["address_records"][0]["archived_at"] is None
    refused(sort(client, customer, value(customer, "address"), "add"), 409, "то же, что")
    customer = ok(sort(client, customer, value(customer, "address"), "same", record_id=place["id"]))
    assert value(customer, "address", "sorted")["decision"] == "same"
    customer = ok(sort(client, customer, value(customer, "address", "sorted"), "return"))
    assert customer["address_records"][0]["archived_at"] is None  # «то же, что» записи не касается


def test_hidden_value_leaves_the_list_and_the_suggestion_until_put_back(gathered):
    client, sessions, customer = gathered
    customer = ok(sort(client, customer, value(customer, "address"), "hide"))
    assert customer["addresses"] == [] and value(customer, "address", "sorted")["decision"] == "hidden"
    # Та же строка снова пришла из карточки: применение посчитано, решение человека осталось.
    remember(sessions, address="г. Тула, ул. Мира, д. 1")
    customer = ok(client.get(f"{URL}/{customer['id']}"))
    assert customer["addresses"] == [] and value(customer, "address", "sorted")["uses"] == 2
    customer = ok(sort(client, customer, value(customer, "address", "sorted"), "return"))
    assert customer["addresses"][0]["uses"] == 2
    refused(sort(client, customer, value(customer, "address"), "return"), 409, "не разобрано")


def test_wrong_ways_to_sort_are_refused(gathered):
    client, sessions, customer = gathered
    made = contact(client, address(client, customer, "г. Тула, ул. Садовая, д. 2"), "Петров Пётр")
    place, person = made["address_records"][0], made["contact_records"][0]
    stale = {**value(made, "address"), "version": 7}
    before = dump(sessions)
    refused(sort(client, made, value(made, "carrier"), "same", record_id=place["id"]), 422, "ТК")
    refused(sort(client, made, value(made, "address"), "same", record_id=person["id"]), 404, "Адрес")  # получатель — не адрес
    refused(sort(client, made, value(made, "address"), "add", contact={"person": "Иванов"}), 422, "другому виду")
    refused(sort(client, made, stale, "hide"), 409, "кто-то другой")
    assert dump(sessions) == before
    ok(client.post(f"{URL}/{made['id']}/addresses/{place['id']}/archive", json={"version": 1}))
    refused(sort(client, made, value(made, "address"), "same", record_id=place["id"]), 409, "архиве")
    ok(edit(client, ok(client.get(f"{URL}/{made['id']}")), default_carrier="Деловые линии"))
    refused(sort(client, made, value(made, "carrier"), "add"), 409, "Деловые линии")


def test_the_customers_own_carrier_is_only_noted(gathered):
    """Накопленная ТК — та же, что уже указана человеком: решение записано, заказчик не тронут; возврат её не снимает."""
    client, _, customer = gathered
    customer = ok(edit(client, customer, default_carrier="СДЭК"))
    after = ok(sort(client, customer, value(customer, "carrier"), "add"))
    assert (after["version"], after["default_carrier"], value(after, "carrier", "sorted")["decision"]) == (customer["version"], "СДЭК", "added")
    after = ok(sort(client, after, value(after, "carrier", "sorted"), "return"))
    assert (after["version"], after["default_carrier"]) == (customer["version"], "СДЭК")


def test_another_carrier_is_refused_with_where_to_act_and_stays_a_suggestion(gathered):
    client, sessions, customer = gathered
    customer = ok(edit(client, customer, default_carrier="Деловые линии"))
    before = dump(sessions)
    refused(sort(client, customer, value(customer, "carrier"), "add"), 409, "ТК по умолчанию уже «Деловые линии»", "в карточке заказчика")
    assert dump(sessions) == before and customer["carriers"][0]["value"] == "сдек"


@pytest.mark.parametrize("later,left", [
    ([], ""), ([{"comment": "Звонить заранее"}], ""),  # другая правка ТК не касается
    ([{"default_carrier": "Деловые линии"}], "Деловые линии"), ([{"default_carrier": "Деловые линии"}, {"default_carrier": "СДЭК"}], "СДЭК"),
])
def test_put_back_clears_only_the_carrier_nobody_changed_since(gathered, later, left):
    client, _, customer = gathered
    customer = ok(sort(client, customer, value(customer, "carrier"), "add"))
    assert customer["default_carrier"] == "СДЭК"
    for fields in later:
        customer = ok(edit(client, customer, **fields))
    customer = ok(sort(client, customer, value(customer, "carrier", "sorted"), "return"))
    assert customer["default_carrier"] == left


@pytest.mark.parametrize("order", [("сдек", "cdek"), ("cdek", "сдек")])
def test_the_carrier_stays_while_another_decision_stands_on_it(env, order):
    client, sessions = env
    for spelling in ("сдек", "cdek"):
        remember(sessions, carrier=spelling)
    (customer,) = client.get(URL).json()["customers"]

    def spelled(text, group):
        return next(item for item in customer[group] if item["value"] == text)

    for spelling in ("сдек", "cdek"):  # первое ставит ТК, второе отмечено как та же
        customer = ok(sort(client, customer, spelled(spelling, "unsorted"), "add"))
    customer = ok(sort(client, customer, spelled(order[0], "sorted"), "return"))
    assert customer["default_carrier"] == "СДЭК"
    customer = ok(sort(client, customer, spelled(order[1], "sorted"), "return"))
    assert customer["default_carrier"] == ""


@pytest.mark.parametrize("kind,group,new", [
    ("address", "address_records", {"text": "г. Тула, ул. Садовая, д. 2"}), ("contact", "contact_records", {"person": "Петров Пётр"})])
def test_adding_never_moves_the_main_flag(gathered, kind, group, new):
    client, _, customer = gathered
    path = {"address": "addresses", "contact": "contacts"}[kind]
    customer = ok(client.post(f"{URL}/{customer['id']}/{path}", json={**new, "main": True}))
    main = customer[group][0]
    assert main["main"]
    customer = ok(sort(client, customer, value(customer, kind), "add", **{kind: {"main": True}}))
    assert customer[group][0] == main and not customer[group][1]["main"]
    customer = ok(sort(client, customer, value(customer, kind, "sorted"), "return"))
    assert customer[group][0] == main and customer[group][1]["archived_at"]  # возвращать основному нечего


@pytest.mark.parametrize("kind,group", [("address", "address_records"), ("contact", "contact_records")])
def test_adding_again_with_main_brings_back_the_same_record(gathered, kind, group):
    client, _, customer = gathered
    for _ in range(3):
        customer = ok(sort(client, customer, value(customer, kind), "add", **{kind: {"main": True}}))
        (record,) = customer[group]
        assert record["main"] and record["archived_at"] is None  # основного не было — стал им
        customer = ok(sort(client, customer, value(customer, kind, "sorted"), "return"))
        (record,) = customer[group]
        assert record["archived_at"] and not record["main"]


def test_corrections_for_both_kinds_at_once_are_refused(gathered):
    client, sessions, customer = gathered
    before = dump(sessions)
    refused(sort(client, customer, value(customer, "address"), "add", address={"comment": "x"}, contact={"phone": "+7 900 000-00-05"}),
            422, "либо к адресу, либо к получателю")
    assert dump(sessions) == before


def test_pickup_is_hidden_not_added_and_a_typo_is_fixed_while_adding(env):
    client, sessions = env
    remember(sessions, contact="Иванов Иван", phone="уточнить")
    with sessions() as session:  # накопленное до того, как самовывоз перестал копиться
        owner = session.scalar(select(CustomerRow.id))
        for kind in ("address", "carrier"):
            session.add(CustomerUseRow(id=uuid4(), customer_id=owner, kind=kind, key="самовывоз", value="Самовывоз", uses=1, last_used_at=NOW))
        session.commit()
    (customer,) = client.get(URL).json()["customers"]
    for kind in ("address", "carrier"):
        refused(sort(client, customer, value(customer, kind), "add"), 422, "Самовывоз")
    refused(sort(client, customer, value(customer, "contact"), "add"), 422, "Телефон")
    customer = ok(sort(client, customer, value(customer, "contact"), "add", contact={"phone": "+7 900 000-00-05", "main": True}))
    assert (customer["contact_records"][0]["phone"], customer["contact_records"][0]["main"]) == ("+7 900 000-00-05", True)


def test_backfill_keeps_the_decisions_and_the_records(gathered):
    client, sessions, customer = gathered
    good = _stock(client)  # накопление «ООО «Ромашка»» есть, у проекта ГП — свой заказчик
    customer = ok(sort(client, customer, value(customer, "address"), "add"))
    customer = ok(sort(client, customer, value(customer, "carrier"), "hide"))
    with sessions() as session:
        customers_backfill.backfill(session, NOW)
        session.commit()
    after = ok(client.get(f"{URL}/{customer['id']}"))
    assert good["customer"] == "Заказчик"
    assert (after["sorted"], after["address_records"], after["version"]) == (customer["sorted"], customer["address_records"], customer["version"])


# ------------------------------------------------------------------ прежнее окно, права, отправки

def test_the_present_window_gets_the_same_answer(env):
    client, sessions = env
    remember(sessions, address="г. Тула, ул. Мира, д. 1", contact="Иванов Иван", phone="+7 900 000-00-01", carrier="СДЭК", upd_type="PAPER")
    remember(sessions, address="г. Тула, ул. Садовая, д. 2")
    remember(sessions, address="г. Тула, ул. Садовая, д. 2", project="902К.1")
    (row,) = client.get(URL).json()["customers"]
    stamp = {"last_used_at": NOW.isoformat()}
    old = ("name", "inn", "last_project", "upd_type", "updated_at", "projects", "addresses", "contacts", "carriers")
    assert {key: row[key] for key in old} == {
        "name": "ООО «Ромашка»", "inn": None, "last_project": "902К.1", "upd_type": "PAPER", "updated_at": NOW.isoformat(),
        "projects": ["901К.1", "902К.1"],
        "addresses": [
            {"value": "г. Тула, ул. Садовая, д. 2", "extra": "", "uses": 2, "last_project": "902К.1", **stamp},
            {"value": "г. Тула, ул. Мира, д. 1", "extra": "", "uses": 1, "last_project": "901К.1", **stamp}],
        "contacts": [{"value": "Иванов Иван", "extra": "+7 900 000-00-01", "uses": 1, "last_project": "901К.1", **stamp}],
        "carriers": [{"value": "СДЭК", "extra": "", "uses": 1, "last_project": "901К.1", **stamp}],
    }


def test_customer_written_without_a_name_row_is_still_found(env):
    """Строка мимо справочника названий (старый код, перенос): находится, а не заводится второй раз."""
    client, sessions = env
    with sessions() as session:
        session.add(CustomerRow(id=uuid4(), inn=None, name_key="ромашка", name="Ромашка", created_at=NOW, updated_at=NOW))
        session.commit()
    remember(sessions, "ООО Ромашка", contact="Иванов Иван")
    (row,) = client.get(URL).json()["customers"]
    assert row["contacts"][0]["value"] == "Иванов Иван" and row["version"] == 1
    refused(client.post(URL, json={"name": "Ромашка"}), 409, "уже есть")


def test_editors_of_shipments_write_and_readers_only_read(env):
    client, _ = env
    made = create(client)
    for principal in (MANAGER, STOREKEEPER):
        _as(principal)
        made = ok(edit(client, made, comment=principal.actor.name))
    _as(replace(MANAGER, permissions={"shipping": "view"}))
    assert client.get(URL).status_code == client.get(f"{URL}/{made['id']}").status_code == 200
    assert client.post(URL, json={"name": "ООО «Лютик»"}).status_code == 403
    assert client.post(f"{URL}/{made['id']}/archive", json={"version": made["version"]}).status_code == 403
    _as(replace(MANAGER, permissions={"warehouse": "edit"}))
    assert client.get(URL).status_code == 403


def test_directory_commands_never_touch_a_shipment_or_a_card(env):
    client, sessions = env
    create(client, "Заказчик")
    good = _stock(client)
    card = _card(client, receiver="Заказчик", shipping_point="г. Тула, ул. Мира, д. 1", contact="Иванов Иван")
    version = _decide(client)["version"] or card["version"]
    assert _ship(client, _body([(good, "2")], addressee_version=version)).status_code == 200
    with sessions() as session:
        assert session.query(ShipmentRow).count() == 1
        shipment = session.scalar(select(ShipmentRow))
        assert (shipment.customer_id, shipment.address_id, shipment.contact_id) == (None, None, None)

    def texts():
        """Всё, кроме ссылок на справочник: их разбор ставит, текст и версию — нет."""
        card = client.get("/api/shipping/project-addressees").json()["addressees"][0]
        (sent,) = client.get("/api/shipping/shipments").json()["shipments"]
        return [{key: item for key, item in row.items() if key not in ("customer_id", "address_id", "contact_id")} for row in (card, sent)]

    before = texts()
    (customer,) = client.get(URL).json()["customers"]
    customer = ok(sort(client, customer, value(customer, "address"), "add"))
    customer = ok(edit(client, customer, name="ООО «Лютик»", inn=INN))
    ok(client.post(f"{URL}/{customer['id']}/archive", json={"version": customer["version"]}))
    assert texts() == before


# ------------------------------------------------------------------ отправки и история заказчика

def ship(sessions, number, *projects, customer_id=None, status="Отгружена", shipped_at=None, day=1):
    """Отправка с позицией на каждый проект, записанная прямо в базу."""
    with sessions() as session:
        row = ShipmentRow(
            id=uuid4(), number=number, version=1, created_at=NOW + timedelta(days=day), status=status, customer="Как записали", receiver="",
            shipping_point="", contact="", phone="", carrier="", upd_number="", upd_url="", pl_number="", dn_number="", track_number="",
            manager="", note="", shipped_at=shipped_at, customer_id=UUID(customer_id) if customer_id else None)
        session.add(row)
        session.flush()
        for position, project in enumerate(projects):
            good = session.scalar(select(FinishedGoodRow).where(FinishedGoodRow.project == project)) or FinishedGoodRow(
                id=uuid4(), version=1, project=project, item_index="КБ1", customer="", article="", name="Жгут", ordered=1, unit="шт", accepted=0,
                shipped=0, note="")
            session.add(good)
            session.flush()
            session.add(ShipmentLineRow(id=uuid4(), shipment_id=row.id, finished_good_id=good.id, position=position, project=project,
                                        item_index="КБ1", article="", name="Жгут", requested=1, picked=1, unit="шт"))
        session.commit()


def test_shipments_belong_to_the_written_customer_else_to_the_customer_of_the_project(env):
    client, sessions = env
    remember(sessions, "ООО «Ромашка»", project="901К.1", contact="Иванов Иван")
    remember(sessions, "ООО «Ромашка»", project="902К.1", contact="Иванов Иван")
    remember(sessions, "АО «Василёк»", project="903К.1", contact="Петров Пётр")
    rows = {row["name"]: row for row in client.get(URL).json()["customers"]}
    mine, other = rows["ООО «Ромашка»"], rows["АО «Василёк»"]
    assert (mine["shipments_count"], mine["last_shipped_at"]) == (0, None)
    assert "shipments" not in mine and ok(client.get(f"{URL}/{mine['id']}"))["shipments"] == []
    ship(sessions, "ОТГ-1", "901К.1", "901к.1", "902К.1", shipped_at=date(2026, 12, 3), day=1)  # три позиции — одна отправка
    ship(sessions, "ОТГ-2", "901К.1", customer_id=other["id"], shipped_at=date(2026, 12, 9), day=2)  # записан другой — его и есть
    ship(sessions, "ОТГ-3", "901К.1", status="Отменена", shipped_at=date(2026, 12, 20), day=3)
    ship(sessions, "ОТГ-4", "902К.1", status="Новая", day=4)
    ship(sessions, "ОТГ-5", customer_id=mine["id"], status="Закрыта", shipped_at=date(2026, 12, 1), day=5)  # без позиций, заказчик записан
    ship(sessions, "ОТГ-6", "999К.1", shipped_at=date(2026, 12, 24), day=6)  # проект ничей
    rows = {row["name"]: row for row in client.get(URL).json()["customers"]}
    assert [(row["shipments_count"], row["last_shipped_at"]) for row in (rows["ООО «Ромашка»"], rows["АО «Василёк»"])] == [
        (3, "2026-12-03"), (1, "2026-12-09")]
    card = ok(client.get(f"{URL}/{mine['id']}"))
    assert [(item["number"], item["status"], item["shipped_at"]) for item in card["shipments"]] == [
        ("ОТГ-5", "Закрыта", "2026-12-01"), ("ОТГ-4", "Новая", None), ("ОТГ-1", "Отгружена", "2026-12-03")]
    assert set(card["shipments"][0]) == {"id", "number", "status", "shipped_at", "created_at"}
    assert (card["shipments_count"], card["last_shipped_at"], card["projects"]) == (3, "2026-12-03", ["901К.1", "902К.1"])
    assert [item["number"] for item in ok(client.get(f"{URL}/{other['id']}"))["shipments"]] == ["ОТГ-2"]
    # Ответ команды несёт отправки так же, как карточка.
    assert ok(edit(client, card, comment="x"))["shipments"] == card["shipments"]


def test_a_shipment_of_two_customers_projects_is_seen_at_both(env):
    client, sessions = env
    remember(sessions, "ООО «Ромашка»", project="901К.1", contact="Иванов Иван")
    remember(sessions, "АО «Василёк»", project="903К.1", contact="Петров Пётр")
    ship(sessions, "ОТГ-1", "901К.1", "903К.1", shipped_at=date(2026, 12, 3))  # заказчик не записан
    rows = client.get(URL).json()["customers"]
    assert [(row["shipments_count"], row["last_shipped_at"]) for row in rows] == [(1, "2026-12-03")] * 2
    assert [[item["number"] for item in ok(client.get(f"{URL}/{row['id']}"))["shipments"]] for row in rows] == [["ОТГ-1"]] * 2


def test_the_list_costs_the_same_queries_for_any_number_of_customers(env):
    client, sessions = env
    asked = []
    listener = lambda _c, _cur, statement, *_rest: asked.append(statement)  # noqa: E731

    def queries(path):
        asked.clear()
        assert client.get(path).status_code == 200
        return len(asked)

    remember(sessions, "ООО «Ромашка»", project="901К.1", contact="Иванов Иван")
    ship(sessions, "ОТГ-1", "901К.1", shipped_at=date(2026, 12, 3))
    engine = sessions.kw["bind"]
    event.listen(engine, "before_cursor_execute", listener)
    try:
        one = queries(URL)
        for index in range(12):
            remember(sessions, f"ООО «Заказчик номер {index}»", project=f"91{index}К.1", contact="Иванов Иван")
            ship(sessions, f"ОТГ-1{index}", f"91{index}К.1")
        assert queries(URL) == one == 15  # сколько бы заказчиков, проектов и отправок ни было
        assert queries(f"{URL}/{client.get(URL).json()['customers'][0]['id']}") == 15
    finally:
        event.remove(engine, "before_cursor_execute", listener)


def test_history_is_this_customers_directory_events_newest_first(env, monkeypatch):
    client, sessions = env
    made, other = create(client), create(client, "АО «Василёк»")
    made = ok(edit(client, made, comment="Звонить заранее"))
    address(client, made)
    ok(edit(client, other, comment="Чужое"))
    with sessions() as session:  # событие другого раздела на тот же ключ — не история справочника
        session.add(AuditEventRow(id=uuid4(), aggregate_id=UUID(made["id"]), event_type="shipping.shipment_created", actor_id=uuid4(),
                                  actor_name="Склад", actor_department="", occurred_at=NOW + timedelta(days=1), details={}))
        session.commit()
    before = dump(sessions)
    answer = client.get(f"{URL}/{made['id']}/history").json()
    assert [item["event_type"] for item in answer["events"]] == [
        "shipping.customer_address_added", "shipping.customer_edited", "shipping.customer_created"]
    assert answer["more"] is False and set(answer["events"][0]) == {"id", "event_type", "actor", "occurred_at", "details"}
    assert answer["events"][1]["actor"] == "Администратор" and answer["events"][1]["details"]["after_comment"] == "Звонить заранее"
    monkeypatch.setattr("app.modules.shipping.customers_api.HISTORY_LIMIT", 2)
    short = client.get(f"{URL}/{made['id']}/history").json()
    assert short["events"] == answer["events"][:2] and short["more"] is True
    refused(client.get(f"{URL}/{uuid4()}/history"), 404, "Заказчик не найден")
    assert dump(sessions) == before


def test_history_reads_every_event_the_directory_writes():
    """Новое событие справочника попадает в историю: перечень сверяется с литералами команд."""
    source = "".join(Path(module.__file__).read_text(encoding="utf-8") for module in (customers_application, application))
    assert set(re.findall(r'"(shipping\.customer_\w+)"', source)) == set(HISTORY_EVENTS)


def test_history_needs_the_view_right_of_shipping(env):
    client, _ = env
    path = f"{URL}/{create(client)['id']}/history"
    for permissions, status in (({"shipping": "view"}, 200), ({"shipping_goods": "view"}, 200), ({"operations": "view"}, 403),
                                ({"warehouse": "edit"}, 403), ({}, 403)):
        _as(replace(MANAGER, permissions=permissions))
        assert client.get(path).status_code == status, permissions


# ------------------------------------------------------------------ команда × действующий / архивный / чужая запись

COMMANDS = {  # имя: (метод, путь, тело); {a} адрес, {b} адрес в архиве, {p} получатель, {q} получатель в архиве, {v}/{w} значения
    "edit": ("put", "", {"comment": "x"}),
    "address_add": ("post", "/addresses", {"text": "г. Тула, ул. Новая, д. 9"}),
    "address_edit": ("put", "/addresses/{a}", {"comment": "x"}),
    "address_main": ("post", "/addresses/{a}/main", {}),
    "address_archive": ("post", "/addresses/{a}/archive", {}),
    "address_restore": ("post", "/addresses/{b}/restore", {}),
    "contact_add": ("post", "/contacts", {"person": "Сидоров Сидор"}),
    "contact_edit": ("put", "/contacts/{p}", {"phone": "+7 900 000-00-09"}),
    "contact_main": ("post", "/contacts/{p}/main", {}),
    "contact_archive": ("post", "/contacts/{p}/archive", {}),
    "contact_restore": ("post", "/contacts/{q}/restore", {}),
    "value_add": ("post", "/values/{v}/add", {}),
    "value_same": ("post", "/values/{v}/same", {"record_id": "{a}"}),
    "value_hide": ("post", "/values/{v}/hide", {}),
    "value_return": ("post", "/values/{w}/return", {}),
    "archive": ("post", "/archive", {}),
    "restore": ("post", "/restore", {}),
}
UNVERSIONED = {"address_add", "contact_add"}


def _world(client, sessions, name, project):
    remember(sessions, name, project=project, address="г. Тула, ул. Мира, д. 1", contact="Иванов Иван", phone="+7 900 000-00-01")
    customer = next(row for row in client.get(URL).json()["customers"] if row["name"] == name)
    customer = address(client, customer, "г. Тула, ул. Садовая, д. 2")
    customer = address(client, customer, "г. Тула, ул. Полевая, д. 3")
    customer = contact(client, contact(client, customer, "Петров Пётр", ""), "Кузнецов Кузьма", "")
    base = f"{URL}/{customer['id']}"
    ok(client.post(f"{base}/addresses/{customer['address_records'][1]['id']}/archive", json={"version": 1}))
    ok(client.post(f"{base}/contacts/{customer['contact_records'][1]['id']}/archive", json={"version": 1}))
    customer = ok(sort(client, customer, value(customer, "contact"), "hide"))
    (a, b), (p, q) = customer["address_records"], customer["contact_records"]
    return customer, {"a": a, "b": b, "p": p, "q": q, "v": value(customer, "address"), "w": value(customer, "contact", "sorted")}


def _run_command(client, name, customer, things):
    method, path, body = COMMANDS[name]
    target = next((things[key] for key in "abpqvw" if "{" + key + "}" in path), customer)
    ids = {key: item["id"] for key, item in things.items()}
    body = {key: item.format(**ids) if isinstance(item, str) else item for key, item in body.items()}
    if name not in UNVERSIONED:
        body["version"] = target["version"]
    return client.request(method, f"{URL}/{customer['id']}{path.format(**ids)}", json=body)


@pytest.mark.parametrize("name", COMMANDS)
@pytest.mark.parametrize("state", ["live", "archived", "foreign"])
def test_every_command_in_every_state(env, name, state):
    client, sessions = env
    mine, things = _world(client, sessions, "ООО «Ромашка»", "901К.1")
    other, others = _world(client, sessions, "АО «Василёк»", "902К.1")
    if state == "archived":
        mine = ok(client.post(f"{URL}/{mine['id']}/archive", json={"version": mine["version"]}))
    if state == "foreign":
        if "{" not in COMMANDS[name][1]:
            things, mine = others, {**mine, "id": str(UUID(int=1))}  # команда самого заказчика: такого заказчика нет
        else:
            things = others  # запись другого заказчика под номером этого
    before = dump(sessions)
    response = _run_command(client, name, mine, things)
    if state == "foreign":
        refused(response, 404, "не найден")
    elif state == "archived" and name == "restore" or state == "live" and name != "restore":
        after = ok(response)
        assert dump(sessions) != before and after["id"] == mine["id"]
        assert ok(client.get(f"{URL}/{other['id']}")) == other  # соседа не касается
        return
    else:
        refused(response, 409, "архиве")
    assert dump(sessions) == before


def test_a_foreign_address_is_not_given_to_a_recipient_or_a_value(env):
    client, sessions = env
    mine, things = _world(client, sessions, "ООО «Ромашка»", "901К.1")
    _other, others = _world(client, sessions, "АО «Василёк»", "902К.1")
    before = dump(sessions)
    refused(client.post(f"{URL}/{mine['id']}/contacts", json={"person": "Сидоров", "address_id": others["a"]["id"]}), 404, "Адрес")
    refused(client.put(f"{URL}/{mine['id']}/contacts/{things['p']['id']}", json={"version": 1, "address_id": others["a"]["id"]}), 404, "Адрес")
    refused(sort(client, mine, things["v"], "same", record_id=others["a"]["id"]), 404, "Адрес")
    assert dump(sessions) == before
