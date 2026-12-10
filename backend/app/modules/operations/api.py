"""Portal inbox, the module tasks of a project, plus restricted audit and outbox diagnostics."""

from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.modules.production.plan import normalize_project_number
from app.shared.clock import MOSCOW, moscow_now
from app.shared.http_auth import (
    Principal,
    access_admin_principal,
    authenticated_principal,
    operations_view_principal,
    production_edit_principal,
    production_view_principal,
    projects_view_principal,
    require_section,
    section_allowed,
    shipping_manager_principal,
    shipping_view_principal,
)

from .application import (
    CloseProjectTaskCommand,
    DeadLetterNotFound,
    DeadLetterRetryRefused,
    MarkReadCommand,
    RetryDeadLetterCommand,
    UnitOfWork,
    UnreadDeletion,
    background_health,
    close_project_task,
    delete_notification,
    delete_notifications,
    mark_notifications_read,
    reopen_project_task,
    retry_dead_letter,
)
from .background import BackgroundHealth
from .domain import ProjectTask, ProjectTaskError, task_module_label
from .links import FULL, notification_place, shown_body


router = APIRouter(tags=["operations"])


class ReadPayload(BaseModel):
    ids: list[UUID] = Field(default_factory=list, max_length=100)


def operations_uow_factory(request: Request) -> Callable[[], UnitOfWork]:
    factory = getattr(request.app.state, "operations_uow_factory", None)
    if not callable(factory):
        raise HTTPException(status_code=503, detail="База ERP не настроена")
    return factory


def _opens(principal: Principal):
    """Whether the reader may open a section needing these keys (`links.SECTION_NEEDS`)."""
    def allowed(needs) -> bool:
        if needs == FULL:
            return principal.full_access
        return not needs or section_allowed(principal, tuple(needs), "view")
    return allowed


def _notification(item, allowed) -> dict:
    return {
        "id": str(item.id),
        "created_at": item.created_at.isoformat(),
        "type": item.kind,
        "reference": item.reference,
        "title": item.title,
        "body": shown_body(item.body),
        "read": item.read_at is not None,
        "link": notification_place(item.kind, item.reference, item.link, allowed),
    }


@router.get("/api/notifications")
def notifications(
    principal: Annotated[Principal, Depends(authenticated_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(operations_uow_factory)],
    limit: Annotated[int, Query(ge=1, le=100)] = 40,
) -> dict:
    with uow_factory() as uow:
        rows = uow.notifications.list_for(principal.email, limit)
        unread, read = uow.notifications.unread_count(principal.email), uow.notifications.read_count(principal.email)
    allowed = _opens(principal)
    # `unread` / `read` — the whole inbox, not the page of `limit` rows: «Удалить прочитанные (N)» says what the
    # server will delete (review of #1316).
    return {"notifications": [_notification(item, allowed) for item in rows], "unread": unread, "read": read}


@router.get("/api/notifications/unread")
def unread(
    principal: Annotated[Principal, Depends(authenticated_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(operations_uow_factory)],
) -> dict:
    """The bell on every screen (PortalApp.html paintBell_): only the count, polled once a minute."""
    with uow_factory() as uow:
        return {"unread": uow.notifications.unread_count(principal.email)}


@router.post("/api/notifications/read")
def mark_read(
    payload: ReadPayload,
    principal: Annotated[Principal, Depends(authenticated_principal)],
    now: Annotated[datetime, Depends(moscow_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(operations_uow_factory)],
) -> dict:
    unread = mark_notifications_read(
        MarkReadCommand(principal.email, tuple(payload.ids), now),
        uow_factory(),
    )
    return {"unread": unread}


@router.delete("/api/notifications/{notification_id}")
def delete_one(
    notification_id: UUID,
    principal: Annotated[Principal, Depends(authenticated_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(operations_uow_factory)],
    confirm: Annotated[bool, Query()] = False,
) -> dict:
    """Remove one item of the caller's own inbox; someone else's id answers 404 like a missing one. An unread one only
    with `?confirm=true` (the ERP window said it is unread), else 409."""
    try:
        unread = delete_notification(principal.email, notification_id, uow_factory(), confirmed=confirm)
    except KeyError:
        raise HTTPException(status_code=404, detail="Уведомление не найдено") from None
    except UnreadDeletion as error:
        raise HTTPException(status_code=409, detail=str(error)) from None
    return {"unread": unread}


@router.delete("/api/notifications")
def delete_many(
    principal: Annotated[Principal, Depends(authenticated_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(operations_uow_factory)],
    scope: Annotated[Literal["read"] | None, Query()] = None,
    ids: Annotated[list[UUID] | None, Query(alias="id", max_length=100)] = None,
    confirm: Annotated[bool, Query()] = False,
) -> dict:
    """Clear the caller's own inbox: `?scope=read` («Удалить прочитанные») or `?id=…&id=…` (the marked rows; unread
    among them only with `confirm=true`, else 409). There is no «everything» (SHELL-11); other users' items are never
    touched."""
    if (scope is None) == (not ids):
        raise HTTPException(status_code=422, detail="Укажите либо scope=read, либо список id")
    try:
        deleted, unread = delete_notifications(
            principal.email, ids=tuple(ids or ()), only_read=scope == "read", uow=uow_factory(), confirmed=confirm,
        )
    except UnreadDeletion as error:
        raise HTTPException(status_code=409, detail=str(error)) from None
    return {"deleted": deleted, "unread": unread}


_AUDIT_PARAMS = frozenset({
    "event_type", "aggregate_id", "limit", "actor", "q", "q_event", "date_from", "date_to", "before",
})

def _audit_cursor(value: str) -> tuple[datetime, UUID]:
    """`before` = «<occurred_at ISO>|<id>» of the last row already shown."""
    try:
        moment, _, row_id = value.rpartition("|")
        return datetime.fromisoformat(moment), UUID(row_id)
    except ValueError:
        raise HTTPException(status_code=422, detail="Некорректный курсор журнала") from None


def _day_start(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=MOSCOW)


@router.get("/api/operations/audit")
def audit(
    request: Request,
    _principal: Annotated[Principal, Depends(operations_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(operations_uow_factory)],
    event_type: Annotated[list[Annotated[str, Field(max_length=128)]], Query(max_length=40)] = (),
    aggregate_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    actor: Annotated[str, Query(max_length=255)] = "",
    q: Annotated[str, Query(max_length=200)] = "",
    q_event: Annotated[list[Annotated[str, Field(max_length=128)]], Query(max_length=200)] = (),
    date_from: date | None = None,
    date_to: date | None = None,
    before: Annotated[str, Query(max_length=100)] = "",
) -> dict:
    """The journal page by page: filters (event type contains, actor, text, period `date_from`..`date_to` inclusive in
    Moscow days), newest first, `before` = the previous page's `next_before`. `total` = events in the whole filter.
    A parameter the endpoint does not know is refused, never silently ignored."""
    unknown = sorted(set(request.query_params) - _AUDIT_PARAMS)
    if unknown:
        raise HTTPException(status_code=422, detail=f"Неизвестные параметры журнала: {', '.join(unknown)}")
    if date_from and date_to and date_to < date_from:
        raise HTTPException(status_code=422, detail="Конец периода раньше начала")
    cursor = _audit_cursor(before) if before else None
    with uow_factory() as uow:
        page = uow.operations.audit(
            event_types=tuple(item.strip() for item in event_type if item.strip()),
            aggregate_id=aggregate_id,
            limit=limit,
            actor=actor.strip(),
            text=q.strip(),
            text_events=tuple(q_event),
            since=_day_start(date_from) if date_from else None,
            until=_day_start(date_to + timedelta(days=1)) if date_to else None,
            before=cursor,
            with_actors=cursor is None,
        )
    events = [{
        "id": str(row["id"]),
        "aggregate_id": str(row["aggregate_id"]),
        "event_type": row["event_type"],
        "actor": row["actor"],
        "department": row["department"],
        "occurred_at": row["occurred_at"].isoformat(),
        "details": row["details"],
    } for row in page["events"]]
    last = events[-1] if events else None
    return {
        "events": events,
        "total": page["total"],
        "next_before": f"{last['occurred_at']}|{last['id']}" if last and page["more"] else None,
        "actors": page["actors"],
    }


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def tls_exceptions(request: Request) -> list[str]:
    """Supplier domains read without a certificate check (ERP_TLS_UNVERIFIED_HOSTS), set by the app at start."""
    return list(getattr(request.app.state, "tls_exception_hosts", ()) or ())


def background_payload(health: BackgroundHealth, counts: dict) -> dict:
    """Audit U08: the worker's heartbeats and the age of the queue, as «Системный журнал» and /api/health show them."""
    oldest = health.oldest_pending
    return {
        "ok": health.ok,
        "problems": list(health.problems),
        "groups": [{
            "key": group.key,
            "label": group.label,
            "status": group.status,
            "success_at": _iso(group.success_at),
            "failure_at": _iso(group.failure_at),
            "error": group.error,
            "duration_ms": group.duration_ms,
            "failures": group.failures,
            "max_silence_seconds": int(group.max_silence.total_seconds()),
        } for group in health.groups],
        "topics": [{
            "topic": topic.topic,
            "count": topic.count,
            "oldest_at": _iso(topic.oldest_at),
            "age_seconds": int(topic.age.total_seconds()),
            "status": topic.status,
        } for topic in health.topics],
        "oldest_pending_seconds": int(oldest.age.total_seconds()) if oldest is not None else None,
        **{key: counts[key] for key in ("total", "published", "pending", "dead")},
    }


@router.get("/api/operations/outbox")
def outbox(
    request: Request,
    principal: Annotated[Principal, Depends(operations_view_principal)],
    now: Annotated[datetime, Depends(moscow_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(operations_uow_factory)],
) -> dict:
    health, counts = background_health(now, uow_factory())
    return {
        **background_payload(health, counts),
        "failures": [{
            "id": str(row["id"]),
            "topic": row["topic"],
            "attempts": row["attempts"],
            "error": row["error"],
            "dead": row["dead"],
            "created_at": _iso(row["created_at"]),
            "failed_at": _iso(row["failed_at"]),
            "next_attempt_at": _iso(row["next_attempt_at"]),
            "reference": row["reference"],
        } for row in counts["failures"]],
        # «Повторить» on a stopped job: the administrator's command, journalled (POST …/retry).
        "can_retry": principal.full_access and not principal.service,
        "tls_exceptions": tls_exceptions(request),
    }


@router.post("/api/operations/outbox/{message_id}/retry")
def retry_outbox_message(
    message_id: UUID,
    principal: Annotated[Principal, Depends(access_admin_principal)],
    now: Annotated[datetime, Depends(moscow_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(operations_uow_factory)],
) -> dict:
    """Retry a stopped (dead-lettered) background job as it is. Repeating the call is harmless."""
    try:
        requeued = retry_dead_letter(RetryDeadLetterCommand(message_id, principal.actor, now), uow_factory())
    except DeadLetterNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except DeadLetterRetryRefused as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {"id": str(message_id), "requeued": requeued}


# ── Задачи модулям по проекту (ARCH-TRACK-3, C2) ─────────────────────────
# Читает задачу тот, кому открыт её раздел или «Проекты» (карточка проекта показывает всё по проекту); закрывает —
# тот, кто правит раздел задачи: те же ворота, что у самого действия (запуск задания, оформление отправки).
# Полный доступ проходит сквозь список ролей в `require_section`.
_TASK_GATES = {
    "production": (production_view_principal, production_edit_principal),
    "shipping": (shipping_view_principal, shipping_manager_principal),
}


def _task_gates(module: str):
    return _TASK_GATES.get(module) or (require_section(module, "view"), require_section(module, "edit"))


def _passes(gate, principal: Principal) -> bool:
    try:
        gate(principal)
    except HTTPException:
        return False
    return True


def _project_task(task: ProjectTask, can_close: bool) -> dict:
    return {
        "id": str(task.id),
        "project": task.project,
        "item_index": task.item_index,
        "module": task.module,
        "module_label": task_module_label(task.module),
        "kind": task.kind,
        "title": task.title,
        "status": task.status.value,
        "status_label": task.status_label,
        "created_at": task.created_at.isoformat(),
        "closed_at": task.closed_at.isoformat() if task.closed_at is not None else None,
        "closed_by": task.closed_by,
        "source_type": task.source_type,
        "can_close": can_close and task.is_open,
    }


@router.get("/api/project-tasks")
def project_tasks(
    principal: Annotated[Principal, Depends(authenticated_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(operations_uow_factory)],
    project: Annotated[str, Query(max_length=255)] = "",
    module: Annotated[str, Query(max_length=64)] = "",
    status: Annotated[str, Query(pattern="^(open|done|cancelled)?$")] = "",
    limit: Annotated[int, Query(ge=1, le=1000)] = 500,
) -> dict:
    """Задачи, которые арбитр поставил модулям: фильтр по проекту (как в треке — «708K.4» = «708К.4»), разделу, статусу."""
    with uow_factory() as uow:
        tasks = uow.project_tasks.list(
            project=normalize_project_number(project) if project.strip() else "",
            module=module.strip(), status=status, limit=limit,
        )
    whole_project = _passes(projects_view_principal, principal)
    rights: dict[str, tuple[bool, bool]] = {}
    for task in tasks:
        if task.module not in rights:
            view, edit = _task_gates(task.module)
            rights[task.module] = (_passes(view, principal), _passes(edit, principal))
    return {"tasks": [
        _project_task(task, rights[task.module][1]) for task in tasks if whole_project or rights[task.module][0]
    ]}


@router.post("/api/project-tasks/{task_id}/close")
def close_task(
    task_id: UUID,
    principal: Annotated[Principal, Depends(authenticated_principal)],
    now: Annotated[datetime, Depends(moscow_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(operations_uow_factory)],
) -> dict:
    """Закрыть задачу руками — то, что арбитр не замечает сам. Право — правка раздела задачи."""
    with uow_factory() as uow:
        task = uow.project_tasks.get(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Задача не найдена")
    _task_gates(task.module)[1](principal)
    try:
        closed = close_project_task(CloseProjectTaskCommand(task_id, principal.actor, now), uow_factory())
    except KeyError as error:
        raise HTTPException(status_code=404, detail="Задача не найдена") from error
    except ProjectTaskError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {"task": _project_task(closed, True)}


@router.post("/api/project-tasks/{task_id}/reopen")
def reopen_task(
    task_id: UUID,
    principal: Annotated[Principal, Depends(access_admin_principal)],
    now: Annotated[datetime, Depends(moscow_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(operations_uow_factory)],
) -> dict:
    """Отменить автоматическое закрытие задачи плана/запуска (администратор); событие журнала — кто и когда."""
    try:
        task = reopen_project_task(CloseProjectTaskCommand(task_id, principal.actor, now), uow_factory())
    except KeyError as error:
        raise HTTPException(status_code=404, detail="Задача не найдена") from error
    except ProjectTaskError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {"task": _project_task(task, True)}
