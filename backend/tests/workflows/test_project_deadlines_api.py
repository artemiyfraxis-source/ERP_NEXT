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
from app.workflows.project_deadlines_api import blocking_step, forecast_of, slack_state, timing, unassigned_pf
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
    ({"blocker": "ОЖИД КОМПЛ"}, ("Проект на ОЖИД КОМПЛ", "снабжение", "procurement")),
    ({"unknown_operations": 3, "next_step": "Изготовить 10 шт"}, ("Задать нормы времени: 3 оп.", "технолог", "techcards")),
    ({"no_etk": True}, ("Выпустить ТК", "технолог", "techcards")),
    ({"next_step": "Набрать комплект", "unassigned": 2}, ("Набрать комплект", "склад", "kitting")),
    ({"next_step": "Изготовить 40 шт", "unassigned": 2}, ("Распределить 2 ПФ", "мастер", "plan")),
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
    ({"status": "не успевает", "ready": None, "norms_incomplete": True, "unknown_operations": 2}, False, "В работе",
     ("не успевает", None, "нормы времени не заданы: 2 оп.")),
    ({"status": "нет часов", "ready": None}, False, "В работе", ("нет прогноза", None, "часов работы нет")),
    (None, True, "Новый", ("нет прогноза", None, "ЭТК не выдана — часов работы нет")),
    (None, False, "ОТК", ("нет прогноза", None, "работа цеха сделана")),
])
def test_forecast_or_why_there_is_none(row, no_etk, stage, expected):
    assert forecast_of(row, no_etk=no_etk, stage=stage) == expected


def test_no_workload_row_because_norms_are_zero_says_so():
    """Ревью #1356 (S5): ЭТК выдана, нормы нулевые — строки «Загрузки» нет; причина — нормы, не «работа сделана»."""
    assert forecast_of(None, no_etk=False, stage="Новый", zero=2) == ("нет прогноза", None, "нормы времени не заданы: 2 оп.")
    assert forecast_of(None, no_etk=False, stage="В работе", zero=2)[2] == "нормы времени не заданы: 2 оп."
    assert forecast_of(None, no_etk=False, stage="ОТК", zero=2)[2] == "работа цеха сделана"


WEEK = (0, 1, 2, 3, 4)
THURSDAY = date(2026, 12, 10)


def test_burning_and_slack_are_two_things_each_with_one_rule():
    """Ревью #1356 (B3): срок через 4 рабочих дня, прогноз завтра — горит (правило «Проектов»), и в срок (запас 3)."""
    left, hot, slack = timing(date(2026, 12, 16), date(2026, 12, 11), THURSDAY, frozenset(), WEEK)
    assert (left, hot, slack, slack_state(slack)) == (4, True, 3, "в срок")
    # Прогноз пт 18.12, срок пн 21.12 — запас один рабочий день: риск.
    left, hot, slack = timing(date(2026, 12, 21), date(2026, 12, 18), THURSDAY, frozenset(), WEEK)
    assert (slack, slack_state(slack), hot) == (1, "риск", False)
    assert timing(date(2026, 12, 21), date(2026, 12, 18), THURSDAY, frozenset({date(2026, 12, 21)}), WEEK)[2] == 0
    assert [slack_state(value) for value in (-1, 0, 2, 3, None)] == ["не успевает", "риск", "риск", "в срок", None]
    assert timing(None, date(2026, 12, 18), THURSDAY, frozenset(), WEEK) == (None, False, None)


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
    # 90 × 40 с = 1 ч: готово сегодня, 22.09; дедлайн 21.09 — опоздание на один рабочий день; срок прошёл — горит.
    assert (late["state"], late["ready"], late["slack_days"], late["work_days_left"]) == ("не успевает", "2026-09-22", -1, -1)
    assert late["burning"] is True
    assert (late["step"], late["owner"], late["place"]) == ("Проект на ОЖИД ИНФ: ждём чертёж", "менеджер", "project")
    assert late["can"] is False  # блокер снимает менеджер («Проекты»), у мастера — текстом
    bare = rows["802К.1"]
    assert (bare["state"], bare["ready"], bare["no_forecast"]) == ("нет прогноза", None, "ЭТК не выдана — часов работы нет")
    assert (bare["step"], bare["owner"]) == ("Выпустить ТК", "технолог")
    ok = rows["801К.1"]
    # Запас: рабочие дни после прогноза по дедлайн включительно — 23, 24, 25, 28, 29, 30.09, 01, 02.10.
    assert (ok["state"], ok["ready"], ok["slack_days"], ok["deadline"]) == ("в срок", "2026-09-22", 8, "2026-10-02")
    assert (ok["step"], ok["owner"], ok["place"], ok["burning"]) == ("Набрать комплект", "склад", "kitting", False)
    assert ok["can"] is False  # у мастера нет правки «Комплектации»
    # Тот же прогноз, что у «Загрузки», на тех же данных.
    load = {row["project"]: row["ready"] for row in client.get("/api/production/workload").json()["projects"]}
    assert {name: row["ready"] for name, row in rows.items() if name in load} == load


def test_long_overdue_project_without_etk_is_late_and_stands_above_the_less_late(production_api):  # noqa: F811
    client, _operator = production_api
    _seed()
    with app.state.techcards_uow_factory() as uow:
        uow.kitsets.save(Kitset(
            project="804К.1", customer="Заказчик", calc_source="", updated_at=NOW, updated_by="Технолог", created_at=NOW,
            assemblies=(KitAssembly("КБ1", "Жгут", run=Decimal(10)),),
        ))
        uow.commit()
    with app.state.production_uow_factory() as uow:
        uow.plan_projects.replace((
            PlanProjectSnapshot("801К.1", customer="Заказчик", deadline=date(2026, 10, 2), imported_at=NOW),
            PlanProjectSnapshot("802К.1", customer="Заказчик", deadline=date(2026, 10, 9), imported_at=NOW),
            PlanProjectSnapshot("803К.1", customer="Заказчик", deadline=date(2026, 9, 21), imported_at=NOW),
            PlanProjectSnapshot("804К.1", customer="Заказчик", deadline=date(2026, 9, 1), imported_at=NOW),
        ))
        uow.commit()

    rows = client.get(PATH).json()["rows"]

    names = [row["project"] for row in rows]
    assert names.index("804К.1") < names.index("803К.1") < names.index("802К.1")  # −15 выше −1, оба выше «нет прогноза»
    long_overdue = next(row for row in rows if row["project"] == "804К.1")
    assert (long_overdue["state"], long_overdue["ready"], long_overdue["no_forecast"]) == ("не успевает", None, "ЭТК не выдана — часов работы нет")
    assert long_overdue["slack_days"] < -1


def test_row_action_follows_the_callers_rights(production_api):  # noqa: F811
    client, _operator = production_api
    _seed()
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=uuid4(), name="Кладовщик", department="Склад"), email="k@example.test",
        roles=frozenset({"staff"}), permissions={"production": "view", "fulfillment": "edit"},
    )

    rows = {row["project"]: row for row in client.get(PATH).json()["rows"]}

    assert rows["801К.1"]["can"] is True and rows["802К.1"]["can"] is False  # набрать — да, выпустить ТК — нет


def test_cancelled_and_shipped_projects_are_absent(production_api):  # noqa: F811
    client, _operator = production_api
    _seed()
    with app.state.production_uow_factory() as uow:
        uow.plan_events.add(PlanEvent(project="802К.1", occurred_at=NOW, who="Руководитель", kind="Статус проекта",
                                      value="Отменён"))
        uow.plan_events.add(PlanEvent(project="801К.1", item_index="КБ1", occurred_at=NOW, who="Мастер", kind="Этап КБ",
                                      value="Отгружено"))
        uow.commit()

    assert [row["project"] for row in client.get(PATH).json()["rows"]] == ["803К.1"]


def test_zero_norms_name_the_true_reason_and_the_technologist(production_api):  # noqa: F811
    client, _operator = production_api
    issue_card("807К.1", "КБ1", [("PRS_TERMINAL_hand", "Опрессовка терминалов", 0, 0)])
    with app.state.techcards_uow_factory() as uow:
        uow.kitsets.save(Kitset(project="807К.1", customer="Заказчик", calc_source="", updated_at=NOW, updated_by="Технолог",
                                created_at=NOW, assemblies=(KitAssembly("КБ1", "Жгут", run=Decimal(10)),)))
        uow.commit()
    with app.state.production_uow_factory() as uow:
        uow.plan_projects.replace((PlanProjectSnapshot("807К.1", customer="Заказчик", deadline=date(2026, 10, 2),
                                                       imported_at=NOW),))
        uow.commit()
    assert "807К.1" not in {row["project"] for row in client.get("/api/production/workload").json()["projects"]}

    [row] = client.get(PATH).json()["rows"]

    assert (row["state"], row["no_forecast"]) == ("нет прогноза", "нормы времени не заданы: 1 оп.")
    assert (row["step"], row["owner"], row["place"]) == ("Задать нормы времени: 1 оп.", "технолог", "techcards")


def test_unassigned_counts_pf_not_done_nor_cutting_group_operations(production_api):  # noqa: F811
    client, _operator = production_api
    card = issue_card("808К.1", "КБ1", OPS)
    assert client.post("/api/production/tasks", headers={"Idempotency-Key": "dl-808"},
                       json={"techcard_id": str(card.id), "quantity": 10}).status_code in (200, 201)
    with app.state.production_uow_factory() as uow:
        tasks = list(uow.production.list())
    first, second = tasks[0].operations

    assert unassigned_pf(tasks, {}, set()) == {"808К.1": 1}
    assert unassigned_pf(tasks, {first.id: Decimal(10)}, set()) == {"808К.1": 1}  # одна сделана, вторая свободна — ПФ ещё не распределена
    assert unassigned_pf(tasks, {first.id: Decimal(10)}, {second.id}) == {}  # группа резки — назначают группой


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
