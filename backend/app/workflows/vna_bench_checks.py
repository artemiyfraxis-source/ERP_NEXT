"""The VNA's own checks on the bench (СТО ФРАК-002-2026, разд. 14).

The monthly check (изм. 3, 14.8) puts the pieces of the kit 6650F27 on the calibration plane: OPEN, SHORT and LOAD on each
port and a thru between the ports, three connections each — 21. Here is what the person at the bench should not have to
know: which piece of the case goes where (`measures`), which description S2VNA holds of it (`described`), what is connected
next (`series_of`, `upcoming`, `phases`), which piece may be taken once more (`repeat_problem`) and what the journal says of
them all (`journal_note`). Pure: the rows are the accepted bench items of one check, the descriptions — the agent's `read_kit`."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
import re

from app.modules.production import vna_bench as bench
from app.modules.production.domain import ProductionValidationError
from app.modules.production.vna_screens import number_text
from .instrument_label_kinds import GENDERS, MEASURES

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
        return f"{MEASURES[self.kind][0] if self.port else 'Перемычка'} {ends}"

    @property
    def short(self) -> str:
        """In a list of all seven: «ХХ п.1», «перемычка»."""
        return f"{MEASURES[self.kind][0]} п.{self.port}" if self.port else "перемычка"

    @property
    def label(self) -> str:
        return f"{self.name}, {self.mark}, {f'порт {self.port}' if self.port else 'между портами'}"


def measures(planes: Sequence) -> tuple[Measure, ...]:
    """The seven pieces the check takes at these calibration planes, in the order of connection. Each mates the connector it
    is screwed on: a plug takes a socket (СТО изм. 3, 14.8.1). `planes` — of ports 1 and 2 (`vna_port_adapters.PortPlane`)."""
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
    both = torques[0] if torques[0] == torques[1] else f"порт 1 — {torques[0]}, порт 2 — {torques[1]}"
    return tuple(Measure(kind, port, (genders[port - 1],), torques[port - 1]) if port else Measure(kind, 0, tuple(genders), both)
                 for kind, port in bench.KIT_ORDER)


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


def series_of(kit: Sequence[Measure], rows: Sequence, again: str | None = None) -> list[Series]:
    """The series of a check in the order they are made. `again` — the key of the piece that is taken once more: its second
    series stands right after the first."""
    found = []
    for measure in kit:
        for repeated in (False, True) if measure.key == again else (False,):
            own = [row for row in rows if (row.target, row.standard) == (measure.target, measure.kind)
                   and bool(row.result.get("again")) == repeated]
            found.append(Series(measure, repeated, tuple(sorted(own, key=lambda row: row.connection_no))))
    return found


def upcoming(series: Sequence[Series]) -> tuple[Series, int] | None:
    """What is connected next: (series, connection number); None — everything is measured."""
    return next(((one, len(one.rows) + 1) for one in series if not one.done), None)


def deciding(series: Sequence[Series]) -> list[Series]:
    """One series a piece: the repeated one where there is one."""
    return list({one.measure.key: one for one in series}.values())


def phases(series: Sequence[Series]) -> list[dict]:
    """The connections as the screen lists them: all 21 from the start, three more for a repeated piece."""
    return [dict(key=one.measure.key, label=one.measure.label + (" — повтор" if one.again else ""), target=one.measure.target,
                 standard=one.measure.kind, port=one.measure.port, definition=one.measure.definition, connection_no=number,
                 connections_total=bench.REPEATS, piece=one.measure.name, mark=one.measure.mark, torque=one.measure.torque,
                 again=one.again, row=one.rows[number - 1] if number <= len(one.rows) else None)
            for one in series for number in range(1, bench.REPEATS + 1)]


def out_of_tolerance(series: Sequence[Series]) -> list[Series]:
    return [one for one in deciding(series) if one.ratio is not None and one.ratio > 1]


def repeat_problem(series: Sequence[Series], key: str) -> str:
    """Why this piece may not be taken once more now; '' — it may. СТО изм. 3, 14.8.2: one piece, once a check, all three
    connections, when it went out of tolerance because it was connected wrong."""
    if any(one.again for one in series):
        return "Повторить можно одну меру и один раз за проверку (СТО 14.8.2) — проведите проверку заново"
    one = next((found for found in series if found.measure.key == key), None)
    if one is None:
        return "Такой меры в проверке нет"
    if one.ratio is None:
        return f"{one.measure.name}: сначала снимите все три подключения"
    if one.ratio <= 1:
        return f"{one.measure.name} в допуске — повторять её незачем"
    out = out_of_tolerance(series)
    if len(out) > 1:
        return (f"Вне допуска: {', '.join(found.measure.short for found in out)}. Повторить можно только одну меру (СТО 14.8.2) — "
                "проведите проверку заново")
    return ""


def journal_note(series: Sequence[Series], reason: str = "") -> str:
    """The shares of the tolerance for the journal (В.1); of a repeated piece — both series and why it was repeated."""
    def words(one: Series) -> str:
        text = f"{one.measure.short} {number_text(one.ratio, 2)}"
        first = next((other for other in series if other.measure.key == one.measure.key and not other.again), one)
        return text if first is one else f"{text} (повтор, первая серия {number_text(first.ratio, 2)}: {reason})"
    return "Доля допуска √(U²+δ²) по мерам: " + "; ".join(words(one) for one in deciding(series))
