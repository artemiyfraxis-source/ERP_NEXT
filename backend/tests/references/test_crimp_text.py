from pathlib import Path
from time import perf_counter

import pytest

from app.modules.references.load_mirror import BUNDLED_MIRROR
from app.modules.references.technology import (
    crimp_entry,
    normalize_crimp_text as norm,
    normalize_terminal_fields,
    parse_crimp_profiles,
    parse_mirror_rows,
)


def test_normalize_writes_one_canonical_format():
    assert norm("28 AWG: 0,52 - 0,58\n26 AWG: 0,56 - 0,62") == "28 AWG: 0,52–0,58; 26 AWG: 0,56–0,62"
    assert norm("30 AWG: 5.9 28 AWG: 10  26 AWG: 20") == "30 AWG: 5,9; 28 AWG: 10; 26 AWG: 20"
    assert norm("28-24 AWG: 0,55 - 0,70") == "28–24 AWG: 0,55–0,70"
    assert norm("26 AWG: 0,60-0,70 \\n24 AWG: 0,65-0,75 ") == "26 AWG: 0,60–0,70; 24 AWG: 0,65–0,75"
    assert norm("9,8–19,6") == "9,8–19,6" and norm("") == "" and norm(None) == ""
    assert norm("single-wire-seal 964971-1, insulation-Ø 1,2 - 1,6 мм") == "single-wire-seal 964971-1, insulation-Ø 1,2–1,6 мм"


def test_a_label_is_never_cut_in_two():
    """The form of the «Терминалы» screen saves what it shows: «22 +; 20 AWG: …» would be a norm of ONE 20 AWG wire (review of #1622)."""
    for written in ("22 + 20 AWG: 1,05-1,15", "22 +20 AWG: 1,05 - 1,15", "22+20 AWG : 1.05–1.15"):
        assert norm(written) == "22+20 AWG: 1,05–1,15" and parse_crimp_profiles(written) == parse_crimp_profiles(norm(written)) == ()
    assert norm("22 + 22 + 22 AWG: 1,3 20 AWG: 0,9") == "22+22+22 AWG: 1,3; 20 AWG: 0,9"
    assert norm("28 - 24 AWG: 0,55 - 0,70") == "28–24 AWG: 0,55–0,70"
    assert [(p.awg_high, p.awg_low, p.height) for p in parse_crimp_profiles("28 - 24 AWG: 0,55 22 AWG: 0,7")] == [(28, 24, "0,55"), (22, 22, "0,7")]
    assert norm("сдвоенный провод 1,0 + 0,5 мм²: 1,52 ± 0,05") == "сдвоенный провод 1,0+0,5 мм²: 1,52 ± 0,05"


def test_an_entry_ends_with_its_value_and_never_after_a_word():
    """«…; сдвоенный провод; 22 AWG: 1,10» saved by the form would be a norm of ONE 22 AWG wire (review of #1622, round 4)."""
    for words in ("сдвоенный провод 22 AWG", "2 x 22 AWG", "два провода 22 AWG", "провод ПВХ 22 AWG", "для 22 AWG", "22 AWG + 22 AWG", "сдвоенный провод 24–22 AWG"):
        for cell in (f"24 AWG: 0,85; {words}: 1,10", f"{words}: 1,10"):
            assert norm(cell) == cell and [p.awg_low for p in parse_crimp_profiles(cell)] == [24] * cell.startswith("24")
    # Glued with a space: cut after a whole value where a size follows; before words it stays as it is — they may belong to either side.
    for value in ("0,85", "0,85–0,95", "0,85 ± 0,05", "0,85–0,95 (15 Н)", "0,85 мм", "—", "макс. 0,85", "1,0 (UL1061) / 1,1 (UL1007)", "0,85 x 1,2"):
        for label in ("22 AWG", "24–22 AWG", "0,5 мм²", "22 AWG (2 провода)", "22+20 AWG"):
            assert norm(f"26 AWG: {value} {label}: 1,1") == f"26 AWG: {value}; {label}: 1,1"
        for label in ("2 x 22 AWG", "сдвоенный провод 22 AWG", "2 провода по 0,5 мм²", "медный 22 AWG"):
            assert norm(f"26 AWG: {value} {label}: 1,1") == f"26 AWG: {value} {label}: 1,1"
    for value in ("0,85 медный", "0,85 реф.", "0,85 2"):  # not a whole value: one entry, as the sheet has it
        assert [p.awg_low for p in parse_crimp_profiles(f"24 AWG: {value} 22 AWG: 1,1")] == [24] and ";" not in norm(f"24 AWG: {value} 22 AWG: 1,1")
    # Cut by a line break — or by this form before: the entry goes on.
    assert norm("22 +\n20 AWG: 1,1; 2 x; 24 AWG: 0,9; 18 AWG: 1,3; (2 провода)") == "22+20 AWG: 1,1; 2 x 24 AWG: 0,9; 18 AWG: 1,3 (2 провода)"
    assert norm("для 2\nпроводов: 22 AWG: 1,1\n22\n+20 AWG: 1,2\nx2") == "для 2 проводов: 22 AWG: 1,1; 22+20 AWG: 1,2 x2"
    assert norm("22 AWG: 8\nпровод ПВХ\n20 AWG: 9; 18 AWG:; 16 AWG: 1,1") == "22 AWG: 8; провод ПВХ; 20 AWG: 9; 18 AWG:; 16 AWG: 1,1"  # a value, and a line of words
    assert norm("Обжим: 2 x 2,5 мм²: 1,1, 24 AWG: 0,85. 22 AWG: 1,2") == "Обжим: 2 x 2,5 мм²: 1,1; 24 AWG: 0,85; 22 AWG: 1,2"


def test_a_line_break_inside_a_pair_or_a_count_is_mended_and_a_footnote_stays_a_line():
    for written, shown in (
        ("22 /\n20 AWG: 1,1", "22 / 20 AWG: 1,1"), ("22\n& 20 AWG: 1,1", "22 & 20 AWG: 1,1"), ("22 AWG и\n22 AWG: 1,1", "22 AWG и 22 AWG: 1,1"), ("AWG 22\n+ AWG 20: 1,1", "AWG 22 + AWG 20: 1,1"),
        ("2\nкабеля 22 AWG: 1,1", "2 кабеля 22 AWG: 1,1"), ("2\nв 1: 22 AWG: 1,1", "2 в 1: 22 AWG: 1,1"), ("2 в\n1: 22 AWG: 1,1", "2 в 1: 22 AWG: 1,1"), (">1\nпровода 22 AWG: 1,1", ">1 провода 22 AWG: 1,1"),
        ("24 AWG: 0,9 22\n+ 20 AWG: 1,1", "24 AWG: 0,9; 22+20 AWG: 1,1"), ("24 AWG: 0,9 22 AWG\nи 20 AWG: 1,1", "24 AWG: 0,9; 22 AWG и 20 AWG: 1,1"), ("22 AWG: 1,1\nx\n2", "22 AWG: 1,1 x 2"),
        ("Более\nодного провода:\n22 AWG: 1,1", "Более одного провода:; 22 AWG: 1,1"), ("24 AWG: 0,9 более\nодного провода", "24 AWG: 0,9 более одного провода"),
        # Two whole entries, a footnote, a line of words: each on its own.
        ("22 AWG: 1,1 и\n20 AWG: 1,2", "22 AWG: 1,1 и; 20 AWG: 1,2"), ("22 AWG: 1,1\nи 20 AWG: 1,2", "22 AWG: 1,1; и 20 AWG: 1,2"), ("22 AWG: 1,1*\n(1) для двух проводов", "22 AWG: 1,1*; (1) для двух проводов"),
        ("30 AWG: 5*\n28 AWG: 9\n* справочно", "30 AWG: 5*; 28 AWG: 9; * справочно"), ("22 AWG: 1,1 2 x\nпровод ПВХ", "22 AWG: 1,1 2 x; провод ПВХ"),
        ("22 AWG: 1,1*\n* для 2 x\n20 AWG: 1,2", "22 AWG: 1,1*; * для 2 x; 20 AWG: 1,2"), ("22 AWG: 8\nпровода ПВХ\n20 AWG: 9", "22 AWG: 8; провода ПВХ; 20 AWG: 9"), ("22 AWG: не более\n1,1", "22 AWG: не более; 1,1"),
    ):
        assert norm(written) == norm(shown) == shown
    # A sign of a footnote on a force of one digit is no times sign: both are read, as on main.
    assert [(p.awg_low, p.height) for p in parse_crimp_profiles("30 AWG: 5*\n28 AWG: 9\n* справочно")] == [(30, "5*"), (28, "9")]


@pytest.mark.parametrize("cell", [
    ": " + "1/" * 400, ": " + "1 - " * 400, ": 1" + " (a)" * 400, ": —" * 400, ":" + " " * 4000 + "1", "22 AWG " * 400, "22 + " * 400, "2 x " * 400, "сдвоенный провод " * 400,
    "24 AWG: 0,85 сдвоенный провод 2 x 22 AWG " * 200, ": 1 " + "сдвоенный 2 x " * 400,
], ids=lambda cell: f"{cell[:12]!r} × {len(cell)}")
def test_a_long_cell_is_read_at_once(cell):
    """«1/1/1/…» of 25 numbers hung the first version of the reader: a request of the «Терминалы» form would have stopped the server."""
    started = perf_counter()
    norm(cell), parse_crimp_profiles(cell), crimp_entry(cell, 22)
    assert perf_counter() - started < 2


def test_terminal_fields_are_normalized_only_in_the_crimp_columns():
    fields = {"Высота обжима проводника , мм": "22 AWG: 0,66 - 0,72", "Усилие обрыва контакта, N": "30 AWG: 5,9 28 AWG: 10",
              "Источник высоты обжима": "Table 1 - 2", "terCrimpHeight": "0,85 - 0,90"}
    out = normalize_terminal_fields(fields)
    assert out["Высота обжима проводника , мм"] == "22 AWG: 0,66–0,72"
    assert out["Усилие обрыва контакта, N"] == "30 AWG: 5,9; 28 AWG: 10"
    assert out["terCrimpHeight"] == "0,85–0,90" and out["Источник высоты обжима"] == "Table 1 - 2"


def test_every_mirror_value_keeps_its_profiles():
    rows = parse_mirror_rows((Path(BUNDLED_MIRROR) / "БД.ТЕР.tsv").read_text(encoding="utf-8"))
    columns = [i for i, name in enumerate(rows[0]) if name.lower().startswith(("высота обжима", "усилие обрыва"))]
    assert len(columns) == 3
    seen = 0
    for row in rows[1:]:
        for i in columns:
            raw = row[i] if i < len(row) else ""
            text = norm(raw)
            assert norm(text) == text  # idempotent
            before, after = parse_crimp_profiles(raw), parse_crimp_profiles(text)
            # the same AWG ranges in the same order; the values differ only in how their ranges are written
            assert [(p.awg_high, p.awg_low, norm(p.height), p.pull_force) for p in before] == \
                [(p.awg_high, p.awg_low, p.height, p.pull_force) for p in after], raw
            seen += len(before)
    assert seen > 100
