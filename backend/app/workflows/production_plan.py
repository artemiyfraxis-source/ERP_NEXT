"""Compose the native production plan from module-owned snapshots and facts."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Collection, Iterable, Mapping
from uuid import UUID

from app.modules.fulfillment.domain import FulfillmentRequest, FulfillmentStatus
from app.modules.procurement.domain import ProcurementLine
from app.modules.production.domain import ProductionStatus, ProductionTask, ProductionValidationError
from app.modules.production.launchable import kb_runs
from app.modules.production.plan import (
    PLAN_KINDS,
    PlanEvent,
    KitMark,
    KitReview,
    PlanProjectSnapshot,
    project_markers,
    project_terminal,
    ProjectJournal,
    ProjectMarkers,
    ProjectStage,
    MANUAL_TECHCARD_PROJECTS,
    SupplyPosition,
    SupplySummary,
    days_left,
    kit_key_from_purpose,
    kit_stage_key,
    normalize_project_number,
    project_from_purpose,
    project_stage,
    summarize_journal,
    summarize_kit_marks,
    summarize_plan_marks,
    summarize_supply,
    supply_bucket,
)
from app.modules.production.plan_sheet import (
    KitSupply,
    SheetCalendar,
    SheetCell,
    calendar_span,
    kit_supply,
    ready_percent,
    sheet_calendar,
    sheet_cells,
    sheet_group,
)
from app.modules.production.qc_pieces import BoxJournal
from app.modules.production.traceability import TAKEABLE_BOX, ProductionBox
from app.modules.requests.domain import Request
from app.modules.shipping.domain import FinishedGood
from app.modules.techcards.kitsets import Kitset
from app.modules.techcards.project_cards import ProjectTechcard, TechcardStatus


logger = logging.getLogger(__name__)


def _safe(name: str, compute: Callable[[], dict], default: dict | None = None) -> dict:
    """ProdPlan.gs prodPlanData_ `safe`: a column that fails to compute is left empty."""
    try:
        return compute()
    except Exception:  # noqa: BLE001 - one broken column must not take the whole plan down
        logger.warning("production plan column %s failed", name, exc_info=True)
        return {} if default is None else default


def _utc_timestamp(value: datetime) -> float:
    aware = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    return aware.astimezone(timezone.utc).timestamp()


@dataclass(frozen=True)
class ProjectTaskPlan:
    tasks: int
    assigned: int
    total: int
    start: datetime | None
    finish: datetime | None


@dataclass(frozen=True)
class ProductionPlanRow:
    project: str
    customer: str
    opened_on: date | None
    deadline: date | None
    days_left: int | None
    stage: ProjectStage
    supply: SupplySummary | None
    plan: ProjectTaskPlan | None
    journal: ProjectJournal
    terminal: bool = False
    # Лист «ЗАГРУЗ»: колонки (авто + ручная отметка), группа строки, календарь по дням.
    sheet: Mapping[str, SheetCell] | None = None
    group: str = "active"
    calendar: SheetCalendar = SheetCalendar()
    # «ТК готова» / «КБ набрана» проекта (owner 29.10): вычисленные + ручной переключатель (отметка плана).
    markers: ProjectMarkers | None = None
    # Откуда срок и что останется без дедлайна журнала (окно «Дедлайн» листа, проверка плана 08.12).
    deadline_from: DeadlineSource | None = None
    # Комплектующие: ждём / на складе / набран (F7) — что стоит за «Приход комплектующих» и «Комплект на складе».
    kit: KitSupply | None = None
    # Есть ли карточка набора проекта (КБ в «Наборах»); без неё номер строки не открывает проект в ERP (PP-03).
    has_card: bool = False


def plan_projects(
    projects: Iterable[PlanProjectSnapshot],
    kitsets: Iterable[Kitset],
    cards: Iterable[ProjectTechcard],
    journal: Mapping[str, ProjectJournal],
) -> dict[str, PlanProjectSnapshot]:
    """Проекты производственного плана — один набор для листа «Загрузка цеха» и для «Загрузки в нормочасах» (F17).

    ProdPlan.gs prodPlanData_: только проект реестра «Проекты», у которого есть состав (КБ карточки набора или карточка
    техкарты) или записи журнала; голая строка реестра и карточка ТК без строки реестра в план не попадают.
    Номер — `normalize_project_number`; закрытые проекты тоже здесь (лист показывает их отдельной группой).
    """
    kitsets = list(kitsets)
    with_kits = {
        normalize_project_number(kitset.project) for kitset in kitsets if any(True for _ in kitset.live_assemblies)
    }
    # A techcard of a КБ «снятая с заказа» is not a composition: a project left with only such cards has no КБ.
    excluded: dict[str, frozenset[str]] = {}
    for kitset in kitsets:
        key = normalize_project_number(kitset.project)
        excluded[key] = excluded.get(key, frozenset()) | excluded_indexes(kitset)
    with_cards = {
        normalize_project_number(card.project) for card in cards
        if card.item_index.strip().upper() not in excluded.get(normalize_project_number(card.project), ())
    }
    result = {}
    for snapshot in projects:
        project = normalize_project_number(snapshot.project)
        if project in with_kits or project in with_cards or journal.get(project):
            result[project] = snapshot
    return result


def plan_project_closed(snapshot: PlanProjectSnapshot | None, journal: ProjectJournal | None) -> bool:
    """Проект закрыт (Отказ / Слился / Отменён): запись журнала сильнее снимка реестра — как у строки листа."""
    return bool(project_terminal(snapshot, journal)) or (
        (journal is None or journal.status is None) and bool(snapshot and snapshot.terminal)
    )


def _project_for_request(request: Request) -> str:
    return normalize_project_number(request.project_reference) if request.project_reference else project_from_purpose(request.purpose)


def _date_text(value: date | None) -> str:
    return value.strftime("%d.%m.%Y") if value else ""


def _supply(
    requests: Iterable[Request], procurement: Iterable[ProcurementLine],
) -> dict[str, SupplySummary]:
    # A request has one procurement line plus a `-Д` line per paid shortfall; each is its own position.
    procurement_by_request: dict[UUID, list[ProcurementLine]] = {}
    for line in procurement:
        procurement_by_request.setdefault(line.source_request_id, []).append(line)
    positions = []
    for request in requests:
        project = _project_for_request(request)
        customer_supplied = bool(request.link and "давальческ" in request.link.casefold())
        for line in procurement_by_request.get(request.id) or [None]:
            status = line.status.value if line else request.status.value
            # ProdPlan.gs planSupplyPositions_: ОЖИД. or ПЛАН. ДАТА of the Закупки row, else the request's.
            eta = (line.expected_arrival or line.planned_date) if line else None
            eta = eta or request.planned_date
            positions.append(SupplyPosition(
                project=project,
                bucket=supply_bucket(status, line is not None),
                eta=_date_text(eta),
                customer_supplied=customer_supplied,
            ))
    return summarize_supply(positions)


def _task_plan(tasks: Iterable[ProductionTask]) -> dict[str, ProjectTaskPlan]:
    grouped: dict[str, list[ProductionTask]] = {}
    for task in tasks:
        if task.status is ProductionStatus.RUNNING:
            grouped.setdefault(normalize_project_number(task.project), []).append(task)
    result = {}
    for project, project_tasks in grouped.items():
        operations = [operation for task in project_tasks for operation in task.operations]
        assigned = [operation for operation in operations if operation.operator_ids]
        starts = [operation.planned_start for operation in assigned if operation.planned_start]
        finishes = [operation.planned_finish for operation in assigned if operation.planned_finish]
        result[project] = ProjectTaskPlan(
            tasks=len(project_tasks), assigned=len(assigned), total=len(operations),
            start=min(starts) if starts else None,
            finish=max(finishes) if finishes else None,
        )
    return result


def excluded_indexes(kitset: Kitset | None) -> frozenset[str]:
    """Indexes of the КБ «снятых с заказа» (an open exclusion row of the kitset), upper-cased like `project_kits`."""
    if kitset is None:
        return frozenset()
    return frozenset(item.item_index.strip().upper() for item in kitset.exclusions if item.active)


def project_kits(
    project: str, assemblies: Iterable[str], cards: Iterable[ProjectTechcard], excluded: Collection[str] = (),
) -> list[str]:
    """КБ of a project: the kitset's assemblies, then the КБ of the project's techcards (ladder order of first sight).
    A КБ in `excluded` (снята с заказа) is not a КБ of the project even when a techcard of it is left.

    One set for the production plan, the project screens and a manual stage change — a techcard КБ outside the
    kitset counts everywhere, so the project stage is the same on every screen."""
    canon = normalize_project_number(project)
    indexes = [*assemblies, *(card.item_index for card in cards if normalize_project_number(card.project) == canon)]
    return list(dict.fromkeys(
        item for item in (str(index or "").strip().upper() for index in indexes) if item and item not in excluded
    ))


def kit_stage_facts(
    *,
    cards: Iterable[ProjectTechcard],
    tasks: Iterable[ProductionTask],
    fulfillment: Iterable[FulfillmentRequest],
    goods: Iterable[FinishedGood],
    marks: dict[str, KitMark],
    boxes: Iterable[ProductionBox] = (),
    inspected: Collection[UUID] = (),
    worked: Collection[UUID] = (),
    runs: Mapping[str, int] | None = None,
    box_journal: BoxJournal = BoxJournal(),
) -> tuple[dict[str, set[str]], dict[str, KitMark]]:
    """`kitStageFacts_`: which КБ has an issued techcard and a picked kit (the two markers, owner 29.10), work begun,
    finished production («Готово»), made goods at ОТК («ОТК»), finished goods accepted and packed, gone.

    ``worked`` — ids of tasks that have a work session (any but a cancelled one): someone started work on them.
    «В работе»: a work session or a «взял» of a share on any live task of the КБ — a launched task alone, or an issued
    kit, is no longer work (owner 12.10). «Распланировано» is gone (owner 29.10): placing tasks moves no stage.

    ``boxes`` — production boxes, ``inspected`` — ids of the boxes ОТК inspected: a final-operation box handed in (the
    ОТК queue — no master confirmation since 13.10) or inspected counts its pieces as made. «Готово» — the whole КБ run
    is made (owner 22.10): Σ over the КБ's non-cancelled tasks of the made pieces (a done task — its quantity, a running
    one — its final-operation boxes, at most its quantity) reaches the КБ run (``runs``: kit_stage_key → pieces,
    `launchable.kb_runs`, the run `launch_remainders` launches); a КБ without a known run — every launched piece made.
    A done task of a partly launched run is not «Готово». «ОТК» (owner 29.10: «Готово — это то, что производство
    закончено; ОТК — то, что на проверке») — a made run with ОТК activity: a final-operation box of a live task of the
    КБ in the ОТК queue or inspected. A run made with no such box (tasks set «Выполнено», a site's delivery) stays
    «Готово». «ОТК пройден» (owner 29.10: a stub, set by hand for now) — the inspected final-operation boxes alone
    cover the whole run. Shared by the production plan and the project kitset list (SUPPLYMAP portalKitsetList).
    """
    marks = dict(marks)
    # A changed calculation changes the denominator; historical journal quantities stay untouched.
    for key, mark in marks.items():
        current_run = (runs or {}).get(key)
        if mark.progress is not None:
            marks[key] = replace(mark, progress=replace(mark.progress, run=current_run))
    facts: dict[str, set[str]] = {
        "tc": set(), "tc_project": set(), "kit": set(), "work": set(),
        "made": set(), "qc": set(), "passed": set(), "stock": set(), "packed": set(), "shipped": set(),
    }
    facts["tc_project"].update(MANUAL_TECHCARD_PROJECTS)
    for card in cards:
        if card.status is TechcardStatus.ISSUED:
            key = kit_stage_key(card.project, card.item_index)
            facts["tc"].add(key)
            current = marks.get(key, KitMark())
            if current.review is None or (
                current.review.occurred_at is not None
                and _utc_timestamp(current.review.occurred_at) < _utc_timestamp(card.updated_at)
            ):
                marks[key] = replace(
                    current, review=KitReview("не проверена", "ТК выдана", "генератор", card.updated_at),
                )
    picked = {
        FulfillmentStatus.COMPLETE, FulfillmentStatus.READY, FulfillmentStatus.PARTLY_ISSUED, FulfillmentStatus.ISSUED,
        FulfillmentStatus.RETURNED, FulfillmentStatus.DONE,
    }
    for request in fulfillment:
        # A kit whose remainder was closed («Закрыть остаток») went out short of its КБ: not «набрана» (owner's walk 09.12).
        if request.status in picked and request.remainder_closed is None:
            key = kit_key_from_purpose(request.purpose)
            if key:
                facts["kit"].add(key)
    tasks = tuple(tasks)
    worked = frozenset(worked)
    for task in tasks:
        key = kit_stage_key(task.project, task.item)
        if task.status is not ProductionStatus.CANCELLED and (
            task.id in worked or any(share.started_at is not None for op in task.operations for share in op.shares)
        ):
            facts["work"].add(key)
    boxes, inspected = tuple(boxes), frozenset(inspected)
    # Брак коробки ОТК (`box_journal`, читает `qc.box_journal()`): коробки R / C штук не добавляют, должное по браку —
    # не «сделано» (`final_pieces`).
    made = _made_runs(tasks, boxes, inspected, runs or {}, box_journal)
    facts["made"].update(made)
    facts["qc"].update(made & _at_qc(tasks, boxes, inspected, box_journal))
    facts["passed"].update(made & _inspected_runs(tasks, boxes, inspected, runs or {}, box_journal))
    # Регистр ГП (0111): принято / упаковано / отгружено всего по КБ — счётчики, которые двигает только ход журнала ГП.
    for good in goods:
        key = kit_stage_key(good.project, good.item_index)
        register = good.register
        need = good.ordered or register.accepted_total
        if register.accepted_total > 0 and register.accepted_total >= need:
            facts["stock"].add(key)
        # «Упаковано» - отобрано в отправки (растёт при «Упаковать»), уехавшее тоже было упаковано.
        if register.packed_total > 0 and register.packed_total >= need:
            facts["packed"].add(key)
        # Этап «Отгружено» — по уехавшему, не по отобранному: упакованное ещё на складе (решено агентом 30.09).
        if register.shipped_total > 0 and register.shipped_total >= need:
            facts["shipped"].add(key)
    return facts, marks


def final_pieces(
    live: Mapping[UUID, ProductionTask], boxes: Iterable[ProductionBox], counts: Callable[[ProductionBox], bool], *,
    box_journal: BoxJournal, settled: bool = False,
) -> dict[UUID, Decimal | None]:
    """Штуки коробок последней операции по заданию (только коробки, где ``counts``); None — у коробки нет штук в
    фактах (всё задание). Брак коробки ОТК (`qc_pieces.BoxJournal` — одно правило для всех читателей): коробка R
    («Сдать после доработки») и коробка C («как есть») штук не добавляют НИКОГДА — это те же штуки коробки B, чья
    `quantity` их уже держит. ``settled`` («Готово», «ОТК пройден»): штуки брака коробки, которые ещё должны КБ (ждут
    решения, на доработке, сданы в R и не приняты), не считаются — КБ покрывают принятое, допущенное и списанное."""
    pieces: dict[UUID, Decimal | None] = {}
    for box in boxes:
        task = live.get(box.task_id)
        if task is None or not counts(box) or box.id in box_journal.returned:
            continue
        try:
            final = task.final_operation.id
        except ProductionValidationError:
            continue
        if box.operation_id != final:
            continue
        quantity = getattr(box, "quantity", None)
        if quantity is not None and settled:
            quantity = Decimal(quantity) - box_journal.owed.get(box.id, 0)
        current = pieces.get(task.id, Decimal(0))
        pieces[task.id] = None if quantity is None or current is None else current + Decimal(quantity)
    return pieces


def _covered_runs(
    live: Mapping[UUID, ProductionTask], pieces: Mapping[UUID, Decimal | None], runs: Mapping[str, int], *,
    done_counts: bool, owed: Mapping[UUID, int] | None = None,
) -> set[str]:
    """КБ, у которых Σ штук заданий (не больше тиража задания) дошла до тиража КБ (``runs``; нет — всё запущенное).
    ``done_counts`` — задание «Выполнено» считается сделанным целиком, кроме штук брака коробки ОТК, которые ещё должны
    КБ (``owed``: задание → штук — ждут решения, на доработке, сданы в R): статус задания доработка не меняет, а КБ с ней
    не «Готово» — как и у «Запущено» (`final_pieces(settled=True)`)."""
    launched: dict[str, int] = {}
    covered: dict[str, Decimal] = {}
    for task in live.values():
        key = kit_stage_key(task.project, task.item)
        launched[key] = launched.get(key, 0) + task.quantity
        if done_counts and task.status is ProductionStatus.DONE:
            # Закрытое с недостачей (0263) сделало тираж без неё: КБ с недостачей не «Готово».
            piece = Decimal(task.quantity - getattr(task, "finished_short", 0) - (owed or {}).get(task.id, 0))
        elif task.id in pieces:
            own = pieces[task.id]
            piece = min(Decimal(task.quantity), own if own is not None else Decimal(task.quantity))
        else:
            continue
        covered[key] = covered.get(key, Decimal(0)) + piece
    return {key for key, value in covered.items() if value > 0 and value >= (runs.get(key) or launched[key])}


def _live(tasks: Iterable[ProductionTask]) -> dict[UUID, ProductionTask]:
    return {task.id: task for task in tasks if task.status is not ProductionStatus.CANCELLED}


def _made_runs(
    tasks: tuple[ProductionTask, ...], boxes: Iterable[ProductionBox], inspected: frozenset[UUID], runs: Mapping[str, int],
    box_journal: BoxJournal,
) -> set[str]:
    """КБ, весь тираж которых сделан — этап «Готово» (владелец 12.10: лестница; 22.10: только когда сделан весь
    тираж КБ, а не одно его задание; 29.10: сделанное — «Готово», у ОТК — «ОТК»). Сделано заданием: «Выполнено» — его
    тираж без штук брака коробки, которые ещё должны КБ; «Запущено» — штуки коробок последней операции в очереди ОТК (сдана монтажником) или проверенных ОТК, не
    больше тиража задания (коробка без штук в фактах — всё задание). Отменённые не считаются."""
    live = _live(tasks)
    running = {task_id: task for task_id, task in live.items() if task.status is ProductionStatus.RUNNING}
    boxes = tuple(boxes)
    pieces = final_pieces(running, boxes, lambda box: box.status in TAKEABLE_BOX or box.id in inspected,
                          box_journal=box_journal, settled=True)
    owed: dict[UUID, int] = {}
    for box in boxes:
        if box.id in box_journal.owed:
            owed[box.task_id] = owed.get(box.task_id, 0) + box_journal.owed[box.id]
    return _covered_runs(live, pieces, runs, done_counts=True, owed=owed)


def _at_qc(tasks: tuple[ProductionTask, ...], boxes: Iterable[ProductionBox], inspected: frozenset[UUID],
           box_journal: BoxJournal) -> set[str]:
    """КБ, у которых ОТК уже есть что проверять или он проверил: коробка последней операции живого (не отменённого)
    задания в очереди ОТК (сдана монтажником / подтверждена) или проверенная ОТК."""
    live = _live(tasks)
    pieces = final_pieces(live, boxes, lambda box: box.status in TAKEABLE_BOX or box.id in inspected,
                          box_journal=box_journal)
    return {kit_stage_key(live[task_id].project, live[task_id].item) for task_id in pieces}


def _inspected_runs(
    tasks: tuple[ProductionTask, ...], boxes: Iterable[ProductionBox], inspected: frozenset[UUID], runs: Mapping[str, int],
    box_journal: BoxJournal,
) -> set[str]:
    """КБ, весь тираж которых проверил ОТК — этап «ОТК пройден»: Σ штук проверенных коробок последней операции (не
    больше тиража задания) дошла до тиража КБ. «Выполнено» без проверенных коробок не считается."""
    live = _live(tasks)
    return _covered_runs(live, final_pieces(live, boxes, lambda box: box.id in inspected, box_journal=box_journal,
                                            settled=True), runs, done_counts=False)


def issued_runs(cards: Iterable, kitsets: Iterable[Kitset]) -> dict[str, int]:
    """Тиражи КБ для этапа «Готово» (`kit_stage_facts`): `launchable.kb_runs` по выданным техкартам и наборам."""
    return kb_runs((card for card in cards if card.status is TechcardStatus.ISSUED), kitsets)


def project_deadline(
    journal: ProjectJournal | None, snapshot: PlanProjectSnapshot | None, cards: Iterable,
) -> date | None:
    """Срок проекта (план и «Загрузка»): запись журнала «Срок» → срок реестра проектов → ближайший срок его техкарт."""
    card_deadlines = [card.deadline for card in cards if card.deadline]
    return (
        (journal.deadline if journal is not None else None)
        or (snapshot.deadline if snapshot else None)
        or (min(card_deadlines) if card_deadlines else None)
    )


# Кто пишет дедлайн проекта из ERP партнёра (`partner_projects.PARTNER_WHO`; здесь строкой — тот модуль импортирует этот).
PARTNER_DEADLINE_WHO = "ERP партнёра"


@dataclass(frozen=True)
class DeadlineSource:
    """Откуда срок проекта и что останется, если снять дедлайн журнала (окно «Дедлайн» листа).

    ``source``: journal — поставлен в листе или карточке; partner — записан из ERP партнёра (вернётся со следующей
    версией проекта партнёра); registry — срок реестра проектов; techcard — ближайший срок техкарт; "" — срока нет.
    ``fallback`` / ``fallback_source`` — срок под дедлайном журнала (реестр, затем техкарты)."""

    source: str = ""
    fallback: date | None = None
    fallback_source: str = ""


def deadline_source(journal: ProjectJournal | None, snapshot: PlanProjectSnapshot | None, cards: Iterable) -> DeadlineSource:
    """Тот же порядок, что у `project_deadline`: журнал → реестр → техкарты."""
    card_deadlines = [card.deadline for card in cards if card.deadline]
    if snapshot is not None and snapshot.deadline:
        below, below_source = snapshot.deadline, "registry"
    elif card_deadlines:
        below, below_source = min(card_deadlines), "techcard"
    else:
        below, below_source = None, ""
    if journal is not None and journal.deadline:
        last = next((event for event in journal.events if event.kind == PLAN_KINDS["deadline"]), None)
        source = "partner" if last is not None and last.who == PARTNER_DEADLINE_WHO else "journal"
        return DeadlineSource(source, below, below_source)
    return DeadlineSource(below_source)


def build_production_plan(
    *,
    cards: Iterable[ProjectTechcard],
    tasks: Iterable[ProductionTask],
    fulfillment: Iterable[FulfillmentRequest],
    goods: Iterable[FinishedGood],
    requests: Iterable[Request],
    procurement: Iterable[ProcurementLine],
    projects: Iterable[PlanProjectSnapshot],
    events: Iterable[PlanEvent],
    today: date,
    kitsets: Iterable[Kitset] = (),
    processed: Mapping[UUID, Decimal] | None = None,
    boxes: Iterable[ProductionBox] = (),
    inspected: Collection[UUID] = (),
    worked: Collection[UUID] = (),
    box_journal: BoxJournal = BoxJournal(),
) -> tuple[ProductionPlanRow, ...]:
    cards = tuple(cards)
    tasks = tuple(tasks)
    fulfillment = tuple(fulfillment)
    goods = tuple(goods)
    events = tuple(events)
    kitsets = tuple(kitsets)
    project_snapshots = {normalize_project_number(item.project): item for item in projects}
    journal = summarize_journal(events)
    marks = summarize_kit_marks(events)
    plan_marks = summarize_plan_marks(events)
    processed = processed or {}
    first_day, last_day = calendar_span(today)
    tasks_by_project: dict[str, list[ProductionTask]] = {}
    for task in tasks:
        tasks_by_project.setdefault(normalize_project_number(task.project), []).append(task)
    supply = _safe("supply", lambda: _supply(requests, procurement))
    task_plan = _safe("tasks", lambda: _task_plan(tasks))

    cards_by_project: dict[str, list[ProjectTechcard]] = {}
    for card in cards:
        cards_by_project.setdefault(normalize_project_number(card.project), []).append(card)

    facts, marks = kit_stage_facts(
        cards=cards, tasks=tasks, fulfillment=fulfillment, goods=goods, marks=marks,
        boxes=boxes, inspected=inspected, worked=worked, runs=issued_runs(cards, kitsets), box_journal=box_journal,
    )

    # КБ проекта — из карточки набора (tcKitsetSyncErp_ → «Позиции проектов») и из карточек техкарт (`project_kits`).
    kit_indexes: dict[str, list[str]] = {}
    excluded: dict[str, frozenset[str]] = {}
    for kitset in kitsets:
        canon = normalize_project_number(kitset.project)
        kit_indexes.setdefault(canon, []).extend(assembly.index for assembly in kitset.live_assemblies)
        excluded[canon] = excluded.get(canon, frozenset()) | excluded_indexes(kitset)

    rows = []
    # Набор проектов — `plan_projects`, тот же у «Загрузки в нормочасах».
    for project in sorted(plan_projects(project_snapshots.values(), kitsets, cards, journal)):
        project_cards = cards_by_project.get(project, [])
        item_indexes = project_kits(project, kit_indexes.get(project, []), project_cards, excluded.get(project, ()))
        snapshot = project_snapshots.get(project)
        project_journal = journal.get(project, ProjectJournal(None, None, ()))
        deadline = project_deadline(project_journal, snapshot, project_cards)
        deadline_from = deadline_source(project_journal, snapshot, project_cards)
        project_goods = [good for good in goods if normalize_project_number(good.project) == project]
        customer = (snapshot.customer if snapshot else "") or next(
            (good.customer for good in project_goods if good.customer), "",
        )
        opened_on = (
            snapshot.opened_on if snapshot else min(card.created_at.date() for card in project_cards)
        )
        terminal = project_terminal(snapshot, project_journal)
        stage = project_stage(
            project,
            item_indexes,
            facts,
            terminal,
            marks,
        )
        project_tasks = tasks_by_project.get(project, [])
        project_marks = plan_marks.get(project, {})
        project_plan = task_plan.get(project)
        is_terminal = plan_project_closed(snapshot, project_journal)
        markers = project_markers(stage, project_marks)
        # Один расчёт комплектующих на строку: им живут и ячейки листа, и поле `kit_supply` строки.
        kit = kit_supply(picked=markers.kit_picked, stage=stage, supply=supply.get(project), today=today)
        cells = _safe("sheet", lambda: sheet_cells(
            stage=stage,
            blocker=project_journal.blocker.type if project_journal.blocker else "",
            supply=supply.get(project),
            assigned=project_plan.assigned if project_plan else 0,
            ready=ready_percent(stage.status, project_tasks, processed),
            marks=project_marks,
            kit=kit,
        ))
        rows.append(ProductionPlanRow(
            project=project, customer=customer, opened_on=opened_on,
            deadline=deadline, days_left=days_left(deadline, today), deadline_from=deadline_from,
            stage=stage, supply=supply.get(project), plan=project_plan,
            journal=project_journal,
            terminal=is_terminal,
            sheet=cells,
            group=sheet_group(
                stage.status, project_journal.blocker.type if project_journal.blocker else "", is_terminal,
            ),
            calendar=_safe(
                "calendar", lambda: sheet_calendar(
                    project_tasks, project_marks, first_day, last_day, processed=processed, today=today,
                ),
                SheetCalendar(),
            ),
            markers=markers,
            kit=kit,
            # Карточка проекта есть и ссылка её откроет — и когда все её КБ в архиве (снятые с заказа): ключ — сам набор.
            has_card=project in kit_indexes,
        ))
    return tuple(sorted(rows, key=lambda row: (
        row.journal.blocker is None,
        row.deadline is None,
        row.deadline or date.max,
        row.project,
    )))
