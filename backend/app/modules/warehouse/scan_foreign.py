"""A document one of whose sheets is no УПД: a bill, a letter, a contract chosen or scanned with it (27.12.2026).

One rule for every way in — files chosen together, the scanner sheet by sheet, «+ Страница», a glued file read again, a
shipment's own УПД: such a reading PLACES NOTHING BY ITSELF. The answer carries what the УПД's own sheets say (`own`: header
and rows, as if the stranger were not there) and, apart from it, the stranger's rows and the words that name it; the screens
show it as a question, a shipment takes the file without № and date.

A page is a stranger when the model called it OTHER («не документ поставки») and read something on it, or when nothing else is
in the file. A page nobody read is never one. An empty OTHER page or sheet (a back) gives nothing and changes nothing. Two
readings that disagree about a page leave it in question. A document without a single УПД page may still be goods (a waybill, a
receipt): the screen offers it «как есть», as `main` read it, by a press. A reading without a stranger is kept to the byte as
before.

What was told apart is kept with the reading; whoever counts the document's rows afterwards (the УПД registry, «Продолжить
поставку») takes `ScanReading.counted`. A reading kept before 27.12.2026 has no `aside` and counts as it did.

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


def named(places: Sequence[str], everything: bool, unsure: Sequence[str] = (), listed: bool = False) -> str:
    """«Лист 2 «счёт.pdf» — не УПД»; `unsure` — two readings of it disagree; `listed` — the sheets of a document without a
    single УПД are named one by one."""
    said = []
    if places and everything and not unsure:
        said.append(f"Ни один лист не похож на УПД: {', '.join(places)}" if listed else "Документ не похож на УПД")
    elif places:
        said.append(_capital(places[0] if len(places) == 1 else f"{', '.join(places[:-1])} и {places[-1]}") + " — не УПД")
    if unsure:
        what = "Документ" if everything and not places and not listed else _capital(", ".join(dict.fromkeys(unsure)))
        said.append(f"{what}: одно чтение говорит, что это УПД, другое — что нет")
    return ". ".join(said)


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]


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


def _nothing_read(reading: ScanReading) -> bool:
    """Every page of the sheet was called OTHER and none said anything: the empty back a flatbed scans as a sheet of its own."""
    return bool(reading.pages) and all(_other(page) and not _says_something(page) for page in reading.pages)


def set_aside(reading: ScanReading, item_types: Callable[[], Sequence[str]] = lambda: ITEM_TYPES_CANON, *,
              before: Aside | None = None) -> ScanReading:
    """The reading with its strangers told apart (`aside`); itself when there are none. `before` — what an earlier reading of
    the same file told apart: it names the sheets of a glued file, and a page it called a stranger stays in question when this
    one calls it УПД."""
    if reading.aside is not None:
        return reading
    # `pages` has no entry for a page of the file that was not even drawn; the causes say which
    left_out = pages_unread(reading)
    numbers = [number for number in range(1, len(reading.pages) + len(left_out) + 1) if number not in left_out]
    now = _strangers(reading.pages)
    was = [index for index in range(len(reading.pages)) if before is not None and (before.everything or numbers[index] in before.numbers)]
    if before is not None and before.numbers and not {numbers[index] for index in range(len(numbers))} & set(before.numbers):
        was = list(range(len(reading.pages)))  # read otherwise (a text layer in one piece): it cannot be told where the page is
    strange = sorted({*now, *was})
    if not strange:
        return reading
    types, sheets = item_types(), before.sheets if before is not None else ()
    everything = len(strange) == len(reading.pages)
    places = [_place(numbers[index], sheets) for index in strange]
    unsure = [place for index, place in zip(strange, places) if index not in now]
    pages = tuple(_emptied(page) if index in strange and page is not None else page for index, page in enumerate(reading.pages))
    foreign = model_view([reading.pages[index] for index in strange], types)
    own = replace(reading, found=RecognisedUpd(), lines=(), note="", missing="", checks=(), causes=(), pages=pages) if everything \
        else _own_part(reading, pages, foreign, types)
    return replace(reading, aside=Aside(
        words=named(list(dict.fromkeys(place for place in places if place not in unsure)), everything, unsure, len(reading.pages) > 1 and bool(sheets)),
        own=own, everything=everything, places=tuple(places), unsure=tuple(unsure), sheets=tuple(sheets), numbers=tuple(numbers[index] for index in strange),
        rows=tuple((place, line) for index, place in zip(strange, places) for line in model_view([reading.pages[index]], types).lines)))


def merge_sheets(readings: Sequence[ScanReading], names: Callable[[], Sequence[tuple[str, int]]],
                 types: Sequence[str] = ITEM_TYPES_CANON) -> ScanReading:
    """`merge_readings` of the sheets; one of them a stranger, or holding one, — told apart by its number and file name. A
    sheet on which nothing was read says nothing against the others. `names` — the name and the page count of each sheet,
    asked for only when there is a stranger."""
    merged = merge_readings(list(readings), types)
    told = [set_aside(reading, lambda: types) for reading in readings]
    if not all(map(_nothing_read, readings)):
        told = [replace(reading, aside=None) if _nothing_read(reading) else reading for reading in told]
    if not any(reading.aside for reading in told):
        return merged
    own = merge_readings([reading.aside.own if reading.aside else reading for reading in told], types)
    sheets, places, unsure, rows, numbers, first = tuple(names()), [], [], [], [], 0
    for number, (reading, (name, count)) in enumerate(zip(told, sheets), start=1):
        if (aside := reading.aside) is not None:
            label = {place: sheet_name(number, name) + ("" if aside.everything else f", {place}") for place in aside.places}
            places += dict.fromkeys(label.values())
            unsure += [label[place] for place in aside.unsure]
            rows += [(label[place], line) for place, line in aside.rows]
            numbers += range(first + 1, first + count + 1) if aside.everything else [first + page for page in aside.numbers]
        first += count
    everything = all(reading.aside is not None and reading.aside.everything or _nothing_read(reading) for reading in told)
    if everything:
        own = replace(own, note="", causes=())
    return replace(merged, aside=Aside(
        words=named([place for place in places if place not in unsure], everything, unsure, len(places) > 1), own=own, everything=everything, rows=tuple(rows),
        places=tuple(places), unsure=tuple(unsure), sheets=sheets, numbers=tuple(numbers)))
