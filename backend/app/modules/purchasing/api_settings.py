"""«Настройки закупки» — gate, VAT, waits, «Сегодня» windows (stage hybrid)."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Annotated, Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

from app.shared.events import AuditEvent
from app.shared.http_auth import Principal, procurement_view_principal
from app.workflows.purchasing_internal_projects import purposes_in_use

from . import company_card
from . import settings
from .deps import admin_principal, purchasing_uow_factory

router = APIRouter(prefix="/api/purchasing/settings", tags=["purchasing"])

# One aggregate for every settings change in the audit log.
SETTINGS_AGGREGATE_ID = UUID("00000000-0000-0000-0000-0000000000a1")


class SettingsChange(BaseModel):
    changes: dict[str, Any]


def _json(value: Any) -> Any:
    if isinstance(value, tuple):
        return list(value)
    return str(value) if isinstance(value, Decimal) else value


def _rows(values: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "key": s.key, "label": s.label, "hint": s.hint, "kind": s.kind, "value": _json(values[s.key]),
            "default": _json(s.default), "minimum": _json(s.minimum), "maximum": _json(s.maximum),
        }
        for s in settings.SETTINGS
    ]


@router.get("/company-card.pdf")
def company_card_pdf(
    _principal: Annotated[Principal, Depends(procurement_view_principal)],
    factory: Annotated[Any, Depends(purchasing_uow_factory)],
) -> Response:
    """Legal requisites PDF attached to every supplier RFQ letter (download; ERP sends no mail)."""
    with factory() as uow:
        requisites = str(settings.load(uow.session)["letter_requisites"])
    content = company_card.render_company_card(requisites)
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="Kartochka-organizacii.pdf"'},
    )


@router.get("")
def list_settings(
    _principal: Annotated[Principal, Depends(procurement_view_principal)],
    factory: Annotated[Any, Depends(purchasing_uow_factory)],
) -> list[dict[str, Any]]:
    with factory() as uow:
        return _rows(settings.load(uow.session))


@router.put("")
def save_settings(
    payload: SettingsChange,
    principal: Annotated[Principal, Depends(admin_principal)],
    factory: Annotated[Any, Depends(purchasing_uow_factory)],
) -> list[dict[str, Any]]:
    now = datetime.now(timezone.utc)
    with factory() as uow:
        before = settings.load(uow.session)
        try:
            after = settings.save(uow.session, payload.changes, principal.actor.id, now, purposes_in_use)
        except settings.InvalidSetting as error:
            raise HTTPException(status_code=422, detail=str(error)) from None
        changed = {key: f"{_json(before[key])} → {_json(after[key])}" for key in payload.changes if before[key] != after[key]}
        if changed:
            uow.audit.add(AuditEvent(
                id=uuid4(), aggregate_id=SETTINGS_AGGREGATE_ID, event_type="purchasing.settings_changed",
                actor=principal.actor, occurred_at=now, details=changed,
            ))
        uow.commit()
        return _rows(after)
