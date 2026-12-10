"""HTTP: «Снять с заказа» / «Вернуть в заказ» для одной КБ карточки проекта (`kb_exclusion`).

Same rights as «Отправить на комплектацию» (`projects_edit_principal`); CSRF — the identity middleware, as every write.
The answer carries the card's new version and the КБ's exclusion (who, when, why) for the screen to refresh."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, StrictInt
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from app.modules.shipping.domain import ShippingValidationError
from app.modules.techcards.kitsets import (
    EXCLUSION_REASON_MAX, KitsetNotFound, KitsetValidationError, KitsetVersionConflict,
)
from app.shared.clock import moscow_now
from app.shared.http_auth import Principal, projects_edit_principal
from app.workflows import kb_exclusion as flow
from app.workflows.item_names import reference_records
from app.workflows.kitset_reserve import ConcurrentKitsetUpdate
from app.workflows.project_kitset import material_units

router = APIRouter(prefix="/api/techcards/kitsets", tags=["Проекты"])

STALE = "Карточка проекта изменена — обновите и повторите."


def _factory(request: Request, name: str):
    factory = getattr(request.app.state, name, None)
    return factory if callable(factory) else None


def _techcards(request: Request):
    factory = _factory(request, "techcards_uow_factory")
    if factory is None:
        raise HTTPException(status_code=503, detail="База ERP не настроена")
    return factory


def _units(request: Request) -> dict[str, str]:
    return material_units(reference_records(_factory(request, "references_uow_factory")))


def _run(operation) -> dict:
    try:
        return operation().payload()
    except KitsetNotFound as error:
        raise HTTPException(status_code=404, detail={"message": str(error), "gone": True}) from error
    except (KitsetValidationError, ShippingValidationError) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except ConcurrentKitsetUpdate as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except (KitsetVersionConflict, IntegrityError, StaleDataError) as error:
        raise HTTPException(status_code=409, detail=STALE) from error


class ExcludePayload(BaseModel):
    reason: str = Field(max_length=EXCLUSION_REASON_MAX * 2)
    version: StrictInt


class RestorePayload(BaseModel):
    version: StrictInt


@router.post("/{project}/kb/{index}/exclude")
def exclude(
    project: str,
    index: str,
    payload: ExcludePayload,
    request: Request,
    principal: Annotated[Principal, Depends(projects_edit_principal)],
    now: Annotated[datetime, Depends(moscow_now)],
) -> dict:
    """«Снять с заказа»: причина обязательна; отказ (422) называет, что держит КБ (заявка, задания, ГП, последняя КБ)."""
    techcards = _techcards(request)
    return _run(lambda: flow.exclude_kb(flow.ExcludeKbCommand(
        project=project, index=index, reason=payload.reason, expected_version=payload.version,
        actor=principal.actor, now=now,
    ), techcards, _factory(request, "fulfillment_uow_factory"), reference_units=_units(request)))


@router.post("/{project}/kb/{index}/restore")
def restore(
    project: str,
    index: str,
    payload: RestorePayload,
    request: Request,
    principal: Annotated[Principal, Depends(projects_edit_principal)],
    now: Annotated[datetime, Depends(moscow_now)],
) -> dict:
    """«Вернуть в заказ»: строка снятия закрывается (история остаётся), «Заказано» КБ встаёт снова."""
    techcards = _techcards(request)
    return _run(lambda: flow.restore_kb(flow.RestoreKbCommand(
        project=project, index=index, expected_version=payload.version, actor=principal.actor, now=now,
    ), techcards, _factory(request, "fulfillment_uow_factory"), reference_units=_units(request)))
