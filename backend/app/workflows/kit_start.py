"""Когда КБ уходит в цех — для доски набора комплектов: самое раннее плановое начало среди живых заданий КБ
(«Запущено»; отменённые и выполненные не считаются), номер этого задания и исполнитель первой доли. Ключ — тот же
`kit_stage_key(проект, КБ)`, что у выдачи частями (`kit_pieces`) и приёмки ГП. Только чтение; модули друг друга не
импортируют — их склеивает этот workflow."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from app.modules.fulfillment.application import kit_key
from app.modules.fulfillment.domain import FulfillmentRequest, project_of
from app.modules.production.domain import ProductionStatus, ProductionTask
from app.modules.production.plan import kit_stage_key
from app.shared.project_number import normalize_project_number


@dataclass(frozen=True)
class KitStart:
    key: str  # kit_stage_key: «180К.11|КБ1»
    item_index: str  # «КБ1»
    planned_start: datetime | None  # None — у живых заданий КБ ещё нет плана
    task_id: UUID
    task_number: str
    executor_id: UUID | None
    executor_name: str  # "" — нет исполнителя или его нет в справочнике


def task_start(task: ProductionTask) -> tuple[datetime, UUID] | None:
    """Самая ранняя плановая доля задания: (начало, исполнитель); None — задание не расписано по людям."""
    shares = [
        (share.planned_start, index, share.operator_id)
        for index, share in enumerate(share for operation in task.operations for share in operation.shares)
        if share.planned_start is not None
    ]
    if not shares:
        return None
    start, _index, operator_id = min(shares, key=lambda item: (item[0], item[1]))
    return start, operator_id


def earliest_starts(tasks: Iterable[ProductionTask], names: Mapping[UUID, str]) -> dict[str, KitStart]:
    """КБ → самое раннее плановое начало среди её живых заданий. КБ, у живых заданий которой плана нет, остаётся с
    `planned_start=None` и первым из них (в порядке чтения — старые первыми)."""
    result: dict[str, KitStart] = {}
    for task in tasks:
        if task.status is not ProductionStatus.RUNNING:
            continue
        key = kit_stage_key(task.project, task.item)
        found = task_start(task)
        start, executor = found if found else (None, None)
        current = result.get(key)
        if current is not None and (start is None or (current.planned_start is not None and current.planned_start <= start)):
            continue
        result[key] = KitStart(
            key=key, item_index=str(task.item or "").strip().upper(), planned_start=start,
            task_id=task.id, task_number=task.number,
            executor_id=executor, executor_name=names.get(executor, "") if executor else "",
        )
    return result


def kit_starts_many(production_factory: Callable[[], object] | None, projects: Iterable[str]) -> dict[str, KitStart]:
    """Одно чтение производства на все проекты (`production_read_uow_factory`): задания по проектам, ФИО исполнителей
    одним запросом. Без фабрики или проектов — пусто."""
    wanted = list(dict.fromkeys(str(project or "").strip() for project in projects if str(project or "").strip()))
    if not callable(production_factory) or not wanted:
        return {}
    with production_factory() as uow:
        tasks = [task for project in wanted for task in uow.production.for_project(project)]
        executors = {
            found[1] for task in tasks
            if task.status is ProductionStatus.RUNNING and (found := task_start(task)) is not None and found[1]
        }
        names = uow.operators.names(executors) if executors else {}
        return earliest_starts(tasks, names)


def kit_starts(production_factory: Callable[[], object] | None, project: str) -> dict[str, KitStart]:
    """Один проект (`kit_starts_many`)."""
    return kit_starts_many(production_factory, [project])


def starts_for_requests(
    requests: Iterable[FulfillmentRequest], production_factory: Callable[[], object] | None,
) -> dict[UUID, KitStart | None]:
    """Заявка → когда её КБ уходит в цех; одно чтение производства на всю страницу (`kit_starts_many`). Заявка без
    проекта или КБ, КБ без живых заданий, нет фабрики производства — None."""
    keys: dict[UUID, str | None] = {}
    for request in requests:
        key = kit_key(request.purpose)
        keys[request.id] = kit_stage_key(*key) if key else None
    projects = sorted({key.split("|", 1)[0] for key in keys.values() if key})
    starts = kit_starts_many(production_factory, projects)
    return {request_id: starts.get(key) if key else None for request_id, key in keys.items()}


def customers_for_requests(
    requests: Iterable[FulfillmentRequest], production_factory: Callable[[], object] | None,
) -> dict[UUID, str]:
    """Заявка → заказчик её проекта (`production_plan_projects.customer`, ключ — номер проекта без регистра и пробелов);
    одно чтение справочника проектов на страницу. Нет проекта у заявки, проекта в плане или фабрики — пустая строка."""
    keys = {request.id: normalize_project_number(project_of(request.purpose)) for request in requests}
    if not callable(production_factory) or not any(keys.values()):
        return {request_id: "" for request_id in keys}
    with production_factory() as uow:
        customers = {normalize_project_number(item.project): " ".join(str(item.customer or "").split())
                     for item in uow.plan_projects.list()}
    return {request_id: customers.get(key, "") if key else "" for request_id, key in keys.items()}
