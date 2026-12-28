"""HTTP: the partner's changes that wait for a person in the project card (`partner_questions`).

Read — everybody who opens «Проекты»; decide — the same rights as «Отправить на комплектацию» (`projects_edit_principal`)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, StrictBool, StrictInt
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from app.modules.techcards.kitsets import KitsetNotFound, KitsetValidationError, KitsetVersionConflict
from app.shared.clock import shop_now
from app.shared.http_auth import Principal, projects_edit_principal, projects_view_principal
from app.workflows import partner_questions as flow
from app.workflows.kb_exclusion_api import STALE, _factory, _techcards, _units
from app.workflows.kitset_reserve import ConcurrentKitsetUpdate

router = APIRouter(prefix="/api/techcards/kitsets", tags=["Проекты"])


def _run(operation) -> dict:
    try:
        return operation()
    except KitsetNotFound as error:
        raise HTTPException(status_code=404, detail={"message": str(error), "gone": True}) from error
    except KitsetValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except ConcurrentKitsetUpdate as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except (KitsetVersionConflict, IntegrityError, StaleDataError) as error:
        raise HTTPException(status_code=409, detail=STALE) from error


@router.get("/{project}/partner-questions")
def questions(
    project: str, request: Request, _principal: Annotated[Principal, Depends(projects_view_principal)],
) -> dict:
    """Открытые вопросы «партнёр изменил КБ, по которой уже работали»: наш состав сейчас и каким его сделает согласие."""
    return _run(lambda: flow.open_questions(project, _techcards(request), _units(request)))


class DecidePayload(BaseModel):
    accept: StrictBool
    version: StrictInt
    # `variant` вопроса, который видел человек; без него или с другим «Принять» отвечает 409.
    variant: str = Field(default="", max_length=64)


@router.post("/{project}/partner-questions/{question_id}")
def decide(
    project: str, question_id: UUID, payload: DecidePayload, request: Request,
    principal: Annotated[Principal, Depends(projects_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
) -> dict:
    """«Принять вариант партнёра» / «Оставить наш». 409 — карточку или вопрос изменили, пока человек смотрел."""
    queue = getattr(request.app.state, "kitset_name_queue", None)
    return _run(lambda: flow.decide_question(
        flow.DecideCommand(project=project, question_id=question_id, accept=payload.accept, expected_version=payload.version,
                           variant=payload.variant, actor=principal.actor, now=now),
        _techcards(request), _factory(request, "fulfillment_uow_factory"), _factory(request, "shipping_uow_factory"),
        enqueue_names=queue.enqueue if queue is not None else None, reference_units=_units(request)).payload())
