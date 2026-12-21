"""The «Заявки» list: every request, chips counted on the server, one page at a time (walk 21.12.2026, RQ-02/RQ-09).

Before: the list was the newest 200 requests without their procurement stage — four chips were always 0, the header
showed 200, an old «Новый» request never surfaced. Now the chips are counted in SQL over every request matching the
search, joined with Procurement's per-request aggregate of its lines (`stage_aggregate`, built by the read port, so
Requests never names Procurement's tables); only the asked page is read in full and enriched with the purchase
columns, its stages and what a repeat would send.
"""

from __future__ import annotations

from dataclasses import dataclass

from .application import UnitOfWork
from .domain import Request, ValidationError
from .stages import PRESETS


@dataclass(frozen=True)
class RequestsPage:
    items: list[Request]
    total: int  # requests matching the search and the chip
    counts: dict[str, int]  # per chip, over the search
    all_count: int  # every request matching the search («Все»)


def stage_aggregate_of(lookup: object | None):
    """Procurement's per-request aggregate of its lines (a SQL selectable), None without the port's support."""
    builder = getattr(lookup, "stage_aggregate", None)
    return builder() if callable(builder) else None


def list_requests_page(
    uow: UnitOfWork,
    stages,
    *,
    search: str = "",
    preset: str = "",
    limit: int = 100,
    offset: int = 0,
) -> RequestsPage:
    """``stages`` — `stage_aggregate_of(port)`. Bounded: two aggregate statements and one page read, never every row."""
    if preset and preset not in PRESETS:
        raise ValidationError(f"Неизвестный отбор «{preset}»")
    with uow:
        repository = uow.requests
        ids, total, counts, everything = repository.list_page(  # type: ignore[attr-defined]
            search.strip(), preset, limit, offset, stages)
        items = list(repository.by_ids(ids))  # type: ignore[attr-defined]
    return RequestsPage(items=items, total=total, counts=counts, all_count=everything)
