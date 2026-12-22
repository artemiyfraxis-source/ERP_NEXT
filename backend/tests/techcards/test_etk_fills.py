"""Where the builder writes a value into a template's line (`etk_fills`, #1568 round 9): the places are found by running the builder's
own functions, so these tests hold the one thing that is written down — the inputs of those functions and the functions themselves."""

from __future__ import annotations

import ast
from copy import deepcopy
import json
from pathlib import Path
import re
from typing import Any

import pytest

from app.modules.techcards import etk_builder, etk_fills, etk_heat_shrink, etk_marking, etk_wording
from app.modules.techcards.etk_builder import TEMPLATE_LINE, build_etk, traced_lines
from app.modules.techcards.etk_fills import builder_fills, lost_fill
from app.modules.techcards.operation_cards import parse_operation_library

from .test_etk_end_letters import GOLDEN, _golden_input, _library_operation, _refused, _tick
from .test_etk_golden import CARDS

ROOT = Path(__file__).resolve().parents[2]
LIBRARY = parse_operation_library(json.loads((ROOT / "data" / "techcard-library.json").read_text(encoding="utf-8"))["templates"])
_WRITTEN = ("text", "tolerance", "name", "program", "parameters", "norm", "unit", "inventory_number")


def _functions(module: Any) -> dict[str, ast.FunctionDef]:
    tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
    return {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}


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
    functions = _functions(etk_builder)
    fields = _keys(functions["_resolve_card"], {"fields"}) | _keys(functions["_calculated_notes"], {"fields"})
    tried = {key for values, _ in etk_fills._FIELD_VALUES.values() for key in values}
    assert fields - tried - WORDS_ONLY.keys() == set() and WORDS_ONLY.keys() & tried == set()
    control = _keys(functions["_control_tolerance"], {"control"}) | {
        node.elts[0].value for node in ast.walk(functions["_control_tolerance"]) if isinstance(node, ast.Tuple) and node.elts
        and isinstance(node.elts[0], ast.Constant) and isinstance(node.elts[0].value, str)}
    written = _keys(functions["_coax_control_values"], {"values"})
    assert (control | written) - {key for _, values in etk_fills._FIELD_VALUES.values() for key in values} == set()
    words = {key for name, function in _functions(etk_wording).items() for key in _keys(function, {"values"})}
    assert words - etk_fills._WORDING_VALUES.keys() == {"_said", "tubesOn", "marks"}  # no value: said once, «надеты», «по меткам»
    assert etk_fills._ONLY_ON.keys() <= etk_fills._FIELD_VALUES.keys()


# The functions that write into a step or a tooling line, and why the ones that are not tried bring no value into a template's line.
WRITERS = {
    "etk_builder": {
        "_resolve_card": "tried", "_control_tolerance": "tried", "_long_tube_card_steps": "tried", "_tube_cut_tolerance": "tried",
        "_hood_steps": "tried", "_shape_steps": "tried", "_tubes_on_numbers": "a mark the wording puts, not the template",
        "_mark_fit_steps": "fixed words", "_xt90_no_vice": "fixed words",
        "_linked_tool": "the equipment card's name and number now — of the machine, not of the product",
        "_machine_tooling": "the chosen machine is a line of its own", "_typed_operation": "names, whole builder's lines, the label tape",
    },
    "etk_wording": {"apply_card": "tried", "_each_text": "letters"},
    "etk_heat_shrink": {"apply_requirement_steps": "tried (`is_requirement_step`)", "refresh_override": "the kept hand edit"},
    "etk_marking": {},
}


def _writers(module: Any) -> set[str]:
    found = set()
    for name, function in _functions(module).items():
        for node in ast.walk(function):
            spread = isinstance(node, ast.Dict) and any(
                key is None and re.match(r"(step|tool|line)s?\b", ast.unparse(value)) for key, value in zip(node.keys, node.values)) and any(isinstance(key, ast.Constant) and key.value in _WRITTEN for key in node.keys)
            assigned = isinstance(node, (ast.Assign, ast.AugAssign)) and any(
                isinstance(target, ast.Subscript) and isinstance(target.slice, ast.Constant) and target.slice.value in _WRITTEN
                and isinstance(target.value, ast.Name) and target.value.id in {"step", "tool", "row", "line", "label_stock"}
                for target in (node.targets if isinstance(node, ast.Assign) else [node.target]))
            updated = isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "update" \
                and any(word.arg in ("text", "tolerance", "program", "parameters") for word in node.keywords)
            if spread or assigned or updated:
                found.add(name)
    return found


@pytest.mark.parametrize("module", [etk_builder, etk_wording, etk_heat_shrink, etk_marking], ids=lambda item: item.__name__.rsplit(".", 1)[-1])
def test_every_function_that_writes_a_line_is_known(module):
    known = WRITERS[module.__name__.rsplit(".", 1)[-1]]
    assert _writers(module) - known.keys() == set()
    assert known.keys() <= _functions(module).keys()  # a renamed function is looked at again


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
