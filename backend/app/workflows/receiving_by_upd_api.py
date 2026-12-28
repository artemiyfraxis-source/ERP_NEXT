"""«Приёмка → Принять по УПД» — HTTP contract (owner 26.10.2026; the matching — `receiving_by_upd.py`).

Every route is the receiving edit right (ID-6: a view-only «Приёмка» is refused); the scan routes take «Сканирование
документов» on edit too (owner 28.10.2026):
- the scan, as «Склад → Поставка» reads it (the same queue of the warehouse PC agent, the same files and answers —
  `warehouse.scan_jobs_api`): `POST /api/receiving/upd/scan-jobs` (scanner), `GET|DELETE /api/receiving/upd/scan-jobs/
  {id}`, `POST /api/receiving/upd/scan` (multipart `file`: PDF / photo / ЭДО XML / ZIP), `POST /api/receiving/upd/
  scan-merge` `{files}` («+ Страница»), `POST /api/receiving/upd/scan-reread` `{file}` («Прочитать заново»);
- `POST /api/receiving/upd/proposal` `{recognised, lines, warehouse?, supplier?}` (the scan's answer; `supplier` — the
  «Ожидаются» group it was started from) → the delivery pre-filled: `{warehouse, other_warehouses, invoice_numbers,
  lines: [{line, ticked, document_quantity, confidence, by_invoice, rows, warnings,
  check, read_quantity}], rows, unmatched, matched, orders}`. Read-only;
- `POST /api/receiving/upd/accept` — «Провести поставку» (`/api/receiving/deliveries` payload; a line also with
  `read_quantity` for the journal: a doubtful quantity is asked about by the window, never here) plus `scan_file` (the
  scan's link) and `recognised`: the scanned file becomes the УПД file of the accepted lines, the lines go through
  `accept_delivery` (all or nothing; a wire whose УПД rows (`upd_rows`) name another colour than its lot would get needs
  `confirm_color` — the ordered one came — or `color` — the one that came, the lot is called by it —, else 422; lines of one purchasing supplier under different texts are allowed together when
  the УПД's seller or the suppliers' book says so), then the file goes to purchasing «Реестр УПД» (never fails the
  acceptance). Answer as «Провести поставку» plus `upd_file` and `registry`."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from functools import cache
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.modules.receiving.api import (
    DeliveryLinePayload,
    DeliveryPayload,
    delivery_command,
    delivery_view,
    line_view,
    receiving_uow_factory,
    run_receiving,
)
from app.modules.receiving.application import (
    AttachReceivingFileCommand,
    accept_delivery,
    attach_receiving_file,
    receiving_file_url,
)
from app.modules.warehouse import scan_jobs_api
from app.modules.warehouse.api import warehouse_uow_factory, wire_book
from app.modules.warehouse.receipts_application import scan_file, scan_file_id
from app.shared.clock import shop_now
from app.shared.doc_reader.quantities import window_answer
from app.shared.http_auth import Principal, receiving_edit_principal
from app.workflows import receipt_upd_registry
from app.workflows.receiving_by_upd import (
    ROWS_LIMIT,
    UpdRow,
    Waiting,
    came_as,
    color_question,
    header_from,
    with_colours,
    proposal_view,
    propose,
    rows_from,
    supplier_aliases,
    supplier_book,
    upd_registry_header,
    waiting_lines,
)

router = APIRouter(prefix="/api/receiving/upd", tags=["receiving"])
Editor = Annotated[Principal, Depends(receiving_edit_principal)]
Now = Annotated[datetime, Depends(shop_now)]
WarehouseFactory = Annotated[Callable, Depends(warehouse_uow_factory)]
ReceivingFactory = Annotated[Callable, Depends(receiving_uow_factory)]
NO_SCAN = "Скан УПД не найден — отсканируйте или выберите файл заново"
log = logging.getLogger(__name__)


def _factory(request: Request, name: str) -> Callable | None:
    factory = getattr(request.app.state, name, None)
    return factory if callable(factory) else None


# «Сканирование документов» (owner 28.10.2026): the scanner job routes take it on top of the receiving edit right;
# «Файл…», the page merge, «Прочитать заново» and the answers of their jobs stay under the receiving right alone (a file
# is no scanning; `scan_jobs_api.scan_job` keeps a scanner's job to the scanning right).
Scans = [Depends(scan_jobs_api.scan_edit_principal)]


@router.post("/scan-jobs", dependencies=Scans)
def new_scan_job(request: Request, principal: Editor, now: Now, uow_factory: WarehouseFactory,
                 payload: scan_jobs_api.ScanStartInput | None = None) -> dict:
    return scan_jobs_api.new_scan_job(request, principal, now, uow_factory, payload)


@router.get("/scan-jobs/{job_id}")
def scan_job(job_id: UUID, request: Request, background: BackgroundTasks, principal: Editor, now: Now,
             uow_factory: WarehouseFactory) -> dict:
    return scan_jobs_api.scan_job(job_id, request, background, principal, now, uow_factory)


@router.delete("/scan-jobs/{job_id}", dependencies=Scans)
def cancel_scan_job(job_id: UUID, principal: Editor, now: Now, uow_factory: WarehouseFactory) -> dict:
    return scan_jobs_api.cancel_scan_job(job_id, principal, now, uow_factory)


@router.post("/scan")
async def scan_document(request: Request, background: BackgroundTasks, principal: Editor, now: Now,
                        uow_factory: WarehouseFactory) -> dict:
    return await scan_jobs_api.scan_receipt_document(request, background, principal, now, uow_factory)


@router.post("/scan-merge")
async def merge_scans(payload: scan_jobs_api.ScanMergeInput, request: Request, background: BackgroundTasks,
                      principal: Editor, now: Now, uow_factory: WarehouseFactory) -> dict:
    return await scan_jobs_api.merge_receipt_scans(payload, request, background, principal, now, uow_factory)


@router.post("/scan-reread")
def reread_scan(payload: scan_jobs_api.ScanRereadInput, request: Request, background: BackgroundTasks, principal: Editor,
                now: Now, uow_factory: WarehouseFactory) -> dict:
    return scan_jobs_api.reread_scan(payload, request, background, principal, now, uow_factory)


class RecognisedInput(BaseModel):
    supplier: str = Field(default="", max_length=512)
    inn: str = Field(default="", max_length=16)
    upd_number: str = Field(default="", max_length=128)
    upd_date: str | None = Field(default=None, max_length=32)
    invoice_number: str = Field(default="", max_length=255)
    invoice_date: str | None = Field(default=None, max_length=32)
    prd_number: str | None = Field(default=None, max_length=255)
    prd_date: str | None = Field(default=None, max_length=32)


class UpdLineInput(BaseModel):
    article: str = Field(default="", max_length=512)
    name: str = Field(default="", max_length=2048)
    upd_name: str | None = Field(default="", max_length=2048)
    quantity: str | None = Field(default="", max_length=64)
    unit: str | None = Field(default="", max_length=32)
    invoice_quantity: str | None = Field(default="", max_length=64)
    invoice_unit: str | None = Field(default="", max_length=32)
    supplier_code: str | None = Field(default="", max_length=128)
    check: str | None = Field(default="", max_length=255)
    fits: list[float] | None = Field(default=None, max_length=2)


class ProposalInput(BaseModel):
    recognised: RecognisedInput = Field(default_factory=RecognisedInput)
    lines: list[UpdLineInput] = Field(default_factory=list, max_length=ROWS_LIMIT)
    warehouse: Literal["ЦАР", "ЖУК"] | None = None
    supplier: str = Field(default="", max_length=512)


def _proposal(request: Request, payload: ProposalInput, receiving: Callable) -> dict:
    header = header_from(payload.recognised.model_dump())
    rows = rows_from([line.model_dump() for line in payload.lines])
    proposal = propose(
        header, rows, waiting_lines(receiving, _factory(request, "procurement_uow_factory")),
        supplier_book(_factory(request, "purchasing_uow_factory")),
        warehouse=payload.warehouse, hint_supplier=payload.supplier, names=lambda: wire_book(request),
    )
    return {"supplier": header.supplier, **proposal_view(proposal, line_view)}


@router.post("/proposal")
async def proposal(payload: ProposalInput, request: Request, _principal: Editor, receiving: ReceivingFactory) -> dict:
    """The recognised УПД laid over the waiting list: which delivery it is, pre-filled."""
    return await run_in_threadpool(_proposal, request, payload, receiving)


class UpdPrinted(BaseModel):
    article: str = Field(default="", max_length=512)
    name: str = Field(default="", max_length=2048)


class UpdDeliveryLine(DeliveryLinePayload):
    """`read_quantity` — the quantity the reader doubted, as the window showed it («» — not read), when the storekeeper
    answered it there: for the journal only, nothing is checked by it — a bad note is dropped, never a refusal."""

    read_quantity: Any = None
    # The УПД rows on this line as printed («артикул», «наименование»). Absent — a window opened before the field existed: it
    # cannot ask about a wire's colour, so a wire waits for a reload.
    upd_rows: list[UpdPrinted] | None = Field(default=None, max_length=ROWS_LIMIT)
    confirm_color: bool = False  # «the ordered colour came»
    color: str = Field(default="", max_length=64)  # another colour came: the lot is called by it


class UpdAcceptInput(DeliveryPayload):
    lines: list[UpdDeliveryLine] = Field(min_length=1, max_length=200)
    scan_file: str = Field(default="", max_length=255)
    recognised: RecognisedInput = Field(default_factory=RecognisedInput)


def _scan_copy(request: Request, payload: UpdAcceptInput, principal: Principal, now: datetime,
               receiving: Callable) -> tuple[str, UUID | None]:
    """The scanned УПД stored as the receiving document of the delivery (its link on every accepted line)."""
    if not payload.scan_file:
        return payload.shipping_document_url or "", None
    file_id = scan_file_id(payload.scan_file)
    warehouse = _factory(request, "warehouse_uow_factory")
    found = scan_file(warehouse(), file_id) if file_id and warehouse else None
    if found is None:
        raise HTTPException(status_code=422, detail=NO_SCAN)
    file_name, content = found
    extension = file_name[file_name.rfind("."):].lower() if "." in file_name else ".pdf"
    stored = run_receiving(lambda: attach_receiving_file(AttachReceivingFileCommand(
        line_id=payload.lines[0].id, kind="upd", file_name=f"УПД{extension}", content_type="", content=content,
        actor=principal.actor, now=now,
    ), receiving()))
    return receiving_file_url(stored.id), file_id


RELOAD = "Обновите страницу (вышла новая версия): перед приёмкой провода нужно проверить цвет"


def _wire_colours(request: Request, payload: UpdAcceptInput, receiving: Callable) -> tuple[dict[UUID, dict], dict[UUID, tuple[str, str]]]:
    """(what was asked about the wires and answered — for the journal, the lots called by the colour that came). A question
    without an answer — 422 by the line's name. A line changed since the window read it is not judged here: the answer was given
    to another text, `accept_delivery` refuses it by its version (409)."""
    with receiving() as uow:
        found = {item.id: uow.receiving.get(item.id) for item in payload.lines}
    items = {item.id: item for item in payload.lines if found[item.id] is not None and found[item.id].version == item.version}
    if not items:
        return {}, {}
    book = cache(lambda: wire_book(request))
    laid = [(line_id, row) for line_id, item in items.items() for row in item.upd_rows or ()]
    rows, orders = with_colours([UpdRow(0, article=row.article, name=row.name) for _line, row in laid],
                                [Waiting(found[line_id]) for line_id in items], book)
    of_line: dict[UUID, list[UpdRow]] = {line_id: [] for line_id in items}
    for (line_id, _row), row in zip(laid, rows):
        of_line[line_id].append(row)
    asked: dict[UUID, dict] = {}
    renames: dict[UUID, tuple[str, str]] = {}
    for waiting in orders:
        line = waiting.line
        item = items[line.id]
        if item.upd_rows is None and waiting.colours.wire:
            raise HTTPException(status_code=422, detail=f"{line.legacy_id}: {RELOAD}")
        questions = {question: row for row in of_line[line.id] if (question := color_question(row, waiting))}
        if not questions:
            continue
        name = line.lot_name
        if item.color:
            came = came_as(item.color, of_line[line.id], waiting, book)
            if came is None:
                raise HTTPException(status_code=422, detail=f"{line.legacy_id}: цвет «{item.color}» этой позиции не назвать — "
                                                            "выберите другой или положите строку УПД на другую позицию")
            if came[0] != name:
                renames[line.id] = came
                name = came[0]
        elif not item.confirm_color:
            raise HTTPException(status_code=422, detail=f"{line.legacy_id}: {'; '.join(questions)}. Подтвердите цвет в строке или "
                                                        "выберите для строки УПД другую позицию")
        asked[line.id] = {"question": "; ".join(questions), "name": name, **({"ordered": line.lot_name} if name != line.lot_name else {}),
                          "document": " · ".join(dict.fromkeys(row.name for row in questions.values()))}
    return asked, renames


def _accept(request: Request, payload: UpdAcceptInput, principal: Principal, now: datetime,
            receiving: Callable) -> dict:
    header = header_from(payload.recognised.model_dump())
    with receiving() as uow:
        texts = []
        for item in payload.lines:
            line = uow.receiving.get(item.id)
            if line is not None:
                texts.append(line.supplier)
    aliases = supplier_aliases(texts, header, supplier_book(_factory(request, "purchasing_uow_factory")))
    wire_colours, renames = _wire_colours(request, payload, receiving)
    url, file_id = _scan_copy(request, payload, principal, now, receiving)
    result = run_receiving(lambda: accept_delivery(
        replace(delivery_command(payload, principal, now, shipping_document_url=url or None, supplier_aliases=aliases), wire_colours=wire_colours, renames=renames, readings={
            item.id: answered for item in payload.lines
            if (answered := window_answer(item.read_quantity, item.document_quantity))}),
        receiving(),
    ))
    registry = _push(request, payload, file_id, result.lines[0].warehouse if result.lines else "", principal, now)
    return {**delivery_view(result), "upd_file": url, "registry": registry}


def _push(request: Request, payload: UpdAcceptInput, file_id: UUID | None, warehouse: str, principal: Principal,
          now: datetime) -> dict[str, Any] | None:
    """The scan into purchasing «Реестр УПД», as «Поставка» does on «Принять»: never fails the delivery."""
    warehouse_factory = _factory(request, "warehouse_uow_factory")
    purchasing = _factory(request, "purchasing_uow_factory")
    if file_id is None or warehouse_factory is None or purchasing is None:
        return None
    try:
        stored = receipt_upd_registry.stored_file(warehouse_factory, file_id)
        if stored is None:
            return None
        receipt = upd_registry_header(payload.recognised.model_dump(), document_number=payload.document_number.strip(),
                                      document_date=payload.document_date, warehouse=warehouse)
        result = receipt_upd_registry.push_file(warehouse_factory, purchasing, receipt, stored, principal.actor, now)
    except Exception:  # noqa: BLE001 — the registry is purchasing's business; the delivery is accepted
        log.exception("УПД приёмки (файл %s) не попал в реестр УПД", file_id)
        return None
    if result.get("status") == "error":
        log.warning("УПД приёмки (файл %s) не попал в реестр УПД: %s", file_id, result.get("message"))
    return {key: result.get(key) for key in ("status", "document_id", "origin")}


@router.post("/accept")
async def accept(payload: UpdAcceptInput, request: Request, principal: Editor, now: Now,
                 receiving: ReceivingFactory) -> dict:
    """«Провести поставку» of a recognised УПД (see the module doc)."""
    return await run_in_threadpool(_accept, request, payload, principal, now, receiving)
