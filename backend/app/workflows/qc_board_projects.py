"""Проекты доски ОТК (владелец 07.12.2026): `projects`, `today` и `batch_history` к ответу `GET /qc/board`.

Проект — все задания (КБ) одного проекта плана, в том числе ещё не сданные в ОТК (их изделия — «не сдано»; у отгруженной
КБ изделия без решения ОТК — «без ОТК», `without_qc`: «принято» — только приёмка ОТК). Чистые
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
from types import MappingProxyType
from typing import Any
from uuid import UUID

from app.modules.production.api import shipped_task_ids
from app.modules.production.baseline import moment
from app.modules.production.domain import ProductionStatus
from app.modules.production.infrastructure import BoxInspectionRecord
from app.modules.production.qc_pieces import BoxRejectCounts, box_reject_counts
from app.modules.production.qc_items import QcReview, ReviewState, final_boxes, outcome_at, task_queue
from app.modules.production.traceability import SerialStatus
from app.shared.clock import shop_day, shop_midnight
from app.shared.project_number import normalize_project_number
from app.workflows.coax_passport_archive import otk_accepted_status

COUNT_KEYS = ("items", "idle", "waiting", "rework", "rejected", "accepted", "scrapped", "without_qc")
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


def counts_for_batch(quantity: int, waiting: int, accepted: int, scrapped: int, rejected: int,
                     rework: int = 0) -> dict[str, int]:
    """КБ партией: коробки ждут приёмки (штуки), приняты, брак ждёт решения, брак выбыл (списан), брак на доработке
    (решение «Доработка» — не выбыл: КБ с ним не готов)."""
    counts = empty_counts()
    counts.update(waiting=waiting, accepted=accepted, scrapped=scrapped, rejected=rejected, rework=rework)
    counts["items"] = max(int(quantity), waiting + accepted + scrapped + rejected + rework)
    counts["idle"] = counts["items"] - waiting - accepted - scrapped - rejected - rework
    return counts


def shipped_without_qc(counts: dict[str, int]) -> dict[str, int]:
    """Задание уехало с завода (`shipped_task_ids`; владелец 18.11: в очереди ОТК оно не висит): изделия, по которым решения
    ОТК не было, — «без ОТК» (как в реестре), а не «не сдано» и не «принято»."""
    counts["without_qc"] += counts["idle"]
    counts["idle"] = 0
    return counts


# Состояние изделия брака коробки (`qc_pieces.piece_state`) → счётчик КБ по изделиям. «Сдано после доработки» (шаг T2)
# лежит в коробке R и ждёт ОТК; у КБ партией его считает сама коробка R (`waiting`), этот словарь там не нужен.
PIECE_COUNT_KEY = {"pending": "rejected", "rework": "rework", "rechecking": "waiting", "use_as_is": "scrapped",
                   "scrapped": "scrapped", "conceded": "accepted"}


def is_done(counts: Mapping[str, int]) -> bool:
    """У КБ не осталось дел для ОТК: каждое изделие принято, списано или отгружено без решения (`without_qc`)."""
    return counts["items"] > 0 and counts["accepted"] + counts["scrapped"] + counts["without_qc"] == counts["items"]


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
    shop: int = 0   # брак цеха, ждущий решения, штук — отдельно от счётчиков КБ (Q11)
    boxes_closed: int = 0   # принятых коробок КБ: меняется с каждым закрытием, и фоновым (дату приёмки оно не двигает)
    to_measure: int = 0   # из ждущих ОТК — без годного замера КСВН, которого требует ЭТК («Ждёт замера», «Ждёт подтверждения замера»)


def kb_label(item: str) -> str:
    """«КБ4» — последний сегмент `task.item` («831К.КБ4»)."""
    return str(item or "").strip().rsplit(".", 1)[-1]


def kb_row(facts: KbFacts) -> dict[str, Any]:
    task = facts.task
    return {"task_id": str(task.id), "task_number": task.number, "kb": kb_label(task.item), "item": task.item,
            "name": task.name, "quantity": task.quantity, "handed_at": _iso(facts.handed_at), "control": facts.control,
            "escalated": facts.escalated, "vswr_mode": facts.vswr_mode,
            "vswr_norm": facts.vswr_norm if facts.vswr_mode != "none" else None, "batch": facts.batch,
            "counts": dict(facts.counts), "shop": facts.shop, "to_measure": facts.to_measure, "last_accepted_at": _iso(facts.last_accepted_at),
            "boxes_closed": facts.boxes_closed,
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
    # Брак цеха, ждущий решения (Q11): отдельной строкой, в штуки КБ не входит (его единицы — штуки операции, не КБ),
    # но проект с ним остаётся в «Проектах в ОТК», пока решения нет.
    shop = sum(row.get("shop", 0) for row in kbs)
    return {"project": project, "key": normalize_project_number(project), "customer": customer, "deadline": deadline.isoformat() if deadline else None,
            "last_handed_at": _iso(handed), "active": has_work(counts) or shop > 0, "counts": counts,
            "shop": shop, "to_measure": sum(row.get("to_measure", 0) for row in kbs), "kbs": sort_kbs(kbs)}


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


def decision_at(item: BoxInspectionRecord) -> datetime:
    """Когда ОТК решил о коробке: принятая числом — в приёмку, изделия по номерам — последним решением по ним (закрыть её могли
    позже: сдача, поздний замер, проверка воркера)."""
    return item.decided_at or item.inspected_at


def today_counts(now: datetime, reviews: Iterable[QcReview], inspections: Iterable[BoxInspectionRecord]) -> dict[str, int]:
    """Что контролёр решил за сегодняшнее число цеха (по времени цеха): изделие — один раз, по дате своего решения (решили
    дважды — тоже один); коробка, принятая числом, — её штуки. Закрытие коробки с изделиями, решёнными по номерам, не решение
    и ничего не прибавляет. «Брак» — изделия, которым сегодня поставили «Брак», каждое один раз, хоть его в тот же день переделали и
    приняли, и брак в коробке, принятой числом; «На доработку» — не брак. Решение мастера по вчерашнему браку — не проверка."""
    today = shop_day(now)
    start, end = shop_midnight(today), shop_midnight(today + timedelta(days=1))
    checked: set[UUID] = set()
    bad: set[UUID] = set()
    for review in reviews:
        if review.state is ReviewState.OPEN or review.decided_at is None or not start <= moment(review.decided_at) < end:
            continue
        checked.add(review.serial_id)
        if review.state is ReviewState.REJECTED:
            bad.add(review.serial_id)
    boxes = [item for item in inspections if item.decided_at is None and start <= moment(item.inspected_at) < end]
    return {"checked": len(checked) + sum(item.accepted + item.rejected for item in boxes),
            "rejected": len(bad) + sum(item.rejected for item in boxes)}


def history_rows(inspections: Iterable[BoxInspectionRecord]) -> list[dict[str, Any]]:
    """Приёмки коробок, свежие первыми; у решённых по изделиям дата — последнего решения, а не закрытия (`decision_at`)."""
    ordered = sorted(inspections, key=lambda item: (moment(decision_at(item)), str(item.id)), reverse=True)
    return [{"task_id": str(item.task_id), "box": item.box, "quantity": item.accepted + item.rejected,
             "accepted": item.accepted, "rejected": item.rejected, "inspector": item.inspector,
             "inspected_at": decision_at(item).isoformat(),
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
    rejects: dict[UUID, BoxRejectCounts] = field(default_factory=dict)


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
                   per_task: Mapping[UUID, tuple], boxes: Sequence[Any], shipped: set[UUID], coverage: dict,
                   board_reviews: Sequence[QcReview], rules: BoardRules,
                   to_measure: Mapping[UUID, int] = MappingProxyType({})) -> dict[str, Any]:
    """`projects`, `today`, `batch_history` доски. `tasks`/`per_task`/`shipped` — уже прочитанное доской (без повторных
    запросов); недостающее дочитывается одним проходом: приёмки коробок (2 запроса), остальные задания проектов
    (1 запрос на проект), изделия и попытки только заданий, которых не было на доске, заказчик и срок плана (1 запрос),
    брак коробок поштучно (`qc_pieces.box_reject_counts`, 1 запрос на 500 заданий) и задания с должным по нему (1 запрос).
    Проекты отбираются до свёртки: в доске остаются проекты, где есть задание доски, приёмка коробки за окно `since` или
    брак коробки, ждущий решения или на доработке;
    сестёр читаем только им (`keep_project` потом убирает из них те, где ОТК нечего делать)."""
    loaded = _Loaded(tasks=dict(tasks), per_task=dict(per_task), shipped=set(shipped))
    with factory() as uow:
        loaded.recent = [item for item in uow.qc.box_inspections(since=since) if moment(decision_at(item)) >= moment(since)]
        # Брак цеха, ждущий решения: проект остаётся на доске, пока решения нет (Q11).
        loaded.shop = dict(uow.defects.pending_by_task())
        # Брак коробки, по которому ОТК ещё должен (ждёт решения или на доработке, 0269): проект на доске, пока штуки
        # не вернулись и не списаны, — и после окна `since` (одним запросом).
        owed = uow.qc.owed_task_ids()
        missing = ({item.task_id for item in loaded.recent} | set(loaded.shop) | owed) - set(loaded.tasks)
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
        loaded.shipped |= shipped_task_ids(uow, [loaded.tasks[i] for i in new], coverage)
        for task_id in new:
            task = loaded.tasks[task_id]
            serials = list(uow.serials.list_for_task(task_id))
            loaded.per_task[task_id] = (final_boxes([box for box in boxes if box.task_id == task_id], task), serials,
                                        list(uow.qc_reviews.for_task(task_id)), {})
        for start in range(0, len(used), _CHUNK):
            loaded.inspections += uow.qc.box_inspections(task_ids=used[start:start + _CHUNK])
        loaded.rejects = box_reject_counts(uow, used)
        for item in uow.plan_projects.list():
            key = normalize_project_number(item.project)
            loaded.customers[key] = str(item.customer or "").strip()
            loaded.deadlines[key] = item.deadline

    inspections_by_task: dict[UUID, list[BoxInspectionRecord]] = defaultdict(list)
    for item in loaded.inspections:
        inspections_by_task[item.task_id].append(item)
    boxes_by_task: dict[UUID, list[Any]] = defaultdict(list)
    for box in boxes:
        boxes_by_task[box.task_id].append(box)
    rows = []
    for key, ids in loaded.members.items():
        kbs = []
        for task_id in ids:
            task = loaded.tasks[task_id]
            task_boxes, serials, reviews, _verdicts = loaded.per_task[task_id]
            document, otk = rules.etk_of(task)
            progress = rules.vswr_progress(document, serials, {}, otk)
            batch = not rules.items_mode(document, serials, bool(reviews))
            # Все коробки в очереди ОТК, и коробка R: у КБ по изделиям `task_boxes` — места изделий, без неё.
            handed = _latest(box.closed_at or box.created_at for box in final_boxes(boxes_by_task[task_id], task))
            rejects = loaded.rejects.get(task_id) or BoxRejectCounts()
            if batch:
                done = inspections_by_task.get(task_id, [])
                accepted = sum(item.accepted for item in done)
                # КБ, отгруженный мимо ОТК: коробки уже не ждут, а штуки коробки R ждут — решения по ним ещё нет.
                waiting = (rejects.rechecking if task_id in loaded.shipped
                           else sum(int(box.available) for box in task_boxes))
                # Брак коробок — по журналу (0269): ждёт решения, на доработке (КБ не готов), выбыл.
                counts = counts_for_batch(task.quantity, waiting, accepted, rejects.written_off, rejects.pending,
                                          rework=rejects.rework)
                last = _latest(decision_at(item) for item in done if item.accepted)
                handed = handed or _latest(decision_at(item) for item in done)
            else:
                queue = task_queue(task_boxes, serials, reviews)
                queued = {serial.id for serial in (*queue.reviewed, *queue.waiting)} if task_id not in loaded.shipped else set()
                states = []
                for serial in sorted(serials, key=lambda item: item.position):
                    # Брак коробки (0269) — по журналу: у изделия, забракованного коробкой, решения по изделию нет.
                    state = PIECE_COUNT_KEY.get(rejects.states.get(serial.id, "")) or serial_state(
                        serial, queue.latest.get(serial.id), serial.id in queued, rules.item_state)
                    if (state == "idle" and task_id in loaded.shipped and serial.status is SerialStatus.DEFECT
                            and serial.id not in queue.latest):
                        state = "rejected"  # брак коробкой без строки журнала: в списке КБ он «брак», а не «без ОТК»
                    states.append(state)
                counts = counts_from_states(states, task.quantity)
                finals = [r for r in queue.latest.values() if r.final and r.accepted_outcome]
                # И приёмка коробкой (коробка R брака, принятая числом): у её штук попыток ОТК нет, а КБ принят недавно. Закрытие
                # коробки с изделиями, решёнными по номерам, даты не двигает: их решения — выше.
                last = _latest([*(outcome_at(r) for r in finals),
                                *(item.inspected_at for item in inspections_by_task.get(task_id, []) if item.accepted and item.decided_at is None)])
                handed = handed or _latest(r.opened_at for r in reviews)
            if task_id in loaded.shipped:  # и изделия без заводского номера: их тоже отгрузили
                shipped_without_qc(counts)
            shop = loaded.shop.get(task_id, 0)
            kbs.append(kb_row(KbFacts(
                task=task, counts=counts, control=" · ".join(p for p in (rules.control_text(document), otk.board_text) if p),
                escalated=otk.escalated, vswr_mode=(progress or {}).get("mode") or "none",
                vswr_norm=(progress or {}).get("norm_vswr_max"), batch=batch, handed_at=handed, last_accepted_at=last,
                shop=shop, to_measure=to_measure.get(task_id, 0), boxes_closed=len(inspections_by_task.get(task_id, [])))))
        first = loaded.tasks[ids[0]] if ids else None
        if first is None:
            continue
        deadline = project_deadline(loaded.deadlines.get(key), (loaded.tasks[i] for i in ids))
        rows.append(project_row(str(first.project or "").strip() if key else "", loaded.customers.get(key, ""), deadline, kbs))
    projects = sort_projects([row for row in rows if keep_project(row, since)])
    return {"projects": projects, "today": today_counts(now, board_reviews, loaded.recent),
            "batch_history": history_rows(loaded.recent)}
