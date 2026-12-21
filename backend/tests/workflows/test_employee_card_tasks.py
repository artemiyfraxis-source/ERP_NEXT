"""SH-10 (18.12.2026): «Показаны последние 10 из 114» — остальные задачи было не открыть и не закрыть. Карточка отдаёт
все открытые задачи разделов человека (новые сверху); экран показывает первые, окно «Все задачи» — все."""

from datetime import datetime, timedelta

from app.workflows.employee_card import LIST_LIMIT
from tests.workflows.test_employee_card import (  # noqa: F401 — фикстура `erp` и сценарии
    ADMIN,
    FITTER,
    MASTER,
    card,
    erp,
    project_task,
)


def test_all_open_tasks_come_with_the_card_newest_first(erp):
    start = datetime(2026, 10, 1, 9, 0)
    for day in range(LIST_LIMIT * 3):
        project_task(erp, "production", title=f"Задача {day:02d}", created_at=start + timedelta(hours=day))

    tasks = card(erp, ADMIN)["tasks"]

    assert tasks["count"] == LIST_LIMIT * 3
    assert len(tasks["items"]) == tasks["count"]
    assert tasks["items"][0]["title"] == f"Задача {LIST_LIMIT * 3 - 1:02d}"
    assert tasks["items"][-1]["title"] == "Задача 00"


def test_the_full_list_still_keeps_to_the_sections_the_person_edits(erp):
    for _ in range(LIST_LIMIT + 2):
        project_task(erp, "production")
    project_task(erp, "shipping", title="Оформить отгрузку")
    project_task(erp, "production", title="Сделана", status_open=False)

    assert card(erp, MASTER)["tasks"]["count"] == LIST_LIMIT + 2
    assert {item["module"] for item in card(erp, MASTER)["tasks"]["items"]} == {"production"}
    assert len(card(erp, ADMIN)["tasks"]["items"]) == LIST_LIMIT + 3
    assert card(erp, FITTER)["tasks"] == {"count": 0, "items": []}
