"""A crimp of a card finds its terminal whichever decimal sign the card writes; an end whose terminals hold several wires keeps the answer
it had: the norm of one wire is no norm of two (#1622, coordinator 23.12.2026)."""

import pytest

from app.modules.references.technology import TerminalRecord
from app.workflows.techcard_build import enrich_terminal_norms

SIZES = {"0.75": 18, "1.5": 16, "2.5": 14}
LUG = TerminalRecord(article="НВИ 2.5-4", maker="КВТ", kind="обжимная клемма", applicator="M32", strip="5–6", awg_from="16", awg_to="14",
                     mm2_from="1,5", mm2_to="2,5", pull_force_min="16 AWG: 135; 14 AWG: 200")


def _norm(article: str, *wires: str, kind: str = "prsTerm", side: str = "ep", **endpoint) -> dict:
    operation = {"type": kind, "ep": {"termArt": article}, side: {"termArt": article, **endpoint}, "wires": [{"art": wire, "name": wire, "qty": 1} for wire in wires]}
    return enrich_terminal_norms({"ops": [operation]}, (LUG,), SIZES)["ops"][0]["terminalNorm" if side == "ep" else "terminalNormB"]


@pytest.mark.parametrize("side", ["ep", "epB"])
def test_one_wire_takes_its_norm_whichever_decimal_sign_the_card_writes(side):
    comma, dot = (_norm(article, "НВ4 1,5 красный", kind="cutWireCrimp", side=side) for article in ("НВИ 2,5-4", "НВИ 2.5-4"))
    assert comma == dot == {
        "applicator": "M32", "crimpHeight": "", "pullForce": "135",
        "bySection": [{"section": "1,5 мм² (16 AWG)", "crimpHeight": "", "pullForce": "135", "applicator": "M32", "rangeOnly": True,
                       "found": True, "wires": ["НВ4 1,5 красный"], "strip": "5–6"}]}


@pytest.mark.parametrize("endpoint", [{"double": True, "perTerm": 2}, {"double": True}, {"doublePins": [1]}])
def test_wires_that_share_a_terminal_get_no_norm_of_one_of_them_by_the_comma(endpoint):
    """Two 1,5 мм² in «НВИ 2,5-4» are 3 мм², over its range. Main has no row for the comma and says «нет нормы»: so it stays."""
    wires = ("НВ4 1,5 красный", "НВ4 1,5 чёрный")
    shared = _norm("НВИ 2,5-4", *wires, **endpoint)
    assert shared == _norm("НВИ-НЕТ", *wires, **endpoint)  # as an article the base does not have
    assert (shared["pullForce"], [row["found"] for row in shared["bySection"]]) == ("", [False])
