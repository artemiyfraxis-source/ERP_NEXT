from datetime import date, datetime
from decimal import Decimal
import re
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production.plan import PlanEvent
from app.modules.production.infrastructure import SqlAlchemyProductionUnitOfWork
from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.project_cards import ProjectTechcard
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentUnitOfWork
from app.modules.shipping.infrastructure import SqlAlchemyShippingUnitOfWork
from app.modules.requests.infrastructure import SqlAlchemyUnitOfWork
from app.modules.procurement.infrastructure import SqlAlchemyProcurementUnitOfWork
from app.modules.production.traceability import ProductionBox, format_box_number
from app.shared.clock import SHOP_TZ, shop_now, shop_today
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import AuditEventRow, create_schema
from tests.factories import Actor


@pytest.fixture()
def production_api():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    factory = lambda: SqlAlchemyProductionUnitOfWork(sessions)
    master_id = UUID("10000000-0000-0000-0000-000000000001")
    operator_id = UUID("10000000-0000-0000-0000-000000000002")
    with sessions() as session:
        session.add_all([
            IdentityUserRow(id=master_id, login="master", email="master@example.test", name="Мастер", department="Производство", role="master", site="ЦАР", active=True, site_master=True),
            IdentityUserRow(id=operator_id, login="operator", email="operator@example.test", name="Оператор", department="Производство", role="staff", site="ЦАР", active=True, shop_worker=True),
        ])
        session.commit()
    app.state.production_uow_factory = factory
    app.state.techcards_uow_factory = lambda: SqlAlchemyTechcardsUnitOfWork(sessions)
    app.state.fulfillment_uow_factory = lambda: SqlAlchemyFulfillmentUnitOfWork(sessions)
    app.state.shipping_uow_factory = lambda: SqlAlchemyShippingUnitOfWork(sessions)
    app.state.uow_factory = lambda: SqlAlchemyUnitOfWork(sessions)
    app.state.procurement_uow_factory = lambda: SqlAlchemyProcurementUnitOfWork(sessions)
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=master_id, name="Мастер", department="Производство"),
        email="master@example.test", roles=frozenset({"foreman"}), permissions={"production": "edit", "myops": "edit"},
    )
    app.dependency_overrides[shop_now] = lambda: datetime(2026, 9, 22, 9, 0)
    app.dependency_overrides[shop_today] = lambda: datetime(2026, 9, 22).date()
    yield TestClient(app), operator_id
    app.dependency_overrides.pop(authenticated_principal, None)
    app.dependency_overrides.pop(shop_now, None)
    app.dependency_overrides.pop(shop_today, None)
    del app.state.production_uow_factory
    del app.state.techcards_uow_factory
    del app.state.fulfillment_uow_factory
    del app.state.shipping_uow_factory
    del app.state.uow_factory
    del app.state.procurement_uow_factory
    engine.dispose()


def issue_card(project, index, ops, name="Жгут", run="10"):
    now = datetime(2026, 9, 22, 9, 0)
    config = {"ops": [
        {"type": "assembly", "stage": stage, "opNumber": code, "tOp": t_op, "tPrep": t_prep}
        for code, stage, t_op, t_prep in ops
    ]}
    card = ProjectTechcard.create(
        project=project, item_index=index, product_name=name,
        source_calculation="", deadline=None, now=now,
    ).rebuild({
        "operations": [{"code": code or f"OP-{i}", "connector": str(i), "side": ""} for i, (code, *_rest) in enumerate(ops, 1)],
        "build_config": config, "kit": {"part_quantity": run},
    }, now).issue(now)
    with app.state.techcards_uow_factory() as uow:
        uow.techcards.save(card)
        uow.commit()
    return card


def launch_from_card(client, key, project, index, quantity, ops, **extra):
    # Тираж КБ (партия ЭТК) — не меньше запускаемого: запуск сверх тиража КБ — 409 (PB-2a-B2 п. 4).
    card = issue_card(project, index, ops, run=str(max(10, int(quantity))))
    return client.post(
        "/api/production/tasks", headers={"Idempotency-Key": key},
        json={"techcard_id": str(card.id), "quantity": quantity, **extra},
    )


def test_operators_carry_department_for_the_master_board(production_api):
    client, operator_id = production_api

    listed = client.get("/api/production/operators")

    assert listed.status_code == 200, listed.text
    assert {"id": str(operator_id), "name": "Оператор", "site": "ЦАР", "department": "Производство"} in listed.json()["operators"]
    assert listed.json()["viewer_site"] == "ЦАР"
    # Только монтажники: мастер (и директора, админ-учётки) в загрузку и назначение не попадают.
    assert [item["name"] for item in listed.json()["operators"]] == ["Оператор"]


def test_work_goes_only_to_installers(production_api):
    client, _operator_id = production_api
    task = launch_from_card(client, "installers-only", "591K.3", "КБ1", 10, [("OP-01", "Разделка", 60, 120)]).json()["task"]

    refused = client.post(
        f"/api/production/tasks/{task['id']}/operations/{task['operations'][0]['id']}/assign",
        json={"version": task["version"], "operator_ids": ["10000000-0000-0000-0000-000000000001"]},
    )

    assert refused.status_code == 422, refused.text
    assert "Мастер не монтажник" in refused.json()["detail"]


MASTER_ID = UUID("10000000-0000-0000-0000-000000000001")


def _set_shop_worker(user_id, value):
    with app.state.production_uow_factory() as uow:
        uow.session.get(IdentityUserRow, user_id).shop_worker = value
        uow.commit()


def test_a_staff_member_without_the_shop_flag_gets_no_work(production_api):
    # «Кто монтажник» — флаг карточки «Монтажник (работает в цеху)», не роль «Сотрудник» и не площадка.
    client, operator_id = production_api
    client.put(f"/api/production/skills/{operator_id}", json={"skills": [
        {"operation_code": "OP-1", "allowed": True, "stars": 5, "coefficient": "1"},
    ]})
    task = launch_from_card(client, "no-flag", "591K.3", "КБ1", 10, [("OP-1", "Разделка", 60, 0)]).json()["task"]
    _set_shop_worker(operator_id, False)

    listed = client.get("/api/production/operators").json()["operators"]
    refused = client.post(
        f"/api/production/tasks/{task['id']}/operations/{task['operations'][0]['id']}/assign",
        json={"version": task["version"], "operator_ids": [str(operator_id)]},
    )
    planned = client.post(f"/api/production/tasks/{task['id']}/schedule", json={
        "version": task["version"], "replan": False, "max_crew": 2,
    })

    assert listed == []
    assert refused.status_code == 422 and "Оператор не монтажник" in refused.json()["detail"]
    # Авторасчёту некого ставить: монтажников с допуском нет.
    assert planned.status_code == 422, planned.text


def test_a_master_with_the_shop_flag_gets_work_like_a_fitter(production_api):
    # Уровень доступа не важен: мастер (бригадир) с флагом «Монтажник» получает работу, сотрудник без флага — нет.
    client, operator_id = production_api
    _set_shop_worker(MASTER_ID, True)
    _set_shop_worker(operator_id, False)
    client.put(f"/api/production/skills/{MASTER_ID}", json={"skills": [
        {"operation_code": "OP-1", "allowed": True, "stars": 5, "coefficient": "1"},
    ]})
    task = launch_from_card(client, "master-works", "591K.3", "КБ1", 10, [("OP-1", "Разделка", 60, 0)]).json()["task"]
    operation = task["operations"][0]

    listed = client.get("/api/production/operators").json()["operators"]
    planned = client.post(f"/api/production/tasks/{task['id']}/schedule", json={
        "version": task["version"], "replan": False, "max_crew": 2,
    })
    assigned = client.post(
        f"/api/production/tasks/{task['id']}/operations/{operation['id']}/assign",
        json={"version": task["version"], "operator_ids": [str(MASTER_ID)]},
    )

    assert [item["name"] for item in listed] == ["Мастер"]
    assert planned.status_code == 200, planned.text
    assert all(item["operator_ids"] == [str(MASTER_ID)] for item in planned.json()["variants"][0]["operations"])
    assert assigned.status_code == 200, assigned.text
    assert assigned.json()["task"]["operations"][0]["operator_ids"] == [str(MASTER_ID)]


def test_zhuk_staff_are_installers_and_assigned_by_hours_like_tsar(production_api):
    # Владелец 29.10: «ЖУК — показать и планировать как ЦАР» (правило 30.09 «ЖУК по часам не ставят» отменено).
    client, operator_id = production_api
    task = launch_from_card(client, "site-master", "591K.3", "КБ1", 10, [("OP-01", "Разделка", 60, 120)]).json()["task"]
    with app.state.production_uow_factory() as uow:
        uow.session.get(IdentityUserRow, operator_id).site = "ЖУК"
        uow.commit()
    path = f"/api/production/tasks/{task['id']}/operations/{task['operations'][0]['id']}/assign"

    # Мастер ЦАР видит всех монтажников в справочнике, но ставит только своих — как раньше между площадками.
    listed = client.get("/api/production/operators").json()
    refused = client.post(path, json={"version": task["version"], "operator_ids": [str(operator_id)]})
    with app.state.production_uow_factory() as uow:
        uow.session.get(IdentityUserRow, MASTER_ID).site = "ЖУК"
        uow.commit()
    zhuk_master = client.get("/api/production/operators").json()
    allowed = client.post(path, json={"version": task["version"], "operator_ids": [str(operator_id)]})

    assert [(item["name"], item["site"]) for item in listed["operators"]] == [("Оператор", "ЖУК")]
    assert refused.status_code == 422 and "Площадка ЦАР" in refused.json()["detail"], refused.text
    assert zhuk_master["viewer_site"] == "ЖУК"
    assert allowed.status_code == 200, allowed.text
    operation = allowed.json()["task"]["operations"][0]
    assert operation["operator_ids"] == [str(operator_id)] and operation["planned_start"] is not None


def test_task_is_handed_to_zhuk_whole_and_can_be_taken_back(production_api):
    client, operator_id = production_api
    task = launch_from_card(client, "hand-over", "591K.3", "КБ1", 10, [("OP-01", "Разделка", 60, 120)]).json()["task"]
    path = f"/api/production/tasks/{task['id']}/operations/{task['operations'][0]['id']}/assign"
    assigned = client.post(path, json={"version": task["version"], "operator_ids": [str(operator_id)]}).json()["task"]

    handed = client.post(f"/api/production/tasks/{task['id']}/handover", json={"version": assigned["version"], "site": "ЖУК"})
    blocked = client.post(path, json={"version": handed.json()["task"]["version"], "operator_ids": [str(operator_id)]})
    back = client.post(f"/api/production/tasks/{task['id']}/handover", json={"version": handed.json()["task"]["version"], "site": ""})

    assert handed.status_code == 200, handed.text
    assert handed.json()["task"]["handed_to"] == "ЖУК"
    assert handed.json()["task"]["operations"][0]["operator_ids"] == []
    assert handed.json()["task"]["operations"][0]["planned_start"] is None
    assert blocked.status_code == 422 and "отдано в ЖУК" in blocked.json()["detail"]
    assert back.status_code == 200, back.text
    assert back.json()["task"]["handed_to"] == ""


def test_master_launches_route_snapshot_assigns_multiple_people_and_preserves_cancelled_task(production_api):
    client, operator_id = production_api
    launched = launch_from_card(
        client, "project-591k3-kb1-v1", "591K.3", "КБ1", 10,
        [("OP-01", "Разделка", 60, 120)], deadline="2026-10-01",
    )
    task = launched.json()["task"]
    assigned = client.post(
        f"/api/production/tasks/{task['id']}/operations/{task['operations'][0]['id']}/assign",
        json={"version": task["version"], "operator_ids": [str(operator_id)]},
    )
    assigned_task = assigned.json()["task"]
    cancelled = client.post(
        f"/api/production/tasks/{task['id']}/cancel",
        json={"version": assigned_task["version"], "cancelled": True},
    )
    listed = client.get("/api/production/tasks")

    assert launched.status_code == 200, launched.text
    assert task["number"] == "ПЗ-0001"
    assert (task["project"], task["item"], task["name"]) == ("591K.3", "КБ1", "Жгут")
    assert task["operations"][0]["code"] == "OP-01"
    assert task["operations"][0]["norm_seconds"] == 600  # 60 с × 10 шт., подготовка 120 с в плане не считается
    assert assigned.status_code == 200, assigned.text
    assert assigned_task["operations"][0]["operator_ids"] == [str(operator_id)]
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["task"]["status"] == "Отменено"
    assert listed.json()["tasks"][0]["operations"][0]["operator_ids"] == [str(operator_id)]


def test_operator_cannot_mutate_resource_plan(production_api):
    client, operator_id = production_api
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=operator_id, name="Оператор", department="Производство"),
        email="operator@example.test", roles=frozenset({"operator"}), permissions={"myops": "edit"},
    )

    response = client.post(
        "/api/production/tasks", headers={"Idempotency-Key": "forbidden"},
        json={"techcard_id": "10000000-0000-0000-0000-00000000000a", "quantity": 1},
    )

    assert response.status_code == 403


def test_master_replaces_shop_calendar_with_validated_absence(production_api):
    client, operator_id = production_api
    saved = client.put("/api/production/calendar", json={
        "holidays": ["2026-11-04"],
        "shift": {
            "weekdays": [0, 1, 2, 3, 4], "start": "08:30", "finish": "18:00",
            "breaks": [["12:30", "13:00"]], "effective_hours": "8.5",
        },
        "absences": [{
            "operator_id": str(operator_id), "from_date": "2026-10-01",
            "to_date": "2026-10-03", "kind": "Отпуск",
        }],
    })
    loaded = client.get("/api/production/calendar")

    assert saved.status_code == 204, saved.text
    assert loaded.json()["holidays"] == ["2026-11-04"]
    assert loaded.json()["shift"] == {
        "weekdays": [0, 1, 2, 3, 4], "start": "08:30", "finish": "18:00",
        "breaks": [["12:30", "13:00"]], "effective_hours": "8.5",
    }
    absence = loaded.json()["absences"][0]
    assert absence["id"]
    assert {key: absence[key] for key in ("operator_id", "from_date", "to_date", "kind")} == {
        "operator_id": str(operator_id),
        "from_date": "2026-10-01",
        "to_date": "2026-10-03",
        "kind": "Отпуск",
    }


def test_master_previews_and_applies_schedule_from_competency_matrix(production_api):
    client, operator_id = production_api
    skills = client.put(f"/api/production/skills/{operator_id}", json={"skills": [
        {"operation_code": "OP-1", "allowed": True, "stars": 5, "coefficient": "1.2"},
        {"operation_code": "OP-2", "allowed": True, "stars": 4, "coefficient": "1"},
    ]})
    launched = launch_from_card(
        client, "auto-schedule-v1", "708К.2", "КБ1", 20,
        [("OP-1", "Резка", 60, 0), ("OP-2", "Сборка", 120, 0)], deadline="2026-09-30",
    ).json()["task"]
    preview = client.post(f"/api/production/tasks/{launched['id']}/schedule", json={
        "version": launched["version"], "replan": False, "max_crew": 2,
    })
    whole = preview.json()["variants"][0]
    applied = client.post(f"/api/production/tasks/{launched['id']}/schedule/apply", json={
        "version": launched["version"], "replan": False, "max_crew": 2,
        "transfer_batch": whole["transfer_batch"],
    })

    assert skills.status_code == 204, skills.text
    assert preview.status_code == 200, preview.text
    assert whole["transfer_batch"] == 20
    assert len(whole["operations"]) == 2
    assert applied.status_code == 200, applied.text
    assert applied.json()["task"]["version"] == launched["version"] + 1
    assert all(item["operator_ids"] == [str(operator_id)] for item in applied.json()["task"]["operations"])


def test_native_production_plan_combines_project_snapshot_techcard_task_and_journal(production_api):
    client, _operator_id = production_api
    now = datetime(2026, 9, 22, 9, 0)
    card = ProjectTechcard.create(
        project="708К.4", item_index="КБ1", product_name="Жгут",
        source_calculation="", deadline=None, now=now,
    ).rebuild({"operations": [{"code": "OP-1", "connector": "A", "side": "A"}]}, now).issue(now)
    with app.state.techcards_uow_factory() as uow:
        uow.techcards.save(card)
        uow.commit()

    snapshot = _put_registry(client, json={"projects": [{
        "project": "708к.4", "customer": "Заказчик", "opened_on": "2026-09-01",
        "deadline": "2026-10-01", "status": "Новый", "terminal": False,
    }]})
    blocked = client.post("/api/production/plan/events", json={
        "project": "708К.4", "kind": "block", "blocker": "СТОП", "text": "Ждём детали",
    })
    deadline = client.post("/api/production/plan/events", json={
        "project": "708К.4", "kind": "deadline", "deadline": "2026-09-30",
    })
    launched = client.post(
        "/api/production/tasks", headers={"Idempotency-Key": "plan-708k4-kb1"},
        json={"techcard_id": str(card.id), "quantity": 10},
    )
    loaded = client.get("/api/production/plan")

    assert snapshot.status_code == 200, snapshot.text
    assert blocked.status_code == 201, blocked.text
    assert deadline.status_code == 201, deadline.text
    assert launched.status_code == 200, launched.text
    assert loaded.status_code == 200, loaded.text
    row = loaded.json()["rows"][0]
    assert row["project"] == "708К.4"
    assert row["customer"] == "Заказчик"
    assert row["stage"] == "Новый"  # задание запущено, работа не начата; ТК выдана — отметка, не этап (29.10)
    assert row["stage_manual"] is False
    assert {key: row[key] for key in ("tc_ready", "kit_picked", "tc_manual", "kit_manual")} == {
        "tc_ready": True, "kit_picked": False, "tc_manual": None, "kit_manual": None,
    }
    assert row["kits"] == [{
        "item_index": "КБ1", "status": "Новый", "manual": False,
        "tc": True, "kit": False, "skipped": [],
        "review": {
            "value": "не проверена", "text": "ТК выдана", "who": "генератор",
            "occurred_at": "2026-09-22T09:00:00",
        },
    }]
    assert row["deadline"] == "2026-09-30"
    assert row["days_left"] == 8
    assert row["work_days_left"] == 6
    assert row["blocker"]["type"] == "СТОП"
    assert row["plan"] == {"tasks": 1, "assigned": 0, "total": 1, "start": None, "finish": None}
    assert [event["kind"] for event in row["events"]] == ["Дедлайн", "Блокер"]


def test_production_plan_persists_manual_kit_stage_and_review(production_api):
    client, _operator_id = production_api
    _put_registry(client, json={"projects": [{
        "project": "708К.4", "status": "Новый", "terminal": False,
    }]})
    stage = client.post("/api/production/plan/events", json={
        "project": "708К.4", "kind": "stage", "item_index": "КБ1", "value": "В работе",
    })
    review = client.post("/api/production/plan/events", json={
        "project": "708К.4", "kind": "tcReview", "item_index": "КБ1",
        "value": "с погрешностями", "text": "перепутан контакт 2",
    })

    assert stage.status_code == 201, stage.text
    assert review.status_code == 201, review.text
    assert review.json()["event"]["item_index"] == "КБ1"
    assert review.json()["event"]["value"] == "с погрешностями"


def test_production_plan_sheet_columns_and_manual_marks_persist(production_api):
    client, _operator_id = production_api
    card = issue_card("708К.4", "КБ1", [("OP-1", "Резка", 60, 0)])
    _put_registry(client, json={"projects": [{
        "project": "708К.4", "customer": "Заказчик", "deadline": "2026-10-01", "status": "Новый", "terminal": False,
    }]})
    client.post("/api/production/tasks", headers={"Idempotency-Key": "sheet-708k4"},
                json={"techcard_id": str(card.id), "quantity": 10})

    marks = [
        {"field": "comment", "text": "ждём ответ заказчика"},
        {"field": "kit_arrival", "value": "2026-10-09"},
        {"field": "test_sb", "value": "да"},
        {"field": "in_plan", "value": "да"},
        {"field": "in_plan", "value": "авто"},
        {"field": "day:2026-09-25", "value": "П"},
    ]
    saved = [client.post("/api/production/plan/events", json={"project": "708К.4", "kind": "mark", **mark}) for mark in marks]
    bad = client.post("/api/production/plan/events", json={"project": "708К.4", "kind": "mark", "field": "ready", "value": "300"})
    status_mark = client.post("/api/production/plan/events", json={
        "project": "708К.4", "kind": "mark", "field": "status", "value": "холд",
    })
    loaded = client.get("/api/production/plan")

    assert [response.status_code for response in saved] == [201] * len(marks), [r.text for r in saved]
    assert saved[0].json()["event"]["field"] == "comment"
    assert saved[0].json()["event"]["kind"] == "Отметка плана"
    assert bad.status_code == 422
    assert status_mark.status_code == 422
    assert "меняйте этап" in status_mark.text
    body = loaded.json()
    assert "ОТГРУЖЕН" in body["shop_statuses"]
    assert (body["calendar_from"], body["calendar_to"]) == ("2026-09-15", "2026-11-21")
    row = body["rows"][0]
    sheet = row["sheet"]
    assert sheet["status"] == {"value": "Новый", "auto": "Новый", "manual": False}
    assert sheet["tc_ready"] == {"value": "да", "auto": "да", "manual": False}
    assert row["group"] == "active"
    assert sheet["comment"]["value"] == "ждём ответ заказчика"
    assert sheet["kit_arrival"]["value"] == "2026-10-09" and sheet["kit_arrival"]["manual"] is True
    assert sheet["test_sb"]["value"] == "да"
    assert sheet["in_plan"] == {"value": "нет", "auto": "нет", "manual": False}
    assert sheet["tc_ready"]["value"] == "да"
    assert sheet["ready"]["value"] == "0"
    assert row["calendar"]["notes"] == {"2026-09-25": "П"}
    with app.state.production_uow_factory() as uow:
        audit = [row.details for row in uow.session.scalars(select(AuditEventRow).where(
            AuditEventRow.event_type == "production.plan_event_added"))]
    mark_audit = [details for details in audit if details["kind"] == "Отметка плана"]
    assert len(mark_audit) == len(marks)
    assert {"project": "708К.4", "kind": "Отметка плана", "field": "test_sb", "value": "да"} in mark_audit


def test_production_plan_rejects_note_for_unknown_project(production_api):
    client, _operator_id = production_api
    response = client.post("/api/production/plan/events", json={
        "project": "1К.1", "kind": "note", "text": "Нет в реестре",
    })
    assert response.status_code == 422
    assert response.json()["detail"] == "Проект не найден в реестре."


def test_bare_registry_project_without_kits_or_journal_is_not_in_the_plan(production_api):
    # PP-1, ProdPlan.gs prodPlanData_: строка реестра без состава и без журнала в план не попадает.
    client, _operator_id = production_api
    saved = _put_registry(client, json={"projects": [{
        "project": "714К.", "customer": "Заказчик", "opened_on": "2026-09-01",
        "status": "Новый", "terminal": False,
    }]})
    loaded = client.get("/api/production/plan")

    assert saved.status_code == 200, saved.text
    assert loaded.status_code == 200, loaded.text
    assert loaded.json()["rows"] == []


def test_stage_mark_without_kb_sets_stage_of_project_without_kits(production_api):
    client, _operator_id = production_api
    _put_registry(client, json={"projects": [{
        "project": "70К.26.13", "customer": "Заказчик", "status": "Новый", "terminal": False,
    }]})
    stage = client.post("/api/production/plan/events", json={
        "project": "70К.26.13", "kind": "stage", "item_index": "", "value": "Отгружено",
        "text": "по листу цеха",
    })
    blocked = client.post("/api/production/plan/events", json={
        "project": "70К.26.13", "kind": "block", "blocker": "ОЖИД ИНФ", "text": "ждём ответ",
    })
    review = client.post("/api/production/plan/events", json={
        "project": "70К.26.13", "kind": "tcReview", "item_index": "", "value": "проверена",
    })
    bad_kb = client.post("/api/production/plan/events", json={
        "project": "70К.26.13", "kind": "stage", "item_index": "корпус", "value": "В работе",
    })
    loaded = client.get("/api/production/plan")

    assert stage.status_code == 201, stage.text
    assert stage.json()["event"]["item_index"] == ""
    assert blocked.status_code == 201, blocked.text
    assert review.status_code == 422
    assert review.json()["detail"] == "Укажи КБ."
    assert bad_kb.status_code == 422
    assert bad_kb.json()["detail"] == "Укажи КБ."
    row = loaded.json()["rows"][0]
    assert (row["project"], row["stage"], row["stage_manual"], row["kits"]) == ("70К.26.13", "Отгружено", True, [])
    assert row["blocker"]["type"] == "ОЖИД ИНФ"


def test_operator_starts_and_cancels_work_from_confirmed_previous_box(production_api):
    client, operator_id = production_api
    launched = launch_from_card(
        client, "execution-api-v1", "591K.3", "КБ-1", 10,
        [("", "Подготовка", 0, 0), ("", "Сборка", 0, 0)],
    ).json()["task"]
    task = launched
    for operation in launched["operations"]:
        response = client.post(
            f"/api/production/tasks/{task['id']}/operations/{operation['id']}/assign",
            json={"version": task["version"], "operator_ids": [str(operator_id)]},
        )
        assert response.status_code == 200, response.text
        task = response.json()["task"]
    now = datetime(2026, 9, 22, 9, 0)
    source = ProductionBox.create(
        task_id=UUID(task["id"]), operation_id=UUID(task["operations"][0]["id"]),
        item="КБ-1", operation_position=1, operator_id=operator_id, created_at=now,
    ).add_output(Decimal("10"))
    source = source.close(format_box_number(104233), "Оператор", now).confirm("Мастер", now)
    with app.state.production_uow_factory() as uow:
        uow.boxes.save(source)
        uow.commit()
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=operator_id, name="Оператор", department="Производство"),
        email="operator@example.test", roles=frozenset({"operator"}), permissions={"myops": "edit"},
    )

    inputs = client.get(
        f"/api/production/tasks/{task['id']}/operations/{task['operations'][1]['id']}/inputs",
    )
    started = client.post(
        f"/api/production/tasks/{task['id']}/operations/{task['operations'][1]['id']}/work/start",
        json={"inputs": [source.number]},
    )
    running = client.get("/api/production/my/execution").json()["session"]
    cancelled = client.post(f"/api/production/work/{started.json()['session']['id']}/cancel")

    assert running["input_limit"] == "10"
    assert inputs.status_code == 200, inputs.text
    assert inputs.json()["boxes"][0]["number"] == "104233-2"
    assert started.status_code == 200, started.text
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["session"]["status"] == "Отменена"


def test_hand_in_part_and_continue_keeps_working_from_the_same_box(production_api):
    # Редизайн «Мои задания» 10.12: «Продолжаю эту работу» — сдача части не заканчивает работу, новая начинается в той
    # же транзакции с остатком той же входной коробки; этап сдан целиком — продолжать нечего.
    client, operator_id = production_api
    app.dependency_overrides[shop_now] = lambda: datetime(2026, 9, 22, 10, 0, tzinfo=SHOP_TZ)  # вторник, в смену
    task = launch_from_card(
        client, "continue-api-v1", "591K.3", "КБ-1", 10,
        [("", "Подготовка", 0, 0), ("", "Сборка", 0, 0)],
    ).json()["task"]
    for operation in list(task["operations"]):
        task = client.post(
            f"/api/production/tasks/{task['id']}/operations/{operation['id']}/assign",
            json={"version": task["version"], "operator_ids": [str(operator_id)]},
        ).json()["task"]
    now = datetime(2026, 9, 22, 9, 0)
    source = ProductionBox.create(
        task_id=UUID(task["id"]), operation_id=UUID(task["operations"][0]["id"]),
        item="КБ-1", operation_position=1, operator_id=operator_id, created_at=now,
    ).add_output(Decimal("10")).close(format_box_number(104233), "Оператор", now).confirm("Мастер", now)
    with app.state.production_uow_factory() as uow:
        uow.boxes.save(source)
        uow.commit()
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=operator_id, name="Оператор", department="Производство"),
        email="operator@example.test", roles=frozenset({"operator"}), permissions={"myops": "edit"},
    )
    started = client.post(
        f"/api/production/tasks/{task['id']}/operations/{task['operations'][1]['id']}/work/start",
        json={"inputs": [source.number]},
    ).json()["session"]

    first = client.post(f"/api/production/work/{started['id']}/submit", headers={"Idempotency-Key": "continue-1"},
                        json={"good_quantity": "3", "defect_quantity": "1", "defect_character": "Недосыл",
                              "defect_description": "контакт 2", "continue_work": True})
    replay = client.post(f"/api/production/work/{started['id']}/submit", headers={"Idempotency-Key": "continue-1"},
                         json={"good_quantity": "3", "defect_quantity": "1", "defect_character": "Недосыл",
                               "defect_description": "контакт 2", "continue_work": True})
    running = client.get("/api/production/my/execution").json()["session"]

    assert first.status_code == 200, first.text
    assert first.json()["session"]["status"] == "Завершена"
    continued = first.json()["continued"]
    assert continued["status"] == "В работе" and continued["id"] != started["id"]
    assert replay.status_code == 200, replay.text
    assert replay.json()["continued"]["id"] == continued["id"]
    assert running["id"] == continued["id"]
    assert running["input_limit"] == "6"
    assert running["input_boxes"] == [source.code or source.number]
    assert running["in_shift"] is True

    last = client.post(f"/api/production/work/{continued['id']}/submit",
                       json={"good_quantity": "6", "defect_quantity": "0", "continue_work": True})
    assert last.status_code == 200, last.text
    assert last.json()["continued"] is None
    assert client.get("/api/production/my/execution").json()["session"] is None


def test_hand_in_without_continue_ends_the_work(production_api):
    client, operator_id = production_api
    task = launch_from_card(
        client, "no-continue-api-v1", "591K.3", "КБ-1", 10, [("", "Подготовка", 0, 0)],
    ).json()["task"]
    operation = task["operations"][0]
    client.post(f"/api/production/tasks/{task['id']}/operations/{operation['id']}/assign",
                json={"version": task["version"], "operator_ids": [str(operator_id)]})
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=operator_id, name="Оператор", department="Производство"),
        email="operator@example.test", roles=frozenset({"operator"}), permissions={"myops": "edit"},
    )
    started = client.post(f"/api/production/tasks/{task['id']}/operations/{operation['id']}/work/start", json={}).json()["session"]
    handed = client.post(f"/api/production/work/{started['id']}/submit", json={"good_quantity": "3"})
    assert handed.status_code == 200, handed.text
    assert handed.json()["continued"] is None
    assert client.get("/api/production/my/execution").json()["session"] is None
    # Первая операция (без входных коробок) продолжается, пока по этапу есть что сдавать.
    again = client.post(f"/api/production/tasks/{task['id']}/operations/{operation['id']}/work/start", json={}).json()["session"]
    more = client.post(f"/api/production/work/{again['id']}/submit", json={"good_quantity": "3", "continue_work": True})
    assert more.status_code == 200, more.text
    assert more.json()["continued"]["status"] == "В работе"


def test_operator_corrects_returned_box_down_through_api(production_api):
    client, operator_id = production_api
    master = app.dependency_overrides[authenticated_principal]
    operator = lambda: Principal(
        actor=Actor(id=operator_id, name="Оператор", department="Производство"),
        email="operator@example.test", roles=frozenset({"operator"}), permissions={"myops": "edit"},
    )
    task = launch_from_card(
        client, "correction-api-v1", "591K.3", "КБ-1", 10,
        [("", "Подготовка", 0, 0), ("", "Сборка", 0, 0)],
    ).json()["task"]
    for operation in list(task["operations"]):
        task = client.post(
            f"/api/production/tasks/{task['id']}/operations/{operation['id']}/assign",
            json={"version": task["version"], "operator_ids": [str(operator_id)]},
        ).json()["task"]
    now = datetime(2026, 9, 22, 9, 0)
    source = ProductionBox.create(
        task_id=UUID(task["id"]), operation_id=UUID(task["operations"][0]["id"]),
        item="КБ-1", operation_position=1, operator_id=operator_id, created_at=now,
    ).add_output(Decimal("10")).close(format_box_number(104233), "Оператор", now).confirm("Мастер", now)
    with app.state.production_uow_factory() as uow:
        uow.boxes.save(source)
        uow.commit()

    app.dependency_overrides[authenticated_principal] = operator
    started = client.post(
        f"/api/production/tasks/{task['id']}/operations/{task['operations'][1]['id']}/work/start",
        json={"inputs": [source.number]},
    ).json()["session"]
    box = client.post(f"/api/production/work/{started['id']}/submit", json={"good_quantity": "10"}).json()["box"]
    app.dependency_overrides[authenticated_principal] = master
    # Подтверждения мастером нет (13.10): маршрута /confirm нет, вернуть коробку мастер без правки «ОТК» не может.
    assert client.post(f"/api/production/boxes/{box['id']}/confirm", json={"version": box["version"]}).status_code in (404, 405)
    refused = client.post(
        f"/api/production/boxes/{box['id']}/return", json={"version": box["version"], "reason": "Пересчитать"},
    )
    assert refused.status_code == 403
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=UUID("10000000-0000-0000-0000-000000000001"), name="Контролёр", department="ОТК"),
        email="qc@example.test", roles=frozenset({"qc"}), permissions={"quality": "edit"},
    )
    box = client.post(
        f"/api/production/boxes/{box['id']}/return", json={"version": box["version"], "reason": "Пересчитать"},
    ).json()["box"]
    app.dependency_overrides[authenticated_principal] = operator

    outputs = client.get(f"/api/production/boxes/{box['id']}/outputs")
    corrected = client.post(f"/api/production/boxes/{box['id']}/correct", json={
        "version": box["version"], "output_id": outputs.json()["outputs"][0]["id"],
        "good_quantity": "8", "defect_quantity": "0",
    })
    again = client.post(f"/api/production/boxes/{box['id']}/correct", json={
        "version": corrected.json()["box"]["version"], "output_id": corrected.json()["output"]["id"],
        "good_quantity": "7", "defect_quantity": "0",
    })
    after = client.get(f"/api/production/boxes/{box['id']}/outputs")

    assert outputs.status_code == 200, outputs.text
    assert [item["good_quantity"] for item in outputs.json()["outputs"]] == ["10"]
    assert corrected.status_code == 200, corrected.text
    assert corrected.json()["box"]["quantity"] == "8"
    assert corrected.json()["box"]["status"] == "Закрыта оператором"
    assert corrected.json()["output"]["correction_of_id"] == outputs.json()["outputs"][0]["id"]
    assert again.status_code == 422
    assert "не возвращена" in again.json()["detail"]
    assert [item["id"] for item in after.json()["outputs"]] == [corrected.json()["output"]["id"]]


def test_launch_only_from_issued_techcard_and_launchable_counts_launched(production_api):
    client, _operator_id = production_api
    now = datetime(2026, 9, 22, 9, 0)
    draft = ProjectTechcard.create(
        project="800К.1", item_index="КБ2", product_name="Черновик",
        source_calculation="", deadline=None, now=now,
    ).rebuild({"operations": [{"code": "OP-1", "connector": "A", "side": "A"}]}, now)
    with app.state.techcards_uow_factory() as uow:
        uow.techcards.save(draft)
        uow.commit()

    refused = client.post(
        "/api/production/tasks", headers={"Idempotency-Key": "draft"},
        json={"techcard_id": str(draft.id), "quantity": 5},
    )
    manual = client.post(
        "/api/production/tasks", headers={"Idempotency-Key": "manual"},
        json={"project": "P", "item": "I", "quantity": 1, "operations": [{"position": 1, "stage": "Этап"}]},
    )
    launched = launch_from_card(client, "kb1-a", "800К.1", "кб1", 7, [("OP-1", "Резка", 30, 60)])
    launchable = client.get("/api/production/launchable")

    assert refused.status_code == 422
    assert refused.json()["detail"] == "Техкарта «800К.1КБ2» не выдана — запускать нечего"
    assert manual.status_code == 422
    assert launched.status_code == 200, launched.text
    assert launchable.json()["items"] == [{
        "techcard_id": launchable.json()["items"][0]["techcard_id"], "project": "800К.1", "index": "кб1",
        "item": "800К.1КБ1", "name": "Жгут", "customer": "", "run": "10", "deadline": None, "launched": 7,
        "written_off": 0, "remainder": 3, "operations": 1,
        "warnings": [],
    }]
    assert launched.json()["warnings"] == []


def test_launch_with_a_scheme_that_does_not_fit_goes_as_a_chain_and_warns_the_master(production_api):
    client, _operator_id = production_api
    now = datetime(2026, 9, 22, 9, 0)
    card = ProjectTechcard.create(
        project="800К.3", item_index="КБ1", product_name="Жгут", source_calculation="", deadline=None, now=now,
    ).rebuild({
        "operations": [{"code": "OP-1", "connector": "1", "side": ""}, {"code": "OP-2", "connector": "2", "side": ""}],
        "build_config": {"ops": [
            {"type": "assembly", "stage": "Резка", "opNumber": "OP-1", "tOp": 30, "tPrep": 60},
            {"type": "assembly", "stage": "Сборка", "opNumber": "OP-2", "tOp": 30, "tPrep": 60},
        ]},
        "kit": {"part_quantity": "10"},
        # Операция 2 не попала ни в один блок: схема к техкарте не подходит.
        "route": {"source": "manual", "blocks": [{"key": "b1", "ops": [1], "final": True}], "edges": []},
    }, now).issue(now)
    with app.state.techcards_uow_factory() as uow:
        uow.techcards.save(card)
        uow.commit()

    launchable = client.get("/api/production/launchable").json()["items"]
    launched = client.post(
        "/api/production/tasks", headers={"Idempotency-Key": "bad-scheme"},
        json={"techcard_id": str(card.id), "quantity": 10},
    )

    expected = [
        "Схема полуфабрикатов техкарты не подошла к её операциям (операция 2 не входит ни в один блок) — этапы "
        "задания идут цепочкой по порядку операций. Поправьте схему в техкарте и выпустите её заново.",
    ]
    assert [item["warnings"] for item in launchable if item["project"] == "800К.3"] == [expected]
    assert launched.status_code == 200, launched.text
    assert launched.json()["warnings"] == expected
    operations = launched.json()["task"]["operations"]
    assert [operation["position"] for operation in operations] == [1, 2]
    assert [len(operation["inputs"]) for operation in operations] == [0, 1]


def test_assign_preview_warns_about_admission_and_applies_speed_coefficient(production_api):
    client, operator_id = production_api
    # Второй монтажник без допуска (мастер работу не получает — он не монтажник).
    master_id = UUID("10000000-0000-0000-0000-000000000003")
    with app.state.production_uow_factory() as uow:
        uow.session.add(IdentityUserRow(id=master_id, login="novice", email="novice@example.test", name="Мастер",
                                        department="Монтаж", role="staff", site="ЦАР", active=True, shop_worker=True))
        uow.commit()
    client.put(f"/api/production/skills/{operator_id}", json={"skills": [
        {"operation_code": "OP-1", "allowed": True, "stars": 5, "coefficient": "2"},
    ]})
    task = launch_from_card(client, "coef", "801К.1", "КБ1", 10, [("OP-1", "Резка", 360, 0)]).json()["task"]
    operation = task["operations"][0]

    preview = client.post(
        f"/api/production/tasks/{task['id']}/operations/{operation['id']}/assign",
        json={"version": task["version"], "operator_ids": [str(operator_id), str(master_id)], "dry": True},
    )
    after = client.get("/api/production/tasks").json()["tasks"][0]
    fast = client.post(
        f"/api/production/tasks/{task['id']}/operations/{operation['id']}/assign",
        json={"version": task["version"], "operator_ids": [str(operator_id)]},
    )
    codes = client.get("/api/production/skills").json()["operation_codes"]

    assert preview.status_code == 200, preview.text
    assert preview.json()["dry"] is True
    assert preview.json()["plan"]["warnings"] == ["Мастер: нет допуска к операции OP-1"]
    assert after["version"] == task["version"]
    assert after["operations"][0]["operator_ids"] == []
    # 360 с/шт × 10 шт при коэффициенте 2 — 30 минут работы вместо часа, на часах 35 (7 ч чистых из 8).
    assert fast.json()["plan"] == {"start": "2026-09-22T09:00:00", "finish": "2026-09-22T09:35:00", "warnings": [], "notices": [], "saved": True}
    # Название — общее по коду; текста шага КБ («Резка») в строке нет, без названия экран показывает код.
    assert codes == [{"code": "OP-1", "name": ""}]


def test_task_list_reports_operation_fact_state_and_wip(production_api):
    client, operator_id = production_api
    task = launch_from_card(
        client, "fact", "802К.1", "КБ1", 10, [("", "Подготовка", 0, 0), ("", "Сборка", 0, 0)],
    ).json()["task"]
    for operation in list(task["operations"]):
        task = client.post(
            f"/api/production/tasks/{task['id']}/operations/{operation['id']}/assign",
            json={"version": task["version"], "operator_ids": [str(operator_id)]},
        ).json()["task"]
    now = datetime(2026, 9, 22, 9, 0)
    source = ProductionBox.create(
        task_id=UUID(task["id"]), operation_id=UUID(task["operations"][0]["id"]),
        item="КБ1", operation_position=1, operator_id=operator_id, created_at=now,
    ).add_output(Decimal("10")).close(format_box_number(104300), "Оператор", now).confirm("Мастер", now)
    with app.state.production_uow_factory() as uow:
        uow.boxes.save(source)
        uow.commit()
    master = app.dependency_overrides[authenticated_principal]
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=operator_id, name="Оператор", department="Производство"),
        email="operator@example.test", roles=frozenset({"operator"}), permissions={"myops": "edit"},
    )
    started = client.post(
        f"/api/production/tasks/{task['id']}/operations/{task['operations'][1]['id']}/work/start",
        json={"inputs": [source.number]},
    ).json()["session"]
    client.post(f"/api/production/work/{started['id']}/submit", json={"good_quantity": "3", "defect_quantity": "1", "defect_character": "Обрыв", "defect_description": "обрыв жилы"})
    mine = client.get("/api/production/my").json()["tasks"]
    app.dependency_overrides[authenticated_principal] = master
    listed = client.get("/api/production/tasks").json()["tasks"][0]["operations"]

    assert listed[0]["state"] == "не начата"
    assert listed[0]["wip"] == {"ok": "6", "closed": "0"}
    assert listed[1]["fact"] == {"good": "3", "defect": "1", "processed": "4", "reworked": "0"}
    # Время последней сдачи — у операции со сдачей; без сдач — пусто.
    assert listed[1]["last_handed_at"] == "2026-09-22T09:00:00" and listed[0]["last_handed_at"] is None
    assert listed[1]["state"] == "в работе"
    assert listed[1]["wip"] == {"ok": "0", "closed": "3"}
    assert [item["operations"][0]["first"] for item in mine] == [True, False]
    assert mine[1]["operations"][0]["mates"] == []


def test_production_plan_survives_a_failing_source(production_api):
    # ProdPlan.gs prodPlanData_: «Недоступный источник не валит план — его колонка будет пустой» (PP-5).
    client, _operator_id = production_api
    _put_registry(client, json={"projects": [{
        "project": "714К.", "customer": "Заказчик", "status": "Новый", "terminal": False,
    }]})
    client.post("/api/production/plan/events", json={"project": "714К.", "kind": "note", "text": "в работе"})

    def broken():
        raise RuntimeError("источник недоступен")

    saved = app.state.shipping_uow_factory, app.state.procurement_uow_factory
    app.state.shipping_uow_factory = broken
    app.state.procurement_uow_factory = broken
    try:
        loaded = client.get("/api/production/plan")
    finally:
        app.state.shipping_uow_factory, app.state.procurement_uow_factory = saved

    assert loaded.status_code == 200, loaded.text
    assert [row["project"] for row in loaded.json()["rows"]] == ["714К.1"]


def test_first_operation_starts_and_submits_without_an_issued_kit(production_api):
    # SUPPLYMAP начинает первый этап без выданного комплекта: складские партии — по желанию.
    client, operator_id = production_api
    task = launch_from_card(
        client, "no-kit-v1", "591K.3", "КБ-1", 10, [("", "Подготовка", 0, 0)],
    ).json()["task"]
    operation = task["operations"][0]
    assigned = client.post(
        f"/api/production/tasks/{task['id']}/operations/{operation['id']}/assign",
        json={"version": task["version"], "operator_ids": [str(operator_id)]},
    )
    assert assigned.status_code == 200, assigned.text
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=operator_id, name="Оператор", department="Производство"),
        email="operator@example.test", roles=frozenset({"operator"}), permissions={"myops": "edit"},
    )

    started = client.post(
        f"/api/production/tasks/{task['id']}/operations/{operation['id']}/work/start", json={},
    )
    assert started.status_code == 200, started.text
    submitted = client.post(
        f"/api/production/work/{started.json()['session']['id']}/submit",
        json={"good_quantity": "3", "defect_quantity": "0"},
    )
    assert submitted.status_code == 200, submitted.text


def test_assigning_operations_one_by_one_keeps_one_time_form(production_api):
    # Демо 29.09: второе поштучное назначение падало 500 — даты из базы без пояса, новая с поясом.
    client, operator_id = production_api
    app.dependency_overrides[shop_now] = lambda: datetime(2026, 9, 22, 9, 0, tzinfo=SHOP_TZ)
    task = launch_from_card(
        client, "one-by-one-v1", "591K.3", "КБ-1", 10,
        [("", "Подготовка", 60, 0), ("", "Сборка", 60, 0)],
    ).json()["task"]
    for operation in task["operations"]:
        response = client.post(
            f"/api/production/tasks/{task['id']}/operations/{operation['id']}/assign",
            json={"version": task["version"], "operator_ids": [str(operator_id)]},
        )
        assert response.status_code == 200, response.text
        task = response.json()["task"]

    assert task["assigned"] == 2
    assert task["planned_start"] == task["operations"][0]["planned_start"]
    assert task["planned_finish"] == task["operations"][1]["planned_finish"]


def _put_registry(client, json):
    """Снимок реестра — право «Проекты: правка» (руководитель проектов); принципал теста возвращается после вызова."""
    previous = app.dependency_overrides[authenticated_principal]
    _as(MASTER_ID, "Руководитель проектов", {"pm"}, {"projects": "edit", "production": "edit"})
    try:
        return client.put("/api/production/plan/projects-snapshot", json=json)
    finally:
        app.dependency_overrides[authenticated_principal] = previous


def _as(user_id, name, roles, permissions):
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=user_id, name=name, department="Производство"),
        email=f"{name}@example.test", roles=frozenset(roles), permissions=permissions,
    )


def _two_op_task(client, operator_id):
    task = launch_from_card(client, "view-as", "802К.1", "КБ1", 10, [("", "Подготовка", 0, 0)]).json()["task"]
    mate = UUID("10000000-0000-0000-0000-000000000003")
    with app.state.production_uow_factory() as uow:
        uow.session.add(IdentityUserRow(id=mate, login="mate", email="mate@example.test", name="Напарник", department="Производство", role="staff", site="ЦАР", active=True, shop_worker=True))
        uow.commit()
    return client.post(
        f"/api/production/tasks/{task['id']}/operations/{task['operations'][0]['id']}/assign",
        json={"version": task["version"], "operator_ids": [str(operator_id), str(mate)]},
    ).json()["task"]


def test_planner_views_the_queue_of_a_chosen_fitter(production_api):
    client, operator_id = production_api
    _two_op_task(client, operator_id)
    # Мастер сам операций не имеет, а у выбранного монтажника очередь есть; напарник считается для выбранного.
    assert client.get("/api/production/my").json()["tasks"] == []
    own_boxes = client.get("/api/production/my/execution")
    viewed = client.get("/api/production/my", params={"operator_id": str(operator_id)})
    viewed_execution = client.get("/api/production/my/execution", params={"operator_id": str(operator_id)})

    assert own_boxes.status_code == 200
    assert viewed.status_code == 200, viewed.text
    operation = viewed.json()["tasks"][0]["operations"][0]
    assert operation["mates"] == ["Напарник"]
    assert operation["my_share"] is None or operation["my_share"]["operator_id"] == str(operator_id)
    assert viewed_execution.status_code == 200 and viewed_execution.json()["session"] is None


def test_master_cannot_view_a_fitter_of_another_site(production_api):
    client, operator_id = production_api
    other = UUID("10000000-0000-0000-0000-000000000004")
    with app.state.production_uow_factory() as uow:
        uow.session.add(IdentityUserRow(id=other, login="zhuk", email="z@example.test", name="Жуковский", department="Производство", role="staff", site="ЖУК", active=True, shop_worker=True))
        uow.commit()

    refused = client.get("/api/production/my", params={"operator_id": str(other)})
    refused_execution = client.get("/api/production/my/execution", params={"operator_id": str(other)})
    _as(MASTER_ID, "full", {"admin"}, {})
    allowed = client.get("/api/production/my", params={"operator_id": str(other)})

    assert refused.status_code == 403 and refused_execution.status_code == 403
    assert allowed.status_code == 200, allowed.text


def test_staff_cannot_pass_operator_id(production_api):
    client, operator_id = production_api
    _as(operator_id, "operator", {"operator"}, {"myops": "edit"})

    own = client.get("/api/production/my", params={"operator_id": str(operator_id)})
    foreign = client.get("/api/production/my", params={"operator_id": str(MASTER_ID)})
    foreign_execution = client.get("/api/production/my/execution", params={"operator_id": str(MASTER_ID)})

    assert own.status_code == 200
    assert foreign.status_code == 403 and foreign_execution.status_code == 403


def test_terminal_project_status_event_and_stage_kinds_still_work_next_to_refused_status_mark(production_api):
    client, _operator_id = production_api
    _put_registry(client, json={"projects": [{
        "project": "708К.4", "customer": "Заказчик", "status": "Новый", "terminal": False,
    }]})

    def post(**body):
        return client.post("/api/production/plan/events", json={"project": "708К.4", **body})

    refused = post(kind="mark", field="status", value="ХОЛД")
    block = post(kind="block", blocker="СТОП", text="ждём")
    unblock = post(kind="unblock", text="снято")
    stage = post(kind="stage", value="В работе")
    _as(MASTER_ID, "Руководитель проектов", {"pm"}, {"projects": "edit", "production": "edit"})
    # last: a stage change on a closed project would reopen it
    closed = post(kind="status", value="Отменён", text="заказчик отказался")

    assert refused.status_code == 422 and "меняйте этап" in refused.text
    assert [r.status_code for r in (closed, block, unblock, stage)] == [201] * 4
    row = client.get("/api/production/plan").json()["rows"][0]
    assert row["terminal"] is True and row["group"] == "closed"


def _plan_project(client, project="708К.4"):
    _put_registry(client, json={"projects": [{
        "project": project, "customer": "Заказчик", "status": "Новый", "terminal": False,
    }]})
    return lambda **body: client.post("/api/production/plan/events", json={"project": project, **body})


def test_cancel_and_return_need_projects_edit_and_cancel_needs_a_reason(production_api):
    """Отмена проекта и возврат в работу — право «Проекты: правка»: кладовщик / мастер с «Производство: правка» — 403
    (раньше проходил 201); отмена без причины — 422; причина в журнале «Статус проекта · Отменён — причина»."""
    client, _operator_id = production_api
    post = _plan_project(client)
    storekeeper = UUID("10000000-0000-0000-0000-000000000005")
    manager = UUID("10000000-0000-0000-0000-000000000006")

    _as(storekeeper, "Сидорова Мария", {"foreman"}, {"production": "edit", "warehouse": "edit"})
    store_cancel = post(kind="status", value="Отменён", text="ошибка")
    _as(manager, "Руководитель проектов", {"pm"}, {"projects": "edit", "production": "edit"})
    no_reason = post(kind="status", value="Отменён", text="  ")
    cancelled = post(kind="status", value="Отменён", text="заказчик отказался")
    _as(storekeeper, "Сидорова Мария", {"foreman"}, {"production": "edit", "warehouse": "edit"})
    store_return = post(kind="stage", value="авто")
    store_return_event = post(kind="status", value="авто")
    still_closed = client.get("/api/production/plan").json()["rows"][0]
    _as(manager, "Руководитель проектов", {"pm"}, {"projects": "edit", "production": "edit"})
    returned = post(kind="stage", value="авто", reason="заказчик вернулся")
    row = client.get("/api/production/plan").json()["rows"][0]

    assert store_cancel.status_code == 403 and "«Проекты» открыты на правку" in store_cancel.json()["detail"]
    assert (no_reason.status_code, no_reason.json()["detail"]) == (422, "Напишите причину отмены проекта.")
    assert cancelled.status_code == 201, cancelled.text
    event = cancelled.json()["event"]
    assert (event["kind"], event["value"], event["text"], event["reason"], event["who"]) == (
        "Статус проекта", "Отменён", "заказчик отказался", "заказчик отказался", "Руководитель проектов")
    assert store_return.status_code == 403 and store_return_event.status_code == 403
    assert still_closed["terminal"] is True
    assert returned.status_code == 201, returned.text
    assert row["terminal"] is False and row["stage"] == "Новый"
    assert [(item["kind"], item["value"]) for item in row["events"][:2]] == [("Статус проекта", "авто"), ("Статус проекта", "Отменён")]


def test_open_project_stage_stays_with_production_edit(production_api):
    """Право на отмену не задевает обычную смену этапа: мастер с «Производство: правка» двигает этап открытого проекта."""
    client, _operator_id = production_api
    post = _plan_project(client)
    _as(UUID("10000000-0000-0000-0000-000000000005"), "Мастер", {"foreman"}, {"production": "edit"})

    moved = post(kind="stage", value="В работе")

    assert moved.status_code == 201, moved.text


def test_plan_deadline_can_be_removed_and_says_vy(production_api):
    """Дедлайн журнала снимается записью без даты («02.01.2027 → без дедлайна»); убирать нечего — 422 на «вы»."""
    client, _operator_id = production_api
    post = _plan_project(client)

    nothing = post(kind="deadline")
    past = post(kind="deadline", deadline="2020-01-01")
    removed = post(kind="deadline", deadline=None)
    row = client.get("/api/production/plan").json()["rows"][0]

    assert (nothing.status_code, nothing.json()["detail"]) == (422, "Дедлайн не ставили в журнале проекта — убирать нечего.")
    assert past.status_code == 201  # прошлую дату подтверждает окно листа; сервер её принимает
    assert removed.status_code == 201 and removed.json()["event"]["text"] == "01.01.2020 → без дедлайна"
    assert row["deadline"] is None


def test_submit_returns_box_code_and_box_search_finds_it(production_api):
    """Код коробки (13.10): после «Сдать» монтажник видит код для подписи; поиск коробок находит её по коду."""
    client, operator_id = production_api
    master = app.dependency_overrides[authenticated_principal]
    operator = lambda: Principal(
        actor=Actor(id=operator_id, name="Оператор", department="Производство"),
        email="operator@example.test", roles=frozenset({"operator"}), permissions={"myops": "edit"},
    )
    task = launch_from_card(client, "box-code-api-v1", "180К.11", "КБ1", 5, [("", "Подготовка", 0, 0)]).json()["task"]
    task = client.post(
        f"/api/production/tasks/{task['id']}/operations/{task['operations'][0]['id']}/assign",
        json={"version": task["version"], "operator_ids": [str(operator_id)]},
    ).json()["task"]
    app.dependency_overrides[authenticated_principal] = operator
    started = client.post(
        f"/api/production/tasks/{task['id']}/operations/{task['operations'][0]['id']}/work/start", json={"inputs": []},
    ).json()["session"]
    submitted = client.post(f"/api/production/work/{started['id']}/submit", json={"good_quantity": "5"})
    app.dependency_overrides[authenticated_principal] = master
    box = submitted.json()["box"]
    found = client.get("/api/production/boxes", params={"q": box["code"].replace("·", " ").lower()})
    missing = client.get("/api/production/boxes", params={"q": "999Х.1·КБ1"})

    assert submitted.status_code == 200, submitted.text
    assert re.fullmatch(r"180К\.11·КБ1·\d\d\.\d\d·ОП01·1", box["code"]), box["code"]
    assert found.status_code == 200, found.text
    assert [item["id"] for item in found.json()["boxes"]] == [box["id"]]
    assert found.json()["boxes"][0]["code"] == box["code"]
    assert missing.json()["boxes"] == []


def test_retired_box_handoff_keeps_auth_and_never_opens_a_unit_of_work(production_api):
    client, operator_id = production_api
    from app.modules.production.api import production_uow_factory

    def forbidden_factory():
        pytest.fail("Старый маршрут приёмки не должен запрашивать UnitOfWork")

    app.dependency_overrides[production_uow_factory] = forbidden_factory
    body = {"version": 1, "finished_good_id": str(operator_id)}
    path = f"/api/production/boxes/{operator_id}/handoff"
    try:
        assert client.post(path, json=body).status_code == 403
        app.dependency_overrides[authenticated_principal] = lambda: Principal(
            actor=Actor(id=operator_id, name="Кладовщик", department="Склад"),
            email="warehouse@example.test", roles=frozenset({"foreman"}),
            permissions={"shipping_goods": "edit"},
        )
        for _ in range(2):
            response = client.post(path, json=body)
            assert response.status_code == 410
            assert "Приёмка с производства" in response.json()["detail"]
    finally:
        app.dependency_overrides.pop(production_uow_factory, None)


def test_task_search_target_reads_one_task_independently_of_list_pagination(production_api):
    client, _operator_id = production_api
    first = launch_from_card(client, "search-first", "591K.3", "КБ1", 10, [("OP-01", "Разделка", 60, 120)]).json()["task"]
    launch_from_card(client, "search-second", "600K.1", "КБ2", 5, [("OP-01", "Разделка", 60, 120)])
    response = client.get("/api/production/tasks", params={"task": first["id"], "limit": 1})
    assert response.status_code == 200, response.text
    assert [task["id"] for task in response.json()["tasks"]] == [first["id"]]
    assert response.json()["next_cursor"] is None
    assert client.get("/api/production/tasks?task=99999999-0000-0000-0000-000000000099").status_code == 404
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(name="Другой", department="Цех"), email="other@example.test", roles=frozenset({"operator"}), permissions={"myops": "view"})
    assert client.get("/api/production/tasks", params={"task": first["id"]}).status_code == 403


def test_registry_snapshot_needs_projects_edit_and_never_closes_or_reopens_a_project(production_api):
    """Снимок реестра заменял реестр целиком под «Производство: правка» и мог закрыть проект без причины и без записи
    журнала (проверка #1279). Теперь — право «Проекты: правка», а смена `terminal` существующего проекта — 409."""
    client, _operator_id = production_api
    row = {"project": "614К.1", "customer": "Заказчик", "status": "В работе", "terminal": False}
    seeded = _put_registry(client, {"projects": [row]})
    client.post("/api/production/plan/events", json={"project": "614К.1", "kind": "note", "text": "в плане"})

    as_storekeeper = client.put("/api/production/plan/projects-snapshot", json={"projects": [{**row, "status": "Отменён", "terminal": True}]})
    closing = _put_registry(client, {"projects": [{**row, "status": "Отменён", "terminal": True}]})
    unchanged = _put_registry(client, {"projects": [{**row, "customer": "Заказчик (новое имя)"}]})
    plan = client.get("/api/production/plan").json()["rows"][0]

    assert seeded.status_code == 200, seeded.text
    assert as_storekeeper.status_code == 403 and "Реестр проектов" in as_storekeeper.json()["detail"]
    assert closing.status_code == 409 and "отмена с причиной" in closing.json()["detail"]
    assert unchanged.status_code == 200
    assert plan["terminal"] is False and plan["customer"] == "Заказчик (новое имя)"


def test_registry_snapshot_cannot_reopen_a_project_closed_in_the_registry(production_api):
    client, _operator_id = production_api
    row = {"project": "614К.1", "customer": "Заказчик", "status": "Отменён", "terminal": True}
    _put_registry(client, {"projects": [row]})

    reopening = _put_registry(client, {"projects": [{**row, "status": "В работе", "terminal": False}]})

    assert reopening.status_code == 409


def test_cancel_and_return_check_the_transition_and_tokens_are_refused(production_api):
    """«Было → станет»: второй отмены нет (409, без второй строки журнала), возврата открытого проекта нет (409);
    руководитель возвращает проект записью «Статус проекта · авто» (201); токен API — 403."""
    client, _operator_id = production_api
    post = _plan_project(client)
    _as(UUID("10000000-0000-0000-0000-000000000006"), "Руководитель проектов", {"pm"}, {"projects": "edit", "production": "edit"})

    open_return = post(kind="status", value="авто")
    first = post(kind="status", value="Отменён", text="заказчик отказался")
    second = post(kind="status", value="Отменён", text="ещё раз")
    returned = post(kind="status", value="авто", text="заказчик вернулся")
    row = client.get("/api/production/plan").json()["rows"][0]
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=UUID("10000000-0000-0000-0000-000000000007"), name="Токен", department="ERP"), email="token@example.test",
        roles=frozenset(), permissions={"production": "edit", "projects": "edit"}, service=True, scopes=frozenset({"production"}),
    )
    token = post(kind="status", value="Отменён", text="токен")

    assert open_return.status_code == 409 and "не закрыт" in open_return.json()["detail"]
    assert first.status_code == 201
    assert second.status_code == 409 and "уже закрыт" in second.json()["detail"]
    assert returned.status_code == 201, returned.text
    assert row["terminal"] is False
    assert [item["value"] for item in row["events"] if item["kind"] == "Статус проекта"] == ["авто", "Отменён"]
    assert token.status_code == 403


def test_plan_row_says_where_the_deadline_comes_from_and_what_stays(production_api):
    """Окно «Дедлайн» листа: источник срока (журнал / ERP партнёра / реестр) и срок под дедлайном журнала."""
    client, _operator_id = production_api
    post = _plan_project(client)
    _put_registry(client, {"projects": [{"project": "708К.4", "customer": "Заказчик", "deadline": "2026-12-23", "status": "Новый", "terminal": False}]})
    post(kind="note", text="в плане")

    def row():
        return client.get("/api/production/plan").json()["rows"][0]

    registry = row()
    post(kind="deadline", deadline="2027-01-17")
    journal = row()
    with app.state.production_uow_factory() as uow:
        uow.plan_events.add(PlanEvent(project="708К.4", occurred_at=datetime(2026, 9, 22, 10), who="ERP партнёра",
                                      kind="Дедлайн", text="из ERP партнёра", deadline=date(2027, 2, 1)))
        uow.commit()
    partner = row()

    assert (registry["deadline"], registry["deadline_source"], registry["deadline_fallback"]) == ("2026-12-23", "registry", None)
    assert (journal["deadline"], journal["deadline_source"]) == ("2027-01-17", "journal")
    assert journal["deadline_fallback"] == {"date": "2026-12-23", "source": "registry"}
    assert (partner["deadline"], partner["deadline_source"]) == ("2027-02-01", "partner")
    from app.workflows.partner_projects import PARTNER_WHO
    from app.workflows.production_plan import PARTNER_DEADLINE_WHO
    assert PARTNER_DEADLINE_WHO == PARTNER_WHO  # строкой в плане — тот модуль импортирует план
