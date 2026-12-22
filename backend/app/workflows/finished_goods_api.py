"""Регистр готовой продукции по HTTP (workflows/finished_goods.py): «Из производства», приёмка пакетом и одной КБ,
сквозной статус проекта по КБ.

Читают раздел «Отгрузка» или «Отгрузка — склад» (просмотр); принимает склад — «Отгрузка — склад» на правку, как
прежнее «Принять» и сдача коробки в ГП. Токен API сюда не проходит (гейты не называют его область)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.modules.shipping.api import _good_result as _base_good_result, _number, _run, correction_note
from app.modules.shipping.domain import GOODS_STATE_LABELS, MOVE_KIND_LABELS, GoodsState, LotOrigin
from app.modules.shipping.infrastructure import SqlAlchemyItemCorrectionRepository
from app.shared.clock import moscow_now
from app.shared.http_auth import Principal, shipping_view_principal, shipping_warehouse_principal

from .finished_goods import (
    AcceptBatchCommand,
    AcceptLine,
    AcceptOneCommand,
    BeyondTasksNotConfirmed,
    accept_batch,
    accept_one,
    flow_uow_factory,
    from_production,
    project_status,
)
from .finished_stock import ReceiveStockLotCommand, StockLotView, receive_stock_lot, stock_items, stock_lots

router = APIRouter(prefix="/api/shipping", tags=["shipping"])
Quantity = Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=6)]


def _good_result(good):
    from .receiving_stock import GRN_FIELDS, json_value
    return {**_base_good_result(good), **{name: json_value(getattr(good, name)) for name in GRN_FIELDS}}


@router.get("/finished-goods/{good_id}/acts")
def acceptance_acts(good_id: UUID, request: Request,
                    _principal: Annotated[Principal, Depends(shipping_view_principal)]) -> dict:
    from .receiving_stock import GRN_FIELDS, json_value
    with _flow(request)() as uow:
        if uow.goods.get(good_id) is None:
            raise HTTPException(status_code=404, detail="Позиция готовой продукции не найдена")
        acts = uow.goods.acts([good_id]).get(good_id, ())
        # Акт перевода ошибочного прихода в ГП (0259): складские партии и партии поставщика, из которых он принят.
        sources = uow.goods.misreceipt_sources([act.id for act in acts])
        # Исправления позиции (0272): у прежнего акта — на какую КБ и под какой ГРН ушли штуки, у нового — откуда они.
        notes = SqlAlchemyItemCorrectionRepository(uow.session).notes_of_acts([act.id for act in acts])
        return {"acts": [{"id": str(act.id), "grn": act.grn, "quantity": _number(act.net),
                          **({"corrections": [correction_note(note) for note in notes[act.id]]} if act.id in notes else {}),
                          **{name: json_value(getattr(act, name)) for name in GRN_FIELDS},
                          **({"sources": [{"grn": item["grn"], "series": item["series"], "quantity": _number(item["quantity"])}
                                          for item in sources[act.id]]} if act.id in sources else {})}
                         for act in acts]}


class AcceptOnePayload(BaseModel):
    version: int = Field(ge=1)
    quantity: Quantity
    received_at: date | None = None
    # Место хранения на складе ГП; пусто — прежнее.
    location: str = Field(default="", max_length=255)
    # Принимают больше сданного цехом по заданиям — подтверждено кладовщиком (без флага — 409).
    confirm_beyond_tasks: bool = False


class AcceptLinePayload(BaseModel):
    project: str = Field(min_length=1, max_length=255)
    item_index: str = Field(min_length=1, max_length=255)
    quantity: Quantity
    location: str = Field(default="", max_length=255)
    confirm_beyond_tasks: bool = False


class AcceptBatchPayload(BaseModel):
    lines: list[AcceptLinePayload] = Field(min_length=1, max_length=500)
    received_at: date | None = None
    # Место хранения для всех строк пакета; непустое место строки его заменяет; пусто — прежнее место КБ.
    location: str = Field(default="", max_length=255)


def _flow(request: Request) -> Callable[[], object]:
    factory = flow_uow_factory(getattr(request.app.state, "shipping_uow_factory", None))
    if factory is None:
        raise HTTPException(status_code=503, detail="База ERP не настроена")
    return factory


def _guarded(operation):
    """Приёмка сверх сданного по заданиям без подтверждения — 409: `detail` словами для кладовщика, `code`
    «beyond_tasks» и `rows` [{project, item_index, good_id, handed_over, quantity, beyond, has_tasks}] — N сервера;
    ничего не принято. Повтор — с `confirm_beyond_tasks` у этих строк."""
    try:
        return _run(operation)
    except BeyondTasksNotConfirmed as error:
        return JSONResponse(status_code=409, content={
            "detail": str(error), "code": error.code, "rows": [row.as_dict() for row in error.rows],
        })


def _share(task) -> dict:
    return {
        "number": task.number, "status": task.status, "site": task.site, "quantity": task.quantity,
        "delivered": _number(task.delivered), "short": task.short,
    }


@router.get("/finished-goods/from-production")
def list_from_production(
    _principal: Annotated[Principal, Depends(shipping_view_principal)],
    flow: Annotated[Callable[[], object], Depends(_flow)],
) -> dict:
    """«Из производства»: КБ с живыми заданиями, которые склад принял не целиком; `remaining` — можно принять сейчас."""
    rows = from_production(flow)
    return {"rows": [{
        "project": row.project, "item_index": row.item_index, "name": row.name, "unit": row.unit,
        "needed": _number(row.needed), "delivered": _number(row.delivered), "accepted": _number(row.accepted),
        "surplus": _number(row.surplus), "remaining": _number(row.remaining), "in_production": _number(row.in_production),
        "good_id": str(row.good.id) if row.good else None, "good_version": row.good.version if row.good else None,
        "tasks": [_share(task) for task in row.tasks],
    } for row in rows]}


@router.post("/finished-goods/accept")
def accept_from_production(
    payload: AcceptBatchPayload,
    principal: Annotated[Principal, Depends(shipping_warehouse_principal)],
    now: Annotated[datetime, Depends(moscow_now)],
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=255)],
    flow: Annotated[Callable[[], object], Depends(_flow)],
) -> dict:
    """Приёмка пакетом: отмеченные КБ с количеством — все или ни одной; до предела КБ (`_limit`). Строка сверх сданного
    цехом по заданиям — только с `confirm_beyond_tasks: true`, иначе 409 «Цех сдал по заданиям N, принимаете M — …»."""
    result = _guarded(lambda: accept_batch(AcceptBatchCommand(
        idempotency_key=idempotency_key,
        lines=tuple(AcceptLine(line.project, line.item_index, line.quantity, line.location.strip() or payload.location,
                               line.confirm_beyond_tasks) for line in payload.lines),
        received_at=payload.received_at, actor=principal.actor, now=now,
    ), flow))
    if isinstance(result, JSONResponse):
        return result
    return {"goods": [_good_result(good) for good in result.goods], "replayed": result.replayed}


@router.post("/goods/{good_id}/accept")
def receive_good(
    good_id: UUID, payload: AcceptOnePayload,
    principal: Annotated[Principal, Depends(shipping_warehouse_principal)],
    now: Annotated[datetime, Depends(moscow_now)],
    flow: Annotated[Callable[[], object], Depends(_flow)],
) -> dict:
    good = _guarded(lambda: accept_one(AcceptOneCommand(
        good_id=good_id, expected_version=payload.version, quantity=payload.quantity,
        received_at=payload.received_at, actor=principal.actor, now=now, location=payload.location,
        confirm_beyond_tasks=payload.confirm_beyond_tasks,
    ), flow))
    if isinstance(good, JSONResponse):
        return good
    return {"good": _good_result(good)}


@router.get("/finished-goods/project")
def finished_goods_project(
    _principal: Annotated[Principal, Depends(shipping_view_principal)],
    flow: Annotated[Callable[[], object], Depends(_flow)],
    project: Annotated[str, Query(min_length=1, max_length=255)],
) -> dict:
    """Сквозной статус проекта: по КБ штуки в каждом состоянии (В производстве → Принято складом → Упаковано →
    Отгружено), сдано цехом, отправки КБ и журнал ходов (новые сверху)."""
    name = project.strip()
    if not name:
        raise HTTPException(status_code=422, detail="Проект обязателен")
    status = project_status(name, flow)
    return {
        "project": status.project,
        "states": [{"key": state.value, "label": GOODS_STATE_LABELS[state]} for state in GoodsState],
        "kbs": [{
            "item_index": kb.item_index, "name": kb.name, "unit": kb.unit,
            "good_id": str(kb.good.id) if kb.good else None,
            "needed": _number(kb.register.needed),
            "delivered": _number(kb.register.delivered) if kb.register.delivered is not None else None,
            "waiting": _number(kb.register.waiting),
            "pieces": {
                GoodsState.PRODUCTION.value: _number(kb.register.in_production),
                GoodsState.ACCEPTED.value: _number(kb.register.accepted),
                GoodsState.PACKED.value: _number(kb.register.packed),
                GoodsState.SHIPPED.value: _number(kb.register.shipped),
            },
            "totals": {
                "accepted": _number(kb.register.accepted_total), "packed": _number(kb.register.packed_total),
                "shipped": _number(kb.register.shipped_total),
            },
            "has_tasks": kb.has_tasks, "journal_ok": kb.journal_ok,
            "shipments": [{
                "id": str(item.shipment_id), "number": item.number, "status": item.status, "picked": _number(item.picked),
            } for item in kb.shipments],
        } for kb in status.kbs],
        "moves": [{
            "id": str(move.id), "item_index": move.item_index, "kind": move.kind.value,
            "kind_label": MOVE_KIND_LABELS[move.kind], "quantity": _number(move.quantity),
            "from": move.from_state.value, "to": move.to_state.value,
            "from_label": GOODS_STATE_LABELS[move.from_state], "to_label": GOODS_STATE_LABELS[move.to_state],
            "shipment_id": str(move.shipment_id) if move.shipment_id else None,
            "shipment_number": status.shipment_numbers.get(move.shipment_id) if move.shipment_id else None,
            "actor": move.actor, "occurred_at": move.occurred_at.isoformat(), "reason": move.reason,
        } for move in status.moves],
    }


# ── Запас ГП без заказа (0232): «+ Приход ГП на склад» ──────────────────────────────────────────────────────────


class StockLotPayload(BaseModel):
    # «leftover» — остаток от КБ (`good_id`), «stock» — сделано на склад (артикул, наименование, ед.). Излишек цеха
    # сюда не приходит: он принимается сам при приёмке из производства сверх заказа.
    origin: Literal["leftover", "stock"]
    good_id: UUID | None = None
    article: str = Field(default="", max_length=255)
    name: str = Field(default="", max_length=512)
    unit: str = Field(default="", max_length=64)
    quantity: Quantity
    location: str = Field(default="", max_length=255)
    reason: str = Field(min_length=1, max_length=2000)
    received_at: date | None = None
    idempotency_key: str = Field(min_length=1, max_length=255)


def _lot_result(view: StockLotView) -> dict:
    from .receiving_stock import GRN_FIELDS, json_value
    lot = view.lot
    return {
        "id": str(lot.id), "version": lot.version, "origin": lot.origin.value, "origin_text": view.origin_text,
        "origin_good_id": str(lot.origin_good_id) if lot.origin_good_id else None,
        "project": view.project, "item_index": view.item_index,
        "article": lot.article, "name": lot.name, "unit": lot.unit,
        "quantity": _number(lot.quantity), "assigned": _number(lot.assigned), "free": _number(lot.free),
        "location": lot.location, "reason": lot.reason, "received_at": lot.received_at.isoformat(),
        "actor": lot.actor, "created_at": lot.created_at.isoformat(), "grn": lot.grn,
        **{name: json_value(getattr(lot, name)) for name in GRN_FIELDS},
    }


@router.post("/stock-lots")
def receive_finished_stock(
    payload: StockLotPayload,
    principal: Annotated[Principal, Depends(shipping_warehouse_principal)],
    now: Annotated[datetime, Depends(moscow_now)],
    flow: Annotated[Callable[[], object], Depends(_flow)],
) -> dict:
    """Приход ГП на склад без заказа: партия со своим ГРН (этикетка — `POST /intake/{grn}/label`). Повтор с тем же
    `idempotency_key` — та же партия и ГРН (`replayed: true`); тот же ключ с другим телом — 409. Права — как у приёмки:
    «Отгрузка — склад» на правку. Остаток — только штуки, которых ERP не знает: у КБ с неупакованным остатком — отказ."""
    view = _run(lambda: receive_stock_lot(ReceiveStockLotCommand(
        idempotency_key=payload.idempotency_key, origin=LotOrigin(payload.origin), quantity=payload.quantity,
        reason=payload.reason, actor=principal.actor, now=now, good_id=payload.good_id, article=payload.article,
        name=payload.name, unit=payload.unit, location=payload.location, received_at=payload.received_at,
    ), flow))
    return {"lot": _lot_result(view), "replayed": view.replayed}


@router.get("/stock-lots")
def list_finished_stock(
    _principal: Annotated[Principal, Depends(shipping_view_principal)],
    flow: Annotated[Callable[[], object], Depends(_flow)],
    article: Annotated[str, Query(max_length=255)] = "",
    free: bool = False,
) -> dict:
    """Партии запаса без заказа, старые первыми; `article` — тот же артикул по ключу сравнения; `free=1` — только где
    ещё есть непереданные штуки. `origin_text` — «остаток 394К.8 · КБ2», «излишек …», «на склад, без заказа»."""
    return {"lots": [_lot_result(view) for view in stock_lots(flow, article=article, free_only=free)]}


@router.get("/stock-items")
def finished_stock_items(
    _principal: Annotated[Principal, Depends(shipping_view_principal)],
    flow: Annotated[Callable[[], object], Depends(_flow)],
    q: Annotated[str, Query(max_length=255)] = "",
) -> dict:
    """Подсказки «что приходуем»: артикул, наименование, ед. из истории готовой продукции и «последний раз делали для …»."""
    return {"items": [{
        "article": item.article, "name": item.name, "unit": item.unit, "last_project": item.last_project,
        "last_item_index": item.last_item_index, "last_customer": item.last_customer,
        "last_date": item.last_date.isoformat() if item.last_date else None, "last_text": item.last_text,
    } for item in stock_items(flow, q)]}
