"""Pure SUPPLYMAP rules for technology-operation and terminal norms."""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, fields as dataclass_fields, replace
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from functools import lru_cache
from itertools import combinations
from hashlib import sha256
from math import log
import re
import unicodedata
from typing import Callable, Collection, Iterable, Mapping, Sequence

from app.shared.article_key import mark_fractions
from app.shared.crimp_norm import CALCULATED_MARK, SUMMED_MARK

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


def awg_copper(awg: int) -> Decimal:
    """mm² of a gauge: the table; a gauge it lacks («17 AWG») — by the AWG formula; no gauge — 0."""
    if awg <= 0:
        return Decimal(0)
    return WIRE_AWG_MM2.get(awg) or Decimal(str(round(0.012668 * 92 ** ((36 - awg) / 19.5), 4)))


def _nearest_awg(mm2: Decimal) -> int:
    if mm2 <= 0:
        return 0
    awg, ratio = min(
        ((candidate, abs(log(float(section / mm2)))) for candidate, section in WIRE_AWG_MM2.items()),
        key=lambda item: item[1],
    )
    return awg if ratio < 0.35 else 0


@dataclass(frozen=True)
class WireSection:
    awg: int = 0
    mm2: Decimal = Decimal(0)
    # Where the AWG came from when the wire's NAME does not carry it (13.12.2026, review #1452): "" — the name;
    # `SOURCE_ROW` — the «AWG» cell of the wire's reference row (some cells were filled by an agent, so not a maker
    # value: «0,35 мм² (22 AWG по справочнику)»); `SOURCE_SECTION` — the AWG of exactly the row's section in the sizes
    # table («0,35 мм² (22 AWG по сечению)»).
    source: str = ""

    @property
    def label(self) -> str:
        if not self.awg and not self.mm2:
            return ""
        physical = WIRE_AWG_MM2.get(self.awg)
        mm2 = format(self.mm2.normalize(), "f").replace(".", ",")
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
    def by_mm2(self) -> bool:
        """The wire is named by its section («НВ4 0,35»), its gauge is only the workshop's for it."""
        return bool(self.mm2) and self.mm2 != WIRE_AWG_MM2.get(self.awg)

    @property
    def copper(self) -> Decimal:
        """mm²; 0 — the section is not known."""
        return self.mm2 or awg_copper(self.awg)


NO_SECTION = "провод без сечения"
# Why nobody can say which wires of a card meet in a contact (`SharedContact.unsaid`).
UNSAID = "карта не говорит, какие провода вместе в одном контакте — значение не взято"
ONE_EACH = "лист говорит «двойной обжим», а контакты названы по одному — уточните, какие провода в одном контакте"


@dataclass(frozen=True)
class SharedContact:
    """Several wires in one contact: their norm is one for all of them together (coordinator 26.12.2026). `wires` — their sections, the thinnest first (`shared_contact`);
    `unsaid` — why the card does not tell which of these wires meet, so nobody can give the norm."""
    wires: tuple[WireSection, ...]
    unsaid: str = ""

    @property
    def copper(self) -> Decimal:
        """mm² of all of them together; 0 — the section of one is not known."""
        return sum((wire.copper for wire in self.wires), Decimal(0)) if all(wire.copper for wire in self.wires) else Decimal(0)

    @property
    def label(self) -> str:
        """«2×20 AWG», «22 AWG + 20 AWG»; of wires that are not known to meet — «22 AWG, 20 AWG вместе»."""
        names = Counter(wire.label or NO_SECTION for wire in self.wires)
        return f"{', '.join(names)} вместе" if self.unsaid else " + ".join(f"{count}×{name}" if count > 1 else name for name, count in names.items())

    @property
    def entry(self) -> str:
        """How the base names these wires: «22+20 AWG», «0,5+0,5 мм²», «22 AWG + 0,5 мм²»."""
        sizes = [(_comma(wire.mm2.normalize()), "мм²") if wire.by_mm2 else (str(wire.awg), "AWG") for wire in self.wires]
        if len({unit for _size, unit in sizes}) == 1:
            return f"{'+'.join(size for size, _unit in sizes)} {sizes[0][1]}"
        return " + ".join(f"{size} {unit}" for size, unit in sizes)


def shared_contact(sections: Iterable[WireSection], *, unsaid: str = "") -> SharedContact:
    return SharedContact(tuple(sorted(sections, key=lambda wire: (wire.copper, wire.awg))), unsaid)


@dataclass(frozen=True)
class CrimpedWire:
    """A wire of one end of a crimp operation, as the card has it: its section, how many conductors it is (0 — of a cable only the screen comes here, on a line of its own) and the contacts
    named for them; fewer contacts — of the rest the card does not say."""
    section: WireSection
    count: int = 1
    contacts: tuple[str, ...] = ()
    screen: bool = False  # «Экран ПВВС 4x0,35»: a screen is named by its cable, so its own copper is not known when it shares a contact

    @classmethod
    def named(cls, name: str, section: WireSection, count: int = 1, contacts: Iterable[str] = ()) -> CrimpedWire:
        return cls(section, count, tuple(contacts), screen=bool(re.match(r"\s*экран\b", name, re.IGNORECASE)))

    @property
    def beside(self) -> WireSection:
        """The section it brings into a contact with others."""
        return WireSection() if self.screen else self.section


Contact = tuple["WireSection | SharedContact", tuple[int, ...]]  # what a contact holds, and the places of its wires in the list the card gives


def wires_by_contact(wires: Sequence[CrimpedWire], *, per: int = 1, doubled: Collection[str] = ()) -> list[Contact]:
    """Who shares a contact at one end, by the card alone (coordinator 26.12.2026), in the card's order: a contact named for several conductors holds them all, every other wire is
    alone. `per` — «двойной обжим»: so many wires in every contact of the end; more contacts named than that leaves, and the card contradicts itself. `doubled` — the contacts marked as
    holding two: when the card does not name both wires of one, the wires without a contact may be there."""
    conductors = [(place, contact) for place, wire in enumerate(wires) for contact in (*wire.contacts, *(None,) * (wire.count - len(wire.contacts)))]
    held: dict[str, list[int]] = {}
    for place, contact in conductors:
        if contact is not None:
            held.setdefault(contact, []).append(place)

    def contact_of(group: Sequence[int], *, unsaid: str = "") -> Contact:
        what = wires[group[0]].section if len(group) == 1 else shared_contact((wires[place].beside for place in group), unsaid=unsaid)
        return what, tuple(dict.fromkeys(group))
    if per > 1:
        places = [place for place, _contact in conductors]
        if len(held) > -(-len(places) // per):
            return [contact_of(places, unsaid=ONE_EACH)]
        groups = _groups_of_end(wires, conductors, held, per)
        return [contact_of(group) for group in groups] if groups else [contact_of(places, unsaid=UNSAID)] if conductors else []
    half_named = {contact for contact in doubled if len(held.get(contact, ())) < 2} if any(contact is None for _place, contact in conductors) else set()
    unsure = [place for place, contact in conductors if contact is None or contact in half_named] if half_named else []
    alike = len({wires[place].beside for place in unsure}) == 1
    if len(unsure) == 2 * len(half_named) == 2 or alike and len(unsure) >= 2 * len(half_named):  # the only two there are, or alike — two in each marked contact, whichever they are
        pairs, alone = [unsure[at:at + 2] for at in range(0, 2 * len(half_named), 2)], unsure[2 * len(half_named):]
        said = [contact_of(held.pop(contact)) for contact in dict.fromkeys(contact for _place, contact in conductors if contact is not None and contact not in half_named)]
        return [*said, *map(contact_of, pairs), *(contact_of([place]) for place in alone)]
    found = []
    for place, contact in conductors:
        if contact is None and not unsure:
            found.append(contact_of([place]))
        elif contact is not None and contact not in half_named and (group := held.pop(contact, None)):
            found.append(contact_of(group))
    return [*found, contact_of(unsure, unsaid=UNSAID)] if unsure else found


def _groups_of_end(wires: Sequence[CrimpedWire], conductors: Sequence[tuple[int, str | None]], held: Mapping[str, Sequence[int]], per: int) -> list[list[int]]:
    """The conductors of a «двойной обжим» end by contacts, `per` in each; [] — the card does not say, or says it in two ways. It is known when the wires are alike, whoever meets whom;
    when they all fit one contact; when every row of the card is one conductor — the sheet lists them so, the next `per` rows are one terminal (`etk_builder._double_crimp_rows`);
    and when a contact is named for several of them. What the contacts say must be what the sheet lists: the fitter reads the sheet."""
    kinds = lambda groups: Counter(shared_contact(wires[place].beside for place in group) for group in groups)  # noqa: E731
    in_turn = lambda items: [items[start:start + per] for start in range(0, len(items), per)]  # noqa: E731
    places = [place for place, _contact in conductors]
    listed = in_turn(places)
    alike = len({wires[place].beside for place in places}) == 1
    if not any(len(group) > 1 for group in held.values()):  # no contact is named for two: the contacts say nothing of who meets whom, unless the sheet lists two of them together
        apart = any(len({contact for _place, contact in group if contact is not None}) > 1 for group in in_turn(list(conductors)))
        return listed if alike or not apart and (len(places) <= per or len(places) == len(wires)) else []
    told = [list(group) for group in held.values()]
    if sum(map(len, told)) < len(places):
        return listed if alike and max(map(len, told)) <= per else []
    if alike or len(places) <= per or len(places) == len(wires):
        return listed if kinds(told) == kinds(listed) else []
    return told if set(kinds(told)) == set(kinds(in_turn(range(len(wires))))) else []


SOURCE_ROW = "row"
SOURCE_SECTION = "section"
SOURCE_WORDS = {SOURCE_ROW: "по справочнику", SOURCE_SECTION: "по сечению"}


def _section_table(gost_awg: Mapping[str, int] | None) -> dict[Decimal, int]:
    """ГОСТ section → AWG: the workshop sizes table, the crimp override (1 мм² → 18 AWG) over it."""
    return {**{_decimal(key): int(value) for key, value in (gost_awg or {}).items()}, **GOST_AWG_CRIMP}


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
    if not mm2:
        return WireSection()

    if mm2 in GOST_AWG_CRIMP:
        return WireSection(GOST_AWG_CRIMP[mm2], mm2)
    normalized_gost = {_decimal(key): int(awg) for key, awg in (gost_awg or {}).items()}
    if mm2 in normalized_gost:
        return WireSection(normalized_gost[mm2], mm2)
    return WireSection(_nearest_awg(mm2), mm2)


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


@dataclass(frozen=True)
class CrimpEntry:
    """One entry of a crimp height / pull-off force cell: what it is for and what it says."""
    value: str  # the height or the force as it is written; "" — «—», none is given
    pull_force: str = ""  # the force in brackets after a height: «1,10 (15 Н)»
    awg: tuple[int, int] | None = None  # the gauges it names, the thinnest and the thickest: «28–24 AWG», «24-28 AWG» — (28, 24); «AWG 22» — (22, 22)
    mm2: tuple[Decimal, Decimal] | None = None  # the sections it names: «0,35 - 0,5 мм2»; of a gauge — the one beside it: «18 AWG (0,75 мм²)»
    wires: tuple[WireSection, ...] = ()  # it is for these wires in one contact, the thinnest first: «22+20 AWG», «0,5+0,5 мм²», «2×22 AWG»

    @property
    def listed(self) -> bool:
        """It names a size; one that does not is the only value of its cell."""
        return self.awg is not None or self.mm2 is not None or bool(self.wires)

    @property
    def ranged(self) -> bool:
        ends = self.awg or self.mm2
        return ends is not None and ends[0] != ends[1]

    def stands_against(self, other: CrimpEntry) -> bool:
        """One wire could take either of the two: both name one size, or ranges that meet — by their numbers, however they are written. A size inside a range does not: it
        goes before the range (`entry_for`). Two sections beside one gauge are two sizes: «18 AWG (0,75 мм²)», «18 AWG (0,85 мм²)». Entries for several wires — when they are the same wires."""
        if self.wires or other.wires:
            return [wire.copper for wire in self.wires] == [wire.copper for wire in other.wires]
        if self.ranged != other.ranged:
            return False
        mine, its = (self.mm2, other.mm2) if self.mm2 and other.mm2 else (self.awg, other.awg)
        return bool(mine and its) and max(min(mine), min(its)) <= min(max(mine), max(its))


@dataclass(frozen=True)
class CrimpCell:
    """A cell as it is read, once, for everybody who asks it: its entries — or why one wire takes nothing from it (`gap`), then there are none."""
    entries: tuple[CrimpEntry, ...] = ()
    gap: str = ""

    @property
    def listed(self) -> bool:
        """A list by sizes, not one value for every wire of the row."""
        return any(entry.listed for entry in self.entries)


_GLUED = re.compile(r"(?:(?<=[\d)—])|(?<=\d(?:мм|\sН))|(?<=\d\sмм)|(?<=\dН))\s+(?=\d{1,2}(?:\s*[–—-]\s*\d{1,2})?\s*AWG\s*:)", re.IGNORECASE)  # after a whole value, never after a word


def _cell_parts(value: object) -> list[str]:
    """The texts of the entries: lines, or up to «;» — and where the sheet glued the next size to a value by a space, «24 AWG: 0,76 - 0,81 22 AWG: 0,84»."""
    return re.split(r"\n|;", _GLUED.sub("\n", str(value or "")))


# --- What ONE wire may take from a crimp height / pull-off force cell (coordinator 23.12.2026) ---
# A closed grammar: a cell is for one wire only when every word and sign of the WHOLE cell is known here. Anything else anywhere in it — words for several
# wires in one contact, a new word, a number of nobody — and one wire takes nothing from it, but a reason (`cell_gap`): a list of forbidden words is
# always outrun by the next one. The words the base has of one wire are these two lists; a new one is added here. What the grammar takes in is what everybody
# reads (`read_crimp_cell`): the sizes are compared by their numbers, and no entry is passed over by the lookup that the grammar has let through.
# An entry for several wires that is written as one of the labels below («22+20 AWG: …») is known too: it is not for one wire, and the entries beside it are (26.12.2026).
_WIRE_MAKES = r"TXL|FLU|UL\s?\d{4,5}"  # «AWG 16 (TXL): …», «1,50 мм2 (FLU): …»
_STANDARDS = r"текущий(?:\s+стандарт)?|SMBT(?:,\s*предпочт\.\s*с\s*2017)?"  # «1,61 - 1,71 (текущий стандарт) / 1,50 - 1,60 (SMBT, предпочт. с 2017)»
_CELL_NUMBER, _TO, _CELL_MM2 = r"\d{1,4}(?:[.,]\d{1,3})?", r"\s*[–—-]\s*", r"[мm]{2}(?:2|\s*²)"
_ONE_SIZE = re.compile(
    rf"(?:(?:AWG\s*(?P<awg>\d{{1,2}})|(?P<thin>[1-4]\d){_TO}(?P<thick>[1-4]\d)\s*AWG|(?P<gauge>\d{{1,2}})\s*AWG)(?:\s*\(\s*(?P<beside>{_CELL_NUMBER})\s*{_CELL_MM2}\s*\))?"
    rf"|(?P<low>{_CELL_NUMBER})(?:{_TO}(?P<high>{_CELL_NUMBER}))?\s*{_CELL_MM2})"
    rf"(?:\s*\((?:{_WIRE_MAKES})\))?", re.IGNORECASE)  # «22 AWG», «28–24 AWG», «18 AWG (0,75 мм²)», «0,35 - 0,5 мм2»
_A_SIZE = rf"(?:\d{{1,2}}\s*AWG|{_CELL_NUMBER}\s*{_CELL_MM2})"
_SIZES_TOGETHER = re.compile(
    rf"(?P<pair>сдвоенный\s+провод\s+)?(?:(?P<awg>\d{{1,2}}(?:\s*\+\s*\d{{1,2}})+)\s*AWG|(?P<mm2>{_CELL_NUMBER}(?:\s*\+\s*{_CELL_NUMBER})+)\s*{_CELL_MM2}|(?P<each>{_A_SIZE}(?:\s*\+\s*{_A_SIZE})+))"
    rf"|(?P<times>[2-6])\s*[×xх*]\s*(?P<size>{_A_SIZE})", re.IGNORECASE)  # «22+20 AWG», «сдвоенный провод 0,5+0,5 мм²», «22 AWG + 0,5 мм²», «2×22 AWG»
_VALUE_OF_ONE = rf"{_CELL_NUMBER}(?:\s*[–—±-]\s*{_CELL_NUMBER})?"  # «1,10», «1,05 - 1,15», «1,10 ± 0,05»
_ONE_HEIGHT = re.compile(rf"[–—-]|{_VALUE_OF_ONE}(?:\s*мм)?(?:\s*\(\s*{_CELL_NUMBER}(?:{_TO}{_CELL_NUMBER})?\s*Н\s*\))?", re.IGNORECASE)  # the force in brackets: «1,10 (15 Н)»
_ONE_FORCE = re.compile(rf"[–—-]|{_VALUE_OF_ONE}(?:\s*Н)?", re.IGNORECASE)
_HEIGHTS_BY_STANDARD = re.compile(rf"{_VALUE_OF_ONE}\s*\((?:{_STANDARDS})\)(?:\s*/\s*{_VALUE_OF_ONE}\s*\((?:{_STANDARDS})\))*", re.IGNORECASE)
_TWO_NUMBERS = re.compile(rf"({_CELL_NUMBER})\s*([–—±-])\s*({_CELL_NUMBER})")
# The reasons, as the warnings and the series card say them.
FOR_SEVERAL = "в ячейке есть запись о нескольких проводах в контакте — для одного провода значение не взято"
UNKNOWN_WORDS = "в ячейке есть слова, которые нельзя отнести к одному проводу — значение не взято"
TWICE = "в ячейке две записи для одного сечения — значение не взято"
UNREAD = "запись в ячейке не разобрана — значение не взято"  # no such words, but numbers or signs that fit nothing
_REASONS = (FOR_SEVERAL, UNKNOWN_WORDS, TWICE, UNREAD)  # the one that explains most goes first
# The words and signs for several wires in one contact. They only choose the first reason, never whether there is one; one that is missed says the second.
_SEVERAL = re.compile(
    r"\b(?:сд\b|сдв|дв(?:а|е|у|ое|ой|ум|ух|умя|уж|аж|ойн|енн)|(?:по)?пар[аыуен]|спар|удво|вдво|втро|вчетв|тро(?:е|их|йн)|тр[её]х|три\b|тремя|строен|четыр|пять|шесть|дубл|дупл|неск|много\b|совм|груп|комб|сумм"
    r"|общ\w*\s(?:сеч|площ)|сращ|скру[чт]|пуч[ко]|связк|сплайс|мульт|соединен|вместе|об(?:а|е|оих|еих)\b|кажд\w*\s(?:пров|жил)|(?:втор|друг)\w*\s(?:пров|жил)|ещ[её]\sод"
    r"|splic|doubl|dbl|dupl|dual|twi[nc]|two|both|pairs?\b|three|tripl|four|several|multi|together|join|total|parall|паралл|combin|bundl|group|coupl|each\swire|pcs|conductors"
    r"|(?:более|больше|свыше|more)\s(?:чем\s|than\s)?(?:одн|один|one|1\s(?:пров|жил|wire)))"
    r"|>\s?1\s?(?:пров|wire)|[+&\\|✕✖@]|(?<![\d.,])[2-6]\s?(?:[×*]|[хx](?![^\W\d_]))|(?:[×*]|(?<![^\W\d_])[хx])\s?[2-6](?![.,\d])"  # «2 x 22 AWG», «22 AWG x2»
    r"|(?<![\d.,])[2-6][\s-]{0,3}(?:[хx][\s-]{0,3})?(?:о?й\sпров|пров|жил|кабел|пр\b|шт|пар|wire|core|piece|cond|в\s(?:1|од|конт))|\b(?:по|на|для|for)\s[2-6]\b(?![.,]\d|\s?(?:мм|AWG|Н\b|%))"
    r"|\b(?:проводов|жил|количество|кол-?во\D{0,12}|qty|n)[\s=:-]{0,3}[2-6]\b(?![.,]\d)|\(\s?[2-6]\s?\)|(?<![\d.,])[2-6]\s?(?:#|-|AWG)\s?#?\d\d|(?<![\d.,])(\d[\d.,]{0,5})\s?-\s?\1(?!\d)"  # «2-22 AWG»
    r"|\d(?:\s?AWG)?\s?(?:/|\bи\b|\band\b)\s?\d{1,4}(?:[.,]\d{1,3})?\s?(?:AWG|мм|:)", re.IGNORECASE)  # «22/20 AWG», «22 и 22 AWG»
_LATIN, _CYRILLIC = "aceopxykmtbhACEOPXYKMTBH", "асеорхукмтвнАСЕОРХУКМТВН"  # one letter to the eye: «cдвоенный» with a Latin c
_LOOKALIKES = (str.maketrans(_LATIN, _CYRILLIC), str.maketrans(_CYRILLIC, _LATIN))
_KNOWN_WORDS = re.compile(rf"\b(?:AWG|[мm]{{2}}|Н|{_WIRE_MAKES}|{_STANDARDS})(?![^\W\d_])", re.IGNORECASE)


_BRACKETS = re.compile(r"\(([^)]*)\)\s*$")


def _split_force(body: str) -> tuple[str, str]:
    """«1,10 (15 Н)» → («1,10», «15»)."""
    found = _BRACKETS.search(body)
    return (body[:found.start()].strip(), re.sub(r"\s*Н\s*$", "", found[1], flags=re.IGNORECASE).strip()) if found else (body.strip(), "")


def _known_value(value: str, force: bool, by_standard: bool) -> bool:
    """Is it a height (a force) as the grammar has it; `by_standard` — two heights by standards may stand there too."""
    if not (_ONE_FORCE.fullmatch(value) if force else _ONE_HEIGHT.fullmatch(value) or by_standard and _HEIGHTS_BY_STANDARD.fullmatch(value)):
        return False
    # A range goes up, and a height has no such ends as «0,5 - 5»; a tolerance is less than its value: «1,10 - 0,95» are two values.
    return all(_decimal(high) < _decimal(low) if sign == "±" else _decimal(low) < _decimal(high) and (force or _decimal(high) <= 5 * _decimal(low))
               for low, sign, high in _TWO_NUMBERS.findall(value))


def _entry_of_one_wire(part: str, force: bool) -> CrimpEntry | None:
    """An entry the grammar knows; None — it does not."""
    size, _colon, value = (text.strip() for text in part.rpartition(":"))
    label = _ONE_SIZE.fullmatch(size) if size else None
    by_mm2 = label is not None and label["low"] is not None
    # What stands in brackets after the height of an AWG is read as its force: «22 AWG: 1,10 (SMBT)» is not known.
    if size and not label or not _known_value(value, force, by_mm2):
        return None
    awg = mm2 = None
    if by_mm2:
        mm2 = _decimal(label["low"]), _decimal(label["high"] or label["low"])
        if mm2[0] > mm2[1] or label["high"] and mm2[0] == mm2[1]:  # «0,5-0,5 мм²» are two wires
            return None
    elif label:
        ends = [int(label[name]) for name in ("awg", "gauge", "thin", "thick") if label[name]]
        beside = _decimal(label["beside"]) if label["beside"] else None
        if len(ends) == 2 and (ends[0] == ends[1] or beside is not None):  # «22-22 AWG» are two wires; one section is not of two gauges
            return None
        awg, mm2 = (max(ends), min(ends)), (beside, beside) if beside is not None else None
    if not label:
        return CrimpEntry(value)  # the only value of the cell is printed as it is written
    text, pull_force = (value, "") if force or by_mm2 and _HEIGHTS_BY_STANDARD.fullmatch(value) else _split_force(value)
    return CrimpEntry("" if text in _NO_VALUE else text, pull_force, awg, mm2)


def _entry_of_several(part: str, force: bool) -> CrimpEntry | None:
    """An entry for several wires in one contact, its wires named one by one; None — it is not written so."""
    size, _colon, value = (text.strip() for text in part.rpartition(":"))
    label = _SIZES_TOGETHER.fullmatch(size)
    if not label or not _known_value(value, force, False):
        return None
    if label["times"]:
        sizes = [label["size"]] * int(label["times"])
    else:
        unit = " AWG" if label["awg"] else " мм²" if label["mm2"] else ""
        sizes = [one + unit for one in (label["awg"] or label["mm2"] or label["each"]).split("+")]
    if label["pair"] and len(sizes) != 2:
        return None
    text, pull_force = (value, "") if force else _split_force(value)
    return CrimpEntry("" if text in _NO_VALUE else text, pull_force, wires=shared_contact(map(wire_section, sizes)).wires)


_NO_VALUE = frozenset("–—-")


@lru_cache(maxsize=16_384)  # `section_pull_force` asks every contact of the base
def _cell_entries(value: str, force: bool) -> CrimpCell:
    """Every entry of the cell, for one wire and for several; or, when it is not known to the last sign, why not: `TWICE`, `UNREAD`."""
    entries = tuple(_entry_of_one_wire(part, force) or _entry_of_several(part, force) for part in _cell_parts(value) if part.strip())
    known = [entry for entry in entries if entry]
    of_one = [entry for entry in known if not entry.wires]
    twice = any(one.stands_against(other) for one, other in combinations(known, 2))
    # one value beside another, or gauges beside sections: which of them is a wire's nobody can say
    alike = len(known) == 1 or all(entry.awg for entry in of_one) or all(entry.mm2 for entry in of_one)
    if len(known) == len(entries) and alike and not twice:
        return CrimpCell(entries)
    return CrimpCell(gap=TWICE if twice and len(known) == len(entries) else UNREAD)


@lru_cache(maxsize=16_384)
def read_crimp_cell(value: str, force: bool = False) -> CrimpCell:
    """A crimp height (`force` — a pull-off force) cell for ONE wire: a list by sizes, each named once, or one value for all; an empty cell has no entry. The entries for several
    wires in one contact are not its own. Anything else — the reason: `FOR_SEVERAL`, `UNKNOWN_WORDS`, `TWICE`, `UNREAD`."""
    cell = _cell_entries(value, force)
    of_one = tuple(entry for entry in cell.entries if not entry.wires)
    if not cell.gap and (of_one or not cell.entries):
        return CrimpCell(of_one)
    text = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", value))
    if any(_SEVERAL.search(read) for read in (text, *map(text.translate, _LOOKALIKES))):
        return CrimpCell(gap=FOR_SEVERAL)
    if re.search(r"[^\W\d_]", _KNOWN_WORDS.sub(" ", text)):
        return CrimpCell(gap=UNKNOWN_WORDS)
    return cell


def read_shared_cell(value: str, force: bool = False) -> CrimpCell:
    """The same cell for SEVERAL wires in one contact: all its entries. Its reasons do not speak of one wire: `TWICE`, `UNREAD`."""
    return _cell_entries(value, force)


def cell_gap(value: str, force: bool = False) -> str:
    """Why one wire takes nothing from the cell; "" — it is known, or empty."""
    return read_crimp_cell(value, force).gap


def entry_for(cell: CrimpCell, section: WireSection) -> CrimpEntry | None:
    """The entry of the cell a wire of this section takes; None — the list has none for it. A gauge is asked by the gauge of the wire. A section in mm² — by its mm², the nearest one
    within the 10 % a row of the base is asked with (`terminal_record_for_section`). A gauge with its section beside it — by what the wire is named by: a wire of 1 мм² is
    18 AWG only in the workshop's table and takes nothing from «18 AWG (0,75 мм²)». A size goes before a range that holds it."""
    if not cell.listed:
        return next(iter(cell.entries), None)
    fits = []
    for entry in cell.entries:
        off = max(entry.mm2[0] / section.mm2, section.mm2 / entry.mm2[1], Decimal(1)) if entry.mm2 and section.mm2 else Decimal(1)
        if entry.mm2 and (section.by_mm2 or not entry.awg):
            if section.mm2 and entry.mm2[0] * Decimal("0.9") <= section.mm2 <= entry.mm2[1] * Decimal("1.1"):
                fits.append((off, entry.ranged, off, entry))
        elif entry.awg and section.awg and entry.awg[1] <= section.awg <= entry.awg[0]:
            fits.append((Decimal(1), entry.ranged, off, entry))
    return min(fits, key=lambda fit: fit[:3])[-1] if fits else None


_AWG_LABEL = re.compile(r"^(\d+)\s*[–—-]\s*(\d+)(\s*AWG)", re.IGNORECASE)


def normalize_crimp_text(value: object) -> str:
    """One canonical text for a crimp height / pull force cell: «28 AWG: 0,52–0,58; 26 AWG: 0,56–0,62».
    Russian decimal comma, en dash in ranges, «; » between AWG profiles (also when the sheet glued them with a
    space or a line break), no stray spaces. The meaning is untouched: `read_crimp_cell` splits both by `_cell_parts` and
    reads the result as the source with its ranges written the same way. Display-time only; stored rows are not rewritten
    here — but the form of the «Терминалы» screen saves what it shows."""
    parts = []
    for part in _cell_parts(re.sub(r"(\d)\.(\d)", r"\1,\2", str(value or "").replace("\\n", "\n"))):
        part = re.sub(r"\s+", " ", part).strip()
        if not part:
            continue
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


CellReader = Callable[[str, bool], CrimpCell]  # (the cell, is it a force) → its entries: `read_crimp_cell` for one wire, `read_shared_cell` for several in one contact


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
    archived: bool = False  # «В архив»: still found by its own article; among several articles of one key a live one goes before it

    @classmethod
    def from_fields(cls, fields: Mapping[str, str], *, archived: bool = False) -> TerminalRecord:
        # A row stored before the card keys existed still has its sheet columns: they give the card meanwhile.
        card = {**terminal_card_fields(fields), **{key: fields[key] for key in TER_CARD_KEYS if fields.get(key)}}
        return cls(
            maker=str(fields.get("terManufacturer") or fields.get("Производитель") or "").strip(),
            kind=part_kind(fields),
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
            archived=archived,
        )


def terminal_card(fields: Mapping[str, str]) -> dict[str, str]:
    """The contact card the «Терминалы» screen shows: the record as the generator reads it (REEL / BAG, crimp, AWG,
    insulation, material, current, datasheet) plus the maker, series and product name; crimp texts canonical."""
    shown = normalize_terminal_fields(fields)
    card = {key: str(value or "") for key, value in asdict(TerminalRecord.from_fields(shown)).items() if key not in ("kind", "archived")}
    for key, name in (("maker", "terManufacturer"), ("series", "terSeries"), ("product", "terComponent"),
                      ("type", "terType")):
        card[key] = str(shown.get(name) or "")
    return card


def one_wire_gap(height: object, *forces: object) -> str:
    """The reason of the height and both force cells together: a reason in one is a reason for all — a norm is not taken in halves."""
    gaps = {cell_gap(str(height or "")), *(cell_gap(str(cell or ""), True) for cell in forces)}
    return next((gap for gap in _REASONS if gap in gaps), "")


def _row_gap(records: Iterable[TerminalRecord], read: CellReader) -> str:
    gaps = {read(cell, force).gap for record in records for cell, force in ((record.crimp_height, False), (record.pull_force_min, True), (record.pull_force_max, True))}
    return next((gap for gap in _REASONS if gap in gaps), "")


def _range_for(record: TerminalRecord, section: WireSection) -> tuple[bool, str] | None:
    """(the row's own range holds the wire, that range in words): by gauge when both have one, else by section within 10 %; None — there is nothing to compare."""
    awg_from, awg_to = _decimal(record.awg_from), _decimal(record.awg_to)
    mm2_from, mm2_to = _decimal(record.mm2_from), _decimal(record.mm2_to)
    if section.awg and awg_from and awg_to:
        low, high = min(awg_from, awg_to), max(awg_from, awg_to)
        return low <= section.awg <= high, _span_text(high, low, "AWG")
    if section.mm2 and mm2_from and mm2_to:
        low, high = min(mm2_from, mm2_to), max(mm2_from, mm2_to)
        return low * Decimal("0.9") <= section.mm2 <= high * Decimal("1.1"), _span_text(low, high, "мм²")
    return None


def _span_text(first: Decimal, last: Decimal, unit: str) -> str:
    return f"{'–'.join(dict.fromkeys(_comma(end.normalize()) for end in (first, last)))} {unit}"


def outside_range_reason(records: Sequence[TerminalRecord], section: WireSection) -> str:
    """«провод вне диапазона терминала 1–1,5 мм²»; "" — a row holds the wire, or one has no range to compare it with."""
    ranges = [_range_for(record, section) for record in records]
    if not ranges or any(own is None or own[0] for own in ranges):
        return ""
    return f"провод вне диапазона терминала {', '.join(dict.fromkeys(own[1] for own in ranges if own))}"


def terminal_record_for_section(
    records: Iterable[TerminalRecord], section: WireSection,
) -> TerminalRecord | None:
    compatible = [record for record in records if (own := _range_for(record, section)) and own[0]]
    exact = next((
        record for record in compatible
        if (_decimal(record.awg_from) and _decimal(record.awg_from) == _decimal(record.awg_to))
        or (_decimal(record.mm2_from) and _decimal(record.mm2_from) == _decimal(record.mm2_to))
    ), None)
    return exact or (compatible[0] if compatible else None)


def _normalized_article(value: str) -> str:
    return re.sub(r"[\s./()_-]", "", str(value or "").casefold())


_DASHES = re.compile("[\u2010-\u2015\u2212]")  # a hyphen, a dash or a minus: one sign to whoever reads the article


def one_spelling(article: object) -> str:
    """The article as every key of a terminal reads it (REF-W06, 28.12.2026): any dash is «-», and a Cyrillic look-alike beside a Latin letter is Latin —
    «SСZH–003T-P0.5» is «SCZH-003T-P0.5». An article without a Latin letter keeps its own («НВИ», «ТМ»), as `latinArt` of the generator does. For keys only,
    before `mark_fractions`: its marks are Cyrillic letters. What is stored and shown keeps its spelling (owner 12.10.2026)."""
    text = _DASHES.sub("-", str(article if article is not None else ""))
    return text.translate(_LOOKALIKES[1]) if re.search("[A-Za-z]", text) else text


@lru_cache(maxsize=4096)  # every article of the base is asked for its key at every crimp
def _article_key(value: str) -> str:
    """An article as it is written, without spaces . / ( ) _ - and case, its fractions kept (`mark_fractions`): «НВИ 2.5-4» is neither «НВИ 25-4» nor
    «НВИ 2.54» — main dropped the dot, review of #1645 — nor «НВИ 2,5-4». Without a fraction a boundary means nothing: «43030-0001» is «430300001».
    Whichever dash or look-alike letter is typed (`one_spelling`)."""
    return _normalized_article(mark_fractions(one_spelling(value)))


@lru_cache(maxsize=4096)
def _decimal_article(value: str) -> str:
    """The same with a comma for a dot: «НВИ 2,5-4» is «НВИ 2.5-4»; it is neither «НВИ 25-4» nor «НВИ 2.54», nor «X 100,5» «X 1005»; and «X1, 2», a list,
    is not «X1.2»."""
    return _normalized_article(mark_fractions(re.sub(r"\s,\s*|,\s+", ";", one_spelling(value or "").strip()), one_sign=True))


PART_KEY_MIN, PART_KEY_MAX = 3, 200  # shorter ones no lookup asks for; a longer cell is no article and is kept as its digest


def part_keys(article: object) -> set[str]:
    """Under what the base knows an article as a part — «одна деталь — одна действующая строка» (coordinator 24.12.2026, `terminal_article_keys`): its key as
    it is written, for the first look of a card, and its key by any sign, spaces beside the sign allowed. Two articles that share one are one part, for no
    look of a card would tell their rows apart: «НВИ 2.5-4», «НВИ 2,5-4» and «нви 2 , 5 / 4», or «45.7373.8006» and «45-7373-8006». Neither key alone does it.
    Migration 0286 holds a frozen copy: another rule here needs a migration that fills the table anew."""
    keys = {_article_key(str(article or "")), _normalized_article(mark_fractions(one_spelling(article), one_sign=True))}
    return {key if len(key) <= PART_KEY_MAX else f"{key[:PART_KEY_MAX - 65]}#{sha256(key.encode('utf-8')).hexdigest()}"
            for key in keys if len(key) >= PART_KEY_MIN}


def terminal_parts(fields: Mapping[str, str]) -> dict[str, str]:
    """`part_keys` of the row's REEL and BAG articles → the article each is from; the REEL one when both are one part (in which cells it stands — `part_cells`)."""
    record = TerminalRecord.from_fields(fields)
    return {key: article.strip() for article in (record.article_bag, record.article) for key in part_keys(article)}


def row_article(fields: Mapping[str, str]) -> str:
    """The article a row of a terminal is called by: the REEL one, the BAG one where it has none; "" — neither."""
    record = TerminalRecord.from_fields(fields)
    return record.article.strip() or record.article_bag.strip()


def part_cells(fields: Mapping[str, str], keys: Iterable[str]) -> dict[str, str]:
    """The cells of a row where a part known by one of these `part_keys` stands → what is written there: `terArticle` (REEL), `terArticleBag`, or both, for one article may
    stand in both. The only answer to «which cell»: asked of the row that is named, never worked out from the article of the other one (coordinator 25.12.2026)."""
    record, keys = TerminalRecord.from_fields(fields), set(keys)
    return {cell: article.strip() for cell, article in (("terArticle", record.article), ("terArticleBag", record.article_bag)) if part_keys(article) & keys}


def lookup_keys(record: TerminalRecord) -> set[str]:
    """What a card finds the row by without writing its article letter for letter (`find_terminal_records`): of two articles that share one of these
    only the archive says which is meant."""
    return {f"{look}|{found}" for article in (record.article, record.article_bag) if article
            for look, key in (("key", _article_key), ("sign", _decimal_article)) if len(found := key(article)) >= 3}


class SeveralTerminals(LookupError):
    """Live rows of several articles stand under the one key of the article asked for: whose terminal it is nobody can say. `articles` — theirs."""

    def __init__(self, articles: Iterable[str]) -> None:
        self.articles = tuple(sorted(set(articles)))
        super().__init__(", ".join(f"«{article}»" for article in self.articles))


def find_terminal_records(records: Iterable[TerminalRecord], article: str, *, any_sign: bool = False) -> tuple[TerminalRecord, ...]:
    """The rows of a terminal by its REEL or BAG article (`_terminal_records_by`); () — no row, `SeveralTerminals` — live rows of several articles.
    `any_sign` — an article no row has is asked once more by its decimal sign: a card writes «2,5» where the base has «2.5», and the other way round
    (coordinator 22–23.12.2026). An article that is found without it is found as before. Only for one wire in one contact
    (`techcard_build._one_wire_per_contact`): the lookup knows no other norm."""
    records = tuple(records)
    return _terminal_records_by(_article_key, records, article) or (_terminal_records_by(_decimal_article, records, article) if any_sign else ())


def matching_terminal_records(records: Iterable[TerminalRecord], article: str, *, any_sign: bool = False) -> tuple[TerminalRecord, ...]:
    """`find_terminal_records` for one who only needs the rows: of several articles — none."""
    try:
        return find_terminal_records(records, article, any_sign=any_sign)
    except SeveralTerminals:
        return ()


def _terminal_records_by(key: Callable[[str], str], records: tuple[TerminalRecord, ...], article: str) -> tuple[TerminalRecord, ...]:
    """Exact, then by the key (`_article_key`, `_decimal_article`), then without a leading manufacturer word; () — no row. The stored articles keep
    their spelling (owner 12.10.2026). An exact article is taken as it stands, in two rows too (the BAG article of two contacts), a live one before an
    archived one; under one key a live row goes before an archived one of another article («43030-0001» in the archive as a duplicate of «430300001»)."""
    def articles(item: TerminalRecord) -> tuple[str, ...]:
        return tuple(value for value in (item.article, item.article_bag) if value)

    def of_one(rows: tuple[TerminalRecord, ...]) -> tuple[TerminalRecord, ...]:
        several = lambda some: len({row.article.casefold().strip() for row in some}) > 1  # noqa: E731
        live = tuple(row for row in rows if not row.archived)
        if several(live) or not live and several(rows) and key is _decimal_article:  # none live: the second look guesses nothing, as before
            raise SeveralTerminals(row.article.strip() or row.article_bag.strip() for row in live or rows)
        return live if live and several(rows) else rows

    exact = str(article or "").casefold().strip()
    matches = tuple(item for item in records if any(value.casefold().strip() == exact for value in articles(item)))
    if matches:
        return tuple(item for item in matches if not item.archived) or matches
    normalized = key(article)
    if len(normalized) >= 3:
        matches = tuple(item for item in records if any(key(value) == normalized for value in articles(item)))
        if matches:
            return of_one(matches)
    # JST «SYM-001T-P0.6(N)»: «(N)» — внутренняя пометка JST об изменении количества на катушке, контакт тот же
    # (в документации JST артикул без суффикса; 394К.10, 26.10.2026).
    reel_free = key(re.sub(r"\(\s*n\s*\)\s*$", "", str(article or "").strip(), flags=re.IGNORECASE))
    if len(reel_free) >= 3 and reel_free != normalized:
        matches = tuple(item for item in records if any(key(value) == reel_free for value in articles(item)))
        if matches:
            return of_one(matches)
    words = str(article or "").strip().split()
    without_manufacturer = key(" ".join(words[1:])) if len(words) > 1 else ""
    if len(without_manufacturer) >= 3:
        matches = tuple(item for item in records if any(key(value) == without_manufacturer for value in articles(item)))
        if matches:
            return of_one(matches)
    # Complete the documented SYM reel alias for a JST-prefixed article only after every existing path misses.
    # https://www.jst.com/resources/faq/ — (N) on SYM-001T-P0.6 changes the reel quantity, not the contact.
    if words and words[0].casefold() == "jst" and re.search(r"\(\s*n\s*\)\s*$", article, re.IGNORECASE):
        base = key(re.sub(r"\(\s*n\s*\)\s*$", "", " ".join(words[1:]), flags=re.IGNORECASE))
        if base == key("SYM-001T-P0.6"):
            return of_one(tuple(item for item in records if any(key(value) == base for value in articles(item))))
    return ()


@dataclass(frozen=True)
class TerminalSectionResolution:
    section: str
    crimp_height: str
    pull_force: str
    applicator: str
    range_only: bool
    found: bool
    # A section outside the terminal's table (owner 10.12.2026): `crimp_height` is calculated from the table's nearest
    # edge section (`height_from`, «22 AWG») +10 % (thicker wire; thinner — see `height_thinner`); `found` stays False — the maker's table has no such norm.
    height_from: str = ""
    # The section is THINNER than the table (coordinator 17.12.2026): the height is the thinnest section's −10 % (less
    # copper — a lower crimp; +10 % would give a weak one), only for a wire of at least `THINNER_MIN_RATIO` of it.
    height_thinner: bool = False
    # The pull-off force of such a section: the most frequent value other contacts carry for it — of the same maker
    # (`pull_maker`, «JST») or, without data for the maker, of all makers (`pull_maker` empty).
    pull_calculated: bool = False
    pull_maker: str = ""
    # A thinner wire (coordinator 17.12.2026): the pull-off force is the smaller of the per-section pick and the
    # contact's OWN value at the table's thinnest section; when the own one is taken, its AWG (else 0).
    pull_own_awg: int = 0
    # Several wires in one contact, and no entry of the base names them: the height is that of their copper together, mm² («1,04»).
    summed: str = ""
    # Why the base gives this wire nothing (`cell_gap`, `too_thick_reason`). A reason and a number never leave together, whoever makes the object (`__post_init__`).
    gap: str = ""
    # The wire is outside the terminal's own range (`outside_range_reason`): told by the lookup of the generator's form only. The card says «нет нормы терминала …» without it —
    # another text there would re-issue cards for words alone.
    outside: str = ""

    def __post_init__(self) -> None:
        if self.gap:
            nothing = TerminalSectionResolution(self.section, crimp_height="", pull_force="", applicator=self.applicator, range_only=False, found=False)
            for field in dataclass_fields(self):
                if field.name != "gap":
                    object.__setattr__(self, field.name, getattr(nothing, field.name))

    @property
    def calculated(self) -> bool:
        return bool(self.height_from)

    @property
    def height_note(self) -> str:
        """What stands beside the height on every output; "" — it is the maker's own."""
        return summed_height_note(self.summed) if self.summed else calculated_height_note(self.height_from, self.height_thinner) if self.height_from else ""

    @property
    def pull_note(self) -> str:
        if self.pull_own_awg:
            return f"по самому тонкому сечению таблицы, {self.pull_own_awg} AWG"
        return calculated_pull_note(self.pull_maker) if self.pull_calculated else ""


@dataclass(frozen=True)
class TerminalResolution:
    applicator: str
    crimp_height: str
    pull_force: str
    by_section: tuple[TerminalSectionResolution, ...]
    gap: str = ""  # the same when no section of the wires is known: `by_section` is empty and cannot say it
    rivals: tuple[str, ...] = ()  # the base has live rows of several articles for the one asked: none of them is taken (`SeveralTerminals`)

    def __post_init__(self) -> None:
        # The common height and force are read as those of every wire of the crimp: next to a wire with a reason each value says whose it is.
        if self.gap or any(item.gap for item in self.by_section):
            for name in ("crimp_height", "pull_force"):
                object.__setattr__(self, name, "; ".join(f"{item.section}: {value}" for item in self.by_section if (value := getattr(item, name))))


# A wire thicker than the maker's table: the thickest section's height +10 % (owner 10.12.2026: «берём от ближайшего
# +10% где-то»), to be confirmed on trial samples. Never written back to БД.ТЕР.
CALCULATED_HEIGHT_FACTOR = Decimal("1.10")
# A wire THINNER than the maker's table (coordinator 17.12.2026, 389К.3: 1,0 мм² on a contact tabled for 16 AWG): the
# thinnest section's height −10 %; a wire below this share of the thinnest section's copper has no norm.
THINNER_HEIGHT_FACTOR = Decimal("0.90")
THINNER_MIN_RATIO = Decimal("0.7")
# How much thicker than the last wire of the table a wire may be and still take the «+10 %» height. Owner 28.12.2026: «не более 2 шагов по авг у больших и не больше
# 1 шага у маленьких». A step is one size of the even gauge row 22 → 20 → 18 → 16 → 14; the coordinator's reading of «большой»: the table of the contact ends at 18 AWG
# (0,75 мм²) or thicker.
AWG_PER_STEP = 2
LARGE_CONTACT_AWG = 18
LARGE_CONTACT_STEPS = 2
SMALL_CONTACT_STEPS = 1
_HEIGHT_NUMBER = r"\d+(?:[.,]\d+)?"
_HEIGHT_VALUE = re.compile(rf"^\s*({_HEIGHT_NUMBER})\s*(?:([-–—]|±)\s*({_HEIGHT_NUMBER}))?\s*(?:мм)?\s*$", re.IGNORECASE)


def height_rule_text(thinner: bool = False) -> str:
    """The sign of the rule in words: «+10 %» for a wire thicker than the maker's table, «−10 %» for a thinner one."""
    return "−10 %" if thinner else "+10 %"


def calculated_height_note(height_from: str, thinner: bool = False) -> str:
    return f"{CALCULATED_MARK}: вне диапазона производителя, от {height_from} {height_rule_text(thinner)} — подтвердить на пробных образцах"


def summed_height_note(copper: str) -> str:
    return f"{SUMMED_MARK} {copper} мм² — подтвердить на пробных образцах"


def too_thick_reason(thickest: int, awg: int) -> str:
    """Why a wire of `awg` gets no «+10 %» height on a contact whose table ends at `thickest` AWG; "" — it is within the limit."""
    limit = LARGE_CONTACT_STEPS if thickest <= LARGE_CONTACT_AWG else SMALL_CONTACT_STEPS
    steps = Decimal(thickest - awg) / AWG_PER_STEP
    if steps <= limit:
        return ""
    word = "шага" if steps < 5 or steps != steps.to_integral() else "шагов"  # past the limit it is 1,5 at least, and no gauge is 21 steps away
    return f"провод толще последнего в таблице контакта ({thickest} AWG) на {_comma(steps)} {word} по AWG, допустимо не больше {limit}"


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


def _nearest_table_height(candidates: Sequence[TerminalRecord], section: WireSection, read: CellReader) -> tuple[int, str, bool] | None:
    """(AWG, height, thinner) of the table's edge section nearest to a wire OUTSIDE the terminal's own table: the
    thickest section when the wire is thicker than every one (thinner False; +10 %), the thinnest one when the wire is
    thinner than every one and carries at least `THINNER_MIN_RATIO` of its copper (thinner True; −10 %). A section inside
    the table's span, a wire too thin or of unknown section — None (no rule: «не задано» as before).
    The table: the entries of the crimp height by gauge («28 AWG: …; 22 AWG: …»; of two sections beside one gauge the one at the edge). A terminal whose rows give one plain
    height or a list by mm² is never calculated (review #1382: `test_auto_build_uses_workshop_gost_awg_map_from_references`)."""
    awg = section.awg
    cells = [read(record.crimp_height, False) for record in candidates]
    table = [entry for cell in cells for entry in cell.entries if entry.awg]
    if not awg or not table or any(cell.entries and not any(entry.awg for entry in cell.entries) for cell in cells):
        return None
    # A row whose AWG range covers the section lists it (review #1382): an empty height there is the maker's «no
    # value», not a section outside the table — «не задано» as before, never a value from the neighbouring section.
    for record in candidates:
        awg_from, awg_to = _decimal(record.awg_from), _decimal(record.awg_to)
        if awg_from and awg_to and min(awg_from, awg_to) <= awg <= max(awg_from, awg_to):
            return None
    thickest, thinnest = min(entry.awg[1] for entry in table), max(entry.awg[0] for entry in table)
    if not awg < thickest and not awg > thinnest:
        return None
    edge, thinner = (thickest, False) if awg < thickest else (thinnest, True)
    at_edge = [entry for entry in table if entry.awg[0 if thinner else 1] == edge]
    beside = [entry.mm2[0] for entry in at_edge if entry.mm2]
    if beside:
        at_edge = [entry for entry in at_edge if not entry.mm2 or entry.mm2[0] == (min(beside) if thinner else max(beside))]
    if thinner:
        base, wire = min(beside) if beside else WIRE_AWG_MM2.get(edge), section.mm2 or WIRE_AWG_MM2.get(awg)
        if not base or not wire or wire / base < THINNER_MIN_RATIO:
            return None
    heights = list(dict.fromkeys(entry.value for entry in at_edge if entry.value))
    return (edge, heights[0], thinner) if len(heights) == 1 else None


def _single_section_pull(record: TerminalRecord, awg: int, read: CellReader) -> Decimal | None:
    """The pull-off force a record states for exactly this AWG (an entry «20 AWG: 63,7» or a one-AWG row); that of a range
    («28–22 AWG: 9,8–39,2») is not a value of the section, nor is any of a row that is not for one wire."""
    if _row_gap((record,), read):
        return None
    forces = read(record.pull_force_min, True)
    for entry, value in (*((entry, entry.value) for entry in forces.entries), *((entry, entry.pull_force) for entry in read(record.crimp_height, False).entries)):
        if entry.awg == (awg, awg) and re.fullmatch(_HEIGHT_NUMBER, value.strip()):
            return _decimal(value).normalize()
    awg_from, awg_to = _decimal(record.awg_from), _decimal(record.awg_to)
    if awg_from == awg_to == awg and not forces.listed and re.fullmatch(_HEIGHT_NUMBER, record.pull_force_min.strip()):
        return _decimal(record.pull_force_min).normalize()
    return None


def section_pull_force(
    records: Sequence[TerminalRecord], own: Sequence[TerminalRecord], awg: int, read: CellReader = read_crimp_cell,
) -> tuple[str, str] | None:
    """(force, maker) for a section the terminal's table lacks (owner 10.12.2026: «отрыв … фиксированный на сечение»):
    the most frequent value OTHER contacts of the terminal's maker carry for this AWG; none for the maker — the most
    frequent across all makers (maker ""); a tie — the smaller value; no data — None."""
    own_ids = {id(record) for record in own}
    kind = next((record.kind for record in own), CONTACT_KIND)
    maker = next((record.maker for record in own if record.maker), "").casefold()
    others = [record for record in records if id(record) not in own_ids and record.kind == kind]

    def most_frequent(pool: Iterable[TerminalRecord]) -> Decimal | None:
        counts: dict[Decimal, int] = {}
        for record in pool:
            value = _single_section_pull(record, awg, read)
            if value is not None:
                counts[value] = counts.get(value, 0) + 1
        return min(counts, key=lambda value: (-counts[value], value)) if counts else None
    if maker:
        value = most_frequent(record for record in others if record.maker.casefold() == maker)
        if value is not None:
            return _comma(value), next(record.maker for record in own if record.maker)
    value = most_frequent(others) if awg else None
    return (_comma(value), "") if value is not None else None


def _calculated(
    item: TerminalSectionResolution, records: Sequence[TerminalRecord], candidates: Sequence[TerminalRecord],
    section: WireSection, read: CellReader,
) -> TerminalSectionResolution:
    """A section the maker's table has no norm for: thicker than the table (or thinner by at most 30 % of copper) — the calculated height and, when the
    table states none either, the section's pull-off force of other contacts; a wire too thick for that — the reason instead (`too_thick_reason`). Otherwise `item` unchanged."""
    nearest = _nearest_table_height(candidates, section, read)
    height = scaled_crimp_height(nearest[1], THINNER_HEIGHT_FACTOR if nearest[2] else CALCULATED_HEIGHT_FACTOR) if nearest else ""
    if not height:
        return item
    if not nearest[2] and (reason := too_thick_reason(nearest[0], section.awg)):
        return replace(item, gap=reason)
    pull = None if item.pull_force else section_pull_force(records, candidates, section.awg, read)
    own_awg = 0
    if nearest[2] and not item.pull_force:
        # A thinner wire cannot pull harder than the contact's own value at its thinnest section: the smaller of the two.
        own = next((value for value in (_single_section_pull(record, nearest[0], read) for record in candidates) if value is not None), None)
        if own is not None and (pull is None or own <= _decimal(pull[0])):
            pull, own_awg = (_comma(own), ""), nearest[0]
    return replace(
        item, crimp_height=height, height_from=f"{nearest[0]} AWG", height_thinner=nearest[2],
        pull_force=pull[0] if pull else item.pull_force, pull_calculated=bool(pull), pull_maker=pull[1] if pull else "",
        pull_own_awg=own_awg,
    )


# Why a contact with several wires has no norm (coordinator 26.12.2026): what the card does not say or what the base lacks — said so that the technologist knows what to add.
UNKNOWN_COPPER = "сечение одного из проводов в контакте неизвестно — сумму сечений не посчитать"


def _within(copper: Decimal, low: Decimal, high: Decimal) -> bool:
    """Within the 10 % a row of the base is asked with (`terminal_record_for_section`)."""
    return low * Decimal("0.9") <= copper <= high * Decimal("1.1")


def _row_span(record: TerminalRecord) -> tuple[Decimal, Decimal] | None:
    """The contact's own range, mm²: its sections, else the copper of its gauges; None — it is not filled in."""
    for ends in ((_decimal(record.mm2_from), _decimal(record.mm2_to)), (awg_copper(int(_decimal(record.awg_from))), awg_copper(int(_decimal(record.awg_to))))):
        if all(end > 0 for end in ends):
            return min(ends), max(ends)
    return None


def _entry_of_these(cell: CrimpCell, shared: SharedContact) -> CrimpEntry | None:
    """The entry that names exactly these wires, each within 10 %, the nearest one; its value may be «—»."""
    fits = [(max(max(own.copper / its.copper, its.copper / own.copper) for own, its in zip(shared.wires, entry.wires)), at)
            for at, entry in enumerate(cell.entries) if len(entry.wires) == len(shared.wires) and all(_within(own.copper, its.copper, its.copper) for own, its in zip(shared.wires, entry.wires))]
    return cell.entries[min(fits)[1]] if fits else None


def _entries_of_copper(cell: CrimpCell, copper: Decimal, span: tuple[Decimal, Decimal]) -> list[CrimpEntry]:
    """The entries of one wire that are for so much copper, of the nearest kind: a size within 10 %, the nearest; else a range that holds it; else the one value of the whole row.
    Several — equally near."""
    fits: dict[tuple[int, Decimal], list[CrimpEntry]] = {}
    for entry in cell.entries:
        low, high = entry.mm2 or (tuple(map(awg_copper, entry.awg)) if entry.awg else span)
        if entry.value and _within(copper, low, high):
            fits.setdefault((0 if entry.listed and not entry.ranged else 1 if entry.listed else 2, max(low / copper, copper / high, Decimal(1))), []).append(entry)
    return fits[min(fits)] if fits else []


def _pull_of_shared(candidates: Sequence[TerminalRecord], record: TerminalRecord, shared: SharedContact) -> str:
    """The pull-off force of a contact with several wires: a pull test pulls one of them, so each has the force of its own section and the smaller one counts; a cell that lists wires
    together answers by them alone. "" — the base does not give it for every wire."""
    cells = [read_shared_cell(cell, True) for cell in (record.pull_force_min, record.pull_force_max)]
    if any(entry.wires for cell in cells for entry in cell.entries):
        return "–".join(dict.fromkeys(entry.value for cell in cells if (entry := _entry_of_these(cell, shared)) and entry.value))
    forces = []
    for wire in shared.wires:
        row = terminal_record_for_section(candidates, wire)
        height = entry_for(read_crimp_cell(row.crimp_height), wire) if row else None
        forces.append("" if not row or _row_gap((row,), read_shared_cell) else height.pull_force if height and height.pull_force else _pull_of_row(row, wire))
    return min(forces, key=lambda force: _decimal(re.match(_HEIGHT_NUMBER, force)[0])) if all(re.match(_HEIGHT_NUMBER, force) for force in forces) else ""


def shared_row(candidates: Sequence[TerminalRecord], shared: SharedContact) -> TerminalRecord | None:
    """The row whose strip length and applicator a contact with several wires has: they are the contact's, whatever is crimped into it."""
    return next((record for wire in shared.wires if (record := terminal_record_for_section(candidates, wire))), candidates[0] if len(candidates) == 1 else None)


def _names_wires(record: TerminalRecord) -> bool:
    """The row gives its norm by wires in one contact: such a cell answers for the wires it names alone. The force cell counts where the row has no heights."""
    cells = [read_shared_cell(record.crimp_height)]
    if not cells[0].entries:
        cells = [read_shared_cell(cell, True) for cell in (record.pull_force_min, record.pull_force_max)]
    return any(entry.wires for cell in cells for entry in cell.entries)


def _shared_norm(candidates: Sequence[TerminalRecord], shared: SharedContact) -> TerminalSectionResolution:
    """The norm of several wires in one contact (coordinator 26.12.2026): of the entry that names exactly these wires; else — unless the cell names other wires together — the height for
    the copper of all of them, marked so, where the contact's own range holds it. Nothing is calculated by ±10 %, and one wire's height is never theirs: the reason says what to add."""
    own = shared_row(candidates, shared)
    nothing = TerminalSectionResolution(section=shared.label, crimp_height="", pull_force="", applicator=own.applicator if own else "", range_only=False, found=False)

    def norm(record: TerminalRecord, height: str, force: str = "", **more: object) -> TerminalSectionResolution:
        return replace(nothing, crimp_height=height, pull_force=force or _pull_of_shared(candidates, record, shared), applicator=record.applicator, found=True, **more)

    def none(why: str) -> TerminalSectionResolution:
        return replace(nothing, gap=why)
    if not candidates:  # the terminal is not in the base: said as of one wire
        return nothing
    if shared.unsaid or not shared.copper:
        return none(shared.unsaid or UNKNOWN_COPPER)
    for record in candidates:
        entry = _entry_of_these(read_shared_cell(record.crimp_height), shared)
        if entry and entry.value:
            gap = _row_gap((record,), read_shared_cell)
            return none(gap) if gap else norm(record, entry.value, entry.pull_force)
    if gap := _row_gap(candidates, read_shared_cell):  # a cell that is not read may name these very wires
        return none(f"{gap}; несколько проводов вместе записывают «{shared.entry}»" if gap == UNREAD else gap)
    for record in candidates:
        if not record.crimp_height.strip() and _names_wires(record) and _pull_of_shared(candidates, record, shared):
            return norm(record, "")
    needed, copper = f"запись «{shared.entry}» в справочнике терминала", _comma(shared.copper.quantize(Decimal("0.01")).normalize())
    spans = [(record, span) for record in candidates if (span := _row_span(record))]
    held = sorted(((record, span) for record, span in spans if _within(shared.copper, *span)), key=lambda fit: fit[1][0] != fit[1][1])  # a row of one size goes first
    if any(map(_names_wires, (record for record, _span in held[:1]) if held else candidates)):
        return none(f"в ячейке записаны другие провода вместе — для этих нужна {needed}")
    if held:
        [(record, span), *_others] = held
        cell = read_shared_cell(record.crimp_height)
        entries = _entries_of_copper(cell, shared.copper, span)
        heights = list(dict.fromkeys(entry.value for entry in entries))
        if not cell.entries:  # the base has no height for this contact at all: the force alone; a row with neither says nothing, as to one wire
            answer = norm(record, "")
            given = record.pull_force_min.strip() or record.pull_force_max.strip()
            return none(f"усилия отрыва для этих проводов в строке терминала нет — нужна {needed}") if given and not answer.pull_force else answer
        if len(heights) == 1:
            return norm(record, heights[0], summed=copper, range_only=entries[0].ranged or not entries[0].listed and span[0] != span[1])
        return none(f"для суммы сечений {copper} мм² в ячейке {'подходят две разные записи' if heights else 'нет записи'} — нужна {needed}")
    if spans:
        low, high = min(span[0] for _record, span in spans), max(span[1] for _record, span in spans)
        between = _comma(low.normalize()) if low == high else f"{_comma(low.normalize())}–{_comma(high.normalize())}"
        return none(f"сумма сечений {copper} мм² вне диапазона терминала {between} мм² — нужен другой терминал или {needed}")
    count = {2: "двух", 3: "трёх", 4: "четырёх"}.get(len(shared.wires), "нескольких")
    return none(f"для {count} проводов в контакте нужна {needed}")


def resolve_terminal(
    records: Iterable[TerminalRecord],
    article: str,
    sections: Iterable[WireSection | SharedContact],
    *,
    any_sign: bool = False,
) -> TerminalResolution:
    """The norms of a terminal for what is crimped into it (`wires_by_contact`): a wire alone in its contact, or several wires in one (`_shared_norm`)."""
    records, rivals = tuple(records), ()
    read = read_crimp_cell
    try:
        candidates = find_terminal_records(records, article, any_sign=any_sign)
    except SeveralTerminals as several:
        candidates, rivals = (), several.articles
    unique_sections = tuple(dict.fromkeys(section for section in sections if section.label))
    resolved = []
    for section in unique_sections:
        if isinstance(section, SharedContact):
            resolved.append(_shared_norm(candidates, section))
            continue
        record = terminal_record_for_section(candidates, section)
        heights = read(record.crimp_height, False) if record else CrimpCell()
        height = entry_for(heights, section)
        awg_from, awg_to = (_decimal(record.awg_from), _decimal(record.awg_to)) if record else (Decimal(0), Decimal(0))
        item = TerminalSectionResolution(
            section=section.label,
            crimp_height=height.value if height else "",
            pull_force=height.pull_force if height and height.pull_force else _pull_of_row(record, section) if record else "",
            applicator=record.applicator if record else "",
            range_only=bool(record and (height and height.ranged if heights.listed else awg_from and awg_from != awg_to)),
            found=bool(record and (height and height.value or not heights.listed)),
            gap=_row_gap((record,), read) if record else "",
        )
        if not item.found and not item.gap:
            # A norm is calculated from every row of the contact: one that is not for one wire among them, and there is none (coordinator 25.12.2026).
            gap = _row_gap(candidates, read)
            item = replace(item, gap=gap) if gap else _calculated(item, records, candidates, section, read)
            if not item.gap and not item.calculated:
                item = replace(item, outside=outside_range_reason(candidates, section))
        resolved.append(item)

    found = [item for item in resolved if item.found or item.calculated]
    values = list(dict.fromkeys(item.crimp_height for item in found))
    pulls = [item.pull_force for item in found if item.pull_force]
    # No row fits the section → the terminal's first row gives its plain height, applicator and pull force
    # (`buildTerData_`: `terRecordForSection_(…) || recs[0]`); bySection keeps found=False for the warning.
    first = unique_sections[0] if unique_sections else None
    record = (shared_row(candidates, first) if isinstance(first, SharedContact) else terminal_record_for_section(candidates, first) if first else None) or (
        candidates[0] if candidates else None
    )
    plain_height = plain_pull = ""
    if record and not any(isinstance(section, SharedContact) for section in unique_sections):  # what the row gives one wire is not for several
        plain_height = "" if read(record.crimp_height, False).listed else record.crimp_height
        if not read(record.pull_force_min, True).listed:  # one wire that no entry of «до» is for does not get its list either
            plain_pull = record.pull_force_min if read(record.pull_force_max, True).listed else _plain_pull(record)
    return TerminalResolution(
        applicator=record.applicator if record and record.applicator else NO_DATA_MARK,
        crimp_height=(
            "; ".join(f"{item.section}: {item.crimp_height}" for item in found if item.crimp_height)
            if len(values) > 1 else values[0] if values else plain_height
        ),
        pull_force=(
            plain_pull if not pulls else pulls[0] if all(value == pulls[0] for value in pulls)
            else "; ".join(f"{item.section}: {item.pull_force}" for item in found if item.pull_force)
        ),
        by_section=tuple(resolved),
        gap=_row_gap((record,), read) if record and not unique_sections else "",
        rivals=rivals,
    )


def _plain_pull(record: TerminalRecord) -> str:
    return " - ".join(dict.fromkeys(value for value in (record.pull_force_min, record.pull_force_max) if value))


def _pull_of_row(record: TerminalRecord, section: WireSection) -> str:
    """The pull-off force the row gives one wire of this section: «от» and «до» are read alike, each gives its entry — «29–40»; two values for every wire of the row stand as they are
    written."""
    cells = [read_crimp_cell(cell, True) for cell in (record.pull_force_min, record.pull_force_max)]
    if not any(cell.listed for cell in cells):
        return _plain_pull(record)
    return "–".join(dict.fromkeys(entry.value for cell in cells if (entry := entry_for(cell, section)) and entry.value))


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
    sheet_row: int = 0  # the row of the sheet, to name a line that cannot be loaded; 0 — not known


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
            sheet_row=number + 1 if tab in SHEET_TABLES else 0,  # the header is row 1 (`parse_mirror_tsv`)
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


_KGF_LBF = r"(?<![^\W\d_])(?:kgf|kgs|кгс|кгф|lbf|lbs|lb|фунт\w*(?:-сил\w*)?)\b"
_NEWTONS = r"(?:[НHN]|ньютон\w*|newtons?)(?!\w)"
_JOINT = r"\s*[-–+/&xх×]\s*"  # «28–24», «22+20», «2 x 22», «2/0»
_GAUGES, _MM2 = rf"\d{{1,2}}(?:{_JOINT}\d{{1,2}}){{0,3}}", r"[мm]{2}\s*[2²](?!\w)"  # an AWG is a whole number: «2,26 AWG» is «2», then «26 AWG»
_SECTIONS = rf"\d+(?:[.,]\d+)?(?:{_JOINT}\d+(?:[.,]\d+)?){{0,3}}"
_FORCE_NUMBER = r"\d{1,5}(?:[.,]\d\d?)?(?![.,]?\d)"  # «1,000 lbf» may be a thousand: not read
_BETWEEN = r"(?:до|to|или|и)\s+\d"  # «5 до 7», «22 и 24 AWG»
_WORD_NEXT = rf"[^\S\n]*(?:[/·⋅*-][^\S\n]*)?(?!{_BETWEEN})[^\W\d_]"
# The only numbers read in a pull force cell written in kgf or lbf: a wire's size (with its unit, or bare right before the colon of its entry), a
# force with its unit — a number, a range, a tolerance —, a force already in newtons, the UL style of a wire. A word after kgf or lbf makes it another
# quantity («5 кгс/см²», «5 lb·in»), or would be left at the bare number: «49 min».
_FORCE_CELL = re.compile(
    rf"(?P<size>AWG\s*(?:{_GAUGES}(?=\s*:)|\d{{1,2}}(?![.,]?\d))"
    rf"|(?:{_GAUGES}\s*AWG(?!\w)|{_SECTIONS}\s*{_MM2})(?:\s*\((?:\s*\d+(?:[.,]\d+)?\s*{_MM2}|\s*\d{{1,2}}\s*AWG)\s*\))?|^\s*{_SECTIONS}\s*(?=:))"
    rf"|(?P<glued>AWG\s*\d+(?:[.,]\d+)*)"
    rf"|(?<![\w.,])(?P<low>{_FORCE_NUMBER})(?:(?P<to>[-–—…]|\.{{2,3}}|\s*±\s*|\s+(?:до|to)\s+)(?P<high>{_FORCE_NUMBER}))?\s*(?:(?P<unit>{_KGF_LBF})\.?+(?!{_WORD_NEXT})|{_NEWTONS})"
    rf"|UL\s?\d{{4,5}}(?!\w)|(?P<unread>\d+(?:[.,]\d+)*|{_KGF_LBF})", re.IGNORECASE)
# Right after a number of a force cell a word is its unit: newtons, kgf, lbf, the unit of a size. Any other one — «5 кг», «5 кН», «5 кгc» with a Latin c,
# «5 Н · м», «5 кгс min» — is not known here, and «кг» or «кН» anywhere is said of the whole cell. The card prints a force cell with «Н» after it.
_OTHER_UNIT = re.compile(
    rf"(?:UL\s?\d{{4,5}}|{_GAUGES}[^\S\n]*AWG|AWG[^\S\n]*(?:{_GAUGES}(?=\s*:)|\d{{1,2}}(?![.,]?\d)))(?!\w)|(?P<unit>(?<![\dмm])(?<!\d[.,])\d+(?:[.,]\d+)*[^\S\n]*"
    rf"(?!{_KGF_LBF}\.?+(?!{_WORD_NEXT})|AWG(?!\w)|{_MM2}|[мm]{{2}}\.?[^\S\n]*(?:кв|sq)(?!\w)|(?:кв|sq)\.?[^\S\n]*[мm]{{2}}(?!\w)"
    rf"|{_NEWTONS}(?![^\S\n]*[/·⋅*][^\S\n]*[^\W\d_]|[.-][^\W\d_])|[xх×]\s*(?:AWG\s*)?\d|{_BETWEEN})"
    r"[^\W\d_]+(?:[^\S\n]?[·⋅*./-]?[^\S\n]?[^\W\d_]+){0,3}"
    r"|(?<![^\W\d_])(?:[кk][гg]|(?-i:(?:[кkКK]|да|ДА|da|DA)[НHN]))(?![^\W\d_]))", re.IGNORECASE)


class PullForceUnread(ValueError):
    """A pull force cell that is not in newtons and cannot be brought to them without a guess; the text of the error — what is in the way («2», «5 кг»)."""


def pull_force_newtons(value: object) -> str:
    """A pull force in N (protocol v5.2): the number at «кгс» / kgf ×9.8, at lbf ×4.448, with the other end of its range or its tolerance, rounded to
    0,1 N with a decimal comma, the unit dropped; the other numbers stay as they are. A text without a unit is in newtons and is untouched. `PullForceUnread` — the
    cell has a force in another unit (`_OTHER_UNIT`), or an entry of a cell in kgf (a line, or up to «;») has a number `_FORCE_CELL` does not know, a second size, or a
    size without its force («28 AWG: 2; 26 AWG: 3 кгс», «28 AWG: 2,26 AWG: 3 кгс»): what is in kgf there the text does not say."""
    text = str(value or "").strip()
    if other := next((found["unit"] for found in _OTHER_UNIT.finditer(text) if found["unit"]), ""):
        raise PullForceUnread(other)
    if not re.search(_KGF_LBF, text, re.IGNORECASE):
        return text

    def newtons(number: Decimal, unit: str) -> str:
        factor = Decimal("9.8") if unit.casefold().startswith(("kg", "кг")) else Decimal("4.448")
        return format((number * factor).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP).normalize(), "f").replace(".", ",")
    parts = re.split(r"(\n|;)", text)
    for at, part in enumerate(parts):
        written, end, size, forced = "", 0, "", False  # `size` — of this entry, `forced` — it has its force
        for found in _FORCE_CELL.finditer(part):
            # A size is the first number of its entry, before the colon: in «22 AWG: 5-20 AWG: 7 кгс» 5 is a force without its unit.
            if found["glued"] or found["unread"] or found["size"] and (size or forced or ":" in part[:found.start()]):
                raise PullForceUnread(found[0].strip())
            size, forced = size or (found["size"] or "").strip(), forced or bool(found["low"])
            if unit := found["unit"]:
                low, high = (Decimal((found[name] or "0").replace(",", ".")) for name in ("low", "high"))
                if found["high"] and not (high < low if "±" in found["to"] else low < high <= 5 * low):  # «22-5 кгс», «0,5-5 кгс»: a size and its force
                    raise PullForceUnread(f"{found['low']}{found['to']}{found['high']}")
                written += part[end:found.start()] + newtons(low, unit) + (found["to"] + newtons(high, unit) if found["high"] else "")
                end = found.end()
        if size and not forced and not re.search(r"[-–—]\s*$", part):  # «28 AWG: —» has none
            raise PullForceUnread(size)
        parts[at] = written + part[end:]
    return "".join(parts)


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
# still saves. Not here on purpose: «Шаг» («3 / 2», «3,96 (5,08)»), heights and forces of crimp profiles; D1–D3
# (`cables.clean_diameter`) and the wire structure (`HookupWire.create`) have own checks. The cable bases have rules of
# their own (`CABLE_NUMBERS`); they rewrite one thing, the datasheet's minus of a temperature.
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


# The numeric cells of the cable bases, sheet column → (the value reads, the words of the refusal). The same rules as the
# record window's (`frontend/src/cableNumbers.ts` `RULES`); one table of cases holds both sides to them
# (`tests/references/fixtures/cable-number-cases.json`). Lenient by what the base really holds: «4,8×2,34», «4,8±0,2»,
# «100 (AC) / 150 (DC)», «8 (4 пары)», «6×4 (овал)». `[0-9]`, not `\d`: the screen reads ASCII digits only.
_CABLE_NUMBER = r"[0-9]+(?:[.,][0-9]+)?"
_CABLE_OUTER = re.compile(rf"({_CABLE_NUMBER})(?:\s*[×xх*]\s*({_CABLE_NUMBER}))?(?:\s*±\s*{_CABLE_NUMBER})?(?:\s*\(.*\))?",
                          re.IGNORECASE)
_DATASHEET_MINUS = re.compile(r"^\s*[−–]\s?(?=[0-9])")


# The numbers of «Экономика» on an equipment card (REF-W19): the start of the sheet header → its title. A cell keeps the text it is given («900 000,00» with the digit groups of
# the sheet); «Потребление» holds «~1000» and «400, 750» in the base. «Стоимость 1 сек. …» and «Срок окупаемости» are computed by the sheet, not checked.
EQUIPMENT_NUMBERS = (("потребление", "Потребление"), ("коэффициент", "Коэффициент"), ("кол-во сек", "Кол-во сек. работы"), ("стоимость", "Стоимость"))
_EQUIPMENT_TABS = frozenset({"ob", "ob_measuring", "ob_support", "ob_applicators", "ob_dies", "ob_tools"})  # `domain.EQUIPMENT_TABS` by value


def _equipment_number_title(name: str) -> str | None:
    header = re.sub(r"\s+", " ", str(name or "").casefold()).strip()
    if header.startswith("стоимость 1 сек"):
        return None
    return next((title for start, title in EQUIPMENT_NUMBERS if header.startswith(start)), None)


def _equipment_problems(before: Mapping[str, str], after: Mapping[str, str]) -> list[str]:
    """A reason per changed cell of `EQUIPMENT_NUMBERS` that is not a number ≥ 0."""
    problems = []
    for name, value in after.items():
        text = str(value or "").strip()
        if not text or text == str(before.get(name) or "").strip() or (title := _equipment_number_title(name)) is None:
            continue
        parts = [part.lstrip("~≈ ") for part in re.split(r"[,;/]\s+", text)] if title == "Потребление" else [text]
        if any(parse_decimal(part) is None or part.lstrip().startswith("-") for part in parts):
            problems.append(f"{title}: укажите {NUMBER_EXPECTED[NON_NEGATIVE]} или оставьте пустым, а не «{text}»")
    return problems


def _above_zero(number: str) -> bool:
    return float(number.replace(",", ".")) > 0


def _cable_positive(text: str) -> bool:
    return re.fullmatch(_CABLE_NUMBER, text) is not None and _above_zero(text)


def _cable_awg(text: str) -> bool:
    return re.fullmatch(r"[0-9]{1,2}|[1-4]/0", text) is not None


def _cable_outer(text: str) -> bool:
    match = _CABLE_OUTER.fullmatch(text)
    return match is not None and all(part is None or _above_zero(part) for part in match.groups())


def _cable_degrees(text: str) -> bool:
    return re.fullmatch(rf"[+-]?{_CABLE_NUMBER}", text) is not None


def _cable_leading(text: str) -> bool:
    """A number with its condition: «100 (AC) / 150 (DC)», «8 (4 пары)», «50 ±2»."""
    match = re.match(_CABLE_NUMBER, text)
    return match is not None and _above_zero(match[0])


_TEMPERATURE = (_cable_degrees, "укажите число, например -60")
_LEADING = (_cable_leading, "начните с числа больше нуля")
CABLE_NUMBERS: dict[str, tuple[Callable[[str], bool], str]] = {
    "AWG": (_cable_awg, "укажите номер AWG — 22 или 1/0…4/0"),
    "Сечение, мм2": (_cable_positive, "укажите число больше нуля"),
    "Наружный диаметр, мм": (_cable_outer, "укажите число больше нуля, у плоского кабеля — «4,8×2,3»"),
    "Масса, г/м": (_cable_positive, "укажите число больше нуля"),
    "Темп. от, °C": _TEMPERATURE, "Темп. до, °C": _TEMPERATURE,
    **{name: _LEADING for name in (
        "Напряжение, В", "Волновое сопротивление, Ом", "Погонная ёмкость, пФ/м", "Частота до, ГГц",
        "Радиус изгиба неподвижно, мм", "Радиус изгиба многократно, мм", "Число жил", "Число пар")},
}
_CABLE_NUMBER_TABS = frozenset({"prov", "cab_coax", "cab_multi", "cab_lan"})  # `domain.CABLE_TABS` by value


def plain_minus(name: str, text: str) -> str:
    """A temperature cell with a datasheet's minus («−55», a dash before the digit) written with «-», as the record window
    sends it: `leading_int` and `ru_number` read no other one. Any other cell — as given."""
    return _DATASHEET_MINUS.sub("-", text) if CABLE_NUMBERS.get(name, (None,))[0] is _cable_degrees else text


def _cable_numbers(before: Mapping[str, str], after: Mapping[str, str]) -> tuple[dict[str, str], list[str]]:
    """The numeric cable cells the write CHANGES: the temperatures to store with a plain «-» (`plain_minus`; a stored
    text the write leaves is never rewritten) and a reason per cell its rule does not read, worded as the record window
    words it."""
    written, problems = {}, []
    for name, (reads, expected) in CABLE_NUMBERS.items():
        text = str(after.get(name) or "").strip()
        if not text or text == str(before.get(name) or "").strip():
            continue
        plain = plain_minus(name, text)
        if not reads(plain):
            quoted = " ".join(plain.replace(";", ",").split())  # one line, no «;»: the window splits reasons by «; »
            problems.append(f"{name}: {expected}, а не «{quoted}»")
        elif plain != text:
            written[name] = plain
    return written, problems


def checked_numbers(tab: str, before: Mapping[str, str], after: Mapping[str, str]) -> tuple[dict[str, str], list[str]]:
    """The numbers of a write: each field of `NUMBER_FIELDS[tab]` (БД.ОП: `OPERATION_NUMBERS`) changed from `before` to
    `after` must be empty or a number of its kind — one reason per field, naming it and the expected form. Returns
    `after` with the changed numbers written the sheets' way (`_comma_text`) and the reasons. A cable base: the reasons
    of its own rules (`CABLE_NUMBERS`), a changed temperature written with a plain «-». An equipment base:
    `EQUIPMENT_NUMBERS`, nothing rewritten."""
    written, problems = _cable_numbers(before, after) if tab in _CABLE_NUMBER_TABS else ({}, _equipment_problems(before, after) if tab in _EQUIPMENT_TABS else [])
    fields = {**after, **written}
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
