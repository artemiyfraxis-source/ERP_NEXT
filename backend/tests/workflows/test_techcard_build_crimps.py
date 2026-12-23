"""The terminal norm of a card is the norm of the crimp (22.12.2026): the wires that share a contact are judged by the sum of
their sections — where the card says in one way which wires these are; an article is found whichever decimal sign it is
written with, an empty norm says why — and a card with none of this gets, byte for byte, the norm it had."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from uuid import uuid4

import pytest

from app.modules.references.application import (
    RecordArchiveCommand, ReplaceSnapshotCommand, TechRecordInput, replace_snapshot, set_record_archived,
)
from app.modules.references.domain import TechOperationRecord, TechOperationTab
from app.modules.references.infrastructure import SqlAlchemyReferencesUnitOfWork
from app.modules.references.load_mirror import ACTOR
from app.modules.references.technology import TECH_SNAPSHOT_SCHEMA_VERSION, TerminalRecord
from app.modules.techcards import etk_derive
from app.modules.techcards.etk_builder import build_etk
from app.modules.techcards.project_cards import ProjectTechcard, TechcardStatus
from app.workflows import etk_refresh
from app.workflows.techcard_build import Refs, enrich_terminal_norms, load_refs, with_technology
from tests.references.test_load_mirror import sessions  # noqa: F401  (fixture)
from tests.workflows.test_etk_refresh import CARDS, base  # noqa: F401  (fixture)

NOW = datetime(2026, 12, 22, 12, 0)
SIZES = {"0.2": 24, "0.35": 22, "0.5": 20, "0.75": 18, "1": 17, "1.5": 16, "2.5": 14, "4": 12}
LUG = {"terArticle": "НВИ 2.5-4", "terManufacturer": "КВТ", "terApplicator": "M32", "terStrip": "5–6", "terPullForceMin": "16 AWG: 135; 14 AWG: 200",
       "awgFrom": "16", "awgTo": "14", "mm2From": "1,5", "mm2To": "2,5", "Тип разъема": "Обжимная клемма"}
WIDE = {**LUG, "terArticle": "НВИ 6.0-4", "terApplicator": "M33", "terPullForceMin": "20 AWG: 60; 18 AWG: 90; 16 AWG: 135; 14 AWG: 200; 12 AWG: 275",
        "awgFrom": "20", "awgTo": "12", "mm2From": "0,5", "mm2To": "4"}
SYM = {"terArticle": "SYM-001T-P0.6", "terManufacturer": "JST", "terApplicator": "S11/M11/A7", "terStrip": "2,5", "awgFrom": "28", "awgTo": "22",
       "terCrimpHeight": "28 AWG: 0,76 - 0,80; 26 AWG: 0,80 - 0,90; 24 AWG: 0,85 - 0,95; 22 AWG: 0,90 - 1,00",
       "terPullForceMin": "28 AWG: 9,8; 26 AWG: 14,7; 24 AWG: 19,6; 22 AWG: 34,3"}
RECORDS = tuple(TerminalRecord.from_fields(row) for row in (LUG, WIDE, SYM))


UNKNOWN = ""  # the section of a joint whose wires are not known: the sheets then name the wire, the builder «сечение не определено»


def _op(article: str, *wires, pins: list[str] | None = None, **endpoint) -> dict:
    """One hand crimp: `wires` — names or (name, qty) or (name, qty, cores)."""
    rows = [(wire,) if isinstance(wire, str) else wire for wire in wires]
    return {"type": "prsTerm", "opKey": "prsTermA1", "opNum": "PRS_X", "side": "A", "ep": {"termArt": article, "termName": "Деталь", **endpoint},
            "wires": [{"art": row[0], "name": row[0], "qty": row[1] if len(row) > 1 else 1, **({"cores": row[2]} if len(row) > 2 else {})}
                      for row in rows], **({"pins": pins} if pins else {})}


def _norm(operation: dict, records=RECORDS, wire_rows=()) -> dict:
    return enrich_terminal_norms({"ops": [operation]}, records, SIZES, wire_rows)["ops"][0]["terminalNorm"]


def _rows(norm: dict) -> dict[str, list[str]]:
    return {row["section"]: row["wires"] for row in norm["bySection"]}


# ── The article ──

def test_one_wire_takes_its_norm_whichever_decimal_sign_the_card_writes():
    comma, dot = _norm(_op("НВИ 2,5-4", "НВ4 1,5 красный")), _norm(_op("НВИ 2.5-4", "НВ4 1,5 красный"))
    assert comma == dot == {
        "applicator": "M32", "crimpHeight": "", "pullForce": "135",
        "bySection": [{"section": "1,5 мм² (16 AWG)", "crimpHeight": "", "pullForce": "135", "applicator": "M32", "rangeOnly": True,
                       "found": True, "wires": ["НВ4 1,5 красный"], "strip": "5–6"}]}


def _base_of_lugs(sessions, *rows: tuple[str, str]):  # noqa: F811
    """(the reader of the base, «В архив» by article): lugs (article, force of 16 AWG) in the order given."""
    factory = lambda: SqlAlchemyReferencesUnitOfWork(sessions)  # noqa: E731
    replace_snapshot(ReplaceSnapshotCommand(
        schema_version=TECH_SNAPSHOT_SCHEMA_VERSION, source_updated_at=None, actor=ACTOR, now=NOW, records=(TechRecordInput(
            tab=TechOperationTab.TERMINAL, display_text="SYM-001T-P0.6", search_text="", source_sheet="БД.ТЕР", sort_key="z", fields=SYM),)), factory())
    stored = {}
    for position, (article, pull) in enumerate(rows):
        stored[article] = TechOperationRecord.create(
            tab=TechOperationTab.LUG, display_text=article, search_text="", source_sheet="", sort_key=str(position),
            fields={**LUG, "terArticle": article, "terPullForceMin": f"16 AWG: {pull}"}, edited_in_erp=True)
        with factory() as uow:
            uow.tech_operations.save(stored[article])
            uow.commit()

    def shelve(article: str) -> None:
        set_record_archived(RecordArchiveCommand(record_id=stored[article].id, reason="дубль", actor=ACTOR, now=NOW, archive=True), factory())
    return (lambda: tuple(TerminalRecord.from_fields(row) for row in load_refs(factory).terminal_rows)), shelve


@pytest.mark.parametrize("archived_first", [True, False])
def test_an_active_row_gives_the_norm_whatever_spelling_the_archived_one_and_the_card_have(sessions, archived_first):  # noqa: F811
    """«НВИ 2,5-4» went to the archive, «НВИ 2.5-4» is the row: a card that says «НВИ 2,5-4» — the archived one letter by
    letter — takes the active one (coordinator 22.12.2026). An archived row nobody replaces still gives its norm."""
    rows = [("НВИ 2,5-4", "1"), ("НВИ 2.5-4", "135")]
    records, shelve = _base_of_lugs(sessions, *(rows if archived_first else rows[::-1]), ("НВИ 9,5-4", "9"))
    pull = lambda article: _norm(_op(article, "НВ4 1,5"), records())["pullForce"]  # noqa: E731
    assert (pull("НВИ 2,5-4"), pull("НВИ 2.5-4"), pull("НВИ 9.5-4")) == ("", "", "9")  # two active rows of one lug: neither's
    shelve("НВИ 2,5-4")
    shelve("НВИ 9,5-4")
    assert (pull("НВИ 2,5-4"), pull("НВИ 2.5-4"), pull("НВИ 2,5 4"), pull("НВИ 9.5-4")) == ("135", "135", "135", "9")
    shelve("НВИ 2.5-4")  # nobody is active: the card's own spelling again
    assert pull("НВИ 2,5-4") == "1"


def test_two_rows_that_read_as_one_article_give_no_norm_and_are_both_named(sessions):  # noqa: F811
    records, _shelve = _base_of_lugs(sessions, ("НВИ 2,5-4", "1"), ("НВИ 2.5-4", "135"), ("НВИ 25-4", "900"))
    for asked in ("НВИ 2,5 4", "НВИ 2.5-4"):  # one of the two letter by letter as well
        norm = _norm(_op(asked, "НВ4 1,5"), records())
        assert (norm["pullForce"], norm["applicator"], norm["bySection"][0]["found"]) == ("", "⚠ НЕТ ДАННЫХ", False)
        assert norm["gaps"] == [{"section": "1,5 мм² (16 AWG)", "reason": "ambiguous_row", "wires": ["НВ4 1,5"], "rows": ["НВИ 2,5-4", "НВИ 2.5-4"]}]
    # «25» is another lug: alone in the base it is not found by «2,5».
    alone = tuple(record for record in records() if record.article == "НВИ 25-4")
    assert [gap["reason"] for gap in _norm(_op("НВИ 2,5-4", "НВ4 1,5"), alone)["gaps"]] == ["no_row"]


# ── Which wires meet in a contact ──

def test_two_wires_in_one_lug_are_one_crimp_of_their_sum():
    norm = _norm(_op("НВИ 2,5-4", "НВ4 1,5 красный", "НВ4 1,5 черный", double=True, perTerm=2))
    assert norm["bySection"] == [
        {"section": "3 мм² (два провода)", "crimpHeight": "", "pullForce": "", "applicator": "", "rangeOnly": False, "found": False,
         "wires": ["НВ4 1,5 красный", "НВ4 1,5 черный"], "strip": "5–6"}]  # the strip is the lug's, whatever is crimped into it
    assert (norm["crimpHeight"], norm["pullForce"], norm["applicator"]) == ("", "", "M32")
    assert norm["gaps"] == [{"section": "3 мм² (два провода)", "reason": "out_of_range", "wires": ["НВ4 1,5 красный", "НВ4 1,5 черный"],
                             "joint": True, "range": "1,5–2,5 мм²"}]
    fits = _norm(_op("НВИ 6,0-4", "НВ4 1,5 красный", "НВ4 0,75 черный", double=True))  # perTerm not said: two
    assert (fits["pullForce"], fits["bySection"][0]["found"], fits["bySection"][0]["strip"], "gaps" in fits) == ("200", True, "5–6", False)
    # One wire beyond the range keeps the row it had, without a strip: its cards get no revision for it.
    assert _norm(_op("НВИ 2,5-4", "НВ4 0,75"))["bySection"][0]["strip"] == ""
    # Rows of one terminal that strip differently: whose length it would be nobody can say.
    rows = tuple(replace(RECORDS[0], strip=strip) for strip in ("5–6", "7"))
    assert _norm(_op("НВИ 2,5-4", "НВ4 1,5", "НВ4 1,5", double=True), rows)["bySection"][0]["strip"] == ""


@pytest.mark.parametrize(("wires", "endpoint", "expected"), [
    (["НВ4 0,5", "НВ4 1,5"], {}, {"2 мм² (два провода)": ["НВ4 0,5", "НВ4 1,5"]}),  # one terminal: they can only meet each other
    ([("НВ4 0,75", 2)], {}, {"1,5 мм² (два провода)": ["НВ4 0,75"]}),
    ([("НВ4 0,75", 4)], {}, {"1,5 мм² (два провода)": ["НВ4 0,75"]}),  # one row of four: two terminals of the same two
    ([("ПВВС 2x0,75 мм²", 1, 2)], {}, {"1,5 мм² (два провода)": ["ПВВС 2x0,75 мм²"]}),
    (["НВ4 0,5", "НВ4 0,75", "НВ4 1,5"], {"perTerm": 3}, {"2,75 мм² (три провода)": ["НВ4 0,5", "НВ4 0,75", "НВ4 1,5"]}),
    ([("НВ4 0,5", 2), "НВ4 1,5"], {"perTerm": 3}, {"2,5 мм² (три провода)": ["НВ4 0,5", "НВ4 1,5"]}),
    (["НВ4 0,5", "НВ4 1,5"], {"perTerm": 3}, {"2 мм² (два провода)": ["НВ4 0,5", "НВ4 1,5"]}),  # fewer than fit: one terminal
    (["НВ4 1,5"], {}, {"1,5 мм² (16 AWG)": ["НВ4 1,5"]}),
    # Two terminals and four wires, a row each: the sheet lists who meets whom.
    (["НВ4 0,5", "НВ4 1,5", "НВ4 0,75", "НВ4 0,75 б"], {}, {"2 мм² (два провода)": ["НВ4 0,5", "НВ4 1,5"], "1,5 мм² (два провода)": ["НВ4 0,75", "НВ4 0,75 б"]}),
])
def test_without_contacts_the_joint_is_known_where_the_card_can_mean_one_thing(wires, endpoint, expected):
    assert _rows(_norm(_op("НВИ 6,0-4", *wires, double=True, **endpoint))) == expected


@pytest.mark.parametrize(("wires", "endpoint"), [
    ([("НВ4 1,5", 2), "НВ4 0,5", "НВ4 0,75"], {}),  # A×2, B, C: two terminals, and A + A with B + C or A + B with A + C
    ([("НВ4 0,5", 2), ("НВ4 1,5", 2)], {}), ([("НВ4 1,5 к", 2), "НВ4 1,5 ч", "НВ4 1,5 б"], {}),
    (["НВ4 1,5", "НВ4 1,5", "НВ4 1,5"], {}), ([("НВ4 1,5", 3)], {}),  # an odd wire: which one is alone?
    (["НВ4 0,5", "НВ4 0,5", "НВ4 0,5", "НВ4 0,5"], {"perTerm": 3}),
])
def test_wires_that_do_not_divide_into_the_terminals_in_one_way_have_no_norm(wires, endpoint):
    """Coordinator 22.12.2026: no norm for a joint that may not exist, nor one wire's norm in a terminal that holds two."""
    norm = _norm(_op("НВИ 6,0-4", *wires, double=True, **endpoint))
    names = [wire if isinstance(wire, str) else wire[0] for wire in wires]
    [row] = norm["bySection"]
    assert (row["section"], row["wires"]) == (UNKNOWN, list(dict.fromkeys(names)))
    assert (row["found"], row["pullForce"], row["strip"], norm["pullForce"], norm["applicator"]) == (False, "", "5–6", "", "M33")
    assert norm["gaps"] == [{"section": UNKNOWN, "reason": "pairing_unknown", "wires": list(dict.fromkeys(names)), "joint": True}]


def _sheet(operation: dict) -> dict:
    return build_etk(enrich_terminal_norms({"partQty": 1, "ops": [operation]}, RECORDS, SIZES), CARDS)


def test_the_joints_are_the_ones_the_sheet_lists():
    """The builder lists the next `perTerm` rows as one terminal; the norm is given for exactly these pairs."""
    [operation] = _sheet(_op("НВИ 6,0-4", "НВ4 0,5 синий", "НВ4 1,5 синий", "НВ4 0,75 белый", "НВ4 0,75 чёрный", double=True))["operations"]
    assert [row["name"].split(", обжаты")[0] for row in operation["result"]] == ["НВ4 0,5 синий + НВ4 1,5 синий", "НВ4 0,75 белый + НВ4 0,75 чёрный"]
    assert _rows({"bySection": operation["fields"]["crimpBySection"]}) == {
        "2 мм² (два провода)": ["НВ4 0,5 синий", "НВ4 1,5 синий"], "1,5 мм² (два провода)": ["НВ4 0,75 белый", "НВ4 0,75 чёрный"]}


def test_contacts_that_pair_the_wires_otherwise_than_the_sheet_leave_no_norm():
    """Contacts 1, 2, 1, 2: the joint is 1,5 + 1,5, the fitter reads «1,5 + 0,5» (coordinator 22.12.2026, until the sheet
    lists the terminals by contacts)."""
    wires = ("НВ4 1,5 синий", "НВ4 0,5 синий", "НВ4 1,5 белый", "НВ4 0,5 белый")
    crossed = _op("НВИ 6,0-4", *wires, pins=["1", "2", "1", "2"], double=True)
    norm = _norm(crossed)
    assert (_rows(norm), norm["pullForce"]) == ({UNKNOWN: list(wires)}, "")
    assert norm["gaps"] == [{"section": UNKNOWN, "reason": "pairing_differs", "wires": list(wires), "joint": True}]
    built = _sheet(crossed)
    assert [row["name"].split(", обжаты")[0] for row in built["operations"][0]["result"]] == [" + ".join(wires[:2]), " + ".join(wires[2:])]
    assert ("Операция 1 (PRS_X): нет нормы терминала НВИ 6,0-4 для соединения проводов — на листе и по контактам они сведены по-разному: "
            "«НВ4 1,5 синий», «НВ4 0,5 синий», «НВ4 1,5 белый», «НВ4 0,5 белый»") in built["warnings"]
    # The sheets read the row as any crimp of an unknown section: the contact's strip and the wires, no text in place of a section.
    assert [(end["section"], end["wire"], end["pullForce"], end["strip"]) for end in built["operations"][0]["fields"]["crimpEnds"]] == [
        ("", "НВ4", "", "5–6")]
    # A contact each: by contacts nobody meets anybody.
    assert _norm(_op("НВИ 6,0-4", *wires, pins=["1", "2", "3", "4"], double=True))["gaps"][0]["reason"] == "pairing_differs"
    # One row of two wires: together in contact 1, or apart in 1 and 2.
    assert [_rows(_norm(_op("НВИ 6,0-4", ("НВ4 0,75", 2), pins=[pins], double=True))) for pins in ("1, 1", "1, 2")] == [
        {"1,5 мм² (два провода)": ["НВ4 0,75"]}, {UNKNOWN: ["НВ4 0,75"]}]
    # Said as the sheet lists them — the norm; the order of the contacts is not the point, an odd wire alone in its own neither.
    for pins in (["1", "1", "2", "2"], ["2", "2", "1", "1"]):
        assert _rows(_norm(_op("НВИ 6,0-4", *wires, pins=pins, double=True))) == {"2 мм² (два провода)": list(wires)}
    odd = _norm(_op("НВИ 6,0-4", *wires[:3], pins=["1", "1", "2"], double=True))
    assert _rows(odd) == {"2 мм² (два провода)": list(wires[:2]), "1,5 мм² (16 AWG)": [wires[2]]}
    # Only some of the contacts are said: enough for one terminal, unless they part its wires.
    assert _norm(_op("НВИ 6,0-4", *wires, pins=["1", "", "1", ""], double=True))["gaps"][0]["reason"] == "pairing_unknown"
    assert _rows(_norm(_op("НВИ 6,0-4", *wires[:2], pins=["1", ""], double=True))) == {"2 мм² (два провода)": list(wires[:2])}
    assert _norm(_op("НВИ 6,0-4", *wires[:3], pins=["1", "2", ""], double=True, perTerm=3))["gaps"][0]["reason"] == "pairing_unknown"


def test_wires_of_one_name_are_told_apart_by_the_length_the_sheet_prints():
    def norm(*pins: str) -> dict:
        operation = _op("НВИ 6,0-4", *["НВ4 0,75"] * 4, pins=list(pins), double=True)
        for wire, length in zip(operation["wires"], (170, 100, 170, 100)):
            wire["length"] = length
        return _norm(operation)
    assert _rows(norm("1", "1", "2", "2")) == {"1,5 мм² (два провода)": ["НВ4 0,75"]}
    assert _rows(norm("1", "2", "2", "1")) == {"1,5 мм² (два провода)": ["НВ4 0,75"]}  # 170 with 100 again
    assert norm("1", "2", "1", "2")["gaps"][0]["reason"] == "pairing_differs"  # 170 with 170, the sheet says «170мм + 100мм»


def test_a_doubled_contact_among_single_ones():
    """`doublePins`: two wires in contact 3, one in each of the others. The single wires keep their norm, the joint has its
    own row — here outside the contact's range — and the operation's text says whose the values are."""
    wires = (("НВ4 0,2 красный", 2), "НВ4 0,2 чёрный")
    norm = _norm(_op("SYM-001T-P0.6", *wires, pins=["1, 3", "3"], doublePins=[3]))
    assert _rows(norm) == {"24 AWG": ["НВ4 0,2 красный"], "0,4 мм² (два провода)": ["НВ4 0,2 красный", "НВ4 0,2 чёрный"]}
    assert [(row["found"], row["crimpHeight"], row["strip"]) for row in norm["bySection"]] == [(True, "0,85 - 0,95", "2,5"), (False, "", "2,5")]
    assert (norm["crimpHeight"], norm["pullForce"]) == ("24 AWG: 0,85 - 0,95", "24 AWG: 19,6")
    assert [gap["reason"] for gap in norm["gaps"]] == ["out_of_range"]
    # Thinner wires fit together: two norms, no gap.
    thin = _norm(_op("SYM-001T-P0.6", ("UL1007 26AWG", 3), "UL1007 28AWG", pins=["1-3", "3"], doublePins=[3]))
    assert [(row["section"], row["crimpHeight"]) for row in thin["bySection"]] == [("26 AWG", "0,80 - 0,90"), ("0,21 мм² (два провода)", "0,85 - 0,95")]
    assert "gaps" not in thin


def test_a_doubled_contact_whose_wires_are_not_said_gives_none_of_them_a_norm_of_its_own():
    wires = (("НВ4 0,2 красный", 2), "НВ4 0,2 чёрный")
    unsaid = _norm(_op("SYM-001T-P0.6", *wires, doublePins=[3]))
    assert _rows(unsaid) == {UNKNOWN: ["НВ4 0,2 красный", "НВ4 0,2 чёрный"]}
    assert unsaid["gaps"] == [{"section": UNKNOWN, "reason": "pairing_unknown", "wires": ["НВ4 0,2 красный", "НВ4 0,2 чёрный"], "joint": True}]
    assert (unsaid["crimpHeight"], unsaid["pullForce"]) == ("", "")
    # The wire said to be alone in contact 1 keeps its norm; the one said to be in contact 3 is in the joint, with one of the rest.
    part = _norm(_op("SYM-001T-P0.6", "UL1007 26AWG", "UL1007 28AWG", "НВ4 0,2 белый", "НВ4 0,2 чёрный", pins=["1", "3", "", ""], doublePins=[3]))
    assert _rows(part) == {"26 AWG": ["UL1007 26AWG"], UNKNOWN: ["UL1007 28AWG", "НВ4 0,2 белый", "НВ4 0,2 чёрный"]}
    assert part["crimpHeight"] == "26 AWG: 0,80 - 0,90"


def test_a_contact_made_for_two_wires_takes_the_makers_norm_of_these_two():
    """JST SLF-42T-P1.3E: its norms are of wires together, its AWG and мм² cells — of each wire (public catalogue data)."""
    contact = TerminalRecord.from_fields({
        "terArticle": "SLF-42T-P1.3E", "terManufacturer": "JST", "terApplicator": "SLF/M42", "terStrip": "3,0 - 3,5", "awgFrom": "22", "awgTo": "20",
        "mm2From": "0,3", "mm2To": "0,5", "terCrimpHeight": "22+22 AWG: 1,00–1,10; 22+20 AWG: 1,05–1,15; 20+20 AWG: 1,10–1,20",
        "terPullForceMin": "22+22 AWG: 44,1; 20+20 AWG: 63,7"})
    norm = _norm(_op("SLF-42T-P1.3E", "НВ4 0,35 красный", "НВ4 0,35 чёрный", double=True), (contact,))
    assert norm == {"applicator": "SLF/M42", "crimpHeight": "1,00–1,10", "pullForce": "44,1", "bySection": [
        {"section": "0,7 мм² (два провода)", "crimpHeight": "1,00–1,10", "pullForce": "44,1", "applicator": "SLF/M42", "rangeOnly": False,
         "found": True, "wires": ["НВ4 0,35 красный", "НВ4 0,35 чёрный"], "strip": "3,0 - 3,5"}]}
    # A pair he does not list, and one wire: no number; the listed wires in the reason of the pair.
    for wires, told in ((("НВ4 0,2", "НВ4 0,2"), {"section": "0,4 мм² (два провода)", "reason": "out_of_range", "joint": True, "listed": "22+22, 22+20, 20+20 AWG"}),
                        (("НВ4 0,35",), {"section": "0,35 мм² (22 AWG)", "reason": "for_several"})):
        bare = _norm(_op("SLF-42T-P1.3E", *wires, double=len(wires) > 1), (contact,))
        assert (bare["crimpHeight"], bare["pullForce"], bare["bySection"][0]["found"], bare["bySection"][0]["strip"]) == ("", "", False, "3,0 - 3,5")
        assert bare["gaps"] == [{**told, "wires": list(dict.fromkeys(wires))}]


def test_a_wire_named_by_a_list_in_mm2_has_the_contacts_strip_and_one_beyond_it_says_what_it_is_calculated_from():
    """TE 5-1534116-1 of the mirror: the list gives 0,35–0,5 мм², the row's range ends at 0,35."""
    contact = TerminalRecord(article="5-1534116-1", maker="TE", applicator="AP-5", strip="3,5", awg_from="24", awg_to="22", mm2_from="0,2", mm2_to="0,35", crimp_height="0,35 - 0,5 мм2: 0,80")
    norm = _norm(_op("5-1534116-1", "НВ4 0,5"), (contact,))
    assert norm == {"applicator": "AP-5", "crimpHeight": "0,80", "pullForce": "", "bySection": [
        {"section": "0,5 мм² (20 AWG)", "crimpHeight": "0,80", "pullForce": "", "applicator": "AP-5", "rangeOnly": True, "found": True, "wires": ["НВ4 0,5"], "strip": "3,5"}]}
    [thick] = _norm(_op("5-1534116-1", "НВ4 0,75"), (contact,))["bySection"]
    assert (thick["crimpHeight"], thick["crimpHeightFrom"], thick["found"]) == ("0,88", "0,5 мм²", False)
    [told] = [text for text in build_etk(enrich_terminal_norms({"partQty": 1, "ops": [_op("5-1534116-1", "НВ4 0,75")]}, (contact,), SIZES), CARDS)["warnings"] if "5-1534116-1" in text]
    assert "для 0,75 мм² (18 AWG) расчётная, вне диапазона производителя — высота обжима от 0,5 мм² +10 %, отрыв не задан" in told


def test_a_norm_written_for_two_wires_never_reaches_an_operation_of_one():
    """«сдвоенный провод 22 AWG: 1,10» was found for one 22 AWG wire, without a warning (review of #1622, round 4)."""
    cells = {"terArticle": "T-22", "terApplicator": "AP-1", "awgFrom": "24", "awgTo": "22", "terPullForceMin": "24 AWG: 29,3"}
    contact = TerminalRecord.from_fields({**cells, "terCrimpHeight": "24 AWG: 0,85; сдвоенный провод 22 AWG: 1,10"})
    one = _norm(_op("T-22", "UL1007 22AWG", "UL1007 24AWG"), (contact,))
    assert (one["crimpHeight"], one["pullForce"]) == ("24 AWG: 0,85", "24 AWG: 29,3")
    assert one["gaps"] == [{"section": "22 AWG", "reason": "for_several", "wires": ["UL1007 22AWG"]}]
    pair = _op("T-22", "UL1007 22AWG к", "UL1007 22AWG ч", double=True)
    assert (_norm(pair, (contact,))["crimpHeight"], "gaps" in _norm(pair, (contact,))) == ("1,10", False)
    # Two different heights for these two wires: neither, and the reason says for what they are given.
    twice = TerminalRecord.from_fields({**cells, "terCrimpHeight": "2 x 22 AWG: 1,10; 22+22 AWG: 1,15"})
    norm = _norm(pair, (twice,))
    assert (norm["crimpHeight"], norm["bySection"][0]["found"]) == ("", False)
    assert norm["gaps"] == [{"section": norm["bySection"][0]["section"], "reason": "ambiguous_entry", "wires": ["UL1007 22AWG к", "UL1007 22AWG ч"],
                             "joint": True, "nearest": "22+22 AWG"}]


def test_equal_ends_in_one_operation_are_crimped_each_by_its_own_table():
    """«× 2» (`groupEnds`): `wires` hold both ends together, so only the table says that contact 1 of each end has two."""
    def ends(*rows: tuple[str, str], names=("e1", "e2")) -> list[dict]:
        return [{"epId": end, "label": end, "wire": wire, "pin": pin} for end in names for wire, pin in rows]
    thin, thick = "НВ4 0,75 синий", "НВ4 1,5 белый"
    operation = {**_op("НВИ 6,0-4", (thin, 2), (thick, 4), doublePins=[1]), "epIds": ["e1", "e2"], "units": 2,
                 "groupEnds": ends((thin, "1"), (thick, "1"), (thick, "2"))}
    assert _rows(_norm(operation)) == {"2,25 мм² (два провода)": [thin, thick], "1,5 мм² (16 AWG)": [thick]}
    foreign = {**operation, "groupEnds": [*operation["groupEnds"], *ends(("НВ4 9", "1"), (thick, "1"), names=("e3",))]}
    assert _norm(foreign)["gaps"] == [{"section": UNKNOWN, "reason": "no_section", "wires": [thick], "joint": True}]
    assert _rows(_norm(foreign))[UNKNOWN] == [thick]

    # A double crimp of each end: by its contacts, or by the order of its table — and as the sheet lists the wires.
    double = {**_op("НВИ 6,0-4", (thin, 2), (thick, 2), double=True), "epIds": ["e1", "e2"], "units": 2}
    for pin in ("1", ""):
        assert _rows(_norm({**double, "groupEnds": ends((thin, pin), (thick, pin))})) == {"2,25 мм² (два провода)": [thin, thick]}
    for rows in (((thin, "1"), (thick, "2")), ((thin, ""), ("НВ4 9", ""))):  # apart by contacts; a wire the operation has not
        assert [gap["reason"] for gap in _norm({**double, "groupEnds": ends(*rows)})["gaps"]] == ["pairing_differs"]


def test_a_folded_core_is_judged_as_before_and_two_of_them_as_a_joint():
    folded = _norm(_op("SYM-001T-P0.6", "МГТФ 0,12 мм²", fold=True))
    assert folded == {
        "applicator": "S11/M11/A7", "crimpHeight": "0,85 - 0,95", "pullForce": "19,6",
        "bySection": [{"section": "0,24 мм² (24 AWG)", "crimpHeight": "0,85 - 0,95", "pullForce": "19,6", "applicator": "S11/M11/A7",
                       "rangeOnly": False, "found": True, "wires": ["МГТФ 0,12 мм²"], "strip": "2,5"}]}
    assert list(_rows(_norm(_op("НВИ 6,0-4", "НВ4 0,5", "НВ4 0,5", fold=True, double=True)))) == ["2 мм² (два провода)"]


def test_both_sides_of_a_cut_are_judged_each_by_its_own_contact():
    operation = {**_op("НВИ 2,5-4", "НВ4 1,5"), "type": "cutWireCrimp", "epB": {"termArt": "НВИ 6,0-4"}}
    enriched = enrich_terminal_norms({"ops": [operation]}, RECORDS, SIZES)["ops"][0]
    assert (enriched["terminalNorm"]["applicator"], enriched["terminalNormB"]["applicator"]) == ("M32", "M33")


# ── Why there is no norm ──

def test_an_empty_norm_says_why_beside_the_rows():
    norm = _norm(_op("SYM-001T-P0.6", "UL1007 30AWG", "UL1007 26AWG", "Сервопривод покупной"))
    assert norm["gaps"] == [{"section": "30 AWG", "reason": "out_of_range", "wires": ["UL1007 30AWG"], "range": "28–22 AWG (0,08–0,33 мм²)"},
                            {"section": "", "reason": "no_section", "wires": ["Сервопривод покупной"]}]
    assert not any({"gaps", "reason"} & set(row) for row in norm["bySection"])
    assert [gap["reason"] for gap in _norm(_op("НЕТ-1", "НВ4 1,5"))["gaps"]] == ["no_row"]
    assert "gaps" not in _norm(_op("SYM-001T-P0.6"))  # nothing crimped: the card warns about the wires itself


def test_a_section_read_from_a_cable_name_is_proposed_for_the_base_and_gives_no_norm():
    """A crimp norm comes from a base row; «2x1,5» in a name is a guess (coordinator 22.12.2026)."""
    name = "ВВГнг(А)-0,66 2x1,5"
    proposal = {"section": "", "reason": "section_from_name", "proposed": "1,5 мм²", "wires": [name]}
    for rows in ([], [{"Марка": name}]):  # no row, or a row with an empty section
        norm = _norm(_op("НВИ 2,5-4", (name, 1, 2), "Жгут покупной"), wire_rows=rows)
        assert (norm["bySection"], norm["pullForce"], norm["crimpHeight"]) == ([], "", "")
        assert norm["gaps"] == [proposal, {"section": "", "reason": "no_section", "wires": ["Жгут покупной"]}]
    # Loaded into the base, the row gives the norm.
    loaded = _norm(_op("НВИ 2,5-4", (name, 1, 2)), wire_rows=[{"Марка": name, "Сечение, мм2": "1,5"}])
    assert (_rows(loaded), loaded["pullForce"], "gaps" in loaded) == ({"1,5 мм² (16 AWG по сечению)": [name]}, "135", False)
    # In a joint the cable to blame is named, not the wire beside it; the joint keeps its row, without a number.
    joint = _norm(_op("НВИ 2,5-4", "НВ4 0,75", name, double=True))
    assert joint["gaps"] == [{**proposal, "joint": True}]
    assert [(row["section"], row["wires"], row["found"], row["strip"]) for row in joint["bySection"]] == [(UNKNOWN, ["НВ4 0,75", name], False, "5–6")]


def test_a_number_given_without_a_section_is_not_called_a_missing_norm():
    """A row with one height and no AWG list: a wire of unknown section gets it as before — and the card must not say beside
    it that there is no norm (coordinator 22.12.2026)."""
    plain = TerminalRecord(article="T-1", applicator="AP-1", strip="3", awg_from="26", awg_to="22", crimp_height="0,85", pull_force_min="50")
    cable = "ВВГнг(А)-0,66 2x1,5"
    norm = _norm(_op("T-1", "Жгут покупной", cable), (plain,))
    assert (norm["crimpHeight"], norm["pullForce"], norm["bySection"]) == ("0,85", "50", [])  # the numbers are what they were
    assert norm["gaps"] == [{"section": "", "reason": "section_unconfirmed", "wires": ["Жгут покупной"]},
                            {"section": "", "reason": "section_unconfirmed", "proposed": "1,5 мм²", "wires": [cable]}]
    # Where the operation shows another wire's own norm, or nothing, the unknown wire has none.
    assert [gap["reason"] for gap in _norm(_op("T-1", "Жгут покупной", "UL1007 24AWG"), (plain,))["gaps"]] == ["no_section"]
    assert [gap["reason"] for gap in _norm(_op("SYM-001T-P0.6", "Жгут покупной"))["gaps"]] == ["no_section"]


# ── Issued cards ──

def _refs() -> Refs:
    return Refs(snapshot={"schema_version": 14, "source_updated_at": None, "imported_at": NOW.isoformat()},
                terminal_rows=(LUG, WIDE, SYM), gost_awg=SIZES)


def _card(*operations: dict) -> dict:
    return {"assemblyIndex": "КБ1", "assemblyName": "Жгут", "partQty": 1, "ops": list(operations)}


def _issued(inputs: dict, document: dict) -> ProjectTechcard:
    return ProjectTechcard(id=uuid4(), version=1, project="100К.", item_index="КБ1", product_name="Жгут", source_calculation="", deadline=None,
                           status=TechcardStatus.ISSUED, revision=1, document=document, manual_operation_keys=(), created_at=NOW, updated_at=NOW,
                           issued_at=NOW, inputs=inputs)


def _before_the_reasons(inputs: dict, refs: Refs | None = None) -> dict:
    """The document the release before this one stored: the same norms, no `gaps`; a row without a number was «found»."""
    def enrich(config):
        enriched = with_technology(config, refs=refs or _refs())[0]
        for operation in enriched["ops"]:
            operation["terminalNorm"].pop("gaps", None)
            for row in operation["terminalNorm"]["bySection"]:
                if operation["ep"]["termArt"] in SILENT:
                    row["found"] = True
        return enriched
    document, conflicts = etk_derive.derive(inputs, {}, enrich, CARDS)
    assert document is not None and conflicts == []
    return document


EMPTY_LUG = {**LUG, "terArticle": "НК 95-10", "terPullForceMin": "", "awgFrom": "", "awgTo": "", "mm2From": "95", "mm2To": "95"}
GAPPY = {**SYM, "terArticle": "SYM-GAP", "terCrimpHeight": "24 AWG: 0,85 - 0,95", "terPullForceMin": "24 AWG: 19,6"}
GAPPY_LUG = {**LUG, "terArticle": "НВИ-GAP", "awgTo": "12", "mm2To": "4"}
SILENT = {EMPTY_LUG["terArticle"], GAPPY_LUG["terArticle"]}  # «found» in the documents of the release before, without a number
HEAD = "Операция 1 (PRS_X): нет нормы терминала"
REWORDED = [
    # The wire was outside the contact's range before and is now: the warning only says so.
    (_op("SYM-001T-P0.6", ("UL1007 30AWG", 10)), [f"{HEAD} SYM-001T-P0.6 для 30 AWG"],
     [f"{HEAD} SYM-001T-P0.6 для 30 AWG — вне диапазона производителя 28–22 AWG (0,08–0,33 мм²)"]),
    # Two missing norms of one operation in one line — now each with its reason: the same two.
    (_op("SYM-GAP", "UL1007 30AWG", "UL1007 26AWG"), [f"{HEAD} SYM-GAP для 30 AWG, 26 AWG"],
     [f"{HEAD} SYM-GAP для 30 AWG — вне диапазона производителя 28–22 AWG (0,08–0,33 мм²)", f"{HEAD} SYM-GAP для 26 AWG — в строке нет значения для этого сечения"]),
    # A wire of unknown section: nothing said so before.
    (_op("SYM-001T-P0.6", "Жгут покупной"), [], [f"{HEAD} SYM-001T-P0.6 для «Жгут покупной» — сечение провода не определено"]),
    # The base's row is empty: it was «found», without a number and without a word.
    (_op("НК 95-10", "ПВ3 95 мм²"), [], [f"{HEAD} НК 95-10 для 95 мм² — в строке базы она не заполнена"]),
    # So was a row that gives forces for other sections and no height.
    (_op("НВИ-GAP", "НВ4 4"), [], [f"{HEAD} НВИ-GAP для 4 мм² (12 AWG) — в строке нет значения для этого сечения"]),
]


@pytest.mark.parametrize(("operation", "before", "after", "keyed"), [
    # A card older than `opKey` knows its operation by the whole recipe, «found» of an empty row included; no issued one has such.
    (*case, keyed) for case in REWORDED for keyed in (True, False) if keyed or case[0]["ep"]["termArt"] not in SILENT])
def test_new_words_of_a_missing_norm_alone_revise_no_issued_card(operation, before, after, keyed):
    """An issued card is revised when its norm changes, not when the reason is told: the reason joins its warnings without a
    revision (coordinator 23.12.2026). Without `opKey` one more key in the norm would be «нужна проверка технолога»: such a card
    keeps the words it had."""
    operation = deepcopy(operation)
    if not keyed:
        operation.pop("opKey")
    inputs = _card(operation)
    refs = replace(_refs(), terminal_rows=(LUG, WIDE, SYM, EMPTY_LUG, GAPPY, GAPPY_LUG))
    context = etk_refresh.Context(refs=refs, templates=CARDS, commit="", snapshot=dict(refs.snapshot), builder="b",
                                  reason=etk_refresh.REASON_BUILDER, now=NOW)
    norms = lambda document: [text for text in document["warnings"] if "терминала" in text]  # noqa: E731
    stored = _issued(inputs, _before_the_reasons(inputs, refs))
    assert norms(stored.document) == before

    saved, revision, result = etk_refresh.evaluate(stored, context, saved_sketches=())

    assert (result.status, revision, result.conflicts, list(result.told)) == ("unchanged", None, (), after if keyed else [])
    assert norms(saved.document) == (after if keyed else before) and saved.review_note is None
    assert (saved.revision, {**saved.document, "warnings": 0}) == (stored.revision, {**stored.document, "warnings": 0})
    # Said once: the next run finds the card as its fresh build is.
    assert etk_refresh.evaluate(saved, context, saved_sketches=()) == (None, None, replace(result, told=()))


def _refreshed(inputs: dict, status: TechcardStatus = TechcardStatus.ISSUED, accepted: tuple[str, ...] = ()):
    """What the refresh makes of a card the release before this one built: (its warnings, the card, the revision, the result)."""
    refs = _refs()
    context = etk_refresh.Context(refs=refs, templates=CARDS, commit="", snapshot=dict(refs.snapshot), builder="b", reason=etk_refresh.REASON_BUILDER, now=NOW)
    document = _before_the_reasons(inputs, refs)
    if accepted:
        document["accepted_warnings"] = [{"key": text, "text": text, "reason": "по образцу"} for text in accepted]
    return document["warnings"], *etk_refresh.evaluate(replace(_issued(inputs, document), status=status), context, saved_sketches=())


def test_a_reason_does_not_push_out_the_words_that_were_accepted():
    """«Принято как есть» stands on its words: they stay with it until a revision; the reason of another norm is told."""
    inputs = _card(_op("SYM-001T-P0.6", "UL1007 30AWG"), {**_op("SYM-001T-P0.6", "Жгут покупной"), "opKey": "b"})
    thin = f"{HEAD} SYM-001T-P0.6 для 30 AWG"
    range_, blank = f"{thin} — вне диапазона производителя 28–22 AWG (0,08–0,33 мм²)", f"{HEAD.replace('1', '2')} SYM-001T-P0.6 для «Жгут покупной» — сечение провода не определено"

    before, saved, revision, result = _refreshed(inputs, accepted=(thin,))
    assert (revision, result.told) == (None, (blank,)) and thin in before
    assert sorted(saved.document["warnings"]) == sorted([*before, blank]) and thin not in etk_derive.open_warnings(saved.document)

    # Of the same terminal in the same operation: the accepted words are about the 30 AWG wire only.
    inputs = _card(_op("SYM-001T-P0.6", "UL1007 30AWG", "Жгут покупной"))
    both = f"{HEAD} SYM-001T-P0.6 для «Жгут покупной» — сечение провода не определено"
    before, saved, revision, result = _refreshed(inputs, accepted=(thin,))
    assert (revision, result.told, sorted(saved.document["warnings"])) == (None, (both,), sorted([*before, both]))

    inputs = _card(_op("SYM-001T-P0.6", "UL1007 30AWG"), {**_op("SYM-001T-P0.6", "Жгут покупной"), "opKey": "b"})
    before, saved, _revision, result = _refreshed(inputs)
    assert (result.told, sorted(saved.document["warnings"])) == ((range_, blank), sorted([*(text for text in before if text != thin), range_, blank]))


def test_a_draft_is_never_quiet():
    """A ready draft would be issued without the warning (coordinator 23.12.2026)."""
    before, saved, revision, result = _refreshed(_card(_op("SYM-001T-P0.6", "Жгут покупной")), TechcardStatus.DRAFT)
    assert (result.status, revision, result.told) == ("refreshed", None, ())
    assert set(saved.document["warnings"]) - set(before) == {f"{HEAD} SYM-001T-P0.6 для «Жгут покупной» — сечение провода не определено"}


def test_a_norm_that_does_go_missing_still_revises_the_card():
    """The words are quiet, the norm is not: the terminal's row lost its value for the wire."""
    inputs = _card(_op("SYM-001T-P0.6", "UL1007 26AWG"))
    context = lambda refs: etk_refresh.Context(refs=refs, templates=CARDS, commit="", snapshot=dict(refs.snapshot), builder="b",  # noqa: E731
                                               reason=etk_refresh.REASON_REFERENCE, now=NOW)
    document, _conflicts = etk_derive.derive(inputs, {}, lambda config: with_technology(config, refs=_refs())[0], CARDS)
    emptied = replace(_refs(), terminal_rows=(LUG, WIDE, {**SYM, "terCrimpHeight": "24 AWG: 0,85 - 0,95", "terPullForceMin": ""}))
    _saved, revision, result = etk_refresh.evaluate(_issued(inputs, document), context(emptied), saved_sketches=())
    assert result.status == "revised"
    assert "Операция 1 (PRS_X): нет нормы терминала SYM-001T-P0.6 для 26 AWG — в строке нет значения для этого сечения" in revision.document["warnings"]


def test_an_issued_double_crimp_is_revised_to_the_norm_of_the_joint():
    inputs = _card(_op("НВИ 6,0-4", "НВ4 1,5 красный", "НВ4 0,75 черный", double=True))
    single = deepcopy(inputs)
    single["ops"][0]["ep"]["double"] = False  # what the release before judged: a wire of the two
    document = _before_the_reasons(single)
    document["build_config"]["ops"][0]["ep"]["double"] = True
    assert document["operations"][0]["fields"]["pullForce"] == "1,5 мм² (16 AWG): 135; 0,75 мм² (18 AWG): 90"
    refs = _refs()
    context = etk_refresh.Context(refs=refs, templates=CARDS, commit="", snapshot=dict(refs.snapshot), builder="b",
                                  reason=etk_refresh.REASON_BUILDER, now=NOW)
    saved, revision, result = etk_refresh.evaluate(_issued(inputs, document), context, saved_sketches=())
    assert result.status == "revised" and revision.document["operations"][0]["fields"]["pullForce"] == "200"


def test_the_enrichment_with_reasons_and_joints_is_idempotent():
    config = _card(_op("НВИ 2,5-4", "НВ4 1,5", "НВ4 1,5", double=True), {**_op("НЕТ-1", "НВ4 1,5"), "opKey": "b"})
    once = enrich_terminal_norms(config, RECORDS, SIZES)
    assert enrich_terminal_norms(once, RECORDS, SIZES) == once
    # The gap goes with its cause.
    found = replace(RECORDS[0], article="НЕТ-1")
    assert "gaps" not in enrich_terminal_norms(once, (*RECORDS, found), SIZES)["ops"][1]["terminalNorm"]
