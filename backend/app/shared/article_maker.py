"""«XHP-4@JST» → article «XHP-4», manufacturer «JST» (owner 23.10.2026: «можем вырезать производителя из артикула и
писать его отдельно»).

The old warehouse wrote the maker into the article after «@», sometimes with the pack size («SXH-001T-P0.6##6000@JST»,
«SPH-002T-P0.5L##8000@JST упаковка 8000 шт»), a space before «@» («0500588001 @MOLEX») or a description after a comma
(«SMA-LC174P@RUICHI, SMA-Male R/A RG174/RG316»). Kits, BOMs, the reference DB and receiving hold the bare article, so
the lot keeps the bare one and the maker goes to «Производитель».

Conservative: only a trailing «@token» of 2..20 letters, digits, spaces, «&» or «-» (with at least one letter) is a
maker — «info@mail.ru» or «@MOLEX SH12501-7Y china (на тесты)» stay as they are. The article itself is never
normalized (Molex hyphens and leading zeros stay as written: matching works on keys elsewhere).

`split_article_cell` is the split the server makes: it keeps whole a text `split_article_maker` would take apart at the
wrong place («1,5-8@КВТ», «МТ-2К@RUICHI 6х2»). `split_article_maker` alone stays for purchasing's quote import.

Pure rules, no I/O. Migration 0146_split_article_maker holds a frozen copy; the frontend mirrors are
`frontend/src/warehouseReceiptLogic.ts` `splitArticleMaker` and `splitArticleCell`.
"""

from __future__ import annotations

import re
from typing import NamedTuple

# «упаковка 8000 шт» (also «упаковки по 5 000 шт.») at the very end.
_PACK_WORDS = re.compile(r"[\s,;]*упаковк[аеиу]\s*(?:по\s*)?(\d[\d\s]*?)\s*шт\.?\s*\Z", re.IGNORECASE)
# «##6000» at the very end of the article.
_PACK_HASH = re.compile(r"\s*##\s*(\d+)\s*\Z")
_MAKER = re.compile(r"[0-9A-Za-zА-Яа-яЁё][0-9A-Za-zА-Яа-яЁё &\-]{0,18}[0-9A-Za-zА-Яа-яЁё]")
_LETTER = re.compile(r"[A-Za-zА-Яа-яЁё]")
_LATIN = re.compile(r"[A-Za-z]")
_UNIT_SUFFIX = re.compile(r"(?<=\d)(?:мм|см|м|шт|кг|г|mm|cm|m)")
_SIZE_ONLY = re.compile(r"[\d,./*xх×X²]+")
# A maker's number with no letter in it («89709@MOLEX», «174047-2@TYCO», «1-1318853-3»): a code too, before «@MAKER».
_MAKER_NUMBER = re.compile(r"\d{5,}(?:-\d{1,4})?|\d-\d{5,}-\d")
# A colour as a whole word («белая», not the maker «Белкаб»), and what ends the maker after «@»: a note or a pack.
_COLOUR_WORD = re.compile(
    r"(?:бел|ч[её]рн|красн|син|зел[её]н|ж[её]лт|прозрачн|сер|оранжев|коричнев|фиолетов|голуб|розов)"
    r"(?:ый|ий|ой|ая|яя|ое|ее|ые|ие)?", re.I,
)
_AFTER_MAKER = re.compile(r",|упаковк", re.I)
# Cyrillic letters drawn like Latin ones: «МOLЕХ» typed with a Russian М, Е, Х is MOLEX.
_TWINS = str.maketrans("АВЕКМНОРСТХУаеорсху", "ABEKMHOPCTXYaeopcxy")
_ALIASES = {
    "CONFLY": "CONNFLY",
    "CONDAR": "SCONDAR",  # SCT… housings are Scondar's
    "CHINA": "Китай",
    "КИТАЙ": "Китай",
}


class ArticleSplit(NamedTuple):
    article: str  # the bare article, trimmed
    maker: str  # normalized maker, "" when the text had none
    pack_qty: int | None  # «##6000» / «упаковка 6000 шт»
    note: str  # text after «@MAKER,» — a description, not part of the article


def normalize_maker(value: object) -> str:
    """«Molex» → «MOLEX», «RUICHI,» → «RUICHI», «CONFLY» → «CONNFLY», «china» → «Китай»."""
    text = " ".join(str(value or "").split()).strip(" .,;:")
    if not text:
        return ""
    if _LATIN.search(text):
        text = text.translate(_TWINS)
    text = text.upper()
    return _ALIASES.get(text, text)


# Makers named as a standalone word in a row («Molex 39012060»): procurement's document matching and the kit's «Набрано».
KNOWN_MAKERS = frozenset({
    "MOLEX", "JST", "HIROSE", "JAE", "TE", "CONNFLY", "AMASS", "AMP",
    "RUICHI", "SCONDAR", "WEIPU", "CNLINKO", "SAMTEC", "ROSENBERGER",
})
_WORDS = re.compile(r"[\s,;()\[\]«»\"']+")


def standalone_maker(*texts: object) -> str:
    """The one known maker named as a separate word in the texts (never a substring of a part number); AMP is TE;
    «CONFLICT» when two makers are named, '' when none."""
    makers = {"TE" if maker == "AMP" else maker
              for text in texts for word in _WORDS.split(str(text or "")) if word
              if (maker := normalize_maker(word)) in KNOWN_MAKERS}
    return next(iter(makers)) if len(makers) == 1 else ("CONFLICT" if makers else "")


def _pack(digits: str) -> int | None:
    number = re.sub(r"\s", "", digits)
    return int(number) if number.isdigit() and int(number) > 0 else None


def split_article_maker(text: object) -> ArticleSplit:
    """The article as typed → (bare article, maker, pack size, note). Text without a maker tail comes back trimmed."""
    value = str(text or "").strip()
    pack: int | None = None
    note = ""
    maker = ""
    words = _PACK_WORDS.search(value)
    if words and words.start() > 0:
        pack = _pack(words.group(1))
        value = value[: words.start()].rstrip()
    at = value.rfind("@")
    if at > 0:
        head, tail = value[:at], value[at + 1:]
        name, _, rest = tail.partition(",")
        name = name.strip().rstrip(".;:")
        if "@" not in head and head.strip() and _MAKER.fullmatch(name) and _LETTER.search(name):
            maker = normalize_maker(name)
            note = " ".join(rest.split())
            value = head.rstrip()
    hashed = _PACK_HASH.search(value)
    if hashed and hashed.start() > 0:
        pack = pack or _pack(hashed.group(1))
        value = value[: hashed.start()].rstrip()
    return ArticleSplit(value, maker, pack, note)


def is_size(token: str) -> bool:
    return bool(_SIZE_ONLY.fullmatch(_UNIT_SUFFIX.sub("", token)))


def is_code(token: str) -> bool:
    """A part number rather than a word or a size."""
    if token.isdigit():
        return len(token) >= 6  # Molex 0430250600
    if len(token) < 2 or is_size(token):
        return False
    digits = sum(char.isdigit() for char in token)
    letters = _LETTER.findall(token)
    if digits and letters:
        return True
    head, separator, tail = token.partition("-")
    return bool(separator and any(c.isupper() for c in head) and any(c.isupper() for c in tail))


def split_article_cell(text: object) -> ArticleSplit:
    """The one split of an article cell on the server — what the screen shows is what the lot gets. `split_article_maker`
    («XHP-4@JST», the pack size and the note taken off), but only when the word before «@» is a code itself (not the
    «5-8» of «1,5-8@КВТ») and after «@» stands a maker and nothing else (no size or colour, which would be lost:
    «МТ-2К@RUICHI 6х2»). Otherwise the whole text is the article. The screen applies the same rule
    (`splitArticleCell`); both run the cases of `tests/warehouse/fixtures/article-maker-cell.json`."""
    split = split_article_maker(text)
    if not split.maker:
        return split
    value = str(text or "").strip()
    code = (split.article.split() or [""])[-1]  # the word at «@»: «НШВИ 1,5-8@КВТ» ends in a size, not a code
    words = [word.strip(".;:") for word in _AFTER_MAKER.split(value.rpartition("@")[2])[0].split()]
    numbered = len(words) > 1 and any(char.isdigit() for word in words for char in word)  # one word may: «3M»
    if (not (is_code(code) or _MAKER_NUMBER.fullmatch(code)) or numbered
            or any(is_size(word) or _COLOUR_WORD.fullmatch(word) for word in words)):
        return ArticleSplit(value, "", None, "")
    return split


def split_extras(split: ArticleSplit) -> str:
    """What the split took off besides the maker, as a line for «Описание»: the note and «упаковка N шт»."""
    parts = [split.note] if split.note else []
    if split.pack_qty:
        parts.append(f"упаковка {split.pack_qty} шт")
    return "; ".join(parts)


def with_extras(description: object, extras: str) -> str:
    """«Описание» with the extras appended once (a description that already says it stays as it is)."""
    current = str(description or "").strip()
    if not extras or extras.casefold() in current.casefold():
        return current
    return f"{current}; {extras}" if current else extras
