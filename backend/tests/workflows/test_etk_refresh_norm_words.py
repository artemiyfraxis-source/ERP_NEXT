"""The words of a crimp that had no number and still has none do not issue a revision (coordinator 26.12.2026): the rule for several wires in one contact changes what the card says of
such a crimp («для 2×1,5 мм²» instead of «для 1,5 мм²», a reason), and an issued card must not be rebuilt for it — nor lose the acceptance of its warning. A manual build shows the new
words. As narrow as that: a number that appears, goes or changes issues the revision."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from datetime import datetime
import json
from types import MappingProxyType

import pytest

from app.modules.references import technology
from app.modules.techcards import etk_derive
from app.modules.techcards.project_cards import ProjectTechcard, TechcardStatus
from app.workflows import etk_refresh
from app.workflows.techcard_build import Refs, with_technology
from tests.workflows.test_techcard_build_crimp_gaps import CARDS, _operation

T0, T1 = datetime(2026, 12, 26, 9), datetime(2026, 12, 27, 2)
# What the cell gives the crimp: nothing, nothing in other words, a number, another number — of one 20 AWG wire and of two of them in one contact.
CELLS = {
    1: {"нет": "24 AWG: 0,80; 17 AWG: 1,30", "нет, иначе": "24 AWG: 0,80; 17 AWG: 1,30 (лужёный)", "число": "20 AWG: 1,00", "другое число": "20 AWG: 1,05"},
    2: {"нет": "20 AWG: 1,00", "нет, иначе": "20 AWG: 1,00; 22+20 AWG: 1,10", "число": "20 AWG: 1,00; 17 AWG: 1,30", "другое число": "20 AWG: 1,00; 17 AWG: 1,35"},
}


def _refs(height: str, **row: str) -> Refs:
    fields = {"terArticle": "T-1", "terManufacturer": "JST", "terApplicator": "A7", "terStrip": "2,5", "awgFrom": "24", "awgTo": "16", "mm2From": "0,2", "mm2To": "1,5", "terCrimpHeight": height, **row}
    return Refs(snapshot=MappingProxyType({"schema_version": 14, "source_updated_at": None, "imported_at": "2026-12-26T09:00:00"}), terminal_rows=(MappingProxyType(fields),))


def _config(wires: int) -> dict:
    operation = _operation("prsTerm", *["UL1007 20 AWG"] * wires) | {"opKey": "prs:a"}
    operation["ep"] |= {"double": True, "perTerm": 2} if wires > 1 else {}
    return {"assemblyName": "Жгут", "assemblyIndex": "КБ1", "partQty": 10, "ops": [operation]}


def _document(config: dict, refs: Refs) -> dict:
    document, conflicts = etk_derive.derive(deepcopy(config), {}, lambda own: with_technology(own, refs=refs)[0], CARDS, operation_library_commit="lib", technology_source=dict(refs.snapshot))
    assert document is not None and conflicts == []
    return document


def _issued(config: dict, document: dict) -> ProjectTechcard:
    accepted = [{"key": text, "text": text, "reason": "норма по образцу", "by": "Технолог", "at": "26.12.2026", "origin": "server"} for text in document["warnings"]]
    card = ProjectTechcard.create(project="999К.9", item_index="КБ1", product_name="Жгут", source_calculation="", deadline=None, now=T0).rebuild(etk_derive.with_accepted(document, accepted), T0)
    return replace(card, status=TechcardStatus.ISSUED, revision=1, issued_at=T0, inputs=deepcopy(config))


def _refresh(card: ProjectTechcard, refs: Refs):
    return etk_refresh.evaluate(card, etk_refresh.Context(refs=refs, templates=CARDS, commit="lib", snapshot=dict(refs.snapshot), builder="b", reason=etk_refresh.REASON_BUILDER, now=T1))


def _numbers(document: dict) -> list[str]:
    return [end["crimpHeight"] for end in document["operations"][0]["fields"]["crimpEnds"] if end["crimpHeight"]]


def _norm_warnings(document: dict) -> list[str]:
    return [text for text in document["warnings"] if "нет нормы терминала" in text]


@pytest.mark.parametrize("wires", [1, 2])
@pytest.mark.parametrize(("was", "now", "silent"), [("нет", "нет, иначе", True), ("нет, иначе", "нет", True), ("нет", "число", False), ("число", "нет, иначе", False), ("число", "другое число", False)])
def test_only_the_words_of_a_missing_norm_are_silent(wires, was, now, silent):
    config, cells = _config(wires), CELLS[wires]
    old, new = (_document(config, _refs(cells[state])) for state in (was, now))
    assert (bool(_numbers(old)), bool(_numbers(new))) == ("число" in was, "число" in now) and old["operations"][0]["fields"] != new["operations"][0]["fields"]
    if silent:
        assert _norm_warnings(old) != _norm_warnings(new) and _norm_warnings(old) and _norm_warnings(new)
    card = _issued(config, old)
    saved, revision, result = _refresh(card, _refs(cells[now]))
    if silent:
        assert (result.status, revision) == ("unchanged", None) and result.changes == ()
        # the issued card keeps its text and the acceptances of its warnings
        kept = (saved or card).document
        assert kept == card.document and [item["text"] for item in etk_derive.accepted_warnings(kept)] == old["warnings"] and len(old["warnings"]) > 0
        assert (saved or card).revision == 1
        # and the next night is a no-op
        assert _refresh(saved or card, _refs(cells[now]))[0] is None
    else:
        assert result.status == "revised" and revision is not None and revision.revision == 2 and _numbers(revision.document) == _numbers(new)
        assert "высота обжима" in json.dumps(revision.diff, ensure_ascii=False)


def test_an_issued_card_of_a_wire_too_thick_for_the_contact_is_issued_anew_once(monkeypatch):
    """Owner 28.12.2026, the limit of the «+10 %»: on the release the number of such a card goes and the reason comes, in one revision; a card within the limit is not touched."""
    row = {"awgTo": "24", "mm2From": "", "mm2To": ""}
    for end, touched in (("24", True), ("22", False)):
        refs, config = _refs(f"28 AWG: 0,70; {end} AWG: 0,80", **row), _config(1)
        with monkeypatch.context() as main:
            main.setattr(technology, "SMALL_CONTACT_STEPS", 99)
            old = _document(config, refs)
        assert _numbers(old) == ["0,88"]
        card = _issued(config, old)
        saved, revision, result = _refresh(card, refs)
        assert (result.status, revision is not None) == (("revised", True) if touched else ("unchanged", False))
        if touched:
            reason = "провод толще последнего в таблице контакта (24 AWG) на 2 шага по AWG, допустимо не больше 1"
            assert _numbers(revision.document) == [] and _norm_warnings(revision.document) == [f"Операция 1 (PRS_TERMINAL_auto): нет нормы терминала T-1 для 20 AWG: {reason}"]
            assert _numbers(card.document) == ["0,88"] and saved.revision == 2  # the revision launched tasks are pinned to stays as it was issued
        assert _refresh(saved or card, refs)[2].status == "unchanged"  # the next night


@pytest.mark.parametrize("wires", [1, 2])
def test_a_warning_that_appears_or_goes_is_not_words(wires):
    """A row with nothing in it says nothing of the crimp: no number and no warning. A reason that comes to such a card, or leaves it, issues the revision as before."""
    config, cells = _config(wires), CELLS[wires]
    silent, told = _refs("", terPullForceMin=""), _refs(cells["нет"])
    for was, now in ((silent, told), (told, silent)):
        old = _document(config, was)
        assert _numbers(old) == _numbers(_document(config, now)) == [] and len(_norm_warnings(old)) == (was is told)
        assert _refresh(_issued(config, old), now)[2].status == "revised"


def test_a_card_built_before_the_rule_for_two_wires_is_left_alone():
    """The three issued cards of 26.12.2026: a double crimp was named by one wire, the contact is not found by its article, and the warnings were accepted."""
    config, refs = _config(2), _refs(CELLS[2]["число"], terArticle="ДРУГОЙ")
    new = _document(config, refs)
    old = json.loads(json.dumps(new, ensure_ascii=False).replace("2×20 AWG", "20 AWG"))
    assert _norm_warnings(old) == ["Операция 1 (PRS_TERMINAL_auto): нет нормы терминала T-1 для 20 AWG"] and _norm_warnings(new) == ["Операция 1 (PRS_TERMINAL_auto): нет нормы терминала T-1 для 2×20 AWG"]
    card = _issued(config, old)
    saved, revision, result = _refresh(card, refs)
    assert (result.status, revision) == ("unchanged", None) and (saved or card).document == card.document
    # a manual build has the new words, and there the acceptance of the old ones does not stand for them
    assert _norm_warnings(etk_derive.with_accepted(new, etk_derive.accepted_warnings(card.document))) == _norm_warnings(new)


@pytest.mark.parametrize("wires", [1, 2])
def test_a_draft_is_rebuilt_with_the_new_words(wires):
    """The silence is for issued cards alone (coordinator 26.12.2026): a draft is nobody's sheet yet, it is refreshed as before — without a revision."""
    config, now = _config(wires), _refs(CELLS[wires]["нет, иначе"])
    old, new = _document(config, _refs(CELLS[wires]["нет"])), _document(config, now)
    issued = _issued(config, old)
    assert _refresh(issued, now)[2].status == "unchanged"
    draft = replace(issued, status=TechcardStatus.DRAFT, revision=0, issued_at=None)
    saved, revision, result = _refresh(draft, now)
    assert (result.status, revision, saved.status, saved.revision) == ("refreshed", None, TechcardStatus.DRAFT, 0) and result.changes
    assert _norm_warnings(saved.document) == _norm_warnings(new) != _norm_warnings(old)
    assert _refresh(saved, now)[2].status == "unchanged"  # nothing new the next night


def test_what_else_changes_issues_the_revision_with_the_new_words_in_it():
    config, cells = _config(2), CELLS[2]
    card = _issued(config, _document(config, _refs(cells["нет"])))
    for more in ({"terApplicator": "A8"}, {"terStrip": "3,5"}):  # the applicator and the strip length of a contact without a norm are the card
        _saved, revision, result = _refresh(card, _refs(cells["нет, иначе"], **more))
        assert result.status == "revised" and revision is not None
        assert _norm_warnings(revision.document)[0].endswith("нужна запись «20+20 AWG» в справочнике терминала")
    worded = deepcopy(card.document)
    worded["operations"][0]["card"]["steps"][0]["text"] = "Прежний шаг"
    assert _refresh(replace(card, document=worded), _refs(cells["нет, иначе"]))[2].status == "revised"


def test_a_warning_of_another_kind_beside_the_new_words_is_judged_as_before(monkeypatch):
    """«Нет распиновки» alone is silent and stays so beside the words; any other new warning is not."""
    config, cells = _config(2), CELLS[2]
    card, derive = _issued(config, _document(config, _refs(cells["нет"]))), etk_derive.derive
    for text, status in (("Операция 1 (INS): нет распиновки — разъём: провода без номеров гнёзд (2 из 2)", "unchanged"), ("Операция 1 (PRS): нет карточки X", "revised")):
        def told(*args, _text=text, **kwargs):
            document, conflicts = derive(*args, **kwargs)
            return {**document, "warnings": [*document["warnings"], _text]}, conflicts
        monkeypatch.setattr(etk_derive, "derive", told)
        assert _refresh(card, _refs(cells["нет, иначе"]))[2].status == status


def test_only_the_lines_without_a_number_lose_their_words():
    line = {"ends": ["A"], "art": "T-1", "name": "Контакт", "wire": "UL1007", "section": "20 AWG", "applicator": "A7", "crimpHeight": "", "pullForce": "", "strip": "2,5", "gap": "причина"}
    told = {**line, "section": "22 AWG", "crimpHeight": "0,90"}
    document = {"operations": [{"fields": {"crimpEnds": [line, told, {**line, "section": "24 AWG", "gap": "другая"}, {**line, "pullForce": "44"}], "crimpBySection": "—", "strip": {"a": True}}}, "нет"],
                "warnings": ["Операция 1 (PRS): нет нормы терминала T-1 для 20 AWG: причина", "Операция 1 (PRS): нет нормы терминала T-1 для 24 AWG: другая",
                             "Операция 2 (CUT+2): нет нормы терминала T-1 для 22 AWG; Операция 2 (CUT+2): нет нормы терминала T 2 (N) для 22 AWG", "Операция 1 (PRS): норма терминала T-1 для 14 AWG расчётная",
                             "Одно и то же", "Одно и то же", "нет нормы терминала неизвестно где"], "route": {"x": 1}}
    kept = deepcopy(document)
    bare = {key: line[key] for key in ("ends", "art", "name", "applicator", "strip")}
    assert etk_derive.without_norm_words(document) == {
        "operations": [{"fields": {"crimpEnds": [bare, told, {**line, "pullForce": "44"}], "crimpBySection": "—", "strip": {"a": True}}}, "нет"],
        "warnings": ["Операция 1 (PRS): нет нормы терминала T-1", "Операция 2 (CUT+2): нет нормы терминала T-1", "Операция 2 (CUT+2): нет нормы терминала T 2 (N)",
                     "Операция 1 (PRS): норма терминала T-1 для 14 AWG расчётная", "Одно и то же", "Одно и то же", "нет нормы терминала неизвестно где"], "route": {"x": 1}}
    assert document == kept and etk_derive.without_norm_words(None) == {} and etk_derive.without_norm_words({"operations": [{"fields": None}]}) == {"operations": [{"fields": None}]}
