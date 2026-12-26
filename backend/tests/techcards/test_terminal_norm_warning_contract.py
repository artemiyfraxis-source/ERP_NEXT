"""Review #1382: the terminal-norm warnings of the ETK builder and the generator's «Проверка» (`tcGenCheck.ts`) share
their words through ONE file, `frontend/src/terminalNormWarnings.json`; the screen builds its patterns from it. This
test fails when the builder's texts drift from that file, and pins the order and texts when one terminal has both a
calculated section and a section with no norm."""

from __future__ import annotations

import json
from pathlib import Path
import re

from app.modules.references import technology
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
    assert (etk_builder.MISSING_TERMINAL_NORM, etk_builder.CALCULATED_TERMINAL_NORM, etk_builder.CALCULATED_TERMINAL_MARK, etk_builder.SUMMED_TERMINAL_MARK) \
        == (WORDS["missing"], WORDS["calculated"], WORDS["calculatedMark"], WORDS["summedMark"])
    assert technology.summed_height_note("1,04").startswith(f"{etk_builder.SUMMED_TERMINAL_MARK} 1,04 мм²")


def test_a_height_for_the_copper_of_several_wires_is_told_once_per_contact_and_the_screen_knows_it():
    """Several wires in one contact, no entry of the base names them (coordinator 26.12.2026): the number is there, to be confirmed on samples — a warning of its own, whatever stands beside."""
    note = technology.summed_height_note("1,04")
    rows = [{"section": "2×20 AWG", "found": True, "crimpHeight": "1,30", "crimpHeightSum": "1,04", "crimpHeightNote": note}, {"section": "20 AWG", "found": True, "crimpHeight": "1,00"},
            {"section": "22 AWG", "found": False}]
    end = {"termArt": "SYM-001T-P0.6"}
    warnings = etk_builder._terminal_warnings({"type": "cutWireCrimp", "ep": end, "epB": end, "terminalNorm": {"bySection": rows}, "terminalNormB": {"bySection": rows}}, 2, "PRS")
    assert warnings == ["Операция 2 (PRS): нет нормы терминала SYM-001T-P0.6 для 22 AWG",
                        "Операция 2 (PRS): норма терминала SYM-001T-P0.6 для 2×20 AWG по сумме сечений 1,04 мм² — подтвердить на пробных образцах"]
    summed = re.compile(rf"^{WORDS['calculated']}\s+.+\s{WORDS['summedMark']}")  # `SUMMED_NORM` of `tcGenCheck.ts`
    calculated = re.compile(rf"^{WORDS['calculated']}\s+.+\s{WORDS['calculatedMark']}")
    tail = warnings[1].split("): ", 1)[1]
    assert summed.search(tail) and not calculated.search(tail) and re.search(rf"{WORDS['calculated']}\s+(.+?)\s+для\s", tail)[1] == "SYM-001T-P0.6"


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


def test_the_reason_of_a_cell_that_is_not_for_one_wire_is_told_and_the_screen_still_knows_the_warning():
    """One warning per terminal and reason, apart from the sections the base simply has no norm for; both ends of one terminal say it once."""
    words, several = "в ячейке есть слова, которые нельзя отнести к одному проводу — значение не взято", "в ячейке есть запись о нескольких проводах в контакте — для одного провода значение не взято"
    rows = [{"section": "30 AWG", "found": False}, {"section": "24 AWG", "found": False, "gap": words}, {"section": "22 AWG", "found": False, "gap": words},
            {"section": "20 AWG", "found": False, "gap": several}, {"section": "26 AWG", "found": True, "crimpHeight": "0,80"}]
    end = {"termArt": "SYM-001T-P0.6"}
    op = {"type": "cutWireCrimp", "ep": end, "epB": end, "terminalNorm": {"bySection": rows}, "terminalNormB": {"bySection": rows}}
    warnings = etk_builder._terminal_warnings(op, 2, "CUT_WIRE+2crimp")
    head = "Операция 2 (CUT_WIRE+2crimp): нет нормы терминала SYM-001T-P0.6 для"
    assert warnings == [f"{head} 30 AWG", f"{head} 24 AWG, 22 AWG: {words}", f"{head} 20 AWG: {several}"]
    unknown = etk_builder._terminal_warnings({**op, "epB": None, "terminalNorm": {"bySection": [], "gap": several}}, 2, "PRS")
    assert unknown == [f"Операция 2 (PRS): нет нормы терминала SYM-001T-P0.6 для провода неизвестного сечения: {several}"]
    art = re.compile(rf"{WORDS['missing']}\s+(.+?)\s+для\s")  # `NO_NORM_ART` of `tcGenCheck.ts`: «Открыть терминал…»
    calculated = re.compile(rf"^{WORDS['calculated']}\s+.+\s{WORDS['calculatedMark']}")
    for text in (*warnings, *unknown):
        tail = text.split("): ", 1)[1]
        assert re.search(WORDS["missing"], tail) and art.search(tail)[1] == "SYM-001T-P0.6" and not calculated.search(tail)


def test_the_warning_names_the_rows_when_the_base_has_several_for_the_article():
    """No row is taken then (`technology.SeveralTerminals`): the technologist must not look for a missing one. The generator still knows the warning."""
    norm = {"bySection": [{"section": "1,5 мм² (16 AWG)", "found": False}]}
    several = etk_builder._terminal_warnings({"type": "prsTerm", "ep": {"termArt": "43030 0001"}, "terminalNorm": {**norm, "rivals": ["43030-0001", "430300001"]}}, 1, "PRS")
    assert several == ["Операция 1 (PRS): нет нормы терминала 43030 0001 для 1,5 мм² (16 AWG): в базе несколько строк с этим артикулом — «43030-0001», «430300001»"]
    assert re.search(rf"{WORDS['missing']}\s+(.+?)\s+для\s", several[0])[1] == "43030 0001"
    assert etk_builder._terminal_warnings({"type": "prsTerm", "ep": {"termArt": "43030 0001"}, "terminalNorm": norm}, 1, "PRS") == ["Операция 1 (PRS): нет нормы терминала 43030 0001 для 1,5 мм² (16 AWG)"]


def test_the_warning_of_end_b_stands_though_the_text_of_end_a_has_its_article():
    """The rows named for end А are articles too, and «…P0.6» stands inside «…P0.6(N)»: main looked for the article of end В anywhere in the text and left its warning out."""
    row, code = {"section": "22 AWG", "found": False}, "CUT_WIRE+2crimp"
    def told(one: str, two: str, **norm) -> list[str]:
        return etk_builder._terminal_warnings({"type": "cutWireCrimp", "ep": {"termArt": one}, "epB": {"termArt": two},
                                               "terminalNorm": {"bySection": [row], **norm}, "terminalNormB": {"bySection": [row]}}, 2, code)
    head = f"Операция 2 ({code}): нет нормы терминала"
    assert told("43030 0001", "43030-0001", rivals=["43030-0001", "430300001"]) == [
        f"{head} 43030 0001 для 22 AWG: в базе несколько строк с этим артикулом — «43030-0001», «430300001»; {head} 43030-0001 для 22 AWG"]
    assert told("SYM-001T-P0.6(N)", "SYM-001T-P0.6") == [f"{head} SYM-001T-P0.6(N) для 22 AWG; {head} SYM-001T-P0.6 для 22 AWG"]
    assert told("SYM-001T-P0.6", "SYM-001T-P0.6") == [f"{head} SYM-001T-P0.6 для 22 AWG"]  # one terminal on both ends: once, as before


def test_thinner_wire_warning_says_minus_ten_percent():
    op = {"type": "cutWireCrimp", "ep": {"termArt": "39000079"}, "terminalNorm": {"bySection": [
        {"section": "1 мм² (18 AWG)", "found": False, "crimpHeight": "1,03–1,12", "pullForce": "68,5",
         "crimpHeightFrom": "16 AWG", "crimpHeightThinner": True,
         "crimpHeightNote": "расчётная: вне диапазона производителя, от 16 AWG −10 % — подтвердить на пробных образцах"}]}}
    assert etk_builder._terminal_warnings(op, 1, "CUT_WIRE+1crimp") == [
        "Операция 1 (CUT_WIRE+1crimp): норма терминала 39000079 для 1 мм² (18 AWG) расчётная, вне диапазона "
        "производителя — высота обжима от 16 AWG −10 %, отрыв из таблицы производителя; "
        "подтвердить на пробных образцах"]
