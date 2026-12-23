"""Whether the quantity read off a УПД row can be trusted: the row's own arithmetic, judged by the whole document.

A model or tesseract may misread one digit of a quantity («1250» for «1259»). The row prints the check itself: quantity
× price is its sum without VAT. Some sellers print the price or the sum with VAT, or a price before the discount — but
then in the whole document. So a row that fits only such a reading is accepted when other rows of the document fit it
too, and is doubtful when it stands alone: «100 × 10 = 1000, with VAT 1050» read as 105 equals the sum with VAT by
mistake, not by the form.

Pure; used for a fresh reading (`closing.ParsedLine`), for tesseract's rows and for the rows «Реестр УПД» keeps."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

VAT_RATES = (5.0, 7.0, 10.0, 18.0, 20.0, 22.0)  # tried when the row does not say its own
KOPECK = 0.011  # a printed sum is rounded to a kopeck
HALF_KOPECK = 0.005  # …and so is a printed price: ½ kopeck a piece
SAME_RATIO = 0.0015  # one discount or one way of rounding on several rows
ALIKE_ROWS = 3
# A price printed before a discount or a surcharge, or rounded in the seller's own way (four such documents of the shop
# had 37 of the 47 rows that did not multiply); 1/10, 1/100, 1/1000 is a lost comma, never one of these.
ADJUSTED = (0.5, 1.5)

# What the storekeeper is told to do with the row; «» — nothing.
CHECK_QUANTITY = "проверьте количество по документу"
CHECK_UNREAD = "часть строки не прочитана — проверьте количество по документу"


@dataclass(frozen=True)
class RowMoney:
    """A row as it was READ: a sum or a price worked out from the quantity itself proves nothing and is None here."""

    quantity: float | None
    price: float | None
    net: float | None
    gross: float | None
    vat_rate: str = ""  # «20», «без НДС», «» — not said


@dataclass(frozen=True)
class RowCheck:
    text: str = ""  # CHECK_QUANTITY / CHECK_UNREAD
    # The quantities that fit the row's sum as well as the one read does (a cheap piece: 0,12 × 960…1043 = 120,00).
    # None — only that one.
    fits: tuple[float, float] | None = None


def _rates(row: RowMoney) -> tuple[float, ...]:
    try:
        return (float(row.vat_rate.replace(",", ".")),)
    except ValueError:
        return () if row.vat_rate.strip() else VAT_RATES


def _readings(row: RowMoney) -> list[tuple[str, float, float]]:
    """(the reading of the form, the factor on quantity × price, the sum it must give)."""
    factors = [1 + rate / 100 for rate in _rates(row) if rate]
    found: list[tuple[str, float, float]] = []
    if row.net is not None:
        found.append(("net", 1.0, row.net))
        found += [("sum with VAT", factor, row.net) for factor in factors]
        found += [("price with VAT", 1 / factor, row.net) for factor in factors]
    elif row.gross is not None:
        found += [("net", factor, row.gross) for factor in factors or [1.0]]
    if row.gross is not None:
        found.append(("price with VAT", 1.0, row.gross))
    return found


def _fits(row: RowMoney, factor: float, total: float) -> bool:
    return abs(row.quantity * row.price * factor - total) <= KOPECK + row.quantity * HALF_KOPECK * factor


def _range(row: RowMoney, factor: float, total: float) -> tuple[float, float] | None:
    if row.price <= HALF_KOPECK:
        return None
    low = (total - KOPECK) / ((row.price + HALF_KOPECK) * factor)
    high = (total + KOPECK) / ((row.price - HALF_KOPECK) * factor)
    return (low, high) if high - low >= 1 else None


def _own_ratio(rows: Sequence[RowMoney], ratios: Sequence[float | None]) -> float | None:
    """The one ratio of the sum to quantity × price that several rows of the document share: the seller's discount or
    his way of rounding. Taken from the largest of them, where a kopeck weighs least."""
    best: list[int] = []
    for ratio in ratios:
        if ratio is None or not ADJUSTED[0] <= ratio <= ADJUSTED[1]:
            continue
        alike = [index for index, other in enumerate(ratios) if other is not None and abs(other - ratio) <= SAME_RATIO * ratio]
        best = max(best, alike, key=len)
    return ratios[max(best, key=lambda index: rows[index].net)] if len(best) >= ALIKE_ROWS else None


def check_rows(rows: Sequence[RowMoney], *, money_expected: bool = True) -> list[RowCheck]:
    """The doubt about each row. `money_expected` — the document prints prices and sums, so a row without
    them was read in part."""
    # Per row: the readings of the form it fits, with the sum each compares.
    fitting: list[dict[str, tuple[float, float]] | None] = []
    ratios: list[float | None] = []
    for row in rows:
        readings = _readings(row) if row.quantity and row.price is not None else []
        if not readings:
            fitting.append(None)
            ratios.append(None)
            continue
        fits: dict[str, tuple[float, float]] = {}
        for name, factor, total in readings:
            if _fits(row, factor, total):
                fits.setdefault(name, (factor, total))
        fitting.append(fits)
        amount = row.quantity * row.price
        ratios.append(row.net / amount if amount and row.net is not None and not fits else None)
    counts = {name: sum(name in fits for fits in fitting if fits) for name in ("net", "sum with VAT", "price with VAT")}
    form = max(counts, key=lambda name: (counts[name], name == "net"))
    if form != "net" and counts[form] < 2:
        form = "net"

    own = _own_ratio(rows, ratios)

    found: list[RowCheck] = []
    for row, fits, ratio in zip(rows, fitting, ratios):
        if not row.quantity or (fits is None and money_expected):
            found.append(RowCheck(CHECK_UNREAD))
        elif fits is None:
            found.append(RowCheck())
        elif form in fits:
            found.append(RowCheck(fits=_range(row, *fits[form])))
        elif own is not None and ratio is not None and (abs(ratio - own) <= SAME_RATIO * own or _fits(row, own, row.net)):
            found.append(RowCheck(fits=_range(row, own, row.net)))  # no misread digit repeats itself so
        else:
            found.append(RowCheck(CHECK_QUANTITY))
    return found
