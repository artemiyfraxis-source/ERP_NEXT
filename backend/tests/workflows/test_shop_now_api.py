"""«Цех сейчас» (RD6): кто чем занят, что ждёт и стоит, станки; что можно в строке, решает сервер; открытие и
перечитывание раз в минуту стоят ограниченное число запросов при любом числе людей, заданий и станков."""

from __future__ import annotations

from datetime import datetime, timedelta
from itertools import product
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event

from app.main import app
from app.modules.identity.infrastructure import IdentityApiTokenRow, IdentityUserRow
from app.modules.production import machines as rules
from app.modules.production import ob099
from app.modules.production.downtime import Downtime, DowntimeReason
from app.modules.production.downtime_infrastructure import SqlAlchemyDowntimeRepository
from app.modules.production.traceability import WorkSession
from app.modules.warehouse.devices import PrinterRow
from app.modules.warehouse.marking_profiles import MarkingBindingRow
from app.modules.warehouse.scan_agents import ScanAgentRow
from app.shared.clock import moscow_now
from app.shared.http_auth import Principal, authenticated_principal
from app.workflows import machines_api
from app.workflows.shop_now_api import MACHINE_WORDS, machine_word
from tests.factories import Actor
from tests.production.test_api import production_api  # noqa: F401  (fixture)
from tests.production.test_today import SECOND, _assign, _launch, _staff
from tests.workflows.test_machines_api import _unit

PATH = "/api/production/shop-now"
PEOPLE = "/api/production/shop-now/people"
NOW = datetime(2026, 9, 22, 15, 0)
FOUR = {"работает", "стоит", "наладка", "нет связи"}


# ── Станок одним словом: каждое состояние декодера каждого вида — явно ────────────────────────────────────────────


def test_every_ob019_state_has_its_word():
    texts = {text for text, _tone in rules.OB019_STATES.values()}
    assert texts == set(MACHINE_WORDS["ob019"])
    assert machine_word("ob019", "Работает") == "работает"
    assert machine_word("ob019", "Пучок готов") == "работает"
    assert machine_word("ob019", "Готов, ждёт пуска") == "стоит"
    assert machine_word("ob019", "Аварийный стоп") == "стоит"


def test_every_ob099_press_state_has_its_word_and_work_is_working():
    # Все состояния, которые может вернуть декодер пресса, — перебором слов W80 / W83 / H60.
    texts = set()
    for w80, w83, h60 in product((0, 1), [0, *(1 << bit for bit in (8, 10, 11, 12, 13, 14))], (0, 1 << 7)):
        words_ = {"W80": w80, "W83": w83, "H60": h60}
        texts.add(ob099._state(words_, ob099._active_alarms(words_))["text"])
    texts.add(ob099._state({}, [])["text"])
    assert texts - {"—"} == set(MACHINE_WORDS["ob099"])
    assert machine_word("ob099", "Работа") == "работает"  # ревью #1353: пресс в работе выходил «стоит»
    assert machine_word("ob099", "Калибровка") == "наладка"
    assert machine_word("ob099", "Ожидание") == "стоит"


def test_every_marking_state_has_its_word():
    assert set(machines_api.MARKING_STATES) == set(MACHINE_WORDS["marking"])
    assert machine_word("marking", "Печатает") == "работает"
    assert machine_word("marking", "Готов") == "стоит"
    assert machine_word("marking", "Принтер не на связи") == "нет связи"  # принтер не виден — что делает станок, неизвестно


@pytest.mark.parametrize("kind", ["ob019", "ob099", "marking"])
def test_link_texts_unknown_states_and_overrides(kind):
    assert set(word for table in MACHINE_WORDS.values() for word in table.values()) <= FOUR
    assert machine_word(kind, rules.HMI_OPEN) == "нет связи"  # открыт пульт — станок может работать
    assert machine_word(kind, "Нет связи с ПК станка") == "нет связи"
    assert machine_word(kind, "ПЛК не отвечает") == "нет связи"
    assert machine_word(kind, "На связи") == "нет связи"  # связь есть, слова состояния нет
    assert machine_word(kind, "—") == "нет связи"
    assert machine_word(kind, "Нет данных ПЛК") == "нет связи"
    assert machine_word(kind, "Код 109") == "нет связи"  # неизвестное — никогда не «стоит»
    for text in ("Не подключён", "Агент не установлен", "Нет подключения"):
        assert machine_word(kind, text) == "не подключён"
    assert machine_word(kind, "Готов", setup=True) == "наладка"
    assert machine_word(kind, "Работа", downtime=True) == "стоит"


# ── Люди, ждёт и стоит ─────────────────────────────────────────────────────────────────────────────────────────────


def _downtime(task, operator_id, operator_name, *, operation=1, at=datetime(2026, 9, 22, 10, 0)):
    item = Downtime(
        id=uuid4(), task_id=UUID(task["id"]), operation_id=UUID(task["operations"][operation]["id"]),
        operator_id=operator_id, operator_name=operator_name, reason=DowntimeReason("no_material"), comment="",
        started_at=at, started_by_id=operator_id, started_by_name=operator_name,
        project=task["project"], task_number=task["number"], item=task["item"], stage=task["operations"][operation]["stage"],
    )
    with app.state.production_uow_factory() as uow:
        SqlAlchemyDowntimeRepository(uow.session).add(item)
        uow.commit()
    return item


def _shop(client, operator_id):
    _staff()
    task = _launch(client, "now-1", "801К.1", "КБ1", 10)
    task = _assign(client, task, 1, operator_id)
    task = _assign(client, task, 2, SECOND)
    with app.state.production_uow_factory() as uow:
        uow.work.save(WorkSession.start(UUID(task["id"]), UUID(task["operations"][0]["id"]), operator_id,
                                        datetime(2026, 9, 22, 9, 30)))
        uow.commit()
    downtime = _downtime(task, SECOND, "Байков")
    app.dependency_overrides[moscow_now] = lambda: NOW
    return task, downtime


def test_master_sees_work_with_progress_downtime_he_may_end_and_late_work_first(production_api):  # noqa: F811
    client, operator_id = production_api
    task, downtime = _shop(client, operator_id)

    response = client.get(PATH)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["can"] == {"assign": True, "end_downtime": True, "pick_kit": False, "issue_etk": False} and body["site"] == "ЦАР"
    people = {item["name"]: item for item in body["people"]}
    work = people["Оператор"]["work"]
    assert people["Оператор"]["state"] == "работает"
    assert (work["stage"], work["task_number"], work["quantity"], work["done"], work["remaining"]) == (
        "Опрессовка терминалов", task["number"], 10, 0, 10)
    assert people["Байков"]["state"] == "простой"
    assert people["Байков"]["downtime"]["id"] == str(downtime.id) and people["Байков"]["downtime"]["can_end"] is True
    assert people["Байков"]["downtime"]["reason_name"] == "Нет материала"
    assert people["Яковлева"]["state"] == "отсутствует"
    # Плановый конец опрессовки прошёл — просроченное первым; срок — в «due», «since» — пусто.
    first = body["waiting"][0]
    assert first["kind"] == "late" and first["due"] and first["since"] is None
    assert first["reason"] == "Плановый конец прошёл, осталось 10 шт"
    # Простой Байкова — строкой в «Людях» с «Закончить простой»; второй раз в «Ждёт и стоит» его нет.
    assert "downtime" not in [item["kind"] for item in body["waiting"]]
    assert body["machines"] == [] and body["machines_offline"] >= 0


def test_own_downtime_while_work_is_open_outranks_the_work(production_api):  # noqa: F811
    """Ревью #1353 (B1): монтажник в «Сейчас» нажал «Простой…» — работа открыта, а простой сильнее (как в его полосе)."""
    client, operator_id = production_api
    _staff()
    task = _assign(client, _launch(client, "now-own", "801К.1", "КБ1", 10), 1, operator_id)
    with app.state.production_uow_factory() as uow:
        uow.work.save(WorkSession.start(UUID(task["id"]), UUID(task["operations"][0]["id"]), operator_id,
                                        datetime(2026, 9, 22, 9, 30)))
        uow.commit()
    app.dependency_overrides[moscow_now] = lambda: NOW
    own = _downtime(task, operator_id, "Оператор", operation=0, at=datetime(2026, 9, 22, 11, 5))

    for path in (PATH, PEOPLE):
        body = client.get(path).json()
        person = next(item for item in body["people"] if item["name"] == "Оператор")
        assert person["state"] == "простой", path
        assert person["downtime"]["id"] == str(own.id) and person["downtime"]["reason_name"] == "Нет материала"
        assert person["downtime"]["since"].startswith("2026-09-22T11:05") and person["downtime"]["can_end"] is True
        assert person["work"]["stage"] == "Опрессовка терминалов"  # что стоит — видно
    waiting = client.get(PATH).json()["waiting"]
    assert str(own.id) not in [item["downtime_id"] for item in waiting]
    # Тот же ответ у «Сегодня» участка (доска): одно правило.
    today = client.get("/api/production/today").json()
    assert next(item for item in today["people"] if item["name"] == "Оператор")["state"] == "простой"


def test_reader_without_edit_gets_no_row_commands(production_api):  # noqa: F811
    client, operator_id = production_api
    _shop(client, operator_id)
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=uuid4(), name="Планировщик", department="Производство"), email="plan@example.test",
        roles=frozenset({"staff"}), permissions={"production": "view"},
    )

    body = client.get(PATH).json()

    assert body["can"] == {"assign": False, "end_downtime": False, "pick_kit": False, "issue_etk": False}
    assert all(not item["can_end"] for item in body["waiting"])
    assert all(person["downtime"] is None or person["downtime"]["can_end"] is False for person in body["people"])
    assert client.get(PEOPLE).json()["can"]["end_downtime"] is False


def test_fitter_without_production_is_refused(production_api):  # noqa: F811
    client, operator_id = production_api
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=operator_id, name="Оператор", department="Производство"), email="op@example.test",
        roles=frozenset({"staff"}), permissions={"myops": "edit"},
    )

    assert client.get(PATH).status_code == 403
    assert client.get(PEOPLE).status_code == 403


def test_whole_task_downtime_stands_in_waiting_with_its_end_command(production_api):  # noqa: F811
    client, operator_id = production_api
    _shop(client, operator_id)
    other = _assign(client, _launch(client, "now-whole", "803К.1", "КБ1", 4), 1, operator_id)
    whole = Downtime(
        id=uuid4(), task_id=UUID(other["id"]), operation_id=None, operator_id=None, operator_name="",
        reason=DowntimeReason("no_material"), comment="", started_at=datetime(2026, 9, 22, 11, 0),
        started_by_id=UUID("10000000-0000-0000-0000-000000000001"), started_by_name="Мастер",
        project="803К.1", task_number=other["number"], item="КБ1",
    )
    with app.state.production_uow_factory() as uow:
        SqlAlchemyDowntimeRepository(uow.session).add(whole)
        uow.commit()

    body = client.get(PATH).json()

    row = next(item for item in body["waiting"] if item["kind"] == "downtime")
    assert (row["project"], row["downtime_id"], row["can_end"]) == ("803К.1", str(whole.id), True)
    assert row["since"] and row["due"] is None
    # «Закончить простой» в строке — та же команда, что у карточки задания.
    assert client.post(f"/api/production/downtime/{whole.id}/stop").status_code == 200
    assert not [item for item in client.get(PATH).json()["waiting"] if item["kind"] == "downtime"]


# ── Станки участка и цена открытия / перечитывания ──────────────────────────────────────────────────────────────────


def _link(session, unit, inventory, kind, registers, at):
    token = uuid4()
    session.add(IdentityApiTokenRow(id=token, name=f"Агент {inventory}", token_hash=str(token),
                                    scopes=["machine:report"], created_at=at, expires_at=at + timedelta(days=1)))
    session.flush()
    session.add(rules.MachineLinkRow(equipment_id=unit, inventory_number=inventory, kind=kind, token_id=token,
                                     machine_id=f"pc-{inventory}", bound_at=at, version=1))
    session.flush()
    session.add(rules.MachineSnapshotRow(equipment_id=unit, link_state="ok", boot="boot", seq=1, proto=1,
                                         registers=registers, reported_at=at))


def _marker(session, number, at, *, live=True):
    unit = _unit(session, f"ОБ.{110 + number}", f"Маркиратор {number}", **{"Расположение": "ЦАР"})
    pc = f"godex-{number}"
    seen = at if live else at - timedelta(hours=2)
    session.add(ScanAgentRow(machine_id=pc, pc_name=f"Цех {number}", version="2.9.7", ip_lan="", first_seen=seen,
                             last_seen=seen))
    session.flush()
    session.add(PrinterRow(machine_id=pc, name="Godex EZ2350i", driver="Godex", port="USB001", kind="gdi_png",
                           present=True, last_seen=seen))
    session.flush()
    session.add(MarkingBindingRow(equipment_id=unit, version=1, machine_id=pc, printer="Godex EZ2350i"))


def _machines():
    with app.state.production_uow_factory() as uow:
        session = uow.session
        _link(session, _unit(session, "ОБ.019", "Линия резки", **{"Расположение": "ЦАР"}), "ОБ.019", rules.KIND_OB019,
              {"766": 103, "649": 0, "650": 0}, NOW)
        _link(session, _unit(session, "ОБ.099.1", "Пресс BZW", **{"Расположение": "ЦАР"}), "ОБ.099.1", ob099.KIND,
              {"H60": 1 << 7, "W83": 0, "W80": 0}, NOW)
        _marker(session, 1, NOW)
        _marker(session, 2, NOW, live=False)
        uow.commit()


def _engine():
    with app.state.production_uow_factory() as uow:
        return uow.session.get_bind()


def _statements(client, path) -> int:
    seen: list[str] = []
    engine = _engine()
    listener = lambda *args: seen.append(args[2])  # noqa: E731
    event.listen(engine, "before_cursor_execute", listener)
    try:
        assert client.get(path).status_code == 200
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    return len(seen)


def test_machines_of_the_site_in_four_words(production_api):  # noqa: F811
    client, operator_id = production_api
    _shop(client, operator_id)
    _machines()

    body = client.get(PEOPLE).json()

    words = {row["inventory"]: (row["state"], row["reported"]) for row in body["machines"]}
    assert words["ОБ.019"] == ("работает", "Работает")
    assert words["ОБ.099.1"] == ("работает", "Работа")  # ревью #1353 (B2)
    assert words["ОБ.111"] == ("стоит", "Готов")
    assert words["ОБ.112"] == ("нет связи", "Нет связи с ПК")
    assert {row["state"] for row in body["machines"]} <= FOUR
    assert body["machines_offline"] >= 1  # ОБ.099.2 и запланированные — без агента


def test_open_and_poll_cost_a_bounded_number_of_statements_whatever_the_shop_size(production_api):  # noqa: F811
    client, operator_id = production_api
    _shop(client, operator_id)
    _machines()
    client.get(PATH)  # закрытые КБ — один раз в минуту на процесс
    opened, polled = _statements(client, PATH), _statements(client, PEOPLE)
    # Ещё шесть монтажников, три задания и два маркиратора: число запросов не растёт.
    with app.state.production_uow_factory() as uow:
        uow.session.add_all([
            IdentityUserRow(id=uuid4(), login=f"fit{number}", email=f"fit{number}@example.test", name=f"Монтажник {number}",
                            department="Производство", role="staff", site="ЦАР", active=True, shop_worker=True)
            for number in range(6)
        ])
        _marker(uow.session, 3, NOW)
        _marker(uow.session, 4, NOW)
        uow.commit()
    for number in range(3):
        _assign(client, _launch(client, f"now-more-{number}", "802К.1", f"КБ{number + 1}", 5), 1, operator_id)
    opened_more, polled_more = _statements(client, PATH), _statements(client, PEOPLE)

    assert opened <= 42 and polled <= 28, (opened, polled)  # 36 и 24 на 10.12
    assert polled < opened
    assert opened_more <= opened + 3 and polled_more <= polled + 2, (opened, opened_more, polled, polled_more)


def test_closed_kbs_are_read_at_most_once_a_minute_per_database(monkeypatch):
    from types import SimpleNamespace

    from app.workflows import shop_now_api

    calls, clock = [], [100.0]
    monkeypatch.setattr(shop_now_api, "_closed_slot", [])
    monkeypatch.setattr(shop_now_api, "closed_kbs", lambda request: calls.append(1) or frozenset({"801К.1|КБ1"}))
    monkeypatch.setattr(shop_now_api, "monotonic", lambda: clock[0])
    one = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(techcards_uow_factory=object())))
    other = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(techcards_uow_factory=object())))

    assert shop_now_api._closed(one) == shop_now_api._closed(one) == frozenset({"801К.1|КБ1"})
    assert len(calls) == 1
    clock[0] += 61
    shop_now_api._closed(one)
    assert len(calls) == 2
    shop_now_api._closed(other)  # другая база — своё чтение
    assert len(calls) == 3
