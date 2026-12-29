"""Пакет ЭТК 04.12.2026: Контроль tolerances of coax cards carry the operation's own values instead of a bare document
reference (IPC…, «Согласно КД», «по КД / ЭТК»); shop-practice defaults say «принято технологом по умолчанию 04.12.2026»;
the only new «не задано» is the HFM straight braid; marks nobody prints are said in the document."""

import json
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

import pytest

from app.modules.techcards.etk_builder import TECHNOLOGIST_DEFAULT, build_etk
from app.modules.techcards.operation_cards import parse_operation_library

ROOT = Path(__file__).resolve().parents[3]
LIBRARY = [*json.loads((ROOT / "backend/data/techcard-library.json").read_text(encoding="utf-8"))["templates"],
           *json.loads((ROOT / "backend/data/techcard-library-erp.json").read_text(encoding="utf-8"))["templates"]]
CARDS = parse_operation_library(LIBRARY)
BY_CODE = {card.code: card for card in CARDS}
BY_ID = {card.source_id: card for card in CARDS}
FIXTURES = ROOT / "frontend/src/__fixtures__"


def _rows(name):
    return {row["kb"]: row["config"] for row in json.loads((FIXTURES / name).read_text(encoding="utf-8"))}


FRESH, BATCH, LEGACY = _rows("fakra1116Configs.json"), _rows("fakraBatchAConfigs.json"), _rows("fakra708Configs.json")
ALL = [*(("fresh", kb, c) for kb, c in FRESH.items()), *(("batch", kb, c) for kb, c in BATCH.items()),
       *(("legacy", kb, c) for kb, c in LEGACY.items())]


def _build(config):
    cards = [replace(BY_CODE.get(op["templateId"]) or BY_ID[op["templateId"]], source_id=op["templateId"])
             for op in config["ops"]]
    return build_etk(config, cards)


def _controls(operation):
    return [step for step in operation["card"]["steps"] if step["kind"] == "Контроль"]


def _op(doc, code, side=""):
    return next(op for op in doc["operations"] if op["code"] == code and op["side"] == side)


def test_connector_colour_check_names_colour_code_and_count():
    doc = _build(deepcopy(FRESH["КБ1"]))
    [colour, paint] = _controls(_op(doc, "MARK_CONN_PAINT"))
    assert colour["tolerance"] == "оранжевый (OG), 2 шт. на изделие"
    assert paint["tolerance"] == ""  # no data for «no paint on contacts»: the bare reference says nothing (T4)


def test_connector_colour_without_a_colour_leaves_the_tolerance_empty():
    config = deepcopy(FRESH["КБ1"])
    for op in config["ops"]:
        if op["type"] == "coaxConnColor":
            op["connColor"] = {**op["connColor"], "color": ""}
    assert [step["tolerance"] for step in _controls(_op(_build(config), "MARK_CONN_PAINT"))] == [""] * 2


def test_tube_put_on_card_names_count_length_and_tube():
    [check] = _controls(_op(_build(deepcopy(LEGACY["КБ11"])), "INS_TUT"))
    assert check["tolerance"] == "2 × 20 мм ТУТ 4/2мм, прозрачная"


def test_coax_cut_card_length_check_gets_the_cut_length():
    cut = _build(deepcopy(LEGACY["КБ11"]))["operations"][0]
    tolerances = [step["tolerance"] for step in _controls(cut)]
    assert tolerances == ["IPC/WHMA-A-620F (Раздел 3)", "Lрез 2250 мм ±16 мм", "IPC/WHMA-A-620F (Раздел 3)"]
    text = " ".join(step["text"] for step in cut["card"]["steps"])
    assert "Сторона А:" not in text and "L1" not in text  # strip geometry — the sketch's (item 5)


def test_shield_hex_is_the_tolerance_one_value_and_several():
    legacy = _build(deepcopy(LEGACY["КБ11"]))
    [_, hex_check] = _controls(_op(legacy, "PRS_SLEEVE_coax"))
    assert hex_check["tolerance"] == "HEX 3,25 мм (+/-) 0,05 мм"
    assert "Размер:" not in hex_check["text"]
    mixed = _build(deepcopy(LEGACY["КБ28"]))
    [_, both] = _controls(_op(mixed, "PRS_SLEEVE_coax", "A"))
    assert both["tolerance"] == "А (2FA1-NZSP-C30E2) — HEX 4,52 мм; В (59K13o-1M4A4) — HEX 4,3 мм; допуск (+/-) 0,05 мм"


def test_housing_depth_replaces_the_reference_and_the_step_only_names_the_check():
    doc = _build(deepcopy(LEGACY["КБ1"]))
    [first] = _controls(_op(doc, "INS_housing_COAX", "A"))[:1]
    assert first["tolerance"] == "заглубление 0,18…0,68 мм"
    assert first["text"].endswith("Проверить заглубление контакта от торца корпуса.")


@pytest.mark.parametrize("source,kb,config", ALL, ids=[f"{source}-{kb}" for source, kb, _ in ALL])
def test_defaults_are_traceable_and_hfm_is_the_only_new_gap(source, kb, config):
    doc = _build(deepcopy(config))
    tolerances = [step["tolerance"] for op in doc["operations"] if op["card"] for step in _controls(op)]
    for tolerance in tolerances:
        if "±1 мм" in tolerance or "±50 мм" in tolerance or "≥ 5 мм" in tolerance:
            assert TECHNOLOGIST_DEFAULT in tolerance
    braid = [tolerance for tolerance in tolerances if "до отворота" in tolerance]
    hfm = any(end.get("kind") == "hfm" for end in (config["coax"].get("sideA") or {}, config["coax"].get("sideB") or {}))
    assert len(braid) == (1 if hfm and config["coax"].get("fakraCutStrip") else 0)
    common = {"CUT_TUT_short", "INS_TUT", "INS_MARK_LABEL", "HEAT_TYT_short", "PRINT_MARK_LABEL", "MARK_CONN_PAINT"}
    for op in doc["operations"]:
        if op["code"] in common and op["card"]:
            assert all("не задан" not in step["tolerance"] for step in _controls(op)), op["code"]
    assert _build(doc["build_config"])["operations"] == doc["operations"]


def test_label_and_cover_criteria_without_protection():
    config = deepcopy(FRESH["КБ1"])
    config["coax"]["markProtect"] = False
    label = _op(_build(config), "INS_MARK_LABEL")
    [check] = _controls(label)
    assert check["tolerance"] == ("средняя — L/2 = 2400 ±50 мм от торца разъёма А (принято технологом по умолчанию "
                                  "04.12.2026); концевые — не ближе 100 мм от разъёма; СТО ФРАК-001-2026, раздел 4.6")
    assert "ТУТ" not in " ".join(step["text"] for step in label["card"]["steps"])


def test_marks_nobody_prints_are_a_document_warning():
    config = deepcopy(LEGACY["КБ11"])
    config["coax"].update(markMaterial="tube", marks=[{"text": "120898/AA", "place": "middle", "minMm": 100},
                                                      {"text": "Camera 3", "place": "A", "minMm": 100}])
    warnings = _build(config)["warnings"]
    assert [w for w in warnings if w.startswith("Метки заданы")] == [
        "Метки заданы во входе генератора (2 метки), но ни одна операция их не печатает и не наклеивает — выберите "
        "материал меток в генераторе и пересохраните вход."]
    assert not any(w.startswith("Метки заданы") for w in _build(deepcopy(FRESH["КБ1"]))["warnings"])
    assert not any(w.startswith("Метки заданы") for w in _build(deepcopy(BATCH["КБ3"]))["warnings"])


def test_cover_without_known_cover_tubes_states_no_limit():
    config = deepcopy(FRESH["КБ1"])
    config["ops"] = [op for op in config["ops"] if not op.get("protective")]
    [check] = _controls(_op(_build(config), "INS_MARK_LABEL"))
    assert "ТУТ перекрывает" not in check["tolerance"] and "; ;" not in check["tolerance"]
    assert check["tolerance"].endswith("; СТО ФРАК-001-2026, раздел 4.6")


def test_print_count_is_per_item_so_the_card_text_does_not_depend_on_the_batch():
    def printed(quantity):
        config = deepcopy(FRESH["КБ1"])
        config["partQty"] = quantity
        return _controls(_op(_build(config), "PRINT_MARK_LABEL"))[0]["tolerance"]

    assert printed(15) == printed(20) == "по таблице «Результат» (3 вида, 3 шт. на изделие); лента 18 мм; СТО ФРАК-001-2026, раздел 4.6"
