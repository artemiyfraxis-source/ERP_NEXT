"""«Цех сейчас» (RD6): кто чем занят, что ждёт и стоит, станки — одним чтением; что можно в строке, решает сервер."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event

from app.main import app
from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production.downtime import Downtime, DowntimeReason
from app.modules.production.downtime_infrastructure import SqlAlchemyDowntimeRepository
from app.modules.production.traceability import WorkSession
from app.shared.clock import moscow_now
from app.shared.http_auth import Principal, authenticated_principal
from app.workflows.shop_now_api import machine_word
from tests.factories import Actor
from tests.production.test_api import production_api  # noqa: F401  (fixture)
from tests.production.test_today import SECOND, _assign, _launch, _staff

PATH = "/api/production/shop-now"


@pytest.mark.parametrize(("text", "tone", "setup", "downtime", "word"), [
    ("Работает", "ok", False, False, "работает"),
    ("Печатает", "ok", False, False, "работает"),
    ("Готов, ждёт пуска", "ok", False, False, "стоит"),
    ("Пауза", "warn", False, False, "стоит"),
    ("Аварийный стоп", "danger", False, False, "авария"),
    ("Нет связи с ПК", "danger", False, False, "нет связи"),
    ("Не подключён", "neutral", False, False, "не подключён"),
    ("Работает", "ok", True, False, "наладка"),  # наладка сильнее того, что сообщает ПЛК
    ("Готов", "ok", False, True, "простой"),
])
def test_machine_state_is_one_word(text, tone, setup, downtime, word):
    assert machine_word(text, tone, setup=setup, downtime=downtime) == word


def _downtime(task, operator_id, operator_name):
    item = Downtime(
        id=uuid4(), task_id=UUID(task["id"]), operation_id=UUID(task["operations"][1]["id"]), operator_id=operator_id,
        operator_name=operator_name, reason=DowntimeReason("no_material"), comment="",
        started_at=datetime(2026, 9, 22, 10, 0), started_by_id=operator_id, started_by_name=operator_name,
        project=task["project"], task_number=task["number"], item=task["item"], stage=task["operations"][1]["stage"],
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
    app.dependency_overrides[moscow_now] = lambda: datetime(2026, 9, 22, 15, 0)
    return task, downtime


def test_master_sees_work_with_progress_downtime_he_may_end_and_late_work_first(production_api):  # noqa: F811
    client, operator_id = production_api
    task, downtime = _shop(client, operator_id)

    response = client.get(PATH)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["can"] == {"assign": True, "end_downtime": True} and body["site"] == "ЦАР"
    people = {item["name"]: item for item in body["people"]}
    work = people["Оператор"]["work"]
    assert people["Оператор"]["state"] == "работает"
    assert (work["stage"], work["task_number"], work["quantity"], work["done"], work["remaining"]) == (
        "Опрессовка терминалов", task["number"], 10, 0, 10)
    assert people["Байков"]["state"] == "простой"
    assert people["Байков"]["downtime"]["id"] == str(downtime.id) and people["Байков"]["downtime"]["can_end"] is True
    assert people["Байков"]["downtime"]["reason_name"] == "Нет материала"
    assert people["Яковлева"]["state"] == "отсутствует"
    # Плановый конец опрессовки прошёл — просроченное первым, потом простой и причины.
    kinds = [item["kind"] for item in body["waiting"]]
    assert kinds[0] == "late"
    assert body["waiting"][0]["reason"] == "Плановый конец прошёл, осталось 10 шт"
    # Простой Байкова — строкой в «Людях» с «Закончить простой»; второй раз в «Ждёт и стоит» его нет.
    assert "downtime" not in kinds
    assert body["machines"] == [] and body["machines_offline"] >= 0


def test_reader_without_edit_gets_no_row_commands(production_api):  # noqa: F811
    client, operator_id = production_api
    _shop(client, operator_id)
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=uuid4(), name="Планировщик", department="Производство"), email="plan@example.test",
        roles=frozenset({"staff"}), permissions={"production": "view"},
    )

    body = client.get(PATH).json()

    assert body["can"] == {"assign": False, "end_downtime": False}
    assert all(not item["can_end"] for item in body["waiting"])
    assert all(person["downtime"] is None or person["downtime"]["can_end"] is False for person in body["people"])


def test_fitter_without_production_is_refused(production_api):  # noqa: F811
    client, operator_id = production_api
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=operator_id, name="Оператор", department="Производство"), email="op@example.test",
        roles=frozenset({"staff"}), permissions={"myops": "edit"},
    )

    assert client.get(PATH).status_code == 403


def _engine():
    with app.state.production_uow_factory() as uow:
        return uow.session.get_bind()


def _statements(client) -> int:
    seen: list[str] = []
    engine = _engine()
    listener = lambda *args: seen.append(args[2])  # noqa: E731
    event.listen(engine, "before_cursor_execute", listener)
    try:
        assert client.get(PATH).status_code == 200
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    return len(seen)


def test_one_open_costs_a_bounded_number_of_statements_whatever_the_shop_size(production_api):  # noqa: F811
    client, operator_id = production_api
    _shop(client, operator_id)
    base = _statements(client)
    # Ещё шесть монтажников и три задания: число запросов на открытие не растёт с людьми и заданиями.
    with app.state.production_uow_factory() as uow:
        uow.session.add_all([
            IdentityUserRow(id=uuid4(), login=f"fit{number}", email=f"fit{number}@example.test", name=f"Монтажник {number}",
                            department="Производство", role="staff", site="ЦАР", active=True, shop_worker=True)
            for number in range(6)
        ])
        uow.commit()
    for number in range(3):
        _assign(client, _launch(client, f"now-more-{number}", "802К.1", f"КБ{number + 1}", 5), 1, operator_id)
    many = _statements(client)

    assert base <= 45, base
    assert many <= base + 3, (base, many)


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
    # «Закончить простой» в строке — та же команда, что у карточки задания.
    assert client.post(f"/api/production/downtime/{whole.id}/stop").status_code == 200
    assert not [item for item in client.get(PATH).json()["waiting"] if item["kind"] == "downtime"]
