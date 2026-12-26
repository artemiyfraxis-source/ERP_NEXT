"""A crimp whose contact has a cell that is not for one wire (`technology.cell_gap`): from the base to the card — the common fields, the rows by size, the lines of
the contacts, the steps — there is the reason and not one number, with BOTH cells filled (coordinator 23.12.2026). And what a card shows of a cell of every shape the base
has, for a wire of an entry, between two of them, thinner and thicker than all; and of two wires in one contact — what main shows (coordinator 25.12.2026).

`frontend/src/__fixtures__/crimpGapOperations.json` is what the builder makes of two of these cards: the screen's test draws the sheet from it
(`etkDrawCrimpGap.test.ts`). Written so: PYTHONPATH=. python -m tests.workflows.test_techcard_build_crimp_gaps"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import re

import pytest

from app.modules.references.technology import FOR_SEVERAL, UNKNOWN_WORDS, UNREAD, TerminalRecord
from app.modules.techcards.etk_builder import build_etk
from app.modules.techcards.operation_cards import parse_operation_library
from app.workflows.techcard_build import enrich_terminal_norms

ROOT = Path(__file__).resolve().parents[2]
CARDS = parse_operation_library(json.loads((ROOT / "data" / "techcard-library.json").read_text(encoding="utf-8"))["templates"])
TEMPLATES = {"PRS_TERMINAL_auto": "prs-terminal-auto-опрессовка-терминалов", "CUT_WIRE+2crimp": "cut-wire-2crimp-автомат-резка-опрессовка"}
FIXTURE = ROOT.parent / "frontend" / "src" / "__fixtures__" / "crimpGapOperations.json"
# Every number of the cells is met nowhere else in a card; a calculated one (±10 %) would begin like none of them, so the fields are looked at one by one too.
HEIGHT, FORCE = "24 AWG: 7,123; 22 AWG: 7,456", "24 AWG: 71,3; 22 AWG: 72,9"
NUMBERS = re.compile(r"7,123|7,456|71,3|72,9|6,41|7,84|8,2")
CLEAN = TerminalRecord(article="T-1", maker="JST", applicator="A7", strip="2,5", awg_from="28", awg_to="22", crimp_height=HEIGHT, pull_force_min=FORCE)
OTHER = TerminalRecord(article="L-1", maker="JST", applicator="A8", strip="3,5", awg_from="28", awg_to="16", crimp_height="22 AWG: 1,05", pull_force_min="22 AWG: 49; 20 AWG: 63,7")
# A cell that is not for one wire, and why. The first ones passed as one wire's through the list of words of round 7 (#1622).
HELD = {
    "2 медных провода: 22 AWG: 7,456": UNKNOWN_WORDS, "2-ух проводов: 22 AWG: 7,456": UNKNOWN_WORDS, "по сумме сечений: 22 AWG: 7,456": FOR_SEVERAL, "sum: 22 AWG: 7,456": UNKNOWN_WORDS,
    "Двой-\nной обжим: 22 AWG: 7,456": FOR_SEVERAL, "22 AWG: 7,456 (+ 20 AWG)": FOR_SEVERAL, "22 AWG: 7,123; сдвоенный 22 AWG: 7,456": FOR_SEVERAL, "22+22 AWG: 7,456": FOR_SEVERAL,
    "22 AWG: 7,456 (лужёный)": UNKNOWN_WORDS, "2 22 AWG: 7,456": UNREAD, "22 AWG: 7,123\n7,456": UNREAD,
}


def _operation(kind: str, *wires: str, article: str = "T-1", code: str = "PRS_TERMINAL_auto", **more) -> dict:
    end = {"termArt": article, "termName": "Контакт SM"}
    return {"type": kind, "opNum": code, "templateId": TEMPLATES[code], "side": "A", "ep": end, "wires": [{"art": wire, "name": wire, "qty": 1, "length": 100} for wire in wires], **more}


def _document(records, *operations: dict) -> dict:
    return build_etk(enrich_terminal_norms({"ops": [deepcopy(operation) for operation in operations]}, records, {"0.5": 20}), CARDS)


def _shown(document: dict) -> str:
    """Everything of the card but its inputs: the operations as they are drawn and printed."""
    return json.dumps(document["operations"], ensure_ascii=False)


def _checks(document: dict) -> list[str]:
    """What the operator measures: the tolerance of the steps «высота опрессовки» and «Pull-test»."""
    steps = document["operations"][0]["card"]["steps"]
    found = [step["tolerance"] for word in ("ысоту опрессовки", "Pull-test") for step in steps if step["kind"] == "Контроль" and word in step["text"]]
    assert len(found) == 2, steps
    return found


def _row(place: str, cell: str) -> TerminalRecord:
    return replace(CLEAN, **{place: cell if place == "crimp_height" else cell.replace("7,456", "72,9").replace("7,123", "71,3")})


def test_the_card_of_a_contact_for_one_wire_shows_both_its_numbers():
    document = _document([CLEAN, OTHER], _operation("prsTerm", "UL1007 22 AWG"))
    fields = document["operations"][0]["fields"]
    assert (fields["crimpHeight"], fields["pullForce"], _checks(document)) == ("7,456", "72,9", ["7,456 мм", "72,9 Н"]) and "gap" not in _shown(document)
    assert {"7,456", "72,9"} == set(NUMBERS.findall(_shown(document)))
    assert not [text for text in document["warnings"] if "терминала" in text]


@pytest.mark.parametrize(("cell", "reason"), HELD.items())
@pytest.mark.parametrize("place", ["crimp_height", "pull_force_min", "pull_force_max"])
def test_the_card_says_the_reason_and_shows_no_number_of_either_cell(place, cell, reason):
    """22 AWG is listed, 20 AWG is thicker than the table: main printed the first from the cell and calculated the second with the force of another contact."""
    empty = _document([replace(CLEAN, crimp_height="", pull_force_min="")], _operation("prsTerm", "UL1007 22 AWG"))
    for wire, section in (("UL1007 22 AWG", "22 AWG"), ("UL1007 20 AWG", "20 AWG")):
        document = _document([_row(place, cell), OTHER], _operation("prsTerm", wire))
        fields = document["operations"][0]["fields"]
        assert (fields["crimpHeight"], fields["pullForce"], fields["applicator"]) == ("", "", "A7")
        assert fields["crimpBySection"] == [{"section": section, "crimpHeight": "", "pullForce": "", "applicator": "A7" if section == "22 AWG" else "", "rangeOnly": False, "found": False,
                                             "wires": [wire], "strip": "2,5" if section == "22 AWG" else "", "gap": reason}]
        assert [(end["crimpHeight"], end["pullForce"], {key for key in end if key.endswith("Note")}) for end in fields["crimpEnds"]] == [("", "", set())]
        assert _checks(document) == _checks(empty) == ["", "Н"]  # as of a contact whose cells are empty: the sheet shows «не задано»
        assert NUMBERS.findall(_shown(document)) == [] and "63,7" not in _shown(document)
        assert [text for text in document["warnings"] if "терминала" in text] == [f"Операция 1 (PRS_TERMINAL_auto): нет нормы терминала T-1 для {section}: {reason}"]


@pytest.mark.parametrize(("low", "wire", "force"), [("", "UL1007 22 AWG", "72,9"), ("61,5", "UL1007 22 AWG", "61,5–72,9"), ("", "UL1007 16 AWG", ""), ("61,5", "UL1007 16 AWG", "61,5")])
def test_the_upper_force_of_a_card_is_that_of_its_wire(low, wire, force):
    """«Усилие до» by sizes: the sheet and its steps had the whole list, for a wire outside the row as well (second review of #1691)."""
    document = _document([replace(CLEAN, pull_force_min=low, pull_force_max="24 AWG: 71,3; 22 AWG: 72,9"), OTHER], _operation("prsTerm", wire))
    fields = document["operations"][0]["fields"]
    assert (fields["pullForce"], _checks(document)[1], "71,3" in _shown(document)) == (force, f"{force} Н".strip(), False)
    assert [end["pullForce"] for end in fields["crimpEnds"]] == [force if wire == "UL1007 22 AWG" else ""]


def test_a_wire_of_unknown_section_gets_the_reason_instead_of_the_text_of_the_cell():
    """Main printed the whole cell of the first row for it, and no warning told of it."""
    records = [TerminalRecord(article="T-1", applicator="A7", awg_from="28", awg_to="22", crimp_height="сдвоенный провод: 7,456", pull_force_min="72,9"), OTHER]
    document = _document(records, _operation("prsTerm", "Провод без сечения"))
    fields = document["operations"][0]["fields"]
    assert (fields["crimpHeight"], fields["pullForce"], NUMBERS.findall(_shown(document))) == ("", "", [])
    assert [text for text in document["warnings"] if "терминала" in text] == [f"Операция 1 (PRS_TERMINAL_auto): нет нормы терминала T-1 для провода неизвестного сечения: {FOR_SEVERAL}"]


def test_of_two_wires_and_two_ends_only_the_one_with_a_reason_is_without_a_number():
    held = _row("pull_force_min", "24 AWG: 71,3; 22 AWG: 72,9 (2 провода)")
    both_ends = _operation("cutWireCrimp", "UL1007 22 AWG", article="L-1", code="CUT_WIRE+2crimp", epB={"termArt": "T-1", "termName": "Контакт SM"}, bothSides=True)
    document = _document([held, OTHER], both_ends)
    fields = document["operations"][0]["fields"]
    assert (fields["crimpHeight"], fields["pullForce"]) == ("1,05 (А) / не задано (В)", "49 (А) / не задано (В)")
    assert [(end["art"], end["crimpHeight"], end["pullForce"]) for end in fields["crimpEnds"]] == [("L-1", "1,05", "49"), ("T-1", "", "")]
    assert NUMBERS.findall(_shown(document)) == []
    # Two rows of one contact: the thin wire has its norm, the thick one the reason — the common value says whose it is.
    thin = TerminalRecord(article="T-2", applicator="A7", awg_from="28", awg_to="24", crimp_height="24 AWG: 7,123", pull_force_min="24 AWG: 71,3")
    thick = TerminalRecord(article="T-2", applicator="A7", awg_from="22", awg_to="18", crimp_height="22 AWG: 7,456 для двух", pull_force_min="22 AWG: 72,9")
    document = _document([thin, thick], _operation("prsTerm", "UL1007 24 AWG", "UL1007 22 AWG", article="T-2"))
    fields = document["operations"][0]["fields"]
    assert (fields["crimpHeight"], fields["pullForce"]) == ("24 AWG: 7,123", "24 AWG: 71,3")
    assert [(end["section"], end["crimpHeight"], end["pullForce"]) for end in fields["crimpEnds"]] == [("24 AWG", "7,123", "71,3"), ("22 AWG", "", "")]
    assert set(NUMBERS.findall(_shown(document))) == {"7,123", "71,3"}


def test_no_norm_is_calculated_from_another_row_that_is_not_for_one_wire():
    """The row of 0,5 мм² lists 24 AWG alone; the other row of the contact is for two wires — main printed its 1,10 +10 % (review of #1691)."""
    own = TerminalRecord(article="T-3", maker="JST", applicator="A7", mm2_from="0,2", mm2_to="0,5", crimp_height="24 AWG: 0,80")
    for other, height, answer in (("22 AWG: 1,10 (2 провода)", "", FOR_SEVERAL), ("22 AWG: 1,10", "1,21", "расчётная")):
        assert _answer([own, replace(own, mm2_from="", mm2_to="", crimp_height=other), OTHER], "НВ4 0,5", article="T-3")[::2] == (height, answer)


def _answer(records, wire: str, article: str = "T-1") -> tuple[str, str, str]:
    """(height, force, «норма» / «расчётная» / «нет нормы» / the reason) as the card of one wire says it."""
    document = _document(records, _operation("prsTerm", wire, article=article))
    fields = document["operations"][0]["fields"]
    said = [text for text in document["warnings"] if "терминала" in text]
    assert len(said) <= 1, said
    kind = "норма" if not said else "расчётная" if "расчётная, вне диапазона производителя" in said[0] else said[0].rpartition(": ")[2]
    return fields["crimpHeight"], fields["pullForce"], "нет нормы" if kind.startswith("нет нормы терминала") else kind


NOTHING = ("", "", "нет нормы")
# Every shape a height has in the base (the table of #1691): the cell, the forces, the range of the row (AWG, мм²); then a wire of an entry, one between two of them, one
# thinner and one thicker than all — and what the card must show. Written out by the rules, not taken from a run: main handed over the whole list where it could not read it.
SHAPES = {
    "по AWG, диапазон": (("24 AWG: 0,66 - 0,72; 20 AWG: 0,80 - 0,86", "24 AWG: 29; 20 AWG: 60", "24", "20", "", ""), {
        "UL1007 20 AWG": ("0,80 - 0,86", "60", "норма"), "UL1007 22 AWG": NOTHING, "НВ4 0,14": ("0,59–0,65", "29", "расчётная"), "UL1007 26 AWG": NOTHING, "UL1007 18 AWG": ("0,88–0,95", "", "расчётная")}),
    "по AWG, допуск": (("20 AWG: 0,90 ± 0,05; 16 AWG: 1,20 ± 0,05", "20 AWG: 60; 16 AWG: 120", "20", "16", "", ""), {
        "UL1007 16 AWG": ("1,20 ± 0,05", "120", "норма"), "UL1007 18 AWG": NOTHING, "НВ4 0,4": ("0,81 ± 0,05", "49", "расчётная"), "UL1007 14 AWG": ("1,32 ± 0,05", "", "расчётная")}),
    "по AWG, одно число": (("22 AWG: 0,88; 18 AWG: 0,97", "22 AWG: 44; 18 AWG: 90", "22", "18", "", ""), {
        "UL1007 22 AWG": ("0,88", "44", "норма"), "UL1007 20 AWG": NOTHING, "НВ4 0,25": ("0,79", "44", "расчётная"), "UL1007 16 AWG": ("1,07", "", "расчётная")}),
    "диапазон AWG": (("28–24 AWG: 0,55 - 0,70; 20 AWG: 0,90", "28–24 AWG: 10 - 59; 20 AWG: 60", "28", "20", "", ""), {
        "UL1007 26 AWG": ("0,55 - 0,70", "10 - 59", "норма"), "UL1007 22 AWG": NOTHING, "НВ4 0,06": ("0,50–0,63", "", "расчётная"), "UL1007 18 AWG": ("0,99", "", "расчётная")}),
    "сечение рядом с AWG": (("18 AWG (0,75 мм²): 1,14 ± 0,05; 17 AWG (1,0 мм²): 1,22 ± 0,05; 16 AWG (1,5 мм²): 1,40 ± 0,05", "", "18", "16", "0,75", "1,5"), {
        "НВ4 1": ("1,22 ± 0,05", "", "норма"), "UL1007 16 AWG": ("1,40 ± 0,05", "", "норма"), "НВ4 1,25": NOTHING, "НВ4 0,6": ("1,03 ± 0,05", "63,7", "расчётная"), "UL1007 20 AWG": NOTHING,
        "UL1007 14 AWG": ("1,54 ± 0,05", "", "расчётная")}),
    "два сечения одного AWG": (("18 AWG (0,75 мм²): 1,00 ± 0,05; 18 AWG (0,85 мм²): 1,05 ± 0,05; 16 AWG (1,25 мм²): 1,20 ± 0,05", "", "18", "16", "0,75", "1,5"), {
        "НВ4 0,75": ("1,00 ± 0,05", "", "норма"), "UL1007 18 AWG": ("1,05 ± 0,05", "", "норма"), "НВ4 1": NOTHING, "НВ4 0,6": ("0,90 ± 0,05", "63,7", "расчётная"),
        "UL1007 14 AWG": ("1,32 ± 0,05", "", "расчётная")}),
    "AWG впереди, марка": (("AWG 16 (TXL): 1,29 - 1,39", "", "16", "16", "", ""), {
        "UL1007 16 AWG": ("1,29 - 1,39", "", "норма"), "НВ4 1": ("1,16–1,25", "", "расчётная"), "UL1007 18 AWG": NOTHING, "UL1007 14 AWG": ("1,42–1,53", "", "расчётная")}),
    "AWG впереди и позади": (("AWG 20: 1,20; 22 AWG: 1,05", "AWG 20: 60; 22 AWG: 44", "22", "20", "", ""), {
        "UL1007 20 AWG": ("1,20", "60", "норма"), "UL1007 22 AWG": ("1,05", "44", "норма"), "НВ4 0,25": ("0,95", "44", "расчётная"), "UL1007 18 AWG": ("1,32", "", "расчётная")}),
    "по мм²": (("0,50 мм2: 1,09 - 1,15; 1,00 мм2: 1,20 - 1,26", "0,5 мм2: 60; 1 мм2: 108", "", "", "0,5", "1"), {
        "НВ4 0,5": ("1,09 - 1,15", "60", "норма"), "UL1007 20 AWG": ("1,09 - 1,15", "60", "норма"), "НВ4 0,75": NOTHING, "НВ4 0,35": NOTHING, "НВ4 1,5": NOTHING}),
    "по мм², марка": (("1,50 мм2 (FLU): 1,39 - 1,49", "", "", "", "1,5", "1,5"), {"НВ4 1,5": ("1,39 - 1,49", "", "норма"), "НВ4 1": NOTHING, "НВ4 2,5": NOTHING}),
    "диапазон мм²": (("0,35 - 0,5 мм2: 0,84 - 0,90; 0,75 мм2: 0,95", "", "", "", "0,35", "0,75"), {
        "НВ4 0,35": ("0,84 - 0,90", "", "норма"), "НВ4 0,6": NOTHING, "НВ4 0,2": NOTHING, "НВ4 1,5": NOTHING}),
    "по двум стандартам": (("0,50 мм2: 1,13 - 1,23 (текущий) / 1,10 - 1,20 (SMBT); 1,00 мм2: 1,31 - 1,41 (текущий) / 1,15 - 1,25 (SMBT)", "", "", "", "0,5", "1"), {
        "НВ4 0,5": ("1,13 - 1,23 (текущий) / 1,10 - 1,20 (SMBT)", "", "норма"), "НВ4 0,75": NOTHING, "НВ4 0,2": NOTHING, "НВ4 1,5": NOTHING}),
    # one value for every wire of the row; beside «нет нормы» for a wire outside it — as on main, the value of the contact itself
    "без сечения": (("1,14 - 1,24", "111", "24", "20", "", ""), {
        "UL1007 22 AWG": ("1,14 - 1,24", "111", "норма"), "UL1007 28 AWG": ("1,14 - 1,24", "111", "нет нормы"), "UL1007 16 AWG": ("1,14 - 1,24", "111", "нет нормы")}),
    "склеен пробелами": (("24 AWG: 0,76 - 0,81 22 AWG: 0,84 18 AWG: 0,90", "24 AWG: 29,3 22 AWG: 44,1 18 AWG: 90", "24", "18", "", ""), {
        "UL1007 24 AWG": ("0,76 - 0,81", "29,3", "норма"), "UL1007 20 AWG": NOTHING, "НВ4 0,14": ("0,68–0,73", "29,3", "расчётная"), "UL1007 16 AWG": ("0,99", "", "расчётная")}),
    "рядом два провода": (("17 AWG: 1,45 ± 0,05\n16 AWG: 1,52 ± 0,05\nсдвоенный провод 0,5+0,5 мм²: 1,45 ± 0,05", "17 AWG: 100; 16 AWG: 120", "17", "16", "1", "1,5"), dict.fromkeys(
        ("UL1007 16 AWG", "НВ4 1,25", "UL1007 18 AWG", "НВ4 0,5", "UL1007 14 AWG"), ("", "", FOR_SEVERAL))),
}


@pytest.mark.parametrize("shape", SHAPES)
def test_a_card_shows_of_every_shape_of_the_cell_what_is_of_its_wire(shape):
    (height, force, awg_from, awg_to, mm2_from, mm2_to), answers = SHAPES[shape]
    row = TerminalRecord(article="T-1", maker="JST", applicator="A7", awg_from=awg_from, awg_to=awg_to, mm2_from=mm2_from, mm2_to=mm2_to, crimp_height=height, pull_force_min=force)
    assert {wire: _answer([row, OTHER], wire) for wire in answers} == answers


# What main (c0b58ed95) makes of two wires in one contact, word for word: the maker's list for pairs whole, or the height of one of the two wires. Their own rule is the next PR.
SLF = TerminalRecord(article="SLF-42T-P1.3E", maker="JST", applicator="APLMK SLF/M42-13E", strip="3,0 - 3,5", awg_from="22", awg_to="20", mm2_from="0,3", mm2_to="0,5",
                     crimp_height="22+22 AWG: 1,00–1,10; 22+20 AWG: 1,05–1,15; 20+20 AWG: 1,10–1,20", pull_force_min="22+22 AWG: 44,1; 20+20 AWG: 63,7")
SUPERSEAL = TerminalRecord(article="284263-1", maker="TE", applicator="A7", strip="3,0 - 3,5", awg_from="17", awg_to="16", mm2_from="1", mm2_to="1,5",
                           crimp_height="17 AWG: 1,45 ± 0,05\n16 AWG: 1,52 ± 0,05\nсдвоенный провод 0,5+0,5 мм²: 1,45 ± 0,05\nсдвоенный провод 1,0+0,5 мм²: 1,52 ± 0,05")
_PAIRS = {"crimpHeight": SLF.crimp_height, "pullForce": SLF.pull_force_min, "applicator": "APLMK SLF/M42-13E"}
OF_TWO = {
    "SLF 22+22": (("SLF-42T-P1.3E", "UL1007 22 AWG", "UL1007 22 AWG"), {**_PAIRS, "bySection": [
        {"section": "22 AWG", **_PAIRS, "rangeOnly": True, "found": True, "wires": ["UL1007 22 AWG"], "strip": "3,0 - 3,5"}]}, []),
    "SLF 22+20": (("SLF-42T-P1.3E", "UL1007 22 AWG", "UL1007 20 AWG"), {**_PAIRS, "bySection": [
        {"section": f"{size} AWG", **_PAIRS, "rangeOnly": True, "found": True, "wires": [f"UL1007 {size} AWG"], "strip": "3,0 - 3,5"} for size in (22, 20)]}, []),
    "284263-1 16+16": (("284263-1", "UL1007 16 AWG", "UL1007 16 AWG"), {"applicator": "A7", "crimpHeight": "1,52 ± 0,05", "pullForce": "", "bySection": [
        {"section": "16 AWG", "crimpHeight": "1,52 ± 0,05", "pullForce": "", "applicator": "A7", "rangeOnly": False, "found": True, "wires": ["UL1007 16 AWG"], "strip": "3,0 - 3,5"}]}, []),
    "284263-1 0,5+0,5": (("284263-1", "НВ4 0,5", "НВ4 0,5"), {"applicator": "A7", "crimpHeight": "", "pullForce": "", "bySection": [
        {"section": "0,5 мм² (20 AWG)", "crimpHeight": "", "pullForce": "", "applicator": "", "rangeOnly": False, "found": False, "wires": ["НВ4 0,5"], "strip": ""}]},
        ["Операция 1 (PRS_TERMINAL_auto): нет нормы терминала 284263-1 для 0,5 мм² (20 AWG)"]),
}


@pytest.mark.parametrize("pair", OF_TWO)
def test_two_wires_in_one_contact_get_what_main_gives(pair):
    (article, *wires), norm, warnings = OF_TWO[pair]
    operation = _operation("prsTerm", *wires, article=article)
    operation["ep"] |= {"double": True, "perTerm": 2}
    [enriched] = enrich_terminal_norms({"ops": [deepcopy(operation)]}, [SLF, SUPERSEAL], {"0.5": 20})["ops"]
    assert enriched["terminalNorm"] == norm
    document = _document([SLF, SUPERSEAL], operation)
    assert [text for text in document["warnings"] if "терминала" in text] == warnings and "gap" not in _shown(document) and "для одного провода" not in json.dumps(document, ensure_ascii=False)
    assert [(end["crimpHeight"], end["pullForce"]) for end in document["operations"][0]["fields"]["crimpEnds"]] == [(item["crimpHeight"], item["pullForce"]) for item in norm["bySection"]]


@pytest.mark.parametrize(("marks", "ends", "together"), [
    ({}, {}, False), ({}, {"perTerm": 2}, False), ({}, {"double": True}, True), ({}, {"doublePins": [1]}, True), ({}, {"doublePins": []}, False),
    ({"pins": ["1", "1"]}, {}, True), ({"pins": ["1", "2"]}, {}, False), ({"pins": ["1-2", "2"]}, {}, True), ({"pins": ["1-2", "3–4"]}, {}, False), ({"pins": ["A1", "B1"]}, {}, False),
    ({"pins": ["1, 2", "2, 3"]}, {}, True),
    ({"epIds": ["E1", "E2"], "groupEnds": [{"epId": "E1", "wire": "x", "pin": "1"}, {"epId": "E2", "wire": "x", "pin": "1"}]}, {}, False),
    ({"epIds": ["E1"], "groupEnds": [{"epId": "E1", "wire": "x", "pin": "1"}, {"epId": "E1", "wire": "y", "pin": "1"}]}, {}, True)])
def test_the_reasons_of_one_wire_are_not_for_a_card_that_has_two_in_a_contact(marks, ends, together):
    """The marks of the generator: a doubled contact of a simple card, the same contact twice on a topology or at one end of the table of equal ends."""
    operation = _operation("prsTerm", "UL1007 22 AWG", "UL1007 22 AWG", article="SLF-42T-P1.3E", **marks)
    operation["ep"] |= ends
    document = _document([SLF], operation)
    fields, said = document["operations"][0]["fields"], [text for text in document["warnings"] if "терминала" in text]
    if together:
        assert (fields["crimpHeight"], said) == (SLF.crimp_height, [])
    else:
        assert fields["crimpHeight"] == "" and [text.rpartition(": ")[2] for text in said] == [FOR_SEVERAL]


def test_the_contacts_of_one_end_say_nothing_of_the_other():
    """A cut that crimps both ends could name the contacts of side A alone: a contact named twice there makes no pair of side B."""
    operation = _operation("cutWireCrimp", "UL1007 22 AWG", "UL1007 22 AWG", article="SLF-42T-P1.3E", code="CUT_WIRE+2crimp", pins=["1", "1"], bothSides=True)
    operation["epB"] = dict(operation["ep"])
    [enriched] = enrich_terminal_norms({"ops": [operation]}, [SLF], {})["ops"]
    assert (enriched["terminalNorm"]["crimpHeight"], "gap" in enriched["terminalNorm"]["bySection"][0]) == (SLF.crimp_height, False)
    assert (enriched["terminalNormB"]["crimpHeight"], enriched["terminalNormB"]["bySection"][0]["gap"]) == ("", FOR_SEVERAL)


def _fixture() -> dict:
    """The same crimp of two contacts: one for one wire, one whose cells list two wires as well; and one contact of two rows, the thick wire of which has a
    reason and stands first on the sheet."""
    held = _row("crimp_height", "24 AWG: 7,123; 22 AWG: 7,456; 2 провода 22 AWG: 7,456")
    thin = TerminalRecord(article="T-2", applicator="A7", strip="2,5", awg_from="28", awg_to="24", crimp_height="24 AWG: 7,123", pull_force_min="24 AWG: 71,3")
    thick = TerminalRecord(article="T-2", applicator="A7", strip="2,5", awg_from="22", awg_to="18", crimp_height="22 AWG: 7,456 (2 провода)", pull_force_min="22 AWG: 72,9")
    built = {"clean": _document([CLEAN, OTHER], _operation("prsTerm", "UL1007 22 AWG")), "held": _document([held, OTHER], _operation("prsTerm", "UL1007 22 AWG")),
             "mixed": _document([thin, thick], _operation("prsTerm", "UL1007 22 AWG", "UL1007 24 AWG", article="T-2"))}
    return {name: document["operations"][0] for name, document in built.items()}


def test_the_screen_draws_what_the_builder_makes():
    assert json.loads(FIXTURE.read_text(encoding="utf-8")) == json.loads(json.dumps(_fixture(), ensure_ascii=False))


if __name__ == "__main__":
    FIXTURE.write_text(json.dumps(_fixture(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
