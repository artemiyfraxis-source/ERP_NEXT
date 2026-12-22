"""Where the builder writes a value into a template's line (`etk_fills`, #1568 round 9): the places are found by running the builder's
own functions, so these tests hold the one thing that is written down — the inputs of those functions and the functions themselves."""

from __future__ import annotations

import ast
from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
import re
from typing import Any

import pytest

from app.modules.techcards import etk_builder, etk_fills
from app.modules.techcards.etk_builder import TEMPLATE_LINE, build_etk, traced_lines
from app.modules.techcards.etk_fills import builder_fills, lost_fill
from app.modules.techcards.operation_cards import normalize_record_edit, parse_operation_library

from .test_etk_end_letters import GOLDEN, _golden_input, _library_operation, _refused, _saved_card, _tick
from .test_etk_golden import CARDS

ROOT = Path(__file__).resolve().parents[2]
LIBRARY = parse_operation_library(json.loads((ROOT / "data" / "techcard-library.json").read_text(encoding="utf-8"))["templates"])
_WRITTEN = ("text", "tolerance", "name", "program", "parameters", "norm", "unit", "inventory_number")


PACKAGE = ROOT / "app" / "modules" / "techcards"


def _tree(module: str) -> ast.Module:
    return ast.parse((PACKAGE / f"{module.replace('.', '/')}.py").read_text(encoding="utf-8"))


def _functions(module: str) -> dict[str, ast.FunctionDef]:
    """The functions and methods of a module of the package."""
    tree = _tree(module)
    owners = [tree, *(node for node in tree.body if isinstance(node, ast.ClassDef))]
    return {node.name: node for owner in owners for node in owner.body if isinstance(node, ast.FunctionDef)}


def _reached() -> list[str]:
    """The builder and every module of the package it takes anything from, however far."""
    seen: list[str] = []
    left = ["etk_builder"]
    while left:
        module = left.pop()
        if module in seen or not (PACKAGE / f"{module.replace('.', '/')}.py").exists():
            continue
        seen.append(module)
        for node in ast.walk(_tree(module)):
            if isinstance(node, ast.ImportFrom) and node.level == 1:
                left += [node.module] if node.module else [name.name for name in node.names]
    return seen


def _keys(function: ast.FunctionDef, names: set[str]) -> set[str]:
    """The constant keys read from the mappings `names` in a function."""
    found = set()
    for node in ast.walk(function):
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id in names and isinstance(node.slice, ast.Constant):
            found.add(node.slice.value)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get" and isinstance(node.func.value, ast.Name) \
                and node.func.value.id in names and node.args and isinstance(node.args[0], ast.Constant):
            found.add(node.args[0].value)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in {"_value", "_side", "_calculated_notes"} and len(node.args) > 1 \
                and isinstance(node.args[0], ast.Name) and node.args[0].id in names and isinstance(node.args[1], ast.Constant):
            found.add(node.args[1].value)
    return {key for key in found if isinstance(key, str)}


# Fields of an operation that change WORDS of a card, never bring a value into it.
WORDS_ONLY = {
    "coax": "«по КД» → «по размерам сторон в этой карте»", "coaxB": "то же", "coaxStripSides": "с двух сторон → только со стороны",
    "coaxParts": "порядок деталей на стороне с прижимным экраном", "coaxFakraPrep": "порядок деталей FAKRA",
    "coaxProtectiveHeat": "трубка поверх этикетки", "coaxCoverOver": "что под трубкой", "collet": "контакт без пайки", "crimpedPin": "контакт обжат",
    "compression": "без матрицы HEX", "coaxVswrControl": "объём контроля — только вместе с нормой КСВН", "noTooling": "строк оснастки нет",
    "machine": "выбранный станок встаёт своей строкой вместо строк шаблона", "crimpHeightNote": "примечание к высоте", "pullForceNote": "примечание к усилию",
}


def test_every_value_a_card_is_filled_with_is_tried():
    """A new `fields[…]` in the filling of a card fails here until it is tried (`_FIELD_VALUES`) or named as words only."""
    functions = _functions("etk_builder")
    fields = _keys(functions["_resolve_card"], {"fields"}) | _keys(functions["_calculated_notes"], {"fields"})
    tried = {key for values, _ in etk_fills._FIELD_VALUES.values() for key in values}
    assert fields - tried - WORDS_ONLY.keys() == set() and WORDS_ONLY.keys() & tried == set()
    control = _keys(functions["_control_tolerance"], {"control"}) | {
        node.elts[0].value for node in ast.walk(functions["_control_tolerance"]) if isinstance(node, ast.Tuple) and node.elts
        and isinstance(node.elts[0], ast.Constant) and isinstance(node.elts[0].value, str)}
    written = _keys(functions["_coax_control_values"], {"values"})
    assert (control | written) - {key for _, values in etk_fills._FIELD_VALUES.values() for key in values} == set()
    words = {key for name, function in _functions("etk_wording").items() for key in _keys(function, {"values"})}
    assert words - etk_fills._WORDING_VALUES.keys() == {"_said", "tubesOn", "marks"}  # no value: said once, «надеты», «по меткам»
    assert etk_fills._ONLY_ON.keys() <= etk_fills._FIELD_VALUES.keys()


def _read_by_name(function: ast.FunctionDef, mapping: str) -> set[str]:
    """`mapping[name]` / `mapping.get(name)` with the key in a variable — which keys, the reader has to say (`BY_NAME`)."""
    return {ast.unparse(node) for node in ast.walk(function) if (
        isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id == mapping and not isinstance(node.slice, ast.Constant)) or (
        isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get" and isinstance(node.func.value, ast.Name)
        and node.func.value.id == mapping and node.args and not isinstance(node.args[0], ast.Constant))}


BY_NAME = {("_resolve_card", "fields"): {"fields[key]", "fields.get(key)"},  # «coax» / «coaxB»: the strip sizes, words only
           ("_control_tolerance", "control"): {"control.get(key)", "control[key]"}}  # the names in its own tuple, read above


def test_a_value_read_by_a_name_in_a_variable_is_known():
    for (name, mapping), known in BY_NAME.items():
        assert _read_by_name(_functions("etk_builder")[name], mapping) == known, name
    loops = [node for node in ast.walk(_functions("etk_builder")["_resolve_card"]) if isinstance(node, ast.comprehension) and ast.unparse(node.target) == "key"]
    assert {ast.unparse(node.iter) for node in loops} == {"('coax', 'coaxB')", "('l1', 'l2', 'l3')"}


# What the functions tried through an operation (`_OPERATIONS`) read of it: a new key is looked at before it is written down here.
OPERATION_KEYS = {
    "_long_tube_card_steps": {"wrapLen"}, "_trunk_gap": {"trunkGap"}, "_tube_cut_tolerance": {"type", "cutTolerance"},
    "_hood_steps": {"type", "hoodSplit", "braidContacts", "hoodPlain"}, "_shape_steps": {"type", "hoodSplit", "braidContacts", "hoodPlain"},
    "_shield_bundle": {"type", "shieldBundle"},
    "_typed_operation": {"type", "side", "templateId", "opKey", "label", "markMaterial", "parts", "dependsOn"},
}


@pytest.mark.parametrize("name", OPERATION_KEYS)
def test_what_a_filling_function_reads_of_the_operation_is_known(name):
    assert _keys(_functions("etk_builder")[name], {"op"}) == OPERATION_KEYS[name]


# Every function the builder can reach that writes a field of a card's line, and why the ones that are not tried bring no value of the
# product into a template's line.
_NO_LINE = "rows of the kit, the wires, the results, the ends or the scheme — no line of a card"
WRITERS = {
    "etk_builder": {
        **dict.fromkeys(("_resolve_card", "_long_tube_card_steps", "_tube_cut_tolerance", "_hood_steps", "_shape_steps"), "tried"),
        "_tubes_on_numbers": "a mark the wording puts, not the template", "_mark_fit_steps": "fixed words", "_xt90_no_vice": "fixed words",
        "_linked_tool": "the equipment card's name and number now — of the machine, not of the product",
        "_machine_tooling": "the chosen machine is a line of its own", "_typed_operation": "names, whole builder's lines, the label tape",
        "_manual_generator_operation": "the card's name", "_build_manual": "the card's name",
        **dict.fromkeys(("_mark_rows", "_connections", "coax_sketch_fields", "_fields", "_crimp_ends", "_short_shrink_op", "_physical_topology", "_scheme_chain",
                         "_filled_chain", "_rework_config", "_ordered_physical_config", "_with_otk_control"), _NO_LINE)},
    "etk_wording": {"apply_card": "tried", "_each_text": "letters"},
    "etk_heat_shrink": {"apply_requirement_steps": "tried (`is_requirement_step`)"},
    "domain.route": dict.fromkeys(("route_json", "_sum_rows", "pf_documents"), _NO_LINE),
}


def _writes_a_line(node: ast.AST) -> bool:
    """`{**step, "text": …}`, `step["text"] = …` whatever stands before the bracket, `step[key] = …`, `step.update(text=…)`,
    `dict(step, text=…)`."""
    def named(key: ast.AST | None) -> bool:
        return isinstance(key, ast.Constant) and key.value in _WRITTEN
    if isinstance(node, ast.Dict):
        return None in node.keys and any(named(key) for key in node.keys)
    if isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
        targets = [target for target in (node.targets if isinstance(node, ast.Assign) else [node.target]) if isinstance(target, ast.Subscript)]
        return any(named(target.slice) or isinstance(target.slice, ast.Name) and re.search(r"step|tool|line", ast.unparse(target.value)) for target in targets)
    return isinstance(node, ast.Call) and any(word.arg in _WRITTEN for word in node.keywords) and (
        isinstance(node.func, ast.Attribute) and node.func.attr == "update" or isinstance(node.func, ast.Name) and node.func.id == "dict")


def test_every_function_that_writes_a_line_is_known():
    found = {module: {name for name, function in _functions(module).items() if any(_writes_a_line(node) for node in ast.walk(function))}
             for module in _reached()}
    assert {module: names for module, names in found.items() if names} == {module: set(names) for module, names in WRITERS.items()}


@pytest.mark.parametrize("line", ['step["text"] = "1"', 'steps[at]["text"] = "1"', 'item["tolerance"] += "1"', 'card["steps"][0]["text"] = "1"',
                                  'step = {**step, "text": "1"}', 'step = dict(step, text="1")', 'step.update(tolerance="1")', "step[key] = '1'"])
def test_the_guard_sees_every_way_a_line_is_written(line):
    assert any(_writes_a_line(node) for node in ast.walk(ast.parse(line)))


def _payload_cards() -> list[Any]:
    """The cut cards of a multicore cable, loaded to production by their own script — in no library of the repository."""
    from dataclasses import replace
    folder = ROOT.parent / "docs" / "data" / "operation-cards-etk-pass-1222"
    base = next(card for card in LIBRARY if card.code == "CUT_COAX+2strip")
    return [replace(base.with_edit(normalize_record_edit(item["record"]), changed_at=datetime(2026, 12, 22), changed_by=""), source_id=item["code"], code=item["code"])
            for item in json.loads((folder / "payload.json").read_text(encoding="utf-8"))]


@pytest.mark.parametrize("card", [*_payload_cards(), *(card for card in LIBRARY if card.code.startswith("CUT_"))], ids=lambda card: card.code)
def test_the_test_cut_of_every_cut_card_is_known_without_the_operation(card):
    """From «Ручная сборка» the type is only `libraryOp`: the code alone has to say that the builder puts its tolerance there. A new
    cut card is taken for a wire's until it is named a tube's."""
    empty = {place for place, step in enumerate(card.steps) if re.search(r"тестовый\s*рез", step.text, re.IGNORECASE) and step.tolerance.strip() in ("", "-", "—")}
    found = {place for _, place, key, name in builder_fills(card) if (key, name) == ("tolerance", "допуск реза")}
    tube = card.code.startswith(("CUT_TUT", "CUT_NEYLON", "CUT_ПМЛ", "CUT_гофра"))
    assert found == (set() if tube else empty)
    assert not card.code.startswith("CUT_CABLE") or len(found) == 2


def test_a_tolerance_typed_into_the_test_cut_of_a_cable_card_is_refused():
    [_, two] = _payload_cards()
    config = {"mode": "manual", "projectNo": "П", "assemblyIndex": "КБ1", "assemblyName": "Ж", "partQty": 10, "ops": [
        {"type": "libraryOp", "templateId": two.source_id, "opNum": two.code, "label": two.name, "qty": 1, "tPrep": "60", "tOp": "5"}]}
    card = _saved_card(config, [two])
    places = sorted(place for _, place, _, name in builder_fills(two) if name == "допуск реза")
    assert len(places) == 2
    for place in places:
        _refused(card, [two], two.code, lambda op: op["card"]["steps"][place].update(tolerance="±2 мм"), f"^Допуск шага {place + 1} заполняется")


def _everything(kind: str) -> dict[str, Any]:
    wire = {"name": "ПВ3", "art": "ПВ3", "qty": 1, "length": 100}
    return {"type": kind, "wires": [wire], "ep": {"termArt": "T"}, "strip": {"a": True, "lenA": "5"}, "stripSides": ["A"], "side": "A", "units": 1,
            "connColor": {"color": "красный"}, "tutParts": [{"art": "ТУТ", "len": 20, "qty": 1}]}


def test_the_operations_that_bring_a_value_are_the_builders():
    """The types of `_ONLY_ON` are what `_fields` itself does over an operation with everything in it."""
    kinds = {node.value for node in ast.walk(_tree("etk_builder")) if isinstance(node, ast.Constant) and isinstance(node.value, str)
             and re.fullmatch(r"(?:coax[A-Z]|cut[A-Z]|ins[A-Z]|prs[A-Z]|solder[A-Z]|heat[A-Z])[A-Za-z]*|twist|tin|pot|lace|seal|splice", node.value)}
    end = {"article": "SMA", "contactDepth": "0,4", "pinType": "пайка"}
    config = {"partQty": 1, "wires": [{"name": "ПВ3", "art": "ПВ3", "qty": 1, "length": 100}], "coax": {
        "cableArt": "RG-316", "cableLength": 300, "sideA": end, "sideB": end, "tutLength": 20}}
    brings: dict[str, set[str]] = {"cutTolerance": set(), "contactDepth": set()}
    control: dict[str, set[str]] = {"cut": set(), "tubes": set(), "connColor": set()}
    for kind in sorted(kinds):
        try:
            op = _everything(kind)
            fields = etk_builder._fields(op, config)
            values = etk_builder._coax_control_values(op, config, fields)
        except (ValueError, KeyError, TypeError):
            continue
        for key in brings:
            brings[key] |= {kind} if fields.get(key) else set()
        for key in control:
            control[key] |= {kind} if values.get(key) else set()
    types = {name: set(only) for name, (only, _) in etk_fills._ONLY_ON.items()}
    assert (brings["cutTolerance"], brings["contactDepth"]) == (types["допуск реза"], types["заглубление контакта"])
    assert (control["cut"], control["tubes"], control["connColor"]) == (types["длина коаксиала"], types["отрезки ТУТ"], types["цвет разъёма"])


# Lines the builder puts whole in place of the template's: the shop's own words with the shop's own numbers, the same on every product.
SHOP_WORDS = ("Лента Vell VL-S641, 18 мм", "Убедиться, что прозрачная ТУТ закрывает")


def test_what_the_builder_writes_on_real_cards_is_among_the_places():
    """The other way round: over every recorded build, a number the template does not have standing in a template's line — its place
    is one of `builder_fills` (or the line says other words of the template, `WORDS_ONLY`)."""
    seen, missed = 0, set()
    for case in GOLDEN:
        config, cards, kwargs = _golden_input(case)
        by_id = {card.source_id: card for card in cards}
        with traced_lines():
            document = build_etk(deepcopy(config), cards, **kwargs)
        for op in document["operations"]:
            template = by_id.get(op.get("template_id"))
            if template is None or not op.get("card"):
                continue
            fills = {(part, place, key) for part, place, key, _ in builder_fills(template, op["type"])}
            for part, own in (("steps", template.steps), ("tooling", template.tooling)):
                for line in op["card"][part]:
                    place = line.get(TEMPLATE_LINE)
                    if place is None or place < 0:
                        continue
                    for key in _WRITTEN:
                        if key not in line:
                            continue
                        was = str(getattr(own[place], key, "") or "")
                        if set(re.findall(r"\d+(?:[.,]\d+)?", str(line[key]))) - set(re.findall(r"\d+(?:[.,]\d+)?", was)):
                            seen += 1
                            if (part, place, key) not in fills and not str(line[key]).startswith(SHOP_WORDS):
                                missed.add((op["type"], template.code, part, place, key, str(line[key])[:80], was[:60]))
    assert seen > 100 and missed == set(), missed


def _places(code: str, kind: str = "") -> dict[str, tuple[str, int, str]]:
    return {name: (part, place, key) for part, place, key, name in builder_fills(next(card for card in LIBRARY if card.code == code), kind)}


def test_the_places_of_the_crimp_and_coax_cards():
    assert _places("PRS_TERMINAL_hand") == {"высота обжима": ("steps", 3, "tolerance"), "усилие отрыва": ("steps", 4, "tolerance"),
                                            "аппликатор": ("tooling", 2, "program")}
    for code in ("PRS_TERMINAL_auto", "PRS_TERMINAL_double", "PRS_TERMINAL_multi", "PRS_НШВИ", "PRS_ТМЛ", "PRS_HKИ/НВИ/РПИ", "CUT_WIRE+1crimp"):
        assert {"высота обжима", "усилие отрыва"} <= _places(code).keys(), code
    assert {"длина реза", "длина коаксиала", "допуск реза"} <= _places("CUT_COAX+2strip").keys()
    # The test cut of a tube, the program of a press for a cap: nothing of the builder's there — honest template work.
    for code in ("CUT_TUT_short", "CUT_TUT_long", "CUT_NEYLON", "CUT_ПМЛ", "CUT_гофра"):
        assert "допуск реза" not in _places(code) and "допуск реза" in _places(code, "cutWire"), code
    for code in ("PRS_IDC", "PRS_CAP", "PRS_COPPER"):
        assert "аппликатор" not in _places(code), code
    # A fill of the card's own operation counts whatever the code of the card.
    assert "заглубление контакта" in _places("INS_CAP", "coaxHousing") and "заглубление контакта" not in _places("INS_CAP")


@pytest.mark.parametrize(("code", "place", "field", "value"), [
    ("PRS_TERMINAL_hand", 3, "tolerance", "1,05 мм"), ("PRS_TERMINAL_hand", 4, "tolerance", "60 Н"), ("CUT_COAX+2strip", 1, "text", None)])
def test_a_value_typed_where_the_builder_puts_it_is_refused(code, place, field, value):
    """«Ручная сборка», an operation «из библиотеки»: no terminal, no cut — the place looks empty, or word for word."""
    card, cards = _library_operation(code, lambda item: item)
    shown = card.document["operations"][0]["card"]["steps"][place]
    assert value is None or shown[field] == ""
    said = f"^{'Допуск шага' if field == 'tolerance' else 'Шаг'} {place + 1} заполняется значениями этого изделия"
    _refused(card, cards, code, lambda op: op["card"]["steps"][place].update({field: value or shown[field].replace("общую длину реза", "длину реза 320 мм")}), said)
    _refused(card, cards, code, lambda op: op["card"]["steps"].pop(place), f"шага? {place + 1} заполняется|^Шаг {place + 1} заполняется")


def test_the_words_a_value_is_found_by_cannot_be_edited_away():
    """«Проверить высоту опрессовки … (datasheet)» rewritten without the word: every other card would lose its crimp height."""
    card, cards = _library_operation("PRS_TERMINAL_hand", lambda item: item)
    template = next(item for item in cards if item.code == "PRS_TERMINAL_hand")
    said = "^По словам, которые вы изменили, сборщик находит, куда поставить значение изделия .высота обжима."
    _refused(card, cards, template.code, lambda op: op["card"]["steps"][3].update(text="Проверить обжим по образцу."), said)
    edit = _tick(card, cards, template.code, lambda op: op["card"]["steps"][3].update(text=op["card"]["steps"][3]["text"] + " Микрометром."))
    assert edit.steps[3].text == template.steps[3].text + " Микрометром."
    assert lost_fill(template, template) == ""


def test_the_places_do_not_depend_on_the_letters_of_the_build():
    from app.modules.techcards.etk_wording import end_letters
    builder_fills.cache_clear()  # the places are kept by the template alone: whichever build asked first
    plain = {card.source_id: builder_fills(card) for card in (*LIBRARY, *CARDS)}
    builder_fills.cache_clear()
    with end_letters("АБ"):
        assert {card.source_id: builder_fills(card) for card in (*LIBRARY, *CARDS)} == plain
    builder_fills.cache_clear()


def test_a_coax_cut_by_the_wire_card_keeps_its_length_there():
    """No CUT_COAX_auto in the library — the coax is cut by CUT_WIRE_auto: «Lрез …» goes into the check of the cut lengths, so from
    the card of a plain wire that tolerance is not the technologist's either."""
    from dataclasses import replace

    def change(item: Any) -> Any:
        return replace(item, steps=(*item.steps[:-1], replace(item.steps[-1], kind="Контроль", text="Проверить длину отрезков рулеткой.", tolerance="-")))
    card, cards = _library_operation("CUT_WIRE_auto", change)
    last = len(card.document["operations"][0]["card"]["steps"]) - 1
    assert ("steps", last, "tolerance", "длина коаксиала") in builder_fills(next(item for item in cards if item.code == "CUT_WIRE_auto"))
    _refused(card, cards, "CUT_WIRE_auto", lambda op: op["card"]["steps"][last].update(tolerance="Lрез 320 мм"),
             f"^Допуск шага {last + 1} заполняется значениями этого изделия")


def test_the_test_cut_of_a_tube_takes_an_edit():
    card, cards = _library_operation("CUT_TUT_short", lambda item: item)
    steps = card.document["operations"][0]["card"]["steps"]
    place = next(index for index, step in enumerate(steps) if "тестовый рез" in step["text"].lower())
    assert steps[place]["tolerance"] == ""
    edit = _tick(card, cards, "CUT_TUT_short", lambda op: op["card"]["steps"][place].update(tolerance="3 отрезка"))
    assert edit.steps[place].tolerance == "3 отрезка"
