"""One table of unit spellings (review of #1297): a lot and a need are «the same unit» when their keys are equal.

Used by kitting (`fulfillment.domain.unit_key` / `unit_mismatch`, `fulfillment.application.same_unit`), procurement
«Со склада» (`procurement.domain.same_unit`) and the stock totals per unit (`warehouse.application.StockTotals`). The
frontend mirrors it in `frontend/src/format.ts` `UNIT_NAMES` (a test keeps the two equal). Only spellings fold here:
«компл» is never «шт», «кг» is never «г», a pack is never pieces — no quantity is ever converted."""

from __future__ import annotations

UNIT_SPELLINGS: dict[str, tuple[str, ...]] = {
    "м": ("м", "m", "метр", "метра", "метры", "метров", "м.п", "мп", "п.м", "пм", "пог. м", "пог.м", "погм"),
    "шт": ("шт", "штука", "штуки", "штук", "pcs", "pc"),
    "уп": ("уп", "упак", "упаковка", "упаковки", "упаковок"),
}


def _fold(value: object) -> str:
    return " ".join(str(value or "").split()).casefold().rstrip(".").strip()


_KEYS = {_fold(spelling): key for key, spellings in UNIT_SPELLINGS.items() for spelling in spellings}
_KEYS.update({spelling.replace(" ", ""): key for spelling, key in list(_KEYS.items())})


def unit_key(value: object) -> str:
    """«Шт.» → «шт», «пог. м» → «м», «упаковка» → «уп»; an unknown unit folds to itself (lower case, no trailing dot);
    empty → ""."""
    folded = _fold(value)
    return _KEYS.get(folded) or _KEYS.get(folded.replace(" ", "")) or folded


def same_unit_key(left: object, right: object) -> bool:
    """Both given and equal after folding."""
    key = unit_key(left)
    return bool(key) and key == unit_key(right)
