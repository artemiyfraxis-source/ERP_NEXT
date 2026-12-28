"""«Цвета жил» of a многожильный cable (10.12.2026): what the ETK generator can draw, checked on write.

The cell lists the core colours in core order, comma (or «;», line) separated. Each item is
- a colour of the wire palette — its name or an alias («белый», «бел», «WH», «желтый»);
- a two-colour core — base and stripe of the palette: «белый/синий», «бело-синий», «б/с»;
- the PE core «жёлто-зелёный» (also «зелёно-жёлтый», as ГОСТ 31947 writes it);
- a palette colour with the number printed on the insulation: «чёрный №3».
The generator reads the cell with `coreSchemes.parseCoreList` / `coreParts` over `wireColors.ts`; the server's palette and
its reader are `app.shared.colours`, the same as that file: the test
`test_core_colour_palette_is_the_generators_wire_colors_ts` parses wireColors.ts and fails on any difference. A custom colour («болотный»)
lives on a card with its hex (`GenState.colorHex`), the reference has no hex for it, so the generator could not draw it
from here: refused. The count must equal «Число жил» when that is a number.
"""

from __future__ import annotations

import re

# The names other modules and tests take from here; the palette itself is one, in `shared`.
from app.shared.colours import (  # noqa: F401
    _LETTERS, _PALETTE, _SINGLE, NOT_OF_AN_ITEM, _fold, _parts, colour_name, name_colours,
)

CORE_COLORS_FIELD = "Цвета жил"
CORES_FIELD = "Число жил"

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
