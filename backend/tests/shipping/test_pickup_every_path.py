"""При самовывозе ни адрес, ни перевозчик не попадают в базу ни одним путём, а «Самовывоз» — не получатель, не адрес и не ТК
(обход 26.12.2026, INT-01, INT-02, INT-05, INT-26): доставка КБ, карточка проекта, шапка отправки, УПД, исправление истории,
заявка, упаковка, объединение. Названия и адреса выдуманы."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import func, select, update

from app.modules.shipping.address_normalize import APPLY, apply, scan
from app.modules.shipping.domain import (
    DELIVERY_FIELD_LABELS, DeliveryTerms, ItemAddressee, ProjectAddressee, ShipmentStatus, ShippingValidationError, delivery_conflicts,
)
from app.modules.shipping.infrastructure import ItemAddresseeRow, ProjectAddresseeRow, ShipmentRow
from app.shared.persistence import AuditEventRow
from tests.shipping.test_customers_master import create, ok
from tests.shipping.test_domain import good, shipment
from tests.shipping.test_item_addressees import save, view
from tests.shipping.test_project_ship import PROJECT, _body, _ship, _stock, env  # noqa: F401

PICKUP, CARRIER = DeliveryTerms.PICKUP, DeliveryTerms.CARRIER
OMSK, PERM = "г. Омск, ул. Верная, д. 1", "г. Пермь, ул. Лишняя, д. 5"
FULL = {"terms": "ДОСТАВКА ТК", "carrier": "СДЭК", "shipping_point": OMSK, "phone": "+7 900 000-00-00"}


def card(client, **fields):
    version = client.get("/api/shipping/project-addressee", params={"project": PROJECT}).json()["addressee"]["version"]
    answer = client.put("/api/shipping/project-addressee", json={"project": PROJECT, "version": version, **fields})
    assert answer.status_code == 200, answer.text
    return answer.json()


def rows(sessions, table):
    with sessions() as session:
        return list(session.scalars(select(table)))


def item_row(sessions, index="КБ1"):
    (row,) = [row for row in rows(sessions, ItemAddresseeRow) if row.item_index == index]
    return row


# ------------------------------------------------------------------ доставка КБ

def test_the_old_form_leaves_no_hidden_address_behind_an_inherited_pickup(env):  # noqa: F811
    """Повтор прогона 28: самовывоз у проекта, КБ открыли, набрали доставку и вернули «Самовывоз» — форма шлёт адрес и «Самовывоз»
    перевозчиком. Проект снова с доставкой — КБ едет по адресу проекта."""
    client, sessions = env
    item = _stock(client, quantity="10")
    card(client, terms="САМОВЫВОЗ", phone="+7 900 000-00-00")
    answer = save(client, fields={"shipping_point": PERM, "carrier": "Самовывоз"})
    assert answer.status_code == 200, answer.text
    assert rows(sessions, ItemAddresseeRow) == []  # менять было нечего — и записи нет
    card(client, **FULL)
    assert view(client)["КБ1"]["effective"]["shipping_point"] == OMSK
    made = _ship(client, _body([(item, "10")], addressee_version=2))
    assert made.status_code == 200, made.text
    packed = made.json()["shipment"]
    assert (packed["terms"], packed["carrier"], packed["shipping_point"]) == ("ДОСТАВКА ТК", "СДЭК", OMSK)


@pytest.mark.parametrize("terms", ["project", "item"])
def test_a_kb_under_pickup_keeps_the_person_and_drops_the_address(env, terms):  # noqa: F811
    client, sessions = env
    _stock(client)
    card(client, **{**FULL, "terms": "САМОВЫВОЗ" if terms == "project" else "ДОСТАВКА ТК"})
    fields = {"contact": "Петров Пётр", "shipping_point": PERM, "carrier": "СДЭК", **({"terms": "САМОВЫВОЗ"} if terms == "item" else {})}
    answer = save(client, fields=fields)
    assert answer.status_code == 200, answer.text
    assert answer.json()["warnings"] == ["Самовывоз: перевозчик и адрес не сохраняются"]
    row = item_row(sessions)
    assert (row.contact, row.shipping_point, row.carrier) == ("Петров Пётр", "", "")
    assert row.override_fields == ("contact" if terms == "project" else "contact,terms")


def test_a_kb_put_on_pickup_loses_its_own_address_and_comes_back_with_the_projects_one(env):  # noqa: F811
    client, sessions = env
    _stock(client)
    card(client, **FULL)
    assert save(client, fields={"shipping_point": PERM, "carrier": "Деловые линии"}).status_code == 200
    assert save(client, version=1, fields={"terms": "САМОВЫВОЗ"}).status_code == 200
    row = item_row(sessions)
    assert (row.terms, row.shipping_point, row.carrier, row.override_fields) == ("САМОВЫВОЗ", "", "", "terms")
    assert save(client, version=2, fields={"terms": "ДОСТАВКА ТК"}).status_code == 200
    item = view(client)["КБ1"]
    assert (item["effective"]["shipping_point"], item["provenance"]["shipping_point"]) == (OMSK, "project")


def test_a_kb_returned_to_the_projects_pickup_drops_its_own_address(env):  # noqa: F811
    client, sessions = env
    _stock(client)
    card(client, terms="САМОВЫВОЗ")
    assert save(client, fields={"terms": "ДОСТАВКА ТК", "shipping_point": PERM, "carrier": "СДЭК"}).status_code == 200
    assert item_row(sessions).shipping_point == PERM
    assert save(client, version=1, inherit=["terms"]).status_code == 200
    row = item_row(sessions)
    assert (row.terms, row.shipping_point, row.carrier, row.override_fields) == (None, "", "", "")


def test_a_directory_address_is_not_linked_to_a_kb_under_the_projects_pickup(env):  # noqa: F811
    client, sessions = env
    _stock(client)
    customer = create(client, "Заказчик")
    added = ok(client.post(f"/api/shipping/customers/{customer['id']}/addresses", json={"text": PERM}))["address_records"][-1]
    card(client, terms="САМОВЫВОЗ")
    assert save(client, fields={"address_id": added["id"], "contact": "Петров Пётр"}).status_code == 200
    row = item_row(sessions)
    assert (row.address_id, row.shipping_point, row.override_fields) == (None, "", "contact")


def test_the_projects_pickup_takes_the_kbs_own_addresses_with_it_and_says_so(env):  # noqa: F811
    client, sessions = env
    _stock(client); _stock(client, "КБ2")
    card(client, **FULL)
    save(client, fields={"shipping_point": PERM, "carrier": "ПЭК", "contact": "Петров Пётр"})
    save(client, "КБ2", fields={"terms": "ДОСТАВКА ТК", "shipping_point": PERM, "carrier": "Деловые линии"})  # своя доставка — остаётся
    said = card(client, terms="САМОВЫВОЗ")["warnings"]
    assert said == ["Самовывоз: убрано своё у КБ1 — адрес доставки, перевозчик", "Своя доставка остаётся у КБ2 — адрес доставки, перевозчик, способ доставки"]
    one, two = item_row(sessions), item_row(sessions, "КБ2")
    assert (one.version, one.shipping_point, one.override_fields) == (2, "", "contact")
    assert (two.version, two.shipping_point, two.carrier) == (1, PERM, "Деловые линии")
    with sessions() as session:
        events = [row for row in session.scalars(select(AuditEventRow)) if row.event_type == "shipping.item_addressee_set"]
    assert len(events) == 3
    (dropped,) = [row for row in events if row.details.get("reason")]
    # Что было — в журнале: вернуть проекту доставку и адрес КБ можно по нему.
    assert dropped.actor_name == "Администратор"
    assert {key: dropped.details[key] for key in ("project", "item_index", "before_shipping_point", "after_shipping_point", "before_carrier", "after_carrier")} == {
        "project": PROJECT, "item_index": "КБ1", "before_shipping_point": PERM, "after_shipping_point": "", "before_carrier": "ПЭК", "after_carrier": ""}
    card(client, note="ещё раз")  # условие не менялось — доставка КБ не тронута и слов нет
    assert item_row(sessions).version == 2


def test_stored_hidden_addresses_are_named_and_never_repaired_by_themselves(env):  # noqa: F811
    """Записанное до правила никто сам не чистит: комментарий в карточке его не меняет, а возврат проекта к доставке его называет."""
    client, sessions = env
    _stock(client)
    card(client, terms="САМОВЫВОЗ")
    with sessions() as session:
        session.add(ItemAddresseeRow(project_key=PROJECT, item_index="КБ1", version=1, receiver="", contact="", phone="", terms=None, upd_type=None,
                                     shipping_point=PERM, carrier="Самовывоз", override_fields="carrier,shipping_point", updated_by="", updated_at=datetime(2026, 12, 1)))
        session.commit()
    assert card(client, note="комментарий")["warnings"] == []
    assert item_row(sessions).shipping_point == PERM
    assert card(client, **FULL)["warnings"] == ["Своя доставка остаётся у КБ1 — адрес доставки, перевозчик"]
    assert item_row(sessions).shipping_point == PERM
    # Снять можно одним действием: «как в проекте».
    assert save(client, version=1, inherit=["shipping_point", "carrier"]).status_code == 200
    assert view(client)["КБ1"]["effective"]["shipping_point"] == OMSK


def test_an_unchanged_kb_save_writes_nothing(env):  # noqa: F811
    client, sessions = env
    _stock(client)
    card(client, **FULL)
    save(client, fields={"contact": "Петров Пётр", "shipping_point": PERM})
    again = save(client, version=1, fields={"contact": "Петров Пётр", "shipping_point": PERM})
    assert again.status_code == 200 and again.json()["warnings"] == []
    assert item_row(sessions).version == 1


def test_the_kb_answer_carries_what_the_project_would_give(env):  # noqa: F811
    client, _sessions = env
    _stock(client)
    card(client, **FULL)
    save(client, fields={"shipping_point": PERM})
    item = view(client)["КБ1"]
    assert item["provenance"]["shipping_point"] == "item"
    assert (item["project_values"]["shipping_point"], item["project_values"]["receiver"]) == (OMSK, "Заказчик")


# ------------------------------------------------------------------ карточка и отправка

def test_a_stored_hidden_address_does_not_come_back_when_pickup_is_switched_off(env):  # noqa: F811
    """Старая карточка с самовывозом и адресом, которого никто не видит: сменили способ — адрес пуст, а не чужой."""
    client, sessions = env
    _stock(client)
    card(client, terms="САМОВЫВОЗ")
    with sessions() as session:
        session.execute(update(ProjectAddresseeRow).values(shipping_point=PERM, carrier="ПЭК"))
        session.commit()
    now = card(client, terms="ДОСТАВКА ТК")["addressee"]
    assert (now["shipping_point"], now["carrier"]) == ("", "") and "адрес доставки" in now["dispatch_gaps"]
    assert rows(sessions, ProjectAddresseeRow)[0].shipping_point == ""


def test_a_shipment_leaving_pickup_shows_no_address_nobody_typed():
    old = replace(shipment(good()), shipping_point=PERM, carrier="ПЭК", status=ShipmentStatus.PACKED, delivery_snapshot_at=datetime(2026, 12, 1))
    assert old.terms == PICKUP
    now = old.edit_head({"terms": CARRIER}, None)
    assert (now.terms, now.shipping_point, now.carrier) == (CARRIER, "", "")
    typed = old.edit_head({"terms": CARRIER, "shipping_point": OMSK, "carrier": "СДЭК"}, None)
    assert (typed.shipping_point, typed.carrier) == (OMSK, "СДЭК")


def test_a_project_leaving_pickup_does_not_reveal_an_old_address_unless_it_is_printed():
    """Старая отправка без снимка идёт за карточкой: карточку вернули к доставке. Скрытый адрес не всплывает; на выданной бумаге
    он уже напечатан — там остаётся (бумага сама не меняется)."""
    card_now = ProjectAddressee(PROJECT, terms=CARRIER, shipping_point=OMSK, carrier="СДЭК")
    old = replace(shipment(good()), shipping_point=PERM, inherited=frozenset({"terms", "carrier"}))
    assert (old.follow(card_now).terms, old.follow(card_now).shipping_point) == (CARRIER, "")
    assert replace(old, status=ShipmentStatus.PACKED, pl_number="PL-1").follow(card_now).shipping_point == PERM


def test_the_upd_does_not_bring_the_cards_address_into_a_pickup():
    """Старая отправка без снимка: свои условия — самовывоз, адрес шёл за карточкой. Запись № УПД адреса не приносит."""
    old = replace(shipment(good()), shipping_point="", inherited=frozenset({"shipping_point", "carrier"}))
    now = old.update_documents(upd_type=old.upd_type, upd_number="77", upd_date=None, upd_url="", track_number="",
                               card=ProjectAddressee(PROJECT, terms=CARRIER, shipping_point=OMSK, carrier="СДЭК"))
    assert (now.upd_number, now.shipping_point, now.carrier) == ("77", "", "")


# ------------------------------------------------------------------ исправление истории

def _left(terms=PICKUP, **own):
    return replace(shipment(good(), terms=terms), status=ShipmentStatus.SHIPPED, **own)


@pytest.mark.parametrize("field,value", [("shipping_point", "г. Тестов, Адресная 9"), ("carrier", "СДЭК")])
def test_history_of_a_pickup_takes_no_address_and_no_carrier(field, value):
    with pytest.raises(ShippingValidationError, match="Самовывоз"):
        _left().correct_history({field: value})
    stored = _left(**{field: "записано до правила"})
    assert getattr(stored.correct_history({field: ""}), field) == ""  # убрать можно
    assert stored.correct_history({field: "записано до правила", "phone": ""}).phone == ""  # прежнее вместе с другим полем проходит
    assert getattr(_left(CARRIER).correct_history({field: value}), field) == value


def test_history_correction_of_a_pickup_is_refused_by_the_server(env):  # noqa: F811
    client, sessions = env
    item = _stock(client)
    card(client, terms="САМОВЫВОЗ", phone="+7 900 000-00-00")
    made = _ship(client, _body([(item, "6")], addressee_version=1)).json()["shipment"]
    with sessions() as session:
        session.execute(update(ShipmentRow).values(status="Отгружена"))
        session.commit()
    url = f"/api/shipping/shipments/{made['id']}/history-correction"
    body = {"version": made["version"], "reason": "ошибка", "source": "накладная"}
    refused = client.post(url, json={**body, "shipping_point": "г. Тестов, Адресная 9", "carrier": "СДЭК"})
    assert refused.status_code == 422 and "Самовывоз" in refused.json()["detail"]
    assert rows(sessions, ShipmentRow)[0].shipping_point == ""
    assert client.post(url, json={**body, "phone": "+7 900 000-00-02"}).status_code == 200


def test_the_normalizer_still_respells_an_old_pickup():
    """`address_normalize` переписывает только написание уже записанного: новый отказ его не касается."""
    old = _left(shipping_point="г Тула,ул Мира 1")
    assert old.correct_history({"shipping_point": "г. Тула, ул. Мира 1"}, respelling=True).shipping_point == "г. Тула, ул. Мира 1"
    with pytest.raises(ShippingValidationError):
        _left(shipping_point="").correct_history({"shipping_point": "г. Тула"}, respelling=True)


# ------------------------------------------------------------------ упаковка в отправку и объединение

def test_a_pickup_and_a_delivery_never_share_a_shipment():
    pickup = shipment(good())
    nowhere = replace(pickup, terms=None)
    assert "способ доставки" in delivery_conflicts(pickup.delivery(), {"terms": None, "shipping_point": OMSK})
    assert "способ доставки" in delivery_conflicts({"terms": None, "carrier": "СДЭК"}, pickup.delivery())
    assert delivery_conflicts(pickup.delivery(), nowhere.delivery()) == ()
    # Скрытый адрес старого самовывоза никуда не переезжает и ничему не мешает.
    old = replace(pickup, shipping_point=PERM)
    assert delivery_conflicts(old.delivery(), nowhere.delivery()) == ()
    assert nowhere._delivery_filled(old.delivery()).shipping_point == ""
    assert nowhere._delivery_filled(old.delivery()).terms == PICKUP


CASES = json.loads((Path(__file__).resolve().parents[3] / "frontend" / "src" / "__fixtures__" / "deliveryConflicts.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["case"])
def test_the_server_and_the_pack_window_share_one_table_of_conflicts(case):
    """Та же таблица проходит через `deliveryConflicts.ts` (`deliveryConflicts.test.ts`): окно не предложит того, что сервер отвергнет."""
    differ = [label for key, label in DELIVERY_FIELD_LABELS.items() if key in case["differ"]]
    assert list(delivery_conflicts(case["ours"], case["theirs"])) == differ
    assert list(delivery_conflicts(case["theirs"], case["ours"])) == differ


def test_a_no_data_dash_never_becomes_the_address_of_a_pickup():
    pickup = shipment(good())
    dash = replace(pickup, terms=None, shipping_point="—", carrier="—")
    assert (pickup._delivery_filled(dash.delivery()).shipping_point, dash._delivery_filled(pickup.delivery()).shipping_point) == ("", "")
    legacy = replace(pickup, terms=None, carrier="Самовывоз", shipping_point=PERM)
    joined = legacy._delivery_filled(pickup.delivery())
    assert (joined.terms, joined.carrier, joined.shipping_point) == (PICKUP, "", "")


# ------------------------------------------------------------------ «Самовывоз» — способ доставки

WORDS = ["Самовывоз", "самовывоз", " САМО ВЫВОЗ ", "«Самовывоз»."]


@pytest.mark.parametrize("word", WORDS)
@pytest.mark.parametrize("field", ["contact", "shipping_point", "carrier"])
def test_pickup_is_not_a_recipient_an_address_or_a_carrier(field, word):
    delivery = shipment(good(), terms=CARRIER)
    project = ProjectAddressee(PROJECT, terms=CARRIER)
    writers = {
        "отправка": lambda: delivery.edit_head({field: word}, None), "карточка": lambda: project.edit({field: word}),
        "КБ": lambda: ItemAddressee(PROJECT, "КБ1").edit({field: word}, (), card=project),
        "история": lambda: _left(CARRIER).correct_history({field: word}),
    }
    for name, write in writers.items():
        with pytest.raises(ShippingValidationError, match="Самовывоз — способ доставки"):
            write()
            pytest.fail(name)


@pytest.mark.parametrize("field", ["contact", "shipping_point", "carrier"])
def test_a_stored_pickup_word_stays_until_somebody_changes_it(field):
    old = replace(shipment(good(), terms=CARRIER), **{field: "Самовывоз"})
    assert getattr(old.edit_head({field: "самовывоз ", "note": "x"}, None), field).casefold().strip() == "самовывоз"
    project = ProjectAddressee(PROJECT, terms=CARRIER, **{field: "Самовывоз"})
    assert getattr(project.edit({field: "Самовывоз", "note": "x"}), field) == "Самовывоз"
    item = ItemAddressee(PROJECT, "КБ1", overridden=frozenset({field}), **{field: "Самовывоз"})
    assert getattr(item.edit({field: "Самовывоз", "phone": ""}, (), card=ProjectAddressee(PROJECT, terms=CARRIER)), field) == "Самовывоз"
    assert getattr(replace(old, status=ShipmentStatus.SHIPPED).correct_history({field: "Самовывоз", "phone": ""}), field) == "Самовывоз"


@pytest.mark.parametrize("text", ["г. Тула, терминал ТК, самовывоз с терминала", "г. Тула, ул. Мира, д. 1, пункт самовывоза СДЭК", "сами заберут в пятницу"])
def test_the_word_inside_a_text_is_asked_about_and_kept(env, text):  # noqa: F811
    client, sessions = env
    item = _stock(client)
    asked = [f"«{text}» — это адрес доставки? Если груз забирает сам заказчик, выберите условие «Самовывоз»"]
    assert card(client, **{**FULL, "shipping_point": text})["warnings"] == asked
    assert rows(sessions, ProjectAddresseeRow)[0].shipping_point == text
    assert save(client, fields={"shipping_point": text}).json()["warnings"] == asked
    made = _ship(client, _body([(item, "6")], addressee_version=1)).json()["shipment"]
    assert made["shipping_point"] == text
    url = f"/api/shipping/shipments/{made['id']}/head"
    assert client.put(url, json={"version": made["version"], "shipping_point": text + ", 2"}).json()["warnings"][0].startswith("«")
    assert card(client, note="комментарий")["warnings"] == []  # не менял — не спрашиваем


def test_the_kb_and_the_shipment_accept_what_the_card_already_says(env):  # noqa: F811
    """Старое «Самовывоз» получателем стоит в карточке: КБ и отправка, куда его прислала форма, проходят как раньше."""
    client, sessions = env
    item = _stock(client)
    card(client, **FULL)
    made = _ship(client, _body([(item, "6")], addressee_version=1)).json()["shipment"]
    with sessions() as session:
        session.execute(update(ProjectAddresseeRow).values(contact="Самовывоз"))
        session.commit()
    assert save(client, fields={"contact": "Самовывоз"}).status_code == 200
    head = client.put(f"/api/shipping/shipments/{made['id']}/head", json={"version": made["version"], "contact": "Самовывоз"})
    assert head.status_code == 200, head.text


@pytest.mark.parametrize("terms", ["ДОСТАВКА ТК", None])
def test_the_normalizer_respells_an_old_pickup_word_as_before(env, terms):  # noqa: F811
    """Автоматический прогон: «само вывоз» → «Самовывоз» перевозчиком — та же запись, новой ошибки в отчёте нет."""
    client, sessions = env
    item = _stock(client)
    card(client, **FULL)
    _ship(client, _body([(item, "6")], addressee_version=1))
    with sessions() as session:
        for table in (ProjectAddresseeRow, ShipmentRow):
            session.execute(update(table).values(terms=terms, carrier="само вывоз"))
        session.commit()
    with sessions() as session:
        changes, _ = scan(session)
    assert [(change.table, change.new) for change in changes if change.field == "carrier" and change.status == APPLY] == [
        ("shipping_project_addressees", "Самовывоз"), ("shipments", "Самовывоз")]
    apply(sessions, changes, datetime(2026, 12, 27, 9))
    assert not [change.status for change in changes if change.status.startswith("ошибка")]
    assert (rows(sessions, ProjectAddresseeRow)[0].carrier, rows(sessions, ShipmentRow)[0].carrier) == ("Самовывоз", "Самовывоз")


def test_an_old_card_without_terms_keeps_the_kbs_addresses(env):  # noqa: F811
    """Карточка «условий нет, перевозчик «Самовывоз»»: правка комментария ничего не снимает — и когда прежний экран прислал
    вместе с ним условие, которого человек не менял."""
    client, sessions = env
    _stock(client)
    card(client, **FULL)
    save(client, fields={"shipping_point": PERM, "carrier": "ПЭК"})
    with sessions() as session:
        session.execute(update(ProjectAddresseeRow).values(terms=None, carrier="Самовывоз", shipping_point=""))
        session.commit()
        before = session.scalar(select(func.count()).select_from(AuditEventRow).where(AuditEventRow.event_type == "shipping.item_addressee_set"))
    for fields in ({"note": "комментарий"}, {"note": "ещё", "terms": "САМОВЫВОЗ"}):
        assert card(client, **fields)["warnings"] == []
        row = item_row(sessions)
        assert (row.version, row.shipping_point, row.carrier) == (1, PERM, "ПЭК")
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(AuditEventRow).where(AuditEventRow.event_type == "shipping.item_addressee_set")) == before


def test_the_pickup_label_of_an_old_screen_still_saves(env):  # noqa: F811
    """Прежние экраны вместе с «Самовывоз» шлют перевозчика «Самовывоз»: это метка условия, а не перевозчик."""
    client, sessions = env
    item = _stock(client)
    assert card(client, terms="САМОВЫВОЗ", carrier="Самовывоз", phone="+7 900 000-00-00")["warnings"] == []
    made = _ship(client, _body([(item, "6")], addressee_version=1)).json()["shipment"]
    head = client.put(f"/api/shipping/shipments/{made['id']}/head", json={"version": made["version"], "carrier": "Самовывоз", "contact": "Петров Пётр"})
    assert head.status_code == 200, head.text
    assert (rows(sessions, ShipmentRow)[0].carrier, rows(sessions, ProjectAddresseeRow)[0].carrier) == ("", "")


@pytest.mark.parametrize("field", ["contact", "shipping_point", "carrier"])
def test_a_request_refuses_a_typed_pickup_word_and_takes_a_stored_one(env, field):  # noqa: F811
    """Вписали в заявку — отказ, ничего не заведено; давно записанное в карточке заявку и упаковку не останавливает."""
    client, sessions = env
    item = _stock(client)
    card(client, **FULL)
    line = {"lines": [{"good_id": item["id"], "quantity": "1"}]}
    refused = client.post("/api/shipping/shipments", json={field: "Самовывоз", **line})
    assert refused.status_code == 422 and "Самовывоз — способ доставки" in refused.json()["detail"]
    assert rows(sessions, ShipmentRow) == []
    with sessions() as session:
        session.execute(update(ProjectAddresseeRow).values(**{field: "Самовывоз"}))
        session.commit()
    # Окно заявки шлёт подставленное из карточки вместе с заявкой — и пустым, и текстом.
    prefilled = client.post("/api/shipping/shipments", json={"receiver": "Заказчик", "contact": "", field: "Самовывоз", **line})
    assert prefilled.status_code == 200, prefilled.text
    assert client.post("/api/shipping/shipments", json=line).status_code == 200
    assert {getattr(row, field) for row in rows(sessions, ShipmentRow)} == {"Самовывоз"}


@pytest.mark.parametrize(("terms", "asks"), [(None, True), ("ДОСТАВКА ТК", True), ("САМОВЫВОЗ", False)])
def test_a_request_asks_about_the_word_inside_an_address(env, terms, asks):  # noqa: F811
    """«+ Заявка»: «самовывоз с терминала» — вопрос, как у шапки отправки и карточки проекта, а не отказ: заявка заведена."""
    client, sessions = env
    item = _stock(client)
    text = "г. Тула, терминал ТК, самовывоз с терминала"
    made = client.post("/api/shipping/shipments", json={"terms": terms, "shipping_point": text, "lines": [{"good_id": item["id"], "quantity": "1"}]})
    assert made.status_code == 200, made.text
    question = f"«{text}» — это адрес доставки? Если груз забирает сам заказчик, выберите условие «Самовывоз»"
    assert made.json()["warnings"] == ([question] if asks else ["Самовывоз: перевозчик и адрес не сохраняются"])
    assert rows(sessions, ShipmentRow)[0].shipping_point == (text if asks else "")
    plain = client.post("/api/shipping/shipments", json={"terms": terms, "lines": [{"good_id": item["id"], "quantity": "1"}]})
    assert plain.json()["warnings"] == []  # адреса не писали — не спрашиваем


@pytest.mark.parametrize("terms", [None, "ДОСТАВКА ТК", "САМОВЫВОЗ"])
@pytest.mark.parametrize("words", [{"shipping_point": "Самовывоз"}, {"contact": "самовывоз"}, {"shipping_point": "САМОВЫВОЗ", "contact": "Самовывоз", "carrier": "Самовывоз"}])
def test_the_old_cards_of_the_shop_work_as_before(env, terms, words):  # noqa: F811
    """Такие карточки есть в работе («самовывоз» записан адресом или получателем): окно заявки шлёт всё, что подставило из карточки,
    — заявка, упаковка и правка соседнего поля проходят, записанное не переписано."""
    client, sessions = env
    first, second = _stock(client), _stock(client, "КБ2")
    card(client, phone="+7 900 000-00-00", receiver="ООО «Ромашка»")
    with sessions() as session:
        session.execute(update(ProjectAddresseeRow).values(terms=terms, **words))
        session.commit()
    shown = client.get("/api/shipping/project-addressee", params={"project": PROJECT}).json()["addressee"]
    prefilled = {key: shown[key] for key in ("receiver", "shipping_point", "contact", "phone", "terms", "carrier", "upd_type")}
    made = client.post("/api/shipping/shipments", json={**prefilled, "lines": [{"good_id": first["id"], "quantity": "1"}]})
    assert made.status_code == 200, made.text
    head = client.put(f"/api/shipping/shipments/{made.json()['shipment']['id']}/head", json={"version": made.json()["shipment"]["version"], "note": "x", **prefilled})
    assert head.status_code == 200, head.text
    packed = _ship(client, _body([(second, "6")], addressee_version=1))
    assert packed.status_code == 200, packed.text
    assert card(client, note="комментарий")["addressee"]["contact"] == words.get("contact", "")
    row = rows(sessions, ProjectAddresseeRow)[0]
    if terms != "САМОВЫВОЗ":  # у самовывоза карточка чистит адрес при любой правке — так и было
        assert {key: getattr(row, key) for key in words} == words


def test_a_request_takes_the_old_pickup_of_a_card_without_terms(env):  # noqa: F811
    """Старая карточка: условий нет, перевозчик «Самовывоз», получатель «Самовывоз» у КБ — заявка из окна проходит."""
    client, sessions = env
    item = _stock(client)
    card(client, phone="+7 900 000-00-00")
    save(client, fields={"contact": "Петров Пётр"})
    with sessions() as session:
        session.execute(update(ProjectAddresseeRow).values(carrier="Самовывоз"))
        session.execute(update(ItemAddresseeRow).values(contact="Самовывоз"))
        session.commit()
    made = client.post("/api/shipping/shipments", json={"carrier": "Самовывоз", "contact": "Самовывоз", "lines": [{"good_id": item["id"], "quantity": "1"}]})
    assert made.status_code == 200, made.text


def test_a_request_drops_the_address_of_the_projects_pickup_and_says_so(env):  # noqa: F811
    client, sessions = env
    item = _stock(client)
    card(client, terms="САМОВЫВОЗ", phone="+7 900 000-00-00")
    made = client.post("/api/shipping/shipments", json={"shipping_point": PERM, "carrier": "СДЭК", "lines": [{"good_id": item["id"], "quantity": "1"}]})
    assert made.status_code == 200, made.text
    assert made.json()["warnings"] == ["Самовывоз: перевозчик и адрес не сохраняются"]
    row = rows(sessions, ShipmentRow)[0]
    assert (row.terms, row.shipping_point, row.carrier) == ("САМОВЫВОЗ", "", "")
