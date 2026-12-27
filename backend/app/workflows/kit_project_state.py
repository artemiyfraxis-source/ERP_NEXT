"""«Проект отменён» на доске набора комплектов (обход 26.12.2026, PRJ-07): отмена проекта заявку не трогает — она и её
резерв остаются, пока их не отменит человек, поэтому доска и окно заявки должны это говорить. Только чтение; решение
человека в журнале плана сильнее снимка реестра (`project_terminal`)."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from uuid import UUID

from app.modules.fulfillment.domain import FulfillmentRequest, project_of
from app.modules.production.plan import PLAN_KINDS, PROJECT_TERMINALS, project_terminal, summarize_journal
from app.shared.project_number import normalize_project_number


def cancelled_projects_for_requests(
    requests: Iterable[FulfillmentRequest], production_factory: Callable[[], object] | None,
) -> dict[UUID, bool]:
    """Заявка → её проект отменён; одно чтение справочника проектов и записей «Статус проекта» на страницу. Заявка без
    проекта, проекта нет в плане, производство не подключено — False."""
    keys = {request.id: normalize_project_number(project_of(request.purpose)) for request in requests}
    if not callable(production_factory) or not any(keys.values()):
        return dict.fromkeys(keys, False)
    wanted = set(keys.values()) - {""}
    with production_factory() as uow:
        snapshots = {normalize_project_number(item.project): item for item in uow.plan_projects.list()}
        journal = summarize_journal(uow.plan_events.list(kinds=(PLAN_KINDS["status"],)))
    cancelled = {key for key in wanted if project_terminal(snapshots.get(key), journal.get(key)) in PROJECT_TERMINALS}
    return {request_id: key in cancelled for request_id, key in keys.items()}
