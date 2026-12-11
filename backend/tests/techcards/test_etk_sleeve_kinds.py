"""Протокол 663К.2 от 09.12 (владелец 11.12): защитная трубка ПВХ шла оплёткой («Оплавить торцы синтетической оплётки»),
а пайка XT90 не запрещала тиски. Трубка ПВХ (`wrapKind` "tube") и гофра ("corrugated") — свои слова и ход операции без
оплавления и усадки; оплётка — как была. Карта SDR_XT90 — «тиски не применять» один раз; XT60 / XT30 не трогаются."""

from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import re

import pytest

from app.modules.techcards.etk_builder import XT90_NO_VICE, _xt90_no_vice, build_etk
from app.modules.techcards.operation_cards import parse_operation_library
from tests.techcards.test_etk_complex_segments import build, by_key, config, mount

ROOT = Path(__file__).resolve().parents[2]
CARDS = parse_operation_library(json.loads((ROOT / "data" / "techcard-library.json").read_text(encoding="utf-8"))["templates"])
BRAIDED = json.loads(Path(__file__).with_name("generator_713k4_config.json").read_text(encoding="utf-8"))
# What the generator writes for the same harness with the PVC tube in the braid layer (frontend tcGenSleeveKinds.test.ts
# checks that its build config IS this file).
PVC_TUBED = json.loads(Path(__file__).with_name("generator_pvc_tube_config.json").read_text(encoding="utf-8"))
TUBE = "ТВ-50 8,0 черная"  # a generic PVC tube grade (ГОСТ 19034-82), no customer data
BRAID_WORDS = re.compile(r"оплётк|оплетк|оплав", re.IGNORECASE)
TEMPERATURE = re.compile(r"°\s*[СC]")


def _sleeved(kind: str, cut: tuple[str, str], on: tuple[str, str]) -> dict:
    """The 713К.4 config with its branch braid XP-3 replaced by another sleeve, as the generator writes it."""
    source = deepcopy(BRAIDED)
    for op in source["ops"]:
        if op.get("wrapKind") != "braid":
            continue
        template, code = cut if op["type"] == "cutTut" else on
        text = json.dumps(op, ensure_ascii=False).replace("XP-3", TUBE).replace("Резка оплётки", "Резка трубки ПВХ")
        op.clear()
        op.update({**json.loads(text.replace("Надеть оплётку", "Надеть трубку ПВХ")), "wrapKind": kind, "templateId": template, "opNum": code})
    return source


def _ops(document: dict) -> list[dict]:
    return [op for op in document["operations"] if op["type"] in {"cutTut", "insWrap"}
            and op.get("opKey", "").startswith(("cutBraid", "cutPvcTube", "cutCorrugated", "braid"))]


def _texts(operation: dict) -> str:
    steps = operation["card"]["steps"]
    return "\n".join([operation["title"], operation["card"]["name"], *(step["text"] for step in steps),
                      *(row["name"] for row in operation["result"]), *(row["name"] for row in operation["time"])])


def test_a_pvc_tube_has_no_braid_words_no_melting_and_no_shrink_temperature():
    document = build_etk(PVC_TUBED, CARDS)  # the generator's own output: cutPvcTube, braidA1… with wrapKind "tube"
    ops = _ops(document)
    assert [op["opKey"] for op in ops] == ["cutPvcTube", "braidA1", "braidA2", "braidA3", "braidA4"]
    assert [op["code"] for op in ops] == ["CUT_TUT_long", "INS_TUT", "INS_TUT", "INS_TUT", "INS_TUT"]
    for op in ops:
        assert not BRAID_WORDS.search(_texts(op)), _texts(op)
        assert not TEMPERATURE.search(_texts(op))
    cut, first = ops[0], ops[1]
    assert cut["time"][0]["name"] == f"Трубка ПВХ {TUBE} нарезана: 2 шт по 120 мм; 2 шт по 110 мм"
    assert [(row["art"], row["unit"]) for row in cut["components"]] == [(TUBE, "М.")]  # issued in metres at the cut
    steps = [step["text"] for step in first["card"]["steps"]]
    assert steps[0].startswith("Надеть отрезок трубки ПВХ ТВ-50 ПВХ 8мм (кембрик) чёрная, L 120 мм на жгут со свободного конца, "
                               "до монтажа второго конца")
    assert first["components"] == []  # the cut issued the metres — the put-on issues nothing (no double count)
    assert any("Трубку не нагревать" in text for text in steps)
    assert first["card"]["steps"][-1]["kind"] == "Контроль" and "длина и положение трубки" in steps[-1]
    assert first["result"][0]["name"] == "Трубка ПВХ надета"
    assert any("Рулетка" in tool["name"] for tool in first["card"]["tooling"])


def test_a_pvc_tube_without_its_own_cut_is_cut_by_scissors_in_the_put_on():
    source = config()
    source["ops"].append({"opKey": "insWrap", "type": "insWrap", "templateId": "ins-tut-монтаж", "dependsOn": ["cut"],
                          "wrapKind": "tube", "wrapArt": TUBE, "wrapName": TUBE, "wrapLen": "300"})
    operation = by_key(build(source), "insWrap")
    steps = [step["text"] for step in operation["card"]["steps"]]
    assert steps[0] == f"Отрезать трубку ПВХ {TUBE}, L 300 мм по КД ножницами, рез перпендикулярно оси трубки."
    assert steps[1].startswith(f"Надеть трубки ПВХ {TUBE}, L 300 мм на жгут")
    assert {"Рулетка измерительная металлическая ГОСТ 7502-98", "Ножницы монтажные"} <= {t["name"] for t in operation["card"]["tooling"]}


@pytest.mark.parametrize("kind,template", [("tube", "ins-tut-монтаж"), ("corrugated", "ins-гофра-неразрез-монтаж")])
def test_a_tube_without_its_own_cut_issues_its_metres_on_the_put_on(kind, template):
    source = {**config(), "partQty": 1}
    source["ops"].append({"opKey": "insWrap", "type": "insWrap", "templateId": template, "dependsOn": ["cut"],
                          "wrapKind": kind, "wrapArt": TUBE, "wrapName": TUBE, "wrapLen": "300"})
    operation = by_key(build(source), "insWrap")
    assert [(row["art"], row["norm"], row["unit"]) for row in operation["components"]] == [(TUBE, "0,3", "М.")]


def test_corrugated_tube_in_a_simple_assembly_is_cut_first():
    source = config()
    source["ops"].append({"opKey": "insWrap", "type": "insWrap", "templateId": "ins-гофра-неразрез-монтаж", "dependsOn": ["cut"],
                          "wrapKind": "corrugated", "wrapArt": "Гофра ПП 16", "wrapName": "Гофра ПП 16", "wrapLen": "400"})
    operation = by_key(build(source), "insWrap")
    steps = [step["text"] for step in operation["card"]["steps"]]
    assert steps[0] == "Отрезать гофру по длине участка по КД, рез — по впадине гофры, без острых кромок."
    assert [step["number"] for step in operation["card"]["steps"]] == [str(i) for i in range(1, len(steps) + 1)]
    assert operation["result"][0]["name"] != "Оплётка надета" and not BRAID_WORDS.search(_texts(operation))


def test_a_tube_named_by_its_noun_is_not_named_twice():
    named = "Трубка ТВ-50 ПВХ 8мм (кембрик) чёрная"
    source = json.loads(json.dumps(_sleeved("tube", ("cut-tut-long-резка-линейных-материалов", "CUT_TUT_long"),
                                            ("ins-tut-монтаж", "INS_TUT")), ensure_ascii=False).replace(TUBE, named))
    ops = _ops(build_etk(source, CARDS))
    assert ops[0]["time"][0]["name"] == f"{named} нарезана: 2 шт по 120 мм; 2 шт по 110 мм"
    assert ops[1]["card"]["steps"][0]["text"].startswith("Надеть отрезок трубки ПВХ ТВ-50 ПВХ 8мм (кембрик) чёрная, L 120 мм")


def test_corrugated_tube_keeps_its_own_cards_and_names():
    document = build_etk(_sleeved("corrugated", ("cut-гофра-резка-линейных-материалов", "CUT_гофра"),
                                  ("ins-гофра-неразрез-монтаж", "INS_гофра_неразрез")), CARDS)
    ops = _ops(document)
    assert [op["code"] for op in ops][:2] == ["CUT_гофра", "INS_гофра_неразрез"]
    assert ops[0]["time"][0]["name"].startswith(f"Гофра {TUBE} нарезана")
    assert ops[1]["result"][0]["name"] == "Гофра надета"
    assert not BRAID_WORDS.search(_texts(ops[1]))


def test_braid_is_unchanged():
    document = build_etk(BRAIDED, CARDS)
    ops = _ops(document)
    assert [op["code"] for op in ops] == ["CUT_NEYLON", "INS_BRAID", "INS_BRAID", "INS_BRAID", "INS_BRAID"]
    assert ops[0]["time"][0]["name"] == "Оплётка XP-3 нарезана: 2 шт по 120 мм; 2 шт по 110 мм"
    assert ops[0]["operation_key"] == "CUT_NEYLON::op:cutBraid::"
    assert ops[1]["result"][0]["name"] == "Оплётка надета"
    assert not any("Трубку не нагревать" in step["text"] for step in ops[1]["card"]["steps"])  # the braid card's own steps


def _solder(template: str) -> dict:
    source = config()
    source["ops"].append({**mount(key="join"), "type": "solderConn", "templateId": template})
    return by_key(build(source), "join")


def test_xt90_solder_card_forbids_the_vice_once():
    operation = _solder("sdr-xt90-пайка")
    said = [step["text"] for step in operation["card"]["steps"] if "тиски не применять" in step["text"]]
    assert len(said) == 1 and XT90_NO_VICE in said[0]
    assert re.search(r"корпус не зажимать, тиски не применять", said[0], re.IGNORECASE)


@pytest.mark.parametrize("template", ["sdr-xt60-пайка", "sdr-xt30-пайка"])
def test_xt60_and_xt30_cards_are_not_touched(template):
    assert not any("тиски" in step["text"] for step in _solder(template)["card"]["steps"])


def test_the_no_vice_rule_on_the_prod_wording_already_said_and_without_the_wording():
    fixing = ("Закрепить разъём XT90 в приспособлении чашками вверх, состыковав его на время пайки с ответной частью (по ДИ "
              "разъёма); корпус не зажимать; полярность «+»/«−» — по КД.")
    steps = [{"number": "1", "kind": "Операция", "text": "Надеть ТУТ.", "tolerance": ""},
             {"number": "2", "kind": "Операция", "text": fixing, "tolerance": ""}]
    done = _xt90_no_vice(steps)
    assert done[1]["text"] == ("Закрепить разъём XT90 в приспособлении чашками вверх, состыковав его на время пайки с ответной "
                               "частью (по ДИ разъёма); корпус не зажимать, тиски не применять — следы сжатия на корпусе мешают "
                               "установке заглушки; полярность «+»/«−» — по КД.")
    assert "протокол" not in done[1]["text"]
    assert steps[1]["text"] == fixing  # the input is not mutated
    assert _xt90_no_vice(done) == done  # said once
    # The hand edit of 663К.2 КБ3 carries the protocol mark — it already says it: no second phrase, the mark stays.
    hand = [{**steps[1], "text": fixing.replace("корпус не зажимать;", "корпус не зажимать, тиски не применять — следы сжатия на "
                                                "корпусе мешают установке заглушки (протокол 09.12);")}]
    assert _xt90_no_vice(hand) == hand
    for other in ("корпус в тиски не зажимать", "Без тисков: держать в приспособлении", "тиски не использовать"):
        said = [{**steps[1], "text": f"{fixing} {other}."}]
        assert _xt90_no_vice(said) == said
    # The library wording «Корпус не зажимать.» keeps its sentence case and its full stop.
    library = [{**steps[1], "text": "Зафиксировать контакт XT90 чашкой вверх. Корпус не зажимать. Паять."}]
    assert _xt90_no_vice(library)[0]["text"] == (
        "Зафиксировать контакт XT90 чашкой вверх. Корпус не зажимать, тиски не применять — следы сжатия на корпусе мешают "
        "установке заглушки. Паять.")
    bare = [{"number": "1", "kind": "Операция", "text": "Закрепить разъём в держателе.", "tolerance": ""},
            {"number": "2", "kind": "Операция", "text": "Паять.", "tolerance": ""}]
    added = _xt90_no_vice(bare)
    assert [step["number"] for step in added] == ["1", "2", "3"]
    assert added[1]["text"] == f"Корпус разъёма XT90 держать в приспособлении, {XT90_NO_VICE}."


def test_a_hand_edited_xt90_operation_survives_the_refresh_without_a_second_phrase():
    """663К.2 КБ3 оп. 5: the technologist wrote «тиски не применять … (протокол 09.12)» by hand. The refresh with the new rule
    keeps the hand edit and adds nothing; a card without the edit gets the generated wording once."""
    from dataclasses import replace as replaced
    from datetime import datetime

    from app.modules.techcards.etk_derive import derive
    from app.modules.techcards.project_cards import ProjectTechcard, operation_key
    from app.workflows.etk_refresh import Context, evaluate
    from app.workflows.techcard_build import Refs, with_technology

    now = datetime(2026, 12, 11, 12)
    source = config()
    source["ops"].append({**mount(key="join"), "type": "solderConn", "templateId": "sdr-xt90-пайка"})
    built = build(source)
    edited = deepcopy(by_key(built, "join"))
    step = next(item for item in edited["card"]["steps"] if XT90_NO_VICE in item["text"])
    hand = step["text"].replace(XT90_NO_VICE, XT90_NO_VICE + " (протокол 09.12)")
    step["text"] = hand
    key = operation_key(edited)
    overrides = {"operations": {key: {"operation": edited, "base_template_version": ""}}}
    cards = tuple(CARDS)
    document, conflicts = derive(source, overrides, lambda value: with_technology(value, refs=Refs(None))[0], cards)
    assert document is not None
    card = ProjectTechcard.create(project="ТЕСТ", item_index="КБ3", product_name="Кабель", source_calculation="",
                                  deadline=None, now=now).rebuild(document, now)
    card = replaced(card, inputs=source, overrides=overrides, manual_operation_keys=(key,)).issue(now)
    ctx = Context(Refs(None), cards, "", None, "test", "builder", now)
    updated, revision, result = evaluate(card, ctx)
    final = (updated or card).document
    texts = [item["text"] for item in by_key(final, "join")["card"]["steps"]]
    assert sum("тиск" in text for text in texts) == 1 and hand in texts
    assert revision is None
