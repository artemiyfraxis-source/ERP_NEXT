"""«Печать этикеток ГРН» HTTP contract (Roller_Buyer `routes/labels.ts`), always on.

Reads open on view; settings, the test print and a lot's print take warehouse edit (or admin). The lot routes are
shared with the ТСД screen: `GET /api/stock/batches/{lot_id}/label.png` and `POST /api/stock/batches/{lot_id}/label`
`{copies: 1..50}` → `{status: "queued", reason, file, copies, job_id}` — the job waits in the print queue.

The print agent of the warehouse PC (owner 22.10.2026; the TSC MB341 is on USB there) calls with
`Authorization: Bearer <API token with the scope labels:print>`; a person's session is refused (403):
- `POST /api/stock/labels/agent/claim` `{printer, host}` → `{job: {id, copies, tspl_b64} | null}` — the job is the
  oldest pending one or a taken one whose lease ran out; it stays taken for 120 s. `copies` is informational: the
  TSPL already ends with `PRINT <copies>,1`, the bytes go to the printer once.
- `POST /api/stock/labels/agent/jobs/{id}/result` `{ok, error}` → `{ok: true}`; 404 — no such job, 409 — its result
  is already in (a retry after a lost answer: drop the job).
`GET /api/stock/labels/agent/status` (warehouse view) — the agent's last call and the queue, for «Оборудование».

The label designer (owner 23.10.2026), kind = «lot» | «intake», format = «58x30» | «58x40» | «100x50»:
- `GET /api/stock/labels/templates/{kind}` (view) → the fields of the kind and the template of every format;
- `PUT /api/stock/labels/templates/{kind}/{format}` (edit) `{template, version|null}` → saved; 409 — stale version;
- `DELETE /api/stock/labels/templates/{kind}/{format}` (edit) → back to the built-in template;
- `POST /api/stock/labels/templates/{kind}/{format}/preview` (edit — every POST of the warehouse takes edit)
  `{template, sample}` → image/png; `sample` — an id from the samples list, null — the built-in sample;
- `GET /api/stock/labels/templates/{kind}/samples` (view) → `{samples: [{id, number, text, note, group, at, values,
  stamp}], builtin}` — real labels to try the template on (printed lately, the hardest to fit);
- `POST /api/stock/labels/templates/{kind}/{format}/test` (edit) `{copies, template?, sample?}` — the saved template,
  or the unsaved draft, on the sample, to the printer queue;
- `GET /api/stock/labels/templates/{kind}/{format}/sample.png` (view) — what the kind prints now, on its sample.
Every print and preview draws the template of its kind in the settings' current format (labels_application.py)."""

from __future__ import annotations

import base64
from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from fastapi import APIRouter, Depends, HTTPException, Query, Response, Security
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError

from app.shared.clock import shop_now
from app.shared.events import AuditEvent
from app.shared.http_auth import (
    TOKEN_SCOPE_PREFIX, Principal, authenticated_principal, require_section, section_allowed, warehouse_edit_principal,
    warehouse_view_principal,
)

from .api import warehouse_uow_factory
from .application import UnitOfWork
from .label_jobs import JobFinished, LabelJobRow, agent_status, claim, claim_marking, report, report_marking, report_print_state
from .printer_commands import CommandFinished, claim_command, marking_printers, report_command
from .scan_jobs import AgentMachineRefused, AgentTokenRow, agent_machine
from .label_templates import FormMetadata, StaleTemplate
from .labels.defaults import GRN_DESIGN_REVISIONS
from .labels.settings import CODE_TYPE_LABELS, PrintSettings
from .labels.template import FORMATS, TEMPLATE_KINDS, lot_content
from .labels_application import (
    COPIES_MAX,
    SAMPLE,
    LOT_LABEL_REQUESTED,
    find_lot,
    label_request_served,
    label_settings,
    lot_label_data,
    lot_label_prints_of,
    lot_print_history,
    preview_png,
    preview_template_png,
    print_label,
    reset_label_template,
    save_label_settings,
    save_label_template,
    templates_view,
    SAMPLE_SOURCES,
    sample_label,
    sample_print_journal,
    samples_view,
    thumbnail_png,
    _sized,
)
from .labels.template import parse_template

AGENT_SCOPE = "labels:print"
AGENT_ONLY = "Очередь печати забирает только агент печати склада (токен API «labels:print»)."
router = APIRouter(prefix="/api/stock", tags=["warehouse"])

# Этикетка партии — бумага, а не движение склада (24.12.2026): печатает и тот, кто набирает в «Комплектации». Повторная
# печать так же пишется в журнал.
lot_label_principal = require_section(("warehouse", "fulfillment"), "edit")
UowFactory = Annotated[Callable[[], UnitOfWork], Depends(warehouse_uow_factory)]


class PrintPayload(BaseModel):
    copies: int = Field(default=1, ge=1, le=COPIES_MAX)
    # the screen's retry key: a lost answer + a retry with the same key never prints twice
    idempotency_key: UUID | None = None
    repeat: bool = False  # «Ещё раз…»: the storekeeper prints the lot's labels once more (journaled as a reprint)
    # the screen that asked (the lot's history says where a print came from)
    source: Literal["delivery", "lot_card", "printer", "receipt"] | None = None


def lot_label_request_id(key: UUID) -> UUID:
    """The journal record of one lot label request with a retry key (its id is the key's: one record, one job)."""
    return uuid5(NAMESPACE_URL, f"warehouse-lot-label:{key}")


class ClaimPayload(BaseModel):
    printer: str = Field(default="", max_length=255)
    host: str = Field(default="", max_length=255)
    machine_id: str = Field(default="", max_length=80)
    capabilities: list[Literal["tspl", "gdi_png"]] | None = Field(default=None, max_length=2)


class ResultPayload(BaseModel):
    ok: bool | None = None
    error: str = ""
    machine_id: str = Field(default="", max_length=80)
    attempt: str | None = Field(default=None, max_length=36)
    outcome: Literal["spooled", "failed", "unknown"] | None = None
    message: str = Field(default="", max_length=2000)
    spool_job_id: str | int | None = None
    tracked: bool = False
    # Agent 2.11.0+: the label failed its peel-off check — the rest of its batch waits for the operator.
    halt: bool = False


class PrintStatePayload(BaseModel):
    machine_id: str = Field(default="", max_length=80)
    attempt: str = Field(max_length=36)
    state: Literal["printed", "error", "cancelled"]
    message: str = Field(default="", max_length=2000)


def agent_principal(
    principal: Annotated[Principal, Security(authenticated_principal, scopes=[TOKEN_SCOPE_PREFIX + AGENT_SCOPE])],
) -> Principal:
    """The print agent only: an API token with `labels:print` (a token without it is refused by the security scope),
    never a person's session — whatever its rights, a browser must not take jobs off the queue."""
    if not principal.service:
        raise HTTPException(status_code=403, detail=AGENT_ONLY)
    return principal


agent_principal.token_scopes = frozenset({AGENT_SCOPE})  # type: ignore[attr-defined]  (the token contract test reads it)


def _png(content: bytes) -> Response:
    # The preview changes with the settings and the balance: never served from a cache.
    return Response(content=content, media_type="image/png", headers={"Cache-Control": "no-store"})


def _rendered(operation):
    try:
        return operation()
    except KeyError as error:
        raise HTTPException(status_code=404, detail=error.args[0]) from error
    except ValueError as error:  # the code does not fit the label size
        raise HTTPException(status_code=422, detail=str(error)) from error


def _settings_dict(settings: PrintSettings) -> dict:
    return settings.model_dump()


@router.get("/labels/settings")
def get_settings(_principal: Annotated[Principal, Depends(warehouse_view_principal)], uow_factory: UowFactory) -> dict:
    # `print_dir` stays for the current screen: the jobs live in the print queue now, not in a folder.
    return {"settings": _settings_dict(label_settings(uow_factory())), "code_types": CODE_TYPE_LABELS,
            "print_dir": "очередь печати ERP", "copies_max": COPIES_MAX}


@router.put("/labels/settings")
def put_settings(
    payload: PrintSettings,
    principal: Annotated[Principal, Depends(warehouse_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: UowFactory,
) -> dict:
    try:
        saved = save_label_settings(uow_factory(), payload, principal.actor, now)
    except IntegrityError as error:
        raise HTTPException(status_code=422, detail="Настройки печати вне допустимых границ") from error
    return {"settings": _settings_dict(saved)}


@router.get("/labels/printers")
def printers(_principal: Annotated[Principal, Depends(warehouse_view_principal)], uow_factory: UowFactory) -> dict:
    """The printer the agent of the warehouse PC reported; `on_windows` — that agent has called (it runs on Windows)."""
    agent = agent_status(uow_factory())
    return {"printers": [agent["printer"]] if agent["printer"] else [], "on_windows": agent["last_seen"] is not None}


@router.get("/labels/sample.png")
def sample_png(_principal: Annotated[Principal, Depends(warehouse_view_principal)], uow_factory: UowFactory) -> Response:
    return _png(_rendered(lambda: preview_png(uow_factory(), lot_content(SAMPLE), label_settings(uow_factory()))))


@router.post("/labels/test")
def test_print(
    principal: Annotated[Principal, Depends(warehouse_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: UowFactory,
) -> dict:
    return _rendered(lambda: print_label(
        uow_factory(), lot_content(SAMPLE), label_settings(uow_factory()), 1, now, kind="sample", lot_id=None,
        created_by=principal.actor.name,
    )).as_dict()


@router.get("/labels/lot")
def lot_by_key(
    _principal: Annotated[Principal, Depends(warehouse_view_principal)],
    uow_factory: UowFactory,
    grn: Annotated[str, Query(min_length=1, max_length=32)],
    warehouse: Annotated[str, Query(max_length=8)] = "ЦАР",
    package: Annotated[str, Query(max_length=32)] = "",
) -> dict:
    """ГРН + ПАКЕТ → the lot, for «Печать этикеток» right after receiving. 404 while the lot is not on stock yet."""
    return {"lot_id": str(_rendered(lambda: find_lot(uow_factory(), warehouse, grn, package)))}


@router.get("/batches/{lot_id}/label.png")
def lot_label_png(
    lot_id: UUID,
    _principal: Annotated[Principal, Depends(warehouse_view_principal)],
    uow_factory: UowFactory,
) -> Response:
    return _png(_rendered(lambda: preview_png(
        uow_factory(), lot_content(lot_label_data(uow_factory(), lot_id)), label_settings(uow_factory()))))


@router.get("/batches/{lot_id}/label/prints")
def lot_label_print_count(
    lot_id: UUID,
    _principal: Annotated[Principal, Depends(warehouse_view_principal)],
    uow_factory: UowFactory,
) -> dict:
    """`{prints}` — how many label print jobs the lot has: the screens ask «Ещё раз…» when it is above zero."""
    return {"prints": lot_label_prints_of(uow_factory(), lot_id)}


@router.get("/batches/{lot_id}/label/history")
def lot_label_history(
    lot_id: UUID,
    _principal: Annotated[Principal, Depends(warehouse_view_principal)],
    uow_factory: UowFactory,
) -> dict:
    """`{rows}` — the lot's print jobs without a journal record, as history rows (the lot window merges them into its
    history). One lot, read only when its history is opened."""
    return {"rows": lot_print_history(uow_factory(), lot_id)}


@router.post("/batches/{lot_id}/label")
def print_lot_label(
    lot_id: UUID,
    principal: Annotated[Principal, Depends(lot_label_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: UowFactory,
    payload: PrintPayload | None = None,
) -> dict:
    """`{copies, idempotency_key?, repeat?}` → `{status: queued, reason, file, copies, job_id}`: the job waits for the
    agent of the warehouse PC. A repeat with the same `idempotency_key` (its answer was lost) gets the same job, never a
    second one. Every print is journaled («Этикетки напечатаны: 8 шт»); `repeat` («Ещё раз…») or an earlier print job of
    the lot (from any screen) makes it a reprint with its ordinal («Этикетки напечатаны повторно: 8 шт · 2-й раз»)."""
    payload = payload or PrintPayload()
    copies, key = payload.copies, payload.idempotency_key
    replay = lot_label_request_id(key) if key is not None else None

    def journal(job_id: UUID, earlier: int) -> AuditEvent:
        # `earlier` — the lot's print jobs before this one, counted in the job's transaction (any screen's prints)
        repeat = payload.repeat or earlier > 0
        return AuditEvent(id=replay or uuid4(), aggregate_id=lot_id, event_type=LOT_LABEL_REQUESTED,
                          actor=principal.actor, occurred_at=now,
                          details={"lot_id": str(lot_id), "copies": copies, "job_id": str(job_id),
                                   **({"idempotency_key": str(key)} if key is not None else {}),
                                   "repeat": repeat, "ordinal": max(earlier + 1, 2) if repeat else 1,
                                   "by": principal.actor.name, "source": payload.source or ""})

    def run() -> dict:
        return _rendered(lambda: print_label(
            uow_factory(), lot_content(lot_label_data(uow_factory(), lot_id)), label_settings(uow_factory()), copies,
            now, kind="lot", lot_id=lot_id, created_by=principal.actor.name,
            journal=journal, replay=replay,
        )).as_dict()

    try:
        return run()
    except HTTPException:
        raise
    except Exception:
        # Two requests with one key at the same moment: the loser's journal record collides with the winner's (an
        # IntegrityError, or whatever the unit of work wraps it in) — answer the winner's job, never a 500.
        if replay is None or not label_request_served(uow_factory(), replay):
            raise
        return run()


# --- The label designer's templates (owner 23.10.2026) ------------------------------------------------------------


class TemplatePayload(BaseModel):
    template: Any = None  # checked by `parse_template`, so the 422 speaks Russian
    version: int | None = None
    form: FormMetadata | None = None


class PreviewPayload(BaseModel):
    template: Any = None
    sample: str | None = Field(default=None, max_length=64)  # an id of the samples list; null — the built-in sample
    form: FormMetadata | None = None


class TestPayload(BaseModel):
    copies: int = Field(default=1, ge=1, le=COPIES_MAX)
    template: Any = None  # the designer's unsaved draft; null — the saved (or built-in) template
    sample: str | None = Field(default=None, max_length=64)


def _kind_format(kind: str, label_format: str | None = None, category: str = "") -> None:
    if kind not in TEMPLATE_KINDS:
        raise HTTPException(status_code=404, detail=f"Нет такого вида этикетки: «{kind}» (есть «lot», «intake»)")
    if label_format is not None and label_format not in FORMATS:
        raise HTTPException(status_code=404, detail=f"Нет такого формата этикетки: «{label_format}» (есть {', '.join(FORMATS)})")
    if category and (category not in GRN_DESIGN_REVISIONS or kind == "instrument"):
        raise HTTPException(status_code=422, detail="Неизвестная категория или вид этикетки ГРН")


def _designer_settings(factory, kind, category, printer_name):
    printer_name = printer_name.strip()
    settings = label_settings(factory(), kind)
    if printer_name and not category:
        raise HTTPException(status_code=422, detail="Для настройки принтера выберите категорию ГРН")
    if printer_name:
        settings = settings.model_copy(update={"printer_name": printer_name})
    return settings


@router.get("/labels/grn-templates")
def grn_templates(
    _principal: Annotated[Principal, Depends(warehouse_view_principal)], uow_factory: UowFactory,
    printer_name: Annotated[str, Query(max_length=200)] = "", kind: str = "lot",
) -> dict:
    _kind_format(kind, category="PPM")
    settings = _designer_settings(uow_factory, kind, "PPM", printer_name)
    return _designed(lambda: {"printer_name": settings.printer_name, "categories": [
        templates_view(uow_factory(), kind, settings, category) for category in GRN_DESIGN_REVISIONS]})


SAMPLE_RIGHTS = "Примеры этого вида этикетки открыты только тем, кому открыт их раздел"


def _may_sample(principal: Principal, kind: str, what: str) -> bool:
    """A real sample shows another module's data: its own rights too (SampleSource.read / test_print)."""
    source = SAMPLE_SOURCES.get(kind)
    if source is None:
        return True
    sections, minimum = source.read if what == "read" else source.test_print
    return not principal.service and section_allowed(principal, sections, minimum)


def _sample_rights(principal: Principal, kind: str, what: str) -> None:
    if not _may_sample(principal, kind, what):
        raise HTTPException(status_code=403, detail=SAMPLE_RIGHTS)


def _designed(operation):
    try:
        return operation()
    except KeyError as error:
        raise HTTPException(status_code=404, detail=error.args[0]) from error
    except StaleTemplate as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except ValueError as error:  # TemplateError, or a code does not fit its element
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.get("/labels/templates/{kind}")
def get_templates(
    kind: str, _principal: Annotated[Principal, Depends(warehouse_view_principal)], uow_factory: UowFactory,
    category: str = "", printer_name: Annotated[str, Query(max_length=200)] = "",
) -> dict:
    """`{kind, kind_label, fields: [{key, label}], formats: {"58x30"|"58x40"|"100x50": {template, is_default, version,
    width_mm, height_mm, updated_at, updated_by}}, current_format, code_type}`."""
    _kind_format(kind, category=category)
    return _designed(lambda: templates_view(uow_factory(), kind,
        _designer_settings(uow_factory, kind, category, printer_name), category))


@router.get("/labels/templates/{kind}/samples")
def template_samples(
    kind: str, principal: Annotated[Principal, Depends(warehouse_view_principal)], uow_factory: UowFactory,
    category: str = "",
) -> dict:
    """Declared before `/{label_format}`: «samples» is not a format."""
    _kind_format(kind, category=category)
    _sample_rights(principal, kind, "read")
    # `test_print` — this user may test-print a real sample (the warehouse's edit and the source's own rights): the
    # designer starts on the built-in sample otherwise, not on one whose print answers 403.
    may_print = section_allowed(principal, ("warehouse",), "edit") and _may_sample(principal, kind, "test_print")
    return _designed(lambda: samples_view(uow_factory, kind, category) | {"test_print": may_print})


@router.get("/labels/templates/{kind}/{label_format}/sample.png")
def template_thumbnail(
    kind: str, label_format: str, _principal: Annotated[Principal, Depends(warehouse_view_principal)],
    uow_factory: UowFactory, category: str = "", printer_name: Annotated[str, Query(max_length=200)] = "",
) -> Response:
    _kind_format(kind, label_format, category)
    settings = _sized(_designer_settings(uow_factory, kind, category, printer_name), label_format)
    return _png(_designed(lambda: thumbnail_png(uow_factory(), kind, settings, category)))


@router.put("/labels/templates/{kind}/{label_format}")
def put_template(
    kind: str,
    label_format: str,
    payload: TemplatePayload,
    principal: Annotated[Principal, Depends(warehouse_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: UowFactory,
    category: str = "", printer_name: Annotated[str, Query(max_length=200)] = "",
) -> dict:
    """`{template, version}` (the version loaded, null — over the built-in one) → the saved `{template, is_default:
    false, version, …}`; 409 — saved or reset by someone since; 422 — not a valid template (Russian)."""
    _kind_format(kind, label_format, category)
    return _designed(lambda: save_label_template(
        uow_factory(), kind, label_format, payload.template, payload.version,
        _designer_settings(uow_factory, kind, category, printer_name), principal.actor, now,
        category=category, form=payload.form,
    ))


@router.get("/labels/templates/{kind}/{label_format}")
def get_template(
    kind: str, label_format: str, _principal: Annotated[Principal, Depends(warehouse_view_principal)],
    uow_factory: UowFactory, category: str = "", printer_name: Annotated[str, Query(max_length=200)] = "",
) -> dict:
    _kind_format(kind, label_format, category)
    return _designed(lambda: templates_view(uow_factory(), kind,
        _designer_settings(uow_factory, kind, category, printer_name), category)["formats"][label_format])


@router.delete("/labels/templates/{kind}/{label_format}")
def delete_template(
    kind: str,
    label_format: str,
    principal: Annotated[Principal, Depends(warehouse_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: UowFactory,
    category: str = "", printer_name: Annotated[str, Query(max_length=200)] = "", version: int | None = None,
) -> dict:
    """Back to the built-in template → `{template, is_default: true, version: null, …}`."""
    _kind_format(kind, label_format, category)
    return _designed(lambda: reset_label_template(uow_factory(), kind, label_format,
        _designer_settings(uow_factory, kind, category, printer_name), principal.actor, now,
        category=category, expected_version=version))


@router.post("/labels/templates/{kind}/{label_format}/preview")
def preview_template(
    kind: str,
    label_format: str,
    payload: PreviewPayload,
    principal: Annotated[Principal, Depends(warehouse_edit_principal)],
    uow_factory: UowFactory,
    category: str = "", printer_name: Annotated[str, Query(max_length=200)] = "",
) -> Response:
    """The unsaved template as image/png, dot for dot what would print (the format's size, the settings' dpi)."""
    _kind_format(kind, label_format, category)
    if payload.sample:
        _sample_rights(principal, kind, "read")
    return _png(_designed(lambda: preview_template_png(
        payload.template, kind, label_format, _designer_settings(uow_factory, kind, category, printer_name),
        sample_label(uow_factory, kind, category, payload.sample), category=category, form=payload.form)))


@router.post("/labels/templates/{kind}/{label_format}/test")
def test_template(
    kind: str, label_format: str, principal: Annotated[Principal, Depends(warehouse_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)], uow_factory: UowFactory,
    category: str = "", printer_name: Annotated[str, Query(max_length=200)] = "",
    payload: TestPayload | None = None,
) -> dict:
    """A test label of the template (or of the designer's unsaved draft) on the chosen sample; queued as «sample»."""
    _kind_format(kind, label_format, category)
    payload = payload or TestPayload()
    if payload.sample:
        _sample_rights(principal, kind, "test_print")
    settings = _sized(_designer_settings(uow_factory, kind, category, printer_name), label_format)

    def queued():
        draft = parse_template(payload.template, kind, label_format) if payload.template is not None else None
        content = sample_label(uow_factory, kind, category, payload.sample)
        return print_label(uow_factory(), content, settings, payload.copies, now, kind="sample", lot_id=None,
                           created_by=principal.actor.name, draft=draft,
                           journal=sample_print_journal(kind, payload.sample, content, principal.actor, now))
    return _designed(queued).as_dict()


@router.post("/labels/agent/claim")
@router.post("/labels/jobs/claim")
def agent_claim(
    payload: ClaimPayload,
    _agent: Annotated[Principal, Depends(agent_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: UowFactory,
) -> dict:
    if payload.capabilities is not None or payload.machine_id:
        try:
            machine = agent_machine(uow_factory(), _agent.actor.id, payload.machine_id)
        except AgentMachineRefused as error:
            raise HTTPException(403, str(error)) from error
        capabilities = payload.capabilities if payload.capabilities is not None else ["tspl"]
        # Agent 2.11.0+: the peel-off setting of its marking queues and a pending printer command ride on every claim
        # reply (an older agent ignores both). A command goes first: no job is handed out with it.
        with uow_factory() as uow:
            extra = {"marking_printers": marking_printers(uow.session, machine)}
        command = claim_command(uow_factory(), machine_id=machine, token_id=_agent.actor.id, now=now)
        if command:
            return {"job": None, "command": command, **extra}
        if "gdi_png" in capabilities:
            marking = claim_marking(uow_factory(), machine_id=machine, token_id=_agent.actor.id, now=now)
            if marking:
                return {"job": marking, **extra}
        if "tspl" not in capabilities:
            return {"job": None, **extra}
        from .devices import printer_online
        with uow_factory() as uow:
            if not printer_online(uow.session, machine, payload.printer, now, "tspl"):
                return {"job": None, **extra}
    else:
        extra = {}
    job = claim(uow_factory(), printer=payload.printer, host=payload.host, now=now, token_id=_agent.actor.id)
    if job is None:
        return {"job": None, **extra}
    return {"job": {"id": str(job.id), "copies": job.copies, "tspl_b64": base64.b64encode(job.tspl).decode("ascii")}, **extra}


class CommandResultPayload(BaseModel):
    machine_id: str = Field(default="", max_length=80)
    attempt: str = Field(min_length=1, max_length=36)
    outcome: Literal["done", "failed"]
    message: str = Field(default="", max_length=2000)
    removed_jobs: int = Field(default=0, ge=0, le=100000)
    buffer_cleared: bool = False


@router.post("/labels/printer-commands/{command_id}/result")
def agent_command_result(
    command_id: UUID,
    payload: CommandResultPayload,
    _agent: Annotated[Principal, Depends(agent_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: UowFactory,
) -> dict:
    """The agent's result of «Очистить принтер»: Windows jobs removed, the Godex buffer cleared (~S,BUFCLR)."""
    try:
        with uow_factory() as uow:
            token = uow.session.get(AgentTokenRow, _agent.actor.id)
            bound_machine = token.machine_id if token else ""
        machine = agent_machine(uow_factory(), _agent.actor.id, payload.machine_id or bound_machine)
        status = report_command(uow_factory(), command_id, machine_id=machine, token_id=_agent.actor.id,
            attempt=payload.attempt, outcome=payload.outcome, message=payload.message,
            result={"removed_jobs": payload.removed_jobs, "buffer_cleared": payload.buffer_cleared}, now=now, actor=_agent.actor)
    except KeyError as error:
        raise HTTPException(status_code=404, detail=error.args[0]) from error
    except CommandFinished as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except (AgentMachineRefused, PermissionError) as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    return {"ok": True, "status": status}


@router.post("/labels/agent/jobs/{job_id}/result")
@router.post("/labels/jobs/{job_id}/result")
def agent_result(
    job_id: UUID,
    payload: ResultPayload,
    _agent: Annotated[Principal, Depends(agent_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: UowFactory,
) -> dict:
    try:
        with uow_factory() as uow:
            row = uow.session.get(LabelJobRow, job_id)
            marking = row is not None and row.format == "gdi_png"
            token = uow.session.get(AgentTokenRow, _agent.actor.id)
            bound_machine = token.machine_id if token else ""
        if marking or payload.outcome is not None or payload.attempt is not None:
            if payload.outcome is None or not payload.attempt:
                raise HTTPException(422, "Нужны результат и номер попытки печати")
            machine = agent_machine(uow_factory(), _agent.actor.id, payload.machine_id or bound_machine)
            status = report_marking(uow_factory(), job_id, machine_id=machine, token_id=_agent.actor.id,
                attempt=payload.attempt, outcome=payload.outcome, message=payload.message,
                spool_job_id=payload.spool_job_id, now=now, tracked=payload.tracked, halt=payload.halt)
            # `status` tells the agent whether an `unknown` job was resolved by the operator (spooled/failed).
            return {"ok": True, "status": status}
        else:
            if payload.ok is None:
                raise HTTPException(422, "Нужен результат печати")
            report(uow_factory(), job_id, ok=payload.ok, error=payload.error, now=now, token_id=_agent.actor.id)
    except KeyError as error:
        raise HTTPException(status_code=404, detail=error.args[0]) from error
    except JobFinished as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except (AgentMachineRefused, PermissionError) as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    return {"ok": True}


@router.post("/labels/jobs/{job_id}/print-state")
def agent_print_state(
    job_id: UUID,
    payload: PrintStatePayload,
    _agent: Annotated[Principal, Depends(agent_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: UowFactory,
) -> dict:
    """How a spooled marking job ended in the Windows queue (the agent watches it): printed / error / cancelled."""
    try:
        with uow_factory() as uow:
            token = uow.session.get(AgentTokenRow, _agent.actor.id)
            bound_machine = token.machine_id if token else ""
        machine = agent_machine(uow_factory(), _agent.actor.id, payload.machine_id or bound_machine)
        state = report_print_state(uow_factory(), job_id, machine_id=machine, token_id=_agent.actor.id,
            attempt=payload.attempt, state=payload.state, message=payload.message, now=now)
    except KeyError as error:
        raise HTTPException(status_code=404, detail=error.args[0]) from error
    except JobFinished as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    except (AgentMachineRefused, PermissionError) as error:
        raise HTTPException(status_code=403, detail=str(error)) from error
    return {"ok": True, "print_state": state}


@router.get("/labels/agent/status")
def agent_queue_status(_principal: Annotated[Principal, Depends(warehouse_view_principal)], uow_factory: UowFactory,
                       now: Annotated[datetime, Depends(shop_now)]) -> dict:
    """`{last_seen, host, printer, queue, last_error, last_job: {status, finished_at, error} | null}` and, when the key of
    that PC is refused, `key_problem` — why (`pc_key_problem`)."""
    from app.workflows.scan_agent_install import pc_key_problem

    status = agent_status(uow_factory())
    problem = pc_key_problem(uow_factory, status["host"], now)
    return {**status, "key_problem": problem} if problem else status
