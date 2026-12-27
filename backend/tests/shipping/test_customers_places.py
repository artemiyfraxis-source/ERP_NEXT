"""ГДЕ СТОИТ ПРОЕКТ: ровно в одном месте — в карточке действующего заказчика, в «Названиях без заказчика» или в «Убрано» («не
заказчик»), — и у того, кого
даёт правило чтения. Перебор: положение × первая команда × вторая команда; после каждой ответ API сверяется с моделью, которая
читает голые строки таблиц и о коде справочника не знает. Заказчики выдуманы."""

import sqlite3
from collections import Counter
from datetime import timedelta
from itertools import count
from uuid import UUID, uuid4

import pytest
from anyio.from_thread import start_blocking_portal
from sqlalchemy import select

from app.modules.shipping.customers import customer_key, is_generic_name, matching_inn
from app.modules.shipping.customers_infrastructure import CustomerAddressRow, CustomerNameRow, CustomerProjectRow, CustomerRow, CustomerUseRow, DismissedNameRow
from app.modules.shipping.infrastructure import FinishedGoodRow, ItemAddresseeRow, ProjectAddresseeRow, ShipmentLineRow, ShipmentRow
from app.shared.persistence import AuditEventRow
from tests.shipping.test_customers_master import INN, INN_2, INN_IP, NOW, URL, create, edit, env, ok, ship  # noqa: F401
from tests.shipping.test_customers_names import from_name, good, same_as


@pytest.fixture(autouse=True)
def one_loop(env):  # noqa: F811
    """Перебор шлёт десятки тысяч запросов: один цикл событий на тест, а не новый на каждый запрос (на Windows они исчерпывают
    порты loopback, и прогон встаёт)."""
    client, _ = env
    with start_blocking_portal(**client.async_backend) as portal:
        client.portal = portal
        yield
        client.portal = None


BARE = "ООО «Ромашка»"
TEXTS = {"1": BARE, "2": f"{BARE}, ИНН {INN}", "3": f"{BARE}, ИНН {INN_2}", "4": f"Ромашка, ИНН {INN_IP}"}


def registered(client):
    """Проекты, заведённые приходом: у кого название нашлось, те привязаны."""
    for number, text in TEXTS.items():
        good(client, f"96{number}К.1", text)


def queued(sessions):
    """Проекты из расчёта: связи нет ни у одного. И отправки с названием и без."""
    with sessions() as session:
        session.add_all([FinishedGoodRow(id=uuid4(), version=1, project=f"95{number}К.1", item_index="КБ1", customer=text, article="", name="Жгут",
                                         ordered=1, unit="шт", accepted=0, shipped=0, note="") for number, text in TEXTS.items()])
        session.commit()


def shipped(sessions, recorded):
    ship(sessions, "ОТГ-1", "951К.1", status="Новая", day=1)
    ship(sessions, "ОТГ-2", "961К.1", day=2)
    ship(sessions, "ОТГ-3", "961К.1", "963К.1", day=3)
    ship(sessions, "ОТГ-4", "952К.1", customer_id=recorded, day=4)
    ship(sessions, "ОТГ-5", "961К.1", status="Отменена", day=5)
    texts = {"ОТГ-1": BARE, "ОТГ-2": TEXTS["2"], "ОТГ-3": "", "ОТГ-4": BARE, "ОТГ-5": "Отменённая"}
    with sessions() as session:
        for row in session.scalars(select(ShipmentRow)):
            row.customer, row.receiver = texts[row.number], "Склад"
        session.commit()


# ВСЕ, кто держит адрес проекта: карточка, КБ и отправки. (вид, статус, отметка разбора, вписан ли заказчик, что в её журнале)
SHIPPED_HOLDERS = (
    ("разбор", "Новая", True, False, ()), ("разбор, вписан", "Новая", True, True, ()), ("человек", "Новая", False, False, ()),
    ("упакована", "Упакована", True, False, ()),
    # Адрес взят из карточки: при заведении, «Обновить доставку» (карточка с тех пор другая) — и выбран потом заново человеком.
    ("из карточки", "Новая", False, False, ("created",)), ("обновлена из карточки", "Новая", False, False, ("old", "refreshed")),
    ("перевыбрана", "Новая", False, False, ("created", "chosen")), ("упакована из карточки", "Упакована", False, False, ("created",)))
UNTOUCHED = ("человек", "упакована", "перевыбрана", "вписан другой")
ANOTHER = "АО «Пихта»"  # заказчик, вписанный в отправку чужого проекта: адрес — его, ссылку поставил разбор
TAKEN = ("из карточки", "обновлена из карточки")
moments = count(1)


def _journal(session, row, record, steps):
    """Журнал отправки, каким его пишут `_create_shipment` и `edit_shipment_head`."""
    taken = {"card_record_ids": {"address_id": str(record)}}
    for step in steps:
        event_type, details = {
            "created": ("shipping.created", taken), "old": ("shipping.created", {"card_record_ids": {"address_id": str(uuid4())}}),
            "refreshed": ("shipping.head_edited", {"fields": ["shipping_point"], "refresh_delivery": True, **taken}),
            "chosen": ("shipping.head_edited", {"fields": ["address_id"], "refresh_delivery": False})}[step]
        session.add(AuditEventRow(id=uuid4(), aggregate_id=row.id, event_type=event_type, actor_id=uuid4(), actor_name="Менеджер", actor_department="",
                                  occurred_at=NOW + timedelta(microseconds=next(moments)), details=details))


def _holding_shipment(session, project, text, kind, status, mark, typed, journal, record, value, who):
    """Отправка проекта со ссылкой на запись; отпущенную разбором прежнюю — снова к нынешнему заказчику, как после нового разбора."""
    number = f"{kind} {project}"
    row = session.scalar(select(ShipmentRow).where(ShipmentRow.number == number))
    if row is None:
        good_id = session.scalar(select(FinishedGoodRow.id).where(FinishedGoodRow.project == project))
        row = ShipmentRow(id=uuid4(), number=number, version=1, created_at=NOW, status=status, customer=text if typed else "", receiver="Склад",
                          shipping_point="", delivery_snapshot_at=NOW, **dict.fromkeys((
                              "contact", "phone", "carrier", "upd_number", "upd_url", "pl_number", "dn_number", "track_number", "manager", "note"), ""))
        session.add(row)
        session.flush()
        session.add(ShipmentLineRow(id=uuid4(), shipment_id=row.id, finished_good_id=good_id, position=0, project=project, item_index="КБ1", article="",
                                    name="Жгут", requested=1, picked=0, unit="шт"))
    if row.address_id is None:
        row.customer_id, row.address_id, row.shipping_point = who, record, f"г. Тула, дом {who}"
        row.address_value_id = value if mark else None
        _journal(session, row, record, journal)


def _another(session):
    """«Пихта» со своим адресом, разобранным из накопленного, и по отправке с её названием в каждом из проектов."""
    if session.scalar(select(CustomerRow.id).where(CustomerRow.name == ANOTHER)) is not None:
        return
    who, record, value = uuid4(), uuid4(), uuid4()
    session.add(CustomerRow(id=who, name=ANOTHER, name_key=customer_key(ANOTHER), last_project="", created_at=NOW, updated_at=NOW, version=1))
    session.flush()
    session.add_all([CustomerNameRow(customer_id=who, name_key=customer_key(ANOTHER), name=ANOTHER, created_at=NOW),
                     CustomerAddressRow(id=record, customer_id=who, text=f"г. Тула, дом {who}", key=str(who), is_main=False, created_at=NOW, version=1)])
    session.flush()
    session.add(CustomerUseRow(id=value, customer_id=who, kind="address", key=str(who), value=f"г. Тула, дом {who}", extra="", uses=1, last_used_at=NOW,
                               last_project="", decision="added", address_id=record, decided_at=NOW, decided_by="Менеджер", version=1))
    session.flush()
    for project in sorted(set(HELD) & set(session.scalars(select(FinishedGoodRow.project)))):
        _holding_shipment(session, project, ANOTHER, "вписан другой", "Новая", True, True, (), record, value, who)


def referred(sessions):
    """У каждого проекта, который стоит у своего действующего заказчика, все, кто держит адрес, взяли его из справочника: карточка, КБ,
    неупакованные отправки (разбором и выбором человека) и упакованная. Уже стоящих ссылок не трогает."""
    with sessions() as session:
        _another(session)
        session.commit()
    model = Model(sessions)
    with sessions() as session:
        places = {row.customer_id: row.id for row in session.scalars(select(CustomerAddressRow))}
        values = {row.customer_id: row.id for row in session.scalars(select(CustomerUseRow)) if row.decision == "added"}
        for project, text in model.texts.items():
            who = model.links.get(project)
            if not model.live(who) or not model.calls_himself(who, text):
                continue
            if who not in places:
                places[who] = uuid4()
                session.add(CustomerAddressRow(id=places[who], customer_id=who, text=f"г. Тула, дом {who}", key=str(who), is_main=False, created_at=NOW, version=1))
                values[who] = uuid4()
                session.flush()
                session.add(CustomerUseRow(id=values[who], customer_id=who, kind="address", key=str(who), value=f"г. Тула, дом {who}", extra="", uses=1,
                                           last_used_at=NOW, last_project="", decision="added", address_id=places[who], decided_at=NOW, decided_by="Менеджер",
                                           version=1))
                session.flush()
            blank = dict.fromkeys(("receiver", "contact", "phone", "carrier", "updated_by"), "")
            card = session.get(ProjectAddresseeRow, project)
            if card is None:
                session.add(card := ProjectAddresseeRow(project=project, version=1, shipping_point="", **blank))
            item = session.get(ItemAddresseeRow, (project, "КБ1"))
            if item is None:
                session.add(item := ItemAddresseeRow(project_key=project, item_index="КБ1", version=1, shipping_point="", override_fields="shipping_point",
                                                     updated_at=NOW, **blank))
            for row in (card, item):
                if row.address_id is None:
                    row.address_id, row.shipping_point, row.address_value_id = places[who], f"г. Тула, дом {who}", values[who]
            for holder in SHIPPED_HOLDERS if project in HELD else ():
                _holding_shipment(session, project, text, *holder, places[who], values[who], who)
        session.commit()


HELD = ("951К.1", "953К.1", "961К.1", "962К.1")  # с отправками — четыре: названия со своим ИНН, с чужим и без
SAVED = {"951К.1": "1", "961К.1": "1", "962К.1": "2"}  # проект -> его название


def _saved(client, what):
    """Сохранить данные доставки: карточку проекта, шапку отправки, ещё одну КБ. Каждый раз — с новым получателем."""
    person = f"Сохранён {uuid4().hex[:6]}"
    if what == "shipment":
        row = next(item for item in client.get("/api/shipping/shipments").json()["shipments"] if item["number"] == "ОТГ-1")
        return client.put(f"/api/shipping/shipments/{row['id']}/head", json={"version": row["version"], "contact": person})
    written = {row["project"]: row["customer"] for row in client.get("/api/shipping/goods").json()["goods"]} if what == "item" else {}
    for project, number in SAVED.items():
        body = {"project": project, "item_index": f"КБ{uuid4().hex[:6]}", "customer": written.get(project) or TEXTS[number], "name": "Жгут", "ordered": "1", "unit": "шт"} \
            if what == "item" else {"project": project, "contact": person}
        answer = client.post("/api/shipping/goods", json=body) if what == "item" else client.put("/api/shipping/project-addressee", json=body)
        assert answer.status_code == 200, answer.text
    return answer


def archive(client, row):
    return client.post(f"{URL}/{row['id']}/archive", json={"version": row["version"]})


def _holder(client, **fields):
    """Проекты держит первый, остальные появились после."""
    first = create(client, BARE, **fields)
    registered(client)
    return first


def _holder_archived(client):
    first = _holder(client, inn=INN)
    twin = create(client, BARE, inn=INN_2)
    return [ok(archive(client, first)), twin]


def dismiss(client, source):
    return client.post(f"{URL}/names-without-customer/dismiss", json={"source": source})


def _dismissed(client):
    return client.get(f"{URL}/names-without-customer").json()["dismissed"]


def _reopen(client, row):
    """Вернуть в список первое убранное; убранного нет — сначала убрать."""
    if not _dismissed(client) and (answer := dismiss(client, BARE)).status_code != 200:
        return answer
    return client.post(f"{URL}/names-without-customer/{_dismissed(client)[0]['id']}/reopen")


def take_back(client, row, source, **only):
    return client.post(f"{URL}/{row['id']}/names/remove", json={"source": source, **only})


def _there_and_back(client, row):
    """«Это он» и тут же «Отменить» — тем, что вернул сервер."""
    answer = same_as(client, row, BARE)
    undo = answer.json().get("undo")
    return take_back(client, row, **{key: value for key, value in undo.items() if value is not None}) if undo else answer


def _retyped(client, sessions, row):
    """На проекте написали другого заказчика, а потом просто сохранили карточку."""
    with sessions() as session:
        for good_row in session.scalars(select(FinishedGoodRow).where(FinishedGoodRow.project == "961К.1")):
            good_row.customer = "АО «Василёк»" if good_row.customer == BARE else BARE
        session.commit()
    return client.put("/api/shipping/project-addressee", json={"project": "961К.1", "contact": f"Сохранён {uuid4().hex[:6]}"})


def _chosen_in_cards(client, row):
    """В карточках проектов, которые у заказчика стоят, выбрали его адрес — и тех, что он показывает за архивного тёзку."""
    if not row["address_records"]:
        answer = client.post(f"{URL}/{row['id']}/addresses", json={"text": f"г. Клин, дом {row['id']}"})
        if answer.status_code != 200:
            return answer
        row = answer.json()["customer"]
    if row["archived_at"] is not None:
        return client.put(f"{URL}/{row['id']}", json={"version": row["version"], "comment": "в архиве"})
    answer = client.get(f"{URL}/{row['id']}")
    for project in row["projects"]:
        answer = client.put("/api/shipping/project-addressee", json={"project": project, "address_id": row["address_records"][0]["id"]})
        assert answer.status_code == 200, answer.text
    return answer


def _sorted_at_once(client, row):
    """«Сохранить разбор»: накопленное заказчика одним сохранением, как предложено."""
    decisions = []
    for item in row["unsorted"]:
        found = item["proposal"]
        decisions.append({"value_id": item["id"], "version": item["version"], "decision": found["decision"] or "hidden", **(
            {key: name for key, name in (("record_id", found["record_id"]), ("as_value", found["value_id"])) if name} if found["decision"] == "same" else {})})
    return client.post(f"{URL}/{row['id']}/values/sort", json={"decisions": decisions}) if decisions else client.get(f"{URL}/{row['id']}")


def _given(client, row):
    """«Это он» с `projects`: записанные за архивным, если такие есть, иначе — первый из ничьих с этим названием."""
    lent = ok(client.get(f"{URL}/{row['id']}"))["lent"]
    if lent:
        return client.post(f"{URL}/{row['id']}/names", json={"source": lent[0]["source"], "projects": lent[0]["projects"]})
    loose = client.get(f"{URL}/names-without-customer").json()["names"]
    projects = next((item["projects"][:1] for item in loose if customer_key(item["name"]) == customer_key(BARE) and not matching_inn(item["name"])), ["951К.1"])
    return client.post(f"{URL}/{row['id']}/names", json={"source": BARE, "projects": projects})


def _merged(client, row):
    """Объединить с другим действующим — тем, что стоит следующим; уже объединённую или одинокую не с кем: отказ."""
    others = [item for item in client.get(URL).json()["customers"] if item["id"] != row["id"] and item["name"] != ANOTHER]
    other = others[0]["id"] if others else row["id"]
    asked = client.get(f"{URL}/{row['id']}/merge", params={"other": other})
    if asked.status_code != 200:
        return client.post(f"{URL}/{row['id']}/restore", json={"version": row["version"]}) if asked.status_code == 422 else asked
    return client.post(f"{URL}/{row['id']}/merge", json={"other": other, "token": asked.json()["question"]["token"]})


STATES = {
    "holder": lambda client: [_holder(client, inn=INN)],
    "holder_without_inn": lambda client: [_holder(client)],
    "holder_and_twin": lambda client: [_holder(client, inn=INN), create(client, BARE, inn=INN_2)],
    "holder_renamed_and_twin": lambda client: [ok(edit(client, _holder(client, inn=INN), name="ООО «Лютик»")), create(client, BARE, inn=INN_2)],
    "holder_archived_and_twin": _holder_archived,
    "twins": lambda client: [create(client, BARE, inn=INN), create(client, BARE, inn=INN_2)],
    "formers": lambda client: [ok(edit(client, create(client, BARE, inn=inn), name=name)) for inn, name in ((INN, "ООО «Лютик»"), (INN_2, "ООО «Клевер»"))],
    "stranger": lambda client: [create(client, "АО «Василёк»")],
    "two_cards_of_one": lambda client: [_holder(client, inn=INN), create(client, "АО «Василёк»")],
    "two_cards_of_one_without_inn": lambda client: [create(client, "АО «Василёк»"), _holder(client)],
    "stranger_beside_dismissed": lambda client: [registered(client), dismiss(client, BARE), create(client, "АО «Василёк»")][2:],
}
COMMANDS = {
    "create": lambda client, row: client.post(URL, json={"name": BARE, "inn": INN_IP}),
    "create_without_inn": lambda client, row: client.post(URL, json={"name": BARE}),
    "from_name": lambda client, row: from_name(client, BARE),
    "from_name_with_inn": lambda client, row: from_name(client, TEXTS["4"], name="АО «Пион»"),
    "same": lambda client, row: same_as(client, row, BARE),
    "same_with_inn": lambda client, row: same_as(client, row, TEXTS["3"]),
    "same_projects": _given,
    "same_and_back": _there_and_back,
    "name_taken_off": lambda client, row: take_back(client, row, BARE),
    "not_customer": lambda client, row: dismiss(client, BARE),
    "not_customer_with_inn": lambda client, row: dismiss(client, TEXTS["3"]),
    "not_customer_back": _reopen,
    "rename_away": lambda client, row: edit(client, row, name="АО «Ирис»"),
    "rename_back": lambda client, row: edit(client, row, name="Ромашка"),
    "name_and_inn": lambda client, row: edit(client, row, name="АО «Ирис»", inn=INN_IP),
    "name_back_and_inn": lambda client, row: edit(client, row, name=BARE, inn=INN_2),
    "inn_set": lambda client, row: edit(client, row, inn=INN_IP),
    "inn_cleared": lambda client, row: edit(client, row, inn=None),
    "archive": archive,
    # Попутные: заказчика не касаются, а связь проекта могли увести.
    "save_card": lambda client, row: _saved(client, "card"),
    "save_shipment": lambda client, row: _saved(client, "shipment"),
    "another_item": lambda client, row: _saved(client, "item"),
    "restore": lambda client, row: client.post(f"{URL}/{row['id']}/restore", json={"version": row["version"]}),
    "address_chosen": _chosen_in_cards,
    "sorted_at_once": _sorted_at_once,
    "merged": _merged,
}
STORED = {"text_changed": _retyped}  # правят и голые строки: на проекте другой текст


class Model:
    """Правило чтения по голым строкам."""

    def __init__(self, sessions):
        with sessions() as session:
            self.people = {row.id: (row.name_key, row.inn, row.archived_at is None) for row in session.scalars(select(CustomerRow))}
            self.became = {who: UUID(key[1:]) for who, (key, *_) in self.people.items() if key[0] == "→"}  # объединённая → с кем
            self.names = {(row.customer_id, row.name_key) for row in session.scalars(select(CustomerNameRow))}
            self.links = {row.project_key: self.now(row.customer_id) for row in session.scalars(select(CustomerProjectRow))}
            self.owners = {row.id: row.customer_id for row in session.scalars(select(CustomerAddressRow))}
            self.referring = {(row.project, "карточка"): row.address_id for row in session.scalars(select(ProjectAddresseeRow)) if row.address_id} | {
                (row.project_key, row.item_index): row.address_id for row in session.scalars(select(ItemAddresseeRow)) if row.address_id}
            shipments = list(session.scalars(select(ShipmentRow).order_by(ShipmentRow.number)))
            keys = {row.shipment_id: row.project for row in session.scalars(select(ShipmentLineRow))}
            self.referring |= {(keys[row.id], row.number): row.address_id for row in shipments
                               if row.address_id and row.status == "Новая" and (row.address_value_id or row.number.startswith(TAKEN))}
            # Выбранное человеком и бумага: каждая колонка строки.
            self.kept = {row.number: tuple(repr(getattr(row, column.key)) for column in ShipmentRow.__table__.columns)
                         for row in shipments if row.number.startswith(UNTOUCHED)}
            self.paper = {number: row for number, row in self.kept.items() if number.startswith("упакована")}
            refs = {"customer_id", "address_id", "contact_id", "address_value_id", "contact_value_id"}
            self.text = {row.number: tuple(repr(getattr(row, column.key)) for column in ShipmentRow.__table__.columns if column.key not in refs) for row in shipments}
            self.written = {row.number: row.customer for row in shipments}
            self.dismissed = {(row.name_key, row.inn) for row in session.scalars(select(DismissedNameRow))}
            self.texts = {row.project: row.customer for row in session.scalars(select(FinishedGoodRow)) if row.customer}
            lines = {}
            for row in session.scalars(select(ShipmentLineRow).order_by(ShipmentLineRow.position)):
                lines.setdefault(row.shipment_id, []).append(row.project)
            self.shipments = {row.number: (row.customer, row.customer_id, row.status, lines.get(row.id, [])) for row in session.scalars(select(ShipmentRow))}

    def live(self, who):
        return who is not None and self.people[who][2]

    def named(self, text):
        """Чьё это название, если о связях не знать."""
        key, number = customer_key(text), matching_inn(text)
        for who, (_, inn, live) in self.people.items():
            if number and live and inn == number:
                return who
        ever = [who for who in self.people if self.live(who) and (self.people[who][0] == key or (who, key) in self.names)]
        now = [who for who in ever if self.people[who][0] == key]
        found = next(group for group in ([who for who in now if self.people[who][1] is None], now, ever) if group or group is ever)
        if len(found) != 1 or number and (self.people[found[0]][1] is not None or is_generic_name(text)):
            return None
        return found[0]

    def now(self, who):
        while who in self.became:
            who = self.became[who]
        return who

    def calls_himself(self, who, text):
        if who in self.became:
            return False
        key, number = customer_key(text), matching_inn(text)
        inn = self.people[who][1]
        if number and inn:
            return number == inn
        if number and any(live and theirs == number and other != who for other, (_, theirs, live) in self.people.items()):
            return False
        return self.people[who][0] == key or (who, key) in self.names

    def held(self, project, text):
        who = self.links.get(project)
        return who if self.live(who) and self.calls_himself(who, text) else None

    def project(self, project):
        return self.held(project, self.texts[project]) or self.named(self.texts[project])

    def not_customer(self, text):
        return (customer_key(text), matching_inn(text) or "") in self.dismissed

    def shipment(self, number):
        text, recorded, _status, projects = self.shipments[number]
        if self.live(self.now(recorded)):
            return self.now(recorded)
        return next(filter(None, (self.held(project, text) for project in projects)), None) or self.named(text) if text else None

    def seen(self, number):
        """У каких действующих отправка видна."""
        _text, recorded, status, projects = self.shipments[number]
        if status == "Отменена":
            return set()
        return ({self.shipment(number)} | (set() if recorded else {self.project(project) for project in projects})) - {None}


def check(client, sessions, where):
    model = Model(sessions)
    cards = {UUID(row["id"]): row for row in client.get(URL, params={"archived": True}).json()["customers"]}
    lists = client.get(f"{URL}/names-without-customer").json()
    loose, away = lists["names"], lists["dismissed"]
    at = {project: [who for who, row in cards.items() if model.live(who) and project in row["projects"]] for project in model.texts}
    listed, hidden = (Counter(project for row in rows for project in row["projects"]) for rows in (loose, away))
    for project in model.texts:
        who = model.project(project)
        gone = model.not_customer(model.texts[project])
        assert (at[project], listed[project], hidden[project]) == (([who], 0, 0) if who else ([], int(not gone), int(gone))), (
            where, project, model.texts[project])
    for who, row in cards.items():
        own = {project for project, holder in model.links.items() if holder == who and model.calls_himself(who, model.texts[project])}
        if not model.live(who):
            assert set(row["projects"]) == own, (where, row["name"])  # архивный показывает своё, пока его читают у тёзки
        else:
            lent = {project for project, holder in model.links.items()
                    if model.project(project) == who and holder != who and not model.live(holder) and model.calls_himself(holder, model.texts[project])}
            assert {project for item in row["lent"] for project in item["projects"]} == lent, (where, row["name"])
            assert row["shipments_count"] == sum(who in model.seen(number) for number in model.shipments), (where, row["name"])
    for (project, place), record in model.referring.items():  # записи — своего заказчика; у архивного, чей проект показывает тёзка, тоже свои
        link = model.links.get(project)
        mine = {model.project(project)} | ({link} if link in model.people and model.calls_himself(link, model.texts[project]) else set())
        if (text := model.written.get(place)) and model.calls_himself(model.owners[record], text):
            continue  # он и вписан в отправку: чей проект, ей не важно
        assert model.owners[record] in mine, (where, project, place)
    unowned = sum(bool(item[0]) and model.shipment(number) is None for number, item in model.shipments.items())
    assert sum(row["shipments"] for row in [*loose, *away]) == unowned, where
    return model


def run(client, sessions, name, row, before, where):
    """Команда, сверка с моделью и то, чего команда не вправе: переписать чужую связь."""
    row = ok(client.get(f"{URL}/{row['id']}"))
    answer = STORED[name](client, sessions, row) if name in STORED else COMMANDS[name](client, row)
    if answer.status_code != 200:  # отказ ничего не записал: положение то же, оно уже сверено
        if name in ("same_and_back", "not_customer_back"):  # первая половина могла пройти
            return check(client, sessions, where)
        assert answer.status_code == 409 and name not in STORED and vars(Model(sessions)) == vars(before), (where, answer.text)
        return before
    after = check(client, sessions, where)
    if name == "merged":  # бумага — до знака прежняя; выбранное человеком — та же запись, но уже у остающейся: текст и версия прежние
        assert (after.paper, after.text) == (before.paper, before.text), where
        gone = after.became.keys() - before.became.keys()
        assert len(gone) == 1 and not set(after.links.values()) & gone, where
        kept = after.became[next(iter(gone))]
        assert all(after.now(before.project(project)) == after.project(project) for project in before.texts if before.project(project) in {kept, *gone}), where
        assert all(kept in after.seen(number) for number in before.shipments if before.seen(number) & {kept, *gone}), where
    else:
        assert after.kept == before.kept, where  # выбранное человеком в отправке и бумагу не меняет никто
    if name in ("archive", "restore", "save_card", "save_shipment", "another_item"):
        for project, who in before.links.items():  # попутное и архив своей связи не трогают — и у заказчика в архиве
            assert after.links.get(project) == who or not before.calls_himself(who, before.texts[project]) and name.startswith(("save", "another")), (
                where, project)
    if name.startswith("not_customer"):
        assert after.links == before.links, where  # решение о названии связей не касается
    if name == "same_and_back":  # ВСЕ связи — где были; новые — только записанное вслух: к тому, у кого проект и так стоял
        assert before.links.items() <= after.links.items(), where
        assert {project: after.links[project] for project in after.links.keys() - before.links.keys()} == {
            project: before.project(project) for project in after.links.keys() - before.links.keys()}, where
        assert {project: after.project(project) for project in after.texts} == {project: before.project(project) for project in before.texts}, where
    if name not in ("same", "same_with_inn", "same_and_back", "name_taken_off"):
        for project, who in before.links.items():
            if after.live(who) and after.calls_himself(who, after.texts[project]):
                assert after.links[project] == who, (where, project)  # свой проект у действующего не отнимают
    return after


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("first", [*COMMANDS, *STORED])
def test_every_project_stands_in_exactly_one_place_after_any_two_commands(env, state, first):  # noqa: F811
    client, sessions = env
    queued(sessions)
    rows = STATES[state](client)
    if not any(project.startswith("96") for project in Model(sessions).texts):
        registered(client)
    shipped(sessions, rows[0]["id"])
    connection = sessions.kw["bind"].raw_connection().driver_connection
    referred(sessions)
    model = check(client, sessions, "до команд")
    for row in rows:
        model = run(client, sessions, first, row, model, first)
    referred(sessions)  # и у тех, к кому проекты встали теперь
    model = check(client, sessions, first)
    with sqlite3.connect(":memory:") as saved:
        connection.backup(saved)
        for second in (*COMMANDS, *STORED):
            saved.backup(connection)
            now = model
            for row in rows:
                now = run(client, sessions, second, row, now, (first, second, row["name"]))


@pytest.mark.parametrize("save", ["save_card", "save_shipment", "another_item"])
def test_what_is_saved_while_the_holder_is_archived_waits_for_him(env, save):  # noqa: F811
    """A в архиве, его проекты показывает тёзка B. Сохранили доставку — связь та же, у B не накопилось ничего; вернули A —
    проекты, отправки и вписанное у него."""
    client, sessions = env
    queued(sessions)
    first, twin = STATES["holder_and_twin"](client)
    shipped(sessions, None)
    first = ok(client.get(f"{URL}/{first['id']}"))
    first, start = ok(archive(client, first)), Model(sessions)
    for _ in range(2):
        assert COMMANDS[save](client, twin).status_code == 200
    now = check(client, sessions, save)
    assert now.links == start.links and set(now.links.values()) >= {UUID(first["id"])}
    lent = ok(client.get(f"{URL}/{twin['id']}"))
    assert "961К.1" in lent["projects"] and lent["unsorted"] == []
    own = client.put("/api/shipping/project-addressee", json={"project": "963К.1", "contact": "Свой у тёзки"})
    assert own.status_code == 200 and now.links["963К.1"] == UUID(twin["id"])
    lent = ok(client.get(f"{URL}/{twin['id']}"))
    assert [item["value"] for item in lent["unsorted"]] == ["Свой у тёзки"]  # свой проект копит, как всегда
    back = ok(COMMANDS["restore"](client, first))
    assert {"951К.1", "961К.1", "962К.1"} <= set(back["projects"])
    assert save == "another_item" or any(item["value"].startswith("Сохранён") for item in back["unsorted"])
    check(client, sessions, "вернули")


def test_the_sweep_meets_every_place(env):  # noqa: F811
    """Проверка самой проверки: есть привязанные к действующему, одолженные тёзке, связанные с архивным и ничьи, без связи."""
    client, sessions = env
    queued(sessions)
    rows = STATES["holder_archived_and_twin"](client)
    model = Model(sessions)
    kinds = {(project in model.links, model.live(model.links.get(project)), model.project(project) is not None) for project in model.texts}
    assert kinds == {(True, True, True), (True, False, True), (True, False, False), (False, False, False)}
    assert model.project("961К.1") == UUID(rows[1]["id"]) != model.links["961К.1"]


@pytest.mark.parametrize("state,index,done", [("two_cards_of_one", 0, True), ("two_cards_of_one", 1, True), ("two_cards_of_one_without_inn", 1, True),
                                              ("two_cards_of_one_without_inn", 0, True), ("holder_and_twin", 0, False)])
def test_the_sweep_really_merges_and_really_refuses(env, state, index, done):  # noqa: F811
    """Проверка самой проверки: в переборе карточки и правда объединяются, а тёзкам с разными ИНН отказано."""
    client, sessions = env
    queued(sessions)
    rows = STATES[state](client)
    shipped(sessions, rows[0]["id"])
    referred(sessions)
    before = check(client, sessions, "до")
    after = run(client, sessions, "merged", rows[index], before, state)
    assert bool(after.became) is done


MOVES = {  # (положение, команда, кто её получает): каждая забирает проекты у заказчика
    "text_changed": (STATES["holder"], "text_changed", 0),
    "text_changed_to_a_known_one": (lambda client: [_holder(client, inn=INN), create(client, "АО «Василёк»")], "text_changed", 0),
    "undo": (lambda client: _claimed(client), "name_taken_off", 0),
    "claimed_by_another": (STATES["holder_renamed_and_twin"], "same", 1),
    "inn_changed": (STATES["holder"], "inn_set", 0),
    "projects_at_a_namesake": (STATES["holder_archived_and_twin"], "same_projects", 1),
}


def _claimed(client):
    mine = create(client, "АО «Василёк»")
    registered(client)
    ok(same_as(client, mine, BARE))
    return [mine]


@pytest.mark.parametrize("move", MOVES)
def test_whoever_holds_a_project_lets_the_former_customer_go(env, move):  # noqa: F811
    """ОДНО ПРАВИЛО: карточка, КБ, неупакованная отправка (разбор; вписан ли заказчик) × всякая команда, которая забирает проект.
    Выбранное в отправке человеком и упакованная — до знака прежние; потом у прежнего заказчика правят адрес — за проектом никто
    не идёт."""
    client, sessions = env
    make, command, index = MOVES[move]
    rows = make(client)
    if move == "projects_at_a_namesake":  # ссылки поставили, пока первый не был в архиве
        rows[0] = ok(client.post(f"{URL}/{rows[0]['id']}/restore", json={"version": rows[0]["version"]}))
        referred(sessions)
        rows[0] = ok(archive(client, rows[0]))
    else:
        referred(sessions)
    before = check(client, sessions, "до")
    after = run(client, sessions, command, rows[index], before, move)
    left = {project for project, who in before.links.items() if after.links.get(project) != who}
    gone = left & set(HELD)
    assert gone, "команда никого не увела — проверять нечего"
    places = ("карточка", "КБ1", *(kind for kind, *_ in SHIPPED_HOLDERS if not kind.startswith(UNTOUCHED)))
    for project in gone:
        held = {place for owner, place in before.referring if owner == project and not place.startswith(UNTOUCHED)}
        assert held == {place if place in ("карточка", "КБ1") else f"{place} {project}" for place in places}, project
        # На проекте просто сменили текст, а в отправку вписан прежний заказчик — её адрес его и остаётся.
        stay = {f"разбор, вписан {project}"} if move.startswith("text_changed") else set()
        assert {place for owner, place in after.referring if owner == project and not place.startswith(UNTOUCHED)} == {place for place in stay if (project, place) in before.referring}, project
        assert {f"{kind} {project}" for kind in UNTOUCHED} <= after.kept.keys()  # и «вписан другой»: до знака прежняя
    stays = {key: record for key, record in before.referring.items() if key[0] not in left}
    assert {key: record for key, record in after.referring.items() if key[0] not in left} == stays  # у остальных проектов ссылки на месте

    def delivery():
        with sessions() as session:
            return {row.number: (row.shipping_point, row.version) for row in session.scalars(select(ShipmentRow)) if row.number.split(" ")[-1] in gone
                    and not row.number.startswith((*UNTOUCHED, *(["разбор, вписан"] if move.startswith("text_changed") else [])))} | {
                row.project: (row.shipping_point, row.version) for row in session.scalars(select(ProjectAddresseeRow)) if row.project in gone}

    texts, former = delivery(), {before.links[project] for project in gone}
    for who in former:
        if not after.live(who):
            ok(client.post(f"{URL}/{who}/restore", json={"version": ok(client.get(f"{URL}/{who}"))["version"]}))
        for record in ok(client.get(f"{URL}/{who}"))["address_records"]:
            ok(client.put(f"{URL}/{who}/addresses/{record['id']}", json={"version": record["version"], "text": "г. Пермь, ул. Чужая, д. 1"}))
    assert len(texts) == (1 + len(places) - 2 - move.startswith("text_changed")) * len(gone) and delivery() == texts


def test_the_sweep_sees_a_reference_to_a_foreign_record(env):  # noqa: F811
    """Проверка самой проверки: карточка чужого проекта со ссылкой на запись — роняет перебор."""
    client, sessions = env
    queued(sessions)
    mine = create(client, BARE, inn=INN)
    ok(same_as(client, mine, BARE))
    ok(edit(client, mine, comment="привязать"))
    good(client, "970К.1", BARE)
    TEXTS_NOW = Model(sessions).texts
    referred(sessions)
    assert ("970К.1", "карточка") in check(client, sessions, "свои").referring and "952К.1" in TEXTS_NOW
    with sessions() as session:
        session.execute(CustomerProjectRow.__table__.delete().where(CustomerProjectRow.project_key == "970К.1"))
        for row in session.scalars(select(FinishedGoodRow).where(FinishedGoodRow.project == "970К.1")):
            row.customer = "Кто-то ещё"
        session.commit()
    with pytest.raises(AssertionError, match="970К.1"):
        check(client, sessions, "чужая")
