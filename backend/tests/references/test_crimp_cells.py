"""What ONE wire may take from a crimp height / pull-off force cell of БД.ТЕР (coordinator 23.12.2026): every word and sign of the whole cell is known, and the
wire takes what it takes on main — or it gets a reason and not one number, in any field of what leaves `technology`."""

from __future__ import annotations

from dataclasses import asdict, replace
from itertools import product
from random import Random
import re
import time

import pytest

from app.modules.references.technology import (
    FOR_SEVERAL, UNKNOWN_WORDS, UNREAD, TerminalRecord, TerminalResolution, TerminalSectionResolution, WireSection, cell_gap, normalize_crimp_text, one_wire_gap,
    resolve_terminal, wire_section,
)
from tests.references.one_wire_norms import terminals

# Several wires in one contact, in the words a technologist would write: the coordinator's lists of rounds 5 and 6 of #1622, and their kin (the last three
# have a Latin letter in them). They choose the words of the reason; that there is one does not depend on them.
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
TOGETHER = ["22+22 AWG", "22 + 20 AWG", "0,5+0,5 мм²", "0,5 мм² + 0,35 мм²", "22 AWG+20 AWG", "20+20+22 AWG", "2,5+0,22+0,14 мм²", "AWG 22 + AWG 20", "4+0,5 мм²",
            "22/22 AWG", "22 / 20 AWG", "22/22", "22&22 AWG", "22 & 20 AWG", "22 и 22 AWG", "22 AWG и 20 AWG", "22 and 22 AWG", "0,5/0,5 мм²", "22-22 AWG", "2-22 AWG", "(2) 22 AWG",
            "2#22 AWG", "2 AWG 22", "22\\22 AWG", "22|20 AWG"]
# Said of one wire, or of nothing we know: the reason must not speak of several wires.
OTHER_WORDS = ["провод ПВХ", "без уплотнителя", "медный", "FLRY", "по каталогу", "инструмент 2151002-1", "справочно", "TE 114-18081", "лужёный провод", "одиночный провод", "Одиночный", "один провод",
               "1 провод", "single", "Single wire", "Одинарная изоляция", "1-жильный", "1 x", "7 жил", "многожильный", "не более 1,10", "каждого сечения", "на 2 мм"]
SPELLINGS = [*SEVERAL, *TOGETHER]
KNOWN_HEIGHTS = ("", "1,10", "1,05 - 1,15", "1,05–1,15", "1,10 ± 0,05", "1,10 мм", "—", "22 AWG: 1,10", "28–22 AWG: 0,9; 20 AWG: 1,10", "12-14 AWG: 2,1", "22 AWG: 1,10 (15 Н); 20 AWG: —", "22 AWG:1.10\n20 awg : 1.20;", "28 AWG: 0,52 26–24 AWG: 0,56 - 0,60 22 AWG: —", "28 AWG: 0,52 мм 26 AWG: 0,56мм 24 AWG: 0,6 (9 Н) 22 AWG: 1", "0,35 - 0,5 мм2: 0,80",
                 "0,50 мм2: 0,99 - 1,09 \n0,75 mm²: 1,10", "18 AWG (0,75 мм²): 1,14 ± 0,05\n17 AWG (1,0 мм²): 1,22 ± 0,05", "AWG 16 (TXL): 1,29 - 1,39", "1,50 мм2 (FLU): 1,39", "22 AWG (UL1007): 1,10",
                 "1,50 мм2: 1,61 - 1,71 (текущий стандарт) / 1,50 - 1,60 (SMBT, предпочт. с 2017)", "0,50 мм2: 1,13 (текущий) / 1,10 (SMBT)\n0,75 мм2: 1,22 (текущий)")
KNOWN_FORCES = ("", "54", "9,8–39,2", "111 Н", "28 AWG: 9,8; 26 AWG: 19,6", "0,5 мм²: 40 - 60", "28 AWG: 9,8 Н 26 AWG: 19,6Н 24 AWG: 29", "—")
# No unknown word, but a number or a sign that fits nothing: two values, a value of nobody, a size named twice, a range that falls, another cell's unit.
MISFITS = {False: ("1,10; 1,20", "1,10 1,20", "22 AWG: 1,10; 1,20", "22 AWG:\n1,10", "22 AWG: 1,10; 22 AWG: 1,30", "22 AWG (UL1007): 1,10; 22 AWG (UL1061): 1,20", "22 AWG: 1,10 - 0,95", "0,5-0,35 мм²: 1,10", "22 AWG: 1,10 ± 2",
                   "22 AWG: 1,10 (30)", "0,5 мм 2: 1,10", "22 AWG: 1,10 (SMBT)", "22 AWG: 49 Н", "22 AWG: 1,10.", "22: 1,10", "22 AWG 1,10", "28 AWG: 0,52, 26 AWG: 0,56", "2 22 AWG: 1,10", "22,20 AWG: 1,10", "1,10?", "UL1007 22 AWG: 1,10", "1,10 / 1,20"),
           True: ("22 AWG: 49 мм", "22 AWG: 49 (15 Н)", "9,8–59", "40*")}


def _spelled(mark: str) -> tuple[str, ...]:
    """The words wherever they may stand in a cell: before the size or after it, after the value, in brackets, on a line of their own, at another entry."""
    return (f"{mark} 22 AWG: 1,10", f"22 AWG {mark}: 1,10", f"22 AWG: 1,10 ({mark})", f"22 AWG: 1,10 {mark}", f"22 AWG: 1,10; {mark}", f"{mark}:\n22 AWG: 1,10", f"22 AWG: 1,10\n{mark} 20 AWG: 1,20", f"0,35 мм²: 1,10 ({mark})", f"{mark}: 1,10")


def _left(resolution: TerminalResolution) -> list[tuple[str, object]]:
    """All that is not empty in what leaves `technology`, but the wire, the tool and the reason."""
    of_wires = [(name, value) for item in resolution.by_section for name, value in asdict(item).items() if value and name not in ("section", "applicator", "gap")]
    return of_wires + [(name, value) for name in ("crimp_height", "pull_force") if (value := getattr(resolution, name))]


def _reasons(resolution: TerminalResolution) -> set[str]:
    return {item.gap for item in resolution.by_section} or {resolution.gap}


WIRES = [wire_section(name, {"0.5": 20, "0.35": 22}) for name in ("UL1007 24AWG", "UL1007 22AWG", "UL1007 20AWG", "НВ4 0,5", "НВ4 0,35")]
OUTSIDE = [wire_section(name) for name in ("UL1007 14AWG", "НВ4 0,06")]  # thicker and thinner than every row: a norm is calculated from the table
NOBODY = WireSection()  # the section is not known: `by_section` says nothing of the wire
ROW = TerminalRecord(article="T-1", maker="JST", applicator="A7", strip="2,5", awg_from="28", awg_to="16", mm2_from="0,08", mm2_to="1,5")
LENDER = replace(ROW, article="L-1", awg_from="30", awg_to="10", pull_force_min="30 AWG: 8,111; 24 AWG: 8,222; 22 AWG: 8,333; 20 AWG: 8,444; 14 AWG: 8,555")


def test_the_cells_the_base_has_are_known():
    """611 different cells of the mirror and of production (18.12.2026) were read: all but those of three contacts for two wires. Here — the mirror."""
    cells = {(cell, force) for row in terminals() for cell, force in ((row.crimp_height, False), (row.pull_force_min, True), (row.pull_force_max, True)) if cell}
    assert len(cells) > 230
    assert {cell: gap for cell, force in cells if (gap := cell_gap(cell, force))} == {
        "17 AWG: 1,45 ± 0,05\n16 AWG: 1,52 ± 0,05\nсдвоенный провод 0,5+0,5 мм²: 1,45 ± 0,05\nсдвоенный провод 1,0+0,5 мм²: 1,52 ± 0,05": FOR_SEVERAL}


@pytest.mark.parametrize(("cell", "force"), [*((cell, False) for cell in KNOWN_HEIGHTS), *((cell, True) for cell in KNOWN_FORCES)])
def test_a_cell_of_known_words_is_for_one_wire(cell, force):
    assert cell_gap(cell, force) == ""


def test_of_a_list_glued_by_spaces_a_wire_takes_its_own_value():
    """Main printed «0,76 - 0,81 22 AWG: 0,84» for 24 AWG: the value of another size with it."""
    row = replace(ROW, crimp_height="24 AWG: 0,76 - 0,81 22 AWG: 0,84 (15 Н) 20 AWG: 0,90", pull_force_min="24 AWG: 29,3 22 AWG: 44,1")
    assert [(item.crimp_height, item.pull_force) for item in resolve_terminal((row,), "T-1", WIRES[:3]).by_section] == [("0,76 - 0,81", "29,3"), ("0,84", "15"), ("0,90", "")]


def test_what_the_form_shows_and_saves_is_for_one_wire_when_the_cell_is():
    """The «Терминалы» form saves the canonical text: it must not turn a cell for two wires into one for one wire, nor a known cell into an unread one."""
    for cell in (*KNOWN_HEIGHTS, "28 - 22 AWG: 0,9", "28 AWG: 0,52 мм 26 AWG: 0,56", *(form for mark in (*SPELLINGS, *OTHER_WORDS) for form in _spelled(mark)), *MISFITS[False]):
        shown = normalize_crimp_text(cell)
        assert (cell_gap(shown) == "", normalize_crimp_text(shown)) == (cell_gap(cell) == "", shown), cell
    assert normalize_crimp_text("сдвоенный провод 22 AWG: 1.10") == "сдвоенный провод 22 AWG: 1,10"  # main: «сдвоенный провод; 22 AWG: 1,10»
    assert (normalize_crimp_text("28 - 22 AWG: 0,9"), normalize_crimp_text("24 AWG: 0.76 - 0.81 22 AWG: 0,84")) == ("28–22 AWG: 0,9", "24 AWG: 0,76–0,81; 22 AWG: 0,84")


def test_every_spelling_of_several_wires_says_so_wherever_it_stands():
    assert len(SPELLINGS) == 184
    # «22/22» alone may be two values: only beside a unit or a colon it is two sizes.
    assert {(mark, cell) for mark in SEVERAL for cell in _spelled(mark) if cell_gap(cell) != FOR_SEVERAL} == set()
    assert {(mark, cell) for mark in TOGETHER for cell in (f"{mark}: 1,10", f"20 AWG: 1,10; {mark}: 1,20", f"{mark}\n1,10") if cell_gap(cell) != FOR_SEVERAL} == {("22/22", "22/22\n1,10")}
    assert cell_gap("22/22\n1,10") == UNREAD


def test_another_word_is_a_reason_too_but_not_about_several_wires():
    assert {(word, cell, cell_gap(cell)) for word in OTHER_WORDS for cell in _spelled(word)[:-1] if cell_gap(cell) != UNKNOWN_WORDS} == set()
    assert {(cell, force): cell_gap(cell, force) for force, cells in MISFITS.items() for cell in cells if cell_gap(cell, force) != UNREAD} == {}


@pytest.mark.parametrize("place", ["crimp_height", "pull_force_min", "pull_force_max"])
def test_with_a_reason_a_wire_has_no_number_from_either_cell(place):
    """Both cells filled: the force is not printed beside the reason of the height, nor the height beside that of the force."""
    clean = replace(ROW, crimp_height="28 AWG: 7,000; 24 AWG: 7,111; 22 AWG: 7,222; 20 AWG: 7,333", pull_force_min="24 AWG: 7,444; 22 AWG: 7,555; 20 AWG: 7,666", pull_force_max="24 AWG: 9,777")
    assert all(resolve_terminal((clean, LENDER), "T-1", (wire,)).crimp_height and resolve_terminal((clean, LENDER), "T-1", (wire,)).pull_force for wire in (*WIRES, *OUTSIDE))
    for mark, wire in product([*SPELLINGS, *OTHER_WORDS], (*WIRES[:2], *OUTSIDE, NOBODY)):
        resolution = resolve_terminal((replace(clean, **{place: f"22 AWG {mark}: 7,222\n24 AWG: 7,444"}), LENDER), "T-1", (wire,))
        assert _left(resolution) == [] and _reasons(resolution) <= {FOR_SEVERAL, UNKNOWN_WORDS} and resolution.applicator == "A7", (mark, wire, resolution)


def test_the_reason_that_says_most_is_told():
    """Unknown words in one cell and two wires in another: the second explains more. Of two rows a wire outside both takes a norm from — the same."""
    for cells in (("22 AWG медный: 1,10", "22+22 AWG: 49", "22 AWG: 60"), ("22 AWG: 1,10 1,20", "22 AWG: 49", "2 провода: 60"), ("22+22 AWG: 1,10", "22 AWG: 4 9", "")):
        assert one_wire_gap(*cells) == FOR_SEVERAL
    assert (one_wire_gap("22 AWG: 1,10 1,20", "22 AWG медный: 49"), one_wire_gap("22 AWG: 1,10 1,20", "49"), one_wire_gap(None, "49", "")) == (UNKNOWN_WORDS, UNREAD, "")
    rows = [replace(ROW, awg_to="24", crimp_height="24 AWG медный: 1,10"), replace(ROW, awg_from="22", crimp_height="22+22 AWG: 1,10")]
    assert _reasons(resolve_terminal(rows, "T-1", (OUTSIDE[0],))) == {FOR_SEVERAL} and _reasons(resolve_terminal(rows, "T-1", (WIRES[0],))) == {UNKNOWN_WORDS}


def test_a_reason_and_a_number_cannot_leave_together():
    """The objects themselves: whoever sets a reason, the numbers are gone — of any field, the ones added later too."""
    item = TerminalSectionResolution(section="22 AWG", crimp_height="1,10", pull_force="49", applicator="A7", range_only=True, found=True, height_from="24 AWG",
                                     height_thinner=True, pull_calculated=True, pull_maker="JST", pull_own_awg=24)
    held = replace(item, gap=UNREAD)
    assert asdict(held) == asdict(TerminalSectionResolution("22 AWG", "", "", "A7", False, False)) | {"gap": UNREAD} and not held.calculated and held.height_note == held.pull_note == ""
    other = TerminalSectionResolution("20 AWG", "1,20", "63,7", "A7", False, True)
    both = TerminalResolution(applicator="A7", crimp_height="1,20", pull_force="63,7", by_section=(other, held))
    assert (both.crimp_height, both.pull_force) == ("20 AWG: 1,20", "20 AWG: 63,7")  # not «1,20» for both wires
    assert (TerminalResolution("A7", "1,20", "63,7", (held,)).crimp_height, TerminalResolution("A7", "1,20", "63,7", (), gap=UNREAD).pull_force) == ("", "")
    assert TerminalResolution("A7", "1,20", "63,7", (other,)).crimp_height == "1,20"


def test_of_two_wires_only_the_one_with_a_known_cell_has_its_norm():
    thin = replace(ROW, awg_to="22", crimp_height="24 AWG: 7,111", pull_force_min="24 AWG: 7,444")
    thick = replace(ROW, awg_from="20", crimp_height="20 AWG: 7,333", pull_force_min="сдвоенный 20 AWG: 7,666; 20 AWG: 7,555")
    resolution = resolve_terminal((thin, thick, LENDER), "T-1", (wire_section("UL1007 24AWG"), wire_section("UL1007 20AWG")))
    assert [(item.crimp_height, item.pull_force, item.gap) for item in resolution.by_section] == [("7,111", "7,444", ""), ("", "", FOR_SEVERAL)]
    assert (resolution.crimp_height, resolution.pull_force) == ("24 AWG: 7,111", "24 AWG: 7,444")


def test_no_other_contact_borrows_a_force_from_such_a_row():
    asks = replace(ROW, article="T-2", awg_from="24", awg_to="22", crimp_height="24 AWG: 0,80; 22 AWG: 0,90")
    lender = replace(ROW, article="L-2", awg_from="20", awg_to="20", pull_force_min="20 AWG: 7,666")
    wire = (wire_section("UL1007 20AWG"),)
    assert resolve_terminal((asks, lender), "T-2", wire).pull_force == "7,666"
    for held in (replace(lender, pull_force_min="сдвоенный 20 AWG: 7,666; 20 AWG: 7,666"), replace(lender, crimp_height="медный 20 AWG: 1,10"), replace(lender, pull_force_max="20 AWG: 9,9 (2 провода)")):
        resolution = resolve_terminal((asks, held), "T-2", wire)
        assert (resolution.crimp_height, resolution.pull_force) == ("0,99", "") and resolution == resolve_terminal((asks,), "T-2", wire)


class Cells:
    """Cells put together from what the grammar knows. Every value is a number met nowhere else («7,123»)."""

    def __init__(self, seed: int):
        self.random, self.made = Random(seed), 0

    def value(self, force: bool) -> str:
        self.made = self.made % 900 + 1
        whole, pick = self.random.randint(1, 9), self.random.choice
        return f"{whole},{self.made:03d}" + pick(("", "", "", f" - {whole},999", f"–{whole},999", " ± 0,05")) + pick(("", "", " Н") if force else ("", "", " мм", " (12 Н)"))

    def known(self, force: bool) -> str:
        pick, sizes = self.random.choice, self.random.sample((30, 28, 26, 24, 22, 20, 18, 16), self.random.randint(1, 5))
        style = self.random.randrange(5)
        if style == 4:
            return self.value(force)
        if style == 1:
            labels = [f"{size} {pick(('мм2', 'мм²', 'mm²'))}{pick(('', '', ' (FLU)'))}" for size in self.random.sample(("0,2", "0,35", "0,5", "0,75", "1,0", "0,14 - 0,18", "1,25–1,5"), len(sizes))]
        elif style == 2:
            labels = [f"{size} AWG (0,{size} мм²)" for size in sizes]
        else:
            labels = [f"AWG {size} (TXL)" if style == 3 else pick((f"{size} AWG", f"{size}AWG", f"{size} awg")) for size in sizes]
            labels[0] = pick((labels[0], labels[0], "36–32 AWG", "12-14 AWG"))
        return "".join(f"{label}{pick((':', ' :'))} {'—' if self.random.random() < .1 else self.value(force)}{pick(('; ', ';', chr(10), ' ' + chr(10)))}" for label in labels)

    def unknown(self) -> str:
        """A piece no grammar of one wire knows: a random word, torn by a hyphen, in brackets, a spelling of several wires, a number of nobody, a sign."""
        pick = self.random.choice
        word = "".join(pick("абвгдеёжзийклмопрстуфхцчшщыьэюяabcdefghijklmnopqrstuvwxyz") for _ in range(self.random.randint(1, 11)))
        cut = self.random.randint(0, len(word))
        return pick((word, word.upper(), f"({word})", f"{word[:cut]}-\n{word[cut:]}х", f"{word} {word[::-1]}", pick(SEVERAL), f"({pick(SEVERAL)})", pick(SEVERAL).replace(" ", "\n", 1), pick(TOGETHER), "2", "(2)", "3 ", "+", "x2", "*", "2 x", "?", "/"))

    def spoiled(self, cell: str) -> str:
        """The cell with such a piece in it, anywhere between its words."""
        piece, places = self.unknown(), [found.end() for found in re.finditer(r"[:;\n]| (?=[\d(])|(?<=\d)(?=$|;|\n| )", cell)] + [0, len(cell)]
        at = self.random.choice(places)
        return f"{cell[:at]} {piece}{self.random.choice((' ', ' ', ': ', '; ', chr(10)))}{cell[at:]}"


def _on_main(height: str, force: str, awg: int) -> tuple[str, str, bool]:
    """(height, force, found) origin/main (6b0104674) gives a wire within the range of its row: `parse_crimp_profiles`, `crimp_entry` and `resolve_terminal` of that commit."""
    def entry(cell: str) -> tuple[str, str, bool]:
        profiles = []
        for part in re.split(r"\n|;", cell):
            if match := re.match(r"^\s*(\d+)(?:\s*[–—-]\s*(\d+))?\s*AWG\s*:\s*(.*)$", part, re.IGNORECASE):
                note = re.search(r"\(([^)]*)\)\s*$", match[3])
                profiles.append((*sorted((int(match[1]), int(match[2] or match[1]))), (match[3][:note.start()] if note else match[3]).strip(), re.sub(r"\s*Н\s*$", "", note[1], flags=re.IGNORECASE).strip() if note else ""))
        if not profiles:
            return cell.strip(), "", False
        of = [profile for profile in profiles if profile[0] <= awg <= profile[1]]
        chosen = next((profile for profile in of if profile[0] == profile[1]), of[0] if of else None)
        return ("", "", True) if chosen is None else ("" if chosen[2] == "—" else chosen[2], chosen[3], True)
    own, pull = entry(height), entry(force)
    return own[0], own[1] or (pull[0] if pull[2] else force), not own[2] or bool(own[0])


def test_a_known_cell_reads_as_on_main_and_one_unknown_piece_takes_every_number_away():
    cells, read, reasons = Cells(1223), 0, {FOR_SEVERAL: 0, UNKNOWN_WORDS: 0, UNREAD: 0}
    for turn in range(2500):
        height, force = cells.known(False), cells.known(True)
        clean = replace(ROW, crimp_height=height, pull_force_min=force)
        assert (cell_gap(height), cell_gap(force, True)) == ("", ""), (height, force)
        for wire in WIRES:
            [item] = resolve_terminal((clean, LENDER), "T-1", (wire,)).by_section
            assert (item.crimp_height, item.pull_force, item.found, item.gap) == (*_on_main(height, force, wire.awg), ""), (height, force, wire)
            read += bool(item.crimp_height)
        spoiled = [cells.spoiled(cell) if at in ((turn % 3,), (0, 1), (0, 2), (1, 2))[turn % 4] else cell for at, cell in enumerate((height, force, cells.known(True)))]
        for wire in (cells.random.choice(WIRES), *OUTSIDE, NOBODY):
            resolution = resolve_terminal((replace(ROW, crimp_height=spoiled[0], pull_force_min=spoiled[1], pull_force_max=spoiled[2]), LENDER), "T-1", (wire,))
            [reason] = _reasons(resolution)
            assert reason and _left(resolution) == [], (spoiled, wire, resolution)
            reasons[reason] += 1
    assert read > 5000 and min(reasons.values()) > 300, (read, reasons)  # neither a refusal of everything nor one reason for all


def test_a_cell_of_any_length_is_read_at_once():
    for cell in ("22 AWG: 1,10; " * 3000, "2" + " " * 20_000 + "x", "1" * 20_000, "1-" * 10_000, "111-" * 5000, "(" * 20_000, "1,10 " * 5000, "к" * 20_000, "кол" + "о" * 20_000 + "2", "22 AWG" + " " * 20_000 + ": 1,10", "1 /" * 7000):
        started = time.perf_counter()
        cell_gap(cell)
        assert time.perf_counter() - started < 3, cell[:20]
