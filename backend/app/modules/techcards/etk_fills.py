"""Where the builder writes a value of the product into a template's own line — asked by «Сохранить также в шаблон» (#1568, round 9).

A card does not always show it: a crimp height goes into the check's tolerance only when the terminal has one, and a card of
«Ручная сборка» has no values at all — the place looks empty, or word for word as in the template. A value typed there would
stand on every card of the template, and the builder would no longer put each card's own.

There is no list of places here. The places are found by the builder itself: its own filling functions are run over the template
with a value given (`_VALUE`), and wherever that value comes out is a place of the builder. What is listed is the INPUTS a fill
takes (`_FIELD_VALUES`, `_WORDING_VALUES`, `_OPERATIONS`); `tests/techcards/test_etk_fills.py` reads the builder's source and fails
when a filling function takes an input or a function writes a card line that is not known here."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping
from copy import deepcopy
from functools import lru_cache
import re
from typing import Any

from . import etk_builder as builder
from .etk_heat_shrink import is_requirement_step
from .etk_wording import apply_card
from .operation_cards import OperationCardTemplate

_VALUE = "90909"  # reads as a text, a length and a count; no template has it

# {a name: (the fields of an operation, its control values)} — one run of `etk_builder._resolve_card` each.
_FIELD_VALUES: dict[str, tuple[dict[str, Any], dict[str, str]]] = {
    "шаг свивки": ({"twist": {"pitch": _VALUE, "pairs": ""}}, {}), "провода свивки": ({"twist": {"pitch": "", "pairs": _VALUE}}, {}),
    "длина реза": ({"lengthKd": _VALUE}, {}), "допуск реза": ({"cutTolerance": _VALUE}, {}),
    "высота обжима": ({"crimpHeight": _VALUE}, {}), "усилие отрыва": ({"pullForce": _VALUE}, {}),
    "расчётная высота обжима": ({"crimpEnds": [{"section": _VALUE, "crimpHeight": _VALUE, "crimpHeightNote": "расчёт"}]}, {}),
    "аппликатор": ({"applicator": _VALUE}, {}), "аппликатор станка": ({"applicator": _VALUE, "cutCrimp": True}, {}),
    "HEX": ({"crimpHex": [{"side": "А", "connector": "", "hex": _VALUE}]}, {}),
    "HEX одного конца": ({"crimpHex": [{"side": "А", "connector": "", "hex": _VALUE}, {"side": "Б", "connector": "", "hex": ""}]}, {}),
    "заглубление контакта": ({"contactDepth": _VALUE}, {}),
    "норма КСВН": ({"coaxVswrNorm": {"bandMhz": [1, int(_VALUE)], "vswrMax": _VALUE, "source": "customer"}}, {}),
    "длина коаксиала": ({}, {"cut": _VALUE}), "оплётка HFM": ({}, {"hfm": _VALUE}), "отрезки ТУТ": ({}, {"tubes": _VALUE}),
    "цвет разъёма": ({}, {"connColor": _VALUE}),
}
# The operations that bring a value (`etk_builder._fields`, `_coax_control_values`) and the cards the generator puts them on: a fill
# is looked for there, and on the card of such an operation whatever its code. An operation «из библиотеки» says nothing but the code,
# so the codes are named by what they are NOT: a new cut or press card belongs to the wire until it is named a tube's or a cap's — a
# forgotten one refuses an edit, never lets a value into the template. The tube cuts have a «тестовый рез» too, but no tolerance of
# their own to fill it with. Fills not named here find their line by words no other card has.
_CUTS = (frozenset(builder.CUT_TYPES) | {"coaxCut"}, re.compile(r"^CUT_(?!TUT|NEYLON|ПМЛ|гофра)", re.IGNORECASE))
_NOT_A_TERMINAL = r"(?!IDC|CAP|COPPER|FAKRA|HFM|MHF|\w*coax)"
_CRIMPS = (builder.CRIMP_TYPES, re.compile(rf"^PRS_{_NOT_A_TERMINAL}|^CUT_.*crimp", re.IGNORECASE))
_ONLY_ON: dict[str, tuple[frozenset[str], re.Pattern[str]]] = {
    "допуск реза": _CUTS, "высота обжима": _CRIMPS, "усилие отрыва": _CRIMPS, "расчётная высота обжима": _CRIMPS,
    "аппликатор": (builder.CRIMP_TYPES - {"cutWireCrimp"}, re.compile(rf"^PRS_{_NOT_A_TERMINAL}", re.IGNORECASE)),
    "аппликатор станка": (frozenset({"cutWireCrimp"}), re.compile(r"^CUT_.*crimp", re.IGNORECASE)),
    "заглубление контакта": (frozenset({"coaxHousing"}), re.compile(r"^INS_housing_COAX", re.IGNORECASE)),
    # A coax without its own cut card is cut by the wire's (tcGenLogic.ts: CUT_COAX_auto, else CUT_WIRE_auto).
    "длина коаксиала": (frozenset({"coaxCut"}), re.compile(r"^CUT_(?:COAX|WIRE_auto)", re.IGNORECASE)),
    "оплётка HFM": (frozenset({"coaxCut"}), re.compile(r"^CUT_COAX", re.IGNORECASE)),
    "отрезки ТУТ": (frozenset({"coaxInsTut"}), re.compile(r"^INS_(?:TUT|MARK_LABEL)", re.IGNORECASE)),
    "цвет разъёма": (frozenset({"coaxConnColor"}), re.compile(r"^MARK_CONN", re.IGNORECASE)),
}
# What `etk_wording.apply_card` says instead of «по КД».
_WORDING_VALUES = {name: _VALUE for name in ("cut", "stripA", "stripB", "strip", "core", "wrap", "tubes", "housing", "contacts")}
# Operations whose own functions write into the template's lines after the card is filled.
_OPERATIONS: dict[str, tuple[Callable[[list[dict[str, Any]], Mapping[str, Any]], Any], dict[str, Any]]] = {
    "длина длинной трубки": (lambda steps, op: builder._long_tube_card_steps(op, steps), {"wrapLen": _VALUE}),
    "место длинной трубки": (lambda steps, op: builder._long_tube_card_steps(op, steps), {"trunkGap": {"A": _VALUE, "B": _VALUE}}),
    "длина отрезков трубки": (lambda steps, op: builder._tube_cut_tolerance(steps, op), {"type": "cutTut", "wrapLen": _VALUE}),
    "контакты оплёток": (lambda steps, op: builder._hood_steps({}, steps, op), {"type": "insHousing", "braidContacts": _VALUE}),
    "контакты сборки экранов": (lambda steps, op: _shape(steps, op), {"type": "solderConn", "shieldBundle": {"contacts": _VALUE, "method": _VALUE}}),
}


def _shape(steps: list[dict[str, Any]], op: Mapping[str, Any]) -> list[dict[str, Any]]:
    card = {"steps": steps, "tooling": [], "defects": ""}
    builder._shape_steps(card, op)
    return card["steps"]


@lru_cache(maxsize=512)
def builder_fills(card: OperationCardTemplate, kind: str = "") -> frozenset[tuple[str, int, str, str]]:
    """{(part, the line's place in the template, its field, what the builder writes there)}. `kind` — the type of the operation the
    card stands on: a fill of that operation counts whatever the card's code."""
    found: set[tuple[str, int, str, str]] = set()

    def note(name: str, built: Mapping[str, Any]) -> None:
        for part in ("steps", "tooling"):
            for line in built.get(part) or []:
                place = line.get(builder.TEMPLATE_LINE)
                if place is not None and place >= 0:
                    found.update((part, place, key, name) for key, text in line.items() if isinstance(text, str) and _VALUE in text)

    with builder.traced_lines():
        for name, (fields, control) in _FIELD_VALUES.items():
            types, codes = _ONLY_ON.get(name, (frozenset(), None))
            if codes is None or kind in types or codes.search(card.code):
                note(name, builder._resolve_card(card, {}, deepcopy(fields), {}, None, control or None))
        marks = {mark: _VALUE for mark in (*builder.BUILDER_MARKS, builder.VSWR_TORQUE, builder.VSWR_TORQUE_LEGACY)}
        note("метка", builder._resolve_card(card, marks, {}, {}))
        plain = builder._resolve_card(card, {}, {}, {})
        note("по КД", apply_card(deepcopy(plain), {}, _WORDING_VALUES) or {})
        for name, (write, op) in _OPERATIONS.items():
            steps = deepcopy(plain["steps"])
            note(name, {"steps": write(steps, op) or steps})
    for place, step in enumerate(card.steps):
        if is_requirement_step(step.text, step.tolerance):
            found.update(("steps", place, key, "температура усадки") for key in ("text", "tolerance"))
    return frozenset(found)


def lost_fill(before: OperationCardTemplate, after: OperationCardTemplate, kind: str = "") -> str:
    """What the builder wrote into the cards of `before` and has no place for in `after` — the words it finds the place by were
    edited away; "" — nothing."""
    had, has = (Counter(name for *_, name in builder_fills(card, kind)) for card in (before, after))
    return next((name for name in sorted(had) if had[name] > has[name]), "")
