"""etk_derive: a card rebuilt from its inputs and overrides, the diff and the hashes (owner 19.10.2026)."""

from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import time
from typing import Any

import pytest

from app.modules.techcards.etk_builder import build_etk
from app.modules.techcards.etk_derive import (
    MISSING_OPERATION, NO_INPUTS, NO_INPUTS_MESSAGE, builder_hash, derive, derived_hash, document_diff, route_override,
)
from app.modules.techcards.etk_live import stamp_templates
from app.modules.techcards.operation_cards import parse_operation_library
from app.modules.techcards.project_cards import operation_key
from app.workflows.techcard_build import with_technology

BACKEND = Path(__file__).resolve().parents[2]
LIBRARY = json.loads((BACKEND / "data" / "techcard-library.json").read_text(encoding="utf-8"))
ERP_LIBRARY = json.loads((BACKEND / "data" / "techcard-library-erp.json").read_text(encoding="utf-8"))
CARDS = parse_operation_library(LIBRARY["templates"] + ERP_LIBRARY["templates"])
CONFIG_713 = json.loads((Path(__file__).with_name("generator_713k4_config.json")).read_text(encoding="utf-8"))
COAX_FIXTURE = BACKEND.parent / "frontend" / "src" / "fixtures" / "coaxSmaRg316Rev1.json"
CONFIG_COAX = json.loads(COAX_FIXTURE.read_text(encoding="utf-8"))["document"]["build_config"]


def enrich(config: Any) -> Any:
    return with_technology(config, None)[0]


def current_path(config: dict[str, Any]) -> dict[str, Any]:
    return stamp_templates(build_etk(enrich(config), CARDS), CARDS)


def run(config: dict[str, Any], overrides: Any = None):
    return derive(config, overrides, enrich, CARDS)


CASES = [pytest.param(CONFIG_713, id="713К.4"), pytest.param(CONFIG_COAX, id="228К.20-коакс")]


@pytest.mark.parametrize("config", CASES)
def test_derive_equals_the_current_build_path_and_is_repeatable(config):
    started = time.perf_counter()
    document, conflicts = run(config)
    elapsed = time.perf_counter() - started
    print(f"\nderive: {len(document['operations'])} операций за {elapsed * 1000:.0f} мс")
    assert conflicts == []
    assert document == current_path(config)
    assert run(config)[0] == document


def test_inputs_are_not_changed_by_derive():
    before = deepcopy(CONFIG_713)
    run(CONFIG_713)
    assert CONFIG_713 == before


@pytest.mark.parametrize("inputs", [None, {}])
def test_no_inputs_is_a_clear_result_not_an_error(inputs):
    document, conflicts = derive(inputs, {"operations": {}}, enrich, CARDS)
    assert document is None
    assert conflicts == [{"kind": NO_INPUTS, "operation_key": "", "message": NO_INPUTS_MESSAGE}]


def test_a_config_the_builder_rejects_is_a_conflict():
    document, conflicts = derive({"mode": "wire", "ops": "x"}, None, enrich, CARDS)
    assert document is None and conflicts[0]["kind"] == "build_failed"


def test_an_operation_edit_is_applied_and_survives_by_key():
    base, _ = run(CONFIG_713)
    target = base["operations"][1]
    key = operation_key(target)
    edited = deepcopy(target)
    edited["result"] = [{**edited["result"][0], "name": "Правка технолога"}]
    overrides = {"operations": {key: {"base_template_version": base["source"]["templates"][target["template_id"]],
                                      "operation": edited}}}
    document, conflicts = run(CONFIG_713, overrides)
    assert conflicts == []
    assert document["operations"][1]["result"][0]["name"] == "Правка технолога"
    assert document["operations"][0] == base["operations"][0]


def test_an_edit_on_a_changed_template_is_kept_and_reported():
    base, _ = run(CONFIG_713)
    target = base["operations"][0]
    overrides = {"operations": {operation_key(target): {"base_template_version": "старая", "operation": target}}}
    document, conflicts = run(CONFIG_713, overrides)
    assert document["operations"][0] == target
    assert [item["kind"] for item in conflicts] == ["template_changed"]


def test_an_edit_of_a_missing_operation_is_a_conflict_never_dropped():
    overrides = {"operations": {"НЕТ_ТАКОЙ::x::A": {"base_template_version": "", "operation": {"code": "НЕТ_ТАКОЙ"}}}}
    document, conflicts = run(CONFIG_713, overrides)
    assert document == run(CONFIG_713)[0]
    assert conflicts == [{"kind": MISSING_OPERATION, "operation_key": "НЕТ_ТАКОЙ::x::A",
                          "message": conflicts[0]["message"]}]


def _hand_route(document: dict[str, Any]) -> dict[str, Any]:
    keys = [operation_key(op) for op in document["operations"]]
    return {"source": "manual", "blocks": [
        {"key": "b1", "name": "Заготовки", "final": False, "ops": keys[:-1]},
        {"key": "b2", "name": "Готовое изделие", "final": True, "ops": keys[-1:]},
    ], "edges": [{"from": "b1", "to": "b2", "per_unit": 1}]}


def test_a_hand_cut_route_is_applied_by_operation_keys():
    base, _ = run(CONFIG_713)
    override = _hand_route(base)
    document, conflicts = run(CONFIG_713, {"route": override})
    assert conflicts == []
    assert document["route"]["source"] == "manual"
    assert [block["ops"] for block in document["route"]["blocks"]] == [
        list(range(1, len(base["operations"]))), [len(base["operations"])]]
    assert route_override(document)["blocks"][0]["ops"] == override["blocks"][0]["ops"]


def test_a_route_naming_a_missing_operation_is_a_conflict_and_the_built_route_stays():
    base, _ = run(CONFIG_713)
    override = _hand_route(base)
    override["blocks"][0]["ops"].append("НЕТ::x::A")
    document, conflicts = run(CONFIG_713, {"route": override})
    assert document["route"] == base["route"]
    assert [(item["kind"], item["operation_key"]) for item in conflicts] == [(MISSING_OPERATION, "НЕТ::x::A")]


def test_diff_lists_a_changed_result_text():
    old, _ = run(CONFIG_713)
    new = deepcopy(old)
    new["operations"][0]["result"][0]["name"] = "Другой результат"
    new["source"]["templates"] = {"x": "volatile"}
    changes = document_diff(old, new)
    assert [item["field"] for item in changes] == ["Результат"]
    assert changes[0]["new"].startswith("Другой результат")
    assert changes[0]["operation_key"] == operation_key(old["operations"][0])
    assert document_diff(old, deepcopy(old)) == []


@pytest.mark.parametrize(("old_number", "new_number", "changed"), [
    ("ОБ.106", "M10", True),
    (None, "M10", False),
    ("M10", "M10", False),
    ("", "M10", False),
    ("ОБ.106", "", False),
    ("ОБ.106", None, False),
])
def test_diff_tool_inventory_requires_two_nonempty_numbers(old_number, new_number, changed):
    tool = {"section": "Оборудование", "name": "Аппликатор", "parameters": ""}
    old_tool, new_tool = dict(tool), dict(tool)
    if old_number is not None:
        old_tool["inventory_number"] = old_number
    if new_number is not None:
        new_tool["inventory_number"] = new_number
    old = {"operations": [{"code": "PRESS", "card": {"tooling": [old_tool]}}]}
    new = {"operations": [{"code": "PRESS", "card": {"tooling": [new_tool]}}]}

    changes = document_diff(old, new)

    assert bool(changes) == changed
    if changed:
        assert [(item["field"], item["old"], item["new"]) for item in changes] == [
            ("Инв. номер", old_number, new_number)]
    assert old["operations"][0]["card"]["tooling"] == [old_tool]


def test_diff_tool_inventory_does_not_pair_different_tools_or_skip_empty_slots():
    first = {"section": "Оборудование", "name": "Аппликатор"}
    second = {**first, "inventory_number": "M10"}
    added = {"section": "Инструмент", "name": "Матрица", "inventory_number": "ОБ.200"}
    old = {"operations": [{"code": "PRESS", "card": {"tooling": [first, second]}}]}
    new = {"operations": [{"code": "PRESS", "card": {"tooling": [
        added, {**first, "inventory_number": "M11"}, dict(second)]}}]}

    assert [item["field"] for item in document_diff(old, new)] == ["Инструмент"]
    new["operations"][0]["card"]["tooling"][-1]["inventory_number"] = "M12"
    assert [(item["old"], item["new"]) for item in document_diff(old, new)
            if item["field"] == "Инв. номер"] == [("M10", "M12")]


def _housing_depths(depth: str) -> dict[str, Any]:
    config = deepcopy(CONFIG_COAX)
    config["coax"]["sideB"]["contactDepth"] = depth
    return config


def test_diff_lists_a_changed_contact_depth_and_the_control_step():
    old, _ = run(_housing_depths("0,38…1,14"))
    new, _ = run(_housing_depths("1,88…2,41"))
    changes = document_diff(old, new)
    fields = {item["field"] for item in changes}
    assert "Заглубление контакта" in fields and "Ход операции" in fields
    depths = [item for item in changes if item["field"] == "Заглубление контакта"]
    assert {(item["old"], item["new"]) for item in depths} == {("0,38…1,14", "1,88…2,41")}
    assert any(item["operation_key"].startswith("INS_housing_COAX") for item in depths)


def test_diff_names_added_and_removed_operations_and_route_changes():
    old, _ = run(CONFIG_713)
    new = deepcopy(old)
    removed = new["operations"].pop()
    changes = document_diff(old, new)
    assert {"operation_key": operation_key(removed), "label": changes[0]["label"], "field": "Операция",
            "old": "есть", "new": ""} in changes


def test_hashes_are_stable_and_follow_every_part():
    assert builder_hash() == builder_hash() and len(builder_hash()) == 16
    args = (CONFIG_713, {}, {"v": 1}, {"t": "1"}, builder_hash())
    assert derived_hash(*args) == derived_hash(*deepcopy(args))
    assert derived_hash(CONFIG_713, {"a": 1}, {"v": 1}, {"t": "1"}, builder_hash()) != derived_hash(*args)
    assert derived_hash(CONFIG_713, {}, {"v": 2}, {"t": "1"}, builder_hash()) != derived_hash(*args)
    assert derived_hash(CONFIG_713, {}, {"v": 1}, {"t": "2"}, builder_hash()) != derived_hash(*args)
    assert derived_hash(CONFIG_713, {}, {"v": 1}, {"t": "1"}, "другой") != derived_hash(*args)
    changed = deepcopy(CONFIG_713)
    changed["partQty"] = 1
    assert derived_hash(changed, {}, {"v": 1}, {"t": "1"}, builder_hash()) != derived_hash(*args)


# ── The journal reads in Russian (walkthrough 21.12.2026, TC-07): what is compared did not change, how it reads did ──

from app.modules.techcards.etk_derive import (  # noqa: E402
    FORM_STATE_KEY, NORM_UPDATES_KEY, comparable_document, issued_document_changes, seconds_text,
)


def _coax_pair():
    document, conflicts = run(CONFIG_COAX)
    assert conflicts == []
    return document, deepcopy(document)


def _shown(change: dict[str, str]) -> str:
    return " ".join(change[name] for name in ("label", "field", "old", "new"))


def test_an_operation_is_named_by_number_and_title_never_by_code():
    old, new = _coax_pair()
    new["operations"][0]["fields"]["lengthKd"] = "290мм"

    changes = document_diff(old, new)

    assert changes == [{"operation_key": operation_key(old["operations"][0]), "label": "Операция 1 «Резка с разделкой»",
                        "field": "Параметры операции: длина по КД", "old": "285мм", "new": "290мм"}]
    assert "CUT_COAX" not in _shown(changes[0])


def test_parameters_by_russian_names_values_without_keys():
    old, new = _coax_pair()
    new["operations"][0]["fields"]["machine"] = {**new["operations"][0]["fields"]["machine"], "inventory": "ОБ.095"}
    new["operations"][0]["fields"]["futureKey"] = {"x": "7"}
    new["operations"][0]["fields"]["markPhase"] = "cut"  # a machine word: not shown

    changes = {item["field"]: item for item in document_diff(old, new)}

    machine = changes["Параметры операции: станок"]
    assert "инв. № ОБ.094" in machine["old"] and "инв. № ОБ.095" in machine["new"]
    other = changes["Параметры операции: прочие параметры"]
    assert (other["old"], other["new"]) == ("", "изменено: 2")
    for item in changes.values():
        assert "{" not in _shown(item) and "inventory" not in _shown(item) and "futureKey" not in _shown(item)


def test_a_long_text_shows_only_the_changed_steps():
    old, new = _coax_pair()
    steps = new["operations"][0]["card"]["steps"]
    steps[2] = {**steps[2], "text": "Новый текст третьего шага"}
    steps.insert(5, {"text": "Вставленный шаг"})

    (change,) = document_diff(old, new)

    assert change["field"] == "Ход операции"
    assert change["old"].splitlines() == [f"Шаг 3: {old['operations'][0]['card']['steps'][2]['text']}", "Шаг 6: нет"]
    assert change["new"].splitlines() == ["Шаг 3: Новый текст третьего шага", "Шаг 6: Вставленный шаг"]


def test_a_removed_step_says_so():
    old, new = _coax_pair()
    del new["operations"][0]["card"]["steps"][-1]

    (change,) = document_diff(old, new)

    assert change["new"] == f"Шаг {len(old['operations'][0]['card']['steps'])}: убран"


def test_the_time_norm_reads_in_units():
    old, new = _coax_pair()
    new["operations"][0]["time"] = [{**new["operations"][0]["time"][0], "norm": "300"}]

    (change,) = document_diff(old, new)

    assert change["field"] == "Норма времени"
    assert change["old"].startswith("подготовка 20 мин; на шт. 10,5 с; машинное 10,5 с; на партию 4 ч 13 мин 10 с")
    assert change["new"].endswith("на партию 5 ч")


def test_header_seconds_alone_count_only_where_a_reference_norm_was_brought():
    """The old rule (per-batch rows) stays whenever no norm came from БД.ОП: an older builder's header is no revision."""
    old, new = _coax_pair()
    new["operations"][0]["times"] = {**new["operations"][0]["times"], "setup_seconds": "1500"}
    assert document_diff(old, new) == []

    note = {"opKey": new["operations"][0]["opKey"], "field": "tPrep", "new": "1500", "at": "", "by": ""}
    new["build_config"] = {**new["build_config"], NORM_UPDATES_KEY: [note]}
    (change,) = document_diff(old, new)
    assert (change["old"], change["new"]) == ("подготовка 20 мин", "подготовка 25 мин — изменена в справочнике операций")
    # The same number written otherwise, or a side without the value (an older document), is no change.
    new["operations"][0]["times"] = {**old["operations"][0]["times"], "setup_seconds": "1200.00", "operation_seconds": "10.5"}
    assert document_diff(old, new) == []
    new["operations"][0]["times"] = {"operation_seconds": "10.50"}
    assert document_diff(old, new) == []


@pytest.mark.parametrize("value, shown", [
    ("3.5", "3,5 с"), ("10.50", "10,5 с"), ("0", "0 с"), ("60", "1 мин"), ("90", "1 мин 30 с"), ("1800", "30 мин"),
    ("15190.2", "4 ч 13 мин 10 с"), ("", "не задано"), ("abc", "abc"),
])
def test_seconds_in_russian_units(value, shown):
    assert seconds_text(value) == shown


def test_the_form_snapshot_with_remembered_marks_never_makes_a_revision():
    """`gen_state` is dropped by `comparable_document` (`config.pop(FORM_STATE_KEY)`): the marks a form remembers from before
    «Перевести» / «Вернуть прежние» (`markRows[].old`, #1569) live there and change nothing of an issued card."""
    old, new = _coax_pair()
    row = {"target": "Разъём В1 (XHP-2)", "text": "В1"}
    old["build_config"] = {**old["build_config"], FORM_STATE_KEY: {"v": 1, "S": {"markRows": [row]}}}
    new["build_config"] = {**old["build_config"], FORM_STATE_KEY: {"v": 1, "S": {"markRows": [{**row, "old": dict(row)}]}}}

    assert comparable_document(new) == comparable_document(old)
    assert issued_document_changes(old, new) == []
    assert document_diff(old, new) == []  # the nightly refresh (`etk_refresh`) compares by it


def test_the_generator_ignores_the_refresh_note_of_reference_norms():
    old, new = _coax_pair()
    new["build_config"] = {**new["build_config"], NORM_UPDATES_KEY: [{"opKey": "coaxPinA", "field": "tPrep"}]}

    assert comparable_document(new) == comparable_document(old)
    assert issued_document_changes(old, new) == []


@pytest.mark.parametrize("name", ["terminalNorm", "terminalNormB"])
def test_the_generator_ignores_the_reason_of_a_missing_norm_and_not_the_norm(name):
    """An issued card whose crimp only learns why it has no norm is «без изменений» for «Выпустить ревизию» too."""
    old, new = _coax_pair()
    norm = {"applicator": "M32", "crimpHeight": "", "pullForce": "", "bySection": [{"section": "30 AWG", "found": False}]}
    for document, extra in ((old, {}), (new, {"gaps": [{"section": "30 AWG", "reason": "out_of_range", "wires": ["W1"]}]})):
        document["build_config"]["ops"][0][name] = {**deepcopy(norm), **extra}
    assert comparable_document(new) == comparable_document(old) and issued_document_changes(old, new) == []
    assert "gaps" in new["build_config"]["ops"][0][name]  # compared without it, not stripped of it

    new["build_config"]["ops"][0][name]["pullForce"] = "135"
    assert [change["field"] for change in issued_document_changes(old, new)] == ["Изменены параметры сборки: операции генератора"]
