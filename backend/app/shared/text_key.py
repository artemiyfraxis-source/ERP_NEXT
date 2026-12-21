"""One canonical key of a text that names a «База данных» record by hand (an article, a mark, a name) and the lock that
serialises its readers and writers.

The rest of the code treats hyphen, space and case as one key (`references.domain.cable_key`: «RG-316» = «RG 316» =
«rg316»); this is that key, widened to every dash and case-folded in Python (PostgreSQL with the C locale does not lower
Cyrillic). Latin and Cyrillic look-alikes are NOT equated: «A» and «А» are two different texts."""

from __future__ import annotations

import re
from collections.abc import Iterable

_STRIP = re.compile(r"[\s\-\u2010-\u2015\u2212]")
_PARTS = re.compile(r"[;/|\n\r]|,\s")


def canonical_key(value: object) -> str:
    return _STRIP.sub("", str(value or "").casefold())


def key_parts(value: object) -> set[str]:
    """The keys a cell holds: the whole cell and each item of a list («A; B», «A/B», «A, B»); empty ones dropped."""
    text = str(value or "")
    parts = {canonical_key(text), *(canonical_key(part) for part in _PARTS.split(text))}
    parts.discard("")
    return parts


def lock_text_keys(session, values: Iterable[object]) -> None:
    """Holds the transaction-scoped advisory lock of each key (sorted: two holders never wait on each other's second key).
    PostgreSQL only — SQLite has one writer. The delete of a record and the writers that add a use of its text by hand
    (lot intake, kit set save) take it, so the delete's check cannot miss a use committed a moment later."""
    if session.get_bind().dialect.name != "postgresql":
        return
    from sqlalchemy import text
    keys = sorted({key for value in values for key in key_parts(value)})
    for key in keys:
        session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": f"refkey:{key}"})
