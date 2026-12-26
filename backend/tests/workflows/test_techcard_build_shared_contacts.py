"""A crimp of several wires in one contact, from the card to the card (coordinator 26.12.2026): who shares a contact is decided wire by wire by what the generator writes (`double`,
`doublePins`, one contact named twice in `pins` or at one end of `groupEnds`); the norm of the wires together, with its mark, stands in every place of the sheet that shows the number —
or there is the reason, no number of one wire, and the single wires of the same operation keep their own norm. The rule itself — `tests/references/test_shared_contacts.py`.

`frontend/src/__fixtures__/sharedContactOperations.json` is what the builder makes of some of these cards: the screens' test reads every place of the sheet from it
(`sharedContact.test.tsx`). Written so: PYTHONPATH=. python -m tests.workflows.test_techcard_build_shared_contacts"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path

import pytest

from app.modules.references.technology import FOR_SEVERAL, ONE_EACH, UNKNOWN_COPPER, UNREAD, UNSAID, TerminalRecord
from app.shared.crimp_norm import heights_text
from app.workflows.techcard_build import enrich_terminal_norms
from tests.workflows.test_techcard_build_crimp_gaps import OTHER, _checks, _document, _operation, _shown

FIXTURE = Path(__file__).resolve().parents[3] / "frontend" / "src" / "__fixtures__" / "sharedContactOperations.json"
PULL = "24 AWG: 29; 22 AWG: 44; 20 AWG: 60; 17 AWG: 108"
ROW = TerminalRecord(article="T-1", maker="JST", applicator="A7", strip="2,5", awg_from="24", awg_to="16", mm2_from="0,2", mm2_to="1,5",
                     crimp_height="22 AWG: 0,90; 20 AWG: 1,00; 17 AWG: 1,30", pull_force_min=PULL)
SUM = "по сумме сечений 1,04 мм² — подтвердить на пробных образцах"
A = "UL1007 {} AWG".format


def _crimp(wires, records=(ROW,), end=None, **marks) -> tuple[dict, list[str]]:
    """(the fields of the operation, the warnings about the terminal) of a crimp of these wires; `end` — the marks of the end, the rest — of the operation."""
    operation = _operation("prsTerm", *wires, **marks)
    operation["ep"] |= end or {}
    document = _document([*records, OTHER], operation)
    assert "none" not in json.dumps(document["warnings"]).lower()
    return document["operations"][0]["fields"], [text for text in document["warnings"] if "терминала" in text]


def _lines(fields: dict) -> list[tuple[str, str, str, str]]:
    """(size, height, force, the note or the reason) of every line of the contact, as the drawings, the press and the queue read them."""
    ends = [(end["section"], end["crimpHeight"], end["pullForce"], end.get("crimpHeightNote") or end.get("gap") or "") for end in fields["crimpEnds"]]
    assert ends == [(row["section"], row["crimpHeight"], row["pullForce"], row.get("crimpHeightNote") or row.get("gap") or "") for row in fields["crimpBySection"]]
    return ends


DOUBLE = {"double": True, "perTerm": 2}
PAIR = ("2×20 AWG", "1,30", "60", SUM)
WHO = {
    # (wires, marks of the operation, marks of its end) → the lines of the sheet
    "простой обжим": ((A(20), A(20)), {}, {}, [("20 AWG", "1,00", "60", "")]),
    "двойной обжим": ((A(20), A(20)), {}, DOUBLE, [PAIR]),
    "двойной, контакты по одному": ((A(20), A(20)), {"pins": ["1", "2"]}, DOUBLE, [("20 AWG вместе", "", "", ONE_EACH)]),
    "двойной, контакты по одному, провода разные": ((A(22), A(20)), {"pins": ["1", "2"]}, DOUBLE, [("22 AWG, 20 AWG вместе", "", "", ONE_EACH)]),
    "двойной, четыре провода и четыре контакта": ((A(20),) * 4, {"pins": ["1", "2", "3", "4"]}, DOUBLE, [("20 AWG вместе", "", "", ONE_EACH)]),
    "двойные контакты": ((A(20), A(20), A(20)), {"pins": ["1", "1", "2"]}, {"doublePins": [1]}, [PAIR, ("20 AWG", "1,00", "60", "")]),
    "контакт дважды без отметки": ((A(20), A(20), A(22)), {"pins": ["1", "1", "2"]}, {}, [PAIR, ("22 AWG", "0,90", "44", "")]),
    "двойной контакт, провода не названы": ((A(20), A(22), A(20)), {}, {"doublePins": [1]}, [("22 AWG, 20 AWG вместе", "", "", UNSAID)]),
    "двойной, кто с кем не сказано": ((A(22), A(20), A(22), A(20)), {"pins": ["1", "2", "1", "2"]}, DOUBLE, [("22 AWG, 20 AWG вместе", "", "", UNSAID)]),
    "равные концы, контакт дважды": ((A(20),), {"epIds": ["E1", "E2"], "groupEnds": [{"epId": end, "wire": A(20), "pin": "3"} for end in ("E1", "E1", "E2")]}, {}, [PAIR, ("20 AWG", "1,00", "60", "")]),
    "равные концы, по одному": ((A(20),), {"epIds": ["E1", "E2"], "groupEnds": [{"epId": end, "wire": A(20), "pin": "3"} for end in ("E1", "E2")]}, {}, [("20 AWG", "1,00", "60", "")]),
    "равные концы, двойной": ((A(20),), {"epIds": ["E1", "E2"], "groupEnds": [{"epId": end, "wire": A(20), "pin": ""} for end in ("E1", "E1", "E2", "E2")]}, DOUBLE, [PAIR]),
}


@pytest.mark.parametrize("case", WHO)
def test_the_lines_of_the_sheet_follow_who_shares_a_contact(case):
    wires, marks, end, lines = WHO[case]
    operation = _operation("prsTerm", *wires, **marks)
    if "epIds" in marks:
        operation["wires"][0]["qty"] = len(marks["groupEnds"])
    operation["ep"] |= end
    fields = _document([ROW, OTHER], operation)["operations"][0]["fields"]
    assert _lines(fields) == lines


def test_several_conductors_of_one_wire_are_counted_by_contacts_and_by_ends():
    cable = _operation("prsTerm", A(20), A(20), pins=["1-3", "3"])  # «1-3» are three contacts, and the third holds another wire as well
    cable["wires"][0]["qty"] = 3
    assert _lines(_document([ROW, OTHER], cable)["operations"][0]["fields"]) == [("20 AWG", "1,00", "60", ""), PAIR]
    ends = _operation("prsTerm", A(20), epIds=["E1", "E2"], groupEnds=[{"epId": end, "wire": A(20), "pin": ""} for end in ("E1", "E2")])  # four wires at two equal ends, no contacts
    ends["wires"][0]["qty"] = 4
    ends["ep"] |= DOUBLE
    assert _lines(_document([ROW, OTHER], ends)["operations"][0]["fields"]) == [PAIR]


def test_a_single_wire_beside_a_double_contact_is_not_given_the_height_of_two():
    """The hole #1691 left open: one contact with two wires, and every wire of the operation was read as on main — «20 AWG: 1,10 (2 провода)» gave the lone 20 AWG its 1,10."""
    row = replace(ROW, crimp_height="22 AWG: 1,05; 20 AWG: 1,10 (2 провода)", pull_force_min="22 AWG: 44; 20 AWG: 60")
    fields, said = _crimp((A(22), A(22), A(20)), [row], pins=["1", "1", "2"])
    head = "Операция 1 (PRS_TERMINAL_auto): нет нормы терминала T-1 для"
    needs = f"{UNREAD}; несколько проводов вместе записывают «22+22 AWG»"
    assert _lines(fields) == [("2×22 AWG", "", "", needs), ("20 AWG", "", "", FOR_SEVERAL)] and said == [f"{head} 2×22 AWG: {needs}", f"{head} 20 AWG: {FOR_SEVERAL}"]
    assert (fields["crimpHeight"], fields["pullForce"]) == ("", "")
    # written so that it is read, the entry is of two wires alone, and the wire of its own size keeps its norm
    fields, said = _crimp((A(22), A(22), A(20)), [replace(row, crimp_height="22 AWG: 1,05; 20 AWG: 1,00; 22+22 AWG: 1,15")], pins=["1", "1", "2"])
    assert _lines(fields) == [("2×22 AWG", "1,15", "44", ""), ("20 AWG", "1,00", "60", "")] and said == []


# (the height cell, the force cell, the two wires) → (height, force, note, what the warning ends with); the reasons themselves are pinned in `test_shared_contacts.py`
NORMS = {
    "запись этих проводов": (("22+20 AWG: 1,12 ± 0,03; 17 AWG: 1,30", "22+20 AWG: 47"), (A(22), A(20)), ("1,12 ± 0,03", "47", "", "")),
    "записаны другие провода вместе": (("22+20 AWG: 1,12 ± 0,03; 17 AWG: 1,30", f"22+20 AWG: 47; {PULL}"), (A(20), A(20)), ("", "", "", "нужна запись «20+20 AWG» в справочнике терминала")),
    "сумма точно": (("0,5 мм2: 0,95; 1 мм2: 1,22", PULL), ("НВ4 0,5", "НВ4 0,5"), ("1,22", "60", "по сумме сечений 1 мм² — подтвердить на пробных образцах", "")),
    "сумма в пределах 10 %": ((ROW.crimp_height, PULL), ("НВ4 0,5", "НВ4 0,5"), ("1,30", "60", "по сумме сечений 1 мм² — подтвердить на пробных образцах", "")),
    "сумма между записями": ((ROW.crimp_height, PULL), (A(22), A(22)), ("", "", "", "нужна запись «22+22 AWG» в справочнике терминала")),
    "сумма вне диапазона контакта": ((ROW.crimp_height, PULL), (A(16), A(16)), ("", "", "", "нужен другой терминал или запись «16+16 AWG» в справочнике терминала")),
    "ячейка разобрана не вся": ((ROW.crimp_height, f"{PULL} медный"), (A(20), A(20)), ("", "", "", "несколько проводов вместе записывают «20+20 AWG»")),
    "карта не говорит, кто с кем": ((ROW.crimp_height, PULL), (A(20), A(22), A(20)), ("", "", "", UNSAID)),
}


@pytest.mark.parametrize("case", NORMS)
@pytest.mark.parametrize("cells", ["обе ячейки", "только усилие"])
def test_every_place_of_the_sheet_has_the_norm_with_its_mark_or_none_of_it(case, cells):
    """The fields, the lines of the contact, the steps the operator measures by and the warning; a contact with both cells filled and one the base has no height for."""
    (height, force), wires, (own_height, own_force, note, reason) = NORMS[case]
    row = replace(ROW, crimp_height=height if cells == "обе ячейки" else "", pull_force_min=force)
    if cells != "обе ячейки":  # of the force alone nothing depends on the copper but the range: it is one wire's
        own_height, note = "", ""
        if case == "сумма между записями":
            own_force, reason = "44", ""
    fields, said = _crimp(wires, [row], end={"doublePins": [1]} if len(wires) > 2 else DOUBLE)
    [(size, *line)] = _lines(fields)
    assert (fields["crimpHeight"], fields["pullForce"], line[0], line[1]) == (own_height, own_force) * 2
    assert line[2] == note if not reason else line[2].endswith(reason) and note == ""
    document = _document([row, OTHER], _operation("prsTerm", *wires) | {"ep": _operation("prsTerm", *wires)["ep"] | ({"doublePins": [1]} if len(wires) > 2 else DOUBLE)})
    height_step, pull_step = _checks(document)
    assert pull_step == f"{own_force} Н".strip() and (not own_height or height_step == f"{own_height} мм" + (f" ({note})" if note else ""))
    head = f"Операция 1 (PRS_TERMINAL_auto): {'нет нормы терминала' if reason else 'норма терминала'} T-1 для {size}"
    assert said == ([f"{head}: {line[2]}"] if reason else [f"{head} {note}"] if note else [])
    assert '"1,00' not in _shown(document) and '"0,9' not in _shown(document)  # the height of one of the wires is nowhere, whatever the answer


def test_each_of_several_heights_has_its_own_mark_in_the_check():
    """The sheet, its print and the document set write the norm of a check line by line, split by «; »: the height of a pair must not part with what it is taken by."""
    heights = lambda *wires, **marks: _checks(_document([ROW, OTHER], _operation("prsTerm", *wires, **marks)))[0]  # noqa: E731
    assert heights(A(20), A(20), A(20), pins=["1", "1", "2"]) == f"2×20 AWG: 1,30 мм ({SUM}); 20 AWG: 1,00 мм"
    assert heights(A(22), A(22), A(20), A(20), pins=["1", "1", "2", "2"]) == f"2×20 AWG: 1,30 мм (2×20 AWG — {SUM})"  # one height alone: as it was
    # of single wires the text is as it was, a calculated height among them
    calculated = "расчётная: вне диапазона производителя, от 17 AWG +10 % — подтвердить на пробных образцах"
    assert heights(A(22), A(20), A(14)) == f"22 AWG: 0,90; 20 AWG: 1,00; 14 AWG: 1,43 мм (14 AWG — {calculated})"
    entry = {"ends": ["A"], "section": "2×20 AWG", "crimpHeight": "1,30", "crimpHeightNote": SUM}
    two_ends = heights_text("1,30 (А) / 1,00 (Б)", [entry, {"ends": ["B"], "section": "20 AWG", "crimpHeight": "1,00"}])  # the text of two ends names the ends
    assert two_ends == f"1,30 (А) / 1,00 (Б) мм (2×20 AWG — {SUM})"


def test_a_cable_whose_screen_alone_comes_to_a_shared_contact_is_no_wire_of_it():
    """The generator lists the cable with no core here («qty: 0», «cores: 0») and its screen on a line of its own: the copper of a screen is not known, so there is a reason — and no phantom core."""
    for none in ({"qty": 0}, {"cores": 0}, {"qty": "0"}):
        operation = _operation("prsTerm", "UL2464 22 AWG", "Экран UL2464 22 AWG", A(20), A(20), pins=["", "3", "3", "1"])  # a phantom core would have its own line, 22 AWG: 0,90
        operation["wires"][0] |= none
        fields = _document([ROW, OTHER], operation)["operations"][0]["fields"]
        assert _lines(fields) == [("провод без сечения + 20 AWG", "", "", UNKNOWN_COPPER), ("20 AWG", "1,00", "60", "")], none


def test_a_crimp_at_both_ends_judges_each_end_by_its_own_contacts():
    """A cut that crimps both ends could name the contacts of side A alone: a contact named twice there makes no pair of side B."""
    operation = _operation("cutWireCrimp", A(20), A(20), code="CUT_WIRE+2crimp", pins=["1", "1"], bothSides=True)
    operation["epB"] = dict(operation["ep"])
    [enriched] = enrich_terminal_norms({"ops": [operation]}, [ROW], {})["ops"]
    assert [[(row["section"], row["crimpHeight"]) for row in enriched[side]["bySection"]] for side in ("terminalNorm", "terminalNormB")] == [[("2×20 AWG", "1,30")], [("20 AWG", "1,00")]]
    operation["epB"] |= DOUBLE
    [enriched] = enrich_terminal_norms({"ops": [operation]}, [ROW], {})["ops"]
    assert [row["section"] for row in enriched["terminalNormB"]["bySection"]] == ["2×20 AWG"]


def test_a_folded_core_shares_a_contact_with_its_doubled_section():
    fields, _said = _crimp((A(22), A(22)), end={**DOUBLE, "fold": True})
    [(size, height, force, reason)] = _lines(fields)
    assert (size, height, force) == ("2×0,66 мм² (18 AWG)", "", "") and reason.startswith("для суммы сечений 1,32 мм² в ячейке нет записи")


def test_the_strip_length_and_the_applicator_stay_those_of_the_contact():
    for cell in (ROW.crimp_height, "22 AWG: 0,90; 20 AWG: 1,00"):  # with a norm and with a reason
        fields, _said = _crimp((A(20), A(20)), [replace(ROW, crimp_height=cell)], end=DOUBLE)
        assert [(entry["applicator"], entry["strip"]) for entry in fields["crimpEnds"]] == [("A7", "2,5")] and fields["applicator"] == "A7"


def test_a_double_crimp_does_not_find_its_terminal_by_another_decimal_sign():
    """It would bring an applicator and a strip length into issued cards that have none (coordinator 26.12.2026): out of this change, and said so."""
    lug = replace(ROW, article="НВИ 2.5-4", mm2_from="1,5", mm2_to="2,5", crimp_height="", pull_force_min="16 AWG: 135")
    fields, said = _crimp(("НВ4 1,5", "НВ4 1,5"), [lug], end={**DOUBLE, "termArt": "НВИ 2,5-4"})
    assert _lines(fields) == [("2×1,5 мм² (16 AWG)", "", "", "")] and said == ["Операция 1 (PRS_TERMINAL_auto): нет нормы терминала НВИ 2,5-4 для 2×1,5 мм² (16 AWG)"]
    fields, said = _crimp(("НВ4 1,5", "НВ4 1,5"), [lug], end={**DOUBLE, "termArt": "НВИ 2.5-4"})
    assert said[0].endswith("сумма сечений 3 мм² вне диапазона терминала 1,5–2,5 мм² — нужен другой терминал или запись «1,5+1,5 мм²» в справочнике терминала")
    assert _crimp(("НВ4 1,5",), [lug], end={"termArt": "НВИ 2,5-4"})[0]["pullForce"] == "135"


def test_a_card_of_one_wire_in_every_contact_is_built_as_before_whatever_its_contacts_are_called():
    """The lines, their order and the names of the wires are those of the operation's list, not of the contacts."""
    wires = (A(20), A(22), A(20))
    plain = enrich_terminal_norms({"ops": [_operation("prsTerm", *wires)]}, [ROW, OTHER], {})["ops"][0]["terminalNorm"]
    for marks in ({"pins": ["3", "2", "1"]}, {"pins": ["", "2", ""]}, {"pins": ["—", "—", "?"]}, {"pins": ["A1", "B1", "C"]}, {"pins": "1, 1"},
                  {"epIds": ["E2", "E1"], "groupEnds": [{"epId": "E1", "wire": A(22), "pin": "1"}, {"epId": "E2", "wire": A(20), "pin": "1"}, {"epId": "E1", "wire": A(20), "pin": "2"}]}):
        assert enrich_terminal_norms({"ops": [deepcopy(_operation("prsTerm", *wires, **marks))]}, [ROW, OTHER], {})["ops"][0]["terminalNorm"] == plain, marks
    assert [(row["section"], row["wires"]) for row in plain["bySection"]] == [("20 AWG", [A(20)]), ("22 AWG", [A(22)])]


def _fixture() -> dict:
    """Two wires by the sum of their copper; the same beside a lone wire of one size; the entry that names them; no norm for them beside a wire that has its own; a lug of two wires."""
    def built(wires, row=ROW, end=None, **marks) -> dict:
        operation = _operation("prsTerm", *wires, **marks)
        operation["ep"] |= end or {}
        return _document([row, OTHER], operation)["operations"][0]
    named = replace(ROW, crimp_height=f"{ROW.crimp_height}; 22+20 AWG: 1,12", pull_force_min=f"{PULL}; 22+20 AWG: 47")
    lug = replace(ROW, article="НВИ 1.5-4", applicator="", mm2_from="0,5", mm2_to="1,5", awg_from="20", awg_to="16", crimp_height="", pull_force_min="18 AWG: 90; 16 AWG: 135")
    return {"summed": built((A(20), A(20)), end=DOUBLE), "beside": built((A(20), A(20), A(20)), pins=["1", "1", "2"]), "named": built((A(22), A(20)), named, DOUBLE),
            "held": built((A(22), A(22), A(20)), pins=["1", "1", "2"]), "lug": built(("НВ4 0,75 красный", "НВ4 0,75 красный"), lug, {**DOUBLE, "termArt": "НВИ 1.5-4"})}


def test_the_screens_read_what_the_builder_makes():
    assert json.loads(FIXTURE.read_text(encoding="utf-8")) == json.loads(json.dumps(_fixture(), ensure_ascii=False))


if __name__ == "__main__":
    FIXTURE.write_text(json.dumps(_fixture(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
