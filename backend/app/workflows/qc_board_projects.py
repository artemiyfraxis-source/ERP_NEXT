"""Проекты доски ОТК (владелец 07.12.2026): `projects`, `today` и `batch_history` к ответу `GET /qc/board`.

Проект — все задания (КБ) одного проекта плана, в том числе ещё не сданные в ОТК (их изделия — «не сдано»). Чистые
функции свёртки (`kb_row`, `project_row`, `today_counts`, `history_rows`, `sort_projects`) не знают про базу;
`board_projects` читает то, чего ещё нет у доски (остальные задания проектов, приёмки коробок, заказчик и срок плана),
остальное берёт у самой доски. Подробности по изделию (КСВН, образец, контролёр) в доску не входят — карточка КБ грузит
их через `GET /qc/tasks/{id}`.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from app.modules.production.api import shipped_task_ids
from app.modules.production.baseline import MOSCOW, moment
from app.modules.production.domain import ProductionStatus
from sqlalchemy import select

from app.modules.production.infrastructure import BoxInspectionRecord, ProductionQcDecisionRow
from app.modules.production.qc_items import QcReview, ReviewState, final_boxes, task_queue
from app.modules.production.traceability import DefectDisposition, DefectStatus
from app.shared.project_number import normalize_project_number
from app.workflows.coax_passport_archive import otk_accepted_status

COUNT_KEYS = ("items", "idle", "waiting", "rework", "rejected", "accepted", "scrapped")
_CHUNK = 500


def empty_counts() -> dict[str, int]:
    return {key: 0 for key in COUNT_KEYS}


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _latest(values: Iterable[datetime | None]) -> datetime | None:
    present = [value for value in values if value is not None]
    return max(present, key=moment) if present else None


# --- Состояния --------------------------------------------------------------------------------------------------------


def serial_state(serial, review: QcReview | None, queued: bool, item_state: Callable[[Any, QcReview | None], str]) -> str:
    """waiting | rework | rejected | accepted | scrapped | idle одного изделия КБ: решено ОТК — по решению; принято
    коробкой (статус «Принято ОТК» / «Сдано на ГП») — годно; в очереди ОТК или с попыткой — как на доске (ждёт и
    проверяется — вместе); иначе — ещё не сдано. `item_state` — `qc_items_api.item_state` (одно правило с доской)."""
    if review is not None and review.final:
        return item_state(serial, review)
    if otk_accepted_status(serial.status.value, serial.current_box_id is not None):
        return "accepted"
    if queued or review is not None:
        state = item_state(serial, review)
        return "waiting" if state == "open" else state
    return "idle"


def counts_from_states(states: Sequence[str], quantity: int) -> dict[str, int]:
    """Счётчики КБ по изделиям; изделий без номера (ещё не выданы) меньше тиража — недостающие считаются «не сдано»."""
    counts = empty_counts()
    for state in states:
        counts[state] += 1
    counts["items"] = max(int(quantity), len(states))
    counts["idle"] += counts["items"] - len(states)
    return counts


def counts_for_batch(quantity: int, waiting: int, accepted: int, scrapped: int, rejected: int, rework: int = 0) -> dict[str, int]:
    """КБ партией: коробки ждут приёмки (штуки), приняты, брак ждёт решения, брак списан, брак на доработке."""
    counts = empty_counts()
    counts.update(waiting=waiting, accepted=accepted, scrapped=scrapped, rejected=rejected, rework=rework)
    counts["items"] = max(int(quantity), waiting + accepted + scrapped + rejected + rework)
    counts["idle"] = counts["items"] - waiting - accepted - scrapped - rejected - rework
    return counts


def batch_rejects(rejected: int, pending: int, decided: Mapping[DefectDisposition, int]) -> tuple[int, int, int]:
    """Решённый брак коробок по решению (обход 21.12, Q2): (списано, на доработке, принято как есть). «Доработка» — не
    списание; решённый брак без прочитанного решения — списан (как было до разбора)."""
    rework = decided.get(DefectDisposition.REWORK, 0)
    as_is = decided.get(DefectDisposition.USE_AS_IS, 0)
    return max(0, rejected - pending - rework - as_is), rework, as_is


def rework_out(rework: int, pieces: int, quantity: int) -> int:
    """Штуки брака коробок на доработке, ещё не сданные снова. Брак коробки с новой сдачей не связан, поэтому вернувшимися
    считаются штуки, сданные в ОТК сверх тиража (`pieces` — принято + брак + ждёт приёмки)."""
    return max(0, rework - max(0, pieces - int(quantity)))


def add_shop(counts: dict[str, int], shop: int) -> dict[str, int]:
    """Брак цеха, ждущий решения (Q11), — в «Брак» КБ: эти штуки не сданы в ОТК, поэтому берутся из «не сдано»."""
    if shop > 0:
        taken = min(shop, counts["idle"])
        counts["rejected"] += shop
        counts["idle"] -= taken
        counts["items"] += shop - taken
    return counts


def is_done(counts: Mapping[str, int]) -> bool:
    return counts["items"] > 0 and counts["accepted"] + counts["scrapped"] == counts["items"]


def has_work(counts: Mapping[str, int]) -> bool:
    return bool(counts["waiting"] or counts["rework"] or counts["rejected"])


def add_counts(total: dict[str, int], part: Mapping[str, int]) -> dict[str, int]:
    for key in COUNT_KEYS:
        total[key] += part[key]
    return total


# --- КБ и проект ------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class KbFacts:
    """Всё, что нужно строке КБ; считается загрузчиком, чистая свёртка ничего не читает."""
    task: Any
    counts: dict[str, int]
    control: str = ""
    escalated: bool = False
    vswr_mode: str = "none"
    vswr_norm: float | None = None
    batch: bool = False
    handed_at: datetime | None = None
    last_accepted_at: datetime | None = None
    shop: int = 0


def kb_label(item: str) -> str:
    """«КБ4» — последний сегмент `task.item` («831К.КБ4»)."""
    return str(item or "").strip().rsplit(".", 1)[-1]


def kb_row(facts: KbFacts) -> dict[str, Any]:
    task = facts.task
    return {"task_id": str(task.id), "task_number": task.number, "kb": kb_label(task.item), "item": task.item,
            "name": task.name, "quantity": task.quantity, "handed_at": _iso(facts.handed_at), "control": facts.control,
            "escalated": facts.escalated, "vswr_mode": facts.vswr_mode,
            "vswr_norm": facts.vswr_norm if facts.vswr_mode != "none" else None, "batch": facts.batch,
            "counts": dict(facts.counts), "shop": facts.shop, "last_accepted_at": _iso(facts.last_accepted_at),
            "done": is_done(facts.counts)}


def _natural(text: str) -> list[Any]:
    return [int(part) if part.isdigit() else part.casefold() for part in re.split(r"(\d+)", text)]


def sort_kbs(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Сначала КБ с работой для ОТК, потом ещё не сданные, готовые — в конце; внутри — по номеру КБ."""
    def key(row: dict[str, Any]):
        rank = 2 if row["done"] else (0 if has_work(row["counts"]) else 1)
        return rank, _natural(row["kb"]), row["task_number"]
    return sorted(rows, key=key)


def project_row(project: str, customer: str, deadline, kbs: list[dict[str, Any]]) -> dict[str, Any]:
    counts = empty_counts()
    for row in kbs:
        add_counts(counts, row["counts"])
    handed = _latest(datetime.fromisoformat(row["handed_at"]) for row in kbs if row["handed_at"])
    return {"project": project, "key": normalize_project_number(project), "customer": customer, "deadline": deadline.isoformat() if deadline else None,
            "last_handed_at": _iso(handed), "active": has_work(counts), "counts": counts,
            "shop": sum(row.get("shop", 0) for row in kbs), "kbs": sort_kbs(kbs)}


def sort_projects(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Активные первыми, затем срок (без срока — в конец), затем код проекта."""
    return sorted(rows, key=lambda row: (not row["active"], row["deadline"] is None, row["deadline"] or "",
                                         _natural(row["project"])))


def project_deadline(snapshot_deadline, tasks: Iterable[Any]):
    """Срок проекта: из снимка плана, иначе самый ранний срок заданий проекта."""
    if snapshot_deadline is not None:
        return snapshot_deadline
    return min((task.deadline for task in tasks if task.deadline is not None), default=None)


def keep_project(row: dict[str, Any], since: datetime) -> bool:
    """В доске: есть работа для ОТК или КБ принят за последние дни."""
    return row["active"] or any(kb["last_accepted_at"] and moment(datetime.fromisoformat(kb["last_accepted_at"])) >= moment(since)
                                for kb in row["kbs"])


# --- Сегодня и история партий -----------------------------------------------------------------------------------------


def today_counts(now: datetime, reviews: Iterable[QcReview], inspections: Iterable[BoxInspectionRecord]) -> dict[str, int]:
    """Решения ОТК за сегодняшнее число цеха (Москва): решённые попытки изделий и приёмки коробок (штуки);
    «брак» — отрицательные исходы (брак изделия, брак в коробке)."""
    local = now.astimezone(MOSCOW)
    start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)
    checked = rejected = 0
    for review in reviews:
        if review.state is ReviewState.OPEN or review.decided_at is None or not start <= moment(review.decided_at) < end:
            continue
        checked += 1
        rejected += review.state is ReviewState.REJECTED
    for item in inspections:
        if start <= moment(item.inspected_at) < end:
            checked += item.accepted + item.rejected
            rejected += item.rejected
    return {"checked": checked, "rejected": rejected}


def history_rows(inspections: Iterable[BoxInspectionRecord]) -> list[dict[str, Any]]:
    """Приёмки коробок партией, свежие первыми."""
    ordered = sorted(inspections, key=lambda item: (moment(item.inspected_at), str(item.id)), reverse=True)
    return [{"task_id": str(item.task_id), "box": item.box, "quantity": item.accepted + item.rejected,
             "accepted": item.accepted, "rejected": item.rejected, "inspector": item.inspector,
             "inspected_at": item.inspected_at.isoformat(),
             "handed_at": _iso(item.handed_at)} for item in ordered]


# --- Загрузка ---------------------------------------------------------------------------------------------------------


@dataclass
class _Loaded:
    tasks: dict[UUID, Any] = field(default_factory=dict)
    per_task: dict[UUID, tuple] = field(default_factory=dict)
    shipped: set[UUID] = field(default_factory=set)
    customers: dict[str, str] = field(default_factory=dict)
    deadlines: dict[str, Any] = field(default_factory=dict)
    inspections: list[BoxInspectionRecord] = field(default_factory=list)
    recent: list[BoxInspectionRecord] = field(default_factory=list)
    members: dict[str, list[UUID]] = field(default_factory=dict)
    shop: dict[UUID, int] = field(default_factory=dict)
    dispositions: dict[UUID, DefectDisposition] = field(default_factory=dict)


@dataclass(frozen=True)
class BoardRules:
    """Правила доски, которые считает `qc_items_api` (проекты не импортируют его обратно): `etk_of(task)` — (документ ЭТК,
    `OtkState`) с памятью доски, `item_state`/`items_mode`/`vswr_progress`/`control_text` — те же функции, что у групп."""
    etk_of: Callable[[Any], tuple[Mapping[str, Any], Any]]
    item_state: Callable[[Any, QcReview | None], str]
    items_mode: Callable[..., bool]
    vswr_progress: Callable[..., dict | None]
    control_text: Callable[[Mapping[str, Any]], str]


def board_projects(factory, now: datetime, since: datetime, *, tasks: Mapping[UUID, Any],
                   per_task: Mapping[UUID, tuple], boxes: Sequence[Any], shipped: set[UUID],
                   board_reviews: Sequence[QcReview], pending_rejected: Mapping[UUID, int],
                   rules: BoardRules) -> dict[str, Any]:
    """`projects`, `today`, `batch_history` доски. `tasks`/`per_task`/`shipped` — уже прочитанное доской (без повторных
    запросов); недостающее дочитывается одним проходом: приёмки коробок (2 запроса), остальные задания проектов
    (1 запрос на проект), изделия и попытки только заданий, которых не было на доске, заказчик и срок плана (1 запрос).
    Проекты отбираются до свёртки: в доске остаются проекты, где есть задание доски или приёмка коробки за окно `since`;
    сестёр читаем только им (`keep_project` потом убирает из них те, где ОТК нечего делать)."""
    loaded = _Loaded(tasks=dict(tasks), per_task=dict(per_task), shipped=set(shipped))
    with factory() as uow:
        loaded.recent = uow.qc.box_inspections(since=since)
        # Брак цеха, ждущий решения: его КБ и проект остаются на доске, пока решения нет (Q11).
        for defect in uow.defects.list():
            if defect.status is DefectStatus.PENDING and not defect.replaced_by_output_id:
                loaded.shop[defect.task_id] = loaded.shop.get(defect.task_id, 0) + int(defect.quantity)
        missing = ({item.task_id for item in loaded.recent} | set(loaded.shop)) - set(loaded.tasks)
        loaded.tasks.update(uow.production.get_many(list(missing)))
        seed = set(loaded.tasks)
        wanted = {normalize_project_number(task.project) for task in loaded.tasks.values()}
        for key in sorted(key for key in wanted if key):
            for task in uow.production.for_project(key):
                loaded.tasks.setdefault(task.id, task)
        for task_id, task in loaded.tasks.items():
            key = normalize_project_number(task.project)
            if task.status is not ProductionStatus.CANCELLED and key in wanted and (key or task_id in seed):
                loaded.members.setdefault(key, []).append(task_id)
        used = [i for ids in loaded.members.values() for i in ids]
        new = [i for i in used if i not in loaded.per_task]
        loaded.shipped |= shipped_task_ids(uow, [loaded.tasks[i] for i in new])
        for task_id in new:
            task = loaded.tasks[task_id]
            serials = list(uow.serials.list_for_task(task_id))
            loaded.per_task[task_id] = (final_boxes([box for box in boxes if box.task_id == task_id], task), serials,
                                        list(uow.qc_reviews.for_task(task_id)), {})
        for start in range(0, len(used), _CHUNK):
            loaded.inspections += uow.qc.box_inspections(task_ids=used[start:start + _CHUNK])
        rejected_ids = [item.id for item in loaded.inspections if item.rejected > 0]
        for start in range(0, len(rejected_ids), _CHUNK):
            loaded.dispositions.update((inspection_id, DefectDisposition(value)) for inspection_id, value in uow.session.execute(
                select(ProductionQcDecisionRow.inspection_id, ProductionQcDecisionRow.disposition).where(
                    ProductionQcDecisionRow.inspection_id.in_(rejected_ids[start:start + _CHUNK]))))
        for item in uow.plan_projects.list():
            key = normalize_project_number(item.project)
            loaded.customers[key] = str(item.customer or "").strip()
            loaded.deadlines[key] = item.deadline

    inspections_by_task: dict[UUID, list[BoxInspectionRecord]] = defaultdict(list)
    for item in loaded.inspections:
        inspections_by_task[item.task_id].append(item)
    rows = []
    for key, ids in loaded.members.items():
        kbs = []
        for task_id in ids:
            task = loaded.tasks[task_id]
            task_boxes, serials, reviews, _verdicts = loaded.per_task[task_id]
            document, otk = rules.etk_of(task)
            progress = rules.vswr_progress(document, serials, {}, otk)
            batch = not rules.items_mode(document, serials, bool(reviews))
            handed = _latest(box.closed_at or box.created_at for box in task_boxes)
            if batch:
                done = inspections_by_task.get(task_id, [])
                accepted = sum(item.accepted for item in done)
                rejected = sum(item.rejected for item in done)
                pending = min(pending_rejected.get(task_id, 0), rejected)
                decided: dict[DefectDisposition, int] = defaultdict(int)
                for item in done:
                    if item.rejected and item.id in loaded.dispositions:
                        decided[loaded.dispositions[item.id]] += item.rejected
                scrapped, rework, as_is = batch_rejects(rejected, pending, decided)
                waiting = 0 if task_id in loaded.shipped else sum(int(box.available) for box in task_boxes)
                rework = rework_out(rework, accepted + rejected + waiting, task.quantity)
                counts = counts_for_batch(task.quantity, waiting, accepted + as_is, scrapped, pending, rework)
                if task_id in loaded.shipped:  # склад отгрузил КБ мимо ОТК: нереализованные штуки приняты, не «не сдано»
                    counts["accepted"] += counts["idle"]
                    counts["idle"] = 0
                last = _latest(item.inspected_at for item in done if item.accepted)
                handed = handed or _latest(item.inspected_at for item in done)
            else:
                queue = task_queue(task_boxes, serials, reviews)
                queued = {serial.id for serial in (*queue.reviewed, *queue.waiting)} if task_id not in loaded.shipped else set()
                states = []
                for serial in sorted(serials, key=lambda item: item.position):
                    state = serial_state(serial, queue.latest.get(serial.id), serial.id in queued, rules.item_state)
                    if state == "idle" and task_id in loaded.shipped:
                        state = "accepted"  # склад отгрузил КБ мимо ОТК (`shipped_task_ids`): ждать проверки нечего
                    states.append(state)
                counts = counts_from_states(states, task.quantity)
                finals = [r for r in queue.latest.values() if r.final and r.accepted_outcome]
                last = _latest(r.disposed_at or r.decided_at for r in finals)
                handed = handed or _latest(r.opened_at for r in reviews)
            shop = loaded.shop.get(task_id, 0)
            add_shop(counts, shop)
            kbs.append(kb_row(KbFacts(
                task=task, counts=counts, control=" · ".join(p for p in (rules.control_text(document), otk.board_text) if p),
                escalated=otk.escalated, vswr_mode=(progress or {}).get("mode") or "none",
                vswr_norm=(progress or {}).get("norm_vswr_max"), batch=batch, handed_at=handed, last_accepted_at=last,
                shop=shop)))
        first = loaded.tasks[ids[0]] if ids else None
        if first is None:
            continue
        deadline = project_deadline(loaded.deadlines.get(key), (loaded.tasks[i] for i in ids))
        rows.append(project_row(str(first.project or "").strip() if key else "", loaded.customers.get(key, ""), deadline, kbs))
    projects = sort_projects([row for row in rows if keep_project(row, since)])
    return {"projects": projects, "today": today_counts(now, board_reviews, loaded.recent),
            "batch_history": history_rows(loaded.recent)}
