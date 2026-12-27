"""Каждое название без заказчика решается в своей строке — «это он», «завести», «не заказчик» — и решение можно отменить; похожего
заказчика называют до того, как заведут второго. Все заказчики выдуманы."""

from dataclasses import replace
from uuid import UUID

import pytest

from app.modules.shipping.customers import Likeness
from app.modules.shipping.customers_backfill import backfill
from app.modules.shipping.customers_infrastructure import (
    CustomerNameRow, CustomerProjectRow, CustomerRow, CustomerUseRow, DismissedNameRow, SqlAlchemyCustomerDirectory,
)
from app.modules.shipping.infrastructure import ItemAddresseeRow, ProjectAddresseeRow, ShipmentRow
from app.shared.persistence import AuditEventRow
from tests.shipping.test_customers_master import INN, INN_2, INN_IP, NOW, URL, create, edit, env, events, links, ok, refused  # noqa: F401
from tests.shipping.test_customers_names import (
    NAME, OTHER, PERSON, PLACE, PROJECT, THIRD, from_name, good, head, loose, notice, rows, same_as, save_card, ship,
    write_customer,
)
from tests.shipping.test_customers_places import dismiss, take_back
from tests.shipping.test_project_ship import MANAGER, _as

LIST = f"{URL}/names-without-customer"
CARDS = (ProjectAddresseeRow, ShipmentRow)


def card(client, customer):
    return ok(client.get(f"{URL}/{customer['id']}"))


def archive(client, customer):
    return ok(client.post(f"{URL}/{customer['id']}/archive", json={"version": card(client, customer)["version"]}))


def dismissed(client):
    return client.get(LIST).json()["dismissed"]


def undo_of(answer):
    assert answer.status_code == 200, answer.text
    return {key: value for key, value in answer.json()["undo"].items() if value is not None}


# ------------------------------------------------------------------ похожие названия

@pytest.mark.parametrize("one,other", [
    ("ООО \"Байтэрг\"", "ООО «Байтерг»"),  # э и е
    ("Ромашка", "ООО «Ромашко»"), ("Ромашка", "АО «Ромшка»"), ("Ромашка", "Рмоашка"),  # одна буква
    ("Гвоздика Связь", "Гвоздика-Свзяь"), ("Электроприбор", "Электорприборы"),  # две
    ("Клевер завод", "ООО «Клевер Системс»"),  # общее слово
    ("ОАО «Лютик»", "Акционерное общество «Лютик»"), ("ООО «Лютик»", "Общество с ограниченной ответственностью «Лютик»"),
    ("ИП Ландышев П. П.", "Ландышев"), ("Ромашка Сервис", "Ромошка Групп"),
])
def test_a_near_spelling_is_similar_both_ways(one, other):
    assert Likeness({1: [other], 2: ["АО «Василёк»"]}).to(one) == Likeness({1: [one], 2: ["АО «Василёк»"]}).to(other) == [1]


@pytest.mark.parametrize("one,other", [
    ("Вега", "Мега"), ("Ромашка", "Рамочка"), ("Завод «Лютик»", "Завод «Пион»"), ("НПО «Мак»", "НПО «Рак»"), ("Завод «Мак»", "Завод «Рак»"), ("Цех 12", "Цех 13"),
    ("Технологии связи плюс", "Технологии света"), ("Научный центр «Ирис»", "Научный центр «Клён»"), ("ООО", "АО"), ("", "Лютик"), ("«»", "«»"),
])
def test_really_different_names_are_not_similar(one, other):
    assert Likeness({1: [other]}).to(one) == []


def test_a_word_of_many_customers_is_nobodys_mark():
    known = {number: [f"Галактика {name}"] for number, name in enumerate(("Лютик", "Пион", "Клевер", "Мимоза", "Ромашка"))}
    assert Likeness(known).to("Галактика Фиалка") == [] and Likeness({0: known[0], 1: known[1]}).to("Галактика Фиалка") == [0, 1]
    assert Likeness(known).to("Галактика Пеон") == [] and Likeness(known).to("Галактика Ромошка") == [4]


def test_nearer_ones_come_first_and_not_more_than_five():
    known = {"слово": ["Ромашка Луговая"], "опечатка": ["Ромашко"], "то же": ["АО «Ромашка»", "Прежнее имя"]}
    assert Likeness(known).to("ООО «Ромашка»") == ["то же", "опечатка", "слово"]
    assert len(Likeness({number: [f"Лютики{'а' * (number % 2)}"] for number in range(9)}).to("Лютики")) == 5


def test_the_list_and_the_form_name_the_same_similar_customers(env):
    """Список, окно выбора и форма спрашивают один расчёт. Архивный — не подсказка; тёзка назван причиной, а не «похожим»."""
    client, _ = env
    near, word = create(client, "ООО «Байтерг»"), create(client, "ООО «Клевер Системс»")
    archive(client, create(client, "ООО «Байтергг»"))
    good(client, PROJECT, 'ООО "Байтэрг"')
    good(client, OTHER, "Клевер завод")
    good(client, THIRD, "ООО «Мимоза»")
    found = loose(client)
    assert found['ООО "Байтэрг"']["similar"] == [{"id": near["id"], "name": "ООО «Байтерг»"}]
    assert found["Клевер завод"]["similar"] == [{"id": word["id"], "name": "ООО «Клевер Системс»"}]
    assert found["ООО «Мимоза»"]["similar"] == [] and all(row["candidates"] == [] and row["reason"] == "unknown" for row in found.values())
    for row in found.values():
        assert client.get(f"{URL}/similar", params={"name": row["name"]}).json()["customers"] == row["similar"]
    twins = [create(client, "ООО «Ирис»", inn=INN), create(client, "ООО «Ирис»", inn=INN_2), create(client, "ООО «Ирис Плюс»")]
    good(client, "904К.1", "Ирис")
    row = loose(client)["Ирис"]
    assert ({item["id"] for item in row["candidates"]}, [item["id"] for item in row["similar"]]) == ({twins[0]["id"], twins[1]["id"]}, [twins[2]["id"]])


# ------------------------------------------------------------------ «это он» и отмена

def world(client):
    """«Приборы»: проект с карточкой и отправка; у «Берёзки» свой проект со своим вписанным."""
    mine = create(client, NAME)
    good(client)
    save_card(client, shipping_point="г. Тверь, ул. Новая, д. 9", contact="Свой Человек")
    stock = good(client, OTHER, "Приборы")
    save_card(client, OTHER, shipping_point=PLACE, contact=PERSON, carrier="СДЭК", upd_type="БУМАГА")
    ship(client, stock, customer="Приборы")
    return card(client, mine)


SHAPE = ("names", "projects", "shipments", "unsorted", "sorted", "address_records", "contact_records", "last_project", "upd_type", "comment")


def shape(row):
    return {**{key: row[key] for key in SHAPE}, "unsorted": sorted((item["kind"], item["value"], item["uses"]) for item in row["unsorted"])}


def test_a_wrong_claim_is_undone_twice_and_after_a_later_edit(env):
    """Щёлкнули не того: проект, отправка и вписанное в них уходят обратно, правка заказчика между делом остаётся. И второй раз."""
    client, sessions = env
    mine = world(client)
    before, papers, open_names = shape(mine), rows(sessions, *CARDS), loose(client)
    for round_, comment in enumerate(("Звонить заранее", "Работают до 17:00")):
        answer = same_as(client, mine, "Приборы")
        claimed = ok(answer)
        assert claimed["projects"] == [PROJECT, OTHER] and claimed["shipments_count"] == 1 and loose(client) == {}
        assert {PLACE, PERSON} <= {item["value"] for item in claimed["unsorted"]}
        assert undo_of(answer) == {"source": "Приборы"}
        mine = ok(edit(client, claimed, comment=comment))
        back = take_back(client, mine, **undo_of(answer))
        assert notice(back) is None and shape(ok(back)) == {**before, "comment": comment}
        assert loose(client) == open_names and set(links(sessions)) == {PROJECT} and rows(sessions, *CARDS) == papers
        written = rows(sessions, CustomerRow, CustomerNameRow, CustomerProjectRow, CustomerUseRow, AuditEventRow)
        refused(take_back(client, mine, "Приборы"), 409, "уже не за заказчиком")  # второе нажатие
        assert rows(sessions, CustomerRow, CustomerNameRow, CustomerProjectRow, CustomerUseRow, AuditEventRow) == written
        assert len(events(sessions, "shipping.customer_name_removed")) == round_ + 1
    history = client.get(f"{URL}/{mine['id']}/history").json()["events"]
    assert (history[0]["event_type"], history[0]["details"]) == (
        "shipping.customer_name_removed", {"customer": NAME, "source": "Приборы", "project": OTHER})
    assert ok(from_name(client, "Приборы"))["projects"] == [OTHER]  # и завести его теперь можно


def test_what_was_already_added_to_the_directory_stays_and_is_named(env):
    client, _ = env
    mine = world(client)
    claimed = ok(same_as(client, mine, "Приборы"))
    value = next(item for item in claimed["unsorted"] if item["value"] == PLACE)
    ok(client.post(f"{URL}/{mine['id']}/values/{value['id']}/add", json={"version": value["version"]}))
    answer = take_back(client, mine, "Приборы")
    assert PLACE in notice(answer) and "уже добавлено" in notice(answer)
    # Отправку за ним записал разбор, а не человек: она отпущена, и ответ так и говорит.
    assert f"отправок: {OTHER} · КБ1 · без PL" in notice(answer) and "выбрал человек" not in notice(answer)
    after = ok(answer)
    assert after["shipments_count"] == 0
    assert [item["text"] for item in after["address_records"]] == [PLACE] and after["projects"] == [PROJECT]
    assert PERSON not in {item["value"] for item in after["unsorted"]}
    assert loose(client)["Приборы"]["projects"] == [OTHER]


def test_an_undone_project_no_longer_follows_the_records_of_the_wrong_customer(env):
    """«Это он» по ошибке → адрес и получателя разобрали, ссылки встали в карточку и КБ → «Отменить». Потом у того заказчика правят
    адрес и телефон: доставка чужого проекта не меняется ни в карточке, ни у КБ, ни в неупакованной отправке, ни в новой."""
    client, sessions = env
    mine = world(client)
    with sessions() as session:
        session.add(ItemAddresseeRow(project_key=OTHER, item_index="КБ1", version=1, override_fields="shipping_point", shipping_point=PLACE,
                                     updated_at=NOW, **dict.fromkeys(("receiver", "contact", "phone", "carrier", "updated_by"), "")))
        session.commit()

    def delivery():
        with sessions() as session:
            places = session.get(ProjectAddresseeRow, OTHER), session.get(ItemAddresseeRow, (OTHER, "КБ1")), session.query(ShipmentRow).one()
            return [(row.shipping_point, row.contact, row.phone, row.version) for row in places], [places[2].customer_id, *(
                getattr(row, name) for row in places for name in ("address_id", "contact_id", "address_value_id", "contact_value_id"))]

    text, empty = delivery()
    claimed = ok(same_as(client, mine, "Приборы"))
    for kind, value in (("address", PLACE), ("contact", PERSON)):
        item = next(item for item in claimed["unsorted"] if item["value"] == value)
        claimed = ok(client.post(f"{URL}/{mine['id']}/values/{item['id']}/add", json={"version": item["version"]}))
    assert delivery()[0] == text and sum(found is not None for found in delivery()[1]) == 11  # адрес у всех, получатель у карточки и отправки, с отметками
    answer = take_back(client, mine, "Приборы")
    assert f"карточек и КБ: 2; отправок: {OTHER} · КБ1 · без PL" in notice(answer) and delivery() == (text, empty)
    assert events(sessions, "shipping.customer_name_removed")[-1][1]["released"] == "3"
    after = ok(answer)
    record, person = after["address_records"][0], after["contact_records"][0]
    ok(client.put(f"{URL}/{mine['id']}/addresses/{record['id']}", json={"version": record["version"], "text": "г. Пермь, ул. Чужая, д. 1"}))
    ok(client.put(f"{URL}/{mine['id']}/contacts/{person['id']}", json={"version": person["version"], "phone": "+7 900 000-00-09"}))
    assert delivery() == (text, empty)
    sent = ship(client, good(client, OTHER, "Приборы", "КБ2"), customer="Приборы")
    assert (sent["shipping_point"], sent["contact"]) == (PLACE, PERSON)


@pytest.mark.parametrize("typed", ["Приборы", ""])  # заказчик вписан в отправку или взят у проекта
def test_the_answer_says_what_was_let_go_and_what_a_person_chose(env, typed):
    """Две неупакованные отправки и одна упакованная: разбор отпущен; где адрес выбрал человек — не тронуто, хотя получателя в ней
    поставил разбор; бумага — как есть. Ответ называет каждую по-своему, вписан в неё заказчик или нет."""
    client, sessions = env
    mine = world(client)
    stock = good(client, OTHER, "Приборы", "КБ2")
    sorted_, chosen, packed = (ship(client, stock, customer=typed) for _ in range(3))
    claimed = ok(same_as(client, mine, "Приборы"))
    record = ok(client.post(f"{URL}/{mine['id']}/addresses", json={"text": "г. Клин, ул. Своя, д. 2"}))["address_records"][0]
    head(client, chosen, address_id=record["id"])
    claimed = card(client, claimed)
    for value in (PLACE, PERSON):
        item = next(item for item in claimed["unsorted"] if item["value"] == value)
        claimed = ok(client.post(f"{URL}/{mine['id']}/values/{item['id']}/add", json={"version": item["version"]}))
    ids = {name: UUID(row["id"]) for name, row in (("разбор", sorted_), ("человек", chosen), ("бумага", packed))}
    with sessions() as session:
        session.get(ShipmentRow, ids["бумага"]).status = "Упакована"
        session.commit()

    def records(name):
        with sessions() as session:
            row = session.get(ShipmentRow, ids[name])
            return [getattr(row, key) is not None for key in ("customer_id", "address_id", "address_value_id", "contact_id", "contact_value_id")]

    assert (records("разбор"), records("человек"), records("бумага")) == ([True] * 5, [True, True, False, True, True], [True] * 5)
    said = notice(take_back(client, mine, "Приборы"))
    assert (records("разбор"), records("человек"), records("бумага")) == ([False] * 5, [True, True, False, False, False], [True] * 5)
    labels = f"{OTHER} · КБ2 · без PL"
    assert labels in said and f"Не изменены отправки, где адрес или получателя прежнего заказчика выбрал человек: {labels}" in said
    assert f"Упакованные и уехавшие отправки остались за ним, как на бумаге: {labels}" in said


def test_a_project_given_to_another_customer_drops_the_records_of_the_former(env):
    """То же правило для всякого ухода: «это тот же» забрал проект у E — ссылка на адрес E снята, текст прежний; у проекта, который
    остался у E, — на месте."""
    client, sessions = env
    old = ok(edit(client, create(client, "ООО «Клевер»"), name="ООО «Большой Клевер»"))
    old = ok(client.post(f"{URL}/{old['id']}/addresses", json={"text": PLACE}))
    for project, name in ((PROJECT, "Клевер"), (OTHER, "Большой Клевер")):
        good(client, project, name)
        save_card(client, project, address_id=old["address_records"][0]["id"])
    fresh = create(client, "ООО «Клевер»")
    ok(same_as(client, fresh, "Клевер"))
    with sessions() as session:
        cards = {row.project: (row.address_id is not None, row.shipping_point) for row in session.query(ProjectAddresseeRow)}
    assert cards == {PROJECT: (False, PLACE), OTHER: (True, PLACE)}


OLD_PLACE = "г. Клин, Опытный пр-д, д. 14"


@pytest.mark.parametrize("saved_again", [False, True])
def test_a_value_known_before_the_claim_survives_the_undo(env, saved_again):
    """Адрес был у заказчика и раньше, хотя в карточках его давно нет; тот же адрес — у чужого проекта. Отмена его не уносит: счёт и
    последний проект — прежние, сколько бы раз чужую карточку ни сохраняли."""
    client, _ = env
    mine = create(client, NAME)
    good(client)
    for number in range(3):
        save_card(client, shipping_point=OLD_PLACE, contact=PERSON, note=str(number))
    save_card(client, shipping_point="г. Тверь, ул. Новая, д. 9", contact="Свой Человек")

    def stands():
        return {item["value"]: (item["uses"], item["last_project"], item["last_used_at"]) for item in card(client, mine)["unsorted"]}

    before = stands()
    assert before[OLD_PLACE][:2] == (3, PROJECT)
    good(client, OTHER, "Приборы")
    save_card(client, OTHER, shipping_point=OLD_PLACE, contact="Чужой Человек")
    ok(same_as(client, mine, "Приборы"))
    if saved_again:
        for number in range(2):
            save_card(client, OTHER, shipping_point=OLD_PLACE, contact="Чужой Человек", note=str(number))
    assert stands()[OLD_PLACE][1] == OTHER and "Чужой Человек" in stands()
    ok(take_back(client, mine, "Приборы"))
    assert {value: row[:2] for value, row in stands().items()} == {value: row[:2] for value, row in before.items()}
    assert stands()[OLD_PLACE] == before[OLD_PLACE]


def test_a_claim_made_before_the_journal_knew_loses_nothing(env, monkeypatch):
    """Решение принято раньше, чем журнал стал помнить накопленное: чьё значение, не известно — остаётся всё."""
    client, sessions = env
    mine = world(client)
    monkeypatch.setattr(SqlAlchemyCustomerDirectory, "values_known", lambda *_: None)  # прежняя запись журнала: переписать её нельзя
    ok(same_as(client, mine, "Приборы"))
    assert events(sessions, "shipping.customer_name_added")[-1][1]["known_values"] is None
    after = ok(take_back(client, mine, "Приборы"))
    assert after["projects"] == [PROJECT] and {PLACE, PERSON} <= {item["value"] for item in after["unsorted"]}


def test_the_name_goes_back_to_whom_it_was_taken_from(env):
    """C назван так, как раньше звали E, и забрал его проекты; отмена возвращает их E, а «Клевер» остаётся названием C."""
    client, sessions = env
    good(client, PROJECT, "Клевер")
    save_card(client, contact=PERSON)
    old = ok(edit(client, create(client, "ООО «Клевер»"), name="ООО «Большой Клевер»"))
    before = shape(card(client, old))
    fresh = create(client, "ООО «Клевер»")
    good(client, OTHER, "Клевер")  # новый проект с этим названием — уже его
    answer = same_as(client, fresh, "Клевер")
    assert undo_of(answer) == {"source": "Клевер", "projects": [PROJECT]} and card(client, old)["projects"] == []
    refused(take_back(client, fresh, "Клевер"), 409, "Так заказчик называется сейчас")
    back = take_back(client, fresh, **undo_of(answer))
    assert notice(back) == f"К заказчику «ООО «Большой Клевер»» перешли проекты: {PROJECT}"
    assert (ok(back)["projects"], ok(back)["unsorted"], shape(card(client, old))) == ([OTHER], [], before)
    assert links(sessions) == {PROJECT: old["id"], OTHER: fresh["id"]}
    refused(take_back(client, fresh, **undo_of(answer)), 409, "Проект уже не у заказчика")
    assert events(sessions, "shipping.customer_projects_returned")[-1][1]["project"] == PROJECT


@pytest.mark.parametrize("way", ["backfill", "card"])
def test_a_link_that_changes_otherwise_forgets_whom_it_was_taken_from(env, way):
    """Проект забрали у E, потом на нём написали новое имя E: связь ушла к E попутно, и «забрали у E» больше не о ней."""
    client, sessions = env
    good(client, PROJECT, "Клевер")
    old = ok(edit(client, create(client, "ООО «Клевер»"), name="ООО «Большой Клевер»"))
    fresh = create(client, "ООО «Клевер»")
    ok(same_as(client, fresh, "Клевер"))
    write_customer(sessions, PROJECT, "ООО «Большой Клевер»")
    if way == "card":
        save_card(client, note="правка")
    else:
        with sessions() as session:
            backfill(session)
            session.commit()
    with sessions() as session:
        assert [(str(row.customer_id), row.moved_from_id) for row in session.query(CustomerProjectRow)] == [(old["id"], None)]


def test_a_former_name_with_its_own_inn_stays_his(env):
    """Проект, где вписан ИНН самого заказчика, — его и без этого написания: снимается только написание."""
    client, _ = env
    mine = create(client, NAME, inn=INN)
    good(client, PROJECT, f"Приборы, ИНН {INN}")
    good(client, OTHER, "Приборы")
    ok(same_as(client, mine, "Приборы"))
    after = ok(take_back(client, mine, "Приборы"))
    assert after["projects"] == [PROJECT] and "Приборы" not in after["names"] and loose(client)["Приборы"]["projects"] == [OTHER]


def test_an_answer_of_a_repeat_offers_no_undo(env):
    client, _ = env
    mine = create(client, NAME)
    good(client, PROJECT, "Приборы")
    ok(same_as(client, mine, "Приборы"))
    assert "undo" not in same_as(client, mine, "Приборы").json()


# ------------------------------------------------------------------ название подходит нескольким

def twins(client):
    return [create(client, "ООО «Ирис»", inn=INN), create(client, "ООО «Ирис»", inn=INN_2)]


def test_a_project_given_to_one_twin_stays_his(env):
    """Проект отдан одному из тёзок — ни сохранение карточки, ни приход, ни отправка его не уводят; новый с этим названием снова
    спросит, чей он."""
    client, sessions = env
    first, second = twins(client)
    stock = good(client, PROJECT, "Ирис")
    ship(client, stock, customer="Ирис")
    good(client, OTHER, "Ирис")
    save_card(client, contact=PERSON)
    answer = same_as_projects(client, second, "Ирис", [PROJECT])
    assert notice(answer) is None and undo_of(answer) == {"source": "Ирис", "projects": [PROJECT]}
    assert (ok(answer)["projects"], ok(answer)["shipments_count"], [item["value"] for item in ok(answer)["unsorted"]]) == ([PROJECT], 1, [PERSON])
    for again in range(2):
        save_card(client, contact=PERSON, note="правка")
        good(client, PROJECT, "Ирис", f"КБ7{again}")
    assert links(sessions) == {PROJECT: second["id"]}
    row = loose(client)["Ирис"]
    assert (row["projects"], row["shipments"], row["reason"]) == ([OTHER], 0, "ambiguous")
    history = client.get(f"{URL}/{second['id']}/history").json()["events"]
    assert (history[0]["event_type"], {key: value for key, value in history[0]["details"].items() if key != "known_values"}) == (
        "shipping.customer_projects_given", {"customer": "ООО «Ирис»", "source": "Ирис", "projects": 1, "project": PROJECT})
    refused(same_as_projects(client, first, "Ирис", [PROJECT]), 409, f"Проект {PROJECT} уже у заказчика", "обновите список")
    refused(same_as_projects(client, first, "Ирис", ["999К.9"]), 409, "другое название")
    assert ok(same_as(client, first, "Ирис"))["projects"] == [OTHER]  # «все» — только ничьи
    assert loose(client) == {} and card(client, second)["projects"] == [PROJECT]
    back = ok(take_back(client, second, **undo_of(answer)))
    assert back["projects"] == [] and back["unsorted"] == [] and loose(client)["Ирис"]["projects"] == [PROJECT]


def same_as_projects(client, customer, source, projects):
    return client.post(f"{URL}/{customer['id']}/names", json={"source": source, "projects": projects})


def test_a_twin_takes_no_name_that_is_only_on_a_shipment_and_a_stranger_takes_nothing(env):
    client, sessions = env
    first, _second = twins(client)
    stranger = create(client, NAME)
    ship(client, good(client), customer="Ирис")
    before = rows(sessions, CustomerRow, CustomerNameRow, CustomerProjectRow, AuditEventRow)
    refused(same_as(client, first, "Ирис"), 409, "выбирают в самой отправке")
    refused(same_as(client, stranger, "Ирис"), 409, "Так называются несколько заказчиков")
    assert rows(sessions, CustomerRow, CustomerNameRow, CustomerProjectRow, AuditEventRow) == before


# ------------------------------------------------------------------ «не заказчик»

CALL = "Новый контакт по звонку с +79990000000"


def test_not_a_customer_leaves_the_list_and_comes_back(env):
    client, sessions = env
    good(client, PROJECT, CALL)
    good(client, OTHER, "Приборы")
    before = rows(sessions, CustomerRow, CustomerProjectRow, *CARDS)
    answer = dismiss(client, CALL)
    assert answer.status_code == 200, answer.text
    assert set(loose(client)) == {"Приборы"}
    (row,) = dismissed(client)
    assert row == answer.json()["dismissed"]
    assert (row["name"], row["projects"], row["shipments"], row["decided_by"]) == (CALL, [PROJECT], 0, "Администратор") and row["decided_at"]
    good(client, THIRD, CALL.upper())  # то же написание на новом проекте — не всплывает снова
    ship(client, good(client, THIRD, CALL, "КБ2"), customer=CALL)
    (row,) = dismissed(client)
    assert (row["projects"], row["shipments"]) == ([PROJECT, THIRD], 1) and set(loose(client)) == {"Приборы"}
    refused(dismiss(client, CALL), 409, "уже убрано")
    refused(dismiss(client, "Никто"), 409, "уже нет")
    assert client.post(f"{LIST}/{row['id']}/reopen").status_code == 200
    assert dismissed(client) == [] and loose(client)[CALL]["projects"] == [PROJECT, THIRD]
    refused(client.post(f"{LIST}/{row['id']}/reopen"), 404, "уже вернули")
    again = dismiss(client, CALL).json()["dismissed"]
    assert again["id"] != row["id"] and rows(sessions, CustomerRow, CustomerProjectRow) == before[:2]
    said = [(kind, details["source"]) for kind, details in events(sessions, "shipping.customer_name_dismissed", "shipping.customer_name_reopened")]
    assert said == [("shipping.customer_name_dismissed", CALL), ("shipping.customer_name_reopened", CALL), ("shipping.customer_name_dismissed", CALL)]


def test_pickup_typed_as_a_customer_is_put_away_too(env):
    client, _ = env
    good(client, PROJECT, "Самовывоз")
    assert dismiss(client, "Самовывоз").status_code == 200 and loose(client) == {}


@pytest.mark.parametrize("way", ["from_name", "create", "same"])
def test_a_customer_given_to_a_dismissed_name_ends_the_decision(env, way):
    """Человек передумал и дал названию заказчика: решения больше нет. Ушёл заказчик в архив — название снова в списке, а не пропало."""
    client, sessions = env
    good(client, PROJECT, "Приборы")
    dismiss(client, "Приборы")
    made = {"from_name": lambda: ok(from_name(client, "Приборы")), "create": lambda: create(client, "ООО «Приборы»"),
            "same": lambda: ok(same_as(client, create(client, NAME), "Приборы"))}[way]()
    assert card(client, made)["projects"] == [PROJECT] and dismissed(client) == [] and rows(sessions, DismissedNameRow) == [[]]
    assert events(sessions, "shipping.customer_name_reopened")[-1][1]["customer"] == made["name"]
    archive(client, made)
    assert loose(client)["Приборы"]["projects"] == [PROJECT]


def test_archive_and_restore_leave_the_decision_as_it_was(env):
    """Название известно у архивного и отмечено «не заказчик»: вернули архивного — проект у него, убрали снова — снова в «Убрано»."""
    client, sessions = env
    mine = create(client, "ООО «Приборы»")
    good(client, PROJECT, "Приборы")
    gone = archive(client, mine)
    assert dismiss(client, "Приборы").status_code == 200
    kept = rows(sessions, DismissedNameRow)
    back = ok(client.post(f"{URL}/{gone['id']}/restore", json={"version": gone["version"]}))
    assert back["projects"] == [PROJECT] and dismissed(client) == [] and loose(client) == {} and rows(sessions, DismissedNameRow) == kept
    refused(dismiss(client, "Приборы"), 409, "уже отнесено к заказчику «ООО «Приборы»»")
    archive(client, back)
    assert dismissed(client)[0]["projects"] == [PROJECT] and loose(client) == {}


def test_deciding_needs_the_edit_right(env):
    client, _ = env
    mine = create(client, NAME)
    good(client, PROJECT, "Приборы")
    row = dismiss(client, "Приборы").json()["dismissed"]
    _as(replace(MANAGER, permissions={"shipping": "view"}))
    assert client.get(LIST).json()["dismissed"] and client.get(f"{URL}/similar", params={"name": NAME}).json()["customers"]
    assert {dismiss(client, "Приборы").status_code, client.post(f"{LIST}/{row['id']}/reopen").status_code,
            take_back(client, mine, "Приборы").status_code} == {403}
    _as(replace(MANAGER, permissions={"warehouse": "edit"}))
    assert client.get(f"{URL}/similar", params={"name": NAME}).status_code == 403


# ------------------------------------------------------------------ записаны за архивным

def test_projects_kept_by_an_archived_duplicate_are_marked_and_given_for_good(env):
    """A убран в архив как дубль: его проекты видны у тёзки B, но записаны за A. B об этом говорит и забирает их; отмена возвращает A."""
    client, sessions = env
    first = create(client, "ООО «Клевер»", inn=INN)
    good(client, PROJECT, "Клевер")
    save_card(client, contact=PERSON)
    twin = create(client, "ООО «Клевер»", inn=INN_2)
    good(client, OTHER, f"Клевер, ИНН {INN_2}")
    assert card(client, twin)["lent"] == []
    archive(client, first)
    lent = [{"customer_id": first["id"], "name": "ООО «Клевер»", "source": "Клевер", "projects": [PROJECT]}]
    assert card(client, twin)["lent"] == lent == next(row for row in client.get(URL).json()["customers"])["lent"] and card(client, first)["lent"] == []
    start = links(sessions), shape(card(client, twin))
    answer = same_as_projects(client, twin, "Клевер", lent[0]["projects"])
    taken = ok(answer)
    assert taken["lent"] == [] and taken["projects"] == [PROJECT, OTHER] and [item["value"] for item in taken["unsorted"]] == [PERSON]
    assert notice(answer) == f"Раньше были у заказчика «ООО «Клевер»»: {PROJECT}" and links(sessions)[PROJECT] == twin["id"]
    for customer in (first, twin):
        assert ("shipping.customer_projects_moved", PROJECT) in {
            (row["event_type"], row["details"].get("project")) for row in client.get(f"{URL}/{customer['id']}/history").json()["events"]}
    ok(take_back(client, twin, **undo_of(answer)))
    assert (links(sessions), shape(card(client, twin))) == start and card(client, twin)["lent"] == lent


# ------------------------------------------------------------------ правка записи: кого пропустили

def test_the_journal_names_every_skipped_pickup(env):
    """Ответ называет пятерых на самовывозе и число остальных, журнал — всех."""
    client, sessions = env
    mine = create(client, NAME)
    mine = ok(client.post(f"{URL}/{mine['id']}/addresses", json={"text": PLACE}))
    record = mine["address_records"][0]
    projects = [f"90{number}К.5" for number in range(8)]
    for project in projects:
        good(client, project)
        save_card(client, project, address_id=record["id"])
    with sessions() as session:
        for row in session.query(ProjectAddresseeRow):  # самовывоз с прежних времён: адрес и ссылка остались под ним
            row.terms = "САМОВЫВОЗ"
        session.commit()
    answer = client.put(f"{URL}/{mine['id']}/addresses/{record['id']}", json={"version": record["version"], "text": "г. Тула, ул. Мира, д. 7"})
    assert "и ещё 3 под самовывозом" in notice(answer)
    (_, details), = events(sessions, "shipping.customer_address_edited")
    assert details["skipped_pickup"] == ", ".join(f"проекта {project}" for project in projects)
