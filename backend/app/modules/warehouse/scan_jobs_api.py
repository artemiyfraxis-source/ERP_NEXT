"""Shared scan transport and authenticated device heartbeats.

Scan creation accepts an explicit device owner/scanner pair, or automatically chooses
one online scanner. Device presence comes only from heartbeats; browser addresses do
not route jobs. Scanner preferences are stored by the shared UI in personal settings.
Device jobs expose status and cancellation only to their requester. Agent tokens are
machine-bound for heartbeat, claim and result, including scan-only requests.
Receipt uploads, recognition and merge retain their existing transport.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Security
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from starlette.concurrency import run_in_threadpool

from app.shared.clock import shop_now
from app.shared.vna_capture import CaptureSettings
from app.shared.http_auth import (
    TOKEN_SCOPE_PREFIX,
    Principal,
    authenticated_principal,
    require_section,
    section_allowed,
    warehouse_edit_principal,
)
from app.workflows.edo_receipt import EdoRejected, file_kind, is_edo_upload, read_delivery

from . import devices, scan_agents, vna_jobs
from .agent_release import update_for
from .api import warehouse_uow_factory
from .application import UnitOfWork
from .domain import RECEIPT_SCAN_PATH
from .receipts_api import _checked, multipart_file
from .plain_scans import store_plain_scan
from .receipts_application import SCAN_FILE_LIMIT, merge_scans, scan_file_id, store_edo_file, store_job_scan, store_scan
from .scan_jobs import (
    DONE,
    FAILED,
    SCANNER_MAX,
    VNA_FILE_LIMIT,
    AgentMachineRefused,
    ScanJob,
    ScanJobClosed,
    agent_machine,
    cancel_job,
    claim,
    create_job,
    fail_job,
    get_job,
    save_result,
    vna_control_allowed,
)
from .scan_recognition import (
    NO_FILE as NO_STORED_FILE,
    ScanSources,
    edo_answer,
    edo_names,
    job_view,
    pick_up_lost,
    readings_kept,
    recognise_job,
    reread,
    scan_sources,
)

SCAN_SCOPE = "scan:upload"
SCAN_AGENT_ONLY = "Очередь сканирования забирает только агент склада (токен API «scan:upload»)."
TOO_BIG = "Скан УПД больше 20 МБ"
NO_FILE = "Файл не передан: нужен multipart с полем «file»"
router = APIRouter(prefix="/api/stock", tags=["warehouse"])
UowFactory = Annotated[Callable[[], UnitOfWork], Depends(warehouse_uow_factory)]
# «Сканирование документов» (owner 28.10.2026): the scan buttons, their jobs, the agent list and the agent install
# (workflows/scan_agent_install.py) — whoever may scan may also set up their own PC's agent.
NO_SCANNING = "Сканирование документов вам не открыто."
scan_edit_principal = require_section("scan", "edit", detail=NO_SCANNING)
ScanPerson = Annotated[Principal, Depends(scan_edit_principal)]


def job_reader_principal(principal: Annotated[Principal, Depends(authenticated_principal)]) -> Principal:
    """The answer of a job: whoever scans, and whoever enters the delivery by hand — an uploaded file, a merge and a
    reread are no scanning (`scan_job` keeps a scanner's job to the scanning right)."""
    if not section_allowed(principal, ("scan", "warehouse"), "edit"):
        raise HTTPException(status_code=403, detail=NO_SCANNING)
    return principal


JobReader = Annotated[Principal, Depends(job_reader_principal)]


class AgentJSON(JSONResponse):
    """A job for the agent: Windows PowerShell 5.1 reads JSON without a charset as Latin-1, so Cyrillic queue, scanner
    and document names need `charset=utf-8` (review of PR #1005)."""

    media_type = "application/json; charset=utf-8"


def scan_agent_principal(
    principal: Annotated[Principal, Security(authenticated_principal, scopes=[TOKEN_SCOPE_PREFIX + SCAN_SCOPE])],
) -> Principal:
    """The agent only: an API token with `scan:upload` (a token without it is refused by the security scope), never a
    person's session — a browser must not take jobs off the queue."""
    if not principal.service:
        raise HTTPException(status_code=403, detail=SCAN_AGENT_ONLY)
    return principal


scan_agent_principal.token_scopes = frozenset({SCAN_SCOPE})  # type: ignore[attr-defined]  (the token contract test)


def _brief(job: ScanJob) -> dict:
    return {"id": str(job.id), "status": job.status}


def _queue(operation):
    try:
        return operation()
    except KeyError as error:
        raise HTTPException(status_code=404, detail=error.args[0]) from error
    except ScanJobClosed as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except AgentMachineRefused as error:
        raise HTTPException(status_code=403, detail=str(error)) from error


def _recognise_later(background: BackgroundTasks, uow_factory, sources: ScanSources, job: ScanJob,
                     now: datetime, pages: list[UUID] | None = None) -> None:
    """After the answer is sent: the job's reading (`recognise_job` holds a database lock — one per file in every process)."""
    if job.status == DONE and not job.result and job.purpose == "upd":  # a plain scan (0214) is never read
        background.add_task(recognise_job, uow_factory, sources, job, pages, now)


class ScanStartInput(BaseModel):
    agent_id: str = Field(default="", max_length=scan_agents.MACHINE_ID_MAX)
    target_scanner: str = Field(default="", max_length=SCANNER_MAX)


def _client_ip(request: Request) -> str:
    # uvicorn --proxy-headers puts the real address here from Caddy's X-Forwarded-For.
    return request.client.host if request.client else ""


@router.get("/scan/agents")
def scan_agent_list(
    _principal: ScanPerson,
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: UowFactory,
) -> dict:
    return {"agents": devices.scanner_agents(uow_factory(), now),
            "offline_devices": devices.offline_scanners(uow_factory(), now)}


@router.post("/receipts/scan-jobs")
def new_scan_job(
    request: Request,
    principal: ScanPerson,
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: UowFactory,
    payload: ScanStartInput | None = None,
) -> dict:
    wish = payload or ScanStartInput()
    agents = devices.scanner_agents(uow_factory(), now)
    choices = [(pc, scanner) for pc in agents for scanner in pc["scanners"]]
    if not choices:
        return {"status": "no_agent", "idle": [],
                "message": "Нет сканеров в сети. Попросите администратора проверить агент на ПК со сканером."}
    selected = next(((pc, scanner) for pc, scanner in choices
                     if pc["id"] == wish.agent_id and scanner["id"] == wish.target_scanner), None)
    if selected is None and wish.agent_id and wish.target_scanner:
        by_name = [(pc, scanner) for pc, scanner in choices
                   if pc["id"] == wish.agent_id and scanner["name"] == wish.target_scanner]
        if len(by_name) == 1:
            selected = by_name[0]
    if not wish.agent_id and not wish.target_scanner and len(choices) == 1:
        selected = choices[0]
    if selected is None:
        return {"status": "choose", "agents": agents}
    pc, scanner = selected
    return {**_brief(create_job(uow_factory(), requested_by=principal.actor.name, requester_id=principal.actor.id, now=now,
                               target=pc["id"], scanner=scanner["id"])),
            "device": {"agent_id": pc["id"], "scanner_id": scanner["id"], "name": scanner["name"], "pc": pc["pc"]}}


@router.get("/receipts/scan-jobs/{job_id}")
def scan_job(
    job_id: UUID,
    request: Request,
    background: BackgroundTasks,
    _principal: JobReader,
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: UowFactory,
) -> dict:
    job = _queue(lambda: get_job(uow_factory(), job_id, now=now))
    if job.target_machine_id and not section_allowed(_principal, ("scan",), "edit"):
        raise HTTPException(status_code=403, detail=NO_SCANNING)
    if job.kind != "scan" or job.purpose != "upd" or (job.target_machine_id and job.requester_id != _principal.actor.id):
        raise HTTPException(404, "Задание сканирования не найдено")
    _recognise_later(background, uow_factory, scan_sources(request, uow_factory), job, now)
    return job_view(job)


@router.delete("/receipts/scan-jobs/{job_id}")
def cancel_scan_job(
    job_id: UUID,
    _principal: ScanPerson,
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: UowFactory,
) -> dict:
    job = _queue(lambda: get_job(uow_factory(), job_id, now=now))
    if job.kind != "scan" or job.purpose != "upd" or (job.target_machine_id and job.requester_id != _principal.actor.id):
        raise HTTPException(404, "Задание сканирования не найдено")
    return _brief(_queue(lambda: cancel_job(uow_factory(), job_id, now=now)))


@router.post("/receipts/scan")
async def scan_receipt_document(
    request: Request,
    background: BackgroundTasks,
    principal: Annotated[Principal, Depends(warehouse_edit_principal)],  # «Файл…» is no scanning: the section's right
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: UowFactory,
) -> dict:
    """«Файл…»: the scan is stored (as PDF) with a done job; its answer is made after this one is sent."""
    body = await request.body()
    if len(body) > SCAN_FILE_LIMIT + 64 * 1024:
        raise HTTPException(status_code=422, detail=TOO_BIG)
    upload = multipart_file(request.headers.get("content-type", ""), body)
    if upload is None:
        raise HTTPException(status_code=422, detail=NO_FILE)
    file_name, content = upload
    if is_edo_upload(file_name, content):
        return await run_in_threadpool(_edo, request, file_name, content, principal, now, uow_factory)
    job = await run_in_threadpool(
        lambda: _checked(lambda: store_scan(uow_factory(), file_name, content, principal.actor, now)))
    _recognise_later(background, uow_factory, scan_sources(request, uow_factory), job, now)
    return job_view(job)


def _edo(request: Request, file_name: str, content: bytes, principal: Principal, now: datetime, uow_factory) -> dict:
    """An ЭДО УПД: read exactly from the file, kept as it came, the answer stored with its job at once."""
    try:
        delivery = read_delivery(file_name, content)
    except EdoRejected as error:
        raise HTTPException(status_code=422, detail=str(error)) from None
    job = _checked(lambda: store_edo_file(uow_factory(), file_name, file_kind(content), content, principal.actor, now))
    answer = edo_answer(scan_sources(request, uow_factory), f"{RECEIPT_SCAN_PATH}{job.file_id}", delivery,
                        edo_names(uow_factory))
    save_result(uow_factory(), job.id, json.dumps(answer, ensure_ascii=False))
    return job_view(_queue(lambda: get_job(uow_factory(), job.id, now=now)))


class ScanMergeInput(BaseModel):
    files: list[str]


def _merge(request: Request, background: BackgroundTasks, links: list[str], principal: Principal, now: datetime,
           uow_factory) -> dict:
    merged = _checked(lambda: merge_scans(uow_factory(), links, principal.actor, now))
    sources = scan_sources(request, uow_factory)
    if readings_kept(uow_factory, merged.pages):
        recognise_job(uow_factory, sources, merged.job, merged.pages, now)  # no file is read: the sheets' readings combined
        return job_view(_queue(lambda: get_job(uow_factory(), merged.job.id, now=now)))
    _recognise_later(background, uow_factory, sources, merged.job, now, merged.pages)
    return job_view(merged.job)


@router.post("/receipts/scan-merge")
async def merge_receipt_scans(
    payload: ScanMergeInput,
    request: Request,
    background: BackgroundTasks,
    principal: Annotated[Principal, Depends(warehouse_edit_principal)],  # pages of a scan or of files
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: UowFactory,
) -> dict:
    """A УПД of several sheets: the stored scans (links, page order) are glued into one PDF and stored with a done job;
    answers the job view, its `result` already in when every sheet was read before."""
    return await run_in_threadpool(_merge, request, background, payload.files, principal, now, uow_factory)


class ScanRereadInput(BaseModel):
    file: str = Field(max_length=255)  # the scan's link, as every answer carries it («scan_file»)


@router.post("/receipts/scan-reread")
def reread_scan(
    payload: ScanRereadInput,
    request: Request,
    background: BackgroundTasks,
    principal: Annotated[Principal, Depends(warehouse_edit_principal)],  # as the upload of the file
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: UowFactory,
) -> dict:
    """«Прочитать заново»: the stored scan is read once more; answers the job view to poll, like the upload. While one
    such job waits for its answer the same one comes back."""
    file_id = scan_file_id(payload.file)
    if file_id is None:
        raise HTTPException(status_code=404, detail=NO_STORED_FILE)
    job = _checked(lambda: reread(uow_factory(), file_id, principal.actor, now))
    _recognise_later(background, uow_factory, scan_sources(request, uow_factory), job, now)
    return job_view(job)


class AgentClaimInput(BaseModel):
    host: str = Field(default="", max_length=128)
    machine_id: str = Field(default="", max_length=scan_agents.MACHINE_ID_MAX)
    kinds: list[Literal["scan", "vna", "vna_control"]] = Field(default_factory=list, max_length=3)
    observed_vna_serial: str = Field(default="", max_length=300)


class Scanner(BaseModel):
    id: str = Field(default="", max_length=300)
    name: str = Field(max_length=200)


class VnaCapability(BaseModel):
    name: str = Field(max_length=500)
    ready: bool
    reason: Literal["", "s2vna_not_running", "device_not_connected", "probe_failed"] = ""


VNA_CONTROL_V2_OPS = ("device_status", "apply_screen", "acm_confidence", "store_memory", "release", "read_kit")


class VnaControlCapability(BaseModel):
    """`version` stays tolerant so a newer agent keeps its scanner/printer heartbeat; claims accept only 1 and 2
    (`devices.control_capability`). `ops` lists the implemented bench ops of protocol 2 (docs/vna/bench-protocol-v2.md):
    strict for version 2, empty for version 1; a newer version keeps only the known ops, unknown ones are dropped."""

    model_config = ConfigDict(extra="forbid")
    version: int = Field(ge=1, le=100, strict=True)
    methods: list[Literal["acm", "solt2", "solt1"]] = Field(default_factory=list, max_length=3)
    ops: list[Annotated[str, Field(max_length=64)]] = Field(default_factory=list, max_length=32)

    @model_validator(mode="after")
    def ops_follow_version(self):
        if self.version > 2:
            self.ops = [op for op in dict.fromkeys(self.ops) if op in VNA_CONTROL_V2_OPS]
            return self
        if self.version < 2 and self.ops:
            raise ValueError("Операции рабочего места ВАЦ есть только в протоколе vna_control версии 2")
        if len(set(self.ops)) != len(self.ops) or not set(self.ops) <= set(VNA_CONTROL_V2_OPS):
            raise ValueError("Неизвестные или повторяющиеся операции vna_control версии 2")
        return self


ARINST_CONTROL_OPS = {"connect", "read_profile", "apply_profile", "measure_standard", "capture", "close"}


class VnaDeviceControl(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: Literal["s2vna", "arinst"]
    name: str = Field(default="", max_length=500)
    serial: str = Field(min_length=1, max_length=300, pattern=r"^\S(?:.*\S)?$")
    version: int = Field(ge=1, le=100, strict=True)
    methods: list[Literal["acm", "solt1", "solt2"]] = Field(default_factory=list, max_length=3)
    ops: list[Annotated[str, Field(max_length=64)]] = Field(default_factory=list, max_length=32)
    model: str = Field(default="", max_length=80)
    firmware: str = Field(default="", max_length=80)
    hardware_uid: str = Field(default="", max_length=100)
    identity_verified: bool = False
    license_state: Literal["unknown", "not_required"] = "unknown"
    control_ready: bool = False
    reason: str = Field(default="", max_length=500)
    observed_at: datetime

    @model_validator(mode="before")
    @classmethod
    def legacy_licence_fields(cls, data):
        # Agents before the native protocol reported an SCPI licence/trial. Such a report never
        # makes a device ready: the stale field is dropped and any licence state but the native
        # 'not_required' becomes 'unknown' with control refused until the agent is updated.
        if not isinstance(data, dict):
            return data
        data = {key: value for key, value in data.items() if key != "trial_remaining_seconds"}
        if data.get("source") == "arinst" and data.get("license_state", "unknown") not in ("unknown", "not_required"):
            data.update(license_state="unknown", control_ready=False,
                        reason="Агент ERP сообщает устаревшее состояние лицензии — обновите агент ERP на этом ПК")
        return data

    @model_validator(mode="after")
    def valid_device(self):
        if self.observed_at.tzinfo is None:
            raise ValueError("Время проверки ВАЦ должно содержать часовой пояс")
        if self.source == "arinst":
            if (self.version != 3 or self.model != "VNA-DL" or not self.identity_verified or not self.firmware
                    or self.serial != devices.arinst_serial(self.hardware_uid)):
                raise ValueError("Arinst требует подтверждённый UID, модель, прошивку и протокол 3")
            if self.methods or len(set(self.ops)) != len(self.ops) or not set(self.ops) <= ARINST_CONTROL_OPS:
                raise ValueError("Некорректные операции Arinst; калибровку выполняет сервер")
            if self.control_ready and self.license_state != "not_required":
                raise ValueError("Управление Arinst возможно только по протоколу ArinstVL")
        else:
            if self.serial.lower().startswith("arinst:") or self.hardware_uid:
                raise ValueError("UID Arinst нельзя использовать как серийный номер S2VNA")
            if devices.idn_serial(self.name) != self.serial:
                raise ValueError("Серийный номер S2VNA не совпадает с полным ответом идентификации")
            legacy = VnaControlCapability(version=self.version, methods=self.methods, ops=self.ops)
            self.ops = legacy.ops
            if self.license_state != "unknown":
                raise ValueError("Состояние лицензии Arinst недопустимо для S2VNA")
        return self


class VnaControlInventory(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Literal[1]
    devices: list[VnaDeviceControl] = Field(default_factory=list, max_length=16)

    @model_validator(mode="after")
    def unique_devices(self):
        if len({item.serial for item in self.devices}) != len(self.devices):
            raise ValueError("Повторяющийся серийный номер ВАЦ")
        return self


class ArinstCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    usb_path: str = Field(min_length=1, max_length=500, pattern=r"(?i)^USB\\VID_0483&PID_5740[\\&]")
    port: str = Field(pattern=r"^COM[1-9][0-9]{0,4}$")


class AgentHeartbeatInput(BaseModel):
    machine_id: str = Field(min_length=1, max_length=scan_agents.MACHINE_ID_MAX)
    pc_name: str = Field(default="", max_length=128)
    version: str = Field(default="", max_length=32)
    lan_ip: str = Field(default="", max_length=64)
    scanners: list[Scanner] = Field(default_factory=list, max_length=20)
    vna: VnaCapability | None = None
    vna_sources: list[Literal["s2vna", "arinst"]] | None = Field(default=None, max_length=2)
    vna_control: VnaControlCapability | None = None
    vna_controls: VnaControlInventory | None = None
    arinst_candidates: list[ArinstCandidate] | None = Field(default=None, max_length=16)
    printers: list["PrinterCapability"] = Field(default_factory=list, max_length=50)


class PrinterCapability(BaseModel):
    name: str = Field(min_length=1, max_length=255, pattern=r"\S")
    driver: str = Field(default="", max_length=255)
    port: str = Field(default="", max_length=255)
    kind: Literal["tspl", "gdi_png", "document"]  # 'document' (0214, agent 2.12.0): the МФУ's A4 queue
    present: bool = True
    # Agent 2.11.0+: why marking on this queue is held (peel-off check failed); empty — printing. A longer reason is
    # cut to the stored 500 characters (devices.printer_heartbeat), never refused: the heartbeat must go through.
    hold: str = ""
    # Agent 2.15.1 (0244), document queues: is the МФУ itself on the queue's USB port (None — unknown: an older agent, a
    # network port, a failed probe), and the ERP job ids still waiting in this Windows queue. Neither ever refuses the
    # heartbeat: a wrong type reads as unknown, items that are not UUIDs are dropped, the list is cut to 50.
    connected: bool | None = None
    queued: list[str] = Field(default_factory=list)

    @field_validator("hold", mode="before")
    @classmethod
    def short_hold(cls, value):
        return " ".join(str(value or "").split())[:500]

    @field_validator("connected", mode="before")
    @classmethod
    def known_connection(cls, value):
        return value if isinstance(value, bool) else None

    @field_validator("queued", mode="before")
    @classmethod
    def job_ids(cls, value):
        found: list[str] = []
        for item in value if isinstance(value, list) else []:
            try:
                job = str(UUID(str(item)))
            except ValueError:
                continue
            if job not in found:
                found.append(job)
            if len(found) == 50:
                break
        return found


AgentHeartbeatInput.model_rebuild()


@router.post("/scan/agent/claim", response_class=AgentJSON)
def scan_agent_claim(
    request: Request,
    background: BackgroundTasks,
    _agent: Annotated[Principal, Depends(scan_agent_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: UowFactory,
    payload: AgentClaimInput | None = None,
) -> dict:
    who = payload or AgentClaimInput()
    # Omitted kinds preserves old scan-only polling; an explicitly empty list requests no work.
    kinds = set(who.kinds) if "kinds" in who.model_fields_set else {"scan"}
    machine_id = _queue(lambda: agent_machine(uow_factory(), _agent.actor.id, who.machine_id))
    machine_id = scan_agents.touch(uow_factory(), machine_id=machine_id, host=who.host, ip_seen=_client_ip(request),
                                   now=now)
    # The agents ask all day long: the clock of a scan left without an answer by a restart.
    background.add_task(pick_up_lost, uow_factory, scan_sources(request, uow_factory), now)
    if "vna_control" in kinds and vna_control_allowed(uow_factory(), _agent.actor.id, _agent.scopes):
        from app.workflows.vna_measurement_api import claim_session_command

        command = _queue(lambda: claim_session_command(uow_factory, machine_id, who.observed_vna_serial, now))
        if command:
            return {"job": command, "poll_after_ms": 500}
    job = claim(uow_factory(), now=now, machine_id=machine_id, vna="vna" in kinds, scan="scan" in kinds)
    # `settings` (0214): a plain scan's colour and dpi; an older agent ignores them and scans as for a УПД.
    return {"job": {"id": str(job.id), "target_scanner": job.target_scanner,
                    **({"kind": job.kind, "source": job.source} if who.kinds else {}),
                    **({"settings": job.settings} if job.settings else {})} if job else None}


@router.post("/scan/agent/heartbeat")
def scan_agent_heartbeat(
    payload: AgentHeartbeatInput,
    request: Request,
    _agent: Annotated[Principal, Depends(scan_agent_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: UowFactory,
) -> dict:
    # Shared heartbeat: protect the registry even when a caller omits VNA capabilities.
    machine_id = _queue(lambda: agent_machine(uow_factory(), _agent.actor.id, payload.machine_id, bind=True))
    try:
        scan_agents.heartbeat(
            uow_factory(), machine_id=machine_id, pc_name=payload.pc_name, version=payload.version,
            ip_seen=_client_ip(request), ip_lan=payload.lan_ip,
            scanners=[item.model_dump() for item in payload.scanners], now=now,
            vna=payload.vna.model_dump() if payload.vna else None, vna_sources=payload.vna_sources)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    from app.workflows.scan_agent_install import renew_agent_key

    renew_agent_key(uow_factory(), _agent.actor.id, now)
    # A key without the bench right offers no bench: the server must never route a session to this PC.
    bench = vna_control_allowed(uow_factory(), _agent.actor.id, _agent.scopes)
    control, controls = (payload.vna_control, payload.vna_controls) if bench else (None, None)
    devices.control_heartbeat(uow_factory(), machine_id, control.model_dump() if control else None, now,
                              inventory=controls.model_dump() if controls else None,
                              candidates=[item.model_dump() for item in payload.arinst_candidates]
                              if payload.arinst_candidates is not None else None)
    devices.printer_heartbeat(uow_factory(), machine_id, [item.model_dump() for item in payload.printers], now)
    return {"ok": True, "update": update_for(payload.version)}


def _error_text(body: bytes) -> str | None:
    try:
        payload = json.loads(body.decode("utf-8") or "null")
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(payload, dict) or "error" not in payload:
        return None
    return str(payload["error"] or "")


@router.post("/scan/agent/jobs/{job_id}/result", response_class=AgentJSON)
async def scan_agent_result(
    job_id: UUID,
    request: Request,
    background: BackgroundTasks,
    _agent: Annotated[Principal, Depends(scan_agent_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: UowFactory,
) -> dict:
    job = await run_in_threadpool(lambda: _queue(lambda: get_job(uow_factory(), job_id, now=now)))
    machine_id = await run_in_threadpool(lambda: _queue(lambda: agent_machine(
        uow_factory(), _agent.actor.id, request.headers.get("x-agent-machine-id", ""))))
    if job.target_machine_id != machine_id:
        raise HTTPException(403, "Задание выдано другому ПК")
    if job.kind == "vna":
        return await _vna_result(job, request, now, uow_factory, machine_id)
    content_type = request.headers.get("content-type", "")
    body = await request.body()
    if "multipart/form-data" in content_type.lower():
        if len(body) > SCAN_FILE_LIMIT + 64 * 1024:
            await run_in_threadpool(
                lambda: _queue(lambda: fail_job(uow_factory(), job_id, error=TOO_BIG, now=now)))
            raise HTTPException(status_code=422, detail=TOO_BIG)
        upload = multipart_file(content_type, body)
        if upload is None:
            raise HTTPException(status_code=422, detail=NO_FILE)
        file_name, content = upload
        store = store_plain_scan if job.purpose == "plain" else store_job_scan
        await run_in_threadpool(
            lambda: _queue(lambda: _checked(lambda: store(uow_factory(), job_id, file_name, content, now))))
        job = await run_in_threadpool(lambda: get_job(uow_factory(), job_id, now=now))
        _recognise_later(background, uow_factory, scan_sources(request, uow_factory), job, now)
        return {"ok": True, "id": str(job_id), "status": DONE}
    error = _error_text(body)
    if error is None:
        raise HTTPException(
            status_code=422, detail="Нужен файл скана (multipart, поле «file») или JSON {\"error\": \"…\"}",
        )
    await run_in_threadpool(lambda: _queue(lambda: fail_job(uow_factory(), job_id, error=error, now=now)))
    return {"ok": True, "id": str(job_id), "status": FAILED}


async def _vna_result(job: ScanJob, request: Request, now: datetime, uow_factory, machine_id: str) -> dict:
    if not machine_id or machine_id != job.target_machine_id:
        raise HTTPException(403, "Задание ВАЦ выдано другому ПК")
    if job.status != "claimed":
        raise HTTPException(409, "Задание ВАЦ не ожидает результат")
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > VNA_FILE_LIMIT + 64 * 1024:
            await run_in_threadpool(lambda: _queue(lambda: fail_job(
                uow_factory(), job.id, error="Файл ВАЦ больше 2 МиБ", now=now)))
            raise HTTPException(422, "Файл ВАЦ больше 2 МиБ")
    content_type = request.headers.get("content-type", "")
    if "multipart/form-data" in content_type.lower():
        upload = multipart_file(content_type, bytes(body))
        if upload is None:
            error = NO_FILE
        else:
            name, data = upload
            try:
                settings_part = multipart_file(content_type, bytes(body), field="capture_settings")
                settings = (CaptureSettings.model_validate_json(settings_part[1]).model_dump(exclude_none=True)
                            if settings_part else None)
                await run_in_threadpool(lambda: _queue(lambda: vna_jobs.complete(
                    uow_factory(), job.id, data, name, now, machine_id, settings)))
                return {"ok": True, "id": str(job.id), "status": DONE}
            except ValidationError:
                error = "Некорректные настройки измерения ВАЦ"
            except ValueError as invalid:
                error = str(invalid)
        await run_in_threadpool(lambda: _queue(lambda: fail_job(uow_factory(), job.id, error=error, now=now)))
        raise HTTPException(422, error)
    error = _error_text(bytes(body))
    if error is None:
        raise HTTPException(422, "Нужен файл .s1p или JSON с причиной ошибки")
    await run_in_threadpool(lambda: _queue(lambda: fail_job(uow_factory(), job.id, error=error, now=now)))
    return {"ok": True, "id": str(job.id), "status": FAILED}
