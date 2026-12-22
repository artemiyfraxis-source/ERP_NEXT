"""HTTP: доска мастера — будущие задания КБ с выданной техкартой, группы оборудования операций и групповое назначение
(правила — board.py)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, model_validator

from app.shared.clock import shop_now
from app.shared.http_auth import Principal, production_edit_principal, production_overview_principal
from app.shared.project_number import normalize_project_number
from app.shared.zoned_moment import ZonedMoment

from .api import (MachineBindingPayload, _box_result, _number, _result, closed_kbs, factory_number_warnings,
                  production_read_uow_factory, production_uow_factory, techcards_uow_factory)
from .resource_assignments import MachineBinding
from .application import UnitOfWork, open_work
from .autoplan_api import _handle, _techcards, references_uow_factory
from .cutting import kind_name, recipe_kind
from .board import (
    BoardAssignCommand,
    BoardItem,
    BoardMoveCommand,
    BoardOutputCommand,
    BoardRestoreCommand,
    BoardUnassignCommand,
    Equipment,
    RestoreItem,
    assign_board,
    board_resources,
    card_key,
    equipment_of,
    future_tasks,
    move_board,
    record_board_output,
    restore_board,
    unassign_board,
    unlaunched_cards,
)
from .domain import ProductionStatus, ProductionTask
from .equipment_catalog import EquipmentCatalog, load_catalog
from .machine_load import conflict_text, conflicts, operation_occupancies
from .machine_load_api import _snapshot


router = APIRouter(prefix="/api/production/board", tags=["production"])


class BoardItemPayload(BaseModel):
    # Настоящее задание — task_id + task_version; будущее (КБ без задания) — techcard_id + techcard_version.
    task_id: UUID | None = None
    task_version: int | None = Field(default=None, ge=1)
    techcard_id: UUID | None = None
    techcard_version: int | None = Field(default=None, ge=1)
    # Операция — по id или номеру этапа.
    operation_id: UUID | None = None
    position: int | None = Field(default=None, ge=1)
    # Штук изделий; null — вся операция.
    quantity: int | None = Field(default=None, ge=1, le=1_000_000)
    # Тираж нового задания (только у КБ к запуску); null — весь остаток тиража КБ.
    run: int | None = Field(default=None, ge=1, le=1_000_000)
    # Сколько по КБ было запущено, когда доску читали (future.launched); запустили ещё — 409.
    launched: int | None = Field(default=None, ge=0)
    machine_bindings: list[MachineBindingPayload] | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def _reference(self) -> "BoardItemPayload":
        if self.task_id is not None:
            if self.task_version is None:
                raise ValueError("Укажите версию задания")
        elif self.techcard_id is None or self.techcard_version is None:
            raise ValueError("Укажите задание (task_id и task_version) или КБ (techcard_id и techcard_version)")
        if self.operation_id is None and self.position is None:
            raise ValueError("Укажите операцию: operation_id или position")
        return self


class BoardOutputPayload(BaseModel):
    # КБ без задания, которую видел мастер, и этап маршрута.
    techcard_id: UUID
    techcard_version: int = Field(ge=1)
    position: int = Field(ge=1)
    good_quantity: int = Field(gt=0, le=1_000_000)
    # Тираж нового задания; null — весь остаток тиража КБ.
    run: int | None = Field(default=None, ge=1, le=1_000_000)
    fill_inputs: bool = False
    launched: int | None = Field(default=None, ge=0)


class AssignPayload(BaseModel):
    operator_id: UUID
    requested_start: ZonedMoment | None = None
    items: list[BoardItemPayload] = Field(min_length=1, max_length=500)


def _command(payload: AssignPayload, principal: Principal, now: datetime) -> BoardAssignCommand:
    return BoardAssignCommand(
        operator_id=payload.operator_id, requested_start=payload.requested_start,
        items=tuple(BoardItem(
            task_id=item.task_id, task_version=item.task_version, techcard_id=item.techcard_id,
            techcard_version=item.techcard_version, operation_id=item.operation_id, position=item.position,
            quantity=item.quantity, run=item.run, launched=item.launched,
            machine_bindings=tuple(MachineBinding(binding.etk_position, binding.machine_id)
                for binding in item.machine_bindings) if item.machine_bindings is not None else None,
        ) for item in payload.items), actor=principal.actor, now=now,
    )


@router.post("/resources")
def resources_preview(
    payload: AssignPayload,
    principal: Annotated[Principal, Depends(production_overview_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)],
    techcards_factory: Annotated[Callable[[], Any] | None, Depends(techcards_uow_factory)],
) -> dict:
    if techcards_factory is None and any(item.task_id is None for item in payload.items):
        raise HTTPException(status_code=503, detail="База техкарт не настроена")
    cards, ready = _techcards(techcards_factory)
    return {"items": _handle(lambda: board_resources(_command(payload, principal, now), uow_factory(), cards, ready))}


def _equipment(item: Equipment) -> dict:
    return {"key": item.key, "label": item.label, "limited": item.limited}


def _references(factory: Callable[[], Any] | None) -> EquipmentCatalog:
    """Станки БД.ОБ по ID модели и модель «Машины» БД.ОП по коду операции (по связи ячейки)."""
    return load_catalog(factory, operations=True)


def _categories(factory: Callable[[], Any] | None, codes: set[str]) -> dict[str, str]:
    """Категория карточки операции из библиотеки карточек по коду (первая карточка кода выигрывает)."""
    if factory is None or not codes:
        return {}
    with factory() as techcards:
        library = getattr(techcards, "operation_cards", None)
        templates = library.matching((), sorted(codes)) if library is not None else ()
    result: dict[str, str] = {}
    for template in templates:
        if template.code and template.category and template.code not in result:
            result[template.code] = template.category
    return result


def _codes(task: ProductionTask) -> set[str]:
    return {
        part.code for operation in task.operations
        for part in (operation.etk_ops or ()) if part.code
    } | {operation.code for operation in task.operations if operation.code}


def _with_equipment(body: dict, task: ProductionTask, groups: dict[UUID, Equipment]) -> dict:
    for row, operation in zip(body["operations"], task.operations):
        row["equipment"] = _equipment(groups[operation.id])
    return body


@router.get("")
def board(
    principal: Annotated[Principal, Depends(production_overview_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_read_uow_factory)],
    techcards_factory: Annotated[Callable[[], Any] | None, Depends(techcards_uow_factory)],
    references_factory: Annotated[Callable[[], Any] | None, Depends(references_uow_factory)],
    closed: Annotated[frozenset[str], Depends(closed_kbs)],
    project: Annotated[str, Query(max_length=200)] = "",
) -> dict:
    """Запущенные задания и будущие задания КБ с выданной техкартой на остаток тиража (quantity;
    launched — уже запущено по КБ) — из выданной сейчас ревизии; у каждой операции группа оборудования. КБ без тиража или с маршрутом, который не собрался, —
    в skipped с причиной. project — номер проекта; пусто — все.
    Отданное площадке целиком (handed_to, «Отдать в ЖУК») остаётся в tasks — проект показывает его с отметкой и
    «Вернуть на распределение» (walk 08.12); delivered — сданное площадкой (с ним вернуть нельзя), у остальных null."""
    cards, ready = _techcards(techcards_factory, closed)
    wanted = normalize_project_number(project) if project.strip() else ""

    def mine(value: str) -> bool:
        return not wanted or normalize_project_number(value) == wanted

    with uow_factory() as uow:
        stored = tuple(uow.production.with_status(ProductionStatus.RUNNING))
        open_cards = [card for card in unlaunched_cards(uow, stored, ready, cards) if mine(card.project)]
        handed = [task.id for task in stored if task.handed_to and mine(task.project)]
        deliveries = getattr(uow, "deliveries", None)
        totals = deliveries.totals(handed) if deliveries is not None else {}
        delivered = {task_id: totals.get(task_id, 0) for task_id in handed}
    # Будущее задание строит тот же запуск, что и первое назначение; кто запустит — не важно для показа.
    news, skipped = future_tasks(open_cards, principal.actor, now)
    tasks = sorted(
        (task for task in stored if mine(task.project)),
        key=lambda task: (task.deadline is None, task.deadline, task.number),
    )
    machines = _references(references_factory)
    codes = set().union(*(_codes(task) for task in (*tasks, *(item.task for item in news.values()))))
    categories = _categories(techcards_factory, codes)

    def document(task: ProductionTask):
        card = cards.get(card_key(task.project, task.item))
        return card.document if card is not None else None

    future = []
    for item in sorted(news.values(), key=lambda value: (value.card.deadline is None, value.card.deadline, value.card.project, value.card.index)):
        body = _result(item.task)
        body.update({
            "pending": True, "techcard_id": str(item.card.techcard_id), "techcard_version": item.card.version,
            "techcard_revision": item.card.revision if item.card.revision >= 1 else None,
            "customer": item.card.customer, "run": item.card.run, "launched": item.card.launched,
            "warnings": list(item.card.route.warnings),
        })
        future.append(_with_equipment(body, item.task, equipment_of(item.task, item.card.document, machines, categories)))
    return {
        "project": project.strip(),
        "tasks": [
            _with_equipment({**_result(task, delivered=delivered.get(task.id)), "pending": False}, task,
                            equipment_of(task, document(task), machines, categories))
            for task in tasks
        ],
        "future": future,
        "skipped": [{
            "techcard_id": str(item.card.techcard_id), "techcard_version": item.card.version,
            "project": item.card.project, "index": item.card.index, "name": item.card.name, "reason": item.reason,
        } for item in skipped],
    }


@router.get("/tasks/{task_id}/handover")
def handover_check(
    task_id: UUID,
    _: Annotated[Principal, Depends(production_overview_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_read_uow_factory)],
) -> dict:
    """Перед «Отдать в ЖУК» (окно подтверждения): open_work — начатые и не сданные работы (пока они есть, сервер
    передачу отклонит 409), kit_issued — комплект задания уже выдан в цех (при передаче его переносят руками),
    cutting_groups — группы резки, где строки задания ещё стоят (их площадка; передача на другую площадку откажет, пока
    строку не отделили от группы — walk 17.12, PROD-18)."""
    with uow_factory() as uow:
        task = uow.production.get(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Задание не найдено")
        started = open_work((task,), uow).get(task.id, [])
        materials = getattr(uow, "materials", None)
        issued = bool(task.fulfillment_request_id) and materials is not None             and task.fulfillment_request_id in materials.issued_requests((task.fulfillment_request_id,))
        groups = _cutting_groups(uow, task.id)
    return {"open_work": started, "kit_issued": issued, "cutting_groups": groups}


def _cutting_groups(uow: UnitOfWork, task_id: UUID) -> list[dict]:
    """Не отменённые группы резки с активной строкой задания: номер, вид резки словами, площадка и состояние группы."""
    cutting = getattr(uow, "cutting", None)
    if cutting is None:
        return []
    result = []
    for group in cutting.list(task_ids=[task_id]):
        if group.state == "cancelled":
            continue
        kind = recipe_kind(group.recipe)
        try:
            name = kind_name(kind, group.recipe_version)
        except KeyError:
            name = ""
        result.append({"id": str(group.id), "number": group.number, "kind": kind, "kind_name": name,
                       "site": group.site, "state": group.state})
    return result


@router.post("/assign")
def assign(
    payload: AssignPayload,
    principal: Annotated[Principal, Depends(production_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)],
    techcards_factory: Annotated[Callable[[], Any] | None, Depends(techcards_uow_factory)],
    references_factory: Annotated[Callable[[], Any] | None, Depends(references_uow_factory)],
) -> dict:
    """Группа операций одному монтажнику одной транзакцией: недостающие задания создаются из выданной сейчас ревизии,
    операции встают подряд по сроку → КБ → этапу. Устаревшая доска (версия задания или техкарты) — 409."""
    if techcards_factory is None and any(item.task_id is None for item in payload.items):
        raise HTTPException(status_code=503, detail="База техкарт не настроена")
    cards, ready = _techcards(techcards_factory)
    command = _command(payload, principal, now)
    done = _handle(lambda: assign_board(command, uow_factory(), cards, ready))
    return _assigned_body(done, payload.operator_id, now, uow_factory, techcards_factory, references_factory)


def _before_body(items) -> list[dict]:
    return [{
        "task_id": str(item.task_id), "task_version": item.task_version, "operation_id": str(item.operation_id),
        "operator_id": str(item.operator_id) if item.operator_id else None,
        "remove_operator_id": str(item.remove_operator_id) if item.remove_operator_id else None,
        "start": item.start.isoformat() if item.start else None,
        "finish": item.finish.isoformat() if item.finish else None,
        "quantity": item.quantity,
    } for item in items]


def _assigned_body(done, operator_id: UUID, now: datetime, uow_factory, techcards_factory, references_factory) -> dict:
    numbers = {task.id: task.number for task in done.tasks}
    warnings = [*done.warnings, *_machine_warnings(done, operator_id, now, uow_factory, techcards_factory, references_factory),
                *factory_number_warnings(uow_factory, done.created)]
    return {
        "tasks": [_result(task) for task in done.tasks],
        "created": [{
            "id": str(task.id), "number": task.number, "techcard_id": str(task.techcard_id),
            "techcard_revision": task.techcard_revision,
        } for task in done.created],
        "placed": [{
            "task_id": str(item.task_id), "task_number": numbers.get(item.task_id, ""),
            "operation_id": str(item.operation_id), "position": item.position, "quantity": item.quantity,
            "start": item.start.isoformat(), "finish": item.finish.isoformat(),
        } for item in done.placed],
        "refused": [{
            "task_id": str(item.item.task_id) if item.item.task_id else None,
            "techcard_id": str(item.item.techcard_id) if item.item.techcard_id else None,
            "operation_id": str(item.item.operation_id) if item.item.operation_id else None,
            "position": item.item.position, "reason": item.reason,
        } for item in done.refused],
        "warnings": list(dict.fromkeys(warnings)),
        # Окна долей, изменённые действием (перенесённая и сдвинутые), как они были ДО — это тело для /restore.
        "before": _before_body(done.before),
    }


class MovePayload(BaseModel):
    operation_id: UUID
    task_id: UUID
    task_version: int = Field(ge=1)
    from_operator_id: UUID
    to_operator_id: UUID
    requested_start: ZonedMoment | None = None
    machine_bindings: list[MachineBindingPayload] | None = Field(default=None, max_length=100)


@router.post("/move")
def move(
    payload: MovePayload,
    principal: Annotated[Principal, Depends(production_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)],
    techcards_factory: Annotated[Callable[[], Any] | None, Depends(techcards_uow_factory)],
    references_factory: Annotated[Callable[[], Any] | None, Depends(references_uow_factory)],
) -> dict:
    """Долю операции — другому монтажнику и/или на другое время одной транзакцией (снять + поставить тем же расчётом, что
    назначение): не встало — прежняя доля на месте. Ответ как у /assign плюс before — окна, что изменились, как были до
    (тело для /restore). Устаревшая версия задания — 409."""
    command = BoardMoveCommand(
        task_id=payload.task_id, task_version=payload.task_version, operation_id=payload.operation_id,
        from_operator_id=payload.from_operator_id, to_operator_id=payload.to_operator_id,
        requested_start=payload.requested_start, actor=principal.actor, now=now,
        machine_bindings=tuple(MachineBinding(item.etk_position, item.machine_id) for item in payload.machine_bindings)
        if payload.machine_bindings is not None else None,
    )
    done = _handle(lambda: move_board(command, uow_factory()))
    return _assigned_body(done, payload.to_operator_id, now, uow_factory, techcards_factory, references_factory)


class UnassignPayload(BaseModel):
    task_id: UUID
    task_version: int = Field(ge=1)
    operation_id: UUID
    operator_id: UUID


@router.post("/unassign")
def unassign(
    payload: UnassignPayload,
    principal: Annotated[Principal, Depends(production_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)],
) -> dict:
    """«Снять» монтажника с операции с доски: как снятие на экране задания, плюс before — окна долей, что изменились
    (снятая и сдвинутые у бригады), как были до, — тело для /restore. Устаревшая версия задания — 409. Если снятие
    отменило задание, before пуст."""
    command = BoardUnassignCommand(
        task_id=payload.task_id, task_version=payload.task_version, operation_id=payload.operation_id,
        operator_id=payload.operator_id, actor=principal.actor, now=now,
    )
    done = _handle(lambda: unassign_board(command, uow_factory()))
    return {
        "task": _result(done.tasks[0]),
        "warnings": list(done.warnings),
        "before": _before_body(done.before),
    }


class RestoreItemPayload(BaseModel):
    task_id: UUID
    operation_id: UUID
    # null — доли быть не должно: снимается доля remove_operator_id (нет — все доли операции, которых нет в запросе).
    operator_id: UUID | None = None
    remove_operator_id: UUID | None = None
    start: datetime | None = None
    finish: datetime | None = None
    quantity: int | None = Field(default=None, ge=1, le=1_000_000)

    @model_validator(mode="after")
    def _window(self) -> "RestoreItemPayload":
        if self.operator_id is not None and (self.start is None or self.finish is None or self.finish < self.start):
            raise ValueError("У возвращаемой доли нужны начало и конец (конец не раньше начала)")
        return self


class RestoreExpectedPayload(BaseModel):
    task_id: UUID
    task_version: int = Field(ge=1)


class RestorePayload(BaseModel):
    items: list[RestoreItemPayload] = Field(min_length=1, max_length=1000)
    expected: list[RestoreExpectedPayload] = Field(min_length=1, max_length=1000)


@router.post("/restore")
def restore(
    payload: RestorePayload,
    principal: Annotated[Principal, Depends(production_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)],
) -> dict:
    """«Отменить»: окна долей возвращаются ровно такими, как в items (before из /move, /assign), одной транзакцией.
    Какое-то задание изменилось с тех пор (версия не та, что в expected) — 409 «Доска изменилась…». Ответ: новые версии
    заданий и before — окна до отмены (чтобы повторить)."""
    command = BoardRestoreCommand(
        items=tuple(RestoreItem(
            task_id=item.task_id, operation_id=item.operation_id, operator_id=item.operator_id, start=item.start,
            finish=item.finish, quantity=item.quantity, set_quantity="quantity" in item.model_fields_set,
            remove_operator_id=item.remove_operator_id,
        ) for item in payload.items),
        expected=tuple((item.task_id, item.task_version) for item in payload.expected),
        actor=principal.actor, now=now,
    )
    done = _handle(lambda: restore_board(command, uow_factory()))
    return {
        "tasks": [{"id": str(task.id), "number": task.number, "version": task.version, "status": task.status.value}
                  for task in done.tasks],
        "before": _before_body(done.before),
        "warnings": list(done.warnings),  # «… — назначено без станка» of a share the undo put back
    }


@router.post("/manual-output")
def manual_output(
    payload: BoardOutputPayload,
    principal: Annotated[Principal, Depends(production_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_uow_factory)],
    techcards_factory: Annotated[Callable[[], Any] | None, Depends(techcards_uow_factory)],
) -> dict:
    """«Уже сделано» по КБ без задания: задание создаётся из выданной сейчас ревизии (как первым назначением) и в нём
    же записываются готовые штуки этапа — одной транзакцией. Устаревшая доска — 409."""
    if techcards_factory is None:
        raise HTTPException(status_code=503, detail="База техкарт не настроена")
    cards, ready = _techcards(techcards_factory)
    done = _handle(lambda: record_board_output(BoardOutputCommand(
        techcard_id=payload.techcard_id, techcard_version=payload.techcard_version, position=payload.position,
        good_quantity=payload.good_quantity, actor=principal.actor, now=now, run=payload.run,
        fill_inputs=payload.fill_inputs, launched=payload.launched,
    ), uow_factory(), cards, ready))
    box = done.box
    warnings = [f"Создано задание {done.task.number}. Записано {_number(box.quantity)} шт на этап {box.operation_position}, коробка {box.code or box.number}."]
    warnings.extend(done.warnings)
    warnings.extend(factory_number_warnings(uow_factory, [done.task]))
    if done.filled:
        warnings.append("Отбиты готовыми: " + ", ".join(
            f"этап {item.operation_position} — {_number(item.quantity)} шт"
            for item in sorted(done.filled, key=lambda item: item.operation_position)
        ) + ".")
    operation = next(item for item in done.task.operations if item.position == payload.position)
    return {
        "task": _result(done.task), "operation_id": str(operation.id), "box": _box_result(box),
        "output_id": str(done.output.id), "filled": [_box_result(item) for item in done.filled], "warnings": warnings,
    }


def _machine_warnings(done, operator_id: UUID, now: datetime, uow_factory, techcards_factory, references_factory) -> list[str]:
    """Станок операции в её новом окне уже занят всеми единицами — предупреждение, как у ручной постановки (не запрет)."""
    snapshot = _snapshot(now, uow_factory, techcards_factory, references_factory)
    result: list[str] = []
    for item in done.placed:
        task = snapshot.tasks.get(item.task_id)
        steps = snapshot.steps.get(item.operation_id)
        if task is None or not steps:
            continue
        operation = task.operation(item.operation_id)
        share = operation.share_of(operator_id)
        if share is None or share.planned_start is None:
            continue
        candidate = operation_occupancies(
            task, operation, steps, [((share.operator_id,), share.quantity, share.planned_start, share.planned_finish)],
            snapshot.holidays, snapshot.shift,
        )
        others = [
            other for other in snapshot.occupancies
            if other.operation_id != operation.id or share.operator_id not in other.operator_ids
        ]
        result.extend(conflict_text(conflict, snapshot.names) for conflict in conflicts(candidate, others, snapshot.units))
    return result
