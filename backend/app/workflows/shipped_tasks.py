"""Задание цеха закрывается по отгрузке (владелец 03.12.2026: ПЗ-0022 «опоздание 42 дн», хотя изделия давно отгружены).

Правило покрытия — «КБ уехала целиком» (`FinishedGood.shipped_out`; очередь ОТК вдобавок раздаёт отгруженное заданиям
КБ по очереди сдачи, `production.api.shipped_task_ids` — здесь этого нет):
по готовой продукции КБ отгружено (`sent`: отправки «Отгружена»/«Закрыта», «до ERP») не меньше заказанного, заказ
известен. Тогда каждое «Запущено» задание этой КБ (`kit_stage_key` проекта и КБ), запущенное до отгрузки, становится
«Выполнено» с основанием «отгрузка» (0239): момент — отгрузка, закрывшая КБ (введённая дата отгрузки, иначе
момент записи — `shipped_moment`), автор — кто отгрузил. «Выполнено» и
«Отменено» не трогаются, частичная отгрузка не закрывает ничего, задание, запущенное уже после отгрузки КБ (переделка),
остаётся в работе.

* Отгрузка: shipping в той же транзакции пишет `shipping.goods_shipped_out` (только на переходе «не целиком →
  целиком»), `dispatch_next_goods_shipped_out` в `outbox_worker` закрывает задания пишущей единицей работы
  производства — с замком ресурсов, как любой переход задания; повтор сообщения ничего не меняет.
* Уже отгруженное: `python -m app.workflows.shipped_tasks [--apply]` — без `--apply` только список: какие «Запущено»
  задания покрыты отгрузками и что получат (автор — ход «Отгружено» журнала ГП, после которого КБ уехала целиком;
  момент — его время, а у отгрузки с введённой датой — эта дата), какие нет и почему. С `--apply` пишет тем же путём.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from sqlalchemy import select

from app.modules.production.domain import ProductionStatus, ProductionTask, ProductionValidationError
from app.modules.production.plan import kit_stage_key
from app.modules.shipping.application import GOODS_SHIPPED_OUT_TOPIC, shipped_moment
from app.modules.shipping.domain import FinishedGood, GoodMove, GoodsState, MoveKind
from app.shared.clock import SHOP_TZ, as_utc, shop_now
from app.shared.events import AuditEvent
from app.shared.persistence import OutboxMessageRow
from app.shared.identity import Actor

DONE_EVENT = "production.done"
BASIS = "shipment"
ZERO = Decimal("0")
# Автор аудита дозаписи, если ход ГП записан без id человека (до ERP, импорт): имя — из хода.
BACKFILL_ACTOR_ID = uuid5(NAMESPACE_URL, "erp-next:production:shipped-tasks-backfill")


class PoisonShippedOutMessage(RuntimeError):
    def __init__(self, message_id: UUID, reason: str):
        super().__init__(reason)
        self.message_id = message_id


# ── правило ─────────────────────────────────────────────────────────────────────────────────────────────────────────


def _total(goods: Iterable[FinishedGood]) -> tuple[Decimal, Decimal]:
    goods = tuple(goods)
    return sum((good.ordered for good in goods), ZERO), sum((good.sent for good in goods), ZERO)


def shipped_out(goods: Iterable[FinishedGood]) -> bool:
    """КБ (все строки ГП с её ключом) уехала целиком: отгружено не меньше заказанного, заказ известен."""
    ordered, sent = _total(goods)
    return ordered > 0 and sent >= ordered


def _shipped_delta(move: GoodMove) -> Decimal:
    if move.to_state is GoodsState.SHIPPED:  # отгрузка или исправление позиции (0272): штуки уехали с этой КБ
        return Decimal(move.quantity)
    if move.from_state is GoodsState.SHIPPED:  # откат «Отгружено» руководителем или исправление на другую КБ
        return -Decimal(move.quantity)
    return ZERO


def covering_move(goods: Sequence[FinishedGood], moves: Iterable[GoodMove]) -> GoodMove | None:
    """Ход «Отгружено» журнала ГП, после которого КБ уехала целиком и больше не откатывалась; None — КБ не уехала
    целиком или журнал этого не показывает."""
    ordered, _ = _total(goods)
    if not shipped_out(goods):
        return None
    ids = {good.id for good in goods}
    mine = sorted((move for move in moves if move.finished_good_id in ids),
                  key=lambda move: (as_utc(move.occurred_at), move.kind is not MoveKind.SHIP))
    total, crossing = ZERO, None
    for move in mine:
        before = total
        total += _shipped_delta(move)
        if before < ordered <= total:
            crossing = move
        elif total < ordered:
            crossing = None
    return crossing if total >= ordered else None


def _key(task: ProductionTask) -> str:
    return kit_stage_key(task.project, task.item)


def _close(uow, task: ProductionTask, at: datetime, actor: Actor, details: dict) -> ProductionTask:
    closed = task.close_by_shipment(at=at, by=actor.name)
    uow.production.add(closed)
    # Событие «Выполнено» с основанием: откат теста и журнал задания читают из него момент, автора и основание.
    uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=task.id, event_type=DONE_EVENT, actor=actor, occurred_at=at,
                             details={"basis": BASIS, **details}))
    return closed


def close_shipped_out(uow, project: str, item_index: str, *, at: datetime, actor: Actor, details: dict) -> list[ProductionTask]:
    """КБ уехала целиком в момент `at`: её «Запущено» задания, запущенные до `at`, — «Выполнено» по отгрузке.
    КБ, которая уже не уехала целиком (откат «Отгружено»), не закрывает ничего. Фиксирует вызывающий."""
    uow.production.lock_projects(projects=(project,))
    key = kit_stage_key(project, item_index)
    goods = [good for good in uow.goods.for_project(project) if kit_stage_key(good.project, good.item_index) == key]
    if not shipped_out(goods):
        return []
    return [
        _close(uow, task, at, actor, details)
        for task in sorted(uow.production.for_project(project), key=lambda item: item.number)
        if task.status is ProductionStatus.RUNNING and _key(task) == key and as_utc(task.created_at) <= as_utc(at)
    ]


# ── сообщение отгрузки ──────────────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ShippedOut:
    project: str
    item_index: str
    at: datetime
    actor: Actor
    details: dict


def _event(payload: dict) -> ShippedOut:
    project, item_index = str(payload["project"] or "").strip(), str(payload["item_index"] or "").strip()
    name = str(payload["actor_name"] or "").strip()
    if not project or not item_index or not name:
        raise ValueError("нет проекта, КБ или того, кто отгрузил")
    at = datetime.fromisoformat(str(payload["shipped_at"]))
    actor = Actor(id=UUID(str(payload["actor_id"])), name=name, department=str(payload.get("actor_department") or ""))
    return ShippedOut(project, item_index, at, actor, {
        "shipment_id": str(UUID(str(payload["shipment_id"]))), "good_id": str(UUID(str(payload["good_id"]))),
    })


@dataclass(frozen=True)
class ShippedOutOutcome:
    message_id: UUID
    closed: tuple[str, ...]


def goods_shipped_out_pending(sessions, now: datetime) -> bool:
    """Есть ли сообщение «КБ уехала целиком» к обработке — простое чтение, без замков: пустой опрос очереди не берёт
    замок ресурсов производства."""
    with sessions() as session:
        return session.scalar(select(OutboxMessageRow.id).where(
            OutboxMessageRow.topic == GOODS_SHIPPED_OUT_TOPIC,
            OutboxMessageRow.published_at.is_(None),
            OutboxMessageRow.dead_lettered_at.is_(None),
            OutboxMessageRow.next_attempt_at.is_(None) | (OutboxMessageRow.next_attempt_at <= now),
        ).limit(1)) is not None


def dispatch_next_goods_shipped_out(
    now: datetime, uow_factory: Callable[[], object], *, pending: Callable[[], bool] | None = None,
) -> ShippedOutOutcome | None:
    """Одно сообщение «КБ уехала целиком»: закрытие заданий и отметка «обработано» — одной транзакцией, поэтому
    повтор того же сообщения не закрывает второй раз. Испорченное сообщение — в карантин, без записи. `pending` —
    проверка очереди без замков: нет сообщения — единица работы (и замок ресурсов) не открывается."""
    if pending is not None and not pending():
        return None
    uow = uow_factory()
    failure = ""
    with uow:
        message = uow.outbox.next_unpublished(GOODS_SHIPPED_OUT_TOPIC, now)
        if message is None:
            return None
        try:
            event = _event(dict(message.payload))
        except (KeyError, TypeError, ValueError) as error:
            uow.outbox.mark_failed(message.id, now, f"Некорректное сообщение отгрузки КБ: {error}", max_attempts=1)
            uow.commit()
            raise PoisonShippedOutMessage(message.id, str(error)) from error
        try:
            closed = close_shipped_out(uow, event.project, event.item_index, at=event.at, actor=event.actor,
                                       details=event.details)
        except ProductionValidationError as error:
            failure = str(error)
        else:
            uow.outbox.mark_published(message.id, now)
            uow.commit()
            return ShippedOutOutcome(message.id, tuple(task.number for task in closed))
    with uow_factory() as retry:
        retry.outbox.mark_failed(message.id, now, failure, max_attempts=1)
        retry.commit()
    raise PoisonShippedOutMessage(message.id, failure)


# ── уже отгруженное: проверка и запись ──────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class BackfillRow:
    task_id: UUID
    number: str
    project: str
    item: str
    quantity: int
    ordered: Decimal
    sent: Decimal
    at: datetime | None = None
    by: str = ""
    shipment: str = ""
    # Пусто — задание закрывается по отгрузке; иначе — почему нет.
    reason: str = ""

    @property
    def closes(self) -> bool:
        return not self.reason


def _number(value: Decimal) -> str:
    return format(Decimal(value).normalize(), "f")


def _plan(uow) -> tuple[list[BackfillRow], dict[UUID, tuple[ProductionTask, GoodMove, datetime]]]:
    from app.modules.shipping.infrastructure import SqlAlchemyShipmentRepository

    running = uow.production.with_status(ProductionStatus.RUNNING)
    shipments = SqlAlchemyShipmentRepository(uow.session)
    rows: list[BackfillRow] = []
    closing: dict[UUID, tuple[ProductionTask, GoodMove, datetime]] = {}
    goods_of: dict[str, list[FinishedGood]] = {}
    moves_of: dict[str, list[GoodMove]] = {}
    for task in sorted(running, key=lambda item: item.number):
        project = kit_stage_key(task.project, "")
        if project not in goods_of:
            goods_of[project] = uow.goods.for_project(task.project)
            moves_of[project] = uow.goods.moves_for_project(task.project, limit=1_000_000)
        goods = [good for good in goods_of[project] if kit_stage_key(good.project, good.item_index) == _key(task)]
        ordered, sent = _total(goods)
        row = BackfillRow(task.id, task.number, task.project, task.item, task.quantity, ordered, sent)
        if not goods:
            rows.append(_with(row, reason="КБ нет в готовой продукции"))
            continue
        if not shipped_out(goods):
            rows.append(_with(row, reason=f"КБ отгружена не целиком: {_number(sent)} из {_number(ordered)}"))
            continue
        move = covering_move(goods, moves_of[project])
        if move is None:
            rows.append(_with(row, reason="в журнале ГП нет отгрузки, после которой КБ уехала целиком"))
            continue
        shipment = shipments.get(move.shipment_id) if move.shipment_id else None
        # Исправление позиции (0272) приносит КБ уже уехавшие штуки: момент — отгрузки той отправки, а не исправления.
        recorded = move.occurred_at if move.kind is not MoveKind.REASSIGN else max(
            (item.occurred_at for item in moves_of[project] if item.kind is MoveKind.SHIP and item.shipment_id == move.shipment_id),
            default=move.occurred_at, key=as_utc)
        at = shipped_moment(shipment.shipped_at if shipment else None, recorded)
        row = _with(row, at=at, by=move.actor, shipment=shipment.number if shipment else "до ERP")
        if as_utc(task.created_at) > as_utc(at):
            rows.append(_with(row, reason="задание запущено уже после отгрузки КБ"))
            continue
        if not str(move.actor or "").strip():
            rows.append(_with(row, reason="у хода отгрузки нет автора"))
            continue
        rows.append(row)
        closing[task.id] = (task, move, at)
    return rows, closing


def _with(row: BackfillRow, **values) -> BackfillRow:
    return replace(row, **values)


def backfill(uow_factory: Callable[[], object], now: datetime, *, apply: bool) -> list[BackfillRow]:
    """«Запущено» задания и их покрытие отгрузками; `apply` — закрыть покрытые тем же путём, что и сообщение отгрузки."""
    with uow_factory() as uow:
        if apply:
            # Все проекты — одним замком до чтения: задания и ГП читаются уже под ним.
            projects = sorted({task.project for task in uow.production.with_status(ProductionStatus.RUNNING)})
            if projects:
                uow.production.lock_projects(projects=projects)
            # Перечитать под замком: задание, закрытое обработчиком очереди до замка, уже не «Запущено».
            uow.session.expire_all()
        rows, closing = _plan(uow)
        if apply and closing:
            for task, move, at in closing.values():
                current = uow.production.get(task.id)
                if current is None or current.status is not ProductionStatus.RUNNING:
                    rows = [_with(row, reason="уже не «Запущено» — закрыто до записи") if row.task_id == task.id else row
                            for row in rows]
                    continue
                task = current
                actor = Actor(id=move.actor_id or BACKFILL_ACTOR_ID, name=move.actor.strip(), department="")
                _close(uow, task, at, actor, {
                    "backfill": True, "recorded_at": now.isoformat(),
                    "shipment_id": str(move.shipment_id) if move.shipment_id else None,
                    "good_id": str(move.finished_good_id),
                })
            uow.commit()
    return rows


def _moment(value: datetime | None) -> str:
    return as_utc(value).astimezone(SHOP_TZ).strftime("%d.%m.%Y %H:%M") if value is not None else "—"


def format_rows(rows: Sequence[BackfillRow], *, applied: bool) -> str:
    closes = [row for row in rows if row.closes]
    kept = [row for row in rows if not row.closes]
    mark = "закрыто" if applied else "закрыть"
    out = [f"«Запущено» заданий: {len(rows)}; покрыты отгрузками: {len(closes)}."]
    for row in closes:
        out.append(
            f"  {mark}: {row.number} · {row.project} {row.item} · {row.quantity} шт · заказ {_number(row.ordered)}, "
            f"отгружено {_number(row.sent)} → «Выполнено» по отгрузке {_moment(row.at)}, {row.by}, отправка {row.shipment}"
        )
    for row in kept:
        out.append(f"  остаётся: {row.number} · {row.project} {row.item} · {row.quantity} шт — {row.reason}")
    if not applied:
        out.append("Проверка без записи. Закрыть — та же команда с --apply.")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Закрыть по отгрузке «Запущено» задания, чья КБ уже уехала целиком. Без --apply только показывает.",
    )
    parser.add_argument("--apply", action="store_true", help="записать (без флага — проверка без записи)")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    url = os.getenv("ERP_DATABASE_URL", "").strip()
    if not url:
        print("Задайте ERP_DATABASE_URL (та же база, что у приложения)", file=sys.stderr)
        return 2
    from types import SimpleNamespace

    from app.database import configure_database

    holder = SimpleNamespace(state=SimpleNamespace())
    engine = configure_database(holder, url)
    try:
        rows = backfill(holder.state.production_uow_factory, shop_now(), apply=args.apply)
    finally:
        engine.dispose()
    print(format_rows(rows, applied=args.apply))
    return 0


if __name__ == "__main__":
    sys.exit(main())
