"""How many pieces of each ПФ a product takes, read from the arrows of a ПФ scheme (PF-QTY, 12.12.2026).

The arrows of a scheme say two things at once: precedence (what waits for what) and quantity («N на изделие»).
Production sums per_unit over the consumers of a ПФ (`production.domain.unit_factors`). A generated or hand-drawn
scheme also draws the arrow that only carries the same piece on: 663К.2 КБ1 — the branch X2 into the splice and, once
more, into the assembly the splice goes into (a task of 4 asked for 8 branches). The links a task is launched with are
normalised here, before the kit shares; when unsure, today's number stays — the rule only ever removes a duplicate of
a carried piece (coordinator, review of #1434):

An arrow `u → v` leaves the quantity maths only when all hold:
1. its per_unit is exactly 1;
2. `u` is not a kit and has inputs of its own (a source gives later ПФ other pieces);
3. a bypass `u → w → … → v` exists whose arrows are all exactly 1;
4. it is the same piece: the arrow's item text (trimmed, case-insensitive) is empty, equals the name of `u`, or equals
   the item of the bypass's first arrow out of `u`. Arrows of one block with different item lists are a set split
   between consumers and are never dropped.

Every other arrow stays as drawn: a non-kit block with several consumers still sums over them (the technologist marks
it a kit when it is one set per product — `summed` names such blocks for a warning). Kit blocks keep their shares
(`set_shares`). Only the quantity maths: the scheme in `document.route` (arrows, item texts) is not rewritten. Pure;
any input terminates (cycles, self-arrows are left as drawn).
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_FLOOR, Decimal

Link = tuple[str, str, Decimal]

# A task stores per_unit with 6 places (production_operation_inputs.per_unit, Numeric(18, 6)).
SHARE_STEP = Decimal("0.000001")
ONE = Decimal(1)


@dataclass(frozen=True)
class Arrow:
    """An arrow of the scheme as drawn: from block, to block, pieces per product, its item text."""

    source: str
    target: str
    per_unit: Decimal = ONE
    item: str = ""


@dataclass(frozen=True)
class Carried:
    """A dropped arrow `source → target`: the piece already goes there through `via` (the bypass's first block)."""

    source: str
    via: str
    target: str
    item: str = ""


@dataclass(frozen=True)
class Demand:
    """The links a task is launched with, the arrows left out of the count and the non-kit blocks that still sum over
    two or more consumers (block, consumers)."""

    links: tuple[Link, ...]
    carried: tuple[Carried, ...] = ()
    summed: tuple[tuple[str, int], ...] = ()


def _text(value: object) -> str:
    return " ".join(str(value or "").split()).casefold()


def _reaches(outgoing: Mapping[str, Sequence[str]], start: str, goal: str) -> bool:
    """Is `goal` reachable from `start` along `outgoing` (`start` itself counts; visited set — a cycle never loops)."""
    seen = {start}
    stack = [start]
    while stack:
        key = stack.pop()
        if key == goal:
            return True
        for target in outgoing.get(key, ()):
            if target not in seen:
                seen.add(target)
                stack.append(target)
    return False


def carried_arrows(
    arrows: Sequence[Arrow], kits: Collection[str] = (), names: Mapping[str, str] | None = None,
) -> tuple[list[Arrow], list[Carried]]:
    """The arrows without those that only carry a piece along (rules 1–4 of the module), and the dropped ones. Arrows are
    checked one by one against what is left, so the bypass of a dropped arrow is never dropped with it."""
    names = names or {}
    kept = list(arrows)
    fed = {arrow.target for arrow in kept if arrow.source != arrow.target}
    dropped: list[Carried] = []
    index = 0
    while index < len(kept):
        arrow = kept[index]
        if (arrow.per_unit == ONE and arrow.source != arrow.target and arrow.source in fed
                and arrow.source not in kits):
            ones: dict[str, list[str]] = {}
            for number, other in enumerate(kept):
                if number != index and other.per_unit == ONE:
                    ones.setdefault(other.source, []).append(other.target)
            item = _text(arrow.item)
            any_first = not item or item == _text(names.get(arrow.source))
            via = next((
                first.target for number, first in enumerate(kept)
                if number != index and first.source == arrow.source and first.per_unit == ONE
                and first.target not in (arrow.source, arrow.target)
                and (any_first or _text(first.item) == item)
                and _reaches(ones, first.target, arrow.target)
            ), None)
            if via is not None:
                dropped.append(Carried(arrow.source, via, arrow.target, arrow.item))
                del kept[index]
                continue
        index += 1
    return kept, dropped


def set_shares(links: Sequence[Link], kits: Collection[str]) -> list[Link]:
    """A kit block (cut batches, tube cut, braid cut, marking — «Сложная сборка» 16.10) is made once per product, not
    once per consumer: unit_factors sums per_unit over the consumers, so a cut feeding 7 ПФ was planned ×7. Its arrows'
    per_unit become shares of one kit — Σ per_unit × the consumer's pieces per product = 1. Shares are cut to the 6
    places a task stores, always DOWN, so Σ share × pieces never exceeds 1 and the last consumer always finds enough in
    the kit's boxes (the remainder, under a millionth per piece, stays in the box; `need_top_down` snaps the kit's need
    to the whole run within its tolerance). When every consumer is one piece per product the shares add up to exactly 1
    (the remainder goes to the first arrows). Other arrows stay as drawn."""
    links = list(links)
    if not kits or not links:
        return links
    outgoing: dict[str, list[tuple[str, Decimal]]] = {}
    for source, target, per_unit in links:
        outgoing.setdefault(source, []).append((target, per_unit))
    factors: dict[str, Decimal] = {}

    def factor(key: str, path: frozenset[str]) -> Decimal:
        if key in kits:
            return ONE
        if key not in factors:
            targets = [(target, per_unit) for target, per_unit in outgoing.get(key, ()) if target not in path]
            factors[key] = sum(
                (per_unit * factor(target, path | {key}) for target, per_unit in targets), Decimal(0),
            ) if targets else ONE
        return factors[key]

    shares: dict[tuple[str, str], Decimal] = {}
    for kit in sorted(kits):
        own = [(target, per_unit, factor(target, frozenset({kit}))) for target, per_unit in outgoing.get(kit, ())]
        if not own:
            continue
        total = sum((per_unit * pieces for _, per_unit, pieces in own), Decimal(0))
        exact = [per_unit / total for _, per_unit, _ in own]
        micro = [(value / SHARE_STEP).to_integral_value(rounding=ROUND_FLOOR) for value in exact]
        if all(pieces == 1 for *_, pieces in own):
            left = int(ONE / SHARE_STEP - sum(micro, Decimal(0)))
            for index in sorted(range(len(own)), key=lambda index: micro[index] - exact[index] / SHARE_STEP)[:left]:
                micro[index] += 1
        for (target, _, _), value in zip(own, micro):
            shares[(kit, target)] = max(value * SHARE_STEP, SHARE_STEP)
    return [(source, target, shares.get((source, target), per_unit)) for source, target, per_unit in links]


def demand_links(
    arrows: Sequence[Arrow], kits: Collection[str] = (), names: Mapping[str, str] | None = None,
) -> Demand:
    """The links a task is launched with: carried arrows dropped, then the kit shares; the order of the remaining links
    is kept. `names` — block key → its name (rule 4)."""
    kits = set(kits)
    kept, carried = carried_arrows(arrows, kits, names)
    links = set_shares([(arrow.source, arrow.target, arrow.per_unit) for arrow in kept], kits)
    consumers: dict[str, list[Decimal]] = {}
    for arrow in kept:
        if arrow.source != arrow.target:
            consumers.setdefault(arrow.source, []).append(arrow.per_unit)
    summed = tuple((key, len(values)) for key, values in consumers.items()
                   if key not in kits and len(values) >= 2 and all(value == ONE for value in values))
    return Demand(tuple(links), tuple(carried), summed)


def pieces_per_product(links: Sequence[Link], blocks: Collection[str] = ()) -> dict[str, Decimal]:
    """Pieces of every block per ONE finished product, over the links of `demand_links` — the same sum a launched task
    reads back (`production.domain.unit_factors`: Σ over consumers of per_unit × the consumer's pieces; a block nobody
    consumes — the product — is 1). `blocks` adds blocks that have no link at all (a lone block is 1). Cycles are cut
    per path."""
    consumers: dict[str, list[tuple[str, Decimal]]] = {}
    for source, target, per_unit in links:
        consumers.setdefault(source, []).append((target, per_unit))
    factors: dict[str, Decimal] = {}
    step = SHARE_STEP * max(1, len(links))  # share_tolerance of one product: 0,000001 per arrow

    def factor(key: str, path: frozenset[str]) -> Decimal:
        if key not in factors:
            targets = [(target, per_unit, factor(target, path | {key})) for target, per_unit in consumers.get(key, ())
                       if target not in path]
            value = sum((per_unit * wanted for _, per_unit, wanted in targets), Decimal(0)) if targets else ONE
            # Kit shares are cut down to 6 places (0,333333 × 3): snap to the whole piece within the tolerance of
            # production.domain.need_top_down / snap_whole (line 395) — scale = the product (1) or the largest consumer.
            nearest = value.to_integral_value()
            scale = max([ONE, *(wanted for _, _, wanted in targets)])
            factors[key] = nearest if nearest >= 1 and abs(value - nearest) <= step * scale else value
        return factors[key]

    for key in [*consumers, *blocks]:
        factor(key, frozenset())
    return factors
