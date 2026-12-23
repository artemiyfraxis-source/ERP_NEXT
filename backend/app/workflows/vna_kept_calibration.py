"""A calibration lives its whole validity window, whatever happens to the session (owner, 22.12.2026: «так надо чтобы калибровка
сохранялась, а не затиралась»).

S2VNA holds an ACM calibration in its memory only, so a stop, a restart or another calibration took a valid one away. The agent
(≥ 2.17.0) keeps an accepted one in a file on the VNA's PC — one per instrument and profile, until it expires — and the session
remembers which file ERP accepted (`KEY` of its snapshot). It comes back by itself, no question to the operator:

- a new session of the same VNA, PC, profile, АКМ and calibrated part opens calibrated: `prepare` saves the operator's state as
  ever, then the profile comes with the calibration, then the device is read as before any item («Кор» on every trace, 4 h,
  ±1 °C of the calibration);
- the same session gets it back when a recalibration failed half-way, or S2VNA lost its «Кор».

Whatever does not hold — the session waits for the ACM and says why in one line; a calibration refused once is not tried again
(`spent`). It keeps its own clock and temperatures, every session that goes on with it writes a journal row (form В.1), and every
measurement names the session that made it (`mark`).

OFF until the bench check with the owner AND the change of СТО ФРАК-002-2026 (пп. 11.5.1, 11.5.2, table 5: a calibration ends
with its session): `VNA_CALIBRATION_KEEP=1` in the server's `config/.env`. Anything else — nothing is kept, brought back or
shown: no command, receipt, row or answer differs from before.
"""

from __future__ import annotations

import os
from datetime import datetime
from uuid import UUID

from sqlalchemy import select

from app.modules.production import vna_bench as bench
from app.modules.production import vna_failures as failures
from app.modules.production.vna_bench_protocol import COEFFICIENT_TOLERANCE
from app.modules.production.vna_session_infrastructure import VnaCommandRow, VnaSessionRow
from app.modules.production.vna_sessions import Profile, fingerprint
from app.modules.warehouse.agent_release import version_tuple
from app.modules.warehouse.scan_agents import ScanAgentRow
from app.shared.clock import as_utc, shop_ago

SWITCH = "VNA_CALIBRATION_KEEP"
AGENT = "2.17.0"               # the first agent that keeps a calibration in a file and proves it when it comes back
ITEM = "kept_calibration"      # the step kind of bringing it back
KEY = "kept_calibration"       # the session snapshot: the calibration of this session as it lies on the VNA's PC
PART = "calibrated_part_hash"  # the session snapshot (`vna_port_adapters.calibrated_part_hash`): what the calibration holds
PENDING = "pending"            # on its way back, not accepted yet

# The record under KEY: profile_hash, calibrated_at, temperatures, session_id/check_id/operator of the calibration itself, `file`
# (what the agent is asked by), `row_id` (this session's journal row), `continued` (it was made in another session) — or
# profile_hash, calibrated_at and `spent`: why it is over.


def enabled() -> bool:
    return os.getenv(SWITCH, "").strip() == "1"


def _agent_can(session, machine_id: str | None) -> bool:
    agent = session.get(ScanAgentRow, machine_id) if machine_id else None
    return agent is not None and version_tuple(agent.version) >= version_tuple(AGENT)


def _known(snapshot: dict) -> bool:
    """A calibration on a session profile whose calibrated part is on record. A characterization calibrates its own grids; a
    session without the hash (opened before it was written) never keeps and never continues."""
    return (snapshot.get("source") != "arinst" and snapshot.get("profile_kind") != "characterization"
            and isinstance(snapshot.get(PART), str) and len(snapshot[PART]) == 64)


def at(kept: dict) -> datetime:
    return datetime.fromisoformat(kept["calibrated_at"])


def alive(row, now: datetime) -> dict | None:
    """The calibration of this session that lies on the VNA's PC and is still valid by time."""
    kept = row.snapshot.get(KEY)
    if not enabled() or not kept or kept.get("spent") or bench.calibration_refusal(at(kept), now):
        return None
    return kept


# ---- keeping -----------------------------------------------------------------------------------------------------------------

def asked(uow, row) -> dict | None:
    """`store` of the calibration that starts now; None — it is not kept, the command is what it was."""
    if not enabled() or not _known(row.snapshot) or not _agent_can(uow.session, row.machine_id):
        return None
    return dict(profile_hash=bench.profile_hash(row.snapshot["profile"]), part_hash=row.snapshot[PART],
                keep_s=int(bench.CALIBRATION_VALID.total_seconds()))


def made(row, receipt: VnaCommandRow, calibrated_at: datetime, temperatures: dict, check_id: UUID, now: datetime) -> dict:
    """The snapshot change of an accepted calibration of this session: its file, or — the agent kept none — the end of the
    record of an earlier one. {} — nothing to change (always so while it is switched off)."""
    stored, asked_for = receipt.result.get("stored"), receipt.args.get("store")
    if not stored or not asked_for:
        return dict(snapshot={k: v for k, v in row.snapshot.items() if k != KEY}) if KEY in row.snapshot else {}
    return dict(snapshot={**row.snapshot, KEY: dict(
        profile_hash=asked_for["profile_hash"], calibrated_at=as_utc(bench.aware(calibrated_at, now)).isoformat(),
        temperatures=temperatures, session_id=str(row.id), check_id=str(check_id), row_id=str(check_id),
        operator=row.snapshot["operator"]["name"], file=stored)})


# ---- coming back --------------------------------------------------------------------------------------------------------------

def find(uow, snapshot: dict, *, instrument_id: UUID, serial: str, machine_id: str, now: datetime) -> dict | None:
    """What a session that opens now goes on with: the record of the newest calibration on its profile; the same with `spent` —
    it does not fit, and why; None — there is none to speak of. Read under the instrument's session lock of `open_session`."""
    if not enabled() or not _known(snapshot) or not _agent_can(uow.session, machine_id):
        return None
    wanted, other_grid, since = bench.profile_hash(snapshot["profile"]), None, []
    for row in uow.session.scalars(select(VnaSessionRow).where(
            VnaSessionRow.instrument_id == instrument_id, VnaSessionRow.purpose == "bench",
            VnaSessionRow.updated_at >= shop_ago(now, bench.CALIBRATION_VALID + bench.REQUEST_OVERLAP))
            .order_by(VnaSessionRow.created_at.desc())):
        kept = row.snapshot.get(KEY)
        if not kept or kept["profile_hash"] != wanted:
            if row.calibrated_at is not None and row.profile_hash == wanted:
                return None   # a newer calibration on this profile, not kept: the file on the PC is an older one
            if kept and not kept.get("spent") and not bench.calibration_refusal(at(kept), now):
                other_grid = other_grid or kept
            since.append(row)
            continue
        if bench.calibration_refusal(at(kept), now):
            return None       # over by time: an ordinary calibration, nothing to explain
        reason = kept.get("spent") or _mismatch(uow, row, snapshot, serial, machine_id) or _between(kept, since, snapshot)
        if reason:
            return _over(kept, reason)
        return {**{k: v for k, v in kept.items() if k != "row_id"}, PENDING: True, "continued": True}
    return {**_over(other_grid, "она сделана на другой сетке частот"), "profile_hash": wanted} if other_grid else None


def _between(kept: dict, sessions: list, snapshot: dict) -> str:
    """What the sessions opened after that calibration, on other grids, say against it. A cable that was off and is back again
    is another connection (СТО п. 11.5.1), though the parts are the same; a temperature that has been away is no longer the one
    it was made at."""
    for row in sessions:
        if row.snapshot.get(PART) != snapshot[PART]:
            return "с тех пор сменяли кабель или постоянный переход порта"
        if row.calibration_temps and bench.temperature_refusal(kept["temperatures"], row.calibration_temps, require_acm=False):
            return "с тех пор температура ВАЦ уходила от калибровочной больше чем на 1 °C"
    return ""


def _over(kept: dict, reason: str) -> dict:
    return dict(profile_hash=kept["profile_hash"], calibrated_at=kept["calibrated_at"], spent=reason)


def _acm(snapshot: dict) -> tuple:
    acm = snapshot.get("acm") or {}
    return acm.get("id"), acm.get("serial"), fingerprint(acm.get("definition") or {})


def _mismatch(uow, row, snapshot: dict, serial: str, machine_id: str) -> str:
    """Why the calibration of that session is not one for this snapshot («» — it is)."""
    if row.instrument_serial != serial or row.machine_id != machine_id:
        return "она лежит на другом ПК или сделана на другом приборе"
    if row.snapshot.get(PART) != snapshot[PART]:
        return "с тех пор сменили кабель или постоянный переход порта"
    if _acm(row.snapshot) != _acm(snapshot):
        return "с тех пор в карточке стенда сменили АКМ"
    for command in uow.session.scalars(select(VnaCommandRow).where(
            VnaCommandRow.session_id == row.id, VnaCommandRow.op == "apply_profile", VnaCommandRow.claimed_at.is_not(None))):
        # Asked for on the instrument without a good answer. A load that hung S2VNA once would hang every next session.
        if command.args.get("calibration") and command.status != "done" and failures.outcome(
                (command.result or {}).get("error")) != failures.UNSENT:
            return "прибор не принял её обратно в прошлом сеансе"
    return ""


def steps(snapshot: dict, kept: dict, note: str = "") -> list[dict]:
    """The profile with the kept calibration, then the reading that accepts it. `note` — what the operator is told once it is
    back (a recalibration that failed, «Кор» lost)."""
    item = dict(kind=ITEM, **({"note": note} if note else {}))
    calibration = dict(profile_hash=kept["profile_hash"], part_hash=snapshot[PART], **kept["file"])
    return [bench.step("apply_profile", dict(profile=Profile.model_validate(snapshot["profile"]), calibration=calibration), item=item),
            bench.step("device_status", item=item)]


def opening_steps(snapshot: dict) -> list[dict]:
    """The steps a session opens with: as ever, or with the calibration `find` has put into its snapshot."""
    kept = snapshot.get(KEY)
    ordinary = bench.session_steps(snapshot)
    return [ordinary[0], *steps(snapshot, kept)] if kept and kept.get(PENDING) else ordinary


def back(uow, row, now: datetime, note: str) -> list[dict] | None:
    """The steps that bring the calibration of this very session back to the instrument; None — there is none alive."""
    kept = alive(row, now)
    if kept is None or kept.get(PENDING) or not _agent_can(uow.session, row.machine_id):
        return None
    return steps(row.snapshot, kept, note)


def refused(result: dict) -> str:
    """Why the agent did not bring the calibration back («» — it did, and proved it)."""
    answer = result.get("calibration") or {}
    if answer.get("loaded") and answer.get("largest_difference") is not None and answer["largest_difference"] <= COEFFICIENT_TOLERANCE:
        return ""
    return answer.get("reason") or "агент ПК ВАЦ её не вернул"


def spent(snapshot: dict, reason: str) -> dict:
    """The snapshot of a session whose kept calibration is over: refused by the instrument, by time or by temperature."""
    return {**snapshot, KEY: _over(snapshot[KEY], reason)}


def returned(snapshot: dict, check_id: UUID) -> dict:
    """The snapshot of a session whose calibration is back on the instrument, under this journal row of the session."""
    return {**snapshot, KEY: {**{k: v for k, v in snapshot[KEY].items() if k != PENDING}, "row_id": str(check_id)}}


# ---- what others read ----------------------------------------------------------------------------------------------------------

def continued(row) -> dict | None:
    """The record, when the calibration of this session was made in another one. A reference curve of the VNA is taken only on a
    calibration of its own session (СТО изм. 3, п. 14.3.2)."""
    kept = row.snapshot.get(KEY) or {}
    return kept if kept.get("continued") and not kept.get(PENDING) and not kept.get("spent") else None


def mark(row) -> dict:
    """For every measurement: the session and the journal row of the calibration it was made on, when they are not its own."""
    kept = continued(row)
    return dict(continued_from=dict(session_id=kept["session_id"], check_id=kept["check_id"])) if kept else {}


def view(row, now: datetime) -> dict:
    """The part of the screen's `calibration`: {} — nothing kept, nothing to say (always so while it is switched off)."""
    kept = row.snapshot.get(KEY)
    if not enabled() or not kept or bench.calibration_refusal(at(kept), now):
        return {}
    if kept.get("spent"):
        return {} if row.calibration_check_id else dict(not_continued=dict(calibrated_at=at(kept), reason=kept["spent"]))
    shown = dict(kept=dict(calibrated_at=at(kept), valid_until=as_utc(at(kept)) + bench.CALIBRATION_VALID))
    source = continued(row) if row.calibration_check_id else None
    return {**shown, **({"continued": dict(session_id=source["session_id"], operator=source["operator"])} if source else {})}
