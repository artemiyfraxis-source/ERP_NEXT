"""«Терминалы» by connector series — the group of every row and its place, given with the list (REF-W20, walk 26.12.2026).

The series of the catalogue («База данных → Разъёмы», `techcards/connector_series.py`) are a list of the templates' right:
a person without it saw other groups in another order than the administrator. The server says the group with the rows
instead — the same for everybody who may read the list.

The rules are the screen's own (`frontend/src/terminalSeries.ts`: `terminalGroups`, `sortBySeries`; the tests of
both read `frontend/src/terminalGroupCases.json`):
1. the catalogue knows the contact's article → its series (of several — the one the row's «Серия» begins with);
2. else the series its neighbours of the same sheet series went to; else a catalogue series of the same maker by name;
3. else a series of its own by the «Серия» cell; no name in it — «Без серии», the last group.
The groups go by the makers in the catalogue's order, then by name (Latin before Cyrillic, numbers as numbers)."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from app.modules.references.search_text import search_key
from app.modules.references.technology import terminal_card

NO_SERIES = "Без серии"
_EMPTY = re.compile(r"^(?:[-–—]|н/д.*)$", re.IGNORECASE | re.DOTALL)
_LUG_CLASS = re.compile(r"^[А-ЯЁа-яё]+(?:-[А-ЯЁа-яё]+)?")
# The order of the signs in a name, as `localeCompare` puts them; digits, then Latin, then Cyrillic after them.
_SIGNS = "_-‐‑–—,;:!?./'\"()[]{}@*\\&#%`^+<=>|~$"


def _cell(card: Mapping[str, Any], name: str) -> str:
    text = str(card.get(name) or "").strip()
    return "" if _EMPTY.match(text) else text


def _sibling_key(series: str) -> str:
    lug = _LUG_CLASS.match(series)
    return f"ru:{lug[0].upper()}" if lug else f"sheet:{search_key(series)}" if series else ""


def _own_series(card: Mapping[str, Any]) -> tuple[str, str] | None:
    series, maker = _cell(card, "series"), _cell(card, "maker")
    lug = _LUG_CLASS.match(series)
    first = lug[0].upper() if lug else re.split(r"[,;]", series)[0].strip()
    if not first or not first[0].isalpha():
        return None
    return (f"{maker} {first}" if maker and not first.lower().startswith(maker.lower()) else first), maker


def _short_name(item: Mapping[str, Any]) -> str:
    title, maker = str(item["title"]), str(item.get("maker") or "")
    if maker and title.startswith(f"{maker} "):
        title = title[len(maker) + 1:]
    return search_key(re.split(r"[\s(]", title)[0])


def _by_prefix(candidates: Iterable[tuple[Mapping[str, Any], str]], card: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """The series whose short name begins the row's «Серия»; the longest wins («PHDR» — JST PHD, not JST PH)."""
    first = search_key(re.split(r"[,;]", _cell(card, "series"))[0])
    found = [(item, short) for item, short in candidates if first and len(short) >= 2 and first.startswith(short)]
    return max(found, key=lambda pair: len(pair[1]))[0] if found else None


def _natural(name: str) -> tuple:
    parts: list[tuple[int, int, str]] = []
    for piece in re.findall(r"\d+|\D", name.casefold().replace("ё", "е")):
        if piece.isdigit():
            parts.append((2, int(piece), ""))
        elif piece.isspace():
            parts.append((0, 0, ""))
        elif piece.isalpha():
            parts.append((4 if "а" <= piece <= "я" else 3, 0, piece))
        else:
            parts.append((1, _SIGNS.find(piece), piece))
    return tuple(parts)


def grouped(rows: Sequence[tuple[str, Mapping[str, Any], bool]], series: Sequence[Mapping[str, Any]]) -> dict[str, tuple[str, int]]:
    """[(row id, its contact card, archived)] over the catalogue `series` ({title, maker, terminals: [{article}]}) →
    row id → (group, its place from 0). An archived row takes its group and changes nobody's: it has no vote."""
    named = [(item, _short_name(item)) for item in series]
    by_article: dict[str, list[tuple[Mapping[str, Any], str]]] = {}
    for pair in named:
        for key in dict.fromkeys(search_key(terminal["article"]) for terminal in pair[0]["terminals"]):
            if key:
                by_article.setdefault(key, []).append(pair)
    groups: dict[str, tuple[str, str]] = {}
    votes: dict[str, dict[tuple[str, str], int]] = {}
    for row_id, card, archived in rows:
        found = by_article.get(search_key(_cell(card, "article")))
        if not found:
            continue
        item = found[0][0] if len(found) == 1 else _by_prefix(found, card) or found[0][0]
        groups[row_id] = group = (str(item["title"]), str(item.get("maker") or ""))
        if (key := _sibling_key(_cell(card, "series"))) and not archived:
            tally = votes.setdefault(key, {})
            tally[group] = tally.get(group, 0) + 1
    for row_id, card, _archived in rows:
        if row_id in groups:
            continue
        tally = votes.get(_sibling_key(_cell(card, "series")))
        maker = _cell(card, "maker").lower()
        if tally:
            groups[row_id] = max(tally, key=lambda group: tally[group])  # the first of equal ones
        elif maker and (item := _by_prefix((pair for pair in named if str(pair[0].get("maker") or "").lower() == maker), card)):
            groups[row_id] = (str(item["title"]), str(item.get("maker") or ""))
        else:
            groups[row_id] = _own_series(card) or (NO_SERIES, "")
    makers = list(dict.fromkeys(str(item.get("maker") or "") for item in series if item.get("maker")))
    # rows of one group may differ in the maker's spelling: the group stands where its first maker does
    ranks: dict[str, int] = {}
    for name, maker in groups.values():
        rank = makers.index(maker) if maker in makers else len(makers)
        ranks[name] = min(rank, ranks.get(name, rank))
    order = {name: place for place, name in enumerate(
        sorted(ranks, key=lambda name: (name == NO_SERIES, ranks[name], _natural(name), name)))}
    return {row_id: (name, order[name]) for row_id, (name, _maker) in groups.items()}


_CATALOGUE: dict[str, list[dict[str, Any]]] = {}  # the base's fingerprint → its series, of the last base read


def _catalogue(terminals: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The series of «Разъёмы» over the terminals and lugs of the base — what the groups need of them. It draws every
    housing (~0,6 s), so it is kept until a terminal changes."""
    from app.modules.techcards.connector_series import connector_series

    print_of = hashlib.sha256(json.dumps(terminals, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    if (kept := _CATALOGUE.get(print_of)) is None:
        kept = [{"title": item["title"], "maker": item.get("maker") or "",
                 "terminals": [{"article": terminal["article"]} for terminal in item["terminals"]]}
                for item in connector_series(terminals)]
        _CATALOGUE.clear()
        _CATALOGUE[print_of] = kept
    return kept


def terminal_groups(terminals: Sequence[tuple[str, Mapping[str, str], bool]], lugs: Iterable[Mapping[str, str]]) -> dict[str, tuple[str, int]]:
    """[(row id, fields, archived)] of «Терминалы» and the fields of «Наконечники» → `grouped`."""
    return grouped([(row_id, terminal_card(fields), archived) for row_id, fields, archived in terminals],
                   _catalogue([*(fields for _id, fields, _archived in terminals), *lugs]))
