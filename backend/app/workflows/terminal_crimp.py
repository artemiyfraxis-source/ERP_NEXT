"""Crimp height and pull force of a БД.ТЕР terminal as the series view shows them (canonical text, one pull column)."""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from app.modules.references.technology import CrimpLine, crimp_lines, normalize_crimp_text


def _range(low: str, high: str) -> str:
    return low if not high or low == high else high if not low else f"{low}–{high}"


def _text(lines: Iterable[tuple[str, str]]) -> str:
    return "; ".join(f"{label}: {value}" if label else value for label, value in lines)


def crimp_display(height: object, pull_min: object, pull_max: object, insulation: object = None) -> dict[str, str]:
    """`crimp_height`, `ins_crimp_height` and `pull_force` in the canonical text of `normalize_crimp_text`. Pull
    force «от»/«до» become one range («50–70», or per AWG «24 AWG: 29,3–35»); a «(15 Н)» written inside a height
    profile becomes its pull force when the sheet has no pull columns for that row. What a cell gives several wires in one contact
    stands after what is one wire's, under its own words — «22+22 AWG: 44,1–50», «Сдвоенный провод:; 22 AWG: 44–50»: the cells are
    divided as the norm divides them (`crimp_lines`), and a force of two wires never becomes the end of one wire's range."""
    return {**_conductor_and_pull(height, pull_min, pull_max), "ins_crimp_height": normalize_crimp_text(insulation)}


def _conductor_and_pull(height: object, pull_min: object, pull_max: object) -> dict[str, str]:
    low, high = crimp_lines(pull_min), crimp_lines(pull_max)
    if any(low) or any(high):
        return {"crimp_height": normalize_crimp_text(height), "pull_force": _text(line for sides in zip(low, high) for line in _merged(*sides))}
    sides = crimp_lines(height)
    noted = [line for side in sides if any(line.force for line in side) for line in side]
    if noted:
        return {"crimp_height": _text((line.label, line.value) for side in sides for line in side),
                "pull_force": _text((line.label, line.value if line.words else line.force) for line in noted if line.words or line.force)}
    return {"crimp_height": normalize_crimp_text(height), "pull_force": ""}


def _merged(low: Sequence[CrimpLine], high: Sequence[CrimpLine]) -> list[tuple[str, str]]:
    """The lines of the «от» and the «до» cell for the same wires as one list. An entry meets the one of its label that stands under the
    same words, the k-th the k-th; what only one of the cells has stands alone, its words said again where others stand between."""
    upper: dict[tuple[tuple[str, ...], str], list[CrimpLine]] = {}
    for line in high:
        if not line.words:
            upper.setdefault((line.under, line.label), []).append(line)
    shown: list[tuple[str, str]] = []
    said, under = set(), ()
    for line in low:
        met = [] if line.words else upper.get((line.under, line.label), [])
        shown.append((line.label, _range(line.value, met.pop(0).value) if met else line.value))
        if line.words:
            under = (*line.under, line.value)
            said.add(under)
    alone = {id(line) for lines in upper.values() for line in lines}
    for line in high:
        if (*line.under, line.value) in said if line.words else id(line) not in alone:
            continue
        shown += [("", words) for words in line.under] if line.under != under else []
        shown.append((line.label, line.value))
        under = (*line.under, line.value) if line.words else line.under
    return shown
