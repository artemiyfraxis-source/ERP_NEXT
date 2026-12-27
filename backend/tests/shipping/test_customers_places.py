"""ГДЕ СТОИТ ПРОЕКТ: ровно в одном месте — в карточке действующего заказчика, в «Названиях без заказчика» или в «Убрано» («не
заказчик»), — и у того, кого
даёт правило чтения. Перебор: положение × первая команда × вторая команда; после каждой ответ API сверяется с моделью, которая
читает голые строки таблиц и о коде справочника не знает. Заказчики выдуманы."""

import sqlite3
from collections import Counter
from uuid import UUID, uuid4

import pytest
from anyio.from_thread import start_blocking_portal
from sqlalchemy import select

from app.modules.shipping.customers import customer_key, is_generic_name, matching_inn
from app.modules.shipping.customers_infrastructure import CustomerAddressRow, CustomerNameRow, CustomerProjectRow, CustomerRow, DismissedNameRow
from app.modules.shipping.infrastructure import FinishedGoodRow, ItemAddresseeRow, ProjectAddresseeRow, ShipmentLineRow, ShipmentRow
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


def referred(sessions):
    """Карточка и КБ каждого проекта, который стоит у своего действующего заказчика, взяли адрес из его справочника — как после
    разбора накопленного. Уже стоящих ссылок не трогает."""
    model = Model(sessions)
    with sessions() as session:
        places = {row.customer_id: row.id for row in session.scalars(select(CustomerAddressRow))}
        for project, text in model.texts.items():
            who = model.links.get(project)
            if not model.live(who) or not model.calls_himself(who, text):
                continue
            if who not in places:
                places[who] = uuid4()
                session.add(CustomerAddressRow(id=places[who], customer_id=who, text=f"г. Тула, дом {who}", key=str(who), is_main=False, created_at=NOW, version=1))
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
                    row.address_id, row.shipping_point = places[who], f"г. Тула, дом {who}"
        session.commit()


SAVED = {"951К.1": "1", "961К.1": "1", "962К.1": "2"}  # проект -> его название


def _saved(client, what):
    """Сохранить данные доставки: карточку проекта, шапку отправки, ещё одну КБ. Каждый раз — с новым получателем."""
    person = f"Сохранён {uuid4().hex[:6]}"
    if what == "shipment":
        row = next(item for item in client.get("/api/shipping/shipments").json()["shipments"] if item["number"] == "ОТГ-1")
        return client.put(f"/api/shipping/shipments/{row['id']}/head", json={"version": row["version"], "contact": person})
    for project, number in SAVED.items():
        body = {"project": project, "item_index": f"КБ{uuid4().hex[:6]}", "customer": TEXTS[number], "name": "Жгут", "ordered": "1", "unit": "шт"} \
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


def _given(client, row):
    """«Это он» с `projects`: записанные за архивным, если такие есть, иначе — первый из ничьих с этим названием."""
    lent = ok(client.get(f"{URL}/{row['id']}"))["lent"]
    if lent:
        return client.post(f"{URL}/{row['id']}/names", json={"source": lent[0]["source"], "projects": lent[0]["projects"]})
    loose = client.get(f"{URL}/names-without-customer").json()["names"]
    projects = next((item["projects"][:1] for item in loose if customer_key(item["name"]) == customer_key(BARE) and not matching_inn(item["name"])), ["951К.1"])
    return client.post(f"{URL}/{row['id']}/names", json={"source": BARE, "projects": projects})


STATES = {
    "holder": lambda client: [_holder(client, inn=INN)],
    "holder_without_inn": lambda client: [_holder(client)],
    "holder_and_twin": lambda client: [_holder(client, inn=INN), create(client, BARE, inn=INN_2)],
    "holder_renamed_and_twin": lambda client: [ok(edit(client, _holder(client, inn=INN), name="ООО «Лютик»")), create(client, BARE, inn=INN_2)],
    "holder_archived_and_twin": _holder_archived,
    "twins": lambda client: [create(client, BARE, inn=INN), create(client, BARE, inn=INN_2)],
    "formers": lambda client: [ok(edit(client, create(client, BARE, inn=inn), name=name)) for inn, name in ((INN, "ООО «Лютик»"), (INN_2, "ООО «Клевер»"))],
    "stranger": lambda client: [create(client, "АО «Василёк»")],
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
}


class Model:
    """Правило чтения по голым строкам."""

    def __init__(self, sessions):
        with sessions() as session:
            self.people = {row.id: (row.name_key, row.inn, row.archived_at is None) for row in session.scalars(select(CustomerRow))}
            self.names = {(row.customer_id, row.name_key) for row in session.scalars(select(CustomerNameRow))}
            self.links = {row.project_key: row.customer_id for row in session.scalars(select(CustomerProjectRow))}
            self.owners = {row.id: row.customer_id for row in session.scalars(select(CustomerAddressRow))}
            self.referring = {(row.project, "карточка"): row.address_id for row in session.scalars(select(ProjectAddresseeRow)) if row.address_id} | {
                (row.project_key, row.item_index): row.address_id for row in session.scalars(select(ItemAddresseeRow)) if row.address_id}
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

    def calls_himself(self, who, text):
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
        if self.live(recorded):
            return recorded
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
        assert model.owners[record] in mine, (where, project, place)
    unowned = sum(bool(item[0]) and model.shipment(number) is None for number, item in model.shipments.items())
    assert sum(row["shipments"] for row in [*loose, *away]) == unowned, where
    return model


def run(client, sessions, name, row, before, where):
    """Команда, сверка с моделью и то, чего команда не вправе: переписать чужую связь."""
    row = ok(client.get(f"{URL}/{row['id']}"))
    answer = COMMANDS[name](client, row)
    if answer.status_code != 200:  # отказ ничего не записал: положение то же, оно уже сверено
        if name in ("same_and_back", "not_customer_back"):  # первая половина могла пройти
            return check(client, sessions, where)
        assert answer.status_code == 409 and vars(Model(sessions)) == vars(before), (where, answer.text)
        return before
    after = check(client, sessions, where)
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
@pytest.mark.parametrize("first", COMMANDS)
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
        for second in COMMANDS:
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
