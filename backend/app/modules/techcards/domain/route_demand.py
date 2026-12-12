"""How many pieces of each ПФ a product takes, read from the arrows of a ПФ scheme (PF-QTY, 12.12.2026).

The arrows of a scheme say two things at once: precedence (what waits for what) and quantity («N на изделие»).
Production sums per_unit over the consumers of a ПФ (`production.domain.unit_factors`), so a ПФ drawn into two
consumers was made twice per product: 663К.2 КБ1 — the branch X2 into the splice and on into the assembly (a task of 4
asked for 8), 708К.5 КБ1 — one set of marked wires split between three connectors (×3), the demo 708К.2 КБ1 — a splice
into two branches (40 → 80). The links a task is launched with are normalised here, before the kit shares:

1. An arrow `u → v` at exactly 1 per product from a block that has inputs of its own (not a source, not a kit) is
   dropped when another way `u → … → v` exists: it carries the same piece along (the branch goes into the splice and
   the splice into the assembly), the piece is counted once, on its way.
2. A block left with two or more arrows, all at exactly 1, is one set per product split between its consumers — the
   same maths as a kit («Сложная сборка» 16.10): Σ share × the consumer's pieces per product = 1.
3. An arrow with an explicit per_unit other than 1 stays as drawn, and so does every block that has one; kit blocks
   keep their handling (their arrows are never dropped).

Only the quantity maths: the scheme in `document.route` (its arrows and their item texts) is not rewritten. A source
block (cut wires, marks) keeps its direct arrows — what it gives straight to a later ПФ are other pieces, and rule 2
already makes them one set. Pure; any input terminates (cycles, self-arrows, unknown blocks are left as drawn).
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal

Link = tuple[str, str, Decimal]

# A task stores per_unit with 6 places (production_operation_inputs.per_unit, Numeric(18, 6)).
SHARE_STEP = Decimal("0.000001")
ONE = Decimal(1)


def _reaches(outgoing: dict[str, list[str]], start: str, goal: str) -> bool:
    """Is `goal` reachable from `start` along `outgoing` (visited set: a cycle never loops)."""
    seen = {start}
    stack = [start]
    while stack:
        for target in outgoing.get(stack.pop(), ()):
            if target == goal:
                return True
            if target not in seen:
                seen.add(target)
                stack.append(target)
    return False


def carried_links(links: Sequence[Link], kits: Collection[str] = ()) -> list[Link]:
    """Rule 1: the links without the arrows that only carry a piece along. An arrow `u → v` at exactly 1 from a block
    with inputs (not a kit) goes when `v` is still reachable from `u` without it. The arrows are checked one by one
    against what is left, so reachability never changes (on a cycle-free scheme this is its transitive reduction of
    such arrows; a cycle keeps at least one way)."""
    kept = list(links)
    fed = {target for source, target, _ in kept if source != target}
    index = 0
    while index < len(kept):
        source, target, per_unit = kept[index]
        if per_unit == ONE and source != target and source in fed and source not in kits:
            outgoing: dict[str, list[str]] = {}
            for number, (start, end, _) in enumerate(kept):
                if number != index:
                    outgoing.setdefault(start, []).append(end)
            if _reaches(outgoing, source, target):
                del kept[index]
                continue
        index += 1
    return kept


def one_set_blocks(links: Iterable[Link], kits: Collection[str] = ()) -> set[str]:
    """Rule 2: blocks (not kits) with two or more outgoing arrows, every one at exactly 1 — one set per product."""
    outgoing: dict[str, list[Decimal]] = {}
    for source, _, per_unit in links:
        outgoing.setdefault(source, []).append(per_unit)
    return {key for key, values in outgoing.items()
            if key not in kits and len(values) >= 2 and all(value == ONE for value in values)}


def set_shares(links: Sequence[Link], sets: Collection[str]) -> list[Link]:
    """A set block (a kit — cut batches, tube cut, braid cut, marking — or a block of rule 2) is made once per product,
    not once per consumer: unit_factors sums per_unit over the consumers, so a cut feeding 7 ПФ was planned ×7. Its
    arrows' per_unit become shares of one set — Σ per_unit × the consumer's pieces per product = 1. Shares are cut to
    the 6 places a task stores; when every consumer is one piece per product they add up to exactly 1 (the remainder
    goes to the first arrows). Other arrows stay as drawn."""
    links = list(links)
    if not sets or not links:
        return links
    outgoing: dict[str, list[tuple[str, Decimal]]] = {}
    for source, target, per_unit in links:
        outgoing.setdefault(source, []).append((target, per_unit))
    factors: dict[str, Decimal] = {}

    def factor(key: str, path: frozenset[str]) -> Decimal:
        if key in sets:
            return ONE
        if key not in factors:
            targets = [(target, per_unit) for target, per_unit in outgoing.get(key, ()) if target not in path]
            factors[key] = sum(
                (per_unit * factor(target, path | {key}) for target, per_unit in targets), Decimal(0),
            ) if targets else ONE
        return factors[key]

    shares: dict[tuple[str, str], Decimal] = {}
    for kit in sorted(sets):
        own = [(target, per_unit, factor(target, frozenset({kit}))) for target, per_unit in outgoing.get(kit, ())]
        if not own:
            continue
        total = sum((per_unit * pieces for _, per_unit, pieces in own), Decimal(0))
        exact = [per_unit / total for _, per_unit, _ in own]
        if all(pieces == 1 for *_, pieces in own):
            micro = [(value / SHARE_STEP).to_integral_value(rounding=ROUND_FLOOR) for value in exact]
            left = int(ONE / SHARE_STEP - sum(micro, Decimal(0)))
            for index in sorted(range(len(own)), key=lambda index: micro[index] - exact[index] / SHARE_STEP)[:left]:
                micro[index] += 1
            values = [value * SHARE_STEP for value in micro]
        else:
            values = [value.quantize(SHARE_STEP, rounding=ROUND_HALF_UP) for value in exact]
        for (target, _, _), value in zip(own, values):
            shares[(kit, target)] = max(value, SHARE_STEP)
    return [(source, target, shares.get((source, target), per_unit)) for source, target, per_unit in links]


def demand_links(links: Sequence[Link], kits: Collection[str] = ()) -> list[Link]:
    """The links a task is launched with: rule 1 (carried arrows dropped), then shares of every kit and every block of
    rule 2. `links` — (source block, target block, per_unit) as drawn; the order of the remaining links is kept."""
    kits = set(kits)
    kept = carried_links(links, kits)
    return set_shares(kept, kits | one_set_blocks(kept, kits))
