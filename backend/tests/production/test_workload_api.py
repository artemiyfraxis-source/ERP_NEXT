"""«Загрузка» через HTTP: один запрос по выданным ЭТК — часы по проектам и КБ, источник «сделано», площадка по
заданию, мощность по календарю цеха, прогноз и недели. Ничего не пишет."""

from datetime import date, datetime
from dataclasses import replace
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.main import app
from app.modules.production.application import Absence
from app.modules.production.domain import WorkShift
from app.modules.production.plan import PlanProjectSnapshot
from app.modules.shipping.domain import FinishedGood, MoveContext
from app.modules.techcards.kitsets import KitAssembly, Kitset
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import AuditEventRow

from tests.factories import Actor

from tests.production.test_api import issue_card, production_api  # noqa: F401  (fixture)

NOW = datetime(2026, 9, 22, 9, 0)  # вторник
OPS = [("PRS_TERMINAL_hand", "Опрессовка терминалов", 30, 600), ("SDR_DB", "Пайка разъёма", 10, 0)]  # 40 с на изделие


def _seed(client):
    for index in ("КБ1", "КБ2", "КБ3"):
        issue_card("801К.1", index, OPS)
    issue_card("802К.1", "КБ1", OPS)  # без набора: тираж — партия ЭТК (10)
    with app.state.techcards_uow_factory() as uow:
        uow.kitsets.save(Kitset(
            project="801К.1", customer="Заказчик А", calc_source="", updated_at=NOW, updated_by="Технолог", created_at=NOW,
            assemblies=(KitAssembly("КБ1", "Жгут", run=Decimal(360)), KitAssembly("КБ2", "Жгут", run=Decimal(360)),
                        KitAssembly("КБ3", "Жгут", run=Decimal(90))),
        ))
        uow.commit()
    with app.state.shipping_uow_factory() as uow:
        good = FinishedGood.create(project="801К.1", item_index="КБ2", customer="Заказчик А", article="", name="Жгут",
                                   ordered=Decimal(360), unit="шт")
        uow.goods.add(good.accept(Decimal(90), date(2026, 9, 21), "ГП.26.0000001"), MoveContext(actor="Кладовщик", occurred_at=NOW))
        uow.commit()
    with app.state.production_uow_factory() as uow:
        uow.plan_projects.replace((PlanProjectSnapshot(
            "801К.1", customer="Заказчик А", deadline=date(2026, 9, 23), imported_at=NOW),))
        operator = next(item for item in uow.operators.list() if item.shop_worker)
        # Пятница 25.09 — праздник, в понедельник 28.09 монтажник в отпуске.
        uow.calendar.replace(frozenset({date(2026, 9, 25)}), (
            Absence(uuid4(), operator.id, date(2026, 9, 28), date(2026, 9, 28), "Отпуск"),), WorkShift())
        uow.commit()
    cards = {item["index"]: item for item in client.get("/api/production/launchable").json()["items"] if item["project"] == "801К.1"}
    task = client.post("/api/production/tasks", headers={"Idempotency-Key": "workload-kb3"},
                       json={"techcard_id": cards["КБ3"]["techcard_id"], "quantity": 90}).json()["task"]
    handed = client.post(f"/api/production/tasks/{task['id']}/handover", json={"version": task["version"], "site": "ЖУК"})
    assert handed.status_code == 200, handed.text


def test_workload_counts_hours_done_sources_sites_capacity_and_forecast(production_api):  # noqa: F811
    client, _operator = production_api
    _seed(client)
    with app.state.production_uow_factory() as uow:
        audit_before = uow.session.scalar(select(func.count()).select_from(AuditEventRow))

    response = client.get("/api/production/workload")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["today"] == "2026-09-22" and body["shift_hours"] == 7 and body["people"] == {"ЦАР": 1, "ЖУК": 0}
    rows = {row["project"]: row for row in body["projects"]}
    assert list(rows) == ["801К.1", "802К.1"]  # по сроку, без срока — в конце
    first = rows["801К.1"]
    assert first["customer"] == "Заказчик А" and first["deadline"] == "2026-09-23"
    kbs = {kb["index"]: kb for kb in first["kbs"]}
    # КБ1: 360 × 40 с = 4 ч, ничего не сделано, заданий нет.
    assert kbs["КБ1"]["hours"] == 4 and kbs["КБ1"]["done_source"] == "" and kbs["КБ1"]["site"] == "не распределено"
    assert kbs["КБ1"]["by_kind"] == {"Обжим": 3, "Пайка": 1}
    # КБ2: склад принял 90 → осталось 270 = 3 ч.
    assert (kbs["КБ2"]["done"], kbs["КБ2"]["done_source"], kbs["КБ2"]["remaining"], kbs["КБ2"]["hours"]) == (90, "принято складом", 270, 3)
    # КБ3: задание отдано в ЖУК → площадка ЖУК; там никого — мощности нет, к сроку не успеть.
    assert kbs["КБ3"]["site"] == "ЖУК" and kbs["КБ3"]["site_note"] == "задание отдано в ЖУК" and kbs["КБ3"]["hours"] == 1
    assert first["hours"] == 8 and first["by_site"] == {"не распределено": 7, "ЖУК": 1}
    assert first["ready"] is None and first["status"] == "не успевает"
    # 802К.1: 10 × 40 с — после 7 ч «не распределено» 801К, во вторник ЦАР свободен ещё на 0 ч → среда.
    assert rows["802К.1"]["hours"] == 0.1 and rows["802К.1"]["status"] == "без срока" and rows["802К.1"]["ready"] == "2026-09-23"
    # 802К.1 нет в реестре «Проекты» (и в листе): часы в расчёте и в прогнозе, строка помечена.
    assert rows["802К.1"]["outside_registry"] is True and "outside_registry" not in first
    assert body["outside"] == [{"project": "802К.1", "hours": 0.1}]
    # Неделя 21–27.09: вт, ср, чт по 7 ч (пт — праздник); следующая — без понедельника (отпуск).
    week = body["weeks"][0]
    assert (week["start"], week["end"]) == ("2026-09-21", "2026-09-27")
    assert week["sites"]["ЦАР"]["capacity"] == 21 and week["sites"]["Весь цех"]["capacity"] == 21
    assert week["sites"]["ЦАР"]["planned"] == 7.1
    assert body["weeks"][1]["sites"]["ЦАР"]["capacity"] == 28
    # Нужно к срокам: 8 ч 801К во вторник и среду; ЖУК без мощности — узкое место.
    assert week["sites"]["Весь цех"]["demand"] == 8 and week["sites"]["ЖУК"]["demand"] == 1
    assert any(item["site"] == "ЖУК" and item["kinds"][0][0] == "Обжим" for item in body["bottlenecks"])
    assert body["no_run"] == []
    with app.state.production_uow_factory() as uow:
        assert uow.session.scalar(select(func.count()).select_from(AuditEventRow)) == audit_before


def _registry(*projects, closed=()):
    """Реестр «Проекты»: «Загрузка в нормочасах» считает только проекты листа (`plan_projects`, F17)."""
    with app.state.production_uow_factory() as uow:
        uow.plan_projects.replace(tuple(
            PlanProjectSnapshot(project, status="Отменён" if project in closed else "Новый", terminal=project in closed,
                                imported_at=NOW)
            for project in (*projects, *closed)))
        uow.commit()


def test_workload_counts_the_projects_of_the_plan_sheet(production_api):  # noqa: F811
    """F17 (обход 08.12): лист «Загрузка цеха» и «Загрузка в нормочасах» сверены по одному набору проектов; выданная ЭТК
    вне реестра — работа цеха: в часах, помечена и названа отдельно (решение координатора 10.12)."""
    client, _operator = production_api
    issue_card("806К.1", "КБ1", OPS)  # в реестре, ЭТК выдана — и в листе, и в часах
    issue_card("807К.1", "КБ1", OPS)  # ЭТК выдана, проекта в реестре нет — в часах с пометкой, в листе нет
    issue_card("809К.1", "КБ1", OPS)  # отменён — закрытый проект нагрузкой не считается
    bare = issue_card("811К.1", "КБ1", OPS)  # вне реестра и без тиража — работы нет, в «вне реестра» не назван
    with app.state.techcards_uow_factory() as uow:
        uow.techcards.save(replace(bare, document={**bare.document, "kit": {}}))
        uow.kitsets.save(Kitset(  # в реестре, состав есть, ЭТК не выдана — в листе есть, часов нет
            project="808К.1", customer="Заказчик Б", calc_source="", updated_at=NOW, updated_by="Технолог", created_at=NOW,
            assemblies=(KitAssembly("КБ1", "Жгут", run=Decimal(10)),),
        ))
        uow.commit()
    _registry("806К.1", "808К.1", "810К.1", closed=("809К.1",))  # 810К.1 — голая строка реестра: нет нигде

    body = client.get("/api/production/workload").json()
    plan = client.get("/api/production/plan").json()

    rows = {row["project"]: row for row in body["projects"]}
    assert set(rows) == {"806К.1", "807К.1", "811К.1"}
    assert rows["807К.1"]["outside_registry"] is True and rows["807К.1"]["hours"] == 0.1
    assert "outside_registry" not in rows["806К.1"]
    assert body["no_etk"] == ["808К.1"]
    assert body["outside"] == [{"project": "807К.1", "hours": 0.1}]
    assert body["no_run"] == ["811К.1 КБ1"]
    sheet = {row["project"]: row["terminal"] for row in plan["rows"]}
    assert sheet == {"806К.1": False, "808К.1": False, "809К.1": True}
    # Каждый открытый проект листа — строкой часов или в «нет ЭТК»; строки часов вне листа — только помеченные.
    assert {project for project, closed in sheet.items() if not closed} == {
        *(project for project, row in rows.items() if not row.get("outside_registry")), *body["no_etk"]}


def test_workload_without_issued_techcards_is_empty(production_api):  # noqa: F811
    client, _operator = production_api

    body = client.get("/api/production/workload").json()

    assert body["projects"] == [] and body["bottlenecks"] == [] and len(body["weeks"]) == 8


@pytest.mark.parametrize("source,unknown", [("", 1), ("0", 0)])
@pytest.mark.parametrize("launch_path", ["tasks", "board/assign", "board/manual-output"])
def test_issued_legacy_zero_is_visible_in_planning_and_launches_with_norm_warning(production_api, source, unknown, launch_path):
    client, operator = production_api
    card = issue_card("805К.1", "КБ1", [("CUT_WIRE", "Резка", 900, 0), ("INS_x", "Монтаж", source, 0)])
    _registry("805К.1")
    card.document["operations"][1].update(time=[{"norm": "0"}], times={"operation_seconds": source})
    with app.state.techcards_uow_factory() as uow:
        uow.techcards.save(card)
        uow.commit()

    planned = client.get("/api/production/board").json()
    assert planned["skipped"] == []
    [future] = planned["future"]
    assert bool(future["warnings"]) == bool(unknown)
    if unknown:
        assert "Норма времени не задана: 1 оп." in future["warnings"][0]
    assert [float(op["seconds_per_unit"]) for op in future["operations"]] == [900, 0]

    [project] = client.get("/api/production/workload").json()["projects"]
    assert project["hours"] == 2.5
    assert project.get("unknown_operations", 0) == unknown
    if unknown:
        assert project["ready"] is None and project["status"] == "неполные нормы"

    if launch_path == "tasks":
        payload = {"techcard_id": str(card.id), "quantity": 10}
    elif launch_path == "board/assign":
        payload = {"operator_id": str(operator), "items": [{
            "techcard_id": str(card.id), "techcard_version": card.version,
            "operation_id": future["operations"][0]["id"],
        }]}
    else:
        payload = {"techcard_id": str(card.id), "techcard_version": card.version, "position": 1, "good_quantity": 1}
    launched = client.post(f"/api/production/{launch_path}", headers={"Idempotency-Key": "legacy-unknown"}, json=payload)
    assert launched.status_code == 200, launched.text
    assert any("Норма времени не задана:" in warning for warning in launched.json()["warnings"]) == bool(unknown)
    task = launched.json()["tasks"][0] if launch_path == "board/assign" else launched.json()["task"]
    assert [float(op["seconds_per_unit"]) for op in task["operations"]] == [900, 0]


def test_workload_keeps_unknown_only_kbs_and_preserves_piece_factors_in_partial_totals(production_api):  # noqa: F811
    client, _operator = production_api
    partial = issue_card("803К.1", "КБ1", [("CUT_WIRE", "Резка", 900, 0), ("INS_x", "Монтаж", None, 0)])
    issue_card("804К.1", "КБ1", [("INS_x", "Монтаж", None, 0)])
    _registry("803К.1", "804К.1")
    document = dict(partial.document)
    document["route"] = {
        "source": "manual", "final": "finish",
        "blocks": [{"key": "cut", "ops": [1]}, {"key": "finish", "ops": [2], "final": True}],
        "edges": [{"from": "cut", "to": "finish", "per_unit": 2}],
    }
    with app.state.techcards_uow_factory() as uow:
        uow.techcards.save(replace(partial, document=document))
        uow.commit()
    response = client.get("/api/production/workload")
    assert response.status_code == 200, response.text
    projects = {item["project"]: item for item in response.json()["projects"]}
    assert projects["803К.1"]["hours"] == 5
    for name, known_hours in (("803К.1", 5), ("804К.1", 0)):
        row = projects[name]
        assert row["hours"] == known_hours
        assert row["unknown_operations"] == 1
        assert row["ready"] is None and row["status"] == "неполные нормы"
        assert row["kbs"][0]["unknown_operations"] == 1
        assert "Норма времени не задана: 1 оп." in row["kbs"][0]["site_note"]


def _as(roles, permissions):
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=uuid4(), name="Ульяна", department="Продажи"), email="pm@example.test", roles=frozenset(roles), permissions=permissions)


def test_shipping_forecast_gives_only_ready_status_slack_to_the_shipping_manager(production_api):  # noqa: F811
    client, _operator = production_api
    _seed(client)
    _as({"pm"}, {"shipping": "edit"})  # менеджер: права на производство нет, на отправки есть
    assert client.get("/api/production/workload").status_code == 403

    response = client.get("/api/shipping/forecast")

    assert response.status_code == 200, response.text
    # 801К.1 не помещается в горизонт (ready пусто) — её нет; 802К.1 готова 23.09. Только три поля.
    # 802К.1 нет в реестре «Проекты» — прогноз отгрузок её всё равно видит (решение координатора 10.12).
    assert response.json() == {"projects": {"802К.1": {"ready": "2026-09-23", "status": "без срока", "slack_days": None}}}


def test_shipping_forecast_is_closed_without_shipping_rights(production_api):  # noqa: F811
    client, _operator = production_api
    _as({"viewer"}, {"production": "view"})

    assert client.get("/api/shipping/forecast").status_code == 403


@pytest.mark.parametrize("deadline,status", [(date(2026, 9, 1), "не успевает"), (date(2026, 12, 1), "неполные нормы")])
def test_past_deadline_wins_over_incomplete_norms(production_api, deadline, status):  # noqa: F811
    """PP-13: проект с прошедшим сроком — «не успевает» при любых нормах; неполные нормы — отдельный признак."""
    client, _operator = production_api
    issue_card("812К.1", "КБ1", [("CUT_WIRE", "Резка", 900, 0), ("INS_x", "Монтаж", None, 0)])
    with app.state.production_uow_factory() as uow:
        uow.plan_projects.replace((PlanProjectSnapshot("812К.1", status="Новый", deadline=deadline, imported_at=NOW),))
        uow.commit()
    [row] = client.get("/api/production/workload").json()["projects"]
    assert row["status"] == status and row["norms_incomplete"] is True and row["ready"] is None
