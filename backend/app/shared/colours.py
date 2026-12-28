"""The colours a text names — the one palette and the one reader of the application (28.12.2026).

«Поставка» (`workflows.wire_names`), the reference base (`references.core_colors`) and the kit desk (`article_match`,
«замена») read a colour here, so a lot called «НВ-4 0,5 ж/з» or «ТУТ 4/2 BK» is the same colour to all of them. The palette
is the generator's (`frontend/src/wireColors.ts`: names, stems, aliases, the one-letter pair forms) — change both together,
`test_core_colour_palette_is_the_generators_wire_colors_ts` compares them. Shades are colours of their own: «тёмно-синий» is
not «синий». Pure text, no I/O; imports nothing of the application."""

from __future__ import annotations

from collections.abc import Iterable
from functools import lru_cache
import re

# (name, stem, aliases) in the order of wireColors.ts PALETTE.
_PALETTE: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("белый", "бело", ("бел", "бе", "w", "wh", "white")),
    ("чёрный", "чёрно", ("черный", "чёрн", "черн", "чр", "bk", "black")),
    ("красный", "красно", ("красн", "кр", "rd", "red")),
    ("синий", "сине", ("син", "сн", "bu", "blue")),
    ("голубой", "голубо", ("голуб", "гол", "light blue")),
    ("зелёный", "зелёно", ("зеленый", "зелен", "зел", "gn", "green")),
    ("жёлтый", "жёлто", ("желтый", "желт", "жёлт", "жел", "ye", "yellow")),
    ("оранжевый", "оранжево", ("оранж", "орнж", "орж", "og", "orange")),
    ("коричневый", "коричнево", ("коричн", "корич", "кор", "bn", "brown")),
    ("серый", "серо", ("сер", "gy", "gray", "grey")),
    ("фиолетовый", "фиолетово", ("фиолет", "фиол", "vt", "purple", "violet")),
    ("розовый", "розово", ("розов", "роз", "pk", "pink")),
    ("бирюзовый", "бирюзово", ("бирюз", "бир", "tq", "turquoise")),
    ("тёмно-синий", "тёмно-сине", ("темно-синий", "т-син", "т син", "тсин", "dark blue", "navy")),
    ("тёмно-зелёный", "тёмно-зелёно", ("темно-зеленый", "т-зел", "т зел", "тзел", "dark green")),
    ("тёмно-серый", "тёмно-серо", ("темно-серый", "т-сер", "т сер", "dark gray", "dark grey")),
    ("бордовый", "бордово", ("бордо", "бордов", "burgundy")),
    ("оливковый", "оливково", ("оливк", "olive")),
    ("светло-зелёный", "светло-зелёно", ("светло-зеленый", "салатовый", "салатный", "св-зел", "св зел", "light green")),
    ("светло-серый", "светло-серо", ("св-сер", "св сер", "light gray", "light grey")),
    ("малиновый", "малиново", ("малин", "raspberry")),
    ("сиреневый", "сиренево", ("лиловый", "сирен", "лилов", "lilac")),
    ("бежевый", "бежево", ("беж", "beige")),
    ("золотистый", "золотисто", ("золот", "золото", "gd", "gold")),
    ("серебристый", "серебристо", ("серебр", "серебро", "sr", "silver")),
    ("натуральный", "натурально", ("натур", "бесцветный", "natural")),
    ("прозрачный", "прозрачно", ("прозр", "transparent", "clear")),
)
_LETTERS = {"б": "белый", "ч": "чёрный", "к": "красный", "с": "синий", "г": "голубой", "з": "зелёный", "ж": "жёлтый",
            "о": "оранжевый", "р": "розовый", "ф": "фиолетовый"}
_EARTH_PARTS = frozenset({"жёлтый", "зелёный"})
_EARTH = "жёлто-зелёный"
_NUMBERED = re.compile(r"^(.*?)\s*№\s*(\d{1,3})$")


def _fold(text: str) -> str:
    return re.sub(r"[.\s]+", " ", text.lower().replace("ё", "е")).strip()


_SINGLE: dict[str, str] = {}
_STEM: dict[str, str] = {}
for _name, _stem, _aliases in _PALETTE:
    for _key in (_name, *_aliases):
        _SINGLE[_fold(_key)] = _name
        _STEM[_fold(_key)] = _name
    _STEM[_fold(_stem)] = _name
for _letter, _name in _LETTERS.items():
    _STEM[_letter] = _name
_HEADS = sorted(((stem, name) for stem, name in _STEM.items() if len(stem) > 1 and re.search("[а-я]", stem)),
                key=lambda item: -len(item[0]))


def _pair(key: str) -> tuple[str, str] | None:
    """«бело-синий», «тёмно-сине-белый», «белый-светло-зелёный» → (base, stripe) — wireColors.splitPair."""
    for stem, first in _HEADS:
        for sep in ("-", " "):
            if key.startswith(stem + sep):
                second = _SINGLE.get(key[len(stem) + 1:].strip())
                if second and second != first:
                    return first, second
    return None


def _parts(text: str) -> tuple[str, str | None] | None:
    """A core colour → (base, stripe | None); None — not drawable (coreSchemes.coreParts over canonicalColor)."""
    numbered = _NUMBERED.match(text)
    key = _fold(numbered.group(1) if numbered else text)
    if not key:
        return None
    if key in _SINGLE:
        return _SINGLE[key], None
    if key == _fold(_EARTH):
        return _EARTH, None
    pieces = [piece for piece in re.split(r"\s*[-/]\s*|\s+", key) if piece]
    pair = None
    if len(pieces) == 2:
        first, second = _STEM.get(pieces[0]), _SINGLE.get(pieces[1]) or _STEM.get(pieces[1])
        if first and second and first != second:
            pair = (first, second)
    pair = pair or _pair(key)
    if not pair:
        return None
    if set(pair) == _EARTH_PARTS:
        return _EARTH, None
    return pair


_SHADES = frozenset({"темно", "светло", "ярко", "бледно"})
_STEM_NAMES = {_fold(stem): name for name, stem, _aliases in _PALETTE}
_NAMES = frozenset(_fold(name) for name, _stem, _aliases in _PALETTE)
_STEMS = {name: stem for name, stem, _aliases in _PALETTE}
# Aliases that say something else in a line of a document: «1 кор.» — a box, «SR-PVC» — the insulation.
_NOT_IN_A_NAME = frozenset({"кор", "w", "sr", "gd"})
NOT_OF_AN_ITEM = frozenset({"роз"})  # a connector «XH 4pin роз.» is a socket; a wire «0,35 роз.» is pink
_ENDINGS = re.compile(r"(?:ая|яя|ое|ее|ые|ие|ого|его|ой)$")
_NAME_WORD = re.compile(r"(?<![а-яa-z\d])[а-яa-z]+(?:\s?[-/]\s?[а-яa-z]+)*(?![а-яa-z\d])")
_SERIAL = re.compile(r"\.?\s*(?:№|\d)")


def _shown(parts: tuple[str, str | None]) -> str:
    base, stripe = parts
    return base if stripe is None else f"{_STEMS[base]}-{stripe}"


def colour_name(value: object) -> str:
    """A «Цвет» cell in the palette's one spelling («ж/з», «желто-зеленый» → «жёлто-зелёный»); a colour outside the palette
    as it compares (`domain.color_key`); '' — empty."""
    parts = _parts(str(value or ""))
    return _shown(parts) if parts else " ".join(str(value or "").casefold().replace("ё", "е").split())


def _cut_words() -> dict[str, str]:
    """«крас.», «коричнев.», «оранжев.» — the beginning (four letters and more) of exactly one palette name."""
    found: dict[str, set[str]] = {}
    for name, _stem, _aliases in _PALETTE:
        word = _fold(name)
        for length in range(4, len(word)):
            found.setdefault(word[:length], set()).add(name)
    return {cut: next(iter(names)) for cut, names in found.items() if len(names) == 1 and cut not in _SINGLE}


_CUT = _cut_words()


def name_colours(text: object, known: Iterable[object] = (), *, skip: frozenset[str] = frozenset(),
                 cut: bool = False) -> tuple[str, ...]:
    """The colours a line of a document names («Провод НВ-4 600 0,20 черн.» → «чёрный»), in the palette's spelling, each
    once, in their order. `known` — colours of the base outside the palette («хаки»), looked for as whole words. One
    two-colour wire is a hyphened name («бело-синий», «чёрно-красный») or the PE sign «ж/з». Two full names side by side or
    by «/» («красный, белый», «белый/синий») and other short pairs («б/к», «кр-ч») may be two wires: two colours.
    `skip` — abbreviations that mean something else in this kind of item (`NOT_OF_AN_ITEM`). `cut` — words cut short read
    too («крас.»): the kit desk compares two texts and needs them, a document's line is asked about instead."""
    value = str(text or "").lower().replace("ё", "е")
    found: list[str] = []

    def plain(word: str) -> str:
        """«черная», «синей» — the word as the palette has it."""
        if word in _SINGLE:
            return word
        stem = _ENDINGS.sub("", word)
        return next((stem + end for end in ("ый", "ий") if stem != word and stem + end in _SINGLE), word)

    def single(word: str) -> str | None:
        if word in _NOT_IN_A_NAME or word in skip:
            return None
        return _SINGLE.get(plain(word)) or (_CUT.get(word) if cut else None)

    words = [(match.start(), match.end(), match.group()) for match in _NAME_WORD.finditer(value)]
    at = 0
    while at < len(words):
        _start, end, word = words[at]
        after = words[at + 1] if at + 1 < len(words) and not value[end:words[at + 1][0]].strip() else None
        at += 1
        if after:  # «светло зеленый», «бело синий», «light blue»
            second = plain(after[2])
            if (phrase := _SINGLE.get(f"{word} {second}")) or word in _SHADES:
                found.append(phrase or _SINGLE.get(f"{word}-{second}") or f"{word}-{second}")
                at += 1
                continue
            if word in _STEM_NAMES and second in _SINGLE and _STEM_NAMES[word] != _SINGLE[second]:
                found.append(colour_name(f"{word}-{second}"))
                at += 1
                continue
        pieces = re.split(r"\s?[-/]\s?", word)
        if len(pieces) == 1:
            if (name := single(word)) and not (word == "сер" and _SERIAL.match(value, end)):
                found.append(name)
            continue
        joined = re.sub(r"\s?([-/])\s?", r"\1", word)
        whole = joined[:len(joined) - len(pieces[-1])] + plain(pieces[-1])
        parts = _parts(whole)
        if parts and parts[1] is not None:  # a pair: is it one wire's colour or two wires?
            one = plain(pieces[-1]) in _NAMES and ("/" not in joined or pieces[0] in _STEM_NAMES) and len(pieces[0]) > 2
            found.extend((_shown(parts),) if one else parts)
        elif parts and parts[0] == _EARTH and ("/" in joined and any(len(piece) > 1 for piece in pieces)):
            found.extend(("жёлтый", "зелёный"))
        elif parts:
            found.append(_shown(parts))
        elif pieces[0] in _SHADES:
            found.append(whole)
        else:
            found.extend(name for piece in pieces if len(piece) > 2 and (name := single(piece)))
    for colour in known:
        name = colour_name(colour)
        if name and not name_colours(name) and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", value):
            found.append(name)
    return tuple(dict.fromkeys(found))


# --- what the kit desk compares ------------------------------------------------------------------------------------------

_TO_CYRILLIC = str.maketrans("abcehkmoptxy", "авсенкмортху")
_MIXED = re.compile(r"[a-zа-яё]*(?:[a-z][а-яё]|[а-яё][a-z])[a-zа-яё]*")
_WIRE_WORD = re.compile(r"\s*провод(?!\w)", re.I)
_ON = re.compile(r"(?<![\w-])([а-яa-z]+(?:-[а-яa-z]+)?)\s+(?:на|on)\s+([а-яa-z]+(?:-[а-яa-z]+)?)(?![\w-])")
_DECLINED = re.compile(r"(?:ый|ий|ой|ая|яя|ое|ее|ом|ем|ей|ым|им)$")
_ORDER = {name: index for index, (name, _stem, _aliases) in enumerate(_PALETTE)}


def _declined(word: str) -> bool:
    """«белом», «чёрным» — a palette colour in any case of the phrase «X на Y»."""
    stem = _DECLINED.sub("", word)
    return word in _SINGLE or any(stem + end in _SINGLE for end in ("ый", "ий", "ой"))


@lru_cache(maxsize=50_000)
def _text_colours(text: str, wire: bool) -> frozenset[str]:
    value = text.lower().replace("ё", "е")
    value = _MIXED.sub(lambda found: found[0].translate(_TO_CYRILLIC), value)  # «cиний» with a Latin «c»
    # «чёрный на белом» — the print and the tape of a label, not the colour of the thing.
    value = _ON.sub(lambda found: " " if _declined(found[1]) and _declined(found[2]) else found[0], value)
    found = name_colours(value, skip=frozenset() if wire else NOT_OF_AN_ITEM, cut=True)
    # A shade outside the palette is a colour of its own («темно-красный»), «ярко освещённый» is none.
    return frozenset(colour for colour in found if _parts(colour) or _declined(colour.rpartition("-")[2]))


def text_colours(*texts: object) -> frozenset[str]:
    """The colours one thing's texts (article, name) name, by `name_colours`: «бело-синий» is ONE colour of a two-colour
    wire, «белый/синий» two. «роз.» is pink only of a thing called a wire — of a connector it is a socket."""
    written = [str(text or "") for text in texts]
    wire = any(_WIRE_WORD.match(text) for text in written)
    return frozenset().union(*(_text_colours(text, wire) for text in written))


def is_colour(token: str) -> bool:
    """The whole token is a colour («черная», «белый/синий», «ж/з»), not a code with one inside («TS-1-BLACK»)."""
    value = _fold(token)
    pieces = [piece for piece in re.split(r"[-/]", value) if piece]
    return bool(pieces) and bool(text_colours(token)) and all(
        piece in _STEM or piece in _SHADES or bool(text_colours(piece)) for piece in pieces)


def _halves(colour: str) -> tuple[str, ...]:
    if colour == _EARTH:
        return tuple(sorted(_EARTH_PARTS))
    return tuple(part for part in _parts(colour) or (colour,) if part)


def differ(left: frozenset[str], right: frozenset[str]) -> bool:
    """Both sides name colours and share none. «белый/синий», «бело-синий» and «сине-белый» are the same two colours."""
    return bool(left and right) and not left & right and (
        {half for colour in left for half in _halves(colour)} != {half for colour in right for half in _halves(colour)})


def colour_text(named: frozenset[str], feminine: bool = False) -> str:
    """«красный», «белый, чёрный»; `feminine` — «красная» (партия)."""
    def shown(colour: str) -> str:
        if not feminine or not colour.endswith(("ый", "ий", "ой")):
            return colour
        return colour[:-2] + ("яя" if colour.endswith("ний") else "ая")
    order = sorted(named, key=lambda colour: (_ORDER.get(_halves(colour)[0], len(_ORDER)), colour))
    return ", ".join(shown(colour) for colour in order)
