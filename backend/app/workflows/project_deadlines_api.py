"""HTTP: «Сроки проектов» — экран планировщика (RD6, UX-проход 09.12.2026, макет production 05). Только чтение.

Проекты производственного плана (открытые, `plan_projects`) по сроку: дедлайн, прогноз готовности «Загрузки» (тот же
расчёт и те же слова состояния, что у «Загрузки» и прогноза отгрузок — `compose_workload`), запас или опоздание в
рабочих днях по календарю цеха (`work_days_left` от прогноза до дедлайна), шаг, который держит проект, и чей он, и куда
идти, чтобы его сделать. Нет прогноза — так и сказано, с причиной.

Одно чтение проектов на открытие: факты лестницы этапов (`kitset_facts`), из них этапы, закрытые КБ и «Загрузка»;
производство — ещё одним коротким чтением (сданное цехом, календарь, люди). Правила планирования не меняются."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends

from app.modules.production.api import production_read_uow_factory, techcards_uow_factory
from app.modules.production.domain import ProductionStatus
from app.modules.production.plan import (
    normalize_project_number, project_markers, summarize_journal, summarize_plan_marks, work_days_left,
)
from app.shared.clock import moscow_today
from app.shared.http_auth import Principal, production_overview_principal
from app.workflows import project_now
from app.workflows.finished_goods import read_delivered
from app.workflows.production_plan import plan_project_closed, plan_projects, project_deadline
from app.workflows.production_today_api import _fulfillment
from app.workflows.production_workload_api import _shipping, compose_workload, shop_capacity
from app.workflows.project_kitset import closed_from_stages, kitset_facts, project_stages

router = APIRouter(prefix="/api/production/deadlines", tags=["production"])
ZERO = Decimal(0)

# Чей шаг: кто его делает. Слова — роли цеха, не люди.
TECHNOLOGIST, WAREHOUSE, MASTER, SHOP, QC, MANAGER, SUPPLY = (
    "технолог", "склад", "мастер", "цех", "ОТК", "менеджер", "снабжение",
)
# Куда вести строку (раздел ERP); подпись кнопки — на экране.
PLACE_PROJECT, PLACE_KITTING, PLACE_PLAN, PLACE_QC, PLACE_INTAKE = "project", "kitting", "plan", "quality", "intake"
BLOCKER_OWNERS = {"ОЖИД КОМПЛ": SUPPLY}


@dataclass(frozen=True)
class Step:
    text: str
    owner: str
    place: str


def blocking_step(*, blocker: str, blocker_text: str, next_step: str, unknown_operations: int, no_etk: bool,
                  unassigned: int) -> Step | None:
    """Шаг, который держит проект, по порядку: блокер журнала → нормы времени → ЭТК → нераспределённые операции
    запущенных заданий → следующий шаг лестницы этапов (`project_now.next_step`)."""
    if blocker:
        text = f"Проект на {blocker}" + (f": {blocker_text}" if blocker_text else "")
        return Step(text, BLOCKER_OWNERS.get(blocker, MANAGER), PLACE_PROJECT)
    if unknown_operations:
        return Step(f"Задать нормы времени: {unknown_operations} оп.", TECHNOLOGIST, PLACE_PROJECT)
    if no_etk or next_step == "Выпустить ТК":
        return Step("Выпустить ТК", TECHNOLOGIST, PLACE_PROJECT)
    if next_step == "Набрать комплект":
        return Step(next_step, WAREHOUSE, PLACE_KITTING)
    if unassigned:
        return Step(f"Распределить {unassigned} оп.", MASTER, PLACE_PLAN)
    if next_step == "Запустить в цех":
        return Step(next_step, MASTER, PLACE_PLAN)
    if next_step.startswith("Изготовить") or next_step == "Сдать в ОТК":
        return Step(next_step, SHOP, PLACE_PLAN)
    if next_step == "Проверить в ОТК":
        return Step(next_step, QC, PLACE_QC)
    if next_step == "Принять на склад ГП":
        return Step(next_step, WAREHOUSE, PLACE_INTAKE)
    if next_step.startswith("Отгрузить"):
        return Step(next_step, MANAGER, PLACE_PROJECT)
    return None


# Одно состояние — одно слово (как у «Загрузки»); «неполные нормы» и «нет часов» — это «нет прогноза» с причиной.
NO_FORECAST = "нет прогноза"
STATE_ORDER = ("не успевает", "риск", NO_FORECAST, "в срок", "без срока")


def forecast_of(row: dict | None, *, no_etk: bool, stage: str) -> tuple[str, str | None, str]:
    """(состояние, дата прогноза, почему нет прогноза) из строки «Загрузки»."""
    if row is None:
        if no_etk:
            return NO_FORECAST, None, "ЭТК не выдана — часов работы нет"
        if stage in ("Новый", ""):
            return NO_FORECAST, None, "нет выданных ЭТК с тиражом"
        return NO_FORECAST, None, "работа цеха сделана"
    status = row["status"]
    if status == "неполные нормы":
        return NO_FORECAST, None, f"нормы времени не заданы: {row.get('unknown_operations', 0)} оп."
    if status == "нет часов":
        return NO_FORECAST, None, "часов работы нет"
    if status == "не успевает" and not row["ready"]:
        return status, None, "не помещается в год вперёд"
    return status, row["ready"], ""


@router.get("")
def deadlines(
    _principal: Annotated[Principal, Depends(production_overview_principal)],
    today: Annotated[date, Depends(moscow_today)],
    uow_factory: Annotated[Callable[[], Any], Depends(production_read_uow_factory)],
    techcards_factory: Annotated[Callable[[], Any] | None, Depends(techcards_uow_factory)],
    shipping_factory: Annotated[Callable[[], Any] | None, Depends(_shipping)],
    fulfillment_factory: Annotated[Callable[[], Any] | None, Depends(_fulfillment)],
) -> dict:
    if techcards_factory is None:
        return {"today": today.isoformat(), "rows": []}
    facts = kitset_facts(techcards_factory, uow_factory, fulfillment_factory, shipping_factory)
    kitsets = facts.kitsets
    journal = summarize_journal(facts.events)
    in_plan = plan_projects(facts.projects, kitsets, facts.cards, journal)
    kitset_of = {normalize_project_number(kitset.project): kitset for kitset in kitsets}
    # Этапы — по карточкам проектов и по проектам плана без карточки (только КБ их техкарт), как у плана.
    stages = project_stages([
        *((kitset.project, [assembly.index for assembly in kitset.assemblies]) for kitset in kitsets),
        *((project, []) for project in in_plan if project not in kitset_of),
    ], facts)
    closed = closed_from_stages({kitset.project: stages[kitset.project] for kitset in kitsets})
    tasks = [task for task in facts.tasks if task.status is not ProductionStatus.CANCELLED]
    with uow_factory() as uow:
        delivered = read_delivered(uow, tasks)
        holidays, absences, shift, operators = shop_capacity(uow)
    load = compose_workload(
        today, closed, all_cards=list(facts.cards), kitsets=kitsets, goods=list(facts.goods), tasks=tasks,
        delivered=delivered, registry=facts.projects, journal=journal, holidays=holidays, absences=absences,
        shift=shift, operators=operators,
    )
    weekdays = tuple(shift.weekdays)
    by_project = {normalize_project_number(row["project"]): row for row in load["projects"]}
    no_etk = {normalize_project_number(item) for item in load["no_etk"]}
    # Выданная ЭТК проекта вне реестра — тоже работа цеха со сроком (как в «Загрузке»): строкой здесь.
    outside = [key for key, row in by_project.items() if row.get("outside_registry") and key not in in_plan]
    stages.update(project_stages(((by_project[key]["project"], []) for key in outside), facts))
    plan_marks = summarize_plan_marks(facts.events)
    extra = project_now.project_facts(
        kitsets, events=facts.events, snapshots=facts.projects, cards=facts.cards, goods=facts.goods, today=today,
        holidays=holidays, weekdays=weekdays,
    )
    cards_of: dict[str, list] = {}
    for card in facts.cards:
        cards_of.setdefault(normalize_project_number(card.project), []).append(card)
    unassigned: dict[str, int] = {}
    for task in tasks:
        if task.status is ProductionStatus.RUNNING and not task.handed_to:
            free = sum(1 for operation in task.operations if not operation.operator_ids)
            project = normalize_project_number(task.project)
            unassigned[project] = unassigned.get(project, 0) + free

    rows = []
    for project in [*in_plan, *outside]:
        snapshot = in_plan.get(project)
        entry = journal.get(project)
        if project in in_plan and plan_project_closed(snapshot, entry):
            continue
        kitset = kitset_of.get(project)
        work = by_project.get(project)
        name = kitset.project if kitset else (work["project"] if work else project)
        stage, blocker = stages.get(name, (None, ""))
        stage_name = stage.status if stage is not None else ""
        if stage_name in ("Отгружено", "Отменён"):
            continue
        made = extra.get(kitset.project) if kitset else None
        markers = project_markers(stage, plan_marks.get(project)) if stage is not None else None
        next_text = project_now.next_step(
            stage_name, terminal=False, tc_ready=bool(markers and markers.tc_ready),
            kit_picked=bool(markers and markers.kit_picked), ordered=made.ordered if made else ZERO,
            made=made.made if made else ZERO, shipped=made.shipped if made else ZERO,
        ) if stage is not None else ""
        state, ready, why = forecast_of(work, no_etk=project in no_etk, stage=stage_name)
        due = project_deadline(entry, snapshot, cards_of.get(project, []))
        if due is None and state != NO_FORECAST:
            state = "без срока"
        slack = work_days_left(due, date.fromisoformat(ready), holidays, weekdays) if due and ready else None
        left = work_days_left(due, today, holidays, weekdays) if due else None
        step = blocking_step(
            blocker=blocker, blocker_text=entry.blocker.text if entry and entry.blocker else "",
            next_step=next_text, unknown_operations=(work or {}).get("unknown_operations", 0),
            no_etk=project in no_etk, unassigned=unassigned.get(project, 0),
        )
        rows.append({
            "project": name,
            "customer": (work or {}).get("customer") or (snapshot.customer if snapshot else "") or (kitset.customer if kitset else ""),
            "deadline": due.isoformat() if due else None, "work_days_left": left,
            "ready": ready, "state": state, "no_forecast": why,
            "slack_days": slack, "hours": (work or {}).get("hours"),
            "stage": stage_name, "unassigned": unassigned.get(project, 0),
            "step": step.text if step else "", "owner": step.owner if step else "", "place": step.place if step else "",
        })
    rows.sort(key=lambda row: (
        STATE_ORDER.index(row["state"]) if row["state"] in STATE_ORDER else 99,
        row["deadline"] is None, row["deadline"] or "", row["project"],
    ))
    return {"today": today.isoformat(), "rows": rows}
