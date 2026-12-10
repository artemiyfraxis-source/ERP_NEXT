"""«Сроки проектов» (RD6): прогноз «Загрузки», запас в рабочих днях по календарю цеха, шаг, который держит проект, и чей
он — одним чтением проектов на открытие."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import event

from app.main import app
from app.modules.production.plan import PlanEvent, PlanProjectSnapshot
from app.modules.techcards.kitsets import KitAssembly, Kitset
from app.shared.http_auth import Principal, authenticated_principal
from app.workflows import project_deadlines_api
from app.workflows.project_deadlines_api import blocking_step, forecast_of
from tests.factories import Actor
from tests.production.test_api import issue_card, production_api  # noqa: F401  (fixture)

NOW = datetime(2026, 9, 22, 9, 0)  # вторник
OPS = [("PRS_TERMINAL_hand", "Опрессовка терминалов", 30, 0), ("SDR_DB", "Пайка разъёма", 10, 0)]  # 40 с на изделие
PATH = "/api/production/deadlines"


def _step(**overrides):
    values = {"blocker": "", "blocker_text": "", "next_step": "", "unknown_operations": 0, "no_etk": False, "unassigned": 0}
    return blocking_step(**{**values, **overrides})


@pytest.mark.parametrize(("overrides", "expected"), [
    ({"blocker": "ОЖИД ИНФ", "blocker_text": "ждём чертёж", "next_step": "Набрать комплект"},
     ("Проект на ОЖИД ИНФ: ждём чертёж", "менеджер", "project")),
    ({"blocker": "ОЖИД КОМПЛ"}, ("Проект на ОЖИД КОМПЛ", "снабжение", "project")),
    ({"unknown_operations": 3, "next_step": "Изготовить 10 шт"}, ("Задать нормы времени: 3 оп.", "технолог", "project")),
    ({"no_etk": True}, ("Выпустить ТК", "технолог", "project")),
    ({"next_step": "Набрать комплект", "unassigned": 2}, ("Набрать комплект", "склад", "kitting")),
    ({"next_step": "Изготовить 40 шт", "unassigned": 2}, ("Распределить 2 оп.", "мастер", "plan")),
    ({"next_step": "Запустить в цех"}, ("Запустить в цех", "мастер", "plan")),
    ({"next_step": "Изготовить 40 шт"}, ("Изготовить 40 шт", "цех", "plan")),
    ({"next_step": "Проверить в ОТК"}, ("Проверить в ОТК", "ОТК", "quality")),
    ({"next_step": "Принять на склад ГП"}, ("Принять на склад ГП", "склад", "intake")),
    ({"next_step": "Отгрузить 5 шт"}, ("Отгрузить 5 шт", "менеджер", "project")),
])
def test_the_step_that_holds_a_project_and_whose_it_is(overrides, expected):
    step = _step(**overrides)
    assert (step.text, step.owner, step.place) == expected


def test_nothing_holds_a_project_without_a_next_step():
    assert _step() is None


@pytest.mark.parametrize(("row", "no_etk", "stage", "expected"), [
    ({"status": "в срок", "ready": "2026-09-23"}, False, "Новый", ("в срок", "2026-09-23", "")),
    ({"status": "неполные нормы", "ready": None, "unknown_operations": 2}, False, "Новый",
     ("нет прогноза", None, "нормы времени не заданы: 2 оп.")),
    ({"status": "не успевает", "ready": None}, False, "В работе", ("не успевает", None, "не помещается в год вперёд")),
    ({"status": "нет часов", "ready": None}, False, "В работе", ("нет прогноза", None, "часов работы нет")),
    (None, True, "Новый", ("нет прогноза", None, "ЭТК не выдана — часов работы нет")),
    (None, False, "ОТК", ("нет прогноза", None, "работа цеха сделана")),
])
def test_forecast_or_why_there_is_none(row, no_etk, stage, expected):
    assert forecast_of(row, no_etk=no_etk, stage=stage) == expected


def _seed():
    issue_card("801К.1", "КБ1", OPS)
    issue_card("803К.1", "КБ1", OPS)
    with app.state.techcards_uow_factory() as uow:
        for project, run in (("801К.1", 90), ("802К.1", 10), ("803К.1", 90)):
            uow.kitsets.save(Kitset(
                project=project, customer="Заказчик", calc_source="", updated_at=NOW, updated_by="Технолог", created_at=NOW,
                assemblies=(KitAssembly("КБ1", "Жгут", run=Decimal(run)),),
            ))
        uow.commit()
    with app.state.production_uow_factory() as uow:
        uow.plan_projects.replace((
            PlanProjectSnapshot("801К.1", customer="Заказчик", deadline=date(2026, 10, 2), imported_at=NOW),
            PlanProjectSnapshot("802К.1", customer="Заказчик", deadline=date(2026, 10, 9), imported_at=NOW),
            PlanProjectSnapshot("803К.1", customer="Заказчик", deadline=date(2026, 9, 21), imported_at=NOW),
        ))
        uow.plan_events.add(PlanEvent(project="803К.1", occurred_at=NOW, who="Мастер", kind="Блокер",
                                      blocker="ОЖИД ИНФ", text="ждём чертёж"))
        uow.commit()


def test_projects_by_deadline_with_forecast_slack_in_working_days_and_the_holding_step(production_api):  # noqa: F811
    client, _operator = production_api
    _seed()

    response = client.get(PATH)

    assert response.status_code == 200, response.text
    rows = {row["project"]: row for row in response.json()["rows"]}
    assert list(rows) == ["803К.1", "802К.1", "801К.1"]  # не успевает → нет прогноза → в срок
    late = rows["803К.1"]
    # 90 × 40 с = 1 ч: готово сегодня, 22.09; дедлайн 21.09 — опоздание на один рабочий день.
    assert (late["state"], late["ready"], late["slack_days"], late["work_days_left"]) == ("не успевает", "2026-09-22", -1, -1)
    assert (late["step"], late["owner"], late["place"]) == ("Проект на ОЖИД ИНФ: ждём чертёж", "менеджер", "project")
    bare = rows["802К.1"]
    assert (bare["state"], bare["ready"], bare["no_forecast"]) == ("нет прогноза", None, "ЭТК не выдана — часов работы нет")
    assert (bare["step"], bare["owner"]) == ("Выпустить ТК", "технолог")
    ok = rows["801К.1"]
    # Запас: рабочие дни после прогноза по дедлайн включительно — 23, 24, 25, 28, 29, 30.09, 01, 02.10.
    assert (ok["state"], ok["ready"], ok["slack_days"], ok["deadline"]) == ("в срок", "2026-09-22", 8, "2026-10-02")
    assert (ok["step"], ok["owner"], ok["place"]) == ("Набрать комплект", "склад", "kitting")


def test_plan_projects_without_a_project_card_and_issued_work_outside_the_registry(production_api):  # noqa: F811
    client, _operator = production_api
    issue_card("805К.1", "КБ1", OPS)  # в реестре, ЭТК выдана, карточки проекта (набора) нет
    issue_card("806К.1", "КБ1", OPS)  # ЭТК выдана, проекта в реестре нет — работа цеха всё равно есть
    with app.state.production_uow_factory() as uow:
        uow.plan_projects.replace((
            PlanProjectSnapshot("805К.1", customer="Заказчик", deadline=date(2026, 10, 2), imported_at=NOW),))
        uow.commit()

    rows = {row["project"]: row for row in client.get(PATH).json()["rows"]}

    assert set(rows) == {"805К.1", "806К.1"}
    # Этап — по КБ техкарт, как у плана: ТК выпущена, комплект не набран.
    assert (rows["805К.1"]["stage"], rows["805К.1"]["step"], rows["805К.1"]["ready"]) == ("Новый", "Набрать комплект", "2026-09-22")
    assert rows["806К.1"]["state"] == "без срока" and rows["806К.1"]["step"] == "Набрать комплект"


def test_one_open_reads_the_projects_once_with_a_bounded_number_of_statements(production_api, monkeypatch):  # noqa: F811
    client, _operator = production_api
    _seed()
    calls = []
    real = project_deadlines_api.kitset_facts
    monkeypatch.setattr(project_deadlines_api, "kitset_facts", lambda *args: calls.append(1) or real(*args))
    with app.state.production_uow_factory() as uow:
        engine = uow.session.get_bind()

    def statements() -> int:
        seen: list[str] = []
        listener = lambda *args: seen.append(args[2])  # noqa: E731
        event.listen(engine, "before_cursor_execute", listener)
        try:
            assert client.get(PATH).status_code == 200
        finally:
            event.remove(engine, "before_cursor_execute", listener)
        return len(seen)

    base = statements()
    assert calls == [1]  # одно чтение проектов на открытие
    # Ещё три проекта с ЭТК и набором: число запросов не растёт с проектами.
    for number in range(3):
        issue_card(f"81{number}К.1", "КБ1", OPS)
    with app.state.techcards_uow_factory() as uow:
        for number in range(3):
            uow.kitsets.save(Kitset(
                project=f"81{number}К.1", customer="Заказчик", calc_source="", updated_at=NOW, updated_by="Технолог",
                created_at=NOW, assemblies=(KitAssembly("КБ1", "Жгут", run=Decimal(10)),),
            ))
        uow.commit()
    many = statements()

    assert base <= 25, base
    assert many <= base + 2, (base, many)


def test_a_reader_without_production_is_refused(production_api):  # noqa: F811
    client, _operator = production_api
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=uuid4(), name="Менеджер", department="Продажи"), email="m@example.test",
        roles=frozenset({"staff"}), permissions={"projects": "edit"},
    )

    assert client.get(PATH).status_code == 403
