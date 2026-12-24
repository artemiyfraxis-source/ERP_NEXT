"""The strip of a crimped end, taken from the terminal reference, and the cutting machine: the maker writes a range
(«3,0 - 3,5», «5–6»), the machine is set to one number — the larger (owner 07.12: «5–6» under a lug → 6). The generator's own
builds of the four cuts that take it — «Без зачистки (ОТП)», two wires in one terminal, the common strip of a card whose cut has
none of its own, the crimp at the cut — go through the sheet builder; the first three, which the cutting queue holds, through
both its parsers and the strip nominal of ОБ.019 as well.

The cards are the ones the generator builds: frontend/src/tcGenTerStrip.test.tsx keeps the fixture equal to its output."""

from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path

import pytest

from app.modules.references.technology import TerminalRecord
from app.workflows.ob019_setup import WIRE_CUTS
from app.workflows.techcard_build import enrich_terminal_norms
from tests.production.test_cutting_usb_strip import _cuts, _issued, _nominal

FIXTURE = json.loads((Path(__file__).resolve().parents[3] / "frontend" / "src" / "__fixtures__" / "terStripCut.json")
                     .read_text(encoding="utf-8"))
STRIPS = {"otp": ("6", "3,5"), "double": ("7,62", "3,5"), "common": ("7,62", "3,5")}


def _missing(texts: list[str]) -> list[str]:
    return [text for text in texts if "длина зачистки" in text]


@pytest.mark.parametrize("card", STRIPS)
def test_the_queue_and_the_combined_task_read_one_number(card):
    queue, lines = _cuts(FIXTURE[card])

    assert [(values["sides"]["A"]["value"], values["sides"]["B"]["value"]) for values in queue] == [STRIPS[card]]
    plain = tuple(text.replace(",", ".") for text in STRIPS[card])
    assert {(line["strip_a"]["length_mm"], line["strip_b"]["length_mm"]) for line in lines} == {plain}
    assert _missing([text for item in (*queue, *lines) for text in item["warnings"]]) == []


@pytest.mark.parametrize("card", STRIPS)
def test_ob019_gets_the_same_number(card):
    cuts = [op for op in _issued(FIXTURE[card])["operations"] if op["type"] in WIRE_CUTS]

    assert [_nominal({"cable": "", "operations": [op]}) for op in cuts] == [tuple(Decimal(text.replace(",", ".")) for text in STRIPS[card])]


def test_the_sheet_of_the_crimp_at_the_cut_names_the_numbers():
    """The BZW takes no task from the queue: the operator sets it by the sheet."""
    cut = _issued(FIXTURE["crimpAtCut"])["operations"][0]

    assert cut["type"] == "cutWireCrimp"
    assert (cut["fields"]["strip"]["lenA"], cut["fields"]["strip"]["lenB"]) == ("2,5", "3,5")
    assert "2,0 - 2,5" not in json.dumps(cut, ensure_ascii=False)


def test_the_makers_range_stays_on_the_sheet_of_the_crimp():
    """One number is for the machine. The crimp that follows an end stripped by it is checked by the reference, and its sheet prints what
    the maker writes: the norms of a crimp come from the base, not from the cut."""
    base = [TerminalRecord(article=article, strip=strip, awg_from="26", awg_to="20", mm2_from="0,1", mm2_to="0,5", applicator="S1")
            for article, strip in (("НВИ 2.5-4", "5–6"), ("КТ-20", "3,0 - 3,5"))]
    operations = _issued(enrich_terminal_norms(FIXTURE["otp"], base))["operations"]
    cut, crimps = operations[0], [op for op in operations if op["type"] == "prsTerm"]

    assert (cut["fields"]["strip"]["lenA"], cut["fields"]["strip"]["lenB"]) == ("6", "3,5")
    assert [(end["art"], end["strip"]) for op in crimps for end in op["fields"]["crimpEnds"]] == [("НВИ 2,5-4", "5–6"), ("КТ-20", "3,0 - 3,5")]


@pytest.mark.parametrize("wire, strip", [("UL1007 22 AWG", "3,0-3,5"), ("UL1007 28 AWG", "2,0-2,5"), ("UL1007 20 AWG", "")])
@pytest.mark.parametrize("turned", [False, True])
def test_the_sheet_of_the_crimp_prints_the_row_the_machine_is_set_by(wire, strip, turned):
    """One terminal in two rows, for different sections. The generator sets the cut of the 22 AWG wire to 3,5, of the 28 AWG one to 2,5,
    and has no number for 20 AWG (tcGenTerStrip.test.tsx, the same rows); the sheet of the crimp takes the same rows."""
    rows = [TerminalRecord(article="X", strip="2,0-2,5", awg_from="30", awg_to="26"), TerminalRecord(article="X", strip="3,0-3,5", awg_from="24", awg_to="22")]
    config = deepcopy(FIXTURE["otp"])
    crimp = next(op for op in config["ops"] if op["type"] == "prsTerm")
    crimp["ep"].update(termArt="X", termName="X")
    crimp["wires"] = [{**crimp["wires"][0], "art": wire, "name": wire}]

    [norm] = next(op for op in enrich_terminal_norms(config, rows[::-1] if turned else rows)["ops"] if op["type"] == "prsTerm")["terminalNorm"]["bySection"]
    assert norm["strip"] == strip


def test_a_length_the_base_has_twice_is_said_to_be_missing_wherever_the_cut_is_read():
    """Two active rows of one terminal: the generator takes neither. The sheet says so in the strip, the queue has no number and a
    warning, ОБ.019 none."""
    missing = "⚠ НЕТ ДАННЫХ"
    queue, lines = _cuts(FIXTURE["twoRows"])
    cut = next(op for op in _issued(FIXTURE["twoRows"])["operations"] if op["type"] in WIRE_CUTS)

    assert cut["fields"]["strip"] == {"a": True, "b": True, "lenA": missing, "lenB": "3,5"}
    assert [(values["sides"]["A"]["value"], values["sides"]["B"]["value"]) for values in queue] == [("", "3,5")]
    assert [_missing(item["warnings"]) for item in (*queue, *lines)] == [["нет в ЭТК: длина зачистки А"]] * (len(queue) + len(lines))
    assert _nominal({"cable": "", "operations": [cut]}) == (None, Decimal("3.5"))


def test_the_steps_of_the_crimp_at_the_cut_never_give_the_other_ends_length_for_both():
    cut = _issued(FIXTURE["twoRowsAtCrimp"])["operations"][0]

    assert (cut["type"], cut["fields"]["strip"]["lenA"], cut["fields"]["strip"]["lenB"]) == ("cutWireCrimp", "2,5", "⚠ НЕТ ДАННЫХ")
    named = [step["text"] for step in cut["card"]["steps"] if "2,5 мм" in step["text"]]
    assert named and all("А 2,5 мм, Б ⚠ НЕТ ДАННЫХ" in text for text in named)


def test_a_range_left_in_the_cut_is_no_number_to_either():
    """What the generator must not send: the same card as it was built before."""
    config = deepcopy(FIXTURE["otp"])
    config["ops"][0]["strip"].update(lenA="5–6", lenB="3,0 - 3,5")

    queue, lines = _cuts(config)

    assert len(_missing(queue[0]["warnings"])) == 2 and all(len(_missing(line["warnings"])) == 2 for line in lines)
    cut = next(op for op in _issued(config)["operations"] if op["type"] in WIRE_CUTS)
    assert _nominal({"cable": "", "operations": [cut]}) == (None, None)
