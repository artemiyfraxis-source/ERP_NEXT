"""Одно написание серии коннекторов: «FAKRA» и «Fakra» — одна серия (ВАЦ «Своя сборка»)."""

from __future__ import annotations

from collections import Counter
from typing import Iterable


def _key(name: str) -> str:
    return " ".join(str(name or "").split()).casefold()


def canonical_series(names: Iterable[str]) -> dict[str, str]:
    """{написание: общее написание}: самое частое; при равенстве - в верхнем регистре (аббревиатуры), затем по алфавиту."""
    groups: dict[str, Counter] = {}
    for name in names:
        text = " ".join(str(name or "").split())
        if text:
            groups.setdefault(_key(text), Counter())[text] += 1
    mapping: dict[str, str] = {}
    for counts in groups.values():
        best = sorted(counts, key=lambda text: (-counts[text], not text.isupper(), text))[0]
        for text in counts:
            mapping[text] = best
    return mapping


def unify_series(entries: list[dict]) -> None:
    """Приводит `series` у всех записей к одному написанию на серию (на месте)."""
    mapping = canonical_series(entry.get("series", "") for entry in entries)
    for entry in entries:
        text = " ".join(str(entry.get("series") or "").split())
        if text:
            entry["series"] = mapping[text]
