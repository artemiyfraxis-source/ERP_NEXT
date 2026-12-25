"""«3–4 мм» of a USB cable's cores (owner 26.10) and the cutting machine: the generator's own builds of the two cards where
the cutting machine strips those cores — the rotor machine switched off, a separate wire on the same connector — go through
the sheet builder, both cutting parsers and the strip nominal of ОБ.019. A range there left the queue row at «нет в ЭТК:
длина зачистки» and the machine setup without a number.

The cards are the ones the generator builds: frontend/src/tcGenUsbStripRange.test.tsx keeps the fixture equal to its output."""

from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path

import pytest

from app.modules.production.cutting import cutting_recipes, recipe_for_operation
from app.modules.production.cutting_queue import cut_values
from app.modules.production.launchable import launch_operations, launch_route
from app.modules.techcards.etk_builder import build_etk
from app.workflows.ob019_setup import WIRE_CUTS, group_nominal
from tests.techcards.test_etk_coax_fakra import _fresh_cards

FIXTURE = json.loads((Path(__file__).resolve().parents[3] / "frontend" / "src" / "__fixtures__" / "usbStripCut.json")
                     .read_text(encoding="utf-8"))


def _issued(config: dict) -> dict:
    config = {**deepcopy(config), "projectNo": "П-1"}
    document = build_etk(config, _fresh_cards(config))
    for op in document["operations"]:
        op["card"]["tooling"] = [{"section": "Оборудование", "inventory_number": "ОБ.1", "name": "Станок"}]
    return document


def _cuts(config: dict) -> tuple[list[dict], list[dict]]:
    """(the operator's queue values, the lines of the combined task) of every cut of the card."""
    document = _issued(config)
    operations = launch_operations(launch_route(document).steps, 10)
    recipes, refused = cutting_recipes("П-1", "ЦАР", document, operations)
    assert refused == []
    queue = [values for operation in operations if (values := cut_values(document, operation)) is not None]
    return queue, [line for recipe in recipes for line in recipe.row["lines"]]


@pytest.mark.parametrize("card, stripped", [
    ("rotorOff", {"Кабель USB 4x0,1": ("4", "4")}),
    ("mixedWire", {"Кабель USB 4x0,1": ("15", "10"), "МГТФ 0,12 красный": ("4", "4")}),
])
def test_the_cutting_machine_gets_one_strip_length_of_a_usb_card(card, stripped):
    queue, lines = _cuts(FIXTURE[card])

    assert {line["art"]: (line["strip_a"]["length_mm"], line["strip_b"]["length_mm"]) for line in lines} == stripped
    assert [line["warnings"] for line in lines] == [[] for _ in stripped]
    assert [(values["sides"]["A"]["value"], values["sides"]["B"]["value"]) for values in queue] == [stripped["Кабель USB 4x0,1"]]
    assert not [text for values in queue for text in values["warnings"] if "длина зачистки" in text]


def test_a_card_built_with_the_range_in_the_cut_gives_the_same_number():
    """A card issued before the generator sent one number: the larger of its range (owner 07.12, test_cutting_strip_range.py)."""
    config = deepcopy(FIXTURE["mixedWire"])
    wire = next(op for op in config["ops"] if op["type"] == "cutWireStrip" and op["strip"]["lenA"] == "4")
    wire["strip"].update(lenA="3–4", lenB="3–4")

    _queue, lines = _cuts(config)

    assert [(line["strip_a"]["length_mm"], line["strip_b"]["length_mm"], line["warnings"]) for line in lines if line["art"] == "МГТФ 0,12 красный"] == [("4", "4", [])]


def _nominal(recipe: dict) -> tuple[Decimal | None, Decimal | None]:
    """What «Наладка оборудования» and the transfer to ОБ.019 take as the strip of sides А and Б."""
    nominal = group_nominal(recipe)
    return nominal.strip_front_mm, nominal.strip_back_mm


@pytest.mark.parametrize("card, stripped", [("rotorOff", [("4", "4")]), ("mixedWire", [("15", "10"), ("4", "4")])])
def test_ob019_gets_the_strip_nominal_of_every_wire_cut(card, stripped):
    cuts = [op for op in _issued(FIXTURE[card])["operations"] if op["type"] in WIRE_CUTS]

    assert [_nominal({"cable": "", "operations": [op]}) for op in cuts] == [(Decimal(a), Decimal(b)) for a, b in stripped]
    # The same cut with the range left in it: no number for the machine.
    cuts[-1]["fields"]["strip"].update(lenA="3–4", lenB="3–4")
    assert _nominal({"cable": "", "operations": [cuts[-1]]}) == (None, None)


def test_ob019_reads_it_from_the_cutting_group_of_the_card():
    """The whole way: a card that names the strip mode makes its own cutting group, and the setup reads that group."""
    document = _issued(FIXTURE["rotorOff"])
    document["operations"][0]["fields"]["strip"].update(modeA="full", modeB="full")
    operations = launch_operations(launch_route(document).steps, 10)

    recipe, reason = recipe_for_operation("П-1", "ЦАР", document, operations, operations[0].id, version=2)

    assert reason == ""
    assert _nominal(recipe.snapshot) == (Decimal(4), Decimal(4))
