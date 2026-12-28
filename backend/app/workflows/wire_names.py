"""A hookup wire is never named by another colour (owner's photo of a delivery, 28.12.2026: two rows «НВ-4 600 0,20» of one
УПД, black and green, both filled as «Провод НВ-4 600, 0,20, зеленый»).

«Монтажные провода» hold a row per colour, and the lots of every colour carry one article (mark + size), so an article
alone never says which wire it is. Whoever takes a name BY ARTICLE — from the base, from the last lot, from the buyers'
nomenclature — asks here with the text the line itself has (the УПД name; in a spec the stored name). The invariant:

    the name the program puts never carries a colour other than the document's and never drops a colour the document
    names; every other case is a question (`doubt`), the line keeps its own text.

The only name with a colour the document does not say: a mark the base has in ONE colour, named by that very colour.
The colour is read by the palette (`core_colors.name_colours`: abbreviations, «ё», case). A mark the base does not have is
judged by the lots and the line's own text. Pure rules, no I/O."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
import re
from typing import Any

from app.modules.references.cables import hookup_series, hookup_series_rest
from app.modules.references.core_colors import NOT_OF_AN_ITEM, colour_name, name_colours
from app.modules.references.domain import WIRE_COLOR_FIELD, wire_color_rows
from app.modules.references.wire_marks import mark_key, mark_words
from app.shared.article_match import fold

REF, STOCK, DOCUMENT = "ref", "stock", "document"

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
    lot: bool = True  # False — a card or a purchase line: found by a key without «.» and «/», it may be of another size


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


def is_wire(name: object, item_type: object = "", article: object = "") -> bool:
    """A hookup wire by a known series in its article or name (`cables.HOOKUP_SERIES`), else by the words of its type or name.
    A «no» proves nothing: a mark outside the series stands in the base too, its rows decide (`worth_reading`)."""
    return bool(hookup_series(str(article or "")) or hookup_series(str(name or ""))
                or _WIRE_WORD.match(str(item_type or "")) or _WIRE_WORD.match(str(name or "")))


def worth_reading(article: object, *names: object, item_type: object = "") -> bool:
    """May this line be a wire whose colour matters — asked before «Монтажные провода» is read. Any colour in any text of it is
    enough, whatever the thing is called: the rows of the mark decide then. A known wire without a colour is read too, to ask
    for it; an item no text of which names a colour, and which no word calls a wire, reads nothing."""
    texts = (article, *names)
    return any(item_colours(text) for text in texts) or any(is_wire(name, item_type, article) for name in names or ("",))


def said_colours(rows: Sequence[WireRow], *texts: object) -> tuple[str, ...]:
    """The colours the line's own texts name, those of the base outside the palette («хаки») too."""
    known = [row.written for row in rows]
    return tuple(dict.fromkeys(colour for text in texts for colour in name_colours(text, known)))


def _of_the_mark(rows: Sequence[WireRow]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(row.colour for row in rows if row.colour))


def _doubt(said: Sequence[str], written: str, where: str) -> str:
    """The mark of the row, true for its own case: `where` — the text it was read from, «УПД» / «спецификации»."""
    if len(said) == 1:
        return f"цвета «{said[0]}» у этой марки в базе нет — проверьте"
    if said:
        return f"в {where} несколько цветов: {', '.join(said)} — проверьте"
    return f"в {where} цвет не указан — проверьте" if written else "цвет провода не указан — впишите его в наименование"


def base_name(row: WireRow, text: str) -> str:
    """`text` — the base row as a name; its colour is written so that it reads back as the row's own («белый/синий» → «бело-синий»)."""
    return text if name_colours(text, (row.written,)) == (row.colour,) else f"{text.removesuffix(row.written).rstrip()} {row.colour}"


def choose(article: object, texts: Sequence[object], rows: Sequence[WireRow], offers: Sequence[Offer] = (),
           base_text=lambda row: f"{row.mark} {row.written}", where: str = "УПД") -> WireChoice | None:
    """The name of a wire line; None — not a hookup wire, or the first name the caller found breaks no rule.
    `texts` — the line's own texts (the first filled one is its name as written), `base_text` — a base row as a name."""
    written = next((" ".join(str(text).split()) for text in texts if str(text or "").strip()), "")
    if not rows and not is_wire(written, "", article) and not any(is_wire(offer.name, offer.item_type) for offer in offers):
        return None
    said, base = said_colours(rows, article, *texts), _of_the_mark(rows)
    named = [(offer, said_colours(rows, offer.name)) for offer in offers if offer.name.strip()]
    first = named[0][1] if named else ()
    if not said:
        if len(base) == 1:
            safe = first in ((), base)
        else:
            safe = not base and not any(colours for _offer, colours in named)
        return None if safe else WireChoice(written, DOCUMENT, doubt=_doubt(said, written, where))
    if len(said) > 1 or base and said[0] not in base:
        return WireChoice(written, DOCUMENT, doubt=_doubt(said, written, where))
    if first == said:
        return None
    offer = next((offer for offer, colours in named if offer.lot and colours == said), None)
    if offer is not None:
        return WireChoice(" ".join(offer.name.split()), STOCK, offer.label)
    row = next((row for row in rows if row.colour == said[0]), None)
    if row is not None:
        return WireChoice(base_name(row, base_text(row)), REF)
    if said_colours(rows, written) == said:
        return WireChoice(written, DOCUMENT)
    return WireChoice(written, DOCUMENT, doubt=f"цвет «{said[0]}» — только в артикуле, в наименовании его нет — проверьте")


# --- any other item: a tube, a housing, a cable (28.12.2026) ------------------------------------------------------------


def item_colours(text: object) -> tuple[str, ...]:
    return name_colours(text, skip=NOT_OF_AN_ITEM)


def own_colours(article: object, *texts: object) -> tuple[str, ...]:
    """What the line says of itself: the first of its texts that names a colour, the article only when they are silent."""
    return next((found for text in (*texts, article) if (found := item_colours(text))), ())


def other_colour(name: object, article: object, *texts: object) -> bool:
    """`name` names colours, and not exactly those of the line: another one, one more or one less («трубка белая» called
    «красный с белой полосой»). A name without a colour, or a line without one, says nothing. Colours are the palette's; one
    outside it («хаки») is not seen here."""
    said, named = own_colours(article, *texts), item_colours(name)
    return bool(said) and bool(named) and set(said) != set(named)


def of_its_colour(article: object, document: object, name: object, offers: Sequence[Offer]) -> WireChoice | None:
    """Instead of a found name of other colours: the name of a lot of the one colour the line says, else the document's own
    text. None — `name` may stand."""
    if not other_colour(name, article, document):
        return None
    said = own_colours(article, document)
    offer = next((offer for offer in offers if offer.lot and item_colours(offer.name) == said), None) if len(said) == 1 else None
    if offer is not None:
        return WireChoice(" ".join(offer.name.split()), STOCK, offer.label)
    return WireChoice(" ".join(str(document or "").split()), DOCUMENT)


def said_words(article: object, document: object, rows: Sequence[WireRow]) -> str:
    """«Цвет по УПД: чёрный» — what the storekeeper confirms in one press; '' — the line names no single colour."""
    said = said_colours(rows, article, document)
    if len(said) != 1:
        return ""
    return f"Цвет по {'УПД' if said_colours(rows, document) else 'артикулу'}: {said[0]}"


ASK = "Подтвердите цвет в строке или впишите другой"


def is_wire_line(article: object, document: object, name: object, item_type: object, rows: Sequence[WireRow],
                 offers: Sequence[Offer] = ()) -> bool:
    return bool(rows) or is_wire(name, item_type, article) or is_wire(document) or any(is_wire(offer.name, offer.item_type) for offer in offers)


def name_problem(article: object, document: object, name: object, item_type: object, rows: Sequence[WireRow],
                 offers: Sequence[Offer] = ()) -> str:
    """The question «Принять» asks about the colour of a line nobody looked at; '' — the name keeps the invariant. `offers` —
    the lots of the article. The window knows the text by its last sentence (`colorRefusal`)."""
    if not is_wire_line(article, document, name, item_type, rows, offers):
        # Asked only about a colour the line does not name; one it names and the name leaves out is no other thing («корпус белый,
        # контакт золото» — «Корпус XH белый»), though such a name is not PUT instead of the document's text (`other_colour`).
        said, named = own_colours(article, document), item_colours(name)
        if not said or set(named) <= set(said):
            return ""
        where = "УПД" if item_colours(document) else "артикулу"
        return f"Цвет по {where}: {', '.join(said)}, в наименовании — {', '.join(named)}. {ASK}"
    said, named, base = said_colours(rows, article, document), said_colours(rows, name), _of_the_mark(rows)
    written = " ".join(str(document or "").split())
    if len(said) == 1 and named != said:
        return f"{said_words(article, document, rows)}, в наименовании — {', '.join(named) or 'без цвета'}. {ASK}"
    if len(said) == 1:
        unclear = bool(base) and said[0] not in base
    elif said:
        unclear = True
    elif len(base) == 1:
        unclear = named not in ((), base)
    else:
        unclear = bool(base) or bool(named) or any(said_colours(rows, offer.name) for offer in offers)
    if not unclear:
        return ""
    doubt = _doubt(said, written, "УПД")
    return f"{doubt[0].upper()}{doubt[1:]}. {ASK}"


def names_other_colour(name: object, item_type: object, article: object, *texts: object, rows: Sequence[WireRow] = ()) -> bool:
    """`name`, taken by the article for a wire whose own texts are `texts`, says a colour those texts do not. `rows` — the
    base's rows of the article: it is a wire then, whatever it is called."""
    if not rows and not is_wire(name, item_type, article):
        return other_colour(name, article, *texts)
    named = name_colours(name)
    return bool(named) and named != tuple(dict.fromkeys(
        colour for text in (article, *texts) for colour in name_colours(text)))


# --- «Приёмка» по УПД: a printed row laid on an order line (the lot gets the ORDER's name) ---------------------------


def series_and_size(text: object) -> tuple[str, tuple[float, ...]] | None:
    """(«НВ-4», (600, 0.2)) of «Провод НВ-4 600, 0,20 мм2 черный, бухта 100 м»: the numbers right after the series name."""
    found = hookup_series_rest(str(text or ""))
    if found is None:
        return None
    size: list[float] = []
    for word in mark_words(found[1]):
        number = re.fullmatch(r"(\d+(?:,\d+)?)(?:awg)?", word)
        if number is None:
            break
        size.append(float(number[1].replace(",", ".")))
    return (found[0], tuple(size)) if size else None


Says = Sequence[tuple[str, Sequence[str]]]


def pair_question(printed: Sequence[str], lot: Sequence[str], says: Says) -> str:
    """Why a УПД row may not be the wire of the order line; '' — it is. `lot` — the colours of the name the LOT will get,
    `says` — what each text of the order says («заказе», «счёте»). Agreed: the УПД names one colour, the lot will be called by
    it and no text of the order speaks against it; or nobody names a colour."""
    if not printed and not any(colours for _where, colours in says):
        return ""
    if len(printed) == 1 and tuple(lot) == tuple(printed) and all(not colours or tuple(colours) == tuple(printed) for _where, colours in says):
        return ""
    return f"{', '.join(told((('УПД', printed), *says)))} — проверьте цвет"


def told(says: Says) -> list[str]:
    return [f"в {where} — {', '.join(colours)}" if colours else f"в {where} цвет не указан" for where, colours in says]
