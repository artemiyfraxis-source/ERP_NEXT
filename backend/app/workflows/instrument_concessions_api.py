"""«Допустить с отклонением…» on an СИ card (owner 18.11 / 01.12.2026): the owner's recorded decision on a measurement.

Only the administrator (full access, not a token, not «смотреть как»): the access model has no narrower right for
deciding against a norm. The decision rests on the card's current measurement (bench series written to the card on the
way if a bench session is named), never rewrites it, and is journaled on grant and on withdrawal.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError

from app.modules.production.api import production_uow_factory
from app.modules.production.domain import ProductionValidationError
from app.modules.production.infrastructure import (ProductionInstrumentFileRow, ProductionInstrumentRow,
                                                    SqlAlchemyInstrumentRepository)
from app.modules.production.instrument_characterization import orientation, series_cap_ghz
from app.modules.production.instrument_concession_infrastructure import (InstrumentConcessionRow, active_row,
                                                                         concession_for, domain as concession_of)
from app.modules.production.instrument_concessions import VSWR_MARGIN, bound
from app.modules.production.instrument_norms import ghz_text, norm_for
from app.modules.production.rf_infrastructure import RfRepository
from app.modules.production.vna_characterization import is_characterization_file
from app.modules.production.vna_session_infrastructure import VnaBenchItemRow, VnaSessionRow
from app.shared.clock import moscow_now
from app.shared.events import AuditEvent
from app.shared.http_auth import Principal, production_overview_principal, require_full_access
from app.shared.identity import Actor
from app.shared.persistence import SqlAlchemyAuditRepository

from .instrument_labels import _application, current_measurement, same_day_repeats, unrecorded_bench_result
from .vna_bench_api import ports_text, record_instrument_measurement

router = APIRouter(prefix="/api/production/instruments", tags=["production"])
UowFactory = Annotated[Callable, Depends(production_uow_factory)]
instrument_concession_principal = require_full_access("Допустить с отклонением может только администратор.")
GRANTED = "production.instrument_concession_granted"
WITHDRAWN = "production.instrument_concession_withdrawn"


class GrantPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fmax_ghz: float = Field(gt=0, le=110)
    # The bench session that measured it: its judged series is written to the card first if it is not yet.
    session_id: UUID | None = None


def _can_grant(principal: Principal) -> bool:
    return bool(principal.full_access and not principal.service and principal.viewer is None)


def _measured(session, item, rf):
    """(file id, measurement, its repeats, the judged application without a concession) of the card's current file."""
    file_id, measured = current_measurement(session, item.id)
    if measured is None:
        return None
    repeats = same_day_repeats(session, item.id, measured)
    return file_id, measured, repeats, _application(item, rf, measured, repeats)


def _norm_at(norm, ghz: float) -> float | None:
    limit = norm.limit(ghz) if norm else None
    return round(limit, 3) if limit is not None else None


def _bound(item, rf, measured, fmax_ghz: float):
    file_id, current, repeats, judged = measured
    top = min(current.band[1], series_cap_ghz(tuple(p.series for p in rf.interfaces)) or current.band[1])
    return bound((current, *repeats), norm_for(item.name, item.doc_designation or "", rf), fmax_ghz, top_ghz=top,
                 applicable_ghz=judged.limit_ghz)


def _measurements(session, instrument_id) -> tuple[list[dict], dict | None]:
    """«Замеры на ВАЦ» of the card: every `.s2p`, newest first, with what the bench knows of it (the VNA, the
    connection's verdict, its worst point — not for a split pair's half, measured jointly), and the reference curve:
    the marked file, else the newest VNA measurement not judged unfit (owner 04.12.2026: «эталон выбирается сам»)."""
    file = ProductionInstrumentFileRow
    files = session.execute(select(file.id, file.file_name, file.is_reference).where(
        file.instrument_id == instrument_id, func.lower(file.file_name).like("%.s2p"),
    ).order_by(file.uploaded_at.desc(), file.id.desc())).all()
    ids = {row.id for row in files}
    bench: dict = {}
    if ids:
        item = VnaBenchItemRow
        rows = session.scalars(select(item).where(or_(
            item.recorded_file_id.in_(ids), item.result["pair_file_id"].as_string().in_([str(i) for i in ids])))).all()
        sessions = dict(session.execute(select(VnaSessionRow.id, VnaSessionRow.instrument_id).where(
            VnaSessionRow.id.in_({row.session_id for row in rows}))).all()) if rows else {}
        numbers = dict(session.execute(select(ProductionInstrumentRow.id, ProductionInstrumentRow.inventory_number).where(
            ProductionInstrumentRow.id.in_(set(sessions.values())))).all()) if sessions else {}
        for row in rows:
            pair = (row.result or {}).get("pair_file_id")
            own = row.recorded_file_id if row.recorded_file_id in ids else UUID(pair)
            bench[own] = (row, numbers.get(sessions.get(row.session_id), ""), bool(pair))
    result, auto = [], None
    for row in files:
        found = bench.get(row.id)
        model = re.match(r"^Замер\s+ВАЦ\s+([^,]+?)\s*,", row.file_name, re.I)
        verdict = found[0].verdict if found else None
        worst = (found[0].result or {}) if found and not found[2] else {}
        result.append(dict(file_id=str(row.id), vna=found[1] if found and found[1] else model[1] if model else "",
                           verdict=verdict, worst_vswr=worst.get("worst_vswr"), worst_mhz=worst.get("worst_mhz")))
        if auto is None and is_characterization_file(row.file_name) and verdict != "fail":
            auto = row.id
    marked = next((row.id for row in files if row.is_reference), None)
    reference = (dict(file_id=str(marked), auto=False) if marked else
                 dict(file_id=str(auto), auto=True) if auto else None)
    return result, reference


def _concession_view(row: InstrumentConcessionRow | None, file_id) -> dict | None:
    if row is None:
        return None
    concession = concession_of(row)
    return dict(id=str(row.id), fmax_ghz=row.fmax_ghz, line=concession.line, label_line=concession.label_line,
                granted_at=row.granted_at.isoformat(), granted_by=row.granted_by_name,
                current=file_id is not None and row.file_id == file_id)


def _state(session, item, principal, fmax_ghz: float | None = None) -> dict:
    rf = RfRepository(session).get(item.id)
    measured = _measured(session, item, rf)
    file_id = measured[0] if measured else None
    line, mark = orientation(item.name, item.serial_number, rf)
    last_bench = session.scalar(select(VnaBenchItemRow).where(
        VnaBenchItemRow.instrument_id == item.id, VnaBenchItemRow.kind == "instrument", VnaBenchItemRow.target == "dut",
    ).order_by(VnaBenchItemRow.created_at.desc()).limit(1))
    view = dict(can_grant=_can_grant(principal), margin=VSWR_MARGIN, orientation=line,
                orientation_mark=mark, ports=ports_text((last_bench.result or {}).get("ports")) if last_bench else "",
                measured=None, active=_concession_view(active_row(session, item.id), file_id),
                preview=None, unrecorded=None)
    view["measurements"], view["reference"] = _measurements(session, item.id)
    if measured is None:
        bench = unrecorded_bench_result(session, item.id)
        if bench:
            view["unrecorded"] = dict(measured_on=bench[0].isoformat(), range_line=bench[1])
        return view
    _, current, repeats, judged = measured
    norm = norm_for(item.name, item.doc_designation or "", rf)
    # The label's grid as printed (`instrument_labels.band_cells`): the bands within the range, a concession included.
    concession = concession_for(session, item.id, file_id)
    printed = replace(judged, concession=concession) if concession is not None else judged
    view["measured"] = dict(file_id=str(file_id), measured_on=current.measured_on.isoformat(),
                            connections=1 + len(repeats), range_line=judged.range_line,
                            applicable_ghz=judged.limit_ghz, top_ghz=current.band[1],
                            norm=norm.brief(*current.band) if norm else "", vswr_spread=judged.vswr_spread,
                            bands=[dict(stop_ghz=step.stop_ghz, vswr=step.vswr_round, loss_db=step.loss_round,
                                        norm_vswr=_norm_at(norm, step.stop_ghz)) for step in printed.bands])
    if fmax_ghz is not None:
        try:
            result = _bound(item, rf, measured, fmax_ghz)
        except ProductionValidationError as error:
            view["preview"] = dict(fmax_ghz=fmax_ghz, allowed=False, refusal=str(error))
        else:
            view["preview"] = dict(
                fmax_ghz=fmax_ghz, allowed=result.allowed, refusal=result.refusal, worst_vswr=result.worst_vswr,
                worst_vswr_ghz=result.worst_vswr_ghz, norm_at_worst=result.norm_at_worst,
                excess=result.excess, excess_ghz=result.excess_ghz, excess_value=result.excess_value,
                excess_norm=result.excess_norm, max_loss_db=result.max_loss_db, max_loss_ghz=result.max_loss_ghz,
                line=result.concession().line if result.allowed else "")
    return view


def _item(session, instrument_id):
    item = SqlAlchemyInstrumentRepository(session).get(instrument_id)
    if item is None:
        raise HTTPException(status_code=404, detail="СИ не найдено")
    return item


def _actor(principal: Principal) -> Actor:
    return Actor(id=principal.actor.id, name=principal.actor.name, department=principal.actor.department)


def _run(operation):
    try:
        return operation()
    except KeyError as error:
        raise HTTPException(status_code=404, detail=error.args[0]) from error
    except ProductionValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except IntegrityError as error:  # two grants at once: the partial UNIQUE (one active concession per СИ) holds
        raise HTTPException(status_code=409, detail="Допуск уже выдан или изменён — обновите карточку СИ") from error


@router.get("/{instrument_id}/concession")
def concession_state(instrument_id: UUID, principal: Annotated[Principal, Depends(production_overview_principal)],
                     uow_factory: UowFactory, fmax_ghz: float | None = None) -> dict:
    """The card's block: the measured range, the active concession and, for `fmax_ghz`, the worst points inside it."""
    def read():
        with uow_factory().session_factory() as session:
            return _state(session, _item(session, instrument_id), principal, fmax_ghz)
    return _run(read)


@router.post("/{instrument_id}/concession")
def grant_concession(instrument_id: UUID, payload: GrantPayload,
                     principal: Annotated[Principal, Depends(instrument_concession_principal)],
                     now: Annotated[datetime, Depends(moscow_now)], uow_factory: UowFactory) -> dict:
    def grant():
        with uow_factory() as uow:
            session = uow.session
            item = _item(session, instrument_id)
            recorded = []
            if payload.session_id is not None:
                recorded = record_instrument_measurement(uow, payload.session_id, item.id, _actor(principal), now)
            rf = RfRepository(session).get(item.id)
            measured = _measured(session, item, rf)
            if measured is None:
                raise ProductionValidationError("Нет замера в карточке СИ — сначала запишите замер в карточку")
            file_id = measured[0]
            recorded_ids = {it.recorded_file_id for it in recorded}
            if recorded and file_id not in recorded_ids:
                raise ProductionValidationError("Текущий замер в карточке не из этого сеанса — допуск ставится на "
                                                "последний замер карточки")
            if active_row(session, item.id) is not None:
                raise ProductionValidationError("У СИ уже есть действующий допуск с отклонением — сначала отзовите его")
            result = _bound(item, rf, measured, payload.fmax_ghz)
            if not result.allowed:
                raise ProductionValidationError(result.refusal)
            # The bench row of the file: its own `recorded_file_id`, or — for the partner B of a split pair (T6) — the
            # `pair_file_id` kept in the row's result (the row's instrument is the pair's item A).
            bench_item = session.scalar(select(VnaBenchItemRow.id).where(or_(
                VnaBenchItemRow.recorded_file_id == file_id,
                VnaBenchItemRow.result["pair_file_id"].as_string() == str(file_id))).limit(1))
            row = InstrumentConcessionRow(
                id=uuid4(), instrument_id=item.id, file_id=file_id, bench_item_id=bench_item,
                fmax_ghz=payload.fmax_ghz, worst_vswr=result.worst_vswr, worst_vswr_ghz=result.worst_vswr_ghz,
                max_loss_db=max(result.max_loss_db, 0.0), max_loss_ghz=result.max_loss_ghz, granted_at=now,
                granted_by=principal.actor.id, granted_by_name=principal.actor.name)
            session.add(row)
            session.flush()
            concession = concession_of(row)
            SqlAlchemyAuditRepository(session).add(AuditEvent(
                id=uuid4(), aggregate_id=item.id, event_type=GRANTED, actor=_actor(principal), occurred_at=now,
                details={"concession_id": str(row.id), "inventory_number": item.inventory_number,
                         "fmax_ghz": ghz_text(payload.fmax_ghz), "file_id": str(file_id),
                         "bench_item_id": str(bench_item) if bench_item else "",
                         "measured": measured[3].range_line, "line": concession.line,
                         "message": f"{item.inventory_number}: {concession.line} — решение {principal.actor.name}"}))
            uow.commit()
            return _state(session, item, principal)
    return _run(grant)


@router.post("/{instrument_id}/concession/withdraw")
def withdraw_concession(instrument_id: UUID, principal: Annotated[Principal, Depends(instrument_concession_principal)],
                        now: Annotated[datetime, Depends(moscow_now)], uow_factory: UowFactory) -> dict:
    """The measured applicability comes back: the label and the passport judge the measurement by its norm again."""
    def withdraw():
        with uow_factory() as uow:
            session = uow.session
            item = _item(session, instrument_id)
            row = active_row(session, item.id)
            if row is None:
                raise ProductionValidationError("Действующего допуска с отклонением нет")
            row.withdrawn_at, row.withdrawn_by, row.withdrawn_by_name = now, principal.actor.id, principal.actor.name
            session.flush()
            SqlAlchemyAuditRepository(session).add(AuditEvent(
                id=uuid4(), aggregate_id=item.id, event_type=WITHDRAWN, actor=_actor(principal), occurred_at=now,
                details={"concession_id": str(row.id), "inventory_number": item.inventory_number,
                         "fmax_ghz": ghz_text(row.fmax_ghz),
                         "message": f"{item.inventory_number}: допуск до {ghz_text(row.fmax_ghz)} ГГц отозван"}))
            uow.commit()
            return _state(session, item, principal)
    return _run(withdraw)
