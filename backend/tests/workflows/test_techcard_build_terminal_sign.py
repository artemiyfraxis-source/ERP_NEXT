"""A crimp of a card finds its terminal whichever decimal sign the card writes — where the card proves that every terminal holds one wire.
Any other end keeps the answer it had: the norm of one wire is no norm of two (#1622, coordinator 23.12.2026)."""

from dataclasses import replace

import pytest

from app.modules.references.technology import TerminalRecord
from app.workflows.techcard_build import enrich_terminal_norms

SIZES = {"0.35": 22, "0.75": 18, "1.5": 16, "2.5": 14}
LUG = TerminalRecord(article="НВИ 2.5-4", maker="КВТ", kind="обжимная клемма", applicator="M32", strip="5–6", awg_from="16", awg_to="14",
                     mm2_from="1,5", mm2_to="2,5", pull_force_min="16 AWG: 135; 14 AWG: 200")
SYM = TerminalRecord(article="SYM-001T-P0.6", maker="JST", applicator="S11/M11/A7", strip="2,5", awg_from="28", awg_to="22",
                     crimp_height="24 AWG: 0,85 - 0,95; 22 AWG: 0,90 - 1,00", pull_force_min="24 AWG: 19,6; 22 AWG: 34,3")
RED, BLACK = "ПВАМ 0,35 красный", "ПВАМ 0,35 черный"


def _norm(article: str, *wires: str | tuple[str, int], kind: str = "prsTerm", side: str = "ep", topology: bool = False, op: dict | None = None, **endpoint) -> dict:
    """The norm of one end; a wire — its name, or (name, quantity). `op` — what else the generator writes into the operation."""
    rows = [(wire, 1) if isinstance(wire, str) else wire for wire in wires]
    operation = {"type": kind, "ep": {"termArt": article, "double": False, "perTerm": 2}, side: {"termArt": article, "double": False, "perTerm": 2, **endpoint},
                 "wires": [{"art": name, "name": name, "qty": count} for name, count in rows], **(op or {})}
    config = {"ops": [operation], **({"topologyVersion": 1, "physicalConnections": []} if topology else {})}
    return enrich_terminal_norms(config, (LUG, SYM), SIZES)["ops"][0]["terminalNorm" if side == "ep" else "terminalNormB"]


def _finds(article: str, *wires, **said) -> bool:
    """The end has the norm of its row — or exactly the answer of an article the base does not have."""
    norm, dot = _norm(article, *wires, **said), _norm(article.replace(",", "."), *wires, **said)
    assert norm in (dot, _norm("НЕТ-В-БАЗЕ", *wires, **said)) and dot != _norm("НЕТ-В-БАЗЕ", *wires, **said)
    return norm == dot


@pytest.mark.parametrize("side", ["ep", "epB"])
def test_one_wire_takes_its_norm_whichever_decimal_sign_the_card_writes(side):
    comma, dot = (_norm(article, "НВ4 1,5 красный", kind="cutWireCrimp", side=side) for article in ("НВИ 2,5-4", "НВИ 2.5-4"))
    assert comma == dot == {
        "applicator": "M32", "crimpHeight": "", "pullForce": "135",
        "bySection": [{"section": "1,5 мм² (16 AWG)", "crimpHeight": "", "pullForce": "135", "applicator": "M32", "rangeOnly": True,
                       "found": True, "wires": ["НВ4 1,5 красный"], "strip": "5–6"}]}


@pytest.mark.parametrize("endpoint", [{"double": True}, {"doublePins": [1]}])
def test_wires_the_card_marks_as_sharing_a_terminal_keep_the_answer_they_had(endpoint):
    """Two 1,5 мм² in «НВИ 2,5-4» are 3 мм², over its range. Main has no row for the comma and says «нет нормы»: so it stays."""
    wires = ("НВ4 1,5 красный", "НВ4 1,5 чёрный")
    assert not _finds("НВИ 2,5-4", *wires, **endpoint)
    assert (_norm("НВИ 2,5-4", *wires, **endpoint)["pullForce"], [row["found"] for row in _norm("НВИ 2,5-4", *wires, **endpoint)["bySection"]]) == ("", [False])
    assert _finds("НВИ 2,5-4", *wires)  # not marked, a simple card: a lug each


def test_neither_one_wire_nor_two_take_the_norm_of_a_lug_ten_times_as_big():
    """The base has «НВИ 25-4» and not «НВИ 2.5-4»: main dropped the dot and printed the force of the big lug. Two wires in one lug the base has only with the
    other sign stay «нет нормы», as an article the base does not have."""
    big = replace(LUG, article="НВИ 25-4", awg_from="16", awg_to="2", pull_force_min="16 AWG: 900; 14 AWG: 950")
    wires = [{"art": name, "name": name, "qty": 1} for name in ("НВ4 1,5 красный", "НВ4 1,5 чёрный")]
    for article, records in (("НВИ 2.5-4", (big,)), ("НВИ 2,5-4", (big,)), ("НВИ 2,5-4", (big, LUG))):
        for rows, end in ((wires[:1], {}), (wires, {"double": True}), (wires, {"doublePins": [1]})):
            if records == (big, LUG) and not end:
                continue  # one wire: the second look finds «НВИ 2.5-4», see above
            norm = enrich_terminal_norms({"ops": [{"type": "prsTerm", "ep": {"termArt": article, **end}, "wires": rows}]}, records, SIZES)["ops"][0]["terminalNorm"]
            assert (norm["applicator"], norm["crimpHeight"], norm["pullForce"], [(row["pullForce"], row["found"]) for row in norm["bySection"]]) == ("⚠ НЕТ ДАННЫХ", "", "", [("", False)])


def test_the_norm_names_the_rows_when_the_base_has_several_for_the_article():
    rows = (replace(LUG, article="НВИ 2.5/4"), replace(LUG, article="НВИ 2.5 - 4"))
    config = {"ops": [{"type": "prsTerm", "ep": {"termArt": "НВИ 2.5-4"}, "wires": [{"art": "НВ4 1,5", "name": "НВ4 1,5", "qty": 1}]}]}
    norm = enrich_terminal_norms(config, rows, SIZES)["ops"][0]["terminalNorm"]
    assert (norm["pullForce"], norm["rivals"]) == ("", ["НВИ 2.5 - 4", "НВИ 2.5/4"])
    assert "rivals" not in enrich_terminal_norms(config, (LUG,), SIZES)["ops"][0]["terminalNorm"]  # one row: the document is as it was


# What `buildConfig` of the generator writes for the harness of `tcGenComplex663.fixture` (contacts of XS1, the end «a1»).
APART = {"epId": "a1", "pins": ["1", "2"], "physicalEnds": [{"idx": 0, "unit": 0, "side": "A"}, {"idx": 1, "unit": 0, "side": "A"}], "dependsOn": []}


def test_two_wires_in_one_contact_of_a_topology_are_known_by_the_contact_alone():
    """«Сложная сборка»: the confirmed double crimp (`assignPhysicalPin`) sets neither `double` nor `doublePins`."""
    assert _finds("SYM-001T-P0,6", RED, BLACK, topology=True, op=APART)
    assert not _finds("SYM-001T-P0,6", RED, BLACK, topology=True, op={**APART, "pins": ["1", "1"]})


def test_a_jumper_onto_an_occupied_contact_is_a_second_wire_in_it():
    """`addJumper` from contact 1 to contact 2 of the same connector: its row is one wire with both its ends."""
    jumped = {**APART, "pins": ["1", "2", "1, 2"]}
    assert not _finds("SYM-001T-P0,6", RED, BLACK, (RED, 2), topology=True, op=jumped)
    assert _finds("SYM-001T-P0,6", RED, BLACK, (RED, 2), topology=True, op={**jumped, "pins": ["1", "2", "3, 4"]})  # onto free ones


@pytest.mark.parametrize(("pins", "wires"), [
    (["1", ""], (RED, BLACK)), (["1"], (RED, BLACK)), (["1", "2", "3"], (RED, BLACK)), (["1", "2"], (RED, (BLACK, 2))), (["1, 1"], ((RED, 2),)), (["1", "01"], (RED, BLACK)),
    (["1", "A2"], (RED, BLACK)), (["1", None], (RED, BLACK)), ("1, 2", (RED, BLACK)),
])
def test_contacts_that_do_not_say_one_wire_each_prove_nothing(pins, wires):
    for topology in (False, True):
        assert not _finds("SYM-001T-P0,6", *wires, topology=topology, op={"pins": pins})


def test_an_operation_without_contacts_proves_nothing_on_a_topology():
    """A cut with a crimp carries no contacts, and the second wire of one may be cut by another operation."""
    for pins in ({}, {"pins": []}):
        assert _finds("SYM-001T-P0,6", RED, kind="cutWireCrimp", op=pins) and not _finds("SYM-001T-P0,6", RED, kind="cutWireCrimp", topology=True, op=pins)
    assert not _finds("SYM-001T-P0,6", RED, BLACK, kind="cutWireCrimp", side="epB", op={"pins": ["1", "2"]})  # the contacts of the other end


def test_equal_ends_are_one_wire_each_by_their_own_table():
    """«× N»: a row per wire of every end."""
    rows = lambda *ends: [{"epId": end, "label": end, "wire": RED, "pin": "1"} for end in ends]  # noqa: E731
    assert _finds("SYM-001T-P0,6", (RED, 2), op={"epIds": ["a1", "a2"], "groupEnds": rows("a1", "a2")})
    for ends in (rows("a1", "a1"), rows("a1"), rows("a1", ""), [], ["a1", "a2"]):
        assert not _finds("SYM-001T-P0,6", (RED, 2), op={"epIds": ["a1", "a2"], "groupEnds": ends})
    assert not _finds("SYM-001T-P0,6", (RED, "2 шт"))  # a quantity that does not read
