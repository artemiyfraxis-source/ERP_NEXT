"""One reader of a hookup wire in any text — a УПД row, an order, an invoice, a mark of the base: the series, the
cross-section, the voltage and the length, each by itself (28.12.2026, «Принять по УПД»). «НВ-4 600 0,20», «Провод монтажный
НВ4 0,2 мм², 600 В» and «НВ-4 0,20 600 (Красный) 100 м» are one wire.

Two texts are two wires only when both are read and name another series, another section, or another voltage while both name
one. What the reader does not read — a text of another item, no size, several cores, two sizes — says nothing: `None`.

The numbers are read from the run right after the series, up to the first word that is none of its parts («… ГОСТ 17515-72»),
over a colour word (only a fraction or a number with its unit is taken after it: «НВ-4 красный 2 шт»); a section with its unit
(«22AWG», «0,35 мм²») also after the run. A bare number: with a fraction — the section; «600» and «1000» of
the НВ wires (ГОСТ 17515) — the voltage; the only whole one left — the section («ПуГВ 4»), a gauge for UL and silicone."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from math import log
import re
from typing import Any

from app.modules.references.cables import hookup_series_rest
from app.modules.references.core_colors import name_colours
from app.modules.references.technology import WIRE_AWG_MM2

SILICONE = "Силиконовый провод"
_BY_GAUGE = re.compile(r"^(?:UL\d+|AGR2|Силиконовый провод)$")
_BY_VOLTAGE = frozenset({"НВ-4", "НВМ", "МНВ-4"})
_BARE_VOLTAGES = frozenset({600, 1000})

# What may stand before the series: the kind of thing and its adjectives. Any other noun («Наконечник для провода НВ-4») — the
# text is of another item.
_LEAD = re.compile(r"^(?:провод|пров|кабель|каб|шнур|монт|[а-я]+(?:ый|ий|ой|ая|ое))$")
_SILICONE = re.compile(r"^силикон(?:овый)?(?:\s+провод)?(?![а-яa-z])")
_AWG = r"awg[\s-]*(?P<awg_after>\d{1,2})(?!\d)|(?P<awg>\d{1,2})[\s-]*awg(?![a-z\d])"
_NUMBER = r"\d+(?:\.\d+)?"
_AREA = rf"(?P<area>{_NUMBER})\s*(?:кв\.?\s*мм|мм2|мм²|mm2|mm²|мм\s?кв)(?![а-яa-z\d])"
_PART = re.compile(
    rf"(?P<cores>\d+)\s*x\s*(?=\d)|{_AWG}|{_AREA}"
    rf"|(?P<volts>{_NUMBER})(?:/{_NUMBER})?\s*(?P<kilo>к|k)?(?:в|v|вольт)(?![а-яa-z\d])"
    rf"|(?P<length>{_NUMBER})\s*(?:м|m|пм|п\.\s?м|метр[а-я]*|км|см)(?![а-яa-z\d])"
    rf"|(?P<mm>{_NUMBER})\s*(?:мм|mm)(?![а-яa-z\d²])"
    rf"|(?P<bare>{_NUMBER})(?![а-яa-z\d])")
_BETWEEN = re.compile(r"[\s,;:()\[\]«»\"/-]*")
_WITH_UNIT = re.compile(rf"(?<![\d.])(?:{_AWG}|{_AREA})")
_WORD = re.compile(r"[а-яa-z]+(?:-[а-яa-z]+)*\.?")
_PIECE_MM = 50  # «100мм» — a cut piece; «0,20мм» — a section written without its «²»


@dataclass(frozen=True)
class WireRead:
    series: str  # of `cables.HOOKUP_SERIES`; a mark of the base outside them — its whole key
    awg: int | None = None
    mm2: float | None = None
    volts: int | None = None
    metres: str = ""  # as written, never compared
    size: str = ""  # the section as written: «0,20», «22AWG»

    @property
    def shown(self) -> str:
        return " ".join(part for part in (self.series, f"{self.volts} В" if self.volts else "", self.size) if part)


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
    rest = re.sub(r"(?<=\d)\s*[xх×]\s*(?=\d)", "x", rest)
    awgs, areas, loose, bare, volts, metres = [], [], [], [], [], ""

    def section(match: re.Match[str]) -> bool:
        if gauge := match["awg"] or match["awg_after"]:
            awgs.append(int(gauge))
        elif match["area"]:
            areas.append(match["area"])
        else:
            return False
        return True

    at, coloured = _BETWEEN.match(rest).end(), False
    while True:
        part = _PART.match(rest, at)
        if part is None:
            word = _WORD.match(rest, at)
            if word is None or not name_colours(word.group()):
                break
            at, coloured = _BETWEEN.match(rest, word.end()).end(), True
            continue
        if part["cores"] and int(part["cores"]) != 1:
            return None  # a cable of several cores
        if section(part) or part["cores"]:
            pass
        elif part["volts"]:
            volts.append(int(float(part["volts"]) * (1000 if part["kilo"] else 1)))
        elif part["length"]:
            metres = part["length"]
        elif part["mm"]:
            if float(part["mm"]) < _PIECE_MM:
                loose.append(part["mm"])
        elif not coloured or "." in part["bare"] or int(part["bare"]) in _BARE_VOLTAGES:
            bare.append(part["bare"])
        at = _BETWEEN.match(rest, part.end()).end()
    if not awgs and not areas:
        fractions = [number for number in bare if "." in number]
        whole = [number for number in bare if "." not in number]
        if series in _BY_VOLTAGE:
            volts += [int(number) for number in whole if int(number) in _BARE_VOLTAGES]
            whole = [number for number in whole if int(number) not in _BARE_VOLTAGES]
        if fractions or loose:
            areas = fractions or loose
        elif len(whole) == 1:
            (awgs if _BY_GAUGE.match(series) else areas).append(int(whole[0]) if _BY_GAUGE.match(series) else whole[0])
        elif not whole:
            for later in _WITH_UNIT.finditer(rest, at):  # «UL1007 красный 22AWG»
                section(later)
    elif series in _BY_VOLTAGE:
        volts += [int(number) for number in bare if "." not in number and int(number) in _BARE_VOLTAGES]
    if len(set(awgs)) > 1 or len({float(area) for area in areas}) > 1 or not awgs and not areas:
        return None  # two sections in one text, or none
    mm2 = float(areas[0]) if areas else None
    size = f"{awgs[0]}AWG" if awgs else areas[0].replace(".", ",")
    return WireRead(series, awgs[0] if awgs else None, mm2, volts[0] if len(set(volts)) == 1 else None, metres.replace(".", ","), size)


def read_mark(text: object, rows: Sequence[Any] = ()) -> WireRead | None:
    """`read_wire`; a text of no known series — by its `rows` of «Монтажные провода» (`wire_names.WireRow`): their mark read the
    same way, a mark of no known series — as a whole. A text of a known series that was not read («ПВАМ 0,35 0,5») stays unread:
    the base finds its mark by the first words only."""
    if found := read_wire(text):
        return found
    if not rows or _series(_folded(text)) is not None:
        return None
    return read_wire(rows[0].mark) or (None if hookup_series_rest(rows[0].mark) else WireRead(f"«{rows[0].mark}»"))


def _nearest_gauge(mm2: float) -> int:
    return min(WIRE_AWG_MM2, key=lambda gauge: abs(log(float(WIRE_AWG_MM2[gauge]) / mm2)))


def another_section(one: WireRead, other: WireRead) -> bool:
    """In one unit — as written; a gauge against mm² — by the table of gauges: 22 AWG is «0,35», not «0,5»."""
    if one.awg is not None and other.awg is not None:
        return one.awg != other.awg
    if one.mm2 and other.mm2:
        return one.mm2 != other.mm2
    gauge, mm2 = (one.awg, other.mm2) if one.awg is not None else (other.awg, one.mm2)
    return gauge in WIRE_AWG_MM2 and bool(mm2) and _nearest_gauge(mm2) != gauge


def another_wire(one: WireRead, other: WireRead) -> bool:
    return one.series != other.series or another_section(one, other) or bool(one.volts and other.volts and one.volts != other.volts)


def wire_differs(printed: WireRead | None, ordered: Sequence[tuple[str, WireRead]]) -> str:
    """The question about the texts of the order that name another wire than the УПД row: «в УПД — НВ-4 0,20, в заказе — НВ-4
    0,35 — проверьте размер»; '' — none does, or a side is not read."""
    against = [(where, read) for where, read in ordered if printed is not None and another_wire(printed, read)]
    if not against:
        return ""
    # the article usually repeats the order's name: one wire is said once
    against = [(where, read) for where, read in against if where != "артикуле" or not any(
        other != "артикуле" and not another_wire(read, same) for other, same in against)]
    what = ("марку" if any(read.series != printed.series for _where, read in against)
            else "размер" if any(another_section(read, printed) for _where, read in against) else "напряжение")
    return ", ".join([f"в УПД — {printed.shown}", *(f"в {where} — {read.shown}" for where, read in against)]) + f" — проверьте {what}"
