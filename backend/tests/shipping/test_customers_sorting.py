"""Разбор накопленного одним сохранением: предложения (ничего не пишут), общая команда — всё или ничего, следующий заказчик.
Организации, адреса и люди выдуманы."""

import re
from dataclasses import replace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.modules.shipping.customers import AddressRecord, ContactRecord, CustomerSummary, OldValue, Usage
from app.modules.shipping.customers_infrastructure import CustomerUseRow
from app.modules.shipping.customers_proposals import proposals
from app.modules.shipping.infrastructure import ProjectAddresseeRow
from tests.shipping.test_customers_master import INN, NOW, URL, address, contact, create, dump, edit, env, events, ok, refused  # noqa: F401
from tests.shipping.test_project_ship import MANAGER, _as

NAME = "ООО «Берёзка»"
HOME, SAME_HOME, STORE = "г. Тула, ул. Примерная, д. 5", "тула примерная 5", "г. Тула, ул. Складская, д. 2, въезд со двора"
OLEG, PHONE = "Берёзкин Олег", "+7 900 555-20-01"


def filled(client, sessions, *rows, name=NAME, **fields):
    """Заказчик с накопленным: (вид, значение, телефон, сколько раз)."""
    made = create(client, name, **fields)
    with sessions() as session:
        session.add_all([CustomerUseRow(id=uuid4(), customer_id=UUID(made["id"]), kind=kind, key=f"{kind}{number}", value=text, extra=phone, uses=uses,
                                        last_used_at=NOW.replace(hour=1 + number), last_project="921К.3", version=1)
                         for number, (kind, text, phone, uses) in enumerate(rows)])
        session.commit()
    return card(client, made)


def card(client, customer):
    return ok(client.get(f"{URL}/{customer['id']}"))


def offered(customer):
    """Значение → (решение, к чему отнести, почему)."""
    texts = {item["id"]: item["text"] for item in customer["address_records"]} | {item["id"]: item["person"] for item in customer["contact_records"]} | {
        item["id"]: item["value"] for item in customer["unsorted"]}
    return {item["value"]: (found["decision"], texts.get(found["record_id"] or found["value_id"]), found["why"])
            for item in customer["unsorted"] for found in [item["proposal"]]}


def as_offered(customer, **changes):
    """Тело сохранения из предложений — так его собирает карточка."""
    body = []
    for item in customer["unsorted"]:
        found = {**item["proposal"], **changes.get(item["value"], {})}
        if found["decision"]:
            body.append({"value_id": item["id"], "version": item["version"], "decision": found["decision"], **(
                {key: name for key, name in (("record_id", found["record_id"]), ("as_value", found["value_id"])) if name} if found["decision"] == "same" else {})})
    return {"decisions": body}


def save(client, customer, body):
    return client.post(f"{URL}/{customer['id']}/values/sort", json=body)


TEN = (("address", HOME, "", 2), ("address", STORE, "", 1), ("address", SAME_HOME, "", 1), ("address", "Самовывоз", "", 3),
       ("address", "Тульская обл., г. Клин, ул. Опытная, д. 14", "", 1),
       ("contact", OLEG, PHONE, 2), ("contact", "О. Берёзкин", PHONE, 1), ("contact", OLEG, "", 1),
       ("carrier", "СДЭК", "", 2), ("carrier", "Деловые линии", "", 1))


PRESSED = {SAME_HOME: {"decision": "same"}, "О. Берёзкин": {"decision": "same"}}  # «То же, что» — к названной подсказкой записи


def test_ten_values_are_settled_by_one_save_of_what_was_offered(env):  # noqa: F811
    client, sessions = env
    mine = filled(client, sessions, *TEN)
    assert offered(mine) == {
        HOME: ("added", None, ""), STORE: ("added", None, ""), SAME_HOME: (None, HOME, "похожий адрес уже есть"),
        "Самовывоз": ("hidden", None, "это способ доставки"), "Тульская обл., г. Клин, ул. Опытная, д. 14": ("added", None, ""),
        "О. Берёзкин": (None, OLEG, "похожее имя, телефон тот же"), OLEG: ("same", OLEG, "то же имя"),
        "СДЭК": ("added", None, ""), "Деловые линии": ("hidden", None, "ТК по умолчанию — СДЭК")}
    before = dump(sessions)
    assert offered(card(client, mine)) == offered(mine) and dump(sessions) == before  # предложение само ничего не пишет
    done = ok(save(client, mine, as_offered(mine, **PRESSED)))  # два похожих человек подтвердил одним нажатием каждое
    assert (done["unsorted"], len(done["sorted"]), done["default_carrier"]) == ([], 10, "СДЭК")
    assert {item["text"] for item in done["address_records"]} == {HOME, STORE, "Тульская обл., г. Клин, ул. Опытная, д. 14"}
    assert [(item["person"], item["phone"]) for item in done["contact_records"]] == [(OLEG, PHONE)]
    where = {item["value"]: item["record_id"] for item in done["sorted"]}
    assert where[SAME_HOME] == where[HOME] and where["О. Берёзкин"] == where[OLEG]
    assert len(events(sessions, "shipping.customer_value_added")) == 5 and len(events(sessions, "shipping.customer_value_same")) == 3
    returned = next(item for item in done["sorted"] if item["value"] == SAME_HOME)  # любое решение можно вернуть и потом
    ok(client.post(f"{URL}/{mine['id']}/values/{returned['id']}/return", json={"version": returned["version"]}))


def proposed(kind, *values, records=()):
    """Предложения без базы: значения и записи — (текст, телефон)."""
    def record(number, text, phone):
        return AddressRecord(f"r{number}", text, "", "", False, None, 1) if kind == "address" else ContactRecord(f"r{number}", text, phone, None, False, None, 1)
    known = tuple(record(number, *row) for number, row in enumerate(records))
    mine = CustomerSummary(id="1", name=NAME, inn=None, last_project="", upd_type=None, updated_at=None, **{f"{kind}_records": known}, values=tuple(
        OldValue(f"v{number}", kind, Usage(text, phone, len(values) - number, NOW, "921К.3"), None, None, None, "", 1) for number, (text, phone) in enumerate(values)))
    found = proposals(mine)
    return [found[f"v{number}"] for number in range(len(values))]


EQUAL_PLACES = (  # регистр, ё и е, пробелы, кавычки, знаки по краям, «;» вместо «,»
    (HOME, "Г.ТУЛА,УЛ.ПРИМЕРНАЯ,Д.5"), (HOME, "  г. Тула;  ул. Примерная;  д. 5. "), ("г. Орёл, ул. Весёлая, д. 7", "г. Орел, ул. Веселая, д. 7"), ("г. Тула, БЦ «Мир», д. 1", 'г. Тула, БЦ "Мир", д. 1'))
LIKE_PLACES = (  # похоже, и бывает, что одно и то же, — но решает человек
    ("д. 5, г. Тула, ул. Мира", "д. 5 г, Тула, ул. Мира"), ("д. 5, г. Тула", "д. 5 г, Тула"),
    (HOME, "тула примерная 5"), (HOME, "Тула, Примерная ул., 5"), (HOME, "город Тула, улица Примерная, дом 5"), (HOME, "г Тула, ул Примерная, д 5"), ("г. Орёл, ул. Весёлая, д. 7", "Орел, Веселая, 7"),
    ("г. Тула, пр-т Мира, д. 1", "Тула, проспект Мира, 1"), ("г. Тула, ул. Мира, д. 1, корп. 2", "Тула Мира 1 к2"), ("г. Тула, ул. Мира, д. 1, корпус 2, строение 3", "Тула, Мира, д.1 корп.2 стр.3"),
    ("г. Тула, ул. Мира, д. 1, кв. 12", "Тула, ул. Мира, 1, квартира 12"), ("Тульская обл., г. Клин, ул. Мира, д. 1", "Тульская область, Клин, Мира, 1"),
    ("г. Тула, ул. Мира, д. 5а", "Тула, Мира, 5А"), ("г. Тула, ул. 1905 года, д. 3", "Тула, улица 1905 года, дом 3"), ("г. Тула, ул. Мира, д. 5/2", "г. Тула, ул. Мира, д. 5, 2"),
    ("г. Тула, ул. Мира, д. 5, корп. 2", "г. Тула, ул. Мира, д. 2, корп. 5"), ("г. Тула, ул. Мира, д. 1, кв. 12", "г. Тула, ул. Мира, д. 12, кв. 1"),
    ("г. Тула, ул. Мира, д. 1, корп. 2", "г. Тула, ул. Мира, д. 1, стр. 2"), ("г. Тула, ул. Мира, д. 1, корп. 2", "г. Тула, ул. Мира, 1, 2"), ("г. Тула, ул. Мира, д. 5/2", "г. Тула, ул. Мира, д. 5, корп. 2"),
    ("г. Тула, ул. Мира, д. 5", "г. Тула, ул. Мира, д. 5 г"), ("г. Тула, ул. Мира, д. 5", "г. Тула, ул. Мира, д. 5а"), (HOME, "г. Тула, ул. Примерная, д. 6"), ("г. Тула, ул. Мира, д. 12", "г. Тула, ул. Мира, д. 1, кв. 2"),
    ("Московская обл., г. Кировск, ул. Мира, д. 1", "Мурманская обл., г. Кировск, ул. Мира, д. 1"), ("г. Кировск, ул. Мира, д. 1", "Мурманская обл., г. Кировск, ул. Мира, д. 1"),
    (HOME, "300000, г. Тула, ул. Примерная, д. 5"), (HOME, "Россия, г. Тула, ул. Примерная, д. 5"), (HOME, f"{HOME}, въезд со двора"), (HOME, f"{HOME}, склад 2"), (HOME, "Примерная 5"),
    (HOME, "г. Тула, ул. Примернная, д. 5"), (HOME, "Примерная 5, Тула"), ("г. Тула, ул. Мира, д. 1", "г. Тула, пр-т Мира, д. 1"), ("д. Пушкино, д. 5", "г. Пушкино, д. 5"))
OTHER_PLACES = ((HOME, "г. Тула, ул. Садовая, д. 5"), (HOME, "г. Орёл, ул. Примерная, д. 5"), (HOME, "г. Клин, ул. Опытная, д. 14"))


@pytest.mark.parametrize("one,other,decision", [(*pair, "same") for pair in EQUAL_PLACES] + [(*pair, None) for pair in LIKE_PLACES] + [(*pair, "added") for pair in OTHER_PLACES])
def test_only_the_same_address_is_settled_and_a_similar_one_is_named(one, other, decision):
    for known, typed in ((one, other), (other, one)):
        (found,) = proposed("address", (typed, ""), records=[(known, "")])
        assert (found.decision, found.record_id) == (decision, None if decision == "added" else "r0"), (known, typed, found)
        assert decision is not None or found.why == "похожий адрес уже есть", found


OTHER_PHONE = "+7 900 555-20-09"
FULL = "Берёзкин Олег Иванович"
EQUAL_PEOPLE = (  # то же имя, а телефон тот же или записан у одного
    ((OLEG, PHONE), ("  БЕРЕЗКИН   ОЛЕГ ", PHONE)), ((OLEG, PHONE), (OLEG, "")), ((OLEG, ""), (OLEG, "")), (("Берёзкин О.И.", PHONE), ("берёзкин о. и.", "")))
LIKE_PEOPLE = (  # остальное, что похоже, — человеку
    (("Вениамин Козлов", PHONE), ("Вениамин К.", PHONE)), (("Вениамин Козлов", ""), ("Вениамин К.", "")), ((OLEG, PHONE), ("Берёзкин О.", PHONE)), ((OLEG, ""), ("Берёзкин О.", "")),
    ((OLEG, PHONE), (OLEG, OTHER_PHONE)), ((OLEG, PHONE), (OLEG, "8 900 555-20-01")), ((FULL, PHONE), ("Берёзкин О.И.", PHONE)), ((FULL, PHONE), ("О. И. Берёзкин", PHONE)), ((FULL, PHONE), ("Берёзкин О.", "")),
    (("Иванова Мария", PHONE), ("Иванова Марина", PHONE)), (("Петров Александр", PHONE), ("Петров Александра", PHONE)), (("Иванова Мария", ""), ("Иванова Марина", "")), (("Петров Александр", ""), ("Петров Александра", "")),
    ((OLEG, PHONE), ("Берескин Олег", PHONE)), ((OLEG, ""), ("Берескин Олег", "")), ((FULL, PHONE), (OLEG, PHONE)), ((FULL, ""), (OLEG, "")), ((OLEG, PHONE), ("Олег Берёзкин", PHONE)),
    ((FULL, PHONE), ("Берёзкин И.", PHONE)), ((FULL, PHONE), ("Берёзкин И.О.", PHONE)), ((OLEG, PHONE), ("Берёзкин О.И.", PHONE)), ((OLEG, PHONE), ("Олег Б.", PHONE)),
    (("Ирина Соколова", PHONE), ("Ирина С.", PHONE)), ((OLEG, PHONE), ("Берёзкина О.", PHONE)), ((OLEG, PHONE), ("Лютикова Анна", PHONE)), ((OLEG, PHONE), ("Берёзкин Пётр", PHONE)),
    ((OLEG, PHONE), ("Берёзкин О.", OTHER_PHONE)))
OTHER_PEOPLE = (((OLEG, PHONE), ("Лютикова Анна", "")), ((OLEG, PHONE), ("Лютикова Анна", OTHER_PHONE)))


@pytest.mark.parametrize("one,other,decision", [(*pair, "same") for pair in EQUAL_PEOPLE] + [(*pair, None) for pair in LIKE_PEOPLE] + [(*pair, "added") for pair in OTHER_PEOPLE])
def test_only_the_same_name_is_settled_and_a_similar_one_is_named(one, other, decision):
    for known, typed in ((one, other), (other, one)):
        (found,) = proposed("contact", typed, records=[known])
        assert (found.decision, found.record_id) == (decision, None if decision == "added" else "r0"), (known, typed, found)
        assert decision is not None or found.why.startswith(("похожее имя", "телефон тот же")), found


def bare(text):
    """Мерка проверки, своя: одни буквы и цифры, без ё, регистра и любых знаков."""
    return re.sub(r"[\W_]+", " ", text.casefold().replace("ё", "е")).strip()


def test_texts_that_differ_are_never_the_same():
    """Для любых двух текстов из всех перечней: «то же, что» — только если равны буквы и цифры, а у получателей не два разных телефона.
    Тройками тоже: второй подходящий ниже по списку."""
    places = sorted({text for pair in (*EQUAL_PLACES, *LIKE_PLACES, *OTHER_PLACES) for text in pair})
    met = 0
    for known in places:
        for typed in places:
            (found,) = proposed("address", (typed, ""), records=[(known, "")])
            met += found.decision == "same"
            assert found.decision != "same" or bare(known) == bare(typed), (known, typed)
    people = sorted({person for pair in (*EQUAL_PEOPLE, *LIKE_PEOPLE, *OTHER_PEOPLE) for person in pair})
    for one in people:
        for other in people:
            for records, values in (([one], [other]), ([], [one, other])):
                for value, found in zip(values, proposed("contact", *values, records=records)):
                    target = one if value is other else other
                    met += found.decision == "same"
                    assert found.decision != "same" or bare(one[0]) == bare(other[0]) and not (one[1] and other[1] and bare(one[1]) != bare(other[1])), (value, target)
    assert met > len(places) + len(people)  # равные встретились — проверять было что


def test_a_name_with_two_phones_is_never_guessed():
    """Имя без телефона, а с этим именем двое: решает человек, и названы оба — где бы второй ни стоял."""
    both = f"похожее имя — {OLEG}, {PHONE}; {OLEG}, {OTHER_PHONE}"
    (found,) = proposed("contact", (OLEG, ""), records=[(OLEG, PHONE), (OLEG, OTHER_PHONE)])
    assert (found.decision, found.record_id, found.why) == (None, None, both)
    first, second, third = proposed("contact", (OLEG, PHONE), (OLEG, OTHER_PHONE), (OLEG, ""))
    assert (first.decision, second.decision, third.decision, third.why) == ("added", None, None, both)
    first, third, second = proposed("contact", (OLEG, PHONE), (OLEG, ""), (OLEG, OTHER_PHONE))
    assert (first.decision, second.decision, third.decision, third.why) == ("added", None, None, both)


def test_initials_that_fit_two_name_both_of_them():
    for ostap in (("Берёзкин Остап", ""), ("Берёзкин Остап", OTHER_PHONE)):  # Остап — строкой ниже
        _, initials, _ = proposed("contact", (OLEG, ""), ("Берёзкин О.", ""), ostap)
        assert (initials.decision, initials.record_id, initials.value_id) == (None, None, None)
        assert OLEG in initials.why and "Берёзкин Остап" in initials.why, initials


def test_a_row_that_is_not_decided_itself_is_not_offered_to_be_the_same():
    """Похожа и запись, и соседняя строка, которую тоже решает человек: выбрать можно только запись — она одна и названа."""
    home, short, long = proposed("address", (HOME, ""), (SAME_HOME, ""), (f"{HOME}, спросить на вахте", ""))
    assert [(item.decision, item.value_id) for item in (home, short, long)] == [("added", None), (None, "v0"), (None, "v0")]
    _, initials, anna = proposed("contact", (OLEG, PHONE), ("О. Берёзкин", PHONE), ("Лютикова Анна", PHONE))
    assert [(item.decision, item.value_id) for item in (initials, anna)] == [(None, "v0"), (None, "v0")]


def test_the_nearest_of_similar_addresses_is_named():
    rows = [(f"г. Тула, ул. Мира, д. {number}", "") for number in (5, 7, 9)]
    (found,) = proposed("address", ("г. Тула, ул. Мира, д. 7, вход со двора", ""), records=rows)
    assert (found.decision, found.record_id) == (None, "r1")


def test_a_place_that_is_only_words_is_left_to_a_person():
    assert [(item.decision, item.why) for item in proposed("address", ("склад на проходной", ""), records=[(HOME, "")])] == [(None, "в адресе нет номера дома")]


def test_a_phone_that_is_not_a_phone_is_left_to_a_person():
    (found,) = proposed("contact", ("Лютикова Анна", "уточнить"), records=[(OLEG, PHONE)])
    assert found.decision is None and "Телефон" in found.why


@pytest.mark.parametrize("fields,values,expected", [
    ({}, [("СДЭК", 2), ("Деловые линии", 1)], ["added", "hidden"]), ({"default_carrier": "Деловые линии"}, [("СДЭК", 2), ("Деловые линии", 1)], ["hidden", "added"]),
    ({"default_terms": "САМОВЫВОЗ"}, [("СДЭК", 2)], ["hidden"]), ({}, [("Голубиная почта", 5), ("СДЭК", 1)], ["hidden", "added"]),
    ({}, [("Сдек", 1), ("СДЭК", 1), ("Деловые линии", 1)], ["added", "added", "hidden"]),
])
def test_one_carrier_is_offered_and_the_save_takes_it(env, fields, values, expected):  # noqa: F811
    client, sessions = env
    mine = filled(client, sessions, *(("carrier", text, "", uses) for text, uses in values), **fields)
    found = offered(mine)
    assert [found[text][0] for text, _ in values] == expected
    assert ok(save(client, mine, as_offered(mine)))["unsorted"] == []


def test_carriers_used_alike_are_left_to_a_person(env):  # noqa: F811
    client, sessions = env
    mine = filled(client, sessions, ("carrier", "СДЭК", "", 1), ("carrier", "Деловые линии", "", 1))
    with sessions() as session:
        for row in session.scalars(select(CustomerUseRow)):
            row.last_used_at = NOW
        session.commit()
    assert {found[0] for found in offered(card(client, mine)).values()} == {None}


def test_an_archived_record_is_not_brought_back_by_itself(env):  # noqa: F811
    client, sessions = env
    mine = address(client, filled(client, sessions, ("address", HOME, "", 1)), HOME)
    ok(client.post(f"{URL}/{mine['id']}/addresses/{mine['address_records'][0]['id']}/archive", json={"version": 1}))
    assert offered(card(client, mine))[HOME] == (None, None, "такая запись убрана в архив")


# ------------------------------------------------------------------ всё или ничего

def test_one_refusal_writes_nothing_and_names_its_value(env):  # noqa: F811
    client, sessions = env
    mine = filled(client, sessions, *TEN, ("contact", "Клевер Пётр", "уточнить", 1))
    ids = {item["value"]: item for item in mine["unsorted"]}
    whole = as_offered(mine, **PRESSED)["decisions"]
    before = dump(sessions)

    def attempt(status, *words, **row):
        text = row.pop("text")
        body = [item for item in whole if item["value_id"] != ids[text]["id"]] + [{"value_id": ids[text]["id"], "version": 1, **row}]
        said = refused(save(client, mine, {"decisions": body}), status, *words)
        assert dump(sessions) == before
        return said

    attempt(422, "«Клевер Пётр, уточнить»", "Телефон", text="Клевер Пётр", decision="added")
    attempt(409, f"«{SAME_HOME}»", "уже разобрал", text=SAME_HOME, decision="hidden", version=2)
    attempt(409, f"«{SAME_HOME}»", "не добавлена", text=SAME_HOME, decision="same", as_value=ids["Самовывоз"]["id"])
    attempt(409, f"«{SAME_HOME}»", "не добавлена", text=SAME_HOME, decision="same", as_value=ids[OLEG]["id"])
    attempt(404, "не найден", text=SAME_HOME, decision="same", record_id=str(uuid4()))
    attempt(422, "Самовывоз", text="Самовывоз", decision="added")
    attempt(409, "ТК по умолчанию уже «СДЭК»", text="Деловые линии", decision="added")
    assert save(client, mine, {"decisions": []}).status_code == 422
    twice = refused(save(client, mine, {"decisions": [whole[0], whole[0]]}), 422, "без повторов")
    assert twice and dump(sessions) == before
    fixed = [*whole, {"value_id": ids["Клевер Пётр"]["id"], "version": 1, "decision": "added", "contact": {"phone": "+7 900 555-20-07", "main": False}}]
    done = ok(save(client, mine, {"decisions": fixed}))
    assert done["unsorted"] == [] and "+7 900 555-20-07" in {item["phone"] for item in done["contact_records"]}


@pytest.mark.parametrize("row", [
    {"decision": "same"}, {"decision": "hidden", "record_id": str(uuid4())}, {"decision": "hidden", "address": {"text": HOME}},
    {"decision": "same", "record_id": str(uuid4()), "as_value": str(uuid4())}, {"decision": "later"}])
def test_a_decision_with_a_wrong_shape_is_refused(env, row):  # noqa: F811
    client, sessions = env
    mine = filled(client, sessions, ("address", HOME, "", 1))
    before = dump(sessions)
    assert save(client, mine, {"decisions": [{"value_id": mine["unsorted"][0]["id"], "version": 1, **row}]}).status_code == 422
    assert dump(sessions) == before


def test_the_first_added_becomes_main_and_a_present_main_stays(env):  # noqa: F811
    client, sessions = env
    mine = filled(client, sessions, ("address", HOME, "", 1), ("address", STORE, "", 1))
    body = [{"value_id": item["id"], "version": 1, "decision": "added", "address": {"main": True}} for item in sorted(mine["unsorted"], key=lambda item: item["value"] != STORE)]
    done = ok(save(client, mine, {"decisions": body}))
    assert [item["text"] for item in done["address_records"] if item["main"]] == [STORE]


def test_two_people_sort_one_customer(env):  # noqa: F811
    """Второй сохраняет по старому экрану: отказ, ничего не записано; своё — по свежему — проходит."""
    client, sessions = env
    mine = filled(client, sessions, *TEN)
    first, rest = as_offered(mine)["decisions"][:3], as_offered(mine)["decisions"]
    assert {item["decision"] for item in first} <= {"added", "same", "hidden"}
    hidden = next(item for item in rest if item["decision"] == "hidden")
    ok(save(client, mine, {"decisions": [hidden]}))
    before = dump(sessions)
    refused(save(client, mine, {"decisions": rest}), 409, "уже разобрал кто-то другой: обновите данные")
    assert dump(sessions) == before
    assert ok(save(client, mine, as_offered(card(client, mine), **PRESSED)))["unsorted"] == []


def test_the_common_save_links_the_same_texts_as_one_by_one(env):  # noqa: F811
    """Карточка проекта с тем же текстом получает ссылки и отметки обоих решений."""
    client, sessions = env
    create(client, NAME)
    ok_good = client.post("/api/shipping/goods", json={"project": "921К.3", "item_index": "КБ1", "customer": NAME, "name": "Жгут", "ordered": "5", "unit": "шт"})
    assert ok_good.status_code == 200
    assert client.put("/api/shipping/project-addressee", json={"project": "921К.3", "shipping_point": HOME, "contact": OLEG, "phone": PHONE}).status_code == 200
    (mine,) = client.get(URL).json()["customers"]
    done = ok(save(client, mine, as_offered(mine)))
    with sessions() as session:
        row = session.get(ProjectAddresseeRow, "921К.3")
        assert {str(row.address_id), str(row.contact_id)} == {done["address_records"][0]["id"], done["contact_records"][0]["id"]}
        assert {str(row.address_value_id), str(row.contact_value_id)} == {item["id"] for item in done["sorted"]}
    assert [details["linked"] for _, details in events(sessions, "shipping.customer_value_added")] == ["1", "1"]


# ------------------------------------------------------------------ следующий заказчик

def test_whose_values_are_left_in_the_order_of_the_registry(env):  # noqa: F811
    client, sessions = env
    beta, _empty = filled(client, sessions, ("address", HOME, "", 1), name="ООО «Бета»"), create(client, "ООО «Вега»")
    alpha = filled(client, sessions, ("address", HOME, "", 1), ("carrier", "СДЭК", "", 1), name="ООО «Альфа»")
    gone = filled(client, sessions, ("address", HOME, "", 1), name="ООО «Архив»")
    ok(client.post(f"{URL}/{gone['id']}/archive", json={"version": gone["version"]}))
    assert client.get(f"{URL}/unsorted").json() == {"total": 3, "customers": [
        {"id": alpha["id"], "name": "ООО «Альфа»", "unsorted": 2}, {"id": beta["id"], "name": "ООО «Бета»", "unsorted": 1}]}
    ok(save(client, alpha, as_offered(alpha)))
    assert [item["name"] for item in client.get(f"{URL}/unsorted").json()["customers"]] == ["ООО «Бета»"]


# ------------------------------------------------------------------ основная запись уходит в архив

@pytest.mark.parametrize("group,add", [("addresses", address), ("contacts", contact)])
def test_a_person_names_the_next_main_record(env, group, add):  # noqa: F811
    client, sessions = env
    records = {"addresses": "address_records", "contacts": "contact_records"}[group]
    mine = create(client, NAME)
    for text in ("г. Тула, ул. Мира, д. 1", "г. Тула, ул. Садовая, д. 2", "г. Тула, ул. Полевая, д. 3"):
        mine = add(client, mine, text)
    first, second, third = mine[records]
    base = f"{URL}/{mine['id']}/{group}"
    refused(client.post(f"{base}/{first['id']}/archive", json={"version": 1, "next_main": second["id"]}), 409, "больше не основная")
    mine = ok(client.post(f"{base}/{first['id']}/main", json={"version": 1}))
    version = mine[records][0]["version"]
    before = dump(sessions)
    refused(client.post(f"{base}/{first['id']}/archive", json={"version": version, "next_main": first["id"]}), 409, "в архиве")
    refused(client.post(f"{base}/{first['id']}/archive", json={"version": version, "next_main": str(uuid4())}), 404, "не найден")
    assert dump(sessions) == before
    answer = client.post(f"{base}/{first['id']}/archive", json={"version": version, "next_main": third["id"]})
    assert [(item["id"], item["main"]) for item in ok(answer)[records]] == [(first["id"], False), (second["id"], False), (third["id"], True)]
    assert "основным стал" in answer.json()["notice"]


def test_former_names_carry_the_projects_they_would_take_away(env):  # noqa: F811
    client, _ = env
    for project, name in (("901К.1", NAME), ("902К.1", "Приборы"), ("903К.1", "Приборы, ООО")):
        assert client.post("/api/shipping/goods", json={"project": project, "item_index": "КБ1", "customer": name, "name": "Жгут", "ordered": "1", "unit": "шт"}).status_code == 200
    mine = create(client, NAME)
    mine = ok(client.post(f"{URL}/{mine['id']}/names", json={"source": "Приборы"}))
    assert mine["former_names"] == [{"name": "Приборы", "projects": ["902К.1"]}]
    done = client.post(f"{URL}/{mine['id']}/names/remove", json={"source": "Приборы"})
    assert ok(done)["former_names"] == [] and ok(done)["projects"] == ["901К.1"]
    # Где на проекте написан его собственный ИНН, название уйдёт, а проект останется — и обещать его нечего.
    assert client.post("/api/shipping/goods", json={"project": "904К.1", "item_index": "КБ1", "customer": f"Приборы, ИНН {INN}", "name": "Жгут", "ordered": "1", "unit": "шт"}).status_code == 200
    mine = ok(edit(client, card(client, mine), inn=INN))
    mine = ok(client.post(f"{URL}/{mine['id']}/names", json={"source": "Приборы"}))
    assert "904К.1" in mine["projects"] and mine["former_names"] == [{"name": "Приборы", "projects": ["902К.1", "903К.1"][:1]}]
    left = ok(client.post(f"{URL}/{mine['id']}/names/remove", json={"source": "Приборы"}))
    assert left["projects"] == ["901К.1", "904К.1"]
    renamed = ok(edit(client, card(client, mine), name="АО «Ирис»"))
    assert {"name": NAME, "projects": ["901К.1"]} in renamed["former_names"]


def test_the_common_save_needs_the_edit_right(env):  # noqa: F811
    client, sessions = env
    mine = filled(client, sessions, ("address", HOME, "", 1))
    _as(replace(MANAGER, permissions={"shipping": "view"}))
    assert client.get(f"{URL}/unsorted").status_code == 200 and save(client, mine, as_offered(mine)).status_code == 403
    _as(replace(MANAGER, permissions={"warehouse": "edit"}))
    assert client.get(f"{URL}/unsorted").status_code == 403
    _as(MANAGER)
    assert ok(save(client, mine, as_offered(mine)))["unsorted"] == []
