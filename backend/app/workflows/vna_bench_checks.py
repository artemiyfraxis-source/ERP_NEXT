"""The VNA's own checks on the bench (СТО ФРАК-002-2026, разд. 14).

The monthly check (изм. 3, 14.8) puts the pieces of the kit 6650F27 on the calibration plane: OPEN, SHORT and LOAD on each
port and a thru between the ports, three connections each — 21. Here is what the person at the bench should not have to
know: which piece of the case goes where (`measures`), which description S2VNA holds of it (`described`), what is connected
next (`series_of`, `upcoming`, `kit_phases`), which piece may be taken once more (`repeat_problem`) and what the journal says
of them all (`journal_note`) — pure, over the accepted bench items of one check and the agent's `read_kit`. Below them the
checks themselves: a run of the session (`vna_bench_api`), a connection a press, a verdict in the journal (form В.1).

A check may be begun again — under a new calibration, in another session — but never without a trace: its row names every
series that was out of tolerance since the row before it (`_left_out`), and the audit of the VNA — each repeat (`_journal_choice`) and
each check, or capture of a curve, that a new one or a new calibration has cut short (`_left_unfinished`, `tell_what_ends`).

From «Измерить» of a check its piece may stand between the cables, whatever became of the sweep and of the check since, and swept as an
item it would be written down as that item. So the press is put on record before the server looks at the request (`note_the_press`),
and nobody but the operator sees the cables: no item is recorded until he has said that the piece is off (`piece_removed`) or a new
calibration was made, for which the ACM has been in its place (`on_the_cables`, asked by the recorder itself, `_record_item`).

The weekly check (14.1, 14.3) compares the appointed control adapter with its reference curve in force. The curve itself is a
run of the same adapter — three connections: the second repeats the first, their mean is the curve, the third is compared with
it. Here it is only measured; a superadministrator puts it in force in the VNA's card (`vna_control_api`) and sees there how
many times it was taken before (`attempts_before`)."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
import re
from types import SimpleNamespace
from typing import Literal, NamedTuple
from uuid import UUID, uuid4, uuid5

from fastapi import APIRouter
from pydantic import Field
from sqlalchemy import and_, func, select

from app.modules.production import vna_bench as bench
from app.modules.production.domain import ProductionValidationError
from app.modules.production.infrastructure import ProductionInstrumentFileRow, ProductionInstrumentRow
from app.modules.production.rf_interfaces import RfDetails
from app.modules.production.rf_infrastructure import RfRepository
from app.modules.production.vna_bench_protocol import screen_hash
from app.modules.production.vna_check_infrastructure import VnaCheckRepository, VnaCheckRow
from app.modules.production.vna_checks import (against, control_standard, ControlStandard, flex, FLEX_S21_LIMIT_DB, journal_number,
                                               kit_standard as judge_kit_standard, KitTolerance, LOAD_LIMIT, load_vswr, mean_curve)
from app.modules.production.vna_control_infrastructure import (VnaControlRepository, VnaControlStandardRow,
                                                               VnaReferenceCurveRow)
from app.modules.production.vna_control_standard import Plane, planes_problem, shown as _shown
from app.modules.production.vna_dsp import read_touchstone, resample, select_band, summary, TRACES, TwoPort
from app.modules.production.vna_port_adapters import PortPlane
from app.modules.production.vna_screens import item_limits, number_text, screen as bench_screen
from app.modules.production.vna_session_infrastructure import VnaBenchItemRow, VnaCommandRow, VnaSessionRepository, VnaSessionRow
from app.modules.production.vna_sessions import TERMINAL
from app.modules.production.vswr import CONFIRMATION_REASON_MAX, remeasure_reason
from app.modules.warehouse import vna_jobs
from app.modules.warehouse.agent_release import version_tuple
from app.modules.warehouse.scan_agents import ScanAgentRow
from app.shared.clock import as_utc, shop_moment
from app.shared.events import AuditEvent
from .instrument_label_kinds import GENDERS, MEASURES
from .vna_bench_api import (_act, _actor, _add, _capture_entries, _card, _check_grid, _command_for, _commands, _file_data, _gates,
                            _journal, _lost_object, _one, _open_series, _owned, _planes, _Press, _profile, _refusal, _refusals, _rf_of,
                            _run_screen, _run_steps, _runs, _screen, _version, CHECK_NAMES, CHECKS, JUDGE_ERRORS, MEASURING, PREFIX,
                            Refusal, Version)
from .vna_measurement_api import Factory, Now, Person

router = APIRouter(tags=["production"])

# Паспорт 6650F27, с. 8, «Комплект поставки»: the maker's designation of each piece. K is the open (ХХ), D the short (КЗ).
MARKS = {("OPEN", "female"): "6650F27-KF", ("OPEN", "male"): "6650F27-KM",
         ("SHORT", "female"): "6650F27-DF", ("SHORT", "male"): "6650F27-DM",
         ("LOAD", "female"): "6650F27-LF", ("LOAD", "male"): "6650F27-LM",
         ("THRU", "male", "male"): "MA6666A-11", ("THRU", "female", "female"): "MA6666B-11",
         ("THRU", "female", "male"): "MA6666C-11", ("THRU", "male", "female"): "MA6666C-11"}
# РЭ ч. 2 (S2VNA, вер. 26.1 от 05.03.2026), с. 493, «Тип соединителя калибровочной меры»: the label names the connector of
# the measure ITSELF, «-M-» вилка and «-F-» розетка. Other makers name the connector it is screwed on, as (m) and (f).
SAID = re.compile(r"[-–]\s*([MF])\s*(?:[-–]|$)", re.IGNORECASE)
SAID_THRU = re.compile(r"MA6666([ABC])", re.IGNORECASE)
LETTERS = {"female": "F", "male": "M"}
DEVIATIONS = {"LOAD": ("|Г|", ""), "THRU": ("ΔS21", " дБ")}   # what is compared and its unit; OPEN and SHORT — «Δ отражения», дБ
JUMPER = "Перемычка"   # the thru: the one piece that is not called «мера»


def short_name(kind: str, port: int) -> str:
    """In a list of all seven: «ХХ п.1», «перемычка»."""
    return f"{MEASURES[kind][0]} п.{port}" if port else "перемычка"


@dataclass(frozen=True)
class Measure:
    """One piece of the kit in its place. `genders` — of the piece itself; of a thru — on the side of port 1 and of port 2."""
    kind: str                         # S2VNA's type: OPEN, SHORT, LOAD, THRU
    port: int                         # 1, 2; 0 — a thru between the ports
    genders: tuple[str, ...]
    torque: str
    definition: dict | None = None    # S2VNA's description, once the agent has read the kit

    @property
    def key(self) -> str:
        return f"{self.kind.lower()}_p{self.port}" if self.port else "thru"

    @property
    def target(self) -> str:
        return f"port{self.port}" if self.port else "thru"

    @property
    def mark(self) -> str:
        return MARKS[(self.kind, *self.genders)]

    @property
    def name(self) -> str:
        """As the tag on the piece says it: «ХХ розетка»."""
        ends = " – ".join(GENDERS[gender] for gender in self.genders)
        return f"{MEASURES[self.kind][0] if self.port else JUMPER} {ends}"

    @property
    def short(self) -> str:
        return short_name(self.kind, self.port)

    @property
    def label(self) -> str:
        return f"{self.name}, {self.mark}, {f'порт {self.port}' if self.port else 'между портами'}"


def measures(planes: Sequence[PortPlane]) -> tuple[Measure, ...]:
    """The seven pieces the check takes at these calibration planes, in the order of connection. Each mates the connector it
    is screwed on: a plug takes a socket (СТО изм. 3, 14.8.1). `planes` — of ports 1 and 2."""
    genders, torques = [], []
    for port, plane in enumerate(planes, start=1):
        face = plane.interface
        if face is None:
            raise ProductionValidationError(f"Порт {port}: в карточке {plane.number} не указаны разъёмы — неизвестно, какую "
                                            f"меру {bench.KIT_LABEL} на него ставить")
        if face.series not in ("3.5mm", "SMA"):
            raise ProductionValidationError(f"Порт {port}: у {plane.number} разъём {face.series}, меры {bench.KIT_LABEL} — "
                                            "3,5 мм, к нему они не подходят")
        genders.append("female" if face.body == "вилка" else "male")
        torques.append(bench.TORQUE_SMA if face.series == "SMA" else bench.TORQUE_PRECISION)
    return tuple(Measure(kind, port, (genders[port - 1],), torques[port - 1]) if port else Measure(kind, 0, tuple(genders), _between(torques))
                 for kind, port in bench.KIT_ORDER)


def _between(torques: Sequence[str]) -> str:
    """The wrench for what stands between the ports: one number, or one for each port when their joints differ (СТО прил. Б)."""
    return torques[0] if torques[0] == torques[1] else f"порт 1 — {torques[0]}, порт 2 — {torques[1]}"


def described(kit: Sequence[Measure], standards: Sequence[Mapping], selection: Mapping[str, str]) -> tuple[Measure, ...]:
    """The same pieces with S2VNA's description of each. `selection` — a description named by hand, by the key of the piece
    (`OPEN_1` … `THRU`): needed only when the labels of the kit in S2VNA were changed."""
    return tuple(replace(measure, definition=_definition(measure, standards, selection)) for measure in kit)


def _definition(measure: Measure, standards: Sequence[Mapping], selection: Mapping[str, str]) -> dict:
    found = [dict(standard) for standard in standards if standard["type"] == measure.kind]
    key = f"{measure.kind}_{measure.port}" if measure.port else measure.kind
    if (chosen := selection.get(key)) is not None:
        named = [standard for standard in found if standard.get("label") == chosen]
        if len(named) != 1:
            raise ProductionValidationError(f"Мера «{chosen}» для {key} не найдена в наборе (или не единственная)")
        return named[0]
    said = [(standard, _says(measure, standard.get("label") or "")) for standard in found]
    fits = [standard for standard, is_it in said if is_it] or [standard for standard, is_it in said if is_it is None]
    if len(fits) == 1:
        return fits[0]
    labels = ", ".join(standard.get("label") or "без названия" for standard in fits or found)
    if not fits:
        raise ProductionValidationError(f"В наборе {bench.KIT_LABEL} в S2VNA нет описания меры «{measure.name}»"
                                        + (f": есть {labels}" if labels else ""))
    raise ProductionValidationError(f"В наборе {bench.KIT_LABEL} в S2VNA несколько описаний меры «{measure.name}»: {labels} — "
                                    "верните набору заводские названия мер (-M- вилка, -F- розетка)")


def _says(measure: Measure, label: str) -> bool | None:
    """Does S2VNA's label name this very piece? None — it does not say which."""
    if not measure.port:
        found = SAID_THRU.search(label)
        return None if found is None else found[0].upper() == measure.mark.split("-")[0]
    found = SAID.search(label)
    return None if found is None else found[1].upper() == LETTERS[measure.genders[0]]


# ---- the 21 connections and the one repeat -------------------------------------------------------------------------------

@dataclass(frozen=True)
class Series:
    """Three connections of one piece, turned by 120° between them. `again` — the repeat of 14.8.2: both series stay, this
    one decides."""
    measure: Measure
    again: bool
    rows: tuple     # its accepted connections, in order

    @property
    def done(self) -> bool:
        return len(self.rows) == bench.REPEATS

    @property
    def ratio(self) -> float | None:
        """The share of the tolerance its worst connection takes, once all three are made; over 1 — the piece is out."""
        return self.rows[-1].result["ratio"] if self.done else None

    @property
    def out(self) -> bool:
        """Is the piece out by the connections made so far? One of the three is enough (14.8.1)."""
        return bool(self.rows) and is_out(self.rows)


def series_of(kit: Sequence[Measure], rows: Sequence, again: Collection[str] = ()) -> list[Series]:
    """The series of a check in the order they are made. `again` — the places (`Measure.key`) of the piece that is taken once
    more: in each its second series stands right after the first."""
    found = []
    for measure in kit:
        for repeated in (False, True) if measure.key in again else (False,):
            own = [row for row in rows if (row.target, row.standard) == (measure.target, measure.kind)
                   and bool(row.result.get("again")) == repeated]
            found.append(Series(measure, repeated, tuple(sorted(own, key=lambda row: row.connection_no))))
    return found


def upcoming(series: Sequence[Series]) -> tuple[Series, int] | None:
    """What is connected next: (series, connection number); None — everything is measured."""
    return next(((one, len(one.rows) + 1) for one in series if not one.done), None)


def deciding(series: Sequence[Series]) -> list[Series]:
    """One series a place: the repeated one where there is one."""
    return list({one.measure.key: one for one in series}.values())


def kit_phases(series: Sequence[Series]) -> list[dict]:
    """The connections as the screen lists them: all 21 from the start, three more in each place of a repeated piece."""
    return [dict(key=one.measure.key, label=one.measure.label + (" — повтор" if one.again else ""), target=one.measure.target,
                 standard=one.measure.kind, port=one.measure.port, definition=one.measure.definition, connection_no=number,
                 connections_total=bench.REPEATS, piece=one.measure.name, mark=one.measure.mark, torque=one.measure.torque,
                 again=one.again, row=one.rows[number - 1] if number <= len(one.rows) else None)
            for one in series for number in range(1, bench.REPEATS + 1)]


def is_out(rows: Sequence) -> bool:
    """Any of the accepted connections of one series is out of tolerance; the third may be still to come."""
    if (worst := rows[-1].result.get("ratio")) is not None:   # of the connections made so far
        return worst > 1
    return any((row.result.get("result_text") or "").endswith("не годен") for row in rows)   # made before #1616: in words only


def out_of_tolerance(series: Sequence[Series]) -> list[Series]:
    """The pieces a repeat may be asked for: all three connections are made, one of them is out."""
    return [one for one in deciding(series) if one.ratio is not None and one.ratio > 1]


def repeat_problem(series: Sequence[Series], key: str) -> str:
    """Why the piece in this place may not be taken once more now; '' — it may, and wherever it is out. СТО изм. 3, 14.8.2:
    one piece, once a check, all three connections, when it went out of tolerance because it was connected wrong. The piece
    is the physical one: between two plugs the same open goes on both ports, and its dirt is seen on both. The only repeat is
    not given where it can no longer help: another piece is out by its first connection already, or this very one at the other
    port, where its three connections are still being made."""
    if any(one.again for one in series):
        return "Повторить можно одну меру и один раз за проверку (СТО 14.8.2) — проведите проверку заново"
    one = next((found for found in series if found.measure.key == key), None)
    if one is None:
        return "Такой меры в проверке нет"
    if one.ratio is None:
        return f"{one.measure.label}: сначала снимите все три подключения"
    if one.ratio <= 1:
        return f"{one.measure.label}: в допуске — повторять незачем"
    out = [found for found in series if found.out]
    pieces = {found.measure.mark: found.measure.name if found.measure.port else found.measure.short for found in out}
    if len(pieces) > 1:
        return (f"Вне допуска: {', '.join(pieces.values())}. Повторить можно только одну меру (СТО 14.8.2) — "
                "проведите проверку заново")
    begun = next((found for found in out if not found.done), None)
    return f"{begun.measure.label}: сначала снимите все три подключения" if begun else ""


def piece_view(places: Sequence[Series]) -> dict:
    """The piece that is taken once more and where: «СН розетка, 6650F27-LF, порты 1 и 2»."""
    first = places[0].measure
    return dict(measure=first.key, places=[one.measure.key for one in places],
                label=first.label if len(places) == 1 else f"{first.name}, {first.mark}, порты 1 и 2")


def out_text(rows: Sequence) -> str:
    """The accepted connections of one series in words when they are out of tolerance: «ХХ п.1, повтор — Δ отражения 0,8 дБ при
    пределе 0,61 дБ»; '' — they are not. A series left unfinished counts too: one connection out is enough (14.8.1)."""
    if not is_out(rows):
        return ""
    last, kind = rows[-1].result, rows[-1].standard
    if last.get("ratio") is not None:
        symbol, unit = DEVIATIONS.get(kind, ("Δ отражения", " дБ"))
        deviation, limit = _apart(last["deviation"], last["limit"])
        said = f"{symbol} {deviation}{unit} при пределе {limit}{unit}"
    else:
        said = next(row.result["result_text"] for row in rows if (row.result.get("result_text") or "").endswith("не годен"))
    port = int(rows[-1].target[-1]) if rows[-1].target != "thru" else 0
    return f"{short_name(kind, port)}{', повтор' if last.get('again') else ''} — {said}"


def _apart(deviation: float, limit: float) -> tuple[str, str]:
    """A deviation and its limit in words, three digits each; over the limit — as many as tell them apart: «0,0351» and «0,035»."""
    digits = 3
    while digits < 6 and deviation > limit and number_text(deviation, digits) == number_text(limit, digits):
        digits += 1
    return number_text(deviation, digits), number_text(limit, digits)


def share_text(share: float) -> str:
    """A share of the tolerance in words: «0,42», «1,31»; next to the limit with as many digits as tell it from the limit: 1,004
    and 1,0004 are out and never read «1» (the screens go by the same rule, `toleranceShare`)."""
    digits = 2
    while digits < 6 and number_text(share, digits) == "1":
        digits += 1
    return number_text(share, digits)


def journal_note(series: Sequence[Series], reason: str = "", left_out: Sequence[str] = ()) -> str:
    """The shares of the tolerance for the journal (В.1); of a repeated piece — both series of each place and the reason; then
    what was out of tolerance and is not of this check (`left_out`)."""
    first = {one.measure.key: one.ratio for one in series if not one.again}
    shares = "; ".join(f"{one.measure.short} {share_text(one.ratio)}"
                       + (f" (повтор, первая серия {share_text(first[one.measure.key])})" if one.again else "")
                       for one in deciding(series))
    return (f"Доля допуска по мерам: {shares}" + (f". Причина повтора: {reason}" if reason else "")
            + (f". Вне допуска до этой проверки: {'; '.join(left_out)}" if left_out else ""))


# ---- the checks on the bench: start, the next connection, the verdict ---------------------------------------------------

FLEX_PHASES = (("load_p1", "LOAD на кабеле порта 1, кабель изгибается", "port1"),
               ("load_p2", "LOAD на кабеле порта 2, кабель изгибается", "port2"),
               ("thru_memory", "Перемычка, кабели в рабочем положении — графики запоминаются", "thru"),
               ("thru_flex", "Перемычка, кабели изогнуты", "thru_bent"))
REFERENCE = "reference"   # the mode of a weekly run that takes a new curve
OF_A_CURVE = and_(VnaBenchItemRow.kind == "control_standard", VnaBenchItemRow.result["mode"].as_string() == REFERENCE)   # a connection of one
LIMITS_NOTE = "Пределы предварительные — до сверки на стенде"   # of the three checks alike; goes when СТО изм. 3 is signed
FLEX_DROPPED = "Шевеление кабелей отменено владельцем (26.11.2026): после калибровки АКМ оно не нужно"
NEWER_CHECK = "После этой проверки начата новая — продолжайте её"
HOLDS = {name: f"Идёт {what}: сначала закончите её" for name, what in (
    ("control_standard", "еженедельная проверка ВАЦ"), ("kit_standards", "ежемесячная проверка ВАЦ"), (REFERENCE, "съёмка эталонной кривой"))}
PRESSED = "pressed"   # a step of «Измерить» in a check: the calibration it was pressed under
PRESS = "check_press"   # the snapshot: the last «Измерить» or «Повторить» of a check — id, step, run_id, kind, piece (`note_the_press`)
REMOVED = "production.vna_check_piece_removed"
KIT_AGENT = "2.16.1"   # an older one drops the short S2VNA answers for as «SHOR»: the kit would look broken
FIX_THE_CARD = "Исправьте карточку или закройте сеанс"
ABANDONED = "production.vna_check_abandoned"
OTHER_WINDOW = ("Эталонную кривую снимают в новом окне стенда: между подключениями переход отключают и поворачивают на 120°. "
                "Обновите страницу (F5) и продолжите в нём")


class CheckInput(Version):
    kind: Literal["flex", "weekly", "monthly"]
    mode: Literal["compare", "reference"] = "compare"                # weekly: against the curve in force, or to take a new one
    instrument_id: UUID | None = None                                # the 6650F27 card; default — the only one. Weekly: the appointed
    label: str = Field(default=bench.KIT_LABEL, min_length=1, max_length=64)
    selection: dict[str, str] = Field(default_factory=dict, max_length=7)   # OPEN_1 … THRU → label, when S2VNA's do not tell


class NextInput(Version):
    """`mode` — said by a window that knows what a new curve asks of the person between its connections."""
    mode: Literal["reference"] | None = None


class RemovedInput(Version):
    """`press` — the one the window shows the piece of (`on_cables`): the word speaks of nothing that was pressed after it."""
    press: str = Field(min_length=1, max_length=64)


class RepeatInput(Version):
    measure: str = Field(min_length=1, max_length=16)                # a place where the piece is out: open_p1 … thru
    reason: str = Field(min_length=1, max_length=CONFIRMATION_REASON_MAX)


def _session_planes(uow, row) -> list[PortPlane]:
    """Where the session is calibrated, by the one rule of the bench (`vna_port_adapters.port_planes`)."""
    parts = [part for cable in row.snapshot["cables"] for part in (cable, cable.get("port_adapter")) if part]
    return _planes(row, _rf_of(uow, {row.instrument_id, *(UUID(part["instrument_id"]) for part in parts)}))


def _kit_series(uow, row, run, rows, commands) -> list[Series]:
    """The pieces of a monthly check with the connections made of each (`rows` — of one calibration)."""
    kit = measures(_session_planes(uow, row))
    read = next((c for i, s in _run_steps(row, run["run_id"]) if s["op"] == "read_kit"
                 for c in [_command_for(commands, i)] if c is not None and c.status == "done"), None)
    if read is not None:
        kit = described(kit, read.result["standards"], run.get("selection") or {})
    return series_of(kit, rows, _repeat_asked(row, run, rows).get("places") or ())


def _repeats(row, run) -> list[dict]:
    """Every repeat asked for in this check, in order: at most one under each calibration, none is ever overwritten."""
    return (row.snapshot.get("kit_repeats") or {}).get(run["run_id"]) or []


def _repeat_asked(row, run, rows) -> dict:
    """The repeat in force. It belongs to the calibration of its series: replaced before all its connections are made, the
    calibration takes the repeat with it."""
    current = str(row.calibration_check_id)
    under = _calibration_of(rows) if rows else current
    asked = next((one for one in _repeats(row, run) if one["check_id"] == under), None)
    if asked is None:
        return {}
    made = sum(bool(it.result.get("again")) for it in rows)
    whole = made == bench.REPEATS * len(asked["places"])
    return asked if whole or under == current else {}


def _phases(uow, row, run, rows, commands) -> list[dict]:
    """What is connected in this check, in order, each with its accepted measurement among `rows` (`row`; None — to come)."""
    if run["kind"] == "kit_standards":
        return kit_phases(_kit_series(uow, row, run, rows, commands))
    return _single_phases(run, rows)


def _single_phases(run, rows) -> list[dict]:
    """The bend check and the weekly one: each place is swept once."""
    if run.get("mode") == REFERENCE:
        return [dict(key="si009", label=f"Контрольный переход {run['number']}", target="dut", standard=None, port=None, connection_no=number,
                     connections_total=bench.REPEATS, row=next((it for it in rows if it.connection_no == number), None))
                for number in range(1, bench.REPEATS + 1)]
    places = FLEX_PHASES if run["kind"] == "flex" else (("si009", f"Контрольный переход {run['number']}", "dut"),)
    return [dict(key=key, label=label, target=target, standard=None, port=None, connection_no=None, connections_total=None,
                 row=next((it for it in rows if it.target == target), None)) for key, label, target in places]


def _series_rows(row, rows):
    """The rows that count: a whole check (bend, monthly, a new curve) is made under one calibration — an unfinished check whose
    calibration was replaced starts again from its first phase, so its journal row covers every standard."""
    return _open_series(rows, row.calibration_check_id, any(_ends(r) for r in rows))


def _ends(item) -> bool:
    """The connection the check is over with: its row of the journal is written, or the curve is measured — or cannot be."""
    return bool(item.result.get("check_id") or item.result.get("curve_measured") is not None)


def _check_view(uow, row, run, all_runs, items, commands, holds: str | None = None, on_cables: dict | None = None):
    """`holds` — this check has begun and is gone on with: the window leads to it (`holding`). `on_cables` — its piece was connected last and
    may be there still, whether the check goes on or not: what to take off before an item is measured (`on_the_cables`), and the press
    the word of the operator is then of."""
    made = [it for it in items if str(it.run_id) == run["run_id"]]
    rows = _series_rows(row, made)
    busy = any(c.status in ("pending", "claimed") for c in commands if c.expected_step < len(row.steps)
               and (row.steps[c.expected_step].get("item") or {}).get("run_id") == run["run_id"])
    monthly, weekly = run["kind"] == "kit_standards", run["kind"] == "control_standard"
    wrench = _between([bench.TORQUE_SMA if plane.interface is not None and plane.interface.series == "SMA" else bench.TORQUE_PRECISION
                       for plane in _session_planes(uow, row)]) if weekly else None
    # While the agent sets the screen or reads the kit nothing is connected yet.
    sweeping = busy and any(s["op"] == "capture" for s in row.steps[row.step:])
    series, broken = [], ""
    try:
        series = _kit_series(uow, row, run, rows, commands) if monthly else []
        phases = kit_phases(series) if monthly else _single_phases(run, rows)
    except ProductionValidationError as error:   # the labels in S2VNA, or a card of the stand changed since the check began
        phases, broken = [], f"{error}. {FIX_THE_CARD}"
    finals = [it for it in rows if _ends(it)]
    view, current = [], True
    for phase in phases:
        done = phase["row"]
        if done is not None:
            status = "failed" if done.verdict == "fail" or done.result.get("within") is False else "passed"
            text = done.result.get("result_text")
        else:
            status, text = ("running" if sweeping else "pending") if current else "pending", None
            current = False
        view.append(dict(key=phase["key"], label=phase["label"], status=status, connection_no=phase["connection_no"],
                         connections_total=phase["connections_total"], result_text=text,
                         **({name: phase[name] for name in ("piece", "mark", "torque", "again")} | _shares(done)
                            if monthly else _weekly_numbers(done) | {"torque": wrench} if weekly else {})))
    finished = bool(finals) and (run.get("mode") == REFERENCE   # connections that disagree end it before the third
                                 or all(phase["row"] is not None for phase in phases))   # a piece may be taken once more after it
    # The check's verdict is its journal row's (every standard / phase), never the last phase's own.
    status = (("passed" if finals[-1].result.get("check_passed", finals[-1].result.get("curve_measured")) else "failed") if finished
              else ("running" if busy else "pending"))
    refusal = None
    if not finished and not busy:
        refusal = _refusal(row, run, all_runs)
        if refusal is None and broken:
            refusal = dict(code="kit_choice", message=broken)
        if refusal:
            status = "refused"
    started = next((c.created_at for c in commands if c.expected_step >= run["first_step"]), row.updated_at)
    said = finals[-1].result if finished else {}
    approved, text = None, said.get("check_text") or said.get("result_text")
    if said.get("curve_measured"):
        approved, text = _measured_curve(uow, row, run, finals[-1])
    # A new curve goes by its own name: a window that does not know it (the old one, a page opened before the release) must not take
    # its result for a passed weekly check, nor go on with it (`check_next`).
    kind = REFERENCE if run.get("mode") == REFERENCE else CHECK_NAMES[run["kind"]]
    return dict(id=run["run_id"], version=row.version, kind=kind, status=status, phases=view,
                result_text=text, refusal=refusal, holds=holds, on_cables=on_cables, limits_note=LIMITS_NOTE if monthly or weekly else "",
                started_at=started, finished_at=finals[-1].created_at if finished else None,
                **({"journaled": bool(finals), **_repeat_view(row, run, made, rows, series)} if monthly
                   else dict(mode=run.get("mode") or "compare", number=run["number"], approved=approved,
                             shared=run.get("stand_use") == "shared") if weekly else {}))


def _shares(done) -> dict:
    """`share` — of the tolerance this connection takes (1 is the limit); `worst` — the largest of its series so far: the share and
    what was compared, in words. Both None for a connection to come and for one made before 23.12.2026, which kept its text alone."""
    result = done.result if done is not None else {}
    if result.get("share") is None:
        return dict(share=None, worst=None)
    return dict(share=result["share"], worst=dict(share=result["ratio"], text=compared_text(
        done.standard, result["deviation"], result["limit"], result["ratio"])))


def _weekly_numbers(done) -> dict:
    """The worst deviations of this connection and their limits, as the window shows them; None — not compared with anything.
    `reversed` — out of the limits as it stands and within them with its ends swapped: it went on the other way round."""
    result = done.result if done is not None else {}
    return {name: result.get(name) for name in WEEKLY_VALUES} | {"reversed": bool(result.get("reversed"))}


def _measured_curve(uow, row, run, last) -> tuple[bool | None, str]:
    """What became of a measured curve, for the window: True — approved, False — waits, None — nobody waits for it any more. The words
    kept with its connection are of the moment it was measured."""
    if last.recorded_file_id is not None:
        return True, "кривая снята и утверждена"
    standard = VnaControlRepository(uow.session).active(row.instrument_id)
    if standard is None or str(standard.id) != run["standard_id"]:
        return None, "кривая снята, но контрольный переход с тех пор сменили"
    return False, last.result["check_text"]


def _last_monthly(row) -> str | None:
    """Only the last monthly check goes on: an older one, finished later, would speak over what the newer one has found."""
    return next((run["run_id"] for run in reversed(_runs(row)) if run["kind"] == "kit_standards"), None)


def _goes_on(row, run) -> bool:
    """May this check still be gone on with? A monthly one — until a newer monthly one is begun: the others do not take its place. A
    weekly one and a new curve — while no check was begun after it: the person was told that what is taken of it is given up."""
    if run["kind"] == "kit_standards":
        return _last_monthly(row) == run["run_id"]
    return [one["run_id"] for one in _runs(row) if one["kind"] in CHECK_NAMES][-1:] == [run["run_id"]]


def _unspoken(made) -> list:
    """Of the connections made in a check, in order — those no verdict speaks of: taken since the last one it was over with."""
    return made[next((n for n in range(len(made), 0, -1) if _ends(made[n - 1])), 0):]


def _pressed_last(row, run, made, commands) -> int | None:
    """The step of the last «Измерить» in this check under the calibration in force that no verdict covers: its piece, or the control
    adapter, stood between the cables then, whatever became of the sweep — taken, lost, left behind, refused. None — nothing was
    connected in it yet, it is over, or the ACM has been on the cables since."""
    current, at = str(row.calibration_check_id), {one.id: one.expected_step for one in commands}
    over = max((at[one.command_id] for one in made if _ends(one)), default=-1)
    pressed = [index for index, step in _run_steps(row, run["run_id"]) if step.get(PRESSED) == current]
    taken = [at[one.command_id] for one in made if _calibration_of([one]) == current]   # a step before 24.12.2026 does not say it
    return max((index for index in (*pressed, *taken) if index > over), default=None)


def holding(row, items, commands, stated: int) -> dict | None:
    """The check the window leads to: begun, not over, not given up — and of two such ones the last one pressed. Not one nobody has pressed
    «Измерить» in: it may have been begun by mistake; nor one whose piece the operator has taken off since (`stated`) to go to his items."""
    found = []
    for run in _runs(row):
        if run["kind"] in HOLDS and _goes_on(row, run):
            last = _pressed_last(row, run, [one for one in items if str(one.run_id) == run["run_id"]], commands)
            if last is not None and last >= stated:
                found.append((last, run))
    return max(found, key=lambda one: one[0])[1] if found else None


def hold_text(run) -> str:
    return HOLDS[REFERENCE if run.get("mode") == REFERENCE else run["kind"]]


class OnCables(NamedTuple):
    """`press` — the last one of a check: this piece was connected for it (`note_the_press`). `stated` — the operator has cleared the cables of
    all steps before this one."""
    press: dict
    stated: int

    @property
    def said(self) -> tuple[str, str]:
        """What it is, and what to take off: «ВО.004», «мера КЗ розетка 6650F27-DF» / «меру …»."""
        piece = self.press["piece"]
        if self.press["kind"] == "control_standard":
            return piece, piece
        if piece.startswith(JUMPER):
            return piece.replace(JUMPER, "перемычка", 1), piece.replace(JUMPER, "перемычку", 1)
        return f"мера {piece}", f"меру {piece}"

    @property
    def view(self) -> dict:
        """For the window: what to do, and what it says back once that is done (`piece_removed`)."""
        return dict(text=f"Снимите {self.said[1]} с кабелей", press=self.press["id"])

    @property
    def refusal(self) -> str:
        """Before a sweep: what to do first."""
        it = "его" if self.press["kind"] == "control_standard" else "её"
        return f"На кабелях может стоять {self.said[0]} (проверка ВАЦ). Снимите {it} и подтвердите"

    @property
    def dropped(self) -> str:
        """Of a sweep that was made all the same: why nothing was recorded. It stays true once the piece is off."""
        return f"Замер не записан: на кабелях {'мог' if self.press['kind'] == 'control_standard' else 'могла'} стоять {self.said[0]} (проверка ВАЦ)"


def on_the_cables(uow, row) -> OnCables | None:
    """The one fact items wait for: true since any «Измерить» or «Повторить» of a check — accepted, refused, its sweep taken, lost or left
    behind; false again only when the operator says that this very piece is off, or by a new calibration: the ACM was calibrated since,
    in its place. That the check is over, begun anew, given up for another one or annulled says nothing of the cables."""
    press = row.snapshot.get(PRESS)
    if press is None or press["step"] <= _acm_last(row):
        press = _taken_last(uow, row)
    if press is None:
        return None
    said = [told.details for told in uow.audit.for_aggregate(row.instrument_id, (REMOVED,)) if told.details["session_id"] == str(row.id)]
    if any(one.get("press") == press["id"] for one in said):
        return None
    return OnCables(press, max((one["steps"] for one in said), default=0))


def _acm_last(row) -> int:
    """The step the ACM was calibrated at last: it stood between the cables then. −1 — not yet in this session."""
    return max((index for index, step in enumerate(row.steps[:row.step]) if step["op"] == "acm_calibrate"), default=-1)


def _taken_last(uow, row) -> dict | None:
    """The last connection taken of a check that was begun before 24.12.2026, when a press was not put on record: its command stands for it."""
    runs = {run["run_id"]: run for run in _runs(row) if run["kind"] in CHECK_NAMES}
    if not runs:
        return None
    at = {one.id: one.expected_step for one in _commands(uow, row)}
    taken = [one for one in VnaSessionRepository(uow.session).items(row.id)
             if str(one.run_id) in runs and _calibration_of([one]) == str(row.calibration_check_id)]
    if not taken:
        return None
    last = max(taken, key=lambda one: at[one.command_id])
    run = runs[str(last.run_id)]
    return dict(id=str(last.command_id), run_id=run["run_id"], kind=run["kind"],
                piece=_piece_name(run, row.steps[at[last.command_id]].get("item") or {}))


def _piece_name(run, phase) -> str:
    """What is connected in this phase, as the tag on it says: «ВО.004», «КЗ розетка 6650F27-DF»."""
    if run["kind"] == "control_standard":
        return run["number"]
    if run["kind"] == "flex":   # an old session: a load or the thru, no card tells which
        return "проверки кабелей"
    return " ".join(filter(None, (phase.get("piece"), phase.get("mark")))) or f"набора {run['number']}"


def refuse_a_piece(uow, row) -> None:
    """Before an item is measured (`_gates`) or its lost sweep repeated, whatever window asks and whatever check goes on or not."""
    if (found := on_the_cables(uow, row)) is not None:
        raise Refusal("check_piece", found.refusal)


def note_the_press(factory, session_id: UUID, principal, check_id: str | None, *, admin_ok: bool = False) -> None:
    """«Измерить» or «Повторить» of a check, before the server looks at the request: its piece has been connected already and stands between
    the cables whatever the answer is going to be — taken, refused for any reason, or none at all. A write of its own under the lock of
    the session; the version stays, so a command of the instrument is not disturbed. Where it cannot be made the request fails with it,
    and nothing has begun. Without `check_id` («Повторить» of a page that does not say it) — of the check whose step stands lost, if any."""
    with _refusals(), factory() as uow:
        repository, row = VnaSessionRepository(uow.session), _owned(uow, session_id, principal, admin_ok=admin_ok)
        lost = _lost_object(row) or {}
        key = check_id or (lost["run_id"] if lost.get("kind") in CHECK_NAMES else None)
        if not any(run["run_id"] == key and run["kind"] in CHECK_NAMES for run in _runs(row)):
            return
        row = repository.hold(session_id)
        if row.state in TERMINAL:
            return
        run = next(one for one in _runs(row) if one["run_id"] == key)
        try:
            phases = _phases(uow, row, run, _series_rows(row, repository.items(row.id, key)), _commands(uow, row))
        except (Refusal, *JUDGE_ERRORS):   # a card of the stand has changed: no one can tell which piece it was; that it was one is enough
            phases = []
        phase = next((one for one in phases if one["row"] is None), phases[-1] if phases else {})
        row.snapshot = {**row.snapshot, PRESS: dict(id=str(uuid4()), step=row.step, run_id=key, kind=run["kind"], piece=_piece_name(run, phase))}
        uow.commit()


def _repeat_view(row, run, made, rows, series: list[Series]) -> dict:
    """14.8.2: the piece that may be taken once more now, and the one that is — by whose word and why; `dropped` — the repeats a new
    calibration has ended: their connections stay in the base (`made` — all of this check), out of the count, not out of sight."""
    out, again, asked = out_of_tolerance(series), [one for one in series if one.again], _repeat_asked(row, run, rows)
    may = (out and row.state == "ready" and _last_monthly(row) == run["run_id"] and _under_current(row, rows)
           and not repeat_problem(series, out[0].measure.key))
    places = {one.measure.key: one for one in series}

    def said(one, where) -> dict:
        return dict(piece_view(where), **{key: one[key] for key in ("reason", "by", "at")})
    dropped = [dict(said(one, [places[key] for key in one["places"]]),
                    made=sum(bool(it.result.get("again")) and _calibration_of([it]) == one["check_id"] for it in made))
               for one in _repeats(row, run) if one is not asked and places.keys() >= {*one["places"]}]
    return dict(can_repeat=piece_view(out) if may else None, repeated=said(asked, again) if again else None, dropped=dropped)


def _left_out(uow, row, own: Collection[UUID], now: datetime) -> list[str]:
    """Every series out of tolerance no row of the journal speaks of: made since the last monthly row of this VNA in a check that
    was never finished — its calibration was replaced, or another check was begun instead, in this session or a later one. A new
    calibration is a new basis and gives the repeat anew; what was measured before it does not disappear (23.12.2026).
    `own` — the series (`group_id`) of the check that writes its row."""
    check, item = VnaCheckRow, VnaBenchItemRow
    written = uow.session.scalar(select(func.max(check.recorded_at)).where(
        check.instrument_id == row.instrument_id, check.kind == "kit_standards"))
    query = select(item).join(VnaSessionRow, VnaSessionRow.id == item.session_id).where(
        VnaSessionRow.instrument_id == row.instrument_id, item.kind == "kit_standards", item.group_id.not_in(own))
    series: dict[UUID, list] = {}
    for made in uow.session.scalars((query if written is None else query.where(item.created_at > written))
                                    .order_by(item.created_at, item.connection_no)):
        series.setdefault(made.group_id, []).append(made)

    def moment(value) -> str:
        return f"{shop_moment(bench.aware(value, now)):%d.%m.%Y %H:%M}"
    found = []
    for rows in series.values():
        if said := out_text(rows):
            replaced = _calibration_of(rows) != str(row.calibration_check_id)
            found.append(f"{said}, {moment(rows[-1].created_at)}, "
                         + (f"до калибровки от {moment(row.calibrated_at)}" if replaced else "в незаконченной проверке"))
    return found


def _left_unfinished(uow, repository, row, now: datetime, kind: str) -> list[dict]:
    """What the check that is begun now (`kind`) leaves behind for good, for the audit: the last weekly check or capture of a curve, and
    the last monthly check when a monthly one is begun (`_goes_on`) — what was pressed in them that no verdict covers. Each attempt —
    the connections under one calibration — is said once: one that a calibration has ended was said then (`tell_what_ends`). The
    last check may be of another session, closed in the middle of it: nobody goes on from it either, and it is that session's, of the
    person who was making it — not of the one who begins the new one."""
    item, found = VnaBenchItemRow, []
    said = {(one.details.get("check_id"), one.details.get("calibration_id")) for one in uow.audit.for_aggregate(row.instrument_id, (ABANDONED,))}
    for family in ("control_standard", *(["kit_standards"] if kind == "kit_standards" else [])):
        session, run = row, next((one for one in reversed(_runs(row)) if one["kind"] == family), None)
        if run is None:
            last = uow.session.scalar(
                select(item).join(VnaSessionRow, VnaSessionRow.id == item.session_id).join(VnaCommandRow, VnaCommandRow.id == item.command_id)
                .where(VnaSessionRow.instrument_id == row.instrument_id, item.kind == family)
                .order_by(item.created_at.desc(), VnaCommandRow.expected_version.desc()).limit(1))
            if last is None:
                continue
            session, run = uow.session.get(VnaSessionRow, last.session_id), dict(run_id=str(last.run_id), kind=family, mode=last.result.get("mode"))
        elif not _goes_on(row, run):
            continue   # given up before, and said then
        made, attempts = repository.items(session.id, run["run_id"]), {}
        for one in _unspoken(made):
            attempts.setdefault(_calibration_of([one]), []).append(one)
        if session is row and _pressed_last(row, run, made, _commands(uow, row)) is not None:
            attempts.setdefault(str(row.calibration_check_id), [])
        found += [_cut_short(session, run, taken, now, calibration_id=under, new_session_id=str(row.id)) for under, taken in attempts.items()
                  if not {(run["run_id"], under), (run["run_id"], None)} & said]
    return found


def tell_what_ends(uow, repository, row, now: datetime) -> None:
    """The calibration in force is over: a new one has begun, the temperature has gone, «Кор» was lost. What was connected under it does
    not count any more, and its piece is off the cables: the ACM is there. Said at that moment and not when somebody begins
    another check: the check itself goes on, from its first connection."""
    items, commands, under = repository.items(row.id), _commands(uow, row), str(row.calibration_check_id)
    for run in _runs(row):
        made = [one for one in items if str(one.run_id) == run["run_id"]]
        if run["kind"] in HOLDS and _goes_on(row, run) and _pressed_last(row, run, made, commands) is not None:
            taken = [one for one in _unspoken(made) if _calibration_of([one]) == under]
            uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=row.instrument_id, event_type=ABANDONED, actor=_actor(row.snapshot), occurred_at=now,
                                     details=_cut_short(row, run, taken, now, calibration_id=under, because="calibration")))


def _cut_short(session, run, taken, now: datetime, **more) -> dict:
    """One attempt nobody goes on from: how many connections were taken (`taken`) and what they had shown. A capture shows it after its
    second connection already: begun anew until it looks well, it must not pass for the first one."""
    if run["kind"] == "kit_standards":
        series: dict[UUID, list] = {}
        for one in taken:
            series.setdefault(one.group_id, []).append(one)
        shown = dict(out=[said for one in series.values() if (said := out_text(one))])
    elif run.get("mode") == REFERENCE:
        shown = dict(kind=REFERENCE, seen=[f"подключение {one.connection_no} — {one.result['result_text']}" for one in taken if one.connection_no > 1])
    else:
        shown = dict(kind=CHECK_NAMES[run["kind"]])
    if taken:
        shown["last_at"] = as_utc(bench.aware(taken[-1].created_at, now)).isoformat()
    return dict(session_id=str(session.id), check_id=run["run_id"], operator=session.snapshot["operator"]["name"], made=len(taken), **shown, **more)


def _journal_choice(uow, principal, row, now, event_type: str, **details) -> None:
    """What was decided about a check besides measuring it: in the audit of the VNA, by the one who has pressed."""
    uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=row.instrument_id, event_type=event_type, actor=principal.actor,
                             occurred_at=now, details={"session_id": str(row.id), **details}))


def _calibration_of(rows) -> str | None:
    return rows[-1].result.get("calibration", {}).get("check_id") if rows else None


def _under_current(row, rows) -> bool:
    return bool(rows) and _calibration_of(rows) == str(row.calibration_check_id)


@dataclass(frozen=True)
class Control:
    """What a weekly run of this session is made with. `curve` — in force; None — a run that takes a new one may do without."""
    standard: VnaControlStandardRow
    card: object
    rf: RfDetails
    planes: tuple[Plane, Plane]
    curve: VnaReferenceCurveRow | None


def refuse_other_grid(row) -> None:
    if row.snapshot["profile_kind"] != "adapter":
        raise Refusal("other_calibration", "Проверки мерами — на сетке «ОТК — переход»; откройте сеанс без КБ")


def _curve_connections(uow, standard: VnaControlStandardRow, curve: VnaReferenceCurveRow | None) -> list[VnaBenchItemRow]:
    """Every connection taken for a curve of this appointment since the one in force, the latest first."""
    item, since = VnaBenchItemRow, curve.taken_at if curve is not None else standard.appointed_at
    return list(uow.session.scalars(
        select(item).join(VnaSessionRow, VnaSessionRow.id == item.session_id).join(VnaCommandRow, VnaCommandRow.id == item.command_id)
        .where(VnaSessionRow.instrument_id == standard.vna_id, OF_A_CURVE, item.instrument_id == standard.adapter_id, item.created_at >= since)
        .order_by(item.created_at.desc(), VnaCommandRow.expected_version.desc())))


def waiting_series(uow, standard: VnaControlStandardRow, curve: VnaReferenceCurveRow | None) -> list[VnaBenchItemRow]:
    """The three connections of the curve that waits for approval: the last attempt of this appointment, if it is whole, agrees
    and was made after the curve in force. An attempt begun later takes the place of the one before, whatever it came to."""
    last = next(iter(_curve_connections(uow, standard, curve)), None)
    if last is None or not last.result.get("curve_measured") or last.recorded_file_id is not None:
        return []
    return [one for one in VnaSessionRepository(uow.session).items(last.session_id, last.run_id) if one.group_id == last.group_id]


def attempts_before(uow, standard: VnaControlStandardRow, curve: VnaReferenceCurveRow | None, waiting: Sequence[VnaBenchItemRow]) -> dict[str, int]:
    """How many times the curve was taken before the one that waits (`waiting`): left unfinished, with connections that disagreed, and
    whole — but taken once more all the same. The second connection already tells how far it is from the first, so whoever approves
    has to know that this one is not the only one. One attempt — the connections under one calibration (`group_id`)."""
    ended: dict[UUID, bool | None] = {}
    for one in _curve_connections(uow, standard, curve):
        if one.recorded_file_id is not None:
            break   # the curve in force, and what was taken before it
        if one.group_id != waiting[0].group_id:
            ended.setdefault(one.group_id, one.result.get("curve_measured"))   # the latest of its connections comes first
    came_to = list(ended.values())
    return dict(abandoned=came_to.count(None), disagreed=came_to.count(False), replaced=came_to.count(True))


def control_of(uow, row, now, mode: str) -> Control:
    """The appointed adapter and its curve for a run of this kind, or why it cannot be begun — in the words the window shows
    before the button is pressed (14.2.3)."""
    repository = VnaControlRepository(uow.session)
    standard = repository.active(row.instrument_id)
    if standard is None:
        raise Refusal("no_control", "Контрольный переход этого ВАЦ не назначен — его назначает суперадминистратор в карточке ВАЦ")
    card, rf = _card(uow, standard.adapter_id)
    if problems := repository.problems(standard):
        raise Refusal("control_unfit", f"Контрольный переход {card.inventory_number}: {'; '.join(problems)} — назначьте другой в карточке ВАЦ")
    planes = _planes_now(uow, row, mode)
    curve = repository.reference(standard.id)
    if mode == REFERENCE:
        if problem := (repository.calibration_problem(row.id, row.calibration_check_id)
                       or VnaCheckRepository(uow.session).reference_basis(row.instrument_id, now)[1]):
            raise Refusal("no_basis", f"Эталонную кривую снять нельзя: {problem}")
    elif curve is None:
        raise Refusal("no_reference", f"Эталонная кривая перехода {card.inventory_number} снята и ждёт утверждения в карточке ВАЦ"
                      if waiting_series(uow, standard, None) else f"У контрольного перехода {card.inventory_number} нет эталонной кривой — снимите её")
    else:
        _refuse_other_planes(curve, planes)
    return Control(standard, card, rf, (planes[0], planes[1]), curve)


def _planes_now(uow, row, mode: str) -> list[Plane]:
    """The connectors of ports 1 and 2 the control adapter goes on, as their cards say it now."""
    planes = []
    for port, plane in enumerate(_session_planes(uow, row), start=1):
        face = plane.interface
        if face is None:
            raise Refusal("other_planes", f"Порт {port}: в карточке {plane.number} не указаны разъёмы")
        # The curve of a plane it cannot stand on is never taken, and a check goes by the planes of its curve.
        if mode == REFERENCE and (face.body != "вилка" or face.series not in ("3.5mm", "SMA")):
            raise Refusal("other_planes", f"Порт {port}: у {plane.number} {_shown(face.label)} — контрольный переход розетка – розетка "
                                          "ставят на вилку 3,5 мм или SMA")
        planes.append(Plane(face.label, UUID(plane.instrument_id)))
    return planes


def _refuse_other_planes(curve: VnaReferenceCurveRow, planes: Sequence[Plane]) -> None:
    if problem := planes_problem([Plane(curve.port1_connector, curve.port1_card_id), Plane(curve.port2_connector, curve.port2_card_id)],
                                 planes):
        raise Refusal("other_planes", f"Эталонная кривая к этому стенду не подходит: {problem}. Верните прежние разъёмы или снимите новую кривую")


def refuse_weekly_sweep(uow, row, run, mode: str | None) -> None:
    """Before every sweep of the weekly check or of a new curve, asked for by «Измерить» or by «Повторить» of a lost one (`run` — then
    its step). A curve goes on only in a window that says it knows one (`mode`). 14.3.4 once more: a card of the stand may have been
    changed since the run was begun. A run of the code before the approved curves names neither its planes nor its curve; the
    journal does not take it anyway."""
    if run.get("mode") == REFERENCE:
        if mode != REFERENCE:
            raise Refusal("other_window", OTHER_WINDOW)
        begun = [Plane(plane["connector"], UUID(plane["card_id"])) for plane in run["planes"]]
        if problem := planes_problem(begun, _planes_now(uow, row, REFERENCE)):
            raise Refusal("other_planes", f"Разъёмы стенда изменились после начала съёмки: {problem}. Верните прежние или снимите кривую заново")
    elif run.get("curve_id"):
        _refuse_other_planes(uow.session.get(VnaReferenceCurveRow, UUID(run["curve_id"])), _planes_now(uow, row, "compare"))


def _weekly_steps(uow, row, profile, payload: CheckInput, now) -> list[dict]:
    """The device read and the screen of a weekly run; its connections follow one by one (`check_next`)."""
    found = control_of(uow, row, now, payload.mode)
    if payload.instrument_id not in (None, found.card.id):
        raise Refusal("not_control", f"Контрольный переход этого ВАЦ — {found.card.inventory_number}: другим проверку не проводят")
    about = dict(instrument_id=str(found.card.id), number=found.card.inventory_number, mode=payload.mode, stand_use=found.standard.stand_use)
    if payload.mode == REFERENCE:
        top = profile.stop_hz
        meta = bench.run("control_standard", **about, standard_id=str(found.standard.id),
                         planes=[dict(connector=plane.connector, card_id=str(plane.card_id)) for plane in found.planes])
    else:
        file = uow.session.get(ProductionInstrumentFileRow, found.curve.file_id)
        reference = read_touchstone(file.content, file.file_name)
        top = reference.frequencies[-1]
        _check_grid(reference, profile, top, "Эталонная кривая", hold=False)
        meta = bench.run("control_standard", **about, curve_id=str(found.curve.id), reference_id=str(file.id),
                         reference=file.file_name, reference_sha256=found.curve.file_sha256)
    screen = bench_screen(_screen(uow, "adapter"), item=item_limits(found.card.inventory_number, found.card.name, found.rf, stop_hz=top))
    return bench.item_steps(profile, screen, None, meta)


@router.post(PREFIX + "/sessions/{session_id}/checks")
def start_check(session_id: UUID, payload: CheckInput, principal: Person, now: Now, factory: Factory):
    def action(uow, repository, row):
        _version(row, payload.version)
        if payload.kind == "flex":
            raise Refusal("invalid", FLEX_DROPPED, 422)
        kind = CHECKS[payload.kind]
        _gates(uow, row, now, kind)
        profile = _profile(row)
        refuse_other_grid(row)
        if kind == "control_standard":
            steps = _weekly_steps(uow, row, profile, payload, now)
        else:
            measures(_session_planes(uow, row))   # a plane no piece can be named for: said before anything is moved
            rf = RfRepository(uow.session)
            if payload.instrument_id is not None:
                card_id = payload.instrument_id
            else:
                kits = [r.id for r in uow.session.scalars(select(ProductionInstrumentRow))
                        if rf.get(r.id).role == "solt_kit" and rf.get(r.id).kit_definition == "6650F27-full"]
                card_id = _one(uow, kits, "Набор мер 6650F27")
            card, card_rf = _card(uow, card_id)
            # Only the full 6650F27 has the passport description the monthly check judges against; an activated
            # SMA-MF06 is also «Набор SOLT» but its standards are the ERP's own measured curves.
            if (card_rf.role, card_rf.kit_definition) != ("solt_kit", "6650F27-full"):
                raise Refusal("station_setup", "Ежемесячная проверка — набором мер 6650F27 (роль «Набор SOLT», "
                                               "состав «6650F27» в карточке)")
            vna_jobs.control_station(uow.session, row.instrument_serial, now, machine_id=row.machine_id, ops={"read_kit"})
            installed = uow.session.get(ScanAgentRow, row.machine_id).version
            if version_tuple(installed) < version_tuple(KIT_AGENT):   # it updates itself between sessions only
                raise Refusal("agent_update", f"На ПК с ВАЦ агент {installed or 'неизвестной версии'}, ежемесячной проверке нужен {KIT_AGENT} "
                                              "или новее. Закройте сеанс — агент обновится, затем начните проверку заново")
            meta = bench.run("kit_standards", instrument_id=str(card.id), number=card.inventory_number, label=payload.label,
                             selection=payload.selection)
            steps = bench.item_steps(profile, bench_screen(_screen(uow, "engineer")), None, meta)
            steps.append(bench.step("read_kit", dict(label=payload.label), item=meta))
        for left in _left_unfinished(uow, repository, row, now, kind):
            _journal_choice(uow, principal, row, now, ABANDONED, **left)
        repository.append(row, steps, now, error="")
    return _act(factory, session_id, principal, now, action, disconnects=True)


@router.post(PREFIX + "/sessions/{session_id}/checks/{check_id}/next")
def check_next(session_id: UUID, check_id: str, payload: NextInput, principal: Person, now: Now, factory: Factory):
    """The operator connected what the current phase says: sweep it (the bend check memorizes the straight thru)."""
    def action(uow, repository, row):
        _version(row, payload.version)
        run = next((r for r in _runs(row) if r["run_id"] == check_id and r["kind"] in CHECK_NAMES), None)
        if run is None:
            raise KeyError("Проверка сеанса не найдена")
        if not _goes_on(row, run):
            raise Refusal("stale", NEWER_CHECK)
        if run["kind"] == "control_standard":
            refuse_weekly_sweep(uow, row, run, payload.mode)
        _gates(uow, row, now, run["kind"])
        commands = _commands(uow, row)
        rows = repository.items(row.id, check_id)
        counted = _series_rows(row, rows)
        try:
            phases = _phases(uow, row, run, counted, commands)
        except ProductionValidationError as error:
            raise Refusal("kit_choice", f"{error}. {FIX_THE_CARD}") from error
        restarted = bool(rows) and not counted
        pending = [p for p in phases if p["row"] is None]
        if not pending or any(_ends(it) for it in counted) and run.get("mode") == REFERENCE:
            raise Refusal("stale", "Проверка уже завершена")
        if run["kind"] == "kit_standards" and pending[0]["definition"] is None:
            raise Refusal("stale", "Описание мер ещё не прочитано из S2VNA — начните проверку заново")
        phase, profile, meta = pending[0], _profile(row), {k: v for k, v in run.items() if k != "first_step"}
        hash_ = screen_hash(_run_screen(row, check_id))
        # One group per standard and calibration: a recalibrated series gets a new group from connection 1, a repeated one too.
        again = ":again" if phase.get("again") else ""
        group = str(uuid5(UUID(check_id), f"{phase['target']}:{phase['standard']}:{row.calibration_check_id}{again}"))
        item = bench.connection(meta, phase["target"], phase["connection_no"] or 1, group,
                                **({name: phase[name] for name in ("standard", "port", "definition", "piece", "again")}
                                   if run["kind"] == "kit_standards" else {}))
        if restarted:
            phase = {**phase, "label": "Калибровка сменилась — проверка начата заново с первой фазы (одна калибровка "
                                       "на проверку). " + phase["label"]}
        if run["kind"] == "flex" and phase["key"] == "thru_memory":
            bend = bench.fit_screen(bench_screen(_screen(uow, "flex")), profile)
            hash_ = screen_hash(bend)
            memorized = [n for n, t in enumerate(bend.traces, start=1) if t.memory]
            steps = [bench.screen_step(bend, meta), bench.capture_step(profile, hash_, phase["label"], item, human=False)]
            if memorized:   # a stored flex screen always has one (ScreenDef); an older one without — no memory step
                steps.append(bench.step("store_memory", dict(screen_hash=hash_, traces=memorized), item=meta))
        else:
            steps = [bench.capture_step(profile, hash_, phase["label"], item, human=False)]
            if hash_ != bench.shown_screen_hash(row.steps):
                # The operator put another view on S2VNA meanwhile: a check sweeps on its own screen (memory, lines).
                steps.insert(0, bench.screen_step(_run_screen(row, check_id), meta))
        steps.insert(0, bench.step("device_status", item=meta))   # the same ACM, «Кор», ±1 °C before each phase
        repository.append(row, [{**one, PRESSED: str(row.calibration_check_id)} for one in steps], now, error="")
    note_the_press(factory, session_id, principal, check_id)
    return _act(factory, session_id, principal, now, action, again=lambda _row, item: item.get("run_id") == check_id,
                press=_Press(f"check {check_id}", lambda uow, row: _phase_matings(uow, row, check_id)))


@router.post(PREFIX + "/sessions/{session_id}/check-piece/removed")
def piece_removed(session_id: UUID, payload: RemovedInput, principal: Person, now: Now, factory: Factory):
    """«Снято — к изделиям»: the operator has taken the piece of the check off the cables. Nothing on the server can know it, so his word is
    kept — who, when, which piece — in the audit of the VNA, where nothing is ever changed, and items are measured on it. It is of the
    press his window has shown: the next «Измерить» of a check puts a piece on the cables again, also when both come at once. The
    instrument does nothing for it: a lost sweep of an item stays lost and can be repeated then; that of the check is left behind."""
    def action(uow, repository, row):
        _version(row, payload.version)
        if row.state not in ("ready", "recovery_required"):
            raise Refusal("device_busy", "Прибор выполняет команду — дождитесь её окончания")
        found = on_the_cables(uow, row)
        if found is None:
            raise Refusal("stale", "На кабелях уже ничего нет — экран обновлён")
        if found.press["id"] != payload.press:
            raise Refusal("stale", f"В проверке ВАЦ с тех пор нажали «Измерить» — экран обновлён. {found.view['text']} и подтвердите")
        _journal_choice(uow, principal, row, now, REMOVED, check_id=found.press["run_id"], piece=found.said[0], press=found.press["id"],
                        calibration_id=str(row.calibration_check_id) if row.calibration_check_id else None, steps=len(row.steps))
        repository.touch(row, now)
    return _act(factory, session_id, principal, now, action, disconnects=True, keeps=MEASURING)


def _phase_matings(uow, row, check_id: str) -> list[dict]:
    """What the sweep of the phase that waits would count: a measure on one port, a pass or the control standard between both.
    Nothing when the check waits for no connection — it is over, its kit is not read yet, a newer one was begun, a card no longer
    says which piece goes on the port: a refused press connected nothing then."""
    run = next((r for r in _runs(row) if r["run_id"] == check_id and r["kind"] in CHECK_NAMES), None)
    if run is None or not _goes_on(row, run):
        return []
    monthly = run["kind"] == "kit_standards"
    counted = _series_rows(row, VnaSessionRepository(uow.session).items(row.id, check_id))
    try:
        phases = _phases(uow, row, run, counted, _commands(uow, row))
    except ProductionValidationError:
        return []
    waiting = next((p for p in phases if p["row"] is None), None)
    if waiting is None or (monthly and waiting["definition"] is None) or run.get("mode") == REFERENCE and any(map(_ends, counted)):
        return []
    return _capture_entries(row, {**run, "target": waiting["target"], "connection_no": 1})[1]


@router.post(PREFIX + "/sessions/{session_id}/checks/{check_id}/repeat")
def repeat_measure(session_id: UUID, check_id: str, payload: RepeatInput, principal: Person, now: Now, factory: Factory):
    """СТО изм. 3, 14.8.2: a piece went out of tolerance because it was connected wrong — its three connections once more in
    every place it is out, with the reason. Nothing is swept here: the next «Измерить» is the first of them. A check that is
    over opens again; its failed row stays in the journal and keeps the measurements stopped until the repeat writes the next
    one."""
    def action(uow, repository, row):
        _version(row, payload.version)
        run = next((r for r in _runs(row) if r["run_id"] == check_id and r["kind"] == "kit_standards"), None)
        if run is None:
            raise KeyError("Ежемесячная проверка сеанса не найдена")
        if _last_monthly(row) != check_id:
            raise Refusal("stale", NEWER_CHECK)
        _gates(uow, row, now, run["kind"])
        reason = remeasure_reason(payload.reason)
        if reason is None:
            raise Refusal("repeat_reason", "Повторить меру можно только с причиной (СТО 14.8.2): момент затяжки, загрязнение, "
                                           "не та мера", 422)
        rows = _series_rows(row, repository.items(row.id, check_id))
        if rows and not _under_current(row, rows):
            raise Refusal("other_calibration", "Калибровка сменилась после проверки — проведите проверку заново")
        series = _kit_series(uow, row, run, rows, _commands(uow, row))
        if problem := repeat_problem(series, payload.measure):
            raise Refusal("repeat_refused", problem)
        out = out_of_tolerance(series)
        asked = dict(places=[one.measure.key for one in out], reason=reason, by=principal.actor.name,
                     at=as_utc(now).isoformat(), check_id=str(row.calibration_check_id))
        repository.append(row, [], now, snapshot={**row.snapshot, "kit_repeats": {
            **(row.snapshot.get("kit_repeats") or {}), check_id: [*_repeats(row, run), asked]}}, error="")
        # Now, not with the row of the journal: a repeat that is never finished has been decided on all the same.
        _journal_choice(uow, principal, row, now, "production.vna_check_repeat_asked", check_id=check_id,
                        piece=piece_view(out)["label"], out=[out_text(one.rows) for one in out], reason=reason)
    return _act(factory, session_id, principal, now, action, disconnects=True)   # what is on the port comes off for the piece


def kit_read(uow, row, item: dict, result: dict) -> dict:
    """The agent has read the kit: a doubt about any piece is said at once, before the first one is connected."""
    described(measures(_session_planes(uow, row)), result["standards"], item.get("selection") or {})
    return {}


def _flex(uow, repository, row, command, artifact, item, data, now):
    target, temperatures = item["target"], command.result["temperatures"]
    if target in ("port1", "port2"):
        value = load_vswr(data, 1 if target == "port1" else 2)
        _add(repository, row, command, artifact.id, item, "pass" if value <= LOAD_LIMIT else "fail",
                            dict(vswr=journal_number(value), limit=LOAD_LIMIT, temperatures=temperatures,
                                 result_text=f"КСВН {number_text(value, 4)} {against(value, LOAD_LIMIT)} 1,06"), now)
        return {}
    if target == "thru":
        loss = summary(data).loss_db
        _add(repository, row, command, artifact.id, item, None, dict(
            temperatures=temperatures, result_text=f"перемычка запомнена: потери до {number_text(loss, 3)} дБ"), now)
        return {}
    done = {i.target: i for i in repository.items(row.id, item["run_id"])
            if i.result.get("calibration", {}).get("check_id") == str(row.calibration_check_id)}
    before_artifact = repository.artifact(done["thru"].command_id)
    bend = flex(read_touchstone(bytes(before_artifact.content), before_artifact.file_name), data)
    record_row = _journal(uow, repository, row, command, "flex", dict(
        s21_dev_db=bend.s21_dev_db, vswr_dev=bend.vswr_dev, load_p1_vswr=done["port1"].result["vswr"],
        load_p2_vswr=done["port2"].result["vswr"]), temperatures, now)
    text = (f"S21 {number_text(record_row.s21_dev_db, 3)} дБ {against(bend.s21_dev_db, FLEX_S21_LIMIT_DB)} 0,05; "
            f"КСВН ±{number_text(record_row.vswr_dev, 4)}")
    _add(repository, row, command, artifact.id, item, "pass" if record_row.passed else "fail",
                        dict(s21_dev_db=record_row.s21_dev_db, vswr_dev=record_row.vswr_dev, check_id=str(record_row.id), check_passed=record_row.passed,
                             temperatures=temperatures, result_text=text), now)
    return {} if record_row.passed else dict(error="Проверка на изгиб не пройдена — замените кабель (СТО п. 10.6)")


def _control(uow, repository, row, command, artifact, item, data, now):
    """Разд. 14, weekly: the control adapter against its reference curve, deviation within U."""
    if item.get("mode") == REFERENCE:
        return _curve_connection(uow, repository, row, command, artifact, item, data, now)
    reference = _file_data(uow, item["reference_id"], item["reference_sha256"], "эталонной кривой")
    measured = select_band(data, reference.frequencies[-1])
    # Compared only where the reference was measured; on another grid it is resampled phase-safe (12.5.3, изм. 1).
    start = reference.frequencies[0] - max(1.0, reference.frequencies[0] * 1e-9)
    keep = [i for i, f in enumerate(measured.frequencies) if f >= start]
    measured = TwoPort.from_traces([measured.frequencies[i] for i in keep],
                                   {name: [measured.trace(name)[i] for i in keep] for name in TRACES})
    curve = resample(reference, measured.frequencies, "Эталонная кривая").data
    check = control_standard(measured, curve)
    # The row stays failed: which side it was is a guess. The repeat, put on the right way, lifts the stop.
    turned = not check.passed and control_standard(bench.reversed_two_port(measured), curve).passed
    temperatures = command.result["temperatures"]
    record_row = _journal(uow, repository, row, command, "control_standard", dict(
        standard_inventory=item["number"], reference=item["reference"][:300], **weekly_values(check),
        reference_id=UUID(item["curve_id"]) if item.get("curve_id") else None), temperatures, now, TURNED if turned else "")
    _add(repository, row, command, artifact.id, item, "pass" if record_row.passed else "fail",
         dict(check_id=str(record_row.id), check_passed=record_row.passed, temperatures=temperatures, reversed=turned,
              **weekly_values(record_row), result_text=weekly_text(record_row)), now)
    return {} if record_row.passed else dict(
        error="Контрольный переход вне U — замеры остановить, проверить калибровку и кабели (СТО разд. 14)")


WEEKLY_VALUES = ("vswr_dev", "vswr_limit", "s21_dev_db", "s21_limit_db")
TURNED = "Похоже, переход стоял не той стороной: с переставленными концами отличие в пределах"


def weekly_values(check) -> dict:
    return {name: journal_number(getattr(check, name)) for name in WEEKLY_VALUES}


def weekly_text(check) -> str:
    return (f"КСВН {number_text(check.vswr_dev, 4)} при U {number_text(check.vswr_limit, 4)}; "
            f"S21 {number_text(check.s21_dev_db, 3)} дБ при U {number_text(check.s21_limit_db, 2)} дБ")


def _curve_connection(uow, repository, row, command, artifact, item, data, now):
    """14.3.2, one of the three connections of a new reference curve. The second is compared with the first, the third — with
    their mean, each within U; one that disagrees ends the run: nothing is kept in force, nothing is stopped (14.3.3)."""
    number = item["connection_no"]
    swept = [read_touchstone(bytes(stored.content), stored.file_name) for stored in (
        repository.artifact(it.command_id) for it in repository.items(row.id, item["run_id"]) if it.group_id == UUID(item["group_id"]))]
    check = curve_agreement([*swept, data])
    result = dict(temperatures=command.result["temperatures"], mode=REFERENCE)
    if check is None:
        _add(repository, row, command, artifact.id, item, None, {**result, "result_text": "снято — с ним сравнивается второе"}, now)
        return {}
    values = SimpleNamespace(**weekly_values(check))
    with_what = "первого" if number == 2 else "среднего первых двух"
    result.update(weekly_values(check), result_text=f"отличие от {with_what}: {weekly_text(values)}",
                  reversed=not check.passed and curve_agreement([*swept, bench.reversed_two_port(data)]).passed)
    if not check.passed or number == bench.REPEATS:
        result.update(curve_measured=check.passed, check_text=(
            "кривая снята — ждёт утверждения суперадминистратора в карточке ВАЦ" if check.passed
            else f"кривая не снята: подключение {number} отличается от {with_what} больше погрешности ВАЦ"))
    _add(repository, row, command, artifact.id, item, "pass" if check.passed else "fail", result, now)
    return {}


def curve_agreement(swept: Sequence[TwoPort]) -> ControlStandard | None:
    """What the last of these connections is judged by: the second against the first, the third against the mean of the two;
    None — the first has nothing to be compared with."""
    if len(swept) == 1:
        return None
    return control_standard(swept[-1], swept[0] if len(swept) == 2 else mean_curve(swept[0], swept[1]))


def compared_text(kind: str, deviation: float, limit: float, ratio: float) -> str:
    """What was measured against its limit: «|Г| 0,012 ≤ 0,035», «Δ отражения 0,8 > 0,61 дБ»."""
    symbol, unit = DEVIATIONS.get(kind, ("Δ отражения", " дБ"))
    if ratio == 0:   # no deviation at any point: the judging point (and its limit) is not defined
        return f"{symbol} {number_text(deviation, 3)}{unit}"
    said, of = _apart(deviation, limit)
    return f"{symbol} {said} {against(deviation, limit)} {of}{unit}"


def _kit_text(kind: str, check) -> str:
    """One connection of a standard in words: «|Г| 0,012 ≤ 0,035 — годен»."""
    return (f"{compared_text(kind, check.deviation, check.limit, check.ratio)} — "
            f"{'годен' if check.deviation <= check.limit + 1e-12 else 'не годен'}")


def _kit(uow, repository, row, command, artifact, item, data, now):
    """Разд. 14, monthly (МП п. 10.6, метод 4): each standard in three connections; the worst one decides. The last connection
    still missing — of all seven pieces, or of the repeated one — writes the journal row."""
    standard, number = bench.kit_standard(item["definition"]), item["connection_no"]
    items = repository.items(row.id, item["run_id"])
    sweeps = []
    for previous in (i for i in items if i.group_id == UUID(item["group_id"])):
        stored = repository.artifact(previous.command_id)
        sweeps.append(read_touchstone(bytes(stored.content), stored.file_name))
    single = judge_kit_standard(standard, item["port"], [data], KitTolerance())
    check = judge_kit_standard(standard, item["port"], [*sweeps, data], KitTolerance())   # the worst of those made so far
    ratio = journal_number(check.ratio)
    result = dict(temperatures=command.result["temperatures"], result_text=_kit_text(item["standard"], single),
                  within=single.ratio <= 1, share=journal_number(single.ratio), ratio=ratio,
                  deviation=journal_number(check.deviation),
                  limit=journal_number(check.limit), **({"again": True} if item.get("again") else {}))
    if number < bench.REPEATS:
        _add(repository, row, command, artifact.id, item, None, result, now)
        return {}
    result.update(label=item.get("piece") or item["definition"].get("label") or item["standard"],
                  result_text=f"{result['result_text']}; по трём подключениям {share_text(ratio)} допуска")
    run = next(r for r in _runs(row) if r["run_id"] == item["run_id"])
    this = SimpleNamespace(target=item["target"], standard=item["standard"], connection_no=number,
                           result={**result, "calibration": {"check_id": str(row.calibration_check_id)}})
    counted = [*_series_rows(row, items), this]
    series = _kit_series(uow, row, run, counted, _commands(uow, row))
    if upcoming(series) is None:
        reason = _repeat_asked(row, run, counted).get("reason", "")
        own = {UUID(item["group_id"]), *(it.group_id for it in counted[:-1])}
        record_row = _journal(uow, repository, row, command, "kit_standards",
                              dict(standard_inventory=item["number"], kit_ratio=max(one.ratio for one in deciding(series))),
                              result["temperatures"], now, note=journal_note(series, reason, _left_out(uow, row, own, now)))
        worst = record_row.kit_ratio
        result.update(check_id=str(record_row.id), check_passed=record_row.passed,
                      check_text=f"худшая доля допуска {share_text(worst)} {against(worst, 1)} 1")
    _add(repository, row, command, artifact.id, item, "pass" if ratio <= 1 else "fail", result, now)
    return {} if result.get("check_passed", True) else dict(
        error="Меры набора вне допуска — замеры остановлены: пройдите проверку заново или аннулируйте её в карточке ВАЦ → "
              "«Журнал проверок ВАЦ» (суперадминистратор)")
