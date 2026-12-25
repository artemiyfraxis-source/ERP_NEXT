"""A crimp whose contact has a cell that is not for one wire (`technology.cell_gap`): from the base to the card — the common fields, the rows by size, the lines of
the contacts, the steps — there is the reason and not one number, with BOTH cells filled (coordinator 23.12.2026).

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
