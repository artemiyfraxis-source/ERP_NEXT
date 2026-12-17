"""«Отдать в ЖУК» на доске мастера (walk 08.12.2026, PB-A): отданное задание не исчезает с доски — проект показывает его
с отметкой «отдано в ЖУК» и кнопкой «Вернуть на распределение»; передача в журнале (кто, когда); без права на правку
производства — 403."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import select, update

from app.main import app
from app.modules.fulfillment.domain import FulfillmentStatus
from app.modules.fulfillment.infrastructure import FulfillmentRequestRow
from app.modules.production.infrastructure import ProductionTaskRow, ProductionWorkSessionRow, SqlAlchemyProductionUnitOfWork
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.identity import Actor
from app.shared.persistence import AuditEventRow
from tests.production.test_autoplan_api import ANNA, MASTER, NOW, client, launch, tasks_of  # noqa: F401 — фикстура client
from tests.production.test_production_board import assign, board


def handover_check(http, task: dict) -> dict:
    response = http.get(f"/api/production/board/tasks/{task['id']}/handover")
    assert response.status_code == 200, response.text
    return response.json()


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


def start_work(sessions, task: dict, operator: UUID) -> UUID:
    """Начатая монтажником работа по первому этапу (строка сессии — как после «Начать» в «Моих операциях»)."""
    session_id = uuid4()
    with sessions() as session:
        session.add(ProductionWorkSessionRow(
            id=session_id, task_id=UUID(task["id"]), operation_id=UUID(task["operations"][0]["id"]),
            operator_id=operator, started_at=datetime(2026, 9, 22, 8, 30), status="В работе",
            pause_started_at=None, pause_seconds=0,
        ))
        session.commit()
    return session_id


def test_a_task_with_started_work_is_not_handed_over_until_the_work_is_closed(client):
    """Снятое назначение не дало бы сдать начатую работу (оператор — «операция не назначена»): передача ждёт."""
    http, sessions = client
    task = assigned(http, launch(http, "КБ1"))
    session_id = start_work(sessions, task, ANNA)
    assert [(item["operator_id"], item["position"]) for item in handover_check(http, task)["open_work"]] == [(str(ANNA), 1)]

    refused = hand_over(http, task, "ЖУК")

    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"].startswith("Сначала завершите или отмените начатую работу: ")
    assert refused.json()["detail"].endswith(" — этап 1")
    assert board(http, project="708К")["tasks"][0]["handed_to"] == ""

    with sessions() as session:
        session.execute(update(ProductionWorkSessionRow).where(ProductionWorkSessionRow.id == session_id).values(status="Отменена"))
        session.commit()
    assert handover_check(http, task)["open_work"] == []
    handed = hand_over(http, tasks_of(http)[task["id"]], "ЖУК")

    assert handed.status_code == 200, handed.text


def test_the_journal_keeps_the_plan_the_hand_over_erased(client):
    http, sessions = client
    task = assigned(http, launch(http, "КБ1"))
    share = task["operations"][0]

    assert hand_over(http, task, "ЖУК").status_code == 200

    with sessions() as session:
        [event] = session.scalars(select(AuditEventRow).where(
            AuditEventRow.aggregate_id == UUID(task["id"]), AuditEventRow.event_type == "production.handed_over",
        )).all()
    [erased] = event.details["erased"]
    assert (erased["operator_id"], erased["position"]) == (str(ANNA), share["position"])
    assert erased["operator_name"]
    assert erased["planned_start"] and erased["planned_finish"]


def test_the_hand_over_check_says_when_the_task_kit_is_already_issued(client):
    http, sessions = client
    task = launch(http, "КБ1")
    assert handover_check(http, task)["kit_issued"] is False
    # «Готово» — так комплектация закрывает запрос, выданный целиком: материал уже в цеху ЦАР.
    request_id = uuid4()
    with sessions() as session:
        session.add(FulfillmentRequestRow(
            id=request_id, number="REQ.26.0001", source_idempotency_key="kit-handover", source_fingerprint="f" * 64,
            version=1, created_at=datetime(2026, 9, 21, 9, 0), requester="Инженер", purpose="708К КБ1",
            deadline=None, status=FulfillmentStatus.DONE.value, handout_location=None, return_location=None,
        ))
        session.execute(update(ProductionTaskRow).where(ProductionTaskRow.id == UUID(task["id"])).values(fulfillment_request_id=request_id))
        session.commit()

    assert handover_check(http, task)["kit_issued"] is True


def test_a_kit_issued_in_part_counts_as_issued_too(client):
    http, sessions = client
    task = launch(http, "КБ1")
    request_id = uuid4()
    with sessions() as session:
        session.add(FulfillmentRequestRow(
            id=request_id, number="REQ.26.0002", source_idempotency_key="kit-part", source_fingerprint="f" * 64,
            version=1, created_at=datetime(2026, 9, 21, 9, 0), requester="Инженер", purpose="708К КБ1",
            deadline=None, status=FulfillmentStatus.PARTLY_ISSUED.value, handout_location=None, return_location=None,
            kb_quantity=50, pieces_issued=10,
        ))
        session.execute(update(ProductionTaskRow).where(ProductionTaskRow.id == UUID(task["id"])).values(fulfillment_request_id=request_id))
        session.commit()

    assert handover_check(http, task)["kit_issued"] is True


def spied(sessions, on_lock=None):
    """Фабрика единиц работы, которая пишет порядок вызовов хранилища заданий; on_lock(uow) — в момент замка проекта
    (так моделируется «Начать» монтажника, успевшее закоммитить работу, пока передача ждала замок)."""
    calls: list[str] = []

    class Spy(SqlAlchemyProductionUnitOfWork):
        def __enter__(self):
            entered = super().__enter__()
            store = self.production
            for name in ("lock", "get", "add"):
                original = getattr(store, name)

                def wrapped(*args, _name=name, _original=original, **kwargs):
                    calls.append(_name)
                    return _original(*args, **kwargs)
                setattr(store, name, wrapped)
            locking = store._lock_projects

            def lock_projects(*args, **kwargs):
                if on_lock is not None and "locked" not in calls:
                    calls.append("locked")
                    on_lock(self)
                return locking(*args, **kwargs)
            store._lock_projects = lock_projects
            return entered

    return (lambda: Spy(sessions)), calls


def test_hand_over_takes_the_task_lock_before_it_reads_the_task(client):
    http, sessions = client
    task = assigned(http, launch(http, "КБ1"))
    factory, calls = spied(sessions)
    app.state.production_uow_factory = factory

    for site, current in (("ЖУК", task), ("", None)):
        calls.clear()
        response = hand_over(http, current or tasks_of(http)[task["id"]], site)
        assert response.status_code == 200, response.text
        # Отдать и вернуть: первым — замок (проект + строка задания), потом чтение и запись.
        assert calls[0] == "lock" and calls.index("lock") < calls.index("get") < calls.index("add"), calls


def test_work_started_while_the_hand_over_waited_for_the_lock_refuses_it_and_keeps_the_assignments(client):
    """Гонка: «Начать» монтажника закоммитил работу, пока передача ждала замок проекта. Проверка идёт после замка —
    видит работу: 409, назначения целы (раньше проверка шла до замка и передача стирала назначение начатой работы)."""
    http, sessions = client
    task = assigned(http, launch(http, "КБ1"))

    def operator_starts(uow):
        uow.session.add(ProductionWorkSessionRow(
            id=uuid4(), task_id=UUID(task["id"]), operation_id=UUID(task["operations"][0]["id"]), operator_id=ANNA,
            started_at=datetime(2026, 9, 22, 8, 59), status="В работе", pause_started_at=None, pause_seconds=0,
        ))
        uow.session.flush()

    factory, _ = spied(sessions, on_lock=operator_starts)
    app.state.production_uow_factory = factory

    refused = hand_over(http, task, "ЖУК")

    assert refused.status_code == 409, refused.text
    assert "Сначала завершите или отмените начатую работу" in refused.json()["detail"]
    after = tasks_of(http)[task["id"]]
    assert (after["handed_to"], after["version"]) == ("", task["version"])
    assert after["operations"][0]["operator_ids"] == [str(ANNA)]


def test_the_hand_over_check_names_the_cutting_groups_that_hold_the_task(client):
    """PROD-18 (walk 17.12): передачу на другую площадку держит строка в группе резки — проверка называет группу."""
    from decimal import Decimal

    from app.modules.production.cutting_infrastructure import CuttingGroupRow, CuttingMemberRow

    http, sessions = client
    task = launch(http, "КБ1")
    other = launch(http, "КБ2")
    assert handover_check(http, task)["cutting_groups"] == []
    # Строка операции — в одной группе (уникальность operation_id): открытая группа на этапе 1, отменённая — на этапе 2.
    with sessions() as session:
        for operation, number, state, member_state in zip(task["operations"], ("РЗ-0007", "РЗ-0008"), ("open", "cancelled"), ("active", "active")):
            group = CuttingGroupRow(
                id=uuid4(), number=number, idempotency_key=f"test:{number}", project_key="708К", site="ЦАР", recipe_key=number,
                recipe_version=2, recipe={"version": 2, "kind": "cut"}, state=state, created_at=NOW,
            )
            session.add(group)
            session.flush()
            session.add(CuttingMemberRow(
                id=uuid4(), group_id=group.id, task_id=UUID(task["id"]), operation_id=UUID(operation["id"]), position=operation["position"],
                assembly_quantity=task["quantity"], blank_quantity=Decimal("1"), row_snapshot={}, state=member_state,
            ))
        session.commit()

    [group] = handover_check(http, task)["cutting_groups"]

    assert (group["number"], group["kind"], group["site"], group["state"]) == ("РЗ-0007", "cut", "ЦАР", "open")
    assert group["kind_name"]
    assert handover_check(http, other)["cutting_groups"] == []
