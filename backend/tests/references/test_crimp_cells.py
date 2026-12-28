"""What ONE wire may take from a crimp height / pull-off force cell of БД.ТЕР (coordinator 23.12.2026): every word and sign of the whole cell is known, and the
wire takes the entry of its size — or it gets a reason and not one number, in any field of what leaves `technology`. The cell is read once (`read_crimp_cell`):
what the grammar lets through is what the lookup reads.

The random tests run over `SEEDS`: three a run; before a change of the grammar — a wide run, CRIMP_CELL_SEEDS=150 python -m pytest tests/references/test_crimp_cells.py -n 4."""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, replace
from decimal import Decimal
from itertools import product
import os
from random import Random
import re
import time

import pytest

from app.modules.references.technology import (
    FOR_SEVERAL, TWICE, UNKNOWN_WORDS, UNREAD, WIRE_AWG_MM2, TerminalRecord, TerminalResolution, TerminalSectionResolution, WireSection, cell_gap, normalize_crimp_text,
    one_wire_gap, read_crimp_cell, read_shared_cell, resolve_terminal, scaled_crimp_height, wire_section,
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
# The labels the grammar reads: an entry for these wires, which is not for one of them and does not close the cell for it (coordinator 26.12.2026).
READ_TOGETHER = ["22+22 AWG", "22 + 20 AWG", "0,5+0,5 мм²", "0,5 мм² + 0,35 мм²", "22 AWG+20 AWG", "20+20+22 AWG", "2,5+0,22+0,14 мм²", "4+0,5 мм²", "сдвоенный провод 1,0+0,5 мм²", "2×22 AWG", "3 x 0,5 мм²"]
TOGETHER = [*READ_TOGETHER, "AWG 22 + AWG 20", "сдвоенный провод 20+20+22 AWG", "сдвоенный 22 AWG",
            "22/22 AWG", "22 / 20 AWG", "22/22", "22&22 AWG", "22 & 20 AWG", "22 и 22 AWG", "22 AWG и 20 AWG", "22 and 22 AWG", "0,5/0,5 мм²", "22-22 AWG", "0,5-0,5 мм²", "2-22 AWG", "(2) 22 AWG",
            "2#22 AWG", "2 AWG 22", "22\\22 AWG", "22|20 AWG"]
# Said of one wire, or of nothing we know: the reason must not speak of several wires.
OTHER_WORDS = ["провод ПВХ", "без уплотнителя", "медный", "FLRY", "по каталогу", "инструмент 2151002-1", "справочно", "TE 114-18081", "лужёный провод", "одиночный провод", "Одиночный", "один провод",
               "1 провод", "single", "Single wire", "Одинарная изоляция", "1-жильный", "1 x", "7 жил", "многожильный", "не более 1,10", "каждого сечения", "на 2 мм"]
SPELLINGS = [*SEVERAL, *TOGETHER]
KNOWN_HEIGHTS = ("", "1,10", "1,05 - 1,15", "1,05–1,15", "1,10 ± 0,05", "1,10 мм", "—", "22 AWG: 1,10", "28–22 AWG: 0,9; 20 AWG: 1,10", "12-14 AWG: 2,1", "22 AWG: 1,10 (15 Н); 20 AWG: —", "22 AWG:1.10\n20 awg : 1.20;", "28 AWG: 0,52 26–24 AWG: 0,56 - 0,60 22 AWG: —", "28 AWG: 0,52 мм 26 AWG: 0,56мм 24 AWG: 0,6 (9 Н) 22 AWG: 1", "0,35 - 0,5 мм2: 0,80",
                 "0,50 мм2: 0,99 - 1,09 \n0,75 mm²: 1,10", "18 AWG (0,75 мм²): 1,14 ± 0,05\n17 AWG (1,0 мм²): 1,22 ± 0,05", "AWG 16 (TXL): 1,29 - 1,39", "1,50 мм2 (FLU): 1,39", "22 AWG (UL1007): 1,10",
                 "1,50 мм2: 1,61 - 1,71 (текущий стандарт) / 1,50 - 1,60 (SMBT, предпочт. с 2017)", "0,50 мм2: 1,13 (текущий) / 1,10 (SMBT)\n0,75 мм2: 1,22 (текущий)", "AWG 20: 1,20; 22 AWG: 1,05",
                 # a size inside a range is no second entry: it goes before the range
                 "28–22 AWG: 0,65 - 0,85 (4,9 Н); 24 AWG: 0,76 - 0,81 (29,3 Н)", "0,35 - 0,5 мм2: 1,10; 0,5 мм2: 1,20", "18 AWG (0,75 мм²): 1,00 ± 0,05; 18 AWG (0,85 мм²): 1,05 ± 0,05",
                 "28–16 AWG: 0,50 - 2,50")  # five times is as far as one height goes: 2,51 is among `MISFITS`
KNOWN_FORCES = ("", "54", "9,8–39,2", "111 Н", "28 AWG: 9,8; 26 AWG: 19,6", "0,5 мм²: 40 - 60", "28 AWG: 9,8 Н 26 AWG: 19,6Н 24 AWG: 29", "—", "9,8–59", "28–18 AWG: 9,8–88")  # a force of a range of sizes grows as it likes
# Two entries for one section, compared by its numbers: the lookup took one of them and never said that there is another (review of #1691).
DOUBLED = ("22 AWG: 1,10; 22 AWG: 1,30", "AWG 22: 1,10; 22 AWG: 1,30", "22 AWG (0,35 мм²): 1,10; 22 AWG: 1,30", "28-22 AWG: 0,9; 28–22 AWG: 1,1", "22-28 AWG: 0,9; 28–22 AWG: 1,1", "28–24 AWG: 0,9; 24–20 AWG: 1,1",
           "22 AWG (UL1007): 1,10; 22 AWG (UL1061): 1,20", "0,5 мм2: 1,10; 0,50 мм²: 1,20", "0,35 - 0,5 мм2: 1,10; 0,5–0,75 мм2: 1,20", "18 AWG (0,75 мм²): 1,10; 17 AWG (0,75 мм²): 1,20", "08 AWG: 2,1; 8 AWG: 2,3")
# No unknown word, but a number or a sign that fits nothing: two values, a value of nobody, gauges beside sections, a range that falls, another cell's unit.
MISFITS = {False: ("1,10; 1,20", "1,10 1,20", "22 AWG: 1,10; 1,20", "22 AWG:\n1,10", "22 AWG: 1,10; 0,5 мм2: 1,30", "28–22 AWG (0,5 мм²): 1,10", "22 AWG: 1,10 - 0,95", "0,5 - 5", "28–16 AWG: 0,50 - 2,51", "0,5-0,35 мм²: 1,10", "22 AWG: 1,10 ± 2",
                   "22 AWG: 1,10 (30)", "0,5 мм 2: 1,10", "22 AWG: 1,10 (SMBT)", "22 AWG: 49 Н", "22 AWG: 1,10.", "22: 1,10", "22 AWG 1,10", "28 AWG: 0,52, 26 AWG: 0,56", "2 22 AWG: 1,10", "22,20 AWG: 1,10", "1,10?", "UL1007 22 AWG: 1,10", "1,10 / 1,20"),
           True: ("22 AWG: 49 мм", "22 AWG: 49 (15 Н)", "59–9,8", "40*")}


def _spelled(mark: str) -> tuple[str, ...]:
    """The words wherever they may stand in a cell: before the size or after it, after the value, in brackets, on a line of their own, at another entry."""
    return (f"{mark} 22 AWG: 1,10", f"22 AWG {mark}: 1,10", f"22 AWG: 1,10 ({mark})", f"22 AWG: 1,10 {mark}", f"22 AWG: 1,10; {mark}", f"{mark}:\n22 AWG: 1,10", f"22 AWG: 1,10\n{mark} 20 AWG: 1,20", f"0,35 мм²: 1,10 ({mark})", f"{mark}: 1,10")


def _left(resolution: TerminalResolution) -> list[tuple[str, object]]:
    """All that is not empty in what leaves `technology`, but the wire, the tool and the reason."""
    of_wires = [(name, value) for item in resolution.by_section for name, value in asdict(item).items() if value and name not in ("section", "applicator", "gap", "outside")]
    return of_wires + [(name, value) for name in ("crimp_height", "pull_force") if (value := getattr(resolution, name))]


def _reasons(resolution: TerminalResolution) -> set[str]:
    return {item.gap for item in resolution.by_section} or {resolution.gap}


WIRES = [wire_section(name, {"0.5": 20, "0.35": 22}) for name in ("UL1007 24AWG", "UL1007 22AWG", "UL1007 20AWG", "НВ4 0,5", "НВ4 0,35")]
OUTSIDE = [wire_section(name) for name in ("UL1007 14AWG", "НВ4 0,06")]  # thicker and thinner than every row: a norm is calculated from the table
NOBODY = WireSection()  # the section is not known: `by_section` says nothing of the wire
SEEDS = range(int(os.environ.get("CRIMP_CELL_SEEDS", "3")))
ROW = TerminalRecord(article="T-1", maker="JST", applicator="A7", strip="2,5", awg_from="28", awg_to="16", mm2_from="0,08", mm2_to="1,5")
LENDER = replace(ROW, article="L-1", awg_from="30", awg_to="10", pull_force_min="30 AWG: 8,111; 24 AWG: 8,222; 22 AWG: 8,333; 20 AWG: 8,444; 14 AWG: 8,555")


def test_the_cells_the_base_has_are_known():
    """611 different cells of the mirror and of production (18.12.2026) were read: all, but one wire has nothing in those of two contacts that list two wires alone. Here — the mirror."""
    cells = {(cell, force) for row in terminals() for cell, force in ((row.crimp_height, False), (row.pull_force_min, True), (row.pull_force_max, True)) if cell}
    assert len(cells) > 230
    assert {cell: gap for cell, force in cells if (gap := cell_gap(cell, force) or read_shared_cell(cell, force).gap)} == {}


def test_an_entry_for_several_wires_is_not_for_one_and_does_not_close_the_cell():
    """The technologist is told to add «20+20 AWG: …» for a double crimp: the single wires of the contact must keep their norm (coordinator 26.12.2026)."""
    for label in READ_TOGETHER:
        assert (cell_gap(f"{label}: 1,10"), cell_gap(f"{label}: 49", force=True)) == (FOR_SEVERAL, FOR_SEVERAL)  # nothing else in the cell
        for cell in (f"20 AWG: 1,20; {label}: 1,10", f"{label}: 1,10\n20 AWG: 1,20"):
            row = replace(ROW, crimp_height=cell, pull_force_min=f"20 AWG: 60; {label}: 44")
            [item] = resolve_terminal((row, LENDER), "T-1", (WIRES[2],)).by_section
            assert (item.crimp_height, item.pull_force, item.found, item.gap) == ("1,20", "60", True, ""), cell
    for label in (label for label in TOGETHER if label not in READ_TOGETHER):  # not written so: whose the entry is nobody can say
        assert cell_gap(f"20 AWG: 1,20; {label}: 1,10") != "", label
    for cell in ("1,10; 22+20 AWG: 1,20", "22 AWG: 1,10; 22+20 AWG: 1,20; 20+22 AWG: 1,30", "22 AWG: 1,10; 22+20 AWG"):  # a value of nobody, the same wires twice, no value
        assert cell_gap(cell) == FOR_SEVERAL, cell
    [thin] = resolve_terminal((replace(ROW, awg_from="22", awg_to="20", crimp_height="22 AWG: 1,00; 22+22 AWG: 1,30; 20 AWG: 1,10"), LENDER), "T-1", (wire_section("UL1007 18AWG"),)).by_section
    assert (thin.crimp_height, thin.height_from) == ("1,21", "20 AWG")  # a norm is calculated from the entries of one wire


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
    assert len(SPELLINGS) == 190
    # «22/22» alone may be two values: only beside a unit or a colon it is two sizes. «2× 20 AWG: 1,20» on a line of its own is an entry the grammar reads.
    times = {mark for mark in SEVERAL if re.fullmatch(r"[2-6]\s*[×xх]", mark, re.IGNORECASE)}
    assert {(mark, cell) for mark in SEVERAL for cell in _spelled(mark) if cell_gap(cell) != FOR_SEVERAL} == {(mark, f"22 AWG: 1,10\n{mark} 20 AWG: 1,20") for mark in times} and len(times) == 6
    assert {(mark, cell) for mark in TOGETHER for cell in (f"{mark}: 1,10", f"20 AWG: 1,10; {mark}: 1,20", f"{mark}\n1,10") if cell_gap(cell) != FOR_SEVERAL} == {
        ("22/22", "22/22\n1,10"), *((mark, f"20 AWG: 1,10; {mark}: 1,20") for mark in READ_TOGETHER)}
    assert cell_gap("22/22\n1,10") == UNREAD


def test_another_word_is_a_reason_too_but_not_about_several_wires():
    assert {(word, cell, cell_gap(cell)) for word in OTHER_WORDS for cell in _spelled(word)[:-1] if cell_gap(cell) != UNKNOWN_WORDS} == set()
    assert {(cell, force): cell_gap(cell, force) for force, cells in MISFITS.items() for cell in cells if cell_gap(cell, force) != UNREAD} == {}


@pytest.mark.parametrize("cell", DOUBLED)
def test_two_entries_for_one_section_are_nobodys(cell):
    """However the two sizes are written: main took one of them, the first or the one it could read."""
    assert (cell_gap(cell), cell_gap(cell, True)) == (TWICE, TWICE)
    row = replace(ROW, awg_from="28", awg_to="8", crimp_height=cell)
    for wire in (*WIRES, *(WireSection(gauge, WIRE_AWG_MM2.get(gauge, Decimal(0))) for gauge in (28, 26, 18, 17, 8)), wire_section("НВ4 0,75")):
        assert _left(resolve_terminal((row, LENDER), "T-1", (wire,))) == [] and _reasons(resolve_terminal((row, LENDER), "T-1", (wire,))) == {TWICE}, wire


@pytest.mark.parametrize(("cell", "wire", "height"), [
    ("AWG 20: 1,20; 22 AWG: 1,05", "UL1007 20AWG", "1,20"),  # main read «22 AWG» alone and calculated 1,16 from it
    ("22 AWG: 1,05; AWG 20 (TXL): 1,20", "НВ4 0,5", "1,20"), ("22 AWG: 1,05; 20 AWG (0,5 мм²): 1,20", "UL1007 20AWG", "1,20"), ("28–22 AWG: 0,9; 24 AWG: 1,0", "UL1007 24AWG", "1,0"),
    ("28–22 AWG: 0,9; 24 AWG: 1,0", "UL1007 22AWG", "0,9"), ("0,35 - 0,5 мм2: 1,10; 0,5 мм2: 1,20", "НВ4 0,5", "1,20"), ("0,50 мм2: 1,10; 0,75 мм2: 1,20", "UL1007 20AWG", "1,10"),
    ("18 AWG (0,75 мм²): 1,00; 18 AWG (0,85 мм²): 1,05", "НВ4 0,75", "1,00"), ("18 AWG (0,75 мм²): 1,00; 18 AWG (0,85 мм²): 1,05", "UL1007 18AWG", "1,05"),
    ("18 AWG (0,75 мм²): 1,00; 17 AWG (1,0 мм²): 1,22", "НВ4 1", "1,22")])  # 1 мм² is 18 AWG in the workshop's table: its own entry goes before
def test_a_wire_takes_the_entry_of_its_size_however_it_is_written(cell, wire, height):
    [item] = resolve_terminal((replace(ROW, crimp_height=cell), LENDER), "T-1", (wire_section(wire, {"0.5": 20, "0.75": 18}),)).by_section
    assert (item.crimp_height, item.found, item.calculated, item.gap) == (height, True, False, "")


def test_a_wire_of_no_known_gauge_takes_nothing_from_a_list_by_gauge():
    """10 мм² is no gauge of the table: main gave such a wire the entry of «0 AWG», which is 53 мм²."""
    row = replace(ROW, awg_from="", awg_to="", mm2_from="6", mm2_to="50", crimp_height="10 AWG: 5,0; 0 AWG: 9,0", pull_force_min="10 AWG: 355; 0 AWG: 1500")
    resolution = resolve_terminal((row, LENDER), "T-1", (wire_section("НВ4 10,0"),))
    assert _left(resolution) == [] and _reasons(resolution) == {""}


@pytest.mark.parametrize("turned", [False, True], ids=["своя строка первая", "чужая строка первая"])
def test_a_norm_is_never_calculated_from_a_row_that_is_not_for_one_wire(turned):
    """The row of the wire lists nothing for it, and the other row of the contact is for two wires: its 1,10 +10 % was printed as the norm of one (review of #1691)."""
    own = replace(ROW, awg_from="", awg_to="", mm2_from="0,2", mm2_to="0,5", crimp_height="24 AWG: 0,80")
    other = replace(own, mm2_from="", mm2_to="", crimp_height="22 AWG: 1,10 (2 провода)")
    ask = lambda other, wire: resolve_terminal((*((other, own) if turned else (own, other)), LENDER), "T-1", (wire_section(wire, {"0.5": 20, "0.2": 24}),)).by_section[0]  # noqa: E731
    held = ask(other, "НВ4 0,5")
    assert (held.crimp_height, held.pull_force, held.gap) == ("", "", FOR_SEVERAL)
    clean = ask(replace(other, crimp_height="22 AWG: 1,10"), "НВ4 0,5")
    assert (clean.crimp_height, clean.pull_force, clean.height_from, clean.gap) == ("1,21", "8,444", "22 AWG", "")
    listed = ask(other, "НВ4 0,2")  # its own row has its norm: the other one is not asked
    assert (listed.crimp_height, listed.found, listed.gap) == ("0,80", True, "")


def test_a_norm_is_not_calculated_when_another_row_of_the_contact_is_no_list_by_gauge():
    """One height for every wire of the row, or a list by mm²: where the table of the contact ends is not known (review of #1382)."""
    listed = replace(ROW, awg_from="18", awg_to="16", mm2_from="", mm2_to="", crimp_height="18 AWG: 0,80; 16 AWG: 0,90")
    ask = lambda other: resolve_terminal((listed, replace(listed, awg_from="14", awg_to="14", crimp_height=other), LENDER), "T-1", (wire_section("UL1007 12AWG"),)).by_section[0]  # noqa: E731
    assert [ask(other).crimp_height for other in ("", "14 AWG: 1,00", "1,20", "2 мм2: 1,20")] == ["0,99", "1,10", "", ""]


UPPER = "24 AWG: 35; 22 AWG: 40"


@pytest.mark.parametrize(("low", "high", "wire", "force"), [
    ("", UPPER, "UL1007 22AWG", "40"), ("29", UPPER, "UL1007 22AWG", "29–40"), ("29", UPPER, "UL1007 24AWG", "29–35"), ("24 AWG: 29,3; 22 AWG: 34", UPPER, "UL1007 24AWG", "29,3–35"),
    ("24 AWG: 29,3; 22 AWG: 34", "60", "UL1007 22AWG", "34–60"), ("40", UPPER, "UL1007 22AWG", "40"), ("24 AWG: 29,3", UPPER, "UL1007 22AWG", "40"),
    ("", UPPER, "UL1007 20AWG", ""), ("29", UPPER, "UL1007 20AWG", "29"),  # in the row, but no entry of «до» is for it
    ("50", "70", "UL1007 22AWG", "50 - 70"), ("", "70", "UL1007 22AWG", "70"), ("24 AWG: 29,3; 22 AWG: 34", "", "UL1007 22AWG", "34")])  # as on main
def test_the_upper_force_is_read_as_the_lower_one(low, high, wire, force):
    """«Усилие до» gives one wire its entry, as «от» does: main printed the whole list of it for every wire (second review of #1691)."""
    row = replace(ROW, crimp_height="24 AWG: 0,80; 22 AWG: 0,90; 20 AWG: 1,00", pull_force_min=low, pull_force_max=high)
    resolution = resolve_terminal((row, LENDER), "T-1", (wire_section(wire),))
    assert (resolution.by_section[0].pull_force, resolution.pull_force, resolution.by_section[0].gap) == (force, force, "")


@pytest.mark.parametrize(("low", "shown"), [("", ""), ("29", "29")])
def test_a_wire_outside_the_row_is_not_shown_the_list_of_the_upper_force(low, shown):
    """Beside «нет нормы» main printed it whole; what the row gives every wire alike is still there."""
    row = replace(ROW, awg_from="24", awg_to="22", mm2_from="", mm2_to="", crimp_height="1,10", pull_force_min=low, pull_force_max=UPPER)
    for wire in OUTSIDE:
        resolution = resolve_terminal((row, LENDER), "T-1", (wire,))
        assert (resolution.by_section[0].found, resolution.by_section[0].pull_force, resolution.pull_force, resolution.crimp_height) == (False, "", shown, "1,10")


@pytest.mark.parametrize(("high", "reason"), [("24 AWG: 35; 22 AWG: 40 (2 провода)", FOR_SEVERAL), ("24 AWG: 35; 22 AWG медный: 40", UNKNOWN_WORDS), ("24 AWG: 35; 24 AWG: 40", TWICE), ("24 AWG: 35 40", UNREAD)])
def test_an_upper_force_that_is_not_for_one_wire_closes_the_norm_with_its_reason(high, reason):
    for low in ("", "29", "24 AWG: 29,3; 22 AWG: 34"):
        for wire in (*WIRES[:2], *OUTSIDE):
            resolution = resolve_terminal((replace(ROW, crimp_height="24 AWG: 0,80; 22 AWG: 0,90", pull_force_min=low, pull_force_max=high), LENDER), "T-1", (wire,))
            assert _left(resolution) == [] and _reasons(resolution) == {reason}, (low, wire)


@pytest.mark.parametrize("place", ["crimp_height", "pull_force_min", "pull_force_max"])
def test_with_a_reason_a_wire_has_no_number_from_either_cell(place):
    """Both cells filled: the force is not printed beside the reason of the height, nor the height beside that of the force."""
    clean = replace(ROW, crimp_height="28 AWG: 7,000; 24 AWG: 7,111; 22 AWG: 7,222; 20 AWG: 7,333; 16 AWG: 7,888", pull_force_min="24 AWG: 7,444; 22 AWG: 7,555; 20 AWG: 7,666", pull_force_max="24 AWG: 9,777")
    assert all(resolve_terminal((clean, LENDER), "T-1", (wire,)).crimp_height and resolve_terminal((clean, LENDER), "T-1", (wire,)).pull_force for wire in (*WIRES, *OUTSIDE))
    for mark, wire in product([*SPELLINGS, *OTHER_WORDS], (*WIRES[:2], *OUTSIDE, NOBODY)):
        resolution = resolve_terminal((replace(clean, **{place: f"22 AWG {mark}: 7,222\n24 AWG: 7,444"}), LENDER), "T-1", (wire,))
        assert _left(resolution) == [] and _reasons(resolution) <= {FOR_SEVERAL, UNKNOWN_WORDS} and resolution.applicator == "A7", (mark, wire, resolution)


def test_the_reason_that_says_most_is_told():
    """Unknown words in one cell and two wires in another: the second explains more. Of two rows a wire outside both takes a norm from — the same."""
    for cells in (("22 AWG медный: 1,10", "22+22 AWG: 49", "22 AWG: 60"), ("22 AWG: 1,10 1,20", "22 AWG: 49", "2 провода: 60"), ("22+22 AWG: 1,10", "22 AWG: 4 9", "")):
        assert one_wire_gap(*cells) == FOR_SEVERAL
    assert (one_wire_gap("22 AWG: 1,10 1,20", "22 AWG медный: 49"), one_wire_gap("22 AWG: 1,10 1,20", "49"), one_wire_gap(None, "49", "")) == (UNKNOWN_WORDS, UNREAD, "")
    # two entries for one section is said of a cell that is read but for them
    assert [cell_gap(f"22 AWG: 1,10; 22 AWG: 1,30; {more}") for more in ("2 провода: 1,45", "20 AWG медный: 1,20", "1,20 1,30", "20 AWG: 1,20")] == [FOR_SEVERAL, UNKNOWN_WORDS, UNREAD, TWICE]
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


@dataclass(frozen=True)
class Entry:
    """What was put into a cell: the gauges and the sections of the label, the value as it is written, the force in brackets."""
    awg: tuple[int, int] | None
    mm2: tuple[Decimal, Decimal] | None
    value: str
    force: str


BESIDE = {30: "0,05", 28: "0,08", 26: "0,14", 24: "0,2", 22: "0,35", 20: "0,5", 18: "0,75", 16: "1,5"}
number = lambda text: Decimal(text.replace(",", "."))  # noqa: E731


class Cells:
    """Cells put together from what the grammar knows, with what was put into them. Every value is a number met nowhere else («7,123»)."""

    def __init__(self, seed: int):
        self.random, self.made = Random(seed), 0

    def value(self, force: bool) -> tuple[str, str, str]:
        """(the text, the value of it, the force in brackets)."""
        self.made = self.made % 900 + 1
        whole, pick = self.random.randint(1, 9), self.random.choice
        text = f"{whole},{self.made:03d}" + pick(("", "", "", f" - {whole},999", f"–{whole},999", " ± 0,05"))
        if force:
            text += pick(("", "", " Н"))
            return text, text, ""
        unit = pick(("", "", " мм", " (12 Н)"))
        return text + unit, text if "Н" in unit else text + unit, "12" if "Н" in unit else ""

    def together(self) -> str:
        """A label of several wires, as the grammar reads it."""
        pick = self.random.choice
        (one, two), (own, other) = (self.random.sample(tuple(BESIDE), 2) for _ in range(2))
        return pick((f"{one}+{two} AWG", f"{one} + {one} AWG", f"{BESIDE[own]}+{BESIDE[other]} мм²", f"сдвоенный провод {BESIDE[own]}+{BESIDE[own]} мм2", f"{one} AWG + {BESIDE[own]} мм²", f"{pick('23')}{pick(('×', ' x ', 'х'))}{one} AWG"))

    def known(self, force: bool) -> tuple[str, list[Entry], bool]:
        """(the cell, its entries for one wire, does main read it as a list by size or as one value)."""
        pick, sizes = self.random.choice, self.random.sample(tuple(BESIDE), self.random.randint(1, 5))
        style = pick(("one", "awg", "awg", "awg", "mm2", "mm2", "beside", "before", "mixed"))
        if style == "one":
            text, _value, _force = self.value(force)
            return text, [Entry(None, None, text, "")], True
        labels = []
        if style == "mm2":
            for size in self.random.sample(("0,2", "0,35", "0,5", "0,75", "1,0", "0,14 - 0,18", "1,25–1,5"), len(sizes)):
                ends = [number(end) for end in re.findall(r"[\d,]+", size)]
                labels.append((f"{size} {pick(('мм2', 'мм²', 'mm²'))}{pick(('', '', ' (FLU)'))}", None, (ends[0], ends[-1])))
        else:
            for size in sizes:
                kind = pick(("awg", "beside", "before")) if style == "mixed" else style
                beside = (number(BESIDE[size]),) * 2 if kind == "beside" else None
                labels.append(({"awg": pick((f"{size} AWG", f"{size}AWG", f"{size} awg")), "beside": f"{size} AWG ({BESIDE[size]} мм²)", "before": f"AWG {size}{pick(('', ' (TXL)'))}"}[kind], (size, size), beside))
            if self.random.random() < .4:  # a range of other gauges, or one that holds the rest
                text, ends = pick((("36–32 AWG", (36, 32)), ("12-14 AWG", (14, 12)), ("30 - 16 AWG", (30, 16))))
                labels.insert(self.random.randint(0, len(labels)), (text, ends, None))
        if self.random.random() < .25:  # and an entry for several wires in one contact: it is nobody's of the others
            labels.insert(self.random.randint(0, len(labels)), (self.together(), None, None))
        cell, entries = "", []
        for label, awg, mm2 in labels:
            text, value, own = ("—", "", "") if self.random.random() < .1 else self.value(force)
            cell += f"{label}{pick((':', ' :'))} {text}{pick(('; ', ';', chr(10), ' ' + chr(10)))}"
            entries += [Entry(awg, mm2, value, own)] if awg or mm2 else []
        return cell, entries, all(re.match(r"\d+(?:\s*[–-]\s*\d+)?\s*AWG$", label, re.IGNORECASE) for label, awg, mm2 in labels if awg or mm2)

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


def _of_one_wire(cell: str) -> str:
    """The cell without the entries for several wires, as this test reads them: «2 x 18 AWG: …», «22+20 AWG: …»."""
    size = r"[\d,]+\s*(?:AWG|мм[2²]|mm²)"
    value = r"(?:—|\d,\d{3}(?:\s*[–±-]\s*\d,\d+)?(?:\s*мм|\s*Н|\s*\(12 Н\))?)"
    several = re.compile(rf"\s*(?:(?:сдвоенный провод )?(?:[\d,]+\s*(?:AWG|мм²)?\s*\+\s*)+{size}|[2-6]\s*[×xх*]\s*{size})\s*:\s*{value}\s*", re.IGNORECASE)
    return "\n".join(part for part in re.split(r"[;\n]", cell) if not several.fullmatch(part))


def _on_main(height: str, force: str, awg: int, upper: str = "") -> tuple[str, str, bool]:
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
    return own[0], own[1] or (pull[0] if pull[2] else " - ".join(dict.fromkeys(cell for cell in (force, upper) if cell))), not own[2] or bool(own[0])


def _taken(entries: list[Entry], wire: WireSection) -> Entry | None:
    """The entry the wire must take, by the words of the rule: the only value; the section nearest to its own within 10 %; the size of its gauge, else the range that holds it."""
    if len(entries) == 1 and not (entries[0].awg or entries[0].mm2):
        return entries[0]
    in_mm2 = [entry for entry in entries if entry.mm2 and (not entry.awg or wire.mm2 != WIRE_AWG_MM2.get(wire.awg))]
    near = sorted((max(entry.mm2[0] / wire.mm2, wire.mm2 / entry.mm2[1], 1), entry.mm2[0] != entry.mm2[1], entry.value) for entry in in_mm2
                  if entry.mm2[0] * 9 <= wire.mm2 * 10 and wire.mm2 * 10 <= entry.mm2[1] * 11)
    by_gauge = sorted((entry.awg[0] - entry.awg[1], entry.value) for entry in entries if entry not in in_mm2 and entry.awg and entry.awg[0] >= wire.awg >= entry.awg[1])
    if by_gauge and (by_gauge[0][0] == 0 or not near):
        return next(entry for entry in entries if entry.awg and entry.value == by_gauge[0][1] and entry.awg[0] - entry.awg[1] == by_gauge[0][0] and entry not in in_mm2)
    return next(entry for entry in in_mm2 if entry.value == near[0][2]) if near else None


def _calculated(heights: list[Entry], forces: list[Entry], wire: WireSection) -> tuple[str, str, bool]:
    """(height, force, the wire is too thick for the «+10 %») of a wire outside the row, by the words of the owner's rule (10.12.2026) and the coordinator's (17.12.2026): the thickest entry by gauge +10 %; the thinnest one
    −10 % for a wire of 0,7 of its copper at least, with the smaller of its own force and that of other contacts. A list by mm², one value for all — nothing is calculated. Owner 28.12.2026: thicker by «не более 2 шагов
    по авг у больших и не больше 1 шага у маленьких»."""
    if not all(entry.awg for entry in heights):
        return "", "", False
    thickest, thinnest = min(entry.awg[1] for entry in heights), max(entry.awg[0] for entry in heights)
    thinner, edge = wire.awg > thinnest, thinnest if wire.awg > thinnest else thickest
    if not thinner and wire.awg >= thickest:
        return "", "", False
    values = {entry.value for entry in heights if entry.awg[0 if thinner else 1] == edge} - {""}
    copper = min([entry.mm2[0] for entry in heights if entry.awg[0] == edge and entry.mm2] or [WIRE_AWG_MM2.get(edge, Decimal(0))])
    if len(values) != 1 or thinner and (not copper or wire.mm2 / copper < Decimal("0.7")):
        return "", "", False
    height = scaled_crimp_height(values.pop(), Decimal("0.90") if thinner else Decimal("1.10"))
    if not height:
        return "", "", False
    if not thinner and wire.awg < thickest - (4 if thickest <= 18 else 2):
        return "", "", True
    lent = {30: "8,111", 14: "8,555"}[wire.awg]
    own = [text for entry, text in (*((entry, entry.value) for entry in forces), *((entry, entry.force) for entry in heights)) if entry.awg == (edge, edge) and re.fullmatch(r"[\d,]+", text)]
    return height, format(number(own[0]).normalize(), "f").replace(".", ",") if thinner and own and number(own[0]) <= number(lent) else lent, False


@pytest.mark.parametrize("seed", SEEDS)
def test_every_entry_the_grammar_lets_through_is_the_norm_of_a_wire(seed):
    """One reader: the entries it gives are the ones put into the cell; the lookup reaches every one of them, each by the wires of its own size, and gives nothing else."""
    cells, wide, seen = Cells(seed), replace(ROW, awg_from="40", awg_to="1", mm2_from="0,01", mm2_to="60"), Counter()
    for _turn in range(400):
        for force in (False, True):
            cell, entries, _as_on_main = cells.known(force)
            read = read_crimp_cell(cell, force)
            assert read.gap == "" and [(entry.awg, entry.mm2, entry.value, entry.pull_force) for entry in read.entries] == [(entry.awg, entry.mm2, entry.value, entry.force) for entry in entries], cell
            wires = [wire for entry in entries for wire in (
                [WireSection(entry.awg[0] if entry.awg else 0, section) for section in entry.mm2] if entry.mm2 else
                [WireSection(gauge, WIRE_AWG_MM2.get(gauge, Decimal(0))) for gauge in range(entry.awg[1], entry.awg[0] + 1)] if entry.awg else [WIRES[0]])]
            row, field = replace(wide, pull_force_min=cell) if force else replace(wide, crimp_height=cell), "pull_force" if force else "crimp_height"
            assert {getattr(resolve_terminal((row,), "T-1", (wire,)).by_section[0], field) for wire in wires} - {""} == {entry.value for entry in entries} - {""}, cell
            seen["ranges"] += any(entry.awg and entry.awg[0] != entry.awg[1] for entry in entries)
            seen["sections"] += any(entry.mm2 for entry in entries)
    assert min(seen.values()) > 100, seen


@pytest.mark.parametrize("seed", SEEDS)
def test_a_wire_takes_its_own_entry_and_one_unknown_piece_takes_every_number_away(seed):
    """Clean cells: a wire of the row takes the entry of its size, a wire outside it a calculated norm or nothing. A cell main reads as a list by size or as one value reads as on main."""
    cells, seen, reasons = Cells(1223 + seed), Counter(), Counter()
    for turn in range(900):
        (height, heights, plain), (force, forces, plain_force) = cells.known(False), cells.known(True)
        upper, uppers, _plain_upper = cells.known(True) if turn % 3 == 0 else ("", [], True)
        listed = any(entry.awg or entry.mm2 for entry in (*forces, *uppers))
        clean = replace(ROW, crimp_height=height, pull_force_min=force, pull_force_max=upper)
        for wire in WIRES:
            [item] = resolve_terminal((clean, LENDER), "T-1", (wire,)).by_section
            own, *pulls = _taken(heights, wire), _taken(forces, wire), _taken(uppers, wire) if uppers else None
            pull = ("–" if listed else " - ").join(dict.fromkeys(entry.value for entry in pulls if entry and entry.value))
            expected = (own.value if own else "", own.force if own and own.force else pull, bool(own and own.value))
            assert (item.crimp_height, item.pull_force, item.found, item.gap) == (*expected, ""), (height, force, upper, wire)
            seen["with an upper force"] += bool(upper and "–" in item.pull_force)
            if plain and plain_force and not (upper and listed):
                assert expected == _on_main(height, force, wire.awg, upper), (height, force, upper, wire)
                seen["as on main"] += 1
            seen["a norm"] += bool(item.crimp_height)
        for wire in OUTSIDE:
            resolution = resolve_terminal((clean, LENDER), "T-1", (wire,))
            [item] = resolution.by_section
            *expected, too_thick = _calculated(heights, forces, wire)
            assert (item.crimp_height, item.pull_force, item.found, item.gap.startswith("провод толще последнего в таблице контакта")) == (*expected, False, too_thick), (height, force, wire)
            assert bool(item.gap) == too_thick
            seen["too thick"] += too_thick
            assert resolution.crimp_height == (expected[0] or (height if not (heights[0].awg or heights[0].mm2) else "")), (height, wire)  # one value for all is still shown, as on main
            seen["calculated"] += bool(expected[0])
        spoiled = [cells.spoiled(cell) if at in ((turn % 3,), (0, 1), (0, 2), (1, 2))[turn % 4] else cell for at, cell in enumerate((height, force, cells.known(True)[0]))]
        for wire in (cells.random.choice(WIRES), *OUTSIDE, NOBODY):
            asked = lambda cells: resolve_terminal((replace(ROW, crimp_height=cells[0], pull_force_min=cells[1], pull_force_max=cells[2]), LENDER), "T-1", (wire,))  # noqa: E731, B023
            resolution, own = asked(spoiled), [_of_one_wire(cell) for cell in spoiled]
            if any(cell.strip() and not left.strip() or cell.count(":") != left.count(":") for cell, left in zip(spoiled, own)) and all(left.strip() for left in own):
                # an entry for several wires among the others: this wire has what it would have without it — its own number or a reason, whatever the words
                without = asked(own)
                assert (_left(resolution), any(_reasons(resolution))) == (_left(without), any(_reasons(without))), (spoiled, wire)
                seen["beside an entry for several"] += bool(_left(resolution))
                if not any(_reasons(resolution)):
                    continue
            [reason] = _reasons(resolution)
            assert reason and _left(resolution) == [], (spoiled, wire, resolution)
            reasons[reason] += 1
    # neither a refusal of everything nor one reason for all
    assert seen["a norm"] > 1500 and seen["as on main"] > 400 and seen["with an upper force"] > 100 and min(seen["calculated"], seen["too thick"]) > 100 and min(reasons[reason] for reason in (FOR_SEVERAL, UNKNOWN_WORDS, UNREAD)) > 100, (seen, reasons)


def test_a_cell_of_any_length_is_read_at_once():
    for cell in ("22 AWG: 1,10; " * 3000, "2" + " " * 20_000 + "x", "1" * 20_000, "1-" * 10_000, "111-" * 5000, "(" * 20_000, "1,10 " * 5000, "к" * 20_000, "кол" + "о" * 20_000 + "2", "22 AWG" + " " * 20_000 + ": 1,10", "1 /" * 7000):
        started = time.perf_counter()
        cell_gap(cell)
        assert time.perf_counter() - started < 3, cell[:20]
