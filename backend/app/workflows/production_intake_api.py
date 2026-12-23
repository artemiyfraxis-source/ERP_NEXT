"""«Приёмка с производства» по HTTP (workflows/production_intake.py): всё, что в работе, по КБ — сколько нужно,
запущено, сдано цехом, принято, упаковано, уехало и сколько можно принять сейчас.

Читают раздел «Отгрузка» или «Отгрузка — склад» (просмотр); принимает склад через `finished_goods_api`."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.modules.shipping.api import _number, correction_note
from app.modules.warehouse.labels_application import COPIES_MAX
from app.shared.clock import shop_now
from app.shared.http_auth import Principal, shipping_view_principal, warehouse_edit_principal

from .finished_goods_label import print_act_label
from .production_intake import intake_uow_factory, production_intake

router = APIRouter(prefix="/api/shipping", tags=["shipping"])


def _intake(request: Request) -> Callable[[], object]:
    factory = intake_uow_factory(getattr(request.app.state, "shipping_uow_factory", None))
    if factory is None:
        raise HTTPException(status_code=503, detail="База ERP не настроена")
    return factory


def _act_sources(request: Request, act_ids: list) -> dict:
    """Партии-источники актов перевода ошибочного прихода в ГП (0259) — одним запросом на весь список."""
    factory = getattr(request.app.state, "shipping_uow_factory", None)
    sessions = getattr(factory() if callable(factory) else None, "session_factory", None)
    if not callable(sessions) or not act_ids:
        return {}
    from app.modules.shipping.infrastructure import SqlAlchemyFinishedGoodsRepository
    with sessions() as session:
        return SqlAlchemyFinishedGoodsRepository(session).misreceipt_sources(act_ids)


def _act_corrections(request: Request, act_ids: list) -> dict:
    """Исправления позиции (0272) по актам — одним запросом на весь список."""
    factory = getattr(request.app.state, "shipping_uow_factory", None)
    sessions = getattr(factory() if callable(factory) else None, "session_factory", None)
    if not callable(sessions) or not act_ids:
        return {}
    from app.modules.shipping.infrastructure import SqlAlchemyItemCorrectionRepository
    with sessions() as session:
        return SqlAlchemyItemCorrectionRepository(session).notes_of_acts(act_ids)


def _act_takes(request: Request, act_ids: list) -> dict:
    """По акту: сколько штук взято в отправки и сколько из них уже отгружено (откат акта невозможен, пока они не вернутся)."""
    factory = getattr(request.app.state, "shipping_uow_factory", None)
    sessions = getattr(factory() if callable(factory) else None, "session_factory", None)
    if not callable(sessions) or not act_ids:
        return {}
    from app.modules.shipping.infrastructure import SqlAlchemyShipmentRepository
    with sessions() as session:
        repository = SqlAlchemyShipmentRepository(session)
        taken = repository.taken_from_acts(act_ids)
        shipped = repository.shipped_from_acts(act_ids)
    return {act_id: (taken.get(act_id, Decimal(0)), shipped.get(act_id, Decimal(0))) for act_id in act_ids}


@router.get("/intake")
def list_intake(
    request: Request,
    _principal: Annotated[Principal, Depends(shipping_view_principal)],
    intake: Annotated[Callable[[], object], Depends(_intake)],
) -> dict:
    """КБ открытых проектов, пока заказанное не уехало целиком; `remaining` — сдано цехом и ещё не принято. У акта
    перевода ошибочного прихода — `sources`: складские партии и партии поставщика, из которых он принят."""
    from .receiving_stock import GRN_FIELDS, json_value
    rows = production_intake(intake)
    sources = _act_sources(request, [act.id for row in rows for act in row.acts])
    takes = _act_takes(request, [act.id for row in rows for act in row.acts])
    corrected = _act_corrections(request, [act.id for row in rows for act in row.acts])
    return {"rows": [{
        "project": row.project, "customer": row.customer,
        "deadline": row.deadline.isoformat() if row.deadline else None,
        "item_index": row.item_index, "name": row.name, "unit": row.unit, "stage": row.stage,
        "project_stage": row.project_stage, "pack_allowed": row.pack_allowed,
        # Устаревшее имя `pack_allowed` (флаг 0162 умер с лимитами по КБ) — для старого фронтенда, на один выпуск.
        "pack_decided": row.pack_allowed,
        "pack_permission_quantity": _number(row.pack_permission_quantity),
        "pack_permission_remaining": _number(row.pack_permission_remaining),
        "pack_permission_version": row.pack_permission_version,
        "pack_auto_allowed": row.pack_auto_allowed,
        "needed": _number(row.needed), "launched": _number(row.launched), "delivered": _number(row.delivered),
        "accepted": _number(row.accepted), "packed": _number(row.packed), "sent": _number(row.sent),
        "remaining": _number(row.remaining),
        "good_id": str(row.good.id) if row.good else None, "good_version": row.good.version if row.good else None,
        "grn": row.good.grn if row.good else None, "location": row.location,
        # Решения ОТК по изделиям КБ, штук; null — изделий в ERP нет (ОТК ведут вне ERP). `excess` — на сколько
        # принятое складом больше годных, `outside` — сколько принято вне заданий ERP, `cancelled` —
        # изделия отменённых заданий. Только справка, ничего не запрещает.
        "otk": {
            "accepted": row.otk.accepted, "rework": row.otk.rework, "rejected": row.otk.rejected,
            "undecided": row.otk.undecided, "cancelled": row.otk.cancelled,
            "excess": _number(row.otk_excess), "outside": _number(row.otk_outside),
        } if row.otk else None,
        "acts": [{
            **{name: json_value(getattr(act, name)) for name in GRN_FIELDS},
            "grn": act.grn, "quantity": _number(act.net), "received_at": act.received_at.isoformat(), "location": act.location,
            "actor": act.actor,
            "taken": _number(takes.get(act.id, (Decimal(0), Decimal(0)))[0]), "shipped": _number(takes.get(act.id, (Decimal(0), Decimal(0)))[1]),
            **({"sources": [{"grn": item["grn"], "series": item["series"], "quantity": _number(item["quantity"])}
                            for item in sources[act.id]]} if act.id in sources else {}),
            **({"corrections": [correction_note(note) for note in corrected[act.id]]} if act.id in corrected else {}),
        } for act in row.acts],
        "tasks": [{
            "number": task.number, "status": task.status, "site": task.site, "quantity": task.quantity,
            "delivered": _number(task.delivered),
        } for task in row.tasks],
    } for row in rows]}


class LabelPayload(BaseModel):
    copies: int = Field(default=1, ge=1, le=COPIES_MAX)


@router.post("/intake/{grn}/label")
def print_intake_label(
    grn: str,
    principal: Annotated[Principal, Depends(warehouse_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    request: Request,
    payload: LabelPayload | None = None,
) -> dict:
    """Этикетка ГРН акта приёмки «ГП.YY.NNNNNNN» → та же очередь печати склада, что у партий (`{copies}`, по умолчанию 1):
    `{status: "queued", reason, file, copies, job_id}`. Права — как у печати этикеток склада («Склад» на правку)."""
    shipping = getattr(request.app.state, "shipping_uow_factory", None)
    warehouse = getattr(request.app.state, "warehouse_uow_factory", None)
    sessions = getattr(shipping() if callable(shipping) else None, "session_factory", None)
    if not callable(sessions) or not callable(warehouse):
        raise HTTPException(status_code=503, detail="База ERP не настроена")
    try:
        return print_act_label(
            sessions, warehouse, grn, (payload or LabelPayload()).copies, now, created_by=principal.actor.name,
        ).as_dict()
    except KeyError as error:
        raise HTTPException(status_code=404, detail=error.args[0]) from error
    except ValueError as error:  # код не лезет на этикетку
        raise HTTPException(status_code=422, detail=str(error)) from error
