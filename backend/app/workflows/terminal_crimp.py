"""Crimp height and pull force of a БД.ТЕР terminal as the series view shows them (canonical text, one pull column)."""

from __future__ import annotations

from collections.abc import Iterable

from app.modules.references.technology import crimp_lines, normalize_crimp_text


def _range(low: str, high: str) -> str:
    return low if not high or low == high else high if not low else f"{low}–{high}"


def _text(lines: Iterable[tuple[str, str]]) -> str:
    return "; ".join(f"{label}: {value}" if label else value for label, value in lines)


def crimp_display(height: object, pull_min: object, pull_max: object, insulation: object = None) -> dict[str, str]:
    """`crimp_height`, `ins_crimp_height` and `pull_force` in the canonical text of `normalize_crimp_text`. Pull
    force «от»/«до» become one range («50–70», or per AWG «24 AWG: 29,3–35»); a «(15 Н)» written inside a height
    profile becomes its pull force when the sheet has no pull columns for that row. An entry for several wires in one contact
    keeps its label — «22+22 AWG: 44,1–50» (review of #1622)."""
    return {**_conductor_and_pull(height, pull_min, pull_max), "ins_crimp_height": normalize_crimp_text(insulation)}


def _conductor_and_pull(height: object, pull_min: object, pull_max: object) -> dict[str, str]:
    crimp = normalize_crimp_text(height)
    low, high = crimp_lines(pull_min), crimp_lines(pull_max)
    if low or high:
        upper: dict[str, list[str]] = {}
        for label, value, _note in high:
            upper.setdefault(label, []).append(value)
        # The k-th entry of a label meets the k-th: «22 AWG» may stand once for one wire and once under «Сдвоенный провод:».
        lines = [(label, _range(value, upper[label].pop(0) if upper.get(label) else "")) for label, value, _note in low]
        lines += [(label, value) for label, values in upper.items() for value in values]
        return {"crimp_height": crimp, "pull_force": _text(lines)}
    lines = crimp_lines(height)
    if any(force for _label, _value, force in lines):
        return {"crimp_height": _text((label, value) for label, value, _force in lines),
                "pull_force": _text((label, force) for label, _value, force in lines if force)}
    return {"crimp_height": crimp, "pull_force": ""}
