"""Compose the instrument registry and warehouse label queue in one transaction."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, select

from app.modules.production.api import production_uow_factory
from app.modules.production.infrastructure import (
    ProductionInstrumentRow, SqlAlchemyInstrumentFileRepository, SqlAlchemyInstrumentRepository,
)
from app.modules.production.instrument_serials import article_of
from app.modules.production.instrument_characterization import (
    STEP_TOLERANCE_GHZ, Application, application, characterization, connector_line, impedance_warning, number,
)
from app.modules.production.instrument_concession_infrastructure import concession_for
from app.modules.production.instrument_norms import (item_spec, loss_uncertainty_for, norm_for, resolve_vna,
                                                     uncertainty_for)
from app.modules.production.instrument_passport import passport_pdf
from app.modules.production.instrument_passport_sheet import calibration_check_id, vna_controlled, verification_state
from app.modules.production.instrument_validity import due_day
from app.modules.production.mating_infrastructure import MatingRepository, instrument_control
from app.modules.production.rf_infrastructure import RfRepository
from app.modules.production.rf_interfaces import ROLE_LABELS, RfDetails, is_adapter_name
from app.modules.production.traceability import InstrumentKind
from app.modules.production.vna_check_infrastructure import VnaCheckRepository
from app.modules.production.vna_bench import verdict_of
from app.modules.warehouse.infrastructure import SqlAlchemyLabelSettings
from app.modules.warehouse.label_jobs import (
    LabelAgentRow, add_job, drop_waiting, open_instrument_jobs, renew_waiting, retire_printing,
)
from app.modules.warehouse.labels.layout import label_png
from app.modules.warehouse.labels.template import instrument_content
from app.modules.warehouse.labels_application import (
    SAMPLES_RECENT, SampleSource, effective_label_settings, layout_in, register_sample_source, tspl_job,
)
from app.shared.clock import SHOP_TZ, shop_now, shop_today
from app.shared.events import AuditEvent
from app.shared.http_auth import Principal, production_overview_principal, production_quality_principal
from app.shared.persistence import AuditEventRow, SqlAlchemyAuditRepository
from app.shared.public_url import instrument_card_url, passport_qr_warning, public_passport_url

router = APIRouter(prefix="/api/production/instruments", tags=["production"])
UowFactory = Annotated[Callable, Depends(production_uow_factory)]
MAX_LABELS = 200
AGENT_TIMEOUT = timedelta(minutes=2)
OFFLINE = "Принтер склада не на связи"
PRINTING = "Этикетка уже печатается — подождите минуту"
LABEL_EVENT = "production.instrument_label_queued"


class InstrumentPrintPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    copies: int = Field(default=1, ge=1, le=5, strict=True)


class InstrumentLabelsPayload(InstrumentPrintPayload):
    ids: list[UUID] = Field(min_length=1, max_length=MAX_LABELS)

    @model_validator(mode="after")
    def bounded(self):
        if len(set(self.ids)) != len(self.ids):
            raise ValueError("В списке повторяются приборы")
        if len(self.ids) * self.copies > MAX_LABELS:
            raise ValueError(f"За один раз — не более {MAX_LABELS} этикеток")
        return self


def _aware(moment: datetime) -> datetime:
    # SQLite preserves shop wall time without the zone, like the existing label queue.
    return moment.replace(tzinfo=SHOP_TZ) if moment.tzinfo is None else moment


def label_agent_in(session, now: datetime) -> dict:
    """`now` is the START of the caller's request, the heartbeat is the agent's latest poll (every ~3 s): while a long
    request (a bench sweep judged and written to the card) works, a poll lands after its `now`. That is the liveliest
    printer, not one off line (22.12.2026) — so the distance counts in both directions."""
    agent = session.get(LabelAgentRow, 1)
    age = _aware(now) - _aware(agent.last_seen) if agent else None
    return {
        "online": bool(agent and agent.printer.strip() and age is not None and abs(age) <= AGENT_TIMEOUT),
        "last_seen": agent.last_seen.isoformat() if agent else None,
        "host": agent.host if agent else "",
        "printer": agent.printer if agent else "",
        "qr_link_enabled": not bool(passport_qr_warning()),
        "qr_warning": passport_qr_warning(),
    }


def current_measurement(session, instrument_id):
    """(file id, measurement) of the card's newest named `.s2p`; (None, None) without one."""
    for _, file_id in RfRepository(session).latest_characterization_file_ids([instrument_id]):
        file = SqlAlchemyInstrumentFileRepository(session).get(instrument_id, file_id)
        # A corrupt/replaced latest measurement must not silently revive an older measurement.
        return file_id, (characterization(file) if file else None)
    return None, None


def _characterization(session, instrument_id):
    return current_measurement(session, instrument_id)[1]


def unrecorded_bench_result(session, instrument_id):
    """The newest judged bench measurement of an СИ whose files never reached its card («Записать в карточку» not
    pressed): (day, «Применять до 3 ГГц» as judged). The label must not read «Не измерен» after a measurement."""
    from app.modules.production.vna_session_infrastructure import VnaBenchItemRow
    from sqlalchemy import select
    item = session.scalar(select(VnaBenchItemRow).where(
        VnaBenchItemRow.instrument_id == instrument_id, VnaBenchItemRow.kind == "instrument",
        VnaBenchItemRow.target == "dut", VnaBenchItemRow.verdict.is_not(None),
    ).order_by(VnaBenchItemRow.created_at.desc()).limit(1))
    if item is None or not (item.result or {}).get("range_line"):
        return None
    return _aware(item.created_at).astimezone(SHOP_TZ).date(), item.result["range_line"]


def same_day_repeats(session, instrument_id, measured) -> tuple:
    """The other named connections of the same control: earlier uploads measured the same day (rotated 120°)."""
    if session is None or measured is None:
        return ()
    files, repeats = SqlAlchemyInstrumentFileRepository(session), []
    for file_id in RfRepository(session).characterization_history_file_ids(instrument_id):
        file = files.get(instrument_id, file_id)
        previous = characterization(file) if file else None
        if previous is not None and previous.measured_on == measured.measured_on:
            repeats.append(previous)
    return tuple(repeats)


def type_line(name: str) -> str:
    """The kind of item from its name: the leading Russian words before the first Latin/digit word
    («Переход коаксиальный ADP1A-…» → «Переход коаксиальный»)."""
    words = []
    for word in name.split():
        if any("a" <= ch.lower() <= "z" or ch.isdigit() for ch in word):
            break
        words.append(word)
    return " ".join(words).strip(" ,–—-")


def _limit(value: float | None) -> str:
    return f"{value:.2f}".replace(".", ",") if value is not None else ">2"


def band_cells(steps) -> tuple[tuple[str, str, str], ...]:
    """The label grid's cells per band: (up to, GHz; VSWR ≤; loss ≤, dB) — the round limits the passport quotes."""
    return tuple((number(step.stop_ghz), _limit(step.vswr_round), _limit(step.loss_round)) for step in steps.bands)


def kind_line(name: str, rf: RfDetails) -> str:
    """The label's kind: an adapter reads «Переход коаксиальный» (ГОСТ term, owner 18.11) whatever its old name says."""
    return ROLE_LABELS["adapter"] if rf.role == "adapter" or is_adapter_name(name) else type_line(name)


def _application(item, rf: RfDetails, measured, repeats=(), concession=None):
    """«Применять до X ГГц»: the same norm and VNA uncertainty as the passport (no shop-wide VSWR threshold);
    an owner's concession on this measurement moves the range to its fmax."""
    model, _ = resolve_vna((*measured.comments, measured.file_name))
    judged = application(measured, tuple(port.series for port in rf.interfaces),
                         norm_for(item.name, item.doc_designation or "", rf),
                         uncertainty=uncertainty_for(model, measured), loss_uncertainty=loss_uncertainty_for(model), repeats=repeats)
    return replace(judged, concession=concession) if concession is not None else judged


def label_verdict(steps: Application | None) -> str:
    """The label's verdict on the current measurement (owner 04.12.2026): «Годен»; «Годен до 6 ГГц» when the range it
    may be used in stops below the measured band; «Не годен»; «Не оценивается» without a norm; «Не измерен»."""
    if steps is None:
        return "Не измерен"
    if steps.concession is not None:
        return f"Допущен до {number(steps.concession.fmax_ghz)} ГГц"
    code = verdict_of(steps)
    if code == "not_judged":
        return "Не оценивается"
    limit, top = steps.limit_ghz, (steps.steps[-1].stop_ghz if steps.steps else None)
    if limit and top is not None and limit < top - STEP_TOLERANCE_GHZ:
        return f"Годен до {number(limit)} ГГц"
    if code == "pass" and limit:
        return "Годен"
    return "На границе допуска" if code == "border" else "Не годен"


def _content(item, session=None, today=None):
    rf = RfRepository(session).get(item.id) if session is not None else RfDetails()
    file_id, measured = current_measurement(session, item.id) if session is not None else (None, None)
    control = instrument_control(session, item.id, today or shop_now().date(), measured) if measured else None
    concession = concession_for(session, item.id, file_id) if measured else None
    steps = (_application(item, rf, measured, same_day_repeats(session, item.id, measured), concession)
             if measured else None)
    bench = unrecorded_bench_result(session, item.id) if session is not None and measured is None else None
    if measured is None and bench is None and not vna_controlled(item, rf):
        # Не контролируется на ВАЦ (анализатор, штангенциркуль, мультиметр): «НЕ ИЗМЕРЕН» неправда — этикетка пишет
        # состояние записи (поверка / аттестация), строк КСВН нет (QUALITY-10).
        state = verification_state(item, today or shop_today())
        return instrument_content(
            item.inventory_number, item.name, item.serial_number,
            due_day(item.verification_due) if item.verification_due else None,
            model=item.doc_designation, accessory=item.kind is InstrumentKind.ACCESSORY, in_house_serial=False,
            manufacturer=item.manufacturer, connector_line=item.name, parameters_line=state, range_line=state,
            type_line=type_line(item.name) or item.instrument_type, model_line=item.doc_designation or article_of(item) or "",
            card_url=public_passport_url(item.id), verdict_line=state)
    # The passport's spec: the card's own mating resource, else the maker's/MIL sheet's; the count waits for PR #913.
    spec = item_spec(item.name, item.doc_designation or "", rf)
    return instrument_content(
        item.inventory_number, item.name, item.serial_number,
        due_day(item.verification_due) if item.verification_due else None,
        model=item.doc_designation, accessory=item.kind is InstrumentKind.ACCESSORY,
        in_house_serial=False,  # owner 18.11: every serial reads «Зав. №» (vendor or «article.N»)
        manufacturer=item.manufacturer,
        connector_line=connector_line(item.name, item.serial_number, rf),
        parameters_line=steps.limit_line if steps else "Не измерен",
        loss_line=steps.values_line if steps else "",
        range_line=steps.range_line if steps else bench[1] if bench else "Не измерен",
        table=steps.table_lines() if steps else ("", "", ""),
        table_long=steps.table_lines(long=True) if steps else ("", "", ""),
        bands=band_cells(steps) if steps else (),
        type_line=kind_line(item.name, rf), model_line=item.doc_designation or article_of(item) or "",
        measured_on=measured.measured_on if measured else bench[0] if bench else None,
        next_control=control.due_on if control else None, control_short=control.short if control else "",
        control_line=control.label_line if control else "",
        measurement_date=measured.measurement_date if measured else "",
        impedance_warning=impedance_warning(rf), card_url=public_passport_url(item.id),
        mating_resource=spec.mating_resource if spec else None, mating_count=None,
        temp_min_c=spec.temp_min_c if spec else None, temp_max_c=spec.temp_max_c if spec else None,
        concession_line=concession.label_line if concession else "",
        # A bench result not yet on the card keeps its range on the dates line, without a verdict of its own.
        verdict_line=label_verdict(steps) if steps is not None or not bench else "",
        control_overdue=bool(control and control.overdue),
    )


def _settings(session):
    return effective_label_settings(SqlAlchemyLabelSettings(session).load(), "instrument")


class LabelAgentOffline(Exception):
    """The warehouse label agent has not been seen within AGENT_TIMEOUT: nothing is queued."""


def enqueue_instrument_labels(sessions, ids: list[UUID], copies: int, actor, now: datetime) -> dict:
    # Validate before opening a transaction also for callers outside HTTP.
    InstrumentLabelsPayload(ids=ids, copies=copies)
    with sessions.begin() as session:
        try:
            return queue_instrument_labels_in(session, ids, copies, actor, now)
        except LabelAgentOffline as error:
            raise HTTPException(status_code=409, detail=str(error)) from error


class LabelPrinting(Exception):
    """The printer has this СИ's label in hand right now: a second press adds no second label."""


def _open_jobs(session, item_id, now: datetime):
    """`open_instrument_jobs` of every label ever queued for this СИ (its journal holds the job ids)."""
    details = session.scalars(select(AuditEventRow.details).where(
        AuditEventRow.aggregate_id == item_id, AuditEventRow.event_type == LABEL_EVENT))
    ids = {UUID(job) for entry in details for job in (entry or {}).get("job_ids") or []}
    return open_instrument_jobs(session, ids, now) if ids else ([], [])


def _lock_cards(session, ids: list[UUID]) -> None:
    """Prints of one СИ go one after another: the content is read under the lock, so the last to queue is the newest.
    One order for every batch; KEY SHARE of the files being added to a card does not conflict."""
    session.execute(select(ProductionInstrumentRow.id).where(ProductionInstrumentRow.id.in_(ids))
                    .order_by(ProductionInstrumentRow.id).with_for_update(key_share=True)).all()


def withdraw_instrument_labels_in(session, ids: list[UUID], now: datetime) -> None:
    """The labels of these СИ leave the queue: a newer measurement exists and its own label could not be made, so the
    old verdict must not come out of the printer later. One in the agent's hands is not handed out again."""
    _lock_cards(session, ids)
    for item_id in ids:
        waiting, printing = _open_jobs(session, item_id, now)
        drop_waiting(session, [job_id for job_id, _ in waiting], now)
        retire_printing(session, [job_id for job_id, _ in printing], now)


def _replace_waiting(session, item_id, tspl: bytes, copies: int, online: bool, press: bool, now: datetime):
    """(jobs that keep waiting, jobs deleted, how many to add). The queue never holds an outdated label of a СИ: other
    content waiting is deleted and `copies` new jobs take its place — a job's bytes never change, so a card's job is its
    own label. The same content with the printer off line: `copies` jobs wait anew, no more. On line — one more label."""
    waiting, printing = _open_jobs(session, item_id, now)
    if printing:
        if press:
            raise LabelPrinting(PRINTING)
        retire_printing(session, [job_id for job_id, stored in printing if stored != tspl], now)
    if any(stored != tspl for _, stored in waiting):
        return [], drop_waiting(session, [job_id for job_id, _ in waiting], now), copies
    if online or not waiting:
        return [], [], copies
    kept = [job_id for job_id, _ in waiting[:copies] if renew_waiting(session, job_id, now)]
    return kept, drop_waiting(session, [job_id for job_id, _ in waiting[copies:]], now), copies - len(kept)


def queue_instrument_labels_in(session, ids: list[UUID], copies: int, actor, now: datetime, today=None, *,
                               wait_for_printer: bool = False, press: bool = False) -> dict:
    """The labels of `ids` into the printer queue inside the caller's transaction (the bench prints a card's new label
    in the unit of work that wrote its files). LabelAgentOffline — the printer is not on line, nothing queued.
    `wait_for_printer` (the bench, like the passports in `document_print`): an off-line printer gets the job too
    (status «waiting»), refused only when no label agent has ever registered a printer. `press` — a person asks again:
    LabelPrinting while the agent holds this СИ's label."""
    payload = InstrumentLabelsPayload(ids=ids, copies=copies)
    agent = label_agent_in(session, now)
    online = agent["online"]
    if not online and not (wait_for_printer and agent["printer"].strip()):
        raise LabelAgentOffline(OFFLINE)
    _lock_cards(session, payload.ids)
    repository = SqlAlchemyInstrumentRepository(session)
    settings = _settings(session)
    jobs = []
    audit = SqlAlchemyAuditRepository(session)
    for item_id in payload.ids:
        item = repository.get(item_id)
        if item is None:
            raise KeyError("СИ не найдено")
        tspl = tspl_job(layout_in(session, _content(item, session, today), settings), settings, 1)
        kept, removed, missing = _replace_waiting(session, item.id, tspl, copies, online, press, now)
        item_jobs = kept + [add_job(session, tspl=tspl, copies=1, kind="instrument", lot_id=None,
                                    created_by=actor.name, now=now) for _ in range(missing)]
        jobs.extend(item_jobs)
        if not (missing or removed):
            continue   # the same label keeps waiting: nothing to journal
        audit.add(AuditEvent(
            id=uuid4(), aggregate_id=item.id, event_type=LABEL_EVENT,
            actor=actor, occurred_at=now,
            details={"inventory_number": item.inventory_number, "copies": copies,
                     "job_ids": [str(job) for job in item_jobs],
                     **({"removed_job_ids": [str(job) for job in removed]} if removed else {}),
                     "message": f"Этикетки {item.inventory_number}: {copies} — в очереди принтера"},
        ))
    return {"status": "queued" if online else "waiting", "job_ids": [str(job) for job in jobs], "copies": copies}


def _rendered(operation):
    try:
        return operation()
    except KeyError as error:
        raise HTTPException(status_code=404, detail=error.args[0]) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.get("/label-agent")
def instrument_label_agent(
    _principal: Annotated[Principal, Depends(production_quality_principal)],
    now: Annotated[datetime, Depends(shop_now)], uow_factory: UowFactory,
) -> dict:
    with uow_factory().session_factory() as session:
        return label_agent_in(session, now)


@router.post("/labels")
def print_instrument_labels(
    payload: InstrumentLabelsPayload, principal: Annotated[Principal, Depends(production_quality_principal)],
    now: Annotated[datetime, Depends(shop_now)], uow_factory: UowFactory,
) -> dict:
    return _rendered(lambda: enqueue_instrument_labels(
        uow_factory().session_factory, payload.ids, payload.copies, principal.actor, now))


@router.post("/{instrument_id}/label")
def print_instrument_label(
    instrument_id: UUID, payload: InstrumentPrintPayload,
    principal: Annotated[Principal, Depends(production_quality_principal)],
    now: Annotated[datetime, Depends(shop_now)], uow_factory: UowFactory,
) -> dict:
    return _rendered(lambda: enqueue_instrument_labels(
        uow_factory().session_factory, [instrument_id], payload.copies, principal.actor, now))


@router.get("/{instrument_id}/label.png")
def instrument_label_preview(
    instrument_id: UUID, _principal: Annotated[Principal, Depends(production_overview_principal)],
    uow_factory: UowFactory,
) -> Response:
    def preview():
        with uow_factory().session_factory() as session:
            item = SqlAlchemyInstrumentRepository(session).get(instrument_id)
            if item is None:
                raise KeyError("СИ не найдено")
            return label_png(layout_in(session, _content(item, session), _settings(session)))
    return Response(content=_rendered(preview), media_type="image/png", headers={"Cache-Control": "no-store"})


@router.get("/{instrument_id}/passport.pdf")
def instrument_passport(
    instrument_id: UUID, _principal: Annotated[Principal, Depends(production_overview_principal)],
    now: Annotated[datetime, Depends(shop_now)], uow_factory: UowFactory,
) -> Response:
    def build():
        with uow_factory().session_factory() as session:
            item = SqlAlchemyInstrumentRepository(session).get(instrument_id)
            if item is None:
                raise KeyError("СИ не найдено")
            file_id, measured = current_measurement(session, item.id)
            matings = MatingRepository(session)
            return passport_pdf(item, RfRepository(session).get(item.id), measured,
                                concession=concession_for(session, item.id, file_id) if measured else None,
                                generated=now, card_url=instrument_card_url(item.inventory_number),
                                registry=SqlAlchemyInstrumentRepository(session).list(),
                                repeats=same_day_repeats(session, item.id, measured),
                                matings_since=matings.matings_since(item.id, measured.measured_on) if measured else None,
                                # the label's own control: «на 100-м сочленении», the round counter value
                                control=instrument_control(session, item.id, now.date(), measured) if measured else None,
                                matings_now=matings.counter(item.id),
                                calibration_profile=VnaCheckRepository(session).calibration_profile(
                                    calibration_check_id(measured)))
    return Response(content=_rendered(build), media_type="application/pdf",
                    headers={"Cache-Control": "no-store", "Content-Disposition": 'inline; filename="instrument-passport.pdf"'})


# «Пример» of the label designer (04.12.2026 render): cards printed lately, then those that test the fit — the longest
# name, a card without measurements (an empty band grid), a verdict other than «Годен» (a word instead of the stamp).
VERDICT_SCAN = 20  # cards read for a «не годен» sample: bounded, every read is a measurement file


def _instrument_samples(uow_factory, category: str) -> list[dict]:
    if category:
        return []
    with uow_factory() as uow:
        session = uow.session
        repository = SqlAlchemyInstrumentRepository(session)

        def row(item, group: str, note: str = "", at=None) -> dict:
            return {"id": str(item.id), "number": item.inventory_number, "group": group, "note": note,
                    "at": at.isoformat() if at else None,
                    "text": " · ".join(part for part in (item.doc_designation or "", item.name) if part)}
        listing = []
        for item_id, at in session.execute(
                select(AuditEventRow.aggregate_id, func.max(AuditEventRow.occurred_at))
                .where(AuditEventRow.event_type == LABEL_EVENT)
                .group_by(AuditEventRow.aggregate_id).order_by(func.max(AuditEventRow.occurred_at).desc())
                .limit(SAMPLES_RECENT)).all():
            item = repository.get(item_id)
            if item is not None:
                listing.append(row(item, "recent", at=at))
        items = repository.list()
        if not items:
            return listing
        longest = max(items, key=lambda item: len(item.name))
        listing.append(row(longest, "check", f"самое длинное наименование ({len(longest.name)} зн.)"))
        measured = {item_id for item_id, _ in RfRepository(session).latest_characterization_file_ids([item.id for item in items])}
        bare = next((item for item in items if item.id not in measured), None)
        if bare is not None:
            listing.append(row(bare, "check", "без замеров — таблица полос пустая"))
        for item in [item for item in items if item.id in measured][:VERDICT_SCAN]:
            verdict = _content(item, session).value("verdict_line")
            if verdict and not verdict.startswith("Годен"):
                listing.append(row(item, "check", f"итог «{verdict}» — словом вместо печати"))
                break
        return listing


def _instrument_sample(uow_factory, sample: str):
    try:
        item_id = UUID(sample)
    except ValueError as error:
        raise KeyError("СИ не найдено") from error
    with uow_factory() as uow:
        item = SqlAlchemyInstrumentRepository(uow.session).get(item_id)
        if item is None:
            raise KeyError("СИ не найдено")
        return _content(item, uow.session)


# An СИ card is production data (preview: «Производство» view, as `instrument_label_preview`); its label with «ГОДЕН»
# is printed by ОТК only, as `print_instrument_label`, and the test print is journalled like a real one.
register_sample_source("instrument", SampleSource(
    listing=_instrument_samples, content=_instrument_sample, read=(("production",), "view"),
    test_print=(("quality",), "edit"), journal="production.instrument_label_test_printed"))
