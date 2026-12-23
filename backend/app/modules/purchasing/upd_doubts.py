"""The doubt about the quantity of a «Реестр УПД» row — a fact stored on the row, not something a screen may say.

It is set when a reader (the model or the reader without one) produced the number and the row's own arithmetic does not
hold (`doc_reader.quantities`): a mark in `issues`. It stays through every new writing of the document — a scan read
again, a PDF read again, a transfer, «Сохранить» of the card with the number untouched — and is cleared only by

* the storekeeper's word: the number itself, his name and the time, a mark in `fixes`; or
* a person changing the quantity to another number.

Rows written before the marks were kept, and what stands in a table without one, are judged by the same arithmetic when
they are read (`doubts`). An ЭДО document has its own numbers and is never doubted.

What another writing of a document does with the rows is one call: `snapshot` before the old rows go, `settle` after the
new ones are in; `settle_copies` when the document may be another copy of a known one."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from difflib import SequenceMatcher
from types import SimpleNamespace
from typing import Any
from uuid import UUID

from sqlalchemy import or_, select

from app.shared.doc_reader import closing
from app.shared.doc_reader.quantities import CHECK_QUANTITY, CHECK_UNREAD, RowCheck

from .infrastructure import UpdDocumentRow, UpdLineRow

READ, MANUAL = "google", "manual"  # the sources of a row: a reader's, the buyer's
EDO = "edo"
CONFIRMED = "количество подтвердил кладовщик"
_FITS = re.compile(r"^сумма строки подходит к количеству от ([\d.]+) до ([\d.]+)$")
_MARKS = (CHECK_QUANTITY, CHECK_UNREAD)
SAME_NAME = 0.8  # one printed name read twice; below it a storekeeper's number does not move to the row
NONE = RowCheck()


@dataclass(frozen=True)
class Kept:
    """A row as it was before the document is written anew."""

    id: UUID
    source: str
    seq: int
    name: str
    quantity: Decimal | None
    price: Decimal | None
    net: int | None
    gross: int | None
    vat_rate: str
    is_service: bool
    issues: str
    fixes: str


@dataclass(frozen=True)
class Before:
    rows: tuple[Kept, ...]
    doubts: dict[UUID, RowCheck]


def _parts(text: str | None) -> list[str]:
    return [part for part in (text or "").split("; ") if part]


def _with(text: str | None, *marks: str) -> str:
    return "; ".join(dict.fromkeys([*_parts(text), *marks]))


def name_key(name: str | None) -> str:
    return " ".join(str(name or "").split()).casefold()


def marks_of(row: Any) -> list[str]:
    """What the card shows of a row besides its own checks: the stored doubt."""
    return [part for part in _parts(row.issues) if part in _MARKS or _FITS.match(part)]


def words_of(row: Any) -> list[str]:
    """The storekeeper's word on the row."""
    return [part for part in _parts(row.fixes) if part.startswith(CONFIRMED)]


def confirmed(row: Any) -> bool:
    return bool(words_of(row))


def stored(row: Any) -> RowCheck:
    marks = marks_of(row)
    fits = next((found for part in marks if (found := _FITS.match(part))), None)
    return RowCheck(next((part for part in marks if part in _MARKS), ""), (float(fits[1]), float(fits[2])) if fits else None)


def marks(check: RowCheck, *, fits: bool = False) -> str:
    """The doubt as it is stored. `fits` — also the room a cheap piece leaves in the row's sum: only for a reader that
    keeps no sums, the rest is worked out from them."""
    room = f"сумма строки подходит к количеству от {check.fits[0]:.3f} до {check.fits[1]:.3f}" if fits and check.fits else ""
    return "; ".join(part for part in (check.text, room) if part)


def as_read(rows: Iterable[Any]) -> list[SimpleNamespace]:
    """The registry's rows with the reader's field names, sums in rubles."""
    return [SimpleNamespace(
        qty=float(row.quantity) if row.quantity is not None else None, price=float(row.price) if row.price is not None else None,
        net=row.net / 100 if row.net is not None else None, gross=row.gross / 100 if row.gross is not None else None,
        vat_rate=row.vat_rate or "", fixes=row.fixes or "", is_service=row.is_service) for row in rows]


def in_force(rows: Sequence[Any]) -> list[Any]:
    """The rows the document speaks with: the buyer's, when he has his own version."""
    return [row for row in rows if row.source == MANUAL] or list(rows)


def pairs(rows: Sequence[Any], others: Sequence[Any]) -> list[tuple[Any, Any]]:
    """The same rows of two writings of one document: by the printed name and the №, then by the name in their order
    (one name on two rows is two rows), then by the № alone (the name was read or typed otherwise)."""
    left, right, found = list(rows), list(others), []

    def take(key) -> None:
        free: dict[Hashable, list[Any]] = {}
        for other in right:
            free.setdefault(key(other), []).append(other)
        for row in list(left):
            if same := free.get(key(row)):
                other = same.pop(0)
                left.remove(row)
                right.remove(other)
                found.append((row, other))

    take(lambda row: (name_key(row.name), row.seq))
    take(lambda row: name_key(row.name))
    take(lambda row: row.seq)
    return found


def doubts(origin: str, rows: Sequence[Any]) -> dict[UUID, RowCheck]:
    """Row → the doubt about its quantity; every row of the document, both sources, only those with one."""
    if origin == EDO:
        return {}
    read = [row for row in rows if row.source == READ]
    found: dict[UUID, RowCheck] = {}
    for row, worked_out in zip(read, closing.row_checks(as_read(read))):
        if confirmed(row) or row.is_service:
            continue
        kept = stored(row)
        found[row.id] = RowCheck(kept.text or worked_out.text, worked_out.fits or kept.fits)
    own = [row for row in rows if row.source == MANUAL]
    twins = {row.id: other for row, other in pairs(own, read)}
    for row in own:
        if confirmed(row) or row.is_service:
            continue
        twin = twins.get(row.id)
        # A number the buyer left as it was read is the reader's, whoever pressed «Сохранить».
        untouched = twin is not None and twin.quantity == row.quantity
        kept = stored(row)
        found[row.id] = kept if kept != NONE or not untouched else found.get(twin.id, NONE)
    return {key: check for key, check in found.items() if check != NONE}


def snapshot(session, document_id: str, origin: str) -> Before:
    rows = tuple(Kept(**{name: getattr(row, name) for name in Kept.__dataclass_fields__})
                 for row in session.scalars(select(UpdLineRow).where(UpdLineRow.document_id == document_id).order_by(UpdLineRow.seq)))
    return Before(rows, doubts(origin, rows))


def settle(session, document_id: str, origin: str, before: Before) -> None:
    """After a reader's rows were written anew: what was in doubt stays so, a confirmed quantity stays the storekeeper's,
    and the new doubts are stored."""
    if origin == EDO:
        return
    session.flush()
    rows = list(session.scalars(select(UpdLineRow).where(UpdLineRow.document_id == document_id).order_by(UpdLineRow.seq)))
    read = [row for row in rows if row.source == READ]
    _carry(read, [row for row in before.rows if row.source == READ], before.doubts)
    for row in read:
        check = doubts(origin, rows).get(row.id, NONE) if not confirmed(row) else NONE
        if check.text and not stored(row).text:
            row.issues = _with(row.issues, check.text)


def _carry(rows: Sequence[UpdLineRow], were: Sequence[Kept], held: Mapping[UUID, RowCheck]) -> None:
    for row, was in pairs(rows, were):
        if confirmed(row):
            continue
        if confirmed(was) and SequenceMatcher(None, name_key(row.name), name_key(was.name)).ratio() >= SAME_NAME:
            confirm(row, was.quantity, *words_of(was))
        elif (check := held.get(was.id)) and check.text and not stored(row).text:
            row.issues = _with(row.issues, check.text)


def settle_copies(session, document: UpdDocumentRow) -> None:
    """One УПД scanned twice is two documents, and either may become the one in force (`upd_twins`): what is known of a
    quantity by the other copies — a doubt, the storekeeper's word — is known of this one's too."""
    if document.origin == EDO:
        return
    session.flush()
    main = document.twin_of or document.id
    copies = session.scalars(select(UpdDocumentRow).where(
        or_(UpdDocumentRow.id == main, UpdDocumentRow.twin_of == main), UpdDocumentRow.id != document.id).order_by(UpdDocumentRow.id))
    rows = [row for row in session.scalars(select(UpdLineRow).where(UpdLineRow.document_id == document.id).order_by(UpdLineRow.seq))
            if row.source == READ]
    for copy in copies.all():
        before = snapshot(session, copy.id, copy.origin)
        _carry(rows, in_force(before.rows), before.doubts)


def settle_card(session, document_id: str, origin: str, before: Before) -> None:
    """After the buyer's «Сохранить»: a number he did not change keeps its doubt or the storekeeper's word."""
    if origin == EDO:
        return
    session.flush()
    own = list(session.scalars(select(UpdLineRow).where(
        UpdLineRow.document_id == document_id, UpdLineRow.source == MANUAL).order_by(UpdLineRow.seq)))
    for row, was in pairs(own, in_force(before.rows)):
        if row.quantity != was.quantity:
            continue
        if confirmed(was):
            row.fixes = _with(row.fixes, *words_of(was))
        elif check := before.doubts.get(was.id):
            row.issues = _with(row.issues, *_parts(marks(check, fits=stored(was).fits is not None)))


def confirm(row: UpdLineRow, quantity: Decimal | None, *words: str) -> None:
    row.quantity = quantity
    row.fixes = _with(row.fixes, *words)
    doubt = set(marks_of(row))
    row.issues = "; ".join(part for part in _parts(row.issues) if part not in doubt)


def word(name: str, now: datetime, number: str, read: str) -> str:
    return f"{CONFIRMED} {name.replace(';', ',')} {now:%d.%m.%Y %H:%M}: {number}, в разборе — {read or 'не прочитано'}"


def words_version(rows: Iterable[Any]) -> str:
    """Changes with every confirmation: a card opened before one does not write its old numbers over it. «» — none."""
    words = sorted(word for row in rows for word in words_of(row))
    return hashlib.sha1("\n".join(words).encode("utf-8")).hexdigest()[:16] if words else ""
