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


# --- the same key in SQL: no lower(), no ILIKE (their Cyrillic depends on the database locale) ---

_UPPER = "ABCDEFGHIJKLMNOPQRSTUVWXYZАБВГҐДЕЁЄЖЗИІЇЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ"
_LOWER = "abcdefghijklmnopqrstuvwxyzабвгґдеёєжзиіїйклмнопрстуфхцчшщъыьэюя"
# every character `canonical_key` drops: Unicode white space (`\s`) and the dashes
_DROPPED = ("\t\n\r\x0b\x0c\x1c\x1d\x1e\x1f \x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
            "\u2028\u2029\u202f\u205f\u3000-\u2010\u2011\u2012\u2013\u2014\u2015\u2212")


def _quoted(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def sql_canonical(column, dialect_name: str | None = None):
    """SQL expression equal to `canonical_key(column)` for Latin (A–Z), Cyrillic (А–Я, Ё, Ґ, Є, І, Ї), digits, white space
    and dashes — the alphabets of the shop's articles. Compiled per dialect: PostgreSQL one `translate`; others (SQLite has no
    `translate`) a chain of `replace`. Compare it to a key made by `canonical_key`; other alphabets are compared exactly by
    the caller in Python. `dialect_name` is kept for callers; the compiler picks the dialect itself."""
    return _CanonicalSql(column)


from sqlalchemy import String  # noqa: E402
from sqlalchemy.ext.compiler import compiles  # noqa: E402
from sqlalchemy.sql.expression import FunctionElement  # noqa: E402


class _CanonicalSql(FunctionElement):
    type = String()
    name = "canonical_key"
    inherit_cache = True


@compiles(_CanonicalSql)
def _canonical_default(element, compiler, **kw):
    expression = compiler.process(element.clauses, **kw)
    for upper, lower in zip(_UPPER, _LOWER):
        expression = f"replace({expression}, {_quoted(upper)}, {_quoted(lower)})"
    for char in _DROPPED:
        expression = f"replace({expression}, {_quoted(char)}, '')"
    return expression


@compiles(_CanonicalSql, "postgresql")
def _canonical_postgresql(element, compiler, **kw):
    return f"translate({compiler.process(element.clauses, **kw)}, {_quoted(_UPPER + _DROPPED)}, {_quoted(_LOWER)})"


_ARTICLE_KEY = re.compile(r"артикул|article|^art$|part.?n(?:o|um)|партномер", re.IGNORECASE)


def article_values(document: object) -> list[str]:
    """The texts a document holds under an article-like key («article», «art», «Артикул…») — what an issued card or a kit
    set names records by."""
    found: list[str] = []
    if isinstance(document, dict):
        for name, value in document.items():
            if isinstance(value, str) and _ARTICLE_KEY.search(str(name)) and value.strip():
                found.append(value)
            else:
                found += article_values(value)
    elif isinstance(document, (list, tuple)):
        for item in document:
            found += article_values(item)
    return found


def lock_text_keys(session, values: Iterable[object]) -> None:
    """Holds the transaction-scoped advisory lock of each key (sorted: two holders never wait on each other's second key).
    PostgreSQL only — SQLite has one writer. The delete of a record and the writers that add a use of its text by hand
    (lot intake, kit set save) take it, so the delete's check cannot miss a use committed a moment later."""
    if session is None or session.get_bind().dialect.name != "postgresql":
        return
    from sqlalchemy import text
    keys = sorted({key for value in values for key in key_parts(value)})
    for key in keys:
        session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": f"refkey:{key}"})
