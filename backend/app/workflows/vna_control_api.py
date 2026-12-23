"""«Контрольный переход» in the VNA's card (СТО ФРАК-002-2026, проект изм. 3, 14.1, 14.3, 14.4): which adapter checks this VNA
every week, and the curve it is compared with.

Both are decisions of a superadministrator, with a reason. The connections of a curve are measured at the bench by whoever works
there (`vna_bench_checks`): the curve waits here until it is approved, and only then is in force. What is decided is never
rewritten: the next appointment and the next curve close the one before (0270)."""

from collections.abc import Sequence
from datetime import datetime
import hashlib
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.modules.production.application import ConcurrentProductionUpdate
from app.modules.production.domain import ProductionValidationError
from app.modules.production.infrastructure import ProductionInstrumentFileRow, ProductionInstrumentRow
from app.modules.production.vna_check_api import offered
from app.modules.production.vna_check_infrastructure import BENCH_SOURCE, VnaCheckRepository, VnaCheckRow
from app.modules.production.vna_checks import control_standard, mean_curve
from app.modules.production.vna_control_infrastructure import (CHANGED, VnaControlRepository, VnaControlStandardRow,
                                                               VnaReferenceCurveRow)
from app.modules.production.vna_control_standard import decision_reason, Plane, shown, VNA_APP
from app.modules.production.vna_dsp import read_touchstone, resample, TwoPort, VnaDataError, write_touchstone
from app.modules.production.vna_session_infrastructure import (VnaBenchItemRow, VnaCommandRow, VnaSessionRepository,
                                                               VnaSessionRow)
from app.shared.clock import as_utc, shop_wall
from app.shared.events import AuditEvent
from app.shared.http_auth import Principal, production_overview_principal, require_superadministrator
from app.shared.identity import Actor
from . import vna_bench_checks as checks
from .vna_bench_api import _card, _card_file, _refusals, _runs, _session_row, _station, PREFIX, ReadFactory, Refusal
from .vna_measurement_api import Factory, Now, Person

router = APIRouter(tags=["production"])
APPOINTS, APPROVES = "Назначает суперадминистратор", "Утверждает суперадминистратор"
appointment_principal, approval_principal = require_superadministrator(APPOINTS), require_superadministrator(APPROVES)
Viewer = Annotated[Principal, Depends(production_overview_principal)]
CURVE_CHANGED = "Эталонную кривую уже заменили — обновите карточку"
NOT_WAITING = "Эта кривая уже не ждёт утверждения: её утвердили, сняли заново или назначили другой переход — обновите карточку"
FIRST_ROW_NOTE = "Третье подключение при снятии этой кривой"


class Seen(BaseModel):
    """The appointment the person had on the screen."""
    model_config = ConfigDict(extra="forbid")
    id: UUID
    version: int


class AppointmentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    adapter_id: UUID
    reason: str = Field(max_length=2000)   # how long it must be is said in words by `decision_reason`
    current: Seen | None


class ApprovalInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    series: UUID                           # the run of three connections on the screen
    reason: str = Field(max_length=2000)
    current: UUID | None                   # the curve it would replace


def _vna(uow, instrument_id: UUID) -> ProductionInstrumentRow:
    card = uow.session.get(ProductionInstrumentRow, instrument_id)
    if card is None:
        raise KeyError("СИ не найдено")
    return card


# ---- what the card and the bench show ----------------------------------------------------------------------------------

def waiting_series(uow, standard: VnaControlStandardRow, curve: VnaReferenceCurveRow | None) -> list[VnaBenchItemRow]:
    """The three connections of the curve that waits for approval: the last attempt of this appointment, if it is whole, agrees
    and was made after the curve in force. An attempt begun later takes the place of the one before, whatever it came to."""
    item, since = VnaBenchItemRow, curve.taken_at if curve is not None else standard.appointed_at
    made = uow.session.scalars(
        select(item).join(VnaSessionRow, VnaSessionRow.id == item.session_id).join(VnaCommandRow, VnaCommandRow.id == item.command_id)
        .where(VnaSessionRow.instrument_id == standard.vna_id, item.kind == "control_standard",
               item.instrument_id == standard.adapter_id, item.created_at >= since)
        .order_by(item.created_at.desc(), VnaCommandRow.expected_version.desc()))
    last = next((one for one in made if one.result.get("mode") == checks.REFERENCE), None)
    if last is None or not last.result.get("curve_measured") or last.recorded_file_id is not None:
        return []
    return [one for one in VnaSessionRepository(uow.session).items(last.session_id, last.run_id) if one.group_id == last.group_id]


def _sweeps(uow, rows: Sequence[VnaBenchItemRow]) -> list[TwoPort]:
    stored = [VnaSessionRepository(uow.session).artifact(row.command_id) for row in rows]
    return [read_touchstone(bytes(one.content), one.file_name) for one in stored]


def _file_of(uow, curve: VnaReferenceCurveRow) -> TwoPort:
    file = uow.session.get(ProductionInstrumentFileRow, curve.file_id)
    return read_touchstone(file.content, file.file_name)


def _by_whom(uow, row: VnaBenchItemRow) -> dict:
    session = uow.session.get(VnaSessionRow, row.session_id)
    return dict(measured_at=row.created_at, measured_by=session.snapshot["operator"]["name"])


def _curve_view(uow, curve: VnaReferenceCurveRow) -> dict:
    item, file = VnaBenchItemRow, ProductionInstrumentFileRow
    measured = uow.session.scalar(select(item).where(item.recorded_file_id == curve.file_id))
    names = {card: number for card, number in uow.session.execute(select(ProductionInstrumentRow.id, ProductionInstrumentRow.inventory_number)
                                                                  .where(ProductionInstrumentRow.id.in_([curve.port1_card_id, curve.port2_card_id])))}
    return dict(id=str(curve.id), approved_at=curve.taken_at, approved_by=curve.taken_by_name, reason=curve.reason,
                **(_by_whom(uow, measured) if measured is not None else dict(measured_at=None, measured_by=None)),
                ports=[f"{shown(connector)} ({names[card]})" for connector, card in (
                    (curve.port1_connector, curve.port1_card_id), (curve.port2_connector, curve.port2_card_id))],
                **{name: getattr(curve, name) for name in checks.WEEKLY_VALUES},
                file=dict(id=str(curve.file_id), name=uow.session.scalar(select(file.file_name).where(file.id == curve.file_id))))


def _waiting_view(uow, standard, curve, rows: Sequence[VnaBenchItemRow], now: datetime) -> dict:
    """What a superadministrator decides by: how the connections agree, how far the new curve is from the one in force, and why it
    may not be approved now — the VNA is not proven by the measures of the kit, or its calibration was another session's."""
    swept = _sweeps(uow, rows)
    second, third = checks.curve_agreement(swept[:2]), checks.curve_agreement(swept)
    change = None
    if curve is not None:
        try:   # over the part of the band both have
            mean = mean_curve(*swept[:2])
            change = control_standard(mean, resample(_file_of(uow, curve), mean.frequencies, "Прежняя кривая").data)
        except (ProductionValidationError, VnaDataError):   # taken on another band: nothing to say, the approval does not need it
            change = None
    problem = (VnaControlRepository(uow.session).calibration_problem(rows[0].session_id, UUID(rows[0].result["calibration"]["check_id"]))
               or VnaCheckRepository(uow.session).reference_basis(standard.vna_id, now)[1])
    return dict(series=str(rows[0].run_id), **_by_whom(uow, rows[-1]), second=checks.weekly_values(second), third=checks.weekly_values(third),
                change=checks.weekly_values(change) if change is not None else None, problem=problem)


def control_view(uow, vna: ProductionInstrumentRow, principal: Principal, now: datetime) -> dict:
    repository = VnaControlRepository(uow.session)
    standard = repository.active(vna.id)
    curve = repository.reference(standard.id) if standard is not None else None
    waiting = waiting_series(uow, standard, curve) if standard is not None else []
    adapter = uow.session.get(ProductionInstrumentRow, standard.adapter_id) if standard is not None else None
    return dict(
        instrument_id=str(vna.id), applicable=vna.vna_app == VNA_APP, limits_note=checks.LIMITS_NOTE,
        adapter=None if standard is None else dict(
            appointment=str(standard.id), version=standard.version, id=str(adapter.id), number=adapter.inventory_number, name=adapter.name,
            serial_number=adapter.serial_number, appointed_at=standard.appointed_at, appointed_by=standard.appointed_by_name,
            reason=standard.reason, problems=list(repository.problems(standard))),
        curve=_curve_view(uow, curve) if curve is not None else None,
        waiting=_waiting_view(uow, standard, curve, waiting, now) if waiting else None,
        appoint=offered(principal, APPOINTS), approve=offered(principal, APPROVES) if waiting else None,
        history=_history(uow, repository, vna.id))


def _history(uow, repository: VnaControlRepository, vna_id: UUID) -> list[dict]:
    """The appointments and the curves that gave way, the latest first: from when, till when, by whom and why (14.4.1)."""
    standards, curves = repository.closed(vna_id)
    numbers = dict(uow.session.execute(select(ProductionInstrumentRow.id, ProductionInstrumentRow.inventory_number).where(
        ProductionInstrumentRow.id.in_({row.adapter_id for row in (*standards, *curves)}))).all())
    rows = [dict(what="adapter", number=numbers[row.adapter_id], since=row.appointed_at, until=row.retired_at, by=row.appointed_by_name,
                 reason=row.reason, closed_by=row.retired_by_name, closed_reason=row.retired_reason) for row in standards]
    rows += [dict(what="curve", number=numbers[row.adapter_id], since=row.taken_at, until=row.superseded_at, by=row.taken_by_name,
                  reason=row.reason, closed_by=row.superseded_by_name, closed_reason=None) for row in curves]
    return sorted(rows, key=lambda row: as_utc(row["until"]), reverse=True)


@router.get("/api/production/instruments/{instrument_id}/control-adapter")
def get_control_adapter(instrument_id: UUID, principal: Viewer, factory: ReadFactory, now: Now):
    with factory() as uow:
        try:
            return control_view(uow, _vna(uow, instrument_id), principal, now)
        except KeyError as error:
            raise HTTPException(404, str(error.args[0])) from error


@router.get("/api/production/instruments/{instrument_id}/control-adapter/candidates")
def get_candidates(instrument_id: UUID, _principal: Annotated[Principal, Depends(appointment_principal)], factory: ReadFactory):
    """Every 3,5 мм розетка – розетка adapter of the registry and why it may not be appointed."""
    with factory() as uow:
        repository = VnaControlRepository(uow.session)
        active = repository.active(instrument_id)
        return dict(candidates=[dict(id=str(card.id), number=card.inventory_number, name=card.name, serial_number=card.serial_number,
                                     current=active is not None and active.adapter_id == card.id, problems=list(problems))
                                for card, problems in repository.candidates(instrument_id)])


@router.get(PREFIX + "/control")
def get_bench_control(principal: Person, now: Now, factory: ReadFactory, instrument_id: UUID | None = None):
    """The same for the window at the bench, with why the weekly check or a new curve cannot be begun in its session."""
    with _refusals(), factory() as uow:
        vna = _station(uow, instrument_id)
        if vna is None:
            raise Refusal("station_setup", "В реестре нет карточки ВАЦ S2VNA с заводским номером")
        row = _session_row(uow, vna.id)

        def problem(mode: str) -> str:
            if row is None:
                return "Откройте сеанс без КБ и откалибруйте АКМ"
            try:
                checks.refuse_other_grid(row)
                checks.control_of(uow, row, now, mode)
            except Refusal as refusal:
                return refusal.message
            return ""
        return {**control_view(uow, vna, principal, now), "compare_problem": problem("compare"), "reference_problem": problem(checks.REFERENCE)}


# ---- the two decisions -------------------------------------------------------------------------------------------------

def _decide(factory, instrument_id: UUID, principal: Principal, now: datetime, decision) -> dict:
    """One decision about this VNA under the lock every weekly row, appointment and curve takes, and the card as it is after it."""
    try:
        with factory() as uow:
            vna = _vna(uow, instrument_id)
            uow.instruments.lock_tree()
            decision(uow, vna, VnaControlRepository(uow.session))
            uow.commit()   # PostgreSQL asks the keys here
            return control_view(uow, vna, principal, now)
    except KeyError as error:
        raise HTTPException(404, str(error.args[0])) from error
    except (ProductionValidationError, VnaDataError) as error:
        raise HTTPException(422, str(error)) from error
    except (ConcurrentProductionUpdate, IntegrityError) as error:
        raise HTTPException(409, str(error) if isinstance(error, ConcurrentProductionUpdate) else CHANGED) from error


@router.post("/api/production/instruments/{instrument_id}/control-adapter")
def appoint_control_adapter(instrument_id: UUID, payload: AppointmentInput, factory: Factory, now: Now,
                            principal: Annotated[Principal, Depends(appointment_principal)]):
    """14.1.1: this adapter checks this VNA from now on. Another one before it gives way together with its curve: a curve is of the
    adapter it was taken with (14.4.3)."""
    def appoint(uow, vna, repository):
        reason = decision_reason(payload.reason)
        before = repository.active(vna.id)
        # `shared`: the adapter stays a link of the stand too. «Только для контроля» is offered once the stand can keep it out (C6).
        row = repository.appoint(vna.id, payload.adapter_id, stand_use="shared", reason=reason, actor=principal.actor, now=now,
                                 current=(payload.current.id, payload.current.version) if payload.current is not None else None)
        if before is not None and before.id == row.id:
            return   # the same adapter: nothing was written
        number = uow.session.get(ProductionInstrumentRow, row.adapter_id).inventory_number
        uow.audit.add(AuditEvent(
            id=uuid4(), aggregate_id=vna.id, event_type="production.vna_control_adapter_appointed", actor=principal.actor, occurred_at=now,
            details={"appointment": str(row.id), "adapter_id": str(row.adapter_id), "previous": str(before.id) if before is not None else None,
                     "reason": reason, "message": f"{vna.inventory_number}: контрольный переход — {number}. {reason}"}))
    return _decide(factory, instrument_id, principal, now, appoint)


@router.post("/api/production/instruments/{instrument_id}/reference-curve")
def approve_reference_curve(instrument_id: UUID, payload: ApprovalInput, factory: Factory, now: Now,
                            principal: Annotated[Principal, Depends(approval_principal)]):
    """14.3.2: the measured curve comes into force — the mean of connections 1 and 2 goes to the adapter's card, and connection 3 is the
    first weekly check by it. Everything is computed here from the stored sweeps, not taken from the screen."""
    def approve(uow, vna, repository):
        reason = decision_reason(payload.reason)
        standard = repository.active(vna.id)
        curve = repository.reference(standard.id) if standard is not None else None
        if (curve.id if curve is not None else None) != payload.current:
            raise ConcurrentProductionUpdate(CURVE_CHANGED)
        rows = waiting_series(uow, standard, curve) if standard is not None else []
        if not rows or rows[0].run_id != payload.series:
            raise ConcurrentProductionUpdate(NOT_WAITING)
        _put_in_force(uow, vna, standard, rows, reason, principal.actor, now)
    return _decide(factory, instrument_id, principal, now, approve)


def _put_in_force(uow, vna, standard, rows: Sequence[VnaBenchItemRow], reason: str, actor: Actor, now: datetime) -> None:
    session = uow.session.get(VnaSessionRow, rows[0].session_id)
    run = next(one for one in _runs(session) if one["run_id"] == str(rows[0].run_id))
    swept = _sweeps(uow, rows)
    agreement, first_check = checks.curve_agreement(swept[:2]), checks.curve_agreement(swept)
    if not (agreement.passed and first_check.passed):   # the sweeps as stored say otherwise than the row: nothing is taken on trust
        raise ProductionValidationError("Подключения расходятся больше погрешности ВАЦ — снимите кривую заново")
    calibration = uow.session.get(VnaCheckRow, UUID(rows[0].result["calibration"]["check_id"]))
    card, _rf = _card(uow, standard.adapter_id)
    third, operator = rows[-1], session.snapshot["operator"]["name"]
    name = f"Эталонная кривая ВАЦ {session.snapshot.get('vna_model') or 'S50180'}, {shop_wall(as_utc(third.created_at)):%d.%m.%Y}, {card.inventory_number}.s2p"
    content = write_touchstone(mean_curve(*swept[:2]), [
        f"Reference curve of the VNA's control adapter {card.inventory_number}; serial={card.serial_number}",
        f"VNA serial={session.instrument_serial}; ACM serial={calibration.acm_serial}",
        f"Mean of connections 1 and 2; connection 2 against 1: {checks.weekly_text(agreement)}; connection 3 against the mean: {checks.weekly_text(first_check)}",
        "Planes: " + "; ".join(f"port {port} {plane['connector']}" for port, plane in enumerate(run["planes"], start=1)),
        f"Operator={operator}; approved by={actor.name}; tool=ERP bench session {session.id}; calibration={rows[0].result['calibration']['calibrated_at'] or ''}; "
        f"check={calibration.id}",
        f"Raw=ERP commands {', '.join(str(row.command_id) for row in rows)}; captured={as_utc(third.created_at).isoformat()}"]).encode()
    file_id = _card_file(uow, session, card, uuid4(), name, content, actor, now, f"vna-bench:{third.command_id}")
    VnaSessionRepository(uow.session).record_file(third, file_id, now)
    curve = VnaControlRepository(uow.session).take_reference(
        standard.id, file_id=file_id, ports=[Plane(plane["connector"], UUID(plane["card_id"])) for plane in run["planes"]],
        session_id=session.id, calibration_check_id=calibration.id, agreement=agreement, reason=reason, actor=actor, now=now)
    values, temperatures = checks.weekly_values(first_check), third.result["temperatures"]
    first = VnaCheckRepository(uow.session).add(VnaCheckRow(
        id=uuid4(), instrument_id=vna.id, kind="control_standard", passed=True, performed_at=third.created_at, recorded_at=now,
        source=f"{BENCH_SOURCE}{third.command_id}", payload_hash=hashlib.sha256(f"{curve.id}:{third.command_id}:{values}".encode()).hexdigest(),
        operator=operator, actor=actor.name, calibration_id=calibration.calibration_id, acm_serial=calibration.acm_serial,
        profile=calibration.profile, vna_temperature_c=(temperatures.get("vna_c") or [None])[0], acm_temperature_c=temperatures.get("acm_c"),
        standard_inventory=card.inventory_number, reference=name, reference_id=curve.id, **values, note=FIRST_ROW_NOTE))
    for event, details, message in (
            ("production.vna_reference_curve_approved", {"curve_id": str(curve.id), "file_id": str(file_id), "series": str(rows[0].run_id), "reason": reason},
             f"{vna.inventory_number}: эталонная кривая {card.inventory_number} утверждена. {reason}"),
            ("production.vna_check_recorded", {"check_id": str(first.id), "kind": first.kind, "passed": True, "source": first.source}, None)):
        uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=vna.id, event_type=event, actor=actor, occurred_at=now,
                                 details={**details, **({"message": message} if message else {})}))
