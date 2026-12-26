"""Content probe of the issued ЭТК cards: counts every finding of the 22.12.2026 content pass in one served dump.

    python -X utf8 -I backend/app/workflows/etk_content_probe.py --served DUMP [--baseline FILE] [--only 3,14] [--cards]
    python -X utf8 -I backend/app/workflows/etk_content_probe.py --served DUMP --list ID [--cards]

DUMP is made by `etk_letters_probe.py --dump-served` (JSON lines {project, item, served: {…, document}}). Each fix lane
proves its result the same way: dump `main` and the candidate on one production copy, probe both, paste NUMBERS into the
PR. The dump and the baseline stay outside the repository.

The probe reads files only: no database, no network, nothing but the standard library, nothing from `app.*`. It never
prints card text: a detector line holds its id and counts, `--list` prints «проект / КБ», `--cards` adds the operation
numbers. The output is sorted and therefore the same for the same dump.

Columns. «№» is the finding of the merged fix plan (1…44; «C·B3» — a small item of lane B3; «—» — counted by an auditor
but not a finding, shown for reference). «карточки» — cards with at least one hit. «попадания» — distinct operations (rows,
pairs or cards, see the detector). «признак»: «поля» — decided by operation types, codes and values; «фраза» — also needs
the wording of the template that is wrong today, so a 0 may mean the text was merely reworded: read the card as well.
«синонимы» — the auditors' ids.

`--baseline FILE`: no file — the counts are written there; a file — the counts are compared with it and any growth (cards
or hits) gives exit 1. Every detector is compared, whatever `--only` prints, except the reference counters «—»: a fix that
adds a warning raises one of them. An existing baseline is never overwritten. Exit 2: the file is not a served dump, the
baseline is unreadable or was taken on another number of cards, or the value of `--list` or `--only` is unknown.

What a served document cannot tell:
  * finding 12 — «no row in БД.ТЕР» against «wire outside the maker's range»: both leave one warning «нет нормы терминала»
    and an empty norm; only the decimal comma shows in the article (`norm-missing-comma`);
  * finding 2 — a multicore cable entered without a core count is seen only when its article says «NxS», or another card of
    the same dump has the same article with `cores` > 1;
  * finding 26 — the product name is compared only for wires whose name gives an AWG (or a НВ4 / ПВАМ section);
  * «no list shows that a card is built by old rules» is a screen, not a document: `no-gen-rules` counts the cards;
  * pictures (figure against operation, views, colours) are not judged at all.
"""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import sys
from typing import Any

FIELDS = "поля"
PHRASE = "фраза"
Hit = tuple[int, str]  # (operation position, 0 — the whole card; a sub-key: a row, a wire end…)


# ── Reading the dump ──

class NotADump(Exception):
    """The file is not a served dump. The message carries no card content."""


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _dicts(value: Any) -> list[dict[str, Any]]:
    return [item for item in _list(value) if isinstance(item, dict)]


def _str(value: Any) -> str:
    return value if isinstance(value, str) else "" if value is None else str(value)


def number(value: Any) -> float | None:
    """«1 320», «3,5», 4 → float; anything else (empty, «—») → None."""
    try:
        return float(_str(value).replace(",", ".").replace(" ", "").replace("\u00a0", ""))
    except ValueError:
        return None


@dataclass
class Card:
    project: str
    item: str
    product_name: str
    document: dict[str, Any]
    config: dict[str, Any] = field(init=False)
    operations: list[dict[str, Any]] = field(init=False)
    pairs: list[tuple[dict[str, Any], dict[str, Any]]] = field(init=False)  # (recipe operation, document operation)
    warnings: list[str] = field(init=False)

    def __post_init__(self) -> None:
        self.config = _dict(self.document.get("build_config"))
        self.operations = _dicts(self.document.get("operations"))
        recipe = _dicts(self.config.get("ops"))
        by_key = {op["opKey"]: op for op in recipe if op.get("opKey")}
        # By opKey; an operation without one (old cards) takes the recipe row at its place.
        self.pairs = [(by_key.get(o.get("opKey")) or (recipe[i] if i < len(recipe) and not o.get("opKey") else {}), o)
                      for i, o in enumerate(self.operations)]
        self.warnings = [_str(w) for w in _list(self.document.get("warnings"))]

    @property
    def name(self) -> str:
        return f"{self.project} / {self.item}"

    @property
    def batch(self) -> float:
        return number(self.config.get("partQty")) or number(_dict(self.document.get("kit")).get("part_quantity")) or 0.0

    def warned(self, op: dict[str, Any], *words: str) -> bool:
        head = f"Операция {pos(op)} "
        return any(head in w and any(word in w for word in words) for w in self.warnings)


def read_dump(path: Path) -> list[Card]:
    cards: list[Card] = []
    try:
        with path.open(encoding="utf-8") as handle:
            for index, line in enumerate(handle, 1):
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                except ValueError as exc:
                    raise NotADump(f"строка {index}: не JSON") from exc
                served = _dict(_dict(record).get("served"))
                document = served.get("document")
                if not isinstance(document, dict) or not isinstance(document.get("operations"), list):
                    raise NotADump(f"строка {index}: нет served.document.operations")
                cards.append(Card(_str(record.get("project")), _str(record.get("item")),
                                  _str(served.get("product_name")), document))
    except (OSError, UnicodeError) as exc:
        raise NotADump(f"файл не читается ({type(exc).__name__})") from exc
    if not cards:
        raise NotADump("в файле нет карточек")
    return sorted(cards, key=lambda c: (c.project, c.item))


# ── Operation helpers ──

def pos(op: dict[str, Any]) -> int:
    value = op.get("position")
    return value if isinstance(value, int) else 0


def code(op: dict[str, Any]) -> str:
    return _str(op.get("code"))


def kind(op: dict[str, Any]) -> str:
    return _str(op.get("type"))


def fields(op: dict[str, Any]) -> dict[str, Any]:
    return _dict(op.get("fields"))


def steps(op: dict[str, Any]) -> list[dict[str, Any]]:
    return _dicts(_dict(op.get("card")).get("steps"))


def tooling(op: dict[str, Any]) -> list[dict[str, Any]]:
    return _dicts(_dict(op.get("card")).get("tooling"))


def step_text(op: dict[str, Any]) -> str:
    """The step texts alone (no tolerances)."""
    return " ".join(_str(s.get("text")) for s in steps(op))


def tolerance_text(op: dict[str, Any]) -> str:
    return " ".join(_str(s.get("tolerance")) for s in steps(op))


def full_text(op: dict[str, Any]) -> str:
    return " ".join(f"{_str(s.get('text'))} {_str(s.get('tolerance'))}" for s in steps(op))


def crimp_ends(op: dict[str, Any]) -> list[dict[str, Any]]:
    return _dicts(fields(op).get("crimpEnds"))


def units(wires: Any) -> float:
    """Conductors as the form counts them: cables × cores."""
    return sum((number(w.get("qty")) or 1) * (number(w.get("cores")) or 1) for w in _dicts(wires))


def has_pins(wire: dict[str, Any]) -> bool:
    return bool(wire.get("pins"))


def names_of(rows: Any) -> list[str]:
    return [_str(r.get("name")).strip() for r in _dicts(rows)]


# A lug soldered to wires and a splice have no contacts to number.
LUG_OR_SPLICE = frozenset({"SDR_НК", "SDR_BANANA", "SDR_W_W"})
CRIMP_CARDS = frozenset({"PRS_TERMINAL_auto", "CUT_WIRE+1crimp", "CUT_WIRE+2crimp", "CUT_WIRE+1crimp+tin"})
MAKER_DOCS = re.compile(r"по документации изготовителя|нет в карте", re.I)
ELECTRICAL_TEST = re.compile(
    r"прозвон|тестер|обрыв[а-я]* (?:и|,)? ?замыкан|целостност|соответствие проводов контактам|КСВН", re.I)
# Wire marks with no screen (public cable types).
UNSCREENED = re.compile(r"^(?:НВ4|НВ-4|ПВАМ|Силикон|Силиконовый|UL1061|UL1007|Автомобильный провод|Провод гибкий"
                        r"|CCCU-4G|ПВВС)", re.I)
# НВ4 / ПВАМ mm² → AWG, for the gauge in a product name.
SECTION_AWG = {"НВ4 0,12": 26, "НВ4 0,2": 24, "НВ4 0,35": 22, "НВ4 0,5": 20, "НВ4 0,75": 18, "НВ4 1,5": 16,
               "ПВАМ 0,35": 22}
SERIAL_PLACEHOLDER = "{№}"


def has_digit(value: Any) -> bool:
    return bool(re.search(r"\d", _str(value)))


# ── What the whole dump says (cross-card facts) ──

@dataclass(frozen=True)
class Dump:
    multicore: frozenset[str]  # wire articles that some card has with cores > 1
    tool_numbers: dict[str, str]  # tool name → its most common inventory number, only names with two or more


def dump_facts(cards: list[Card]) -> Dump:
    multicore: set[str] = set()
    numbers: dict[str, Counter[str]] = {}
    for card in cards:
        multicore.update(_str(w.get("art")) for w in _dicts(card.config.get("wires"))
                         if (number(w.get("cores")) or 1) > 1)
        for op in card.operations:
            for tool in tooling(op):
                name, inventory = _str(tool.get("name")), _str(tool.get("inventory_number"))
                if name and inventory and tool.get("section") == "Инструмент":
                    numbers.setdefault(name, Counter())[inventory] += 1
    usual = {name: sorted(found.items(), key=lambda item: (-item[1], item[0]))[0][0]
             for name, found in numbers.items() if len(found) > 1}
    return Dump(frozenset(multicore), usual)


# ── The registry ──

@dataclass(frozen=True)
class Detector:
    id: str
    finding: str
    aliases: tuple[str, ...]
    basis: str
    find: Callable[[Card, Dump], Iterator[Hit]]


DETECTORS: list[Detector] = []


def detector(ident: str, finding: str, *aliases: str, basis: str = FIELDS):
    def register(find):
        DETECTORS.append(Detector(ident, finding, aliases, basis, find))
        return find
    return register


def per_operation(check: Callable[[Card, dict[str, Any], dict[str, Any]], Any]):
    """A check of one operation (card, recipe row, document operation) as a detector: one hit per true operation."""
    def find(card: Card, _dump: Dump) -> Iterator[Hit]:
        for recipe, op in card.pairs:
            if check(card, recipe, op):
                yield pos(op), ""
    return find


def op_detector(ident: str, finding: str, *aliases: str, basis: str = FIELDS):
    def register(check):
        DETECTORS.append(Detector(ident, finding, aliases, basis, per_operation(check)))
        return check
    return register


# ══ Wrong part, unsafe joint, nothing to verify (1–26) ══

def _lugs(card: Card) -> set[str]:
    """Articles that are both a wire and an end of the same recipe: a lug entered as a wire."""
    ends = {_str(o.get("connector_article")) for o in card.operations} - {""}
    return {_str(w.get("art")) for w in _dicts(card.config.get("wires"))} & ends


@op_detector("lug-among-wires", "1", "B2 lug-among-wires", "a2 stale")
def _lug_among_wires(card, _recipe, op):
    lugs = _lugs(card)
    return any(_str(w.get("art")) in lugs for w in _dicts(fields(op).get("wires")))


_NXS = re.compile(r"(?<![\d,.])(?:[2-9]|\d\d)\s*[xх×]\s*\d")


@detector("multicore-as-one-wire", "2", "a3 F5")
def _multicore_as_one(card: Card, dump: Dump) -> Iterator[Hit]:
    cores = {_str(w.get("art")): number(w.get("cores")) or 1 for w in _dicts(card.config.get("wires"))}
    for op in card.operations:
        if not kind(op).startswith("cutWire"):
            continue
        for wire in _dicts(fields(op).get("wires")):
            art = _str(wire.get("art"))
            if cores.get(art, 1) <= 1 and (art in dump.multicore or _NXS.search(art + " " + _str(wire.get("name")))):
                yield pos(op), ""
                break


@detector("cup-tubes-first-connector", "3", "a2 1")
def _cup_tubes_first(card: Card, _dump: Dump) -> Iterator[Hit]:
    if card.config.get("tab") != "complex":
        return
    pairs = card.pairs
    heat = next((i for i, (a, _o) in enumerate(pairs) if re.fullmatch(r"heatTut[AB]?", _str(a.get("opKey")))), None)
    for index, (recipe, op) in enumerate(pairs):
        if recipe.get("opKey") != "insTut" or heat is None:
            continue
        joint = next((b for b, _q in pairs[index + 1:] if b.get("type") == "solderConn"), None)
        if (joint and (number(recipe.get("tutCount")) or 0) > units(joint.get("wires"))
                and any(b.get("type") == "solderConn" for b, _q in pairs[heat:])):
            yield pos(op), ""


@detector("cup-tube-longer-than-core", "4", "a2 2")
def _cup_tube_long(card: Card, _dump: Dump) -> Iterator[Hit]:
    bared = [number(_dict(b.get("strip")).get(side)) for b, q in card.pairs
             if code(q).startswith("CUT_C") and _str(b.get("type")).startswith("cutWire") for side in ("lenA", "lenB")]
    bared = [value for value in bared if value]
    cups = next((number(b.get("tutCount")) for b, _q in card.pairs if b.get("opKey") == "insTut"), None)
    if not bared or not cups:
        return
    for recipe, op in card.pairs:
        if kind(op) == "cutTut" and any(
                number(part.get("count")) == cups and (number(part.get("len")) or 0) > 1.5 * max(bared)
                for part in _dicts(recipe.get("tutParts") or recipe.get("tutSegs"))):
            yield pos(op), ""


@op_detector("conductors-over-contacts", "5", "a2 3a")
def _over_contacts(card, recipe, op):
    """Unlike the auditor, the wires that are lugs (finding 1) are not counted: the stale card they inflate is finding 1."""
    contacts = number(_dict(op.get("housing")).get("n"))
    if kind(op) not in ("insTerm", "solderConn") or not contacts:
        return False
    lugs = _lugs(card)
    conductors = units([w for w in _dicts(recipe.get("wires")) if _str(w.get("art")) not in lugs])
    return conductors > contacts and not card.warned(op, "контакт")


@op_detector("solder-no-pinout", "6", "F-F", "c16")
def _solder_no_pinout(card, _recipe, op):
    """The stricter of the two: c16 (no phrase needed) and F-F count the same today."""
    wires = _dicts(fields(op).get("wires"))
    return (kind(op) == "solderConn" and code(op) not in LUG_OR_SPLICE and wires
            and not any(has_pins(w) for w in wires) and not card.warned(op, "распиновк"))


@op_detector("no-pinout-3plus-silent", "6", "a2 3b")
def _no_pinout_3plus(card, recipe, op):
    if kind(op) not in ("insTerm", "solderConn") or units(recipe.get("wires")) < 3:
        return False
    pins = _list(recipe.get("pins"))
    missing = any(i >= len(pins) or not pins[i] for i in range(len(_dicts(recipe.get("wires")))))
    return missing and not card.warned(op, "распиновк")


@op_detector("redblack-no-sign", "7", "F-F2", "a3 F1", basis=PHRASE)
def _redblack_no_sign(_card, _recipe, op):
    """A soldered red + black pair whose steps never say which colour is «+». Replaces the pole labels of F-F2.
    0 по этой проверке не доказывает исправление — читать карту."""
    wires = _dicts(fields(op).get("wires"))
    if kind(op) != "solderConn" or code(op) in LUG_OR_SPLICE or units(wires) != 2:
        return False
    names = " ".join(_str(w.get("name")).casefold() for w in wires)
    if "красн" not in names or not re.search(r"ч[её]рн", names):
        return False
    return not any("красн" in _str(s.get("text")).casefold() and re.search(r"\+(?!\s*\d)", _str(s.get("text")))
                   for s in steps(op))


@detector("contact-names-lost", "8", "c15")
def _contact_names_lost(card: Card, _dump: Dump) -> Iterator[Hit]:
    """Card-level hit per wire end: contacts typed as names, none of which reached the operation of that connector."""
    for end in _dicts(_dict(card.config.get("pinout")).get("ends")):
        named = any(token and not re.fullmatch(r"\d+(?:-\d+)?", token)
                    for wire in _dicts(end.get("wires")) for token in re.split(r"[,;\s]+", _str(wire.get("pins"))))
        if not named:
            continue
        side = "A" if _str(end.get("end")).startswith(("А", "A")) else "B"
        shown = any(has_pins(w) for o in card.operations
                    if kind(o) in ("insTerm", "solderConn") and o.get("connector_article") == end.get("conn")
                    and _str(o.get("side")) == side for w in _dicts(fields(o).get("wires")))
        if not shown:
            yield 0, _str(end.get("end"))


@op_detector("forbidden-step", "9", "F-C", "a2 7", basis=PHRASE)
def _forbidden_step(_card, _recipe, op):
    return re.search(r"операцию не выполнять|до утверждения режима не паять", full_text(op))


@op_detector("tool-not-in-shop", "9", "F-C2", basis=PHRASE)
def _tool_absent(_card, _recipe, op):
    return any("в цеху нет" in _str(t.get("name")) for t in tooling(op))


@op_detector("special-op-not-set", "9", "F-C3", basis=PHRASE)
def _special_not_set(_card, _recipe, op):
    return re.search("FAKRA|HFM", code(op)) and "не задано" in full_text(op)


@op_detector("fixed-150-beside-range", "10", "F-Q", "a2 8", basis=PHRASE)
def _fixed_150(_card, _recipe, op):
    return code(op).startswith("HEAT_FAKRA") and re.search(r"150\s*°C", full_text(op))


@detector("bulkhead-tube-never-cut", "10", "a2 8 (cut)")
def _bulkhead_not_cut(card: Card, _dump: Dump) -> Iterator[Hit]:
    cut = {_str(c.get("art")) for o in card.operations if kind(o) in ("cutTut", "coaxCutTut")
           for c in _dicts(o.get("components"))}
    for op in card.operations:
        tubes = {_str(m.get("article")) for m in _dicts(fields(op).get("shrinkMaterials"))}
        if code(op).startswith("HEAT_FAKRA_BH") and tubes and not tubes & cut:
            yield pos(op), ""


@op_detector("double-joint-one-wire", "11", "a2 4d")
def _double_one_wire(_card, recipe, op):
    """Two wires in one lug while the card's conductor size is still a single wire's («1,5» in the wire name and in the
    section). A section resolved by the sum no longer matches the name."""
    if not (_dict(recipe.get("ep")).get("double") and code(op).startswith("PRS_H")):
        return False
    for end in crimp_ends(op):
        section, wire = _str(end.get("section")), _str(end.get("wire"))
        if re.search(r"\d×|\s\+\s|\sвместе$", section):  # «2×20 AWG», «22 AWG + 20 AWG»: the wires of the contact together
            continue
        mm2 = re.match(r"\s*([\d.,]+)\s*мм", section)
        awg = re.search(r"(\d+)\s*AWG", section)
        if mm2 and re.search(rf"(?<![\d,.]){re.escape(mm2.group(1))}(?![\d,.])", wire):
            return True
        if awg and re.search(rf"(?<!\d){awg.group(1)}\s*AWG", wire):
            return True
    return False


@op_detector("norm-missing", "12", "a3 warnings", basis=PHRASE)
def _norm_missing(card, _recipe, op):
    return card.warned(op, "нет нормы терминала")


@op_detector("norm-missing-comma", "12", "a2 4", basis=PHRASE)
def _norm_missing_comma(card, recipe, op):
    return card.warned(op, "нет нормы терминала") and re.search(r"\d,\d", _str(_dict(recipe.get("ep")).get("termArt")))


@op_detector("unknown-size-silent", "13", "a2 5")
def _unknown_size(card, _recipe, op):
    return any(not e.get("section") for e in crimp_ends(op)) and not card.warned(op, "терминал", "провод")


@op_detector("crimp-b-text-about-a", "14", "F-D", "c01", basis=PHRASE)
def _crimp_b_text_a(_card, _recipe, op):
    ends = [side for e in crimp_ends(op) for side in _list(e.get("ends"))]
    return "1crimp" in code(op) and ends == ["B"] and "узел опрессовки стороны А" in step_text(op)


@op_detector("unworked-end-asked", "14", "a2 18", basis=PHRASE)
def _unworked_end(_card, recipe, op):
    strip = _dict(recipe.get("strip"))
    return (code(op) in ("CUT_WIRE+1strip", "CUT_WIRE+1crimp") and not (strip.get("a") and strip.get("b"))
            and re.search(r"стороны [АВ] — нет в карте", full_text(op)))


@op_detector("unworked-end-asked-crimp", "14", "F-D2", basis=PHRASE)
def _unworked_end_crimp(_card, _recipe, op):
    strip = _dict(fields(op).get("strip"))
    return "1crimp" in code(op) and not (strip.get("a") and strip.get("b")) and "стороны В — нет в карте" in step_text(op)


# БД.ТЕР kinds S / M / A, also typed with the Cyrillic letters «С», «М», «А».
_LATIN_KIND = str.maketrans("АМС", "AMS")


def _applicator(op: dict[str, Any]) -> str:
    return _str(fields(op).get("applicator")).translate(_LATIN_KIND)


@op_detector("applicator-kinds-mixed", "15", "F-H", "c12")
def _applicator_mixed(_card, _recipe, op):
    kinds = {part.strip()[0] for part in _applicator(op).split("/") if re.fullmatch(r"[AMS]\d+", part.strip())}
    return code(op) == "PRS_TERMINAL_auto" and len(kinds) > 1


@op_detector("automat-without-s", "15", "c12 last")
def _automat_no_s(_card, _recipe, op):
    return code(op) == "PRS_TERMINAL_auto" and "S" not in re.findall(r"\b([SMA])\d+", _applicator(op))


@op_detector("applicator-no-data", "15", "F-G3", "F13", basis=PHRASE)
def _applicator_no_data(_card, _recipe, op):
    return any("НЕТ ДАННЫХ" in _str(t.get("program")) for t in tooling(op))


def _wire_pieces(op: dict[str, Any]) -> set[tuple[str, float | None]]:
    return {(_str(w.get("art")), number(w.get("length"))) for w in _dicts(fields(op).get("wires"))}


@detector("stripped-end-on-automat", "16", "F-T", "F5", "a2 stale")
def _stripped_on_automat(card: Card, _dump: Dump) -> Iterator[Hit]:
    """The union of F-T (the end was bared by a wire cut without a crimp there, or by its own strip operation) and F5
    (STRIP_WIRE right before the machine that strips by itself). The coax card strips the jacket, not the wire. Unlike
    the auditor, the cut counts only when it cut one of the wires this operation crimps (article and length)."""
    ops = card.operations
    for index, op in enumerate(ops):
        if code(op) != "PRS_TERMINAL_auto":
            continue
        side, earlier = _str(op.get("side")), ops[:index]
        suffix = _str(op.get("opKey"))[-1:]
        stripped = any(kind(p) == "stripCable" and _str(p.get("opKey")) == f"stripCores{side}{suffix}" for p in earlier)
        crimped = _wire_pieces(op)
        cut = any(kind(p).startswith("cutWire") and not code(p).startswith("CUT_COAX")
                  and _dict(fields(p).get("strip")).get(side.lower()) and crimped & _wire_pieces(p)
                  and not any(side in _list(e.get("ends")) for e in crimp_ends(p)) for p in earlier)
        just_before = index > 0 and code(ops[index - 1]) == "STRIP_WIRE"
        if stripped or cut or just_before:
            yield pos(op), ""


def _range(value: Any) -> tuple[float, float] | None:
    found = [float(x.replace(",", ".")) for x in re.findall(r"\d+(?:[.,]\d+)?", _str(value))]
    return (min(found), max(found)) if found else None


@detector("typed-strip-over-base", "17", "c30", "s11")
def _typed_strip(card: Card, _dump: Dump) -> Iterator[Hit]:
    """Cut-and-crimp: no end of the machine's strip lengths lies within БД.ТЕР's value for that section."""
    for op in card.operations:
        if not code(op).startswith("CUT_WIRE"):
            continue
        set_up = _dict(fields(op).get("strip"))
        values = [_range(set_up.get(key)) for key in ("lenA", "lenB")]
        values = [v for v in values if v]
        for index, row in enumerate(_dicts(fields(op).get("crimpBySection"))):
            base = _range(row.get("strip"))
            if base and not any(base[0] - 1e-9 <= v[0] and v[1] <= base[1] + 1e-9 for v in values):
                yield pos(op), str(index)


@op_detector("mark-tube-on-joint", "18", "F-E", basis=PHRASE)
def _mark_on_joint(_card, _recipe, op):
    return (kind(op) == "heatTut" and _str(op.get("connector")).startswith("маркировка")
            and "на зону соединения" in step_text(op))


@op_detector("mark-or-jacket-tube-on-joint", "18", "a3 F11", "c29 F11", basis=PHRASE)
def _mark_or_jacket_on_joint(_card, _recipe, op):
    return (code(op).startswith("HEAT_TYT") and "зону соединения" in step_text(op)
            and re.search("маркировка|разделк", _str(op.get("connector")), re.I))


def _tested(card: Card) -> bool:
    return any(ELECTRICAL_TEST.search(f"{_str(s.get('text'))}{_str(s.get('tolerance'))}")
               for o in card.operations for s in steps(o))


@detector("no-electrical-test", "19", "c27", basis=PHRASE)
def _no_test(card: Card, _dump: Dump) -> Iterator[Hit]:
    """Card-level. Coax included (c27 printed the wire cards only; the plan counts both).
    0 по этой проверке не доказывает исправление — читать карту."""
    if not _tested(card):
        yield 0, ""


@detector("identical-wires-no-ringout", "19", "s16 identical", basis=PHRASE)
def _identical_wires(card: Card, _dump: Dump) -> Iterator[Hit]:
    """Card-level: two or more equal wires with two or more contacts in the inserts of both sides, no test.
    0 по этой проверке не доказывает исправление — читать карту."""
    sides = {_str(o.get("side")) for o in card.operations if kind(o) == "insTerm"
             and any((number(w.get("qty")) or 0) >= 2 and len(_list(w.get("pins"))) >= 2
                     for w in _dicts(fields(o).get("wires")))}
    if len(sides) >= 2 and not _tested(card):
        yield 0, ""


@detector("same-name-wires-no-test", "19", "c27 wide", basis=PHRASE)
def _same_name_wires(card: Card, _dump: Dump) -> Iterator[Hit]:
    """Card-level: the wider test — equal wire names in one insert, two connectors, no test.
    0 по этой проверке не доказывает исправление — читать карту."""
    if card.config.get("coax") or _tested(card):
        return
    repeated = False
    for op in card.operations:
        if kind(op) != "insTerm":
            continue
        names = Counter()
        for wire in _dicts(fields(op).get("wires")):
            names[wire.get("name")] += int(number(wire.get("qty")) or 1)
        repeated = repeated or (sum(names.values()) > 1 and max(names.values()) > 1)
    ends = {(o.get("side"), o.get("connector_article")) for o in card.operations
            if kind(o) in ("insTerm", "solderConn")}
    if repeated and len(ends) > 1:
        yield 0, ""


@detector("pf-order", "20", "a2 12", "s15 ПФ waits")
def _pf_order(card: Card, _dump: Dump) -> Iterator[Hit]:
    """Card-level: a ПФ takes the result of a ПФ whose operations end after its own begin."""
    route = _dict(card.document.get("route"))
    ops_of = {b.get("key"): _list(b.get("ops")) for b in _dicts(route.get("blocks"))}
    if any(ops_of.get(e.get("from")) and ops_of.get(e.get("to")) and max(ops_of[e["from"]]) > min(ops_of[e["to"]])
           for e in _dicts(route.get("edges"))):
        yield 0, ""


@op_detector("pin-crimp-shield-card", "21", "F-X")
def _pin_on_shield(_card, _recipe, op):
    return kind(op) == "coaxPinCrimp" and code(op) == "PRS_SLEEVE_coax"


@op_detector("screwed-cap-plug-card", "22", "c29 F6")
def _screwed_cap(_card, _recipe, op):
    return kind(op) == "coaxCapScrew" and code(op) == "INS_CAP"


@detector("seal-before-solder", "23", "a2 6a")
def _seal_before_solder(card: Card, _dump: Dump) -> Iterator[Hit]:
    for index, (_recipe, op) in enumerate(card.pairs):
        if kind(op) == "seal" and any(b.get("type") == "solderConn" for b, _q in card.pairs[index + 1:]):
            yield pos(op), ""


@op_detector("sealant-not-in-kit", "23", "a2 6b")
def _sealant_missing(_card, _recipe, op):
    return kind(op) == "seal" and not op.get("components")


def _vswr(card: Card) -> Any:
    coax = card.config.get("coax")
    return coax.get("vswrControl", "undecided") if isinstance(coax, dict) else "not coax"


@detector("vswr-undecided", "24", "a2 10a", "s10")
def _vswr_undecided(card: Card, _dump: Dump) -> Iterator[Hit]:
    if _vswr(card) in ("undecided", None):
        yield 0, ""


@detector("vswr-off-no-reason", "24", "a2 10b")
def _vswr_no_reason(card: Card, _dump: Dump) -> Iterator[Hit]:
    control = _vswr(card)
    if isinstance(control, dict) and control.get("mode") == "none" and not control.get("reason"):
        yield 0, ""


@op_detector("no-wires", "25", "c29 F4", "c09 results", basis=PHRASE)
def _no_wires(card, _recipe, op):
    return card.warned(op, "не заданы провода")


@detector("bought-wire-never-issued", "25", "a2 23")
def _wire_never_issued(card: Card, _dump: Dump) -> Iterator[Hit]:
    issued = {c.get(key) for o in card.operations for c in _dicts(o.get("components")) for key in ("art", "name")}
    if any(w.get("art") not in issued and w.get("name") not in issued for w in _dicts(card.config.get("wires"))):
        yield 0, ""


@detector("name-gauge-differs", "26", "c14")
def _name_gauge(card: Card, _dump: Dump) -> Iterator[Hit]:
    named = re.search(r"(\d+)\s*AWG", card.product_name)
    if not named:
        return
    wires = [_str(w.get("name")) for w in _dicts(card.config.get("wires"))]
    if isinstance(card.config.get("coax"), dict):
        wires.append(_str(card.config["coax"].get("cableArt")))
    found: set[int] = set()
    for wire in wires:
        awg = re.search(r"(\d+)\s*AWG", wire)
        if awg:
            found.add(int(awg.group(1)))
        else:
            found.update(value for prefix, value in SECTION_AWG.items() if wire.startswith(prefix))
    if found and found != {int(named.group(1))}:
        yield 0, ""


# ══ The fitter stops, asks or gets contradictory orders (27–44) ══

@op_detector("strip-step-gap", "27", "F-A", "c17", basis=PHRASE)
def _strip_gap(_card, _recipe, op):
    """Every strip operation that says «нет в карте», cores and USB jacket alike (the two below are its parts)."""
    return kind(op) == "stripCable" and "нет в карте" in step_text(op)


@op_detector("core-strip-dropped", "27", "a2 13a", basis=PHRASE)
def _core_strip_dropped(_card, _recipe, op):
    text = full_text(op)
    return (code(op) == "STRIP_WIRE" and "нет в карте" in text) or (
        code(op).startswith("STRIP_U/UTP") and "(нет в карте)" in text)


@op_detector("usb-jacket-again", "27", "a2 13b", basis=PHRASE)
def _usb_jacket(_card, _recipe, op):
    return code(op).startswith("STRIP_CABLE_usb") and "на длину (нет в карте)" in full_text(op)


@op_detector("label-number-lost", "27", "c18", basis=PHRASE)
def _label_number_lost(_card, recipe, op):
    """The generator's title has a length the strip step calls absent. Strip operations only (c18 also listed one tube
    row whose absent value is a colour)."""
    return (kind(op) == "stripCable" and re.search(r"\d+(?:[.,]\d+)?\s*мм", _str(recipe.get("label")))
            and re.search(r"\(нет в карте\)|— нет в карте", step_text(op)))


@op_detector("contact-no-strip-silent", "28", "a2 14")
def _no_strip_silent(card, _recipe, op):
    return any(e.get("section") and e.get("art") and not e.get("strip") and (e.get("crimpHeight") or e.get("pullForce"))
               for e in crimp_ends(op)) and not card.warned(op, "зачистк")


@op_detector("norm-gap-silent", "28", "F-G")
def _norm_gap_silent(card, _recipe, op):
    return (any(not _str(e.get("strip")).strip() or not _str(e.get("applicator")).strip() for e in crimp_ends(op))
            and not card.warned(op, "нормы терминала", "зачистк", "аппликатор"))


def _requirements(op: dict[str, Any]) -> list[dict[str, Any]]:
    return _dicts(fields(op).get("shrinkRequirements"))


@op_detector("shrink-temp-not-in-step", "29", "F-I2", "c29 F20")
def _temp_not_in_step(_card, _recipe, op):
    """F-I2 (no number in any step or tolerance) is the wider of the two: it counts today what c29 F20 counts plus the
    fixed-150 cards."""
    return (kind(op) in ("heatTut", "coaxHeat") and any(r.get("status") == "resolved" for r in _requirements(op))
            and not re.search(r"\d+\s*…\s*\d+\s*°C|\d+ °C", full_text(op)))


@op_detector("shrink-unresolved", "29", "F-I", "c04", "c29 F19")
def _shrink_unresolved(_card, _recipe, op):
    return any(r.get("status") != "resolved" for r in _requirements(op))


def _tubes_with_glue(op: dict[str, Any]) -> list[bool]:
    """Per tube the card shrinks here: is it an adhesive one."""
    return [bool(re.search("ттк|клеев", _str(m.get("article")), re.I))
            for m in _dicts(fields(op).get("shrinkMaterials"))]


@op_detector("glue-card-plain-tube", "30", "a2 15", "c04")
def _glue_card(_card, _recipe, op):
    glue = _tubes_with_glue(op)
    return code(op) == "HEAT_TTK_short" and glue and not any(glue)


@op_detector("plain-card-glue-tube", "30", "c04 opposite")
def _plain_card(_card, _recipe, op):
    return kind(op) in ("heatTut", "coaxHeat") and code(op).startswith("HEAT_TYT") and any(_tubes_with_glue(op))


JOINTS = ("insTerm", "solderConn", "splice", "coaxPin", "coaxPinCrimp", "insHousing")
COAX_CONTACTS = ("coaxPin", "coaxPinCrimp")


@detector("before-solder-after-joint", "31", "c06", "F-K", "a2 16a", basis=PHRASE)
def _before_solder(card: Card, _dump: Dump) -> Iterator[Hit]:
    """c06 — the widest: «до пайки и монтажа разъёма» while a joint of the same ПФ is done, or the input already names a
    soldered or inserted state; and, from a2 16a, the coax tube put on after both centre contacts (whatever their ПФ)."""
    blocks = [set(_list(b.get("ops"))) for b in _dicts(_dict(card.document.get("route")).get("blocks"))]
    for index, op in enumerate(card.operations):
        if code(op) != "INS_TUT" or "до пайки и монтажа разъёма" not in step_text(op):
            continue
        block = next((b for b in blocks if pos(op) in b), set())
        done = any(kind(p) in JOINTS and pos(p) in block for p in card.operations[:index])
        state = re.search(r"припаян|спаян|вставлены в разъём|установлены в разъём|Сторона А собрана|Ветвь",
                          " ".join(names_of(op.get("semis"))))
        late = kind(op) == "coaxInsTut" and sum(kind(p) in COAX_CONTACTS for p in card.operations[:index]) >= 2
        if done or state or late:
            yield pos(op), ""


@detector("splice-card-does-tube-work", "31", "F-K2", "a2 16b", "c05", basis=PHRASE)
def _splice_tube_work(card: Card, _dump: Dump) -> Iterator[Hit]:
    for index, op in enumerate(card.operations):
        if (code(op) == "SDR_W_W" and kind(op) == "splice" and "усадить термовоздушной" in step_text(op)
                and any(kind(p) == "heatTut" for p in card.operations[index + 1:])):
            yield pos(op), ""


@op_detector("batch-qty-in-tube-step", "31", "c29 F17", basis=PHRASE)
def _batch_qty(card, _recipe, op):
    found = [int(x) for x in re.findall(r"[—–-] (\d+) шт(?!\. на изделие)", step_text(op))]
    return code(op) == "INS_TUT" and card.batch > 1 and any(x >= card.batch for x in found)


@op_detector("screen-steps-unscreened", "32", "c28", "F-W", basis=PHRASE)
def _screen_unscreened(card, _recipe, op):
    """c28, the wider of the two (F-W sees the splice card only). Coax cards are left alone."""
    if card.config.get("coax"):
        return False
    wires = [_str(w.get("name")) for w in _dicts(fields(op).get("wires"))] or \
        [_str(w.get("name")) for w in _dicts(card.config.get("wires"))]
    return (bool(wires) and all(UNSCREENED.match(w) for w in wires)
            and any(re.search("экран|дренажн", _str(s.get("text")), re.I) for s in steps(op)))


@detector("precut-braid-cut-again", "33", "F-L", "a2 20", "c24", basis=PHRASE)
def _braid_cut_again(card: Card, _dump: Dump) -> Iterator[Hit]:
    precut = any(code(o) == "CUT_NEYLON" for o in card.operations)
    for recipe, op in card.pairs:
        if code(op) == "INS_BRAID" and (precut or recipe.get("wrapCut")) and "Отрезать оплётку" in step_text(op):
            yield pos(op), ""


@op_detector("glass-sleeve-melted", "33", "a3 F18", basis=PHRASE)
def _glass_melted(_card, recipe, op):
    material = f"{_str(recipe.get('wrapArt'))} {_str(recipe.get('wrapName'))}"
    return (code(op) == "INS_BRAID" and re.search("ТСП|стекл", material, re.I) and "Оплавить торцы" in step_text(op))


@detector("braid-terminals-check-early", "33", "c24 terminals", basis=PHRASE)
def _braid_check_early(card: Card, _dump: Dump) -> Iterator[Hit]:
    for index, op in enumerate(card.operations):
        if (code(op) == "INS_BRAID" and "терминалы смонтированы" in step_text(op)
                and not any(code(p).startswith("INS_terminal") for p in card.operations[:index])):
            yield pos(op), ""


@op_detector("cable-on-coax-card", "34", "F-B", "a2 17", "c29 F15")
def _cable_coax_card(_card, _recipe, op):
    return kind(op).startswith("cutWire") and code(op).startswith("CUT_COAX")


@op_detector("crimp-height-known-maker", "35", "F-O", "c29 F14", basis=PHRASE)
def _height_maker(_card, _recipe, op):
    return has_digit(fields(op).get("crimpHeight")) and re.search(
        r"(?:Настроить|Выставить) высоту обжима[^.]*документации изготовителя", step_text(op))


@op_detector("applicator-known-maker", "35", "c29 F14", basis=PHRASE)
def _applicator_maker(_card, _recipe, op):
    known = [_str(fields(op).get("applicator"))] + [_str(r.get("applicator")) for r in _dicts(fields(op).get("crimpBySection"))]
    return (code(op) in CRIMP_CARDS and any(has_digit(v) and "возможно" not in v for v in known)
            and any(re.search("аппликатор", _str(s.get("text")), re.I) and MAKER_DOCS.search(_str(s.get("text")))
                    for s in steps(op)))


@op_detector("strip-known-maker", "35", "c29 F14", basis=PHRASE)
def _strip_maker(_card, _recipe, op):
    return (code(op) in CRIMP_CARDS
            and any(has_digit(r.get("strip")) for r in _dicts(fields(op).get("crimpBySection")))
            and any(re.search("зачистк", _str(s.get("text")), re.I) and MAKER_DOCS.search(_str(s.get("text")))
                    for s in steps(op)))


@op_detector("insulation-height-demanded", "35", "c29 F14", basis=PHRASE)
def _insulation_height(_card, _recipe, op):
    return code(op) in CRIMP_CARDS and any(
        re.search("высоту обжима жилы и изоляции", _str(s.get("text")), re.I) for s in steps(op))


@op_detector("bare-newton", "35", "F-G2", "a2 24 Н", "c29 F14")
def _bare_newton(_card, _recipe, op):
    return any(re.fullmatch(r"\s*[НH]\s*", _str(s.get("tolerance"))) for s in steps(op))


@op_detector("coax-size-to-drawing", "36", "a2 9a")
def _coax_to_drawing(_card, _recipe, op):
    if kind(op) not in ("coaxCut", "coaxStrip"):
        return False
    for side in ("coax", "coaxB"):
        sizes = fields(op).get(side)
        if (isinstance(sizes, dict) and any(sizes.get(x) for x in ("l1", "l2", "l3"))
                and not all(sizes.get(x) for x in ("l1", "l2", "l3")) and "stripProgram" not in sizes):
            return True
    return False


@op_detector("coax-check-no-numbers", "36", "F-P", basis=PHRASE)
def _coax_no_numbers(_card, _recipe, op):
    return (kind(op) == "coaxCut" and _dict(fields(op).get("coax")).get("l1")
            and "Проверить длины ступеней" in step_text(op)
            and not re.search(r"L1 \d|диэлектрик \d", tolerance_text(op)))


@op_detector("coax-check-no-tolerance", "36", "a2 9b", basis=PHRASE)
def _coax_no_tolerance(_card, _recipe, op):
    return kind(op) in ("coaxCut", "coaxStrip") and any(
        s.get("kind") == "Контроль" and re.search("L1, L2, L3|ступен", _str(s.get("text")))
        and "±" not in _str(s.get("tolerance")) for s in steps(op))


@op_detector("contact-depth-see-base", "36", "F-N", basis=PHRASE)
def _depth_fallback(_card, _recipe, op):
    return "значение — в БД.КОАКС" in tolerance_text(op)


@op_detector("blank-quantity", "37", "a2 22a", "c31 no quantity", "c09")
def _blank_quantity(_card, _recipe, op):
    rows = _dicts(op.get("semis")) + _dicts(op.get("result"))
    return any(r.get("name") and _str(r.get("norm")).strip() in ("", "0") for r in rows)


@op_detector("output-by-cores", "37", "a2 22b")
def _output_by_cores(card, _recipe, op):
    return code(op) == "STRIP_WIRE" and any((number(r.get("norm")) or 0) > card.batch for r in _dicts(op.get("result")))


@op_detector("strip-output-not-batch", "37", "c11 STRIP")
def _strip_output(card, _recipe, op):
    return code(op).startswith("STRIP_") and kind(op) not in ("coaxCut",) and card.batch and any(
        number(r.get("norm")) is not None and number(r.get("norm")) != card.batch for r in _dicts(op.get("result")))


@op_detector("input-by-cores", "37", "a2 22c", "F-M")
def _input_by_cores(card, _recipe, op):
    wires = _dicts(card.config.get("wires"))
    jacketed = [_str(w.get("art")) + " " for w in wires if (number(w.get("cores")) or 1) > 1]
    whole = sum(number(w.get("qty")) or 1 for w in wires)
    return any(any(_str(r.get("name")).startswith(a) for a in jacketed) and " шт" in _str(r.get("name"))
               and (number(r.get("norm")) or 0) > card.batch * whole for r in _dicts(op.get("semis")))


def _time_by_cores(card: Card, recipe: dict[str, Any], op: dict[str, Any]) -> bool:
    total = sum(number(t.get("norm")) or 0 for t in _dicts(op.get("time")))
    single = number(recipe.get("tOp")) or 0
    return bool(card.batch and single and total * 60 / card.batch > 1.5 * single)


@op_detector("rj45-time-by-cores", "37", "a2 24 RJ45")
def _rj45_time(card, recipe, op):
    return code(op).startswith("INS_RJ") and _time_by_cores(card, recipe, op)


@op_detector("usb-time-by-cores", "37", "a3 F16 time")
def _usb_time(card, recipe, op):
    return code(op).startswith(("SDR_USB", "STRIP_CABLE_usb")) and _time_by_cores(card, recipe, op)


@op_detector("tin-no-length", "38", "F-R")
def _tin_empty(_card, _recipe, op):
    return kind(op) == "tin" and not fields(op)


@op_detector("splice-no-wires", "39", "a2 21")
def _splice_no_wires(_card, _recipe, op):
    return kind(op) == "splice" and not fields(op).get("spliceSets")


@op_detector("mark-tube-no-place", "40", "c29 F12")
def _mark_no_place(_card, _recipe, op):
    return code(op) == "INS_TUT" and "маркировка" in _str(op.get("connector")).lower() and not fields(op).get("markPlaces")


@op_detector("housing-parts-tube-card", "41", "a2 19")
def _housing_on_tube_card(_card, recipe, op):
    return _str(recipe.get("opKey")).startswith("onHousing") and code(op) == "INS_TUT"


@detector("handover-name-unknown", "42", "c31", "c09")
def _name_unknown(card: Card, _dump: Dump) -> Iterator[Hit]:
    """Hit per input row whose name no earlier result gave (rows from the kit have a `source`)."""
    given: set[str] = set()
    for op in card.operations:
        for index, row in enumerate(_dicts(op.get("semis"))):
            name = _str(row.get("name")).strip()
            if name and name not in given and not row.get("source"):
                yield pos(op), str(index)
        given.update(names_of(op.get("result")))


@detector("stale-input", "42", "c29 F21")
def _stale_input(card: Card, _dump: Dump) -> Iterator[Hit]:
    """The next operation takes the item the previous one took, not the one it handed on."""
    for first, second in zip(card.operations, card.operations[1:]):
        shared = (set(names_of(first.get("semis"))) & set(names_of(second.get("semis")))) - {""}
        results = set(names_of(first.get("result")))
        for index, name in enumerate(sorted(shared)):
            if name not in results:
                yield pos(second), str(index)


@op_detector("put-on-tube-not-in-inputs", "42", "s16 put-on")
def _put_on_no_tube(_card, _recipe, op):
    if code(op) != "INS_TUT" or kind(op) not in ("insTut", "coaxInsTut"):
        return False
    taken = json.dumps(names_of(op.get("semis")) + [_str(c.get("art")) for c in _dicts(op.get("components"))],
                       ensure_ascii=False)
    return not re.search(r"(?:ТУТ|ТТК|Трубка|Маркировка|маркировоч)[^\"]*(?:мм|шт|\d/\d)", taken)


@detector("scheme-nodes-merged", "42", "c25")
def _nodes_merged(card: Card, _dump: Dump) -> Iterator[Hit]:
    """Card-level: two connector operations of one side and article share one node of the harness scheme."""
    if not _dict(card.document.get("topology")).get("nodes"):
        return
    ops = card.operations
    real: Counter[tuple[Any, Any]] = Counter()
    for op in ops:
        alone = kind(op) == "prsTerm" and op.get("connector_article") and not any(
            kind(x) in ("insTerm", "solderConn") and x.get("connector_article") == op.get("connector_article")
            and x.get("side") == op.get("side") for x in ops)
        if kind(op) in ("insTerm", "solderConn") or alone:
            real[(op.get("side"), op.get("connector_article"))] += 1
    if any(n > 1 for n in real.values()):
        yield 0, ""


@op_detector("per-one-wire-name", "42", "c31 на 1 провод", basis=PHRASE)
def _per_one_wire(_card, _recipe, op):
    return any("на 1 провод" in name for name in names_of(op.get("result")))


@detector("splice-title-without-splice", "42", "c31 сростки", basis=PHRASE)
def _splice_title(card: Card, _dump: Dump) -> Iterator[Hit]:
    blocks = _dicts(_dict(card.document.get("route")).get("blocks"))
    titled = any(_str(b.get("name") or b.get("title")) == "Провода со сростками" for b in blocks)
    if titled and not any(kind(o) == "splice" for o in card.operations):
        yield 0, ""


@op_detector("colour-mark-place-self", "43", "F-S", basis=PHRASE)
def _colour_place(_card, _recipe, op):
    return code(op) == "MARK_CONN_PAINT" and "из ЭТК" in full_text(op)


@op_detector("colour-mark-no-article", "43", "F-S2")
def _colour_article(_card, _recipe, op):
    return code(op) == "MARK_CONN_PAINT" and not _str(_dict(fields(op).get("connColor")).get("art")).strip()


@op_detector("no-time-norm", "44", "F-J")
def _no_time(_card, _recipe, op):
    return not _str(_dict(op.get("times")).get("operation_seconds")).strip()


# ══ Small items of the plan, by lane ══

@op_detector("step-ref-not-a-check", "C·B3", "a2 24 step refers", basis=PHRASE)
def _step_ref(_card, _recipe, op):
    found = re.search(r"положительного результата перехода (\d+)", full_text(op))
    return found and next((s.get("kind") for s in steps(op) if _str(s.get("number")) == found.group(1)), "") != "Контроль"


@op_detector("provenance-on-sheet", "C·B3", "s16 provenance", basis=PHRASE)
def _provenance(_card, _recipe, op):
    return any("принято технологом по умолчанию" in _str(s.get("tolerance")) for s in steps(op))


@detector("tool-two-inventory-numbers", "C·B3", "a1 F23 micrometer")
def _tool_numbers(card: Card, dump: Dump) -> Iterator[Hit]:
    """An operation whose tool has another inventory number than the same tool has in most of the dump."""
    for op in card.operations:
        if any(t.get("section") == "Инструмент" and _str(t.get("name")) in dump.tool_numbers
               and _str(t.get("inventory_number")) not in ("", dump.tool_numbers[_str(t.get("name"))])
               for t in tooling(op)):
            yield pos(op), ""


@op_detector("quantity-n-left", "C·B3", "c29 F14 N", basis=PHRASE)
def _quantity_n(_card, _recipe, op):
    return re.search(r"количеств[оа] N\b", full_text(op))


@op_detector("coax-tube-cut-no-tolerance", "C·B3", "c29 F25")
def _tube_no_tolerance(_card, _recipe, op):
    return (kind(op) == "coaxCutTut" and code(op).startswith("CUT_TUT")
            and not any("±" in f"{_str(s.get('text'))}{_str(s.get('tolerance'))}" for s in steps(op)))


@op_detector("two-marking-machines", "C·B3", "a3 F25 markers", basis=PHRASE)
def _two_markers(_card, _recipe, op):
    names = [_str(t.get("name")) for t in tooling(op)]
    return (code(op) == "INS_MARK_AUTO" and any(n.startswith("Маркиратор") for n in names)
            and any("для печати" in n for n in names))


@detector("kit-row-unused", "C·B3", "c20")
def _kit_unused(card: Card, _dump: Dump) -> Iterator[Hit]:
    """Card-level: a composition row no operation takes. Rows whose article is only the row type (a placeholder) and rows
    named in a step text are not counted."""
    def flat(value: Any) -> str:
        return re.sub(r"[\s,«»\"'.]", "", _str(value).lower().replace("х", "x"))

    kit = _dicts(_dict(card.config.get("gen_state")).get("kit"))
    if not kit:
        return
    issued = flat(json.dumps([o.get("components") for o in card.operations], ensure_ascii=False))
    written = flat(json.dumps([[o.get("fields"), _dict(o.get("card")).get("steps")] for o in card.operations],
                              ensure_ascii=False))
    for row in kit:
        row_type, _, article = _str(row.get("key")).partition("|")
        wanted = flat(article)
        if wanted and wanted != flat(row_type) and wanted not in issued and wanted not in written:
            yield 0, _str(row.get("key"))


@op_detector("ties-named-tape", "C·B3", "a2 24 ties", basis=PHRASE)
def _ties(_card, _recipe, op):
    return ("стяжк" in code(op) and not op.get("components")
            and any("Лента намотана" in name for name in names_of(op.get("result"))))


@op_detector("lug-high-voltage-text", "C·T1", "a2 24 SDR_НК", basis=PHRASE)
def _lug_high_voltage(_card, _recipe, op):
    return code(op) == "SDR_НК" and "высоковольтного кабеля" in step_text(op)


@op_detector("vswr-safety-about-dies", "C·T1", "c26", basis=PHRASE)
def _vswr_safety(_card, _recipe, op):
    return code(op) == "CTRL_VSWR_coax" and "матриц" in _str(_dict(op.get("card")).get("safety"))


@detector("sleeve-after-missing-tube", "C·T1", "a1 F23 sleeve", basis=PHRASE)
def _sleeve_no_tube(card: Card, _dump: Dump) -> Iterator[Hit]:
    for index, op in enumerate(card.operations):
        if (code(op) == "INS_SLEEVE_coax" and "вслед за ТУТ" in step_text(op)
                and not any(kind(p) in ("insTut", "coaxInsTut", "cutTut", "coaxCutTut") for p in card.operations[:index])):
            yield pos(op), ""


@op_detector("twist-fix-no-material", "C·T1", "F-V", basis=PHRASE)
def _twist(_card, _recipe, op):
    return code(op) == "TWIST" and "зафиксировать повив" in step_text(op).lower()


@detector("rj45-jacket-40mm", "C·T1", "a2 17 RJ", basis=PHRASE)
def _rj_40(card: Card, _dump: Dump) -> Iterator[Hit]:
    lengths = {number(_dict(fields(o).get("strip")).get(k)) for o in card.operations
               if kind(o).startswith("cutWire") for k in ("lenA", "lenB")}
    for op in card.operations:
        if code(op).startswith("INS_RJ") and re.search(r"\(40\s*мм\)", step_text(op)) and 40.0 not in lengths:
            yield pos(op), ""


@op_detector("usb-a-title-on-micro", "C·T1", "a3 F25 micro-USB", basis=PHRASE)
def _usb_micro(_card, _recipe, op):
    return (code(op).startswith("SDR_USB_A") and re.search("micro", _str(op.get("connector_article")), re.I)
            and "USB-A" in step_text(op))


@op_detector("serial-placeholder-name", "C·G1", "a2 24 {№}")
def _serial_name(_card, _recipe, op):
    shown = [_str(op.get("connector"))] + names_of(op.get("semis")) + names_of(op.get("result"))
    return any(SERIAL_PLACEHOLDER in value for value in shown)


@detector("no-gen-rules", "C·L1", "a3 F5 rules")
def _no_rules(card: Card, _dump: Dump) -> Iterator[Hit]:
    """Card-level: the card was built before the generator's rules were numbered."""
    if not card.config.get("genRules"):
        yield 0, ""


@detector("warning-accepted-dash", "C·L1", "a3 F25 «-»")
def _accepted_dash(card: Card, _dump: Dump) -> Iterator[Hit]:
    for index, accepted in enumerate(_dicts(card.document.get("accepted_warnings"))):
        if _str(accepted.get("reason")).strip() == "-":
            yield 0, str(index)


@op_detector("decimal-point-and-comma", "C·S1", "s16 separators", basis=PHRASE)
def _mixed_separators(_card, _recipe, op):
    text = step_text(op)
    return code(op).startswith("CUT_WIRE") and re.search(r"L \d+\.\d", text) and re.search(r"\d,\d мм", text)


# ══ Counted by the auditors, not findings (reference only) ══

@detector("coax-tube-after-both-contacts", "—", "a2 11")
def _tube_after_contacts(card: Card, _dump: Dump) -> Iterator[Hit]:
    """Settled: the order is deliberate, do not reorder; only the words change."""
    contacts = 0
    for recipe, op in card.pairs:
        if _str(recipe.get("opKey")).startswith("coaxPin"):
            contacts += 1
        if kind(op) in ("coaxInsTut", "coaxInsSleeve") and code(op) != "INS_MARK_LABEL" and contacts >= 2:
            yield pos(op), ""


@op_detector("no-pinout-warned", "—", "a2 3c")
def _no_pinout_warned(card, recipe, op):
    if kind(op) not in ("insTerm", "solderConn") or units(recipe.get("wires")) < 3:
        return False
    pins = _list(recipe.get("pins"))
    missing = any(i >= len(pins) or not pins[i] for i in range(len(_dicts(recipe.get("wires")))))
    return missing and card.warned(op, "распиновк")


@op_detector("cut-tube-in-pieces", "—", "F-U")
def _tube_pieces(_card, _recipe, op):
    return kind(op) in ("cutTut", "coaxCutTut") and any(r.get("unit") == "Шт." for r in _dicts(op.get("components")))


@op_detector("coax-pin-tool-not-given", "—", "F-Y")
def _pin_tool(_card, _recipe, op):
    return code(op) == "PRS_PIN_coax"


# ── Counting, output, baseline ──

def _order(item: Detector) -> tuple[int, str, str]:
    head = item.finding.split("·")[0]
    return (int(head), "", item.id) if head.isdigit() else (100 if head == "C" else 101, item.finding, item.id)


def run(cards: list[Card]) -> dict[str, list[tuple[str, int, str]]]:
    """detector id → sorted distinct hits (card name, operation, sub-key). A card that breaks a detector stops the run:
    a silent skip would report a fix that is not there."""
    dump = dump_facts(cards)
    found: dict[str, set[tuple[str, int, str]]] = {item.id: set() for item in DETECTORS}
    for card in cards:
        for item in DETECTORS:
            try:
                found[item.id].update((card.name, position, sub) for position, sub in item.find(card, dump))
            except Exception as exc:  # noqa: BLE001 — name the card and the class, never the content
                raise NotADump(f"{card.name}: детектор {item.id} не разобрал карточку ({type(exc).__name__})") from exc
    return {key: sorted(value) for key, value in found.items()}


def counts(hits: list[tuple[str, int, str]]) -> dict[str, int]:
    return {"cards": len({name for name, _position, _sub in hits}), "hits": len(hits)}


def selected(only: str | None) -> list[Detector]:
    wanted = {part.strip() for part in (only or "").split(",") if part.strip()}
    chosen = [item for item in DETECTORS
              if not wanted or item.finding in wanted or item.finding.split("·")[0] in wanted]
    return sorted(chosen, key=_order)


def by_id(name: str) -> Detector | None:
    """By id, else by an auditor's alias that names one detector only."""
    exact = [item for item in DETECTORS if item.id == name]
    matches = exact or [item for item in DETECTORS if name in item.aliases]
    return matches[0] if len(matches) == 1 else None


def card_lines(hits: list[tuple[str, int, str]], with_operations: bool) -> list[str]:
    positions: dict[str, set[int]] = {}
    for name, position, _sub in hits:
        positions.setdefault(name, set()).add(position)
    lines = []
    for name in sorted(positions):
        operations = [str(p) for p in sorted(positions[name]) if p]
        lines.append(f"{name} · {', '.join(operations)}" if with_operations and operations else name)
    return lines


def report(cards: list[Card], found: dict[str, list[tuple[str, int, str]]], chosen: list[Detector], *,
           baseline: dict[str, Any] | None = None, with_cards: bool = False) -> list[str]:
    """The printed lines of the chosen detectors."""
    head = f"карточек {len(cards)}, операций {sum(len(c.operations) for c in cards)}"
    title = f"{'№':<5} {'детектор':<31} {'карточки':>8} {'попадания':>9}  {'признак':<7}"
    title += f"  {'было':>11}  {'разница':>11}" if baseline is not None else ""
    lines = [head, title + "  синонимы"]
    for item in chosen:
        now = counts(found[item.id])
        line = f"{item.finding:<5} {item.id:<31} {now['cards']:>8} {now['hits']:>9}  {item.basis:<7}"
        if baseline is not None:
            was = baseline.get(item.id)
            if was is None:
                line += f"  {'—':>11}  {'новый':>11}"
            else:
                delta = (now["cards"] - was["cards"], now["hits"] - was["hits"])
                before = f"{was['cards']} / {was['hits']}"
                after = f"{delta[0]:+d} / {delta[1]:+d}"
                line += f"  {before:>11}  {after:>11}"
        lines.append(f"{line}  {', '.join(item.aliases)}")
        if with_cards:
            lines += [f"      {entry}" for entry in card_lines(found[item.id], True)]
    return lines


def grown_since(found: dict[str, list[tuple[str, int, str]]], baseline: dict[str, Any]) -> list[str]:
    """Ids whose count grew, over every detector but the reference counters «—»."""
    grown = []
    for item in sorted(DETECTORS, key=_order):
        was, now = baseline.get(item.id), counts(found[item.id])
        if item.finding != "—" and was and (now["cards"] > was["cards"] or now["hits"] > was["hits"]):
            grown.append(item.id)
    return grown


def read_baseline(path: Path) -> tuple[int, dict[str, Any]]:
    """The number of cards the baseline was taken on, and its counts."""
    try:
        body = json.loads(path.read_text(encoding="utf-8"))
        return int(body["cards_in_dump"]), {
            key: {"cards": int(value["cards"]), "hits": int(value["hits"])} for key, value in body["detectors"].items()}
    except (OSError, UnicodeError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise NotADump(f"базовый файл не читается ({type(exc).__name__})") from exc


def write_baseline(path: Path, cards: list[Card], found: dict[str, list[tuple[str, int, str]]]) -> None:
    body = {"cards_in_dump": len(cards), "detectors": {key: counts(value) for key, value in found.items()}}
    try:
        with path.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(body, ensure_ascii=False, sort_keys=True, indent=1) + "\n")
    except OSError as exc:
        raise NotADump(f"базовый файл не записан ({type(exc).__name__})") from exc


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Считает находки по содержимому ЭТК в дампе выданных карточек.")
    parser.add_argument("--served", required=True, type=Path, help="дамп etk_letters_probe.py --dump-served")
    parser.add_argument("--only", help="номера находок через запятую (3,14 или C)")
    parser.add_argument("--cards", action="store_true", help="под строкой детектора: проект / КБ · операции")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--list", metavar="ID", help="только «проект / КБ» одного детектора")
    mode.add_argument("--baseline", type=Path, help="JSON счётчиков: нет файла — записать, есть — сравнить")
    args = parser.parse_args(argv)
    try:
        wanted = by_id(args.list) if args.list else None
        if args.list and wanted is None:
            raise NotADump(f"нет детектора «{args.list}» (или синоним общий для нескольких)")
        unknown = [part for part in (args.only or "").split(",") if part.strip() and not selected(part)]
        if unknown:
            raise NotADump(f"нет находки «{', '.join(unknown)}»")
        stored = read_baseline(args.baseline) if args.baseline and args.baseline.exists() else None
        cards = read_dump(args.served)
        if stored and stored[0] != len(cards):
            raise NotADump(f"в дампе карточек {len(cards)}, базовый файл снят на {stored[0]}: сравнивать нельзя")
        baseline = stored[1] if stored else None
        found = run(cards)
        if wanted is not None:
            for line in card_lines(found[wanted.id], args.cards):
                print(line)
            return 0
        print("\n".join(report(cards, found, selected(args.only), baseline=baseline, with_cards=args.cards)))
        if args.baseline and baseline is None:
            write_baseline(args.baseline, cards, found)
            print(f"базовые счётчики записаны: {args.baseline.name}")
    except NotADump as exc:
        print(f"ошибка: {exc}", file=sys.stderr)
        return 2
    grown = grown_since(found, baseline) if baseline is not None else []
    if grown:
        print(f"стало больше: {', '.join(grown)}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
