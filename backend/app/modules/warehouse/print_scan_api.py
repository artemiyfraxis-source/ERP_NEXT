"""«Принтеры склада» in «Оборудование» (owner 20.11.2026: «по принтерам тоже функционала нет никакого»): the cards of the
label printer and of the МФУ. Migration 0214; queues in `label_jobs.py`, `document_print.py`, `plain_scans.py`.

Label printer (warehouse view; printing goes through the existing `POST /api/stock/labels/test` and
`POST /api/stock/batches/{lot_id}/label`, warehouse edit):
- `GET /api/stock/devices/labels` → `{now, online, agent, jobs}`: the print agent's last call and queue (`label_jobs.agent_status`)
  and the last TSPL jobs — what (lot ГРН, article, name / «Пробная этикетка» / «Этикетка СИ»), copies, who, when, state.

МФУ of a PC (`machine_id` — the agent's PC id; «Сканирование документов» on edit, like every scan button):
- `GET /api/stock/devices/mfp/{machine_id}` → `{pc, online, scanners, printers, scans, prints, passport_printer}`
  (0244: a printer's `connected` — the МФУ on its USB port, null unknown; a print's `in_pc_queue` — handed to Windows,
  still waiting in the PC's queue);
  `PUT …/passport-printer` `{printer | null, auto_print}` — the queue that prints the ОТК passports (0229).
- `POST /api/stock/devices/mfp/{machine_id}/scan` `{scanner, color: color|gray = color, dpi: 150|300|600 = 600, append_to?}`
  (02.12.2026: the card sends only the scanner — colour, the scanner's best resolution up to 600 dpi) → the
  plain scan (never read as a УПД); `GET|DELETE /api/stock/devices/scans/{id}`, `GET …/scans/{id}/file` — the PDF.
- `POST /api/stock/devices/mfp/{machine_id}/print?printer=&copies=&idempotency_key=&color=&duplex=` multipart `file` (PDF / JPG / PNG,
  ≤ 20 МБ, a picture ≤ 40 Мп); `POST …/print-test` `{printer, idempotency_key}`; `POST /api/stock/devices/scans/{id}/print`
  `{printer, copies, idempotency_key}` (a copy of a scan); `GET|DELETE /api/stock/devices/prints/{id}`. The retry key:
  the same key with the same request answers the job it made, with another request — 409 (`document_print.queued`).

The agent (`labels:print` token, PC-bound, agent 2.12.0+):
- `POST /api/stock/documents/agent/claim` `{machine_id, printers: [queue…]}` → `{job: {id, attempt, printer, title,
  pages, copies, sha256, duplex, color, pdf_b64} | null}` (`duplex` — an ОТК passport, 0229; `color` — цветная / ч/б
  печать задания, 0231; `color` в «Печать», «Пробная страница», «Напечатать копию», по умолчанию true; `duplex` — двусторонняя печать, 0267:
  паспорт всегда, «Печать» и «Напечатать копию» — как выбрано, не выбрано — от 2 страниц; «Пробная страница» — нет);
- `POST /api/stock/documents/agent/jobs/{id}/lease` `{machine_id, attempt}` → `{ok, lease_until}`: still printing, every
  30 s; 403 / 409 as below;
- `POST /api/stock/documents/agent/jobs/{id}/result` `{machine_id, attempt, outcome: spooled|failed, message}` →
  `{ok, status}`; 403 — another PC or token, 409 — a stale attempt or an answered job.
The agent's answers carry `charset=utf-8` (`AgentJSON`): queue names and titles are Cyrillic."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from app.shared.clock import moscow_now
from app.shared.file_types import sniffed_type
from app.shared.http_auth import Principal, warehouse_view_principal
from app.shared.stored_files import file_response

from . import document_print, plain_scans
from .api import warehouse_uow_factory
from .application import UnitOfWork
from .devices import DeviceRow, PrinterRow, queued_jobs
from .domain import WarehouseValidationError
from .infrastructure import StockLotRow
from .label_jobs import LabelAgentRow, LabelJobRow, agent_status
from .labels_api import agent_principal
from .mfp_names import is_network_port, physical_groups
from .receipts_api import multipart_file
from .receipts_application import as_pdf
from .scan_agents import LIVE_FOR, ScanAgentRow
from .scan_jobs import AgentMachineRefused, AgentTokenRow, ScanJobClosed, ScanJobRow, agent_machine
from .scan_jobs_api import AgentJSON, scan_edit_principal

router = APIRouter(prefix="/api/stock", tags=["warehouse"])
UowFactory = Annotated[Callable[[], UnitOfWork], Depends(warehouse_uow_factory)]
Now = Annotated[datetime, Depends(moscow_now)]
ScanPerson = Annotated[Principal, Depends(scan_edit_principal)]
Agent = Annotated[Principal, Depends(agent_principal)]
LABEL_JOBS = 20
UPLOAD_SLACK = 64 * 1024
KIND_TEXT = {"sample": "Пробная этикетка", "instrument": "Этикетка СИ"}


def _answer(operation):
    try:
        return operation()
    except WarehouseValidationError as error:
        raise HTTPException(422, str(error)) from error
    except KeyError as error:
        raise HTTPException(404, error.args[0]) from error
    except (document_print.PrintJobClosed, ScanJobClosed) as error:
        raise HTTPException(409, str(error)) from error
    except (AgentMachineRefused, PermissionError) as error:
        raise HTTPException(403, str(error)) from error


def _moment(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


@router.get("/devices/labels")
def label_printer(_principal: Annotated[Principal, Depends(warehouse_view_principal)], now: Now,
                  uow_factory: UowFactory) -> dict:
    with uow_factory() as uow:
        seen = uow.session.scalar(select(LabelAgentRow.last_seen).where(LabelAgentRow.id == 1))
        rows = uow.session.execute(select(LabelJobRow.id, LabelJobRow.kind, LabelJobRow.lot_id, LabelJobRow.copies,
            LabelJobRow.created_by, LabelJobRow.created_at, LabelJobRow.status, LabelJobRow.finished_at, LabelJobRow.error)
            .where(LabelJobRow.format == "tspl").order_by(LabelJobRow.created_at.desc(), LabelJobRow.id).limit(LABEL_JOBS)).all()
        lots = {lot.id: lot for lot in uow.session.scalars(select(StockLotRow).where(
            StockLotRow.id.in_([row.lot_id for row in rows if row.lot_id])))} if any(row.lot_id for row in rows) else {}
        # Lots are read while the session is open: after it closes their attributes are detached (01.12 500).
        jobs = []
        for row in rows:
            lot = lots.get(row.lot_id) if row.lot_id else None
            # A «lot» job without a warehouse lot is the label of a production intake act (finished_goods_label.py: lot_id =
            # the act id, no FK) — it is reprinted from «Приёмка с производства», not here.
            what = KIND_TEXT.get(row.kind) or (f"ГРН {lot.grn}{'/' + lot.package if lot.package else ''}" if lot else "Этикетка ГП")
            jobs.append({"id": str(row.id), "kind": row.kind, "what": what, "article": lot.article if lot else "",
                         "name": lot.name if lot else "", "warehouse": lot.warehouse if lot else "",
                         "lot_id": str(row.lot_id) if lot else None, "copies": row.copies, "by": row.created_by,
                         "at": _moment(row.created_at), "status": row.status, "finished_at": _moment(row.finished_at),
                         "error": row.error or ""})
    # `online` — the TSC's agent asked for jobs lately (it polls every 3 s); the card says «Нет связи с ПК» otherwise.
    # Templates are stored and looked up by the PRINT SETTINGS printer name (labels_application.selected_template_in),
    # not by the queue name the agent reports: the card shows and edits exactly that key.
    from .labels_application import label_settings
    return {"now": now.isoformat(), "online": _fresh(seen, now), "agent": agent_status(uow_factory()), "jobs": jobs,
            "template_printer": label_settings(uow_factory(), "lot").printer_name}


def _fresh(moment: datetime | None, now: datetime) -> bool:
    if moment is None:
        return False
    moment = moment.replace(tzinfo=now.tzinfo) if moment.tzinfo is None else moment
    return moment >= now - LIVE_FOR


@router.get("/devices/mfp/{machine_id}")
def mfp(machine_id: str, _principal: ScanPerson, now: Now, uow_factory: UowFactory) -> dict:
    with uow_factory() as uow:
        session = uow.session
        agent = session.get(ScanAgentRow, machine_id)
        if agent is None:
            raise HTTPException(404, "ПК не найден")
        online = _fresh(agent.last_seen, now) and not agent.legacy
        scanners = [{"id": row.device_id, "name": row.name, "present": online and row.present and _fresh(row.last_seen, now)}
                    for row in session.scalars(select(DeviceRow).where(DeviceRow.machine_id == machine_id,
                                                                       DeviceRow.kind == "scan").order_by(DeviceRow.name))]
        rows = list(session.scalars(select(PrinterRow).where(PrinterRow.machine_id == machine_id,
                                                             PrinterRow.kind == "document").order_by(PrinterRow.name)))
        live = {row.name for row in rows if online and row.present and _fresh(row.last_seen, now)}
        # 0244 (agent 2.15.1): ERP jobs the agent still sees in this PC's Windows queues — handed over, not printed yet.
        waiting = set().union(*(queued_jobs(row) for row in rows if row.name in live))
        # Queues of one model are one аппарат (mfp_names): the vendor-driver queue prints, the others are aliases.
        rows = [row for row in rows if not is_network_port(row.port)]  # network queues are not this PC's printers
        primary = {names[0] for names in physical_groups([(row.name, row.driver) for row in rows])}
        # `connected` — the МФУ itself on the queue's USB port (Windows keeps the queue without it); None — unknown.
        printers = [{"name": row.name, "driver": row.driver, "present": row.name in live,
                     "connected": row.connected if row.name in live else None,
                     "alias": row.name not in primary} for row in rows]
        pc = {"id": machine_id, "name": agent.pc_name or machine_id, "version": agent.version,
              "last_seen": _moment(agent.last_seen)}
    return {"pc": pc, "online": online, "scanners": scanners, "printers": printers,
            "scans": plain_scans.recent(uow_factory(), machine_id, now),
            "prints": [{**job, "in_pc_queue": job["status"] == "spooled" and job["id"] in waiting}
                       for job in document_print.recent(uow_factory(), machine_id, now)],
            "passport_printer": document_print.passport_printer(uow_factory(), now)}


class PassportPrinterInput(BaseModel):
    printer: str | None = Field(default=None, min_length=1, max_length=255)
    auto_print: bool = True


@router.put("/devices/mfp/{machine_id}/passport-printer")
def put_passport_printer(machine_id: str, payload: PassportPrinterInput, principal: ScanPerson, now: Now,
                         uow_factory: UowFactory) -> dict:
    """«Печатать паспорта ОТК» на этой очереди ПК (и «сразу после замера»); `printer: null` — снять выбор с этого ПК."""
    _answer(lambda: document_print.set_passport_printer(uow_factory(), machine_id=machine_id, printer=payload.printer,
                                                         auto_print=payload.auto_print, actor=principal.actor, now=now))
    return {"passport_printer": document_print.passport_printer(uow_factory(), now)}


class ScanInput(BaseModel):
    """«Сканировать» одной кнопкой (владелец 02.12.2026): всегда цветной и в наибольшем разрешении сканера — до 600
    dpi (агент берёт наибольшее, что сканер принимает). Прежние поля приняты, как раньше."""
    scanner: str = Field(min_length=1, max_length=300)
    color: Literal["color", "gray"] = "color"
    dpi: Literal[150, 300, 600] = 600
    append_to: UUID | None = None


@router.post("/devices/mfp/{machine_id}/scan")
def start_scan(machine_id: str, payload: ScanInput, principal: ScanPerson, now: Now, uow_factory: UowFactory) -> dict:
    job = _answer(lambda: plain_scans.start(uow_factory, machine_id=machine_id, scanner=payload.scanner,
        color=payload.color, dpi=payload.dpi, append_to=payload.append_to, actor=principal.actor, now=now))
    return plain_scans.get(uow_factory(), job.id, now)


@router.get("/devices/scans/{job_id}")
def scan(job_id: UUID, _principal: ScanPerson, now: Now, uow_factory: UowFactory) -> dict:
    return _answer(lambda: plain_scans.get(uow_factory(), job_id, now))


@router.delete("/devices/scans/{job_id}")
def cancel_scan(job_id: UUID, _principal: ScanPerson, now: Now, uow_factory: UowFactory) -> dict:
    return _answer(lambda: plain_scans.cancel(uow_factory(), job_id, now))


@router.get("/devices/scans/{job_id}/file")
def scan_file(job_id: UUID, _principal: ScanPerson, uow_factory: UowFactory,
              download: Annotated[bool, Query()] = False) -> Response:
    name, content = _answer(lambda: plain_scans.file_of(uow_factory(), job_id))
    return file_response(content, name, download=download)


@router.post("/devices/mfp/{machine_id}/print")
async def print_upload(
    machine_id: str,
    request: Request,
    principal: ScanPerson,
    now: Now,
    uow_factory: UowFactory,
    printer: Annotated[str, Query(min_length=1, max_length=255)],
    copies: Annotated[int, Query(ge=1, le=document_print.COPIES_MAX)] = 1,
    idempotency_key: Annotated[str | None, Query(min_length=1, max_length=128, pattern=r"\S")] = None,
    color: Annotated[bool, Query()] = True,
    duplex: Annotated[bool | None, Query()] = None,
) -> dict:
    body = await request.body()
    if len(body) > document_print.PDF_LIMIT + UPLOAD_SLACK:
        raise HTTPException(422, "Файл для печати — до 20 МБ")
    upload = multipart_file(request.headers.get("content-type", ""), body)
    if upload is None:
        raise HTTPException(422, "Файл не передан: нужен multipart с полем «file»")
    name, content = upload

    title = str(name or "").strip() or "Документ.pdf"

    def build(request: str) -> dict:
        kind = sniffed_type(content)
        if kind not in ("application/pdf", "image/jpeg", "image/png"):
            raise WarehouseValidationError("Печатать можно PDF, JPG или PNG")
        shown, _kind, pdf = as_pdf(title, kind, content, max_pixels=document_print.PIXELS_MAX)
        if kind != "application/pdf":
            pdf = document_print.picture_on_a4(content)
        return document_print.enqueue(uow_factory(), machine_id=machine_id, printer=printer, pdf=pdf, title=shown,
                                      source="upload", copies=copies, actor=principal.actor, now=now,
                                      key=idempotency_key, request=request, color=color, duplex=duplex)

    request = {"source": "upload", "machine_id": machine_id, "printer": printer, "copies": copies, "title": title,
               "sha256": hashlib.sha256(content).hexdigest(), "color": color, "duplex": duplex}
    return await run_in_threadpool(lambda: _answer(lambda: document_print.queued(
        uow_factory, actor=principal.actor, key=idempotency_key, request=request, build=build)))


RetryKey = Annotated[str | None, Field(min_length=1, max_length=128, pattern=r"\S")]


class TestPageInput(BaseModel):
    printer: str = Field(min_length=1, max_length=255)
    idempotency_key: RetryKey = None
    color: bool = True


@router.post("/devices/mfp/{machine_id}/print-test")
def print_test(machine_id: str, payload: TestPageInput, principal: ScanPerson, now: Now, uow_factory: UowFactory) -> dict:
    def build(request: str) -> dict:
        with uow_factory() as uow:
            agent = uow.session.get(ScanAgentRow, machine_id)
            pc = agent.pc_name if agent else ""
        pdf = document_print.test_page(payload.printer, pc, principal.actor.name, now)
        return document_print.enqueue(uow_factory(), machine_id=machine_id, printer=payload.printer, pdf=pdf,
                                      title="Пробная страница", source="test", copies=1, actor=principal.actor, now=now,
                                      key=payload.idempotency_key, request=request, color=payload.color)

    request = {"source": "test", "machine_id": machine_id, "printer": payload.printer, "color": payload.color}
    return _answer(lambda: document_print.queued(uow_factory, actor=principal.actor, key=payload.idempotency_key,
                                                 request=request, build=build))


class CopyInput(BaseModel):
    printer: str = Field(min_length=1, max_length=255)
    copies: int = Field(default=1, ge=1, le=document_print.COPIES_MAX)
    idempotency_key: RetryKey = None
    color: bool = True
    duplex: bool | None = None


@router.post("/devices/scans/{job_id}/print")
def print_scan(job_id: UUID, payload: CopyInput, principal: ScanPerson, now: Now, uow_factory: UowFactory) -> dict:
    def build(request: str) -> dict:
        name, content = plain_scans.file_of(uow_factory(), job_id)
        with uow_factory() as uow:
            machine = uow.session.scalar(select(ScanJobRow.target_machine_id).where(ScanJobRow.id == job_id))
        kind = "application/pdf" if content[:5] == b"%PDF-" else sniffed_type(content) or ""
        title, _kind, pdf = as_pdf(name, kind, content, max_pixels=document_print.PIXELS_MAX)
        if kind != "application/pdf":
            pdf = document_print.picture_on_a4(content)
        # The copy goes to a document printer of the PC that scanned it (`enqueue` checks the queue is there now).
        return document_print.enqueue(uow_factory(), machine_id=machine or "", printer=payload.printer, pdf=pdf,
                                      title=title, source="scan", copies=payload.copies, actor=principal.actor, now=now,
                                      key=payload.idempotency_key, request=request, color=payload.color,
                                      duplex=payload.duplex)

    request = {"source": "scan", "scan": str(job_id), "printer": payload.printer, "copies": payload.copies,
               "color": payload.color, "duplex": payload.duplex}
    return _answer(lambda: document_print.queued(uow_factory, actor=principal.actor, key=payload.idempotency_key,
                                                 request=request, build=build))


@router.get("/devices/prints/{job_id}")
def print_job(job_id: UUID, _principal: ScanPerson, now: Now, uow_factory: UowFactory) -> dict:
    return _answer(lambda: document_print.job(uow_factory(), job_id, now))


@router.delete("/devices/prints/{job_id}")
def cancel_print(job_id: UUID, _principal: ScanPerson, now: Now, uow_factory: UowFactory) -> dict:
    return _answer(lambda: document_print.cancel(uow_factory(), job_id, now))


# --- the agent --------------------------------------------------------------------------------------------------


def _bound_machine(uow_factory, token_id: UUID, claimed: str) -> str:
    with uow_factory() as uow:
        token = uow.session.get(AgentTokenRow, token_id)
        bound = token.machine_id if token else ""
    return agent_machine(uow_factory(), token_id, claimed or bound)


class AgentClaimInput(BaseModel):
    machine_id: str = Field(default="", max_length=80)
    printers: list[Annotated[str, Field(min_length=1, max_length=255)]] = Field(default_factory=list, max_length=20)


@router.post("/documents/agent/claim", response_class=AgentJSON)
def agent_claim(payload: AgentClaimInput, agent: Agent, now: Now, uow_factory: UowFactory) -> dict:
    machine = _answer(lambda: _bound_machine(uow_factory, agent.actor.id, payload.machine_id))
    with uow_factory() as uow:
        # Only the queues this PC reports as document printers now.
        reported = set(uow.session.scalars(select(PrinterRow.name).where(PrinterRow.machine_id == machine,
            PrinterRow.kind == "document", PrinterRow.present.is_(True))))
    printers = [name for name in payload.printers if name in reported]
    if not printers:
        return {"job": None}
    return {"job": document_print.claim(uow_factory(), machine_id=machine, token_id=agent.actor.id, printers=printers,
                                        now=now)}


class AgentResultInput(BaseModel):
    machine_id: str = Field(default="", max_length=80)
    attempt: str = Field(min_length=1, max_length=36)
    outcome: Literal["spooled", "failed"]
    message: str = Field(default="", max_length=2000)


class AgentLeaseInput(BaseModel):
    machine_id: str = Field(default="", max_length=80)
    attempt: str = Field(min_length=1, max_length=36)


@router.post("/documents/agent/jobs/{job_id}/lease", response_class=AgentJSON)
def agent_lease(job_id: UUID, payload: AgentLeaseInput, agent: Agent, now: Now, uow_factory: UowFactory) -> dict:
    """Still printing: the job's lease runs on, so a long document is not taken for lost (review of PR #1005)."""
    def answer() -> dict:
        machine = _bound_machine(uow_factory, agent.actor.id, payload.machine_id)
        until = document_print.extend(uow_factory(), job_id, machine_id=machine, token_id=agent.actor.id,
                                      attempt=payload.attempt, now=now)
        return {"ok": True, "lease_until": until.isoformat()}

    return _answer(answer)


@router.post("/documents/agent/jobs/{job_id}/result", response_class=AgentJSON)
def agent_result(job_id: UUID, payload: AgentResultInput, agent: Agent, now: Now, uow_factory: UowFactory) -> dict:
    def answer() -> dict:
        machine = _bound_machine(uow_factory, agent.actor.id, payload.machine_id)
        status = document_print.report(uow_factory(), job_id, machine_id=machine, token_id=agent.actor.id,
                                       attempt=payload.attempt, outcome=payload.outcome, message=payload.message, now=now)
        return {"ok": True, "status": status}

    return _answer(answer)
