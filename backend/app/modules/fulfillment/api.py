"""HTTP contract for human-bound production-kit fulfillment."""

from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm.exc import StaleDataError

from app.modules.warehouse.domain import WarehouseValidationError
from app.shared import article_match
from app.shared.clock import shop_now
from app.shared.http_auth import (
    Principal,
    authenticated_principal,
    section_allowed,
    fulfillment_admin_principal,
    fulfillment_edit_principal,
    fulfillment_handout_principal,
    fulfillment_view_principal,
)
from app.modules.requests.application import CalcSheetError
from app.modules.requests.domain import ValidationError as CalcValidationError
from app.shared.print_sheet import PrintSheet
from app.workflows import issue_calc
from app.workflows.fulfillment_links import links_for_requests
from app.workflows.kit_pick_scan import pick_scan, pick_scan_any
from app.workflows.kitset_reserve import spec_wants
from app.workflows.kit_pieces import delivered_pieces_for, over_reported
from app.workflows.kit_project_state import cancelled_projects_for_requests
from app.workflows.kit_arrival import KitArrival, arrivals_for_requests
from app.workflows.kit_start import KitStart, customers_for_requests, starts_for_requests
from app.shared.warehouse_location import SHELF_LETTERS, configured_rack_layout, place_code

from .application import (
    AbsentCommand,
    BindLotCommand,
    BindProjectLotsCommand,
    CompleteReturnCommand,
    ConcurrentFulfillmentUpdate,
    ConfirmOverReportCommand,
    CreateFulfillmentCommand,
    DeleteFulfillmentCommand,
    IssueBatchCommand,
    IssueCommand,
    IssuePortionCommand,
    MarkReadyCommand,
    MarkReturnedCommand,
    OffBookCommand,
    ProjectBinding,
    ReturnDisposition,
    ReturnToStockCommand,
    UnitOfWork,
    UnbindLotCommand,
    VersionedFulfillmentCommand,
    CloseRemainderCommand,
    CorrectLineUnitCommand,
    bind_lot,
    bind_project_lots,
    set_absent,
    set_off_book,
    build_issue_return_sheet,
    cancel_fulfillment,
    close_issued,
    close_remainder,
    correct_line_unit,
    free_for_project,
    project_reserve_by_lot,
    reserve_holders,
    complete_kit,
    complete_return,
    confirm_over_report,
    issue_portion,
    portion_preview,
    CreateExtraIssueCommand,
    ExtraIssueLine,
    HandedOut,
    HandOutCommand,
    HandOutItem,
    create_extra_issue,
    create_fulfillment,
    delete_fulfillment,
    hand_out,
    handout_place,
    issue_batch,
    issue_fulfillment,
    issue_picked,
    mark_ready,
    mark_returned,
    position_count,
    return_to_kitting,
    return_to_stock,
    unbind_lot,
)
from .domain import (
    PORTION_FROM, DuplicateKitRequest, FulfillmentLine, FulfillmentRequest, FulfillmentStatus, FulfillmentValidationError,
    HandoutKind, Receiver, broken_piece, kit_title, plural, project_of, shown_quantity,
)
from .issue_sheet import build_issue_print_sheet
from .pick_found import (
    FOUND,
    BindFoundCommand,
    FoundPosition,
    TakeLinesCommand,
    bind_found,
    found_by_project,
    found_for_request,
    group_counts,
    take_lines,
)
from .pick_items import (
    AbsentItemsCommand, FoundItem, TakeItem, TakeItemsCommand, found_with_items, mark_items_absent, take_items,
    take_message,
)
from .pick_scan import PickScanRefused, PickScanResult, UndoPickCommand, undo_pick
from .shortage import shortage


router = APIRouter(prefix="/api/issues", tags=["fulfillment"])
Quantity = Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=6)]
NonnegativeQuantity = Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=6)]
OptionalQuantity = Annotated[Decimal | None, Field(max_digits=18, decimal_places=6)]


class CreateLinePayload(BaseModel):
    article: str = Field(default="", max_length=255)
    name: str = Field(min_length=1, max_length=1024)
    unit: str = Field(min_length=1, max_length=32)
    requirement: Quantity
    lot_id: UUID | None = None


class CreatePayload(BaseModel):
    purpose: str = Field(min_length=1, max_length=512)
    deadline: date | None = None
    lines: list[CreateLinePayload] = Field(min_length=1, max_length=500)
    # queueIssueRequest shortNote: shortfalls already known on picking (IssueCalc: «нет на складе»).
    short_note: list[Annotated[str, Field(max_length=1024)]] = Field(default_factory=list, max_length=500)
    # «+ Заявка»: the person chose every lot himself. Absent («Заявка по расчёту», an old screen) — the request stays «Новая».
    picked_by_hand: bool = False


class CalcPreviewPayload(BaseModel):
    url: str = Field(min_length=1, max_length=2048)
    warehouse: str = Field(min_length=1, max_length=8)


class VersionPayload(BaseModel):
    version: int = Field(ge=1)


class CloseRemainderPayload(VersionPayload):
    """«Закрыть остаток»: the reason is required (checked by the domain, so the text is Russian and names the rule)."""
    reason: str = Field(default="", max_length=2000)


class ReceiverPayload(BaseModel):
    """«Получил»: who takes the handout — the staff id when picked from the list, the name always (blank → 422)."""
    staff_id: UUID | None = None
    name: str = Field(max_length=255)

    def receiver(self) -> Receiver:
        return Receiver.of(self.name, self.staff_id)


class IssuePayload(VersionPayload):
    received_by: ReceiverPayload


class ExtraLinePayload(BaseModel):
    article: str = Field(default="", max_length=255)
    name: str = Field(default="", max_length=1024)
    unit: str = Field(min_length=1, max_length=32)
    quantity: Quantity


class ExtraIssuePayload(BaseModel):
    """«Довыдать» on an issued kit: chosen positions with quantities and why."""
    reason: str = Field(min_length=1, max_length=200)
    deadline: date | None = None
    lines: list[ExtraLinePayload] = Field(min_length=1, max_length=500)


class BindPayload(VersionPayload):
    lot_id: UUID


class ProjectBindPayload(BaseModel):
    """«Запросы на комплектацию»: lots (or «есть, но не заведено») for one item across every КБ of the project."""
    article: str = Field(default="", max_length=255)
    name: str = Field(default="", max_length=1024)
    lot_ids: list[UUID] = Field(default_factory=list, max_length=50)
    off_book: bool = False
    # «Сколько есть?» (owner 14.10.2026): only this much is «есть, но не заведено»; None — the whole waiting need.
    # No sign rule here: ≤ 0 and more than waits are refused by the application with a Russian 422.
    off_book_quantity: OptionalQuantity = None
    # The version of every request the screen showed: {request_id: version}.
    versions: dict[UUID, Annotated[int, Field(ge=1)]] = Field(default_factory=dict, max_length=500)
    # Позиция «на весь заказ» — одна единица: только строки в ней (`same_unit`); не задано — все строки позиции.
    unit: str | None = Field(default=None, max_length=64)


class OffBookPayload(VersionPayload):
    """«есть, но не заведено» on one line; `quantity` below its need splits it (the rest keeps waiting)."""
    quantity: OptionalQuantity = None


class PlacePayload(BaseModel):
    """«Отправить на выдачу» address as the warehouse keeps it (ih-rack / ih-shelf / ih-num / ih-slot)."""
    rack: str = Field(default="", max_length=8)
    shelf: str = Field(default="", max_length=8)
    num: str = Field(default="", max_length=8)
    slot: str = Field(default="", max_length=8)


class ReadyPayload(VersionPayload):
    # Either a ready place string (fallback, old addresses) or `place` — the code is glued here (placeCode_), so
    # every screen writes the same format (portalIssueStatus, owner 03.09.2026).
    handout_location: str | None = Field(default=None, max_length=255)
    place: PlacePayload | None = None


class ReturnedPayload(VersionPayload):
    return_location: str = Field(min_length=1, max_length=255)


class ReturnLinePayload(BaseModel):
    line_id: UUID
    returned_good: NonnegativeQuantity = Decimal("0")
    defective_returned: NonnegativeQuantity = Decimal("0")
    defective_missing: NonnegativeQuantity = Decimal("0")
    storage_location: str | None = Field(default=None, max_length=16)


class CompleteReturnPayload(VersionPayload):
    lines: list[ReturnLinePayload] = Field(min_length=1, max_length=500)


def fulfillment_uow_factory(request: Request) -> Callable[[], UnitOfWork]:
    factory = getattr(request.app.state, "fulfillment_uow_factory", None)
    if not callable(factory):
        raise HTTPException(status_code=503, detail="База ERP не настроена")
    return factory


def _number(value: Decimal) -> str:
    return format(value.normalize(), "f")


def _stamp(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _norm(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return format(value.quantize(Decimal("0.000001")).normalize(), "f")


_NO_START = object()


def _arrival_field(arrival: KitArrival | None) -> dict | None:
    """Доска набора, «Ждёт поставки»: когда придёт недостающая позиция (`kit_arrival`); null — закупки по ней не нашли."""
    if arrival is None:
        return None
    return {"date": arrival.day.isoformat(), "kind": arrival.kind, "source": arrival.source, "overdue": arrival.overdue}


def _start_fields(start: KitStart | None) -> dict:
    """Доска набора: когда КБ уходит в цех (самое раннее плановое начало живого задания) и кто начинает; null — у КБ
    нет живых заданий (или производство не подключено)."""
    if start is None:
        return {"workshop_start": None, "executor": None}
    return {
        "workshop_start": {
            "planned_start": _stamp(start.planned_start), "task_id": str(start.task_id), "task_number": start.task_number,
        },
        "executor": None if start.executor_id is None and not start.executor_name else {
            "staff_id": str(start.executor_id) if start.executor_id else None, "name": start.executor_name,
        },
    }


def _result(request: FulfillmentRequest, start: KitStart | None | object = _NO_START) -> dict:
    """`start` given (the list and the pick-board routes read production once per project) → the answer carries
    `workshop_start` and `executor`; single-request writes leave both out, the screen keeps what the list showed."""
    norms = request.line_norms()
    body = {
        "id": str(request.id),
        "number": request.number,
        "version": request.version,
        "created_at": request.created_at.isoformat(),
        "requester": request.requester,
        "purpose": request.purpose,
        "deadline": request.deadline.isoformat() if request.deadline else None,
        "status": request.status.value,
        "state": request.state_word,  # слово доски для человека (обход 09.12); хранимый статус — `status`
        "kind": request.kind.value,
        "handout_location": request.handout_location,
        "return_location": request.return_location,
        "fully_reserved": request.fully_reserved,
        "shortfall": request.shortfall,
        "project": project_of(request.purpose),
        "at_work": _stamp(request.at_work),
        "at_picked": _stamp(request.at_picked),
        "at_issued": _stamp(request.at_issued),
        "at_returned": _stamp(request.at_returned),
        "at_closed": _stamp(request.at_closed),
        # Portions «выдать на N шт»: КБ quantity (None — issued whole only), pieces out, pieces an over-report
        # confirmation took off, «набрано на» (pieces whose share of every position is picked, issued included), left.
        "kb_quantity": request.kb_quantity,
        "pieces_issued": request.pieces_issued,
        "pieces_waived": request.pieces_waived,
        "pieces_covered": request.pieces_covered,
        "pieces_left": request.pieces_left,
        # «Закрыть остаток»: the КБ before the close and who / when / why (None — the remainder was not closed).
        "remainder_closed": {
            "kb_quantity": request.remainder_closed.kb_quantity,
            "by": request.remainder_closed.by,
            "at": _stamp(request.remainder_closed.at),
            "reason": request.remainder_closed.reason,
        } if request.remainder_closed is not None else None,
        # «Получил»: every handout with its receiver (migration 0249); none for requests issued before it.
        "handouts": [
            {
                "seq": handout.seq,
                "kind": handout.kind.value,
                "pieces": handout.pieces,
                "issued_at": _stamp(handout.issued_at),
                "issued_by": handout.issued_by,
                "receiver": {
                    "staff_id": str(handout.receiver.staff_id) if handout.receiver.staff_id else None,
                    "name": handout.receiver.name,
                },
            }
            for handout in request.handouts
        ],
        "lines": [
            {
                "id": str(line.id),
                "requirement_id": str(line.requirement_id),
                "article": line.article,
                "name": line.name,
                "unit": line.unit,
                "requirement": _number(line.requirement),
                "reserved": _number(line.reserved),
                "issued": _number(line.issued),
                "returned_good": _number(line.returned_good),
                "defective_returned": _number(line.defective_returned),
                "defective_missing": _number(line.defective_missing),
                "consumed": _number(line.consumed),
                "off_book": line.off_book,
                "absent_at": _stamp(line.absent_at),
                "absent_by": line.absent_by or None,
                "norm": _norm(norms.get(line.id)),  # the position's need per piece of the КБ
                "lot": None if line.lot is None else {
                    "id": str(line.lot.lot_id),
                    "warehouse": line.lot.warehouse,
                    "grn": line.lot.grn,
                    "package": line.lot.package,
                    "storage_location": line.lot.storage_location,
                },
            }
            for line in request.lines
        ],
    }
    if start is not _NO_START:
        body.update(_start_fields(start))
    return body


# Where the returned quantity went, by the field of the journal's row (`fulfillment.returned_to_stock`).
_RETURNED_TO = (("returned_good", "stock"), ("defective_returned", "scrap"), ("defective_missing", "scrap_missing"))


def _returns(request: FulfillmentRequest, uow: UnitOfWork) -> list[dict]:
    """«История» of the card: who returned what and when, from the journal, oldest first. `to`: «stock» — good, back in its
    lot; «scrap» — a defect handed back; «scrap_missing» — a defect not handed back. The legacy «Возврат принят» kept no
    lines: an entry with `lines` empty. A request nothing came back on is not looked up."""
    if not any(line.returned_good or line.defective_returned or line.defective_missing for line in request.lines):
        return []
    units = {str(line.id): line.unit for line in request.lines}
    return [{
        "at": _stamp(event.occurred_at),
        "by": event.actor.name,
        "lines": [
            {"line_id": row["line_id"], "name": row.get("name", ""), "qty": row[field],
             "unit": units.get(row["line_id"], ""), "to": to}
            for row in event.details.get("lines") or () for field, to in _RETURNED_TO if Decimal(row.get(field) or "0") > 0
        ],
    } for event in uow.audit.for_aggregate(
        request.id, ("fulfillment.returned_to_stock", "fulfillment.return_completed"))]


def _results(http_request: Request, requests) -> list[dict]:
    """Request results with `workshop_start`/`executor`: one production read per project of the batch."""
    requests = list(requests)
    starts = starts_for_requests(requests, getattr(http_request.app.state, "production_read_uow_factory", None))
    return [_result(request, starts.get(request.id)) for request in requests]


def _conflict_detail(error: Exception) -> str:
    """409 text of a write the database refused: the live-kit UNIQUE (two presses at once) gets its own words."""
    if "uq_fulfillment_requests_live_kit" in str(error) or "fulfillment_requests.project_key" in str(error):
        return "Заявка на эту КБ проекта уже есть (создана только что) — обновите экран"
    return "Конкурентное изменение: обновите данные"


RETRYABLE_SQLSTATES = frozenset({"40P01", "40001"})  # deadlock_detected, serialization_failure


def _run(operation) -> dict:
    try:
        request = operation()
    except DuplicateKitRequest as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except (FulfillmentValidationError, WarehouseValidationError) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except ConcurrentFulfillmentUpdate as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except KeyError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except (IntegrityError, StaleDataError) as error:
        raise HTTPException(status_code=409, detail=_conflict_detail(error)) from error
    except OperationalError as error:
        # PostgreSQL aborted one of two concurrent writers (deadlock 40P01, serialization 40001), e.g. «Вернуть на склад»
        # against a portion issue on the same lot: nothing was written — the user repeats the action.
        if getattr(error.orig, "sqlstate", None) in RETRYABLE_SQLSTATES:
            raise HTTPException(status_code=409, detail="Заявку или её партии меняли одновременно с вами — повторите действие") from error
        raise
    return {"request": _result(request)}


@router.get("")
def requests(
    http_request: Request,
    _principal: Annotated[Principal, Depends(fulfillment_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
    now: Annotated[datetime, Depends(shop_now)],
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    after: UUID | None = None,
    starts: bool = False,
) -> dict:
    """`starts=1` (доски набора и выдачи) — заявки несут `workshop_start` и `executor` (одно чтение производства на
    проект) и позиции — `arrival` (когда придёт недостающее, `kit_arrival`); без него производство на «когда в цех» не читается и полей в ответе нет."""
    with uow_factory() as uow:
        if after is not None and uow.fulfillment.get(after) is None:
            raise HTTPException(status_code=404, detail="Курсор выдачи не найден")
        rows = list(uow.fulfillment.list(limit + 1, after))
        page = rows[:limit]
        # «Отправить на выдачу» in one click: a complete kit carries the place the screen offers (G1-T3); a kit
        # «Выдать набранное» takes carries the place its picked part goes through.
        places = {
            request.id: handout_place(request, uow) for request in page
            if request.status is FulfillmentStatus.COMPLETE or request.partly_issuable
        }
        returns = {request.id: _returns(request, uow) for request in page}
    links = links_for_requests(page, getattr(http_request.app.state, "techcards_uow_factory", None))
    # «Сдано больше, чем выдано»: one batched read of production for the whole page (null — production not wired, the
    # kit has no КБ quantity, or its status does not take a confirmation: only PORTION_FROM kits are read, so a 300-row
    # list never reads production for closed projects).
    confirmable = [request for request in page if request.status in PORTION_FROM]
    ready = delivered_pieces_for(confirmable, getattr(http_request.app.state, "production_read_uow_factory", None))
    # «Когда в цех» on the kitting board: one production read per project, not per request — and, like the delivered
    # pieces, only for kits not yet issued in full (null for the rest).
    kit_starts = (
        starts_for_requests(confirmable, getattr(http_request.app.state, "production_read_uow_factory", None))
        if starts else None
    )
    # «Ждёт поставки»: дата прихода недостающих позиций — одно чтение закупки на проект страницы, только с `starts=1`.
    arrivals = (
        arrivals_for_requests(page, getattr(http_request.app.state, "procurement_uow_factory", None), now.date()) if starts else None
    )
    # Фильтр «Заказчик» на доске: заказчик проекта из плана производства, одно чтение на страницу, только с `starts=1`.
    customers = (
        customers_for_requests(page, getattr(http_request.app.state, "production_read_uow_factory", None)) if starts else None
    )
    # «Проект отменён» (обход 26.12): отмена проекта заявку и её резерв не снимает — доска и окно говорят об этом сами.
    cancelled = (
        cancelled_projects_for_requests(page, getattr(http_request.app.state, "production_read_uow_factory", None)) if starts else None
    )
    results = []
    for request in page:
        result = _result(request, kit_starts.get(request.id)) if kit_starts is not None else _result(request)
        if customers is not None:
            result["customer"] = customers.get(request.id, "")
        if cancelled is not None:
            result["project_cancelled"] = cancelled[request.id]
        for line in result["lines"]:
            line["links"] = links.get(UUID(line["id"]), [])
            if arrivals is not None:
                line["arrival"] = _arrival_field(arrivals.get(UUID(line["id"])))
        result["returns"] = returns[request.id]
        result["ready_pieces"] = ready.get(request.id)
        result["over_reported"] = over_reported(result["ready_pieces"], request.pieces_issued, request.pieces_waived)
        if request.id in places:
            result["handout_place"] = places[request.id]
        results.append(result)
    layout = configured_rack_layout()
    return {
        "requests": results,
        "next_cursor": str(page[-1].id) if len(rows) > limit else None,
        # issueCardResp_ `places.config`: the rack layout for the handout address fields.
        "places": {
            "racks": layout.racks,
            "shelves": layout.shelves,
            "per_rack": {str(rack): count for rack, count in layout.per_rack.items()},
            "slots": SHELF_LETTERS,
        },
    }


_CALC_SHEET_STATUS = {"config": 503, "access": 422, "unsupported": 422, "upstream": 502}
CALC_UNAVAILABLE = "Чтение расчёта сейчас недоступно — оформите заявку через «+ Заявка»"


@router.post("/calc-preview")
def calc_preview(
    payload: CalcPreviewPayload,
    request: Request,
    _principal: Annotated[Principal, Depends(fulfillment_edit_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    """«Заявка по расчёту» (Issue.gs issueCalcPreview): the ЗКП positions of the linked calculation, matched against the
    warehouse and picked FIFO. Creating the request goes through POST /api/issues with the picked lots + shortNote."""
    try:
        return issue_calc.issue_calc_preview(
            payload.url, payload.warehouse, issue_calc.calc_reader(request.app.state), uow_factory,
        )
    except (issue_calc.IssueCalcError, CalcValidationError) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except CalcSheetError as error:
        # «не настроено» / ключ не читается: the requests module's text points to a range field this form has not
        # (walkthrough 12.12) — here the way out is a manual request.
        detail = CALC_UNAVAILABLE if error.kind == "config" else str(error)
        raise HTTPException(status_code=_CALC_SHEET_STATUS.get(error.kind, 502), detail=detail) from error


@router.get("/lots")
def available_lots(
    _principal: Annotated[Principal, Depends(fulfillment_edit_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
    q: Annotated[str, Query(max_length=255)] = "",
    project: Annotated[str, Query(max_length=255)] = "",
) -> dict:
    """`project` (optional): the kit's project — its own reserves on a lot («Со склада» covers and the techcard
    reserves of any of its КБ) count as available: `available` = ДОСТУПНО + `reserved` (the project's part), the same
    shape as /api/kitsets/lots. With a project, `reserved_lots` lists the lots with a balance that other projects hold
    in full — not to take, only to see where the rest lies (`held_by`: «591К.4 КБ2, …»), as the warehouse search shows."""
    with uow_factory() as uow:
        lots = uow.warehouse.filtered(query=q, include_zero=False)
        held = project_reserve_by_lot(uow, lots, project.strip())
        taken = [lot for lot in lots if free_for_project(lot, held) <= 0 and lot.reserved > 0] if project.strip() else []
        holders = reserve_holders(uow, taken)
    candidates = [
        lot for lot in lots
        if free_for_project(lot, held) > 0  # portalIssueStock: every lot with a balance, whatever its unit
    ]  # portalIssueStock: the whole warehouse at once, the browser searches
    reserved_lots = [{
        "id": str(lot.id), "lot_id": str(lot.id), "warehouse": lot.warehouse, "grn": lot.grn, "package": lot.package,
        "article": lot.article, "name": lot.name, "unit": lot.unit, "storage_location": lot.storage_location,
        "available": "0", "reserved": _number(lot.reserved), "held_by": ", ".join(holders.get(lot.id, [])),
    } for lot in taken]
    return {**({"reserved_lots": reserved_lots} if project.strip() else {}), "lots": [{
        "id": str(lot.id),
        "lot_id": str(lot.id),
        "warehouse": lot.warehouse,
        "grn": lot.grn,
        "package": lot.package,
        "article": lot.article,
        "name": lot.name,
        "unit": lot.unit,
        "storage_location": lot.storage_location,
        "available": _number(free_for_project(lot, held)),
        **({"reserved": _number(held[lot.id])} if held.get(lot.id) else {}),
    } for lot in candidates]}


_CANDIDATES_SHOWN = 10


@router.get("/projects/{project}/candidates")
def project_candidates(
    project: str,
    _principal: Annotated[Principal, Depends(fulfillment_edit_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    """«Возможно есть» (owner 12.10.2026): for every position of the project's requests, the warehouse lots that may be
    it — by the position's name first, the КД article only when the name finds nothing; exact before fuzzy
    (`app.shared.article_match`), `by` says which — in ONE pass over the stock. `available` is what
    the project's kit can take (ДОСТУПНО + its own reserve), a lot with nothing to take is not offered. Read-only."""
    project = project.strip()
    with uow_factory() as uow:
        positions: dict[tuple[str, str], str] = {}
        after = None
        while True:
            page = list(uow.fulfillment.list(limit=200, after_id=after))
            for request in page:
                if project_of(request.purpose) != project:
                    continue
                for line in request.lines:
                    positions.setdefault((line.article, line.name), line.unit)
            if len(page) < 200:
                break
            after = page[-1].id
        return _candidates(uow, project, positions)


class CandidatePosition(BaseModel):
    article: str = Field(default="", max_length=255)
    name: str = Field(default="", max_length=512)
    unit: str = Field(default="", max_length=32)


class CandidatesPayload(BaseModel):
    positions: list[CandidatePosition] = Field(default_factory=list, max_length=1000)


def stock_candidates_principal(
    principal: Annotated[Principal, Depends(authenticated_principal)],
) -> Principal:
    """Who may see what the warehouse holds: «Склад» (view) or the kitting desk («Комплектация», edit)."""
    if principal.service or not (
        section_allowed(principal, ("warehouse",), "view") or section_allowed(principal, ("fulfillment",), "edit")
    ):
        raise HTTPException(status_code=403, detail="Остатки склада вам не открыты")
    return principal


@router.post("/projects/{project}/candidates")
def positions_candidates(
    project: str,
    payload: CandidatesPayload,
    _principal: Annotated[Principal, Depends(stock_candidates_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    """«Возможно есть» for the positions the caller names — the project's «Снабжение» lists its spec positions before
    any kit request exists. The same lots, matcher and answer as the GET; the project's own reserves count as free."""
    positions: dict[tuple[str, str], str] = {}
    for item in payload.positions:
        positions.setdefault((item.article.strip(), item.name.strip()), item.unit.strip())
    with uow_factory() as uow:
        return _candidates(uow, project.strip(), positions)


def _candidates(uow, project: str, positions: dict[tuple[str, str], str]) -> dict:
    """One pass over the stock for every (article, name) position: by the name, else by the КД article."""
    lots = uow.warehouse.filtered(include_zero=False) if positions else []
    held = project_reserve_by_lot(uow, lots, project)
    free = [lot for lot in lots if free_for_project(lot, held) > 0]
    result = []
    for (article, name), unit in positions.items():
        found = article_match.candidates(article, name, free)
        result.append({
            "article": article,
            "name": name,
            "unit": unit,
            "candidates": [{
                "id": str(lot.id),
                "lot_id": str(lot.id),
                "warehouse": lot.warehouse,
                "grn": lot.grn,
                "package": lot.package,
                "article": lot.article,
                "name": lot.name,
                "unit": lot.unit,
                "storage_location": lot.storage_location,
                "available": _number(free_for_project(lot, held)),
                "kind": match.kind,
                "match": match.label,
                "by": match.basis,
            } for match, lot in found[:_CANDIDATES_SHOWN]],
            "more": max(len(found) - _CANDIDATES_SHOWN, 0),
        })
    return {"positions": result}


def _print_response(
    request_id: UUID,
    uow_factory: Callable[[], UnitOfWork],
    now: datetime,
    build: Callable[[FulfillmentRequest, datetime, UnitOfWork], PrintSheet],
) -> dict:
    with uow_factory() as uow:
        request = uow.fulfillment.get(request_id)
        if request is None:
            raise HTTPException(status_code=404, detail="Заявка на выдачу не найдена")
        try:
            sheet = build(request, now, uow)
        except FulfillmentValidationError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
    return {"sheet": sheet.to_dict()}


@router.get("/{request_id}/print")
def print_issue(
    request_id: UUID,
    _principal: Annotated[Principal, Depends(fulfillment_view_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    return _print_response(request_id, uow_factory, now, _issue_sheet)


def _issue_sheet(request: FulfillmentRequest, now: datetime, uow: UnitOfWork) -> PrintSheet:
    """Лист выдачи: взятые партии — как их помнит склад сейчас, ждущие строки — с партиями, которые предлагает набор."""
    offers = ({position.line_id: position for position in found_for_request(uow, request.id, now.date())}
              if any(line.waiting for line in request.lines) else {})
    wanted = {line.lot.lot_id for line in request.lines if line.lot is not None}
    wanted |= {lot.lot_id for offer in offers.values() for lot in offer.lots}
    return build_issue_print_sheet(request, now, uow.fulfillment.lots_by_ids(wanted), offers)


@router.get("/{request_id}/return-sheet")
def print_return_sheet(
    request_id: UUID,
    _principal: Annotated[Principal, Depends(fulfillment_view_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    return _print_response(request_id, uow_factory, now, lambda request, now, _uow: build_issue_return_sheet(request, now))


OVERDUE_WARNING = "Срок уже прошёл — заявка встанет в «Просрочено»"


@router.post("")
def create(
    payload: CreatePayload,
    principal: Annotated[Principal, Depends(fulfillment_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=255)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    """`warnings` — что сказать человеку, не отказывая: прошедший срок принимается (просроченный заказ набирают именно
    тогда, когда срок уже прошёл), дробные штуки тоже (их приносит расчёт, руками там не поправить)."""
    body = _run(lambda: create_fulfillment(
        CreateFulfillmentCommand(
            idempotency_key=idempotency_key,
            purpose=payload.purpose.strip(),
            deadline=payload.deadline,
            lines=tuple(FulfillmentLine.create(
                article=line.article,
                name=line.name,
                unit=line.unit,
                requirement=line.requirement,
            ) for line in payload.lines),
            lot_ids=tuple(line.lot_id for line in payload.lines) if any(line.lot_id for line in payload.lines) else (),
            short_note=tuple(payload.short_note),
            actor=principal.actor,
            now=now,
            picked_by_hand=payload.picked_by_hand,
        ),
        uow_factory(),
    ))
    warnings = [OVERDUE_WARNING] if payload.deadline is not None and payload.deadline < now.date() else []
    warnings += [f"«{line.name}»: {shown_quantity(line.requirement)} {line.unit} — штуки не целым числом, проверьте количество"
                 for line in payload.lines if broken_piece(line.requirement, line.unit)]
    return {**body, "warnings": warnings}


@router.post("/{request_id}/lines/{line_id}/bind")
def bind(
    request_id: UUID,
    line_id: UUID,
    payload: BindPayload,
    principal: Annotated[Principal, Depends(fulfillment_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    return _run(lambda: bind_lot(BindLotCommand(
        request_id=request_id,
        expected_version=payload.version,
        line_id=line_id,
        lot_id=payload.lot_id,
        actor=principal.actor,
        now=now,
    ), uow_factory()))


class CorrectUnitPayload(VersionPayload):
    """«Исправить единицу позиции»: the new unit and the new quantity together, plus why."""
    unit: str = Field(default="", max_length=64)
    quantity: Quantity | None = None  # > 0, Numeric(18, 6): no silent rounding or overflow
    reason: str = Field(default="", max_length=2000)


@router.post("/{request_id}/lines/{line_id}/unit")
def correct_unit(
    request_id: UUID,
    line_id: UUID,
    payload: CorrectUnitPayload,
    principal: Annotated[Principal, Depends(fulfillment_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    """A need written in the wrong unit, before any lot is bound: unit + quantity + reason (422 in Russian otherwise),
    stale version → 409. The project's specification is not touched."""
    return _run(lambda: correct_line_unit(CorrectLineUnitCommand(
        request_id=request_id, expected_version=payload.version, actor=principal.actor, now=now,
        line_id=line_id, unit=payload.unit, quantity=payload.quantity, reason=payload.reason,
    ), uow_factory()))


@router.delete("/{request_id}/lines/{line_id}/bind")
def unbind(
    request_id: UUID,
    line_id: UUID,
    payload: VersionPayload,
    principal: Annotated[Principal, Depends(fulfillment_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    return _run(lambda: unbind_lot(UnbindLotCommand(
        request_id=request_id,
        expected_version=payload.version,
        line_id=line_id,
        actor=principal.actor,
        now=now,
    ), uow_factory()))


def _off_book(request_id: UUID, line_id: UUID, payload: VersionPayload, principal: Principal, now: datetime,
              uow_factory: Callable[[], UnitOfWork], off_book: bool) -> dict:
    return _run(lambda: set_off_book(OffBookCommand(
        request_id=request_id,
        expected_version=payload.version,
        line_id=line_id,
        off_book=off_book,
        quantity=payload.quantity if off_book and isinstance(payload, OffBookPayload) else None,
        actor=principal.actor,
        now=now,
    ), uow_factory()))


@router.post("/{request_id}/lines/{line_id}/off-book")
def mark_off_book(
    request_id: UUID,
    line_id: UUID,
    payload: OffBookPayload,
    principal: Annotated[Principal, Depends(fulfillment_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    """«есть, но не заведено»: the waiting position passes without a lot and without a stock movement; `quantity`
    below the need splits the line and the rest keeps waiting."""
    return _off_book(request_id, line_id, payload, principal, now, uow_factory, True)


@router.delete("/{request_id}/lines/{line_id}/off-book")
def clear_off_book(
    request_id: UUID,
    line_id: UUID,
    payload: VersionPayload,
    principal: Annotated[Principal, Depends(fulfillment_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    return _off_book(request_id, line_id, payload, principal, now, uow_factory, False)


def _absent(request_id: UUID, line_id: UUID, payload: VersionPayload, principal: Principal, now: datetime,
            uow_factory: Callable[[], UnitOfWork], absent: bool) -> dict:
    return _run(lambda: set_absent(AbsentCommand(
        request_id=request_id,
        expected_version=payload.version,
        line_id=line_id,
        absent=absent,
        actor=principal.actor,
        now=now,
    ), uow_factory()))


@router.post("/{request_id}/lines/{line_id}/absent")
def mark_absent(
    request_id: UUID,
    line_id: UUID,
    payload: VersionPayload,
    principal: Annotated[Principal, Depends(fulfillment_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    """«нет на складе»: the storekeeper confirms the part is absent — the line stays open as a shortage, supply is told
    once, «есть, но не заведено» on it is dropped. A repeat on a marked line changes nothing."""
    return _absent(request_id, line_id, payload, principal, now, uow_factory, True)


@router.delete("/{request_id}/lines/{line_id}/absent")
def clear_absent(
    request_id: UUID,
    line_id: UUID,
    payload: VersionPayload,
    principal: Annotated[Principal, Depends(fulfillment_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    return _absent(request_id, line_id, payload, principal, now, uow_factory, False)


@router.post("/projects/{project}/bind-lots")
def bind_lots_for_project(
    project: str,
    payload: ProjectBindPayload,
    principal: Annotated[Principal, Depends(fulfillment_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    """One item gets one or several ГРН for every КБ of the project at once (owner 05.10.2026): КБ1, КБ2 … КБ10, lots
    FIFO by ГРН, a short lot splits the line, the rest stays waiting. `off_book` marks the item «есть, но не заведено»
    on every waiting line instead. One transaction; a request changed since the screen loaded → 409."""
    try:
        result = bind_project_lots(BindProjectLotsCommand(
            project=project.strip(),
            article=payload.article,
            name=payload.name,
            lot_ids=tuple(payload.lot_ids),
            off_book=payload.off_book,
            versions=dict(payload.versions),
            actor=principal.actor,
            now=now,
            off_book_quantity=payload.off_book_quantity,
            unit=payload.unit or None,
        ), uow_factory())
    except DuplicateKitRequest as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except (FulfillmentValidationError, WarehouseValidationError) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except ConcurrentFulfillmentUpdate as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except KeyError as error:
        raise HTTPException(status_code=404, detail="Партия не найдена на складе") from error
    except (IntegrityError, StaleDataError) as error:
        raise HTTPException(status_code=409, detail="Конкурентное изменение: обновите данные") from error
    kbs = len({item.request_id for item in result.bound})
    label = payload.name or payload.article
    if payload.off_book:
        marked = sum((item.quantity for item in result.bound), Decimal("0"))
        message = f"«{label}»: есть, но не заведено — {shown_quantity(marked)} {result.unit}".rstrip() + f" в {kbs} КБ"
        if result.short > 0:
            message += f"; не хватает {shown_quantity(result.short)} {result.unit}".rstrip() + " — эти позиции ждут поставки"
        message += "."
    else:
        message = f"«{label}»: партии привязаны — строк {len(result.bound)} в {kbs} КБ."
        if result.short > 0:
            message += f" Не хватает {shown_quantity(result.short)} {result.unit}".rstrip() + " — эти позиции ждут поставки."
    return {
        "bound": [{
            "request_id": str(item.request_id),
            "number": item.number,
            "kb": item.kb,
            "line_id": str(item.line_id),
            "lot_id": str(item.lot_id) if item.lot_id else None,
            "grn": item.grn,
            "quantity": _number(item.quantity),
            "off_book": item.off_book,
        } for item in result.bound],
        "short": _number(result.short),
        "message": message,
        "requests": [_result(request) for request in result.requests],
    }


# ── Доска набора комплектов: найдено на складе, скан ГРН, набрать найденное ────


def _guarded(operation):
    """The write's own value; refusals mapped as every fulfillment write maps them (422 Russian text, 409 conflict)."""
    try:
        return operation()
    except DuplicateKitRequest as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except (FulfillmentValidationError, WarehouseValidationError) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except ConcurrentFulfillmentUpdate as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except KeyError as error:
        raise HTTPException(status_code=404, detail="Партия или заявка не найдена — обновите экран") from error
    except (IntegrityError, StaleDataError) as error:
        raise HTTPException(status_code=409, detail=_conflict_detail(error)) from error
    except OperationalError as error:
        # PostgreSQL снял одного из двух писателей (взаимная блокировка 40P01, сериализация 40001): транзакция откатилась,
        # не записано ничего — человек повторяет действие (порядок блокировок: `pick_items.take_items`).
        if getattr(error.orig, "sqlstate", None) in RETRYABLE_SQLSTATES:
            raise HTTPException(status_code=409, detail=STOCK_CHANGED) from error
        raise


STOCK_CHANGED = "Склад изменился — повторите"

Versions = dict[UUID, Annotated[int, Field(ge=1)]]


class ScanGrnPayload(BaseModel):
    code: str = Field(min_length=1, max_length=255)
    # Окно проекта: версии заявок этого проекта (чужие сервер не сверяет); omitted — the current ones.
    versions: Versions | None = Field(default=None, max_length=500)


class ScanGrnAnyPayload(BaseModel):
    """Скан с доски: только код — сервер берёт текущие версии заявок (скан действует на физическую партию)."""
    code: str = Field(min_length=1, max_length=255)


class UndoScanPayload(BaseModel):
    """«Отменить скан»: только id скана и версии заявок после него — что скан привязал и что забрал из резервов, сервер
    читает из своей записи скана, не с экрана."""
    scan_id: UUID
    versions: Versions = Field(max_length=500)


class BindFoundPayload(BaseModel):
    line_ids: list[UUID] | None = Field(default=None, max_length=1000)  # None — every position in «найдено»
    versions: Versions | None = Field(default=None, max_length=500)


class TakeLot(BaseModel):
    lot_id: UUID
    quantity: Quantity | None = None  # None — всё, что нужно строке


class TakeLine(BaseModel):
    request_id: UUID
    line_id: UUID
    # Скан ГРН закрепил партию за строкой: её берут первой (сервер проверяет, что она точная для строки).
    lots: list[TakeLot] = Field(default_factory=list, max_length=20)


class TakeLinesPayload(BaseModel):
    """«Взять отмеченные»: отмеченные строки и версии их заявок, которые показывал экран."""
    lines: list[TakeLine] = Field(min_length=1, max_length=1000)
    versions: Versions = Field(max_length=500)


def _binding(item: ProjectBinding) -> dict:
    return {
        "request_id": str(item.request_id),
        "number": item.number,
        "kb": item.kb,
        "line_id": str(item.line_id),
        "lot_id": str(item.lot_id) if item.lot_id else None,
        "grn": item.grn,
        "quantity": _number(item.quantity),
        "off_book": item.off_book,
        "taken": [
            {"source": taken.source, "reserve_id": str(taken.reserve_id), "quantity": _number(taken.quantity)}
            for taken in item.taken
        ],
    }


def _position(position: FoundPosition) -> dict:
    return {
        "line_id": str(position.line_id),
        "request_id": str(position.request_id),
        "kb": position.kb,
        "article": position.article,
        "name": position.name,
        "unit": position.unit,
        "need": _number(position.need),
        "group": position.group,
        "note": position.note,
        "nothing_to_take": position.nothing_to_take,
        "match": position.match,
        "lots": [{
            "lot_id": str(lot.lot_id), "grn": lot.grn, "package": lot.package, "free": _number(lot.free),
            "place": lot.place, "warehouse": lot.warehouse, "take": _number(lot.take), "match": lot.match,
        } for lot in position.lots],
    }


@router.get("/found")
def projects_found(
    _principal: Annotated[Principal, Depends(fulfillment_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
    project: Annotated[list[str], Query()],
) -> dict:
    """Доска набора: «на складе найдено» для многих проектов одним запросом — склад, резервы и заявки читаются один раз.
    Проекты — повторяемым параметром `?project=a&project=b` (не больше 200; запятая в имени ничего не ломает). На
    проект: счётчики групп и найденные строки (`line_id`, `request_id`) — карточка считает свои и отдаёт их в «Набрать
    найденное»."""
    names = list(dict.fromkeys(part.strip() for part in project if part.strip()))
    if not names:
        raise HTTPException(status_code=422, detail="Не указаны проекты")
    if len(names) > 200:
        raise HTTPException(status_code=422, detail="Не больше 200 проектов за раз")
    if any(len(name) > 255 for name in names):
        raise HTTPException(status_code=422, detail="Слишком длинное имя проекта")
    with uow_factory() as uow:
        found = found_by_project(uow, names, now.date())
    return {"projects": {
        project: {
            "counts": group_counts(positions),
            "found": [
                {"line_id": str(position.line_id), "request_id": str(position.request_id)}
                for position in positions if position.group == FOUND
            ],
        }
        for project, positions in found.items()
    }}


@router.get("/shortage")
def kits_shortage(
    _principal: Annotated[Principal, Depends(fulfillment_view_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    """«Ждёт поставки» доски: чего не хватает набираемым КБ всех проектов (`shortage`) — по строке на недостающую строку
    заявки, заявки по сроку. `item` — одна деталь во всех заявках: по нему доска складывает строки. Только чтение."""
    with uow_factory() as uow:
        rows = shortage(uow, now.date())
    return {"lines": [{
        "request_id": str(row.request_id), "line_id": str(row.line_id), "item": row.item, "article": row.article,
        "name": row.name, "colour": row.colour, "unit": row.unit, "quantity": _number(row.quantity),
    } for row in rows]}


@router.get("/projects/{project}/found")
def project_found(
    project: str,
    _principal: Annotated[Principal, Depends(fulfillment_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    """Окно проекта: каждая позиция открытых заявок проекта (КБ по порядку) — «найдено» (точные выдаваемые партии
    покрывают строку тем, что ей даст резерв), «похоже» (короткая партия, другая единица, нечёткое совпадение), «нет»,
    «набрано»; `nothing_to_take` — партия на складе есть, но строке из неё ничего не взять (`note` — кто её держит). `items` — позиции по всем КБ заказа, включая полку выдачи и
    выданные (`kbs[].closed`, `issued`); `positions` и `counts` — только то, что ещё набирают. Только чтение."""
    project = project.strip()
    with uow_factory() as uow:
        positions, items = found_with_items(uow, project, now.date())
    return {
        "project": project,
        "positions": [_position(position) for position in positions],
        "items": [_item(item) for item in items],
        "counts": group_counts(positions),
    }


def _item(item: FoundItem) -> dict:
    return {
        "key": item.key, "article": item.article, "name": item.name, "unit": item.unit,
        "need": _number(item.need), "taken": _number(item.taken), "waiting": _number(item.waiting),
        "take": _number(item.take), "issued": _number(item.issued), "group": item.group, "note": item.note,
        "nothing_to_take": item.nothing_to_take, "match": item.match,
        "kbs": [{
            "request_id": str(kb.request_id), "kb": kb.kb, "need": _number(kb.need), "taken": _number(kb.taken),
            "waiting": _number(kb.waiting), "take": _number(kb.take), "issued": _number(kb.issued), "closed": kb.closed,
        } for kb in item.kbs],
        "lots": [{
            "lot_id": str(lot.lot_id), "grn": lot.grn, "package": lot.package, "free": _number(lot.free),
            "place": lot.place, "warehouse": lot.warehouse, "take": _number(lot.take), "match": lot.match,
        } for lot in item.lots],
        "line_ids": [str(line_id) for line_id in item.line_ids],
        "picked_ids": [str(line_id) for line_id in item.picked_ids],
        "picked_articles": list(item.picked_articles),
        "substitute": item.substitute,
        "picked_relation": item.picked_relation,
    }


class TakeItemPayload(BaseModel):
    article: str = Field(default="", max_length=255)
    name: str = Field(default="", max_length=1024)
    unit: str = Field(default="", max_length=64)
    lot_id: UUID | None = None  # выбранная или отсканированная партия — первой
    only_lot: bool = False  # только она («Выбрать…»)


class TakeItemsPayload(BaseModel):
    """«Взять» на весь заказ: позиции (артикул, наименование, единица) и версии заявок, которые показывал экран."""
    items: list[TakeItemPayload] = Field(min_length=1, max_length=500)
    versions: Versions = Field(max_length=500)


@router.post("/projects/{project}/take-items")
def take_items_route(
    http_request: Request,
    project: str,
    payload: TakeItemsPayload,
    principal: Annotated[Principal, Depends(fulfillment_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key", max_length=255)] = None,
) -> dict:
    """Позиция на весь заказ одной строкой (владелец 10.12.2026): партии резервируются всем КБ, которые её ждут, КБ по
    порядку, каждой — своей строкой, как если бы брали по КБ. Всё или ничего: заявка изменилась — 409, позицию уже
    набрали — 409, партия не подходит — 422, склад меняли одновременно (40P01/40001) — 409; не записано ничего.
    Idempotency-Key (как сдача в производстве): повтор с тем же ключом отдаёт первый результат и ничего не пишет."""
    result = _guarded(lambda: take_items(TakeItemsCommand(
        project=project.strip(), versions=dict(payload.versions), actor=principal.actor, now=now,
        items=tuple(TakeItem(article=item.article, name=item.name, unit=item.unit, lot_id=item.lot_id,
                             only_lot=item.only_lot) for item in payload.items),
        idempotency_key=idempotency_key,
    ), uow_factory()))
    return {
        "message": take_message(result),
        "replayed": result.replayed,
        "items": [{
            "name": item.name, "unit": item.unit, "taken": _number(item.taken),
            "bound": [_binding(binding) for binding in item.bound],
            "short": [{"kb": kb, "quantity": _number(amount)} for kb, amount in item.short],
        } for item in result.items],
        "requests": _results(http_request, result.requests),
    }


class AbsentItemsPayload(BaseModel):
    """«Нет на складе» на весь заказ: позиции (артикул, наименование, единица), отметить или снять, версии экрана."""
    items: list[TakeItemPayload] = Field(min_length=1, max_length=500)
    absent: bool = True
    versions: Versions = Field(max_length=500)


@router.post("/projects/{project}/absent-items")
def absent_items_route(
    http_request: Request,
    project: str,
    payload: AbsentItemsPayload,
    principal: Annotated[Principal, Depends(fulfillment_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    """«Нет на складе» / снять отметку из «⋯» строки «Весь заказ»: все ждущие строки позиции во всех КБ одной
    транзакцией — заявка изменилась — 409, сбой на любой строке — не записано ничего."""
    result = _guarded(lambda: mark_items_absent(AbsentItemsCommand(
        project=project.strip(), absent=payload.absent, versions=dict(payload.versions), actor=principal.actor,
        now=now, items=tuple(TakeItem(article=item.article, name=item.name, unit=item.unit) for item in payload.items),
    ), uow_factory()))
    name = payload.items[0].name or payload.items[0].article
    verb = "Отмечено «нет на складе»" if payload.absent else "Снята отметка «нет на складе»"
    return {
        "message": f"{verb}: {name}, строк {result.changed}",
        "changed": result.changed,
        "requests": _results(http_request, result.requests),
    }


@router.get("/{request_id}/found")
def request_found(
    request_id: UUID,
    _principal: Annotated[Principal, Depends(fulfillment_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    """Окно заявки: её строки с теми же группами, что в окне проекта, — у ждущей строки, чья партия лежит на складе,
    экран пишет «есть на складе: место, ГРН» и даёт «Взять». Заявка без проекта считается сама по себе. Только чтение."""
    with uow_factory() as uow:
        positions = found_for_request(uow, request_id, now.date())
    return {"positions": [_position(position) for position in positions], "counts": group_counts(positions)}


@router.post("/take-lines")
def take_lines_route(
    http_request: Request,
    payload: TakeLinesPayload,
    principal: Annotated[Principal, Depends(fulfillment_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    """«Взять отмеченные» — всё или с отчётом: каждая отмеченная строка из «найдено» получает свои точные партии; строку,
    которую взять нельзя, ответ называет с причиной (уже набрана, похожее — выберите партию, нет на складе, заявку
    изменили после загрузки), остальные берутся. Ничего не взято — ничего не записано."""
    result = _guarded(lambda: take_lines(TakeLinesCommand(
        lines=tuple((line.request_id, line.line_id) for line in payload.lines),
        versions=dict(payload.versions), actor=principal.actor, now=now,
        pins={(line.request_id, line.line_id): tuple((lot.lot_id, lot.quantity) for lot in line.lots)
              for line in payload.lines if line.lots},
    ), uow_factory()))
    taken = [outcome for outcome in result.outcomes if not outcome.refused and outcome.short <= 0]
    partly = [outcome for outcome in result.outcomes if not outcome.refused and outcome.short > 0]
    refused = [outcome for outcome in result.outcomes if outcome.refused]
    message = f"Взято {len(taken)} из {len(result.outcomes)} поз."
    if partly:
        message += " Частично: " + "; ".join(
            f"{outcome.name}{f' ({outcome.kb})' if outcome.kb else ''} — {shown_quantity(outcome.taken)} из "
            f"{shown_quantity(outcome.taken + outcome.short)} {outcome.unit}".rstrip() for outcome in partly[:5]
        ) + (f"; и ещё {len(partly) - 5}" if len(partly) > 5 else "") + "."
    if refused:
        message += " Не взято: " + "; ".join(
            f"{outcome.name}{f' ({outcome.kb})' if outcome.kb else ''} — {outcome.refused}" for outcome in refused[:5]
        ) + (f"; и ещё {len(refused) - 5}" if len(refused) > 5 else "") + "."
    return {
        "message": message,
        "taken": len(taken),
        "partly": len(partly),
        "lines": [{
            "request_id": str(outcome.request_id), "line_id": str(outcome.line_id), "kb": outcome.kb,
            "name": outcome.name, "unit": outcome.unit, "taken": _number(outcome.taken), "short": _number(outcome.short),
            "grns": list(outcome.grns), "refused": outcome.refused,
        } for outcome in result.outcomes],
        "requests": _results(http_request, result.requests),
    }


@router.post("/projects/{project}/scan-grn")
def scan_grn(
    project: str,
    payload: ScanGrnPayload,
    principal: Annotated[Principal, Depends(fulfillment_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    """Скан этикетки ГРН: партия → ждущая позиция проекта с тем же артикулом, КБ по порядку. Не ГРН, нет такой
    позиции, несколько пакетов — 422 с подсказкой «подберите вручную» и кодом причины `reason`; заявки изменились — 409."""
    return _scanned(lambda: pick_scan(
        project.strip(), payload.code, principal.actor, now, uow_factory,
        dict(payload.versions) if payload.versions is not None else None,
    ))


@router.post("/scan-grn")
def scan_grn_any_project(
    http_request: Request,
    payload: ScanGrnAnyPayload,
    principal: Annotated[Principal, Depends(fulfillment_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    """Скан ГРН с доски без выбранного проекта: партия идёт в проект, который её держит или владеет ею, иначе где её
    точно ждут и чья КБ раньше всех уходит в цех (без плана — в конце, при равенстве — по номеру проекта); версии заявок
    — текущие. `project` в ответе — для «отменить скан» (`/projects/{project}/scan-grn/undo`). Нигде не ждут — 422
    «подберите вручную»."""
    return _scanned(lambda: pick_scan_any(
        payload.code, principal.actor, now, uow_factory,
        getattr(http_request.app.state, "production_read_uow_factory", None),
    )[1])


def _scanned(scan: Callable[[], PickScanResult]) -> dict | JSONResponse:
    """The scan's answer. A refusal is 422 with `detail` — the text, as everywhere — and `reason`, its stable code
    (`ScanReason`): the screen decides by the code, so the words may change. `rule` only when the refusal is a matching
    rule's (`other_colour`)."""
    refused: list[PickScanRefused] = []

    def operation() -> PickScanResult | None:
        try:
            return scan()
        except PickScanRefused as error:
            refused.append(error)
            return None

    result = _guarded(operation)
    if refused:
        rule = {"rule": refused[0].rule} if refused[0].rule else {}
        return JSONResponse(status_code=422, content={"detail": str(refused[0]), "reason": refused[0].reason.value, **rule})
    return _scan_body(result)


def _scan_body(result: PickScanResult) -> dict:
    return {
        "project": result.project,
        "message": result.message,
        "lot_id": str(result.lot_id),
        "grn": result.grn,
        "package": result.package,
        "article": result.article,
        "name": result.name,
        "request_id": str(result.request_id),
        "line_id": str(result.line_id),
        "kb": result.kb,
        "reserved": _number(result.reserved),
        "remaining": _number(result.remaining),
        "waiting_kb": result.waiting_kb,
        "waiting_kb_need": _number(result.waiting_kb_need),
        "unit": result.unit,
        "bindings": [_binding(item) for item in result.bindings],
        "versions": {str(request_id): version for request_id, version in result.versions.items()},
        "scan_id": str(result.scan_id) if result.scan_id else None,
    }


@router.post("/projects/{project}/scan-grn/undo")
def undo_scan_grn(
    http_request: Request,
    project: str,
    payload: UndoScanPayload,
    principal: Annotated[Principal, Depends(fulfillment_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    """«Отменить скан» одной транзакцией по `scan_id`: привязки и взятое из «Со склада» и резерва техкарты читаются из
    записи скана; каждая привязка снимается, взятое возвращается держателю, если он ещё может держать (строка закупки
    не отменена и не заказана, строка спецификации просит эту партию), иначе — в свободный остаток. Скан не найден или
    не этого проекта — 422; заявку или строку изменили после скана, скан уже отменён — 409, ничего не записано."""
    project = project.strip()
    wants = spec_wants(project, getattr(http_request.app.state, "techcards_uow_factory", None))
    requests = _guarded(lambda: undo_pick(UndoPickCommand(
        project=project, scan_id=payload.scan_id, versions=dict(payload.versions),
        actor=principal.actor, now=now, spec_wants=wants,
    ), uow_factory))
    return {"requests": _results(http_request, requests)}


@router.post("/projects/{project}/bind-found")
def bind_found_route(
    http_request: Request,
    project: str,
    payload: BindFoundPayload,
    principal: Annotated[Principal, Depends(fulfillment_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    """«Набрать найденное»: группы пересчитываются в транзакции, каждая позиция группы «найдено» (или выбранные
    `line_ids`) получает свои партии. С `line_ids` сверяются версии только их заявок; без `line_ids` версии обязательны
    для каждой затронутой заявки. Заявка изменилась или позиция уже не «найдено» — 409, не зарезервировано ничего.
    `reserved_positions` — строки, закрытые целиком; `partial_positions` — получившие только часть."""
    result = _guarded(lambda: bind_found(BindFoundCommand(
        project=project.strip(), actor=principal.actor, now=now,
        line_ids=frozenset(payload.line_ids) if payload.line_ids is not None else None,
        versions=dict(payload.versions) if payload.versions is not None else None,
    ), uow_factory()))
    return {
        "reserved_positions": result.positions, "partial_positions": result.partial,
        "requests": _results(http_request, result.requests),
    }


def _handout_location(payload: ReadyPayload) -> str:
    if payload.place is not None:
        code = place_code(payload.place.rack, payload.place.shelf, payload.place.num, payload.place.slot)
        if not code:
            raise HTTPException(status_code=422, detail="Адрес неполный: нужны стеллаж, полка и № на полке.")
        return code
    location = str(payload.handout_location or "").strip()
    if not location:
        raise HTTPException(status_code=422, detail="Укажите место выдачи — без него комплект на полке не найти.")
    return location


# FF-2: «Готов к выдаче» is the picker's step (Issue.gs portalIssueStatus: only КБ Выдана / Готово / КБ Возвращена
# take the `handout` section).
@router.post("/{request_id}/ready")
def ready(
    request_id: UUID,
    payload: ReadyPayload,
    principal: Annotated[Principal, Depends(fulfillment_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    location = _handout_location(payload)
    return _run(lambda: mark_ready(MarkReadyCommand(
        request_id=request_id,
        expected_version=payload.version,
        handout_location=location,
        actor=principal.actor,
        now=now,
    ), uow_factory()))


@router.post("/{request_id}/complete")
def complete(
    request_id: UUID,
    payload: VersionPayload,
    principal: Annotated[Principal, Depends(fulfillment_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    return _run(lambda: complete_kit(
        VersionedFulfillmentCommand(request_id, payload.version, principal.actor, now), uow_factory()
    ))


@router.post("/{request_id}/close")
def close(
    request_id: UUID,
    payload: VersionPayload,
    principal: Annotated[Principal, Depends(fulfillment_handout_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    return _run(lambda: close_issued(
        VersionedFulfillmentCommand(request_id, payload.version, principal.actor, now), uow_factory()
    ))


@router.delete("/{request_id}")
def delete(
    request_id: UUID,
    principal: Annotated[Principal, Depends(fulfillment_admin_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    try:
        result = delete_fulfillment(DeleteFulfillmentCommand(request_id, principal.actor, now), uow_factory())
    except FulfillmentValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except KeyError as error:
        raise HTTPException(status_code=404, detail="Заявка на выдачу не найдена") from error
    except (IntegrityError, StaleDataError) as error:
        raise HTTPException(status_code=409, detail="Конкурентное изменение: обновите данные") from error
    return {"message": f"Заявка удалена: {_positions(result.positions)}" + (
        f", резерв снят с {plural(result.freed_lots, 'партии', 'партий', 'партий')}" if result.freed_lots else "") + "."}


def _positions(count: int, lots: int | None = None) -> str:
    """«3 позиции», «3 позиции, 4 партии» — a position counts once however many lots it took; the lots are named only
    when their number differs (as the window counts, `FulfillmentPortion.positionsWithLots`)."""
    text = plural(count, "позиция", "позиции", "позиций")
    return text if lots is None or lots == count else f"{text}, {plural(lots, 'партия', 'партии', 'партий')}"


def _version_command(request_id: UUID, payload: VersionPayload, principal: Principal, now: datetime):
    return VersionedFulfillmentCommand(request_id, payload.version, principal.actor, now)


def _issue_command(request_id: UUID, payload: IssuePayload, principal: Principal, now: datetime) -> IssueCommand:
    return IssueCommand(request_id, payload.version, principal.actor, now, payload.received_by.receiver())


@router.post("/{request_id}/issue")
def issue(
    request_id: UUID,
    payload: IssuePayload,
    principal: Annotated[Principal, Depends(fulfillment_handout_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    return _run(lambda: issue_fulfillment(_issue_command(request_id, payload, principal, now), uow_factory()))


@router.post("/{request_id}/issue-picked")
def issue_picked_route(
    request_id: UUID,
    payload: IssuePayload,
    principal: Annotated[Principal, Depends(fulfillment_handout_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    """«Выдать набранное» (owner 17.11.2026): the picked lines of a kit at «Новая»/«Недоукомплектован» are issued,
    every line still waiting moves into a new «Довыдача» with its lot/reserve unchanged."""
    holder: dict = {}

    def operation() -> FulfillmentRequest:
        holder["result"] = issue_picked(_issue_command(request_id, payload, principal, now), uow_factory())
        return holder["result"].issued

    body = _run(operation)
    result = holder["result"]
    issued = position_count(line for line in result.issued.lines if line.issued > 0)
    body["extra"] = _result(result.extra)
    # The КБ as the board names it, no request numbers (walkthrough 12.12): the «Довыдача» card is right there.
    body["message"] = (
        f"Выдано {kit_title(result.issued.purpose, result.issued.number)}: {_positions(issued)}. "
        f"Остальное ({_positions(position_count(result.extra.lines))}) — в довыдаче."
    )
    return body


class PiecesPayload(VersionPayload):
    pieces: int = Field(ge=1, le=100000)


class IssuePortionPayload(PiecesPayload):
    received_by: ReceiverPayload


@router.get("/{request_id}/portion-preview")
def portion_preview_route(
    request_id: UUID,
    _principal: Annotated[Principal, Depends(fulfillment_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
    pieces: Annotated[int, Query(ge=1, le=100000)],
) -> dict:
    """What «выдать на N шт» would take, line by line (ГРН, quantity, unit): the server rounds, the screen only shows."""
    try:
        request, takes = portion_preview(request_id, pieces, uow_factory())
    except FulfillmentValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except KeyError as error:
        raise HTTPException(status_code=404, detail="Заявка на выдачу не найдена") from error
    return {
        "id": str(request.id),
        "version": request.version,
        "pieces": pieces,
        "kb_quantity": request.kb_quantity,
        "pieces_issued": request.pieces_issued,
        "pieces_covered": request.pieces_covered,
        "pieces_after": request.pieces_issued + pieces,
        "lines": [
            {
                "line_id": str(take.line.id),
                "article": take.line.article,
                "name": take.line.name,
                "unit": take.line.unit,
                "quantity": _number(take.quantity),
                "off_book": take.line.off_book,
                "grn": take.line.lot.grn if take.line.lot else None,
                "package": take.line.lot.package if take.line.lot else None,
                "storage_location": take.line.lot.storage_location if take.line.lot else None,
            }
            for take in takes
        ],
    }


@router.post("/{request_id}/issue-portion")
def issue_portion_route(
    request_id: UUID,
    payload: IssuePortionPayload,
    principal: Annotated[Principal, Depends(fulfillment_handout_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    """«Выдать на N шт» (owner 07.12.2026): the share of every position for N more pieces is written off and handed
    out, the rest stays reserved. A version that moved on (a double click) → 409, nothing written."""
    body = _run(lambda: issue_portion(IssuePortionCommand(
        request_id=request_id, expected_version=payload.version, pieces=payload.pieces,
        actor=principal.actor, now=now, received_by=payload.received_by.receiver(),
    ), uow_factory()))
    issued = body["request"]
    body["message"] = f"Выдано на {payload.pieces} шт: всего {issued['pieces_issued']} из {issued['kb_quantity']}."
    return body


def _delivered_pieces(http_request: Request, request_id: UUID, uow_factory: Callable[[], UnitOfWork]) -> int:
    """Pieces of the КБ the shop handed in («сдано»), read from production by the reader the app wires on
    `app.state.kit_delivered_reader` (request → pieces or None). No reader → the confirmation is unavailable."""
    reader = getattr(http_request.app.state, "kit_delivered_reader", None)
    if not callable(reader):
        raise HTTPException(status_code=503, detail="Сданные изделия не читаются — подтверждение перевыпуска недоступно")
    with uow_factory() as uow:
        request = uow.fulfillment.get(request_id)
    if request is None:
        raise HTTPException(status_code=404, detail="Заявка на выдачу не найдена")
    delivered = reader(request)
    if delivered is None:
        raise HTTPException(status_code=422, detail="По этой КБ нет сданных изделий — подтверждать нечего")
    return int(delivered)


def _released(cut) -> list[dict]:
    """Lot reserves a cut gave back, for the screen's message: line, lot, ГРН, quantity."""
    return [
        {
            "line_id": str(item.line.id), "lot_id": str(item.line.lot.lot_id), "grn": item.line.lot.grn,
            "name": item.line.name, "unit": item.line.unit, "quantity": _number(item.quantity),
        }
        for item in cut.released
    ]


@router.post("/{request_id}/confirm-over-report")
def confirm_over_report_route(
    http_request: Request,
    request_id: UUID,
    payload: PiecesPayload,
    principal: Annotated[Principal, Depends(fulfillment_handout_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    """«Сдано больше, чем выдано» confirmed: the КБ shrinks by `pieces`, the reserve the rest no longer needs goes back
    to its lots (newest ГРН first). Issued lines and write-offs stay; production and close are never refused."""
    delivered = _delivered_pieces(http_request, request_id, uow_factory)
    holder: dict = {}

    def operation() -> FulfillmentRequest:
        holder["result"] = confirm_over_report(ConfirmOverReportCommand(
            request_id=request_id, expected_version=payload.version, pieces=payload.pieces, delivered=delivered,
            actor=principal.actor, now=now,
        ), uow_factory())
        return holder["result"].request

    body = _run(operation)
    cut = holder["result"].cut
    body["released"] = _released(cut)
    body["message"] = (
        f"Подтверждено {payload.pieces} шт сверх выданного: КБ теперь {body['request']['kb_quantity']} шт."
        + _released_text(cut)
    )
    return body


def _released_text(cut) -> str:
    """« Резерв вернулся на склад: 1 позиция, 2 партии.» — past tense, counted as the window counts it: positions
    (name + unit, the fields the answer's `released` carries), lots only when there are more of them; nothing → ''."""
    if not cut.released:
        return ""
    positions = len({(item.line.name.strip().casefold(), item.line.unit.strip().casefold()) for item in cut.released})
    return f" Резерв вернулся на склад: {_positions(positions, len({item.line.lot.lot_id for item in cut.released}))}."


@router.post("/{request_id}/close-remainder")
def close_remainder_route(
    request_id: UUID,
    payload: CloseRemainderPayload,
    principal: Annotated[Principal, Depends(fulfillment_handout_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    """«Закрыть остаток» of a «Выдана частично» kit (production stopped): the reserve not handed out goes back to its
    lots, the waiting need is dropped, the kit is «Готово»; the original КБ and who / when / why stay on the request.
    No reason → 422, stale version → 409."""
    holder: dict = {}

    def operation() -> FulfillmentRequest:
        holder["result"] = close_remainder(
            CloseRemainderCommand(request_id, payload.version, principal.actor, now, payload.reason), uow_factory(),
        )
        return holder["result"].request

    body = _run(operation)
    cut = holder["result"].cut
    closed = holder["result"].request.remainder_closed
    body["released"] = _released(cut)
    body["message"] = (
        f"Больше не выдаём: выдано {body['request']['pieces_issued']} из {closed.kb_quantity} шт, остаток закрыт."
        + _released_text(cut)
    )
    return body


class IssueBatchItem(BaseModel):
    id: UUID
    version: int = Field(ge=1)


class IssueBatchPayload(BaseModel):
    """«Выдать выбранные»: the kits ticked on the order (or one КБ), with the versions the screen showed."""
    requests: list[IssueBatchItem] = Field(min_length=1, max_length=200)
    received_by: ReceiverPayload  # one receiver takes every kit of the batch


@router.post("/issue-batch")
def issue_selected(
    payload: IssueBatchPayload,
    principal: Annotated[Principal, Depends(fulfillment_handout_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    """Hand out the whole order or any of its КБ in one transaction (owner 06.10.2026): «Укомплектован» kits are sent
    to the handout point on the way. Any kit refused → 422/409 naming its КБ, and nothing is issued."""
    issued = _handing(lambda: issue_batch(IssueBatchCommand(
        versions=tuple((item.id, item.version) for item in payload.requests),
        actor=principal.actor,
        now=now,
        received_by=payload.received_by.receiver(),
    ), uow_factory()))
    names = [kit_title(request.purpose, request.number) for request in issued]
    written_off = [[line for line in request.lines if not line.off_book and line.issued > 0] for request in issued]
    return {
        "requests": [_result(request) for request in issued],
        "message": f"Выдано: {', '.join(names)}. {_written_off(written_off)}",
    }


def _handing(operation):
    """Errors of a handout of several КБ: whatever stopped it, nothing is issued."""
    try:
        return operation()
    except (FulfillmentValidationError, WarehouseValidationError) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except ConcurrentFulfillmentUpdate as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except KeyError as error:
        raise HTTPException(status_code=404, detail=str(error.args[0] if error.args else error)) from error
    except (IntegrityError, StaleDataError) as error:
        raise HTTPException(status_code=409, detail="Заявку или её партии меняли одновременно с вами. Ничего не выдано.") from error
    except OperationalError as error:
        if getattr(error.orig, "sqlstate", None) in RETRYABLE_SQLSTATES:
            raise HTTPException(status_code=409, detail="Заявку или её партии меняли одновременно с вами. Ничего не выдано.") from error
        raise


def _written_off(kits) -> str:
    positions = sum(position_count(lines) for lines in kits)  # каждая КБ — свои позиции, как в окне выдачи
    lots = len({line.lot.lot_id for lines in kits for line in lines if line.lot is not None})
    return f"Списано со склада: {_positions(positions, lots)}."


class HandOutItemPayload(IssueBatchItem):
    kind: Literal["whole", "portion", "picked"]
    pieces: int | None = Field(default=None, ge=1, le=100000)  # portion only


class HandOutPayload(BaseModel):
    requests: list[HandOutItemPayload] = Field(min_length=1, max_length=200)
    received_by: ReceiverPayload  # one receiver takes everything handed out by one press


def _handed_text(done: HandedOut) -> str:
    title = kit_title(done.request.purpose, done.request.number)
    if done.item.kind is HandoutKind.PORTION:
        return f"{title} — {done.item.pieces} шт (всего {done.request.pieces_issued} из {done.request.kb_quantity})"
    return title


@router.post("/hand-out")
def hand_out_route(
    payload: HandOutPayload,
    principal: Annotated[Principal, Depends(fulfillment_handout_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    """«Выдать в цех» — the one issue window (walkthrough 26.12, KIT-14): each КБ whole, for N pieces, or its picked
    lines, all in one transaction. Any КБ refused → 422/409 naming it, and nothing is issued."""
    done = _handing(lambda: hand_out(HandOutCommand(
        items=tuple(HandOutItem(item.id, item.version, HandoutKind(item.kind), item.pieces) for item in payload.requests),
        actor=principal.actor,
        now=now,
        received_by=payload.received_by.receiver(),
    ), uow_factory()))
    left = [
        f" Остальное по {kit_title(item.request.purpose, item.request.number)} ({_positions(position_count(item.extra.lines))}) — в довыдаче."
        for item in done if item.extra is not None
    ]
    return {
        "requests": [_result(item.request) for item in done],
        "extras": [_result(item.extra) for item in done if item.extra is not None],
        "message": f"Выдано: {', '.join(map(_handed_text, done))}. {_written_off([item.written_off for item in done])}{''.join(left)}",
    }


@router.post("/{request_id}/returned")
def returned(
    request_id: UUID,
    payload: ReturnedPayload,
    principal: Annotated[Principal, Depends(fulfillment_handout_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    return _run(lambda: mark_returned(MarkReturnedCommand(
        request_id=request_id,
        expected_version=payload.version,
        return_location=payload.return_location,
        actor=principal.actor,
        now=now,
    ), uow_factory()))


@router.post("/{request_id}/complete-return")
def complete_return_route(
    request_id: UUID,
    payload: CompleteReturnPayload,
    principal: Annotated[Principal, Depends(fulfillment_handout_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    return _run(lambda: complete_return(CompleteReturnCommand(
        request_id=request_id,
        expected_version=payload.version,
        actor=principal.actor,
        now=now,
        lines=tuple(ReturnDisposition(
            line_id=line.line_id,
            returned_good=line.returned_good,
            defective_returned=line.defective_returned,
            defective_missing=line.defective_missing,
            storage_location=line.storage_location,
        ) for line in payload.lines),
    ), uow_factory()))


@router.post("/{request_id}/return-to-stock")
def return_to_stock_route(
    request_id: UUID,
    payload: CompleteReturnPayload,
    principal: Annotated[Principal, Depends(fulfillment_handout_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    """«Вернуть на склад» (owner 08.12.2026) from «Готово» or «Выдана частично» (a legacy «КБ Выдана» keeps its old
    return path): one step, the entered quantities add to earlier returns per line, good goes back into its lot, the
    status stays. More than issued, or than production has not used yet → 422, nothing written; stale version → 409."""
    return _run(lambda: return_to_stock(ReturnToStockCommand(
        request_id=request_id,
        expected_version=payload.version,
        actor=principal.actor,
        now=now,
        lines=tuple(ReturnDisposition(
            line_id=line.line_id,
            returned_good=line.returned_good,
            defective_returned=line.defective_returned,
            defective_missing=line.defective_missing,
            storage_location=line.storage_location,
        ) for line in payload.lines),
    ), uow_factory()))


@router.post("/{request_id}/extra")
def extra_issue(
    request_id: UUID,
    payload: ExtraIssuePayload,
    principal: Annotated[Principal, Depends(fulfillment_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=255)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    """«Довыдать»: an extra request («Довыдача») for positions of an issued kit, waiting for lots like a new one."""
    return _run(lambda: create_extra_issue(CreateExtraIssueCommand(
        request_id=request_id,
        idempotency_key=idempotency_key,
        reason=payload.reason,
        deadline=payload.deadline,
        lines=tuple(ExtraIssueLine(
            article=line.article, name=line.name, unit=line.unit, quantity=line.quantity,
        ) for line in payload.lines),
        actor=principal.actor,
        now=now,
    ), uow_factory()))


@router.post("/{request_id}/return-to-kitting")
def back_to_kitting(
    request_id: UUID,
    payload: VersionPayload,
    principal: Annotated[Principal, Depends(fulfillment_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    """«Вернуть в комплектацию»: «Готов к выдаче» → «Укомплектован», reserves stay on their lots."""
    return _run(lambda: return_to_kitting(
        _version_command(request_id, payload, principal, now), uow_factory()
    ))


@router.post("/{request_id}/cancel")
def cancel(
    request_id: UUID,
    payload: VersionPayload,
    principal: Annotated[Principal, Depends(fulfillment_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(fulfillment_uow_factory)],
) -> dict:
    return _run(lambda: cancel_fulfillment(
        _version_command(request_id, payload, principal, now), uow_factory()
    ))
