"""Crimp height and pull force of a БД.ТЕР terminal as the series view shows them (canonical text, one pull column)."""

from __future__ import annotations

from app.modules.references.technology import CrimpEntry, normalize_crimp_text, one_wire_gap, read_crimp_cell


def _label(entry: CrimpEntry) -> str:
    """The size of an entry in one spelling: «24 AWG», «28–24 AWG», «18 AWG (0,75 мм²)», «0,35–0,5 мм²»."""
    span = lambda ends: "–".join(dict.fromkeys(str(end).replace(".", ",") for end in ends))  # noqa: E731
    mm2 = f"{span(entry.mm2)} мм²" if entry.mm2 else ""
    return f"{span(entry.awg)} AWG" + (f" ({mm2})" if mm2 else "") if entry.awg else mm2


def _range(low: str, high: str) -> str:
    return low if not high or low == high else high if not low else f"{low}–{high}"


def crimp_display(height: object, pull_min: object, pull_max: object, insulation: object = None) -> dict[str, str]:
    """`crimp_height`, `ins_crimp_height` and `pull_force` in the canonical text of `normalize_crimp_text`. Pull
    force «от»/«до» become one range («50–70», or per AWG «24 AWG: 29,3–35»); a «(15 Н)» written inside a height
    profile becomes its pull force when the sheet has no pull columns for that row. A contact whose cells are not for one
    wire (`one_wire_gap`): `crimp_gap` says why, and each cell is its whole text — nothing of it is told apart by size."""
    insulation_text = {"ins_crimp_height": normalize_crimp_text(insulation)}
    if gap := one_wire_gap(height, pull_min, pull_max):
        low, high = normalize_crimp_text(pull_min), normalize_crimp_text(pull_max)
        return {"crimp_height": normalize_crimp_text(height), "pull_force": f"от: {low}; до: {high}" if low and high and low != high else low or high, **insulation_text, "crimp_gap": gap}
    return {**_conductor_and_pull(height, pull_min, pull_max), **insulation_text}


def _conductor_and_pull(height: object, pull_min: object, pull_max: object) -> dict[str, str]:
    crimp = normalize_crimp_text(height)
    low, high = normalize_crimp_text(pull_min), normalize_crimp_text(pull_max)
    lows, highs = ([entry for entry in read_crimp_cell(cell, True).entries if entry.listed] for cell in (low, high))
    if lows or highs:
        by_size = {(entry.awg, entry.mm2): entry for entry in highs}
        lines = []
        for entry in lows:
            top = by_size.pop((entry.awg, entry.mm2), None)
            lines.append(f"{_label(entry)}: {_range(entry.value, top.value if top else '') or '—'}")
        lines += [f"{_label(entry)}: {entry.value or '—'}" for entry in by_size.values()]
        return {"crimp_height": crimp, "pull_force": "; ".join(lines)}
    pull = _range(low, high)
    heights = [entry for entry in read_crimp_cell(crimp).entries if entry.listed]
    if not pull and any(entry.pull_force for entry in heights):
        return {
            "crimp_height": "; ".join(f"{_label(entry)}: {entry.value or '—'}" for entry in heights),
            "pull_force": "; ".join(f"{_label(entry)}: {entry.pull_force}" for entry in heights if entry.pull_force),
        }
    return {"crimp_height": crimp, "pull_force": pull}
