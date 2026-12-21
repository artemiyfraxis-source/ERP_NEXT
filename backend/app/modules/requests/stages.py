"""Where a request stands in purchasing, as the «Заявки» list filters and counts it (walk 21.12.2026, RQ-02/RQ-09).

The stage of a handed-off request is Procurement's: the statuses of its procurement lines, joined « / » in the order
the lines were created (a split request has several). Before Procurement takes it the stage is the request's own
status. The presets are the six chips of the list; a request may fall into several (one part «Жду счет», another
«В оплату»), and the counts are taken over every request on the server, not over a window of the newest ones.
"""

from __future__ import annotations

from collections.abc import Iterable

DONE = "Готово"
CANCELLED = "Отменено"

# Key → chip label, in the order of the chips. «Ждут переноса» — the request is «Новый» and waits for «В закупку».
PRESETS: dict[str, str] = {
    "new": "Ждут переноса",
    "in_work": "В работе",
    "awaiting_invoice": "Ждут счёт",
    "to_pay": "Ждут оплаты",
    "done": "Выполнено",
    "cancelled": "Отменено",
}


def stage_parts(stage: str | None) -> list[str]:
    return [part.strip() for part in str(stage or "").split(" / ") if part.strip()]


def stage_closed(stage: str | None) -> bool:
    """Every procurement line of the request is «Готово» or «Отменено»: nothing is moving any more."""
    parts = stage_parts(stage)
    return bool(parts) and all(part in (DONE, CANCELLED) for part in parts)


def presets_of(status: str, stage: str | None) -> set[str]:
    """The chips a request with this own ``status`` and procurement ``stage`` counts under."""
    stage = stage or status
    parts = stage_parts(stage)
    closed = stage_closed(stage)
    found: set[str] = set()
    if status == "Новый":
        found.add("new")
    if status == "В работе" and not closed:
        found.add("in_work")
    if "Жду счет" in parts:
        found.add("awaiting_invoice")
    if "В оплату" in parts:
        found.add("to_pay")
    if closed and DONE in parts:
        found.add("done")
    if closed and DONE not in parts:
        found.add("cancelled")
    return found


def count_presets(rows: Iterable[tuple[str, str | None]]) -> dict[str, int]:
    """``rows`` — (own status, procurement stage or None) of every request in the search."""
    counts = dict.fromkeys(PRESETS, 0)
    for status, stage in rows:
        for key in presets_of(status, stage):
            counts[key] += 1
    return counts
