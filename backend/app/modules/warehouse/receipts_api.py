"""«Приход на склад» HTTP contract (owner 23.10.2026). Writes take warehouse edit (as «Внести позиции»), reads view.

- `POST /api/stock/receipts` `{warehouse, supplier, invoice_number, invoice_date, upd_number, upd_date, purpose,
  scan_file}` → the receipt + `found` (true — an open delivery of the same supplier, № УПД and date on that warehouse,
  started within 24 h, is returned instead of a second one); `PUT /api/stock/receipts/{id}` the same + `version` → the receipt (409 — stale version);
  `GET /api/stock/receipts?limit=20` → `{receipts}` newest first, each with
  `continuable` (open — started within 24 h — and not finished: a read УПД scan whose every line is on stock); `GET /api/stock/receipts/{id}` → `{receipt, lots}`
  (`receipt.scan_edo` — its document is an ЭДО file: nothing to read again; `scan_remark` — a sheet of it is no УПД).
  A receipt: `{id, version, warehouse, supplier, invoice_number, invoice_date, upd_number, upd_date, purpose,
  scan_file, created_at, created_by, lots_count}`; dates ГГГГ-ММ-ДД or null.
- `POST /api/stock/receipts/{id}/accept` — one line → `{lot, label_job_id, label_error}` (`labels: 0` — no label job,
  the window prints with «Печать» in the row); 422 — the line's error
  (a missing «Тип» / «Наименование» / «Место» by name, a type outside the list: the dictionary, then the types already on the stock — `check_line`),
  409 — the article is awaited in «Приёмка» (re-send with `confirm_expected: true`) or the receipt is unknown 404.
- `GET /api/stock/receipts/{id}/acceptances/{acceptance_id}` → `{lot, label_job_id, label_error}` of the row accepted with
  that stable id, 404 — not accepted (the answer of a «Принять» did not arrive: ask before resending).
- `GET /api/stock/receipts/files/{id}` serves a stored scan. Reading a УПД scan («Сканировать», «Файл…», «+ Страница»)
  — `scan_jobs_api.py`; the model API settings — `receipt_llm_api.py`."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from app.shared.article_maker import split_article_cell
from app.shared.clock import shop_now
from app.shared.http_auth import Principal, warehouse_edit_principal, warehouse_view_principal
from app.shared.doc_reader.quantities import window_answer
from app.shared.stored_files import file_response
from app.workflows.receipt_upd_registry import push_after_accept
from app.workflows.warehouse_grn_context import validate_warehouse_grn_context
from app.workflows.wire_names import Offer, is_wire_line, name_problem, worth_reading
from .grn import GrnConflict, GrnCapacityExceeded
from app.workflows.stock_receipt import awaited_by_article, expected_in_receiving

from .api import StockItemInput, _arrival_days, _received, _result, receipt_brief, warehouse_uow_factory, wire_book
from .application import ManualStockItem, UnitOfWork
from . import receipt_learning
from .domain import (
    UPD_NAME_LIMIT,
    ReceiptConflict,
    ReceiptHeader,
    WarehouseReceipt,
    WarehouseValidationError,
    receipt_date,
)
from .receipts_application import (
    AcceptLineCommand,
    ExpectedInReceiving,
    accept_receipt_line,
    acceptance_of,
    close_receipt,
    continuable,
    unaccepted_lines,
    open_or_create_receipt,
    receipt_earlier,
    receipt_with_lots,
    recent_receipts,
    scan_file,
    scan_is_edo,
    scan_remark,
    update_receipt,
)

router = APIRouter(prefix="/api/stock", tags=["warehouse"])
UowFactory = Annotated[Callable[[], UnitOfWork], Depends(warehouse_uow_factory)]


class ReceiptPayload(BaseModel):
    """Texts and dates are checked by the receipt itself, so a bad value answers with a Russian `detail`."""

    warehouse: str = Field(default="", max_length=64)
    supplier: str = Field(default="", max_length=1024)
    supplier_inn: str = Field(default="", max_length=12)
    invoice_number: str = Field(default="", max_length=1024)
    invoice_date: str | None = Field(default=None, max_length=64)
    upd_number: str = Field(default="", max_length=1024)
    upd_date: str | None = Field(default=None, max_length=64)
    purpose: str = Field(default="", max_length=1024)
    scan_file: str = Field(default="", max_length=1024)
    prd_number: str = Field(default="", max_length=1024)
    prd_date: str | None = Field(default=None, max_length=64)

    def header(self) -> ReceiptHeader:
        return ReceiptHeader(
            warehouse=self.warehouse, supplier=self.supplier, invoice_number=self.invoice_number,
            invoice_date=receipt_date(self.invoice_date, "Дата счёта"), upd_number=self.upd_number,
            upd_date=receipt_date(self.upd_date, "Дата УПД"), purpose=self.purpose, scan_file=self.scan_file,
            prd_number=self.prd_number, prd_date=receipt_date(self.prd_date, "Дата ПРД"),
            supplier_inn=self.supplier_inn,
        )


class ReceiptUpdatePayload(ReceiptPayload):
    version: int = Field(ge=1)


class LearningPayload(BaseModel):
    file_id: UUID
    source_line_key: str = Field(min_length=1, max_length=128)
    action: str = Field(default="none", max_length=16)
    confirm_supplier_name: bool = False
    pack_size: str = Field(default="", max_length=32)
    quantity_basis: str = Field(default="base", max_length=8)
    convert_quantity: bool = False
    rule_id: UUID | None = None
    rule_version: int | None = Field(default=None, ge=1)


class LearningPreviewPayload(BaseModel):
    file_id: UUID
    source_line_key: str = Field(min_length=1, max_length=128)
    supplier: str = Field(default="", max_length=255)
    supplier_inn: str = Field(default="", max_length=12)
    confirm_supplier_name: bool = False


class AcceptPayload(StockItemInput):
    """A delivery line: the quick-entry row (its warehouse, when sent, is ignored) + the bags and the guard answer."""

    labels: int = Field(default=1)
    confirm_expected: bool = False
    # A person typed or confirmed the name: without it a hookup wire of an unclear colour is refused (`wire_names`).
    # Absent — a window opened before the field existed: it cannot answer, the refusal tells to reload it.
    confirm_color: bool | None = None
    upd_name: str = Field(default="", max_length=UPD_NAME_LIMIT)  # the item row as the УПД prints it
    acceptance_id: UUID
    learning: LearningPayload | None = None
    # The quantity the reader doubted, as the window showed it («» — not read), when the storekeeper answered it there:
    # for the journal only, nothing is checked by it — a bad note is dropped, never a refusal.
    read_quantity: Any = None

    def manual_item(self, warehouse: str = "") -> ManualStockItem:
        return replace(super().manual_item(warehouse), upd_name=self.upd_name)


def receipt_dict(receipt: WarehouseReceipt, lots_count: int) -> dict:
    return {
        **receipt_brief(receipt),
        "version": receipt.version,
        "supplier_inn": receipt.supplier_inn,
        "warehouse": receipt.warehouse,
        "purpose": receipt.purpose,
        "scan_file": receipt.scan_file,
        "created_at": receipt.created_at.isoformat(),
        "created_by": receipt.created_by,
        "lots_count": lots_count,
        "closed": receipt.is_closed,
    }


def _lot(lot, receipt: WarehouseReceipt | None) -> dict:
    return {**_result(lot), "receipt": receipt_brief(receipt)}


def _accepted_lot(uow, lot, receipt: WarehouseReceipt | None) -> dict:
    """The lot just accepted, with its acceptance day (the same rule as the stock list): the screen puts it into the list
    as it is, and «Принято» must not read «—» until the next reload."""
    return {**_lot(lot, receipt), **_received(_arrival_days(uow, [lot]), lot)}


def _earlier(pairs) -> list[dict]:
    """The lots of the other deliveries of the same УПД; a closed delivery says when it was closed."""
    return [{**_lot(lot, other), "delivery_closed_at": other.closed_at.isoformat() if other.closed_at else None}
            for other, lot in pairs]


def _checked(operation):
    try:
        return operation()
    except (WarehouseValidationError, GrnCapacityExceeded) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except (ReceiptConflict, ExpectedInReceiving, GrnConflict) as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except KeyError as error:
        raise HTTPException(status_code=404, detail=error.args[0]) from error
    except (IntegrityError, StaleDataError) as error:
        raise HTTPException(status_code=409, detail="Конкурентное изменение: повторите") from error


@router.get("/receipts")
def receipts(
    _principal: Annotated[Principal, Depends(warehouse_view_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: UowFactory,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict:
    listed = recent_receipts(uow_factory(), limit)
    can = continuable(uow_factory(), listed, now)
    return {"receipts": [{**receipt_dict(receipt, count), "continuable": receipt.id in can} for receipt, count in listed]}


@router.post("/receipts")
def new_receipt(
    payload: ReceiptPayload,
    principal: Annotated[Principal, Depends(warehouse_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: UowFactory,
) -> dict:
    """A new delivery, or the open one of the same supplier + № УПД + date on this warehouse (`found: true`, its
    `created_by` / `created_at` say who started it and when) — never a second delivery for one paper УПД."""
    opened = _checked(lambda: open_or_create_receipt(uow_factory(), payload.header(), principal.actor, now))
    return {**receipt_dict(opened.receipt, opened.lots_count), "found": opened.found, "earlier": _earlier(opened.earlier)}


@router.get("/receipts/files/{file_id}")
def receipt_scan_file(
    file_id: UUID,
    _principal: Annotated[Principal, Depends(warehouse_view_principal)],
    uow_factory: UowFactory,
) -> Response:
    found = scan_file(uow_factory(), file_id)
    if found is None:
        raise HTTPException(status_code=404, detail="Файл не найден")
    name, content = found
    return file_response(content, name)


class ClosePayload(BaseModel):
    reason: str = Field(default="")  # its length is checked by the delivery itself (a Russian 422)


@router.get("/receipts/{receipt_id}/unaccepted")
def receipt_unaccepted(
    receipt_id: UUID,
    _principal: Annotated[Principal, Depends(warehouse_view_principal)],
    uow_factory: UowFactory,
) -> dict:
    """`{lines, accepted, missing, finished}` — what the delivery's read УПД scan has that is not on stock (for «Закрыть поставку…»)."""
    return _checked(lambda: unaccepted_lines(uow_factory(), receipt_id))


@router.post("/receipts/{receipt_id}/close")
def close_delivery(
    receipt_id: UUID,
    payload: ClosePayload,
    principal: Annotated[Principal, Depends(warehouse_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: UowFactory,
) -> dict:
    """«Закрыть поставку…»: `{reason}` (required) — the delivery will never be completed; it is no longer offered or
    joined and takes no lines. Journaled; moves no stock."""
    closed = _checked(lambda: close_receipt(uow_factory(), receipt_id, payload.reason, principal.actor, now))
    return {**receipt_brief(closed), "closed": True, "closed_reason": closed.closed_reason}


@router.get("/receipts/{receipt_id}")
def receipt(
    receipt_id: UUID,
    _principal: Annotated[Principal, Depends(warehouse_view_principal)],
    uow_factory: UowFactory,
) -> dict:
    found, lots = _checked(lambda: receipt_with_lots(uow_factory(), receipt_id))
    earlier = _checked(lambda: receipt_earlier(uow_factory(), receipt_id))
    document = {"scan_edo": scan_is_edo(uow_factory(), found.scan_file), "scan_remark": scan_remark(uow_factory(), found.scan_file)}
    return {"receipt": {**receipt_dict(found, len(lots)), **document}, "lots": [_lot(lot, found) for lot in lots], "earlier": _earlier(earlier)}


@router.post("/receipts/learning-preview")
def learning_preview(
    payload: LearningPreviewPayload,
    _principal: Annotated[Principal, Depends(warehouse_edit_principal)],
    uow_factory: UowFactory,
) -> dict:
    return _checked(lambda: receipt_learning.preview(uow_factory(), **payload.model_dump()))


@router.put("/receipts/{receipt_id}")
def edit_receipt(
    receipt_id: UUID,
    payload: ReceiptUpdatePayload,
    principal: Annotated[Principal, Depends(warehouse_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: UowFactory,
) -> dict:
    updated, count = _checked(lambda: update_receipt(
        uow_factory(), receipt_id, payload.version, payload.header(), principal.actor, now,
    ))
    return receipt_dict(updated, count)


RELOAD = "Обновите страницу (вышла новая версия): в строке появится подтверждение цвета"


def _factory(request: Request, name: str):
    factory = getattr(request.app.state, name, None)
    return factory if callable(factory) else None


@router.post("/receipts/{receipt_id}/accept")
def accept_line(
    receipt_id: UUID,
    payload: AcceptPayload,
    request: Request,
    background: BackgroundTasks,
    principal: Annotated[Principal, Depends(warehouse_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: UowFactory,
) -> dict:
    """«Принять»: the line goes on stock as one lot, `labels` copies of its label go to the print queue; after the
    answer the delivery's УПД file goes to purchasing's «Реестр УПД» (`receipt_upd_registry`, never fails the lot)."""
    receiving, procurement = _factory(request, "receiving_uow_factory"), _factory(request, "procurement_uow_factory")

    def expected(receipt: WarehouseReceipt, article: str):
        return expected_in_receiving(
            receiving, procurement, supplier=receipt.supplier, invoice_number=receipt.invoice_number, article=article,
        )

    # The base is read here, once and not in the acceptance's transaction; a line without a colour in any of its texts,
    # which no word calls a wire, reads nothing. Whether it IS a wire the rows of its mark say (`name_problem`).
    wire_check = None
    if worth_reading(payload.article, payload.name, payload.upd_name, item_type=payload.item_type):
        article = split_article_cell(payload.article).article or payload.article
        rows = wire_book(request).wire_rows(article)

        def wire_check(lot, lots) -> tuple[str, bool]:
            asked = (lot.article, lot.upd_name, lot.name, lot.item_type, rows, [Offer(item.name, "", item.item_type) for item in lots])
            question = name_problem(*asked)
            return f"{question}. {RELOAD}" if question and payload.confirm_color is None else question, is_wire_line(*asked)

    accepted = _checked(lambda: accept_receipt_line(
        AcceptLineCommand(
            receipt_id=receipt_id, item=payload.manual_item(), labels=payload.labels,
            confirm_expected=payload.confirm_expected, actor=principal.actor, now=now,
            acceptance_id=payload.acceptance_id,
            learning=receipt_learning.LearningChoice(**payload.learning.model_dump()) if payload.learning else None,
            confirm_color=bool(payload.confirm_color),
            reading=window_answer(payload.read_quantity, payload.quantity),
        ),
        uow_factory(),
        expected,
        context_validator=validate_warehouse_grn_context,
        awaited=lambda article: awaited_by_article(receiving, article),
        wire_check=wire_check,
    ))
    background.add_task(push_after_accept, uow_factory, _factory(request, "purchasing_uow_factory"), receipt_id,
                        principal.actor, now)
    return {
        "lot": _accepted_lot(uow_factory(), accepted.lot, accepted.receipt),
        "label_job_id": str(accepted.label_job_id) if accepted.label_job_id else None,
        "label_error": accepted.label_error,
    }


@router.get("/receipts/{receipt_id}/acceptances/{acceptance_id}")
def receipt_acceptance(
    receipt_id: UUID,
    acceptance_id: UUID,
    _principal: Annotated[Principal, Depends(warehouse_view_principal)],
    uow_factory: UowFactory,
) -> dict:
    """Was this row accepted (its answer may have been lost)? The lot and its label job, or 404."""
    found = acceptance_of(uow_factory(), receipt_id, acceptance_id)
    if found is None:
        raise HTTPException(status_code=404, detail="Строка этой поставки с таким номером операции не принята")
    return {
        "lot": _accepted_lot(uow_factory(), found.lot, found.receipt),
        "label_job_id": str(found.label_job_id) if found.label_job_id else None,
        "label_error": found.label_error,
    }


_BOUNDARY = re.compile(r'boundary="?([^";]+)"?', re.I)
_PART_NAME = re.compile(rb'\bname="([^"]*)"', re.I)
_PART_FILE = re.compile(rb'\bfilename="([^"]*)"', re.I)


def multipart_file(content_type: str, body: bytes, field: str = "file") -> tuple[str, bytes] | None:
    """The `field` part of a multipart/form-data body: (file name, bytes). The server has no multipart library, and one
    file part is all this route reads."""
    boundary = _BOUNDARY.search(content_type or "")
    if not boundary or "multipart/form-data" not in (content_type or "").lower():
        return None
    for part in body.split(b"--" + boundary[1].encode("latin-1"))[1:]:
        if part.startswith(b"--"):
            break
        head, separator, content = part.partition(b"\r\n\r\n")
        if not separator:
            continue
        name = _PART_NAME.search(head)
        if name is None or name[1].decode("utf-8", "replace") != field:
            continue
        file_name = _PART_FILE.search(head)
        content = content[:-2] if content.endswith(b"\r\n") else content
        return (file_name[1].decode("utf-8", "replace") if file_name else ""), content
    return None
