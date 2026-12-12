"""HTTP доски набора комплектов: «когда в цех» и исполнитель в заявках, группы «найдено/похоже/нет/набрано», скан ГРН
(короткая партия, отказ 422, отмена) и «набрать найденное» одной транзакцией (все, выбранные, 409 без частичного резерва)."""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentUnitOfWork
from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production.application import LaunchProductionCommand, launch_production
from app.modules.procurement.infrastructure import SqlAlchemyProcurementUnitOfWork
from app.modules.production.domain import PlanResult, ProductionOperation
from app.modules.production.plan import PlanProjectSnapshot
from app.modules.production.infrastructure import SqlAlchemyProductionReadUnitOfWork, SqlAlchemyProductionUnitOfWork
from app.modules.warehouse.domain import StockLot
from app.shared.clock import moscow_now
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import AuditEventRow, create_schema
from app.workflows import kit_pick_scan
from tests.factories import Actor
from tests.workflows.test_kit_arrival import purchase

NOW = datetime(2026, 12, 8, 10, 0)
KEEPER = Actor(name="Кладовщик", department="Склад")
MASTER = Actor(name="Мастер", department="Производство")
PROJECT = "728К.2"
ARTICLE = "SHF-001T-0.8BS"


@pytest.fixture()
def env():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    factory = lambda: SqlAlchemyFulfillmentUnitOfWork(sessions)
    saved = getattr(app.state, "production_read_uow_factory", None)
    app.state.fulfillment_uow_factory = factory
    app.state.production_read_uow_factory = lambda: SqlAlchemyProductionReadUnitOfWork(sessions)
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=KEEPER, email="receiver@example.test", roles=frozenset({"receiver"}),
        permissions={"fulfillment": "edit", "handout": "edit"},
    )
    app.dependency_overrides[moscow_now] = lambda: NOW
    yield TestClient(app), factory, sessions
    app.dependency_overrides.pop(authenticated_principal, None)
    app.dependency_overrides.pop(moscow_now, None)
    del app.state.fulfillment_uow_factory
    if saved is None:
        del app.state.production_read_uow_factory
    else:
        app.state.production_read_uow_factory = saved
    engine.dispose()


def lot(factory, grn: str, quantity: str, *, article: str = ARTICLE, unit: str = "шт", name: str = "Контакт") -> StockLot:
    item = StockLot.create(
        warehouse="ЦАР", grn=grn, package="", name=name, item_type="Комплектующие", purpose="Склад",
        unit=unit, quantity=Decimal(quantity), storage_location="1F4", source_receiving_ids=(f"r-{grn}",),
        article=article,
    )
    with factory() as uow:
        uow.warehouse.add(item)
        uow.commit()
    return item


def kit(client, kb: str, *lines: tuple[str, str, str], project: str = PROJECT) -> dict:
    """`lines`: (article, name, need)."""
    response = client.post("/api/issues", headers={"Idempotency-Key": f"t-{uuid4()}"}, json={
        "purpose": f"{project} · {kb} · Жгут", "deadline": "2026-12-20",
        "lines": [{"article": article, "name": name, "unit": "шт", "requirement": need} for article, name, need in lines],
    })
    assert response.status_code == 200, response.text
    return response.json()["request"]


def reserved_on(factory, lot_id) -> Decimal:
    with factory() as uow:
        return uow.warehouse.get(UUID(str(lot_id))).reserved


def lines_of(factory, request_id):
    with factory() as uow:
        return uow.fulfillment.get(UUID(str(request_id))).lines


def found(client) -> dict:
    response = client.get(f"/api/issues/projects/{PROJECT}/found")
    assert response.status_code == 200, response.text
    return response.json()


def _user(sessions, name: str) -> UUID:
    user_id = uuid4()
    with sessions() as session:
        session.add(IdentityUserRow(
            id=user_id, login=f"u{user_id.hex[:8]}", email=f"{user_id.hex[:8]}@example.test", name=name,
            department="Монтаж", role="staff", site="ЦАР", active=True, access_level="foreman",
            shop_worker=True, site_master=False,
        ))
        session.commit()
    return user_id


def _launch(sessions, item: str, start: datetime | None, operator: UUID | None = None, *, project: str = PROJECT):
    operation = ProductionOperation.create(
        position=1, code="OP-01", stage="Сборка", description="", seconds_per_unit=Decimal("10"),
        setup_seconds=Decimal("0"), quantity=5,
    )
    task = launch_production(LaunchProductionCommand(
        idempotency_key=f"k-{uuid4()}", project=project, item=item, name="Жгут", quantity=5,
        fulfillment_request_id=None, deadline=date(2026, 12, 20), operations=(operation,), actor=MASTER, now=NOW,
    ), SqlAlchemyProductionUnitOfWork(sessions))
    if start is not None:
        with SqlAlchemyProductionUnitOfWork(sessions) as uow:
            task = uow.production.get(task.id)
            task = task.assign(task.operations[0].id, (operator,), PlanResult(start, start.replace(hour=17), ()), "Мастер")
            uow.production.add(task)
            uow.commit()
    return task


# ── «Когда в цех» и исполнитель ────


def test_list_carries_workshop_start_and_executor_per_kb(env):
    client, _factory, sessions = env
    first, second = kit(client, "КБ1", (ARTICLE, "Контакт", "10")), kit(client, "КБ2", (ARTICLE, "Контакт", "10"))
    third = kit(client, "КБ3", (ARTICLE, "Контакт", "10"))
    anna = _user(sessions, "Анна Монтажник")
    task = _launch(sessions, "КБ1", datetime(2026, 12, 10, 8), anna)
    unplanned = _launch(sessions, "КБ2", None)

    response = client.get("/api/issues", params={"starts": 1})

    assert response.status_code == 200, response.text
    by_id = {item["id"]: item for item in response.json()["requests"]}
    assert by_id[first["id"]]["workshop_start"] == {
        "planned_start": "2026-12-10T08:00:00", "task_id": str(task.id), "task_number": task.number,
    }
    assert by_id[first["id"]]["executor"] == {"staff_id": str(anna), "name": "Анна Монтажник"}
    assert by_id[second["id"]]["workshop_start"] == {
        "planned_start": None, "task_id": str(unplanned.id), "task_number": unplanned.number,
    }
    assert by_id[second["id"]]["executor"] is None
    assert (by_id[third["id"]]["workshop_start"], by_id[third["id"]]["executor"]) == (None, None)
    # Without starts=1 production is not read for «когда в цех»: the fields are absent.
    plain = client.get("/api/issues").json()["requests"]
    assert all("workshop_start" not in item and "executor" not in item for item in plain)


def test_list_carries_arrival_of_a_missing_position_from_procurement(env):
    client, _factory, sessions = env
    saved = getattr(app.state, "procurement_uow_factory", None)
    app.state.procurement_uow_factory = lambda: SqlAlchemyProcurementUnitOfWork(sessions)
    try:
        with SqlAlchemyProcurementUnitOfWork(sessions) as uow:
            uow.procurement.add(purchase(project=PROJECT, article=ARTICLE, expected=date(2026, 12, 15), order="ЗК-7"))
            uow.commit()
        request = kit(client, "КБ1", (ARTICLE, "Контакт", "10"), ("OTHER-1", "Втулка", "2"))
        other = kit(client, "КБ2", (ARTICLE, "Контакт", "10"), project="999К.1")
        for item in (request, other):  # arrival only for positions marked «нет на складе»
            for line in item["lines"]:
                if line["article"] == ARTICLE or item is request:
                    marked = client.post(f"/api/issues/{item['id']}/lines/{line['id']}/absent", json={"version": item["version"]})
                    assert marked.status_code == 200, marked.text
                    item["version"] += 1

        by_id = {item["id"]: item for item in client.get("/api/issues", params={"starts": 1}).json()["requests"]}

        lines = {line["article"]: line for line in by_id[request["id"]]["lines"]}
        assert lines[ARTICLE]["arrival"] == {"date": "2026-12-15", "kind": "expected", "source": "ЗК-7", "overdue": False}
        assert lines["OTHER-1"]["arrival"] is None
        assert by_id[other["id"]]["lines"][0]["arrival"] is None
        # Without starts=1 procurement is not read: the field is absent.
        plain = client.get("/api/issues").json()["requests"]
        assert all("arrival" not in line for item in plain for line in item["lines"])
    finally:
        if saved is None:
            del app.state.procurement_uow_factory
        else:
            app.state.procurement_uow_factory = saved


def test_list_marks_an_overdue_arrival_when_no_future_date_is_left(env):
    client, _factory, sessions = env
    saved = getattr(app.state, "procurement_uow_factory", None)
    app.state.procurement_uow_factory = lambda: SqlAlchemyProcurementUnitOfWork(sessions)
    try:
        with SqlAlchemyProcurementUnitOfWork(sessions) as uow:
            uow.procurement.add(purchase(project=PROJECT, article=ARTICLE, expected=date(2026, 10, 21), order="ЗК-1"))
            uow.commit()
        request = kit(client, "КБ1", (ARTICLE, "Контакт", "10"))
        marked = client.post(f"/api/issues/{request['id']}/lines/{request['lines'][0]['id']}/absent", json={"version": request["version"]})
        assert marked.status_code == 200, marked.text

        line = client.get("/api/issues", params={"starts": 1}).json()["requests"][0]["lines"][0]

        assert line["arrival"] == {"date": "2026-10-21", "kind": "expected", "source": "ЗК-1", "overdue": True}
    finally:
        if saved is None:
            del app.state.procurement_uow_factory
        else:
            app.state.procurement_uow_factory = saved


def _plan_customer(sessions, project: str, customer: str) -> None:
    with SqlAlchemyProductionUnitOfWork(sessions) as uow:
        uow.plan_projects.replace((PlanProjectSnapshot(project=project, customer=customer, imported_at=NOW),))
        uow.commit()


def test_list_carries_customer_of_the_project_from_the_plan(env):
    client, _factory, sessions = env
    first = kit(client, "КБ1", (ARTICLE, "Контакт", "10"))
    other = kit(client, "КБ1", (ARTICLE, "Контакт", "10"), project="999К.1")
    manual = client.post("/api/issues", headers={"Idempotency-Key": f"t-{uuid4()}"}, json={
        "purpose": "Ручная заявка", "deadline": "2026-12-20",
        "lines": [{"article": ARTICLE, "name": "Контакт", "unit": "шт", "requirement": "1"}],
    }).json()["request"]
    _plan_customer(sessions, "728 К.2", "  ООО  Ромашка ")

    by_id = {item["id"]: item for item in client.get("/api/issues", params={"starts": 1}).json()["requests"]}

    assert by_id[first["id"]]["customer"] == "ООО Ромашка"
    assert by_id[other["id"]]["customer"] == ""
    assert by_id[manual["id"]]["customer"] == ""
    # Without starts=1 the plan is not read: the field is absent.
    assert all("customer" not in item for item in client.get("/api/issues").json()["requests"])


def test_list_without_production_has_null_start(env):
    client, _factory, _sessions = env
    kit(client, "КБ1", (ARTICLE, "Контакт", "10"))
    app.state.production_read_uow_factory = None

    result = client.get("/api/issues", params={"starts": 1}).json()["requests"][0]

    assert (result["workshop_start"], result["executor"]) == (None, None)


# ── «Найдено / похоже / нет / набрано» ────


def test_found_groups_positions_kb_in_order(env):
    client, factory, _sessions = env
    first = kit(client, "КБ1", (ARTICLE, "Контакт", "30"), ("PIN-22", "Пин", "10"), ("NONE-1", "Нечто", "5"))
    second = kit(client, "КБ2", (ARTICLE, "Контакт", "30"))
    third = kit(client, "КБ3", ("DONE-9", "Готово", "4"))
    contact = lot(factory, "FRX.26.0000001", "50")
    short = lot(factory, "FRX.26.0000002", "4", article="PIN-22", name="Пин")
    lot(factory, "FRX.26.0000003", "10", article="DONE-9", name="Готово")
    assert client.post(f"/api/issues/projects/{PROJECT}/scan-grn", json={"code": "FRX.26.0000003"}).status_code == 200

    body = found(client)

    assert body["project"] == PROJECT
    groups = {(item["kb"], item["article"]): item for item in body["positions"]}
    head = groups[("КБ1", ARTICLE)]
    assert (head["group"], head["need"], head["line_id"], head["request_id"]) == (
        "found", "30", first["lines"][0]["id"], first["id"],
    )
    assert head["lots"] == [{"lot_id": str(contact.id), "grn": "FRX.26.0000001", "package": "", "free": "50", "place": "1F4",
                             "warehouse": "ЦАР", "take": "30", "match": "exact"}]
    # КБ1 took 30 of 50: the 20 left are short for КБ2's 30 — «похоже», the storekeeper decides.
    assert groups[("КБ2", ARTICLE)]["group"] == "similar"
    assert groups[("КБ2", ARTICLE)]["request_id"] == second["id"]
    assert groups[("КБ1", "PIN-22")]["group"] == "similar"
    assert groups[("КБ1", "PIN-22")]["lots"][0]["lot_id"] == str(short.id)
    assert (groups[("КБ1", "NONE-1")]["group"], groups[("КБ1", "NONE-1")]["lots"]) == ("absent", [])
    picked = groups[("КБ3", "DONE-9")]
    assert (picked["group"], picked["request_id"], picked["lots"][0]["grn"]) == ("picked", third["id"], "FRX.26.0000003")
    assert body["counts"] == {"found": 1, "similar": 2, "absent": 1, "picked": 1, "total": 5}


def test_found_needs_the_same_unit(env):
    client, factory, _sessions = env
    kit(client, "КБ1", (ARTICLE, "Контакт", "3"))
    lot(factory, "FRX.26.0000004", "100", unit="м")

    assert [item["group"] for item in found(client)["positions"]] == ["similar"]


# ── Скан ГРН ────


def test_scan_reserves_and_returns_bindings_the_client_can_send_back(env):
    client, factory, _sessions = env
    first, second = kit(client, "КБ1", (ARTICLE, "Контакт", "30")), kit(client, "КБ2", (ARTICLE, "Контакт", "20"))
    item = lot(factory, "FRX.26.0000011", "100")

    response = client.post(f"/api/issues/projects/{PROJECT}/scan-grn", json={"code": "FRX.26.0000011"})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["message"] == "FRX.26.0000011 → 728К.2 КБ1, КБ2: 50 шт"
    assert body["project"] == PROJECT
    assert (body["lot_id"], body["grn"], body["package"], body["article"], body["kb"]) == (
        str(item.id), "FRX.26.0000011", "", ARTICLE, "КБ1",
    )
    assert (body["reserved"], body["remaining"], body["waiting_kb"], body["waiting_kb_need"], body["unit"]) == (
        "50", "0", "", "0", "шт",
    )
    assert [binding["kb"] for binding in body["bindings"]] == ["КБ1", "КБ2"]
    assert set(body["bindings"][0]) == {
        "request_id", "number", "kb", "line_id", "lot_id", "grn", "quantity", "off_book", "taken",
    }
    assert body["bindings"][0]["taken"] == []
    assert body["versions"] == {first["id"]: first["version"] + 1, second["id"]: second["version"] + 1}
    assert reserved_on(factory, item.id) == Decimal("50")


def test_scan_of_a_short_lot_says_what_still_waits(env):
    client, factory, _sessions = env
    kit(client, "КБ1", (ARTICLE, "Контакт", "30"))
    kit(client, "КБ5", (ARTICLE, "Контакт", "22"))
    lot(factory, "FRX.26.0000012", "40")

    body = client.post(f"/api/issues/projects/{PROJECT}/scan-grn", json={"code": "FRX.26.0000012"}).json()

    assert (body["reserved"], body["remaining"], body["waiting_kb"], body["waiting_kb_need"]) == ("40", "12", "КБ5", "12")
    assert body["message"] == "FRX.26.0000012 → 728К.2 КБ1, КБ5: 40 шт; КБ5 ждёт ещё 12"


@pytest.mark.parametrize(("code", "text"), [
    ("12C7B", "не этикетка ГРН"),
    ("FRX.26.0000013", "нет ждущей позиции с этим артикулом — подберите позицию вручную"),
])
def test_scan_refusal_is_422_with_russian_text(env, code, text):
    client, factory, _sessions = env
    kit(client, "КБ1", (ARTICLE, "Контакт", "10"))
    other = lot(factory, "FRX.26.0000013", "10", article="OTHER-77", name="Другое")

    response = client.post(f"/api/issues/projects/{PROJECT}/scan-grn", json={"code": code})

    assert response.status_code == 422
    assert text in response.json()["detail"]
    assert reserved_on(factory, other.id) == Decimal("0")


def test_scan_with_stale_versions_is_409(env):
    client, factory, _sessions = env
    request = kit(client, "КБ1", (ARTICLE, "Контакт", "10"))
    item = lot(factory, "FRX.26.0000014", "10")

    response = client.post(f"/api/issues/projects/{PROJECT}/scan-grn", json={
        "code": "FRX.26.0000014", "versions": {request["id"]: request["version"] + 5},
    })

    assert response.status_code == 409
    assert reserved_on(factory, item.id) == Decimal("0")


def test_undo_scan_sends_bindings_back_and_frees_the_lot(env):
    client, factory, _sessions = env
    first, second = kit(client, "КБ1", (ARTICLE, "Контакт", "30")), kit(client, "КБ2", (ARTICLE, "Контакт", "20"))
    item = lot(factory, "FRX.26.0000015", "40")
    scan = client.post(f"/api/issues/projects/{PROJECT}/scan-grn", json={"code": "FRX.26.0000015"}).json()

    response = client.post(f"/api/issues/projects/{PROJECT}/scan-grn/undo", json={
        "scan_id": scan["scan_id"], "versions": scan["versions"],
    })

    assert response.status_code == 200, response.text
    requests = response.json()["requests"]
    assert {request["id"] for request in requests} == {first["id"], second["id"]}
    assert all("workshop_start" in request and "executor" in request for request in requests)
    assert reserved_on(factory, item.id) == Decimal("0")
    for request in (first, second):
        assert all(line.lot is None and line.reserved == 0 for line in lines_of(factory, request["id"]))
    again = client.post(f"/api/issues/projects/{PROJECT}/scan-grn/undo", json={
        "scan_id": scan["scan_id"], "versions": scan["versions"],
    })
    assert again.status_code == 409


# ── Скан без выбранного проекта ────


def test_scan_without_project_goes_to_the_project_whose_kb_starts_first(env):
    client, factory, sessions = env
    late = kit(client, "КБ1", (ARTICLE, "Контакт", "10"))
    early = kit(client, "КБ2", (ARTICLE, "Контакт", "10"), project="900К.1")
    kit(client, "КБ1", (ARTICLE, "Контакт", "10"), project="100К.1")  # no live task: goes last
    anna = _user(sessions, "Анна Монтажник")
    _launch(sessions, "КБ1", datetime(2026, 12, 14, 8), anna)
    _launch(sessions, "КБ2", datetime(2026, 12, 9, 8), anna, project="900К.1")
    item = lot(factory, "FRX.26.0000031", "10")

    response = client.post("/api/issues/scan-grn", json={"code": "FRX.26.0000031"})

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["project"], body["kb"], body["reserved"], body["grn"]) == ("900К.1", "КБ2", "10", "FRX.26.0000031")
    assert body["bindings"][0]["request_id"] == early["id"]
    assert set(body) >= {"message", "lot_id", "package", "article", "remaining", "waiting_kb", "waiting_kb_need", "unit",
                         "bindings", "versions", "scan_id"}
    assert lines_of(factory, late["id"])[0].reserved == 0
    assert reserved_on(factory, item.id) == Decimal("10")

    undo = client.post(f"/api/issues/projects/{body['project']}/scan-grn/undo", json={
        "scan_id": body["scan_id"], "versions": body["versions"],
    })
    assert undo.status_code == 200, undo.text
    assert reserved_on(factory, item.id) == Decimal("0")


def test_scan_without_project_and_no_plan_anywhere_takes_the_lower_project_number(env):
    client, factory, _sessions = env
    kit(client, "КБ1", (ARTICLE, "Контакт", "10"), project="180К.11")
    lower = kit(client, "КБ1", (ARTICLE, "Контакт", "10"), project="180К.2")
    lot(factory, "FRX.26.0000032", "10")

    body = client.post("/api/issues/scan-grn", json={"code": "FRX.26.0000032"}).json()

    assert (body["project"], body["bindings"][0]["request_id"]) == ("180К.2", lower["id"])


def test_scan_without_project_and_no_waiting_position_is_422(env):
    client, factory, _sessions = env
    kit(client, "КБ1", (ARTICLE, "Контакт", "10"))
    other = lot(factory, "FRX.26.0000033", "10", article="OTHER-77", name="Другое")

    response = client.post("/api/issues/scan-grn", json={"code": "FRX.26.0000033"})

    assert response.status_code == 422
    assert response.json()["detail"] == "Нет позиции под эту партию ни в одном наборе — подберите вручную"
    assert reserved_on(factory, other.id) == Decimal("0")


def manual_kit(client, purpose: str, *lines: tuple[str, str, str]) -> dict:
    """A request entered by hand: НАЗНАЧЕНИЕ without « · » («708К.2 / КБ1») — no project."""
    response = client.post("/api/issues", headers={"Idempotency-Key": f"t-{uuid4()}"}, json={
        "purpose": purpose, "deadline": "2026-12-20",
        "lines": [{"article": article, "name": name, "unit": "шт", "requirement": need} for article, name, need in lines],
    })
    assert response.status_code == 200, response.text
    return response.json()["request"]


def test_scan_without_project_takes_a_manual_request_for_an_exact_lot(env):
    """Walkthrough 12.12: the board scan grouped requests by project only, so a request without one was never matched."""
    client, factory, sessions = env
    manual = manual_kit(client, "708К.2 / КБ1", (ARTICLE, "Контакт", "10"))
    item = lot(factory, "FRX.26.0000041", "6")

    response = client.post("/api/issues/scan-grn", json={"code": "FRX.26.0000041"})

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["project"], body["kb"], body["reserved"], body["remaining"]) == ("", "КБ1", "6", "4")
    assert body["bindings"][0]["request_id"] == manual["id"]
    assert body["scan_id"] is None  # undo goes by project: a manual request's binding comes off in its window
    assert body["message"] == "FRX.26.0000041 → 708К.2 · КБ1: 6 шт; КБ1 ждёт ещё 4"
    assert body["versions"] == {manual["id"]: manual["version"] + 1}
    assert reserved_on(factory, item.id) == Decimal("6")
    # The binding journal gets the same «lot_bound» event as any other binding (the article-normalization report).
    with sessions() as session:
        events = session.scalars(select(AuditEventRow).where(
            AuditEventRow.event_type == "fulfillment.lot_bound", AuditEventRow.aggregate_id == UUID(manual["id"]),
        )).all()
    assert [(event.details["lot_id"], Decimal(event.details["quantity"]), event.details["lot_grn"]) for event in events] == [
        (str(item.id), Decimal("6"), "FRX.26.0000041"),
    ]


def test_scan_without_project_prefers_a_project_kit_over_a_manual_request(env):
    client, factory, _sessions = env
    manual = manual_kit(client, "708К.2 / КБ1", (ARTICLE, "Контакт", "10"))
    kb = kit(client, "КБ1", (ARTICLE, "Контакт", "10"))
    item = lot(factory, "FRX.26.0000042", "10")

    body = client.post("/api/issues/scan-grn", json={"code": "FRX.26.0000042"}).json()

    assert (body["project"], body["bindings"][0]["request_id"], body["reserved"]) == (PROJECT, kb["id"], "10")
    assert [line.reserved for line in lines_of(factory, kb["id"])] == [Decimal("10")]
    assert [line.reserved for line in lines_of(factory, manual["id"])] == [Decimal("0")]
    assert reserved_on(factory, item.id) == Decimal("10")


def test_scan_without_project_takes_the_lower_numbered_of_two_manual_requests(env):
    client, factory, _sessions = env
    first = manual_kit(client, "708К.2 / КБ1", (ARTICLE, "Контакт", "10"))
    second = manual_kit(client, "709К.1 / КБ2", (ARTICLE, "Контакт", "10"))
    assert first["number"] < second["number"]
    item = lot(factory, "FRX.26.0000045", "6")
    assert reserved_on(factory, item.id) == Decimal("0")

    body = client.post("/api/issues/scan-grn", json={"code": "FRX.26.0000045"}).json()

    assert (body["bindings"][0]["request_id"], body["reserved"]) == (first["id"], "6")
    assert [line.reserved for line in lines_of(factory, first["id"]) if line.lot] == [Decimal("6")]
    assert all(line.reserved == 0 for line in lines_of(factory, second["id"]))
    assert reserved_on(factory, item.id) == Decimal("6")


def test_the_same_box_scanned_twice_into_a_manual_request_reserves_nothing_more(env):
    client, factory, _sessions = env
    manual = manual_kit(client, "708К.2 / КБ1", (ARTICLE, "Контакт", "10"))
    item = lot(factory, "FRX.26.0000046", "25")

    first = client.post("/api/issues/scan-grn", json={"code": "FRX.26.0000046"})
    again = client.post("/api/issues/scan-grn", json={"code": "FRX.26.0000046"})

    assert first.status_code == 200 and first.json()["reserved"] == "10"
    assert again.status_code == 422  # nothing of the request waits any more
    assert [line.reserved for line in lines_of(factory, manual["id"])] == [Decimal("10")]
    with factory() as uow:
        current = uow.warehouse.get(item.id)
    assert (current.reserved, current.available) == (Decimal("10"), Decimal("15"))


def test_an_exact_lot_refused_for_its_owner_gives_that_reason_not_a_lookalike(env, monkeypatch):
    """Coordinator review of #1444: an exact lot that may not go to the kit (customer material of another project) is
    refused with that reason — not with «только похожа на …» about a neighbour position of the same kit."""
    client, factory, _sessions = env
    kit(client, "КБ1", (ARTICLE, "Контакт", "10"), ("SHF001T0.8BS", "Контакт SHF", "4"))
    item = lot(factory, "FRX.26.0000047", "10")
    reason = "Давальческий материал предназначен для другого проекта (заказа клиента)"
    monkeypatch.setattr(kit_pick_scan, "kit_lot_refusal", lambda *_args: reason)

    response = client.post("/api/issues/scan-grn", json={"code": "FRX.26.0000047"})

    assert response.status_code == 422
    assert response.json()["detail"] == (
        f"FRX.26.0000047 ({ARTICLE}): {reason} ({PROJECT} · КБ1) — подберите вручную"
    )
    assert reserved_on(factory, item.id) == Decimal("0")


def test_an_exact_lot_with_nothing_free_says_so_not_a_lookalike(env):
    client, factory, _sessions = env
    other = kit(client, "КБ1", (ARTICLE, "Контакт", "10"), project="100К.1")
    item = lot(factory, "FRX.26.0000048", "10")
    assert client.post("/api/issues/scan-grn", json={"code": "FRX.26.0000048"}).status_code == 200
    assert [line.reserved for line in lines_of(factory, other["id"])] == [Decimal("10")]
    kit(client, "КБ1", (ARTICLE, "Контакт", "5"), ("SHF001T0.8BS", "Контакт SHF", "4"))

    response = client.post("/api/issues/scan-grn", json={"code": "FRX.26.0000048"})

    assert response.status_code == 422
    assert response.json()["detail"] == (
        f"FRX.26.0000048 ({ARTICLE}): свободного нет — вся партия в резерве ({PROJECT} · КБ1 её ждёт) — "
        "подберите другую партию вручную"
    )
    assert reserved_on(factory, item.id) == Decimal("10")


def test_scan_of_a_lookalike_lot_names_the_kit_that_waits_and_reserves_nothing(env):
    """A lot only like the position («на складе похожее» in the window) is never bound by a scan: a person checks it.
    The refusal says where it is awaited and how to take it (walkthrough 12.12, PPM.26.000008 on 708К.2 КБ1)."""
    client, factory, _sessions = env
    manual_kit(client, "708К.2 / КБ1", (ARTICLE, "Контакт SHF", "10"))
    like = lot(factory, "FRX.26.0000043", "10", article="SHF001T0.8BS", name="Контакт")

    response = client.post("/api/issues/scan-grn", json={"code": "FRX.26.0000043"})

    assert response.status_code == 422
    assert response.json()["detail"] == (
        "FRX.26.0000043 (SHF001T0.8BS) только похожа на «Контакт SHF» (708К.2 · КБ1) — проверьте партию и возьмите "
        "через «Выбрать ГРН»"
    )
    assert reserved_on(factory, like.id) == Decimal("0")


def test_scan_of_a_lookalike_lot_counts_the_other_kits_that_wait_for_it(env):
    client, factory, _sessions = env
    kit(client, "КБ2", (ARTICLE, "Контакт SHF", "10"))
    kit(client, "КБ1", (ARTICLE, "Контакт SHF", "10"))
    manual_kit(client, "708К.2 / КБ1", (ARTICLE, "Контакт SHF", "10"))
    lot(factory, "FRX.26.0000044", "10", article="SHF001T0.8BS", name="Контакт")

    response = client.post("/api/issues/scan-grn", json={"code": "FRX.26.0000044"})

    assert response.status_code == 422
    assert response.json()["detail"].endswith(
        f"«Контакт SHF» ({PROJECT} · КБ1 и ещё 2 заявки) — проверьте партию и возьмите через «Выбрать…»"
    )


# ── «Набрать найденное» ────


def _board(client):
    response = client.get("/api/issues", params={"limit": 200}).json()["requests"]
    return {request["id"]: request["version"] for request in response}


def test_bind_found_reserves_every_found_position_in_one_go(env):
    client, factory, _sessions = env
    first = kit(client, "КБ1", (ARTICLE, "Контакт", "30"), ("PIN-22", "Пин", "10"))
    second = kit(client, "КБ2", ("PIN-22", "Пин", "5"), ("NONE-1", "Нечто", "5"))
    contact = lot(factory, "FRX.26.0000021", "30")
    pin = lot(factory, "FRX.26.0000022", "20", article="PIN-22", name="Пин")

    response = client.post(f"/api/issues/projects/{PROJECT}/bind-found", json={"versions": _board(client)})

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["reserved_positions"], body["partial_positions"]) == (3, 0)
    assert {request["id"] for request in body["requests"]} == {first["id"], second["id"]}
    assert all(request["version"] == 2 and "workshop_start" in request for request in body["requests"])
    assert (reserved_on(factory, contact.id), reserved_on(factory, pin.id)) == (Decimal("30"), Decimal("15"))
    assert found(client)["counts"] == {"found": 0, "similar": 0, "absent": 1, "picked": 3, "total": 4}


def test_bind_found_takes_only_the_chosen_lines(env):
    client, factory, _sessions = env
    first = kit(client, "КБ1", (ARTICLE, "Контакт", "10"))
    second = kit(client, "КБ2", (ARTICLE, "Контакт", "10"))
    item = lot(factory, "FRX.26.0000023", "50")
    chosen = second["lines"][0]["id"]

    response = client.post(f"/api/issues/projects/{PROJECT}/bind-found", json={"line_ids": [chosen]})

    assert response.status_code == 200, response.text
    assert response.json()["reserved_positions"] == 1
    assert [request["id"] for request in response.json()["requests"]] == [second["id"]]
    assert reserved_on(factory, item.id) == Decimal("10")
    assert lines_of(factory, first["id"])[0].reserved == 0
    assert lines_of(factory, second["id"])[0].reserved == Decimal("10")


def test_bind_found_with_a_stale_version_is_409_and_reserves_nothing(env):
    client, factory, _sessions = env
    first = kit(client, "КБ1", (ARTICLE, "Контакт", "10"))
    second = kit(client, "КБ2", ("PIN-22", "Пин", "5"))
    contact = lot(factory, "FRX.26.0000024", "10")
    pin = lot(factory, "FRX.26.0000025", "5", article="PIN-22", name="Пин")
    versions = {first["id"]: first["version"], second["id"]: second["version"] + 1}  # КБ2 changed meanwhile

    response = client.post(f"/api/issues/projects/{PROJECT}/bind-found", json={"versions": versions})

    assert response.status_code == 409
    assert "обнови экран" in response.json()["detail"]
    assert (reserved_on(factory, contact.id), reserved_on(factory, pin.id)) == (Decimal("0"), Decimal("0"))
    assert lines_of(factory, first["id"])[0].reserved == 0 and lines_of(factory, second["id"])[0].reserved == 0


def test_bind_found_refuses_a_line_no_longer_found(env):
    client, factory, _sessions = env
    request = kit(client, "КБ1", (ARTICLE, "Контакт", "10"), ("NONE-1", "Нечто", "5"))
    item = lot(factory, "FRX.26.0000026", "10")

    response = client.post(f"/api/issues/projects/{PROJECT}/bind-found", json={
        "line_ids": [line["id"] for line in request["lines"]],
    })

    assert response.status_code == 409
    assert reserved_on(factory, item.id) == Decimal("0")


def test_bind_found_with_nothing_found_is_422(env):
    client, _factory, _sessions = env
    kit(client, "КБ1", ("NONE-1", "Нечто", "5"))

    response = client.post(f"/api/issues/projects/{PROJECT}/bind-found", json={"versions": _board(client)})

    assert response.status_code == 422
    assert "набирать нечего" in response.json()["detail"]
