"""The «Заявки» list: every request, chips counted on the server, one page at a time (walk 21.12.2026, RQ-02/RQ-09).

Before: the list was the newest 200 requests without their procurement stage — four chips were always 0, the header
showed 200, an old «Новый» request never surfaced. Now the stage of every request comes from Procurement's read
port (one light read of all lines), the chips count every request matching the search, and only the asked page is
read in full and enriched with the purchase columns.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from uuid import UUID

from .application import UnitOfWork
from .domain import Request, ValidationError
from .stages import PRESETS, count_presets, presets_of


@dataclass(frozen=True)
class RequestsPage:
    items: list[Request]
    total: int  # requests matching the search and the chip
    counts: dict[str, int]  # per chip, over the search
    all_count: int  # every request matching the search («Все»)
    stages: dict[UUID, str] = field(default_factory=dict)  # procurement stage of the page's requests


StageIndex = Callable[[Sequence[UUID]], dict[UUID, str]]


def stage_index_of(lookup: object | None) -> StageIndex | None:
    """The procurement stages of many requests at once: `stage_index()` (all lines in one light read) when the port has
    it, else `stages_for(ids)`; None without Procurement (the request's own status stands)."""
    if lookup is None:
        return None
    index = getattr(lookup, "stage_index", None)
    if callable(index):
        return lambda ids: index()
    stages_for = getattr(lookup, "stages_for", None)
    return stages_for if callable(stages_for) else None


def list_requests_page(
    uow: UnitOfWork,
    stages: StageIndex | None,
    *,
    search: str = "",
    preset: str = "",
    limit: int = 100,
    offset: int = 0,
) -> RequestsPage:
    if preset and preset not in PRESETS:
        raise ValidationError(f"Неизвестный отбор «{preset}»")
    with uow:
        repository = uow.requests
        index = list(repository.list_index(search.strip()))  # type: ignore[attr-defined]
        handed = [request_id for request_id, status in index if status != "Новый"]
        by_id = stages(handed) if stages is not None and handed else {}
        counts = count_presets((status, by_id.get(request_id)) for request_id, status in index)
        chosen = [request_id for request_id, status in index
                  if not preset or preset in presets_of(status, by_id.get(request_id))]
        page_ids = chosen[offset:offset + limit]
        items = list(repository.by_ids(page_ids))  # type: ignore[attr-defined]
    return RequestsPage(
        items=items,
        total=len(chosen),
        counts=counts,
        all_count=len(index),
        stages={request_id: by_id[request_id] for request_id in page_ids if request_id in by_id},
    )
