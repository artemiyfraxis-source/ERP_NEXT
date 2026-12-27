"""A document one of whose sheets is no УПД: a bill or a letter chosen or scanned with it (27.12.2026).

The reading, the answer (header, rows, note) and everything counted of them stay as they are. The answer only gets a question
beside it — `foreign {words, marks}`: which sheet it is and which rows of `lines` stand on it. A screen that sees it does
not lay the reading by itself; «Внести всё» lays what would have been laid, the rows of that sheet marked. A shipment's own УПД
takes the file without № and date (`shipping_upd_scan_api`).

A page is a stranger when the model called it OTHER («не документ поставки») and read something on it. A blank page (the back a
flatbed scans as a sheet of its own) and a page nobody read are none.

The question is sticky for the document: a page any reading once called a stranger stays one in every later reading of a file it
is in, and in every file glued with it — nobody's second reading takes it back, it costs one press. A page is known by the file
it came in and its number there; the stored answer keeps, beside what the screen gets, what the file was glued of and which
pages are strangers with the names of their rows (`KEPT`, taken off by `job_view`). When its job is old enough to be purged, the answer
shrinks to that record (`marker`): the question stays, the text of the document does not."""

from __future__ import annotations

import json
import re
from collections.abc import Collection, Sequence
from hashlib import sha256
from uuid import UUID

from sqlalchemy import select

from app.shared.doc_reader import closing

from .infrastructure import WarehouseReceiptFileRow
from .item_types import ITEM_TYPES_CANON
from .scan_jobs import ScanJobRow
from .scan_reading import ScanReading, model_view, reading_from_json

_SAID = (*closing.HEADER_KEYS, *closing.TOTAL_KEYS, "crossCheckTotal")
Page = tuple[str, int]  # the id of a stored file, the number of its page
Glued = Sequence[tuple[UUID, int]]  # the files a document was glued of just now, with their page counts
BEFORE = " (так при прошлом чтении)"
KEPT = "document"  # {glued: [[file, pages], …], strange: [[[[file, page], …], [row name, …]], …]} of a stored answer
DIGEST = re.compile(r"#[0-9a-f]{16}")  # what stands for a row name in a marker


def _strange(page: dict | None) -> bool:
    return (isinstance(page, dict) and str(page.get("docKind") or "").strip().upper() == "OTHER"
            and (any(str(page.get(key) or "").strip() for key in _SAID) or bool(page.get("lines"))))


def _name(line: dict) -> str:
    return " ".join(str(line.get("upd_name") or line.get("name") or "").split()).casefold()


def _sheet(number: int, name: str) -> str:
    return f"лист {number}" + (f" «{name}»" if name else "")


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


def _rows(page: dict | None) -> list[str]:
    return [_name({"name": line.name}) for line in model_view([page], ITEM_TYPES_CANON).lines] if page is not None else []


def _glued(session, file_id: UUID) -> list[tuple[UUID, int]]:
    """What a stored file was glued of; [] — of nothing, or it is not known any more."""
    results = session.scalars(select(ScanJobRow.result).where(ScanJobRow.file_id == file_id, ScanJobRow.result.contains('"glued"')))
    kept = next((answer[KEPT] for answer in map(json.loads, results) if (answer.get(KEPT) or {}).get("glued")), None)
    return [(UUID(sheet), int(count)) for sheet, count in kept["glued"]] if kept else []


def _layout(session, file_id: UUID, count: int, glued: Glued) -> list[list[Page]]:
    """Every name of each page: in this file, in the sheet it came from, in what that sheet was glued of."""
    inner = [pages for sheet, own in glued for pages in _layout(session, sheet, own, _glued(session, sheet))]
    return [[(str(file_id), at + 1), *(inner[at] if at < len(inner) else ())] for at in range(count)]


def _digest(name: str) -> str:
    return name if DIGEST.fullmatch(name) else f"#{sha256(name.encode('utf-8')).hexdigest()[:16]}"


def marker(result: str) -> str:
    """What stays of a stored answer whose job is purged: the record of its sheets, the row names as digests. `lines` and
    `recognised` are there for whoever reads every answer of a file (`receipt_learning.original_line`). `KEPT` goes first: the
    purge tells a marker by it."""
    kept = json.loads(result)[KEPT]
    kept = {**kept, "strange": [[pages, sorted(map(_digest, names))] for pages, names in kept["strange"]]}
    return json.dumps({KEPT: kept, "lines": [], "recognised": {}}, ensure_ascii=False)


def _known(session) -> dict[Page, set[str]]:
    """Every page a reading called a stranger → the names of its rows (digests — of a purged answer)."""
    known: dict[Page, set[str]] = {}
    for answer in map(json.loads, session.scalars(select(ScanJobRow.result).where(ScanJobRow.result.contains('"strange"')))):
        for pages, names in (answer.get(KEPT) or {}).get("strange") or ():
            for file, number in pages:
                known.setdefault((file, number), set()).update(names)
    return known


def _firsts(counts: Sequence[int]) -> list[int]:
    return [1 + sum(counts[:at]) for at in range(len(counts))]


def _numbers(first: int, count: int, read: int, at: int) -> list[int]:
    """The pages of the document one page of a sheet's reading stands for; the only one of a longer sheet — for all of them."""
    return list(range(first, first + count)) if read == 1 else [first + min(at, count - 1)]


def _titles(session, glued: Glued, strange: Collection[int], total: int) -> dict[int, str]:
    """A stranger's page → «лист 2 «счёт.pdf»», «лист 2, стр. 3» when the rest of that sheet is none, «стр. 3» of a file."""
    if not glued:
        return {number: f"стр. {number}" for number in range(1, total + 1) if number in strange}
    names = dict(session.execute(select(WarehouseReceiptFileRow.id, WarehouseReceiptFileRow.file_name)
                                 .where(WarehouseReceiptFileRow.id.in_([sheet for sheet, _count in glued]))).tuples().all())
    titles = {}
    for at, (first, (sheet, count)) in enumerate(zip(_firsts([count for _sheet_, count in glued]), glued), start=1):
        own = [number for number in range(first, first + count) if number in strange]
        titles |= {number: _sheet(at, names.get(sheet, "")) + ("" if len(own) == count else f", стр. {number - first + 1}") for number in own}
    return titles


def question(session, file_id: UUID, answer: dict, readings: Sequence[ScanReading], sheets: Glued = (),
             passed: ScanReading | None = None) -> tuple[dict | None, dict]:
    """(what to ask about the document, what to keep of it with the answer). `readings` — of the whole file, or of each of the
    `sheets` it is being glued of; `passed` — a new reading of the file the old one was kept over: what it saw counts too."""
    glued = list(sheets) or _glued(session, file_id)
    known = _known(session)
    asked = [number for file, number in known if file == str(file_id)]
    counts = [count for _file, count in sheets] or [sum(count for _file, count in glued) or max([1, *asked, *(len(reading.pages) for reading in readings)])]
    total = sum(counts)
    now: dict[int, set[str]] = {}  # the page of the document this reading calls a stranger → the names of its rows
    for first, count, reading in zip(_firsts(counts), counts, readings):
        for one in filter(None, (reading, passed)):
            for at, page in enumerate(one.pages):
                for number in _numbers(first, count, len(one.pages), at) if _strange(page) else ():
                    now.setdefault(number, set()).update(_rows(page))
    strange: dict[int, tuple[list[Page], set[str]]] = {}
    for number, pages in enumerate(_layout(session, file_id, total, glued), start=1):
        if number in now or any(page in known for page in pages):
            strange[number] = pages, now.get(number, set()).union(*(known.get(page, ()) for page in pages))
    titles = _titles(session, glued, strange.keys(), total)
    expected: list[tuple[str, str]] = []
    for first, count, reading in zip(_firsts(counts), counts, readings):
        own = [number for number in range(first, first + count) if number in strange]
        if len(reading.pages) > 1 or len(reading.pages) == count:
            expected += [(name, titles.get(_numbers(first, count, len(reading.pages), at)[0], "")) for at, page in enumerate(reading.pages) for name in _rows(page)]
            continue
        # one text of several pages, or no model read it: the page a row stands on is known by its name only
        for name in _rows(reading.pages[0]) if reading.pages else [_name({"name": line.name}) for line in reading.lines]:
            at = own[0] if len(own) == count else next((number for number in own if strange[number][1] & {name, _digest(name)}), 0)
            expected.append((name, titles.get(at, "")))
    kept = {**({"glued": [[str(sheet), count] for sheet, count in sheets]} if sheets else {}),
            **({"strange": [[pages, sorted(rows)] for pages, rows in strange.values()]} if strange else {})}
    if not strange:
        return None, kept
    words = _words(list(dict.fromkeys(titles.values())), len(strange) == total)
    return {"words": words + (BEFORE if strange.keys() - now.keys() else ""), "marks": _marks(answer["lines"], expected)}, kept


def file_words(session, file_id: UUID, recognition: str) -> str:
    """What is said of a stored file: «Лист 2 «счёт.pdf» — не УПД»; «» — nothing."""
    reading = reading_from_json(recognition)
    asked, _kept = question(session, file_id, {"lines": []}, [reading] if reading else [])
    return asked["words"] if asked else ""
