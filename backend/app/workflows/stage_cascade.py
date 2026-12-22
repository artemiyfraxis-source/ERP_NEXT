"""A manual forward stage move closes the work it skips (owner 12.10.2026: «почему всё остаётся как есть, если логика
ручного как раз в том, чтобы скипнуть всё»).

Relative to the stage a КБ is moved to:

* to «В работе» — nothing kit-related closes: the kit requests and the КБ's techcard reserves stay (owner 17.11.2026:
  the kit is what the work is done with — launching 20 of 300 pcs must not cancel it; until then the 12.10 rule
  cancelled them here and lost the storekeeper's picking, see `fulfillment_reopen`);
* to «Готово» or higher (production over) — the КБ's kit requests (main and «Довыдача») still at «Новая» /
  «Недоукомплектован» are cancelled ONLY when nothing is picked on them (no line with a lot, a reserve, «есть, но не
  заведено» or an issue); a kit with anything picked stays, with the reason, for a person to cancel by hand. The
  КБ's active techcard reserves are released and its shop tasks at «Запущено» with no work session open are cancelled.
  A task with work already done (owner 02.12.2026: 831К.1 «Готово → ОТК» silently cancelled ПЗ-0083/0084) is different:
  to «ОТК» it stays — its items reach ОТК through the boxes; to any other stage from «Готово» it is cancelled only
  after the person confirms (`confirm_cancel`), otherwise the apply is refused with the list (`WorkedTasksConflict`).
* to «ОТК» (owner 03.12.2026: stage/КБ quantities warn while testing, they do not block): a КБ with less made than
  planned, or with nothing in boxes, is listed (`not_ready`); the move goes through only after the person confirms it
  (`confirm_not_ready`), otherwise the apply is refused with the list (409 `not_ready`).

Picked kits («Укомплектован», «Готов к выдаче»), issued kits, tasks someone is working on and finished goods stay —
the preview lists them with the reason. Stock quantities never move: only reserve fields are released. A backward
move or «авто» closes nothing and reopens nothing.

The preview carries a token (the project's journal sequence, the plan and the ids/versions of what would close); the
apply re-reads everything in ONE shared session, refuses a stale token with 409 and writes the journal rows, the
cancellations and the reserve releases in one transaction (precedent: `procurement_stock`).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, aliased
from sqlalchemy.orm.exc import StaleDataError

from app.modules.fulfillment.application import cancel_request_in, release_kit_reserves
from app.modules.fulfillment.domain import (
    FulfillmentKind,
    FulfillmentRequest,
    FulfillmentStatus,
    FulfillmentValidationError,
    KitReserve,
    item_index_key,
    kb_of,
)
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentRepository, SqlAlchemyKitReserveRepository
from app.modules.production.application import cancel_task_in, open_work, open_work_text
from app.modules.production.resource_claims import ResourceConflict
from app.modules.production.domain import ProductionStatus, ProductionTask, ProductionValidationError
from app.modules.production.infrastructure import (
    ProductionBoxRow,
    ProductionQcInspectionRow,
    ProductionOutputRow,
    ProductionSerialRow,
    ProductionTaskDeliveryRow,
    ProductionWorkSessionRow,
    SqlAlchemyBoxRepository,
    SqlAlchemyDeliveryRepository,
    SqlAlchemyQcRepository,
    SqlAlchemyOperatorRepository,
    SqlAlchemyOutputRepository,
    SqlAlchemyWorkRepository,
    SqlAlchemyPlanEventRepository,
    SqlAlchemyPlanProjectRepository,
    ReadOnlyProductionUnitOfWork,
    SqlAlchemyProductionReadUnitOfWork,
    open_read_only_session,
    SqlAlchemyProductionRepository,
)
from app.modules.production.plan import (
    KIT_STAGES,
    STAGE_AUTO,
    kit_stage_key,
    STAGE_BACK,
    STAGE_FORWARD,
    StagePlan,
    kit_label,
    normalize_project_number,
)
from app.modules.production.plan_application import (
    ChangeStageCommand,
    StageChangeConflict,
    change_stage,
    write_stage_change,
)
from app.modules.production.traceability import TAKEABLE_BOX, WorkStatus
from app.modules.shipping.domain import FinishedGood
from app.modules.shipping.infrastructure import SqlAlchemyFinishedGoodsRepository
from app.modules.warehouse.domain import WarehouseValidationError
from app.modules.warehouse.infrastructure import SqlAlchemyWarehouseRepository
from app.shared.persistence import SqlAlchemyAuditRepository
from app.workflows.finished_goods import read_delivered
from app.modules.production.qc_pieces import BoxJournal
from app.workflows.production_plan import final_pieces
from app.shared.project_number import project_from_purpose

WORK_STAGE = "В работе"
# Производство кончается на «Готово» (владелец 29.10: «Готово — это то, что производство закончено») — с него
# простаивающие задания цеха закрываются (12.10 — с «ОТК», раньше — с «КБ на складе»).
MADE_STAGE = "Готово"
# Владелец 02.12.2026: «Готово → ОТК» не отменяет задание, по которому уже работали — изделия идут в ОТК по коробкам.
QC_STAGE = "ОТК"
TASK_TO_QC = "Изделия идут в ОТК — задание остаётся"
CASCADE_CONFLICT = "Этапы проекта или связанные задания изменились — обновите и повторите"
NEEDS_PREVIEW = "Подтверждение без предпросмотра не принимается — обновите предпросмотр и повторите"
BACK_NOTE = "Назад ничего не открывается"
# Why an open kit request stays (owner 17.11.2026): below «Готово» the kit is still needed for the work; from «Готово»
# a kit with anything picked is not thrown away by a stage pick.
KIT_NEEDED = f"Этап ниже «{MADE_STAGE}» — комплект нужен для работы, заявка остаётся."
KIT_PICKED = "В заявке уже набрано — отмените вручную, если не нужна."

CLOSE_TASK = "task"
CLOSE_KIT_REQUEST = "kit_request"
CLOSE_RESERVE = "reserve"
KEEP_GOODS = "goods"

_OPEN_REQUESTS = {FulfillmentStatus.NEW, FulfillmentStatus.UNDERFILLED}
_CLOSED_REQUESTS = {FulfillmentStatus.RETURNED, FulfillmentStatus.DONE, FulfillmentStatus.CANCELLED}
_OPEN_SESSIONS = (WorkStatus.ACTIVE.value, WorkStatus.PAUSED.value)


class StageCascadeError(ProductionValidationError):
    """A closing step the domain refused (a lot holds less РЕЗЕРВ than the kit line says): nothing is written."""


@dataclass(frozen=True)
class TaskWork:
    """Work already done on a shop task: active outputs (good / defect), «закончил» marks of the operations' shares,
    a site's deliveries, items with a factory number, boxes with something in them."""

    good: Decimal = Decimal(0)
    defect: Decimal = Decimal(0)
    outputs: int = 0
    finished: int = 0
    delivered: int = 0
    serials: int = 0
    boxes: int = 0

    @property
    def done(self) -> bool:
        return bool(self.outputs or self.finished or self.delivered or self.serials or self.boxes)

    def text(self) -> str:
        """«операции: 12 шт сдано, коробки: 2» — what the confirmation lists."""
        parts = []
        if self.outputs:
            parts.append(f"операции: {_number(self.good)} шт сдано" + (f", брак {_number(self.defect)} шт" if self.defect > 0 else ""))
        if self.finished:
            parts.append(f"операции закончены: {self.finished}")
        if self.delivered:
            parts.append(f"сдано площадкой: {self.delivered} шт")
        if self.serials:
            parts.append(f"заводские номера: {self.serials}")
        if self.boxes:
            parts.append(f"коробки: {self.boxes}")
        return ", ".join(parts)


@dataclass(frozen=True)
class KbReadiness:
    """What a КБ has made against its run, and what lies in boxes of the final operation (the ОТК intake)."""

    project: str
    item_index: str
    name: str
    planned: Decimal
    made: Decimal
    boxed: Decimal
    # A КБ whose tasks all went to a site (ЖУК) has no boxes of its own: only the made quantity counts for it.
    needs_boxes: bool = True

    @property
    def not_ready(self) -> bool:
        return self.made < self.planned or (self.needs_boxes and self.boxed <= 0)

    def text(self) -> str:
        return f"сделано {_number(self.made)} из {_number(self.planned)}, в коробках {_number(self.boxed)}"

    def payload(self) -> dict[str, Any]:
        label = kit_label(self.item_index)
        return {"item_index": self.item_index, "label": label, "name": self.name, "planned": _number(self.planned),
                "made": _number(self.made), "boxed": _number(self.boxed), "text": self.text()}


@dataclass(frozen=True)
class CascadeFacts:
    """What a forward move may close or must keep, for one project (other projects' items are ignored)."""

    tasks: tuple[ProductionTask, ...] = ()
    # Tasks with a work session in progress (active or paused).
    busy: frozenset[UUID] = frozenset()
    # Who works on a busy task and at which stage («Волков — этап 2»): the preview names them.
    busy_text: Mapping[UUID, str] = field(default_factory=dict)
    requests: tuple[FulfillmentRequest, ...] = ()
    reserves: tuple[KitReserve, ...] = ()
    goods: tuple[FinishedGood, ...] = ()
    # Work already done per task (only tasks with any): such a task is not cancelled silently.
    work: Mapping[UUID, TaskWork] = field(default_factory=dict)
    # Made / boxed per КБ of the project (live tasks): the «ОТК» move warns about the not ready ones.
    # None — not read (only a move to «ОТК» reads it): no not-ready check then.
    readiness: tuple[KbReadiness, ...] | None = None


@dataclass(frozen=True)
class CloseItem:
    kind: str
    id: UUID
    version: int
    label: str
    qty: Decimal
    unit: str
    # A task with work done: what was done («операции: 12 шт сдано, коробки: 2»); cancelled only when confirmed.
    work: str = ""

    def payload(self) -> dict[str, Any]:
        return {"kind": self.kind, "id": str(self.id), "label": self.label, "qty": _number(self.qty), "unit": self.unit,
                "worked": bool(self.work), "work": self.work}


@dataclass(frozen=True)
class KeepItem:
    kind: str
    label: str
    reason: str

    def payload(self) -> dict[str, Any]:
        return {"kind": self.kind, "label": self.label, "reason": self.reason}


@dataclass(frozen=True)
class KbCascade:
    item_index: str
    to_stage: str
    # «пропущено вручную: …» — into every audit event and the journal row of the КБ.
    reason: str
    close: tuple[CloseItem, ...] = ()
    keep: tuple[KeepItem, ...] = ()
    # A move to «ОТК»: КБ with less made than planned or nothing in boxes — only with the person's confirmation.
    not_ready: tuple[KbReadiness, ...] = ()

    def totals(self) -> dict[str, int]:
        return _totals(self.close, self.keep)

    def warnings(self) -> list[str]:
        """The КБ's lines of the old `warnings` field: what closes (counted) and what stays (with the reason)."""
        texts = []
        counted = self.totals()
        parts = [
            f"{title} — {counted[key]}" for key, title in (
                ("tasks", "заданий цеха"), ("kit_requests", "заявок на комплектацию"), ("reserves", "резервов техкарты"),
            ) if counted[key]
        ]
        if parts:
            texts.append(f"Закроется ({self.reason}): " + ", ".join(parts) + ".")
        texts.extend(f"{item.label}: {item.reason}" for item in self.keep)
        return texts

    def journal_note(self) -> str:
        """The tail of the КБ's «Этап КБ» row: what the move closed."""
        if not self.close:
            return ""
        return f" · {self.reason} — закрыто: " + "; ".join(item.label for item in self.close)


@dataclass(frozen=True)
class StageCascade:
    kbs: tuple[KbCascade, ...] = ()
    # «Назад ничего не открывается» for a backward move or «авто».
    note: str = ""

    @property
    def close(self) -> tuple[CloseItem, ...]:
        return tuple(item for kb in self.kbs for item in kb.close)

    @property
    def keep(self) -> tuple[KeepItem, ...]:
        return tuple(item for kb in self.kbs for item in kb.keep)

    @property
    def worked(self) -> tuple[CloseItem, ...]:
        """Tasks with work done that the move would cancel — only with the person's confirmation."""
        return tuple(item for item in self.close if item.kind == CLOSE_TASK and item.work)

    @property
    def not_ready(self) -> tuple[KbReadiness, ...]:
        return tuple(item for kb in self.kbs for item in kb.not_ready)

    def of(self, item_index: str) -> KbCascade | None:
        return next((kb for kb in self.kbs if kb.item_index == item_index), None)

    def totals(self) -> dict[str, int]:
        return _totals(self.close, self.keep)


def _totals(close: Iterable[CloseItem], keep: Iterable[KeepItem]) -> dict[str, int]:
    close = tuple(close)
    return {
        "tasks": sum(1 for item in close if item.kind == CLOSE_TASK),
        "kit_requests": sum(1 for item in close if item.kind == CLOSE_KIT_REQUEST),
        "reserves": sum(1 for item in close if item.kind == CLOSE_RESERVE),
        "close": len(close),
        "keep": len(tuple(keep)),
    }


def _number(value: Decimal | int) -> str:
    text = format(Decimal(value).normalize(), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _quantity(value: Decimal, unit: str) -> str:
    return f"{_number(value)} {str(unit or '').strip()}".rstrip()


def skip_reason(reason: str, from_stage: str, to_stage: str) -> str:
    """«пропущено вручную: <reason>» — the person's reason, or the move itself when none was given."""
    return f"пропущено вручную: {str(reason or '').strip() or f'{from_stage} → {to_stage}'}"


def _task_label(task: ProductionTask) -> str:
    return f"Задание {task.number}" + (f" · {task.name}" if str(task.name or "").strip() else "")


def _request_label(request: FulfillmentRequest) -> str:
    extra = " (довыдача)" if request.kind is FulfillmentKind.EXTRA else ""
    return f"Заявка на комплектацию {request.number}{extra}"


def _reserve_label(reserve: KitReserve) -> str:
    where = " · ".join(part for part in (reserve.grn, reserve.package) if str(part or "").strip())
    return f"Резерв техкарты {reserve.article}" + (f" · {where}" if where else "")


def kit_picked(request: FulfillmentRequest) -> bool:
    """Anything picked on the kit: a line with a lot, a reserve, «есть, но не заведено» or an issue."""
    return any(
        line.lot is not None or line.reserved > 0 or line.off_book or line.issued > 0 for line in request.lines
    )


def plan_cascade(
    project: str, plan: StagePlan, facts: CascadeFacts, reason: str = "", runs: Mapping[str, int] | None = None,
) -> StageCascade:
    """What the planned move closes and keeps, per КБ moved forward. Pure: the preview and the apply share it.
    ``runs`` — the КБ runs (`kit_stage_key` → pieces): the «Тираж» a move to «ОТК» compares the made quantity with
    (none — the sum of the launched tasks)."""
    if plan.direction in (STAGE_BACK, STAGE_AUTO):
        return StageCascade(note=BACK_NOTE)
    if plan.direction != STAGE_FORWARD:
        return StageCascade()
    canon = normalize_project_number(project)
    kbs = []
    for change in plan.changes:
        if change.to_stage not in KIT_STAGES or change.from_stage not in KIT_STAGES:
            continue
        target = KIT_STAGES.index(change.to_stage)
        if target <= KIT_STAGES.index(change.from_stage):
            continue
        whole = not change.item_index  # a project without KBs takes everything of the project
        kb = item_index_key(change.item_index)

        def owns(item_project: str, item_index: str) -> bool:
            return normalize_project_number(item_project) == canon and (whole or item_index_key(item_index) == kb)

        close: list[CloseItem] = []
        keep: list[KeepItem] = []
        at_made = target >= KIT_STAGES.index(MADE_STAGE)
        for request in facts.requests:
            if request.status in _CLOSED_REQUESTS or not owns(project_from_purpose(request.purpose), kb_of(request.purpose)):
                continue
            label = _request_label(request)
            if request.status is FulfillmentStatus.ISSUED or any(line.issued > 0 for line in request.lines):
                keep.append(KeepItem(CLOSE_KIT_REQUEST, label, "КБ уже выдана в цех — заявка остаётся выданной (не мешает переносу)."))
            elif request.status is FulfillmentStatus.READY:
                keep.append(KeepItem(CLOSE_KIT_REQUEST, label, "Комплект собран и лежит в зоне выдачи — остаётся, не мешает переносу."))
            elif request.status is FulfillmentStatus.COMPLETE:
                keep.append(KeepItem(CLOSE_KIT_REQUEST, label, "Комплект собран («К выдаче») — остаётся, не мешает переносу."))
            elif request.status in _OPEN_REQUESTS and not at_made:
                keep.append(KeepItem(CLOSE_KIT_REQUEST, label, KIT_NEEDED))
            elif request.status in _OPEN_REQUESTS and kit_picked(request):
                keep.append(KeepItem(CLOSE_KIT_REQUEST, label, KIT_PICKED))
            elif request.status in _OPEN_REQUESTS:
                close.append(CloseItem(CLOSE_KIT_REQUEST, request.id, request.version, label,
                                       Decimal(len(request.lines)), "поз."))
        # Techcard reserves hold the stock the kit is still to take: kept while the kit is needed (below «Готово»).
        for reserve in facts.reserves:
            if not reserve.active or not owns(reserve.project, reserve.item_index):
                continue
            if not at_made:
                keep.append(KeepItem(CLOSE_RESERVE, _reserve_label(reserve), KIT_NEEDED))
            else:
                close.append(CloseItem(
                    CLOSE_RESERVE, reserve.id, reserve.version, _reserve_label(reserve), reserve.quantity, reserve.unit,
                ))
        for task in facts.tasks:
            if task.status is not ProductionStatus.RUNNING or not owns(task.project, task.item):
                continue
            label = _task_label(task)
            work = facts.work.get(task.id)
            done = work.text() if work is not None and work.done else ""
            if not at_made:
                keep.append(KeepItem(CLOSE_TASK, label, f"Этап ниже «{MADE_STAGE}» — задание остаётся."))
            elif task.id in facts.busy:
                who = facts.busy_text.get(task.id)
                keep.append(KeepItem(CLOSE_TASK, label, (
                    f"Идёт работа: {who} — задание остаётся, не мешает переносу; закрыть его можно после сдачи или "
                    "отмены работы." if who else "По заданию идёт работа (смена открыта) — остаётся, не мешает переносу."
                )))
            elif done and change.to_stage == QC_STAGE:
                keep.append(KeepItem(CLOSE_TASK, label, f"{TASK_TO_QC} (сделано: {done})."))
            else:
                close.append(CloseItem(CLOSE_TASK, task.id, task.version, label, Decimal(task.quantity), "шт", done))
        for good in facts.goods:
            if not owns(good.project, good.item_index):
                continue
            label = f"Готовая продукция {good.name or good.article}".rstrip()
            waiting = good.accepted - good.sent
            if waiting > 0:
                keep.append(KeepItem(
                    KEEP_GOODS, label,
                    f"Принято на склад ГП, не отгружено: {_quantity(waiting, good.unit)} — этап не отгружает, переносу не мешает.",
                ))
            if good.sent > 0:
                keep.append(KeepItem(
                    KEEP_GOODS, label, f"Отгружено {_quantity(good.sent, good.unit)} — отгрузки остаются, переносу не мешают.",
                ))
        not_ready = (_not_ready(project, change.item_index, facts, runs or {})
                     if change.to_stage == QC_STAGE and facts.readiness is not None else ())
        kbs.append(KbCascade(
            change.item_index, change.to_stage, skip_reason(reason, change.from_stage, change.to_stage),
            tuple(close), tuple(keep), not_ready,
        ))
    return StageCascade(tuple(kbs))


def _not_ready(
    project: str, item_index: str, facts: CascadeFacts, runs: Mapping[str, int],
) -> tuple[KbReadiness, ...]:
    """The КБ of a move to «ОТК» that are not made or not in boxes. Planned = the КБ run (else the launched sum); a КБ
    with no production task at all is listed with nothing made and nothing in boxes."""
    canon, kb = normalize_project_number(project), item_index_key(item_index)
    rows = [
        item for item in facts.readiness or ()
        if normalize_project_number(item.project) == canon and (not item_index or item_index_key(item.item_index) == kb)
    ]
    if not rows:
        rows = [KbReadiness(canon, item_index, "", Decimal(0), Decimal(0), Decimal(0))]
    rows = [
        replace(item, planned=Decimal(runs.get(kit_stage_key(item.project, item.item_index)) or item.planned))
        for item in rows
    ]
    return tuple(item for item in rows if item.not_ready)


def cascade_token(project: str, sequence: int, plan: StagePlan, cascade: StageCascade) -> str:
    """The version the preview was shown at: journal sequence, the plan, the ids/versions of what would close."""
    payload = {
        "project": normalize_project_number(project), "sequence": sequence, "value": plan.value, "kb": plan.kb,
        "changes": [[change.item_index, change.from_stage, change.to_stage] for change in plan.changes],
        # A task that gained work since the preview changes the token: the confirmation covered other tasks.
        "close": sorted([item.kind, str(item.id), item.version, *([1] if item.work else [])] for item in cascade.close),
    }
    if cascade.not_ready:  # the confirmation covered these numbers: a changed one asks again
        payload["not_ready"] = sorted([item.item_index, str(item.made), str(item.planned), str(item.boxed)]
                                      for item in cascade.not_ready)
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:32]


def worked_message(tasks: Iterable[ProductionTask], cascade: StageCascade) -> str:
    """«Будут отменены задания с выполненной работой: ПЗ-0083 (операции: 12 шт сдано, коробки: 2)…»"""
    numbers = {task.id: task.number for task in tasks}
    listed = "; ".join(f"{numbers.get(item.id, item.label)} ({item.work})" for item in cascade.worked)
    return f"Будут отменены задания с выполненной работой: {listed}. Подтвердите отмену или выберите «{QC_STAGE}»."


def not_ready_message(cascade: StageCascade) -> str:
    """«Не всё сделано: КБ1 — сделано 5 из 10, в коробках 0. Подтвердите перевод в ОТК.»"""
    listed = "; ".join(f"{kit_label(item.item_index)} — {item.text()}" for item in cascade.not_ready)
    return f"Не всё сделано: {listed}. Подтвердите перевод в «{QC_STAGE}»."


class WorkedTasksConflict(StageChangeConflict):
    """The move needs the person's confirmation and has none: nothing is written, the 409 carries the list(s) and the
    current preview token for the confirmed retry. `worked_tasks` — tasks with work done would be cancelled
    (`confirm_cancel`); `not_ready` — a move to «ОТК» with КБ not made or not in boxes (`confirm_not_ready`); both
    lists travel together when both confirmations are missing."""

    code = "worked_tasks"

    def __init__(self, tasks: Iterable[ProductionTask], cascade: StageCascade, preview_token: str, *,
                 worked: bool = True, not_ready: bool = False):
        tasks = tuple(tasks)
        known = {task.id: task for task in tasks}
        self.tasks = tuple(
            {"id": str(item.id), "number": known[item.id].number if item.id in known else "",
             "name": known[item.id].name if item.id in known else item.label, "work": item.work}
            for item in cascade.worked
        ) if worked else ()
        self.not_ready = tuple(item.payload() for item in cascade.not_ready) if not_ready else ()
        self.preview_token = preview_token
        self.code = "worked_tasks" if worked else "not_ready"
        parts = [worked_message(tasks, cascade)] if worked else []
        if not_ready:
            parts.append(not_ready_message(cascade))
        super().__init__(" ".join(parts))

    def detail(self) -> dict[str, Any]:
        detail: dict[str, Any] = {"message": str(self), "code": self.code, "tasks": list(self.tasks),
                                  "preview_token": self.preview_token}
        if self.not_ready:
            detail["not_ready"] = list(self.not_ready)
        return detail


def conflict_detail(error: StageChangeConflict) -> str | dict[str, Any]:
    """The 409 body of a refused stage change: the list for `WorkedTasksConflict`, the message otherwise."""
    return error.detail() if isinstance(error, WorkedTasksConflict) else str(error)


def cascade_payload(cascade: StageCascade) -> dict[str, Any]:
    return {
        "close": [item.payload() for item in cascade.close],
        "keep": [item.payload() for item in cascade.keep],
        "totals": cascade.totals(),
        "cascade_note": cascade.note,
        "not_ready": [item.payload() for item in cascade.not_ready],
    }


def kb_payload(cascade: StageCascade, item_index: str) -> dict[str, Any]:
    kb = cascade.of(item_index)
    if kb is None:
        return {"close": [], "keep": [], "totals": _totals((), ()), "not_ready": []}
    return {"close": [item.payload() for item in kb.close], "keep": [item.payload() for item in kb.keep],
            "totals": kb.totals(), "not_ready": [item.payload() for item in kb.not_ready]}


# ── One session for the whole move ──────────────────────────────────────────────────────────────────────────────


class SqlAlchemyStageCascadeUnitOfWork:
    """The production journal, shop tasks, kit requests, warehouse lots, techcard reserves and finished goods over ONE
    SQLAlchemy session: the stage rows and everything they close commit or roll back together."""

    def __init__(self, session_factory: Callable[[], Session], resource_factory=None):
        self.session_factory = session_factory
        self.resource_factory = resource_factory
        self.session: Session | None = None
        self.committed = False

    def __enter__(self) -> SqlAlchemyStageCascadeUnitOfWork:
        self.committed = False
        self.session = self.session_factory()
        self.resources = self.resource_factory(self.session) if self.resource_factory is not None else None
        if self.resources is not None:
            try:
                if self.session.get_bind().dialect.name == "sqlite":
                    self.session.execute(text("BEGIN IMMEDIATE"))
                self.resources.acquire()
            except Exception:
                self.session.rollback()
                self.session.close()
                raise
        self._bind_repositories()
        return self

    def _bind_repositories(self) -> None:
        self.plan_events = SqlAlchemyPlanEventRepository(self.session)
        self.plan_projects = SqlAlchemyPlanProjectRepository(self.session)
        self.production = SqlAlchemyProductionRepository(self.session, self.resources)
        self.fulfillment = SqlAlchemyFulfillmentRepository(self.session)
        self.warehouse = SqlAlchemyWarehouseRepository(self.session)
        self.kit_reserves = SqlAlchemyKitReserveRepository(self.session)
        self.goods = SqlAlchemyFinishedGoodsRepository(self.session)
        self.audit = SqlAlchemyAuditRepository(self.session)
        self.outputs = SqlAlchemyOutputRepository(self.session)
        self.deliveries = SqlAlchemyDeliveryRepository(self.session)
        self.boxes = SqlAlchemyBoxRepository(self.session)
        # Начатая работа по заданиям: каскад её не закрывает, а `cancel_task_in` отказывает (application.open_work).
        self.work = SqlAlchemyWorkRepository(self.session, self.resources)
        self.operators = SqlAlchemyOperatorRepository(self.session)

    def __exit__(self, exc_type, exc, traceback) -> None:
        if self.session is None:
            return
        if exc_type is not None or not self.committed:
            self.session.rollback()
        self.session.close()

    def busy_tasks(self, task_ids: Iterable[UUID]) -> frozenset[UUID]:
        ids = tuple(task_ids)
        if not ids or self.session is None:
            return frozenset()
        return frozenset(self.session.scalars(select(ProductionWorkSessionRow.task_id).where(
            ProductionWorkSessionRow.task_id.in_(ids), ProductionWorkSessionRow.status.in_(_OPEN_SESSIONS),
        )))

    def task_work(self, tasks: Iterable[ProductionTask]) -> dict[UUID, TaskWork]:
        """Work done per task (only tasks with any): active outputs with a quantity, «закончил» marks, a site's
        deliveries not cancelled, items with a factory number, boxes with something in them."""
        tasks = tuple(tasks)
        ids = tuple(task.id for task in tasks)
        if not ids or self.session is None:
            return {}
        work: dict[UUID, TaskWork] = {task.id: TaskWork(finished=sum(
            1 for operation in task.operations for share in operation.shares if share.finished_at is not None
        )) for task in tasks}
        replacement = aliased(ProductionOutputRow)
        superseded = select(replacement.id).where(replacement.correction_of_id == ProductionOutputRow.id).exists()
        for task_id, good, defect, count in self.session.execute(
            select(ProductionOutputRow.task_id, func.sum(ProductionOutputRow.good_quantity),
                   func.sum(ProductionOutputRow.defect_quantity), func.count())
            .where(ProductionOutputRow.task_id.in_(ids), ~superseded,
                   ProductionOutputRow.good_quantity + ProductionOutputRow.defect_quantity > 0)
            .group_by(ProductionOutputRow.task_id)
        ):
            work[task_id] = replace(work[task_id], good=Decimal(good or 0), defect=Decimal(defect or 0), outputs=count)
        for task_id, delivered in self.session.execute(
            select(ProductionTaskDeliveryRow.task_id, func.sum(ProductionTaskDeliveryRow.quantity))
            .where(ProductionTaskDeliveryRow.task_id.in_(ids), ProductionTaskDeliveryRow.cancelled_at.is_(None))
            .group_by(ProductionTaskDeliveryRow.task_id)
        ):
            work[task_id] = replace(work[task_id], delivered=int(delivered or 0))
        for task_id, count in self.session.execute(
            select(ProductionSerialRow.task_id, func.count())
            .where(ProductionSerialRow.task_id.in_(ids), ProductionSerialRow.factory_number.is_not(None))
            .group_by(ProductionSerialRow.task_id)
        ):
            work[task_id] = replace(work[task_id], serials=count)
        for task_id, count in self.session.execute(
            select(ProductionBoxRow.task_id, func.count())
            .where(ProductionBoxRow.task_id.in_(ids), ProductionBoxRow.quantity > 0)
            .group_by(ProductionBoxRow.task_id)
        ):
            work[task_id] = replace(work[task_id], boxes=count)
        return {task_id: item for task_id, item in work.items() if item.done}

    def readiness(self, tasks: Iterable[ProductionTask]) -> tuple[KbReadiness, ...]:
        """Made and boxed per КБ over the live tasks. Made — `finished_goods.read_delivered` (the final operation's good
        output, a site's deliveries, a done task counts in full); boxed — `production_plan.final_pieces`: pieces in
        final-operation boxes the ОТК intake sees (handed in by the fitter or already inspected)."""
        live = [task for task in tasks if task.status is not ProductionStatus.CANCELLED]
        if not live or self.session is None:
            return ()
        made = read_delivered(self, live)
        boxes = self.boxes.for_tasks(task.id for task in live if not task.handed_to)
        inspected = frozenset(self.session.scalars(select(ProductionQcInspectionRow.box_id).where(
            ProductionQcInspectionRow.box_id.in_([box.id for box in boxes]))) if boxes else ())
        # «В коробках» — штуки, а не коробки: коробки R / C брака коробки ОТК — те же штуки коробки B (`BoxJournal`).
        pieces = final_pieces({task.id: task for task in live}, boxes,
                              lambda box: box.status in TAKEABLE_BOX or box.id in inspected,
                              box_journal=SqlAlchemyQcRepository(self.session).box_journal() if boxes else BoxJournal())
        boxed: dict[str, Decimal] = {}
        for task in live:
            if task.id in pieces:
                key = kit_stage_key(task.project, task.item)
                boxed[key] = boxed.get(key, Decimal(0)) + Decimal(pieces[task.id] if pieces[task.id] is not None
                                                                   else task.quantity)
        return tuple(
            KbReadiness(project=item.project, item_index=item.item_index, name=item.name, planned=item.run,
                        made=item.delivered, boxed=boxed.get(key, Decimal(0)),
                        needs_boxes=any(not task.handed_to for task in live if kit_stage_key(task.project, task.item) == key))
            for key, item in made.items()
        )

    def commit(self) -> None:
        if self.session is None:
            raise RuntimeError("Unit of Work has not been entered")
        try:
            if self.resources is not None:
                self.resources.flush()
            self.session.commit()
        except StaleDataError as error:  # a version-guarded row (task, request, lot, reserve) changed meanwhile
            raise StageChangeConflict(CASCADE_CONFLICT) from error
        self.committed = True


class SqlAlchemyStageCascadeReadUnitOfWork(SqlAlchemyStageCascadeUnitOfWork):
    """The cascade facts for GET previews (stage-preview, kb-progress): no production-resources lock, no BEGIN
    IMMEDIATE — the same read-only session rules as SqlAlchemyProductionReadUnitOfWork (PostgreSQL READ ONLY
    snapshot, SQLite query_only, flush/commit/row locks refused). Built without a resource factory."""

    def __init__(self, session_factory: Callable[[], Session]):
        super().__init__(session_factory, None)

    def __enter__(self) -> SqlAlchemyStageCascadeReadUnitOfWork:
        self.committed = False
        self.session = open_read_only_session(self.session_factory)
        self.resources = None
        self._bind_repositories()
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        if self.session is None:
            return
        try:
            self.session.rollback()
        finally:
            self.session.close()

    def commit(self) -> None:
        raise ReadOnlyProductionUnitOfWork("Чтение этапов не фиксирует изменений — нужна пишущая единица работы")


def cascade_uow_factory(production_uow_factory) -> Callable[[], SqlAlchemyStageCascadeUnitOfWork] | None:
    """The shared-session unit of work over the same database as the production module; None when production is
    not a SQLAlchemy unit of work (then a stage change writes journal rows only, as before). A READ production unit
    of work (a GET preview) gets the read-only cascade: it never takes the production write lock."""
    if production_uow_factory is None:
        return None
    production = production_uow_factory()
    sessions = getattr(production, "session_factory", None)
    if not callable(sessions):
        return None
    if isinstance(production, SqlAlchemyProductionReadUnitOfWork):
        return lambda: SqlAlchemyStageCascadeReadUnitOfWork(sessions)
    return lambda: SqlAlchemyStageCascadeUnitOfWork(sessions, getattr(production, "resource_factory", None))


def read_cascade_facts(uow, project: str, *, names: Iterable[str] = (), with_readiness: bool = False) -> CascadeFacts:
    """The project's running tasks (which of them are being worked on, what was already done on them), kit requests,
    active techcard reserves and finished goods. ``names`` — other spellings of the project its techcard reserves may be stored under.
    ``with_readiness`` — also what is made and boxed per КБ (only a move to «ОТК» needs it)."""
    canon = normalize_project_number(project)
    tasks = tuple(task for task in uow.production.for_project(canon) if task.status is ProductionStatus.RUNNING)
    reserves: dict[UUID, KitReserve] = {}
    for name in dict.fromkeys((canon, str(project or "").strip(), *(str(item or "").strip() for item in names))):
        if not name:
            continue
        for reserve in uow.kit_reserves.for_project(name):
            if reserve.active and normalize_project_number(reserve.project) == canon:
                reserves.setdefault(reserve.id, reserve)
    busy = uow.busy_tasks(task.id for task in tasks)
    return CascadeFacts(
        tasks=tasks,
        busy=busy,
        busy_text={task_id: open_work_text(items) for task_id, items in open_work(
            tuple(task for task in tasks if task.id in busy), uow).items()},
        work=uow.task_work(tasks),
        requests=tuple(uow.fulfillment.for_project(canon)),
        reserves=tuple(reserves.values()),
        goods=tuple(uow.goods.for_project(canon)),
        # The project's tasks of every status (a done task is made too), not only the running ones.
        readiness=uow.readiness(uow.production.for_project(canon)) if with_readiness else None,
    )


def load_cascade_facts(factory, project: str, *, with_readiness: bool = False) -> CascadeFacts | None:
    if factory is None:
        return None
    with factory() as uow:
        return read_cascade_facts(uow, project, with_readiness=with_readiness)


def apply_stage_change(
    command: ChangeStageCommand, uow: SqlAlchemyStageCascadeUnitOfWork, *, preview_token: str = "",
    confirm_cancel: bool = False, confirm_not_ready: bool = False, runs: Mapping[str, int] | None = None,
) -> tuple[tuple, StageCascade]:
    """Writes the stage rows and closes what the move skips, in ONE transaction. A stale ``preview_token`` (or a
    journal that moved since ``command.expected_sequence``) refuses everything with `StageChangeConflict`; tasks with
    work done to be cancelled without ``confirm_cancel`` — with `WorkedTasksConflict` (the list); a change with
    nothing left to do (a repeated apply) writes nothing and is not refused; a move to «ОТК» with КБ not made or not in
    boxes without ``confirm_not_ready`` — with the list (409 `not_ready`); ``confirm_not_ready`` without a ``preview_token``
    is refused too (the person confirms what the preview showed). ``runs`` — the КБ runs for «Тираж». → (journal rows,
    what closed)."""
    plan = command.plan
    if not plan.changes and not str(command.reopen_from or "").strip():
        return change_stage(command, uow), StageCascade(note=BACK_NOTE if plan.direction in (STAGE_BACK, STAGE_AUTO) else "")
    project = normalize_project_number(command.project)
    with uow:
        uow.production.lock_projects(projects=(project,))
        # Lock order everywhere: projects, then the journal — and both before the first read of the journal's version.
        uow.plan_events.lock_journal(project)
        sequence = uow.plan_events.last_sequence(project)
        if command.expected_sequence is not None and sequence != command.expected_sequence:
            raise StageChangeConflict(CASCADE_CONFLICT)
        to_qc = plan.direction == STAGE_FORWARD and any(change.to_stage == QC_STAGE for change in plan.changes)
        facts = read_cascade_facts(uow, command.project, with_readiness=to_qc)
        cascade = plan_cascade(project, plan, facts, command.reason, runs)
        token = cascade_token(project, sequence, plan, cascade)
        if preview_token and token != preview_token:
            raise StageChangeConflict(CASCADE_CONFLICT)
        if confirm_not_ready and not preview_token:
            raise StageChangeConflict(NEEDS_PREVIEW)
        needs_cancel, needs_ready = bool(cascade.worked) and not confirm_cancel, bool(cascade.not_ready) and not confirm_not_ready
        if needs_cancel or needs_ready:
            raise WorkedTasksConflict(facts.tasks, cascade, token, worked=needs_cancel, not_ready=needs_ready)
        events = write_stage_change(replace(
            command,
            notes=tuple((kb.item_index, kb.journal_note()) for kb in cascade.kbs if kb.close),
            closed=tuple((kb.item_index, tuple(item.label for item in kb.close)) for kb in cascade.kbs if kb.close),
        ), uow)
        try:
            _close(cascade, facts, project, command, uow)
        except (FulfillmentValidationError, WarehouseValidationError, ResourceConflict) as error:
            # ResourceConflict — по заданию начали работу после чтения (cancel_task_in): закрывать его нельзя.
            raise StageCascadeError(f"Не удалось закрыть пропущенное: {error}") from error
        except StaleDataError as error:  # a lot changed between this transaction's read and its write
            raise StageChangeConflict(CASCADE_CONFLICT) from error
        uow.commit()
    return events, cascade


def _close(cascade: StageCascade, facts: CascadeFacts, project: str, command: ChangeStageCommand, uow) -> None:
    """Kit requests first (their lines' РЕЗЕРВ), then techcard reserves, then tasks; ``lots`` carries a lot saved in
    this transaction to the next release on it."""
    requests = {request.id: request for request in facts.requests}
    reserves = {reserve.id: reserve for reserve in facts.reserves}
    tasks = {task.id: task for task in facts.tasks}
    lots: dict = {}
    for kb in cascade.kbs:
        details = {"project": project, "kb": kit_label(kb.item_index), "stage": kb.to_stage, "reason": kb.reason}
        for item in kb.close:
            if item.kind == CLOSE_KIT_REQUEST:
                cancel_request_in(requests[item.id], command.actor, command.now, uow, details, lots)
        release_kit_reserves(
            [reserves[item.id] for item in kb.close if item.kind == CLOSE_RESERVE],
            command.actor, command.now, uow, lots, reason=kb.reason,
        )
        for item in kb.close:
            if item.kind == CLOSE_TASK:
                cancel_task_in(tasks[item.id], command.actor, command.now, uow, details)
