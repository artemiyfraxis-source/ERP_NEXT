"""«Мои задания»: соседи своего ПФ (от кого получить, кому сдать — по фамилиям и ходу) и признак комплекта блока.

Соседи — только ПФ-источники и ПФ-потребители своей операции в том же задании: номер, название, состояние, сделано /
нужно и короткие фамилии назначенных; ни id людей, ни других операций. Чтение «Моих заданий» не растёт числом
SQL-запросов с числом заданий (прод 23.11: пул выпил GET)."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import event
from sqlalchemy.engine import Engine

from app.main import app
from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production.application import AssignProductionCommand, assign_production
from app.modules.techcards.project_cards import ProjectTechcard
from app.shared.http_auth import authenticated_principal
from tests.production.test_api import production_api  # noqa: F401 — фикстура API цеха
from tests.production.test_launch_fanout import ROUTE_708K2, _document
from tests.production.test_my_readiness import _as_operator, _box, _launch, _save
from tests.production.test_network_execution import MASTER, NOW, merge_operations
from tests.production.test_stage_after_defects import _work
from tests.production.test_walk_execution_facts import _chain

SMIRNOVA = UUID("10000000-0000-0000-0000-000000000011")
VOLKOV = UUID("10000000-0000-0000-0000-000000000012")


def _people():
    with app.state.production_uow_factory() as uow:
        uow.session.add_all([
            IdentityUserRow(id=SMIRNOVA, login="smirnova", email="smirnova@example.test", name="Смирнова Елена Петровна",
                            department="Производство", role="staff", site="ЦАР", active=True, shop_worker=True),
            IdentityUserRow(id=VOLKOV, login="volkov", email="volkov@example.test", name="Волков Дмитрий",
                            department="Производство", role="staff", site="ЦАР", active=True, shop_worker=True),
        ])
        uow.commit()


def _assign(task, position, *operator_ids):
    factory = app.state.production_uow_factory
    with factory() as uow:
        task = uow.production.get(task.id)
    operation = next(item for item in task.operations if item.position == position)
    task, _ = assign_production(AssignProductionCommand(
        task_id=task.id, expected_version=task.version, operation_id=operation.id,
        operator_ids=tuple(operator_ids), requested_start=None, actor=MASTER, now=NOW,
    ), factory())
    return task


def _task_row(client, task_id):
    """Задание глазами мастера (фикстура входит мастером до первого _as_operator)."""
    response = client.get("/api/production/tasks", params={"task": str(task_id)})
    assert response.status_code == 200, response.text
    return response.json()["tasks"][0]


def _mine(client, position=None):
    response = client.get("/api/production/my")
    assert response.status_code == 200, response.text
    rows = [row["operations"][0] for row in response.json()["tasks"]]
    return rows if position is None else next(row for row in rows if row["position"] == position)


def test_short_names_and_states():
    from app.modules.production.api import _neighbour_state, _short_name

    assert _short_name("Смирнова Елена Петровна") == "Смирнова Е."
    assert _short_name("  волков  дмитрий ") == "волков Д."
    assert _short_name("Оператор") == "Оператор"
    assert _neighbour_state("выполнена", Decimal(0), assigned=False, started=False) == "done"
    assert _neighbour_state("в работе", Decimal(3), assigned=True, started=True) == "in_work"
    assert _neighbour_state("не начата", Decimal(0), assigned=True, started=True) == "in_work"
    assert _neighbour_state("не начата", Decimal(0), assigned=True, started=False) == "waiting"
    assert _neighbour_state("не начата", Decimal(0), assigned=False, started=False) == "unassigned"


def test_sources_and_consumers_carry_names_and_progress_only(production_api):  # noqa: F811
    client, operator_id = production_api
    _people()
    factory = app.state.production_uow_factory
    # 1 «Нарезка А» (2 на сборку) и 2 «Нарезка Б» → 3 «Сборка» → 4 «Маркировка». Монтажник — на сборке.
    task = _launch(factory, operator_id, f"nb-{uuid4()}", merge_operations())
    task = _assign(task, 1, SMIRNOVA)
    task = _assign(task, 2, SMIRNOVA, VOLKOV)
    task = _assign(task, 4)  # никто
    _work(client, SMIRNOVA, _task_row(client, task.id), 1, 4)
    _as_operator(operator_id)

    own = _mine(client, 3)
    assert own["neighbours"] == {
        "sources": [
            {"number": 1, "key": None, "name": "Нарезка А", "state": "in_work", "done": "4", "required": "10",
             "people": ["Смирнова Е."]},
            {"number": 2, "key": None, "name": "Нарезка Б", "state": "waiting", "done": "0", "required": "5",
             "people": ["Смирнова Е.", "Волков Д."]},
        ],
        "consumers": [
            {"number": 4, "key": None, "name": "Маркировка", "state": "unassigned", "done": "0", "required": "5",
             "people": []},
        ],
    }
    # Ничего лишнего: ни id людей, ни телефонов, ни других операций задания.
    text = str(own["neighbours"])
    assert str(SMIRNOVA) not in text and str(VOLKOV) not in text and "@" not in text
    assert [row["position"] for row in _mine(client)] == [3]


def test_a_finished_source_counts_its_whole_quantity(production_api):  # noqa: F811
    client, operator_id = production_api
    factory = app.state.production_uow_factory
    task = _launch(factory, operator_id, f"nb-done-{uuid4()}", merge_operations())
    _work(client, operator_id, _task_row(client, task.id), 2, 5)
    _as_operator(operator_id)

    source = next(item for item in _mine(client, 3)["neighbours"]["sources"] if item["number"] == 2)
    assert (source["state"], source["done"], source["required"], source["people"]) == ("done", "5", "5", ["Оператор"])


def test_another_workers_neighbours_stay_behind_the_same_gate(production_api):  # noqa: F811
    """Доступ — тот же, что у своей операции: чужие «Мои задания» без права «Ресурсное планирование» — 403."""
    client, operator_id = production_api
    _people()
    factory = app.state.production_uow_factory
    task = _launch(factory, operator_id, f"nb-gate-{uuid4()}", merge_operations())
    _assign(task, 1, SMIRNOVA)
    _as_operator(SMIRNOVA)

    assert client.get("/api/production/my", params={"operator_id": str(operator_id)}).status_code == 403
    own = client.get("/api/production/my").json()["tasks"]
    # Смирнова видит только свою операцию (Нарезка А) и её потребителя; сборку и маркировку — нет.
    assert [row["operations"][0]["position"] for row in own] == [1]
    assert own[0]["operations"][0]["neighbours"]["consumers"][0]["people"] == ["Оператор"]
    assert "operator_ids" not in own[0]["operations"][0]["neighbours"]["consumers"][0]


def _issue(project, index, route, count, run="40"):
    now = datetime(2026, 9, 22, 9, 0)
    document = _document(route, count)
    document["kit"] = {"part_quantity": run}
    card = ProjectTechcard.create(project=project, item_index=index, product_name="Жгут", source_calculation="",
                                  deadline=None, now=now).rebuild(document, now).issue(now)
    with app.state.techcards_uow_factory() as uow:
        uow.techcards.save(card)
        uow.commit()
    return card


def _launch_card(client, card, quantity=40):
    response = client.post("/api/production/tasks", headers={"Idempotency-Key": f"kit-{uuid4()}"},
                           json={"techcard_id": str(card.id), "quantity": quantity})
    assert response.status_code == 200, response.text
    return response.json()["task"]


def _assign_all(client, task, operator_id):
    for operation in task["operations"]:
        current = client.get("/api/production/tasks", params={"task": task["id"]}).json()["tasks"][0]
        response = client.post(f"/api/production/tasks/{task['id']}/operations/{operation['id']}/assign",
                               json={"version": current["version"], "operator_ids": [str(operator_id)]})
        assert response.status_code == 200, response.text


def test_a_keyless_block_gives_no_kit_and_an_operation_without_a_block_gets_none():
    from types import SimpleNamespace

    from app.modules.production.api import _kit_field, _pinned_kits

    card_id = uuid4()
    card = SimpleNamespace(id=card_id, revision=1, document={"route": {"blocks": [
        {"key": "", "kit": True}, {"name": "без ключа", "kit": True}, {"key": " cut ", "kit": True}, {"key": "x1"}]}})
    task = SimpleNamespace(techcard_id=card_id, techcard_revision=1)
    kits = _pinned_kits(task, card)
    assert kits == {"cut": True, "x1": False}
    assert _kit_field(SimpleNamespace(stage_key=None), kits) == {}
    assert _kit_field(SimpleNamespace(stage_key="  "), kits) == {}
    assert _kit_field(SimpleNamespace(stage_key="cut"), kits) == {"kit": True}
    assert _pinned_kits(SimpleNamespace(techcard_id=card_id, techcard_revision=None), card) is None


def test_a_source_done_by_its_reachable_quantity_shows_what_it_really_made(production_api):  # noqa: F811
    """Этап 1 сдал 7 + 3 в брак; этап 2 выполнен по достижимому 7 из 10 — сосед этапа 3 «сделано 7 / 10», не 10 / 10."""
    client, operator_id = production_api
    task = _chain(client, operator_id, f"nb-lost-{uuid4()}", quantity=10, stages=("Резка", "Монтаж", "Опрессовка"))
    first = _work(client, operator_id, task, 1, 7, 3)
    _work(client, operator_id, task, 2, 7, boxes=[first["box"]["number"]])
    _as_operator(operator_id)

    source = _mine(client, 3)["neighbours"]["sources"][0]
    assert (source["state"], source["done"], source["required"]) == ("done", "7", "10")


def test_someone_assigned_but_switched_off_is_not_assigned(production_api):  # noqa: F811
    client, operator_id = production_api
    _people()
    factory = app.state.production_uow_factory
    task = _launch(factory, operator_id, f"nb-off-{uuid4()}", merge_operations())
    _assign(task, 4, VOLKOV)
    with factory() as uow:
        uow.session.get(IdentityUserRow, VOLKOV).active = False
        uow.commit()
    _as_operator(operator_id)

    consumer = _mine(client, 3)["neighbours"]["consumers"][0]
    assert (consumer["state"], consumer["people"]) == ("unassigned", [])


def test_kit_comes_from_the_pinned_card_revision(production_api):  # noqa: F811
    client, operator_id = production_api
    card = _issue("708К.2", "КБ1", ROUTE_708K2, 16)
    task = _launch_card(client, card)
    _assign_all(client, task, operator_id)
    _as_operator(operator_id)

    rows = {row["stage_key"]: row for row in _mine(client)}
    assert {key: row.get("kit") for key, row in rows.items()} == {
        "cut": True, "tubes": True, "s1": False, "x1": False, "x2": False, "final": False}
    assert [(item["key"], item["kit"]) for item in rows["s1"]["neighbours"]["sources"]] == [("cut", True), ("tubes", True)]
    assert [(item["number"], item["name"]) for item in rows["s1"]["neighbours"]["consumers"]] == [
        (4, "Ветвь X1 «I3», сторона А"), (5, "Ветвь X2, сторона Б")]

    # Карта перевыпущена (ревизия 2), задание закреплено за 1: старый документ не читаем — признака нет, а не догадка.
    with app.state.techcards_uow_factory() as uow:
        current = uow.techcards.get(card.id)
        uow.techcards.save(current.rebuild(_document({**ROUTE_708K2, "blocks": [
            {**block, "kit": False} for block in ROUTE_708K2["blocks"]]}, 16), datetime(2026, 9, 23, 9, 0)))
        uow.commit()
    rows = {row["stage_key"]: row for row in _mine(client)}
    assert all("kit" not in row for row in rows.values())
    assert all("kit" not in item for item in rows["s1"]["neighbours"]["sources"])


@contextmanager
def _counted():
    statements: list[str] = []

    def record(_connection, _cursor, statement, *_rest):
        statements.append(statement)
    event.listen(Engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(Engine, "before_cursor_execute", record)


def test_reading_my_tasks_and_the_task_list_does_not_grow_with_tasks(production_api):  # noqa: F811
    """Прод 23.11: GET выпил пул. Число SQL-запросов «Моих заданий» и списка заданий — одно на 2 и на 6 заданий."""
    client, operator_id = production_api
    _people()
    factory = app.state.production_uow_factory
    master = app.dependency_overrides[authenticated_principal]

    numbers = iter(range(104600, 104700))

    def add(count):
        for _ in range(count):
            task = _launch(factory, operator_id, f"nb-sql-{uuid4()}", merge_operations())
            task = _assign(task, 1, SMIRNOVA, VOLKOV)
            _save(factory, _box(task, 1, next(numbers), SMIRNOVA, "4"))

    def measure():
        _as_operator(operator_id)
        with _counted() as mine:
            assert client.get("/api/production/my").status_code == 200
        app.dependency_overrides[authenticated_principal] = master
        with _counted() as listed:
            assert client.get("/api/production/tasks").status_code == 200
        return len(mine), len(listed)

    add(2)
    few = measure()
    add(4)
    many = measure()
    assert many == few, (few, many)
    assert few[0] <= 30, few


def test_my_tasks_over_issued_cards_read_one_card_per_item_and_nothing_else_per_task(production_api):  # noqa: F811
    """Задания разных КБ по выданным картам: растёт только чтение карты — один запрос `issued_card_for_item` на
    (проект, КБ), как на main; остальное (задания, коробки, выпуск, люди, шаблоны карточек) — постоянно."""
    client, operator_id = production_api
    master = app.dependency_overrides[authenticated_principal]
    indexes = iter(f"КБ{number}" for number in range(1, 20))

    def add(count):
        app.dependency_overrides[authenticated_principal] = master
        for _ in range(count):
            card = _issue("708К.2", next(indexes), ROUTE_708K2, 16)
            _assign_all(client, _launch_card(client, card), operator_id)

    def measure():
        _as_operator(operator_id)
        with _counted() as statements:
            response = client.get("/api/production/my")
        assert response.status_code == 200
        assert all("kit" in row["operations"][0] for row in response.json()["tasks"])  # признак есть у каждой
        cards = [item for item in statements if "FROM techcard_projects" in item and "item_index" in item.split("WHERE", 1)[-1]]
        return len(statements), len(cards)

    add(2)
    few_total, few_cards = measure()
    add(4)
    many_total, many_cards = measure()
    assert (few_cards, many_cards) == (2, 6), (few_cards, many_cards)
    assert many_total - few_total == many_cards - few_cards, (few_total, many_total)
