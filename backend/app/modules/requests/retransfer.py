"""«Повторно в закупку» never buys again what purchasing already holds (walk 21.12.2026, RQ-03).

Before: every press of «Повторно в закупку» on a request «В работе» sent its whole quantity to Procurement once more —
a received 200 m wire became 600 m in two clicks. Now the retransfer sends only what no live procurement line covers:

- a line «Отменено» covers nothing — a cancelled order returns its quantity to the pool;
- a live line made by a transfer of this request, or carved off one by «Разделить» (split by quantity), covers its own
  КОЛ-ВО (Расчет): those lines partition the request's quantity;
- any other live line (copies «Раздробить по поставщикам» — each holds the whole quantity —, backorders, imported
  rows) or a live line in another unit covers the whole request: the guard errs on the side of not buying;
- a transfer still waiting in the outbox (not yet a line) refuses the repeat, saying since when it waits and what to
  do; a transfer the outbox gave up on (dead letter) is reported as failed — the repeat goes only after the person
  confirms it, and the failed message is then closed so a later «повторить» in «Системный журнал» cannot buy twice.

Nothing left → refused with the stages and quantities named. The guard runs in the handoff transaction: the outbox is
read first, then the lines (a line and the publishing of its message commit together, so one of the two reads sees
it); two presses at once both bump the request's version — the loser gets a version conflict, retries, and is refused.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from typing import Protocol
from uuid import UUID, uuid4

from app.shared.events import AuditEvent
from app.shared.identity import Actor

from .domain import ProcurementRequestedSnapshot, Request, ValidationError, calculate_line_sum

TRANSFER = "transfer"  # the line of a «В закупку» / «Повторно в закупку» of this request
PART = "part"  # carved off a line by «Разделить» (split by quantity)
OTHER = "other"  # anything else: supplier copies, backorders, imported rows
CANCELLED = "Отменено"


@dataclass(frozen=True)
class ProcurementCover:
    """One procurement line of a request, as the retransfer guard sees it."""

    status: str
    quantity: Decimal
    unit: str
    kind: str
    legacy_id: str = ""


@dataclass(frozen=True)
class PendingTransfer:
    """A `procurement.requested` of the request not yet consumed: waiting (``dead`` False) or given up on."""

    created_at: datetime
    dead: bool = False


class RetransferLookup(Protocol):
    """Port to Procurement (read only): every line of the given requests, cancelled ones included."""

    def covers_for(self, request_ids: Sequence[UUID]) -> dict[UUID, list[ProcurementCover]]: ...


@dataclass(frozen=True)
class RetransferPlan:
    quantity: Decimal  # what a repeat would send now; zero when refused
    reason: str | None  # why it is refused (shown to the buyer as is)
    live: tuple[ProcurementCover, ...] = ()
    failed: str | None = None  # a failed earlier transfer: the repeat needs the person's confirmation


def line_kind(request_id: UUID, source_idempotency_key: str) -> str:
    key = str(source_idempotency_key or "")
    if key.startswith(f"request:{request_id}:procurement:"):
        return TRANSFER
    if ":split-qty:" in key:
        return PART
    return OTHER


def shown_quantity(value: Decimal) -> str:
    return format(value.normalize(), "f").replace(".", ",")


def describe(lines: Sequence[ProcurementCover]) -> str:
    """«Готово» 200 м, «В работе» 50 м — in the order of the lines."""
    return ", ".join(f"«{line.status}» {shown_quantity(line.quantity)} {line.unit}".rstrip() for line in lines)


def _same_unit(left: str, right: str) -> bool:
    return " ".join(str(left or "").split()).casefold().rstrip(".") == " ".join(str(right or "").split()).casefold().rstrip(".")


def _moment(value: datetime) -> str:
    return f"{value:%d.%m %H:%M}"


def plan_retransfer(
    request: Request, covers: Sequence[ProcurementCover], pending: Sequence[PendingTransfer] = (),
) -> RetransferPlan:
    waiting = sorted(item.created_at for item in pending if not item.dead)
    if waiting:
        return RetransferPlan(
            Decimal("0"),
            f"Заявка {request.legacy_id} ещё не дошла до закупки: передача в очереди с {_moment(waiting[0])} — "
            "повтор не нужен. Если не ушла за 10 минут, откройте «Системный журнал» → «Фоновые процессы» "
            "или обратитесь к администратору",
        )
    dead = sorted(item.created_at for item in pending if item.dead)
    failed = (f"прежняя передача от {_moment(dead[-1])} не дошла до закупки (ошибка фонового задания) — "
              "при повторе она будет закрыта") if dead else None
    live = tuple(line for line in covers if line.status != CANCELLED)
    whole = any(line.kind not in (TRANSFER, PART) or not _same_unit(line.unit, request.unit) for line in live)
    covered = request.quantity if whole else sum((line.quantity for line in live), Decimal("0"))
    remainder = request.quantity - covered
    if remainder <= 0:
        return RetransferPlan(
            Decimal("0"),
            f"Повторно в закупку не нужно: заявка {request.legacy_id} на {shown_quantity(request.quantity)} "
            f"{request.unit} уже в закупке — {describe(live)}",
            live,
        )
    return RetransferPlan(remainder, None, live, failed)


def pending_transfers(repository: object, request_ids: Sequence[UUID]) -> dict[UUID, list[PendingTransfer]]:
    getter = getattr(repository, "pending_procurement_transfers", None)
    if not callable(getter):
        raise ValidationError("Нет данных об очереди передач в закупку — повтор невозможен")
    return getter(request_ids)


CHANGED = "Передача изменилась — обновите заявку и повторите"


def guard_retransfer(
    request: Request, requests_repository: object, lookup: RetransferLookup, *,
    replace_failed: bool = False, now: datetime | None = None, actor: Actor | None = None,
    audit: object | None = None,
) -> Decimal:
    """The quantity a retransfer of ``request`` may send; refuses (ValidationError) when nothing is left to buy.

    A failed earlier transfer needs ``replace_failed`` (the person confirmed). It is closed in this transaction under a
    row lock, and only if exactly the dead letters the plan saw are still dead: one requeued meanwhile from «Системный
    журнал» is back in the queue and would buy the request a second time — then the repeat is refused."""
    pending = pending_transfers(requests_repository, [request.id]).get(request.id, [])  # outbox first, then lines
    plan = plan_retransfer(request, lookup.covers_for([request.id]).get(request.id, []), pending)
    if plan.reason:
        raise ValidationError(plan.reason)
    if plan.failed:
        if not replace_failed:
            raise ValidationError(f"Заявка {request.legacy_id}: {plan.failed}. Подтвердите повтор")
        closed = requests_repository.close_failed_transfers(request.id, now)  # type: ignore[attr-defined]
        if len(closed) != sum(1 for item in pending if item.dead):
            raise ValidationError(CHANGED)
        for message_id in closed:
            audit.add(AuditEvent(  # type: ignore[union-attr]
                id=uuid4(), aggregate_id=request.id, event_type="request.failed_transfer_replaced", actor=actor,
                occurred_at=now, details={"legacy_id": request.legacy_id, "outbox_message_id": str(message_id)},
            ))
    return plan.quantity


def with_quantity(line: ProcurementRequestedSnapshot, quantity: Decimal) -> ProcurementRequestedSnapshot:
    """The handoff event for ``quantity`` instead of the request's whole quantity (the sum follows the price)."""
    if quantity == line.calculated_quantity:
        return line
    return replace(
        line,
        calculated_quantity=quantity,
        calculated_sum=calculate_line_sum(line.calculated_price_with_vat, quantity),
    )
