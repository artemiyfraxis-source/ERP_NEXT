"""A hookup wire is never named by another colour (owner's photo of a delivery, 28.12.2026: two rows «НВ-4 600 0,20» of one
УПД, black and green, both filled as «Провод НВ-4 600, 0,20, зеленый»).

«Монтажные провода» hold a row per colour, and the lots of every colour carry one article (mark + size), so an article
alone never says which wire it is. Whoever takes a name BY ARTICLE — from the base, from the last lot, from the buyers'
nomenclature — asks here with the text the line itself has (the УПД name; in a spec the stored name):

1. one base row with a colour — as before, unless the text names another colour;
2. several — the row of the colour the text names (`core_colors.name_colours`: the palette, its abbreviations, «ё», case);
3. the text names no colour, or two, or one the base has no row of — no name is taken: the line keeps its own text and is
   in doubt (`doubt` — why). Never a guess, never the first row.

A mark the base does not have is judged by the lots alone: the name of a lot of the same colour, else the line's text; no
colour in the text while the lots name one — in doubt. Pure rules, no I/O."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
import re
from typing import Any

from app.modules.references.core_colors import colour_name, name_colours
from app.modules.references.domain import WIRE_COLOR_FIELD, wire_color_rows
from app.modules.references.wire_marks import mark_key
from app.shared.article_match import fold

REF, STOCK, DOCUMENT = "ref", "stock", "document"
DOUBT = "Цвет не определён — проверьте"

_ZEROS = re.compile(r"(?<=\d)\.(\d*?)0+(?!\d)")
_WIRE_WORD = re.compile(r"^\s*провод(?!\w)", re.I)


def _key(text: object) -> str:
    """The mark in one spelling: `wire_marks.mark_key`, the Cyrillic twins of `article_match`, «0,20» = «0,2»."""
    return _ZEROS.sub(lambda found: f".{found[1]}" if found[1] else "", fold(mark_key(text)))


@dataclass(frozen=True)
class WireRow:
    mark: str
    written: str  # «Цвет» as the base writes it
    colour: str  # the palette's name of it; '' — a row without a colour


@dataclass(frozen=True)
class Offer:
    """A name found by the article alone: a lot of it, a nomenclature line."""

    name: str
    label: str = ""
    item_type: str = ""


@dataclass(frozen=True)
class WireChoice:
    name: str
    source: str  # ref | stock | document
    label: str = ""
    doubt: str = ""  # why no name was taken


class WireRows:
    """«Монтажные провода» by mark: every colour row of it."""

    def __init__(self, fields: Iterable[Mapping[str, Any]] = ()):
        self._rows: dict[str, list[WireRow]] = {}
        for record in fields:
            for row in wire_color_rows(record):
                mark, written = " ".join(str(row.get("Марка") or "").split()), str(row.get(WIRE_COLOR_FIELD) or "").strip()
                if key := _key(mark):
                    self._rows.setdefault(key, []).append(WireRow(mark, written, colour_name(written)))

    def of(self, article: object) -> tuple[WireRow, ...]:
        """The rows of the article's mark; words after the mark («… черный», «ж/з») are not part of it."""
        words = str(article or "").split()
        for count in range(len(words), 0, -1):
            if rows := self._rows.get(_key(" ".join(words[:count]))):
                return tuple(rows)
        return ()


def is_wire(name: object, item_type: object = "") -> bool:
    return bool(_WIRE_WORD.match(str(item_type or "")) or _WIRE_WORD.match(str(name or "")))


def said_colours(rows: Sequence[WireRow], *texts: object) -> tuple[str, ...]:
    """The colours the line's own texts name, those of the base outside the palette («хаки») too."""
    known = [row.written for row in rows]
    return tuple(dict.fromkeys(colour for text in texts for colour in name_colours(text, known)))


def _doubt(rows: Sequence[WireRow], said: Sequence[str]) -> str:
    if not said:
        return "в тексте строки цвета нет"
    if len(said) > 1:
        return "в тексте строки несколько цветов: " + ", ".join(said)
    return f"в базе нет провода {rows[0].mark} цвета «{said[0]}»"


def choose(article: object, texts: Sequence[object], rows: Sequence[WireRow], offers: Sequence[Offer] = (),
           base_text=lambda row: f"{row.mark} {row.written}") -> WireChoice | None:
    """The name of a wire line; None — not a hookup wire, or nothing here changes what the caller did before.
    `texts` — the line's own texts (the first filled one is its name as written), `base_text` — a base row as a name."""
    if not rows and not any(is_wire(offer.name, offer.item_type) for offer in offers):
        return None
    said = said_colours(rows, article, *texts)
    written = next((" ".join(str(text).split()) for text in texts if str(text or "").strip()), "")
    named = [(offer, said_colours(rows, offer.name)) for offer in offers if offer.name.strip()]
    single = len(rows) == 1 and bool(rows[0].colour)
    if single or not rows or not any(row.colour for row in rows):
        first = named[0][1] if named else ()
        if len(said) == 1:
            if not first or first == said:
                return None
        elif single or not any(colours for _offer, colours in named):
            return None
    if len(said) != 1:
        return WireChoice(written, DOCUMENT, doubt=_doubt(rows, said))
    row = next((row for row in rows if row.colour == said[0]), None)
    if row is None and any(item.colour for item in rows):
        return WireChoice(written, DOCUMENT, doubt=_doubt(rows, said))
    offer = next((offer for offer, colours in named if colours == said), None)
    if offer is not None:
        return WireChoice(" ".join(offer.name.split()), STOCK, offer.label)
    if row is not None:
        return WireChoice(base_text(row), REF)
    return WireChoice(written, DOCUMENT)


def said_words(article: object, document: object, rows: Sequence[WireRow]) -> str:
    """«Цвет по УПД: чёрный» — what the storekeeper confirms in one press; '' — the line names no single colour."""
    said = said_colours(rows, article, document)
    if len(said) != 1:
        return ""
    return f"Цвет по {'УПД' if said_colours(rows, document) else 'артикулу'}: {said[0]}"


def name_problem(article: object, document: object, name: object, item_type: object, rows: Sequence[WireRow],
                 offers: Sequence[Offer] = ()) -> str:
    """The question «Принять» asks about the colour of a line nobody looked at, with what to do in the row; '' — nothing
    speaks against the name. The window reads the text by its start (`colorRefusal`)."""
    if not rows and not is_wire(name, item_type) and not any(is_wire(offer.name, offer.item_type) for offer in offers):
        return ""
    said, named = said_colours(rows, article, document), said_colours(rows, name)
    if len(said) == 1 and named and named != said:
        return (f"{said_words(article, document, rows)}, в наименовании — {', '.join(named)}. "
                "Подтвердите цвет в строке или впишите другой")
    choice = choose(article, (document,), rows, offers)
    if choice is None or not choice.doubt:
        return ""
    return f"{DOUBT}: {choice.doubt}. Подтвердите наименование в строке или впишите цвет"


def names_other_colour(name: object, item_type: object, *texts: object) -> bool:
    """`name`, taken by the article for a wire whose own texts are `texts`, says a colour those texts do not."""
    named = name_colours(name)
    return bool(named) and is_wire(name, item_type) and named != tuple(dict.fromkeys(
        colour for text in texts for colour in name_colours(text)))
