"""«Возможно есть»: which warehouse lots may be a КД position (owner, 12.10.2026; by name first — owner, 13.10.2026).

The warehouse articles are not normalized yet, so a КД position and the lot of the same part often differ in hyphens,
case, Cyrillic/Latin twins or wording. The position's «Наименование» is what the warehouse calls the part (owner,
13.10: «сверка нужно не по артикулу КД а по наименованию с артикулом на складе» — «BL2018P-04 / SMP-04V-BC» is the lot
SMP-04V-BC), so a lot is compared by the NAME first and by the КД article only when the name finds nothing.

By name (``Match.basis == "name"``), the name against the lot's article:

- ``exact`` ``name_article`` — the same text after trim, case and Cyrillic/Latin twins (А ↔ A, С ↔ C …);
- ``fuzzy`` ``name_separators`` (the same letters and digits without hyphens, spaces, dots), ``name_in`` (a code-like
  name stands inside the lot's article or name, or the lot's article inside the name), ``name_wire`` (the same series,
  size and colour: «НВ4 0,2 красный» ↔ «НВ-4 0,20 красн.»).

By the КД article (``basis == "article"``), the fallback: ``exact``; ``fuzzy`` with ``separators``, ``in_name`` (the
article inside the lot's article or name, or the other way round), ``wire``, ``name`` (the lot's name is the same name).

Another colour (28.12.2026): a lot any rule above found, when both sides name colours and share none, is
``fuzzy-other_colour`` whatever the rule was — never exact, the last of the lookalikes. The lots of every colour carry one
article, so an equal article alone took the blue lot for the red position. One side without a colour — as before.

Pure rules, no I/O; the screen colours its rows by the kind, says by what the lot matched, and the binding log keeps
the label next to the lot.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from functools import lru_cache
from collections.abc import Iterable
from dataclasses import dataclass

EXACT = "exact"
FUZZY = "fuzzy"
MANUAL = "manual"

# Cyrillic letters drawn like Latin ones: both sides fold to Latin, so «НВ4» and «HB4» are one article.
_TWINS = str.maketrans({
    "а": "a", "в": "b", "е": "e", "ё": "e", "к": "k", "м": "m", "н": "h", "о": "o", "р": "p", "с": "c", "т": "t",
    "у": "y", "х": "x",
})
_MIN_CODE = 4
_COLOR_PREFIX = 3


# «name_kd» (warehouse walk 09.12): the name matched the lot only fuzzily AND the КД article is the lot's article — the
# same part matched both ways («Корпус JST XHP-4» / XHP-4 and the lot XHP-4), exact. The КД article alone never is
# (owner 13.10: stock is matched by the NAME).
_NAME_RULES = ("name_article", "name_kd", "name_separators", "name_in", "name_wire")
_ARTICLE_RULES = ("", "separators", "in_name", "wire", "name")
OTHER_COLOUR = "other_colour"  # any of the rules above, and the colours of the two sides differ


@dataclass(frozen=True)
class Match:
    kind: str  # exact | fuzzy
    rule: str  # one of _NAME_RULES (by the name) or _ARTICLE_RULES ("" — the same КД article), or OTHER_COLOUR
    named: bool = False  # OTHER_COLOUR only: the lot was found by the name, not by the КД article

    @property
    def basis(self) -> str:
        """What the lot matched by: «name» — the position's name, «article» — the КД article."""
        return "name" if self.named or self.rule in _NAME_RULES else "article"

    @property
    def label(self) -> str:
        return self.kind if not self.rule else f"{self.kind}-{self.rule}"


@lru_cache(maxsize=50_000)
def _fold(text: str) -> str:
    cleaned = re.sub(r"\s+", " ", text.strip()).casefold().replace(",", ".")
    return cleaned.translate(_TWINS)


def fold(value: object) -> str:
    """Case, spaces and Cyrillic twins out of the way; a decimal comma is a dot."""
    return _fold(str(value or ""))


@lru_cache(maxsize=50_000)
def _compact(text: str) -> str:
    return re.sub(r"[^0-9a-zа-я]", "", _fold(text))


def compact(value: object) -> str:
    """Only letters and digits of the folded value: hyphens, spaces, dots and slashes are not part of the article."""
    return _compact(str(value or ""))


# The colours an article or a name may say: (name, the shortest abbreviation read, English words), base colours of a
# two-colour wire first. The one palette of the kit desk («замена» in `fulfillment.pick_relation`, OTHER_COLOUR here);
# `references.core_colors` is the wire base's own, this package may not import it — test_article_colours checks that its
# colours are read here too. Gold, silver and natural are left out: in a contact's name they are the plating.
_PALETTE: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("белый", "бел", ("white",)), ("чёрный", "черн", ("black",)), ("красный", "крас", ("red",)),
    ("синий", "син", ("blue",)), ("голубой", "голуб", ()), ("жёлтый", "желт", ("yellow",)),
    ("зелёный", "зел", ("green",)), ("серый", "сер", ("grey", "gray")), ("оранжевый", "оранж", ("orange",)),
    ("коричневый", "коричн", ("brown",)), ("фиолетовый", "фиолет", ("violet", "purple")),
    ("розовый", "розов", ("pink",)), ("бирюзовый", "бирюз", ("turquoise",)), ("бордовый", "бордов", ("burgundy",)),
    ("бежевый", "бежев", ("beige",)), ("малиновый", "малинов", ()), ("сиреневый", "сиренев", ("lilac",)),
    ("оливковый", "оливков", ("olive",)), ("прозрачный", "прозр", ("clear", "transparent")),
)
_ENDINGS = ("ый", "ий", "ой", "ая", "яя", "ое", "ее", "ые", "ие", "ого", "его", "ую", "юю", "ым", "им", "ых", "их",
            "о", "е")  # the last two — the first half of «бело-синий», «сине-белый»
Colour = tuple[str, ...]  # («синий»,), or the colours of one two-colour thing in the palette's order


def _colour_words() -> dict[str, str]:
    """Every whole word that names a colour → the colour. Whole words only: «серия», «серебро», «синхронный» are not."""
    words: dict[str, str] = {}
    for name, short, english in _PALETTE:
        base = _fold(name)[:-2]
        words.update({base[:length]: name for length in range(len(short), len(base) + 1)})
        words.update({base + _fold(ending): name for ending in _ENDINGS})
        words.update({word: name for word in english})
    return words


_COLOUR_WORDS = _colour_words()
_COLOUR_ORDER = {name: index for index, (name, _short, _english) in enumerate(_PALETTE)}
_SHADES = frozenset(_fold(shade) for shade in ("тёмно", "светло", "ярко", "бледно"))  # «тёмно-синий» is a blue
_RUN = re.compile(r"[0-9a-zа-я]+(?:-[0-9a-zа-я]+)*")


@lru_cache(maxsize=50_000)
def _colours_of(text: str) -> frozenset[Colour]:
    found: set[Colour] = set()
    for run in _RUN.findall(_fold(text)):
        names = [_COLOUR_WORDS.get(part) for part in run.split("-") if part not in _SHADES]
        if names and all(names):
            found.add(tuple(sorted(set(names), key=_COLOUR_ORDER.__getitem__)))
    return frozenset(found)


def colours(*texts: object) -> frozenset[Colour]:
    """The colours the texts name as whole words («чёрная», «черн.», «black»); «бело-синий» is ONE colour, of a two-colour
    wire, «белый/синий» and «белый, синий» are two. A colour glued into a code («TS-1-BLACK») is not read."""
    return frozenset().union(*(_colours_of(str(text or "")) for text in texts))


def differ(kd: frozenset[Colour], lot: frozenset[Colour]) -> bool:
    """Both sides name colours and share none. «белый/синий» and «бело-синий» are the same two colours."""
    return bool(kd and lot) and not kd & lot and {part for one in kd for part in one} != {part for one in lot for part in one}


def colour_text(named: frozenset[Colour], feminine: bool = False) -> str:
    """«красный», «бело-синий, чёрный»; `feminine` — «красная» (партия)."""
    def shown(colour: Colour) -> str:
        soft = [name.endswith("ний") for name in colour]
        first = [name[:-2] + ("е" if soft[index] else "о") for index, name in enumerate(colour[:-1])]
        last = colour[-1][:-2] + ("яя" if soft[-1] else "ая") if feminine else colour[-1]
        return "-".join([*first, last])
    return ", ".join(shown(colour) for colour in sorted(named, key=lambda one: [_COLOUR_ORDER[name] for name in one]))


def _has_digit(value: str) -> bool:
    return any(char.isdigit() for char in value)


def _code_like(value: object) -> str:
    """The compact code of a name written as a code (no spaces, a digit, 4+ letters and digits), else ""."""
    text = str(value or "").strip()
    if not text or re.search(r"\s", text):
        return ""
    code = compact(text)
    return code if len(code) >= _MIN_CODE and _has_digit(code) else ""


# A size, optionally with the cores of a cable in front: «0,35», «0,5мм2», «4х0,35мм» (the Cyrillic «х» folds to «x»).
_SIZE = re.compile(r"^(?:(\d+)x)?(\d+(?:\.\d+)?)(awg|мм2|мм²|mm2|mm²|мм|mm)?$")
_Wire = tuple[str, float, str, str, str]  # series, size, size unit, colour stem, cores


def _wire_signature(*texts: object) -> _Wire | None:
    """(series, size, size unit, colour stem, cores) of «НВ4 0,2 красный»; None when the text is not a wire's wording."""
    return _wire_of(tuple(str(text or "") for text in texts))


@lru_cache(maxsize=50_000)
def _wire_of(texts: tuple[str, ...]) -> _Wire | None:
    for text in texts:
        tokens = [token for token in re.split(r"[\s/]+", fold(text).replace("×", "x")) if token]
        if len(tokens) < 2:
            continue
        series = compact(tokens[0])
        if not series or series.isdigit() or not any(char.isalpha() for char in series):
            continue
        size = None
        color = ""
        for token in tokens[1:]:
            found = _SIZE.match(token.rstrip("."))
            if found and size is None:
                size = (float(found.group(2)), found.group(3) or "", found.group(1) or "")
            elif not found and not color and token.rstrip(".").isalpha():
                color = token.rstrip(".")[:_COLOR_PREFIX + 1]
        if size is not None:
            return series, size[0], size[1], color, size[2]
    return None


def _same_wire(left: _Wire, right: _Wire) -> bool:
    if left[0] != right[0] or abs(left[1] - right[1]) > 1e-9 or left[4] != right[4]:
        return False
    if left[2] and right[2] and left[2] != right[2]:
        return False
    if left[3] and right[3]:
        return left[3][:_COLOR_PREFIX] == right[3][:_COLOR_PREFIX]
    return True


def _by_name(kd_name: object, lot_article: object, lot_name: object) -> Match | None:
    """How the lot may be the position judged by the position's name against the lot's article."""
    name, lot_art = fold(kd_name), fold(lot_article)
    if not name:
        return None
    if lot_art and name == lot_art:
        return Match(EXACT, "name_article")
    name_c, lot_c = compact(kd_name), compact(lot_article)
    if name_c and lot_c and name_c == lot_c:
        return Match(FUZZY, "name_separators")
    code = _code_like(kd_name)
    if code and ((lot_c and code in lot_c) or code in compact(lot_name)):
        return Match(FUZZY, "name_in")
    if len(lot_c) >= _MIN_CODE and _has_digit(lot_c) and lot_c in name_c:
        return Match(FUZZY, "name_in")
    wanted, offered = _wire_signature(kd_name), _wire_signature(lot_article, lot_name)
    if wanted and offered and _same_wire(wanted, offered):
        return Match(FUZZY, "name_wire")
    return None


def _same_text(left: object, right: object) -> bool:
    return bool(fold(left)) and fold(left) == fold(right)


def _by_article(kd_article: object, kd_name: object, lot_article: object, lot_name: object) -> Match | None:
    """The fallback: how the lot may be the position judged by the КД article (and, last, the same lot name). A dash is
    not an article: «-» on both sides says nothing by itself («-» / «Гайка М3» was the lot «-» / «Провод»), only with the
    same name."""
    kd_art, lot_art = fold(kd_article), fold(lot_article)
    if kd_art and lot_art and kd_art == lot_art and (compact(kd_article) or _same_text(kd_name, lot_name)):
        return Match(EXACT, "")
    kd_c, lot_c = compact(kd_article), compact(lot_article)
    if kd_c and lot_c and kd_c == lot_c:
        return Match(FUZZY, "separators")
    lot_name_c = compact(lot_name)
    if len(kd_c) >= _MIN_CODE and _has_digit(kd_c) and (
        (lot_c and kd_c in lot_c and kd_c != lot_c) or (lot_name_c and kd_c in lot_name_c)
    ):
        return Match(FUZZY, "in_name")
    if len(lot_c) >= _MIN_CODE and _has_digit(lot_c) and kd_c and lot_c in kd_c and kd_c != lot_c:
        return Match(FUZZY, "in_name")
    wanted, offered = _wire_signature(kd_article), _wire_signature(lot_article, lot_name)
    if wanted and offered and _same_wire(wanted, offered):
        return Match(FUZZY, "wire")
    names = compact(kd_name)
    if len(names) >= _MIN_CODE and names == lot_name_c:
        return Match(FUZZY, "name")
    return None


def match_lot(kd_article: object, kd_name: object, lot_article: object, lot_name: object) -> Match | None:
    """How the lot (article, name) may be the КД position (article, name): by the name first, then by the КД article;
    None — it is not. A fuzzy name match of a lot with the same КД article is «name_kd», exact (warehouse walk 09.12:
    «Корпус JST XHP-4» / XHP-4 against the lot XHP-4 read «похоже по наименованию»); the КД article alone stays the
    article match it was. The colours of the two sides differ — OTHER_COLOUR, by whatever the lot was found."""
    found = _by_rules(kd_article, kd_name, lot_article, lot_name)
    if found is not None and differ(colours(kd_article, kd_name), colours(lot_article, lot_name)):
        return _in_other_colour(found)
    return found


def _in_other_colour(found: Match) -> Match:
    return Match(FUZZY, OTHER_COLOUR, named=found.basis == "name")


def _by_rules(kd_article: object, kd_name: object, lot_article: object, lot_name: object) -> Match | None:
    by_name = _by_name(kd_name, lot_article, lot_name)
    if by_name is not None and by_name.kind == EXACT:
        return by_name
    by_article = _by_article(kd_article, kd_name, lot_article, lot_name)
    if by_name is not None and by_article is not None and by_article.kind == EXACT:
        return Match(EXACT, "name_kd")
    return by_name or by_article


def binding_kind(kd_article: object, kd_name: object, lot_article: object, lot_name: object) -> str:
    """The match kind kept in the binding log: «exact», «fuzzy-<rule>» or «manual» (a lot picked by search that the
    rules would not have offered)."""
    found = match_lot(kd_article, kd_name, lot_article, lot_name)
    return found.label if found else MANUAL


_RANK_ORDER = ("name_article", "name_kd", "", "name_separators", "name", "name_in", "name_wire", "separators", "in_name", "wire",
               OTHER_COLOUR)


def rank(match: Match | None) -> int:
    """Sort key: exact by the name first (also «name_kd»), then the same КД article alone (shown first among what the
    storekeeper must check, never taken by itself), then the fuzzy rules in the order of trust — the lot's own name the
    same as the position's right after the name without separators, the article rules after them, another colour last."""
    if match is None:
        return 99
    return _RANK_ORDER.index(match.rule) if match.rule in _RANK_ORDER else len(_RANK_ORDER)


def narrow(found: Iterable[tuple[Match, object]]) -> list[tuple[Match, object]]:
    """Which matches stay offered (owner 13.10.2026: the name first, the КД article is the fallback). The name found a
    lot exactly — only the lots found by the name («BL2018P-04 / SMP-04V-BC» is the lot SMP-04V-BC, not a lot of the
    КД article); the name found only lookalikes — those plus the lots of the same КД article (warehouse walk 09.12: the
    lot SMA-J-RG316 for «Разъём SMA вилка под RG-316» was hidden behind a lookalike cable RG316), the lots named
    exactly as the position (rule «name») and the same part in another colour; the name found nothing — every article
    match."""
    found = list(found)
    if any(match.basis == "name" and match.kind == EXACT for match, _lot in found):
        return [pair for pair in found if pair[0].basis == "name"]
    if any(match.basis == "name" for match, _lot in found):
        return [pair for pair in found
                if pair[0].basis == "name" or pair[0].kind == EXACT or pair[0].rule in ("name", OTHER_COLOUR)]
    return found


def settle(kd_name: object, found: Iterable[tuple[Match, object]]) -> list[tuple[Match, object]]:
    """«name_kd» stays exact only while the name found nothing else: if the name ALSO fuzzily found a lot of another
    article («BL2018P-04 / SMP-04V-BC» — two part numbers in the name, lots BL2018P-04 and SMP-04V-BC), the КД article
    does not decide which part it is (owner 13.10: by the name) — the lot goes back to its fuzzy name match and both stay
    «похоже». `found` — every match of the position (lots with a balance, free or not). Articles compare by `compact`
    (letters and digits only): «XHP-4», «XHP4» and «XHP 4» on stock are one part, not another article.

    A lot whose article AND name are both the position's own is the position and is never doubted (warehouse walk
    26.12: «НВ4 0,5» / «Провод НВ4 0,5 мм²» read «похоже» because the wire НВ-4 0.5 lay next to it): it keeps «name_kd»,
    and a lot the КД article alone found becomes «name_kd» when the name found only lookalikes."""
    found = list(found)
    lookalikes = any(match.basis == "name" for match, _lot in found) and not any(
        match.rule == "name_article" for match, _lot in found)
    if lookalikes:
        found = [(_RULE_MATCH["name_kd"] if match.rule == "" and _own(kd_name, lot) else match, lot)
                 for match, lot in found]
    chosen = {compact(lot.article) for match, lot in found if match.rule == "name_kd"}
    if not chosen or not any(match.basis == "name" and match.kind == FUZZY and compact(lot.article) not in chosen
                             for match, lot in found):
        return found
    return [((_by_name(kd_name, lot.article, lot.name) or match)
             if match.rule == "name_kd" and not _own(kd_name, lot) else match, lot)
            for match, lot in found]


def _own(kd_name: object, lot) -> bool:
    """Of a lot with the position's КД article: it carries the position's own name too (case, spaces, Cyrillic twins and
    the decimal comma aside), and the article is one — not a dash."""
    return bool(compact(lot.article)) and _same_text(kd_name, lot.name)


def candidates(kd_article: object, kd_name: object, lots: Iterable) -> list[tuple[Match, object]]:
    """The lots (anything with `.article` and `.name`) that may be the position, best first; stable within a rank;
    «name_kd» settled against the other name matches (`settle`); which of them stay — `narrow`."""
    found = [(match, lot) for lot in lots if (match := match_lot(kd_article, kd_name, lot.article, lot.name))]
    return sorted(narrow(settle(kd_name, found)), key=lambda pair: rank(pair[0]))


_RULE_MATCH = {rule: Match(EXACT if rule in ("name_article", "name_kd", "") else FUZZY, rule) for rule in _NAME_RULES + _ARTICLE_RULES}


class LotIndex:
    """`match_lot` of one position against MANY lots without comparing every pair: each lot's folded/compact article,
    compact name and wire wording are computed once, equal-text rules are dictionary lookups, «stands inside» rules
    search one joined text (or the position's own substrings), wire rules look only at the same series. The result is
    the same as ``[(match_lot(...), lot) for lot in lots if match_lot(...)]`` — lots in their order, each with the
    first rule `match_lot` would return (test_article_lot_index proves it on random data)."""

    _SEP = "\x01"  # never in a compact text (letters and digits only)

    def __init__(self, lots: Iterable) -> None:
        self.lots = list(lots)
        self._fa: dict[str, list[int]] = {}
        self._ca: dict[str, list[int]] = {}
        self._cn: dict[str, list[int]] = {}
        self._wire: dict[tuple[str, str], list[tuple[int, _Wire]]] = {}
        self._ca_of: list[str] = []
        for index, lot in enumerate(self.lots):
            fa, ca, cn = fold(lot.article), compact(lot.article), compact(lot.name)
            self._ca_of.append(ca)
            if fa:
                self._fa.setdefault(fa, []).append(index)
            if ca:
                self._ca.setdefault(ca, []).append(index)
            if cn:
                self._cn.setdefault(cn, []).append(index)
            offered = _wire_signature(lot.article, lot.name)
            if offered:
                self._wire.setdefault((offered[0], offered[4]), []).append((index, offered))
        self._ca_blob, self._ca_starts, self._ca_keys = self._blob(self._ca)
        self._cn_blob, self._cn_starts, self._cn_keys = self._blob(self._cn)
        self._ca_codes = {text: ids for text, ids in self._ca.items() if len(text) >= _MIN_CODE and _has_digit(text)}
        self._ca_longest = max((len(text) for text in self._ca_codes), default=0)

    @classmethod
    def _blob(cls, texts: dict[str, list[int]]) -> tuple[str, list[int], list[str]]:
        keys = list(texts)
        starts, at = [], 0
        for key in keys:
            starts.append(at)
            at += len(key) + 1
        return cls._SEP.join(keys), starts, keys

    def _containing(self, part: str, blob: str, starts: list[int], keys: list[str], texts: dict[str, list[int]]):
        """Lots whose text has `part` inside."""
        found: list[int] = []
        at = blob.find(part)
        while at >= 0:
            key = bisect_right(starts, at) - 1
            found.extend(texts[keys[key]])
            at = blob.find(part, starts[key] + len(keys[key]) + 1)  # next text
        return found

    def _inside(self, text: str) -> list[tuple[str, list[int]]]:
        """Code-like lot articles that stand inside `text`."""
        seen: dict[str, list[int]] = {}
        for start in range(len(text)):
            for end in range(start + _MIN_CODE, min(len(text), start + self._ca_longest) + 1):
                part = text[start:end]
                if part in self._ca_codes:
                    seen[part] = self._ca_codes[part]
        return list(seen.items())

    def matches(self, kd_article: object, kd_name: object) -> list[tuple[Match, object]]:
        """Every lot that may be the position, in lot order, with the rule `match_lot` gives it."""
        best: dict[int, int] = {}
        order = _NAME_RULES + _ARTICLE_RULES

        def hit(ids, rule: str) -> None:
            position = order.index(rule)
            for index in ids:
                if best.get(index, 99) > position:
                    best[index] = position

        name = fold(kd_name)
        name_c = compact(kd_name)
        if name:
            hit(self._fa.get(name, ()), "name_article")
            if name_c:
                hit(self._ca.get(name_c, ()), "name_separators")
            code = _code_like(kd_name)
            if code:
                hit(self._containing(code, self._ca_blob, self._ca_starts, self._ca_keys, self._ca), "name_in")
                hit(self._containing(code, self._cn_blob, self._cn_starts, self._cn_keys, self._cn), "name_in")
            if name_c:
                for _text, ids in self._inside(name_c):
                    hit(ids, "name_in")
            wanted = _wire_signature(kd_name)
            if wanted:
                hit((index for index, offered in self._wire.get((wanted[0], wanted[4]), ())
                     if _same_wire(wanted, offered)), "name_wire")
        named = set(best)  # by the name first: the article rules only judge lots the name did not find
        article_best: dict[int, int] = {}

        def article_hit(ids, rule: str) -> None:
            position = order.index(rule)
            for index in ids:
                if index not in named and article_best.get(index, 99) > position:
                    article_best[index] = position

        kd_art, kd_c = fold(kd_article), compact(kd_article)
        if kd_art:
            # A lot the name found fuzzily and with the same КД article is «name_kd» (`match_lot`); exact by name stays.
            exact_name = order.index("name_article")
            same = self._fa.get(kd_art, ())
            if not kd_c:  # a dash is not an article (`_by_article`)
                same = [index for index in same if _same_text(kd_name, self.lots[index].name)]
            for index in same:
                if index in named and best[index] != exact_name:
                    article_best[index] = order.index("name_kd")
                elif index not in named:
                    article_best[index] = order.index("")
        if kd_c:
            article_hit(self._ca.get(kd_c, ()), "separators")
        if len(kd_c) >= _MIN_CODE and _has_digit(kd_c):
            article_hit((index for index in self._containing(kd_c, self._ca_blob, self._ca_starts, self._ca_keys, self._ca)
                         if self._ca_of[index] != kd_c), "in_name")
            article_hit(self._containing(kd_c, self._cn_blob, self._cn_starts, self._cn_keys, self._cn), "in_name")
        if kd_c:
            for text, ids in self._inside(kd_c):
                if text != kd_c:
                    article_hit(ids, "in_name")
        wanted = _wire_signature(kd_article)
        if wanted:
            article_hit((index for index, offered in self._wire.get((wanted[0], wanted[4]), ())
                         if _same_wire(wanted, offered)), "wire")
        names = compact(kd_name)
        if len(names) >= _MIN_CODE:
            article_hit(self._cn.get(names, ()), "name")
        best.update(article_best)
        said, result = colours(kd_article, kd_name), []
        for index, position in sorted(best.items()):
            match, lot = _RULE_MATCH[order[position]], self.lots[index]
            if said and differ(said, colours(lot.article, lot.name)):
                match = _in_other_colour(match)
            result.append((match, lot))
        return result
