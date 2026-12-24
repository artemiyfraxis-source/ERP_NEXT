"""Splice methods and free tails of «Сложная сборка» (16.10) in the ETK: the 713К.4 КБ1 «Жгут НВ4» shape — 4 splices
crimped with НШВ sleeves (1,0-8 ×2, 0,5-8 ×2), 2 free tails stripped and tinned. A config without `method` builds the
splice exactly as before (soldered, no parts, no words added)."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

import pytest

from app.modules.techcards.etk_builder import build_etk
from app.modules.techcards.operation_cards import parse_operation_library
from app.modules.techcards.project_cards import ProjectTechcard


ROOT = Path(__file__).resolve().parents[2]
LIBRARY = json.loads((ROOT / "data" / "techcard-library.json").read_text(encoding="utf-8"))
CARDS = parse_operation_library(LIBRARY["templates"])
TEMPLATES = {"solder": "sdr-w-w-пайка", "sleeve": "prs-ншви-опрессовка-наконечников", "band": "prs-copper-ленточный-обжим"}
SLEEVES = [
    {"art": "НШВ 1,0-8", "name": "Наконечник штыревой втулочный НШВ 1,0-8", "count": 2},
    {"art": "НШВ 0,5-8", "name": "Наконечник штыревой втулочный НШВ 0,5-8", "count": 2},
]
WIRES = [
    {"name": "НВ4 1,0 красный", "art": "НВ4 1,0", "qty": 4, "length": 300},
    {"name": "НВ4 0,5 белый", "art": "НВ4 0,5", "qty": 4, "length": 250},
    {"name": "НВ4 0,5 чёрный", "art": "НВ4 0,5", "qty": 2, "length": 200},
]
TAIL_WIRES = [WIRES[1]]


def config(method: str | None, *, sleeves: list[dict[str, Any]] | None = None, part_qty: int = 5) -> dict[str, Any]:
    splice: dict[str, Any] = {
        "type": "splice", "opKey": "splice", "templateId": TEMPLATES[method or "solder"], "opNum": "", "units": 4,
        "tPrep": 60, "tOp": 30,
    }
    if method is not None:
        splice["method"] = method
        splice["sleeves"] = deepcopy(SLEEVES if sleeves is None else sleeves)
    return {
        "assemblyName": "Жгут НВ4", "assemblyIndex": "713К.4 КБ1", "partQty": part_qty, "bigAssembly": True,
        "wires": deepcopy(WIRES),
        "ops": [
            {"type": "cutWire", "opKey": "cut", "templateId": "cut-wire-auto-резка", "wires": deepcopy(WIRES)},
            {"type": "stripCable", "opKey": "stripSpl", "templateId": "strip-wire-разделка", "tutCount": 8},
            splice,
            {"type": "stripCable", "opKey": "stripTail", "templateId": "strip-wire-разделка", "tutCount": 2},
            {"type": "tin", "opKey": "tinTail", "templateId": "sdr-tin-лужение", "tOp": 6, "wireIdxs": [1],
             "wires": deepcopy(TAIL_WIRES), "units": 2},
            {"type": "tin", "opKey": "tin", "templateId": "sdr-tin-лужение", "tOp": 6, "wires": deepcopy(WIRES[:1])},
        ],
    }


CUT = "Провода нарезаны: НВ4 1,0 — 4 шт по 300 мм; НВ4 0,5 — 4 шт по 250 мм; НВ4 0,5 — 2 шт по 200 мм"
CRIMPED = f"{CUT}; провода опрессованы гильзой НШВ 1,0-8 и НШВ 0,5-8"


def build(source: dict[str, Any]) -> dict[str, Any]:
    return build_etk(source, CARDS)


def op_by_key(document: dict[str, Any], key: str) -> dict[str, Any]:
    keys = [op.get("opKey") for op in document["build_config"]["ops"]]
    return document["operations"][keys.index(key)]


def test_sleeve_crimp_issues_each_sleeve_per_splice_for_the_batch():
    operation = op_by_key(build(config("sleeve")), "splice")
    assert (operation["code"], operation["title"]) == ("PRS_НШВИ", "PRS_НШВИ | Опрессовка наконечников")
    assert operation["components"] == [
        {"art": "НШВ 1,0-8", "name": "Наконечник штыревой втулочный НШВ 1,0-8", "norm": "10", "unit": "Шт."},
        {"art": "НШВ 0,5-8", "name": "Наконечник штыревой втулочный НШВ 0,5-8", "norm": "10", "unit": "Шт."},
    ]
    assert operation["result"][0]["name"] == CRIMPED
    assert operation["semis"][0]["name"] == CUT


def test_same_sleeve_on_two_lines_is_one_row_and_empty_lines_are_skipped():
    sleeves = [
        {"art": "НШВ 0,5-8", "name": "НШВ 0,5-8", "count": 1}, {"art": "НШВ 0,5-8", "name": "НШВ 0,5-8", "count": 3},
        {"art": "", "name": "", "count": 2}, {"art": "НШВ 1,0-8", "count": 0}, "мусор",
    ]
    operation = op_by_key(build(config("sleeve", sleeves=sleeves, part_qty=2)), "splice")
    assert operation["components"] == [{"art": "НШВ 0,5-8", "name": "НШВ 0,5-8", "norm": "8", "unit": "Шт."}]
    assert operation["result"][0]["name"] == f"{CUT}; провода опрессованы гильзой НШВ 0,5-8"


def test_band_crimp_takes_its_material_despite_a_card_without_parts():
    tape = [{"art": "Лента медная 0,1×5", "name": "Лента медная 0,1×5", "count": 4}]
    operation = op_by_key(build(config("band", sleeves=tape)), "splice")
    assert operation["code"] == "PRS_COPPER"
    assert operation["components"] == [{"art": "Лента медная 0,1×5", "name": "Лента медная 0,1×5", "norm": "20", "unit": "Шт."}]
    assert operation["result"][0]["name"] == f"{CUT}; провода соединены ленточным обжимом"
    assert op_by_key(build(config("band", sleeves=[])), "splice")["components"] == []


def test_solder_names_the_joint_and_issues_no_sleeve_left_from_another_method():
    operation = op_by_key(build(config("solder")), "splice")
    assert operation["code"] == "SDR_W_W"
    assert operation["components"] == []
    assert operation["result"][0]["name"] == f"{CUT}; провода спаяны"


@pytest.mark.parametrize("method", ["solder", "sleeve", "band"])
def test_every_method_keeps_the_splice_time_and_the_card_of_its_template(method):
    document = build(config(method))
    operation = op_by_key(document, "splice")
    assert operation["card"] is not None
    assert operation["time"][0]["norm"] == "10"  # 0,5 мин × 4 сростка × 5, подготовка в норму не входит
    # Exactly the operations of this config without tOp report their missing norm; the splice (timed) does not.
    assert document["warnings"] == [
        "Операция 1 (CUT_WIRE_auto): не задана норма времени", "Операция 2 (STRIP_WIRE): не задана норма времени",
        "Операция 4 (STRIP_WIRE): не задана норма времени"]


def test_config_without_method_builds_the_splice_as_before():
    """Pinned from the builder before 16.10: soldered, no parts, the cut passed on under its own name."""
    document = build(config(None))
    operation = op_by_key(document, "splice")
    assert (operation["code"], operation["connector"], operation["components"]) == ("SDR_W_W", "3", [])
    assert operation["result"] == [{"name": CUT, "norm": "", "unit": "Шт."}]
    assert operation["semis"] == [{"name": CUT, "norm": "", "unit": "Шт."}]
    assert operation["time"] == [{"name": CUT, "norm": "10"}]
    # A stray `sleeves` list without `method` is not issued either.
    stray = config(None)
    stray["ops"][2]["sleeves"] = deepcopy(SLEEVES)
    assert op_by_key(build(stray), "splice") == operation


def test_tail_tinning_counts_tail_ends_and_main_tinning_counts_wires():
    document = build(config("sleeve"))
    # 0,1 мин × 2 конца × 5 изделий; лужение основных концов — по проводам (4 шт).
    assert op_by_key(document, "tinTail")["time"][0]["norm"] == "1"
    assert op_by_key(document, "tin")["time"][0]["norm"] == "2"
    without_units = config("sleeve")
    del without_units["ops"][4]["units"]
    assert op_by_key(build(without_units), "tinTail")["time"][0]["norm"] == "2"  # по проводам (4 шт) — как раньше


def test_tail_ops_get_their_own_etk_keys_and_words_next_to_the_splice_strip_and_main_tinning():
    document = build(config("sleeve"))
    keys = [(op["code"], op["connector"], op["side"]) for op in document["operations"]]
    assert len(keys) == len(set(keys))
    assert [op_by_key(document, key)["connector"] for key in ("stripSpl", "stripTail", "tinTail", "tin")] == [
        "2", "свободные концы", "свободные концы", "6"]
    # Stripping the tails does not move the product on; tinning them does.
    assert op_by_key(document, "stripTail")["result"] == [
        {"name": f"{CRIMPED}, свободные концы разделаны", "norm": "10", "unit": "Шт."}]
    assert op_by_key(document, "tinTail")["result"][0]["name"] == f"{CRIMPED}, свободные концы облужены"
    assert op_by_key(document, "tin")["result"][0]["name"] == "Жгут НВ4"
    now = datetime.now(timezone.utc)
    card = ProjectTechcard.create(project="713", item_index="К.4 КБ1", product_name="Жгут НВ4", source_calculation="",
                                  deadline=None, now=now)
    card.rebuild(document, now)  # not refused: «Операции ЭТК должны иметь уникальные код и сторону»


# ── Bare butt sleeves (ГС) and insulated ones (ГСИ): the cuff-lug card does not fit a bare sleeve (12.12) ──
BARE = [{"art": "ГС-2.5", "name": "Гильза соединительная неизолированная ГС-2.5", "count": 2}]
INSULATED = [{"art": "ГСИ-2.5", "name": "Гильза соединительная изолированная ГСИ-2.5", "count": 2}]


def steps_text(operation: dict[str, Any]) -> str:
    return " ".join(step["text"] for step in operation["card"]["steps"])


def test_bare_butt_sleeve_gets_its_own_steps_without_the_cuff():
    operation = op_by_key(build(config("sleeve", sleeves=BARE)), "splice")
    text = steps_text(operation)
    assert "манжет" not in text.lower() and "манжет" not in operation["card"]["defects"].lower()
    assert "ГС-2.5" in text and "до упора в середине" in text and "на половину длины гильзы" in text
    assert "прил. А, табл. А.11" in text and "4.3.57" in operation["card"]["defects"]
    assert [step["number"] for step in operation["card"]["steps"]] == [str(i) for i in range(1, len(operation["card"]["steps"]) + 1)]
    assert "КД" not in text
    # The card code stays: it is part of the operation key (hand edits, sketches).
    assert operation["code"] == "PRS_НШВИ"


def test_insulated_and_mixed_sleeves_keep_the_card():
    insulated = steps_text(op_by_key(build(config("sleeve", sleeves=INSULATED)), "splice"))
    mixed = steps_text(op_by_key(build(config("sleeve", sleeves=BARE + INSULATED)), "splice"))
    lugs = steps_text(op_by_key(build(config("sleeve")), "splice"))
    assert insulated == mixed == lugs
    assert "до упора в середине" not in lugs


def test_bare_sleeve_is_told_by_the_article_family():
    from app.modules.techcards.etk_builder import _bare_butt_sleeve
    bare = ["ГС 2,5", "ГС-4", "ГМЛ 6", "Гильза соединительная ГС-1.5"]
    other = ["ГСИ-2.5", "ГСИ 1,5", "Гильза соединительная изолированная", "НШВИ 1,5-8", "НКИ 2,5-5", "НШВ 1,0-8", "ГСК"]
    assert all(_bare_butt_sleeve({"art": art, "name": art}) for art in bare)
    assert not any(_bare_butt_sleeve({"art": art, "name": art}) for art in other)


def test_bare_sleeve_card_says_where_the_tube_goes_only_when_the_config_has_it():
    source = config("sleeve", sleeves=BARE)
    assert "в следующих операциях" not in steps_text(op_by_key(build(source), "splice"))
    source["ops"].append({"type": "insTut", "opKey": "insSpl", "templateId": "ins-tut-надевание-трубки", "tutCount": 2})
    assert "в следующих операциях" in steps_text(op_by_key(build(source), "splice"))


def test_bare_sleeve_strip_step_names_the_cards_strip_length_and_drops_the_gap_remark():
    # The figure reads `build_config.strip` — the step says the same number; without it the half-sleeve wording stays.
    without = steps_text(op_by_key(build(config("sleeve", sleeves=BARE)), "splice"))
    assert "на половину длины гильзы" in without and "нет в карте" in without
    source = config("sleeve", sleeves=BARE)
    source["strip"] = {"a": True, "b": False, "lenA": "6", "lenB": ""}
    step = steps_text(op_by_key(build(source), "splice"))
    assert "Зачистить провода каждой стороны сростка на 6 мм," in step
    assert "половину длины гильзы" not in step and "нет в карте" not in step
    source["strip"] = {"a": False, "b": True, "lenA": "", "lenB": "5.5"}
    assert "на 5,5 мм," in steps_text(op_by_key(build(source), "splice"))
    source["strip"] = {"a": False, "b": False, "lenA": "6", "lenB": ""}
    assert "на половину длины гильзы" in steps_text(op_by_key(build(source), "splice"))
    # The base has several rows of the terminal and the generator took none: no length — neither the mark nor the other end's.
    source["strip"] = {"a": True, "b": True, "lenA": "⚠ НЕТ ДАННЫХ", "lenB": "3,5"}
    step = steps_text(op_by_key(build(source), "splice"))
    assert "на половину длины гильзы" in step and "НЕТ ДАННЫХ" not in step and "3,5" not in step
