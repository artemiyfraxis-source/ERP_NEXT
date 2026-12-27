"""A document one of whose sheets is no УПД: a bill or a letter chosen or scanned with it (27.12.2026).

The reading, the answer (header, rows, note) and everything counted of them stay as they are. The answer only gets a question
beside it — `foreign {words, marks, sheets}`: which sheet it is and which rows of `lines` stand on it. A screen that sees it does
not lay the reading by itself; «Внести всё» lays what would have been laid, the rows of that sheet marked. A shipment's own УПД
takes the file without № and date (`shipping_upd_scan_api`).

A page is a stranger when the model called it OTHER («не документ поставки») and read something on it. A blank page (the back a
flatbed scans as a sheet of its own) and a page nobody read are none.

A question once asked of a file stays: another reading of it that calls the sheet УПД, or reads the whole text in one piece,
does not take it back — it costs one press."""

from __future__ import annotations

import json
from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select

from app.shared.doc_reader import closing

from .item_types import ITEM_TYPES_CANON
from .scan_jobs import ScanJobRow
from .scan_reading import ScanReading, model_view, reading_from_json

_SAID = (*closing.HEADER_KEYS, *closing.TOTAL_KEYS, "crossCheckTotal")
Sheets = Sequence[tuple[str, int]]  # the file name and the page count of each sheet of a glued document
BEFORE = " (так при прошлом чтении)"


def _strange(page: dict | None) -> bool:
    return (isinstance(page, dict) and str(page.get("docKind") or "").strip().upper() == "OTHER"
            and (any(str(page.get(key) or "").strip() for key in _SAID) or bool(page.get("lines"))))


def has_stranger(reading: ScanReading) -> bool:
    return any(map(_strange, reading.pages))


def _name(line: dict) -> str:
    return " ".join(str(line.get("upd_name") or line.get("name") or "").split()).casefold()


def _sheet(number: int, name: str) -> str:
    return f"лист {number}" + (f" «{name}»" if name else "")


def _place(number: int, sheets: Sheets) -> str:
    """The page of a file by the sheets it was glued of; «стр. 2» when they are not known."""
    first = 1
    for sheet, (name, count) in enumerate(sheets, start=1):
        if number < first + count:
            return _sheet(sheet, name) + (f", стр. {number - first + 1}" if count > 1 else "")
        first += count
    return f"стр. {number}"


def _words(places: Sequence[str], everything: bool) -> str:
    if everything:
        return "Документ не похож на УПД"
    listed = places[0] if len(places) == 1 else f"{', '.join(places[:-1])} и {places[-1]}"
    return f"{listed[:1].upper()}{listed[1:]} — не УПД"


def _marks(lines: Sequence[dict], expected: Sequence[tuple[str, str]]) -> list[list]:
    """[index in `lines`, the sheet] of the rows of strangers. `expected` — (name, the stranger's place or «») row by row in the
    order of the document; a row the merge dropped as repeated belongs to both sheets and is not marked."""
    marks: dict[int, str] = {}
    names, at = [_name(line) for line in lines], 0
    for name, place in expected:
        found = next((index for index in range(at, len(names)) if names[index] == name), None)
        if found is not None:
            at = found + 1
            if place:
                marks[found] = place
        elif not place:
            for index in [index for index in marks if names[index] == name]:
                del marks[index]
    return [[index, place] for index, place in sorted(marks.items())]


Part = tuple[bool, str, list[str]]  # a page: is it a stranger, what to call it, the names of its rows


def _part(page: dict | None, place: str) -> Part:
    strange = _strange(page)
    lines = model_view([page], ITEM_TYPES_CANON).lines if page is not None else ()
    return strange, place if strange else "", [_name({"name": line.name}) for line in lines]


def _question(parts: Sequence[Part], answer: dict, sheets: Sheets) -> dict | None:
    places = list(dict.fromkeys(place for strange, place, _names in parts if strange))
    if not places:
        return None
    return {"words": _words(places, all(strange for strange, _place_, _names in parts)), "sheets": [list(sheet) for sheet in sheets],
            "marks": _marks(answer["lines"], [(name, place) for _strange_, place, names in parts for name in names])}


def merged_question(readings: Sequence[ScanReading], sheets: Sheets, answer: dict) -> dict | None:
    """The question about a document glued of these sheets."""
    parts: list[Part] = []
    for number, (reading, (name, _count)) in enumerate(zip(readings, sheets), start=1):
        parts += [_part(page, _sheet(number, name) + (f", стр. {at}" if len(reading.pages) > 1 else "")) for at, page in enumerate(reading.pages, start=1)]
        if not reading.pages:  # no model read it: its rows are the rules' and tesseract's
            parts.append((False, "", [_name({"name": line.name}) for line in reading.lines]))
    return _question(parts, answer, sheets)


def file_question(session, file_id: UUID, reading: ScanReading | None, answer: dict) -> dict | None:
    """The question about a file read whole: of this reading, else the one asked of the file before."""
    before = _asked(session, file_id)
    sheets = [(str(name), int(count)) for name, count in before["foreign"]["sheets"]] if before else []
    parts = [_part(page, _place(number, sheets)) for number, page in enumerate(reading.pages if reading else (), start=1)]
    if question := _question(parts, answer, sheets):
        return question
    if before is None:
        return None
    named = {_name(before["lines"][index]): place for index, place in before["foreign"]["marks"]}
    words = str(before["foreign"]["words"])
    return {**before["foreign"], "words": words if words.endswith(BEFORE) else words + BEFORE,
            "marks": [[index, named[_name(line)]] for index, line in enumerate(answer["lines"]) if _name(line) in named]}


def file_words(session, file_id: UUID, recognition: str) -> str:
    """What was said of a stored file: «Лист 2 «счёт.pdf» — не УПД»; «» — nothing."""
    if before := _asked(session, file_id):
        return str(before["foreign"]["words"])
    reading = reading_from_json(recognition)
    question = _question([_part(page, _place(number, ())) for number, page in enumerate(reading.pages, start=1)], {"lines": []}, ()) if reading else None
    return question["words"] if question else ""


def _asked(session, file_id: UUID) -> dict | None:
    """The last answer about the file that carried a question."""
    results = session.scalars(select(ScanJobRow.result).where(ScanJobRow.file_id == file_id, ScanJobRow.result.contains('"foreign"'))
                              .order_by(ScanJobRow.created_at.desc(), ScanJobRow.id.desc()))
    return next((answer for answer in map(json.loads, results) if answer.get("foreign")), None)
