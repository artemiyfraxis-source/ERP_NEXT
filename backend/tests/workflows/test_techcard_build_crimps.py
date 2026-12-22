"""The terminal norm of a card is the norm of the crimp (22.12.2026): the wires that share a contact are judged by the sum of
their sections, an article is found whichever decimal sign it is written with, an empty norm says why — and a card with
none of this gets, byte for byte, the norm it had."""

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
from app.modules.references.technology import ARCHIVED_TWIN, TECH_SNAPSHOT_SCHEMA_VERSION, TerminalRecord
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


def test_an_archived_spelling_of_the_article_does_not_win_over_the_active_row(sessions):  # noqa: F811
    """«В архив» of a duplicate written «НВИ 2.5 4»: a card that says «НВИ 2,5-4» meets both rows and takes the active one."""
    factory = lambda: SqlAlchemyReferencesUnitOfWork(sessions)  # noqa: E731

    def add(article: str, order: str, pull: str) -> TechOperationRecord:
        record = TechOperationRecord.create(tab=TechOperationTab.LUG, display_text=article, search_text="", source_sheet="", sort_key=order,
                                            fields={**LUG, "terArticle": article, "terPullForceMin": pull}, edited_in_erp=True)
        with factory() as uow:
            uow.tech_operations.save(record)
            uow.commit()
        return record

    replace_snapshot(ReplaceSnapshotCommand(
        schema_version=TECH_SNAPSHOT_SCHEMA_VERSION, source_updated_at=None, actor=ACTOR, now=NOW, records=(TechRecordInput(
            tab=TechOperationTab.TERMINAL, display_text="SYM-001T-P0.6", search_text="", source_sheet="БД.ТЕР", sort_key="z", fields=SYM),)), factory())
    wrong = add("НВИ 2.5 4", "a", "16 AWG: 1")
    add("НВИ 2.5-4", "b", "16 AWG: 135")
    alone = add("НВИ 9,5-4", "c", "16 AWG: 9")
    before = load_refs(factory).terminal_rows
    assert len(before) == 4 and not any(ARCHIVED_TWIN in row for row in before)
    for record in (wrong, alone):
        set_record_archived(RecordArchiveCommand(record_id=record.id, reason="дубль", actor=ACTOR, now=NOW, archive=True), factory())
    after = load_refs(factory).terminal_rows
    records = tuple(TerminalRecord.from_fields(row) for row in after)
    assert _norm(_op("НВИ 2,5-4", "НВ4 1,5"), records)["pullForce"] == "135"
    assert _norm(_op("НВИ 2.5 4", "НВ4 1,5"), records)["pullForce"] == "1"  # its own spelling is its own record, as before
    assert _norm(_op("НВИ 9.5-4", "НВ4 1,5"), records)["pullForce"] == "9"  # an archived row nobody replaces is still found
    # Only the archived row that has an active namesake is marked: the others are the rows as they were (and so is the stamp).
    assert [ARCHIVED_TWIN in row for row in after] == [row["terArticle"] == "НВИ 2.5 4" for row in after]
    assert [{key: value for key, value in row.items() if key != ARCHIVED_TWIN} for row in after] == [dict(row) for row in before]


# ── Which wires meet in a contact ──

def test_two_wires_in_one_lug_are_one_crimp_of_their_sum():
    norm = _norm(_op("НВИ 2,5-4", "НВ4 1,5 красный", "НВ4 1,5 черный", double=True, perTerm=2))
    assert norm["bySection"] == [
        {"section": "3 мм² (два провода)", "crimpHeight": "", "pullForce": "", "applicator": "", "rangeOnly": False, "found": False,
         "wires": ["НВ4 1,5 красный", "НВ4 1,5 черный"], "strip": ""}]
    assert (norm["crimpHeight"], norm["pullForce"], norm["applicator"]) == ("", "", "M32")
    assert norm["gaps"] == [{"section": "3 мм² (два провода)", "reason": "out_of_range", "wires": ["НВ4 1,5 красный", "НВ4 1,5 черный"]}]
    fits = _norm(_op("НВИ 6,0-4", "НВ4 1,5 красный", "НВ4 1,5 черный", double=True))  # perTerm not said: two
    assert (fits["pullForce"], fits["bySection"][0]["found"], "gaps" in fits) == ("275", True, False)


@pytest.mark.parametrize(("wires", "endpoint", "expected"), [
    # one row of four conductors — two contacts of two; an odd wire is crimped alone
    ([("НВ4 0,75", 4)], {}, {"1,5 мм² (16 AWG, два провода)": ["НВ4 0,75"]}),
    ([("ПВВС 2x0,75 мм²", 1, 2)], {}, {"1,5 мм² (16 AWG, два провода)": ["ПВВС 2x0,75 мм²"]}),
    ([("НВ4 0,75", 3)], {}, {"1,5 мм² (16 AWG, два провода)": ["НВ4 0,75"], "0,75 мм² (18 AWG)": ["НВ4 0,75"]}),
    (["НВ4 0,5", "НВ4 1,5", "НВ4 0,75"], {}, {"2 мм² (14 AWG, два провода)": ["НВ4 0,5", "НВ4 1,5"], "0,75 мм² (18 AWG)": ["НВ4 0,75"]}),
    # three wires in a contact; the rows meet as the card lists them, twice each
    (["НВ4 0,5", "НВ4 0,75", "НВ4 1,5"], {"perTerm": 3}, {"2,75 мм² (12 AWG, три провода)": ["НВ4 0,5", "НВ4 0,75", "НВ4 1,5"]}),
    ([("НВ4 0,5", 2), ("НВ4 1,5", 2)], {}, {"2 мм² (14 AWG, два провода)": ["НВ4 0,5", "НВ4 1,5"]}),
])
def test_without_contacts_the_wires_meet_row_by_row(wires, endpoint, expected):
    norm = _norm(_op("НВИ 6,0-4", *wires, double=True, **endpoint))
    assert _rows(norm) == expected and all(row["found"] for row in norm["bySection"])


def test_the_rows_meet_as_the_card_itself_lists_them():
    config = {"partQty": 1, "ops": [_op("НВИ 6,0-4", "НВ4 0,5 синий", "НВ4 1,5 синий", "НВ4 0,75 белый", "НВ4 0,75 чёрный", double=True)]}
    [operation] = build_etk(enrich_terminal_norms(config, RECORDS, SIZES), CARDS)["operations"]
    assert [row["name"].split(", обжаты")[0] for row in operation["result"]] == ["НВ4 0,5 синий + НВ4 1,5 синий", "НВ4 0,75 белый + НВ4 0,75 чёрный"]
    assert _rows({"bySection": operation["fields"]["crimpBySection"]}) == {
        "2 мм² (14 AWG, два провода)": ["НВ4 0,5 синий", "НВ4 1,5 синий"], "1,5 мм² (16 AWG, два провода)": ["НВ4 0,75 белый", "НВ4 0,75 чёрный"]}


def test_the_contacts_say_which_wires_meet_when_they_do():
    wires = ("НВ4 1,5 синий", "НВ4 0,5 синий", "НВ4 1,5 белый", "НВ4 0,5 белый")
    said = _norm(_op("НВИ 6,0-4", *wires, pins=["1", "2", "1", "2"], double=True))
    assert _rows(said) == {"3 мм² (12 AWG, два провода)": [wires[0], wires[2]], "1 мм² (18 AWG, два провода)": [wires[1], wires[3]]}
    # A contact each says nothing about a double crimp: the rows do, as the card lists them.
    unsaid = _norm(_op("НВИ 6,0-4", *wires, pins=["1", "2", "3", "4"], double=True))
    assert _rows(unsaid) == {"2 мм² (14 AWG, два провода)": list(wires)}


def test_a_doubled_contact_among_single_ones():
    """`doublePins`: two wires in contact 3, one in each of the others. The single wires keep their norm, the joint has its
    own row — here outside the contact's range — and the operation's text says whose the values are."""
    wires = (("НВ4 0,2 красный", 2), "НВ4 0,2 чёрный")
    norm = _norm(_op("SYM-001T-P0.6", *wires, pins=["1, 3", "3"], doublePins=[3]))
    assert _rows(norm) == {"24 AWG": ["НВ4 0,2 красный"], "0,4 мм² (два провода)": ["НВ4 0,2 красный", "НВ4 0,2 чёрный"]}
    assert [(row["found"], row["crimpHeight"], row["strip"]) for row in norm["bySection"]] == [(True, "0,85 - 0,95", "2,5"), (False, "", "")]
    assert (norm["crimpHeight"], norm["pullForce"]) == ("24 AWG: 0,85 - 0,95", "24 AWG: 19,6")
    assert [gap["reason"] for gap in norm["gaps"]] == ["out_of_range"]
    # Thinner wires fit together: two norms, no gap.
    thin = _norm(_op("SYM-001T-P0.6", ("UL1007 26AWG красный", 3), "UL1007 26AWG чёрный", pins=["1-3", "3"], doublePins=[3]))
    assert [(row["section"], row["crimpHeight"]) for row in thin["bySection"]] == [
        ("26 AWG", "0,80 - 0,90"), ("0,26 мм² (22 AWG, два провода)", "0,90 - 1,00")]
    assert "gaps" not in thin
    # The card does not say which wires share the contact: their joint is unknown, not one wire's norm.
    unsaid = _norm(_op("SYM-001T-P0.6", *wires, doublePins=[3]))
    assert _rows(unsaid) == {"24 AWG": ["НВ4 0,2 красный", "НВ4 0,2 чёрный"]}
    assert unsaid["gaps"] == [{"section": "", "reason": "no_section", "wires": ["НВ4 0,2 красный", "НВ4 0,2 чёрный"]}]
    assert unsaid["crimpHeight"] == "24 AWG: 0,85 - 0,95"


def test_equal_ends_in_one_operation_are_crimped_each_by_its_own_table():
    """«× 2» (`groupEnds`): `wires` hold both ends together, so only the table says that contact 1 of each end has two."""
    operation = {**_op("НВИ 6,0-4", ("НВ4 0,75 синий", 2), ("НВ4 1,5 белый", 4), doublePins=[1]), "epIds": ["e1", "e2"], "units": 2,
                 "groupEnds": [{"epId": end, "label": label, "wire": wire, "pin": pin} for end, label in (("e1", "X1"), ("e2", "X2"))
                               for wire, pin in (("НВ4 0,75 синий", "1"), ("НВ4 1,5 белый", "1"), ("НВ4 1,5 белый", "2"))]}
    assert _rows(_norm(operation)) == {"2,25 мм² (14 AWG, два провода)": ["НВ4 0,75 синий", "НВ4 1,5 белый"], "1,5 мм² (16 AWG)": ["НВ4 1,5 белый"]}
    foreign = {**operation, "groupEnds": [*operation["groupEnds"], {"epId": "e3", "label": "X3", "wire": "НВ4 9", "pin": "1"},
                                          {"epId": "e3", "label": "X3", "wire": "НВ4 1,5 белый", "pin": "1"}]}
    assert _norm(foreign)["gaps"] == [{"section": "", "reason": "no_section", "wires": ["НВ4 1,5 белый"]}]


def test_a_folded_core_is_judged_as_before_and_two_of_them_as_a_joint():
    folded = _norm(_op("SYM-001T-P0.6", "МГТФ 0,12 мм²", fold=True))
    assert folded == {
        "applicator": "S11/M11/A7", "crimpHeight": "0,85 - 0,95", "pullForce": "19,6",
        "bySection": [{"section": "0,24 мм² (24 AWG)", "crimpHeight": "0,85 - 0,95", "pullForce": "19,6", "applicator": "S11/M11/A7",
                       "rangeOnly": False, "found": True, "wires": ["МГТФ 0,12 мм²"], "strip": "2,5"}]}
    assert list(_rows(_norm(_op("НВИ 6,0-4", "НВ4 0,5", "НВ4 0,5", fold=True, double=True)))) == ["2 мм² (14 AWG, два провода)"]


def test_both_sides_of_a_cut_are_judged_each_by_its_own_contact():
    operation = {**_op("НВИ 2,5-4", "НВ4 1,5"), "type": "cutWireCrimp", "epB": {"termArt": "НВИ 6,0-4"}}
    enriched = enrich_terminal_norms({"ops": [operation]}, RECORDS, SIZES)["ops"][0]
    assert (enriched["terminalNorm"]["applicator"], enriched["terminalNormB"]["applicator"]) == ("M32", "M33")


# ── Why there is no norm ──

def test_an_empty_norm_says_why_beside_the_rows():
    norm = _norm(_op("SYM-001T-P0.6", "UL1007 30AWG", "UL1007 26AWG", "Сервопривод покупной"))
    assert norm["gaps"] == [{"section": "30 AWG", "reason": "out_of_range", "wires": ["UL1007 30AWG"]},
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
    # In a joint the cable to blame is named, not the wire beside it.
    joint = _norm(_op("НВИ 2,5-4", "НВ4 0,75", name, double=True))
    assert (joint["bySection"], joint["gaps"]) == ([], [proposal])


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


def _before_the_reasons(inputs: dict) -> dict:
    """The document the release before this one stored: the same norms, no `gaps`."""
    def enrich(config):
        enriched = with_technology(config, refs=_refs())[0]
        for operation in enriched["ops"]:
            operation["terminalNorm"].pop("gaps", None)
        return enriched
    document, conflicts = etk_derive.derive(inputs, {}, enrich, CARDS)
    assert document is not None and conflicts == []
    return document


@pytest.mark.parametrize("keyed", [True, False])
def test_the_reason_alone_neither_revises_an_issued_card_nor_sends_it_to_the_technologist(keyed):
    """A wire outside the contact's range (a gap before and after). A card older than `opKey` knows its operation by the whole
    recipe, the norm included: one more key there would be «нужна проверка технолога»."""
    operation = _op("SYM-001T-P0.6", ("UL1007 30AWG", 10))
    if not keyed:
        operation.pop("opKey")
    inputs = _card(operation)
    fresh = enrich_terminal_norms(deepcopy(inputs), RECORDS, SIZES)["ops"][0]["terminalNorm"]
    assert ("gaps" in fresh) is keyed
    refs = _refs()
    context = etk_refresh.Context(refs=refs, templates=CARDS, commit="", snapshot=dict(refs.snapshot), builder="b",
                                  reason=etk_refresh.REASON_BUILDER, now=NOW)
    stored = _issued(inputs, _before_the_reasons(inputs))
    saved, revision, result = etk_refresh.evaluate(stored, context, saved_sketches=())
    assert (result.status, revision, result.conflicts) == ("unchanged", None, ())
    assert saved.document == stored.document and saved.review_note is None


def test_an_issued_double_crimp_is_revised_to_the_norm_of_the_joint():
    inputs = _card(_op("НВИ 6,0-4", "НВ4 1,5 красный", "НВ4 1,5 черный", double=True))
    single = deepcopy(inputs)
    single["ops"][0]["ep"]["double"] = False  # what the release before judged: a wire of the two
    document = _before_the_reasons(single)
    document["build_config"]["ops"][0]["ep"]["double"] = True
    assert document["operations"][0]["fields"]["pullForce"] == "135"
    refs = _refs()
    context = etk_refresh.Context(refs=refs, templates=CARDS, commit="", snapshot=dict(refs.snapshot), builder="b",
                                  reason=etk_refresh.REASON_BUILDER, now=NOW)
    saved, revision, result = etk_refresh.evaluate(_issued(inputs, document), context, saved_sketches=())
    assert result.status == "revised" and revision.document["operations"][0]["fields"]["pullForce"] == "275"


def test_the_enrichment_with_reasons_and_joints_is_idempotent():
    config = _card(_op("НВИ 2,5-4", "НВ4 1,5", "НВ4 1,5", double=True), {**_op("НЕТ-1", "НВ4 1,5"), "opKey": "b"})
    once = enrich_terminal_norms(config, RECORDS, SIZES)
    assert enrich_terminal_norms(once, RECORDS, SIZES) == once
    # The gap goes with its cause.
    found = replace(RECORDS[0], article="НЕТ-1")
    assert "gaps" not in enrich_terminal_norms(once, (*RECORDS, found), SIZES)["ops"][1]["terminalNorm"]
