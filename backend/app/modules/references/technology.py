"""Pure SUPPLYMAP rules for technology-operation and terminal norms."""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from functools import lru_cache
from itertools import takewhile
from math import log
import re
from types import MappingProxyType
from typing import Any, Callable, Collection, Iterable, Mapping, NamedTuple, Sequence
import unicodedata

from .equipment import parse_inventory
from .lugs import LUG, ter_kind_of

CONTACT_KIND = "обжимной контакт"
LUG_KIND = "обжимная клемма"


def part_kind(fields: Mapping[str, object]) -> str:
    """The kind of a БД.ТЕР row: its «Тип разъема» (`connType`), casefolded; empty — by the lug rule."""
    text = " ".join(str(fields.get("connType") or fields.get("Тип разъема") or fields.get("Тип разъёма") or "").split())
    return text.casefold() or (LUG_KIND if ter_kind_of(fields) == LUG else CONTACT_KIND)


WIRE_AWG_MM2 = {
    30: Decimal("0.05"),
    28: Decimal("0.08"),
    26: Decimal("0.13"),
    24: Decimal("0.2"),
    22: Decimal("0.33"),
    20: Decimal("0.52"),
    18: Decimal("0.82"),
    16: Decimal("1.31"),
    14: Decimal("2.08"),
    12: Decimal("3.31"),
    10: Decimal("5.26"),
}
GOST_AWG_CRIMP = {Decimal("1"): 18}
NO_DATA_MARK = "⚠ НЕТ ДАННЫХ"
TECH_SNAPSHOT_SCHEMA_VERSION = 14


def _decimal(value: object) -> Decimal:
    try:
        return Decimal(str(value or "").strip().replace(",", "."))
    except InvalidOperation:
        return Decimal(0)


def gost_awg_from_wire_table(rows: Iterable[Mapping[str, str]]) -> dict[str, int]:
    """ГОСТ section → AWG from the СПР.КАБ AWG table, as SUPPLYMAP derives it (TcGenData.gs `readDiaTables_`):
    only whole-number AWG rows (1/0, 2/0 are not AWG numbers for the lookup)."""
    result: dict[str, int] = {}
    for row in rows:
        awg = str(row.get("AWG") or "").strip()
        gost = _decimal(row.get("ГОСТ"))
        if gost > 0 and re.fullmatch(r"\d+", awg):
            result[format(gost.normalize(), "f")] = int(awg)
    return result


def _nearest_awg(mm2: Decimal) -> int:
    if mm2 <= 0:
        return 0
    awg, ratio = min(
        ((candidate, abs(log(float(section / mm2)))) for candidate, section in WIRE_AWG_MM2.items()),
        key=lambda item: item[1],
    )
    return awg if ratio < 0.35 else 0


def _awg_copper(awg: object) -> Decimal:
    """mm² of an AWG size: `WIRE_AWG_MM2`, a size it lacks («32») — by the AWG formula; not a number («1/0») — 0."""
    size = int(_decimal(awg))
    if size <= 0:
        return Decimal(0)
    return WIRE_AWG_MM2.get(size) or Decimal(str(round(0.012668 * 92 ** ((36 - size) / 19.5), 4)))


@dataclass(frozen=True)
class WireSection:
    awg: int = 0
    mm2: Decimal = Decimal(0)
    # Where the AWG came from when the wire's NAME does not carry it (13.12.2026, review #1452): "" — the name;
    # `SOURCE_ROW` — the «AWG» cell of the wire's reference row (some cells were filled by an agent, so not a maker
    # value: «0,35 мм² (22 AWG по справочнику)»); `SOURCE_SECTION` — the AWG of exactly the row's section in the sizes
    # table («0,35 мм² (22 AWG по сечению)»).
    source: str = ""
    # Wires crimped together in one contact (`joint_wire_section`): `mm2` is the sum of their sections.
    wires: int = 1
    # Why such a joint has no section: `NO_SECTION`, `PAIRING_UNKNOWN`, `PAIRING_DIFFERS`; "" — it has.
    unknown: str = ""
    # The mm² of each of these wires, from the thinnest: a norm given for wires together is of these wires (`_CellEntry.wires`).
    sizes: tuple[Decimal, ...] = ()

    @property
    def copper(self) -> Decimal:
        """mm² under the contact: the section, else that of the AWG; 0 — unknown."""
        return self.mm2 or _awg_copper(self.awg)

    @property
    def label(self) -> str:
        if not self.awg and not self.mm2:
            return ""
        physical = WIRE_AWG_MM2.get(self.awg)
        mm2 = format(self.mm2.normalize(), "f").replace(".", ",")
        if self.wires > 1:
            # «3 мм² (два провода)»: the count in words — the press reads every number of this text as a size. No AWG: a sum
            # is no wire of a size, «0,4 мм² (22 AWG)» beside a contact for 28–22 AWG would read as a mistake.
            return f"{mm2} мм² ({_wires_words(self.wires)})"
        if self.source in SOURCE_WORDS and self.awg:
            # A section equal to the AWG's nominal one adds nothing (a row with an AWG and no section).
            shown = self.mm2 and (physical is None or abs(self.mm2 - physical) > Decimal("0.005"))
            return f"{mm2} мм² ({self.awg} AWG {SOURCE_WORDS[self.source]})" if shown else f"{self.awg} AWG {SOURCE_WORDS[self.source]}"
        if self.awg and self.mm2 and physical is not None and abs(self.mm2 - physical) > Decimal("0.005"):
            return f"{mm2} мм² ({self.awg} AWG)"
        if self.awg:
            return f"{self.awg} AWG"
        return f"{mm2} мм²"

    @property
    def key(self) -> str:
        """Tells the crimps of an operation apart: the label; a joint without a section — by the reason (it has a row of
        its own, with an empty section, as the sheets read an unknown one); "" — one wire of unknown section."""
        return self.label or self.unknown


SOURCE_ROW = "row"
SOURCE_SECTION = "section"
SOURCE_WORDS = {SOURCE_ROW: "по справочнику", SOURCE_SECTION: "по сечению"}
_WIRES_WORDS = {2: "два провода", 3: "три провода", 4: "четыре провода", 5: "пять проводов", 6: "шесть проводов"}


def _wires_words(count: int) -> str:
    return _WIRES_WORDS.get(count, f"{count} проводов")


def _section_table(gost_awg: Mapping[str, int] | None) -> dict[Decimal, int]:
    """ГОСТ section → AWG: the workshop sizes table, the crimp override (1 мм² → 18 AWG) over it."""
    return {**{_decimal(key): int(value) for key, value in (gost_awg or {}).items()}, **GOST_AWG_CRIMP}


def _named_section(mm2: Decimal, gost_awg: Mapping[str, int] | None) -> WireSection:
    """A section the wire's name states: its AWG in the sizes table, else the nearest one."""
    table = _section_table(gost_awg)
    return WireSection(table[mm2] if mm2 in table else _nearest_awg(mm2), mm2)


def wire_section(value: str, gost_awg: Mapping[str, int] | None = None) -> WireSection:
    text = str(value or "")
    awg_match = re.search(r"(\d{1,2})\s*AWG", text, re.IGNORECASE)
    if awg_match:
        awg = int(awg_match.group(1))
        return WireSection(awg, WIRE_AWG_MM2.get(awg, Decimal(0)))

    mm_match = re.search(r"(\d+(?:[.,]\d+)?)\s*мм(?:2|²)", text, re.IGNORECASE)
    mm2 = _decimal(mm_match.group(1)) if mm_match else Decimal(0)
    if not mm2:
        for token in text.split():
            if not re.fullmatch(r"\d+(?:[.,]\d+)?", token):
                continue
            candidate = _decimal(token)
            if Decimal("0.03") <= candidate <= Decimal(16):
                mm2 = candidate
                break
    return _named_section(mm2, gost_awg) if mm2 else WireSection()


# «2x1,5», «4x2x0,52»: numbers joined by «×» in a cable's name.
_SIZE_CHAIN = re.compile(r"\d+(?:[.,]\d+)?(?:[xх×*]\d+(?:[.,]\d+)?)+", re.IGNORECASE)


def stated_core_section(name: str) -> Decimal:
    """The core section, mm², a cable's own name states as «cores × section» («2x1,5» — 1,5); 0 — none. A PROPOSAL for the
    cable's row in the base (`SECTION_FROM_NAME`), never a section to take a norm by: a name is a guess (coordinator
    22.12.2026). Proposed only where it can hardly be anything else: one «×», a decimal number of 1 мм² or more. Below 1 мм²
    signal marks write the core's DIAMETER there («2х0,50» of a 0,2 мм² core), «4x2x0,52» is pairs × diameter, «2x2» pairs;
    «Экран <кабель>» is the cable's braid, not a core of that size."""
    text = str(name or "")
    chains = [re.split(r"[xх×*]", chain, flags=re.IGNORECASE) for chain in _SIZE_CHAIN.findall(text)]
    if len(chains) != 1 or len(chains[0]) != 2 or text.strip().casefold().startswith("экран"):
        return Decimal(0)
    cores, size = chains[0]
    return _decimal(size) if cores.isdigit() and not size.isdigit() and _decimal(size) >= 1 else Decimal(0)


def row_wire_section(row: Mapping[str, object], gost_awg: Mapping[str, int] | None = None) -> WireSection:
    """The section of a wire by its row of the cable bases, for a wire whose name gives none (13.12.2026, «ПВВС
    4x0,35мм, черный»): the row's «AWG» (`SOURCE_ROW`, with the row's section when it has one); else its «Сечение, мм2»
    with the AWG of exactly that section in the sizes table (`gost_awg`, `SOURCE_SECTION`); a section between the
    table's rows — the section alone, never the nearest AWG. Nothing in the row — an empty section."""
    awg = re.fullmatch(r"\s*(\d{1,2})\s*(?:AWG)?\s*", str(row.get("AWG") or ""), re.IGNORECASE)
    mm2 = _decimal(row.get("Сечение, мм2"))
    mm2 = mm2 if mm2 > 0 else Decimal(0)
    if awg:
        return WireSection(int(awg.group(1)), mm2 or WIRE_AWG_MM2.get(int(awg.group(1)), Decimal(0)), source=SOURCE_ROW)
    if not mm2:
        return WireSection()
    table = _section_table(gost_awg)
    return WireSection(table[mm2], mm2, source=SOURCE_SECTION) if mm2 in table else WireSection(0, mm2, source=SOURCE_SECTION)


def fold_wire_section(section: WireSection, gost_awg: Mapping[str, int] | None = None) -> WireSection:
    """A core folded under the contact: the doubled section. A section of the wire's name — its nearest AWG, as before.
    A section from the reference row (`source`) or one whose AWG is unknown — the AWG of exactly the doubled section in
    the sizes table (`SOURCE_SECTION`), else the section alone: never a nearest AWG (review #1452: only the «nearest
    section +10 %» rule bridges a missing norm, and it marks the value)."""
    base = section.mm2 or WIRE_AWG_MM2.get(section.awg, Decimal(0))
    if not base:
        return section
    doubled = (base * 2).quantize(Decimal("0.001"))
    if not section.source and section.awg:
        return WireSection(_nearest_awg(doubled), doubled)
    table = _section_table(gost_awg)
    key = doubled.normalize()
    return WireSection(table[key], doubled, source=SOURCE_SECTION) if key in table else WireSection(0, doubled, source=section.source)


def joint_wire_section(sections: Sequence[WireSection]) -> WireSection:
    """Wires crimped together in one contact («двойной обжим»): one section, the sum of their copper (22.12.2026: 2×1,5 мм²
    is 3 мм² — the norm of one 1,5 мм² wire says nothing about it). A wire of unknown section leaves the whole joint
    unknown. One wire — its own section."""
    if len(sections) == 1:
        return sections[0]
    if not sections or not all(section.copper for section in sections):
        return WireSection(wires=len(sections), unknown=NO_SECTION)
    return WireSection(mm2=sum((section.copper for section in sections), Decimal(0)).quantize(Decimal("0.001")), wires=len(sections),
                       sizes=tuple(sorted(section.copper for section in sections)))


@dataclass(frozen=True)
class CrimpProfile:
    awg_high: int
    awg_low: int
    height: str
    pull_force: str


@dataclass(frozen=True)
class CrimpEntry:
    height: str
    pull_force: str
    listed: bool
    range: bool


# What an entry of a crimp height / pull-out force cell is given for — its label: a size («24 AWG», «0,5 мм²»), a range of them
# («28–24 AWG»), or several wires in one contact: the size of each («22+20 AWG», «сдвоенный провод 1,0+0,5 мм²») or one size and
# how many wires of it («сдвоенный провод 0,5 мм²», «2 x 22 AWG», «22 AWG (2 провода)»). A cell is typed by hand: no repetition here
# may overlap another one, and every one inside a label is bounded — else a long cell of «1/1/1/…» stops the server.
_SIZE = r"\d+(?:[.,]\d+)?"
_UNIT = r"(?:AWG|[мm]{2}(?:\s*²|2(?!\d)|\s+2(?=\s*(?:[:()+–—;,-]|$))))"  # «0,5 мм 2:», but «1,05 мм 22 AWG: …» and «1,05 мм 2 x 22 AWG: …»
_SIZES = rf"{_SIZE}(?:(?:(?:\s*{_UNIT})?\s*\+\s*{_SIZE}){{1,7}}|\s*[–—-]\s*{_SIZE})?\s*{_UNIT}"
# The words for several wires in one contact, read by `_says_several`. No list of words is ever complete: a new one goes here and
# into the lists of `tests/references/test_crimp_cells.py`.
_NUMBER_OF = r"(?<![\d.,мm])"  # a number of its own, not the «2» of «0,5 мм2 провод»
# «по 2,5 мм²», «на 5 Н», «для 3 класса» count no wires — in either alphabet, as `_says_several` reads them.
_NOT_OF_WIRES = rf"(?![.,]\d|\s*(?:{_UNIT}|[мm]{{2}}|[НHN]\b|[кk]г|lb|%|[кk]л(?:[аa][сc]|\b)|[сc]l[аa]ss|[тt]ип))"
_SEVERAL_WORDS = "|".join((
    # by the beginning: сдвоенный, двойной, спаренный, параллельно, совместный, групповой, twin, multi-wire
    r"(?:сдв|дво[йе]н|дв[уе]х|двуж|дважд|удво|спар[ек]|парн|паралл|дубл|дупл|вдво|втро|вчетв|нескольк|совместн|групп|комбин|суммарн|сращ|скру[чт]|пуч[ко]|связк|сплайс|мульти"
    r"|\bстро[ей]н|\bтро[йе]н|\bтр[её]х|\bчетыр|splic|doubl|dupl|parallel|combin|bundl|\btwin|\bdual|\btripl|\bsever|\bmulti|\bjoin|\bgroup|\bcoupl)\w*",
    # whole: два, пара, оба, вместе, both, pcs
    r"\b(?:сд|дв(?:а|е|у|ум|умя|ое|оих|оим|оими)?|пар(?:а|ы|у|е|ой|ою|ам|ами|ах)|об(?:а|е|оих|еих|оим|еим|оими|еими)|тр(?:и|ём|ем|емя|ое|оих)|пят(?:ь|и|ью)|шест(?:ь|и|ью)"
    r"|вместе|сумма|dbl|two|twice|both|pairs?|three|four|together|total|pcs|conductors)\b",
    # two words: «более одного», «больше 1 провода» (not «не более 1,10»), «каждый провод» (not «каждого сечения»), «общее сечение»
    r"\b(?:более|больше|свыше)\s+(?:чем\s+)?(?:один|одн\w*|1\s+(?:провод|жил)\w*)|\bmore\s+than\s+(?:one|1\s+wire)\b|>\s*1\s*(?:провод|жил|wire)\w*",
    r"\b(?:кажд\w*|each)\b(?!\s+(?:сечен|размер|size|section))|\bобщ\w*\s+(?:сечен|площад)\w*|\b(?:соединени\w*|втор\w*|2-?о?[йя]|друг\w*|много)\s+(?:провод|жил)\w*"
    r"|\bещ[её]\s+(?:один|одн|провод|жил)\w*",
    # a number beside a noun: «2пр», «2-х проводов», «2 жилы», «2 кабеля», «2 pcs» («7 жил» are the strands of one); «2 в 1», «по 2:», «для 2»
    rf"{_NUMBER_OF}(?:[2-9]\s*-?\s*(?:[хx]\s*-?\s*)?(?:провод\w*|кабел\w*|wire\w*|conductor\w*|пр(?:ов)?\b)|[1-9]\d\s*(?:провод|кабел)(?:а|я|ов|ей|ами|ями|ам|ям|ах|ях)\b)",
    rf"{_NUMBER_OF}[2-6]\s*-?\s*(?:[хx]\s*-?\s*)?(?:жил\w*|шт\w*|пар\w*|pairs?\b|core\w*|pcs?\b|piece\w*|в\s+(?:один|одн|контакт|терминал|наконечник|гильз|клемм)\w*)",
    rf"(?<![\d.,])[2-9]\s*в\s*1\b(?![.,]?\d)|\b(?:по|для|на|под|при|из|for|of)\s*[2-9]\b{_NOT_OF_WIRES}(?!\s*[–—-]\s*\d)",
    # the number after its noun: «проводов 2», «кол-во проводов: 2», «n=2»; not «провод 2», a wire by its number
    rf"\b(?:провод(?:а|ов|ами|ам)|жил|wires)\s*[=–—-]?\s*[2-6]\b{_NOT_OF_WIRES}|(?:\b(?:кол-?во|количество|qty)\W*(?:(?:провод|жил|wire)\w*)?\W*|\bn\s*=\s*)[2-6]\b{_NOT_OF_WIRES}",
    # «22 AWG (2)»: no force is so small; the American way: «(2) 22 AWG», «2#22 AWG», «2 AWG 22», «2-22 AWG» (a range of sizes is not
    # so wide). Not «2 22 AWG»: «30 AWG: 2 22 AWG: 9» is a force and the next size
    r"\(\s*[23]\s*\)|\(\s*[2-6]\s*\)\s*#?\s*\d{1,2}\s*AWG|(?<![\d.,])[2-6](?:\s*[–—-]\s*#?\s*(?:1[4-9]|2\d|3\d)|\s*#\s*\d{2})\s*AWG|(?<![\d.,])[2-6]\s*AWG\s*#?\d{2}\b",
))
_TIMES_SIGN = (rf"(?:{_NUMBER_OF}[2-6]\s*(?:[×✕✖@]|\*(?=\s*\d)|[хx](?:(?![^\W\d_])|(?=AWG)))"  # «2 x», «2xAWG 22»; not «2 хомута», not «5*», a force with a footnote
               r"|(?:[×✕✖*]|(?:(?<![^\W\d_])|(?<=AWG)|(?<=²))[хx])\s*[2-6](?![.,]?\d))")  # «x2», «22AWGx2»; not «x 2,5», not «max 2»
_SEVERAL, _TIMES = re.compile(_SEVERAL_WORDS, re.IGNORECASE), re.compile(_TIMES_SIGN, re.IGNORECASE)
_TIMES_OF_LABEL = re.compile(rf"{_TIMES_SIGN}|{_NUMBER_OF}[2-6]\s*\*\s*$", re.IGNORECASE)  # in the words of a label its size is cut off: «2*»
# Sizes side by side: added up — «22+20 AWG», «2,5+0,22+0,14 мм²» — or as a pair, «22/22», «22&20 AWG», «22 и 22 AWG», «22-22 AWG». Not «22, 22 AWG»:
# «30 AWG: 22, 22 AWG: 44» is a force and the next size.
_SUM = re.compile(rf"{_SIZE}(?:\s*{_UNIT})?(?:\s*\+\s*(?:{_UNIT}\s*)?{_SIZE}(?:\s*{_UNIT})?){{1,7}}", re.IGNORECASE)
_SHORT = r"\d{1,2}(?:[.,]\d+)?"
_PAIR = re.compile(rf"(?<![\d.,/-])(?=({_SHORT})\s*({_UNIT})?\s*([/\\|&]|\bи\b|\band\b|[–—хx×-])\s*({_SHORT})(?![.,]?\d)(\s*{_UNIT})?)", re.IGNORECASE)  # every two, «1 x 22 и 22»
_LATIN, _CYRILLIC = "aceopxykmtbhACEOPXYKMTBH", "асеорхукмтвнАСЕОРХУКМТВН"  # one letter to the eye
_LOOKALIKES = (str.maketrans(_LATIN, _CYRILLIC), str.maketrans(_CYRILLIC, _LATIN))
_INVISIBLE = dict.fromkeys(map(ord, "\u00ad\u200b\u200c\u200d\u2060\ufeff"))  # a soft hyphen, marks without a width
# A mark of a footnote: «1,10*», «* для двух проводов», «1,10¹», «1) для двух проводов», «см. прим.»; not the times sign of «2*22 AWG»,
# not the number of a heading, «2) Сдвоенный провод:».
_NOTE_SIGN = r"(?:[*†‡#¹²³⁰⁴-⁹]|[(\[]?(?:\d{1,2}|[a-zа-я])[)\]](?!\s*#?\d{1,2}\s*AWG))"
_FOOTNOTE = re.compile(rf"(?:^|[\n;])\s*{_NOTE_SIGN}[^\n;]*(?<![:\s])\s*(?=$|[\n;])|(?<=[^\s;])[^\S\n]*[*†‡#](?![^\S\n]*\d)|(?<=[\d)])\s*[¹²³⁰⁴-⁹]|(?<=\d[^\S\n])\d{{1,2}}\)"
                       r"|\bприм(?:еч\w*)?\b|\bсноск|\bnote\b", re.IGNORECASE)
_NOTE_LINE = re.compile(rf"{_NOTE_SIGN}(?!\s*\d)|прим|сноск|note\b", re.IGNORECASE)
_HOW_MANY = (("паралл", 0), ("общ", 0), ("parallel", 0),  # of what the word begins with; «сплайс», «вместе» do not say
             ("сд", 2), ("дв", 2), ("спар", 2), ("пар", 2), ("об", 2), ("дубл", 2), ("дупл", 2), ("вдв", 2), ("удв", 2), ("do", 2), ("du", 2), ("db", 2), ("tw", 2), ("pa", 2), ("bo", 2),
             ("стр", 3), ("тр", 3), ("втр", 3), ("th", 3), ("tr", 3), ("че", 4), ("вче", 4), ("fo", 4), ("пя", 5), ("ше", 6))
_BESIDE_SEVERAL = re.compile(r"\b(?:провод(?:а|ы|ов|ами|ам|ах)?|жил(?:а|ы|ами|ам|ах)?|wires?|обжим(?:а|е)?|сечени\w*|кажд\w*|пров|пр|шт|по|на|под|для)\b"
                             r"|[\s().,:–—-]+", re.IGNORECASE)
_CABLE = re.compile(r"(?:жиль|провод)н\w*", re.IGNORECASE)  # «3-жильный»: the cable, not the wires of a contact
_NOTED = re.compile(rf"\(\s*({_SIZE}(?:\s*[+–—-]\s*{_SIZE})*)\s*[мm]{{2}}\s*[2²]\s*\)", re.IGNORECASE)
_ENTRY = re.compile(rf"^(.*?)(?<![\d.,])({_SIZES})([^:]{{0,120}}):(.*)$", re.IGNORECASE)
_LABEL_WITHIN = re.compile(rf"{_UNIT}[^:]{{0,120}}:", re.IGNORECASE)
# A whole value: «—», «1,05 - 1,15», «макс. 1,9», «1,10 ± 0,05 (15 Н)», «1,0 (UL1061) / 1,1 (UL1007)».
_NOTES = r"(?:\s*(?:мм|[НN])\b\.?)?(?:\s*\((?!\s*[2-6]\s*\))[^()]*\))*"  # «(2)» before a size may be the number of wires
_NUMBER = rf"(?:(?:макс|мин|max|min)\.?\s*)?{_SIZE}{_NOTES}"
_VALUE = rf"(?:—{_NOTES}|{_NUMBER}(?:\s*[–—±/xх×+-]+\s*{_NUMBER})*)"
_VALUE_FIRST, _WHOLE_VALUE = re.compile(_VALUE, re.IGNORECASE), re.compile(rf"\s*{_VALUE}\s*$", re.IGNORECASE)
_GLUED = re.compile(rf"(:\s*{_VALUE})[.,]?\s+(?={_SIZES}[^:;\n]{{0,120}}:)", re.IGNORECASE)
# A value in it: not digits inside a name («UL1007», «TE 114-18081»), not a count («1 провод»), not a dash between words.
_VALUED = re.compile(r"—(?=\s*(?:$|[;()]))|\d[.,]\d|(?<![\w-])\d{1,4}(?:-\d{1,4})?(?![\d-])(?!\s*(?:провод|жил|wire|core|шт|пр(?:ов)?\b))", re.IGNORECASE)
# What a line break or a «;» tears in two: how the line above ends, how the one under it begins.
_NOUN, _INTO = r"провод|жил|кабел|wire|conductor|core|pcs|piece|шт|пр(?:ов)?\b", r"1\b|один|одн|контакт|терминал|наконечник|гильз|клемм"
_TEARS = tuple((re.compile(rf"(?:{above})$", re.IGNORECASE), re.compile(below, re.IGNORECASE)) for above, below in (
    (r"\+", r"(?:AWG\s*)?\d"), (r"", r"\+\s*(?:AWG\s*)?\d"), (r"\b[2-6]\s*[хx×✕✖@]|^[2-6]\s*\*", rf"AWG\s*\d|{_SIZES}"),  # «22 +» and «20 AWG»; «22» and «+ 20 AWG»; «2 x» and «22 AWG»
    (r"^[хx×✕✖]|\bпо", r"[2-6]\b(?![.,]\d)"), (r"\b[2-9]\s*в", _INTO), (r">\s*1", _NOUN),  # «x», «по» and «2»; «2 в» and «1»; «>1» and «провода»
))
_COUNT_ALONE = re.compile(r"(?<![^\s(])(?<![хx×✕✖*±/+–—-]\s)[2-9](?:\s*-\s*(?:[хx]|о?[йя])?)?$", re.IGNORECASE)  # «2», «2-х» and, under it, «проводов»
_ITS_NOUN = re.compile(rf"-?\s*(?:[хx]\b\s*-?\s*)?(?:{_NOUN}|в\s+(?:{_INTO}))|[хx×✕✖*@]", re.IGNORECASE)
_SIGN_LAST, _SIGN_FIRST = re.compile(r"\s*(?:[/\\|&]|\bи|\band)$", re.IGNORECASE), re.compile(r"(?:[/\\|&]|и\b|and\b)\s*(?:AWG\s*)?\d", re.IGNORECASE)
_SIZE_LAST = re.compile(rf"\d\s*(?:{_UNIT})?$", re.IGNORECASE)
_OF_THE_ENTRY_ABOVE = re.compile(r"^(?:\((?!\s*\d{1,2}\s*\)).*|[хx×✕✖*]\s*[2-6])$", re.IGNORECASE)  # «(2 провода)», «x2»; not «(1) для двух проводов»
_DIGITS = re.compile(r"\d+")
_FORCE_NOTE = re.compile(rf"\(\s*({_SIZE}(?:\s*[–—-]\s*{_SIZE})?)\s*Н?\s*\)\s*$", re.IGNORECASE)


@lru_cache(maxsize=16_384)
def _says_several(text: str) -> bool:
    """The text speaks of several wires in one contact: by a word or a times sign, in either alphabet («cдвоенный» with a Latin c),
    or by sizes side by side — «22+20 AWG», «0,5+0,5», «22/22»; «1,10 +0,05» is a height and its tolerance."""
    text = unicodedata.normalize("NFKC", text).translate(_INVISIBLE)
    if any(pattern.search(read) for read in (text, *map(text.translate, _LOOKALIKES)) for pattern in (_SEVERAL, _TIMES)):
        return True
    for found in _SUM.finditer(text):
        sizes = [_decimal(size) for size in re.findall(_SIZE, re.sub(_UNIT, " ", found[0], flags=re.IGNORECASE))]
        if re.search(_UNIT, found[0], re.IGNORECASE) or re.match(r"[^\d:]*:", text[found.end():]) or min(sizes) * 4 >= max(sizes):
            return True
    return any(_is_pair(*found.groups(), labels=bool(re.match(r"[^\d:]*:", text[max(found.end(4), found.end(5)):]))) for found in _PAIR.finditer(text))


def _is_pair(one: str, its_unit: str | None, sign: str, other: str, unit: str | None, *, labels: bool) -> bool:
    """Two sizes beside each other are two wires — or cannot be told from them («22/20 AWG»). Not «1/0 AWG», «0,5 мм² / 20 AWG» (one
    size), «7/0,25» (the strands of a wire), «28–24 AWG» (a range), «1,0 / 1,1» (values)."""
    sizes, awg = (_decimal(one), _decimal(other)), {name.strip().upper() == "AWG" for name in (its_unit, unit) if name}
    whole = one.isdigit() and other.isdigit()
    if not all(sizes) or len(awg) > 1 or (awg == {True} and not whole) or (sign in "–—-хХxX×" and (sizes[0] != sizes[1] or not (awg or labels))):
        return False
    return bool(awg) or (labels and min(sizes) * 4 >= max(sizes)) or (whole and sizes[0] == sizes[1])


def _torn(above: str, part: str) -> bool:
    """A line break or a «;» stands inside a label or a number of wires here: `part` goes on with what is above it."""
    if _NOTE_LINE.match(above):  # «* для 2 x» and «22 AWG: 1,1»: a footnote is a line of its own
        return False
    if (count := _COUNT_ALONE.search(above)) and _ITS_NOUN.match(part):
        return not ((entry := _ENTRY.match(above)) and entry[4].strip() == count[0])  # «22 AWG: 2» is a height
    if (size := _SIGN_LAST.sub("", above)) != above or _SIGN_FIRST.match(part):
        # «22 /» and «20 AWG: 1,05»; not «22 AWG: 1,10 и» and «20 AWG: 1,20»: two entries, the first has its whole value
        return bool(_SIZE_LAST.search(size)) and not ((entry := _ENTRY.match(size)) and _WHOLE_VALUE.match(entry[4]))
    if _OF_THE_ENTRY_ABOVE.match(part) and not _ENTRY.match(part):
        return _says_several(part)
    if any(ends.search(above) and begins.match(part) for ends, begins in _TEARS):
        return True
    words = _DIGITS.split(above)[-1]  # «более» and, under it, «одного провода»: neither line says it alone
    return words[-1:].isalpha() and not _says_several(above) and not _says_several(part) and _says_several(f"{words} {part}")


def _cell_parts(value: object) -> list[str]:
    """The entries of a cell — for the norm and for the display alike: split at «;» and line breaks, and where the sheet glued a
    size to the whole value before it. Never after a word, «22 +» or «2 x»: on one line the word may belong to either side, and the
    form saves what it shows — «сдвоенный провод; 22 AWG: 1,10» reads worse than the cell did (coordinator 23.12.2026)."""
    parts: list[str] = []
    for item in re.split(r"\n|;", _GLUED.sub(r"\1\n", str(value or "").replace("\\n", "\n"))):
        if not (part := " ".join(item.split())):
            continue
        parts.append(part)
        while len(parts) > 1 and _torn(parts[-2], parts[-1]):  # «22 AWG: 1,10⏎x⏎2»: first «x 2», then all of it
            parts[-2:] = [f"{parts[-2]} {parts[-1]}"]
    return [piece for part in parts for piece in _GLUED.sub(r"\1\n", part).split("\n")]  # «22 AWG: 1,10 22⏎+ 20 AWG: 1,20», now in one line


def _cell_groups(value: object) -> list[list[str]]:
    """The entries of a cell, each with the pieces a «;» inside its brackets cuts off: «22 AWG: 1,10 (обжим; 2 провода)»."""
    groups: list[list[str]] = []
    depth = 0
    for part in _cell_parts(value):
        groups[-1].append(part) if depth else groups.append([part])
        depth = max(0, depth + part.count("(") - part.count(")"))
    return groups


def _words_alone(part: str) -> bool:
    """Words without a value of their own: a heading, a note («Сдвоенный провод (UL1007)», «* для двух проводов»)."""
    return not _VALUED.search(_SEVERAL.sub(" ", _TIMES.sub(" ", part)))


@lru_cache(maxsize=16_384)  # `section_pull_force` reads the cells of every other contact for one section
def _cell_sides(value: object) -> tuple[tuple[tuple[str, ...], ...], tuple[tuple[str, ...], ...]]:
    """The entries of a cell ONE wire may take, and those held back from it. Fail-safe, by the place alone (coordinator 23.12.2026):
    from the first word for several wires — before a value or after it — to the end of the cell nothing is for one wire, whatever
    the layout and whatever stands later: no word turns it back («1-жильный», «одиночный — 1,05» may be said of the wire's make).
    Whose value a note is about the cell alone cannot tell: with a footnote and such a word, or with such words under its last
    value, the whole cell is held back."""
    groups = tuple(map(tuple, _cell_groups(value)))
    texts = ["; ".join(group) for group in groups]
    said = list(map(_says_several, texts))
    notes = sum(1 for _text in takewhile(lambda text: _words_alone(text) and not text.endswith(":"), reversed(texts)))
    whole = any(said) and (any(said[len(said) - notes:]) or _FOOTNOTE.search(str(value or "").replace("\\n", "\n")))
    first = 0 if whole else said.index(True) if any(said) else len(said)
    return groups[:first], groups[first:]


def _for_one_wire(value: object) -> tuple[list[str], list[str]]:
    """The two sides of a cell (`_cell_sides`), piece by piece."""
    parts, held = ([part for group in side for part in group] for side in _cell_sides(value))
    return parts, held


def _text_for_one_wire(value: object) -> str:
    """A cell without a list by AWG as one wire reads it: whole, or only the entries it may take — "", when none of them has a value."""
    parts, held = _for_one_wire(value)
    if not held:
        return str(value or "")
    return "; ".join(parts) if any(map(_VALUED.search, parts)) else ""


@lru_cache(maxsize=16_384)  # `section_pull_force` reads the cells of every other contact for one section
def parse_crimp_profiles(value: str) -> tuple[CrimpProfile, ...]:
    """The entries of a cell for ONE wire, by AWG: «24 AWG: …», «28–24 AWG: …»."""
    profiles = []
    for part in _for_one_wire(value)[0]:
        if profile := _crimp_profile(part):
            profiles.append(profile)
    return tuple(profiles)


def _crimp_profile(part: str) -> CrimpProfile | None:
    """An entry by AWG alone, «24 AWG: …» or «28–24 AWG: …»; the text in brackets after its value is the pull-out force."""
    match = re.match(r"^\s*(\d+)(?:\s*[–—-]\s*(\d+))?\s*AWG\s*:\s*(.*)$", part, re.IGNORECASE)
    if not match:
        return None
    first = int(match.group(1))
    second = int(match.group(2) or first)
    body = match.group(3)
    pull = re.search(r"\(([^)]*)\)\s*$", body)
    height = body[:pull.start()].strip() if pull else body.strip()
    pull_force = re.sub(r"\s*Н\s*$", "", pull.group(1), flags=re.IGNORECASE).strip() if pull else ""
    return CrimpProfile(max(first, second), min(first, second), height, pull_force)


class CrimpLine(NamedTuple):
    """A line of a crimp cell for a table: an entry — its label («22+22 AWG», «» — it has none), its value and the force in brackets
    after it — or `words` alone, in `value`. `under` — the words above it on its side of the cell."""
    label: str
    value: str
    force: str
    words: bool
    under: tuple[str, ...]


def crimp_lines(value: object) -> tuple[list[CrimpLine], list[CrimpLine]]:
    """Every line of a cell, in its order: what one wire may take, and what is held back from it (`_cell_sides`) — a pair's value
    stands under its own words, so that nobody reads it as one wire's (coordinator 23.12.2026)."""
    sides: tuple[list[CrimpLine], list[CrimpLine]] = ([], [])
    for lines, groups in zip(sides, _cell_sides(normalize_crimp_text(value))):
        under: tuple[str, ...] = ()
        for part in map("; ".join, groups):
            if profile := _crimp_profile(part):
                label = "–".join(map(str, dict.fromkeys((profile.awg_high, profile.awg_low)))) + " AWG"
                lines.append(CrimpLine(label, profile.height, profile.pull_force, False, under))
            elif entry := _ENTRY.match(part):
                force = _FORCE_NOTE.search(entry[4])
                shown = (entry[4][:force.start()] if force else entry[4]).strip()
                lines.append(CrimpLine(f"{entry[1]}{entry[2]}{entry[3]}".strip(), shown, force[1] if force else "", False, under))
            else:
                words = part.endswith(":") or not _VALUE_FIRST.match(part) or _words_alone(part) or bool(re.search(_UNIT, part, re.IGNORECASE))
                lines.append(CrimpLine("", part, "", words, under))
                under = (*under, part) if words else under
    return sides


_AWG_LABEL = re.compile(r"^(\d+)\s*[–—-]\s*(\d+)(\s*AWG)", re.IGNORECASE)


def normalize_crimp_text(value: object) -> str:
    """One canonical text for a crimp height / pull force cell: «28 AWG: 0,52–0,58; 26 AWG: 0,56–0,62».
    Russian decimal comma, en dash in ranges, «; » between AWG profiles (also when the sheet glued them with a
    space or a line break), no stray spaces. The meaning is untouched: the norm lookup splits the cell the same way
    (`_cell_parts`) and reads the result as the source. Display-time only; stored rows are not rewritten here — but the form
    of the «Терминалы» screen saves what it shows."""
    parts = []
    for part in _cell_parts(re.sub(r"(\d)\.(\d)", r"\1,\2", str(value or ""))):
        if label := _ENTRY.match(part):  # «22 + 20 AWG» is «22+20 AWG»
            sizes = re.sub(r"(?<=\d)\s*[–—-]\s*(?=\d)", "–", re.sub(r"(?<=\d)\s*\+\s*(?=\d)", "+", label[2]))
            part = f"{label[1]}{sizes}{label[3]}:{label[4]}"
        part = _AWG_LABEL.sub(lambda m: f"{m.group(1)}–{m.group(2)}{m.group(3)}", part)
        part = re.sub(r"(\d)\s*AWG\s*:", r"\1 AWG:", part, flags=re.IGNORECASE)
        part = re.sub(r"(\d)\s+[-–—]\s+(?=\d)", r"\1–", part)
        part = re.sub(r"(\d,\d+)\s*-\s*(?=\d,\d)", r"\1–", part)
        parts.append(part)
    return "; ".join(parts)


_CRIMP_COLUMN = re.compile(r"^(высота обжима|усилие обрыва)")


def normalize_terminal_fields(fields: Mapping[str, str]) -> dict[str, str]:
    """БД.ТЕР fields for display: the crimp height and pull force cells in the canonical text (see above)."""
    out = dict(fields)
    for key, value in fields.items():
        if key in ("terCrimpHeight", "terInsCrimpHeight", "terPullForceMin", "terPullForceMax") or _CRIMP_COLUMN.match(re.sub(r"\s+", " ", key).strip().lower()):
            out[key] = normalize_crimp_text(value)
    return out


def crimp_entry(value: str, awg: int) -> CrimpEntry:
    """What a cell gives ONE wire. A cell without a list by AWG — its whole text, but nothing said for several wires."""
    profiles, text = parse_crimp_profiles(value), _text_for_one_wire(value).strip()
    if not profiles and (text or not str(value or "").strip()):
        return CrimpEntry(text, "", False, False)
    compatible = [item for item in profiles if item.awg_low <= awg <= item.awg_high]
    selected = next((item for item in compatible if item.awg_low == item.awg_high), None)
    selected = selected or (compatible[0] if compatible else None)
    if selected is None:
        return CrimpEntry("", "", True, False)
    return CrimpEntry(
        "" if selected.height == "—" else selected.height,
        selected.pull_force,
        True,
        selected.awg_low != selected.awg_high,
    )


# The mark `terminal_rows` puts on an archived row whose contact another row of the base is too.
ARCHIVED_TWIN = "_archivedTwin"


@dataclass(frozen=True)
class TerminalRecord:
    article: str
    step: str = ""
    strip: str = ""
    l_plus: str = ""
    l_minus: str = ""
    applicator: str = ""
    crimp_height: str = ""
    pull_force_min: str = ""
    pull_force_max: str = ""
    awg_from: str = ""
    awg_to: str = ""
    mm2_from: str = ""
    mm2_to: str = ""
    # The contact card of protocol v5.2 (owner 12.10.2026): the same article in BAG packaging, Male / Female, the
    # insulation crimp, insulation OD, «Металл / Покрытие», max current, the maker's datasheet.
    article_bag: str = ""
    gender: str = ""
    ins_crimp_height: str = ""
    ins_od_from: str = ""
    ins_od_to: str = ""
    material: str = ""
    max_current: str = ""
    datasheet: str = ""
    # The maker («JST», «Molex»): a section outside the terminal's table takes the pull-off force its maker's other
    # contacts carry for that section (owner 10.12.2026).
    maker: str = ""
    # The kind of part — «Тип разъема» («обжимной контакт», «обжимная клемма», …), casefolded; a row without it — by
    # the lug rule (`lugs.ter_kind_of`). Not the series (`terComponent`) and not the gender. The pull-off force of a
    # section is borrowed only from parts of the same kind (review #1382).
    kind: str = CONTACT_KIND
    # An archived row («В архив») that is not the only one of its contact (`ARCHIVED_TWIN`): never taken where an active one is.
    archived_twin: bool = False

    @classmethod
    def from_fields(cls, fields: Mapping[str, str]) -> TerminalRecord:
        # A row stored before the card keys existed still has its sheet columns: they give the card meanwhile.
        card = {**terminal_card_fields(fields), **{key: fields[key] for key in TER_CARD_KEYS if fields.get(key)}}
        return cls(
            maker=str(fields.get("terManufacturer") or fields.get("Производитель") or "").strip(),
            kind=part_kind(fields),
            archived_twin=bool(fields.get(ARCHIVED_TWIN)),
            article_bag=card.get("terArticleBag", ""),
            gender=card.get("terGender", ""),
            ins_crimp_height=card.get("terInsCrimpHeight", ""),
            ins_od_from=card.get("terInsOdFrom", ""),
            ins_od_to=card.get("terInsOdTo", ""),
            material=card.get("terMaterial", ""),
            max_current=card.get("terMaxCurrent", ""),
            datasheet=card.get("terDatasheet", ""),
            article=fields.get("terArticle", ""),
            step=fields.get("terStep", ""),
            strip=fields.get("terStrip", ""),
            l_plus=fields.get("terLPlus", ""),
            l_minus=fields.get("terLMinus", ""),
            applicator=fields.get("terApplicator", ""),
            crimp_height=fields.get("terCrimpHeight", ""),
            pull_force_min=fields.get("terPullForceMin", ""),
            pull_force_max=fields.get("terPullForceMax", ""),
            awg_from=fields.get("awgFrom", ""),
            awg_to=fields.get("awgTo", ""),
            mm2_from=fields.get("mm2From", ""),
            mm2_to=fields.get("mm2To", ""),
        )


def terminal_card(fields: Mapping[str, str]) -> dict[str, str]:
    """The contact card the «Терминалы» screen shows: the record as the generator reads it (REEL / BAG, crimp, AWG,
    insulation, material, current, datasheet) plus the maker, series and product name; crimp texts canonical."""
    shown = normalize_terminal_fields(fields)
    card = {key: str(value or "") for key, value in asdict(TerminalRecord.from_fields(shown)).items()
            if key not in ("kind", "archived_twin")}
    for key, name in (("maker", "terManufacturer"), ("series", "terSeries"), ("product", "terComponent"),
                      ("type", "terType")):
        card[key] = str(shown.get(name) or "")
    return card


def _copper_range(record: TerminalRecord) -> tuple[Decimal, Decimal] | None:
    """The maker's range of a row in mm²: its mm² cells, else its AWG ones as copper; None — the row states no range."""
    for ends in ((_decimal(record.mm2_from), _decimal(record.mm2_to)), (_awg_copper(record.awg_from), _awg_copper(record.awg_to))):
        if all(ends):
            return min(ends), max(ends)
    return None


def _near(copper: Decimal, low: Decimal, high: Decimal) -> bool:
    """±10 % of a section or a range of them: the tolerance of a wire judged by mm² and of a joint (coordinator 22.12.2026,
    the owner's «+10 %»)."""
    return bool(copper and low) and low * Decimal("0.9") <= copper <= high * Decimal("1.1")


def _within_range(records: Iterable[TerminalRecord], section: WireSection) -> bool:
    """The copper of the section lies in the range the rows state together."""
    ranges = [stated for record in records if (stated := _copper_range(record))]
    return bool(ranges) and _near(section.copper, min(low for low, _ in ranges), max(high for _, high in ranges))


def terminal_record_for_section(
    records: Iterable[TerminalRecord], section: WireSection,
) -> TerminalRecord | None:
    compatible = []
    for record in records:
        awg_from, awg_to = _decimal(record.awg_from), _decimal(record.awg_to)
        mm2_from, mm2_to = _decimal(record.mm2_from), _decimal(record.mm2_to)
        fits = False
        if section.awg and awg_from and awg_to:
            fits = min(awg_from, awg_to) <= section.awg <= max(awg_from, awg_to)
        elif section.mm2 and mm2_from and mm2_to:
            fits = min(mm2_from, mm2_to) * Decimal("0.9") <= section.mm2 <= max(mm2_from, mm2_to) * Decimal("1.1")
        if fits:
            compatible.append(record)
    exact = next((
        record for record in compatible
        if (_decimal(record.awg_from) and _decimal(record.awg_from) == _decimal(record.awg_to))
        or (_decimal(record.mm2_from) and _decimal(record.mm2_from) == _decimal(record.mm2_to))
    ), None)
    return exact or (compatible[0] if compatible else None)


_REEL_MARK = re.compile(r"\(\s*n\s*\)\s*$", re.IGNORECASE)


def _spelling(article: object) -> str:
    return "".join(str(article or "").casefold().split())


@lru_cache(maxsize=16_384)  # every row's articles, for every crimp of every card of a refresh
def terminal_key(article: str) -> str:
    """What a contact or a lug is known by however its article is written — one key for the norm lookup, a load, the
    uniqueness check and the archive: without case, spaces, / ( ) _ - and dots. The sign between two digits stays, comma
    and dot alike: «НВИ 2,5-4» is «НВИ 2.5-4», but «НШВ 1,0-12» is not «НШВ 10-12» (coordinator 22.12.2026). An article
    with less than three such signs is only itself."""
    key = re.sub(r"[\s./()_-]", "", re.sub(r"(?<=\d)[.,](?=\d)", ",", str(article or "").casefold()))
    return key if len(key) >= 3 else _spelling(article)


def contact_key(article: str) -> str:
    """`terminal_key` without JST's reel mark: «(N)» is another reel of the same contact (`_asked_texts`). «X» and «X(N)»
    may both be rows of the base; the mark decides only between an archived row and an active one (coordinator
    23.12.2026)."""
    return terminal_key(_REEL_MARK.sub("", str(article or "")))


def _own_articles(record: TerminalRecord) -> tuple[str, ...]:
    return tuple(value for value in (record.article, record.article_bag) if value.strip())


def terminal_rows(records: Sequence[Any], archived: Collection[object]) -> tuple[Mapping[str, Any], ...]:
    """The fields of БД.ТЕР records for a norm lookup, `archived` — the ids of those «В архиве». An archived row is marked
    (`ARCHIVED_TWIN`) when another row is the same contact (`contact_key`) — an active one takes its place, of archived ones
    the card's own spelling decides (`match_terminal`); every other row is handed on as it is."""
    keys = {record.id: {key for value in _own_articles(TerminalRecord.from_fields(record.fields)) for key in (terminal_key(value), contact_key(value))}
            for record in records} if archived else {}
    rows_of = Counter(key for own in keys.values() for key in own)
    return tuple(MappingProxyType({**record.fields, ARCHIVED_TWIN: "1"} if record.id in archived and any(rows_of[key] > 1 for key in keys[record.id])
                                  else dict(record.fields)) for record in records)


@dataclass(frozen=True)
class TerminalMatch:
    rows: tuple[TerminalRecord, ...] = ()
    # The base has the terminal in two active rows whose articles are written differently: whose norm it is nobody can say,
    # so none is taken, not even that of the row written exactly as asked — the articles, for the refusal (`AMBIGUOUS_ROW`).
    rivals: tuple[str, ...] = ()


def _asked_texts(article: str) -> tuple[str, ...]:
    """The texts an article is looked up by, in turn: as written, without JST's «(N)», after the maker's word."""
    text = str(article or "").strip()
    # JST «SYM-001T-P0.6(N)»: «(N)» — внутренняя пометка JST об изменении количества на катушке, контакт тот же
    # (в документации JST артикул без суффикса; 394К.10, 26.10.2026).
    reel_free = _REEL_MARK.sub("", text)
    words = text.split()
    asked = [text, reel_free, " ".join(words[1:])]
    # Complete the documented SYM reel alias for a JST-prefixed article only after every existing path misses.
    # https://www.jst.com/resources/faq/ — (N) on SYM-001T-P0.6 changes the reel quantity, not the contact.
    if words and words[0].casefold() == "jst" and reel_free != text:
        alias = " ".join(reel_free.split()[1:])
        if terminal_key(alias) == terminal_key("SYM-001T-P0.6"):
            asked.append(alias)
    return tuple(dict.fromkeys(value for value in asked if value))


def match_terminal(records: Iterable[TerminalRecord], article: str) -> TerminalMatch:
    """The rows of a terminal by its REEL or BAG article: by every text of `_asked_texts` in turn, in any spelling
    (`terminal_key`). An active row wins over an archived one of the same contact however the card writes it, «(N)» or not;
    an archived one is taken only where no active one is — of several the one written so (coordinator 22–23.12.2026). Two
    active rows of one article are refused (`rivals`); rows written the same are one terminal, a row per section. The
    stored articles keep their spelling (owner 12.10.2026)."""
    records = tuple(records)

    def rows_of(key: str, key_of: Callable[[str], str]) -> list[tuple[TerminalRecord, str]]:
        return [(record, own) for record in records
                if (own := next((value for value in _own_articles(record) if key_of(value) == key), ""))]
    for asked in _asked_texts(article):
        found = rows_of(terminal_key(asked), terminal_key)
        if not found:
            continue
        if all(record.archived_twin for record, _own in found):
            found = ([item for item in rows_of(contact_key(asked), contact_key) if not item[0].archived_twin]
                     or [item for item in found if _spelling(item[1]) == _spelling(asked)] or found)
        else:
            found = [item for item in found if not item[0].archived_twin]
        rivals = tuple(sorted({_spelling(own): own.strip() for _record, own in found}.values()))  # in one order: a warning names them
        return TerminalMatch(rivals=rivals) if len(rivals) > 1 else TerminalMatch(tuple(record for record, _own in found))
    return TerminalMatch()


def matching_terminal_records(records: Iterable[TerminalRecord], article: str) -> tuple[TerminalRecord, ...]:
    """The rows of `match_terminal`; none — the base has no such terminal, or has it twice (`TerminalMatch.rivals`)."""
    return match_terminal(records, article).rows


# Why a crimp has no norm of its own: `TerminalSectionResolution.reason`, `terminalNorm.gaps` of a card. The words of each are
# the warning's (`etk_builder._norm_gap_words`).
NO_ROW = "no_row"  # the base has no row of the terminal
AMBIGUOUS_ROW = "ambiguous_row"  # two active rows of the article (`TerminalMatch.rivals`): none is taken
# The wire is outside the maker's range; several wires — also further than 10 % from a listed section; he lists other wires together.
OUT_OF_RANGE = "out_of_range"
NO_VALUE = "no_value"  # the cells of the row are empty
NO_ENTRY = "no_entry"  # they are filled, and the row holds the section, but none of their entries is for it
FOR_SEVERAL = "for_several"  # they are for several wires in one contact, with this wire's size among them or with nothing else: none for one
AMBIGUOUS_ENTRY = "ambiguous_entry"  # different norms that name sections or wires equally near to those of a joint: none is taken
NO_RANGE = "no_range"  # they are filled, the range of the row is not («17–»): which wires it is for nobody can say
NO_SECTION = "no_section"  # the section of the wire, or of one of the wires of a joint, is unknown
SECTION_FROM_NAME = "section_from_name"  # the same, but the cable's name states one (`stated_core_section`): a base row to fill
# One wire of unknown section where the operation still shows a number, the row's own, given there without a section:
SECTION_UNCONFIRMED = "section_unconfirmed"
PAIRING_UNKNOWN = "pairing_unknown"  # the card does not divide the wires into the terminals in one way
PAIRING_DIFFERS = "pairing_differs"  # the contacts pair the wires otherwise than the sheet lists them (`etk_builder._double_crimp_rows`)


@dataclass(frozen=True)
class TerminalSectionResolution:
    section: str
    crimp_height: str
    pull_force: str
    applicator: str
    range_only: bool
    found: bool
    # A section outside the terminal's table (owner 10.12.2026): `crimp_height` is calculated from the table's nearest edge section
    # (`height_from`, «22 AWG», «0,5 мм²») +10 % (thicker wire; thinner — see `height_thinner`); `found` stays False — the maker's
    # table has no such norm.
    height_from: str = ""
    # The section is THINNER than the table (coordinator 17.12.2026): the height is the thinnest section's −10 % (less
    # copper — a lower crimp; +10 % would give a weak one), only for a wire of at least `THINNER_MIN_RATIO` of it.
    height_thinner: bool = False
    # The pull-off force of such a section: the most frequent value other contacts carry for it — of the same maker
    # (`pull_maker`, «JST») or, without data for the maker, of all makers (`pull_maker` empty).
    pull_calculated: bool = False
    pull_maker: str = ""
    # A thinner wire (coordinator 17.12.2026): the pull-off force is the smaller of the per-section pick and the
    # contact's OWN value at the table's thinnest section; when the own one is taken, that section («16 AWG»).
    pull_own_from: str = ""
    # Neither found nor calculated: why (`NO_ROW` … `PAIRING_DIFFERS`); "" — there is a norm.
    reason: str = ""
    # Of `OUT_OF_RANGE`: what the rows do give — the maker's range («1,5–2,5 мм²»); for several wires inside it, the
    # listed section nearest to them («22 AWG (0,33 мм²)»); or the only wires he gives a norm for, together («22+20 AWG»).
    # Of `AMBIGUOUS_ENTRY`: `nearest` — what those norms are given for.
    range: str = ""
    nearest: str = ""
    listed: str = ""

    @property
    def key(self) -> str:
        """`WireSection.key` of the section it is about."""
        return self.section or self.reason

    @property
    def calculated(self) -> bool:
        return bool(self.height_from)

    @property
    def height_note(self) -> str:
        return calculated_height_note(self.height_from, self.height_thinner) if self.height_from else ""

    @property
    def pull_note(self) -> str:
        if self.pull_own_from:
            return f"по самому тонкому сечению таблицы, {self.pull_own_from}"
        return calculated_pull_note(self.pull_maker) if self.pull_calculated else ""


@dataclass(frozen=True)
class TerminalResolution:
    applicator: str
    crimp_height: str
    pull_force: str
    by_section: tuple[TerminalSectionResolution, ...]
    # The height or the force shown is the row's own, given there without a section: no wire of the operation has a norm.
    row_value: bool = False
    rivals: tuple[str, ...] = ()  # the articles of `AMBIGUOUS_ROW` (`TerminalMatch.rivals`)


# A wire thicker than the maker's table: the thickest section's height +10 % (owner 10.12.2026: «берём от ближайшего
# +10% где-то»), to be confirmed on trial samples. Never written back to БД.ТЕР.
CALCULATED_HEIGHT_FACTOR = Decimal("1.10")
# A wire THINNER than the maker's table (coordinator 17.12.2026, 389К.3: 1,0 мм² on a contact tabled for 16 AWG): the
# thinnest section's height −10 %; a wire below this share of the thinnest section's copper has no norm.
THINNER_HEIGHT_FACTOR = Decimal("0.90")
THINNER_MIN_RATIO = Decimal("0.7")
_HEIGHT_NUMBER = r"\d+(?:[.,]\d+)?"
_HEIGHT_VALUE = re.compile(rf"^\s*({_HEIGHT_NUMBER})\s*(?:([-–—]|±)\s*({_HEIGHT_NUMBER}))?\s*(?:мм)?\s*$", re.IGNORECASE)


def height_rule_text(thinner: bool = False) -> str:
    """The sign of the rule in words: «+10 %» for a wire thicker than the maker's table, «−10 %» for a thinner one."""
    return "−10 %" if thinner else "+10 %"


def calculated_height_note(height_from: str, thinner: bool = False) -> str:
    return f"расчётная: вне диапазона производителя, от {height_from} {height_rule_text(thinner)} — подтвердить на пробных образцах"


def calculated_pull_note(maker: str) -> str:
    return f"по сечению, как у других контактов {maker}" if maker else "по сечению, как у контактов других производителей"


def _comma(value: Decimal) -> str:
    return format(value, "f").replace(".", ",")


def scaled_crimp_height(value: str, factor: Decimal = CALCULATED_HEIGHT_FACTOR) -> str:
    """«0,90 - 1,00» → «0,99–1,10»: each bound × `factor`, rounded to 0,01 мм; «1,10 ± 0,05» scales the nominal and
    keeps the tolerance. Anything else (text, several values) → "" — not calculated."""
    match = _HEIGHT_VALUE.match(str(value or ""))
    if not match:
        return ""

    def scaled(text: str) -> str:
        return _comma((_decimal(text) * factor).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    low, separator, other = match.groups()
    if not separator:
        return scaled(low)
    if separator == "±":
        return f"{scaled(low)} ± {_comma(_decimal(other))}"
    return f"{scaled(low)}–{scaled(other)}"


def _heights_by_mm2(record: TerminalRecord) -> list[_CellEntry]:
    """The heights a row lists for ONE wire by mm² («0,35 мм²: …», «18 AWG (0,75 мм²): …»); [] — it lists them by AWG or not at all,
    or an entry has other words («1,50 мм2 (FLU): …»): whom that is for the cell alone cannot tell."""
    entries = [] if parse_crimp_profiles(record.crimp_height) else _cell_entries(record, "\n".join(_for_one_wire(record.crimp_height)[0]), None)
    return entries if all(entry.named for entry in entries) else []


def _listed_by_mm2(candidates: Sequence[TerminalRecord], section: WireSection) -> tuple[_CellEntry, TerminalRecord] | None:
    """The entry of a list by mm² for a wire no row's range holds: one that names its section within ±10 %, the nearest (coordinator
    23.12.2026: «0,35 - 0,5 мм2: 0,80» of a row whose range ends at 0,35 is the height of a 0,5 мм² wire)."""
    near = _nearest_entries(((entry, record) for record in candidates for entry in _heights_by_mm2(record)), section)
    return near[0] if len({(entry.value, entry.pull_force) for entry, _record in near}) == 1 and near[0][0].value else None


def _nearest_table_height(candidates: Sequence[TerminalRecord], section: WireSection) -> tuple[WireSection, str, bool] | None:
    """(section, height, thinner) of the table's edge nearest to a wire OUTSIDE the terminal's own table: the thickest section when
    the wire is thicker than every one (thinner False; +10 %), the thinnest one when the wire is thinner than every one and carries
    at least `THINNER_MIN_RATIO` of its copper (thinner True; −10 %). A section inside the table's span, a wire too thin or of
    unknown section — None: there is no norm, and the reason is told (`_gap`).
    The table is the list of the heights — by AWG («28 AWG: …; 22 AWG: …») or by mm² («0,35 мм²: …; 0,5 мм²: …»), one rule for
    both (coordinator 23.12.2026). A height without a list belongs to its row's own range: no wire outside gets it or a value
    calculated from it (review #1382)."""
    rows = [record for record in candidates if record.crimp_height.strip()]
    lists = [parse_crimp_profiles(record.crimp_height) for record in rows]
    if by_awg := all(lists):
        table = [(_nominal(item.awg_high), _nominal(item.awg_low), item.height) for items in lists for item in items]
    else:
        by_mm2 = [_heights_by_mm2(record) for record in rows]
        table = [(WireSection(mm2=entry.span[0]), WireSection(mm2=entry.span[-1]), entry.value) for items in by_mm2 for entry in items] if all(by_mm2) else []
    if not table or not (section.awg if by_awg else section.copper):
        return None
    # A row whose range covers the section lists it (review #1382): an empty height there is the maker's «no value», not a section
    # outside the table — never a value from the neighbouring section. Beside a table by AWG the range is the AWG cells alone.
    if terminal_record_for_section((record for record in candidates if not by_awg or (_decimal(record.awg_from) and _decimal(record.awg_to))), section):
        return None

    def size(of: WireSection) -> Decimal:  # grows with the copper
        return Decimal(-of.awg) if by_awg else of.copper
    thinnest, thickest = min((thin for thin, _thick, _height in table), key=size), max((thick for _thin, thick, _height in table), key=size)
    if size(thinnest) <= size(section) <= size(thickest):
        return None
    thinner = size(section) < size(thinnest)
    edge = thinnest if thinner else thickest
    copper = section.mm2 or WIRE_AWG_MM2.get(section.awg)
    if thinner and (not copper or not edge.mm2 or copper / edge.mm2 < THINNER_MIN_RATIO):
        return None
    heights = {height.strip() for thin, thick, height in table if size(thin if thinner else thick) == size(edge)} - {"", "—"}
    return (edge, heights.pop(), thinner) if len(heights) == 1 else None


def _nominal(awg: int) -> WireSection:
    return WireSection(awg, WIRE_AWG_MM2.get(awg, Decimal(0)))


def _only_for_several(value: object) -> bool:
    """A cell of norms for several wires alone: no value stands before the first word for them."""
    parts, held = _for_one_wire(value)
    return bool(held) and not any(map(_VALUED.search, parts))


def _pull_cells(record: TerminalRecord) -> tuple[str, str]:
    """The force cells of a row as ONE wire reads them: nothing beside heights that are only for several wires — the force of such a
    row is theirs, though its cell does not say so (coordinator 23.12.2026)."""
    return ("", "") if _only_for_several(record.crimp_height) else (record.pull_force_min, record.pull_force_max)


def _single_section_pull(record: TerminalRecord, section: WireSection) -> Decimal | None:
    """The pull-off force a record states for exactly this section: an entry «20 AWG: 63,7», or the one number of a row of this
    section alone; a range («28–22 AWG: 9,8–39,2») is not a value of the section. A section without an AWG, the edge of a table by
    mm², — by its mm²."""
    cell, _upper = _pull_cells(record)
    if not section.awg:
        stated = [(entry, entry.value) for entry in _cell_offers(record, cell, cell, None)] + [(entry, entry.pull_force) for entry in _heights_by_mm2(record)]
        near = [(entry.off(section), value) for entry, value in stated if not (entry.ranged or entry.together) and re.fullmatch(_HEIGHT_NUMBER, value)]
        return min((_decimal(value).normalize() for off, value in near if off is not None), default=None)
    stated = [*((item, item.height) for item in parse_crimp_profiles(cell)), *((item, item.pull_force) for item in parse_crimp_profiles(record.crimp_height))]
    for profile, value in stated:
        if profile.awg_low == profile.awg_high == section.awg and re.fullmatch(_HEIGHT_NUMBER, value.strip()):
            return _decimal(value).normalize()
    awg_from, awg_to = _decimal(record.awg_from), _decimal(record.awg_to)
    if awg_from == awg_to == section.awg and not parse_crimp_profiles(cell) and re.fullmatch(_HEIGHT_NUMBER, cell.strip()):
        return _decimal(cell).normalize()
    return None


def section_pull_force(
    records: Sequence[TerminalRecord], own: Sequence[TerminalRecord], awg: int,
) -> tuple[str, str] | None:
    """(force, maker) for a section the terminal's table lacks (owner 10.12.2026: «отрыв … фиксированный на сечение»):
    the most frequent value OTHER contacts of the terminal's maker carry for this AWG; none for the maker — the most
    frequent across all makers (maker ""); a tie — the smaller value; no data, or a wire without an AWG — None."""
    if not awg:
        return None
    own_ids = {id(record) for record in own}
    kind = next((record.kind for record in own), CONTACT_KIND)
    maker = next((record.maker for record in own if record.maker), "").casefold()
    others = [record for record in records if id(record) not in own_ids and record.kind == kind]

    def most_frequent(pool: Iterable[TerminalRecord]) -> Decimal | None:
        counts: dict[Decimal, int] = {}
        for record in pool:
            value = _single_section_pull(record, WireSection(awg))
            if value is not None:
                counts[value] = counts.get(value, 0) + 1
        return min(counts, key=lambda value: (-counts[value], value)) if counts else None
    if maker:
        value = most_frequent(record for record in others if record.maker.casefold() == maker)
        if value is not None:
            return _comma(value), next(record.maker for record in own if record.maker)
    value = most_frequent(others)
    return (_comma(value), "") if value is not None else None


def _calculated(
    item: TerminalSectionResolution, records: Sequence[TerminalRecord], candidates: Sequence[TerminalRecord],
    section: WireSection,
) -> TerminalSectionResolution:
    """A section the maker's table has no norm for: thicker than the table (or thinner by at most 30 % of copper) — the calculated height and, when the
    table states none either, the section's pull-off force of other contacts. Otherwise `item` unchanged."""
    nearest = _nearest_table_height(candidates, section)
    if not nearest:
        return item
    edge, table_height, thinner = nearest
    height = scaled_crimp_height(table_height, THINNER_HEIGHT_FACTOR if thinner else CALCULATED_HEIGHT_FACTOR)
    if not height:
        return item
    pull = None if item.pull_force else section_pull_force(records, candidates, section.awg)
    own_from = ""
    if thinner and not item.pull_force:
        # A thinner wire cannot pull harder than the contact's own value at its thinnest section: the smaller of the two.
        own = next((value for value in (_single_section_pull(record, edge) for record in candidates) if value is not None), None)
        if own is not None and (pull is None or own <= _decimal(pull[0])):
            pull, own_from = (_comma(own), ""), edge.label
    return replace(
        item, crimp_height=height, height_from=edge.label, height_thinner=thinner,
        pull_force=pull[0] if pull else item.pull_force, pull_calculated=bool(pull), pull_maker=pull[1] if pull else "",
        pull_own_from=own_from,
    )


def _mm2_words(*sections: Decimal) -> str:
    return "–".join(dict.fromkeys(_comma(mm2.normalize()) for mm2 in sections)) + " мм²"


def _range_words(records: Iterable[TerminalRecord]) -> str:
    """The maker's range of the rows together, as they write it: «1,5–2,5 мм²»; of a contact with AWG cells — «28–22 AWG
    (0,08–0,33 мм²)». No row states one — ""."""
    ranged = [(record, stated) for record in records if (stated := _copper_range(record))]
    if not ranged:
        return ""
    mm2 = _mm2_words(min(low for _record, (low, _high) in ranged), max(high for _record, (_low, high) in ranged))
    sizes = [size for record, _stated in ranged for size in (_decimal(record.awg_from), _decimal(record.awg_to))]
    if not all(sizes) or any(record.kind == LUG_KIND for record, _stated in ranged):
        return mm2
    return "–".join(dict.fromkeys(str(int(size)) for size in (max(sizes), min(sizes)))) + f" AWG ({mm2})"


def _label_sections(record: TerminalRecord, awg: int, gost_awg: Mapping[str, int] | None) -> tuple[Decimal, ...]:
    """The sections, mm², an AWG label in a row's cell stands for: of a contact — the AWG itself, at the ends of its range
    too (the row's mm² cells say what fits the contact, not whose norm it is); of a lug — what the workshop's sizes table
    reads as this AWG, its rows being ГОСТ sections written as AWG («18 AWG» is 0,75 and 1)."""
    listed = [mm2 for mm2, size in _section_table(gost_awg).items() if size == awg] if record.kind == LUG_KIND else []
    return tuple(listed) or (_awg_copper(awg),)


def _ratio(one: Decimal, other: Decimal) -> Decimal:
    return max(one / other, other / one)


def _read_parts(value: object) -> list[str]:
    """The entries of a cell as several wires in one contact read them: words on a line of their own or before a colon («Сдвоенный
    провод: 22 AWG: 1,10; 20 AWG: 1,20») are said of every entry up to the next heading. Under other words («Одиночный провод:») an
    entry for several wires («2 x 22 AWG») speaks for itself."""
    parts, said = [], ""
    for part in map("; ".join, _cell_groups(value)):
        if entry := _ENTRY.match(part):
            words, heads = entry[1].rpartition(":")[0], ":" in entry[1]
        else:
            words, heads = part, part.endswith(":") or (_words_alone(part) and not part.startswith("("))
        if heads:
            said = words.strip(" :")
        own = heads or not said or (not _says_several(said) and _says_several(part))
        parts.append(part if own else f"{said} {part}")
    return parts


@dataclass(frozen=True)
class _Label:
    """What an entry of a cell says it is for, to several wires in one contact."""
    sizes: tuple[tuple[str, str], ...] = ()  # («22», «AWG») — one, the two ends of a range, or of each wire of «22+20 AWG»
    ranged: bool = False
    noted: tuple[Decimal, ...] = ()  # «18 AWG (0,75 мм²)»: the sections the maker himself means, mm²
    together: bool = False  # it speaks of several wires in one contact
    wires: int = 0  # how many; 0 — it does not say, or says two numbers
    clear: bool = False  # it says nothing else; «провод ПВХ 22 AWG» — whom that is for the cell alone cannot tell
    text: str = ""
    value: str = ""


def _how_many(words: Iterable[str]) -> set[int]:
    """How many wires each of the words says; 0 — it does not («сплайс», «вместе»)."""
    return {int(digits[0]) if (digits := re.search(r"[2-9]\d*", word)) else next((count for stem, count in _HOW_MANY if word.casefold().startswith(stem)), 0)
            for word in words}


@lru_cache(maxsize=16_384)
def _label(part: str) -> _Label | None:
    """The label of an entry; None — a value alone, for no size and no number of wires («0,85», «9,8–19,6»)."""
    if not (found := _ENTRY.match(part)):
        return _Label(together=True, text=part, value="" if _words_alone(part) else part) if _says_several(part) else None
    before, written, after, value = found.groups()
    given = re.findall(rf"({_SIZE})\s*({_UNIT})?", written, re.IGNORECASE)
    units = ["AWG" if (unit or given[-1][1]).upper() == "AWG" else "мм²" for _size, unit in given]
    note = _NOTED.search(after) if set(units) == {"AWG"} else None
    noted = tuple(_decimal(size) for size in re.findall(_SIZE, note[1])) if note else ()
    noted = noted if len(noted) == len(given) else ()
    words, bracketed = before + (after.replace(note[0], " ") if noted else after), " ".join(re.findall(r"\([^()]*\)", value))
    times = _TIMES_OF_LABEL.findall(words)
    counts = _how_many([*times, *_SEVERAL.findall(words), *_SEVERAL.findall(bracketed), *_TIMES.findall(bracketed)]) | ({len(given)} if "+" in written else set())
    counts = counts - {0} or counts  # «провода вместе 22+20 AWG»: the sizes say it
    together = _says_several(part)
    rest = _BESIDE_SEVERAL.sub("", _SEVERAL.sub("", _TIMES_OF_LABEL.sub("", words))) or _CABLE.search(words) if together else words.strip()
    # «1,10 (2 провода)» is said of this entry; «1,10 сдвоенный провод» may begin the next one, «1,10 x 2» may be a width.
    loose = _LABEL_WITHIN.search(value) or _says_several(re.sub(r"\([^()]*\)", " ", value))
    return _Label(
        sizes=tuple((size.replace(".", ","), unit) for (size, _unit), unit in zip(given, units)), ranged="+" not in written and len(given) > 1,
        noted=noted, together=together, wires=min(counts) if len(counts) == 1 else 0, clear=not (rest or loose or (times and "+" in written)),
        text=part if _says_several(value) else f"{before}{written}{after}".strip(), value=value.strip(),
    )


@dataclass(frozen=True)
class _CellEntry:
    """An entry of a cell as several wires in one contact read it: the sections it names, mm² with their words («22 AWG (0,33 мм²)»,
    «0,5 мм²») — one, both a lug's AWG stands for, or the ends of a range — or, `together`, the wires it is given for in one
    contact, by their mm² from the thinnest. One that names neither is for something the cell alone cannot tell: nobody's."""
    value: str
    pull_force: str = ""
    label: str = ""  # «28–24 AWG», «22+20 AWG», «0,5+0,5 мм²»; of what cannot be told — as the row writes it
    named: tuple[tuple[Decimal, str], ...] = ()
    ranged: bool = False
    together: bool = False
    wires: tuple[Decimal, ...] = ()
    listed: bool = True  # False — the text of a cell without a list, in a row of one section

    @property
    def span(self) -> tuple[Decimal, ...]:
        """The wires, the sections, or the two ends of the range."""
        sections = self.wires or tuple(sorted(mm2 for mm2, _words in self.named))
        return (sections[0], sections[-1]) if self.ranged else sections

    def off(self, section: WireSection) -> Decimal | None:
        """How far from the wires what it names is, as a ratio: 1 — exactly theirs; None — further than ±10 % (coordinator
        22.12.2026: 2×26 AWG are 0,26 мм² — a fifth under the 0,33 of 22 AWG)."""
        if self.together:
            pairs = tuple(zip(section.sizes, self.wires)) if len(section.sizes) == len(self.wires) else ()
            return max(_ratio(*pair) for pair in pairs) if pairs and all(_near(wire, size, size) for wire, size in pairs) else None
        if self.ranged:
            low, high = self.span[0], self.span[-1]
            return max(Decimal(1), low / section.copper, section.copper / high) if _near(section.copper, low, high) else None
        return min((_ratio(section.copper, mm2) for mm2 in self.span if _near(section.copper, mm2, mm2)), default=None)


def _entry_together(label: _Label, value: str, pull_force: str) -> _CellEntry:
    """An entry for several wires in one contact. Which ones — by the size of each, or by one size and how many; a range of sizes
    or other words do not say it: such an entry is nobody's, and yet the maker lists his joints."""
    sizes = label.noted or tuple(_awg_copper(size) if unit == "AWG" else _decimal(size) for size, unit in label.sizes)
    if not label.clear or not label.wires or label.ranged or not all(sizes):
        return _CellEntry(value, pull_force, f"«{label.text}»", together=True)
    times, alike = 1 if len(sizes) > 1 else label.wires, len({unit for _size, unit in label.sizes}) == 1
    names = "+".join([size if alike else f"{size} {unit}" for size, unit in label.sizes] * times) + (f" {label.sizes[0][1]}" if alike else "")
    return _CellEntry(value, pull_force, names, together=True, wires=tuple(sorted(sizes * times)))


def _entry_of_section(record: TerminalRecord, label: _Label, value: str, pull_force: str, gost_awg: Mapping[str, int] | None) -> _CellEntry:
    """An entry for a section or a range of them, whatever wires carry it. Other words beside it — nobody's."""
    named: list[tuple[Decimal, str]] = []
    for number, (size, unit) in enumerate(label.sizes if label.clear else ()):
        if unit == "мм²":
            named.append((_decimal(size), _mm2_words(_decimal(size))))
        elif label.noted:
            named.append((label.noted[number], f"{size} AWG ({_mm2_words(label.noted[number])})"))
        else:
            named += [(mm2, _mm2_words(mm2) if record.kind == LUG_KIND else f"{size} AWG ({_mm2_words(mm2)})")
                      for mm2 in _label_sections(record, int(_decimal(size)), gost_awg) if mm2]
    shown = "–".join(size for size, _unit in label.sizes) + f" {label.sizes[-1][1]}" if label.ranged else ", ".join(words for _mm2, words in named)
    return _CellEntry(value, pull_force, shown, tuple(named), label.ranged and bool(named))


def _cell_entries(record: TerminalRecord, value: str, gost_awg: Mapping[str, int] | None) -> list[_CellEntry]:
    """The entries of a cell that say what they are for; a text that does not («0,85», «9,8–19,6») has none."""
    entries = []
    for label in filter(None, map(_label, _read_parts(value))):
        force = _FORCE_NOTE.search(label.value)
        text, pull_force = (label.value[:force.start()] if force else label.value).strip(), force[1] if force else ""
        text = "" if text == "—" else text
        entries.append(_entry_together(label, text, pull_force) if label.together else _entry_of_section(record, label, text, pull_force, gost_awg))
    return entries


def _cell_offers(record: TerminalRecord, value: str, text: str, gost_awg: Mapping[str, int] | None) -> list[_CellEntry]:
    """What a cell has for several wires in one contact: its entries; a cell without a list — its `text`, in a row of ONE section.
    A value for a whole range of sections without a word is not theirs (coordinator 23.12.2026)."""
    entries = _cell_entries(record, value, gost_awg)
    only = _only_section(record, gost_awg) if not entries and value.strip() and ":" not in value else ()
    return [_CellEntry(text.strip(), label=_range_words((record,)), named=tuple((mm2, "") for mm2 in only), listed=False)] if only else entries


def _pull_offers(record: TerminalRecord, heights: Sequence[_CellEntry], gost_awg: Mapping[str, int] | None) -> list[_CellEntry]:
    """What the force cells of a row have for several wires in one contact. A force without a label follows the heights: beside
    heights that are only for one joint it is that joint's (coordinator 23.12.2026)."""
    cells = [cell.strip() for cell in (record.pull_force_min, record.pull_force_max) if cell.strip()]
    joints = {entry.wires or entry.label: entry for entry in heights if entry.together}
    if cells and len(joints) == 1 and _only_for_several(record.crimp_height) and not any(":" in cell or _says_several(cell) for cell in cells):
        [joint] = joints.values()
        return [replace(joint, value=" - ".join(dict.fromkeys(cells)), pull_force="")]
    return _cell_offers(record, record.pull_force_min, _plain_pull(record), gost_awg)


def _listed_joints(entries: Iterable[_CellEntry]) -> str:
    """The wires a norm is given for only together: «22+22, 22+20, 20+20 AWG», «0,5+0,5 мм², 1,0+0,5 мм²»; none — ""."""
    labels = list({entry.wires or entry.label: entry.label for entry in entries if entry.together and entry.value}.values())
    if labels and all(label.endswith(" AWG") for label in labels):
        return ", ".join(label.removesuffix(" AWG") for label in labels) + " AWG"
    return ", ".join(labels)


def _unfilled(rows: Iterable[TerminalRecord], stated: bool) -> str:
    """Why rows that may be for the wire give it nothing: their cells are empty (`NO_VALUE`); they are filled, but no entry is for
    this section (`NO_ENTRY`) — or no range is, and nobody can say for which wires they are (`NO_RANGE`; `stated` — one is)."""
    if not any(value.strip() for row in rows for value in (row.crimp_height, row.pull_force_min, row.pull_force_max)):
        return NO_VALUE
    return NO_ENTRY if stated else NO_RANGE


def _gap(
    item: TerminalSectionResolution, candidates: Sequence[TerminalRecord], record: TerminalRecord | None, section: WireSection,
) -> TerminalSectionResolution:
    """Why one wire has no norm of a terminal the base has."""
    left, held = _for_one_wire(record.crimp_height or record.pull_force_min) if record else ([], [])
    sizes = {_decimal(size) for part in held if (entry := _ENTRY.match(part)) for size in re.findall(_SIZE, entry[2])}
    if held and (not any(map(_VALUED.search, left)) or Decimal(section.awg) in sizes or section.mm2 in sizes):
        return replace(item, reason=FOR_SEVERAL)
    stated = _range_words(candidates)
    if record is None and stated and not _within_range(candidates, section):
        return replace(item, reason=OUT_OF_RANGE, range=stated)
    return replace(item, reason=_unfilled((record,) if record else candidates, bool(record or stated)))


def _only_section(record: TerminalRecord, gost_awg: Mapping[str, int] | None) -> tuple[Decimal, ...]:
    """The section a row of ONE section is for — its range begins and ends with it; () — a row of a range. By it a cell without a
    list is given: of a contact its AWG, of a lug its mm² (`_label_sections`)."""
    awg, mm2 = ({_decimal(end) for end in ends} for ends in ((record.awg_from, record.awg_to), (record.mm2_from, record.mm2_to)))
    by_awg = _label_sections(record, int(min(awg)), gost_awg) if len(awg) == 1 and min(awg) else ()
    by_mm2 = tuple(mm2) if len(mm2) == 1 and min(mm2) else ()
    return (by_mm2 or by_awg) if record.kind == LUG_KIND else (by_awg or by_mm2)


def _inside(one: Sequence[Decimal] | None, other: Sequence[Decimal] | None) -> bool:
    return bool(one and other) and tuple(one) != tuple(other) and other[0] <= one[0] and one[-1] <= other[-1]


def _closer(one: tuple[_CellEntry, TerminalRecord], other: tuple[_CellEntry, TerminalRecord]) -> bool:
    """Of two entries equally near to the wires `one` says it closer: its range lies inside the other's; of the same section or
    wires — its row's does: a row of one section goes before a row of many."""
    (entry, record), (wide, row) = one, other
    if entry.span == wide.span:
        return _inside(_copper_range(record), _copper_range(row))
    return not entry.together and _inside(entry.span, wide.span)


def _nearest_entries(offers: Iterable[tuple[_CellEntry, TerminalRecord]], section: WireSection) -> list[tuple[_CellEntry, TerminalRecord]]:
    """The entries nearest to several wires in one contact, with their rows: exactly theirs first, then by the ratio to them
    (coordinator 23.12.2026: 2×0,12 мм² are nearer to 0,25 than to 0,22); a size goes before a range that holds it, a height
    before a force alone. Several — none of them says it closer (`_closer`): the wires have a norm only if they all say the same."""
    near = [((entry.ranged, off, not entry.value, not record.crimp_height.strip()), (entry, record))
            for entry, record in offers if (off := entry.off(section)) is not None]
    best = min((rank for rank, _offer in near), default=None)
    first = [offer for rank, offer in near if rank == best]
    return [offer for offer in first if not any(_closer(other, offer) for other in first)]


def _nearest_words(entries: Iterable[_CellEntry], copper: Decimal) -> str:
    """The section the entries name that is nearest to `copper`: «22 AWG (0,33 мм²)», of a lug — «1,5 мм²»."""
    listed = [(_ratio(mm2, copper), words) for entry in entries if entry.listed for mm2, words in entry.named]
    return min(listed)[1] if listed else ""


def _joint_resolution(
    candidates: Sequence[TerminalRecord], section: WireSection, gost_awg: Mapping[str, int] | None,
) -> TerminalSectionResolution:
    """The norm of several wires in one contact: only the maker's own, of a row whose range holds their copper together, and only
    from an entry that names a section within ±10 % of it, the nearest one (`_nearest_entries`). A contact its maker lists by the
    wires together — only exactly those wires, each within the same ±10 % (1+1 мм² are no «18+18 AWG»). No calculated value (the
    «nearest +10 %» of 10.12.2026 was given for one wire), no number at all beside a reason."""
    item = TerminalSectionResolution(section=section.label, crimp_height="", pull_force="", applicator="", range_only=False, found=False)
    if section.unknown:
        return replace(item, reason=section.unknown)
    cells = {}
    for record in candidates:
        heights = _cell_offers(record, record.crimp_height, record.crimp_height, gost_awg)
        cells[record] = heights, _pull_offers(record, heights, gost_awg)
    joints = [entry for sides in cells.values() for entries in sides for entry in entries if entry.together]
    ranged = [record for record in candidates if _copper_range(record)]
    rows = candidates if joints else [record for record in ranged if _within_range((record,), section)]
    # Beside heights that have none for these wires a force is no norm of them either: only a row without heights is read by its forces.
    offers = [(entry, record) for record in rows for entry in cells[record][0 if record.crimp_height.strip() else 1] if entry.together == bool(joints)]
    nearest = _nearest_entries(offers, section)
    norms: dict[tuple[str, str], tuple[_CellEntry, TerminalRecord, str]] = {}  # (height, force) → whose it is
    for entry, record in nearest if nearest and nearest[0][0].value else ():
        if not record.crimp_height.strip():
            norms.setdefault(("", entry.value), (entry, record, entry.label))
            continue
        pulls = [] if entry.pull_force else _nearest_entries(((pull, record) for pull in cells[record][1] if pull.together == bool(joints)), section)
        for force, label in [(pull.value, pull.label) for pull, _record in pulls] or [(entry.pull_force, entry.label)]:
            norms.setdefault((entry.value, force), (entry, record, label))
    times = Counter(height for height, _force in norms)
    norms = {(height, force): whose for (height, force), whose in norms.items() if force or times[height] == 1}  # no force contradicts none
    if len(norms) > 1:
        labels = [entry.label for entry, _record in nearest] if len(nearest) > 1 else [label for _entry, _record, label in norms.values()]
        return replace(item, reason=AMBIGUOUS_ENTRY, nearest=", ".join(dict.fromkeys(labels)))
    if norms:
        [((height, force), (entry, record, _said))] = norms.items()
        whole = entry.ranged if height and entry.listed else _decimal(record.awg_from) != _decimal(record.awg_to)
        return replace(item, crimp_height=height, pull_force=force, applicator=record.applicator, found=True, range_only=whole and not joints)
    if joints:
        others = _listed_joints(entry for entry in joints if entry.off(section) is None)
        return replace(item, reason=OUT_OF_RANGE if others else NO_ENTRY, listed=others)
    if ranged and not rows:
        return replace(item, reason=OUT_OF_RANGE, range=_range_words(candidates))
    # The range holds the joint, no listed section is near it — told where every entry of the rows is understood.
    words = _nearest_words((entry for entry, _record in offers), section.copper) if not nearest and all(entry.named for entry, _record in offers) else ""
    if words:
        return replace(item, reason=OUT_OF_RANGE, nearest=words)
    return replace(item, reason=_unfilled(rows or candidates, bool(ranged)))


def _plain_pull(record: TerminalRecord) -> str:
    return " - ".join(dict.fromkeys(value for cell in _pull_cells(record) if (value := _text_for_one_wire(cell))))


def resolve_terminal(
    records: Iterable[TerminalRecord],
    article: str,
    sections: Iterable[WireSection],
    gost_awg: Mapping[str, int] | None = None,
) -> TerminalResolution:
    """The norms of a terminal for the sections crimped into it. Several wires in one contact (`joint_wire_section`) are
    judged together by a rule of their own (`_joint_resolution`; `gost_awg` — the workshop's sizes table for it)."""
    records = tuple(records)
    match = match_terminal(records, article)
    candidates = match.rows
    sections = tuple(sections)
    # Joints of one sum but of other wires (0,5+1,5 and 1+1 мм²) read the same on the sheet: one row, and no norm given for wires.
    alike = Counter(section.key for section in dict.fromkeys(sections))
    unique_sections = tuple(dict.fromkeys(replace(section, sizes=()) if alike[section.key] > 1 else section for section in sections if section.key))
    resolved = []
    for section in unique_sections:
        if section.wires > 1:
            item = _joint_resolution(candidates, section, gost_awg)
            resolved.append(item if candidates or section.unknown else replace(item, reason=AMBIGUOUS_ROW if match.rivals else NO_ROW))
            continue
        record = terminal_record_for_section(candidates, section)
        height = crimp_entry(record.crimp_height, section.awg) if record else None
        if record is None and (listed := _listed_by_mm2(candidates, section)):
            entry, record = listed
            height = CrimpEntry(entry.value, entry.pull_force, True, entry.ranged)
        pull = crimp_entry(_pull_cells(record)[0], section.awg) if record else None
        awg_from = _decimal(record.awg_from) if record else Decimal(0)
        awg_to = _decimal(record.awg_to) if record else Decimal(0)
        pull_force = ""
        if height and height.pull_force:
            pull_force = height.pull_force
        elif pull and pull.listed:
            pull_force = pull.height
        elif record:
            pull_force = _plain_pull(record)
        item = TerminalSectionResolution(
            section=section.label,
            crimp_height=height.height if height else "",
            pull_force=pull_force,
            applicator=record.applicator if record else "",
            range_only=bool(record and height and (height.range if height.listed else awg_from and awg_from != awg_to)),
            # A row with neither a height nor a force is no norm of it (coordinator 23.12.2026).
            found=bool(record and height and (not height.listed or height.height) and (height.height or pull_force)),
        )
        if not item.found:
            item = _calculated(item, records, candidates, section)
        if not (item.found or item.calculated):
            item = _gap(item, candidates, record, section) if candidates else replace(item, reason=AMBIGUOUS_ROW if match.rivals else NO_ROW)
        resolved.append(item)

    found = [item for item in resolved if item.found or item.calculated]
    # Beside a crimp without a norm the operation's text says whose the values are, and the row's plain value does not stand
    # in for it (coordinator 22–23.12.2026).
    missing = any(item.reason for item in resolved)
    named = missing or any(not section.key for section in sections)
    heights = list(dict.fromkeys(item.crimp_height for item in found))
    pulls = [item.pull_force for item in found if item.pull_force]
    # No wire has a known section → the terminal's first row gives its plain height and pull force (`row_value`); its
    # applicator — in any case (`buildTerData_`: `terRecordForSection_(…) || recs[0]`).
    record = (terminal_record_for_section(candidates, unique_sections[0]) if unique_sections else None) or (
        candidates[0] if candidates else None
    )
    plain = record if not missing else None
    plain_height = _text_for_one_wire(plain.crimp_height) if plain and not crimp_entry(plain.crimp_height, 0).listed else ""
    plain_pull = _plain_pull(plain) if plain and not crimp_entry(_pull_cells(plain)[0], 0).listed else ""
    return TerminalResolution(
        applicator=record.applicator if record and record.applicator else NO_DATA_MARK,
        crimp_height=(
            "; ".join(f"{item.section}: {item.crimp_height}" for item in found if item.crimp_height)
            if len(heights) > 1 or (named and found) else heights[0] if heights else plain_height
        ),
        pull_force=(
            plain_pull if not pulls else pulls[0] if all(value == pulls[0] for value in pulls) and not named
            else "; ".join(f"{item.section}: {item.pull_force}" for item in found if item.pull_force)
        ),
        by_section=tuple(resolved),
        row_value=bool(not found and (plain_height or plain_pull)),
        rivals=match.rivals,
    )


def operation_minutes(
    *, operation_seconds: object, setup_seconds: object,
    units: int | Decimal, batch_quantity: int | Decimal,
) -> Decimal:
    seconds = _decimal(operation_seconds) * _decimal(units) * _decimal(batch_quantity)
    seconds += _decimal(setup_seconds)
    return (seconds / Decimal(60)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class WireWorkload:
    name: str
    quantity: int | Decimal = 1
    cores: int = 1


@dataclass(frozen=True)
class OperationWorkload:
    operation_type: str
    operation_seconds: object
    setup_seconds: object
    batch_quantity: int | Decimal
    terminal_kind: str = ""
    build_side: bool = False
    wires: tuple[WireWorkload, ...] = ()
    twist_count: int | Decimal = 1
    tinned_units: int | Decimal = 1
    tut_count: int | Decimal = 0
    mark_count: int | Decimal = 0
    seal_places: int | Decimal = 1
    units: int | Decimal = 1


@dataclass(frozen=True)
class OperationTimeLine:
    name: str
    minutes: Decimal


def calculate_operation_time(workload: OperationWorkload) -> tuple[OperationTimeLine, ...]:
    operation_type = workload.operation_type
    terminal_kind = workload.terminal_kind
    wires = workload.wires
    is_cut = operation_type in {"cutWire", "cutWireStrip"}
    batch = _decimal(workload.batch_quantity)
    operation_seconds = _decimal(workload.operation_seconds)
    setup_seconds = _decimal(workload.setup_seconds)

    if (is_cut or terminal_kind) and wires:
        def wire_units(wire: WireWorkload) -> Decimal:
            cores = max(1, int(wire.cores)) if terminal_kind else 1
            return _decimal(wire.quantity) * cores

        if terminal_kind in {"ins", "sdr"} or (terminal_kind == "prs" and not workload.build_side):
            count = sum((wire_units(wire) for wire in wires), Decimal(0))
            return (OperationTimeLine(
                operation_type,
                operation_minutes(
                    operation_seconds=operation_seconds,
                    setup_seconds=setup_seconds,
                    units=count,
                    batch_quantity=batch,
                ),
            ),)

        setup_per_wire = setup_seconds / len(wires)
        lines = []
        for wire in wires:
            units = wire_units(wire)
            if operation_seconds:
                minutes = operation_minutes(
                    operation_seconds=operation_seconds,
                    setup_seconds=setup_per_wire,
                    units=units,
                    batch_quantity=batch,
                )
            else:
                minutes = (units * batch + setup_per_wire / Decimal(60)).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP,
                )
            lines.append(OperationTimeLine(wire.name, minutes))
        return tuple(lines)

    count = None
    if operation_type == "twist":
        count = workload.twist_count
    elif operation_type == "tin":
        count = workload.tinned_units or 1
    elif operation_type in {
        "cutTut", "insTut", "endCap", "foldCore", "heatTut", "insWrap", "insMark",
    }:
        count = workload.mark_count if operation_type == "insMark" else workload.tut_count
        count = count or 1
    elif operation_type == "seal":
        count = workload.seal_places
    elif operation_type.startswith("coax") or operation_type in {"splice", "insHousing"}:
        count = workload.units or 1

    if count is not None:
        minutes = operation_minutes(
            operation_seconds=operation_seconds,
            setup_seconds=setup_seconds,
            units=max(Decimal(1), _decimal(count)),
            batch_quantity=batch,
        )
    else:
        minutes = (operation_seconds / Decimal(60)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return (OperationTimeLine(operation_type, minutes),)


@dataclass(frozen=True)
class ImportedTechnologyRecord:
    tab: str
    display_text: str
    search_text: str
    source_sheet: str
    sort_key: str
    fields: dict[str, str]


@dataclass(frozen=True)
class ImportedTechnologySnapshot:
    schema_version: int
    source_updated_at: datetime | None
    records: tuple[ImportedTechnologyRecord, ...]
    declared_tabs: tuple[str, ...] = ()


SHEET_TABLES = {"prov": "БД.ПРОВ", "mat": "БД.МАТ"}
# СПР.КАБ (REF-SPRKAB): one sheet, two tables; view-only, kept in sheet order.
KAB_TABLES = {"kab_coax": "СПР.КАБ · коаксиал", "kab_awg": "СПР.КАБ · AWG"}
SPR_KAB_SHEET = "СПР.КАБ"


def _column_letter(index: int) -> str:
    name, number = "", index + 1
    while number > 0:
        number, rest = divmod(number - 1, 26)
        name = chr(65 + rest) + name
    return name


_MIRROR_ESCAPE = re.compile(r"\\(\\|t|n)")
_MIRROR_UNESCAPE = {"\\": "\\", "t": "\t", "n": "\n"}


def parse_mirror_rows(text: str) -> list[list[str]]:
    """Mirror TSV (SUPPLYMAP `db.mjs` `toTsv`): file line = sheet row, cells split by TAB; inside a cell the
    backslash, TAB and line break are escaped (`\\\\`, `\\t`, `\\n`); trailing empty cells are trimmed."""
    lines = str(text or "").lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return [[_MIRROR_ESCAPE.sub(lambda match: _MIRROR_UNESCAPE[match.group(1)], cell) for cell in line.split("\t")]
            for line in lines]


def parse_mirror_tsv(text: str) -> dict[str, object]:
    """Mirror `_local/db/<sheet>.tsv` (header row 1) → the `tables` entry of the snapshot payload."""
    rows = parse_mirror_rows(text)
    return {"header": rows[0] if rows and rows[0] != [""] else [], "formulaCols": [], "rows": rows[1:]}


def parse_spr_kab_tsv(text: str) -> dict[str, dict[str, object]]:
    """Mirror `_local/db/СПР.КАБ.tsv` → `{"kab_coax": table, "kab_awg": table}` (the `tables` shape).

    The sheet holds two tables one under another with blank rows between them and no common header: the coax
    table (header `Кабель / D1 / D2 / D3`) on top, the AWG table below, its header starting with the cell
    `AWG`. Cells stay as displayed (decimal commas, «—»)."""
    rows = parse_mirror_rows(text)
    awg_at = next((i for i, row in enumerate(rows) if row and row[0].strip().casefold() == "awg"), None)
    if awg_at is None:
        raise ValueError(f"В {SPR_KAB_SHEET} нет шапки таблицы AWG (строка, начинающаяся с «AWG»)")

    def block(part: list[list[str]], name: str) -> dict[str, object]:
        filled = [row for row in part if any(cell.strip() for cell in row)]
        if not filled:
            raise ValueError(f"В {SPR_KAB_SHEET} нет таблицы «{name}»")
        return {"header": filled[0], "formulaCols": [], "rows": filled[1:]}

    return {"kab_coax": block(rows[:awg_at], "коаксиал"), "kab_awg": block(rows[awg_at:], "AWG")}


def import_sheet_table(tab: str, table: object) -> tuple[ImportedTechnologyRecord, ...]:
    """SUPPLYMAP PortalRef `refTable_` shape → records keyed by the sheet header (БД.ПРОВ / БД.МАТ).

    Formula columns are left out like in the other bases; empty cells stay as empty strings; rows with no
    non-formula cell are sheet filler, not records."""
    names = {**SHEET_TABLES, **KAB_TABLES}
    if tab not in names:
        raise ValueError(f"Таблица «{tab}» не поддерживается: только {', '.join(names)}")
    sheet = names[tab]
    if not isinstance(table, Mapping) or not isinstance(table.get("header"), list) or not isinstance(table.get("rows"), list):
        raise ValueError(f"Некорректная таблица {sheet}: нужны header и rows")
    header = [re.sub(r"\s+", " ", str(item or "")).strip() or f"Колонка {_column_letter(index)}"
              for index, item in enumerate(table["header"])]
    if len(set(header)) != len(header):
        raise ValueError(f"В шапке {sheet} повторяются колонки")
    formula_cols = {int(item) for item in table.get("formulaCols") or []}
    records = []
    for number, raw in enumerate(table["rows"], start=1):
        if isinstance(raw, Mapping):
            raw = raw.get("v")
        if not isinstance(raw, list):
            raise ValueError(f"Строка {number} таблицы {sheet} должна быть списком ячеек")
        cells = [str(value if value is not None else "").strip() for value in raw]
        if any(cells[len(header):]):
            raise ValueError(f"Строка {number} таблицы {sheet}: ячеек больше, чем колонок в шапке")
        cells = (cells + [""] * len(header))[:len(header)]
        if not any(value for index, value in enumerate(cells) if index not in formula_cols):
            continue
        fields = {name: cells[index] for index, name in enumerate(header) if index not in formula_cols}
        display = next(value for value in cells if value)
        records.append(ImportedTechnologyRecord(
            tab=tab, display_text=display, search_text="", source_sheet=sheet,
            sort_key=f"{number:05d}" if tab in KAB_TABLES else display, fields=fields,
        ))
    return tuple(records)


# The four bases the GAS exporter reads by header (SUPPLYMAP TcConfig.gs `TECHOPS_DB_APP.tabs`, in `tabOrder`):
# tab → (sheet, header row number).
TECH_SHEETS = {"ob": ("БД.ОБ", 2), "op": ("БД.ОП", 2), "ter": ("БД.ТЕР", 1), "coax": ("БД.КОАКС", 2)}

# БД.КОАКС keeps the connector's own data only (owner 16.10.2026: «разъём тянет L1–L3, а провод — свои данные»): the
# cable's D1–D3 live in СПР.КАБ / «Коаксиальные кабели» and are never a column of a connector row (folded names).
COAX_CABLE_COLUMNS = frozenset({"d1", "d2", "d3"})
COAX_CABLE_DIAMETERS_REASON = "D1–D3 — данные кабеля: правятся во вкладке «Коаксиальные кабели», не в строке разъёма"


def is_coax_cable_column(name: object) -> bool:
    """A БД.КОАКС sheet column that is the cable's (D1–D3, any case): not kept, shown or edited on a connector row."""
    return str(name or "").strip().casefold() in COAX_CABLE_COLUMNS


@dataclass(frozen=True)
class _SchemaField:
    key: str
    aliases: tuple[str, ...]
    store: bool = False
    pattern: str = ""  # fallback regex over the normalized headers


def _join_parts(*parts: str) -> str:
    return " | ".join(part for part in parts if part.strip())


# SUPPLYMAP TcOpsDb.gs `DB_SCHEMA` — the only place that says which column becomes which record field.
_TECH_SCHEMA = {
    "ob": ((
        _SchemaField("baseValue", ("для базы", "длябазы")),
        _SchemaField("obType", ("тип", "type", "категория", "category", "группа"), store=True),
    ), lambda v: v["baseValue"], lambda v: v["baseValue"],
        lambda v: f"{v['obType']} {v['baseValue']}" if v["obType"] else v["baseValue"]),
    "op": ((
        _SchemaField("opNumber", ("номер", "number"), store=True),
        _SchemaField("opName", ("название", "name"), store=True),
        _SchemaField("tOp", ("время операции", "время операции, сек", "время операции сек"), store=True),
        _SchemaField("tPrep", ("время подготовки, сек", "время подготовки сек", "время подготовки"), store=True),
        _SchemaField("tMachine", ("время машины, сек/оп; сек/м", "время машины сек/оп; сек/м", "время машины"), store=True),
        # Комплект ТД (МК «Проф.» и «Р»): пусто — по умолчанию по ЕТКС (techcards/td_grades.py).
        _SchemaField("opProfession", ("профессия",), store=True),
        _SchemaField("opGrade", ("разряд",), store=True),
    ), lambda v: _join_parts(v["opName"], v["opNumber"]), lambda v: v["opNumber"] + " " + v["opName"],
        lambda v: v["opName"] or v["opNumber"]),
    "ter": ((
        _SchemaField("terManufacturer", ("производитель", "бренд", "manufacturer"), store=True),
        _SchemaField("terSeries", ("series", "серия разъемов", "серия"), store=True),
        _SchemaField("terComponent", ("product name", "productname", "комплектующая"), store=True),
        _SchemaField("connType", ("тип разъёма", "тип разъема")),
        _SchemaField("terType", ("тип контакта", "тип конт.", "тип конт"), store=True),
        _SchemaField("artISL", ("артикул (контакта isl)", "артикул контакта isl")),
        _SchemaField("artSAG", ("артикул (контакт sag)", "артикул контакт sag")),
        _SchemaField("terArticle", ("артикул контакта (reel)", "артикул контакта", "артикул"), store=True),
        _SchemaField("terLPlus", ("l+", "l+ в мм", "l+(мм)", "l +"), store=True, pattern=r"^l\s*\+"),
        _SchemaField("terLMinus", ("l-", "l−", "l–", "l—", "l- в мм", "l-(мм)", "l −", "l -"), store=True,
                     pattern=r"^l\s*[-−–—]"),
        _SchemaField("terStep", ("шаг разъема", "шаг разъёма", "шаг разьема", "шаг", "pitch", "step", "шаг ленты", "шаг контакта"),
                     store=True, pattern=r"^шаг"),
        _SchemaField("terApplicator", ("аппликатор", "applicator", "applikator"), store=True),
        _SchemaField("terStrip", ("длина зачистки", "длина зачистки, мм", "зачистка", "длина снятия изоляции",
                                  "strip length", "strip"), store=True,
                     pattern=r"^(длина (зачистки|снятия изоляции)|strip length)\b"),
        _SchemaField("terCrimpHeight", ("высота обжима проводника , мм", "высота обжима проводника, мм",
                                        "высота обжима проводника", "crimp height conductor", "crimp height"), store=True),
        _SchemaField("terPullForceMin", ("усилие обрыва контакта, n", "усилие обрыва контакта n",
                                         "усилие обрыва контакта от, n", "усилие обрыва контакта от n",
                                         "усилие обрыва от, n", "усилие обрыва от", "pull force min", "pull test min",
                                         "pull-off force min"), store=True),
        _SchemaField("terPullForceMax", ("усилие обрыва контакта до, n", "усилие обрыва контакта до n",
                                         "усилие обрыва до, n", "усилие обрыва до", "pull force max", "pull test max",
                                         "pull-off force max"), store=True),
    ), lambda v: _join_parts(v["terManufacturer"], v["terSeries"], v["terComponent"]),
        lambda v: " ".join(v[key] for key in ("terManufacturer", "terSeries", "terComponent", "connType", "terType",
                                              "artISL", "artSAG")),
        None),  # no sortKey for ter, as in GAS
    "coax": ((
        _SchemaField("coaxArticle", ("артикул",), store=True),
        _SchemaField("coaxType", ("тип/серия", "тип / серия", "тип серия"), store=True),
        _SchemaField("coaxMfr", ("производитель", "бренд", "manufacturer"), store=True),
        _SchemaField("supplier", ("поставщик", "supplier")),
        _SchemaField("coaxWire", ("провод",), store=True),
        _SchemaField("program", ("программа",)),
    ), lambda v: _join_parts(v["coaxType"], v["coaxWire"], v["supplier"]),
        lambda v: " ".join(v[key] for key in ("coaxArticle", "coaxType", "coaxMfr", "supplier", "coaxWire", "program")),
        lambda v: f"{v['coaxWire']} {v['coaxType']} {v['coaxMfr']} {v['coaxArticle']}"),
}
# «Наконечники» (migration 0165: a tab of its own) are БД.ТЕР sheet rows: the same schema values the generator reads.
_TECH_SCHEMA["lug"] = _TECH_SCHEMA["ter"]


def _normalize_header(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "").lower()).strip()


def sheet_column_name(value: object) -> str:
    """A sheet header as a record field name: line breaks inside the header cell become spaces."""
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _resolve_schema(fields: Sequence[_SchemaField], header: Sequence[object]) -> dict[str, int]:
    """Schema field → header index, once by alias then by regex (TcOpsDb.gs `buildRecordFromSchema_`); -1 — none."""
    header_map: dict[str, int] = {}
    for index, name in enumerate(header):
        if _normalize_header(name):
            header_map[_normalize_header(name)] = index  # last duplicate wins, as in GAS
    resolved = {}
    for field in fields:
        index = next((header_map[_normalize_header(alias)] for alias in field.aliases
                      if _normalize_header(alias) in header_map), -1)
        if index < 0 and field.pattern:
            index = next((header_map[key] for key in header_map if re.search(field.pattern, key)), -1)
        resolved[field.key] = index
    return resolved


# The contact card of protocol v5.2 (owner 12.10.2026, «карточка контакта»): БД.ТЕР columns the GAS exporter never
# read. Derived here from the sheet columns, like the AWG/мм² ranges, so the GAS snapshot and the mirror give equal
# records; terGender comes from terType («Тип контакта»).
_TER_CARD = (
    _SchemaField("terArticleBag", ("артикул контакта (bag)", "артикул (bag)", "артикул bag", "bag"), pattern=r"\(bag\)"),
    _SchemaField("terInsCrimpHeight", ("высота обжима изоляции, мм", "высота обжима изоляции",
                                       "insulation crimp height"), pattern=r"^высота обжима изоляц"),
    _SchemaField("terInsOdFrom", ("диаметр изоляции от, мм", "диаметр изоляции от", "insulation od from"),
                 pattern=r"^диаметр изоляции от"),
    _SchemaField("terInsOdTo", ("диаметр изоляции до, мм", "диаметр изоляции до", "insulation od to"),
                 pattern=r"^диаметр изоляции до"),
    _SchemaField("terMaterial", ("материал контакта", "материал / покрытие", "материал/покрытие", "material"),
                 pattern=r"^материал"),
    _SchemaField("terMaxCurrent", ("максимальная сила тока, а", "максисмальная сила тока, а", "максимальный ток, а",
                                   "max current"), pattern=r"^макс\S* (сила )?тока"),
    _SchemaField("terDatasheet", ("ссылка на datasheet на сайте производителя", "datasheet", "даташит"),
                 pattern=r"datasheet|даташит"),
)
TER_CARD_KEYS = ("terGender", *(field.key for field in _TER_CARD))

# Fields the import derives from the sheet besides the DB_SCHEMA ones (БД.ТЕР AWG/мм² ranges, the contact card).
_DERIVED_KEYS = {"ter": ("awgFrom", "awgTo", "mm2From", "mm2To", *TER_CARD_KEYS)}
_DERIVED_KEYS["lug"] = _DERIVED_KEYS["ter"]
for _catalog in ("ob_measuring", "ob_support", "ob_applicators", "ob_dies", "ob_tools"):
    _TECH_SCHEMA[_catalog] = _TECH_SCHEMA["ob"]

_FEMALE = re.compile(r"^(female|socket|receptacle|гнезд|мама)|\(socket\)|\(гнездо\)")
_MALE = re.compile(r"^(male|pin|tab|plug|штыр|папа)|\(pin\)|\(tab\)|\(штырь\)")


CONTACT_GENDERS = ("Male", "Female")


def contact_gender(value: object) -> str:
    """«Тип контакта» → Male / Female («Male (Pin)», «Female (Socket)», «Гнездо»…); a type without a gender (a lug,
    «Обжимной контакт») gives "" — terGender holds only Male, Female or nothing (CHECK of migration 0115)."""
    folded = re.sub(r"\s+", " ", str(value or "")).strip().casefold()
    if _FEMALE.search(folded):
        return "Female"
    if _MALE.search(folded):
        return "Male"
    return ""


_CARD_NUMBER = re.compile(r"^\d+([.,]\d+)?$")


def _card_number(value: str) -> Decimal | None:
    return Decimal(value.replace(",", ".")) if _CARD_NUMBER.match(value) else None


def terminal_card_problems(fields: Mapping[str, str]) -> list[str]:
    """What the contact card of a БД.ТЕР record breaks (the rules the database CHECKs of migration 0115 hold):
    gender Male / Female or empty; insulation Ø from / to — a positive number in mm, from ≤ to; datasheet — a
    http(s) link. Empty is always allowed (null-spec: a value not in the maker's spec stays empty)."""
    card = {**terminal_card_fields(fields), **{key: fields[key] for key in TER_CARD_KEYS if fields.get(key)}}
    value = {key: str(card.get(key) or "").strip() for key in TER_CARD_KEYS}
    problems = []
    if value["terGender"] and value["terGender"] not in CONTACT_GENDERS:
        problems.append(f"Пол контакта: Male или Female, а не «{value['terGender']}»")
    od = {}
    for key, title in (("terInsOdFrom", "Диаметр изоляции от"), ("terInsOdTo", "Диаметр изоляции до")):
        if not value[key]:
            continue
        number = _card_number(value[key])
        if number is None or number <= 0:
            problems.append(f"{title}: число в мм больше нуля, а не «{value[key]}»")
        else:
            od[key] = number
    if len(od) == 2 and od["terInsOdFrom"] > od["terInsOdTo"]:
        problems.append(f"Диаметр изоляции: «от» {value['terInsOdFrom']} больше «до» {value['terInsOdTo']}")
    if value["terDatasheet"] and not re.match(r"https?://", value["terDatasheet"]):
        problems.append(f"Даташит: ссылка http(s)://, а не «{value['terDatasheet']}»")
    return problems


def normalize_material(value: object) -> str:
    """«Металл / Покрытие» (protocol v5.2): one space on both sides of a slash, no doubled spaces."""
    return re.sub(r"\s*/\s*", " / ", re.sub(r"\s+", " ", str(value or "")).strip())


def terminal_card_indexes(columns: Sequence[object]) -> dict[str, int]:
    """Card key → index of the БД.ТЕР column it is read from; -1 — the base has no such column."""
    return _resolve_schema(_TER_CARD, columns)


def terminal_card_fields(fields: Mapping[str, str]) -> dict[str, str]:
    """The contact card from a БД.ТЕР record's sheet columns (and terGender from terType); a key whose column the
    record lacks is left out, so a stored value is not wiped. Nothing is guessed: an empty cell stays empty."""
    keys = schema_keys("ter")
    columns = [name for name in fields if name not in keys]
    card = {}
    for key, index in terminal_card_indexes(columns).items():
        if index >= 0:
            value = str(fields[columns[index]] or "").strip()
            card[key] = normalize_material(value) if key == "terMaterial" else value
    if "terType" in fields:
        card["terGender"] = contact_gender(fields["terType"])
    return card


_FORCE_UNITS = re.compile(r"\s*(?<![^\W\d_])(kgf|kgs|кгс|кгф|lbf|lbs|lb|фунт\w*)\b\.?", re.IGNORECASE)
_FORCE_NUMBER = re.compile(r"(?<![\w,.])(\d+(?:[.,]\d+)?)(?![\d,.])(?!\s*(?:[-–—]\s*\d+\s*)?awg)", re.IGNORECASE)


def pull_force_newtons(value: object) -> str:
    """A pull force in N (protocol v5.2): a profile written in kgf is ×9.8, in lbf ×4.448, rounded to 0,1 N with a
    decimal comma; the unit is dropped. AWG labels are not numbers of force; a text without such units is untouched."""
    text = str(value or "")
    parts = re.split(r"(\n|;)", text)
    for number, part in enumerate(parts):
        unit = _FORCE_UNITS.search(part)
        if not unit:
            continue
        factor = Decimal("9.8") if unit.group(1).casefold().startswith(("kg", "кг")) else Decimal("4.448")

        def newtons(match: re.Match[str]) -> str:
            force = (Decimal(match.group(1).replace(",", ".")) * factor).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
            return format(force.normalize(), "f").replace(".", ",")

        parts[number] = _FORCE_NUMBER.sub(newtons, _FORCE_UNITS.sub("", part))
    return "".join(parts).strip()


# БД.ОП fields the sheet never had: kept under their schema keys, edited in the operations table and the .xlsx roundtrip.
OPERATION_TD_KEYS = ("opProfession", "opGrade")
OPERATION_GRADES = ("1", "2", "3", "4", "5", "6")


def operation_grade_problem(value: object) -> str:
    """«Разряд» of a БД.ОП row: empty or a whole number 1–6; otherwise the reason."""
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    if not text or text in OPERATION_GRADES:
        return ""
    return f"Разряд — целое число от 1 до 6, а не «{text}»"


# The numbers the ETK generator and planning read from a record (REFA-05 / REFB-02): base → (title on screen, the record
# fields that hold it, the kind of number). A БД.ТЕР schema value is checked with its sheet-column twins (terLPlus with
# «L+», `terminal_field_twins`). A written value is empty or a number of its kind as `frontend/src/decimalInput.ts`
# `parseDecimal` reads it (a decimal comma or point, digit groups «1 000»), stored the way the sheets keep numbers: a
# decimal comma, no digit groups, no «+» («2.5» → «2,5»); every reader takes a comma (`_decimal`, `nt`, `number`).
# Only the cells a write changes are checked: a stored legacy value stays readable, and a row with one in ANOTHER cell
# still saves. Not here on purpose: «Шаг» («3 / 2», «3,96 (5,08)»), heights and forces of crimp profiles, a cable's
# «Число жил» («8 (4 пары)») and «Наружный диаметр» («6×4 (овал)») — text by design; D1–D3 (`cables.clean_diameter`)
# and the wire structure (`HookupWire.create`) have own checks.
WHOLE, POSITIVE, NON_NEGATIVE, STRIP, AWG = "whole", "positive", "non-negative", "strip", "awg"
NUMBER_EXPECTED = {
    WHOLE: "целое число не меньше нуля",
    # the shop's own size table (СПР.КАБ) goes past 0 AWG: 1/0…4/0 = 50/70/95/120 мм²
    AWG: "номер AWG — целое число не меньше нуля или 1/0, 2/0, 3/0, 4/0",
    POSITIVE: "число больше нуля (дробь — через запятую или точку)",
    NON_NEGATIVE: "число не меньше нуля (дробь — через запятую или точку)",
    # БД.ТЕР «Длина зачистки» of a maker's drawing is often a range: 123 of 205 filled rows of the mirror, one with a
    # note after it («6,35 - 7,62 (справочно)»), kept
    STRIP: "число больше нуля или диапазон «3,0 - 3,5», можно с пометкой в скобках (дробь — через запятую или точку)",
}
_TER_NUMBERS = (("Длина зачистки, мм", ("terStrip",), STRIP), ("L+", ("terLPlus",), NON_NEGATIVE),
                ("L-", ("terLMinus",), NON_NEGATIVE), ("От AWG", ("awgFrom",), AWG), ("До AWG", ("awgTo",), AWG),
                ("От мм²", ("mm2From",), POSITIVE), ("До мм²", ("mm2To",), POSITIVE))
_MAT_NUMBERS = (("Размер до, мм", ("Размер до, мм",), POSITIVE), ("Размер после, мм", ("Размер после, мм",), POSITIVE))
NUMBER_FIELDS: dict[str, tuple[tuple[str, tuple[str, ...], str], ...]] = {
    "ter": _TER_NUMBERS, "lug": _TER_NUMBERS,
    "coax": (("L1", ("L1", "l1"), NON_NEGATIVE), ("L2", ("L2", "l2"), NON_NEGATIVE), ("L3", ("L3", "l3"), NON_NEGATIVE),
             ("L+", ("L+", "lPlus"), NON_NEGATIVE), ("L-", ("L-", "L−", "lMinus"), NON_NEGATIVE)),
    "mat": _MAT_NUMBERS, "heat_shrink": _MAT_NUMBERS, "cov": _MAT_NUMBERS,
}
# БД.ОП norms (REFB-02): the sheet columns of «Нормы времени» and «Узлы станка и ручные работы» of the operation card
# (`frontend/src/opFields.ts` `spec`, the same header prefixes, the specific before the general) and the schema values
# tOp / tPrep / tMachine. An explicit 0 is a given norm (`etk_builder`), so a norm is a number ≥ 0.
OPERATION_NUMBERS = (
    ("время операции", "Время операции"), ("время подготовки", "Время подготовки"), ("время машины", "Время машины"),
    ("скорость проката", "Скорость проката"), ("скорость работы инструмента", "Скорость работы инструмента"),
    ("кол-во операций инструмента", "Кол-во операций инструмента"),
    ("время ручных работ для взятия", "Ручные работы: взять ПФ"),
    ("время ручных работ для снятия", "Ручные работы: снять ПФ"), ("время ручных работ", "Ручные работы"),
    ("расход на настройку", "Расход на настройку"),
)
_OPERATION_WHOLE = frozenset({"Кол-во операций инструмента"})
_OPERATION_SCHEMA_NUMBERS = {"tOp": "время операции", "tPrep": "время подготовки", "tMachine": "время машины"}
_DECIMAL_PLAIN = re.compile(r"^[+-]?(?:\d+(?:[.,]\d*)?|[.,]\d+)$")
_DECIMAL_GROUPED = re.compile(r"^[+-]?\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:[.,]\d*)?$")
_DIGIT_GROUPS = re.compile(r"[ \u00a0\u202f]")


def parse_decimal(value: object) -> Decimal | None:
    """`decimalInput.ts` `parseDecimal`: «12,5», «12.5», «1 000», «1 000,5» → a number; empty or not a number → None."""
    text = str(value or "").strip()
    if not _DECIMAL_PLAIN.match(text) and not _DECIMAL_GROUPED.match(text):
        return None
    try:
        return Decimal(_DIGIT_GROUPS.sub("", text).replace(",", "."))
    except InvalidOperation:
        return None


def operation_number_title(name: str) -> str | None:
    """The БД.ОП norm a record field holds (its title on the operation card); None — not a norm."""
    header = _OPERATION_SCHEMA_NUMBERS.get(name) or re.sub(r"\s+", " ", str(name or "").casefold()).strip()
    return next((title for prefix, title in OPERATION_NUMBERS if header.startswith(prefix)), None)


_RANGE = re.compile(r"^(\S+)\s*[-–—]\s*(\S+)$")
_NOTE = re.compile(r"^(.*?\S)\s*(\([^()]*\))$")
_AWG = re.compile(r"^(?:\d+|[1-4]/0)$")


def awg_text(value: object) -> str | None:
    """An AWG size as БД.ТЕР keeps it: a whole number («22», «00» as typed) or 1/0…4/0; «#4/0», «1 / 0» are read too.
    None — not an AWG size. The API check and the БД.ТЕР importer both go through it."""
    text = re.sub(r"\s+", "", str(value or "").replace("#", ""))
    return text if _AWG.match(text) else None


def _comma_text(text: str) -> str:
    """A number as `parse_decimal` read it, the way the sheets keep it: «1 000.50» → «1000,50», «+3» → «3», «,5» → «0,5»."""
    plain = _DIGIT_GROUPS.sub("", text).replace(".", ",").lstrip("+").rstrip(",")
    return f"0{plain}" if plain.startswith(",") else plain


def _number_text(text: str, kind: str) -> str | None:
    """`text` as stored when it is a number of `kind` (`NUMBER_EXPECTED`); None — it is not."""
    if kind == AWG:
        return awg_text(text)
    if kind == STRIP and (noted := _NOTE.match(text)) is not None:
        core = _number_text(noted.group(1), STRIP)
        return None if core is None else f"{core} {noted.group(2)}"
    number = parse_decimal(text)
    if number is not None and not text.lstrip().startswith("-"):
        fits = number > 0 if kind in (POSITIVE, STRIP) else number >= 0 and (kind != WHOLE or number == number.to_integral())
        return _comma_text(text) if fits else None
    match = _RANGE.match(text) if kind == STRIP else None
    if match is None:
        return None
    low, high = (_number_text(part, POSITIVE) for part in match.groups())
    if low is None or high is None or parse_decimal(low) > parse_decimal(high):
        return None
    return f"{low} - {high}"


def _number_groups(tab: str, after: Mapping[str, str]) -> list[tuple[str, tuple[str, ...], str]]:
    if tab == "op":
        groups: dict[str, list[str]] = {}
        for name in after:
            if (title := operation_number_title(name)) is not None:
                groups.setdefault(title, []).append(name)
        return [(title, tuple(names), WHOLE if title in _OPERATION_WHOLE else NON_NEGATIVE)
                for title, names in groups.items()]
    twins = terminal_field_twins(after) if tab in ("ter", "lug") else {}
    return [(title, tuple(dict.fromkeys(name for key in keys for name in twins.get(key, (key,)))), kind)
            for title, keys, kind in NUMBER_FIELDS.get(tab, ())]


def checked_numbers(tab: str, before: Mapping[str, str], after: Mapping[str, str]) -> tuple[dict[str, str], list[str]]:
    """The numbers of a write: each field of `NUMBER_FIELDS[tab]` (БД.ОП: `OPERATION_NUMBERS`) changed from `before` to
    `after` must be empty or a number of its kind — one reason per field, naming it and the expected form. Returns
    `after` with the changed numbers written the sheets' way (`_comma_text`) and the reasons."""
    fields, problems = dict(after), []
    for title, names, kind in _number_groups(tab, after):
        changed = [name for name in names
                   if (text := str(after.get(name) or "").strip()) and text != str(before.get(name) or "").strip()]
        stored = {name: _number_text(str(after[name]).strip(), kind) for name in changed}
        bad = next((name for name in changed if stored[name] is None), None)
        if bad is not None:
            problems.append(f"{title}: укажите {NUMBER_EXPECTED[kind]} или оставьте пустым, а не «{str(after[bad]).strip()}»")
        else:
            fields.update(stored)
    return fields, problems


def number_field_problems(tab: str, before: Mapping[str, str], after: Mapping[str, str]) -> list[str]:
    """`checked_numbers` without the written fields: the reasons only."""
    return checked_numbers(tab, before, after)[1]


def schema_keys(tab: str) -> frozenset[str]:
    """Record fields that are schema values, not sheet columns (for ОБ/ОП/ТЕР/КОАКС); empty for other tabs."""
    if tab not in _TECH_SCHEMA:
        return frozenset()
    return frozenset(field.key for field in _TECH_SCHEMA[tab][0]) | frozenset(_DERIVED_KEYS.get(tab, ()))


def stored_schema_keys(tab: str) -> frozenset[str]:
    """Stored schema and derived values: editable even when the record lacks the key."""
    if tab not in _TECH_SCHEMA:
        return frozenset()
    return frozenset(field.key for field in _TECH_SCHEMA[tab][0] if field.store) | frozenset(_DERIVED_KEYS.get(tab, ()))


def schema_columns(tab: str, fields: Mapping[str, str]) -> dict[str, str]:
    """Stored schema value → the record's sheet column it is read from (terLMinus → «L-»), as `sync_schema_fields`
    resolves it; a value whose column the record lacks is left out."""
    if tab not in _TECH_SCHEMA:
        return {}
    keys = schema_keys(tab)
    columns = [name for name in fields if name not in keys]
    if not columns:
        return {}
    schema_fields = _TECH_SCHEMA[tab][0]
    resolved = _resolve_schema(schema_fields, columns)
    return {field.key: columns[resolved[field.key]] for field in schema_fields if field.store and resolved[field.key] >= 0}


def terminal_field_twins(fields: Mapping[str, str]) -> dict[str, tuple[str, ...]]:
    """All present equal-value aliases of stored terminal keys, using the import's schema.

    Fallback regexes locate import values but do not prove two fields are equal-value
    aliases. terGender is derived from the contact type, rather than a twin.
    """
    groups: dict[str, list[str]] = {}
    keys = schema_keys("ter")
    schema_fields = (*(field for field in _TECH_SCHEMA["ter"][0] if field.store), *_TER_CARD)
    for column in fields:
        if column in keys:
            continue
        resolved = {field.key: 0 for field in schema_fields
                    if _normalize_header(column) in field.aliases}
        resolved.update(_range_indexes([column]))
        for key, index in resolved.items():
            if index >= 0:
                groups.setdefault(key, []).append(column)
    return {key: (key, *columns) for key, columns in groups.items()}


def sync_schema_fields(tab: str, fields: Mapping[str, str]) -> dict[str, str]:
    """Sheet columns → the schema values the generator reads (opName, terArticle…), as the import derives them.
    A record without sheet columns (imported before they were kept) is returned unchanged."""
    result = dict(fields)
    if tab not in _TECH_SCHEMA:
        return result
    keys = schema_keys(tab)
    columns = [name for name in fields if name not in keys]
    if not columns:
        return result
    schema_fields = _TECH_SCHEMA[tab][0]
    resolved = _resolve_schema(schema_fields, columns)
    for field in schema_fields:
        index = resolved[field.key]
        if field.store and index >= 0:
            result[field.key] = str(fields[columns[index]] or "").strip()
    if tab in ("ter", "lug"):
        for key, index in _range_indexes(columns).items():
            if index >= 0:
                result[key] = str(fields[columns[index]] or "").strip()
        result.update(terminal_card_fields(result))
    return result


def schema_display_text(tab: str, fields: Mapping[str, str]) -> str:
    """The record's display text by DB_SCHEMA (ОБ «Для базы», ОП «Название | Номер»…), from its sheet columns."""
    if tab not in _TECH_SCHEMA:
        return ""
    schema_fields, display, _search, _sort = _TECH_SCHEMA[tab]
    keys = schema_keys(tab)
    columns = [name for name in fields if name not in keys]
    resolved = _resolve_schema(schema_fields, columns)
    values = {field.key: (str(fields[columns[resolved[field.key]]] or "").strip() if resolved[field.key] >= 0
                          else str(fields.get(field.key, "") or "").strip()) for field in schema_fields}
    return display(values)


# Owner 12.10.2026: «Оборудование (ПР)» is a Google-era leftover — those rows are plain «Оборудование»; the «.X» rows
# with «(R)» in the article stood in for a model in the calculation and are replaced by the model's own text.
RETIRED_EQUIPMENT_TYPES = {"Оборудование (ПР)": "Оборудование"}
_CALC_UNIT_SUFFIX = re.compile(r"\(R\)(?=\s*/)")


def repoint_calc_unit(text: str) -> str:
    """«T21(R)/Станция паяльная» → «T21/Станция паяльная» (the «Для базы» text of the model's numbered units)."""
    return _CALC_UNIT_SUFFIX.sub("", text)


def retired_unit(inventory: str, article: str) -> bool:
    parsed = parse_inventory(inventory)
    return bool(parsed and parsed.suffix == "X") or article.strip().endswith("(R)")


def sheet_snapshot_records(tab: str, rows: Sequence[Sequence[object]]) -> tuple[list[str], list[dict[str, object]]]:
    """One base sheet (display values, sheet rows from 1) → `(columnHeaders, records)` exactly as the GAS exporter
    builds them (SUPPLYMAP TcOpsDb.gs `fetchTechOperationsSnapshotFromSource_` + `buildRecordFromSchema_`): header
    at the tab's fixed row, each field resolved once by alias then regex, rows without display text skipped, and
    `exportValues` = every named column of the row. The result goes through `import_supplymap_snapshot` unchanged."""
    sheet, header_row = TECH_SHEETS[tab]
    fields, display, search, sort_key = _TECH_SCHEMA[tab]
    if len(rows) < 2 or len(rows) < header_row:
        return [], []
    header = list(rows[header_row - 1])
    named = [(str(name or "").strip(), index) for index, name in enumerate(header) if str(name or "").strip()
             and not (tab == "coax" and is_coax_cable_column(name))]  # the sheet's D1–D3 formula is the cable's
    resolved = _resolve_schema(fields, header)

    def cell(row: Sequence[object], index: int) -> str:
        text = str(row[index] if 0 <= index < len(row) and row[index] is not None else "").strip()
        if tab == "ob" and index in (type_index, resolved.get("obType", -2)):
            return RETIRED_EQUIPMENT_TYPES.get(text, text)
        if tab == "op":
            return repoint_calc_unit(text)
        return text

    inv_index = next((index for index, name in enumerate(header) if _normalize_header(name) == "инв. номер"), -1)
    article_index = next((index for index, name in enumerate(header) if _normalize_header(name) == "артикул"), -1)
    type_index = next((index for index, name in enumerate(header) if _normalize_header(name) == "тип"), -1)
    identity = [index for index, name in enumerate(header) if tab == "ob"
                and _normalize_header(name) in ("инв. номер", "наменование", "наименование")]
    records = []
    for row in rows[header_row:]:
        values = {field.key: cell(row, resolved[field.key]) for field in fields}
        text = display(values)
        if not text:
            continue
        # БД.ОБ: a row dragged down with only «№» and the «Для базы» formula («/») is no equipment — it has neither
        # an inventory number, nor a name, nor a type.
        if tab == "ob" and not values["obType"] and not any(cell(row, index) for index in identity):
            continue
        if tab == "ob" and retired_unit(cell(row, inv_index), cell(row, article_index)):
            continue  # «.X» / «(R)»: a calculation stand-in of the model, not a machine (owner 12.10.2026)
        record: dict[str, object] = {
            "tabKey": tab, "displayText": text,
            "normalizedSearch": re.sub(r"\s+", "", search(values).lower()),
            "exportValues": [cell(row, index) for _name, index in named],
            "sourceSheet": sheet,
        }
        if sort_key is not None:
            record["sortKey"] = sort_key(values)
        # «Профессия» / «Разряд» (комплект ТД) are ERP's own: a sheet without such a column gives no empty key.
        record.update({field.key: values[field.key] for field in fields
                       if field.store and not (field.key in OPERATION_TD_KEYS and resolved[field.key] < 0)})
        records.append(record)
    return [name for name, _index in named], records


def _range_indexes(headers: Iterable[object]) -> dict[str, int]:
    normalized = [re.sub(r"[\s.]", "", str(header or "").casefold()) for header in headers]

    def find(edge: str, units: tuple[str, ...]) -> int:
        return next((
            index for index, header in enumerate(normalized)
            if header.startswith(edge) and any(unit in header for unit in units)
        ), -1)

    return {
        "awgFrom": find("от", ("awg",)),
        "awgTo": find("до", ("awg",)),
        "mm2From": find("от", ("мм2", "мм²")),
        "mm2To": find("до", ("мм2", "мм²")),
    }


def import_supplymap_snapshot(payload: Mapping[str, object]) -> ImportedTechnologySnapshot:
    meta = payload.get("meta")
    raw_records = payload.get("records")
    if not isinstance(meta, Mapping) or not isinstance(raw_records, list):
        raise ValueError("Некорректный снимок БД.Технология")
    schema_version = int(meta.get("schemaVersion") or 0)
    if schema_version != TECH_SNAPSHOT_SCHEMA_VERSION:
        raise ValueError(f"Ожидается схема БД.Технология v{TECH_SNAPSHOT_SCHEMA_VERSION}")

    raw_updated = str(meta.get("updatedAt") or "").strip()
    try:
        source_updated_at = datetime.fromisoformat(raw_updated.replace("Z", "+00:00")) if raw_updated else None
    except ValueError as error:
        raise ValueError("В снимке БД.Технология неверная дата обновления") from error

    headers_by_tab = meta.get("columnHeadersByTab")
    headers_by_tab = headers_by_tab if isinstance(headers_by_tab, Mapping) else {}
    terminal_indexes = _range_indexes(headers_by_tab.get("ter", []))
    core_keys = {
        "tabKey", "displayText", "normalizedSearch", "sourceSheet",
        "sortKey", "exportValues",
    }
    records = []
    for raw in raw_records:
        if not isinstance(raw, Mapping):
            raise ValueError("Запись снимка БД.Технология должна быть объектом")
        fields = {
            str(key): str(value or "").strip()
            for key, value in raw.items()
            if key not in core_keys and isinstance(value, (str, int, float))
        }
        tab = str(raw.get("tabKey") or "").strip()
        export_values = raw.get("exportValues")
        # Every named sheet column goes into the record, as the portal shows the base (owner 29.09.2026:
        # «не всё перенеслось»); the schema values above stay for the generator.
        tab_headers = headers_by_tab.get(tab)
        if isinstance(export_values, list) and isinstance(tab_headers, list):
            for name, value in zip(tab_headers, export_values):
                column = sheet_column_name(name)
                if column and column not in fields:
                    fields[column] = str(value or "").strip()
        if tab == "ter" and isinstance(export_values, list):
            for key, index in terminal_indexes.items():
                fields[key] = str(export_values[index] or "").strip() if 0 <= index < len(export_values) else ""
        if tab == "ter":
            fields.update(terminal_card_fields(fields))
        records.append(ImportedTechnologyRecord(
            tab=tab,
            display_text=str(raw.get("displayText") or "").strip(),
            search_text=str(raw.get("normalizedSearch") or "").strip(),
            source_sheet=str(raw.get("sourceSheet") or "").strip(),
            sort_key=str(raw.get("sortKey") or "").strip(),
            fields=fields,
        ))
    tables = payload.get("tables")
    if tables is not None and not isinstance(tables, Mapping):
        raise ValueError("tables снимка БД.Технология должен быть объектом")
    for tab, table in (tables or {}).items():
        records.extend(import_sheet_table(str(tab), table))
    return ImportedTechnologySnapshot(
        schema_version, source_updated_at, tuple(records), tuple(str(tab) for tab in (tables or {})),
    )
