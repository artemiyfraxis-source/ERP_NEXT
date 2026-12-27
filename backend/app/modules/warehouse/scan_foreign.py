"""A document one of whose sheets is no УПД: a bill, a letter, a contract chosen or scanned with it (27.12.2026).

One rule for every way in — files chosen together, the scanner sheet by sheet, «+ Страница», a glued file read again, a
shipment's own УПД: such a reading PLACES NOTHING BY ITSELF. The answer carries what the УПД's own sheets say (`own`: header
and rows, as if the stranger were not there) and, apart from it, the stranger's rows and the words that name it; the screens
show it as a question, a shipment takes the file without № and date.

A page is a stranger when the model called it OTHER («не документ поставки») and read something on it, or when nothing else is
in the file. A page nobody read is never one. An empty OTHER page (the back of a sheet) gives nothing and changes nothing.
A reading without a stranger is kept to the byte as before.

Pure."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace

from app.shared.doc_reader import closing

from .item_types import ITEM_TYPES_CANON
from .receipt_scan import RecognisedUpd
from .scan_reading import Aside, ScanReading, header_note, merge_readings, model_view, own_checks, own_missing, pages_unread
from .upd_lines import UpdLine

_FOREIGN_HEADER = (*closing.HEADER_KEYS, *closing.TOTAL_KEYS, "crossCheckTotal")


def _other(page: dict | None) -> bool:
    return isinstance(page, dict) and str(page.get("docKind") or "").strip().upper() == "OTHER"


def _says_something(page: dict) -> bool:
    return any(str(page.get(key) or "").strip() for key in _FOREIGN_HEADER) or bool(page.get("lines"))


def _strangers(pages: Sequence[dict | None]) -> list[int]:
    if pages and all(map(_other, pages)):
        return list(range(len(pages)))
    return [index for index, page in enumerate(pages) if _other(page) and _says_something(page)]


def _emptied(page: dict) -> dict:
    return {key: value for key, value in page.items() if key not in (*_FOREIGN_HEADER, closing.TEXT_INNS, "lines")}


def _row_key(line: UpdLine) -> tuple[str, str, str]:
    return line.supplier_code, line.name.casefold(), str(line.invoice_quantity if line.invoice_quantity is not None else line.quantity)


def _place(number: int, sheets: Sequence[tuple[str, int]]) -> str:
    """«лист 2 «счёт.pdf»» of a glued file whose sheets are known, else «стр. 2»."""
    first = 1
    for sheet, (name, count) in enumerate(sheets, start=1):
        if number < first + count:
            page = f", стр. {number - first + 1}" if count > 1 else ""
            return sheet_name(sheet, name) + page
        first += count
    return f"стр. {number}"


def sheet_name(number: int, name: str) -> str:
    return f"лист {number}" + (f" «{name}»" if name else "")


def named(places: Sequence[str], everything: bool) -> str:
    if everything:
        return "Документ не похож на УПД" if len(places) < 2 else f"Ни один лист не похож на УПД: {', '.join(places)}"
    listed = places[0] if len(places) == 1 else f"{', '.join(places[:-1])} и {places[-1]}"
    return f"{listed[:1].upper()}{listed[1:]} — не УПД"


def _own_part(reading: ScanReading, pages: tuple[dict | None, ...], foreign: ScanReading, types: Sequence[str]) -> ScanReading:
    """The reading as if the strangers were not there."""
    view = model_view(pages, types, reading.engine)
    if reading.complete:
        return replace(reading, found=view.found, lines=view.lines, note=view.note, missing=view.missing, checks=view.checks, pages=pages, aside=None)
    # Pages no model read were read by tesseract, and the reading does not say which of it is theirs: what the stranger says
    # too is the stranger's.
    values = {}
    for name in RecognisedUpd.__dataclass_fields__:
        said = getattr(reading.found, name)
        values[name] = getattr(view.found, name) or (getattr(RecognisedUpd(), name) if said == getattr(foreign.found, name) else said)
    found, theirs = RecognisedUpd(**values), {_row_key(line) for line in foreign.lines}
    lines = tuple(line for line in reading.lines if _row_key(line) not in theirs)
    return replace(reading, found=found, lines=lines, note=header_note(found, lines), missing=own_missing(lines), checks=own_checks(lines), pages=pages, aside=None)


def set_aside(reading: ScanReading, item_types: Callable[[], Sequence[str]] = lambda: ITEM_TYPES_CANON, *, sheets: Sequence[tuple[str, int]] = ()) -> ScanReading:
    """The reading with its strangers told apart (`aside`); itself when there are none. `sheets` — the name and the page
    count of each sheet of a glued file."""
    if reading.aside is not None:
        return reading
    strange = _strangers(reading.pages)
    if not strange:
        return reading
    types = item_types()
    # `pages` has no entry for a page of the file that was not even drawn; the causes say which
    left_out = pages_unread(reading)
    numbers = [number for number in range(1, len(reading.pages) + len(left_out) + 1) if number not in left_out]
    everything = len(strange) == len(reading.pages)
    places = [_place(numbers[index], sheets) for index in strange]
    views = [model_view([reading.pages[index]], types) for index in strange]
    pages = tuple(_emptied(page) if index in strange else page for index, page in enumerate(reading.pages))
    foreign = model_view([reading.pages[index] for index in strange], types)
    own = replace(reading, found=RecognisedUpd(), lines=(), note="", missing="", checks=(), causes=(), pages=pages) if everything \
        else _own_part(reading, pages, foreign, types)
    return replace(reading, aside=Aside(
        words=named([] if everything and not sheets else list(dict.fromkeys(places)), everything), own=own, everything=everything,
        rows=tuple((place, line) for place, view in zip(places, views) for line in view.lines), places=tuple(places), sheets=tuple(sheets)))


def merge_sheets(readings: Sequence[ScanReading], names: Callable[[], Sequence[tuple[str, int]]],
                 types: Sequence[str] = ITEM_TYPES_CANON) -> ScanReading:
    """`merge_readings` of the sheets; one of them a stranger, or holding one, — told apart by its number and file name.
    `names` — the name and the page count of each sheet, asked for only then."""
    merged = merge_readings(list(readings), types)
    told = [set_aside(reading, lambda: types) for reading in readings]
    if not any(reading.aside for reading in told):
        return merged
    own = merge_readings([reading.aside.own if reading.aside else reading for reading in told], types)
    sheets, places, rows = tuple(names()), [], []
    for number, (reading, (name, _count)) in enumerate(zip(told, sheets), start=1):
        if (aside := reading.aside) is None:
            continue
        label = {place: sheet_name(number, name) + ("" if aside.everything else f", {place}") for place in aside.places}
        places += dict.fromkeys(label.values())
        rows += [(label[place], line) for place, line in aside.rows]
    everything = all(reading.aside is not None and reading.aside.everything for reading in told)
    if everything:
        own = replace(own, note="", causes=())
    return replace(merged, aside=Aside(words=named(places, everything), own=own, everything=everything, rows=tuple(rows), places=tuple(places), sheets=sheets))
