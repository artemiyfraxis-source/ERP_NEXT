"""A wire of a card finds its row of the cable bases (БД.ПРОВ and the cable lists) — 13.12.2026, ETK review of 130
issued cards: most «нет в карте» for a wire's Ø were a row the reader did not FIND, because the card and the reference
write the same mark differently («ПВВС 4x0,35мм, черный» / «ПВВС 4×0,35», «Силиконовый 30AWG черный» / «Силиконовый
провод 30AWG»).

The readers first look a wire up as before (`domain.cable_key`: case, spaces, hyphens; the longest leading words); only
what that misses goes through `WireMarks`:
  * one normalisation of a mark for both sides of the comparison (`mark_words`): case and «ё», the three multiplication
    signs between numbers (Latin «x», Cyrillic «х», «×»), the decimal comma and dot, a unit «мм» / «мм2» / «мм²» right
    after a number, punctuation; spaces and hyphens do not count (as in `cable_key`);
  * a colour at the end of the card's name («…, черный») is split off (`core_colors.is_wire_name_colour` — the wire palette)
    and picks the row of that colour where a mark has a row per colour (`domain.pick_wire_row`);
  * a LEADING generic noun («Кабель RG316», «Провод ПВВС 4х0,35») is not part of the mark: `GENERIC_LEADING_NOUNS`, a closed
    list, dropped on both sides before the comparison (14.12.2026: the generator used to find «Кабель CCCU-4G…» by substring);
  * the listed synonyms of the TYPE word (`TYPE_SYNONYMS`) — never a fuzzy or substring match;
  * a normalised name that is the mark of two different rows finds nothing (ambiguous);
  * no match, but rows whose marks have the card's words in order plus more words, or whose mark leads the card's name («ParLan Patch U/UTP Cat5e 4x2x0,60»
    vs «… Cat5e PVC 4х2х0,60») — those marks are returned as `similar`: never their values (another sheath may exist),
    the ETK warns so that a person fixes the name.
No reference data is written or invented here."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
import re
from typing import Any

from .core_colors import is_wire_name_colour, wire_colour_name
from .domain import cable_key

# The type word of a wire written in several ways for ONE wire (each entry: the pattern over the lowered name, the
# reference's spelling, why). Keep it short; an entry only where the reference itself shows the names are one thing.
TYPE_SYNONYMS: tuple[tuple[re.Pattern[str], str], ...] = (
    # БД.ПРОВ names the silicone wires «Силиконовый провод NNAWG» (a row per AWG and colour, 8–30 AWG); cards write
    # «Силиконовый 30AWG черный», «Силикон 28AWG красный» — the same wire, only the type word is short. The AWG stays
    # part of the mark, so 30 AWG never meets 28 AWG.
    (re.compile(r"^силикон(?:овый)?(?:\s+провод)?\s+(?=\d+\s*awg\b)"), "силиконовый провод "),
)

# A generic noun at the very START of a name that only says what kind of thing it is: «Кабель RG316» is the mark «RG316».
# Closed list — add a word only where the reference shows a real need (БД.ПРОВ marks start with «Кабель» / «Провод» / «Шнур»
# only as such a noun). Whole words: «Кабель-канал», «Проводник» are not on it; a name that is only the noun keeps it.
GENERIC_LEADING_NOUNS = frozenset({"кабель", "провод", "шнур"})

_MULTIPLY = re.compile(r"(?<=\d)\s*[xх×]\s*(?=\d)")
_DECIMAL_DOT = re.compile(r"(?<=\d)\.(?=\d)")
_UNIT = re.compile(r"(?<=\d)\s*мм(?:2|²)?(?!\w)")
_PUNCTUATION = re.compile(r"(?<!\d)[,;.:]|[,;.:](?!\d)")


def mark_words(text: object) -> tuple[str, ...]:
    """The words of a wire mark in the one normalised spelling both sides are compared in: «ПВВС 4x0,35мм,» and
    «пввс 4×0,35» → («пввс», «4x0,35»); hyphens inside a word dropped, as `cable_key` drops them."""
    parts = str(text or "").casefold().replace("ё", "е").split()
    if len(parts) > 1 and parts[0].rstrip(",;.:") in GENERIC_LEADING_NOUNS:
        parts = parts[1:]
    value = " ".join(parts)
    for pattern, spelling in TYPE_SYNONYMS:
        value = pattern.sub(spelling, value)
    value = _MULTIPLY.sub("x", value)
    value = _DECIMAL_DOT.sub(",", value)
    value = _UNIT.sub("", value)
    value = _PUNCTUATION.sub(" ", value)
    return tuple(word for word in (item.replace("-", "") for item in value.split()) if word)


def mark_key(text: object) -> str:
    """`mark_words` as one key (spaces do not count): «Силикон 30 AWG» and «Силиконовый провод 30AWG» → one key."""
    return "".join(mark_words(text))


def split_colour(label: object) -> tuple[str, str]:
    """(mark, colour) of a card's wire name: «ПВВС 4x0,35мм, черный» → («ПВВС 4x0,35мм», «черный»); the colour is the
    last one or two words when they are a colour of the wire palette and something is left before them."""
    words = str(label or "").split()
    for count in (2, 1):
        if len(words) > count:
            tail = " ".join(words[-count:]).strip(" ,;")
            if is_wire_name_colour(tail):
                return " ".join(words[:-count]).rstrip(" ,;"), tail
    return str(label or "").strip(), ""


# A coating or a material written where a colour stands («МС 16-13 0,35 серебро»): split off only when a row of the mark
# has it as its «Цвет»; otherwise the name means another finish of the wire, never the plain row (review #1452).
FINISHES = frozenset({"золотистый", "серебристый", "натуральный", "прозрачный"})
# How many similar marks a warning names (the closest — fewest extra words, then by name).
SIMILAR_LIMIT = 3


def finish_mismatch(rest: object, row_colours: Iterable[object]) -> bool:
    """The words after a mark are a finish (`FINISHES`) that none of the mark's rows has as its colour."""
    finish = wire_colour_name(" ".join(str(rest or "").split()).strip(" ,;"))
    return finish in FINISHES and finish not in {wire_colour_name(colour) for colour in row_colours}


@dataclass(frozen=True)
class WireMatch:
    """A wire found by the normalised name: `key` — its reader key (`cable_key` of the row's mark), `colour` — the
    colour split off the card's name; or nothing found: `key` empty, `similar` — the closest marks that only add words
    (at most `SIMILAR_LIMIT`), or the mark of another finish."""
    key: str = ""
    colour: str = ""
    similar: tuple[str, ...] = ()


class WireMarks:
    """The normalised index of the marks the readers know: reader key (`cable_key` of a БД.ПРОВ «Марка», a монтажный
    record's `mark_key`) by `mark_key`, and the words of every mark for the «similar row» check."""

    def __init__(self, marks: Iterable[tuple[str, str]], colours: Mapping[str, Iterable[object]] | None = None):
        """`marks` — (reader key, mark as written) pairs; `colours` — reader key → the «Цвет» of its rows."""
        self._by_key: dict[str, set[str]] = {}
        self._words: dict[str, tuple[tuple[str, ...], str]] = {}
        self._colours = {key: tuple(values) for key, values in (colours or {}).items()}
        for key, mark in marks:
            if not key:
                continue
            self._by_key.setdefault(mark_key(mark), set()).add(key)
            self._words.setdefault(key, (mark_words(mark), " ".join(str(mark).split())))

    @classmethod
    def of_rows(cls, rows: Iterable[Mapping[str, Any]], extra: Iterable[tuple[str, str]] = ()) -> WireMarks:
        rows = list(rows)
        colours: dict[str, list[object]] = {}
        for row in rows:
            colours.setdefault(cable_key(row.get("Марка")), []).append(row.get("Цвет"))
        return cls([*((cable_key(row.get("Марка")), str(row.get("Марка") or "")) for row in rows), *extra], colours)

    def find(self, label: object) -> WireMatch:
        """The reader key of a card's wire name by the normalised mark (the whole name, then the name without its
        colour); none — the closest marks that have the name's words in order plus more (`similar`)."""
        mark, colour = split_colour(label)
        for text, tail in ((label, ""), (mark, colour)):
            keys = self._by_key.get(mark_key(text), set())
            if len(keys) == 1:
                key = next(iter(keys))
                if finish_mismatch(tail, self._colours.get(key, ())):
                    return WireMatch(similar=(self._words[key][1],))
                return WireMatch(key=key, colour=tail)
            if len(keys) > 1:  # two rows of one normalised name: not a match, both shown to the person
                return WireMatch(similar=tuple(sorted(self._words[key][1] for key in keys))[:SIMILAR_LIMIT])
        words = mark_words(mark)
        if len(words) < 2:
            return WireMatch()
        # Rows whose mark only ADDS words to the name («… Cat5e» / «… Cat5e PVC …»), or whose whole mark leads the name and
        # the name adds words after it («CCCU-4G серый 28AWG», «RG316 экран»): the closest first, never taken.
        similar = sorted({(abs(len(row_words) - len(words)), shown) for row_words, shown in self._words.values()
                          if (len(row_words) > len(words) and _in_order(words, row_words))
                          or (len(row_words) < len(words) and words[:len(row_words)] == row_words)})
        return WireMatch(similar=tuple(shown for _extra, shown in similar[:SIMILAR_LIMIT]))

def _in_order(words: tuple[str, ...], row_words: tuple[str, ...]) -> bool:
    """Every word of `words` is a whole word of `row_words`, in the same order (more words in between allowed)."""
    rest = iter(row_words)
    return all(any(word == other for other in rest) for word in words)
