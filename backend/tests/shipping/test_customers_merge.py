"""«Объединить с …»: две карточки одной организации становятся одной, и не теряется ничего. Через API, как это делает человек; две
операции сразу — `test_customers_postgres`, место каждого проекта — `test_customers_places`. Все заказчики выдуманы."""

from dataclasses import replace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.modules.shipping.customers_infrastructure import CustomerAddressRow, CustomerContactRow, CustomerNameRow, CustomerProjectRow, CustomerRow, CustomerUseRow
from app.modules.shipping.infrastructure import ItemAddresseeRow, ProjectAddresseeRow, ShipmentRow
from app.shared.persistence import AuditEventRow
from tests.shipping.test_customers_master import INN, INN_2, INN_IP, KPP, NOW, URL, address, contact, create, edit, env, events, links, ok, refused, sort  # noqa: F401
from tests.shipping.test_customers_master import ship as ship_row
from tests.shipping.test_customers_name_decisions import archive, card
from tests.shipping.test_customers_names import from_name, good, head, loose, same_as, save_card, ship, write_customer
from tests.shipping.test_customers_places import take_back
from tests.shipping.test_customers_references import card_of, item_of, shipment_of
from tests.shipping.test_project_ship import MANAGER, STOREKEEPER, _as

BIRCH, CLOVE = "ООО «Берёзка»", "АО «Гвоздика Связь»"
MINE, THEIRS = "911К.1", "921К.1"  # проекты остающейся и второй
PROJECT_OF_ANOTHER = "931К.1"
HOME, NEAR, YARD = "г. Тула, ул. Мира, д. 1", "г. Тула, ул. Мира, д. 1, стр. 2", "г. Клин, ул. Своя, д. 2"
PERSON = "Иванов Иван"
TABLES = (CustomerRow, CustomerNameRow, CustomerAddressRow, CustomerContactRow, CustomerUseRow, CustomerProjectRow, ProjectAddresseeRow, ItemAddresseeRow,
          ShipmentRow, AuditEventRow)


def dump(sessions):
    with sessions() as session:
        return {table.__tablename__: sorted(repr([getattr(row, column.key) for column in table.__table__.columns]) for row in session.scalars(select(table)))
                for table in TABLES}


def ask(client, target, source):
    return client.get(f"{URL}/{target['id']}/merge", params={"other": source["id"]})


def question(client, target, source):
    answer = ask(client, target, source)
    assert answer.status_code == 200, answer.text
    return answer.json()["question"]


def merge(client, target, source, token=None):
    return client.post(f"{URL}/{target['id']}/merge", json={"other": source["id"], "token": token or question(client, target, source)["token"]})


def merged(client, target, source):
    answer = merge(client, target, source)
    assert answer.status_code == 200, answer.text
    return answer.json()


def texts(card, group="address_records", *, live=True):
    return [(item.get("text") or f"{item['person']}, {item['phone']}", item["main"]) for item in card[group] if (item["archived_at"] is None) == live]


@pytest.fixture()
def two(env):  # noqa: F811
    """У обеих — проект с карточкой, адреса и получатели; один адрес и один человек есть у обеих, у второй — ИНН, накопленное и отправки."""
    client, sessions = env
    birch, clove = create(client, BIRCH, default_terms="ДОСТАВКА ТК"), create(client, CLOVE, inn=INN, kpp=KPP, comment="Звонить заранее", default_carrier="СДЭК")
    for project, name in ((MINE, BIRCH), (THEIRS, CLOVE)):
        good(client, project, name)
    birch = contact(client, address(client, address(client, birch, HOME, main=True), "г. Тверь, ул. Новая, д. 9"), PERSON, main=True)
    clove = address(client, address(client, clove, YARD, main=True), "г. тула,  УЛ. Мира, д. 1", consignee="ООО «Склад»")
    clove = address(client, clove, NEAR)
    clove = contact(client, clove, PERSON, address_id=clove["address_records"][0]["id"], main=True)
    clove = contact(client, clove, "Петров Пётр", "")
    save_card(client, MINE, shipping_point="г. Орёл, ул. Общая, д. 3", contact="Сидорова Анна")
    save_card(client, THEIRS, shipping_point="г. Орёл, ул. Общая, д. 3", contact="Клевер Олег", carrier="Деловые линии")
    return client, sessions, card(client, birch), card(client, clove)


def test_the_question_says_what_moves_and_writes_nothing(two):
    client, sessions, birch, clove = two
    before = dump(sessions)
    asked = question(client, birch, clove)
    assert dump(sessions) == before
    assert (asked["source"], asked["target"]) == ({"id": clove["id"], "name": CLOVE}, BIRCH)
    assert asked["addresses"] == {"moved": [YARD, NEAR], "same": [HOME]}
    assert asked["contacts"] == {"moved": ["Петров Пётр"], "same": [f"{PERSON}, +7 900 000-00-01"]}
    assert asked["carriers"] == {"moved": ["Деловые линии"], "same": []}
    assert asked["unsorted"] == {"moved": ["Клевер Олег"], "same": ["г. Орёл, ул. Общая, д. 3"]}
    assert (asked["names"], asked["projects"], asked["shipments"], asked["paper"]) == ([CLOVE], [THEIRS], [], 0)
    assert asked["requisites"] == ["ИНН", "КПП", "ТК по умолчанию", "комментарий"] and asked["stays"] == []


def test_one_card_holds_everything_and_the_other_is_archived_with_a_note(two):
    client, sessions, birch, clove = two
    asked = question(client, birch, clove)
    answer = merged(client, birch, clove)
    now, gone = answer["customer"], answer["merged"]
    assert texts(now) == [(HOME, True), ("г. Тверь, ул. Новая, д. 9", False), (YARD, False), (NEAR, False)]  # основной — прежний, похожие — двумя
    assert texts(now, "contact_records") == [(f"{PERSON}, +7 900 000-00-01", True), ("Петров Пётр, ", False)]
    same = now["address_records"][0]
    assert (same["id"], same["consignee"], same["version"]) == (birch["address_records"][0]["id"], "ООО «Склад»", 2)  # пустое заполнено
    person = now["contact_records"][0]
    assert person["address_id"] == next(item["id"] for item in now["address_records"] if item["text"] == YARD)  # получатель — при своём адресе
    assert (now["inn"], now["kpp"], now["default_terms"], now["default_carrier"], now["comment"]) == (INN, KPP, "ДОСТАВКА ТК", "СДЭК", "Звонить заранее")
    assert now["projects"] == [MINE, THEIRS] and [item["name"] for item in now["former_names"]] == [CLOVE]
    assert {(item["value"], item["uses"]) for item in now["unsorted"]} == {
        ("г. Орёл, ул. Общая, д. 3", 2), ("Сидорова Анна", 1), ("Клевер Олег", 1), ("Деловые линии", 1)}
    assert gone["archived_at"] and gone["merged_into"] == {"id": birch["id"], "name": BIRCH} and gone["projects"] == [] and gone["name"] == CLOVE
    assert now["merged_into"] is None and links(sessions) == {MINE: birch["id"], THEIRS: birch["id"]}
    assert loose(client) == {}
    assert [row["id"] for row in client.get(URL).json()["customers"]] == [birch["id"]]
    (_, there), = events(sessions, "shipping.customer_merged")
    assert (there["customer"], there["moved_from"], there["project"]) == (BIRCH, CLOVE, THEIRS)
    assert (there["before_inn"], there["after_inn"]) == ("", INN)
    ids = there["ids"]
    assert (ids["from"], ids["to"], ids["names"], ids["projects"]) == (clove["id"], birch["id"], [CLOVE], {THEIRS: None})
    assert ids["names_of_both"] == []
    assert set(ids["addresses"]) == {item["id"] for item in clove["address_records"]}
    assert set(ids["addresses"].values()) <= {item["id"] for item in now["address_records"]}
    assert set(ids["contacts"]) == {item["id"] for item in clove["contact_records"]}
    assert set(ids["values"]) == {item["id"] for item in clove["unsorted"]} and set(ids["values_before"]) == {
        item["id"] for item in birch["unsorted"] if item["kind"] == "address"}
    (_, away), = events(sessions, "shipping.customer_merged_away")
    assert (away["customer"], away["moved_to"]) == (CLOVE, BIRCH)
    history = client.get(f"{URL}/{clove['id']}/history").json()["events"]
    assert history[0]["event_type"] == "shipping.customer_merged_away"
    assert len(asked["projects"]) == 1


def test_after_the_merge_the_project_follows_the_kept_card(two):
    """Карточка, КБ, неупакованная отправка — выбрано ли человеком, разбором или взято из карточки — идут за правкой адреса остающейся."""
    client, sessions, birch, clove = two
    place = next(item for item in clove["address_records"] if item["text"] == YARD)
    save_card(client, THEIRS, address_id=place["id"])
    with sessions() as session:
        session.add(ItemAddresseeRow(project_key=THEIRS, item_index="КБ1", version=1, override_fields="shipping_point", shipping_point=YARD,
                                     address_id=UUID(place["id"]), updated_at=NOW, **dict.fromkeys(("receiver", "contact", "phone", "carrier", "updated_by"), "")))
        session.commit()
    taken = ship(client, good(client, THEIRS, CLOVE, "КБ2"))
    chosen = head(client, ship(client, good(client, THEIRS, CLOVE, "КБ3")), address_id=place["id"], note="сам")
    before = card_of(client, THEIRS)
    now = merged(client, birch, card(client, clove))["customer"]
    moved = next(item for item in now["address_records"] if item["text"] == YARD)
    assert moved["id"] != place["id"]
    after = card_of(client, THEIRS)
    assert (after["address_id"], after["version"], after["shipping_point"]) == (moved["id"], before["version"], YARD)
    for shipment in (taken, chosen):
        found = shipment_of(client, shipment["id"])
        assert (found["address_id"], found["customer_id"], found["version"]) == (moved["id"], birch["id"], shipment["version"])
    ok(client.put(f"{URL}/{birch['id']}/addresses/{moved['id']}", json={"version": moved["version"], "text": "г. Клин, ул. Своя, д. 22"}))
    assert {card_of(client, THEIRS)["shipping_point"], item_of(client, THEIRS)["overrides"]["shipping_point"],
            *(shipment_of(client, row["id"])["shipping_point"] for row in (taken, chosen))} == {"г. Клин, ул. Своя, д. 22"}


def test_a_project_that_leaves_later_still_lets_the_records_go(two):
    """Взятое из карточки остаётся взятым из карточки: проект ушёл от остающейся — ссылка снята; выбранное человеком — на месте."""
    client, sessions, birch, clove = two
    place = next(item for item in clove["address_records"] if item["text"] == YARD)
    save_card(client, THEIRS, address_id=place["id"])
    taken = ship(client, good(client, THEIRS, CLOVE, "КБ2"))
    chosen = head(client, ship(client, good(client, THEIRS, CLOVE, "КБ3")), address_id=place["id"], note="сам")
    merged(client, birch, card(client, clove))
    assert take_back(client, birch, CLOVE).status_code == 200  # «Убрать…» у прежнего названия
    assert (card_of(client, THEIRS)["address_id"], shipment_of(client, taken["id"])["address_id"]) == (None, None)
    assert shipment_of(client, chosen["id"])["address_id"] is not None
    assert loose(client)[CLOVE]["projects"] == [THEIRS] and loose(client)[CLOVE]["reason"] == "unknown"  # объединённую не предлагают
    assert links(sessions) == {MINE: birch["id"]}


@pytest.mark.parametrize("status,papers", [("Упакована", {}), ("Отгружена", {}), ("Закрыта", {}), ("Отменена", {}), ("Новая", {"pl_number": "PL-1"}),
                                           ("Собрана", {"track_number": "77"})])
def test_paper_keeps_every_column_and_is_seen_at_the_kept_card(two, status, papers):
    client, sessions, birch, clove = two
    place, person = clove["address_records"][0]["id"], clove["contact_records"][0]["id"]
    ship_row(sessions, "ОТГ-1", THEIRS, customer_id=clove["id"], status=status)
    with sessions() as session:
        row = session.scalar(select(ShipmentRow))
        row.customer, row.address_id, row.contact_id, row.shipping_point, row.contact = "", UUID(place), UUID(person), YARD, PERSON
        for name, value in papers.items():
            setattr(row, name, value)
        session.commit()
    paper = dump(sessions)["shipments"]
    asked = question(client, birch, clove)
    seen = status != "Отменена"
    assert (asked["shipments"], asked["paper"]) == ((["ОТГ-1"], 1) if seen else ([], 0))
    now = merged(client, birch, clove)
    assert dump(sessions)["shipments"] == paper
    assert [item["number"] for item in now["customer"]["shipments"]] == ["ОТГ-1"] * seen
    assert [item["number"] for item in now["merged"]["shipments"]] == ["ОТГ-1"] * seen  # и в архивной — как было на бумаге


def test_a_shipment_that_names_the_other_customer_comes_too(two):
    client, sessions, birch, clove = two
    ship_row(sessions, "ОТГ-1", MINE, status="Отгружена")
    with sessions() as session:
        session.scalar(select(ShipmentRow)).customer = CLOVE
        session.commit()
    assert question(client, birch, clove)["shipments"] == []  # стоит в проекте остающейся — она её и так показывает
    assert [item["number"] for item in merged(client, birch, clove)["customer"]["shipments"]] == ["ОТГ-1"]


# ------------------------------------------------------------------ отказы

def test_different_inns_are_refused_and_nothing_is_written(two):
    client, sessions, birch, clove = two
    birch = ok(edit(client, birch, inn=INN_2))
    before = dump(sessions)
    for answer in (ask(client, birch, clove), merge(client, birch, clove, "x")):
        refused(answer, 409, INN, INN_2, "разные организации")
    refused(ask(client, birch, birch), 422, "та же карточка")
    refused(client.get(f"{URL}/{birch['id']}/merge", params={"other": str(uuid4())}), 404, "не найден")
    assert dump(sessions) == before


@pytest.mark.parametrize("mine", [True, False])
def test_a_project_with_another_inn_in_its_name_stops_the_merge(two, mine):
    """У карточки без ИНН стоит проект, где вписан ИНН другой организации: объединение с той, у кого ИНН есть, увело бы его в «без заказчика»."""
    client, sessions, birch, clove = two
    good(client, "931К.1", f"{BIRCH}, ИНН {INN_2}")
    before = dump(sessions)
    refused(ask(client, *((birch, clove) if mine else (clove, birch))), 409, "931К.1", "другой ИНН")
    assert dump(sessions) == before


def test_a_shipment_a_namesake_would_take_stops_the_merge(env):  # noqa: F811
    client, sessions = env
    birch = create(client, BIRCH)
    ok(edit(client, create(client, CLOVE), name="ООО «Лютик»"))  # так раньше звали и «Лютика»: пока вторая действует, название её
    clove = create(client, CLOVE)
    good(client, MINE, BIRCH)
    ship_row(sessions, "ОТГ-1", "999К.1")
    with sessions() as session:
        session.scalar(select(ShipmentRow)).customer = CLOVE
        session.commit()
    assert card(client, clove)["shipments_count"] == 1
    refused(ask(client, birch, clove), 409, "ОТГ-1", "другой организации")


def test_records_that_differ_only_in_marks_are_left_to_a_person(env):  # noqa: F811
    client, _sessions = env
    birch, clove = address(client, create(client, BIRCH), "д. 5, г. Тула"), address(client, create(client, CLOVE), "д. 5 г, Тула")
    refused(ask(client, birch, clove), 409, "отличаются только знаками", "«д. 5, г. Тула»")


def test_an_archived_or_merged_card_takes_part_in_nothing(two):
    """Какое правило что держит: архивную не объединяют, пока не вернут; объединённую не вернуть, не объединить и ничего ей не отдать."""
    client, sessions, birch, clove = two
    other = create(client, "ООО «Лютик»")
    archive(client, clove)
    refused(ask(client, birch, clove), 409, "в архиве")
    clove = ok(client.post(f"{URL}/{clove['id']}/restore", json={"version": card(client, clove)["version"]}))
    gone = merged(client, birch, clove)["merged"]
    before = dump(sessions)
    named = ("объединена", "«Берёзка»")
    for answer in (ask(client, other, gone), ask(client, gone, other), ask(client, birch, gone), merge(client, other, gone, "x"),
                   client.post(f"{URL}/{gone['id']}/restore", json={"version": gone["version"]}), edit(client, gone, comment="ещё"),
                   client.post(f"{URL}/{gone['id']}/addresses", json={"text": "г. Омск, ул. Новая, д. 5"}), same_as(client, gone, "Приборы")):
        refused(answer, 409, *named)
    assert dump(sessions) == before
    refused(client.post(URL, json={"name": "ООО «Другая»", "inn": INN}), 409, "«Берёзка»")  # ИНН второй — у остающейся
    good(client, "922К.1", CLOVE)
    good(client, "923К.1", f"{CLOVE}, ИНН {INN}")
    assert {"922К.1", "923К.1"} <= set(card(client, birch)["projects"]) and card(client, gone)["projects"] == []


def test_a_chain_of_merges_ends_in_one_card(two):
    client, sessions, birch, clove = two
    ship_row(sessions, "ОТГ-1", THEIRS, customer_id=clove["id"])
    last = create(client, "ООО «Лютик»")
    birch = merged(client, birch, clove)["customer"]
    now = merged(client, last, birch)["customer"]
    assert now["projects"] == [MINE, THEIRS] and [item["number"] for item in now["shipments"]] == ["ОТГ-1"] and now["inn"] == INN
    assert {item["name"] for item in now["former_names"]} == {BIRCH, CLOVE}
    assert card(client, clove)["merged_into"] == card(client, birch)["merged_into"] == {"id": last["id"], "name": "ООО «Лютик»"}


def test_what_changed_after_the_question_asks_again(two):
    client, sessions, birch, clove = two
    token = question(client, birch, clove)["token"]
    assert question(client, birch, clove)["token"] == token  # вопрос второй раз — тот же
    contact(client, clove, "Новый Человек", "")
    before = dump(sessions)
    refused(merge(client, birch, clove, token), 409, "изменились")
    assert dump(sessions) == before
    asked = question(client, birch, clove)
    assert "Новый Человек" in asked["contacts"]["moved"]
    assert merge(client, birch, clove, asked["token"]).status_code == 200


def test_a_reader_neither_asks_nor_merges(two):
    client, _sessions, birch, clove = two
    token = question(client, birch, clove)["token"]
    _as(replace(MANAGER, permissions={"shipping": "view"}))
    assert ask(client, birch, clove).status_code == merge(client, birch, clove, token).status_code == 403
    _as(STOREKEEPER)
    assert merge(client, birch, clove, token).status_code == 200  # как и прочие команды справочника


def test_the_names_both_cards_had_are_recorded_too(env):  # noqa: F811
    """Разобрать руками можно только то, что записано: общие написания у второй карточки тоже сняты."""
    client, sessions = env
    birch, clove = (ok(edit(client, create(client, "ООО «Ромашка»", inn=inn), name=name, inn=inn)) for inn, name in ((INN, BIRCH), (INN_2, CLOVE)))
    clove = ok(edit(client, card(client, clove), inn=None))
    now = merged(client, birch, clove)
    (_, there), = events(sessions, "shipping.customer_merged")
    assert (there["ids"]["names"], there["ids"]["names_of_both"]) == ([CLOVE], ["ООО «Ромашка»"])
    assert now["merged"]["names"] == []


def test_undoing_projects_whose_former_card_was_merged_into_this_one(env):  # noqa: F811
    """Проект забрали у второй карточки, потом её объединили с этой: отмена не возвращает его этой же и не говорит «отменено» впустую."""
    client, sessions = env
    clove = create(client, "ООО «Ромашка»", inn=INN)
    good(client, THEIRS, "ООО «Ромашка»")
    birch = create(client, "ООО «Ромашка»", inn=INN_2)
    archive(client, clove)
    taken = {"source": "ООО «Ромашка»", "projects": [THEIRS]}
    ok(client.post(f"{URL}/{birch['id']}/names", json=taken))
    clove = ok(client.post(f"{URL}/{clove['id']}/restore", json={"version": card(client, clove)["version"]}))
    ok(edit(client, card(client, clove), inn=None, name=CLOVE))
    merged(client, card(client, birch), card(client, clove))
    with sessions() as session:
        assert session.get(CustomerProjectRow, THEIRS).moved_from_id == UUID(clove["id"])
    before = dump(sessions)
    refused(client.post(f"{URL}/{birch['id']}/names/remove", json=taken), 409, "останется у заказчика")
    assert dump(sessions) == before  # так зовут только её — отменять нечего, и журнал этого не выдумывает
    twin = create(client, "ООО «Ромашка»", inn=INN_IP)
    ok(client.post(f"{URL}/{birch['id']}/names/remove", json=taken))
    assert THEIRS not in links(sessions) and loose(client)["ООО «Ромашка»"]["projects"] == [THEIRS] and card(client, twin)["projects"] == []


def _on_paper(client, sessions, clove, **fields):
    """Отправка проекта второй карточки, которая взяла её адрес из карточки проекта, — уже на бумаге."""
    place = next(item for item in clove["address_records"] if item["text"] == YARD)
    save_card(client, THEIRS, address_id=place["id"])
    shipment = ship(client, good(client, THEIRS, CLOVE, "КБ2"))
    with sessions() as session:
        row = session.get(ShipmentRow, UUID(shipment["id"]))
        for name, value in fields.items():
            setattr(row, name, value)
        session.commit()
    return shipment, place


def _back(client, shipment, way):
    version = shipment_of(client, shipment["id"])["version"]
    if way == "unship":
        return client.post(f"/api/shipping/shipments/{shipment['id']}/unship", json={"version": version, "reason": "по ошибке"})
    return client.put(f"/api/shipping/shipments/{shipment['id']}/documents", json={"version": version, "upd_number": "7", "track_number": ""})


@pytest.mark.parametrize("edited", [False, True])
@pytest.mark.parametrize("way,fields", [
    ("unship", {"status": "Отгружена"}), ("unship", {"status": "Отгружена", "pl_number": "PL-1"}), ("track", {"track_number": "77"})])
def test_a_shipment_back_from_paper_follows_the_kept_card(two, way, fields, edited):
    """Объединили, пока отправка была на бумаге, а потом её вернули в работу: ссылка — на запись остающейся, текст прежний, и правка
    адреса до неё доходит (упакованную — называет). Адрес исправили раньше, чем её вернули, — ссылки нет, текст вписан."""
    client, sessions, birch, clove = two
    shipment, place = _on_paper(client, sessions, clove, **fields)
    kept = merged(client, birch, card(client, clove))["customer"]
    moved = next(item for item in kept["address_records"] if item["text"] == YARD)
    assert (shipment_of(client, shipment["id"])["address_id"], shipment_of(client, shipment["id"])["customer_id"]) == (place["id"], clove["id"])

    def rewrite(version):
        return client.put(f"{URL}/{birch['id']}/addresses/{moved['id']}", json={"version": version, "text": "г. Клин, ул. Своя, д. 22"})

    if edited:
        ok(rewrite(moved["version"]))
    assert _back(client, shipment, way).status_code == 200
    now = shipment_of(client, shipment["id"])
    assert (now["shipping_point"], now["address_id"], now["customer_id"]) == ((YARD, None, None) if edited else (YARD, moved["id"], birch["id"]))
    if edited:
        return
    with sessions() as session:
        (event,) = session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == "shipping.head_customer_merged", AuditEventRow.aggregate_id == UUID(shipment["id"])))
        assert event.details["card_record_ids"] == {"address_id": moved["id"]} and event.details["customer"] == BIRCH
    answer = rewrite(moved["version"])
    ok(answer)
    paper = "pl_number" in fields
    assert shipment_of(client, shipment["id"])["shipping_point"] == (YARD if paper else "г. Клин, ул. Своя, д. 22")
    assert ("PL-1" in (answer.json()["notice"] or "")) is paper


EDITS = {  # вид: (ссылка, список, путь, новое, другое написание того же)
    "address": ("address_id", "address_records", "addresses", {"text": "г. Клин, ул. Своя, д. 22"}, {"text": "г. Клин, ул. СВОЯ, д. 2"}),
    "contact": ("contact_id", "contact_records", "contacts", {"phone": "+7 900 000-00-22"}, {"person": "ПЕТРОВ Пётр"})}


def _packed(client, sessions, clove, kind, number, status="Упакована"):
    """Отправка с адресом и получателем второй карточки — уже с PL."""
    place = next(item for item in clove["address_records"] if item["text"] == YARD)
    person = next(item for item in clove["contact_records"] if item["person"] == "Петров Пётр")
    save_card(client, THEIRS, address_id=place["id"], contact_id=person["id"])
    shipment = ship(client, good(client, THEIRS, CLOVE, f"КБ{number}"))
    with sessions() as session:
        row = session.get(ShipmentRow, UUID(shipment["id"]))
        assert (row.address_id, row.contact_id) == (UUID(place["id"]), UUID(person["id"]))
        row.status, row.pl_number = status, f"PL-{number}"
        session.commit()
    return shipment, {"address": place, "contact": person}[kind]


@pytest.mark.parametrize("chain", [False, True])
@pytest.mark.parametrize("kind", EDITS)
def test_an_edit_at_the_kept_card_names_what_was_packed_before_the_merge(two, kind, chain):
    """Упаковали, объединили, у остающейся исправили адрес (получателя): груз ещё здесь и уедет по прежнему — ответ это говорит. В самой
    отправке не меняется ни знака. Уехавшую не называет; упакованную после объединения — как и раньше."""
    client, sessions, birch, clove = two
    column, group, path, new, spelled = EDITS[kind]
    before, record = _packed(client, sessions, clove, kind, 11)
    _packed(client, sessions, clove, kind, 12, "Отгружена")
    kept = merged(client, birch, card(client, clove))["customer"]
    if chain:  # остающуюся саму потом объединили с третьей
        kept = merged(client, create(client, "ООО «Лютик»"), kept)["customer"]

    def label(item):
        return item.get("text") or item["person"]

    mine = next(item for item in kept[group] if label(item) == label(record))
    later = ship(client, good(client, THEIRS, CLOVE, "КБ13"))
    assert later[column] == mine["id"]
    with sessions() as session:
        row = session.get(ShipmentRow, UUID(later["id"]))
        row.status, row.pl_number = "Упакована", "PL-13"
        session.commit()

    def paper():
        with sessions() as session:
            return [[repr(getattr(row, item.key)) for item in ShipmentRow.__table__.columns] for row in session.scalars(
                select(ShipmentRow).where(ShipmentRow.pl_number.in_(("PL-11", "PL-12"))).order_by(ShipmentRow.pl_number))]

    def change(fields, version):
        answer = client.put(f"{URL}/{kept['id']}/{path}/{mine['id']}", json={"version": version, **fields})
        ok(answer)
        return answer.json()["notice"] or ""

    papers = paper()
    assert "PL-" not in change(spelled, mine["version"])  # другое написание того же — на бумаге то же самое
    said = change(new, mine["version"] + 1)
    assert said.startswith({"address": "Прежний адрес остался в упакованных отправках: ", "contact": "Прежний получатель остался в упакованных отправках: "}[kind])
    assert "PL-11" in said and "PL-13" in said and "PL-12" not in said
    assert paper() == papers
    assert (shipment_of(client, before["id"])[column], shipment_of(client, later["id"])[column]) == (record["id"], None)
    kinds = {"address": "shipping.customer_address_edited", "contact": "shipping.customer_contact_edited"}
    assert sorted(events(sessions, kinds[kind])[-1][1]["kept_papers"].split(", ")) == ["PL-11", "PL-13"]


def test_an_edit_of_another_record_names_no_merged_paper(two):
    client, sessions, birch, clove = two
    _packed(client, sessions, clove, "address", 11)
    kept = merged(client, birch, card(client, clove))["customer"]
    other = next(item for item in kept["address_records"] if item["text"] == NEAR)
    answer = client.put(f"{URL}/{kept['id']}/addresses/{other['id']}", json={"version": other["version"], "text": "г. Омск, ул. Иная, д. 4"})
    ok(answer)
    assert answer.json()["notice"] is None


def test_an_open_shipment_that_absorbs_a_packed_one_follows_the_kept_card(two):
    client, sessions, birch, clove = two
    shipment, _place = _on_paper(client, sessions, clove, status="Упакована", pl_number="PL-1", customer="", receiver="Склад")
    merged(client, birch, card(client, clove))
    other = ship(client, good(client, THEIRS, CLOVE, "КБ3"))
    with sessions() as session:
        row = session.get(ShipmentRow, UUID(other["id"]))
        row.shipping_point, row.address_id, row.customer_id, row.delivery_snapshot_at, row.inherited_fields = "", None, None, NOW, ""
        session.commit()
    answer = client.post(f"/api/shipping/shipments/{shipment['id']}/merge", json={
        "version": shipment_of(client, shipment["id"])["version"], "into_id": other["id"], "into_version": shipment_of(client, other["id"])["version"]})
    assert answer.status_code == 200, answer.text
    now = shipment_of(client, other["id"])
    assert (now["shipping_point"], now["customer_id"]) == (YARD, birch["id"]) and now["address_id"] in {item["id"] for item in card(client, birch)["address_records"]}


def test_a_record_of_a_merged_card_is_refused_with_the_kept_one(two):
    client, _sessions, birch, clove = two
    place = clove["address_records"][0]["id"]
    merged(client, birch, clove)
    detail = refused(client.put("/api/shipping/project-addressee", json={"project": THEIRS, "address_id": place}), 422, "объединили с «ООО «Берёзка»»", "выберите адрес")
    assert "верните" not in detail


def test_a_customer_typed_into_a_foreign_shipment_keeps_his_address_in_the_archive(env):  # noqa: F811
    """«Берёзка» вписана в отправку чужого проекта, и адрес в ней её. Проект она и сама показывала — за архивного тёзку. Её убрали в
    архив: проект вернулся к своему, а её адрес в отправке на месте — чей проект, отправке не важно."""
    client, sessions = env
    owner = create(client, "ООО «Ромашка»", inn=INN)
    good(client, PROJECT_OF_ANOTHER, "ООО «Ромашка»")
    birch = ok(edit(client, create(client, "ООО «Ромашка»", inn=INN_2), name=BIRCH))  # «Ромашка» — её прежнее название
    archive(client, owner)
    birch = address(client, card(client, birch), HOME)
    assert birch["projects"] == [PROJECT_OF_ANOTHER]
    place = birch["address_records"][0]["id"]
    typed = head(client, ship(client, good(client, PROJECT_OF_ANOTHER, "ООО «Ромашка»", "КБ2"), customer=BIRCH), address_id=place)
    with sessions() as session:  # ссылку поставил разбор, а не человек: иначе её не тронули бы и так
        value = CustomerUseRow(id=uuid4(), customer_id=UUID(birch["id"]), kind="address", key="k", value=HOME, extra="", uses=1, last_used_at=NOW, last_project="",
                               decision="added", address_id=UUID(place), decided_at=NOW, decided_by="Менеджер", version=1)
        session.add(value)
        session.flush()
        session.get(ShipmentRow, UUID(typed["id"])).address_value_id = value.id
        session.commit()
    archive(client, birch)
    assert (shipment_of(client, typed["id"])["address_id"], shipment_of(client, typed["id"])["customer_id"]) == (place, birch["id"])


# ------------------------------------------------------------------ клетки: записи, отметки, решения, реквизиты

def _records(client, name, *rows):
    """Заказчик с адресами: (текст, основной, в архиве)."""
    made = create(client, name)
    for text, main, archived in rows:
        made = address(client, made, text)
        record = made["address_records"][-1]
        if main:
            made = ok(client.post(f"{URL}/{made['id']}/addresses/{record['id']}/main", json={"version": record["version"]}))
        if archived:
            made = ok(client.post(f"{URL}/{made['id']}/addresses/{record['id']}/archive", json={"version": record["version"]}))
    return made


@pytest.mark.parametrize("mine,theirs,live,gone", [
    ([(HOME, True, False)], [(YARD, True, False)], [(HOME, True), (YARD, False)], []),
    ([(HOME, False, False)], [(YARD, True, False)], [(HOME, False), (YARD, True)], []),  # своего основного нет — берётся основной второй
    ([], [(YARD, True, False)], [(YARD, True)], []),
    ([(HOME, False, False)], [(HOME, True, False)], [(HOME, True)], []),
    ([(HOME, False, True)], [(HOME.upper(), True, False)], [(HOME, True)], []),  # убранный вернулся: у второй он действует
    ([(HOME, True, False)], [(HOME, False, True)], [(HOME, True)], []),
    ([(HOME, True, False)], [(YARD, False, True)], [(HOME, True)], [(YARD, False)]),
    ([(HOME, True, False)], [(HOME, False, True), (HOME, True, False)], [(HOME, True)], []),
])
def test_main_marks_and_archived_records(env, mine, theirs, live, gone):  # noqa: F811
    client, _sessions = env
    birch, clove = _records(client, BIRCH, *mine), _records(client, CLOVE, *theirs)
    now = merged(client, birch, clove)["customer"]
    assert (texts(now), texts(now, live=False)) == (live, gone)


def test_what_the_same_records_say_differently_stays_in_the_archive_and_is_named(env):  # noqa: F811
    client, _sessions = env
    birch = address(client, create(client, BIRCH), HOME, consignee="ООО «Склад»", comment="Въезд со двора")
    clove = address(client, create(client, CLOVE), HOME, consignee="ООО «База»", comment="Въезд со двора")
    clove = address(client, clove, YARD)
    birch = contact(client, birch, address_id=birch["address_records"][0]["id"])
    clove = contact(client, clove, address_id=clove["address_records"][1]["id"])
    assert question(client, birch, clove)["stays"] == [f"грузополучатель адреса «{HOME}»: ООО «База»", f"адрес получателя «{PERSON}, +7 900 000-00-01»: {YARD}"]
    now = merged(client, birch, clove)
    assert (now["customer"]["address_records"][0]["consignee"], now["merged"]["address_records"][0]["consignee"]) == ("ООО «Склад»", "ООО «База»")
    assert now["customer"]["contact_records"][0] == birch["contact_records"][0]  # своё не изменилось — и версия тоже


@pytest.mark.parametrize("phones,count", [(("+7 900 000-00-01", "+7 900 000-00-01"), 1), (("+7 900 000-00-01", ""), 2), (("+7 900 000-00-01", "+7 900 000-00-02"), 2)])
def test_one_person_only_with_the_same_phone(env, phones, count):  # noqa: F811
    client, _sessions = env
    birch, clove = (contact(client, create(client, name), person, phone) for name, person, phone in zip((BIRCH, CLOVE), (PERSON, "иванов  иван"), phones, strict=True))
    assert len(merged(client, birch, clove)["customer"]["contact_records"]) == count


@pytest.mark.parametrize("mine,theirs,expected", [
    (None, "add", "added"), (None, "hide", "hidden"), ("hide", "add", "hidden"), ("add", "hide", "added"), ("add", None, "added"), (None, None, None), ("add", "add", "added")])
def test_a_decision_comes_with_the_value_and_ones_own_stays(env, mine, theirs, expected):  # noqa: F811
    """Адрес накоплен у обеих: решено остаётся как в остающейся, не решали — как во второй. Возврат решения ссылок не теряет."""
    client, sessions = env
    sides = []
    for project, name, decision in ((MINE, BIRCH, mine), (THEIRS, CLOVE, theirs)):
        made = create(client, name)
        good(client, project, name)
        save_card(client, project, shipping_point=HOME)
        made = card(client, made)
        sides.append(ok(sort(client, made, made["unsorted"][0], decision)) if decision else made)
    now = merged(client, *sides)["customer"]
    (value,) = [*now["unsorted"], *now["sorted"]]
    assert (value["decision"], value["uses"]) == (expected, {None: 2}.get(expected, value["uses"]))
    assert len(now["address_records"]) == ("add" in (mine, theirs))
    held = card_of(client, THEIRS)["address_id"]
    assert (held is not None) == (theirs == "add") and (held is None or held == now["address_records"][0]["id"])
    if expected == "added":
        back = ok(sort(client, now, value, "return"))
        assert [item["value"] for item in back["unsorted"]] == [HOME]
        assert card_of(client, THEIRS)["address_id"] is None
        assert back["address_records"][0]["archived_at"] is not None  # запись сделало это решение, и её с тех пор не меняли


def test_the_carrier_set_by_a_value_is_taken_back_with_it(env):  # noqa: F811
    client, _sessions = env
    birch, clove = create(client, BIRCH), create(client, CLOVE)
    good(client, THEIRS, CLOVE)
    save_card(client, THEIRS, carrier="СДЭК")
    clove = card(client, clove)
    clove = ok(sort(client, clove, clove["unsorted"][0], "add"))
    now = merged(client, birch, clove)["customer"]
    assert now["default_carrier"] == "СДЭК"
    assert ok(sort(client, now, now["sorted"][0], "return"))["default_carrier"] == ""


@pytest.mark.parametrize("mine,theirs,taken,stays", [
    ({"default_carrier": "СДЭК"}, {"default_carrier": "Деловые линии"}, {"default_carrier": "СДЭК"}, ["ТК по умолчанию: Деловые линии"]),
    ({"default_carrier": "СДЭК"}, {"default_terms": "САМОВЫВОЗ"}, {"default_terms": None, "default_carrier": "СДЭК"}, ["способ доставки"]),
    ({"default_terms": "САМОВЫВОЗ"}, {"default_carrier": "СДЭК"}, {"default_terms": "САМОВЫВОЗ", "default_carrier": ""}, ["ТК по умолчанию: СДЭК"]),
    ({}, {"default_terms": "САМОВЫВОЗ"}, {"default_terms": "САМОВЫВОЗ"}, []),
    ({"comment": "Пропуск"}, {"comment": "Звонить"}, {"comment": "Пропуск\nЗвонить"}, []),
    ({"comment": "Звонить, пропуск"}, {"comment": "Звонить"}, {"comment": "Звонить, пропуск"}, []),
    ({"inn": INN, "kpp": KPP}, {}, {"inn": INN, "kpp": KPP}, []),
    ({"verified": True}, {"inn": INN}, {"inn": INN, "verified_at": None}, []),
])
def test_requisites_fill_only_what_is_empty(env, mine, theirs, taken, stays):  # noqa: F811
    client, _sessions = env
    birch, clove = create(client, BIRCH, **mine), create(client, CLOVE, **theirs)
    assert question(client, birch, clove)["stays"] == stays
    answer = merged(client, birch, clove)
    assert {name: answer["customer"][name] for name in taken} == taken
    assert ("«проверен» снята" in (answer["notice"] or "")) == ("verified" in mine)


def test_a_name_both_were_called_by_and_a_claimed_name_come_along(env):  # noqa: F811
    client, sessions = env
    birch, clove = create(client, BIRCH), create(client, CLOVE)
    good(client, "933К.1", "Приборы")
    ok(same_as(client, clove, "Приборы"))
    good(client, "932К.1", "ООО «Ромашка»")
    old = create(client, "ООО «Ромашка»")
    ok(edit(client, card(client, old), name="ООО «Лютик»"))
    ok(edit(client, birch, comment="другая"))
    now = merged(client, card(client, birch), card(client, clove))["customer"]
    assert now["projects"] == ["933К.1"] and {item["name"] for item in now["former_names"]} == {CLOVE, "Приборы"}
    write_customer(sessions, "933К.1", CLOVE)
    save_card(client, "933К.1", note="правка")
    assert links(sessions)["933К.1"] == birch["id"]


def test_a_project_taken_from_a_third_customer_goes_back_to_him(env):  # noqa: F811
    """Проект забрали у «Лютика» во вторую карточку, её объединили: отмена названия возвращает его «Лютику», а не объединённой."""
    client, sessions = env
    third = create(client, "ООО «Лютик»", inn=INN_2)
    good(client, "933К.1", "ООО «Лютик»")
    ok(edit(client, third, name="ООО «Пион»"))
    birch, clove = create(client, BIRCH), create(client, CLOVE)
    client.post(f"{URL}/{clove['id']}/names", json={"source": "ООО «Лютик»", "projects": ["933К.1"]})
    if links(sessions)["933К.1"] != clove["id"]:
        with sessions() as session:
            row = session.get(CustomerProjectRow, "933К.1")
            row.customer_id, row.moved_from_id = UUID(clove["id"]), UUID(third["id"])
            session.add(CustomerNameRow(customer_id=UUID(clove["id"]), name_key="лютик", name="Лютик", created_at=NOW))
            session.commit()
    merged(client, card(client, birch), card(client, clove))
    assert links(sessions)["933К.1"] == birch["id"]
    assert take_back(client, birch, "ООО «Лютик»").status_code == 200
    assert links(sessions)["933К.1"] == third["id"]


def test_a_name_that_was_nobodys_between_the_two_finds_the_one(env):  # noqa: F811
    """Обе назывались «Ромашкой» — проект без хозяина; карточка одна, и проект её. Вопрос говорит это до нажатия."""
    client, _sessions = env
    birch, clove = (ok(edit(client, create(client, "ООО «Ромашка»", inn=inn), name=name)) for inn, name in ((INN, BIRCH), (INN_2, CLOVE)))
    good(client, "934К.1", "Ромашка")
    assert loose(client)["Ромашка"]["reason"] == "ambiguous"
    clove = ok(edit(client, card(client, clove), inn=None))
    assert question(client, birch, clove)["projects"] == ["934К.1"]
    assert merged(client, birch, clove)["customer"]["projects"] == ["934К.1"] and loose(client) == {}


def test_a_refused_from_name_does_not_offer_the_merged_card(two):
    client, _sessions, birch, clove = two
    merged(client, birch, clove)
    refused(from_name(client, CLOVE), 409, "«Берёзка»")
