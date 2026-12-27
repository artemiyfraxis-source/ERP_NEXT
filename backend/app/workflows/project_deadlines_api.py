"""HTTP: «Сроки проектов» — экран планировщика (RD6, UX-проход 09.12.2026, макет production 05). Только чтение.

Проекты производственного плана (открытые, `plan_projects`) по сроку: дедлайн, прогноз готовности «Загрузки» (тот же
расчёт, что у «Загрузки» и прогноза отгрузок — `compose_workload`), шаг, который держит проект, чей он и можно ли его
сделать вызывающему (`can` по его правам). Нет прогноза — так и сказано, с причиной.

Две разные вещи, у каждой одно правило (решение координатора 10.12, ревью #1356):
* «До срока, раб. дн.» и «горит» — общее правило «Проектов» и главной (`project_deadlines.burning`, календарь цеха
  `shop_calendar`): проект, который горит там, горит и здесь.
* «Запас, раб. дн.» — дедлайн минус прогноз в рабочих днях по тому же календарю; состояние — из этого числа на сервере
  (`slack_state`): < 0 «не успевает», 0–2 «риск», ≥ 3 «в срок». Правило «Загрузки» (календарные дни) не меняется.

Одно чтение проектов на открытие: факты лестницы этапов (`kitset_facts`), из них этапы, закрытые КБ и «Загрузка»;
производство — ещё одним коротким чтением (сданное цехом, календарь, люди). Правила планирования не меняются."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from sqlalchemy import select

from app.modules.production.api import production_read_uow_factory, techcards_uow_factory
from app.modules.production.cutting_infrastructure import CuttingGroupRow, CuttingMemberRow
from app.modules.production.domain import ProductionStatus
from app.modules.production.launchable import ready_cards
from app.modules.production.plan import (
    normalize_project_number, project_markers, summarize_journal, summarize_plan_marks, work_days_left,
)
from app.shared.clock import shop_today
from app.modules.production.today import made_by
from app.modules.techcards.project_cards import TechcardStatus
from app.shared.http_auth import Principal, production_overview_principal, section_allowed
from app.workflows import project_now
from app.workflows.finished_goods import read_delivered
from app.workflows.production_plan import plan_project_closed, plan_projects, project_deadline
from app.workflows.project_deadlines import burning, shop_calendar
from app.workflows.production_today_api import _fulfillment
from app.workflows.production_workload_api import _shipping, compose_workload, shop_capacity
from app.workflows.project_kitset import (
    closed_from_stages, excluded_by_project, excluded_kb_keys, kitset_facts, project_stages,
)

router = APIRouter(prefix="/api/production/deadlines", tags=["production"])
ZERO = Decimal(0)

# Чей шаг: кто его делает. Слова — роли цеха, не люди.
TECHNOLOGIST, WAREHOUSE, MASTER, SHOP, QC, MANAGER, SUPPLY = (
    "технолог", "склад", "мастер", "цех", "ОТК", "менеджер", "снабжение",
)
# Куда вести строку (раздел ERP); подпись кнопки — на экране, по шагу.
PLACE_PROJECT, PLACE_KITTING, PLACE_PLAN, PLACE_QC, PLACE_INTAKE, PLACE_TECHCARDS, PLACE_SUPPLY = (
    "project", "kitting", "plan", "quality", "intake", "techcards", "procurement",
)
BLOCKER_OWNERS = {"ОЖИД КОМПЛ": SUPPLY}
# Кто может сделать шаг в своём месте: правка этих разделов (иначе строка — текстом, кто его делает).
PLACE_SECTIONS = {
    PLACE_PROJECT: ("projects",), PLACE_KITTING: ("fulfillment",), PLACE_PLAN: ("production",),
    PLACE_QC: ("quality",), PLACE_INTAKE: ("shipping", "shipping_goods"), PLACE_TECHCARDS: ("techcards",),
    PLACE_SUPPLY: ("procurement",),
}


@dataclass(frozen=True)
class Step:
    text: str
    owner: str
    place: str


def blocking_steps(steps: Sequence[str], **facts: Any) -> tuple[Step, ...]:
    """Шаги проекта, у каждого — чей он и где делается: слова «Дальше» (`project_now.next_actions`) через `blocking_step`.
    Отправка на комплектацию и тираж КБ (менеджер) идут параллельно остальному: они первыми, а нормы, ЭТК и раздача ПФ
    остаются своим людям."""
    parallel = [text for text in steps if text == project_now.SEND_TO_KITTING or text.startswith(project_now.SET_RUN)]
    held = blocking_step(next_step=next((text for text in steps if text not in parallel), ""), **facts)
    return (*(Step(text, MANAGER, PLACE_PROJECT) for text in parallel if not facts["blocker"]), *((held,) if held else ()))


def blocking_step(*, blocker: str, blocker_text: str, next_step: str, unknown_operations: int, no_etk: bool,
                  unassigned: int, all_made: bool = False) -> Step | None:
    """Шаг, который держит проект, по порядку: блокер журнала → закрытие отгруженного → нормы времени → ЭТК →
    нераспределённые операции запущенных заданий → следующий шаг (`project_now.next_actions`)."""
    if blocker:
        text = f"Проект на {blocker}" + (f": {blocker_text}" if blocker_text else "")
        owner = BLOCKER_OWNERS.get(blocker, MANAGER)
        return Step(text, owner, PLACE_SUPPLY if owner == SUPPLY else PLACE_PROJECT)
    if next_step == project_now.CLOSE_PROJECT or (all_made and next_step.startswith("Отгрузить")):
        return Step(next_step, MANAGER, PLACE_PROJECT)  # делать больше нечего: ни норм, ни ЭТК ему уже не надо
    if unknown_operations:
        return Step(f"Задать нормы времени: {unknown_operations} оп.", TECHNOLOGIST, PLACE_TECHCARDS)
    if no_etk or next_step == "Выпустить ТК":
        return Step("Выпустить ТК", TECHNOLOGIST, PLACE_TECHCARDS)
    if next_step == "Набрать комплект":
        return Step(next_step, WAREHOUSE, PLACE_KITTING)
    if unassigned:
        return Step(f"Распределить {unassigned} ПФ", MASTER, PLACE_PLAN)
    if next_step == "Запустить в цех":
        return Step(next_step, MASTER, PLACE_PLAN)
    if next_step.startswith("Изготовить") or next_step == "Сдать в ОТК":
        return Step(next_step, SHOP, PLACE_PLAN)
    if next_step == "Проверить в ОТК":
        return Step(next_step, QC, PLACE_QC)
    if next_step == "Принять на склад ГП":
        return Step(next_step, WAREHOUSE, PLACE_INTAKE)
    if next_step.startswith(("Отгрузить", "Остаток")):
        return Step(next_step, MANAGER, PLACE_PROJECT)
    return None


# Одно состояние — одно слово (как у «Загрузки»); «неполные нормы» и «нет часов» — это «нет прогноза» с причиной.
NO_FORECAST = "нет прогноза"
SHIPPED = "весь тираж отгружен — осталось закрыть проект"
LATE, RISK, ON_TIME = "не успевает", "риск", "в срок"
STATE_ORDER = (LATE, RISK, NO_FORECAST, ON_TIME, "без срока")
RISK_WORK_DAYS = 3
# Этапы проекта, на которых работа цеха ещё не сделана (до ОТК).
BEFORE_QC = ("", "Новый", "ТК готова", "КБ набрана", "В работе")


def slack_state(slack: int | None) -> str | None:
    """Состояние по запасу в рабочих днях (дедлайн − прогноз по календарю цеха): < 0 — «не успевает», 0–2 — «риск»,
    ≥ 3 — «в срок»; запаса нет (нет прогноза или срока) — None."""
    if slack is None:
        return None
    return LATE if slack < 0 else RISK if slack < RISK_WORK_DAYS else ON_TIME


def timing(due: date | None, ready: date | None, today: date, holidays, weekdays) -> tuple[int | None, bool, int | None]:
    """(рабочих дней до срока, горит ли — правило «Проектов» и главной, запас прогноза до срока в рабочих днях)."""
    left = work_days_left(due, today, holidays, weekdays) if due else None
    slack = work_days_left(due, ready, holidays, weekdays) if due and ready else None
    return left, burning(left), slack


def zero_norms(cards, kitsets, closed: frozenset[str]) -> dict[str, int]:
    """Операций без времени по выданным ЭТК проекта (последняя ревизия КБ): нормы не заданы вовсе или нулевые. Такой КБ
    «Загрузка» не считает (часов нет) — прогноза нет из-за норм, а не потому, что работа сделана."""
    current: dict[tuple[str, str], Any] = {}
    for card in ready_cards([card for card in cards if card.status is TechcardStatus.ISSUED], kitsets, closed):
        key = (normalize_project_number(card.project), card.index)
        if key not in current or card.revision >= current[key].revision:
            current[key] = card
    found: dict[str, int] = {}
    for (project, _index), card in current.items():
        count = sum(1 for step in card.route.steps
                    if step.unknown_operations or (step.seconds_per_unit <= 0 and step.setup_seconds <= 0))
        if count:
            found[project] = found.get(project, 0) + count
    return found


def forecast_of(row: dict | None, *, no_etk: bool, stage: str, zero: int = 0) -> tuple[str, str | None, str]:
    """(состояние «Загрузки», дата прогноза, почему нет прогноза) из строки «Загрузки»; ``zero`` — операций без времени
    по выданным ЭТК (`zero_norms`)."""
    if row is None:
        if no_etk:
            return NO_FORECAST, None, "ЭТК не выдана — часов работы нет"
        if zero and stage in BEFORE_QC:
            return NO_FORECAST, None, f"нормы времени не заданы: {zero} оп."
        if stage in ("Новый", ""):
            return NO_FORECAST, None, "нет выданных ЭТК с тиражом"
        return NO_FORECAST, None, "работа цеха сделана"
    status = row["status"]
    if status == "неполные нормы":
        return NO_FORECAST, None, f"нормы времени не заданы: {row.get('unknown_operations', 0)} оп."
    if status == "нет часов":
        return NO_FORECAST, None, "часов работы нет"
    if status == "не успевает" and not row["ready"]:
        # Срок прошёл, а нормы неполные: даты нет из-за норм, а не потому, что работа «не помещается в год».
        if row.get("norms_incomplete"):
            return status, None, f"нормы времени не заданы: {row.get('unknown_operations', 0)} оп."
        return status, None, "не помещается в год вперёд"
    return status, row["ready"], ""


def finish_of(state: str, ready: str | None, why: str, plan_end: date | None, due: date | None, unassigned: int,
              today: date, holidays, weekdays) -> tuple[str, str | None, str, int | None, bool, str]:
    """(состояние, дата «прогноза», почему нет прогноза, запас раб. дн., «не раньше», основа запаса: «прогноз»/«план»).

    Конец — позднее из прогноза «Загрузки» и конца плана (PROD-10): план, заканчивающийся после срока, не «в срок».
    Есть нераспределённые ПФ — «Загрузка» ставит их на любую свободную мощность (на сегодня), и её дата — лишь нижняя
    граница: уже позже срока — остаётся «не успевает» («не раньше»), иначе даты нет — «не распределено N ПФ»."""
    forecast = date.fromisoformat(ready) if ready else None
    if unassigned:
        # Неготовая работа не кончится раньше сегодня: нижняя граница — позднее из сегодня, прогноза и конца плана.
        floor = max(item for item in (today, forecast) if item)
        bound = max(floor, plan_end) if plan_end else floor
        slack = work_days_left(due, bound, holidays, weekdays) if due else None
        if slack is not None and slack < 0:
            return LATE, bound.isoformat(), f"ещё не распределено {unassigned} ПФ", slack, True, \
                "план" if plan_end and plan_end > floor else "прогноз"
        return NO_FORECAST, None, f"не распределено {unassigned} ПФ", None, False, ""
    end = max((item for item in (forecast, plan_end) if item), default=None) if forecast else None
    slack = work_days_left(due, end, holidays, weekdays) if due and end else None
    basis = "план" if plan_end and forecast and plan_end > forecast else "прогноз"
    if due is None:
        return (state if state == NO_FORECAST else "без срока"), ready, why, None, False, basis
    if slack is not None:
        return slack_state(slack), ready, why, slack, False, basis
    if forecast is None:
        # Даты нет по другой причине (ЭТК не выдана, нормы…), но срок прошёл, а проект не закончен: неготовая работа не
        # кончится раньше сегодня — «не успевает», запас от сегодня; причина остаётся в ячейке прогноза.
        overdue = work_days_left(due, today, holidays, weekdays)
        if overdue < 0:
            return LATE, ready, why, overdue, False, "прогноз"
    return state, ready, why, None, False, basis


HIDDEN_STAGES = ("Отгружено", "Отменён")


def project_hidden(project: str, in_plan, journal, stage_name: str) -> bool:
    """Проекта нет в «Сроках проектов»: закрыт в плане (реестр или журнал) либо отгружен / отменён по этапу."""
    return project in in_plan and plan_project_closed(in_plan.get(project), journal.get(project)) or stage_name in HIDDEN_STAGES


def shown_projects(projects, facts) -> set[str]:
    """Какие из проектов (номер — канон) остались бы в «Сроках проектов» — тот же отбор, что у экрана (дела мастера на
    главной: ПФ закрытого или отгруженного проекта распределять незачем)."""
    journal = summarize_journal(facts.events)
    in_plan = plan_projects(facts.projects, facts.kitsets, facts.cards, journal)
    kitset_of = {normalize_project_number(kitset.project): kitset for kitset in facts.kitsets}
    names = {project: kitset_of[project].project if project in kitset_of else project for project in projects}
    stages = project_stages([
        (name, [item.index for item in kitset_of[project].live_assemblies] if project in kitset_of else [])
        for project, name in names.items()
    ], facts, excluded=excluded_by_project(facts.kitsets))
    return {project for project, name in names.items()
            if not project_hidden(project, in_plan, journal, stages[name][0].status)}


def grouped_operations(session, task_ids) -> set:
    """Операции заданий в живых группах резки: их назначают группой, а не по одной."""
    if not task_ids:
        return set()
    return set(session.scalars(
        select(CuttingMemberRow.operation_id).join(CuttingGroupRow, CuttingGroupRow.id == CuttingMemberRow.group_id)
        .where(CuttingMemberRow.task_id.in_(task_ids), CuttingMemberRow.state == "active",
               CuttingGroupRow.state != "cancelled")))


def unassigned_pf(tasks, made: dict, grouped: set) -> dict[str, int]:
    """ПФ (задания) запущенных заданий проекта, где есть операция без исполнителя, — как считает доска: по ПФ, не по
    операциям. Без сделанных операций (сдано не меньше нужного) и без операций групп резки (их назначают группой)."""
    found: dict[str, int] = {}
    for task in tasks:
        if task.status is not ProductionStatus.RUNNING or task.handed_to:
            continue
        if any(not operation.operator_ids and operation.id not in grouped
               and made.get(operation.id, ZERO) < task.required_units(operation.id) for operation in task.operations):
            project = normalize_project_number(task.project)
            found[project] = found.get(project, 0) + 1
    return found


def planned_finish(tasks, made: dict | None = None) -> dict[str, date]:
    """Конец плана проекта: самое позднее плановое окно ещё не сделанных операций запущенных заданий (то, что назначил
    мастер); сделанная операция (сдано не меньше нужного) в план не входит."""
    made = made or {}
    found: dict[str, date] = {}
    for task in tasks:
        if task.status is not ProductionStatus.RUNNING:
            continue
        for operation in task.operations:
            if operation.planned_finish is None or made.get(operation.id, ZERO) >= task.required_units(operation.id):
                continue
            project, end = normalize_project_number(task.project), operation.planned_finish.date()
            if project not in found or end > found[project]:
                found[project] = end
    return found


@router.get("")
def deadlines(
    principal: Annotated[Principal, Depends(production_overview_principal)],
    today: Annotated[date, Depends(shop_today)],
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
    requests = None if fulfillment_factory is None else project_now.requests_by_project(facts.fulfillment)
    # Этапы — по карточкам проектов и по проектам плана без карточки (только КБ их техкарт), как у плана.
    stages = project_stages([
        *((kitset.project, [assembly.index for assembly in kitset.live_assemblies]) for kitset in kitsets),
        *((project, []) for project in in_plan if project not in kitset_of),
    ], facts, excluded=excluded_by_project(kitsets))
    closed = closed_from_stages({kitset.project: stages[kitset.project] for kitset in kitsets}) | excluded_kb_keys(kitsets)
    tasks = [task for task in facts.tasks if task.status is not ProductionStatus.CANCELLED]
    running = [task.id for task in tasks if task.status is ProductionStatus.RUNNING and not task.handed_to]
    with uow_factory() as uow:
        delivered = read_delivered(uow, tasks)
        rejects = project_now.read_rejects(uow, tasks)
        holidays, absences, shift, operators = shop_capacity(uow)
        done_by_operation, _by_operator = made_by(uow.outputs.active_for_tasks(tuple(running))) if running else ({}, {})
        grouped = grouped_operations(uow.session, running)
    # «Горит» и запас — по календарю цеха, как у «Проектов» и главной.
    days_off, weekdays = shop_calendar(uow_factory)
    load = compose_workload(
        today, closed, all_cards=list(facts.cards), kitsets=kitsets, goods=list(facts.goods), tasks=tasks,
        delivered=delivered, registry=facts.projects, journal=journal, holidays=holidays, absences=absences,
        shift=shift, operators=operators,
    )
    by_project = {normalize_project_number(row["project"]): row for row in load["projects"]}
    no_etk = {normalize_project_number(item) for item in load["no_etk"]}
    # Выданная ЭТК проекта вне реестра — тоже работа цеха со сроком (как в «Загрузке»): строкой здесь.
    outside = [key for key, row in by_project.items() if row.get("outside_registry") and key not in in_plan]
    stages.update(project_stages(((by_project[key]["project"], []) for key in outside), facts))
    plan_marks = summarize_plan_marks(facts.events)
    extra = project_now.project_facts(
        kitsets, events=facts.events, snapshots=facts.projects, cards=facts.cards, goods=facts.goods, today=today,
        holidays=days_off, weekdays=weekdays,
    )
    cards_of: dict[str, list] = {}
    for card in facts.cards:
        cards_of.setdefault(normalize_project_number(card.project), []).append(card)
    tasks_of: dict[str, list] = {}
    for task in tasks:
        tasks_of.setdefault(normalize_project_number(task.project), []).append(task)
    unassigned = unassigned_pf(tasks, done_by_operation, grouped)
    plan_end = planned_finish(tasks, done_by_operation)
    # Нормы без времени — только у проектов без строки «Загрузки» (там их считает сама «Загрузка»).
    missing = {project for project in [*in_plan, *outside] if project not in by_project and project not in no_etk}
    zero = zero_norms([card for card in facts.cards if normalize_project_number(card.project) in missing],
                      kitsets, closed) if missing else {}

    rows = []
    for project in [*in_plan, *outside]:
        snapshot = in_plan.get(project)
        entry = journal.get(project)
        kitset = kitset_of.get(project)
        work = by_project.get(project)
        name = kitset.project if kitset else (work["project"] if work else project)
        stage, blocker = stages.get(name, (None, ""))
        stage_name = stage.status if stage is not None else ""
        if project_hidden(project, in_plan, journal, stage_name):
            continue
        made = extra.get(kitset.project) if kitset else None
        markers = project_markers(stage, plan_marks.get(project)) if stage is not None else None
        own_tasks = tasks_of.get(project, [])
        words = [text for text, _place in project_now.next_actions(
            stage_name, terminal=False, tc_ready=bool(markers and markers.tc_ready),
            kit_picked=bool(markers and markers.kit_picked), ordered=made.ordered if made else ZERO,
            made=made.made if made else ZERO, shipped=made.shipped if made else ZERO, no_run=made.no_run if made else (),
            to_send=bool(kitset and project_now.unsent_kbs(kitset, stage, requests)),
            **(project_now.rest_of_run(made, stage, lambda: project_now.shop_pieces(
                stage, tasks=own_tasks, rejects=rejects, boxes=facts.boxes, inspected=facts.inspected, journal=facts.box_journal,
                delivered={key: item for key, item in delivered.items() if item.project == project})) if made is not None else {}),
        )] if stage is not None else []
        state, ready, why = forecast_of(work, no_etk=project in no_etk, stage=stage_name, zero=zero.get(project, 0))
        due = project_deadline(entry, snapshot, cards_of.get(project, []))
        left, hot, _slack = timing(due, None, today, days_off, weekdays)
        state, ready, why, slack, lower_bound, basis = finish_of(
            state, ready, why, plan_end.get(project), due, unassigned.get(project, 0), today, days_off, weekdays)
        if made is not None:
            hot = made.burning  # та же строка, что в «Проектах»
        plan_day, spare = plan_end.get(project), unassigned.get(project, 0)
        if made is not None and made.all_shipped:
            # Весь тираж уехал: срок выполнен, ни прогноза, ни плана, ни раздачи ПФ у проекта больше нет.
            left, state, ready, why, slack, lower_bound = None, NO_FORECAST, None, SHIPPED, None, False
            plan_day, spare = None, 0
        steps = blocking_steps(
            words, blocker=blocker, blocker_text=entry.blocker.text if entry and entry.blocker else "",
            unknown_operations=(work or {}).get("unknown_operations", 0) or (zero.get(project, 0) if not work else 0),
            no_etk=project in no_etk, unassigned=spare, all_made=made is not None and made.all_made,
        )
        rows.append({
            "project": name,
            "customer": (work or {}).get("customer") or (snapshot.customer if snapshot else "") or (kitset.customer if kitset else ""),
            "deadline": due.isoformat() if due else None, "work_days_left": left, "burning": hot,
            "ready": ready, "ready_lower_bound": lower_bound, "slack_basis": basis, "planned_finish": plan_day.isoformat() if plan_day else None, "state": state, "no_forecast": why,
            "slack_days": slack, "hours": (work or {}).get("hours"),
            "stage": stage_name, "unassigned": spare,
            # Строкой — все шаги и люди (поиск, Excel, прежний экран); `steps` — каждый шаг со своим местом и правом.
            "step": " · ".join(step.text for step in steps), "owner": ", ".join(step.owner for step in steps),
            "place": steps[0].place if steps else "",
            "can": bool(steps) and section_allowed(principal, PLACE_SECTIONS[steps[0].place], "edit"),
            "steps": [{"step": step.text, "owner": step.owner, "place": step.place,
                       "can": section_allowed(principal, PLACE_SECTIONS[step.place], "edit")} for step in steps],
        })
    rows.sort(key=lambda row: (
        STATE_ORDER.index(row["state"]) if row["state"] in STATE_ORDER else 99,
        # Просроченные — по запасу: −72 выше −3, какова бы ни была причина.
        row["slack_days"] if row["state"] == LATE and row["slack_days"] is not None else 0,
        row["deadline"] is None, row["deadline"] or "", row["project"],
    ))
    return {"today": today.isoformat(), "rows": rows}
