"""Transactional production-task launch, assignment, and calendar use cases."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from decimal import ROUND_CEILING, Decimal
from hashlib import sha256
import json
import logging
from math import ceil
from typing import Iterable, Mapping, Protocol, Sequence
from uuid import UUID, uuid4

from app.shared.clock import shop_ago
from app.shared.events import AuditEvent
from app.shared.identity import Actor
from .resource_assignments import MachineBinding
from .resource_claims import ResourceConflict

from .dispatch import (
    DispatchCalendar,
    LoadClock,
    MachineOccupancy,
    Move,
    NodeKey,
    Progress,
    apply_moves,
    wall_time as dispatch_wall,
    free_slot,
    input_floor,
    inputs_ready,
    local,
    localize,
    overrun_window,
    place,
    plan_floor,
    reflow,
    remainder,
    remaining_seconds,
    share_group,
    share_seconds,
    shop_time,
    split_shares,
)
from .launchable import launch_facts, launched_quantity, stage_name, written_off_quantity
from .domain import (
    BusyInterval,
    DEFAULT_SHIFT,
    FinishBasis,
    FlowMode,
    MARKS_ISSUED_EVENT,
    MARKS_RELEASED_EVENT,
    MarkEvent,
    RESTORED_EVENT,
    OperationShare,
    OperatorSkill,
    PlanResult,
    ProductionOperation,
    ProductionStatus,
    ProductionTask,
    ProductionValidationError,
    TaskDelivery,
    WorkShift,
    add_work_seconds,
    delivered_total,
    latest_of_item,
    mark_serial_range,
    next_working_moment,
    plan_operation,
    skill_of,
)
from .flow import FlowPlan, FlowStep, plan_flow
from .plan import kit_stage_key
from .scheduling import AllStagesDone, ScheduleVariant, schedule_task, schedule_variants, upstream_ids, waited_input
from .marking_sources import expand_serial, serial_source
from .archive_numbers import archive_block
from .traceability import DefectStatus, SerialStatus, clean_designation, default_designation, factory_number, factory_number_key

logger = logging.getLogger(__name__)

# 0222: заводские номера изделий выданы при печати этикетки (first/last — номера, count — сколько изделий).
FACTORY_NUMBERS_ISSUED_EVENT = "production.factory_numbers_issued"
# Заводские номера при запуске не выданы (отказ распределителя): задание запущено, номера выдаются кнопкой позже.
FACTORY_NUMBERS_DEFERRED_EVENT = "production.factory_numbers_deferred"

# Владелец 22.10: «запущенное — когда его поставили на кого-то; если поставили и убрали, то оно уже не запущено».
UNSTARTED_CANCEL_REASON = "Снят последний исполнитель — задание не начато"


class ConcurrentProductionUpdate(RuntimeError):
    pass


class DuplicateLaunch(ConcurrentProductionUpdate):
    """Эту КБ одновременно запустил другой запуск (автоплан или «Создать задание»): его задание уже создано."""

    def __init__(self, message: str = "Задание по этой КБ уже создано — обновите"):
        super().__init__(message)


@dataclass(frozen=True)
class Operator:
    id: UUID
    name: str
    site: str
    active: bool
    department: str = ""  # отдел из справочника сотрудников, для списка монтажников на экране мастера
    # Флаги карточки сотрудника (уровни доступа, 04.10): «Монтажник (работает в цеху)» и «Мастер площадки».
    shop_worker: bool = False
    site_master: bool = False

    @property
    def installer(self) -> bool:
        """Монтажник (владелец, 29.09: «тут только монтажники должны быть»): активный сотрудник с флагом «Монтажник
        (работает в цеху)» — уровень доступа и должность не важны. Без флага (директора, мастера, снабжение,
        админ-учётки) работу не получают. Площадка не важна: ЖУК планируется как ЦАР (владелец 29.10, раньше — 30.09 —
        его людей по часам не расписывали)."""
        return self.active and self.shop_worker


@dataclass(frozen=True)
class Absence:
    id: UUID
    operator_id: UUID
    from_date: date
    to_date: date
    kind: str
    # Written from a registered leave request (identity/leave.py); None — the master's own row.
    leave_request_id: UUID | None = None


ABSENCE_KINDS = frozenset({"Отпуск", "Больничный", "Отгул", "Командировка", "Учёба"})


class ProductionRepository(Protocol):
    def get(self, task_id: UUID) -> ProductionTask | None: ...
    def by_idempotency_key(self, key: str) -> ProductionTask | None: ...
    def list(self, limit: int = 200, after_id: UUID | None = None) -> Sequence[ProductionTask]: ...
    def for_project(self, project: str) -> Sequence[ProductionTask]: ...
    def with_status(self, status: ProductionStatus) -> Sequence[ProductionTask]: ...
    def launched_kits(self) -> set[tuple[str, str]]: ...
    def planned(self, since: datetime) -> Sequence[ProductionTask]: ...
    def lock(self, task_id: UUID) -> None: ...
    def lock_projects(
        self, task_ids: Sequence[UUID] = (), *, projects: Sequence[str] = (), planned_since: datetime | None = None,
    ) -> None: ...
    def reserve_number(self) -> str: ...
    def last_launch_seqs(self, techcard_ids: Sequence[UUID]) -> dict[UUID, int]: ...
    def add(self, task: ProductionTask, launch_seq: int | None = None) -> None: ...
    def worked(self, task_ids: Sequence[UUID]) -> set[UUID]: ...
    def marks_issued(self, task_ids: Sequence[UUID]) -> set[UUID]: ...
    def printed_factory_numbers(self, task_ids: Sequence[UUID]) -> dict[UUID, str]: ...
    def mark_events(self, task_ids: Sequence[UUID]) -> Sequence[MarkEvent]: ...
    def delete(self, task_id: UUID) -> None: ...


class OperatorRepository(Protocol):
    def get(self, operator_id: UUID) -> Operator | None: ...
    def list(self) -> Sequence[Operator]: ...


class CalendarRepository(Protocol):
    def holidays(self) -> frozenset[date]: ...
    def holiday_on(self, day: date) -> bool: ...
    def absent_on(self, operator_id: UUID, day: date) -> bool: ...
    def absences(self) -> Sequence[Absence]: ...
    def shift(self) -> WorkShift: ...
    def replace(self, holidays: frozenset[date], absences: tuple[Absence, ...], shift: WorkShift) -> None: ...
    def replace_shift(self, shift: WorkShift) -> None: ...
    def replace_leave_absences(self, absences: tuple[Absence, ...]) -> int: ...
    def lock(self) -> None: ...


class SkillRepository(Protocol):
    def list(self) -> Sequence[OperatorSkill]: ...
    def lock(self) -> None: ...
    def replace_for_operator(self, operator_id: UUID, skills: tuple[OperatorSkill, ...]) -> None: ...


class AppendOnlyRepository(Protocol):
    def add(self, item) -> None: ...


class SerialAllocator(Protocol):
    def ensure_task(self, task_id: UUID, task_number: str, quantity: int) -> bool: ...
    def stored_ranges(self, task_ids: Sequence[UUID]) -> dict[UUID, tuple[int, int, str]]: ...
    def archive_last_serial(self, project: str, designation: str) -> int: ...
    def assign_factory_numbers(self, task_id: UUID, designation: str, numbers: dict[int, tuple[int, str]]) -> list: ...
    def list_for_task(self, task_id: UUID) -> list: ...


class UnitOfWork(Protocol):
    production: ProductionRepository
    operators: OperatorRepository
    calendar: CalendarRepository
    skills: SkillRepository
    audit: AppendOnlyRepository
    serials: SerialAllocator

    def __enter__(self): ...
    def __exit__(self, exc_type, exc, traceback): ...
    def commit(self) -> None: ...


@dataclass(frozen=True)
class LaunchProductionCommand:
    idempotency_key: str
    project: str
    item: str
    name: str
    quantity: int
    fulfillment_request_id: UUID | None
    deadline: date | None
    operations: tuple[ProductionOperation, ...]
    actor: Actor
    now: datetime
    # Техкарта и её ревизия, с которых взяты нормы (план задания, «Обновить нормы из ЭТК»).
    techcard_id: UUID | None = None
    techcard_revision: int | None = None
    # Последний номер запуска этой КБ, который видел запускающий (автоплан читает его до расчёта); None — читается
    # при запуске. Задание получает следующий номер; занятый номер — DuplicateLaunch.
    seen_launch_seq: int | None = None
    cutting_document: Mapping | None = None
    cutting_site: str | None = None
    cutting_card_version: int | None = None
    issue_separately: bool = False
    # Тираж КБ (набор, нет — партия выданной ЭТК; `launchable.kb_runs` / `ReadyCard.quantity`): жёсткий предел запуска
    # (владелец 29.10: «больше тиража нет»). None — тираж не известен, запуск без проверки (вызывающий предупреждает).
    kb_run: int | None = None


class KbRunExceeded(ConcurrentProductionUpdate):
    """Новое задание вывело бы запущенное по КБ за её тираж (409): «по КБ уже запущено N из M — можно запустить не
    больше K». Уже запущенное сверх тиража (старые данные) не трогается — отказывает только новый запуск."""


@dataclass(frozen=True)
class AssignProductionCommand:
    task_id: UUID
    expected_version: int
    operation_id: UUID
    operator_ids: tuple[UUID, ...]
    requested_start: datetime | None
    actor: Actor
    now: datetime
    dry: bool = False
    machine_bindings: tuple[MachineBinding, ...] | None = None
    # The caller shows plan warnings: a machine position may stay without a unit when the site has none of its
    # models («назначено без станка»); otherwise refused (409) as before.
    allow_missing_machine: bool = False
    # Явный старт в прошлом, внахлёст с работой людей или раньше входов (обход 17.12, PROD-05; владелец: «гибкие этапы
    # на время испытаний» — предупреждать, не запрещать). None — старый клиент: сохраняется как раньше, предупреждения
    # в plan.notices и в warnings. False — при предупреждениях не сохранять, вернуть их (plan.saved = False);
    # True — мастер подтвердил, сохранить.
    confirm: bool | None = None


@dataclass(frozen=True)
class StartNotice:
    """Предупреждение о старте этапа: kind — «past» (старт раньше «сейчас»), «overlap» (на занятое время человека или
    его отсутствие), «before_previous» (раньше конца этапа, чей полуфабрикат идёт в этот)."""
    kind: str
    text: str
    # Те же факты полями (ISO, время цеха), чтобы экран собрал строку в поясе смотрящего: start — старт этапа, now —
    # «сейчас», until — конец чужой работы, ready — когда готов вход; who/label — кто занят и чем; stage/stage_name — этап-вход.
    start: str | None = None
    now: str | None = None
    until: str | None = None
    ready: str | None = None
    who: str | None = None
    label: str | None = None
    stage: int | None = None
    stage_name: str | None = None


@dataclass(frozen=True)
class CheckedPlan(PlanResult):
    """План назначения с разобранными предупреждениями о старте; saved — назначение записано."""
    notices: tuple[StartNotice, ...] = ()
    saved: bool = True


@dataclass(frozen=True)
class AssignShareCommand:
    """Доля операции монтажнику с экрана мастера: штуки и момент, с которого ставить (или снять долю)."""
    task_id: UUID
    expected_version: int
    operation_id: UUID
    operator_id: UUID
    quantity: int | None
    requested_start: datetime | None
    actor: Actor
    now: datetime
    remove: bool = False
    machine_bindings: tuple[MachineBinding, ...] | None = None
    allow_missing_machine: bool = False  # as AssignProductionCommand


@dataclass(frozen=True)
class HandOverProductionCommand:
    task_id: UUID
    expected_version: int
    site: str
    actor: Actor
    now: datetime


@dataclass(frozen=True)
class SetProductionCancelledCommand:
    task_id: UUID
    expected_version: int
    cancelled: bool
    actor: Actor
    now: datetime
    # Тиражи КБ (kit_stage_key → штук) для «Вернуть в работу»: вернуть можно, пока запущенное по КБ не превысит тираж.
    # None — тиражи не известны (база техкарт не настроена), не проверяется.
    kb_runs: Mapping[str, int] | None = None


@dataclass(frozen=True)
class ReplaceProductionCalendarCommand:
    holidays: frozenset[date]
    absences: tuple[Absence, ...]
    actor: Actor
    now: datetime
    shift: WorkShift = DEFAULT_SHIFT
    # Что окно видело при открытии; другое на сервере — CalendarChanged, ничего не записано. None — без сверки.
    expected: CalendarSnapshot | None = None


@dataclass(frozen=True)
class CalendarSnapshot:
    """Календарь, как его видел экран: праздники, отсутствия мастера (без заявлений) и смена (None — не сверять)."""
    holidays: frozenset[date]
    absences: tuple[tuple[UUID, date, date, str], ...]
    shift: WorkShift | None


class CalendarChanged(Exception):
    """Календарь изменили с другого компьютера после того, как окно его прочитало."""


def _manual_absences(absences) -> tuple[tuple[UUID, date, date, str], ...]:
    return tuple(sorted(
        (item.operator_id, item.from_date, item.to_date, item.kind) for item in absences if item.leave_request_id is None
    ))


@dataclass(frozen=True)
class ReplaceOperatorSkillsCommand:
    operator_id: UUID
    skills: tuple[OperatorSkill, ...]
    actor: Actor
    now: datetime


@dataclass(frozen=True)
class AutoScheduleCommand:
    task_id: UUID
    expected_version: int
    replan: bool
    max_crew: int
    actor: Actor
    now: datetime
    machine_bindings: tuple[tuple[UUID, tuple[MachineBinding, ...]], ...] = ()


def _fingerprint(command: LaunchProductionCommand) -> str:
    payload = {
        "project": command.project.strip(),
        "item": command.item.strip(),
        "name": command.name.strip(),
        "quantity": command.quantity,
        "fulfillment_request_id": str(command.fulfillment_request_id or ""),
        "deadline": command.deadline.isoformat() if command.deadline else None,
        "operations": [
            {
                "position": operation.position,
                "code": operation.code,
                "stage": operation.stage,
                "description": operation.description,
                "seconds_per_unit": str(operation.seconds_per_unit),
                "setup_seconds": str(operation.setup_seconds),
            }
            for operation in command.operations
        ],
    }
    if command.cutting_document is not None:
        from .cutting import cutting_recipe
        recipe, _reason = cutting_recipe(command.project, command.cutting_site or "", command.cutting_document, command.operations)
        if recipe:
            payload["cutting"] = {"key": recipe.key, "row": recipe.row, "separate": command.issue_separately,
                                  "card_version": command.cutting_card_version}
    return sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _audit(task: ProductionTask, event_type: str, actor: Actor, now: datetime, details: dict, uow: UnitOfWork) -> None:
    uow.audit.add(AuditEvent(
        id=uuid4(), aggregate_id=task.id, event_type=event_type,
        actor=actor, occurred_at=now, details=details,
    ))


def launch_production(command: LaunchProductionCommand, uow: UnitOfWork) -> ProductionTask:
    with uow:
        task, created = launch_task(command, uow)
        if created or uow.serials.ensure_task(task.id, task.number, task.quantity):
            uow.commit()
        return task


def launch_task(command: LaunchProductionCommand, uow: UnitOfWork) -> tuple[ProductionTask, bool]:
    """Запуск задания внутри открытой единицы работы, без коммита: номер ПЗ, ключ идемпотентности, серийники, аудит.
    Один путь для «Создать задание» и автоплана (он пишет задание и его расписание одним коммитом).
    Возвращает задание и True, если оно создано сейчас (False — ключ уже запускал это же задание).
    Задание по техкарте получает следующий номер запуска КБ; два запуска из одного состояния — DuplicateLaunch."""
    key = str(command.idempotency_key or "").strip()
    if not key:
        raise ProductionValidationError("Idempotency key обязателен")
    if command.cutting_document is not None and command.cutting_site is None:
        operator = uow.operators.get(command.actor.id)
        command = replace(command, cutting_site=operator.site if operator else "")
    fingerprint = _fingerprint(command)
    existing = uow.production.by_idempotency_key(key)
    if existing is not None:
        if existing.source_fingerprint != fingerprint:
            # A retry of a pre-group launch must keep its identity and must not group historical work.
            cutting = getattr(uow, "cutting", None)
            historical = command.cutting_document is not None and existing.source_fingerprint == _fingerprint(
                replace(command, cutting_document=None),
            ) and not (cutting and any(cutting.for_operation(op.id) for op in existing.operations))
            if not historical:
                raise ProductionValidationError("Idempotency key уже использован для другого задания")
        return existing, False
    # Номер запуска КБ читается до номера ПЗ: номер ПЗ берётся под замком, и после ожидания замка параллельный
    # запуск уже был бы виден — а гонку должна поймать уникальность (techcard_id, launch_seq).
    launch_seq = None
    if command.techcard_id is not None:
        seen = command.seen_launch_seq
        if seen is None:
            seen = uow.production.last_launch_seqs((command.techcard_id,)).get(command.techcard_id, 0)
        launch_seq = seen + 1
    uow.production.lock_projects(projects=(command.project,))
    check_kb_run(command.project, command.item, command.quantity, command.kb_run, uow)
    task = ProductionTask.create(
        number=uow.production.reserve_number(),
        source_idempotency_key=key,
        source_fingerprint=fingerprint,
        project=command.project,
        item=command.item,
        name=command.name,
        quantity=command.quantity,
        fulfillment_request_id=command.fulfillment_request_id,
        deadline=command.deadline,
        launched_by=command.actor.name,
        operations=command.operations,
        created_at=command.now,
        techcard_id=command.techcard_id,
        techcard_revision=command.techcard_revision,
    )
    uow.production.add(task, launch_seq)
    uow.serials.ensure_task(task.id, task.number, task.quantity)
    _audit(task, "production.launched", command.actor, command.now, {"number": task.number}, uow)
    issue_factory_numbers_at_launch(task, command.cutting_document, command.actor, command.now, uow)
    if command.cutting_document is not None and getattr(uow, "cutting", None) is not None:
        from .cutting import cutting_recipes
        from .cutting_batch import machine_rows
        operator = uow.operators.get(command.actor.id)
        site = command.cutting_site if command.cutting_site is not None else (operator.site if operator else "")
        # Each preparation PF (cable cut, labels, tubes) joins its own group of the same kind (owner 20.11).
        recipes, _refused = cutting_recipes(task.project, site, command.cutting_document, task.operations,
                                            machine_row=machine_rows(uow))
        for recipe in recipes:
            uow.cutting.attach(task, recipe, command.now, uow.production, separate=command.issue_separately,
                               document=command.cutting_document, card_version=command.cutting_card_version)
    return task, True


def check_kb_run(project: str, item: str, quantity: int, run: int | None, uow: UnitOfWork) -> None:
    """Тираж КБ — жёсткий предел запуска (владелец 29.10): запущенное по КБ (не отменённые задания; «Выполнено» с
    недостачей — без неё, списанное ОТК — тоже без него, `launched_quantity`) + новое ≤ тиража, иначе 409. Один путь для «Создать задание», доски,
    «Записать готовыми», «Запустить готовые» и автоплана — под замком проекта (`launch_task`), поэтому два запуска
    подряд не проскочат оба. run None — тираж не известен: не проверяется."""
    if run is None:
        return
    key = kit_stage_key(project, item)
    _tasks, launched, written_off = kb_launched(project, key, uow)
    if launched + quantity <= run:
        return
    left = max(run - launched, 0)
    raise KbRunExceeded(
        f"По КБ {project} {item} уже {launched_text(launched, written_off, run)} — "
        + (f"можно запустить не больше {left} шт" if left else "запускать больше нечего")
    )


def kb_launched(project: str, key: str, uow: UnitOfWork) -> tuple[list[ProductionTask], int, int]:
    """(задания КБ, сколько по ней занимает тираж, сколько списано ОТК и тираж не занимает) — счёт предела запуска; им же
    говорит «Исправить решение» (`qc_pieces.RunOverrun`)."""
    tasks = _tasks_of_kb(project, key, uow)
    facts = launch_facts(uow, tasks)
    return tasks, launched_quantity(tasks, facts).get(key, 0), written_off_quantity(tasks, facts).get(key, 0)


def launched_text(launched: int, written_off: int, run: int) -> str:
    """«запущено 7 из 5 шт, списано ОТК 1» — одни слова у отказа запуска и у предупреждения об исправленном решении."""
    return f"запущено {launched + written_off} из {run} шт" + (f", списано ОТК {written_off}" if written_off else "")


def _tasks_of_kb(project: str, key: str, uow: UnitOfWork) -> list[ProductionTask]:
    return [task for task in uow.production.for_project(project) if kit_stage_key(task.project, task.item) == key]


def _task(command_task_id: UUID, expected_version: int, uow: UnitOfWork) -> ProductionTask:
    task = uow.production.get(command_task_id)
    if task is None:
        raise KeyError(f"Production task not found: {command_task_id}")
    if task.version != expected_version:
        raise ConcurrentProductionUpdate("Задание изменилось после загрузки формы")
    return task


def _same_timezone(value: datetime, reference: datetime) -> datetime:
    if value.tzinfo is None and reference.tzinfo is not None:
        return value.replace(tzinfo=reference.tzinfo)
    if value.tzinfo is not None and reference.tzinfo is None:
        return value.replace(tzinfo=None)
    return value


def _shift(calendar: CalendarRepository) -> WorkShift:
    loader = getattr(calendar, "shift", None)
    return loader() if loader is not None else DEFAULT_SHIFT


def _busy(
    tasks: Sequence[ProductionTask],
    task_id: UUID,
    operation_id: UUID,
    reference: datetime,
    clock: LoadClock | None = None,
) -> dict[UUID, tuple[BusyInterval, ...]]:
    """Занятость монтажников по назначенной работе. С clock затянувшаяся доля занимает монтажника от «сейчас»
    (dispatch.overrun_window), а не своим истёкшим планом."""
    result: dict[UUID, list[BusyInterval]] = {}
    for task in tasks:
        if task.status is ProductionStatus.CANCELLED:
            continue
        here = localize(task, reference) if clock is not None else task
        for operation in here.operations:
            if task.id == task_id and operation.id == operation_id:
                continue
            # Занятость — по долям: у раздробленной операции у каждого своё окно.
            for share in operation.shares:
                if share.planned_start is None or share.planned_finish is None:
                    continue
                overrun = overrun_window(here, operation, share_group(operation, share), clock)
                start, finish = overrun or (share.planned_start, share.planned_finish)
                result.setdefault(share.operator_id, []).append(BusyInterval(
                    f"{task.number} · этап {operation.position}{' · затянулось' if overrun else ''}",
                    _same_timezone(start, reference),
                    _same_timezone(finish, reference),
                ))
    return {key: tuple(value) for key, value in result.items()}


def _machine_busy(
    tasks: Sequence[ProductionTask],
    machines: frozenset[str],
    clock: LoadClock,
    operation_id: UUID,
    reference: datetime,
) -> tuple[BusyInterval, ...]:
    """Занятость станков machines другой работой: окна долей операций на этих станках (затянувшиеся — от «сейчас») и
    резервации, которых план не двигает (наладка и т. п.)."""
    calendar = clock.calendar
    result: list[BusyInterval] = []
    live: set[UUID] = set()
    for task in tasks:
        if task.status is ProductionStatus.CANCELLED:
            continue
        here = localize(task, reference)
        for operation in here.operations:
            live.add(operation.id)
            shared = calendar.machines_of(operation.id) & machines
            if operation.id == operation_id or not shared:
                continue
            for share in operation.shares:
                if share.planned_start is None or share.planned_finish is None:
                    continue
                start, finish = overrun_window(here, operation, share_group(operation, share), clock) or (
                    share.planned_start, share.planned_finish)
                result.append(BusyInterval(
                    f"станок {calendar.machines.label(min(shared))}: {task.number} · этап {operation.position}",
                    _same_timezone(start, reference), _same_timezone(finish, reference),
                ))
    for since, until, key, _ in calendar.foreign(machines, live | {operation_id}, reference):
        result.append(BusyInterval(f"станок {calendar.machines.label(key)}: занят", since, until))
    return tuple(result)


def _load_clock(uow: UnitOfWork, now: datetime, tasks: Iterable[ProductionTask]) -> LoadClock:
    """«Сейчас» для загрузки монтажников (_busy): сданное читается только по заданиям со взятой и не сданной долей —
    только у них может быть затянувшаяся работа."""
    started = [
        task.id for task in tasks
        if any(share.started_at is not None and share.finished_at is None
               for operation in task.operations for share in operation.shares)
    ]
    return LoadClock(now, _dispatch_calendar(uow, now), _skills(uow), _progress(uow, started))


def _with_absences(
    busy: dict[UUID, tuple[BusyInterval, ...]],
    absences: Sequence[Absence],
    operator_ids: tuple[UUID, ...],
    tzinfo,
) -> dict[UUID, tuple[BusyInterval, ...]]:
    result = {key: list(value) for key, value in busy.items()}
    selected = set(operator_ids)
    for absence in absences:
        if absence.operator_id not in selected:
            continue
        result.setdefault(absence.operator_id, []).append(BusyInterval(
            f"{absence.kind} {absence.from_date.isoformat()}…{absence.to_date.isoformat()}",
            datetime.combine(absence.from_date, time.min, tzinfo),
            datetime.combine(absence.to_date + timedelta(days=1), time.min, tzinfo),
        ))
    return {key: tuple(value) for key, value in result.items()}


def _checked_names(
    uow: UnitOfWork,
    operation: ProductionOperation,
    operator_ids: tuple[UUID, ...],
    actor: Actor,
) -> dict[UUID, str]:
    names: dict[UUID, str] = {}
    cutting = getattr(uow, "cutting", None)
    member = cutting.for_operation(operation.id) if cutting else None
    group = cutting.get(member.group_id) if member else None
    for operator_id in operator_ids:
        operator = uow.operators.get(operator_id)
        if operator is None or not operator.active:
            raise ProductionValidationError("Оператора нет в справочнике сотрудников")
        if group and group.site and operator.site != group.site:
            raise ProductionValidationError("Исполнитель другой площадки — сначала отделите строку от группы резки")
        if not operator.installer and operator_id not in operation.operator_ids:
            raise ProductionValidationError(f"{operator.name} не монтажник: работу назначают только монтажникам")
        names[operator_id] = operator.name
    # Площадка мастера (владелец, 29.09: в Жуковском распределяет свой мастер): мастер с площадкой ставит только
    # сотрудников своей площадки; без площадки (директор, технолог, снабжение) — всех. Уже стоящих не выгоняем.
    assigner = uow.operators.get(actor.id)
    if assigner is not None and assigner.site:
        strangers = [
            names[operator_id] for operator_id in operator_ids
            if operator_id not in operation.operator_ids and uow.operators.get(operator_id).site != assigner.site
        ]
        if strangers:
            raise ProductionValidationError(
                f"Площадка {assigner.site}: назначать можно только своих сотрудников, не {', '.join(strangers)}"
            )
    return names


def _skills(uow: UnitOfWork) -> dict[str, dict[UUID, OperatorSkill]]:
    skills: dict[str, dict[UUID, OperatorSkill]] = {}
    for item in uow.skills.list():
        skills.setdefault(item.operation_code, {})[item.operator_id] = item
    return skills


def assign_production(command: AssignProductionCommand, uow: UnitOfWork) -> tuple[ProductionTask, PlanResult]:
    with uow:
        result = assign_task(command, uow)
        if not command.dry:
            _commit_naming(uow, (result[0],), command.now)
        return result


def assign_task(command: AssignProductionCommand, uow: UnitOfWork) -> tuple[ProductionTask, PlanResult]:
    """Assign a child within the caller transaction (also used by cutting groups)."""
    if getattr(uow, "cutting", None) is not None:
        uow.cutting.assert_standalone(command.operation_id)
    task = _task(command.task_id, command.expected_version, uow)
    operation = task.operation(command.operation_id)
    names = _checked_names(uow, operation, command.operator_ids, command.actor)
    skills = _skills(uow)
    tasks = uow.production.list(limit=10_000)
    clock = _load_clock(uow, command.now, tasks)
    busy = _with_absences(
        _busy(tasks, task.id, operation.id, command.now, clock),
        uow.calendar.absences(),
        command.operator_ids,
        command.now.tzinfo,
    )
    # Станок этапа занят другой работой — препятствие для каждого из назначаемых (ревью #1470).
    machines = (
        frozenset(item.machine_id for item in command.machine_bindings) if command.machine_bindings is not None
        else clock.calendar.machines_of(operation.id)
    )
    if machines:
        taken = _machine_busy(tasks, machines, clock, operation.id, command.now)
        busy = {**busy, **{key: (*busy.get(key, ()), *taken) for key in command.operator_ids}}
    # Не раньше всего, что идёт в эту операцию по схеме входов (в цепочке — все прежние этапы).
    upstream = upstream_ids(task.operations, operation.id)
    previous_ends = [
        (_same_timezone(item.planned_finish, command.now), item) for item in task.operations
        if item.id in upstream and item.planned_finish is not None
    ]
    previous_finishes = [finish for finish, _ in previous_ends]
    earliest = max([command.now, *previous_finishes])
    floor = next_working_moment(command.now, uow.calendar.holidays(), _shift(uow.calendar))
    # Пустой старт — первое свободное время: plan_operation перебирает не больше 50 помех, на плотном плане цеха их
    # больше, и окно вставало поверх чужой работы (отказ записи). Ищем дальше, пока окно не свободно.
    for _ in range(40):
        plan = plan_operation(
            operation=operation,
            quantity=task.operation_units(operation.id),
            operator_ids=command.operator_ids,
            requested_start=_same_timezone(shop_time(command.requested_start), command.now) if command.requested_start else None,
            earliest_start=earliest,
            busy=busy,
            holidays=uow.calendar.holidays(),
            shift=_shift(uow.calendar),
            skills=skills,
            names=names,
        )
        if command.requested_start is not None or plan.start is None:
            break
        clashes = [
            interval.finish for operator_id in command.operator_ids for interval in busy.get(operator_id, ())
            if interval.start < plan.finish and plan.start < interval.finish
        ]
        if not clashes:
            break
        earliest = max(clashes)
    # «Старт раньше окончания предыдущего этапа» (plan_operation сравнивает с earliest, где есть и «сейчас») — только
    # если предыдущий этап есть и старт раньше его конца; старт в прошлом у этапа без входа — это «в прошлом», один раз.
    previous_finish = max(previous_finishes, default=None)
    if plan.start is not None and (previous_finish is None or _same_timezone(plan.start, previous_finish) >= previous_finish):
        plan = replace(plan, warnings=tuple(
            text for text in plan.warnings if text != "Старт раньше окончания предыдущего этапа"))
    # Сроки других операций пришли из базы: SQLite отдаёт их без пояса, PostgreSQL — с поясом. Новый план
    # пишется в той же форме, иначе сроки задания не сравнить между собой.
    stored = next((
        value for item in task.operations if item.id != operation.id
        for value in (item.planned_start, item.planned_finish) if value is not None
    ), None)
    if stored is not None:
        plan = replace(
            plan,
            start=_same_timezone(plan.start, stored) if plan.start else None,
            finish=_same_timezone(plan.finish, stored) if plan.finish else None,
        )
    notices = _start_notices(plan, command, floor, max(previous_ends, key=lambda pair: pair[0], default=None), busy, names) if command.requested_start else ()
    plan = CheckedPlan(
        plan.start, plan.finish,
        (*plan.warnings, *(item.text for item in notices if item.kind == "past")),
        notices,
    )
    updated = task.assign(operation.id, command.operator_ids, plan, command.actor.name)
    if command.dry:
        # prodAssign_ dry: the preview is computed exactly like the save and nothing is written.
        return task, plan
    if command.confirm is False and notices:
        # Новый клиент: сначала спросить мастера, сохранить только с confirm=True.
        return task, replace(plan, saved=False)
    if command.machine_bindings is not None and getattr(uow, "resources", None) is None:
        raise ProductionValidationError("Назначение оборудования ещё не подключено")
    # След работы — до записи: снятая доля могла быть «взята».
    unstarted = bool(operation.shares) and not command.operator_ids and not _has_work(task, uow)
    uow.production.add(updated)
    resources = getattr(uow, "resources", None)
    if resources is not None:
        resources.ensure_assignment(updated, operation.id, command.operator_ids, command.machine_bindings, crew=True,
                                    allow_missing=command.allow_missing_machine)
        # «нет станка модели из ЭТК на площадке — назначено без станка»: a warning, not a refusal (owner 29.10).
        if command.allow_missing_machine and (taken := resources.take_warnings()):
            plan = replace(plan, warnings=(*plan.warnings, *taken))
    _audit(updated, "production.assigned", command.actor, command.now, {
        "operation_id": str(operation.id),
        "operator_ids": [str(value) for value in command.operator_ids],
        "planned_start": plan.start.isoformat() if plan.start else None,
        "planned_finish": plan.finish.isoformat() if plan.finish else None,
        # Аудит — как раньше: предупреждение «в прошлом» показывается мастеру, в журнал отдельно не пишется.
        "warnings": [text for text in plan.warnings if text not in {item.text for item in notices if item.kind == "past"}],
    }, uow)
    if unstarted:
        updated, _ = cancel_if_unassigned(updated, command.actor, command.now, uow)
    return updated, plan


def _start_notices(
    plan: PlanResult,
    command: AssignProductionCommand,
    floor: datetime,
    previous: tuple[datetime, ProductionOperation] | None,
    busy: dict[UUID, tuple[BusyInterval, ...]],
    names: dict[UUID, str],
) -> tuple[StartNotice, ...]:
    """Чем плох явный старт этапа: в прошлом, внахлёст с занятостью людей, раньше конца этапа-входа."""
    if plan.start is None or plan.finish is None:
        return ()
    start, finish = plan.start, plan.finish
    notices: list[StartNotice] = []
    if _same_timezone(start, floor) < floor:
        notices.append(StartNotice(
            "past", f"Старт {start:%d.%m.%Y %H:%M} — в прошлом (сейчас {command.now:%d.%m.%Y %H:%M})",
            start=start.isoformat(), now=command.now.isoformat(),
        ))
    if previous is not None and _same_timezone(start, previous[0]) < previous[0]:
        ready, source = previous
        notices.append(StartNotice(
            "before_previous", f"Старт раньше окончания этапа {source.position} «{stage_name(source.stage)}» ({ready:%d.%m.%Y %H:%M})",
            start=start.isoformat(), ready=ready.isoformat(), stage=source.position, stage_name=stage_name(source.stage),
        ))
    for operator_id in command.operator_ids:
        for interval in busy.get(operator_id, ()):
            since, until = _same_timezone(interval.start, start), _same_timezone(interval.finish, start)
            if since < finish and start < until:
                notices.append(StartNotice("overlap", (
                    f"{names.get(operator_id, 'Оператор')} занят(а): {interval.label}, "
                    f"{interval.start:%d.%m.%Y %H:%M}–{interval.finish:%d.%m.%Y %H:%M}"
                ), start=interval.start.isoformat(), until=interval.finish.isoformat(),
                    who=names.get(operator_id, "Оператор"), label=interval.label))
    return tuple(notices)


def _dispatch_calendar(uow: UnitOfWork, now: datetime) -> DispatchCalendar:
    absences: dict[UUID, list[tuple[datetime, datetime]]] = {}
    for absence in uow.calendar.absences():
        absences.setdefault(absence.operator_id, []).append((
            datetime.combine(absence.from_date, time.min, now.tzinfo),
            datetime.combine(absence.to_date + timedelta(days=1), time.min, now.tzinfo),
        ))
    # Станки — препятствие для окна наравне с людьми (ревью #1470): те же резервации, что проверяются при записи.
    resources = getattr(uow, "resources", None)
    machines = resources.machine_keys() if resources is not None else MachineOccupancy.empty()
    return DispatchCalendar(
        uow.calendar.holidays(), _shift(uow.calendar),
        {key: tuple(value) for key, value in absences.items()},
        machines,
    )


def _progress(uow, task_ids) -> Progress:
    """Сданное по операциям — чтобы начатую и выполненную работу не двигать."""
    outputs = getattr(uow, "outputs", None)
    ids = tuple(task_ids)
    if outputs is None or not ids:
        return Progress.empty()
    by_operation: dict[UUID, Decimal] = {}
    by_operator: dict[tuple[UUID, UUID], Decimal] = {}
    for output in outputs.active_for_tasks(ids):
        amount = output.good_quantity + output.defect_quantity
        by_operation[output.operation_id] = by_operation.get(output.operation_id, Decimal(0)) + amount
        key = (output.operation_id, output.operator_id)
        by_operator[key] = by_operator.get(key, Decimal(0)) + amount
    return Progress(by_operation, by_operator)


# Работа, которая по плану кончилась больше месяца назад, план по факту уже не двигает — не читаем её.
PLAN_HORIZON = timedelta(days=30)


def _live_tasks(uow: UnitOfWork, now: datetime) -> dict[UUID, ProductionTask]:
    return {item.id: localize(item, now) for item in uow.production.planned(shop_ago(now, PLAN_HORIZON))}


def lock_reflow_projects(uow, task_ids: Sequence[UUID], now: datetime, *, projects: Sequence[str] = ()) -> None:
    """Lock the whole potential reflow scope before the caller locks a task or writes work."""
    uow.production.lock_projects(task_ids, projects=projects, planned_since=shop_ago(now, PLAN_HORIZON))


def _moment(value: datetime) -> str:
    return f"{value:%d.%m %H:%M}"


def _save_moves(
    uow: UnitOfWork,
    tasks: dict[UUID, ProductionTask],
    touched: set[UUID],
    moves: dict[NodeKey, Move],
    actor: Actor,
    now: datetime,
    reason: str,
) -> list[str]:
    """Сохраняет сдвинутую работу (версия задания +1 один раз) и возвращает строки для мастера."""
    by_task: dict[UUID, list[Move]] = {}
    for move in moves.values():
        by_task.setdefault(move.task.id, []).append(move)
    affected = touched | by_task.keys()
    uow.production.lock_projects(tuple(affected), projects=tuple(tasks[task_id].project for task_id in affected))
    names = {item.id: item.name for item in uow.operators.list()}
    lines: list[str] = []
    for task_id, items in by_task.items():
        updated = apply_moves(tasks[task_id], items)
        if task_id not in touched:
            updated = replace(updated, version=updated.version + 1)
        tasks[task_id] = updated
        touched.add(task_id)
        _audit(updated, "production.replanned", actor, now, {
            "reason": reason,
            "moves": [{
                "operation_id": str(item.operation.id),
                "operator_ids": [str(value) for value in item.operator_ids],
                "planned_start": item.start.isoformat(), "planned_finish": item.finish.isoformat(),
            } for item in items],
        }, uow)
        for item in sorted(items, key=lambda move: move.start):
            people = ", ".join(names.get(value, "?") for value in item.operator_ids)
            lines.append(
                f"Сдвинуто: {updated.number} · этап {item.operation.position} «{stage_name(item.operation.stage)}» "
                f"({people}) — {_moment(item.start)}–{_moment(item.finish)}"
                + (f" — внахлёст с идущей работой: {item.overlap}" if item.overlap else "")
            )
    for task_id in touched:
        uow.production.add(tasks[task_id])
    return lines


def assign_share(command: AssignShareCommand, uow: UnitOfWork) -> tuple[ProductionTask, PlanResult, tuple[str, ...]]:
    """Экран мастера: доля операции монтажнику — штуки и момент, с которого ставить.

    Доля встаёт в первое свободное время монтажника с этого момента (dispatch.place): не влезает в остаток дня —
    хвост уходит на следующие рабочие дни, его работа после неё сдвигается. Штуки сверх свободных забираются у
    других долей этой операции (dispatch.split_shares), их окна укорачиваются."""
    with uow:
        # Факт монтажника по этому заданию (application.record_fact) и мастер пишут по очереди.
        lock_reflow_projects(uow, (command.task_id,), command.now)
        uow.production.lock(command.task_id)
        loaded = _task(command.task_id, command.expected_version, uow)
        if getattr(uow, "cutting", None) is not None:
            uow.cutting.assert_standalone(command.operation_id)
        if loaded.status is ProductionStatus.DONE:
            raise ProductionValidationError(f"Задание {loaded.number} выполнено — назначать нельзя")
        now = command.now
        tasks = _live_tasks(uow, now)
        task = tasks.get(loaded.id) or localize(loaded, now)
        tasks[task.id] = task
        operation = task.operation(command.operation_id)
        if command.remove:
            return _remove_share(uow, tasks, task, operation, operation.share_of(command.operator_id), command)
        updated, plan, lines = place_share(
            uow, tasks, task, operation, command.operator_id, command.quantity, command.requested_start,
            command.actor, now, command.machine_bindings,
        )
        resources = getattr(uow, "resources", None)
        if resources is not None:
            resources.ensure_assignment(updated, operation.id, (command.operator_id,), command.machine_bindings,
                                        allow_missing=command.allow_missing_machine)
            if command.allow_missing_machine and (taken := resources.take_warnings()):
                plan = replace(plan, warnings=(*plan.warnings, *taken))
        elif command.machine_bindings is not None:
            raise ProductionValidationError("Назначение оборудования ещё не подключено")
        _commit_naming(uow, [tasks[key] for key in tasks if key == updated.id or any(
            line.startswith(f"Сдвинуто: {tasks[key].number} ") for line in lines)], now)
        return updated, plan, lines


def place_share(
    uow: UnitOfWork,
    tasks: dict[UUID, ProductionTask],
    task: ProductionTask,
    operation: ProductionOperation,
    operator_id: UUID,
    quantity: int | None,
    requested_start: datetime | None,
    actor: Actor,
    now: datetime,
    machine_bindings: tuple[MachineBinding, ...] | None = None,
) -> tuple[ProductionTask, PlanResult, tuple[str, ...]]:
    """Ядро «доли монтажнику» внутри открытой единицы работы, без коммита: окно доли (dispatch.place), сдвиг работы
    после неё (dispatch.reflow), запись заданий и аудит. tasks — живые задания в поясе «сейчас» (с этим заданием);
    сохранённые задания в нём обновляются, так что несколько вызовов подряд видят друг друга (доска мастера)."""
    current = operation.share_of(operator_id)
    names = _checked_names(uow, operation, (operator_id,), actor)
    if current is not None and (current.started_at is not None or current.finished_at is not None):
        raise ProductionValidationError(f"{names[operator_id]} уже взял(а) эту операцию — её время идёт по факту")
    # Штуки по умолчанию: своя доля (у бригады — поровну), иначе нераспределённое, иначе поровну с назначенными.
    if quantity is None and current is not None:
        quantity =current.quantity or ceil(task.quantity / len(operation.shares))
    elif quantity is None:
        quantity = remainder(operation, task.quantity) or ceil(task.quantity / (len(operation.shares) + 1))
    split = split_shares(operation, task.quantity, operator_id, quantity)
    skills = _skills(uow)
    calendar = _dispatch_calendar(uow, now)
    progress = _progress(uow, tasks.keys())
    sources: dict[NodeKey, tuple[datetime, datetime] | None] = {}
    crew_window = (
        (operation.planned_start, operation.planned_finish)
        if operation.shares and not operation.split and operation.planned_start is not None else None
    )
    # Сначала доли остальных (штуки могли уменьшиться — окно короче от прежнего начала), потом окно новой доли.
    others: dict[UUID, OperationShare] = {}
    floor = plan_floor(now, calendar)
    for share in split.others:
        if share.operator_id in split.resized and share.planned_start is not None:
            seconds = share_seconds(task, operation, share.quantity, (share.operator_id,), skills)
            sources[(operation.id, share.operator_id)] = crew_window or (share.planned_start, share.planned_finish)
            if share.started_at is None:
                # Пересчитанная не взятая доля: стоявшая в прошлом — с «сейчас» (обход 17.12, PB-PAST), иначе со своего
                # начала; длиннее прежней — не на закреплённую работу человека и не на его прежние этапы (free_slot).
                earliest = share.planned_start
                if earliest < floor:
                    ready = inputs_ready(
                        tasks=tasks.values(), task=task, operation=operation, operator_ids=(share.operator_id,),
                        quantity=share.quantity, now=now, calendar=calendar, skills=skills, progress=progress,
                    )
                    earliest = max(floor, ready) if ready is not None else floor
                # Уже пересчитанные доли этой операции видны следующей (общий станок — одна доля за другой).
                staged = task.with_operations((operation.with_shares(tuple(others.values()), operation.assigned_by),))
                begin, end = free_slot(
                    tasks=[staged if item.id == task.id else item for item in tasks.values()], operation=operation,
                    operator_ids=(share.operator_id,), seconds=seconds, earliest=earliest, now=now,
                    calendar=calendar, skills=skills, progress=progress, task=staged,
                )
                share = replace(share, planned_start=begin, planned_finish=end)
            elif share.planned_finish >= floor:
                share = replace(share, planned_finish=add_work_seconds(share.planned_start, seconds, calendar.holidays, calendar.shift))
            # Взятая доля с истёкшим окном идёт от «сейчас» (overrun_window) — её прошлое окно не переписывается.
        others[share.operator_id] = share
    interim = replace(task, operations=tuple(
        item.with_shares(tuple(others.values()), item.assigned_by) if item.id == operation.id else item
        for item in task.operations
    ))
    requested = local(shop_time(requested_start), now) if requested_start is not None else now
    start, finish = place(
        tasks=[interim if item.id == task.id else item for item in tasks.values()],
        task=interim, operation=interim.operation(operation.id), operator_id=operator_id,
        quantity=quantity, requested_start=requested, calendar=calendar, skills=skills, progress=progress, now=now,
        # Станок, выбранный в этой же команде, — уже препятствие для окна (как в назначении этапа).
        machines=frozenset(item.machine_id for item in machine_bindings) if machine_bindings else None,
    )
    target = OperationShare(operator_id, quantity, start, finish)
    ordered = [
        target if share.operator_id == operator_id else others[share.operator_id]
        for share in operation.shares
        if share.operator_id == operator_id or share.operator_id in others
    ]
    if current is None:
        ordered.append(target)
    updated = task.with_operations((operation.with_shares(tuple(ordered), actor.name),))
    tasks[task.id] = updated
    moved_before = current is not None and current.quantity is not None and current.planned_start is not None
    sources[(operation.id, operator_id)] = (current.planned_start, current.planned_finish) if moved_before else None
    moves = reflow(
        tasks=tasks.values(), sources=sources, pull=False, now=now,
        calendar=calendar, skills=skills, progress=progress,
    )
    touched = {task.id}
    lines = _save_moves(uow, tasks, touched, moves, actor, now, "share_assigned")
    warnings: list[str] = []
    check = skill_of(skills, operation.skill_codes, operator_id)
    if not check.allowed:
        warnings.append(f"{names[operator_id]}: нет допуска к операции {', '.join(operation.skill_codes)}")
    if split.dropped:
        everyone = {item.id: item.name for item in uow.operators.list()}
        gone = ", ".join(everyone.get(value, "?") for value in split.dropped)
        warnings.append(f"Снят(а) с операции: {gone} — все штуки у {names[operator_id]}")
    if start < plan_floor(now, calendar):
        # Явный старт в прошлом: ставится, как просили (гибкие этапы на время испытаний), но мастер это видит.
        warnings.append(f"Старт {_moment(start)} — в прошлом (сейчас {_moment(now)})")
    previous = waited_input(updated, operation.id)
    if previous is not None:
        if start < local(previous.planned_finish, now):
            warnings.append(
                f"Этап {previous.position} идёт до {_moment(local(previous.planned_finish, now))} — "
                f"этот этап начнётся внахлёст"
            )
    _audit(updated, "production.share_assigned", actor, now, {
        "operation_id": str(operation.id), "operator_id": str(operator_id), "quantity": quantity,
        "planned_start": start.isoformat(), "planned_finish": finish.isoformat(),
        "resized": [str(value) for value in split.resized], "dropped": [str(value) for value in split.dropped],
    }, uow)
    return tasks[task.id], PlanResult(start, finish, tuple(warnings)), tuple(lines)


def _remove_share(
    uow: UnitOfWork,
    tasks: dict[UUID, ProductionTask],
    task: ProductionTask,
    operation: ProductionOperation,
    current: OperationShare | None,
    command: AssignShareCommand,
    *,
    commit: bool = True,
    cancel: bool = True,
) -> tuple[ProductionTask, PlanResult, tuple[str, ...]]:
    """Снять монтажника с операции. Нельзя, пока у него открыта работа по ней (иначе не сдать выработку) и когда свою часть
    он уже сделал. Из бригады — окно оставшихся пересчитывается на меньший состав, их работа после сдвигается."""
    now = command.now
    if current is None:
        raise ProductionValidationError("Монтажник не назначен на эту операцию")
    name = next((item.name for item in uow.operators.list() if item.id == command.operator_id), "Монтажник")
    work = getattr(uow, "work", None)
    session = work.current(command.operator_id) if work is not None else None
    if session is not None and session.task_id == task.id and session.operation_id == operation.id:
        raise ProductionValidationError(f"{name} сейчас работает над этой операцией — снять можно после сдачи или «Отменить начало»")
    if current.finished_at is not None:
        raise ProductionValidationError(f"{name} уже закончил(а) свою часть — снимать нечего")
    # След работы — до записи: снятая доля могла быть «взята» (started_at уходит вместе с ней).
    unstarted = cancel and not _has_work(task, uow)
    remaining = tuple(share for share in operation.shares if share.operator_id != command.operator_id)
    crew = [share for share in remaining if share.quantity is None and share.planned_start is not None and share.planned_finish is not None]
    # Календарь (со станками), компетенции и сданное читаются один раз — для окна бригады и для сдвига после него.
    skills = _skills(uow)
    calendar = _dispatch_calendar(uow, now)
    progress = _progress(uow, tasks.keys())
    tried: list[tuple[ProductionTask, ProductionOperation, datetime, datetime]] = []

    def plan(keep: bool) -> list[str]:
        """Снять долю; keep — окно оставшихся прежнее и ничего не двигать (запасной путь, если новое не встало)."""
        rest = remaining
        sources: dict[NodeKey, tuple[datetime, datetime] | None] = {}
        if current.quantity is None and crew and not keep:
            people = tuple(share.operator_id for share in crew)
            before = (min(share.planned_start for share in crew), max(share.planned_finish for share in crew))
            begin, finish = _crew_window(tasks, task, operation, people, before, now, calendar, skills, progress)
            tried.append((task, operation, begin, finish))
            rest = tuple(replace(share, planned_start=begin, planned_finish=finish) if share.quantity is None else share for share in rest)
            sources[(operation.id, None)] = before
        tasks[task.id] = task.with_operations((operation.with_shares(rest, command.actor.name),))
        moves = reflow(
            tasks=tasks.values(), sources=sources, pull=False, now=now,
            calendar=calendar, skills=skills, progress=progress,
        ) if sources else {}
        tried.extend((move.task, move.operation, move.start, move.finish) for move in moves.values())
        return _save_moves(uow, tasks, {task.id}, moves, command.actor, now, "share_removed")

    # Снятие человека планом не отказывается (ревью #1470): новое окно оставшихся и сдвиг проверяются с резервациями
    # станков и людей в точке сохранения; не встало — окно остальных остаётся прежним, мастеру называется помеха.
    session = getattr(uow, "session", None)
    resources = getattr(uow, "resources", None)
    if session is not None and resources is not None:
        snapshot = dict(tasks)
        session.flush()
        checkpoint = resources.checkpoint()
        try:
            with session.begin_nested():
                lines = plan(False)
                resources.sync_reflow()
        except ResourceConflict as error:
            resources.restore(checkpoint)
            tasks.clear()
            tasks.update(snapshot)
            detail = str(error) if "станок" in str(error) or " — " in str(error) else (_conflict_text(calendar, snapshot, tried, now) or str(error))
            lines = plan(True)
            lines.insert(0, f"Окно оставшихся на этапе {operation.position} оставлено прежним: {detail} — переставьте вручную")
    else:
        lines = plan(False)
    _audit(tasks[task.id], "production.share_removed", command.actor, now, {
        "operation_id": str(operation.id), "operator_id": str(command.operator_id),
    }, uow)
    result = tasks[task.id]
    if unstarted:
        result, cancelled = cancel_if_unassigned(result, command.actor, now, uow)
        if cancelled:
            lines.insert(0, f"Задание {result.number} отменено: снят последний исполнитель, работы по нему не было — "
                            f"{result.project} {result.item} снова к запуску на {result.quantity} шт")
    if commit:
        uow.commit()
    return result, PlanResult(None, None, ()), tuple(lines)


def _conflict_text(
    calendar: DispatchCalendar,
    tasks: Mapping[UUID, ProductionTask],
    windows: Sequence[tuple[ProductionTask, ProductionOperation, datetime, datetime]],
    reference: datetime,
) -> str:
    """Чем занято место для окон windows: станок, задание и этап (или «другая работа»), время. Пусто — не найдено."""
    owners = {
        operation.id: (task.number, operation.position) for task in tasks.values() for operation in task.operations
    }
    mine = {operation.id for _, operation, _, _ in windows}
    found: list[str] = []
    for _, operation, start, finish in windows:
        machines = calendar.machines_of(operation.id)
        for key, since, until, owner in calendar.machines.reservations:
            if key not in machines or owner in mine:
                continue
            since, until = dispatch_wall(since, reference), dispatch_wall(until, reference)
            if since < finish and start < until:
                number, position = owners.get(owner, ("другая работа", None))
                what = f"{number} · этап {position}" if position is not None else number
                found.append(f"станок {calendar.machines.label(key)} занят: {what}, {_moment(since)}–{_moment(until)}")
    return "; ".join(dict.fromkeys(found))


def _commit_naming(uow, touched: Sequence[ProductionTask], now: datetime) -> None:
    """Записать; отказ резерваций (станок занят) называет станок, задание и время (ревью #1470)."""
    resources = getattr(uow, "resources", None)
    if resources is None:
        uow.commit()
        return
    calendar = _dispatch_calendar(uow, now)
    every = {item.id: localize(item, now) for item in uow.production.list(limit=10_000)}
    every.update({item.id: localize(item, now) for item in touched})
    windows = [
        (task, operation, share.planned_start, share.planned_finish)
        for task in (every[item.id] for item in touched) for operation in task.operations for share in operation.shares
        if share.planned_start is not None and share.planned_finish is not None
    ]
    shares = [
        (task, operation, share.operator_id, share.planned_start, share.planned_finish)
        for task in (every[item.id] for item in touched) for operation in task.operations for share in operation.shares
        if share.planned_start is not None and share.planned_finish is not None
    ]
    try:
        uow.commit()
    except ResourceConflict as error:
        if " — " in str(error):  # запись уже назвала станок, задание и этап
            raise
        detail = _conflict_text(calendar, every, windows, now)
        if not detail:
            # Окна самой команды на одном станке внахлёст (разные назначения).
            found = []
            for index, (task, operation, person, start, finish) in enumerate(shares):
                mine = calendar.machines_of(operation.id, (person,))
                for other_task, other, someone, since, until in shares[index + 1:]:
                    common = mine & calendar.machines_of(other.id, (someone,))
                    if common and since < finish and start < until and (other.id, someone) != (operation.id, person):
                        found.append(
                            f"станок {calendar.machines.label(min(common))}: {task.number} · этап {operation.position} "
                            f"и {other_task.number} · этап {other.position}, {_moment(max(start, since))}–{_moment(min(finish, until))}"
                        )
            detail = "; ".join(dict.fromkeys(found))
        raise ResourceConflict(f"{error}: {detail}" if detail else str(error)) from error


def _crew_window(
    tasks: Mapping[UUID, ProductionTask],
    task: ProductionTask,
    operation: ProductionOperation,
    people: tuple[UUID, ...],
    before: tuple[datetime, datetime],
    now: datetime,
    calendar: DispatchCalendar,
    skills: dict[str, dict[UUID, OperatorSkill]],
    progress: Progress,
) -> tuple[datetime, datetime]:
    """Окно бригады, оставшейся после снятия (обход 17.12, PROD-02): на меньший состав и только на несданное
    (нужное по заданию минус сданное; сдано что-то — подготовка позади).

    Бригада, у которой кто-то взял работу («взял»), держит фактическое начало, а конец — от «сейчас» на остаток.
    Иначе окно, стоявшее в прошлом, встаёт в первое свободное время людей не раньше «сейчас» по смене и готовности
    входов (dispatch.plan_floor, inputs_ready, free_slot): снятие 17.12 больше не перестраивает её от 14.12. Окно,
    которое ещё не началось, держит своё начало, как раньше."""
    begin = before[0]
    floor = plan_floor(now, calendar)
    done = progress.by_operation.get(operation.id, Decimal(0))
    if task.stage_done(operation.id, done):
        return before
    products: int | None = None
    if done > 0:
        units = max(Decimal(0), task.required_units(operation.id) - done)
        seconds = remaining_seconds(operation, units, people, skills)
        products = max(1, ceil(units / task.unit_factors.get(operation.id, Decimal(1))))
    else:
        seconds = share_seconds(task, operation, None, people, skills)
    if any(share.started_at is not None for share in operation.shares if share.operator_id in people) and before[1] >= floor:
        return begin, add_work_seconds(max(begin, floor), seconds, calendar.holidays, calendar.shift)
    if begin < floor:
        # Готовность входов — на то же, что окно: остаток штук и его норма.
        ready = inputs_ready(
            tasks=tasks.values(), task=task, operation=operation, operator_ids=people, quantity=products, now=now,
            calendar=calendar, skills=skills, progress=progress, seconds=seconds,
        )
        return free_slot(
            tasks=tasks.values(), operation=operation, operator_ids=people, seconds=seconds,
            earliest=max(floor, ready) if ready is not None else floor, now=now,
            calendar=calendar, skills=skills, progress=progress, task=task,
        )
    # Окно на своём месте, но длиннее на меньший состав: не залезает на закреплённую работу людей (free_slot).
    return free_slot(
        tasks=tasks.values(), operation=operation, operator_ids=people, seconds=seconds, earliest=begin, now=now,
        calendar=calendar, skills=skills, progress=progress, task=task,
    )


def _has_work(task: ProductionTask, uow) -> bool:
    """След работы по заданию: «взял/закончил» в доле, короб, смена, выработка (и «Записать готовыми»), брак, «Сдано»
    площадки, строки журнала времени, выданные номера меток (ЭТК с надписями «№ изделия» открыта с диапазоном задания —
    надписи могли напечатать); отданное площадке — тоже в работе (раскладывает площадка). Одно правило и для отмены
    при снятии последнего исполнителя, и для освобождения номеров меток при отмене (`release_marks_if_unworked`)."""
    if task.handed_to or any(
        share.started_at is not None or share.finished_at is not None
        for operation in task.operations for share in operation.shares
    ):
        return True
    if task.id in uow.production.worked([task.id]) or task.id in uow.production.marks_issued([task.id]):
        return True
    work_log = getattr(uow, "work_log", None)
    operation_ids = tuple(operation.id for operation in task.operations)
    return bool(work_log is not None and work_log.entries(operation_ids=operation_ids, limit=1))


def cancel_if_unassigned(task: ProductionTask, actor: Actor, now: datetime, uow) -> tuple[ProductionTask, bool]:
    """Снят последний исполнитель (владелец 22.10: «если поставили и убрали, то оно уже не запущено»): задание «Запущено»,
    где ни на одной операции никого нет, отменяется в транзакции вызывающего — его тираж снова к запуску по КБ
    (launchable.launch_remainders). Что работы по заданию не было, вызывающий проверил до снятия доли (_has_work)."""
    if task.status is not ProductionStatus.RUNNING or task.handed_to or any(operation.shares for operation in task.operations):
        return task, False
    return cancel_task_in(task, actor, now, uow, {"reason": UNSTARTED_CANCEL_REASON}), True


def record_fact(
    uow,
    *,
    task_id: UUID,
    operation_id: UUID,
    operator_id: UUID,
    actor: Actor,
    now: datetime,
    started: bool = False,
    mine: Decimal = Decimal(0),
    total: Decimal = Decimal(0),
) -> list[str]:
    """Факт монтажника двигает план (владелец, 30.09: «если он раньше/позже сделал, план корректировался»).

    started — «взял»: окно доли начинается сейчас. Иначе сдача выработки (mine — сдано этим монтажником по операции,
    total — всеми): сдал свои штуки — «закончил», окно кончается сейчас; не всё — конец по оставшимся штукам.
    Работа после доли сдвигается или подтягивается (dispatch.reflow). Вызывается внутри транзакции исполнения:
    план правится в точке сохранения — если не вышло, выработка всё равно сохраняется, план остаётся прежним.
    Возвращает строки «Сдвинуто: …» — чья работа переехала (пусто — ничего не двигалось)."""
    lock_reflow_projects(uow, (task_id,), now)
    if (started or mine > 0 or total > 0) and getattr(uow, "cutting", None) is not None:
        uow.cutting.freeze(operation_id, now)
    stored = uow.production.get(task_id)
    if stored is None or stored.status is not ProductionStatus.RUNNING or stored.handed_to:
        return []
    mine_share = stored.operation(operation_id).share_of(operator_id)
    if mine_share is None or mine_share.planned_start is None or mine_share.planned_finish is None:
        return []
    session = getattr(uow, "session", None)
    if session is None:
        return _record_fact(uow, task_id, operation_id, operator_id, actor, now, started, mine, total)
    session.flush()
    uow.production.lock(task_id)
    resources = getattr(uow, "resources", None)
    checkpoint = resources.checkpoint() if resources is not None else None
    try:
        with session.begin_nested():
            lines = _record_fact(uow, task_id, operation_id, operator_id, actor, now, started, mine, total)
            if resources is not None:
                resources.sync_reflow()
        return lines
    except Exception:
        if resources is not None:
            resources.restore(checkpoint)
        logger.exception("План по факту не сдвинут: задание %s, операция %s", task_id, operation_id)
        return []


def release_fact(uow, *, task_id: UUID, operation_id: UUID, operator_id: UUID, now: datetime) -> None:
    """«Отменить начало» без сданных штук — «взял» снимается: долю снова можно переставить или снять."""
    session = getattr(uow, "session", None)
    if session is not None:
        session.flush()
        uow.production.lock(task_id)
    task = uow.production.get(task_id)
    if task is None or task.status is ProductionStatus.CANCELLED:
        # Closing actual work remains possible after plan cancellation; its frozen plan is not reopened.
        return
    operation = task.operation(operation_id)
    share = operation.share_of(operator_id)
    if share is None or share.started_at is None or share.finished_at is not None:
        return
    if _progress(uow, (task_id,)).by_operator.get((operation_id, operator_id), Decimal(0)) > 0:
        return
    uow.production.add(task.with_operations((operation.with_shares(tuple(
        replace(item, started_at=None) if item.operator_id == operator_id else item for item in operation.shares
    ), operation.assigned_by),)))


def _record_fact(
    uow,
    task_id: UUID,
    operation_id: UUID,
    operator_id: UUID,
    actor: Actor,
    now: datetime,
    started: bool,
    mine: Decimal,
    total: Decimal,
) -> list[str]:
    tasks = _live_tasks(uow, now)
    task = tasks.get(task_id) or localize(uow.production.get(task_id), now)
    tasks[task.id] = task
    operation = task.operation(operation_id)
    share = operation.share_of(operator_id)
    if share is None or share.planned_start is None or share.planned_finish is None:
        return []
    skills = _skills(uow)
    calendar = _dispatch_calendar(uow, now)
    progress = _progress(uow, tasks.keys())  # сданное читается один раз: для окна остатка и для сдвига
    crew = share.quantity is None
    # mine и total — в изделиях задания (execution переводит штуки полуфабриката «N на изделие» в изделия).
    whole = not started and total >= task.quantity
    # Какие узлы плана меняются: бригада — целиком; вся операция сдана — все доли; иначе — доля монтажника.
    # «Взял» в бригаде ставит от «сейчас» только долю взявшего: окно бригады — от первой доли до последней.
    groups: list[tuple[NodeKey, list[OperationShare]]] = []
    if crew:
        groups.append(((operation.id, None), [item for item in operation.shares if item.quantity is None]))
    elif whole:
        groups.extend(((operation.id, item.operator_id), [item]) for item in operation.shares if item.finished_at is None)
    else:
        groups.append(((operation.id, operator_id), [share]))
    changed: dict[UUID, OperationShare] = {}
    sources: dict[NodeKey, tuple[datetime, datetime] | None] = {}
    for key, members in groups:
        members = [item for item in members if item.planned_start is not None and item.planned_finish is not None]
        if not members:
            continue
        before = (min(item.planned_start for item in members), max(item.planned_finish for item in members))
        people = tuple(item.operator_id for item in members)
        finished = False
        moving = members
        if started:
            if share.started_at is not None:
                return []
            begin = next_working_moment(now, calendar.holidays, calendar.shift)
            seconds = share_seconds(task, operation, share.quantity, people, skills)
            window = (begin, add_work_seconds(begin, seconds, calendar.holidays, calendar.shift))
            moving = [item for item in members if item.operator_id == operator_id]
        else:
            target = task.quantity if crew else (members[0].quantity or task.quantity)
            done = total if crew else (mine if members[0].operator_id == operator_id else Decimal(0))
            finished = whole or done >= target
            if finished:
                window = (min(before[0], now), now)
            else:
                rest = remaining_seconds(operation, task.operation_units(operation.id, Decimal(target) - done), people, skills)
                # Остаток — с ближайшего рабочего момента, но не раньше своего окна: «Уже сделано» после смены по доле
                # на завтра ставило её с «сейчас» (18:07, вне смены) поверх его другой работы (walk 08.12, F07/PROD-22).
                # Взятая доля («взял» на терминале) держит фактическое начало и кончается по остатку. Не взятая — штуки
                # записали мимо терминала («Уже сделано», обход 17.12, PROD-17): окно остатка начинается с «сейчас», а не
                # тянется полосой от старого начала через несколько дней (14.12 09:00 → 17.12 16:06).
                begin = max(before[0], plan_floor(now, calendar))
                # Взятая работа, чей план ещё идёт, держит начало; истёкшая — как затянувшаяся (overrun_window):
                # остаток от «сейчас», не полосой через прошедшие дни поверх другой работы.
                if any(item.started_at is not None for item in members) and before[1] >= plan_floor(now, calendar):
                    window = (min(before[0], begin), add_work_seconds(begin, rest, calendar.holidays, calendar.shift))
                elif before[0] < begin:
                    # Не раньше готовности входов на остаток: полуфабрикат для него могут ещё делать.
                    ready = inputs_ready(
                        tasks=tasks.values(), task=task, operation=operation, operator_ids=people,
                        quantity=max(1, ceil(Decimal(target) - done)), now=now, calendar=calendar, skills=skills,
                        progress=progress, seconds=rest,
                    )
                    window = free_slot(
                        tasks=tasks.values(), operation=operation, operator_ids=people, seconds=rest,
                        earliest=max(begin, ready) if ready is not None else begin, now=now,
                        calendar=calendar, skills=skills, progress=progress, task=task,
                    )
                else:
                    # Окно на месте, короче по остатку: не кончается раньше своего входа (по первому изделию и концу).
                    bound = input_floor(
                        tasks=tasks.values(), task=task, operation=operation, operator_ids=people,
                        quantity=max(1, ceil(Decimal(target) - done)), seconds=rest, now=now, calendar=calendar,
                        skills=skills, progress=progress,
                    )
                    window = free_slot(
                        tasks=tasks.values(), operation=operation, operator_ids=people, seconds=rest,
                        earliest=max(begin, bound) if bound is not None else begin, now=now,
                        calendar=calendar, skills=skills, progress=progress, task=task,
                    )
        for item in moving:
            changed[item.operator_id] = replace(
                item, planned_start=window[0], planned_finish=window[1],
                started_at=now if started and item.operator_id == operator_id else item.started_at,
                finished_at=now if finished else item.finished_at,
            )
        after = [changed.get(item.operator_id, item) for item in members]
        after_window = (min(item.planned_start for item in after), max(item.planned_finish for item in after))
        if abs((after_window[0] - before[0]).total_seconds()) >= 60 or abs((after_window[1] - before[1]).total_seconds()) >= 60:
            sources[key] = before
    if not changed:
        return []
    updated = task.with_operations((operation.with_shares(
        tuple(changed.get(item.operator_id, item) for item in operation.shares), operation.assigned_by,
    ),))
    tasks[task.id] = updated
    moves = reflow(
        tasks=tasks.values(), sources=sources, pull=True, now=now,
        calendar=calendar, skills=skills, progress=progress,
    ) if sources else {}
    return _save_moves(uow, tasks, {task.id}, moves, actor, now, "started" if started else "output")


def open_work(tasks: Sequence[ProductionTask], uow) -> dict[UUID, list[dict]]:
    """Начатые и не сданные работы (в работе или на паузе) по заданиям: кто и на каком этапе — одним запросом.
    Пока такая работа открыта, задание не отдать площадке: снятое назначение не даст её сдать (walk PB-A, 09.12)."""
    work = getattr(uow, "work", None)
    if work is None or not tasks:
        return {}
    sessions = work.open_for_tasks(tuple(task.id for task in tasks))
    names = uow.operators.names({item.operator_id for item in sessions}) if sessions else {}
    by_id = {task.id: task for task in tasks}
    result: dict[UUID, list[dict]] = {}
    for item in sessions:
        operation = next((op for op in by_id[item.task_id].operations if op.id == item.operation_id), None)
        if operation is None:
            continue
        result.setdefault(item.task_id, []).append({
            "operator_id": str(item.operator_id), "operator_name": names.get(item.operator_id, ""),
            "operation_id": str(operation.id), "position": operation.position, "stage": stage_name(operation.stage),
        })
    return result


def open_work_text(items: Sequence[dict]) -> str:
    return "; ".join(f"{item['operator_name'] or 'монтажник'} — этап {item['position']}" for item in items)


def _erased_plan(task: ProductionTask, uow) -> list[dict]:
    """Что «Отдать площадке» снимает: кто на каком этапе, его штуки и окно плана — в журнал (восстановить руками)."""
    shares = [(operation, share) for operation in task.operations for share in operation.shares]
    names = uow.operators.names({share.operator_id for _, share in shares}) if shares else {}

    def moment(value: datetime | None) -> str | None:
        return value.isoformat() if value is not None else None

    return [{
        "position": operation.position, "stage": stage_name(operation.stage),
        "operator_id": str(share.operator_id), "operator_name": names.get(share.operator_id, ""),
        "quantity": share.quantity, "planned_start": moment(share.planned_start),
        "planned_finish": moment(share.planned_finish), "started_at": moment(share.started_at),
        "finished_at": moment(share.finished_at),
    } for operation, share in shares]


def hand_over_production(command: HandOverProductionCommand, uow: UnitOfWork) -> ProductionTask:
    """Отдать площадке / вернуть на распределение. Сначала замок проекта и строки задания (тот же, что берёт «Начать»
    монтажника, lock_reflow_projects → FOR UPDATE), и только потом чтение, версия и начатая работа: иначе «Начать»
    между проверкой и записью оставит работу без назначения (её не сдать), а второй мастер потеряет свою правку."""
    with uow:
        uow.production.lock(command.task_id)
        task = _task(command.task_id, command.expected_version, uow)
        site = str(command.site or "").strip()
        if site:
            started = open_work((task,), uow).get(task.id)
            if started:
                raise ResourceConflict(f"Сначала завершите или отмените начатую работу: {open_work_text(started)}")
        deliveries = getattr(uow, "deliveries", None)
        delivered = delivered_total(deliveries.for_task(task.id)) if deliveries is not None else 0
        erased = _erased_plan(task, uow) if site else []
        updated = task.hand_over(command.site, delivered)
        uow.production.add(updated)
        _audit(updated, "production.handed_over", command.actor, command.now,
               {"site": updated.handed_to, "erased": erased}, uow)
        uow.commit()
        return updated


def set_production_cancelled(command: SetProductionCancelledCommand, uow: UnitOfWork) -> ProductionTask:
    """«Отменить» / «Вернуть в работу». Сначала замок проекта и строки задания (тот же, что берёт «Начать» монтажника),
    и только потом чтение, версия и начатая работа (ревью #1284): иначе «Начать», успевшее между чтением и записью,
    оставалось открытой работой отменённого задания. Отменить задание с работой «В работе» / «Пауза» нельзя — сначала
    её сдают или отменяют, как перед «Отдать в ЖУК»."""
    with uow:
        uow.production.lock(command.task_id)
        task = _task(command.task_id, command.expected_version, uow)
        if command.cancelled:
            refuse_open_work(task, uow)
        if not command.cancelled and command.kb_runs is not None:
            _check_run_on_restore(task, command.kb_runs, uow)
        updated = task.set_cancelled(command.cancelled)
        uow.production.add(updated)
        if command.cancelled:
            _audit(updated, "production.cancelled", command.actor, command.now, {}, uow)
            release_marks_if_unworked(updated, command.actor, command.now, uow)
        else:
            # Отмену сняли: освобождённые номера меток задание займёт заново — за последним запуском позиции.
            _audit(updated, RESTORED_EVENT, command.actor, command.now, {"after": _latest_of_item(updated, uow)}, uow)
        uow.commit()
        return updated


def _check_run_on_restore(task: ProductionTask, kb_runs: Mapping[str, int], uow: UnitOfWork) -> None:
    """«Вернуть в работу» отменённое задание — снова запуск по КБ: вместе с её не отменёнными заданиями не больше тиража
    КБ (остаток могли уже запустить другим заданием)."""
    if task.status is not ProductionStatus.CANCELLED:
        return
    key = kit_stage_key(task.project, task.item)
    run = kb_runs.get(key)
    if run is None:
        return
    tasks = _tasks_of_kb(task.project, key, uow)
    launched = launched_quantity(tasks, launch_facts(uow, tasks)).get(key, 0)
    # Со своим списанным: вернувшееся задание занимает тираж без него.
    back = [replace(item, status=ProductionStatus.RUNNING) if item.id == task.id else item for item in tasks]
    if launched_quantity(back, launch_facts(uow, back)).get(key, 0) > run:
        raise ProductionValidationError(
            f"Задание {task.number} не вернуть в работу: по {task.project} {task.item} уже запущено {launched} "
            f"из тиража {run} шт, а в задании {task.quantity} шт"
        )


def refuse_open_work(task: ProductionTask, uow) -> None:
    """Задание с работой «В работе» / «Пауза» не отменяется (ревью #1284): работа сдаётся или отменяется исполнителем.
    Вызывать под замком задания (`uow.production.lock`), иначе «Начать» проскочит между проверкой и записью."""
    started = open_work((task,), uow).get(task.id)
    if started:
        raise ResourceConflict(f"Сначала завершите или отмените начатую работу: {open_work_text(started)}")


def cancel_task_in(task: ProductionTask, actor: Actor, now: datetime, uow, details: dict | None = None) -> ProductionTask:
    """«Отменено» inside the caller's transaction (the caller commits) — the same transition and audit event as
    `set_production_cancelled`, with the caller's ``details`` (why it was cancelled). The caller holds the task lock;
    started work refuses the cancel here as there (`refuse_open_work`)."""
    refuse_open_work(task, uow)
    updated = task.set_cancelled(True)
    uow.production.add(updated)
    _audit(updated, "production.cancelled", actor, now, dict(details or {}), uow)
    release_marks_if_unworked(updated, actor, now, uow)
    return updated


def release_marks_if_unworked(task: ProductionTask, actor: Actor, now: datetime, uow) -> bool:
    """Отменено без работы (`_has_work`) — номера меток задания свободны (владелец 22.10 «освобождать»): перезапуск
    получит те же номера (mark_serial_range). Отменённое после работы держит номера — надписи могли напечатать."""
    if _has_work(task, uow):
        return False
    _audit(task, MARKS_RELEASED_EVENT, actor, now, {"after": _latest_of_item(task, uow)}, uow)
    return True


def _latest_of_item(task: ProductionTask, uow) -> str:
    """Номер последнего запуска позиции задания к этому моменту: место события номеров в череде запусков (MarkEvent)."""
    return latest_of_item(task, uow.production.for_project(task.project))


def issue_mark_serials(
    task: ProductionTask, numbered: bool, actor: Actor, now: datetime, uow: UnitOfWork, designation: str | None = None,
) -> tuple[tuple[int, int] | None, bool]:
    """Номера изделий задания для экрана ЭТК (mark_serial_range; None — задание отменено без работы, номера
    освобождены). ``numbered`` — в ЭТК есть надписи «№ изделия»: тогда номера выданы — их могут напечатать
    («Печать надписей», «Печать / PDF») или переписать с экрана, и это след работы (`_has_work`): ни отмена при снятии
    последнего исполнителя, ни освобождение номеров при отмене такого задания уже не сработают.
    ``designation`` — изделие заводского номера (0222): счёт по (проект, изделие). Второе значение — номера
    предварительные: заводские номера задания ещё не выданы печатью."""
    with uow:
        uow.production.lock(task.id)
        task = uow.production.get(task.id)
        if task is None:
            raise ProductionValidationError("Задание не найдено")
        found = issue_mark_serials_in(task, numbered, actor, now, uow, designation)
        provisional = task.id not in uow.serials.stored_ranges([task.id])
        uow.commit()
        return found, provisional


def occupied_numbers(uow, project: str, task_ids, designation: str | None) -> dict[UUID, tuple[int, int, str]]:
    """Занятые заводские номера для `mark_serial_range`: выданные заданиям проекта (``stored_ranges``) и архивные
    номера (проект, изделие) КБ, отгруженных до номеров (0246): новый k идёт после последнего архивного."""
    stored = uow.serials.stored_ranges(task_ids)
    product = clean_designation(designation) if designation else None
    if product:
        # The block carries the caller's spelling: mark_serial_range compares designations by casefold.
        stored.update(archive_block(uow.serials.archive_last_serial(project, product), designation))
    return stored


def issue_mark_serials_in(task, numbered, actor, now, uow, designation=None, pending=None):
    """Caller holds the project/task locks; issuance shares its enqueue transaction. ``designation`` — «изделие»
    заводского номера по ЭТК задания (`serial_designation`): счёт по (проект, изделие) обходит номера других позиций;
    ``pending`` — номера заданий той же печати (задание → (первый, последний, изделие)), ещё не записанные: две позиции
    одного изделия в одной партии не получат одних номеров, а предпросмотр совпадёт с печатью."""
    tasks = uow.production.for_project(task.project)
    ids = [item.id for item in tasks]
    stored = occupied_numbers(uow, task.project, ids, designation)
    stored.update((task_id, block) for task_id, block in (pending or {}).items() if task_id not in stored)
    found = mark_serial_range(task, tasks, uow.production.mark_events(ids), stored, designation)
    if found is not None and numbered and task.id not in uow.production.marks_issued([task.id]):
        _audit(task, MARKS_ISSUED_EVENT, actor, now, {"first": found[0], "last": found[1]}, uow)
    return found


def factory_designation(task: ProductionTask, document) -> tuple[str | None, str | None]:
    """(изделие, номерной шаблон) заводского номера задания: из ЭТК (`serial_source`: шаблон FRX…{№}, обозначение
    технолога), без ЭТК — «КБ<n>» позиции. ЭТК противоречит сама себе — ValueError."""
    return serial_source(document, task) if document else (default_designation(task.item), None)


def issue_factory_numbers_at_launch(task: ProductionTask, document, actor: Actor, now: datetime, uow) -> str | None:
    """Заводские номера всех изделий задания сразу при запуске (владелец 01.12: «вообще все теперь должны иметь такой
    номер вместо ПЗ»): тот же распределитель и порядок замков, что у печати (`allocate_factory_numbers_in`); печать
    этикеток потом берёт хранимые. ``document`` — ЭТК, по которой запускают (изделие и шаблон), нет — «КБ<n>».

    Отказ распределителя (номер уже у другого задания, ЭТК противоречит сама себе, нет обозначения) запуск не
    останавливает (решено агентом: запуск важнее номера, а отказ приходит до записи номеров — полузаписи нет): задание
    запускается без номеров, причина — в журнале (`FACTORY_NUMBERS_DEFERRED_EVENT`), номера выдаются потом кнопкой
    «Выдать заводские номера» (её отказ называет ту же причину). Если хоть один номер уже записан, отказ не глотается —
    весь запуск откатывается. Возвращает причину отказа или None."""
    try:
        designation, template = factory_designation(task, document)
        if not designation:
            raise ProductionValidationError(f"У позиции «{task.item}» нет обозначения изделия для заводского номера")
        serial_range = issue_mark_serials_in(task, False, actor, now, uow, designation)
        allocate_factory_numbers_in(task, serial_range, designation, actor, now, uow, template=template)
        if not all(unit.factory_number for unit in uow.serials.list_for_task(task.id)):
            raise ProductionValidationError(
                f"Заводской номер для проекта «{task.project}» и изделия «{designation}» не составить")
    except ValueError as error:
        if any(unit.factory_number for unit in uow.serials.list_for_task(task.id)):
            raise
        _audit(task, FACTORY_NUMBERS_DEFERRED_EVENT, actor, now, {"reason": str(error)}, uow)
        return str(error)
    return None


def allocate_factory_numbers_in(task: ProductionTask, serial_range: tuple[int, int] | None, designation: str | None,
                                actor: Actor, now: datetime, uow, *, template: str | None = None) -> list:
    """Заводские номера изделий задания при печати этикетки с «№ изделия» (владелец 27.11, решение 4): изделию
    позиции p — k = first + p − 1 и FRX.<проект>.<изделие>.<k>, тот же k, что напечатан вместо {№}; изделие —
    ``designation`` из ЭТК («КБ<n>» или своё обозначение). Хранятся и не переиспользуются; перепечатка берёт выданные.
    Нет изделия — номеров нет. Номер, уже выданный другому заданию (так бывает у этикеток, напечатанных до 0222 по
    счёту позиции), печать не повторяет: отказ с номером того задания — два изделия с одним номером не появятся.
    Тираж задания больше выданных номеров (тираж после запуска не меняется; на случай правки в БД) — отказ.
    ``template`` — номерной шаблон этикетки FRX…{№}: каждая этикетка с ним должна читаться как хранимый номер своего
    изделия (тот же ключ скана), иначе печать отказывает (например, ЭТК сменила изделие после первой печати).
    Caller holds the project/task locks (as for `issue_mark_serials_in`) and commits with the print."""
    if serial_range is None or not designation:
        return []
    first, last = serial_range
    numbers = {}
    for position in range(1, last - first + 2):
        number = factory_number(task.project, designation, first + position - 1)
        if number is None:
            return []
        numbers[position] = (first + position - 1, number)
    # Lock order of every allocation: project advisory lock → task row (`lock`) → its item rows (assign).
    uow.production.lock(task.id)
    uow.serials.ensure_task(task.id, task.number, task.quantity)
    issued = uow.serials.assign_factory_numbers(task.id, clean_designation(designation), numbers)
    units = uow.serials.list_for_task(task.id)
    if any(unit.factory_number for unit in units) and not all(unit.factory_number for unit in units):
        given = sum(1 for unit in units if unit.factory_number)
        raise ProductionValidationError(
            f"Заводские номера выданы {given} изделиям из {len(units)}: тираж задания {task.number} изменился после "
            "печати — добавку запустите отдельным заданием")
    if template:
        for unit in units:
            label = expand_serial(template, unit.item_serial) if unit.item_serial else None
            if unit.factory_number and factory_number_key(label) != factory_number_key(unit.factory_number):
                raise ProductionValidationError(
                    f"Этикетка «{label}» не совпадает с заводским номером изделия «{unit.factory_number}» — "
                    "печать остановлена; проверьте изделие в ЭТК")
    if issued:
        _audit(task, FACTORY_NUMBERS_ISSUED_EVENT, actor, now,
               {"first": issued[0].factory_number, "last": issued[-1].factory_number, "count": len(issued)}, uow)
    return issued


def replace_production_calendar(command: ReplaceProductionCalendarCommand, uow: UnitOfWork) -> None:
    with uow:
        uow.calendar.lock()
        expected = command.expected
        if expected is not None and (
            uow.calendar.holidays() != expected.holidays
            or _manual_absences(uow.calendar.absences()) != tuple(sorted(expected.absences))
            or (expected.shift is not None and uow.calendar.shift() != expected.shift)
        ):
            raise CalendarChanged()
        operators = {operator.id for operator in uow.operators.list() if operator.active}
        # A screen that sends the leave-request absences back (they are listed with the master's) does not turn them
        # into the master's rows: the same person, period and kind as a leave row is that row.
        from_leave = {
            (item.operator_id, item.from_date, item.to_date, item.kind)
            for item in uow.calendar.absences() if item.leave_request_id is not None
        }
        manual = tuple(
            absence for absence in command.absences
            if absence.leave_request_id is None
            and (absence.operator_id, absence.from_date, absence.to_date, absence.kind) not in from_leave
        )
        for absence in manual:
            if absence.operator_id not in operators:
                raise ProductionValidationError("Оператора нет в справочнике сотрудников")
            if absence.to_date < absence.from_date:
                raise ProductionValidationError("Конец отсутствия раньше начала")
            if absence.kind not in ABSENCE_KINDS:
                raise ProductionValidationError("Неизвестный вид отсутствия")
        command = replace(command, absences=manual)
        uow.calendar.replace(command.holidays, command.absences, command.shift)
        uow.audit.add(AuditEvent(
            id=uuid4(), aggregate_id=command.actor.id, event_type="production.calendar_replaced",
            actor=command.actor, occurred_at=command.now,
            details={
                "holidays": len(command.holidays), "absences": len(command.absences),
                "shift_start": command.shift.start.isoformat(timespec="minutes"),
                "shift_finish": command.shift.finish.isoformat(timespec="minutes"),
                "effective_seconds": command.shift.effective_seconds,
            },
        ))
        uow.commit()



@dataclass(frozen=True)
class SyncLeaveAbsencesCommand:
    absences: tuple[Absence, ...]  # one per registered leave request, `leave_request_id` set
    actor: Actor
    now: datetime


def sync_leave_absences(command: SyncLeaveAbsencesCommand, uow: UnitOfWork) -> int:
    """Registered leave requests → the shop calendar (cabinet plan T6): the planner and «Загрузка по людям» then do not
    put the person on those days. Idempotent: the calendar's leave rows become exactly the given set; the master's own
    absences are never touched. Returns the number of rows changed (0 — already in step, nothing written)."""
    for absence in command.absences:
        if absence.leave_request_id is None:
            raise ProductionValidationError("Отсутствие по заявлению без заявления")
        if absence.to_date < absence.from_date:
            raise ProductionValidationError("Конец отсутствия раньше начала")
        if absence.kind not in ABSENCE_KINDS:
            raise ProductionValidationError("Неизвестный вид отсутствия")
    with uow:
        changed = uow.calendar.replace_leave_absences(command.absences)
        if not changed:
            return 0
        uow.audit.add(AuditEvent(
            id=uuid4(), aggregate_id=command.actor.id, event_type="production.leave_absences_synced",
            actor=command.actor, occurred_at=command.now,
            details={"absences": len(command.absences), "changed": changed},
        ))
        uow.commit()
        return changed

def replace_operator_skills(command: ReplaceOperatorSkillsCommand, uow: UnitOfWork) -> None:
    with uow:
        # The same lock as the bulk «Компетенции» save (skills_api.py): its check-then-write never interleaves with this.
        uow.skills.lock()
        operator = uow.operators.get(command.operator_id)
        if operator is None or not operator.active:
            raise ProductionValidationError("Оператора нет в справочнике сотрудников")
        if any(item.operator_id != command.operator_id for item in command.skills):
            raise ProductionValidationError("Матрица содержит компетенции другого оператора")
        codes = [item.operation_code for item in command.skills]
        if len(set(codes)) != len(codes):
            raise ProductionValidationError("Код операции указан дважды")
        uow.skills.replace_for_operator(command.operator_id, command.skills)
        uow.audit.add(AuditEvent(
            id=uuid4(), aggregate_id=command.operator_id,
            event_type="production.skills_replaced", actor=command.actor,
            occurred_at=command.now,
            details={
                "operator": operator.name, "skills": len(command.skills),
                "allowed": sum(item.allowed for item in command.skills),
            },
        ))
        uow.commit()


def _auto_schedule(
    command: AutoScheduleCommand,
    uow: UnitOfWork,
    transfer_batch: int | None = None,
) -> tuple[ProductionTask, tuple[ScheduleVariant, ...]]:
    # Сроки из базы — в поясе «сейчас» (SQLite отдаёт их без пояса): иначе закреплённый этап не сравнить с now.
    task = localize(_task(command.task_id, command.expected_version, uow), command.now)
    # Авторасчёт берёт только монтажников; мастер площадки — только своей (как при ручном назначении).
    assigner = uow.operators.get(command.actor.id)
    operators = tuple(
        item.id for item in uow.operators.list()
        if item.installer and not (assigner is not None and assigner.site and item.site != assigner.site)
    )
    skill_rows = tuple(uow.skills.list())
    skills: dict[str, dict[UUID, OperatorSkill]] = {}
    for item in skill_rows:
        skills.setdefault(item.operation_code, {})[item.operator_id] = item
    team = tuple(
        operator_id for operator_id in operators
        if any(item.operator_id == operator_id and item.allowed for item in skill_rows)
    )
    if task.team:
        # Команда задания (план задания): авторасчёт ставит только её людей.
        team = tuple(operator_id for operator_id in task.team if operator_id in team)
        if not team:
            raise ProductionValidationError(
                "В команде задания нет монтажников с допуском — добавьте людей в «План задания» или заведите компетенции"
            )
    if not team:
        raise ProductionValidationError("Для авторасчёта нужно заполнить матрицу компетенций")
    other_tasks = [item for item in uow.production.list(limit=10_000) if item.id != task.id]
    busy = _with_absences(
        _busy(other_tasks, task.id, UUID(int=0), command.now, _load_clock(uow, command.now, other_tasks)),
        uow.calendar.absences(), team, command.now.tzinfo,
    )
    # Сданное не планируется заново (обход 17.12, PROD-09): сданные этапы пропускаются, начатые — на остаток.
    progress = _progress(uow, (task.id,))
    done: set[UUID] = set()
    remaining: dict[UUID, Decimal] = {}
    for operation in task.operations:
        made = progress.by_operation.get(operation.id, Decimal(0))
        if task.stage_done(operation.id, made):
            done.add(operation.id)
        elif made > 0:
            remaining[operation.id] = task.required_units(operation.id) - made
    # Операция с фактом («взял» или «закончил» у кого-то) остаётся на своих долях и при «пересчитать и уже назначенные»:
    # переназначение стёрло бы факт и долю закончившего.
    pinned = frozenset(
        operation.id for operation in task.operations
        if operation.id not in done
        and any(share.started_at is not None or share.finished_at is not None for share in operation.shares)
    )
    # Взятая и затянувшаяся работа этого же задания идёт от «сейчас» на остаток (overrun_window), а не своим истёкшим
    # окном: в расчёте (только в нём — задание не переписывается) её окно — это. Люди заняты ею от «сейчас», и партии
    # следующего этапа считаются от её настоящего конца (ревью #1470).
    clock = _load_clock(uow, command.now, (task, *other_tasks))
    planning = task
    for operation in task.operations:
        if operation.id not in pinned:
            continue
        shares = []
        for share in operation.shares:
            window = overrun_window(task, operation, share_group(operation, share), clock)
            shares.append(replace(share, planned_start=window[0], planned_finish=window[1]) if window else share)
        planning = replace(planning, operations=tuple(
            item.with_shares(tuple(shares), item.assigned_by) if item.id == operation.id else item
            for item in planning.operations
        ))
    # Станки этапов: выбранные в «Применить», иначе нынешние назначения; их занятость другими заданиями — препятствие.
    chosen_machines = {key: frozenset(item.machine_id for item in value) for key, value in command.machine_bindings}
    machines = {
        operation.id: chosen_machines.get(operation.id, clock.calendar.machines_of(operation.id))
        for operation in task.operations
    }
    machine_busy = {
        key: _machine_busy(other_tasks, frozenset({key}), clock, UUID(int=0), command.now)
        for key in {key for value in machines.values() for key in value}
    }
    parameters = dict(
        task=planning, team=team, skills=skills, busy=busy, now=command.now,
        holidays=uow.calendar.holidays(), shift=_shift(uow.calendar),
        max_crew=command.max_crew, replan=command.replan,
        done=frozenset(done), remaining=remaining, pinned=pinned,
        machines=machines, machine_busy=machine_busy,
    )
    # Партия, выбранная в плане задания, сильнее вариантов: последовательно — целиком, иначе — своя партия.
    chosen = task.quantity if task.flow_mode is FlowMode.SEQUENTIAL else task.transfer_batch
    if transfer_batch is None and chosen is not None:
        transfer_batch = chosen
    if transfer_batch is not None:
        variants = (schedule_task(transfer_batch=transfer_batch, **parameters),)
    else:
        variants = schedule_variants(**parameters)
    floor = next_working_moment(command.now, parameters["holidays"], parameters["shift"])
    return task, tuple(_dated(variant, floor, command.replan) for variant in variants)


@dataclass(frozen=True)
class DatedVariant(ScheduleVariant):
    """Вариант авторасчёта с отметкой «план устарел»: оставленный как есть (без «пересчитать и уже назначенные»)
    несданный этап должен был кончиться раньше «сейчас» (обход 17.12, PROD-09). stale_since — самый ранний такой конец."""
    outdated: bool = False
    stale_since: datetime | None = None


def _dated(variant: ScheduleVariant, floor: datetime, replan: bool = False) -> DatedVariant:
    stale = sorted(
        (item for item in variant.operations if not item.automatic and _same_timezone(item.finish, floor) < floor),
        key=lambda item: item.finish,
    )
    fields = {name: getattr(variant, name) for name in ScheduleVariant.__dataclass_fields__}
    if not stale:
        return DatedVariant(**fields)
    first = stale[0]
    # С «пересчитать» уже включённым совет отметить его не даётся.
    advice = "" if replan else " — отметьте «пересчитать и уже назначенные этапы»"
    fields["warnings"] = (*variant.warnings, (
        f"План устарел: этап {first.position} стоял до {first.finish:%d.%m %H:%M} и не сдан{advice}"
    ))
    return DatedVariant(**fields, outdated=True, stale_since=first.finish)


def preview_auto_schedule(command: AutoScheduleCommand, uow: UnitOfWork) -> tuple[ScheduleVariant, ...]:
    with uow:
        _, variants = _auto_schedule(command, uow)
        return variants


def apply_auto_schedule(
    command: AutoScheduleCommand,
    transfer_batch: int,
    uow: UnitOfWork,
) -> tuple[ProductionTask, ScheduleVariant]:
    with uow:
        try:
            task, variants = _auto_schedule(command, uow, transfer_batch)
        except AllStagesDone as finished:
            # «Применить» при всех сданных этапах — ничего не меняет и не отказывает (ревью #1470).
            loaded = localize(_task(command.task_id, command.expected_version, uow), command.now)
            return loaded, DatedVariant(
                transfer_batch=transfer_batch, operations=(), first_ready=command.now, start=command.now,
                finish=command.now, idle_seconds=0, warnings=(str(finished),),
            )
        variant = variants[0]
        automatic = {item.operation_id: item for item in variant.operations if item.automatic}
        # В задание пишутся только этапы, поставленные расчётом: сданные и оставленные (в том числе взятые — в расчёте
        # их окно от «сейчас») остаются как есть — apply_schedule не трогает совпавшие.
        updated = task.apply_schedule(tuple(
            (item.id, automatic[item.id].operator_ids, automatic[item.id].start, automatic[item.id].finish)
            if item.id in automatic else (item.id, item.operator_ids, item.planned_start, item.planned_finish)
            for item in task.operations
        ), command.actor.name)
        uow.production.add(updated)
        resources = getattr(uow, "resources", None)
        if resources is not None:
            choices = dict(command.machine_bindings)
            if len(choices) != len(command.machine_bindings) or not choices.keys() <= {operation.id for operation in updated.operations}:
                raise ProductionValidationError("Некорректный список назначений оборудования")
            for operation in updated.operations:
                resources.ensure_assignment(updated, operation.id, operation.operator_ids, choices.get(operation.id), crew=True)
        elif command.machine_bindings:
            raise ProductionValidationError("Назначение оборудования ещё не подключено")
        _audit(updated, "production.auto_scheduled", command.actor, command.now, {
            "transfer_batch": variant.transfer_batch,
            "max_crew": command.max_crew,
            "replan": command.replan,
            "first_ready": variant.first_ready.isoformat(),
            "finish": variant.finish.isoformat(),
            "idle_seconds": variant.idle_seconds,
        }, uow)
        _commit_naming(uow, (updated,), command.now)
        return updated, variant


# ── Цель 2: план задания, «Сдано N шт» площадки, статус «Выполнено» ──────────────────────────────────────────


@dataclass(frozen=True)
class UpdateFlowCommand:
    task_id: UUID
    expected_version: int
    flow_mode: FlowMode
    transfer_batch: int | None
    early_quantity: int | None
    team: tuple[UUID, ...]
    actor: Actor
    now: datetime


@dataclass(frozen=True)
class RefreshNormsCommand:
    """«Обновить нормы из ЭТК»: нормы выданной техкарты по номерам этапов {номер: (код, сек на штуку, подготовка)}."""
    task_id: UUID
    expected_version: int
    techcard_id: UUID
    revision: int
    norms: dict[int, tuple[str, Decimal, Decimal]]
    actor: Actor
    now: datetime


@dataclass(frozen=True)
class RecordDeliveryCommand:
    """«Сдано N шт»; quantity None — весь остаток одним разом (по умолчанию ЖУК сдаёт всё сразу)."""
    task_id: UUID
    expected_version: int
    quantity: int | None
    actor: Actor
    now: datetime


@dataclass(frozen=True)
class CancelDeliveryCommand:
    task_id: UUID
    expected_version: int
    delivery_id: UUID
    actor: Actor
    now: datetime


@dataclass(frozen=True)
class SetTaskDoneCommand:
    task_id: UUID
    expected_version: int
    done: bool  # True — «Выполнено», False — «Вернуть в работу»
    actor: Actor
    now: datetime
    # «Выполнено» с недостачей (обход 08.12, PB-2a): число из окна подтверждения — сколько изделий финальный этап не
    # сдал годными. Должно совпасть с недостачей на момент записи; None — мастер её не подтверждал.
    confirm_short: int | None = None
    # Тиражи КБ (kit_stage_key → шт) для «Вернуть в работу» задания с недостачей (`_check_run_on_reopen`); None — не
    # известны (тогда отказ, если по КБ запускали после закрытия).
    kb_runs: Mapping[str, int] | None = None


def _locked(task_id: UUID, expected_version: int, uow) -> ProductionTask:
    """Строка задания под замок (PostgreSQL) и проверка версии формы: сдачи и план пишутся по очереди."""
    lock = getattr(uow.production, "lock", None)
    if lock is not None:
        lock(task_id)
    return _task(task_id, expected_version, uow)


def update_flow(command: UpdateFlowCommand, uow: UnitOfWork) -> ProductionTask:
    """План задания: режим передачи, передаточная партия, «первые k раньше», команда (люди из справочника по id)."""
    with uow:
        task = _locked(command.task_id, command.expected_version, uow)
        team = tuple(command.team)
        assigner = uow.operators.get(command.actor.id)
        for operator_id in team:
            operator = uow.operators.get(operator_id)
            if operator is None or not operator.active:
                raise ProductionValidationError("Человека нет в справочнике сотрудников")
            if not operator.shop_worker and operator_id not in task.team:
                raise ProductionValidationError(f"{operator.name} не монтажник: в команду задания берут только монтажников")
            # Мастер площадки собирает команду из своих (как при назначении); уже стоящих не выгоняем.
            if assigner is not None and assigner.site and operator.site != assigner.site and operator_id not in task.team:
                raise ProductionValidationError(f"Площадка {assigner.site}: в команду можно взять только своих, не {operator.name}")
        updated = task.with_flow(
            flow_mode=command.flow_mode, transfer_batch=command.transfer_batch,
            early_quantity=command.early_quantity, team=team,
        )
        if updated is task:
            return task
        uow.production.add(updated)
        _audit(updated, "production.flow_updated", command.actor, command.now, {
            "flow_mode": updated.flow_mode.value, "transfer_batch": updated.transfer_batch,
            "early_quantity": updated.early_quantity, "team": [str(value) for value in updated.team],
        }, uow)
        uow.commit()
        return updated


def refresh_norms(command: RefreshNormsCommand, uow: UnitOfWork) -> ProductionTask:
    """Нормы из ЭТК — только по кнопке мастера (решение 5): тихо задание нормы не меняет."""
    with uow:
        task = _locked(command.task_id, command.expected_version, uow)
        before = {operation.position: str(operation.norm_seconds) for operation in task.operations}
        updated = task.refresh_norms(command.norms, command.techcard_id, command.revision)
        uow.production.add(updated)
        _audit(updated, "production.norms_refreshed", command.actor, command.now, {
            "techcard_id": str(command.techcard_id), "from_revision": task.techcard_revision,
            "revision": command.revision,
            "norm_seconds": {
                str(operation.position): [before[operation.position], str(operation.norm_seconds)]
                for operation in updated.operations
            },
        }, uow)
        uow.commit()
        return updated


@dataclass(frozen=True)
class RefreshQcNormCommand:
    """«Обновить норму ОТК»: выданная ревизия ЭТК `revision`, которая отличается от закреплённой только нормой приёмки
    (это проверил вызывающий по документам ревизий)."""
    task_id: UUID
    expected_version: int
    techcard_id: UUID
    revision: int
    actor: Actor
    now: datetime


def _qc_decided(task: ProductionTask, uow) -> list[str]:
    """Изделия задания, по которым ОТК уже записал проверку или решение по прежней норме: попытка ОТК изделия (её
    чек-лист с критерием КСВН закреплён при открытии), принятая/забракованная коробка партией, изделие не «В работе»."""
    serials = {serial.id: serial for serial in uow.serials.list_for_task(task.id)}
    reviewed = {review.serial_id for review in uow.qc_reviews.for_task(task.id)}
    decided = [serial for serial in serials.values()
               if serial.id in reviewed or serial.status is not SerialStatus.IN_PROGRESS]
    names = [serial.factory_number or f"№ {serial.position}" for serial in sorted(decided, key=lambda item: item.position)]
    inspected = [box.number or str(box.id) for box in uow.boxes.list(task_id=task.id) if uow.qc.by_box(box.id) is not None]
    return names + [f"коробка {number}" for number in inspected]


def refresh_qc_norm(command: RefreshQcNormCommand, uow: UnitOfWork) -> ProductionTask:
    """Норма ОТК задания из новой ревизии ЭТК, когда ревизия поменяла только приёмку (владелец 02.12.2026). Задание с
    начатой резкой так и остаётся на закреплённой ревизии; ОТК, ВАЦ и паспорт берут норму из `qc_norm_revision`.
    Изделия, по которым ОТК уже начат по прежней норме, не переоцениваются — тогда отказ."""
    with uow:
        task = _locked(command.task_id, command.expected_version, uow)
        if task.techcard_id is not None and command.techcard_id != task.techcard_id:
            raise ProductionValidationError(f"Задание {task.number} запущено по другой техкарте — норма ОТК не обновлена")
        decided = _qc_decided(task, uow)
        if decided:
            shown = ", ".join(decided[:10]) + (f" и ещё {len(decided) - 10}" if len(decided) > 10 else "")
            raise ProductionValidationError(
                f"ОТК задания {task.number} уже начат по прежней норме ({shown}) — норма ОТК не обновлена")
        updated = task.with_qc_norm(command.revision)
        uow.production.add(updated)
        _audit(updated, "production.qc_norm_refreshed", command.actor, command.now, {
            "techcard_id": str(command.techcard_id), "pinned_revision": task.techcard_revision,
            "from_revision": task.acceptance_revision, "revision": command.revision,
        }, uow)
        uow.commit()
        return updated


def record_delivery(command: RecordDeliveryCommand, uow: UnitOfWork) -> tuple[ProductionTask, TaskDelivery]:
    """«Сдано N шт» площадки, которой задание отдано целиком. Весь тираж сдан — задание «Выполнено»."""
    with uow:
        task = _locked(command.task_id, command.expected_version, uow)
        if not task.handed_to:
            raise ProductionValidationError(
                f"Задание {task.number} распределяется по людям — сдача идёт коробками, «Сдано N шт» только у площадки"
            )
        task._check_open("сдавать нельзя")
        delivered = delivered_total(uow.deliveries.for_task(task.id))
        left = task.quantity - delivered
        quantity = left if command.quantity is None else command.quantity
        if left <= 0:
            raise ProductionValidationError(f"Задание {task.number}: весь тираж уже сдан")
        if quantity <= 0:
            raise ProductionValidationError("Сдать можно целое число штук больше нуля")
        if quantity > left:
            raise ProductionValidationError(
                f"Задание {task.number}: осталось сдать {left} шт из {task.quantity} — {quantity} шт больше остатка"
            )
        delivery = TaskDelivery(
            id=uuid4(), task_id=task.id, site=task.handed_to, quantity=quantity,
            delivered_at=command.now, delivered_by=command.actor.name,
        )
        uow.deliveries.save(delivery)
        total = delivered + quantity
        updated = (
            task.complete(
                Decimal(total), Decimal(task.quantity),
                basis=FinishBasis.DELIVERY, at=command.now, by=command.actor.name,
            ) if total >= task.quantity
            else replace(task, version=task.version + 1)
        )
        uow.production.add(updated)
        _audit(updated, "production.delivered", command.actor, command.now, {
            "delivery_id": str(delivery.id), "site": delivery.site, "quantity": quantity,
            "delivered": total, "of": task.quantity, "status": updated.status.value,
        }, uow)
        uow.commit()
        return updated, delivery


def cancel_delivery(command: CancelDeliveryCommand, uow: UnitOfWork) -> ProductionTask:
    """Отмена ошибочной сдачи: строка остаётся с отметкой; выполненное задание с недостачей — снова «Запущено».
    Закрытое по отгрузке остаётся «Выполнено»: его основание — отгрузка, а не сданное площадкой."""
    with uow:
        task = _locked(command.task_id, command.expected_version, uow)
        deliveries = uow.deliveries.for_task(task.id)
        delivery = next((item for item in deliveries if item.id == command.delivery_id), None)
        if delivery is None:
            raise KeyError(f"Delivery not found: {command.delivery_id}")
        if not delivery.active:
            raise ProductionValidationError("Эта сдача уже отменена")
        if task.status is ProductionStatus.CANCELLED:
            raise ProductionValidationError(f"Задание {task.number} отменено — сдачи не меняются")
        uow.deliveries.save(replace(delivery, cancelled_at=command.now, cancelled_by=command.actor.name))
        total = delivered_total(deliveries) - delivery.quantity
        updated = (
            task.reopen() if (task.status is ProductionStatus.DONE and total < task.quantity
                              and task.finish_basis is not FinishBasis.SHIPMENT)
            else replace(task, version=task.version + 1)
        )
        uow.production.add(updated)
        _audit(updated, "production.delivery_cancelled", command.actor, command.now, {
            "delivery_id": str(delivery.id), "quantity": delivery.quantity, "delivered": total,
            "status": updated.status.value,
        }, uow)
        uow.commit()
        return updated


def _done_quantity(task: ProductionTask, uow) -> tuple[Decimal, Decimal]:
    """(сдано, нужно) для «Выполнено»: у площадки — «Сдано N шт», у цеха — годные финального этапа (с доработанными)."""
    if task.handed_to:
        return Decimal(delivered_total(uow.deliveries.for_task(task.id))), Decimal(task.quantity)
    final = task.final_operation
    good = sum(
        (output.good_quantity for output in uow.outputs.active_for_tasks((task.id,)) if output.operation_id == final.id),
        Decimal(0),
    )
    return good, task.required_units(final.id)


def _shortfall(task: ProductionTask, done: Decimal, required: Decimal, confirmed: int | None, uow) -> int:
    """Недостача цеха при «Выполнено» (обход 08.12, PB-2a, план B п. 2): финальный этап сдал годными меньше тиража.
    Закрыть можно, только подтвердив это число в окне (confirmed) — иначе отказ 409 со списком брака без решения
    («закрыть с недостачей 3 шт: брак не решён по Б-12, Б-14»). Решать брак не обязательно (владелец 29.10: количества
    предупреждают, жёсткий предел — только тираж КБ): нерешённый брак остаётся в своём списке. Начатая работа и
    ни одной годной — отказ: такое задание отменяют, а не закрывают."""
    if task.handed_to or done >= required:
        return 0
    if done <= 0:
        return 0  # ни одной годной — закрывать нечего: `complete` откажет «сдано 0 из N», задание отменяют
    short = int((required - done).to_integral_value(rounding=ROUND_CEILING))
    refuse_open_work(task, uow)
    if confirmed == short:
        return short
    pending = [item.number for item in uow.defects.for_tasks((task.id,)) if item.status is DefectStatus.PENDING]
    if confirmed is not None:
        raise ResourceConflict(f"Задание {task.number}: сдано изменилось — недостача теперь {short} шт, подтвердите заново")
    raise ResourceConflict(
        f"Задание {task.number}: закрыть с недостачей {short} шт"
        + (f": брак не решён по {', '.join(pending)}" if pending else " — подтвердите недостачу")
    )


def _check_run_on_reopen(task: ProductionTask, kb_runs: Mapping[str, int] | None, uow) -> None:
    """«Вернуть в работу» задание, закрытое с недостачей (ревью #1344): его недостача вернулась в «остаток к запуску»
    КБ (`launched_quantity`), и её могли запустить заданием-добором. Снова в работе задание считается запущенным целиком —
    вместе с не отменёнными заданиями КБ не больше тиража, иначе отказ (добор отменяют или задание не возвращают).
    Тираж КБ не известен — отказ, если по КБ запускали после закрытия этого задания. Под замком проекта (`_locked`),
    как запуск: добор не проскочит между проверкой и записью."""
    short = task.finished_short
    if task.status is not ProductionStatus.DONE or short <= 0:
        return
    key = kit_stage_key(task.project, task.item)
    tasks = _tasks_of_kb(task.project, key, uow)
    run = (kb_runs or {}).get(key)
    if run is not None:
        launched = launched_quantity(tasks, launch_facts(uow, tasks)).get(key, 0)
        back = [replace(item, status=ProductionStatus.RUNNING, finished_short=0) if item.id == task.id else item for item in tasks]
        reopened = launched_quantity(back, launch_facts(uow, back)).get(key, 0)
        # Задание, само запущенное сверх тиража (до проверки тиража при запуске), без других заданий КБ вернуть можно:
        # возврат не добавляет запущенного сверх того, что было до закрытия.
        if reopened > max(run, task.quantity):
            raise ProductionValidationError(
                f"Задание {task.number} не вернуть в работу: его недостачу {short} шт уже запустили — по {task.project} "
                f"{task.item} запущено {launched} из тиража {run} шт. Сначала отмените задание-добор"
            )
        return
    def naive(value: datetime) -> datetime:  # SQLite отдаёт моменты без пояса, PostgreSQL — с поясом
        return value.astimezone(UTC).replace(tzinfo=None) if value.tzinfo else value

    closed = naive(task.finished_at) if task.finished_at is not None else None
    later = sorted(item.number for item in tasks if item.id != task.id and item.status is not ProductionStatus.CANCELLED
                   and closed is not None and naive(item.created_at) >= closed)
    if later:
        raise ProductionValidationError(
            f"Задание {task.number} не вернуть в работу: после закрытия с недостачей {short} шт по {task.project} "
            f"{task.item} запущено {', '.join(later)}. Сначала отмените задание-добор"
        )


def set_task_done(command: SetTaskDoneCommand, uow: UnitOfWork) -> ProductionTask:
    """«Выполнено» — когда сдан тираж (у цеха — или с подтверждённой недостачей); «Вернуть в работу» — выполненное
    задание снова в работе."""
    with uow:
        task = _locked(command.task_id, command.expected_version, uow)
        done, required = _done_quantity(task, uow)
        short = 0
        if command.done:
            # У площадки «Выполнено» сверяется со «Сдано N шт» — основание сдача, у цеха — этапы.
            basis = FinishBasis.DELIVERY if task.handed_to else FinishBasis.STAGES
            if task.status is ProductionStatus.RUNNING:
                short = _shortfall(task, done, required, command.confirm_short, uow)
            updated = task.complete(done, required, basis=basis, at=command.now, by=command.actor.name, short=short)
        else:
            if task.handed_to and task.status is ProductionStatus.DONE and done >= required:
                raise ProductionValidationError(
                    f"{task.handed_to} сдал весь тираж — чтобы вернуть задание в работу, отмените сдачу"
                )
            _check_run_on_reopen(task, command.kb_runs, uow)
            updated = task.reopen()
        uow.production.add(updated)
        _audit(updated, "production.done" if command.done else "production.reopened", command.actor, command.now, {
            "done": str(done), "required": str(required),
            **({"short": short} if short else {}),
            **({"basis": updated.finish_basis.value} if updated.finish_basis else {}),
        }, uow)
        uow.commit()
        return updated


@dataclass(frozen=True)
class FlowStepView:
    operation_id: UUID
    position: int
    people: Decimal
    start: datetime
    first_out: datetime
    finish: datetime
    wait_seconds: int


@dataclass(frozen=True)
class FlowView:
    """«План задания»: расчёт flow.plan_flow в датах смены от начала задания."""
    task: ProductionTask
    anchor: datetime
    plan: FlowPlan
    steps: tuple[FlowStepView, ...]
    first_ready: datetime
    finish: datetime
    baseline_finish: datetime
    baseline_early_ready: datetime | None
    warnings: tuple[str, ...]
    deliveries: tuple[TaskDelivery, ...]


def _flow_people(task: ProductionTask, operation: ProductionOperation, skills) -> Decimal:
    """Скорость этапа: назначенные люди (сумма коэффициентов); не назначен — последовательно вся команда задания
    с допуском (этапы идут по очереди), иначе один человек."""
    people = operation.operator_ids
    if not people and task.flow_mode is FlowMode.SEQUENTIAL and task.team:
        people = tuple(value for value in task.team if skill_of(skills, operation.skill_codes, value).allowed)
    if not people:
        return Decimal(1)
    return sum((skill_of(skills, operation.skill_codes, value).coefficient for value in people), Decimal(0)) or Decimal(1)


def flow_view(task_id: UUID, uow: UnitOfWork, now: datetime) -> FlowView:
    with uow:
        stored = uow.production.get(task_id)
        if stored is None:
            raise KeyError(f"Production task not found: {task_id}")
        task = localize(stored, now)
        skills = _skills(uow)
        holidays = uow.calendar.holidays()
        shift = _shift(uow.calendar)
        deliveries = getattr(uow, "deliveries", None)
        history = tuple(deliveries.for_task(task.id)) if deliveries is not None else ()
        progress = _progress(uow, (task.id,))
    floor = next_working_moment(now, holidays, shift)
    # «План устарел» (обход 17.12, PROD-09): несданный этап по плану должен был кончиться раньше «сейчас».
    stale = sorted(
        (operation for operation in task.operations
         if task.status is ProductionStatus.RUNNING and operation.planned_finish is not None
         and operation.planned_finish < floor
         and not task.stage_done(operation.id, progress.by_operation.get(operation.id, Decimal(0)))),
        key=lambda operation: operation.planned_finish,
    )
    factors = task.unit_factors
    steps = tuple(FlowStep(
        operation_id=operation.id, position=operation.position,
        inputs=tuple(item.input_operation_id for item in operation.inputs),
        setup_seconds=operation.setup_seconds,
        unit_seconds=operation.seconds_per_unit * factors.get(operation.id, Decimal(1)),
        people=_flow_people(task, operation, skills),
    ) for operation in task.operations)
    plan = plan_flow(steps, task.quantity, task.flow_mode, task.transfer_batch, task.early_quantity)
    starts = [operation.planned_start for operation in task.operations if operation.planned_start is not None]
    # От начала по плану, если этапы уже поставлены; иначе — от ближайшего рабочего момента.
    anchor = next_working_moment(min(starts) if starts else now, holidays, shift)

    def at(seconds: Decimal) -> datetime:
        return add_work_seconds(anchor, ceil(seconds), holidays, shift)

    people = {step.operation_id: step.people for step in steps}
    finish = at(plan.finish)
    warnings = list(plan.warnings)
    if task.deadline and finish.date() > task.deadline:
        warnings.append(f"Всё готово {finish:%d.%m} — позже срока {task.deadline:%d.%m}")
    if stale:
        warnings.append(
            f"План устарел: этап {stale[0].position} стоял до {stale[0].planned_finish:%d.%m %H:%M} и не сдан — "
            "расчёт от начала задания, а не от «сейчас»; пересчитайте «Авторасчётом плана»"
        )
    return FlowView(
        task=task, anchor=anchor, plan=plan,
        steps=tuple(FlowStepView(
            item.operation_id, item.position, people[item.operation_id],
            at(item.start), at(item.first_out), at(item.finish), ceil(item.wait),
        ) for item in plan.steps),
        first_ready=at(plan.first_ready), finish=finish, baseline_finish=at(plan.baseline_finish),
        baseline_early_ready=at(plan.baseline_early_ready) if plan.baseline_early_ready is not None else None,
        warnings=tuple(warnings), deliveries=history,
    )
