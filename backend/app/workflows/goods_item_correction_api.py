"""«Исправить позицию…» по HTTP (`goods_item_correction.py`): окно у акта приёмки или строки отправки, проверка (та же
команда с откатом транзакции), запись и отмена.

Всё — полный доступ (руководитель, администратор) и не токен API: тот же гейт, что у «Откатить приёмку», «Откатить
отгрузку» и исправления истории закрытой отправки. Само исправление видят все, кому открыта «Отгрузка»: оно приходит в
списке отправок (`corrections`) и у актов приёмки."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from app.modules.shipping.api import _number, correction_note
from app.modules.shipping.application import ConcurrentShippingUpdate, ShippingConflict
from app.modules.shipping.domain import FinishedGood, Shipment, ShippingValidationError
from app.modules.shipping.item_correction import shipment_title
from app.shared.clock import moscow_now
from app.shared.http_auth import Principal, require_full_access
from app.shared.persistence import lost_race

from .goods_item_correction import (
    REASON_LIMIT, Change, CorrectCommand, CorrectionResult, CorrectionWindow, Share, UndoCommand, correct, undo, window,
)

router = APIRouter(prefix="/api/shipping/item-corrections", tags=["shipping"])
correction_principal = require_full_access("Исправить позицию может только руководитель (администратор)")
Quantity = Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=6)]
STALE_CODE = "stale"
RETRY_LATER = "Эти КБ или отправку сейчас меняет другая операция — повторите действие"


class PlacePayload(BaseModel):
    """Где исправить и сколько: склад — без `shipment_id`, отправка без раскладки — без `place`, короб — его номер."""

    model_config = ConfigDict(extra="forbid")
    shipment_id: UUID | None = None
    place: int | None = Field(default=None, ge=1)
    quantity: Decimal = Field(ge=0, max_digits=18, decimal_places=6)


class PreviewPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    grn: str = Field(min_length=1, max_length=32)
    to_good_id: UUID
    quantity: Quantity
    # Не присланы — предложит сервер (короба с последнего к первому); присланные должны дать ровно `quantity`.
    places: list[PlacePayload] | None = Field(default=None, max_length=200)
    # Окно открыто из этой отправки: предлагаются сначала её штуки.
    shipment_id: UUID | None = None


class CorrectPayload(PreviewPayload):
    reason: str = Field(min_length=1, max_length=REASON_LIMIT)
    # Отпечаток проверки, которую человек видел: данные с тех пор изменились — 409 `code: "stale"`.
    token: str = Field(min_length=1, max_length=64)


class UndoPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1)
    reason: str = Field(min_length=1, max_length=REASON_LIMIT)


def _sessions(request: Request) -> Callable[[], Session]:
    factory = getattr(request.app.state, "shipping_uow_factory", None)
    sessions = getattr(factory(), "session_factory", None) if callable(factory) else None
    if not callable(sessions):
        raise HTTPException(status_code=503, detail="База ERP не настроена")
    return sessions


def _stale(detail: str) -> JSONResponse:
    """409 с `code: "stale"`: данные окна устарели, повтор после обновления поможет; остальные 409 — отказ по делу."""
    return JSONResponse(status_code=409, content={"detail": detail, "code": STALE_CODE})


def _answer(operation: Callable[[], dict]):
    try:
        return operation()
    except ShippingValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except ConcurrentShippingUpdate as error:
        return _stale(str(error))
    except ShippingConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except (IntegrityError, StaleDataError):
        return _stale("Данные изменились: обновите окно")
    except DBAPIError as error:
        if lost_race(error):
            return _stale(RETRY_LATER)
        raise
    except KeyError as error:
        raise HTTPException(status_code=404, detail=str(error.args[0] if error.args else error)) from error


def _good(good: FinishedGood) -> dict:
    return {
        "good_id": str(good.id), "project": good.project, "item_index": good.item_index, "name": good.name, "unit": good.unit,
        "ordered": _number(good.ordered), "accepted": _number(good.accepted), "packed": _number(good.shipped),
        "sent": _number(good.sent),
    }


def _window(seen: CorrectionWindow) -> dict:
    act = seen.act
    return {
        # `available` — сколько штук акта можно исправить; меньше `quantity` — `available_note` говорит почему.
        "act": {"grn": act.grn, "quantity": _number(act.net), "available": _number(seen.available),
                "received_at": act.received_at.isoformat(), "actor": act.actor, "location": act.location},
        "available_note": seen.available_note,
        "source": _good(seen.source), "targets": [_good(good) for good in seen.targets],
        "places": [{
            "title": place.title, "status": place.status, "shipment_id": str(place.shipment_id) if place.shipment_id else None,
            "place": place.place, "quantity": _number(place.quantity), "of_act": _number(place.of_act or place.quantity),
        } for place in seen.places],
        "blocked": seen.blocked, "corrections": [correction_note(note) for note in seen.notes],
    }


def _goods_change(change: Change) -> dict:
    return {**{key: value for key, value in _good(change.before).items() if key not in {"accepted", "packed", "sent"}},
            "before": {key: _good(change.before)[key] for key in ("accepted", "packed", "sent")},
            "after": {key: _good(change.after)[key] for key in ("accepted", "packed", "sent")}}


def _line_change(change: Change, item: str) -> dict:
    """Строка КБ в отправке до и после; нет строки — null."""
    def facts(shipment: Shipment) -> dict | None:
        lines = [line for line in shipment.lines if line.item_index == item]
        return {
            "requested": _number(sum((line.requested for line in lines), Decimal(0))),
            "picked": _number(sum((line.picked for line in lines), Decimal(0))),
            "grns": list(dict.fromkeys(grn for line in lines for grn in line.grns)),
        } if lines else None
    return {"item_index": item, "before": facts(change.before), "after": facts(change.after)}


def _shipment_change(change: Change, items: tuple[str, ...]) -> dict:
    def content(box) -> list[dict]:
        return [{"item_index": item.item_index, "quantity": _number(item.quantity)} for item in box.items]
    after = {box.place: box for box in change.after.boxes}
    return {
        "id": str(change.before.id), "title": shipment_title(change.before), "status": change.after.status.value,
        "places": len(change.before.boxes), "lines": [_line_change(change, item) for item in items],
        "boxes": [{"place": box.place, "before": content(box), "after": content(after[box.place])}
                  for box in change.before.boxes if box != after[box.place]],
    }


def _content_after(result: CorrectionResult, share: Share) -> list[dict]:
    """Что окажется на этом месте после команды: в коробе — весь его состав, на складе и в отправке без раскладки — обе КБ,
    со штуками других актов."""
    pair = (result.source.after, result.target.after)
    if share.shipment_id is None:
        content = [(good.item_index, good.remaining) for good in pair]
    else:
        after = next((change.after for change in result.shipments if change.after.id == share.shipment_id), None)
        if after is None:  # повтор записанного: отправки в нём не перечитываются
            return []
        box = next((box for box in after.boxes if box.place == share.place), None)
        content = [(item.item_index, item.quantity) for item in box.items] if box is not None else [
            (good.item_index, sum((line.picked for line in after.lines if line.finished_good_id == good.id), Decimal(0))) for good in pair]
    return [{"item_index": item, "quantity": _number(quantity)} for item, quantity in content if quantity > 0]


def _result(result: CorrectionResult) -> dict:
    items = (result.source.before.item_index, result.target.before.item_index)
    return {
        "id": str(result.id) if result.applied else None, "version": result.version, "applied": result.applied,
        "undo": result.undo, "replayed": result.replayed, "undone": result.undone, "token": result.token,
        "project": result.project, "quantity": _number(result.quantity), "unit": result.unit, "reason": result.reason,
        "source": _goods_change(result.source), "target": _goods_change(result.target),
        "source_act": {"grn": result.source_grn, "before": _number(result.source_act[0]), "after": _number(result.source_act[1])},
        # Номер нового ГРН выдаётся при записи: у проверки он пуст — транзакция откачена, номер мог бы уйти другому акту.
        "target_act": {"grn": result.target_grn if result.applied or result.undo else None, "quantity": _number(result.quantity)},
        "places": [{"shipment_id": str(share.shipment_id) if share.shipment_id else None, "place": share.place,
                    "quantity": _number(share.quantity), "after": _content_after(result, share)} for share in result.allocation.shares()],
        "on_stock": _number(result.allocation.shelf),
        "shipments": [_shipment_change(change, items) for change in result.shipments],
        "limits": [{"item_index": item.item_index, "before": _number(item.before), "after": _number(item.after)}
                   for item in result.limits],
        "warnings": list(result.warnings), "standing": list(result.standing),
    }


def _command(payload: PreviewPayload, principal: Principal, now: datetime, *, reason: str, key: str = "", token: str = "") -> CorrectCommand:
    return CorrectCommand(
        grn=payload.grn, to_good_id=payload.to_good_id, quantity=payload.quantity, reason=reason, actor=principal.actor, now=now,
        idempotency_key=key, token=token, first=payload.shipment_id, places=None if payload.places is None else tuple(
            Share(item.quantity, item.shipment_id, item.place) for item in payload.places))


@router.get("")
def correction_window(
    request: Request, _principal: Annotated[Principal, Depends(correction_principal)],
    grn: Annotated[str, Query(min_length=1, max_length=32)],
) -> dict:
    """Окно «Исправить позицию…» акта: он сам, другие КБ проекта, где лежат его штуки, прежние исправления; `blocked` —
    почему исправить нельзя."""
    return _answer(lambda: _window(window(grn, _sessions(request))))


@router.post("/preview")
def preview_correction(
    payload: PreviewPayload, request: Request, principal: Annotated[Principal, Depends(correction_principal)],
    now: Annotated[datetime, Depends(moscow_now)],
) -> dict:
    """Проверка: что изменится — обе КБ, строки и короба отправок, лимиты, предупреждения и `token` для записи. Ничего не
    записывает (транзакция откатывается). 422 — причины отказа словами."""
    return _answer(lambda: _result(correct(
        _command(payload, principal, now, reason="проверка"), _sessions(request), apply=False)))


@router.post("")
def write_correction(
    payload: CorrectPayload, request: Request, principal: Annotated[Principal, Depends(correction_principal)],
    now: Annotated[datetime, Depends(moscow_now)],
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=255)],
) -> dict:
    """Записать исправление одной транзакцией. Повтор с тем же ключом и телом — то же исправление (`replayed`), с другим
    телом — 409; изменилось увиденное в проверке — 409 `code: "stale"`."""
    return _answer(lambda: _result(correct(
        _command(payload, principal, now, reason=payload.reason, key=idempotency_key, token=payload.token),
        _sessions(request), apply=True)))


def _undo(correction_id: UUID, payload: UndoPayload, principal: Principal, now: datetime, request: Request, apply: bool):
    return _answer(lambda: _result(undo(UndoCommand(
        correction_id=correction_id, expected_version=payload.version, reason=payload.reason, actor=principal.actor, now=now,
    ), _sessions(request), apply=apply)))


@router.post("/{correction_id}/undo/preview")
def preview_undo(
    correction_id: UUID, payload: UndoPayload, request: Request,
    principal: Annotated[Principal, Depends(correction_principal)], now: Annotated[datetime, Depends(moscow_now)],
) -> dict:
    """Проверка отмены: что вернётся. 409 — штуки с тех пор ушли дальше или отправку меняли."""
    return _undo(correction_id, payload, principal, now, request, apply=False)


@router.post("/{correction_id}/undo")
def undo_correction(
    correction_id: UUID, payload: UndoPayload, request: Request,
    principal: Annotated[Principal, Depends(correction_principal)], now: Annotated[datetime, Depends(moscow_now)],
) -> dict:
    """Отменить исправление: прежние строки теми же записями; повтор той же отмены ничего не пишет."""
    return _undo(correction_id, payload, principal, now, request, apply=True)
