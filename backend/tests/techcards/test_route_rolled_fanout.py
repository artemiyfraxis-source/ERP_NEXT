"""The scheme's time «на изделие» and «штук на изделие» follow the quantity maths of a launch (PF-QTY 12.12): an arrow
that only carries the same piece along does not count its block's upstream twice; every other shape sums as before."""

from decimal import Decimal

from app.modules.production.launchable import _route_blocks
from app.modules.techcards.domain.route import RouteOp, parse_route, route_json, route_totals

MINUTES = {1: Decimal(10), 2: Decimal(20), 3: Decimal(30), 4: Decimal(40)}


def _scheme(keys, edges, *, kits=(), final=None):
    ops = [RouteOp(position, name=f"Блок {key}") for position, key in enumerate(keys, start=1)]
    blocks = [{"key": key, "name": f"Блок {key}", "ops": [position], "final": key == (final or keys[-1]),
               **({"kit": True} if key in kits else {})} for position, key in enumerate(keys, start=1)]
    raw = {"source": "manual", "blocks": blocks,
           "edges": [{"from": a, "to": b, **({"per_unit": n} if n is not None else {})} for a, b, n in edges]}
    return raw, ops


def _served(keys, edges, **options):
    raw, ops = _scheme(keys, edges, **options)
    route = parse_route(raw, ops, "Изделие", manual=True)
    shown = route_json(route, route_totals(route, MINUTES, Decimal(1)))
    return raw, {block["key"]: block for block in shown["blocks"]}, shown


def _launch_factors(raw, keys):
    """Pieces per product the launch asks, summed over its links the way production.unit_factors does."""
    count = len(keys)
    blocks, problem, demand = _route_blocks(raw, count, [[str(i + 1)] for i in range(count)])
    assert blocks is not None, problem
    consumers: dict[str, list[tuple[str, Decimal]]] = {}
    for link in demand.links:
        consumers.setdefault(link[0], []).append((link[1], link[2]))

    def factor(key):
        return sum((n * factor(t) for t, n in consumers[key]), Decimal(0)) if key in consumers else Decimal(1)

    return {key: factor(key) for key in keys}


def test_a_carried_arrow_is_not_counted_twice():
    # 663К.2: the branch X (made from the cut C) goes into the splice and, once more, into the assembly the splice goes into.
    edges = [("C", "X", 1), ("X", "S", 1), ("X", "F", 1), ("S", "F", 1)]
    raw, blocks, shown = _served(["C", "X", "S", "F"], edges)
    assert blocks["F"]["rolled_minutes"] == 100  # 10 + 20 + 30 + 40, the branch once
    assert blocks["F"]["rolled_minutes"] == sum(MINUTES[i] * blocks[k]["per_product"] for i, k in enumerate("CXSF", 1))
    assert {key: block["per_product"] for key, block in blocks.items()} == {"C": 1, "X": 1, "S": 1, "F": 1}
    assert blocks["F"]["inputs"] == 2 and blocks["S"]["inputs"] == 1  # the drawn arrows stay
    assert len(shown["edges"]) == 4
    assert {key: Decimal(str(block["per_product"])) for key, block in blocks.items()} == _launch_factors(raw, "CXSF")


def test_a_source_block_with_two_consumers_is_not_a_carried_arrow():
    # X has no inputs: its arrow into F is a different piece than the one into S; the rule leaves it, the sum stays.
    edges = [("X", "S", 1), ("X", "F", 1), ("S", "F", 1)]
    raw, blocks, _ = _served(["X", "S", "F"], edges)
    assert blocks["X"]["per_product"] == 2 and blocks["F"]["rolled_minutes"] == 10 * 2 + 20 + 30
    assert {key: Decimal(str(block["per_product"])) for key, block in blocks.items()} == _launch_factors(raw, "XSF")


def test_a_diamond_without_a_carried_arrow_sums_as_before():
    # S feeds two different blocks, both feed F: two pieces of S per product (the technologist marks a kit otherwise).
    edges = [("S", "A", 1), ("S", "B", 1), ("A", "F", 1), ("B", "F", 1)]
    raw, blocks, _ = _served(["S", "A", "B", "F"], edges)
    assert blocks["F"]["rolled_minutes"] == 10 * 2 + 20 + 30 + 40
    assert blocks["S"]["per_product"] == 2
    assert {key: Decimal(str(block["per_product"])) for key, block in blocks.items()} == _launch_factors(raw, "SABF")


def test_a_kit_is_one_set_per_product():
    edges = [("K", "A", 1), ("K", "B", 1), ("A", "F", 1), ("B", "F", 1)]
    raw, blocks, _ = _served(["K", "A", "B", "F"], edges, kits={"K"})
    assert blocks["K"]["per_product"] == 1
    assert blocks["F"]["rolled_minutes"] == 10 + 20 + 30 + 40
    assert {key: Decimal(str(block["per_product"])) for key, block in blocks.items()} == _launch_factors(raw, "KABF")


def test_an_explicit_multiplier_stays_and_multiplies():
    edges = [("A", "B", 2), ("B", "F", 3)]
    raw, blocks, _ = _served(["A", "B", "F"], edges)
    assert blocks["A"]["per_product"] == 6 and blocks["B"]["per_product"] == 3 and blocks["F"]["per_product"] == 1
    assert blocks["F"]["rolled_minutes"] == 10 * 6 + 20 * 3 + 30
    assert {key: Decimal(str(block["per_product"])) for key, block in blocks.items()} == _launch_factors(raw, "ABF")


def test_a_carried_arrow_next_to_a_multiplier_keeps_the_multiplier():
    # the ×2 arrow is not exactly 1: it is not dropped, the diamond sums.
    edges = [("C", "X", 1), ("X", "S", 1), ("X", "F", 2), ("S", "F", 1)]
    raw, blocks, _ = _served(["C", "X", "S", "F"], edges)
    assert blocks["X"]["per_product"] == 3 and blocks["C"]["per_product"] == 3
    assert blocks["F"]["rolled_minutes"] == 10 * 3 + 20 * 3 + 30 + 40


def test_a_chain_and_a_lone_block_are_plain():
    _, blocks, _ = _served(["A", "B", "F"], [("A", "B", None), ("B", "F", None)])
    assert blocks["F"]["rolled_minutes"] == 60 and all(block["per_product"] == 1 for block in blocks.values())
    _, blocks, _ = _served(["F"], [])
    assert blocks["F"]["per_product"] == 1 and blocks["F"]["rolled_minutes"] == 10


def test_per_product_is_a_plain_number_in_json():
    _, blocks, _ = _served(["X", "S", "F"], [("X", "S", None), ("S", "F", None)])
    assert all(isinstance(block["per_product"], (int, float)) for block in blocks.values())


import pytest  # noqa: E402


@pytest.mark.parametrize("consumers", [3, 6, 7])
def test_a_kit_with_many_consumers_is_exactly_one_piece(consumers):
    # Shares are cut down to 6 places (0,333333 × 3): the served number snaps to the whole piece like need_top_down.
    names = [f"c{number}" for number in range(consumers)]
    keys = ["K", *names, "F"]
    edges = [("K", name, 1) for name in names] + [(name, "F", 1) for name in names]
    raw, blocks, _ = _served(keys, edges, kits={"K"})
    assert blocks["K"]["per_product"] == 1 and isinstance(blocks["K"]["per_product"], int)
    assert all(block["per_product"] == 1 for block in blocks.values())
    unit = {key: Decimal(MINUTES.get(i, 0)) for i, key in enumerate(keys, start=1)}
    assert Decimal(str(blocks["F"]["rolled_minutes"])) == sum(unit.values())


def test_a_genuine_fraction_stays():
    _, blocks, _ = _served(["A", "B", "F"], [("A", "B", 1), ("B", "F", Decimal("0.5"))])
    assert blocks["B"]["per_product"] == 0.5 and blocks["A"]["per_product"] == 0.5


def test_a_kit_share_cut_down_to_six_places_snaps_to_one():
    # Three consumers of 3 pieces each: shares 0,111111 × 9 = 0,999999 before the snap.
    keys = ["K", "a", "b", "c", "F"]
    edges = [("K", name, 1) for name in "abc"] + [(name, "F", 3) for name in "abc"]
    raw, blocks, _ = _served(keys, edges, kits={"K"})
    assert blocks["K"]["per_product"] == 1
    assert blocks["a"]["per_product"] == 3
