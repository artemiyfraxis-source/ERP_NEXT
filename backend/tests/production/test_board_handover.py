"""«Отдать в ЖУК» на доске мастера (walk 08.12.2026, PB-A): отданное задание не исчезает с доски — проект показывает его
с отметкой «отдано в ЖУК» и кнопкой «Вернуть на распределение»; передача в журнале (кто, когда); без права на правку
производства — 403."""

from uuid import UUID

from sqlalchemy import select

from app.main import app
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.identity import Actor
from app.shared.persistence import AuditEventRow
from tests.production.test_autoplan_api import ANNA, MASTER, NOW, client, launch, tasks_of  # noqa: F401 — фикстура client
from tests.production.test_production_board import assign, board


def hand_over(http, task: dict, site: str):
    return http.post(f"/api/production/tasks/{task['id']}/handover", json={"version": task["version"], "site": site})


def assigned(http, task: dict) -> dict:
    """Задание с Анной на первом этапе (назначено с доски)."""
    operation = task["operations"][0]
    response = assign(http, ANNA, [{"task_id": task["id"], "task_version": task["version"], "operation_id": operation["id"]}])
    assert response.status_code == 200, response.text
    return tasks_of(http)[task["id"]]


def test_a_task_given_to_zhuk_stays_on_its_project_board_and_comes_back(client):
    http, sessions = client
    task = assigned(http, launch(http, "КБ1"))
    assert task["operations"][0]["operator_ids"] == [str(ANNA)]

    handed = hand_over(http, task, "ЖУК")

    assert handed.status_code == 200, handed.text
    shown = board(http, project="708К")
    [row] = shown["tasks"]
    assert (row["id"], row["handed_to"], row["pending"], row["delivered"]) == (task["id"], "ЖУК", False, 0)
    assert [operation["operator_ids"] for operation in row["operations"]] == [[], []]
    # КБ не стала снова «новым заданием»: тираж держит отданное задание.
    assert shown["future"] == []

    back = hand_over(http, handed.json()["task"], "")

    assert back.status_code == 200, back.text
    [again] = board(http, project="708К")["tasks"]
    assert (again["id"], again["handed_to"]) == (task["id"], "")
    with sessions() as session:
        events = session.scalars(select(AuditEventRow).where(
            AuditEventRow.aggregate_id == UUID(task["id"]), AuditEventRow.event_type == "production.handed_over",
        )).all()
    # Оба события в один момент (часы теста стоят) — порядок не проверяем.
    assert sorted((event.actor_id, event.details["site"]) for event in events) == [(MASTER, ""), (MASTER, "ЖУК")]
    assert all(event.occurred_at.replace(tzinfo=None) == NOW for event in events)


def test_a_handed_task_reports_what_the_site_delivered_so_the_board_hides_the_way_back(client):
    http, _ = client
    task = launch(http, "КБ1")
    handed = hand_over(http, task, "ЖУК").json()["task"]
    delivered = http.post(f"/api/production/tasks/{task['id']}/deliveries", json={"version": handed["version"], "quantity": 20})
    assert delivered.status_code == 200, delivered.text

    [row] = board(http, project="708К")["tasks"]

    assert (row["handed_to"], row["delivered"]) == ("ЖУК", 20)


def test_hand_over_needs_the_right_to_edit_production(client):
    http, _ = client
    task = launch(http, "КБ1")
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=MASTER, name="Мастер", department="Производство"),
        email="master@example.test", roles=frozenset({"viewer"}), permissions={"production": "view"},
    )

    refused = hand_over(http, task, "ЖУК")

    assert refused.status_code == 403, refused.text
    assert board(http, project="708К")["tasks"][0]["handed_to"] == ""
