"""One reader of a hookup wire in any text — a УПД row, an order, an invoice, a mark of the base: its series and its
cross-section (28.12.2026, «Принять по УПД»). «НВ-4 600 0,20», «Провод монтажный НВ4 0,2 мм², 600 В» and «НВ-4 0,20 600
(Красный) 100 м» are one wire. A false question stops a normal delivery, so nothing is guessed: a section is only

* a number with its unit («0,35 мм²», «0,5 кв.мм») or a gauge («22AWG», «AWG22», «22 AWG»), wherever it stands;
* else a number with a fraction right after the series («НВ-4 0,20»), also as «1х0,35» — a voltage may stand between them
  («600 В», «450/750 В», «0,66 кВ», the bare «600» and «1000» of the НВ wires), it is only taken out of the way. Never for a
  series sold by gauge: «UL1007 1,6» may be the diameter.

A bare whole number is never a section («ПуГВ 4»). No section, two sections, several cores, a text of another item — `None`: it
says nothing, and the pair goes as if nobody had asked. The voltage and the length are never compared."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from math import log
import re
from typing import Any

from app.modules.references.cables import hookup_series_rest
from app.modules.references.technology import awg_copper

SILICONE = "Силиконовый провод"
_BY_GAUGE = re.compile(r"^(?:UL\d+|AGR2|Силиконовый провод)$")
_BY_VOLTAGE = frozenset({"НВ-4", "НВМ", "МНВ-4"})

# What may stand before the series: the kind of thing and its adjectives. Any other noun («Наконечник для провода НВ-4») — the
# text is of another item.
_LEAD = re.compile(r"^(?:провод|пров|кабель|каб|шнур|монт|[а-я]+(?:ый|ий|ой|ая|ое))$")
_SILICONE = re.compile(r"^силикон(?:овый)?(?:\s+провод)?(?![а-яa-z])")
_NUMBER = r"\d+(?:\.\d+)?"
_WITH_UNIT = re.compile(
    rf"(?<![\d.])(?:awg[\s-]*(?P<after>\d{{1,2}})(?!\d)|(?P<gauge>\d{{1,2}})[\s-]*awg(?![a-z\d])"
    rf"|(?P<area>{_NUMBER})\s*(?:кв\.?\s*мм|мм2|мм²|mm2|mm²|мм\s?кв)(?![а-яa-z\d]))")
# «22-26AWG», «0,35-0,5 мм²»: a range is no section.
_RANGE = re.compile(rf"(?:awg[\s-]*\d{{1,2}}\s*(?:-|/|…|\.\.)\s*\d{{1,2}}|(?<![\d.])\d{{1,2}}\s*(?:-|/|…|\.\.)\s*\d{{1,2}}\s*awg|\d\.\d+\s*(?:-|/|…)\s*{_NUMBER}\s*(?:кв|мм|mm))")
# «2х1,0», «3G1,5», «3-х жильный»; «22AWG*2C», «1,5 мм² х 2», «1,5x2»; «22AWG 2C»
_CORES = re.compile(r"(?<![\d.])(\d+)(?=[xgг]\d|\s*[xх*×]\s*awg)|(?<![\d.])(\d+)\s*-?\s*(?:х\s*)?жил|(?:awg|²|мм2|mm2|кв\.?\s*мм|\.\d+)\s*[xх*×]\s*(\d+)"
                    r"|(?<![\d.])(\d)\s*[cс](?![а-яa-z\d])")
_LENGTH = r"(?:м|m|км|km|метр(?:а|ов)?|мтр|п\.?\s*м|пог\w*)(?![а-яa-z])"
_VOLTS = re.compile(rf"(?<![\d.])(?:\d+(?:\s*/\s*\d+)?\s*|{_NUMBER}(?:\s*/\s*{_NUMBER})?\s*[кk])(?:в|v|вольт)(?![а-яa-z\d])")
_BARE_VOLTS = re.compile(r"(?<![\d.])(?:600|1000)(?![\d.]|\s*[а-яa-z²])")
_AFTER_SERIES = re.compile(rf"^[\s,;:()/-]*(?:1x)?(?P<area>\d+\.\d+)(?:\s*(?:мм|mm))?(?![а-яa-z\d²]|\s*{_LENGTH})(?P<rest>.*)$")
_ANOTHER_ONE = re.compile(rf"(?:^[\s/-]*|(?<![\d.а-яa-z-]))\d+\.\d+(?![\d.а-яa-z-]|\s*(?:°|{_LENGTH}|(?:мм|mm|кг|а)(?![а-яa-z])))")
_GAUGE_STEP = log(92) / 39  # from one gauge to the next the diameter changes by it, the section twice as much


@dataclass(frozen=True)
class WireRead:
    series: str  # of `cables.HOOKUP_SERIES`; a mark of the base outside them — its whole key
    awg: int | None = None
    mm2: float | None = None
    size: str = ""  # the section as written: «0,20», «22AWG»

    @property
    def shown(self) -> str:
        return f"{self.series} {self.size}".rstrip()


def _series(text: str) -> tuple[str, str] | None:
    """(the series, the text after it), what stands before it looked over."""
    words = text.split()
    for start in range(len(words)):
        rest = " ".join(words[start:])
        if found := hookup_series_rest(rest):
            return found
        if found := _SILICONE.match(rest):
            return SILICONE, rest[found.end():]
        if not _LEAD.match(words[start].strip(".,;:")):
            return None
    return None


def _folded(text: object) -> str:
    return " ".join(re.sub(r"[«»\"“”„]", " ", str(text or "").casefold().replace("ё", "е")).split())


def read_wire(text: object) -> WireRead | None:
    """The wire a text names with its section; None — it names none, or not in a way that can be read for sure."""
    found = _series(_folded(text))
    if found is None:
        return None
    series, rest = found
    rest = re.sub(r"(?<=\d),(?=\d)", ".", rest.casefold())
    rest = re.sub(r"(?<=\d)\s*[xх×*]\s*(?=\d)", "x", rest)
    if any(int(cores[cores.lastindex]) != 1 for cores in _CORES.finditer(rest)) or _RANGE.search(rest):
        return None
    awgs, areas = [], []
    for part in _WITH_UNIT.finditer(rest):
        if gauge := part["gauge"] or part["after"]:
            awgs.append(int(gauge))
        else:
            areas.append(part["area"])
    if not awgs and not areas:
        if _BY_GAUGE.match(series):
            return None
        rest = _VOLTS.sub(" ", rest)
        if series in _BY_VOLTAGE:
            rest = _BARE_VOLTS.sub(" ", rest)
        after = _AFTER_SERIES.match(rest)
        if after is None or _ANOTHER_ONE.search(after["rest"]):  # «ПВАМ 0,35 0,5»
            return None
        areas.append(after["area"])
    if len(set(awgs)) > 1 or len({float(area) for area in areas}) > 1:
        return None
    awg, mm2 = awgs[0] if awgs else None, float(areas[0]) if areas else None
    if awg is not None and not 0 < awg <= 40 or mm2 == 0 or awg is not None and mm2 and not _of_gauge(awg, mm2):
        return None  # no such gauge, or the two contradict each other
    return WireRead(series, awg, mm2, f"{awg}AWG" if awg else areas[0].replace(".", ","))


def read_mark(text: object, rows: Sequence[Any] = ()) -> WireRead | None:
    """`read_wire`; a text of no known series — by its `rows` of «Монтажные провода» (`wire_names.WireRow`): their mark read the
    same way, a mark of no known series — as a whole. A text of a known series that was not read («ПВАМ 0,35 0,5») stays unread:
    the base finds its mark by the first words only."""
    if found := read_wire(text):
        return found
    if not rows or _series(_folded(text)) is not None:
        return None
    return read_wire(rows[0].mark) or (None if hookup_series_rest(rows[0].mark) else WireRead(f"«{rows[0].mark}»"))


def _of_gauge(awg: int, mm2: float) -> bool:
    """The section is the gauge's own: nearer to it than one gauge («22 AWG» — 0,33 — is «0,35», not «0,5»)."""
    return abs(log(float(awg_copper(awg)) / mm2)) < 2 * _GAUGE_STEP


def _nearest_gauge(mm2: float) -> int:
    return min(range(2, 41, 2), key=lambda awg: abs(log(float(awg_copper(awg)) / mm2)))


def another_section(one: WireRead, other: WireRead) -> bool:
    """By the gauge first; then in mm² as written — for a series sold by gauge by the nearest one: «0,33» is «0,35» there."""
    if one.awg is not None and other.awg is not None:
        return one.awg != other.awg
    if one.awg is not None or other.awg is not None:
        awg, mm2 = (one.awg, other.mm2) if one.awg is not None else (other.awg, one.mm2)
        return bool(mm2) and not _of_gauge(awg, mm2)
    if not one.mm2 or not other.mm2 or one.mm2 == other.mm2:
        return False
    return not (_BY_GAUGE.match(one.series) and _nearest_gauge(one.mm2) == _nearest_gauge(other.mm2))


def another_wire(one: WireRead, other: WireRead) -> bool:
    return one.series != other.series or another_section(one, other)


def wire_differs(printed: WireRead | None, ordered: Sequence[tuple[str, WireRead]]) -> str:
    """The question about the texts of the order that name another wire than the УПД row: «в УПД — НВ-4 0,20, в заказе — НВ-4
    0,35 — проверьте размер»; '' — none does, or a side is not read."""
    against = [(where, read) for where, read in ordered if printed is not None and another_wire(printed, read)]
    if not against:
        return ""
    # the article usually repeats the order's name: one wire is said once
    against = [(where, read) for where, read in against if where != "артикуле" or not any(
        other != "артикуле" and not another_wire(read, same) for other, same in against)]
    what = "марку" if any(read.series != printed.series for _where, read in against) else "размер"
    return ", ".join([f"в УПД — {printed.shown}", *(f"в {where} — {read.shown}" for where, read in against)]) + f" — проверьте {what}"
