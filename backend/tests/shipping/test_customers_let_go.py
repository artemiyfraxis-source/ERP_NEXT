"""Проект ушёл от заказчика — его записей в доставке проекта не остаётся, каким бы путём он ни ушёл и откуда бы ссылка ни взялась.
Через API, как это делает человек; перебор всех команд — `test_customers_places`. Все заказчики выдуманы."""

from uuid import UUID, uuid4

import pytest

from app.modules.shipping import application
from app.modules.shipping.customers_infrastructure import ShipmentRead, SqlAlchemyCustomerDirectory
from app.modules.shipping.infrastructure import ItemAddresseeRow, ShipmentRow
from tests.shipping.test_customers_master import INN, INN_2, NOW, URL, address, create, dump, edit, env, events, ok, refused  # noqa: F401
from tests.shipping.test_customers_master import ship as ship_row
from tests.shipping.test_customers_name_decisions import archive, card, undo_of
from tests.shipping.test_customers_names import NAME, OTHER, PERSON, PLACE, PROJECT, good, head, notice, same_as, save_card, ship, write_customer
from tests.shipping.test_customers_places import take_back
from tests.shipping.test_customers_references import card_of, item_of, shipment_of

MOVED = "г. Пермь, ул. Чужая, д. 1"


def rewrite(client, customer, text=MOVED):
    """У заказчика правят его первый адрес: за ним идёт всякий, кто на него ссылается."""
    record = card(client, customer)["address_records"][0]
    return client.put(f"{URL}/{customer['id']}/addresses/{record['id']}", json={"version": record["version"], "text": text})


def chosen_everywhere(client, sessions, mine):
    """Адрес из справочника — в карточке, у КБ и в новой отправке, которая взяла его из карточки."""
    record = address(client, mine, PLACE)["address_records"][0]["id"]
    save_card(client, address_id=record, contact=PERSON)
    with sessions() as session:
        session.add(ItemAddresseeRow(project_key=PROJECT, item_index="КБ1", version=1, override_fields="shipping_point", shipping_point=PLACE,
                                     address_id=UUID(record), updated_at=NOW, **dict.fromkeys(("receiver", "contact", "phone", "carrier", "updated_by"), "")))
        session.commit()
    return record, ship(client, good(client, item="КБ2"))


@pytest.mark.parametrize("new", ["АО «Василёк»", "Кого в справочнике нет"])
@pytest.mark.parametrize("save", ["card", "shipment", "item"])
def test_an_ordinary_save_of_a_project_with_another_customer_lets_the_former_go(env, save, new):  # noqa: F811
    """На проекте уже другой заказчик, а карточку просто сохранили: ссылок на адрес прежнего нет ни в карточке, ни у КБ, ни в отправке;
    текст прежний и копится у нового. Правка адреса прежнего заказчика за проектом не идёт."""
    client, sessions = env
    mine, other = create(client, NAME), create(client, "АО «Василёк»")
    good(client)
    record, shipment = chosen_everywhere(client, sessions, mine)
    assert shipment["address_id"] == card_of(client)["address_id"] == record
    write_customer(sessions, PROJECT, new)
    if save == "card":
        assert save_card(client, note="комментарий")["address_id"] is None  # и ответ сохранения говорит правду
    elif save == "shipment":
        assert head(client, shipment, note="комментарий")["address_id"] is None
    else:
        good(client, customer=new, item="КБ3")
    after = shipment_of(client, shipment["id"])
    assert (after["address_id"], after["customer_id"], after["shipping_point"]) == (None, None, PLACE)
    assert (card_of(client)["address_id"], card_of(client)["shipping_point"], item_of(client)["address_id"]) == (None, PLACE, None)
    moved = events(sessions, "shipping.customer_projects_moved")
    (_, gone), = moved[:1] if new.startswith("АО") else events(sessions, "shipping.customer_project_unlinked")
    assert gone["released"] == "3" and len(moved) == (2 if new.startswith("АО") else 0)
    if save != "item" and new.startswith("АО"):
        assert PLACE in {item["value"] for item in card(client, other)["unsorted"]}
    ok(rewrite(client, mine))
    assert card_of(client)["shipping_point"] == item_of(client)["overrides"]["shipping_point"] == shipment_of(client, shipment["id"])["shipping_point"] == PLACE


def test_a_customer_written_into_a_shipment_keeps_his_records(env):  # noqa: F811
    """В отправку чужого проекта вписан «Василёк», и адрес — его, поставлен разбором. На проекте сменился заказчик, карточку сохранили;
    потом у проекта ушло и название. Адрес «Василька» в отправке на месте и дальше идёт за справочником."""
    client, sessions = env
    mine, other = create(client, NAME), create(client, "АО «Василёк»")
    record, _ = chosen_everywhere(client, sessions, mine) if good(client) else None
    written = ship(client, good(client, item="КБ3"), customer="АО «Василёк»", shipping_point="г. Клин, ул. Своя, д. 2")
    save_card(client, "907К.1", shipping_point="г. Клин, ул. Своя, д. 2") if good(client, "907К.1", "АО «Василёк»") else None
    value = next(item for item in card(client, other)["unsorted"] if item["value"] == "г. Клин, ул. Своя, д. 2")
    ok(client.post(f"{URL}/{other['id']}/values/{value['id']}/add", json={"version": value["version"]}))
    before = shipment_of(client, written["id"])
    assert (before["customer_id"], before["address_id"] is not None) == (other["id"], True)
    write_customer(sessions, PROJECT, "ООО «Лютик»")
    assert save_card(client, note="комментарий")["address_id"] is None  # прежний заказчик проекта отпущен
    assert shipment_of(client, written["id"]) == before
    ok(same_as(client, create(client, "АО «Ирис»"), "ООО «Лютик»"))  # и команда справочника, которая уводит проект
    assert shipment_of(client, written["id"]) == before
    ok(rewrite(client, other))
    assert shipment_of(client, written["id"])["shipping_point"] == MOVED and shipment_of(client, written["id"])["address_id"] == before["address_id"]


def test_an_ordinary_save_of_ones_own_project_lets_nobody_go(env):  # noqa: F811
    client, sessions = env
    mine = create(client, NAME)
    good(client)
    record, shipment = chosen_everywhere(client, sessions, mine)
    save_card(client, note="комментарий")
    head(client, shipment, note="другой")
    assert card_of(client)["address_id"] == item_of(client)["address_id"] == shipment_of(client, shipment["id"])["address_id"] == record
    assert events(sessions, "shipping.customer_project_unlinked", "shipping.customer_projects_moved") == []


def test_an_address_of_a_namesake_chosen_while_the_owner_was_archived_leaves_with_his_return(env):  # noqa: F811
    client, sessions = env
    mine = create(client, NAME, inn=INN)
    good(client)
    mine = address(client, mine, "г. Тула, ул. Своя, д. 2")
    twin = address(client, create(client, NAME, inn=INN_2), PLACE)
    archive(client, mine)
    record = twin["address_records"][0]["id"]
    save_card(client, address_id=record)
    picked = ship(client, good(client, item="КБ2"))
    by_hand = head(client, ship(client, good(client, item="КБ3")), address_id=record, note="сам")
    assert card_of(client)["address_id"] == picked["address_id"] == by_hand["address_id"] == record
    said = notice(client.post(f"{URL}/{mine['id']}/restore", json={"version": card(client, mine)["version"]}))
    assert "карточек и КБ: 1; отправок:" in said and "выбрал человек" in said
    assert card_of(client)["address_id"] is None and shipment_of(client, picked["id"])["address_id"] is None
    assert shipment_of(client, by_hand["id"])["address_id"] == record  # выбрал человек в самой отправке
    ok(rewrite(client, twin))
    assert card_of(client)["shipping_point"] == shipment_of(client, picked["id"])["shipping_point"] == PLACE


def test_archive_and_return_keep_ones_own_records(env):  # noqa: F811
    client, sessions = env
    mine = create(client, NAME, inn=INN)
    good(client)
    record, shipment = chosen_everywhere(client, sessions, mine)
    create(client, NAME, inn=INN_2)
    archive(client, mine)
    ok(client.post(f"{URL}/{mine['id']}/restore", json={"version": card(client, mine)["version"]}))
    assert card_of(client)["address_id"] == item_of(client)["address_id"] == shipment_of(client, shipment["id"])["address_id"] == record


# ------------------------------------------------------------------ откуда ссылка у отправки

def claimed(client, sessions):
    """«Приборы» по ошибке отнесены к «Берёзке», и в карточке проекта выбран адрес «Берёзки»."""
    mine = address(client, address(client, create(client, NAME), PLACE), "г. Клин, ул. Своя, д. 2")
    good(client, OTHER, "Приборы")
    ok(same_as(client, mine, "Приборы"))
    first, second = (item["id"] for item in mine["address_records"])
    save_card(client, OTHER, address_id=first)
    return mine, first, second


@pytest.mark.parametrize("way", ["created", "sent_by_the_window", "refreshed", "rechosen", "rechosen_same", "chosen", "before_the_journal", "packed"])
def test_a_shipment_remembers_where_its_address_came_from(env, way, monkeypatch):  # noqa: F811
    """Взятое из карточки уходит вместе с проектом, выбранное в отправке — остаётся; о заведённой раньше журнал молчит — остаётся."""
    client, sessions = env
    if way == "before_the_journal":
        monkeypatch.setattr(application, "taken_from_card", lambda *_: {})
    mine, first, second = claimed(client, sessions)
    stock = good(client, OTHER, "Приборы", "КБ2")
    made = ship(client, stock, **({"address_id": first} if way == "sent_by_the_window" else {"address_id": second} if way == "chosen" else {}))
    if way == "refreshed":  # карточку с тех пор перевели на другой адрес, и отправка взяла его заново
        save_card(client, OTHER, address_id=second)
        made = head(client, made, refresh_delivery=True)
        assert made["address_id"] == second
    if way.startswith("rechosen"):
        made = head(client, made, address_id=first if way == "rechosen_same" else second, note="сам")
    if way == "packed":
        with sessions() as session:
            session.get(ShipmentRow, UUID(made["id"])).status = "Упакована"
            session.commit()
    before = shipment_of(client, made["id"])
    said = notice(take_back(client, mine, "Приборы"))
    after = shipment_of(client, made["id"])
    if way in ("created", "sent_by_the_window", "refreshed"):
        assert (after["address_id"], after["customer_id"], after["shipping_point"]) == (None, None, before["shipping_point"])
        assert "отправок:" in said and "выбрал человек" not in said
        ok(rewrite(client, mine))
        assert shipment_of(client, made["id"])["shipping_point"] == before["shipping_point"]
    else:
        assert after == before
        assert ("выбрал человек" in said) == (way != "packed")
    assert card_of(client, OTHER)["address_id"] is None


def test_the_named_customer_of_a_shipment_with_another_project_counts(env):  # noqa: F811
    """«Приборы» вписаны в отправку чужого проекта: ссылку поставил разбор — отмена «это он» её снимает, хотя проект никуда не уходил."""
    client, sessions = env
    mine = create(client, NAME)
    create(client, "АО «Василёк»")
    good(client, OTHER, "Приборы")
    save_card(client, OTHER, shipping_point=PLACE)
    foreign = ship(client, good(client, "905К.1", "АО «Василёк»"), customer="Приборы", shipping_point=PLACE)
    mine = ok(same_as(client, mine, "Приборы"))
    value = next(item for item in mine["unsorted"] if item["value"] == PLACE)
    ok(client.post(f"{URL}/{mine['id']}/values/{value['id']}/add", json={"version": value["version"]}))
    assert shipment_of(client, foreign["id"])["customer_id"] == mine["id"]
    said = notice(take_back(client, mine, "Приборы"))
    after = shipment_of(client, foreign["id"])
    assert (after["address_id"], after["customer_id"], after["shipping_point"]) == (None, None, PLACE) and "905К.1 · КБ1" in said


def test_a_shipment_that_appears_meanwhile_asks_to_repeat(env, monkeypatch):  # noqa: F811
    """Пока команда ждала замков, проект встал ещё в одну отправку — с проектом, который не заперт: отказ, ничего не записано."""
    client, sessions = env
    mine = create(client, NAME)
    good(client, OTHER, "Приборы")
    good(client, "905К.1", "АО «Василёк»")
    lock, before = SqlAlchemyCustomerDirectory.lock_names, dump(sessions)

    def slow(directory, keys):
        lock(directory, keys)
        monkeypatch.setattr(SqlAlchemyCustomerDirectory, "lock_names", lock)
        read = directory.shipments_read
        late = ShipmentRead(uuid4(), "ОТГ-9", "Новая", "", None, NOW, None, (OTHER, "905К.1"))
        directory.shipments_read = lambda: [*read(), late]

    monkeypatch.setattr(SqlAlchemyCustomerDirectory, "lock_names", slow)
    refused(same_as(client, mine, "Приборы"), 409, "Отправок с этими проектами стало больше: повторите действие")
    assert dump(sessions) == before
    ok(same_as(client, mine, "Приборы"))


# ------------------------------------------------------------------ два решения подряд, одна отмена

@pytest.mark.parametrize("order", ["whole", "one_by_one", "first_only"])
def test_two_decisions_on_one_name_leave_no_value_of_either_project(env, order):  # noqa: F811
    """Тёзке отдали проект 1, потом проект 2 с тем же адресом и получателем. Отменили — у него ничего чужого."""
    client, sessions = env
    twin = create(client, "ООО «Ирис»", inn=INN)
    create(client, "ООО «Ирис»", inn=INN_2)
    before = {(item["value"], item["uses"]) for item in twin["unsorted"]}
    for project in (PROJECT, OTHER):
        good(client, project, "Ирис")
        save_card(client, project, shipping_point=PLACE, contact=PERSON)
    save_card(client, PROJECT, carrier="СДЭК")
    for project in (PROJECT, OTHER):
        answer = client.post(f"{URL}/{twin['id']}/names", json={"source": "Ирис", "projects": [project]})
        assert undo_of(answer)["projects"] == [project]
    assert {item["value"] for item in card(client, twin)["unsorted"]} == {PLACE, PERSON, "СДЭК"}
    if order == "first_only":
        left = ok(take_back(client, twin, "Ирис", projects=[PROJECT]))
        assert {(item["value"], item["uses"], item["last_project"]) for item in left["unsorted"]} == {(PLACE, 1, OTHER), (PERSON, 1, OTHER)}
        return
    if order == "whole":
        ok(take_back(client, twin, "Ирис", projects=[PROJECT, OTHER]))
    else:
        for project in (PROJECT, OTHER):
            ok(take_back(client, twin, "Ирис", projects=[project]))
    now = card(client, twin)
    assert {(item["value"], item["uses"]) for item in now["unsorted"]} == before == set() and now["projects"] == []


# ------------------------------------------------------------------ правка записи: кто остался прежним

def test_the_journal_names_the_papers_a_record_edit_left(env):  # noqa: F811
    client, sessions = env
    mine = address(client, create(client, NAME), PLACE)
    good(client)
    save_card(client, address_id=mine["address_records"][0]["id"])
    made = ship(client, good(client, item="КБ2"))
    with sessions() as session:
        session.get(ShipmentRow, UUID(made["id"])).status = "Упакована"
        session.commit()
    said = notice(rewrite(client, mine))
    (_, details), = events(sessions, "shipping.customer_address_edited")
    assert details["kept_papers"] and details["kept_papers"] in said and "skipped_pickup" not in details
