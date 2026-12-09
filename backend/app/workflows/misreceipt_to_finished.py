"""«Перевести ошибочный приход в ГП» (08.12.2026): партии склада одного артикула, принятые материалом по ошибке (04.12:
34 партии PPM U.FL для 35К.М.35 КБ1 — их списывали руками и принимали актом FRX.26.000040), одной командой списываются
и принимаются в КБ готовой продукции актом с ГРН FRX/R&D (`allocate_production_act` через `accept_into_stock`).

Склад (Warehouse) и готовая продукция (Shipping) пишутся в ОДНОЙ транзакции: всё или ничего. Инварианты держат
ограничения базы (миграция 0259), а не исправления задним числом:

* штук сохраняется — акт приёмки принимает ровно Σ списанного: составной ключ (act_id, quantity) шапки на акт и
  (writeoff_id, lot_id, quantity) строки партии на её строку журнала СПИСАНИЯ; Σ строк = шапке сверяет `app.db_integrity`;
* повтор — id перевода выводится из ключа повтора (Idempotency-Key): второй такой же запрос ничего не пишет, тот же
  ключ с другим телом — отказ; ключ журнала `misreceipt:<перевод>:<партия>` уникален;
* партия в переводе одна раз (UNIQUE (перевод, партия)), акт — у одного перевода (UNIQUE act_id);
* версии партий и КБ сверяются с формой, строки партий — с `version_id_col`, строка КБ — SELECT … FOR UPDATE;
* по каждой партии — событие аудита со ссылкой на акт.

Отказ словами для кладовщика: партия под резервом (комплектация, «Со склада»), на удержании ОТК (входной контроль, карантин, брак),
давальческая, другого артикула или единицы, больше остатка; в КБ — больше, чем она ещё ждёт.

Обратное действие — «Отменить перевод в ГП» (руководитель, как «Откатить приёмку»): пока штуки акта не набраны в
отправку и после акта нет другой приёмки КБ, акт откатывается ходом «принято → в производстве» (`roll_back_act`), а
каждая партия получает возврат ровно своих штук с ключом `misreceipt-undo:…` (составной ключ return_id). Обычные
«Вернуть на склад», «Отменить последнее» и «Откатить приёмку» эти штуки не трогают."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
from typing import Annotated
from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from app.modules.shipping.application import (
    ConcurrentShippingUpdate, ShippingConflict, accept_into_stock, roll_back_act,
)
from app.modules.shipping.domain import GoodsState, MoveKind, ShippingValidationError
from app.modules.shipping.infrastructure import (
    FinishedGoodRow, FinishedGoodsActRow, FinishedGoodsMisreceiptLotRow, FinishedGoodsMisreceiptRow,
    SqlAlchemyFinishedGoodsRepository,
    SqlAlchemyShipmentRepository, SqlAlchemyShippingUnitOfWork,
)
from app.modules.warehouse.application import (
    MISRECEIPT_REASON_PREFIX, MISRECEIPT_SOURCE_PREFIX, MISRECEIPT_UNDO_PREFIX, ConcurrentWarehouseUpdate,
    ReturnWriteOffCommand, WriteOffCommand, return_writeoff, write_off,
)
from app.modules.warehouse.domain import StockLot, WarehouseValidationError
from app.modules.warehouse.infrastructure import StockLotRow, SqlAlchemyWarehouseRepository, SqlAlchemyWriteOffJournal
from app.shared.clock import moscow_now
from app.shared.events import AuditEvent
from app.shared.http_auth import Principal, section_allowed, warehouse_edit_principal, warehouse_view_principal
from app.shared.identity import Actor
from app.shared.persistence import SqlAlchemyAuditRepository, SqlAlchemyOutboxRepository

NAMESPACE = uuid5(NAMESPACE_URL, "erp-next:warehouse:misreceipt-to-finished")
EVENT = "warehouse.misreceipt_to_finished"
LOT_EVENT = "warehouse.misreceipt_lot_to_finished"
UNDO_EVENT = "warehouse.misreceipt_undone"
LOT_UNDO_EVENT = "warehouse.misreceipt_lot_returned"
REASON_LIMIT = 512  # warehouse_writeoffs.reason
QUALITY_HOLDS = {"IQH": "ждёт входного контроля ОТК", "QTN": "в карантине ОТК", "REJECTED": "забракована ОТК"}
ZERO = Decimal("0")


class MisreceiptRefused(ValueError):
    """Перевод невозможен — причины словами для кладовщика (HTTP 422); ничего не записано."""


class MisreceiptConflict(RuntimeError):
    """Перевод нельзя сделать или отменить в нынешнем состоянии (HTTP 409): ключ повтора занят другим переводом,
    перевод уже отменён, часть акта откачена; повтор того же действия не поможет. Ничего не записано."""


class MisreceiptStale(MisreceiptConflict):
    """Перевод изменился после загрузки окна (HTTP 409, `code: "stale"`): окно обновляется, действие можно повторить."""


def _plain(value: Decimal) -> str:
    return format(Decimal(value).normalize(), "f")


def _unit(value: str) -> str:
    return str(value or "").strip().casefold().rstrip(".")


def _article(value: str) -> str:
    return " ".join(str(value or "").split()).casefold()


def lot_hold(lot: StockLot) -> str:
    """Почему партию нельзя перевести в ГП, словами; "" — можно."""
    unit = f" {lot.unit}" if lot.unit else ""
    if lot.reserved > 0:
        return (f"Партия {lot.grn}: {_plain(lot.reserved)}{unit} в резерве (комплектация или «Со склада») — сначала "
                "снимите резерв")
    if lot.grn_contract_version is not None and lot.grn_category == "CSM":
        return f"Партия {lot.grn}: давальческий материал заказчика — в готовую продукцию не переводится"
    if lot.grn_contract_version is not None and lot.quality_state not in ("RELEASED", "NOT_REQUIRED"):
        state = QUALITY_HOLDS.get(str(lot.quality_state), "без решения ОТК")
        return f"Партия {lot.grn}: {state} — сначала решение ОТК"
    if lot.balance <= 0:
        return f"Партия {lot.grn}: остатка нет"
    return ""


class _SharedUnitOfWork:
    """Склад, журнал СПИСАНИЯ, готовая продукция, отправки и аудит в одной сессии. Вложенные команды (`write_off`,
    `return_writeoff`) входят в неё как в свою: их commit — только flush, фиксирует `sessions.begin()` сценария."""

    lock_projects = SqlAlchemyShippingUnitOfWork.lock_projects

    def __init__(self, session: Session):
        self.session = session
        self._locked_projects: set[str] = set()
        self.goods = SqlAlchemyFinishedGoodsRepository(session)
        self.shipments = SqlAlchemyShipmentRepository(session)
        self.warehouse = SqlAlchemyWarehouseRepository(session)
        self.writeoffs = SqlAlchemyWriteOffJournal(session)
        self.audit = SqlAlchemyAuditRepository(session)
        self.outbox = SqlAlchemyOutboxRepository(session)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def commit(self):
        self.session.flush()


# ── Перевод ─────────────────────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class SourceLot:
    lot_id: UUID
    expected_version: int
    quantity: Decimal


@dataclass(frozen=True)
class ConvertCommand:
    idempotency_key: str
    good_id: UUID
    good_version: int
    lots: tuple[SourceLot, ...]
    note: str
    actor: Actor
    now: datetime


@dataclass(frozen=True)
class ConvertResult:
    id: UUID
    version: int
    act_id: UUID
    grn: str
    quantity: Decimal
    project: str
    item_index: str
    replayed: bool = False
    # Перевод уже отменён: повтор того же ключа после отмены возвращает его нынешнее состояние.
    undone: bool = False


def misreceipt_id(idempotency_key: str) -> UUID:
    return uuid5(NAMESPACE, idempotency_key)


def fingerprint(command: ConvertCommand) -> str:
    body = {
        "good": [str(command.good_id), command.good_version], "note": command.note.strip(),
        "lots": sorted([str(item.lot_id), item.expected_version, _plain(item.quantity)] for item in command.lots),
        "actor": str(command.actor.id),
    }
    return sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _result(session: Session, row: FinishedGoodsMisreceiptRow, replayed: bool) -> ConvertResult:
    act = session.get(FinishedGoodsActRow, row.act_id)
    good = SqlAlchemyFinishedGoodsRepository(session).get(row.finished_good_id)
    return ConvertResult(row.id, row.version, row.act_id, act.grn, Decimal(row.quantity), good.project,
                         good.item_index, replayed, undone=row.undone_at is not None)


def convert(command: ConvertCommand, sessions: Callable[[], Session]) -> ConvertResult:
    """Списать партии и принять их штуки в КБ одним актом — всё в одной транзакции."""
    key = str(command.idempotency_key or "").strip()
    if not key:
        raise MisreceiptRefused("Не передан ключ повтора (Idempotency-Key)")
    if not command.lots:
        raise MisreceiptRefused("Не выбрано ни одной партии")
    if len({item.lot_id for item in command.lots}) != len(command.lots):
        raise MisreceiptRefused("Партия указана дважды")
    for item in command.lots:
        if not Decimal(item.quantity).is_finite() or Decimal(item.quantity) <= 0:
            raise MisreceiptRefused("Количество по каждой партии должно быть больше нуля")
    note = " ".join(str(command.note or "").split())
    operation = misreceipt_id(key)
    print_ = fingerprint(command)
    with sessions.begin() as session:
        uow = _SharedUnitOfWork(session)
        done = session.get(FinishedGoodsMisreceiptRow, operation)
        if done is not None:
            if done.fingerprint != print_:
                raise MisreceiptConflict("Этот ключ повтора уже использован для другого перевода — обновите окно")
            return _result(session, done, replayed=True)
        good = uow.goods.get(command.good_id)
        if good is None:
            raise KeyError("Позиция готовой продукции не найдена")
        if good.version != command.good_version:
            raise ConcurrentShippingUpdate(f"{good.project} {good.item_index}: КБ изменилась после загрузки окна — обновите его")
        lots: list[tuple[StockLot, Decimal]] = []
        # Партии списываются (блокируются строки) всегда в одном порядке — по id: два перевода с общими партиями в
        # разном порядке иначе ждут друг друга (взаимная блокировка на PostgreSQL). Порядок кладовщика — `position`.
        order = {item.lot_id: index for index, item in enumerate(command.lots, start=1)}
        for item in sorted(command.lots, key=lambda entry: str(entry.lot_id)):
            lot = uow.warehouse.get(item.lot_id)
            if lot is None:
                raise KeyError("Складская партия не найдена")
            if lot.version != item.expected_version:
                raise ConcurrentWarehouseUpdate(f"Партия {lot.grn} изменилась после загрузки окна — обновите его")
            lots.append((lot, Decimal(item.quantity)))
        problems: list[str] = []
        if len({_article(lot.article) for lot, _ in lots}) > 1:
            problems.append("Партии разных артикулов: " + ", ".join(f"{lot.grn} — {lot.article}" for lot, _ in lots)
                            + " — переводите партии одного артикула")
        for lot, quantity in lots:
            hold = lot_hold(lot)
            if hold:
                problems.append(hold)
            elif quantity > lot.available:
                problems.append(f"Партия {lot.grn}: остаток {_plain(lot.available)} {lot.unit}, а переводите {_plain(quantity)}")
            if _unit(lot.unit) != _unit(good.unit):
                problems.append(f"Партия {lot.grn} учитывается в «{lot.unit}», КБ — в «{good.unit}»: количество не переносится")
        total = sum((quantity for _, quantity in lots), ZERO)
        waiting = max(good.ordered - good.accepted, ZERO)
        if total > waiting:
            problems.append(f"{good.project} {good.item_index} ждёт ещё {_plain(waiting)} {good.unit}, а переводите "
                            f"{_plain(total)} — уменьшите количество, лишнее останется на партии")
        if problems:
            raise MisreceiptRefused("; ".join(problems))

        shown = sorted(lots, key=lambda entry: order[entry[0].id])  # как выбрал кладовщик
        grns = ", ".join(lot.grn for lot, _ in shown)
        accept_into_stock(
            uow, good, total, received_at=command.now.date(), actor=command.actor, now=command.now, limit=None,
            reason=f"{MISRECEIPT_REASON_PREFIX}: партии склада {grns}"[:2000], id_seed=operation,
        )
        move_id = uuid5(operation, f"{good.id}:{MoveKind.ACCEPT.value}:{GoodsState.PRODUCTION.value}")
        session.flush()
        act = session.get(FinishedGoodsActRow, uuid5(move_id, "acceptance-act"))
        if act is None or Decimal(act.quantity) != total:
            raise RuntimeError("Акт приёмки перевода не записан")
        series = list(dict.fromkeys(lot.series.strip() for lot, _ in shown if lot.series.strip()))
        act.quality_basis = (f"Перевод ошибочного прихода в ГП: партии склада {grns}"
                             + (f"; партии поставщика {', '.join(series)}" if series else ""))[:2000]
        reason = f"{MISRECEIPT_REASON_PREFIX} {good.project} {good.item_index}, акт {act.grn}" + (f": {note}" if note else "")
        reason = reason[:REASON_LIMIT]
        session.add(FinishedGoodsMisreceiptRow(
            id=operation, version=1, finished_good_id=good.id, act_id=act.id, article=shown[0][0].article,
            quantity=total, reason=reason, fingerprint=print_, actor=command.actor.name, actor_id=command.actor.id,
            created_at=command.now,
        ))
        session.flush()
        for lot, quantity in lots:  # в порядке блокировки (id)
            position = order[lot.id]
            writeoff_id = uuid5(operation, f"writeoff:{lot.id}")
            write_off(WriteOffCommand(
                lot_id=lot.id, expected_version=lot.version, quantity=quantity, purpose=good.project, reason=reason,
                actor=command.actor, now=command.now, writeoff_id=writeoff_id,
                source_key=f"{MISRECEIPT_SOURCE_PREFIX}{operation}:{lot.id}",
            ), uow)
            session.flush()
            session.add(FinishedGoodsMisreceiptLotRow(
                id=uuid5(operation, f"lot:{lot.id}"), misreceipt_id=operation, lot_id=lot.id, position=position,
                grn=lot.grn, series=lot.series.strip(), quantity=quantity, writeoff_id=writeoff_id,
            ))
            uow.audit.add(AuditEvent(
                id=uuid5(operation, f"event:{lot.id}"), aggregate_id=lot.id, event_type=LOT_EVENT, actor=command.actor,
                occurred_at=command.now, details={
                    "misreceipt_id": str(operation), "act_id": str(act.id), "act_grn": act.grn,
                    "project": good.project, "item_index": good.item_index, "quantity": _plain(quantity),
                    "grn": lot.grn, "series": lot.series.strip(), "writeoff_id": str(writeoff_id),
                },
            ))
        uow.audit.add(AuditEvent(
            id=uuid5(operation, "event"), aggregate_id=operation, event_type=EVENT, actor=command.actor,
            occurred_at=command.now, details={
                "idempotency_key": key, "act_id": str(act.id), "act_grn": act.grn, "good_id": str(good.id),
                "project": good.project, "item_index": good.item_index, "quantity": _plain(total),
                "lots": [[lot.grn, _plain(quantity)] for lot, quantity in shown], **({"note": note} if note else {}),
            },
        ))
        session.flush()
        return ConvertResult(operation, 1, act.id, act.grn, total, good.project, good.item_index)


# ── Отмена ──────────────────────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class UndoCommand:
    misreceipt_id: UUID
    expected_version: int
    reason: str
    actor: Actor
    now: datetime


def undo(command: UndoCommand, sessions: Callable[[], Session]) -> ConvertResult:
    """Акт перевода — снова «в производстве», каждой партии — возврат ровно её штук. Повтор той же отмены (та же
    причина) ничего не пишет; отменённый перевод с другой причиной — отказ."""
    reason = " ".join(str(command.reason or "").split())
    if not reason:
        raise MisreceiptRefused("Укажите причину отмены перевода")
    with sessions.begin() as session:
        uow = _SharedUnitOfWork(session)
        head = session.get(FinishedGoodsMisreceiptRow, command.misreceipt_id)
        if head is None:
            raise KeyError("Перевод в ГП не найден")
        if head.undone_at is not None:
            if head.undo_reason == reason and head.undone_by_id == command.actor.id:
                return _result(session, head, replayed=True)
            raise MisreceiptConflict("Перевод уже отменён")
        if head.version != command.expected_version:
            raise MisreceiptStale("Перевод изменился после загрузки окна — обновите его")
        good = uow.goods.get(head.finished_good_id)
        uow.lock_projects([good.project])
        good = uow.goods.get(head.finished_good_id)  # после блокировки проекта: упаковка могла успеть взять штуки
        acts = uow.goods.acts([good.id]).get(good.id, ())
        index = next((number for number, act in enumerate(acts) if act.id == head.act_id), None)
        if index is None:
            raise RuntimeError("Акт перевода не найден")
        act = acts[index]
        if act.net != Decimal(head.quantity):
            raise MisreceiptConflict(f"{act.grn}: часть штук акта уже откачена — отмена перевода невозможна")
        seed = uuid5(head.id, f"undo:v{head.version}")
        roll_back_act(uow, good, acts, index, reason=f"Отмена перевода ошибочного прихода в ГП: {reason}",
                      actor=command.actor, now=command.now, seed=seed)
        lines = session.scalars(select(FinishedGoodsMisreceiptLotRow).where(
            FinishedGoodsMisreceiptLotRow.misreceipt_id == head.id).order_by(FinishedGoodsMisreceiptLotRow.position)).all()
        for line in lines:
            lot = uow.warehouse.get(line.lot_id)
            return_id = uuid5(head.id, f"return:{line.lot_id}")
            return_writeoff(ReturnWriteOffCommand(
                lot_id=line.lot_id, expected_version=lot.version, quantity=Decimal(line.quantity), source=good.project,
                reason=f"отмена перевода в ГП, акт {act.grn}: {reason}"[:REASON_LIMIT - 10], actor=command.actor,
                now=command.now, source_key=f"{MISRECEIPT_UNDO_PREFIX}{head.id}:{line.lot_id}", writeoff_id=return_id,
            ), uow)
            session.flush()
            line.return_id = return_id
            uow.audit.add(AuditEvent(
                id=uuid5(seed, f"event:{line.lot_id}"), aggregate_id=line.lot_id, event_type=LOT_UNDO_EVENT,
                actor=command.actor, occurred_at=command.now, details={
                    "misreceipt_id": str(head.id), "act_grn": act.grn, "quantity": _plain(Decimal(line.quantity)),
                    "grn": line.grn, "return_id": str(return_id), "reason": reason,
                },
            ))
        head.undone_at, head.undone_by, head.undone_by_id, head.undo_reason = (
            command.now, command.actor.name, command.actor.id, reason)
        head.version = head.version + 1
        uow.audit.add(AuditEvent(
            id=uuid5(seed, "event"), aggregate_id=head.id, event_type=UNDO_EVENT, actor=command.actor,
            occurred_at=command.now, details={"act_grn": act.grn, "quantity": _plain(Decimal(head.quantity)),
                                              "project": good.project, "item_index": good.item_index, "reason": reason},
        ))
        session.flush()
        return ConvertResult(head.id, head.version, act.id, act.grn, Decimal(head.quantity), good.project,
                             good.item_index, undone=True)


# ── Что видит окно ──────────────────────────────────────────────────────────────────────────────────────────────


def _lot_view(lot: StockLot) -> dict:
    return {
        "id": str(lot.id), "version": lot.version, "grn": lot.grn, "package": lot.package, "warehouse": lot.warehouse,
        "storage_location": lot.storage_location, "article": lot.article, "maker_article": lot.maker_article,
        "name": lot.name, "series": lot.series,
        "unit": lot.unit, "balance": _plain(lot.balance), "reserved": _plain(lot.reserved),
        "available": _plain(lot.available), "hold": lot_hold(lot),
    }


def _project_key(value: str) -> str:
    return "".join(str(value or "").split()).casefold()


def window(lot_id: UUID, project: str, sessions: Callable[[], Session]) -> dict:
    """Окно перевода у партии: она и остальные партии того же артикула с остатком, её прежние переводы, проекты с КБ,
    которые ещё ждут штук, и КБ выбранного проекта. Проект ищется без учёта регистра и пробелов; `project_found` —
    нашёлся ли он среди проектов, чьи КБ ждут штук. Партии артикула читаются одним запросом, проекты — одним."""
    with sessions() as session:
        warehouse = SqlAlchemyWarehouseRepository(session)
        goods = SqlAlchemyFinishedGoodsRepository(session)
        lot = warehouse.get(lot_id)
        if lot is None:
            raise KeyError("Складская партия не найдена")
        rows = session.scalars(select(StockLotRow).where(
            StockLotRow.article == lot.article, StockLotRow.inbound > StockLotRow.written_off, StockLotRow.id != lot.id,
        ).order_by(StockLotRow.grn, StockLotRow.package)).all()
        # Строки уже в сессии: get берёт их из карты идентичности, без запроса на каждую партию.
        siblings = [item for item in (warehouse.get(row.id) for row in rows)
                    if item is not None and _unit(item.unit) == _unit(lot.unit)]
        conversions = []
        for head, line in session.execute(select(FinishedGoodsMisreceiptRow, FinishedGoodsMisreceiptLotRow).join(
            FinishedGoodsMisreceiptLotRow, FinishedGoodsMisreceiptLotRow.misreceipt_id == FinishedGoodsMisreceiptRow.id,
        ).where(FinishedGoodsMisreceiptLotRow.lot_id == lot.id).order_by(FinishedGoodsMisreceiptRow.created_at)):
            act = session.get(FinishedGoodsActRow, head.act_id)
            good = goods.get(head.finished_good_id)
            conversions.append({
                "id": str(head.id), "version": head.version, "act_grn": act.grn, "project": good.project,
                "item_index": good.item_index, "unit": good.unit, "quantity": _plain(Decimal(head.quantity)),
                "lot_quantity": _plain(Decimal(line.quantity)),
                "lots": session.scalar(select(func.count()).select_from(FinishedGoodsMisreceiptLotRow).where(
                    FinishedGoodsMisreceiptLotRow.misreceipt_id == head.id)),
                "created_at": head.created_at.isoformat(), "actor": head.actor, "reason": head.reason,
                "undone_at": head.undone_at.isoformat() if head.undone_at else None, "undo_reason": head.undo_reason,
            })
        projects = sorted(set(session.scalars(select(FinishedGoodRow.project).where(
            FinishedGoodRow.ordered > FinishedGoodRow.accepted).distinct()).all()))
        wanted = _project_key(project)
        found = next((item for item in projects if _project_key(item) == wanted), None) if wanted else None
        rows_goods = [good for good in goods.for_project(found) if good.ordered > good.accepted] if found else []
    return {
        "lot": _lot_view(lot), "siblings": [_lot_view(item) for item in siblings], "conversions": conversions,
        "projects": projects, "project": found or "", "project_found": bool(found) if wanted else None,
        "goods": [{"id": str(good.id), "version": good.version, "project": good.project, "item_index": good.item_index,
                   "name": good.name, "article": good.article, "unit": good.unit, "ordered": _plain(good.ordered),
                   "accepted": _plain(good.accepted), "waiting": _plain(good.ordered - good.accepted)}
                  for good in rows_goods],
    }


def source_batches(sources: list[dict], limit: int = 3) -> str:
    """Партии поставщика источников для этикетки ГП: до `limit` штук через запятую, иначе первые и «ещё N»."""
    series = list(dict.fromkeys(str(item.get("series") or "").strip() for item in sources if str(item.get("series") or "").strip()))
    if len(series) <= limit:
        return ", ".join(series)
    return ", ".join(series[:limit - 1]) + f" и ещё {len(series) - limit + 1}"


# ── HTTP ────────────────────────────────────────────────────────────────────────────────────────────────────────


router = APIRouter(prefix="/api/stock/to-finished", tags=["warehouse"])
Quantity = Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=6)]
GOODS_EDIT_DENIED = "Перевод создаёт акт приёмки ГП: нужен раздел «Отгрузка — склад» на правку"
GOODS_VIEW_DENIED = "Окно показывает КБ готовой продукции: нужен раздел «Отгрузка — склад»"
# Отмена двигает ГП назад «принято → в производстве», как «Откатить приёмку» — только руководитель (координатор 08.12).
UNDO_DENIED = "Отменить перевод может руководитель — как «Откатить приёмку»"
RETRY_LATER = "Эти партии сейчас правит другая операция — повторите действие"
RETRY_SQLSTATES = {"40P01", "40001"}  # deadlock_detected, serialization_failure
STALE_CODE = "stale"


class _Stale(Exception):
    """Версии из окна устарели: окно обновляется и действие повторяют (`_answer` отвечает 409 с `code: "stale"`)."""


class SourceLotPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lot_id: UUID
    version: int = Field(ge=1)
    quantity: Quantity


class ConvertPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    good_id: UUID
    good_version: int = Field(ge=1)
    lots: list[SourceLotPayload] = Field(min_length=1, max_length=200)
    note: str = Field(default="", max_length=300)


class UndoPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1)
    reason: str = Field(min_length=1, max_length=300)


def _sessions(request: Request) -> Callable[[], Session]:
    factory = getattr(request.app.state, "shipping_uow_factory", None)
    sessions = getattr(factory(), "session_factory", None) if factory is not None else None
    if not callable(sessions):
        raise HTTPException(status_code=503, detail="База ERP не настроена")
    return sessions


def _editor(principal: Principal) -> None:
    if principal.service or not section_allowed(principal, ("shipping_goods",), "edit"):
        raise HTTPException(status_code=403, detail=GOODS_EDIT_DENIED)


def can_convert(principal: Principal) -> bool:
    return not principal.service and section_allowed(principal, ("warehouse",), "edit") \
        and section_allowed(principal, ("shipping_goods",), "edit")


def can_undo(principal: Principal) -> bool:
    """Как «Откатить приёмку» (`shipping/api.py`): полный доступ, не токен API."""
    return principal.full_access and not principal.service


def _run(operation):
    try:
        return operation()
    except (MisreceiptRefused, WarehouseValidationError, ShippingValidationError) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except (MisreceiptStale, ConcurrentWarehouseUpdate, ConcurrentShippingUpdate) as error:
        raise _Stale(str(error)) from error
    except (MisreceiptConflict, ShippingConflict) as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except (IntegrityError, StaleDataError) as error:
        raise _Stale("Данные изменились: обновите окно") from error
    except DBAPIError as error:
        state = getattr(error.orig, "sqlstate", None) or getattr(error.orig, "pgcode", None)
        if state in RETRY_SQLSTATES:
            raise _Stale(RETRY_LATER) from error
        raise
    except KeyError as error:
        raise HTTPException(status_code=404, detail=str(error.args[0] if error.args else error)) from error


def _answer(build):
    """409 с `code: "stale"` — данные окна устарели, повтор после обновления поможет; остальные 409 — отказ по делу."""
    try:
        return build()
    except _Stale as error:
        return JSONResponse(status_code=409, content={"detail": str(error), "code": STALE_CODE})


def _converted(result: ConvertResult) -> dict:
    return {"id": str(result.id), "version": result.version, "act_id": str(result.act_id), "grn": result.grn,
            "quantity": _plain(result.quantity), "project": result.project, "item_index": result.item_index,
            "replayed": result.replayed, "undone": result.undone}


@router.get("/lots/{lot_id}")
def misreceipt_window(
    lot_id: UUID, request: Request, principal: Annotated[Principal, Depends(warehouse_view_principal)],
    project: str = Query(default="", max_length=255),
) -> dict:
    """Окно перевода: проекты и КБ готовой продукции — только с разделом «Отгрузка — склад»; `can_convert` /
    `can_undo` — что этому сотруднику можно в окне."""
    if not section_allowed(principal, ("shipping_goods",), "view"):
        raise HTTPException(status_code=403, detail=GOODS_VIEW_DENIED)
    return _answer(lambda: {**_run(lambda: window(lot_id, project, _sessions(request))),
                            "can_convert": can_convert(principal), "can_undo": can_undo(principal)})


@router.post("")
def convert_misreceipt(
    payload: ConvertPayload, request: Request,
    principal: Annotated[Principal, Depends(warehouse_edit_principal)],
    now: Annotated[datetime, Depends(moscow_now)],
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=255)],
) -> dict:
    """Списать партии и принять их штуки в КБ одним актом ГП; 422 — причины отказа словами, 409 — данные изменились."""
    _editor(principal)
    return _answer(lambda: _converted(_run(lambda: convert(ConvertCommand(
        idempotency_key=idempotency_key, good_id=payload.good_id, good_version=payload.good_version,
        lots=tuple(SourceLot(item.lot_id, item.version, item.quantity) for item in payload.lots), note=payload.note,
        actor=principal.actor, now=now,
    ), _sessions(request)))))


@router.post("/{misreceipt_id}/undo")
def undo_misreceipt(
    misreceipt_id: UUID, payload: UndoPayload, request: Request,
    principal: Annotated[Principal, Depends(warehouse_edit_principal)],
    now: Annotated[datetime, Depends(moscow_now)],
) -> dict:
    """«Отменить перевод в ГП»: руководитель, пока штуки акта не набраны в отправку и после него нет приёмки КБ."""
    if not can_undo(principal):
        raise HTTPException(status_code=403, detail=UNDO_DENIED)
    return _answer(lambda: _converted(_run(lambda: undo(UndoCommand(
        misreceipt_id=misreceipt_id, expected_version=payload.version, reason=payload.reason, actor=principal.actor,
        now=now,
    ), _sessions(request)))))
