"""Review #1382: the terminal-norm warnings of the ETK builder and the generator's «Проверка» (`tcGenCheck.ts`) share
their words through ONE file, `frontend/src/terminalNormWarnings.json`; the screen builds its patterns from it. This
test fails when the builder's texts drift from that file, and pins the order and texts when one terminal has both a
calculated section and a section with no norm."""

from __future__ import annotations

import json
from pathlib import Path
import re

import pytest

from app.modules.techcards import etk_builder

WORDS = json.loads((Path(__file__).resolve().parents[3] / "frontend" / "src" / "terminalNormWarnings.json")
                   .read_text(encoding="utf-8"))
CALCULATED = "расчётная: вне диапазона производителя, от 22 AWG +10 % — подтвердить на пробных образцах"


def _op() -> dict:
    """One crimp of SYM-001T-P0.6: 0,5 мм² is thicker than the table (calculated), 30 AWG thinner (no norm)."""
    return {"type": "cutWireCrimp", "ep": {"termArt": "SYM-001T-P0.6"}, "terminalNorm": {"bySection": [
        {"section": "30 AWG", "found": False},
        {"section": "0,5 мм² (20 AWG)", "found": False, "crimpHeight": "0,99–1,10", "pullForce": "63,7",
         "crimpHeightFrom": "22 AWG", "crimpHeightNote": CALCULATED, "pullForceNote": "по сечению, как у других контактов JST"},
        {"section": "26 AWG", "found": True, "crimpHeight": "0,80–0,90"}]}}


def test_builder_words_are_the_shared_ones():
    assert (etk_builder.MISSING_TERMINAL_NORM, etk_builder.CALCULATED_TERMINAL_NORM, etk_builder.CALCULATED_TERMINAL_MARK) \
        == (WORDS["missing"], WORDS["calculated"], WORDS["calculatedMark"])


def test_both_warnings_of_one_terminal_in_order_and_each_recognised_by_its_own_screen_pattern():
    warnings = etk_builder._terminal_warnings(_op(), 2, "CUT_WIRE+1crimp")
    assert warnings == [
        "Операция 2 (CUT_WIRE+1crimp): нет нормы терминала SYM-001T-P0.6 для 30 AWG",
        "Операция 2 (CUT_WIRE+1crimp): норма терминала SYM-001T-P0.6 для 0,5 мм² (20 AWG) расчётная, вне диапазона "
        "производителя — высота обжима от 22 AWG +10 %, отрыв по сечению, как у других контактов JST; "
        "подтвердить на пробных образцах"]
    # The screen's patterns (`tcGenCheck.ts`), built from the same words, on the text after «Операция N (…): ».
    missing = re.compile(WORDS["missing"])
    calculated = re.compile(rf"^{WORDS['calculated']}\s+.+\s{WORDS['calculatedMark']}")
    art = re.compile(rf"{WORDS['calculated']}\s+(.+?)\s+для\s")
    tails = [text.split("): ", 1)[1] for text in warnings]
    assert [bool(missing.search(tail)) for tail in tails] == [True, False]
    assert [bool(calculated.search(tail)) for tail in tails] == [False, True]
    assert art.search(warnings[1])[1] == "SYM-001T-P0.6"


def test_thinner_wire_warning_says_minus_ten_percent():
    op = {"type": "cutWireCrimp", "ep": {"termArt": "39000079"}, "terminalNorm": {"bySection": [
        {"section": "1 мм² (18 AWG)", "found": False, "crimpHeight": "1,03–1,12", "pullForce": "68,5",
         "crimpHeightFrom": "16 AWG", "crimpHeightThinner": True,
         "crimpHeightNote": "расчётная: вне диапазона производителя, от 16 AWG −10 % — подтвердить на пробных образцах"}]}}
    assert etk_builder._terminal_warnings(op, 1, "CUT_WIRE+1crimp") == [
        "Операция 1 (CUT_WIRE+1crimp): норма терминала 39000079 для 1 мм² (18 AWG) расчётная, вне диапазона "
        "производителя — высота обжима от 16 AWG −10 %, отрыв из таблицы производителя; "
        "подтвердить на пробных образцах"]


# ── 23.12.2026: why there is no norm, one sentence per reason (`terminalNorm.gaps`, `techcard_build.enrich_terminal_norms`) ──

GAPS = [
    ({"section": "22 AWG", "reason": "no_row", "wires": ["W1"]}, "нет нормы терминала T-1 для 22 AWG — терминала нет в базе"),
    ({"section": "1,5 мм² (16 AWG)", "reason": "ambiguous_row", "wires": ["W1"], "rows": ["НВИ 2,5-4", "НВИ 2.5-4"]},
     "нет нормы терминала T-1 для 1,5 мм² (16 AWG) — в базе несколько строк с этим артикулом: «НВИ 2,5-4», «НВИ 2.5-4»"),
    ({"section": "0,75 мм² (18 AWG)", "reason": "out_of_range", "wires": ["W1"], "range": "1,5–2,5 мм²"},
     "нет нормы терминала T-1 для 0,75 мм² (18 AWG) — вне диапазона производителя 1,5–2,5 мм²"),
    ({"section": "3 мм² (два провода)", "reason": "out_of_range", "wires": ["W1", "W2"], "joint": True, "range": "1,5–2,5 мм²"},
     "нет нормы терминала T-1 для 3 мм² (два провода) — сумма сечений вне диапазона производителя 1,5–2,5 мм² (допуск ±10 %)"),
    ({"section": "0,26 мм² (два провода)", "reason": "out_of_range", "wires": ["W1", "W2"], "joint": True, "nearest": "22 AWG (0,33 мм²)"},
     "нет нормы терминала T-1 для 0,26 мм² (два провода) — сумма сечений отличается от ближайшего сечения строки, 22 AWG (0,33 мм²), больше чем на 10 %"),
    ({"section": "0,4 мм² (два провода)", "reason": "out_of_range", "wires": ["W1", "W2"], "joint": True, "listed": "22+22, 22+20, 20+20 AWG"},
     "нет нормы терминала T-1 для 0,4 мм² (два провода) — производитель даёт нормы только для соединений 22+22, 22+20, 20+20 AWG"),
    ({"section": "22 AWG", "reason": "out_of_range", "wires": ["W1"], "listed": "22+22, 22+20, 20+20 AWG"},
     "нет нормы терминала T-1 для 22 AWG — производитель даёт нормы только для соединений 22+22, 22+20, 20+20 AWG"),
    ({"section": "20 AWG", "reason": "no_value", "wires": ["W1"]}, "нет нормы терминала T-1 для 20 AWG — в строке базы она не заполнена"),
    ({"section": "1 мм² (18 AWG)", "reason": "no_entry", "wires": ["W1"]},
     "нет нормы терминала T-1 для 1 мм² (18 AWG) — в строке нет значения для этого сечения"),
    ({"section": "0,24 мм² (два провода)", "reason": "ambiguous_entry", "wires": ["W1", "W2"], "joint": True, "nearest": "0,2 мм², 0,288 мм²"},
     "нет нормы терминала T-1 для 0,24 мм² (два провода) — в базе разные нормы, одинаково близкие к нему: 0,2 мм², 0,288 мм²"),
    ({"section": "1,5 мм² (16 AWG)", "reason": "no_range", "wires": ["W1"]}, "нет нормы терминала T-1 для 1,5 мм² (16 AWG) — диапазон в строке не заполнен"),
    ({"section": "", "reason": "no_section", "wires": ["Жгут"]}, "нет нормы терминала T-1 для «Жгут» — сечение провода не определено"),
    ({"section": "", "reason": "no_section", "wires": ["Жгут"], "joint": True}, "нет нормы терминала T-1 для соединения проводов — сечение не определено: «Жгут»"),
    ({"section": "", "reason": "section_from_name", "wires": ["ВВГ 2x1,5"], "proposed": "1,5 мм²"},
     "нет нормы терминала T-1 для «ВВГ 2x1,5» — сечения провода нет в базе, в названии 1,5 мм²: внесите его в строку провода"),
    ({"section": "", "reason": "section_from_name", "wires": ["ВВГ 2x1,5"], "proposed": "1,5 мм²", "joint": True},
     "нет нормы терминала T-1 для соединения проводов — сечения «ВВГ 2x1,5» нет в базе, в названии 1,5 мм²: внесите его в строку провода"),
    ({"section": "", "reason": "section_unconfirmed", "wires": ["Жгут"]},
     "сечение провода «Жгут» не подтверждено базой — норма терминала T-1 по строке без сечения"),
    ({"section": "", "reason": "pairing_unknown", "wires": ["A", "B", "C", "D", "E", "F"], "joint": True},
     "нет нормы терминала T-1 для соединения проводов — не указано, какие из них в одном терминале: «A», «B», «C», «D» и ещё 2"),
    ({"section": "", "reason": "pairing_differs", "wires": ["A", "B"], "joint": True},
     "нет нормы терминала T-1 для соединения проводов — на листе и по контактам они сведены по-разному: «A», «B»"),
]


def _told(*gaps: dict, rows: tuple[dict, ...] = ()) -> list[str]:
    op = {"type": "prsTerm", "ep": {"termArt": "T-1"}, "terminalNorm": {"bySection": [*rows], "gaps": [*gaps]}}
    return etk_builder._terminal_warnings(op, 2, "PRS_X")


@pytest.mark.parametrize(("gap", "text"), GAPS)
def test_every_reason_is_one_sentence_and_the_screen_recognises_it(gap, text):
    row = {"section": gap["section"], "found": False}
    assert _told(gap, rows=(row,) if gap["section"] or gap.get("joint") else ()) == [f"Операция 2 (PRS_X): {text}"]
    if gap["reason"] != "section_unconfirmed":  # a number is there: no «нет нормы»
        assert re.search(WORDS["missing"], text) and re.search(rf"{WORDS['missing']}\s+(.+?)\s+для\s", text)[1] == "T-1"


def test_no_reason_of_the_norm_lookup_is_left_without_words():
    from app.modules.references import technology
    reasons = {value for name, value in vars(technology).items() if name in (
        "NO_ROW", "AMBIGUOUS_ROW", "OUT_OF_RANGE", "NO_VALUE", "NO_ENTRY", "AMBIGUOUS_ENTRY", "NO_RANGE", "NO_SECTION", "SECTION_FROM_NAME", "SECTION_UNCONFIRMED", "PAIRING_UNKNOWN", "PAIRING_DIFFERS")}
    assert len(reasons) == 12 and reasons == {gap["reason"] for gap, _text in GAPS}


def test_sections_with_one_reason_share_a_sentence_and_the_untold_ones_keep_the_old_line():
    span = "28–22 AWG (0,08–0,33 мм²)"
    gaps = [{"section": section, "reason": "out_of_range", "wires": ["W"], "range": span} for section in ("30 AWG", "32 AWG")]
    rows = tuple({"section": section, "found": False} for section in ("30 AWG", "32 AWG", "20 AWG", "18 AWG"))
    assert _told(*gaps, {"section": "18 AWG", "reason": "from_the_future", "wires": ["W"]}, rows=rows) == [
        "Операция 2 (PRS_X): нет нормы терминала T-1 для 20 AWG, 18 AWG",  # a reason the document does not say, or not known here
        f"Операция 2 (PRS_X): нет нормы терминала T-1 для 30 AWG, 32 AWG — вне диапазона производителя {span}"]
    many = [{"section": section, "reason": "no_entry", "wires": ["W"]} for section in ("26 AWG", "24 AWG")]
    assert _told(*many) == ["Операция 2 (PRS_X): нет нормы терминала T-1 для 26 AWG, 24 AWG — в строке нет значения для этих сечений"]
    # Both ends of a cut with one terminal and one reason: said once.
    norm = {"bySection": [rows[0]], "gaps": gaps[:1]}
    both = {"type": "cutWireCrimp", "ep": {"termArt": "T-1"}, "epB": {"termArt": "T-1"}, "terminalNorm": norm, "terminalNormB": norm}
    assert len(etk_builder._terminal_warnings(both, 2, "X")) == 1
    assert len(etk_builder._terminal_warnings({**both, "epB": {"termArt": "T-2"}}, 2, "X")) == 2


def test_the_same_missing_norms_are_known_in_any_words():
    old = "Операция 2 (X): нет нормы терминала A для 30 AWG, 0,35 мм² (22 AWG); Операция 2 (X): нет нормы терминала B 1,5 для 30 AWG"
    new = ["Операция 2 (X): нет нормы терминала A для 0,35 мм² (22 AWG) — в строке нет значения для этого сечения",
           "Операция 2 (X): нет нормы терминала A для 30 AWG — вне диапазона производителя 28–24 AWG (0,08–0,2 мм²)",
           "Операция 2 (X): нет нормы терминала B 1,5 для 30 AWG — терминала нет в базе"]
    a, b = "Операция 2 (X): нет нормы терминала A", "Операция 2 (X): нет нормы терминала B 1,5"
    assert etk_builder.missing_norms([old]) == etk_builder.missing_norms(new) == {(a, "30 AWG"), (a, "0,35 мм² (22 AWG)"), (b, "30 AWG")}
    # One more wire of the same terminal, another operation: another missing norm (review of #1622).
    assert etk_builder.missing_norms([f"{a} для соединения проводов — не указано, какие из них в одном терминале: «W»"]) == {(a, "соединения проводов")}
    assert etk_builder.missing_norms(["Операция 3 (X): нет нормы терминала A", "Операция 2 (X): не задана норма времени"]) == {
        ("Операция 3 (X): нет нормы терминала A", "")}
