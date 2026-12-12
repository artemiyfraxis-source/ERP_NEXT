"""Протокол 663К.2 от 09.12 (владелец 11.12): защитная трубка ПВХ шла оплёткой («Оплавить торцы синтетической оплётки»),
а пайка XT90 не запрещала тиски. Трубка ПВХ (`wrapKind` "tube") и гофра ("corrugated") — свои слова и ход операции без
оплавления и усадки; оплётка — как была. Карта SDR_XT90 — «тиски не применять» один раз; XT60 / XT30 не трогаются."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import re

import pytest

from app.modules.techcards.etk_builder import XT90_NO_VICE, _xt90_no_vice, build_etk
from app.modules.techcards.operation_cards import parse_operation_library
from app.modules.techcards.etk_wording import kd_plain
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
    assert steps[0].startswith("Надеть отрезок трубки ТВ-50 ПВХ 8мм (кембрик) чёрная, L 120 мм на жгут со свободного конца, "
                               "до монтажа второго конца")
    assert first["components"] == []  # the cut issued the metres — the put-on issues nothing (no double count)
    assert any("Трубку не нагревать" in text for text in steps)
    assert first["card"]["steps"][-1]["kind"] == "Контроль" and "длина трубки L 120 мм" in steps[-1]
    assert first["result"][0]["name"] == "Трубка ПВХ надета"
    assert any("Рулетка" in tool["name"] for tool in first["card"]["tooling"])


def test_a_pvc_tube_without_its_own_cut_is_cut_by_scissors_in_the_put_on():
    source = config()
    source["ops"].append({"opKey": "insWrap", "type": "insWrap", "templateId": "ins-tut-монтаж", "dependsOn": ["cut"],
                          "wrapKind": "tube", "wrapArt": TUBE, "wrapName": TUBE, "wrapLen": "300"})
    operation = by_key(build(source), "insWrap")
    steps = [step["text"] for step in operation["card"]["steps"]]
    assert steps[0] == f"Отрезать трубку ПВХ {TUBE}, L 300 мм ножницами, рез перпендикулярно оси трубки."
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
    assert steps[0] == "Отрезать гофру длиной 400 мм, рез — по впадине гофры, без острых кромок."
    assert operation["card"]["steps"][0]["tolerance"] == "±3 мм"
    assert [step["number"] for step in operation["card"]["steps"]] == [str(i) for i in range(1, len(steps) + 1)]
    assert operation["result"][0]["name"] != "Оплётка надета" and not BRAID_WORDS.search(_texts(operation))


def test_a_tube_named_by_its_noun_is_not_named_twice():
    named = "Трубка ТВ-50 ПВХ 8мм (кембрик) чёрная"
    source = json.loads(json.dumps(_sleeved("tube", ("cut-tut-long-резка-линейных-материалов", "CUT_TUT_long"),
                                            ("ins-tut-монтаж", "INS_TUT")), ensure_ascii=False).replace(TUBE, named))
    ops = _ops(build_etk(source, CARDS))
    assert ops[0]["time"][0]["name"] == f"{named} нарезана: 2 шт по 120 мм; 2 шт по 110 мм"
    assert "ПВХ ПВХ" not in _texts(ops[0]) + _texts(ops[1])
    assert ops[1]["card"]["steps"][0]["text"].startswith("Надеть отрезок трубки ТВ-50 ПВХ 8мм (кембрик) чёрная, L 120 мм")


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


NAMED_ART = "ТВ-50 ПВХ 8мм (кембрик) чёрная"  # an invented article that says «ПВХ» itself


def _named(kind: str = "tube") -> dict:
    """The generator's PVC config as the older generator wrote it: «трубки ПВХ» before an article that says «ПВХ» itself."""
    text = json.dumps(PVC_TUBED, ensure_ascii=False).replace("ТВ-50 8,0 черная", NAMED_ART)
    return json.loads(text)


def _everything(document: dict) -> str:
    """Every text of the sleeve ops, their inputs and the ПФ scheme."""
    parts = [json.dumps(document["route"], ensure_ascii=False)]
    for op in document["operations"]:
        if op.get("opKey", "").startswith(("cutPvcTube", "braid")):
            parts += [_texts(op), *(row["name"] for row in op["semis"]), op["card"]["name"]]
    return "\n".join(parts)


def test_pvc_is_said_once_when_the_material_names_it_everywhere():
    document = build_etk(_named(), CARDS)
    ops = _ops(document)
    assert "ПВХ ПВХ" not in _everything(document) and "ПВХ ТВ-50 ПВХ" not in _everything(document)
    labels = {op["opKey"]: op["label"] for op in document["build_config"]["ops"]}  # what a topology 1 card titles its ops with
    assert labels["cutPvcTube"].startswith(f"Резка трубки {NAMED_ART} — X1")
    assert labels["braidA1"] == f"Надеть трубку X1 «5» — {NAMED_ART}, 120 мм"
    assert ops[1]["card"]["steps"][0]["text"].startswith(f"Надеть отрезок трубки {NAMED_ART}, L 120 мм на жгут")
    assert [row["name"] for row in ops[1]["semis"]][1] == f"Трубка {NAMED_ART} 120 мм — 1 шт"
    # The ПФ keeps its name; a material that does not say «ПВХ» keeps the kind noun as before.
    assert any(block["name"] == "Резка трубки ПВХ" for block in document["route"]["blocks"])
    plain = build_etk(PVC_TUBED, CARDS)["build_config"]["ops"]
    assert next(op for op in plain if op["opKey"] == "cutPvcTube")["label"].startswith("Резка трубки ПВХ ТВ-50 8,0 черная — X1")


def test_corrugated_is_said_once():
    source = json.loads(json.dumps(_sleeved("corrugated", ("cut-гофра-резка-линейных-материалов", "CUT_гофра"),
                                            ("ins-гофра-неразрез-монтаж", "INS_гофра_неразрез")), ensure_ascii=False)
                        .replace("Резка трубки ПВХ", "Резка гофры Гофра").replace("Надеть трубку ПВХ", "Надеть гофру Гофра"))
    ops = _ops(build_etk(source, CARDS))
    labels = [op["label"] for op in build_etk(source, CARDS)["build_config"]["ops"] if op.get("wrapKind") == "corrugated"]
    assert labels[0].startswith(f"Резка гофры {TUBE} — X1") and labels[1].startswith("Надеть гофру X1")
    assert not any(re.search(r"гофр[аыу] гофр", label, re.IGNORECASE) for label in labels) and len(ops) == 5


def test_the_numbers_are_in_the_steps_of_the_cut_and_the_put_on():
    ops = _ops(build_etk(PVC_TUBED, CARDS))
    cut = ops[0]["card"]["steps"]
    assert cut[1]["text"] == "Задать длину отрезка L 110 мм, 120 мм." and cut[1]["tolerance"] == "±3 мм"
    assert cut[5]["text"] == "Проверить длину L 110 мм, 120 мм пробных образцов линейкой, свыше 1000 мм — рулеткой."
    assert not any("L по КД" in step["text"] for step in cut)
    on = ops[1]["card"]["steps"]
    assert on[1]["text"] == "Расположить трубку на жгуте по чертежу: положение и длину участка — рулеткой."
    assert on[-1]["text"].startswith("Контролировать: длина трубки L 120 мм — рулеткой; положение на жгуте — по чертежу; "
                                     "трубка без надрывов, проколов и заломов")
    assert on[-1]["tolerance"] == "±3 мм" and on[0]["tolerance"] == ""
    assert not any("по КД" in step["text"] for step in on)
    # A tolerance the technologist typed stays; without any length the step says «нет в карте», the tolerance stays empty.
    bare = deepcopy(PVC_TUBED)
    for op in bare["ops"]:
        if op.get("opKey") == "braidA1":
            op.pop("wrapLen")
            op["label"] = "Надеть трубку ПВХ X1"
    blank = _ops(build_etk(bare, CARDS))[1]["card"]["steps"]
    assert "длина трубки — нет в карте, положение — по чертежу" in blank[-1]["text"] and blank[-1]["tolerance"] == ""


@pytest.mark.parametrize("config_name", ["tube", "braid"])
def test_the_cut_piece_is_an_input_of_the_put_on_op_not_of_the_first_op_of_the_branch(config_name):
    document = build_etk(PVC_TUBED if config_name == "tube" else BRAIDED, CARDS)
    first = by_key(document, "insTermA1")
    put_on = by_key(document, "braidA1")
    piece = "Трубка ПВХ ТВ-50 8,0 черная 120 мм — 1 шт" if config_name == "tube" else "Оплётка XP-3 120 мм — 1 шт"
    assert piece not in [row["name"] for row in first["semis"]]
    assert [(row["name"], row["norm"], row["source"]) for row in put_on["semis"]][1:] == [(piece, "500", "ПФ 1.7")]
    assert put_on["semis"][0]["name"] == "Контакты установлены в разъём"
    # The other pieces (tubes, marks, wires) stay with the first op; the scheme's edges are untouched.
    assert [row["name"] for row in first["semis"]] == ["НВ4 0,5 красный, черный — 2 шт", "ТТК 8/2 — 1 шт", "Маркировка «5» — 1 шт"]
    source = PVC_TUBED if config_name == "tube" else BRAIDED
    assert document["build_config"]["route"] == source["route"]
    # «Принимает» of the put-on op names the previous op's product first, then the piece.
    from app.modules.techcards.etk_builder import _scheme_chain
    chain = _scheme_chain(source["ops"], source, [op["code"] for op in document["operations"]])
    assert chain[put_on["position"] - 1].previous == f"Контакты установлены в разъём; {piece}"
    assert chain[first["position"] - 1].previous.startswith("НВ4 0,5 красный, черный — 2 шт; ТТК 8/2 — 1 шт; Маркировка")
    # A branch whose put-on op is its first op keeps the piece there.
    after = by_key(document, "braidA2")
    assert after["semis"][1]["source"] == "ПФ 1.7"


def test_the_defects_of_a_pvc_tube_are_its_own_not_the_heat_shrink_ones():
    document = build_etk(PVC_TUBED, CARDS)
    for op in _ops(document)[1:]:  # the put-on ops; the cut keeps its card's list (STO 4.1 as the library has it)
        defects = op["card"]["defects"]
        assert not re.search(r"оплав|усадк|нагрев|термо|°", defects, re.IGNORECASE), defects
    on = _ops(document)[1]["card"]["defects"]
    assert "надрывы, проколы и заломы трубки" in on and "повреждение изоляции проводов" in on
    # The STO text a production library carries for INS_TUT is replaced, the braid keeps its card's own list.
    cards = [replace(card, defects="4.5.8 Оплавление оболочки кабеля до экрана или жилы") if card.code == "INS_TUT" else card
             for card in CARDS]
    assert "Оплавление" not in _ops(build_etk(PVC_TUBED, cards))[1]["card"]["defects"]
    assert _ops(build_etk(BRAIDED, CARDS))[1]["card"]["defects"] == kd_plain(next(c.defects for c in CARDS if c.code == "INS_BRAID"))


def test_a_hot_air_station_is_not_in_the_tools_of_a_tube():
    from app.modules.techcards.etk_builder import _sleeve_tools
    tooling = [{"section": "Инструмент", "number": "1", "name": "Термофен", "inventory_number": "", "program": "",
                "parameters": "", "norm": "", "unit": ""},
               {"section": "Инструмент", "number": "2", "name": "Пинцет", "inventory_number": "", "program": "",
                "parameters": "", "norm": "", "unit": ""}]
    _sleeve_tools(tooling, {"type": "insWrap", "wrapKind": "tube", "wrapCut": True})
    assert [(tool["number"], tool["name"]) for tool in tooling][:1] == [("1", "Пинцет")]
    assert not any("фен" in tool["name"].lower() for tool in _ops(build_etk(PVC_TUBED, CARDS))[1]["card"]["tooling"])


def test_braid_wording_is_unchanged_except_the_input_move():
    document = build_etk(BRAIDED, CARDS)
    ops = _ops(document)
    assert document["build_config"]["ops"] == BRAIDED["ops"] and document["build_config"]["route"] == BRAIDED["route"]
    # The card's words, «по КД» said by the card (etk_wording.kd_text): the braid length is the operation's own.
    library = [step.text for step in next(card for card in CARDS if card.code == "INS_BRAID").steps]
    texts = [step["text"] for step in ops[1]["card"]["steps"]]
    assert len(texts) == len(library) and not any("КД" in text for text in texts)
    assert [text for text in texts if text in library] == [text for text in library if "КД" not in text]
    assert any("длиной 120 мм" in text for text in texts) or not any("по длине участка" in text for text in library)
    assert ops[1]["card"]["defects"] == kd_plain(next(card.defects for card in CARDS if card.code == "INS_BRAID"))
