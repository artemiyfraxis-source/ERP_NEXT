"""How a crimp cell of БД.ТЕР is read for ONE wire (coordinator 23.12.2026, round 5 of #1622): from the first word for several wires in
one contact to the end of the cell — or to a word for one wire — nothing is for it, whatever the layout. Over a grammar of cells:
they and the answer they must give are built here, without a look at the patterns of `technology`. And on every row of the
repository's mirror: what one wire takes there is what it takes on main."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from random import Random
import re

import pytest

from app.modules.references.technology import (
    TerminalRecord, WireSection, normalize_crimp_text, resolve_terminal, wire_section,
)
from tests.references.one_wire_norms import one_wire_norms, read

SIZES = {"0.2": 24, "0.35": 22, "0.5": 20, "0.75": 18, "1": 17, "1.5": 16}
# The coordinator's list, each spelling in a word a technologist would write.
SEVERAL = ["сдвоенный провод", "Сдвоенный", "сдвоенных", "сдв.", "сдв. провод", "двойной обжим", "двойных проводов", "2пр", "2 пр.", "x2", "х2", "×2", "X2", "x 2", "2x", "2х", "2×", "2 x", "2 Х",
           "парный провод", "парных", "пара", "Пара проводов", "двумя проводами", "два провода", "Два провода", "две жилы", "2 жилы", "2 провода", "2-х проводов", "double", "Double wire", "twin", "dual",
           "two wires", "сплайс", "Сплайс", "три провода", "3 x", "cдвоенный провод", "двa провода"]  # the last two — with a Latin letter in them
SINGLE = ["одиночный провод", "Одиночный", "один провод", "1 провод", "single", "Single wire"]
WORDS = ["провод ПВХ", "без уплотнителя", "медный", "UL1007", "FLRY", "по каталогу", "инструмент 2151002-1", "справочно", "TE 114-18081", "лужёный провод"]
LABELS = ["22 AWG", "20 AWG", "24AWG", "18 AWG", "22 AWG", "20 AWG", "24–20 AWG", "28 - 22 AWG", "0,5 мм²", "0,35 мм2", "18 AWG (0,75 мм²)", "22 awg"]
TOGETHER = ["22+22 AWG", "22 + 20 AWG", "0,5+0,5 мм²", "0,5 мм² + 0,35 мм²", "22 AWG+20 AWG", "20+20+22 AWG", "2,5+0,22+0,14 мм²", "AWG 22 + AWG 20", "4+0,5 мм²"]
WIRES = [wire_section(name, SIZES) for name in ("UL1007 24AWG", "UL1007 22AWG", "UL1007 20AWG", "UL1007 18AWG", "НВ4 0,5", "НВ4 0,35")] + [WireSection()]


@dataclass(frozen=True)
class Item:
    """A piece of a cell: an entry with a value, or words alone."""
    text: str
    value: str = ""
    says: str = ""  # "several" / "single" — by a word in it, before the value or after it


class Grammar:
    def __init__(self, seed: int):
        self.random = Random(seed)
        self.values = 0

    def value(self) -> tuple[str, str]:
        """(its text, the number to know it by): no two values of a cell are alike, and none is a size."""
        self.values = self.values % 900 + 1
        number = f"{self.random.randint(1, 9)},{self.values:03d}"
        return number + self.random.choice(["", "", "", " ± 0,05", " - 9,99", " +0,05", " (12 Н)", " мм"]), number

    def entry(self, says: str) -> Item:
        pick = self.random.choice
        shown, number = self.value()
        label, words = pick(LABELS), pick(["", "", "", f"{pick(WORDS)} "])
        if not says:
            after = pick(["", "", "", f" {pick(WORDS)}", f" ({pick(WORDS)})"])
            return Item(f"{words}{label}{after}{pick([':', ' :'])} {shown}", number)
        mark = pick(SEVERAL if says == "several" else SINGLE)
        form = self.random.randrange(10)
        if says == "several" and form == 0:
            return Item(f"{words}{pick(TOGETHER)}: {shown}", number, says)
        if form == 1:
            return Item(f"{label}: {shown} ({mark})", number, says)
        if form == 2 and says == "several":  # after the value, without brackets
            return Item(f"{label}: {shown} {mark}", number, says)
        if form == 3:
            return Item(f"{label} ({mark}): {shown}", number, says)
        if form == 4:
            return Item(f"{mark}: {words}{label}: {shown}", number, says)
        if form == 5 and " " in mark and not mark[0].isalpha():  # torn by a line break: «2⏎провода 22 AWG: …»
            return Item(f"{mark.replace(' ', chr(10), 1)} {label}: {shown}", number, says)
        if form == 6:  # in the brackets of the value, behind a «;»
            return Item(f"{label}: {shown} ({pick(WORDS)}; {mark})", number, says)
        if form == 7 and says == "several":
            return Item(f"{label} {mark}: {shown}", number, says)
        if form == 8 and says == "several":
            return Item(f"{pick(WORDS)} {mark} {words}{label}: {shown}", number, says)
        if form == 9 and says == "several":  # without a space: «2x22 AWG», «22 AWGx2», «0,5 мм²×2»
            return Item((f"{pick(['2x', '2х', '2×', '3x'])}{label}" if self.random.random() < .5 else f"{label}{pick(['x2', 'х2', '×2'])}") + f": {shown}", number, says)
        return Item(f"{mark} {words}{label}: {shown}", number, says)

    def words_alone(self, says: str) -> Item:
        """A heading, a sub-heading, a line of words: with a colon or without, with digits or without."""
        pick = self.random.choice
        words = pick(SEVERAL if says == "several" else SINGLE) if says else pick(WORDS)
        if self.random.random() < .3:
            words += f" ({pick(['UL1007', 'ПВХ', 'TE 114-18081'])})"
        return Item(words + pick([":", "", " :"]), says=says)

    def cell(self) -> list[Item]:
        items = []
        for _ in range(self.random.randint(1, 6)):
            says = self.random.choices(["", "several", "single"], [70, 22, 8])[0]
            roll = self.random.random()
            if roll < .68:
                items.append(self.entry(says))
            elif roll < .92:
                items.append(self.words_alone(says))
            elif says == "several":  # a label on one line, its value on the next
                items.append(Item(f"{self.random.choice(['', 'Сдвоенный провод '])}{self.random.choice(TOGETHER)}", says=says))
                items.append(Item(*self.value()))
            else:
                items.append(Item(*self.value()))
        return items

    def joined(self, items: list[Item], breaks: list[str]) -> str:
        text = ""
        for number, item in enumerate(items):
            text += ("" if not number else self.random.choice(breaks)) + item.text
        return text


def _allowed(items: list[Item]) -> set[str]:
    """The numbers one wire may be given: of the entries before the first word for several wires, or after a word for one."""
    allowed, several = set(), False
    for item in items:
        several = item.says == "several" or (several and item.says != "single")
        if item.value and not several:
            allowed.add(item.value)
    return allowed


def _given(record: TerminalRecord, wire: WireSection) -> set[str]:
    """The numbers of our cells in what the operation of one wire prints."""
    result = resolve_terminal((record,), record.article, (wire,), SIZES)
    shown = [result.crimp_height, result.pull_force, *(text for row in result.by_section for text in (row.crimp_height, row.pull_force))]
    return set(re.findall(r"\b[1-9],\d{3}\b", " ".join(shown)))


def _record(cell: str, place: str) -> TerminalRecord:
    cells = {"height": {"crimp_height": cell}, "force": {"pull_force_min": cell}, "upper force": {"pull_force_min": "55", "pull_force_max": cell}}[place]
    return TerminalRecord(article="T-1", applicator="AP", awg_from="28", awg_to="16", mm2_from="0,08", mm2_to="1,5", **cells)


BREAKS = ["; ", ";", "\n", " \n", "\n\n", "; \n"]


@pytest.mark.parametrize("breaks", [BREAKS, [*BREAKS, " ", "  ", ", "]], ids=["by lines", "glued too"])
def test_one_wire_never_gets_a_value_said_for_several(breaks):
    grammar, served, refused = Grammar(1622), 0, 0
    for turn in range(3000):
        items = grammar.cell()
        cell, allowed = grammar.joined(items, breaks), _allowed(items)
        place = ("height", "height", "force", "upper force")[turn % 4]
        for text in (cell, normalize_crimp_text(cell)):  # as the sheet has it, and as the form of «Терминалы» saves it
            for wire in grammar.random.sample(WIRES, 3):
                given = _given(_record(text, place), wire)
                assert given <= allowed, (text, wire, given - allowed)
                served, refused = served + bool(given), refused + (not given)
    assert served > 5000 and refused > 5000  # neither an empty promise nor a refusal of everything


def _main_reading(cell: str, awg: int) -> str:
    """What origin/main (6e0274bf3) prints for one wire of this AWG: `technology.parse_crimp_profiles` and `crimp_entry` of that commit."""
    profiles = []
    for part in re.split(r"\n|;", cell):
        if match := re.match(r"^\s*(\d+)(?:\s*[–—-]\s*(\d+))?\s*AWG\s*:\s*(.*)$", part, re.IGNORECASE):
            ends = sorted((int(match[1]), int(match[2] or match[1])))
            pull = re.search(r"\(([^)]*)\)\s*$", match[3])
            profiles.append((*ends, (match[3][:pull.start()] if pull else match[3]).strip()))
    if not profiles:
        return cell.strip()
    of = [profile for profile in profiles if profile[0] <= awg <= profile[1]]
    return next((height for low, high, height in of if low == high), of[0][2] if of else "")


def test_what_stands_before_the_first_word_for_several_is_read_as_on_main():
    """An unrecognised word is no such word: the entry prints as on main. And the entries before a word for several wires are read as
    if the cell ended there — the rule takes nothing it need not."""
    grammar, whole = Grammar(51622), 0
    for _ in range(3000):
        items = [item for item in grammar.cell() if item.says != "single"]
        until = next((number for number, item in enumerate(items) if item.says), len(items))
        cell, before = "; ".join(item.text for item in items), "; ".join(item.text for item in items[:until])
        # «x2» alone on a line may be said of the entry above it: then that one has no norm either.
        if not before or (until < len(items) and re.fullmatch(r"[xх×]\s?2\s?:?", items[until].text, re.IGNORECASE)):
            continue
        for awg in (24, 22, 20):
            row = resolve_terminal((_record(cell, "height"),), "T-1", (wire_section(f"UL1007 {awg}AWG"),)).by_section[0]
            expected = _main_reading(before, awg)
            if until == len(items) or re.search(r"[\d—]", expected):
                assert normalize_crimp_text(row.crimp_height) == normalize_crimp_text(expected), (cell, awg)
                whole += bool(expected)
    assert whole > 4000


def test_every_spelling_is_tried():
    grammar = Grammar(1622)
    said = " ".join(item.text for _ in range(3000) for item in grammar.cell())
    assert [mark for mark in [*SEVERAL, *SINGLE, *TOGETHER] if mark not in said] == []


def test_one_wire_takes_from_every_row_of_the_mirror_what_it_takes_on_main():
    """455 contacts and lugs × 31 sizes of the wires of БД.ПРОВ; the snapshot — the code of main (`one_wire_norms.py`)."""
    main, ours = read(Path(__file__).parent / "fixtures" / "one_wire_norms_main.tsv"), one_wire_norms()
    assert ours.keys() == main.keys() and len(main) == 455 * 31 and sum(bool(norm[0] or norm[1]) for norm in main.values()) > 5000
    assert {key: (main[key], ours[key]) for key in main if ours[key][:4] != main[key][:4]} == {}  # height, force, applicator, and what is calculated
    # What the operation prints differs only for a wire the row has no height for: main prints the row's one value there, given for
    # another section (coordinator 23.12.2026) — ours names the reason and prints nothing.
    other = {key for key in main if ours[key][4:] != main[key][4:]}
    assert {key for key in other if ours[key][0] or any(shown not in ("", was) for shown, was in zip(ours[key][4:], main[key][4:]))} == set()
    assert len(other) == 1444
