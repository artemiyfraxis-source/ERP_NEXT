"""What a new «Раскладка» would leave behind (STK-03): lots with a balance on racks or shelves the layout no longer
has, and «Приёмка» lines placed there that have not reached the stock yet. Pure: the caller reads the lots and lines;
nothing here touches the database."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from app.shared.warehouse_location import RackLayout, storage_location_fits

SHOWN_LOTS = 10  # the refusal lists this many lots, then «и ещё N»


@dataclass(frozen=True)
class OrphanedLot:
    grn: str
    package: str
    warehouse: str
    place: str


def plural(count: int, forms: tuple[str, str, str]) -> str:
    """«1 партия», «2 партии», «5 партий» — the form after a whole number."""
    n = abs(count) % 100
    if 10 < n < 20:
        return forms[2]
    last = n % 10
    return forms[0] if last == 1 else forms[1] if 2 <= last <= 4 else forms[2]


def orphaned_lots(lots: Iterable[object], layout: RackLayout) -> list[OrphanedLot]:
    """Lots with a balance whose place is a rack code that does not fit `layout`, by place then ГРН. An empty place
    or an old free-text address is no rack code and never blocks a layout."""
    found = [
        OrphanedLot(lot.grn, lot.package, lot.warehouse, lot.storage_location.strip())
        for lot in lots
        if lot.balance > 0 and lot.storage_location and not storage_location_fits(lot.storage_location, layout)
    ]
    return sorted(found, key=lambda item: (item.place, item.grn, item.package, item.warehouse))


def orphaned_receiving(lines: Iterable[object], layout: RackLayout) -> list[OrphanedLot]:
    """«Приёмка» lines placed on a rack code that does not fit `layout` and not on stock yet: handed over, they would
    be refused as a missing place. Same order as `orphaned_lots`."""
    found = [
        OrphanedLot(line.grn, line.package, line.warehouse, line.storage_location.strip())
        for line in lines
        if line.storage_location and not storage_location_fits(line.storage_location, layout)
    ]
    return sorted(found, key=lambda item: (item.place, item.grn, item.package, item.warehouse))


def _listed(items: list[OrphanedLot]) -> str:
    shown = "; ".join(
        f"{item.grn}{f' / {item.package}' if item.package else ''} — {item.place} ({item.warehouse})"
        for item in items[:SHOWN_LOTS]
    )
    return shown + (f" и ещё {len(items) - SHOWN_LOTS}" if len(items) > SHOWN_LOTS else "")


def orphaned_text(orphans: list[OrphanedLot], receiving: list[OrphanedLot] | None = None,
                  arriving: list[OrphanedLot] | None = None) -> str:
    """The refusal: how many lots (and «Приёмка» lines waiting with a place), the first SHOWN_LOTS of each with their
    places, what to do first."""
    parts = []
    count = len(orphans)
    if count:
        parts.append(f"На стеллажах и полках, которых не будет в новой раскладке, {plural(count, ('лежит', 'лежат', 'лежат'))} "
                     f"{count} {plural(count, ('партия', 'партии', 'партий'))}: {_listed(orphans)}. Сначала переместите их.")
    waiting = len(receiving or ())
    if waiting:
        parts.append(f"Строк «Приёмки» с местом там, ещё не переданных на склад: {waiting} — {_listed(receiving)}. "
                     "Сначала смените им место в «Приёмке».")
    coming = len(arriving or ())
    if coming:
        parts.append(f"Переданных на склад, но ещё не оприходованных партий с местом там: {coming} — {_listed(arriving)}. "
                     "Сохраните раскладку, когда они появятся на складе.")
    return " ".join(parts)
