"""How a crimp cell of БД.ТЕР is read for ONE wire (coordinator 23.12.2026, rounds 5–6 of #1622): it gets no norm, or the value of an entry
that stands before the first word for several wires in one contact — whatever the layout, and no later word gives the cell back.

Over a grammar of cells: they and what they may give are built here, without a look at the patterns of `technology`. The property is
only as good as the lists below: a word that is not in `SEVERAL` or `TOGETHER` is not proven to hold anything back — found one, add it
here and to `technology._SEVERAL_WORDS`. And on every row of the repository's mirror: what one wire takes there is what it takes on
main; a wire outside a row's range takes its norm by one rule, whether the row lists its heights by AWG or by mm²."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from random import Random
import re

import pytest

from app.modules.references.technology import (
    TerminalRecord, WireSection, normalize_crimp_text, resolve_terminal, wire_section,
)
from tests.references.one_wire_norms import one_wire_norms, read, terminals, wires

SIZES = {"0.2": 24, "0.35": 22, "0.5": 20, "0.75": 18, "1": 17, "1.5": 16}
# Each spelling in a word a technologist would write: the coordinator's lists of rounds 5 and 6, and their kin. The last three have a
# Latin letter in them.
SEVERAL = [mark.strip() for mark in """
    сдвоенный провод, Сдвоенный, сдвоенных, сдв., сдв. провод, сд, двойной обжим, двойных проводов, двухпроводный, двужильный, два провода, Два провода, две жилы, двух проводов, двумя проводами,
    двум проводам, двое, спаренный провод, парный провод, парных, попарно, пара, Пара проводов, пары, паре, дубль, дуплекс, вдвоём, втроём, вчетвером, строенный провод, тройной обжим, три провода,
    трёх проводов, тремя проводами, четыре провода, пять проводов, шесть проводов, несколько проводов, много проводов, второй провод, каждый провод, оба провода, Оба, обе жилы, обоих проводов,
    провода вместе, Вместе, совместный обжим, Совместно, групповой обжим, группа проводов, комбинированный обжим, параллельно, соединение проводов, сращивание, скрутка, скрученные, пучок, связка проводов,
    сплайс, Сплайс, мультиобжим, сумма сечений, суммарное сечение, общее сечение, общая площадь, более одного провода, Более одного, больше одного провода, больше 1 провода, >1 провода, свыше одного,
    более чем один провод, 2пр, 2 пр., 2 пров., 2 провода, 2-х проводов, 2 жилы, 2-х жил, 2 кабеля, 3 кабеля, 2 пары, 2 шт, 2 шт., 2 в 1, 2 в один контакт, 2 в контакт, по 2, По 2 шт,
    x2, х2, ×2, X2, x 2, 2x, 2х, 2×, 2 x, 2 Х, 3 x, 2 @, double, Double wire, dbl, twin, dual, duplex, two wires, three wires, four wires, triple, both wires, pair, pairs, couple, several wires,
    multi-wire, Multi-wire, multiple wires, together, joined, splice, bundle, combined, parallel, grouped, each wire, more than one wire, more than 1 wire, total section, 2 wires, 2-wire,
    2 pcs, 2 pcs., pcs, 2 pieces, 2 conductors, conductors, 2 cores, дважды, удвоенный, twice, проводов 2, жил - 2, кол-во проводов: 2, количество 2, qty 2, n=2,
    для 2, на 2, for 2, 2-й провод, с другим проводом, ещё один провод, cдвоенный провод, двa провода, oба провода""".split(",")]
WORDS = ["провод ПВХ", "без уплотнителя", "медный", "UL1007", "FLRY", "по каталогу", "инструмент 2151002-1", "справочно", "TE 114-18081", "лужёный провод",
         # said of one wire, or of the make of it: none of them gives the cell back
         "одиночный провод", "Одиночный", "один провод", "1 провод", "single", "Single wire", "Одинарная изоляция", "1-жильный", "одиночный — 1,05", "1 x", "7 жил", "многожильный", "не более 1,10",
         "каждого сечения"]
LABELS = ["22 AWG", "20 AWG", "24AWG", "18 AWG", "22 AWG", "20 AWG", "24–20 AWG", "28 - 22 AWG", "0,5 мм²", "0,35 мм2", "18 AWG (0,75 мм²)", "22 awg"]
TOGETHER = ["22+22 AWG", "22 + 20 AWG", "0,5+0,5 мм²", "0,5 мм² + 0,35 мм²", "22 AWG+20 AWG", "20+20+22 AWG", "2,5+0,22+0,14 мм²", "AWG 22 + AWG 20", "4+0,5 мм²",
            "22/22 AWG", "22 / 20 AWG", "22/22", "22&22 AWG", "22 & 20 AWG", "22 и 22 AWG", "22 AWG и 20 AWG", "22 and 22 AWG", "0,5/0,5 мм²", "22-22 AWG", "2-22 AWG", "(2) 22 AWG",
            "2#22 AWG", "2 AWG 22", "22\\22 AWG", "22|20 AWG"]
FOOTNOTES = [("*", "*"), ("**", "**"), ("†", "†"), ("#", "#"), ("¹", "¹"), (" 1)", "1)"), (" (1)", "(1)"), (" (прим.)", "Прим.:")]  # after the value, before the note
WIRES = [wire_section(name, SIZES) for name in ("UL1007 24AWG", "UL1007 22AWG", "UL1007 20AWG", "UL1007 18AWG", "НВ4 0,5", "НВ4 0,35")] + [WireSection()]


@dataclass(frozen=True)
class Item:
    """A piece of a cell: an entry with a value, or words alone."""
    text: str
    value: str = ""
    several: bool = False  # by a word in it, before the value or after it
    footnote: bool = False  # «* для двух проводов», on a line of its own


class Grammar:
    def __init__(self, seed: int):
        self.random = Random(seed)
        self.values = 0

    def value(self) -> tuple[str, str]:
        """(its text, the number to know it by): no two values of a cell are alike, and none is a size."""
        self.values = self.values % 900 + 1
        number = f"{self.random.randint(1, 9)},{self.values:03d}"
        return number + self.random.choice(["", "", "", " ± 0,05", " - 9,99", " +0,05", " (12 Н)", " мм"]), number

    def together(self) -> str:
        """Sizes side by side; now and then torn at their sign by a line break: «22⏎+ 20 AWG», «22 и⏎22 AWG»."""
        text = self.random.choice(TOGETHER)
        found = re.search(r" ([+/&]|и|and) ", text)
        if found and self.random.random() < .3:
            text = text.replace(found[0], self.random.choice([f"\n{found[1]} ", f" {found[1]}\n"]))
        return text

    def entry(self, several: bool) -> Item:
        pick = self.random.choice
        shown, number = self.value()
        label, words = pick(LABELS), pick(["", "", "", f"{pick(WORDS)} "])
        if not several:
            after = pick(["", "", "", f" {pick(WORDS)}", f" ({pick(WORDS)})"])
            return Item(f"{words}{label}{after}{pick([':', ' :'])} {shown}", number)
        mark = pick(SEVERAL)
        form = self.random.randrange(11)
        text = f"{mark} {words}{label}: {shown}"
        if form == 0:
            text = f"{words}{self.together()}: {shown}"
        elif form == 1:
            text = f"{label}: {shown} ({mark})"
        elif form == 2:  # after the value, without brackets
            text = f"{label}: {shown} {mark}"
        elif form == 3:
            text = f"{label} ({mark}): {shown}"
        elif form == 4:
            text = f"{mark}: {words}{label}: {shown}"
        elif form == 5:  # torn by a line break: «2⏎провода 22 AWG: …», «более⏎одного провода 22 AWG: …»
            text = f"{mark.replace(' ', chr(10), 1)} {label}: {shown}"
        elif form == 6:  # in the brackets of the value, behind a «;»
            text = f"{label}: {shown} ({pick(WORDS)}; {mark})"
        elif form == 7:
            text = f"{label} {mark}: {shown}"
        elif form == 8:
            text = f"{pick(WORDS)} {mark} {words}{label}: {shown}"
        elif form == 9:  # without a space: «2x22 AWG», «22 AWGx2», «0,5 мм²×2»; «22 AWG (2)»
            text = f"{pick(['2x', '2х', '2×', '3x'])}{label}: {shown}" if self.random.random() < .5 else f"{label}{pick(['x2', 'х2', '×2', ' (2)'])}: {shown}"
        return Item(text, number, True)

    def words_alone(self, several: bool) -> Item:
        """A heading, a sub-heading, a note: with a colon or without, with digits or without, torn or whole."""
        pick = self.random.choice
        words = pick(SEVERAL if several else WORDS)
        if several and self.random.random() < .15:
            words = words.replace(" ", "\n", 1)
        if self.random.random() < .3:
            words += f" ({pick(['UL1007', 'ПВХ', 'TE 114-18081'])})"
        return Item(words + pick([":", "", " :"]), several=several)

    def cell(self) -> list[Item]:
        items = []
        for _ in range(self.random.randint(1, 6)):
            several, roll = self.random.random() < .22, self.random.random()
            if roll < .68:
                items.append(self.entry(several))
            elif roll < .92:
                items.append(self.words_alone(several))
            elif several:  # a label on one line, its value on the next
                items.append(Item(f"{self.random.choice(['', 'Сдвоенный провод '])}{self.together()}", several=True))
                items.append(Item(*self.value()))
            else:
                items.append(Item(*self.value()))
        valued = [number for number, item in enumerate(items) if item.value]
        if valued and self.random.random() < .1:
            number, (sign, same) = self.random.choice(valued), self.random.choice(FOOTNOTES)
            items[number] = replace(items[number], text=items[number].text + sign)
            note = f"{same} {self.random.choice(['', 'для ', '— '])}{self.random.choice(SEVERAL)}"
            items.insert(self.random.randint(number + 1, len(items)), Item(note, several=True, footnote=True))
        return items

    def joined(self, items: list[Item], breaks: list[str]) -> tuple[str, list[list[Item]]]:
        """The text of the cell, and its lines: the pieces between the breaks that are more than a space or a comma. A footnote stands
        on a line of its own."""
        text, lines = "", []
        for number, item in enumerate(items):
            between = "" if not number else self.random.choice([mark for mark in breaks if "\n" in mark or ";" in mark]
                                                               if item.footnote or items[number - 1].footnote else breaks)
            text += between + item.text
            lines = [*lines, [item]] if not number or "\n" in between or ";" in between else [*lines[:-1], [*lines[-1], item]]
        return text, lines


def _said_of_all(lines: list[list[Item]]) -> bool:
    """A word for several wires that may be said of the whole cell: in a footnote, or in its last lines, with no value and no colon after
    it. «x2» alone is said of the line above it: of that entry — or it makes a note of the words there."""
    if any(item.footnote for line in lines for item in line):
        return True
    times = False
    for line in reversed(lines):
        text = " ".join(item.text for item in line)
        if any(item.value for item in line) or re.search(r"\d,\d|\b1 x|\d (?:AWG|мм)|\d/\d", text) or (text.endswith(":") and not times):
            return False
        if re.fullmatch(r"[xх×]\s?2", text, re.IGNORECASE):
            times = True
        elif times or any(item.several for item in line):
            return True
    return False


def _allowed(lines: list[list[Item]]) -> set[str]:
    """The numbers one wire may be given: of the entries before the first word for several wires."""
    items = [item for line in lines for item in line]
    first = 0 if _said_of_all(lines) else next((number for number, item in enumerate(items) if item.several), len(items))
    return {item.value for item in items[:first] if item.value}


def _given(record: TerminalRecord, wire: WireSection) -> set[str]:
    """The numbers of our cells in what the operation of one wire prints."""
    result = resolve_terminal((record,), record.article, (wire,), SIZES)
    shown = [result.crimp_height, result.pull_force, *(text for row in result.by_section for text in (row.crimp_height, row.pull_force))]
    return set(re.findall(r"(?<![\d,])[1-9],\d{3}(?!\d)", " ".join(shown)))


def _record(cell: str, place: str) -> TerminalRecord:
    cells = {"height": {"crimp_height": cell}, "force": {"pull_force_min": cell}, "upper force": {"pull_force_min": "55", "pull_force_max": cell}}[place]
    return TerminalRecord(article="T-1", applicator="AP", awg_from="28", awg_to="16", mm2_from="0,08", mm2_to="1,5", **cells)


BREAKS = ["; ", ";", "\n", " \n", "\n\n", "; \n"]


@pytest.mark.parametrize("breaks", [BREAKS, [*BREAKS, " ", "  ", ", "]], ids=["by lines", "glued too"])
def test_one_wire_never_gets_a_value_said_for_several(breaks):
    grammar, served, refused = Grammar(1622), 0, 0
    for turn in range(3000):
        cell, lines = grammar.joined(grammar.cell(), breaks)
        allowed = _allowed(lines)
        place = ("height", "height", "force", "upper force")[turn % 4]
        saved = normalize_crimp_text(cell)
        assert normalize_crimp_text(saved) == saved, cell
        for text in (cell, saved):  # as the sheet has it, and as the form of «Терминалы» saves it
            for wire in grammar.random.sample(WIRES, 3):
                given = _given(_record(text, place), wire)
                assert given <= allowed, (text, wire, given - allowed)
                served, refused = served + bool(given), refused + (not given)
    assert served > 5000 and refused > 5000  # neither an empty promise nor a refusal of everything


def _main_reading(cell: str, awg: int) -> str:
    """What origin/main (a967be467) prints for one wire of this AWG: `technology.parse_crimp_profiles` and `crimp_entry` of that commit."""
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
    for _ in range(4000):
        items = grammar.cell()
        until = next((number for number, item in enumerate(items) if item.several), len(items))
        cell, before = "; ".join(item.text for item in items), "; ".join(item.text for item in items[:until])
        # «x2» alone on a line may be said of the entry above it: then that one has no norm either.
        if not before or (until < len(items) and re.fullmatch(r"[xх×]\s?2\s?:?", items[until].text, re.IGNORECASE)):
            continue
        # «провода⏎вместе»: what stands above the break says nothing by itself — a cell without a list is printed with it.
        torn = items[until].text.split("\n")[:-1] if until < len(items) else []
        readings = [""] if _said_of_all([[item] for item in items]) else [before, *(f"{before}; {words}" for words in torn)]
        for awg in (24, 22, 20):
            row = resolve_terminal((_record(cell, "height"),), "T-1", (wire_section(f"UL1007 {awg}AWG"),)).by_section[0]
            expected = [_main_reading(reading, awg) for reading in readings]
            if until == len(items) or readings == [""] or re.search(r"\d,\d", expected[0]):
                assert normalize_crimp_text(row.crimp_height) in map(normalize_crimp_text, expected), (cell, awg)
                whole += bool(expected[0])
    assert whole > 4000


def test_every_spelling_is_tried():
    grammar = Grammar(1622)
    said = " ".join(item.text.replace("\n", " ") for _ in range(12000) for item in grammar.cell())
    assert [mark for mark in [*SEVERAL, *TOGETHER, *WORDS, *(note for _sign, note in FOOTNOTES)] if mark not in said] == []


def test_one_wire_takes_from_every_row_of_the_mirror_what_it_takes_on_main():
    """455 contacts and lugs × 31 sizes of the wires of БД.ПРОВ; the snapshot — the code of main (`one_wire_norms.py`). Only the rows that
    list their heights by mm² give more: a wire outside their range takes its norm by the rule of the lists by AWG (coordinator
    23.12.2026). And the row's one number, given for another section, is printed for a wire without a norm no more."""
    main, ours = read(Path(__file__).parent / "fixtures" / "one_wire_norms_main.tsv"), one_wire_norms()
    assert ours.keys() == main.keys() and len(main) == 455 * 31 and sum(bool(norm[0] or norm[1]) for norm in main.values()) > 5000
    tables = {row.article: table for row in terminals() if (table := _table_by_mm2(row.crimp_height))}
    sizes, counts = wires(), Counter()
    for (article, wire), norm in ours.items():
        was = main[article, wire]
        if article in tables and not was[0] and sizes[wire].copper:
            assert (norm[0], norm[3]) == _by_the_table(tables[article], sizes[wire].copper), (article, wire)
            counts["расчётная" if norm[3] else "из списка" if norm[0] else "нормы нет"] += 1
        else:
            assert norm[:4] == was[:4], (article, wire)  # height, force, applicator, and what the height is calculated from
        if not norm[0] and norm[4:] != was[4:]:
            assert all(shown in ("", printed) for shown, printed in zip(norm[4:], was[4:])), (article, wire)
            counts["высоту не печатает" if norm[4] != was[4] else "не печатает только усилие"] += 1
    assert (len(tables), counts) == (27, {"расчётная": 209, "из списка": 10, "нормы нет": 440, "высоту не печатает": 579, "не печатает только усилие": 646})


def _number(text: str) -> Decimal:
    return Decimal(text.replace(",", "."))


def _table_by_mm2(cell: str) -> list[tuple[Decimal, Decimal, str]]:
    """«0,35 - 0,5 мм2: 0,80», «18 AWG (0,75 мм²): 1,00 ± 0,05», a line each → (from, to, height); [] — another cell."""
    lines = [re.fullmatch(r"(?:\d+ AWG \()?(\d+,\d+)(?: - (\d+,\d+))? мм[2²]\)?\s*: (.+)", line.strip()) for line in cell.split("\n") if line.strip()]
    return [(_number(line[1]), _number(line[2] or line[1]), line[3].strip()) for line in lines] if lines and all(lines) else []


def _by_the_table(table: list[tuple[Decimal, Decimal, str]], copper: Decimal) -> tuple[str, str]:
    """(height, what it is calculated from) for a wire outside the row's range, the rule in words: the entry of its section within ±10 %,
    the nearest one; a thicker wire — the last height +10 %, a thinner one with at least 0,7 of the copper — the first one −10 %."""
    near = [(max(Decimal(1), low / copper, copper / high), height) for low, high, height in table if low * Decimal("0.9") <= copper <= high * Decimal("1.1")]
    if near:
        return min(near)[1], ""
    thick, thin = max(table, key=lambda entry: entry[1]), min(table, key=lambda entry: entry[0])
    (edge, height, factor) = (thick[1], thick[2], "1.1") if copper > thick[1] else (thin[0], thin[2], "0.9") if thin[0] > copper >= thin[0] * Decimal("0.7") else (0, "", "0")
    if not re.fullmatch(r"\d+,\d+(?: (?:-|±) \d+,\d+)?", height):  # «1,61 - 1,71 (текущий стандарт) / 1,50 - 1,60 (SMBT)»: two values
        return "", ""
    scaled = lambda number: str((_number(number) * Decimal(factor)).quantize(Decimal("0.01"), ROUND_HALF_UP)).replace(".", ",")  # noqa: E731
    first, sign, second = (*height.split(" "), "", "")[:3]
    shown = scaled(first) + {"": "", "-": f"–{scaled(second or '0')}", "±": f" ± {second}"}[sign]
    return shown, f"{format(edge.normalize(), 'f')} мм²".replace(".", ",")
