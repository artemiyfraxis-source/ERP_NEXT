"""708К. КБ11–14 (пакет ЭТК 04.12): метки с трубки без печати → этикетки на ленте под прозрачной ТУТ. План/ожидание/откат,
одна ревизия на карту, повторный прогон пуст, вне КБ11–14 708К. ничего не трогается."""

from copy import deepcopy
import json

import pytest
from sqlalchemy import select

# Base 0db84cba9: app.shared.persistence registers the VNA sessions table but not the checks it references — alone this
# module's in-memory schema would fail; reported to main (not this task's file).
import app.modules.production.vna_check_infrastructure  # noqa: F401
from app.modules.techcards.infrastructure import ProjectTechcardRow, TechcardRevisionRow
from tests.workflows.test_connector_inputs import (  # noqa: F401 - `prod` is a fixture
    DATA, FIXTURES, FRESH, NOW, _json, _module, _refs, _row, _snapshot, _store, _templates, _uow, prod,
)

SCRIPT = _module("etk-708k-kb11-labels-1204", "apply_kb11_labels")
KB11 = _json(FIXTURES / "fakra708Kb11Marks.json")
# T2 op shapes (generator order for tape marks on an ordinary coax card).
AFTER = ["coaxCutStrip", "coaxPrintLabel", "coaxProtectCut", "coaxPinCrimpA", "coaxPinB", "coaxProtectIns",
         "coaxInsSleeve", "coaxHousingA", "coaxHousingB", "coaxShield", "coaxInsLabel", "coaxHeat", "coaxVswr"]


def _saved():
    """КБ11 as production holds it: the config with the generator form snapshot."""
    config = deepcopy(KB11["config"])
    config["gen_state"] = {"v": 1, "S": {"coax": deepcopy(KB11["state"]["coax"]),
                                         "selectedTemplates": deepcopy(KB11["state"]["selectedTemplates"]),
                                         "times": {"coaxCutTut": {"tmpl": "cut-tut-short-резка", "tPrep": "300"}},
                                         "opOrder": []}}
    return config


def _production(sessions):
    cards = {kb: _store(sessions, kb, _saved()) for kb in SCRIPT.TARGETS}
    cards["КБ1"] = _store(sessions, "КБ1", FRESH["КБ1"])  # already on tape
    cards["КБ15"] = _store(sessions, "КБ15", _saved())  # same broken shape, outside the scope
    cards["other"] = _store(sessions, "КБ11", _saved(), project="709К.")
    return cards


def _run(sessions, *, expect=None, commit=True, reissue=True):
    refs = _refs(sessions)
    with _uow(sessions) as uow:
        uow.serialise()
        out = SCRIPT.apply_labels(uow, who=SCRIPT.actor(), now=NOW, refs=refs, expect=expect, reissue=reissue)
        if commit:
            uow.commit()
        return json.loads(json.dumps(out))


def _codes(document):
    return [str(op.get("code") or "") for op in document["operations"]]


def test_transform_is_the_generator_tape_output(prod):
    templates = _templates(prod)
    ids, code_of = SCRIPT.template_ids(templates), SCRIPT.code_resolver(templates)
    saved = _store(prod, "КБ11", _saved()).inputs
    new, changes, why = SCRIPT.to_labels(saved, ids, code_of)
    assert not why and len(changes) == 3
    assert [op["opKey"] for op in new["ops"]] == AFTER
    ops = {op["opKey"]: op for op in new["ops"]}
    for key, code, phase in (("coaxPrintLabel", "PRINT_MARK_LABEL", "print"), ("coaxInsLabel", "INS_MARK_LABEL", "install")):
        assert ops[key]["templateId"] == ids[code] and code_of(ops[key]) == code
        assert ops[key]["marks"] == saved["coax"]["marks"] and ops[key]["markMaterial"] == "tape"
        assert ops[key]["markPhase"] == phase and ops[key]["units"] == 2 and "label" not in ops[key]
    old = {op["opKey"]: op for op in saved["ops"]}
    for before, after in (("coaxCutTut", "coaxProtectCut"), ("coaxInsTut", "coaxProtectIns"), ("coaxHeat", "coaxHeat")):
        assert ops[after]["protective"] is True
        assert ops[after]["shrinkMaterials"] == [{"art": "ТУТ 4/2мм, прозрачная", "name": saved["coax"]["tutName"]}]
        assert {k: v for k, v in ops[after].items() if k not in {"opKey", "protective", "shrinkMaterials"}} ==             {k: v for k, v in old[before].items() if k != "opKey"}  # same card, times and tooling
    assert new["coax"]["markMaterial"] == "tape" and new["coax"]["markProtect"] is True
    assert "tutLength" not in new["coax"] and new["coax"]["tutLengths"] == {"A": 35, "B": 35, "middle": 55}
    assert "coverPrintedMm" not in new["coax"] and "labelProfile" not in new["coax"]
    state = new["gen_state"]["S"]
    assert state["coax"]["markMaterial"] == "tape" and state["coax"]["marks"] == saved["coax"]["marks"]
    assert state["selectedTemplates"]["coaxProtectCut"] == old["coaxCutTut"]["templateId"]
    assert state["selectedTemplates"]["coaxPrintLabel"] == ids["PRINT_MARK_LABEL"] and "coaxCutTut" not in state["selectedTemplates"]
    assert set(state["times"]) == {"coaxProtectCut"}
    # T2 generator check «Метки заданы, но не печатаются»: some operation carries the marks.
    assert any(op.get("marks") for op in new["ops"])
    assert {k: v for k, v in new.items() if k not in {"ops", "coax", "gen_state"}} == \
        {k: v for k, v in saved.items() if k not in {"ops", "coax", "gen_state"}}
    assert SCRIPT.to_labels(new, ids, code_of) == (new, [], "уже этикетки на ленте")


def test_dry_run_writes_nothing_and_plans_the_four_cards(prod, capsys):
    cards = _production(prod)
    document = _row(prod, cards["КБ11"]).document
    assert SCRIPT.document_problems(document) and not {"PRINT_MARK_LABEL", "INS_MARK_LABEL"} & set(_codes(document))
    before = _snapshot(prod)
    report, plan, _ = _run(prod, commit=False)
    assert _snapshot(prod) == before
    assert [item["item_index"] for item in plan["cards"]] == list(SCRIPT.TARGETS)
    for item in plan["cards"]:
        assert item["ops_after"] == AFTER and "coaxCutTut" in item["ops_before"] and "coaxPrintLabel" not in item["ops_before"]
    assert len(report["revised"]) == 4 and all("revised" in line for line in report["revised"])
    assert not report["refused"] and capsys.readouterr().out.count("изменения ЭТК:") == 4


def test_apply_issues_one_labelled_revision_per_card_and_nothing_else(prod):
    cards = _production(prod)
    _, plan, _ = _run(prod, commit=False)
    report, _, rollback = _run(prod, expect=plan)
    assert len(report["revised"]) == 4 and len(rollback["cards"]) == 4
    for kb in SCRIPT.TARGETS:
        row = _row(prod, cards[kb])
        assert row.revision == 2 and row.inputs["coax"]["markMaterial"] == "tape"
        assert SCRIPT.document_problems(row.document) == []
        assert {"PRINT_MARK_LABEL", "INS_MARK_LABEL"} <= set(_codes(row.document))
        with prod() as session:
            reasons = session.scalars(select(TechcardRevisionRow.reason).where(
                TechcardRevisionRow.project_card_id == cards[kb].id, TechcardRevisionRow.revision == 2)).all()
        assert reasons == [f"{SCRIPT.REASON} (18.11.2026)"]
    for key in ("КБ1", "КБ15", "other"):
        row = _row(prod, cards[key])
        assert row.revision == 1 and row.inputs == cards[key].inputs
    again, plan_again, _ = _run(prod, commit=False)
    assert plan_again["cards"] == [] and not again["changed"] and len(again["kept"]) == 4


def test_a_changed_card_refuses_the_plan(prod):
    cards = _production(prod)
    _, plan, _ = _run(prod, commit=False)
    with prod() as session:  # a technologist saves КБ12 after the review
        row = session.get(ProjectTechcardRow, cards["КБ12"].id)
        row.inputs, row.version = {**row.inputs, "partQty": 16}, row.version + 1
        session.commit()
    before = _snapshot(prod)
    with pytest.raises(ValueError, match="изменилась после пробного прогона"):
        _run(prod, expect=plan)
    with pytest.raises(ValueError, match="Состав карт изменился"):
        _run(prod, expect={**plan, "cards": plan["cards"][1:]})
    assert _snapshot(prod) == before


def test_rollback_restores_the_exact_inputs_once(prod):
    cards = _production(prod)
    _, plan, _ = _run(prod, commit=False)
    _, _, rollback = _run(prod, expect=plan)
    refs = _refs(prod)
    with _uow(prod) as uow:
        uow.serialise()
        report = SCRIPT.rollback_labels(rollback, uow, who=SCRIPT.actor(), now=NOW, refs=refs, reissue=True)
        uow.commit()
    assert len(report["changed"]) == 4 and len(report["revised"]) == 4
    for kb in SCRIPT.TARGETS:
        row = _row(prod, cards[kb])
        assert row.inputs == cards[kb].inputs and row.revision == 3
    before = _snapshot(prod)
    with pytest.raises(ValueError, match="откат не выполнен"):
        with _uow(prod) as uow:
            SCRIPT.rollback_labels(rollback, uow, who=SCRIPT.actor(), now=NOW, refs=refs, reissue=True)
    assert _snapshot(prod) == before
    assert (DATA / "etk-708k-kb11-labels-1204/apply_kb11_labels.py").read_bytes().count(b"\r\n") == 0


def test_other_shapes_are_refused_not_rewritten(prod):
    templates = _templates(prod)
    ids, code_of = SCRIPT.template_ids(templates), SCRIPT.code_resolver(templates)
    saved = _store(prod, "КБ11", _saved()).inputs

    def variant(change):
        config = deepcopy(saved)
        change(config)
        return SCRIPT.to_labels(config, ids, code_of)[2]

    assert variant(lambda c: c["coax"].update(serialMark=True)).startswith("заводской номер")
    assert variant(lambda c: c["coax"].update(marks=[])) == "нет меток"
    assert variant(lambda c: c["coax"].update(markProtect=False)).startswith("прозрачная ТУТ")
    assert variant(lambda c: c["coax"].update(tutArt="ТУТ 4/2мм, черная", tutName="")).endswith("не прозрачная")
    assert variant(lambda c: c["ops"].pop(1)).startswith("своя операция «coaxCutTut»")
    assert SCRIPT.to_labels({"mode": "harness", "ops": []}, ids, code_of)[2] == "не коакс-сборка"
    missing = {k: v for k, v in ids.items() if k != "INS_MARK_LABEL"}
    assert SCRIPT.to_labels(saved, missing, code_of)[2] == "в библиотеке нет карт INS_MARK_LABEL"
