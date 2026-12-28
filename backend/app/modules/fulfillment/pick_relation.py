"""«Набрано» against the КД article (owner 17.12.2026, after the release of #1472): is the picked lot the same part,
a more specific article of it, or a replacement?

The «замена» badge must mean something (production: 14 of 18 picked rows carried it, most of them the same article
written differently). So both sides are compared maker-free and with the shop's spellings normalised, reusing the
shared keys: `fold` / `compact` (case, Cyrillic/Latin twins, decimal comma, separators), `article_key` (leading zeros
of a Molex number) and `standalone_maker` (a maker named as a word):

- the type word in front («Трубка», «Компаунд») and quotes are not part of the article; «нг» after a series
  («ТУТнг») is not either; a ratio in brackets «(2:1)» is dropped; units and decimal zeros are folded («6мм» = «6,0»);
- a different colour, in the article or in the name, is a replacement even when the articles are equal: the lots of every
  colour carry one article («НВ-4 0,5» красный → «НВ-4 0,5» синий, 28.12.2026);
- SAME — the same series/code and the same stated numbers and colours («Трубка ТВ-40 16мм белая» = «ТВ-40 16 белая»,
  «Molex 39012060» = «0039012060»); a colour stated on one side only does not matter;
- REFINED («уточнение артикула», no badge) — one code continues the other at a boundary («DS1035-78M» →
  «DS1035-78-MBNS», «TS-1» → «TS-1-BLACK»), a size stated on one side only («МГТФ 0,2» → «МГТФ»), or the КД names
  no article at all («Компаунд» → «ЭЗК-6»);
- REPLACED («замена») — a different size, section, pin count or colour where BOTH sides state it («ТВ-40 15мм» →
  «ТВ-40 16», «XHP-4» → «XHP-6», чёрная → белая), or two different codes;
- UNSURE — nothing to compare on the lot's side: a neutral tooltip, never the badge.

Pure rules, no I/O.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from app.shared import article_match
from app.shared.article_key import article_key
from app.shared.article_maker import KNOWN_MAKERS, normalize_maker, standalone_maker
from app.shared.article_match import colours, compact, fold

SAME = "same"
REFINED = "refined"
REPLACED = "replaced"
UNSURE = "unsure"
# The worst of several picked lots decides the row.
SEVERITY = {"": 0, SAME: 1, REFINED: 2, UNSURE: 3, REPLACED: 4}

_TOKENS = re.compile(r"[\s;«»\"'“”„]+|,(?!\d)")  # «6,0» stays one number
_RATIO = re.compile(r"\(?\s*\d+(?:[.,]\d+)?\s*:\s*\d+(?:[.,]\d+)?\s*\)?")
_NUMBER = re.compile(r"^(\d+(?:\.\d+)?)(?:/(\d+(?:\.\d+)?))?(?:мм2|мм²|мм|mm2|mm|м|m|awg|ом|шт)?\.?$")
_FLAME = re.compile(r"(?<=[А-ЯЁA-Z])нг(?:-ls)?$")


@dataclass(frozen=True)
class _Parsed:
    code: str  # the series / article letters and digits, joined: «тв40», «39012060», «ds103578m»
    numbers: frozenset[str]  # stated sizes: «12», «0.2», «2/1»
    colours: frozenset[article_match.Colour]


def _number(text: str) -> str:
    try:
        return format(Decimal(text).normalize(), "f")
    except InvalidOperation:
        return text


def _parse(text: str, maker: str) -> _Parsed:
    code: list[str] = []
    numbers: set[str] = set()
    said: set[article_match.Colour] = set()
    for raw in _TOKENS.split(_RATIO.sub(" ", str(text or ""))):
        raw = raw.strip("()[].")
        if not raw or normalize_maker(raw) in KNOWN_MAKERS:
            continue
        raw = _FLAME.sub("", raw)
        token = fold(raw)
        words = [colours(word) for word in raw.split("/")]
        if all(words):  # «черная», «белый/синий» — a colour, not a part of the article
            said.update(*words)
            continue
        size = _NUMBER.match(token)
        if size and code:  # a size after the series; a bare number in front is the article itself (Molex)
            numbers.add("/".join(_number(part) for part in size.groups() if part))
            continue
        if any(char.isdigit() for char in raw):
            code.append(compact(article_key(raw, manufacturer=maker if maker != "CONFLICT" else "")))
        elif sum(char.isupper() for char in raw[:2]) == 2:  # «МГТФ», «ТУТ»: a series written in capitals
            code.append(compact(raw))
        # any other word («Трубка», «Banana», «Компаунд») is the type, not the article
    return _Parsed("".join(code), frozenset(numbers), frozenset(said))


def _continues(short: str, long: str, long_text: str) -> bool:
    """`long` continues `short` at a boundary: «ds103578m» → «ds103578mbns»; «xhp4» → «xhp40» is another number."""
    if not short or not long.startswith(short) or short == long:
        return False
    if short[-1].isdigit() and long[len(short)].isdigit():
        # Digits run on — unless the original text separates them («DS1045-50-PA1-02»).
        seen, folded = 0, fold(long_text)
        for index, char in enumerate(folded):
            if re.match(r"[0-9a-zа-я]", char):
                seen += 1
                if seen == len(short):
                    rest = folded[index + 1:]
                    return bool(rest) and not rest[0].isalnum()
        return False
    return True


def _spelling(text: str) -> str:
    """The article without case, twins and separators — but a decimal point stays: «2,5» is not «25»."""
    return re.sub(r"(?<!\d)\.|\.(?!\d)|[^0-9a-zа-я.]", "", fold(text))


def other_colour(kd_article: str, kd_name: str, lot_article: str, lot_name: str, where: str = "КБ") -> str:
    """«партия синяя, в КБ красный» — the lot and the position name colours and share none; '' — they do not differ."""
    kd, lot = colours(kd_article, kd_name), colours(lot_article, lot_name)
    if not article_match.differ(kd, lot):
        return ""
    return f"партия {article_match.colour_text(lot, feminine=True)}, в {where} {article_match.colour_text(kd)}"


def picked_article(kd_article: str, kd_name: str, lot_article: str, lot_name: str) -> str:
    """«Набрано»: the lot's article; of a lot in another colour whose article does not say so — with the colour
    in front («синий · НВ-4 0,5»: a narrow cell cuts the end), or «замена» would stand beside two equal articles. A lot
    without an article shows its name there."""
    article = str(lot_article or "").strip()
    if not other_colour(kd_article, kd_name, lot_article, lot_name) or colours(article):
        return article
    return f"{article_match.colour_text(colours(lot_name))} · {article}" if article else str(lot_name or "").strip()


def relation(kd_article: str, lot_article: str, kd_name: str = "", lot_name: str = "") -> str:
    """SAME / REFINED / REPLACED / UNSURE of the picked lot's article against the КД article; '' — no КД article. The names
    only add their colours: another colour is REPLACED whatever the articles are."""
    kd_article, lot_article = str(kd_article or "").strip(), str(lot_article or "").strip()
    if other_colour(kd_article, kd_name, lot_article, lot_name):
        return REPLACED
    if not kd_article:
        return ""
    if not lot_article:
        return UNSURE
    maker = standalone_maker(kd_article, lot_article)
    if _spelling(kd_article) == _spelling(lot_article):
        return SAME
    kd, lot = _parse(kd_article, maker), _parse(lot_article, maker)
    if not kd.code:
        return REFINED if lot.code else UNSURE  # the КД names a type («Компаунд»), not an article
    if not lot.code:
        return UNSURE
    if kd.numbers and lot.numbers and kd.numbers != lot.numbers:
        return REPLACED
    if article_match.differ(kd.colours, lot.colours):
        return REPLACED
    if kd.code == lot.code:
        return REFINED if bool(kd.numbers) != bool(lot.numbers) else SAME
    if _continues(kd.code, lot.code, lot_article) or _continues(lot.code, kd.code, kd_article):
        return REFINED
    return REPLACED


def overall(kd_article: str, lot_articles) -> str:
    """The row's relation over every picked lot: the worst one."""
    return worst(relation(kd_article, article) for article in lot_articles)


def worst(relations) -> str:
    """Of several lots' relations the one that decides the row; '' — none."""
    return max(relations, key=SEVERITY.__getitem__, default="")
