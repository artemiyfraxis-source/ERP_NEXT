"""What a new «Раскладка» would leave behind (STK-03): lots with a balance on racks or shelves the layout no longer
has. Pure: the caller reads the lots; nothing here touches the database."""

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


def orphaned_text(orphans: list[OrphanedLot]) -> str:
    """The refusal: how many lots, the first SHOWN_LOTS of them with their places, what to do first."""
    count = len(orphans)
    shown = "; ".join(
        f"{item.grn}{f' / {item.package}' if item.package else ''} — {item.place} ({item.warehouse})"
        for item in orphans[:SHOWN_LOTS]
    )
    rest = f" и ещё {count - SHOWN_LOTS}" if count > SHOWN_LOTS else ""
    return (f"На стеллажах и полках, которых не будет в новой раскладке, {plural(count, ('лежит', 'лежат', 'лежат'))} {count} "
            f"{plural(count, ('партия', 'партии', 'партий'))}: {shown}{rest}. Сначала переместите их.")
