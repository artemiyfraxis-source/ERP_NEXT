"""Request HTTP contract with server-owned identity and transactional writes."""

import re
from collections.abc import Callable, Iterable
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request as WebRequest
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from app.shared.http_auth import (
    Principal,
    authenticated_principal,
    handoff_principal,
    myrequests_principal,
    newrequest_principal,
    requests_form_principal,
    requests_view_principal,
    section_allowed,
)
from app.shared.clock import moscow_now, moscow_today
from app.workflows.issue_calc import split_printer_consumables

from .application import (
    CalcSheetError,
    CalcSpreadsheetReader,
    CreateRequestsCommand,
    EditRequestCommand,
    HandoffRequestsCommand,
    ProcurementDetails,
    ProcurementStageLookup,
    ProjectRegistry,
    StaleRequestVersion,
    WithdrawRequestCommand,
    directory_purposes,
    UnitOfWork,
    create_requests as create_requests_use_case,
    edit_request as edit_request_use_case,
    get_request as get_request_use_case,
    withdrawal_reasons,
    extract_from_calc,
    handoff_requests as handoff_requests_use_case,
    my_requests as my_requests_use_case,
    recent_requests as recent_requests_use_case,
    withdraw_request as withdraw_request_use_case,
)
from .domain import (
    Actor,
    CATEGORIES,
    DELIVERY_POINTS,
    ITEM_TYPES,
    DEFAULT_ITEM_TYPE,
    REQUIRED_FIELDS,
    STATIC_PURPOSES,
    TASK_TYPE,
    UNITS,
    CalcImport,
    CalcImportItem,
    RequestDraft,
    RequestEdit,
    ValidationError,
    build_import_drafts,
    calculate_line_sum,
    derive_priority,
    import_project_warning,
    normalize_project_reference,
    parse_calc_number,
    CalcItem,
    calc_project,
    parse_zpk,
    validate_draft,
)
from .checks import check_import_drafts, check_new_draft, check_new_drafts
from .listing import list_requests_page, stage_aggregate_of
from .retransfer import RetransferLookup, describe, pending_transfers, plan_retransfer, shown_quantity
from .stages import stage_closed


router = APIRouter(prefix="/api/requests", tags=["requests"])
Quantity = Annotated[Decimal, Field(max_digits=18, decimal_places=6)]
Money = Annotated[Decimal, Field(max_digits=18, decimal_places=2, ge=0)]  # RQ-16: never negative
CALC_IMPORT_LIMIT = 500  # SUPPLYMAP has no cap on an import; решено агентом — проверить


class RequestDraftInput(BaseModel):
    purpose: str = Field(max_length=128)
    delivery_point: str | None = Field(default=None, max_length=512)
    name: str = Field(max_length=1024)
    item_type: str | None = Field(default=None, max_length=255)
    quantity: Quantity
    unit: str = Field(max_length=32)
    quality_document: str | None = Field(default=None, max_length=8)
    procurement_deadline: date | None = None
    planned_date: date | None = None
    project_reference: str | None = Field(default=None, max_length=128)
    category: str | None = Field(default=None, max_length=32)
    design_article: str | None = Field(default=None, max_length=512)
    link: str | None = Field(default=None, max_length=4096)
    price: Money | None = None
    price_with_vat: Money | None = None
    comment: str | None = Field(default=None, max_length=10000)

    def to_domain(self) -> RequestDraft:
        return RequestDraft(**self.model_dump())


class RequestEditInput(BaseModel):
    """RQ-10: the request window's «Сохранить» — the version it was opened on and every field it edits."""

    version: int = Field(ge=1)
    delivery_point: str = Field(max_length=512)
    name: str = Field(max_length=1024)
    item_type: str | None = Field(default=None, max_length=255)
    quantity: Quantity
    unit: str = Field(max_length=32)
    quality_document: str | None = Field(default=None, max_length=8)
    procurement_deadline: date
    planned_date: date
    category: str | None = Field(default=None, max_length=32)
    design_article: str | None = Field(default=None, max_length=512)
    link: str | None = Field(default=None, max_length=4096)
    price: Money | None = None
    price_with_vat: Money | None = None
    comment: str | None = Field(default=None, max_length=10000)

    def to_domain(self) -> RequestEdit:
        return RequestEdit(**self.model_dump(exclude={"version"}))


class RequestVersionInput(BaseModel):
    version: int = Field(ge=1)


class WithdrawRequestInput(RequestVersionInput):
    """RQ-10: «Отозвать» — the version the window was opened on and why (required, kept in the journal)."""

    reason: str = Field(default="", max_length=500)


class ValidateRequestInput(BaseModel):
    request: RequestDraftInput


class CreateRequestsInput(BaseModel):
    requests: list[RequestDraftInput] = Field(min_length=1, max_length=100)


class CalcGridInput(BaseModel):
    """The ЗКП sheet as display values (≤ 20 columns, as `extractFromCalc` reads) plus ЗКЗ!B2."""

    grid: list[list[str | None]] = Field(max_length=5000)
    project: str | None = Field(default=None, max_length=128)
    title: str | None = Field(default=None, max_length=512)


class CalcLinkInput(BaseModel):
    """«Из расчёта»: the link to the calculation Google Sheet, as pasted in SUPPLYMAP `openCalc`."""

    url: str = Field(min_length=1, max_length=2048)


class CalcImportItemInput(BaseModel):
    item_type: str = Field(default="", max_length=255)
    name: str = Field(max_length=1024)
    quantity: Quantity
    unit: str | None = Field(default=None, max_length=32)
    quality_document: str | None = Field(default=None, max_length=8)
    planned_date: date | None = None
    category: str | None = Field(default=None, max_length=32)
    link: str | None = Field(default=None, max_length=4096)
    price: Money | None = None
    price_with_vat: Money | None = None


class CalcImportInput(BaseModel):
    project: str = Field(default="", max_length=128)
    purpose: str = Field(max_length=128)
    delivery_point: str | None = Field(default=None, max_length=512)
    procurement_deadline: date | None = None
    items: list[CalcImportItemInput] = Field(max_length=CALC_IMPORT_LIMIT)

    def to_domain(self) -> CalcImport:
        return CalcImport(
            project=self.project,
            purpose=self.purpose,
            delivery_point=self.delivery_point,
            procurement_deadline=self.procurement_deadline,
            items=tuple(CalcImportItem(**item.model_dump()) for item in self.items),
        )


class HandoffRequestsInput(BaseModel):
    request_ids: list[UUID] = Field(min_length=1, max_length=100)
    retransfer: bool = False
    replace_failed: bool = False  # RQ-03: the person confirmed a repeat over a failed earlier transfer
    # L21: request id → the version the screen shows; a request changed since is refused (409). Absent — no check.
    versions: dict[UUID, int] | None = None


def unit_of_work_factory(request: WebRequest) -> Callable[[], UnitOfWork]:
    factory = getattr(request.app.state, "uow_factory", None)
    if not callable(factory):
        raise HTTPException(status_code=503, detail="База ERP не настроена")
    return factory


def project_registry(request: WebRequest) -> ProjectRegistry | None:
    return getattr(request.app.state, "project_registry", None)


def calc_spreadsheet_reader(request: WebRequest) -> CalcSpreadsheetReader:
    """Tests put a fake on ``app.state.calc_spreadsheet_reader``; otherwise the Google adapter from env."""
    reader = getattr(request.app.state, "calc_spreadsheet_reader", None)
    if reader is not None:
        return reader
    from .google_sheets import reader_from_env

    try:
        return reader_from_env()
    except CalcSheetError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error


def procurement_stage_lookup(request: WebRequest) -> ProcurementStageLookup | None:
    return getattr(request.app.state, "procurement_stage_lookup", None)


_INTERNAL = re.compile(r"ВП-\d{3,}")


def ensure_internal_projects_open(drafts: Iterable[RequestDraft], registry: object) -> None:
    """A «ВП-…» reference must be an OPEN internal project and the purpose the project's own."""
    internal = {item["number"]: item["purpose"] for item in internal_projects(registry)}
    for index, draft in enumerate(drafts, start=1):
        number = normalize_project_reference(draft.project_reference)
        if not _INTERNAL.fullmatch(number):
            continue
        if number not in internal:
            raise ValidationError(f"Позиция {index}: внутренний проект «{number}» закрыт или не заведён")
        if " ".join(str(draft.purpose or "").split()).casefold() != internal[number].casefold():
            raise ValidationError(f"Позиция {index}: назначение берётся из проекта «{number}» — {internal[number]}")


def internal_projects(registry: object) -> list[dict[str, str]]:
    """Open internal projects (number, name, purpose) for the form's own group."""
    getter = getattr(registry, "internal_projects", None)
    return list(getter()) if callable(getter) else []


@router.get("/schema")
def request_schema(
    _principal: Annotated[Principal, Depends(requests_form_principal)],
    projects: Annotated[ProjectRegistry | None, Depends(project_registry)],
) -> dict:
    # `purposeProjects_`: open registry projects feed the ЦЕЛЬ dropdown; registry down → empty list.
    open_projects = projects.open_projects() if projects is not None else None
    return {
        "projects": list(open_projects or []),
        "internal_projects": internal_projects(projects),
        "required": list(REQUIRED_FIELDS),
        "purposes": directory_purposes(projects) or list(STATIC_PURPOSES),
        "delivery_points": list(DELIVERY_POINTS),
        "units": list(UNITS),
        "categories": list(CATEGORIES),
        "item_types": list(ITEM_TYPES),
        "item_type": {"mode": "combobox", "required": False, "default": DEFAULT_ITEM_TYPE},
        "project_reference": {
            "required": False,
            "source": "projects-module",
        },
    }


@router.post("/validate")
def validate_request(
    payload: ValidateRequestInput,
    _principal: Annotated[Principal, Depends(requests_form_principal)],
    today: Annotated[date, Depends(moscow_today)],
    projects: Annotated[ProjectRegistry | None, Depends(project_registry)],
) -> dict:
    try:
        normalized = validate_draft(payload.request.to_domain(), today, directory_purposes(projects))
        check_new_draft(normalized, today)
        line_sum = calculate_line_sum(normalized.price_with_vat, normalized.quantity)
    except ValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    normalized_payload = RequestDraftInput(
        **{
            **payload.request.model_dump(),
            "purpose": normalized.purpose,
            "project_reference": normalized.project_reference,
            "delivery_point": normalized.delivery_point,
            "procurement_deadline": normalized.procurement_deadline,
            "planned_date": normalized.planned_date,
            "name": normalized.name,
            "item_type": normalized.item_type,
            "unit": normalized.unit,
            "quality_document": normalized.quality_document,
            "category": normalized.category,
            "design_article": normalized.design_article,
            "link": normalized.link,
            "comment": normalized.comment,
        }
    ).model_dump(mode="json", exclude_none=True)
    return {
        "valid": True,
        "normalized": normalized_payload,
        "derived": {
            "priority": derive_priority(normalized.procurement_deadline, today),
            "line_sum": str(line_sum) if line_sum is not None else None,
            "task_type": TASK_TYPE,
        },
    }


def _money(value: Decimal | None) -> str | None:
    return str(value) if value is not None else None


def _procurement_result(details: ProcurementDetails | None) -> dict:
    return {
        "buyer": details.buyer if details else None,
        "supplier": details.supplier if details else None,
        "order_number": details.order_number if details else None,
        "expected_arrival": (
            details.expected_arrival.isoformat() if details and details.expected_arrival else None
        ),
        "procurement_sum": _money(details.sum) if details else None,
    }


def _request_result(request, stage: str | None = None, today: date | None = None) -> dict:
    """``today`` — lists: the priority follows the date (RQ-08), except for a request whose purchase is over."""
    live = today is not None and request.status.value in ("Новый", "В работе") and not stage_closed(stage)
    # L21: how many Moscow days past the deadline — the screen says «Просрочена на N дн.» from this, never from the
    # viewer's clock (the owner works from Berlin); null — closed or no today known.
    overdue = max((today - request.procurement_deadline).days, 0) if live else None
    return {
        "id": str(request.id),
        "version": request.version,  # RQ-10: the request window saves against it
        **({"overdue_days": overdue} if today is not None else {}),
        "legacy_id": request.legacy_id,
        "designation": request.designation,
        "status": request.status.value,
        "stage": stage if stage is not None else request.status.value,
        "created_at": request.created_at.isoformat(),
        "initiator": request.actor.name,
        "initiator_id": str(request.actor.id),  # RQ-10: the window offers «Сохранить»/«Отозвать» on one's own request
        "department": request.actor.department,
        "purpose": request.purpose,
        "project_reference": request.project_reference,
        "delivery_point": request.delivery_point,
        "name": request.name,
        "item_type": request.item_type,
        "category": request.category,
        "quantity": format(request.quantity.normalize(), "f"),
        "unit": request.unit,
        "priority": derive_priority(request.procurement_deadline, today) if live else request.priority,
        "planned_date": request.planned_date.isoformat(),
        "procurement_deadline": request.procurement_deadline.isoformat(),
        "quality_document": request.quality_document,
        "design_article": request.design_article,
        "link": request.link,
        "price": _money(request.price),
        "price_with_vat": _money(request.price_with_vat),
        "line_sum": _money(request.line_sum),
        "comment": request.comment,
        "task_type": request.task_type,
    }


def _withdrawal_reasons(items, uow_factory) -> dict:
    """RQ-10: why the withdrawn requests of a page were withdrawn — one statement, none when nothing was withdrawn."""
    if not any(item.status.value == "Отменено" for item in items):
        return {}
    with uow_factory() as uow:
        return withdrawal_reasons(uow, items)


def _reason_result(reasons: dict, item) -> dict:
    return {"withdraw_reason": reasons[item.id]} if item.id in reasons else {}


def _retry_transaction(operation):
    for attempt in range(2):
        try:
            return operation()
        except (IntegrityError, StaleDataError) as error:
            if attempt == 1:
                raise HTTPException(
                    status_code=409,
                    detail="Конкурентное изменение: повторите команду",
                ) from error
    raise AssertionError("unreachable")


def retransfer_lookup(stages: object | None) -> RetransferLookup | None:
    return stages if callable(getattr(stages, "covers_for", None)) else None  # type: ignore[return-value]


def _retransfer_results(items, uow: UnitOfWork, covers: RetransferLookup | None) -> dict:
    """RQ-03: for each request «В работе» of a page — what «Повторно в закупку» would send now, or why not."""
    in_work = [item for item in items if item.status.value == "В работе"]
    if not in_work or covers is None:
        return {}
    with uow:
        pending = pending_transfers(uow.requests, [item.id for item in in_work])  # this page's requests only
    lines = covers.covers_for([item.id for item in in_work])
    results = {}
    for item in in_work:
        found = lines.get(item.id, [])
        plan = plan_retransfer(item, found, pending.get(item.id, []))
        results[item.id] = {
            "retransfer_quantity": shown_quantity(plan.quantity) if plan.reason is None else None,
            "retransfer_reason": plan.reason,
            "retransfer_failed": plan.failed,
            "procurement_lines": describe(found) or None,
        }
    return results


@router.get("")
def list_requests(
    _principal: Annotated[Principal, Depends(requests_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(unit_of_work_factory)],
    stages: Annotated[ProcurementStageLookup | None, Depends(procurement_stage_lookup)],
    today: Annotated[date, Depends(moscow_today)],
    q: Annotated[str, Query(max_length=200)] = "",
    preset: Annotated[str, Query(max_length=32)] = "",
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict:
    """RQ-02/RQ-09 (21.12.2026): every request, not the newest 200 — the chips (`counts`, `all`) count all requests in
    the search on the server, `preset` picks one chip, the rows come a page at a time with their procurement stage."""
    try:
        page = list_requests_page(
            uow_factory(), stage_aggregate_of(stages), search=q, preset=preset, limit=limit, offset=offset,
        )
    except ValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    details_by_id = stages.details_for([item.id for item in page.items]) if stages is not None else {}
    retransfer = _retransfer_results(page.items, uow_factory(), retransfer_lookup(stages))
    reasons = _withdrawal_reasons(page.items, uow_factory)
    results = []
    for item in page.items:
        details = details_by_id.get(item.id)
        results.append({
            **_request_result(item, details.stage if details else None, today),
            **_procurement_result(details),
            **retransfer.get(item.id, {}),
            **_reason_result(reasons, item),
        })
    return {
        "requests": results,
        "total": page.total,
        "all": page.all_count,
        "counts": page.counts,
        "limit": limit,
        "offset": offset,
    }


@router.get("/mine")
def my_requests(
    principal: Annotated[Principal, Depends(myrequests_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(unit_of_work_factory)],
    stages: Annotated[ProcurementStageLookup | None, Depends(procurement_stage_lookup)],
    today: Annotated[date, Depends(moscow_today)],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    q: Annotated[str, Query(max_length=200)] = "",
) -> dict:
    """RQ-MINE: server-side filter by initiator, paginated, enriched with the procurement stage.

    Replaces the client-side name match over the latest 200 rows (NAV-1): filtered by the caller's
    own actor id, not a name match, and not capped to a fixed window.
    """
    items, total = my_requests_use_case(principal.actor.id, limit, offset, uow_factory(), q, stage_aggregate_of(stages))
    details_by_id = stages.details_for([item.id for item in items]) if stages is not None else {}
    reasons = _withdrawal_reasons(items, uow_factory)
    results = []
    for item in items:
        details = details_by_id.get(item.id)
        results.append(
            {
                **_request_result(item, details.stage if details else None, today),
                **_procurement_result(details),
                **_reason_result(reasons, item),
            }
        )
    return {
        "requests": results,
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.post("", status_code=201)
def create_requests(
    payload: CreateRequestsInput,
    idempotency_key: Annotated[
        str,
        Header(alias="Idempotency-Key", min_length=1, max_length=255),
    ],
    principal: Annotated[Principal, Depends(newrequest_principal)],
    now: Annotated[datetime, Depends(moscow_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(unit_of_work_factory)],
    projects: Annotated[ProjectRegistry | None, Depends(project_registry)],
) -> dict:
    try:
        drafts = tuple(item.to_domain() for item in payload.requests)
        ensure_internal_projects_open(drafts, projects)
        check_new_drafts(drafts, now.date())
        command = CreateRequestsCommand(
            creation_key=idempotency_key,
            drafts=drafts,
            actor=principal.actor,
            now=now,
        )
        requests = _retry_transaction(
            lambda: create_requests_use_case(command, uow_factory(), projects),
        )
    except ValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return {"requests": [_request_result(request) for request in requests]}


def _calc_number(value: str) -> str | None:
    number = parse_calc_number(value)
    return format(number.normalize(), "f") if number is not None else None


def _calc_preview(project: str, items: list[CalcItem], warnings: list[str] | None = None) -> dict:
    """The rows the dialog offers. What the marking printer uses up is not bought: it is left out and named in
    `warnings`, which «Из расчёта» shows."""
    items, note = split_printer_consumables(items)
    if note:
        warnings = [*(warnings or []), note]
    preview = {
        "project": project,
        "items": [
            {
                "item_type": item.item_type,
                "name": item.name,
                "quantity": _calc_number(item.quantity),
                "price": _calc_number(item.price),
                "price_with_vat": _calc_number(item.price_with_vat),
                "link": item.link,
                "country": item.country,
                "unit": item.unit,
                "quality_document": "",
                "planned_date": None,
            }
            for item in items
        ],
    }
    if warnings is not None:
        preview["warnings"] = warnings
    return preview


_CALC_SHEET_STATUS = {"config": 503, "access": 422, "unsupported": 422, "upstream": 502}


@router.post("/import/calc")
def extract_calculation(
    payload: CalcLinkInput,
    _principal: Annotated[Principal, Depends(newrequest_principal)],
    reader: Annotated[CalcSpreadsheetReader, Depends(calc_spreadsheet_reader)],
    projects: Annotated[ProjectRegistry | None, Depends(project_registry)],
) -> dict:
    """`portalExtractFromCalc(token, url)`: read the ЗКП sheet of the linked calculation.

    The unknown-project warning of `importRequests_` is shown already here, before anything is created.
    """
    try:
        extract = extract_from_calc(payload.url, reader)
    except ValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except CalcSheetError as error:
        raise HTTPException(status_code=_CALC_SHEET_STATUS.get(error.kind, 502), detail=str(error)) from error
    warning = import_project_warning(
        extract.project, projects.open_projects() if projects is not None else None
    )
    return _calc_preview(extract.project, extract.items, [warning] if warning else [])


@router.post("/import/parse")
def parse_calculation(
    payload: CalcGridInput,
    _principal: Annotated[Principal, Depends(newrequest_principal)],
) -> dict:
    """Fallback without Google: the ЗКП range pasted as a grid (plus ЗКЗ!B2 / file title if known)."""
    grid = [[cell or "" for cell in row[:20]] for row in payload.grid]
    return _calc_preview(calc_project(payload.project, payload.title), parse_zpk(grid))


def _checked_import(data, projects, today: date) -> tuple[RequestDraft, ...]:
    """RQ-07/RQ-16: purposes as the manual form checks them, then the dates and prices of new input."""
    drafts = tuple(build_import_drafts(data, directory_purposes(projects)))
    check_import_drafts(drafts, today)
    return drafts


@router.post("/import", status_code=201)
def import_requests(
    payload: CalcImportInput,
    idempotency_key: Annotated[
        str,
        Header(alias="Idempotency-Key", min_length=1, max_length=255),
    ],
    principal: Annotated[Principal, Depends(newrequest_principal)],
    now: Annotated[datetime, Depends(moscow_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(unit_of_work_factory)],
    projects: Annotated[ProjectRegistry | None, Depends(project_registry)],
) -> dict:
    """`importRequests_`: one batch, one `project.NNN`, never blocked by an unknown project."""
    try:
        data = payload.to_domain()
        command = CreateRequestsCommand(
            creation_key=idempotency_key,
            drafts=_checked_import(data, projects, now.date()),
            actor=principal.actor,
            now=now,
            designation_base=data.project.strip(),
            source="import",
        )
        requests = _retry_transaction(
            lambda: create_requests_use_case(command, uow_factory(), projects),
        )
    except ValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    warning = import_project_warning(data.project, projects.open_projects() if projects is not None else None)
    return {
        "requests": [_request_result(request) for request in requests],
        "warnings": [warning] if warning else [],
    }


@router.post("/handoff", status_code=202)
def handoff_requests(
    payload: HandoffRequestsInput,
    principal: Annotated[Principal, Depends(handoff_principal)],
    now: Annotated[datetime, Depends(moscow_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(unit_of_work_factory)],
    stages: Annotated[ProcurementStageLookup | None, Depends(procurement_stage_lookup)],
) -> dict:
    covers = retransfer_lookup(stages)
    if payload.retransfer and covers is None:
        raise HTTPException(status_code=422, detail="Нет данных закупки — повторно в закупку передать нельзя")
    try:
        buyer = section_allowed(principal, ("procurement",), "edit")
        command = HandoffRequestsCommand(
            request_ids=tuple(payload.request_ids),
            actor=principal.actor,
            now=now,
            retransfer=payload.retransfer,
            replace_failed=payload.replace_failed,
            as_buyer=buyer,
            own_only=not buyer and not section_allowed(principal, ("requests",), "edit"),
            expected_versions=payload.versions,
        )
        messages = _retry_transaction(
            lambda: handoff_requests_use_case(command, uow_factory(), covers),
        )
    except ValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except KeyError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    except StaleRequestVersion as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {
        "accepted": [
            {
                "request_id": message.payload["source_request_id"],
                "outbox_id": str(message.id),
                "idempotency_key": message.idempotency_key,
            }
            for message in messages
        ]
    }


_WINDOW_SECTIONS = ("requests", "myrequests", "newrequest")


def _window_command_owner(principal: Principal) -> bool:
    """RQ-10: who may fix or withdraw a request — anyone who files requests, their own only; «Заявки» on edit — any."""
    if not section_allowed(principal, _WINDOW_SECTIONS, "view"):
        raise HTTPException(status_code=403, detail="Заявки вам не открыты")
    return not section_allowed(principal, ("requests",), "edit")


def _window_command(operation, today: date | None = None):
    try:
        request = _retry_transaction(operation)
    except ValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except StaleRequestVersion as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except KeyError as error:
        raise HTTPException(status_code=404, detail="Заявка не найдена") from error
    except PermissionError as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    return _request_result(request, None, today)


@router.get("/{request_id}")
def read_request(
    request_id: UUID,
    principal: Annotated[Principal, Depends(authenticated_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(unit_of_work_factory)],
    stages: Annotated[ProcurementStageLookup | None, Depends(procurement_stage_lookup)],
    today: Annotated[date, Depends(moscow_today)],
) -> dict:
    """RQ-10: one request as stored now — the window reloads it after «Заявку изменили, пока вы правили». One's own
    request with any request section, any request with «Заявки»."""
    own_only = _window_command_owner(principal) and not section_allowed(principal, ("requests",), "view")
    try:
        request, reason = get_request_use_case(request_id, uow_factory())
    except KeyError as error:
        raise HTTPException(status_code=404, detail="Заявка не найдена") from error
    if own_only and request.actor.id != principal.actor.id:
        raise HTTPException(status_code=403, detail="Открыть можно только свою заявку")
    details = (stages.details_for([request.id]) if stages is not None else {}).get(request.id)
    return {
        **_request_result(request, details.stage if details else None, today),
        **_procurement_result(details),
        **({"withdraw_reason": reason} if reason is not None else {}),
    }


@router.put("/{request_id}")
def edit_request(
    request_id: UUID,
    payload: RequestEditInput,
    principal: Annotated[Principal, Depends(authenticated_principal)],
    now: Annotated[datetime, Depends(moscow_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(unit_of_work_factory)],
    today: Annotated[date, Depends(moscow_today)],
) -> dict:
    """RQ-10 (walk 21.12.2026): «Сохранить» in the request window — only while the request is «Новый», against the
    version the window was opened on (409 when it changed); the same checks as a new request (422 in Russian)."""
    own_only = _window_command_owner(principal)
    command = EditRequestCommand(
        request_id=request_id, expected_version=payload.version, edit=payload.to_domain(),
        actor=principal.actor, now=now, own_only=own_only,
    )
    return _window_command(lambda: edit_request_use_case(command, uow_factory()), today)


@router.post("/{request_id}/withdraw")
def withdraw_request(
    request_id: UUID,
    payload: WithdrawRequestInput,
    principal: Annotated[Principal, Depends(authenticated_principal)],
    now: Annotated[datetime, Depends(moscow_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(unit_of_work_factory)],
    today: Annotated[date, Depends(moscow_today)],
) -> dict:
    """RQ-10: «Отозвать» — a «Новый» request becomes «Отменено» (chip «Отменено») with the reason in the journal; refused
    once handed over; no way back."""
    own_only = _window_command_owner(principal)
    command = WithdrawRequestCommand(
        request_id=request_id, expected_version=payload.version, actor=principal.actor, now=now, own_only=own_only,
        reason=payload.reason,
    )
    return _window_command(lambda: withdraw_request_use_case(command, uow_factory()), today)
