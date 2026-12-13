"""«Цвета жил» of a многожильный cable (10.12.2026): what the ETK generator can draw, checked on write.

The cell lists the core colours in core order, comma (or «;», line) separated. Each item is
- a colour of the wire palette — its name or an alias («белый», «бел», «WH», «желтый»);
- a two-colour core — base and stripe of the palette: «белый/синий», «бело-синий», «б/с»;
- the PE core «жёлто-зелёный» (also «зелёно-жёлтый», as ГОСТ 31947 writes it);
- a palette colour with the number printed on the insulation: «чёрный №3».
The generator reads the cell with `coreSchemes.parseCoreList` / `coreParts` over `wireColors.ts`; this module mirrors
that palette (names, aliases, stems, the one-letter pair forms) — change both together: the test
`test_core_colour_palette_is_the_generators_wire_colors_ts` parses wireColors.ts and fails on any difference. A custom colour («болотный»)
lives on a card with its hex (`GenState.colorHex`), the reference has no hex for it, so the generator could not draw it
from here: refused. The count must equal «Число жил» when that is a number.
"""

from __future__ import annotations

import re

CORE_COLORS_FIELD = "Цвета жил"
CORES_FIELD = "Число жил"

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


def is_wire_name_colour(text: str) -> bool:
    """A colour written at the end of a wire's name in a card («черный», «Жёлто-зелёный», «бело-синий») — the same
    palette as above. Only Cyrillic words of three letters and more: the short Latin and one-letter aliases («w», «кр»)
    abbreviate core colours inside a list, they are never a word of a wire name («ПВВС 4x0,35мм, черный»)."""
    folded = _fold(str(text or ""))
    if len(folded) < 3 or not re.fullmatch(r"[а-я]+(?:[-/ ][а-я]+)*", folded):
        return False
    return all(len(piece) >= 3 for piece in re.split(r"[-/ ]", folded)) and _parts(folded) is not None


def wire_colour_name(text: object) -> str | None:
    """The palette name of one colour («серебро» → «серебристый», «черный» → «чёрный»); a pair, PE or no colour — None."""
    return _SINGLE.get(_fold(str(text or "")))


def core_colors_problem(fields: dict[str, str]) -> str | None:
    """The refusal for the «Цвета жил» cell of a многожильный cable, naming the bad item; None — fine or empty."""
    raw = str(fields.get(CORE_COLORS_FIELD) or "").strip()
    if not raw:
        return None
    items = [piece.strip() for piece in re.split(r"[,;\n]+", raw) if piece.strip()]
    bad = [item for item in items if _parts(item) is None]
    if bad:
        return (f"{CORE_COLORS_FIELD}: нет такого цвета жилы — " + ", ".join(f"«{item}»" for item in bad[:5])
                + ". Пишите цвет палитры («белый»), пару основной/полоса («белый/синий»), «жёлто-зелёный» (PE) "
                  "или цвет с номером («чёрный №3»)")
    cores = re.match(r"\s*(\d+)", str(fields.get(CORES_FIELD) or ""))
    if cores and int(cores.group(1)) > 0 and len(items) != int(cores.group(1)):
        return (f"{CORE_COLORS_FIELD}: цветов {len(items)}, а «{CORES_FIELD}» — {int(cores.group(1))}; "
                "нужен цвет на каждую жилу по порядку")
    return None
