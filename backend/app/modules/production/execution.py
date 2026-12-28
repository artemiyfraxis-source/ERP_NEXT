"""Transactional production execution and box confirmation use cases."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import ROUND_CEILING, Decimal
from typing import Any, Callable, Protocol, Sequence
from uuid import UUID, uuid4, uuid5

from app.shared.clock import shop_day
from app.shared.events import AuditEvent
from app.shared.identity import Actor
from app.modules.fulfillment.domain import FulfillmentStatus
from app.modules.shipping.domain import AcceptanceAct, FinishedGood, MoveContext, ShippingValidationError

from .application import CalendarRepository, ConcurrentProductionUpdate, OperatorRepository, ProductionRepository, SkillRepository, lock_reflow_projects, record_fact, release_fact
from .domain import PIECES, ProductionOperation, ProductionStatus, ProductionTask, ProductionValidationError, operation_duration_seconds
from .downtime import DowntimeConflict
from .launchable import stage_name
from .traceability import (
    BoxStatus,
    ConsumptionEdge,
    DefectDecision,
    DefectDisposition,
    DefectRecord,
    FinishedGoodsReceipt,
    InputStage,
    MaterialConsumption,
    MaterialInput,
    MaterialSource,
    ProductionBox,
    ProductionOutput,
    WorkInput,
    WorkSession,
    WorkStatus,
    _count,
    correction_moves,
    missing_stages,
    stages_text,
    take_inputs,
    unbacked_inputs,
    validate_box_number,
)
from .worklog import WorkEvent, WorkTimeEntry, earned_norm_seconds


def _card_versions(view: dict | None, positions: tuple[int, ...]) -> list[dict]:
    """Откуда сейчас карточки операций ЭТК операции задания (etk_live): номер операции в ЭТК, источник (template /
    edited / snapshot) и дата шаблона или правки. Своя операция ручной сборки (без шаблона) строки не даёт."""
    document = view.get("document") if isinstance(view, dict) else None
    ops = document.get("operations") if isinstance(document, dict) else None
    if not isinstance(ops, list):
        return []
    rows = []
    for position in positions:
        op = ops[position - 1] if 1 <= position <= len(ops) else None
        source = str(op.get("card_source") or "") if isinstance(op, dict) else ""
        if source:
            rows.append({"position": position, "source": source, "changed_at": str(op.get("card_changed_at") or "")})
    return rows


class BoxRepository(Protocol):
    def get(self, box_id: UUID) -> ProductionBox | None: ...
    def by_number(self, number: str) -> ProductionBox | None: ...
    def list(self, *, task_id: UUID | None = None, operator_id: UUID | None = None, limit: int = 500) -> Sequence[ProductionBox]: ...
    def reserve_number(self) -> str: ...
    def reserve_code(self, *, project: str, item: str, operator_id: UUID, day: date) -> str: ...
    def by_code(self, text: str) -> Sequence[ProductionBox]: ...
    def save(self, box: ProductionBox) -> None: ...
    def holds(self, box_id: UUID) -> Sequence[str]: ...
    def delete_with_outputs(self, box_id: UUID) -> None: ...


class WorkRepository(Protocol):
    def get(self, session_id: UUID) -> WorkSession | None: ...
    def current(self, operator_id: UUID) -> WorkSession | None: ...
    def open_for_tasks(self, task_ids: Sequence[UUID]) -> Sequence[WorkSession]: ...
    def inputs(self, session_id: UUID) -> Sequence[WorkInput]: ...
    def material_inputs(self, session_id: UUID) -> Sequence[MaterialInput]: ...
    def save(self, session: WorkSession) -> None: ...
    def add_inputs(self, session_id: UUID, inputs: tuple[WorkInput, ...]) -> None: ...
    def add_material_inputs(self, session_id: UUID, inputs: tuple[MaterialInput, ...]) -> None: ...
    def record_card_versions(self, operation_id: UUID, versions: Sequence[dict]) -> bool: ...
    def card_versions(self, operation_ids: Sequence[UUID]) -> dict[UUID, list[dict]]: ...


class OutputRepository(Protocol):
    def add(self, output: ProductionOutput) -> None: ...
    def get(self, output_id: UUID) -> ProductionOutput | None: ...
    def for_session(self, session_id: UUID) -> ProductionOutput | None: ...
    def is_superseded(self, output_id: UUID) -> bool: ...
    def lineage(self, output_id: UUID) -> tuple[UUID, ...]: ...
    def active_for_box(self, box_id: UUID) -> Sequence[ProductionOutput]: ...
    def list_for_task(self, task_id: UUID) -> Sequence[ProductionOutput]: ...
    def total_for_operation(self, operation_id: UUID) -> Decimal: ...
    def reworked(self, defect_id: UUID) -> Decimal: ...
    def reworked_along(self, output_ids: tuple[UUID, ...]) -> Decimal: ...
    def active_for_tasks(self, task_ids: tuple[UUID, ...]) -> Sequence[ProductionOutput]: ...


class ConsumptionRepository(Protocol):
    def add(self, edge: ConsumptionEdge) -> None: ...
    def net_into(self, target_box_id: UUID, output_ids: tuple[UUID, ...]) -> Sequence[WorkInput]: ...


class MaterialRepository(Protocol):
    def request_status(self, request_id: UUID) -> FulfillmentStatus | None: ...
    def issued_requests(self, request_ids: Sequence[UUID]) -> set[UUID]: ...
    def list_sources(self, request_id: UUID) -> Sequence[MaterialSource]: ...
    def source(self, request_id: UUID, line_id: UUID) -> MaterialSource | None: ...
    def add_consumption(self, item: MaterialConsumption) -> None: ...


class FinishedGoodsRepository(Protocol):
    def get(self, good_id: UUID) -> FinishedGood | None: ...
    def add(self, good: FinishedGood, move: MoveContext | None = None) -> object: ...
    def prepare_act(self, good: FinishedGood, moves: object) -> AcceptanceAct | None: ...
    def record_act(self, good: FinishedGood, moves: object, act: AcceptanceAct | None = None) -> AcceptanceAct | None: ...
    def acts(self, good_ids: Sequence[UUID]) -> dict[UUID, tuple[AcceptanceAct, ...]]: ...


class FinishedGoodsReceiptRepository(Protocol):
    def by_box(self, box_id: UUID) -> FinishedGoodsReceipt | None: ...
    def add(self, receipt: FinishedGoodsReceipt) -> None: ...


class QcHandoffRepository(Protocol):
    def by_box(self, box_id: UUID): ...


class SerialHandoffRepository(Protocol):
    def mark_handed(self, box_id: UUID, grn: str) -> None: ...


class DefectRepository(Protocol):
    def get(self, defect_id: UUID) -> DefectRecord | None: ...
    def active_for_outputs(self, output_ids: tuple[UUID, ...]) -> DefectRecord | None: ...
    def list(self, limit: int = 500) -> Sequence[DefectRecord]: ...
    def reserve_number(self) -> str: ...
    def save(self, defect: DefectRecord) -> None: ...
    def add_decision(self, decision: DefectDecision) -> None: ...
    def dispositions(self, defect_ids: Sequence[UUID]) -> dict[UUID, DefectDisposition]: ...
    def decision(self, defect_id: UUID) -> DefectDecision | None: ...
    def replace_decision(self, decision: DefectDecision) -> None: ...


class AppendOnlyRepository(Protocol):
    def add(self, item) -> None: ...


class WorkLogRepository(Protocol):
    """Журнал рабочего времени: только дополняется (worklog.py)."""
    def add(self, entry: WorkTimeEntry) -> None: ...
    def by_key(self, idempotency_key: str) -> WorkTimeEntry | None: ...
    def next_sequence(self, session_id: UUID) -> int: ...


class ExecutionUnitOfWork(Protocol):
    production: ProductionRepository
    # Смена, отсутствия и компетенции — чтобы факт «взял»/«закончил» двигал план (application.record_fact).
    calendar: CalendarRepository
    skills: SkillRepository
    operators: OperatorRepository
    boxes: BoxRepository
    work: WorkRepository
    outputs: OutputRepository
    consumption: ConsumptionRepository
    materials: MaterialRepository
    goods: FinishedGoodsRepository
    finished_goods_receipts: FinishedGoodsReceiptRepository
    defects: DefectRepository
    qc: QcHandoffRepository
    serials: SerialHandoffRepository
    audit: AppendOnlyRepository
    work_log: WorkLogRepository
    def __enter__(self): ...
    def __exit__(self, exc_type, exc, traceback): ...
    def commit(self) -> None: ...


@dataclass(frozen=True)
class StartWorkCommand:
    task_id: UUID
    operation_id: UUID
    box_numbers: tuple[str, ...]
    actor: Actor
    now: datetime
    materials: tuple[MaterialInput, ...] = ()
    # Работа за сотрудника (владелец, 12.10.2026): исполнитель — монтажник, чьи это факт, коробки и время;
    # actor — кто нажал. None — сам actor. Право проверяет API (production/api.py `_performer`).
    performer: Actor | None = field(default=None, kw_only=True)
    # Ключ повтора: тот же ключ второй раз ничего не делает и отдаёт уже записанное (двойной клик, повтор запроса).
    idempotency_key: str | None = field(default=None, kw_only=True)
    # Откуда карточки операций ЭТК этой операции сейчас ([{position, source, changed_at}], etk_live): первое начало
    # операции записывает их один раз. None — ЭТК не читали (база техкарт не настроена): ничего не пишется.
    card_versions: tuple[dict, ...] | None = field(default=None, kw_only=True)


@dataclass(frozen=True)
class SessionCommand:
    session_id: UUID
    actor: Actor
    now: datetime
    performer: Actor | None = field(default=None, kw_only=True)
    idempotency_key: str | None = field(default=None, kw_only=True)


# Место в очереди ОТК появилось — закрыть коробки, чьи изделия уже решены (`otk_sample.full_box_closer`: правило замера КСВН — из
# ЭТК, самому модулю она не видна). Зовётся до записи сдачи, вернувшееся — после. None — без закрытия (вызовы без ЭТК).
BoxCloser = Callable[[Any, ProductionTask], Callable[[datetime, str], object] | None]
CLOSED_BY_HAND_IN = "закрыта сдачей"   # журнал приёмки коробки: ОТК решил раньше, закрыла её сдача


# Почему ЭТК задания не прочиталась ("" — прочиталась), `otk_sample.etk_unread_why`: коробку держит она, а не замер.
EtkUnread = Callable[[ProductionTask], str]


@dataclass(frozen=True)
class SubmitWorkCommand(SessionCommand):
    good_quantity: Decimal
    defect_quantity: Decimal
    defect_character: str = ""
    defect_description: str = ""
    # «Продолжаю эту работу» (редизайн «Мои задания», 10.12.2026): сдача части не заканчивает работу — в той же
    # транзакции начинается новая с теми же входными коробками, в которых ещё есть штуки.
    continue_work: bool = False
    # Сдача больше, чем во взятых коробках, подтверждена в окне (обход 17.12, MYOPS-05): без подтверждения — отказ с тем,
    # что в коробках сейчас (напарник мог взять часть, пока окно было открыто; старый клиент подтверждения не шлёт).
    over_inputs: bool = False
    close_full_boxes: BoxCloser | None = field(default=None, kw_only=True)


@dataclass(frozen=True)
class BoxCommand:
    box_id: UUID
    expected_version: int
    actor: Actor
    now: datetime


@dataclass(frozen=True)
class ReturnBoxCommand(BoxCommand):
    reason: str = ""
    etk_unread: EtkUnread | None = field(default=None, kw_only=True)


@dataclass(frozen=True)
class HandoffBoxCommand(BoxCommand):
    finished_good_id: UUID


@dataclass(frozen=True)
class CorrectBoxCommand(BoxCommand):
    output_id: UUID
    good_quantity: Decimal
    defect_quantity: Decimal
    defect_character: str = ""
    defect_description: str = ""
    performer: Actor | None = field(default=None, kw_only=True)
    # Исправление вверх сверх того, что осталось во входных коробках, подтверждено — как сдача (`over_inputs` сдачи).
    over_inputs: bool = field(default=False, kw_only=True)
    close_full_boxes: BoxCloser | None = field(default=None, kw_only=True)


@dataclass(frozen=True)
class ReworkHandInCommand:
    """«Сдать после доработки» (обход 08.12, PB-2a, план B п. 3): N годных той же операции по записи брака с решением
    «Доработка», без входов. expected_version — версия записи брака из формы."""
    defect_id: UUID
    expected_version: int
    quantity: Decimal
    actor: Actor
    now: datetime
    # Монтажник, чьи это штуки (назначен на этап); None — тот, кто нажал.
    performer: Actor | None = field(default=None, kw_only=True)
    # Нажал мастер (правка «Ресурсного планирования»): может записать и без назначения на этап, как «Уже сделано».
    master: bool = field(default=False, kw_only=True)
    # Ключ повтора (Idempotency-Key, как у сдачи #1318/#1334): повтор после потерянного ответа с теми же числами отдаёт
    # ту же сдачу, другие числа — отказ.
    idempotency_key: str | None = field(default=None, kw_only=True)
    close_full_boxes: BoxCloser | None = field(default=None, kw_only=True)


@dataclass(frozen=True)
class CancelReworkCommand:
    """«Отменить сдачу после доработки…» (PB-2a-B2 п. 1): сдача после доработки, записанная по ошибке, уходит вместе с
    коробкой; expected_version — версия записи брака из формы, reason — почему (обязательно, в журнал)."""
    output_id: UUID
    expected_version: int
    reason: str
    actor: Actor
    now: datetime
    etk_unread: EtkUnread | None = field(default=None, kw_only=True)


@dataclass(frozen=True)
class ScrapReworkRestCommand:
    """«Списать остаток доработки…» (PB-2a-B2 п. 3): остаток брака с решением «Доработка» — «Списание»."""
    defect_id: UUID
    expected_version: int
    reason: str
    actor: Actor
    now: datetime


@dataclass(frozen=True)
class DecideDefectCommand:
    defect_id: UUID
    expected_version: int
    disposition: DefectDisposition
    act_reference: str
    actor: Actor
    now: datetime


def _audit(aggregate_id: UUID, event_type: str, actor: Actor, now: datetime, details: dict, uow: ExecutionUnitOfWork, performer: Actor | None = None) -> None:
    # Работа за сотрудника: в журнале действий — кто нажал (actor) и за кого («Артемий за Богородская Элина»).
    if performer is not None and performer.id != actor.id:
        details = {**details, "performer_id": str(performer.id), "performer_name": performer.name,
                   "on_behalf": f"{actor.name} за {performer.name}"}
    uow.audit.add(AuditEvent(
        id=uuid4(), aggregate_id=aggregate_id, event_type=event_type,
        actor=actor, occurred_at=now, details=details,
    ))


def _worker(command) -> Actor:
    """Исполнитель: монтажник, за которого работают, иначе тот, кто нажал."""
    return command.performer or command.actor


def _replayed(command, event: WorkEvent, uow: ExecutionUnitOfWork, session_id: UUID | None = None) -> WorkSession | None:
    """Повтор того же действия (тот же ключ): сессия, которую оно уже записало; другой смысл ключа — отказ."""
    key = str(command.idempotency_key or "").strip()
    if not key:
        return None
    entry = uow.work_log.by_key(key)
    if entry is None:
        return None
    if entry.event is not event or entry.operator_id != _worker(command).id or (session_id is not None and entry.session_id != session_id):
        raise ConcurrentProductionUpdate("Ключ повтора уже использован другим действием — обновите страницу")
    session = uow.work.get(entry.session_id)
    if session is None:
        raise KeyError(f"Work session not found: {entry.session_id}")
    return session


def _log(
    uow: ExecutionUnitOfWork, command, session: WorkSession, event: WorkEvent,
    task: ProductionTask, operation: ProductionOperation, *,
    good: Decimal | None = None, defect: Decimal | None = None,
    running: int | None = None, earned: int | None = None,
) -> None:
    """Строка журнала времени с копией норм операции на этот момент (worklog.py)."""
    worker = _worker(command)
    share = operation.share_of(worker.id)
    sequence = uow.work_log.next_sequence(session.id)
    key = str(command.idempotency_key or "").strip() or f"auto:{session.id}:{sequence}"
    uow.work_log.add(WorkTimeEntry(
        id=uuid4(), idempotency_key=key, session_id=session.id, sequence=sequence, event=event,
        occurred_at=command.now, task_id=task.id, operation_id=operation.id,
        operator_id=worker.id, operator_name=worker.name,
        actor_id=command.actor.id, actor_name=command.actor.name,
        project=task.project, item=task.item, task_number=task.number,
        operation_code=operation.code, stage=operation.stage, position=operation.position,
        seconds_per_unit=operation.seconds_per_unit, setup_seconds=operation.setup_seconds,
        # Плановая норма доли без коэффициента скорости: штуки доли (бригада — всё задание) по норме ЭТК.
        planned_norm_seconds=operation_duration_seconds(
            operation, task.operation_units(operation.id, share.quantity if share is not None else None),
        ),
        good_quantity=good, defect_quantity=defect, running_seconds=running, earned_norm_seconds=earned,
    ))


def _task_operation(task_id: UUID, operation_id: UUID, actor: Actor, uow: ExecutionUnitOfWork):
    task = uow.production.get(task_id)
    if task is None:
        raise KeyError(f"Production task not found: {task_id}")
    if task.status is ProductionStatus.DONE:
        raise ProductionValidationError(f"Задание {task.number} выполнено — работа по нему закрыта")
    if task.status is not ProductionStatus.RUNNING:
        raise ProductionValidationError("Отменённое задание выполнять нельзя")
    operation = task.operation(operation_id)
    if actor.id not in operation.operator_ids:
        raise ProductionValidationError("Операция не назначена этому оператору")
    return task, operation


def input_stages(task: ProductionTask, operation: ProductionOperation) -> tuple[InputStage, ...]:
    """Входы операции по сетевому графику задания (ARCH-TRACK-2): этапы, чьи коробки она берёт, со штуками на одну.
    У цепочки (все задания до графа) это один вход — предыдущий номер, 1 на 1."""
    by_id = {item.id: item for item in task.operations}
    return tuple(InputStage(
        operation_id=edge.input_operation_id,
        position=by_id[edge.input_operation_id].position,
        name=stage_name(by_id[edge.input_operation_id].stage),
        per_unit=edge.per_unit,
    ) for edge in operation.inputs)


def unit_factor(task: ProductionTask, operation: ProductionOperation) -> Decimal:
    """Сколько штук полуфабриката операции идёт на одно изделие: per_unit по рёбрам до финальной операции,
    несколько потребителей — сумма. Финальная и любая операция цепочки — 1."""
    consumers: dict[UUID, list[tuple[UUID, Decimal]]] = {}
    for item in task.operations:
        for edge in item.inputs:
            consumers.setdefault(edge.input_operation_id, []).append((item.id, edge.per_unit))
    factors: dict[UUID, Decimal] = {}

    def factor(operation_id: UUID) -> Decimal:
        if operation_id not in factors:
            targets = consumers.get(operation_id, ())
            factors[operation_id] = sum(
                (per_unit * factor(target) for target, per_unit in targets), Decimal(0),
            ) if targets else Decimal(1)
        return factors[operation_id]

    return factor(operation.id)


def operation_quantity(task: ProductionTask, operation: ProductionOperation) -> Decimal:
    """Сколько штук должна сдать операция по заданию: тираж × штук её полуфабриката на одно изделие.
    Нарезка, которой на сборку идёт 2 на одну, режет вдвое больше тиража; в цепочке — ровно тираж. У штучной операции —
    целое с допуском долей (0,333333 × 3 × 10 → 10, `ProductionTask.required_units`)."""
    return task.required_units(operation.id)


def _made(output: ProductionOutput) -> Decimal:
    """Штуки сдачи в «сделано» операции: годные + брак; сдача после доработки — 0 (те же штуки из брака)."""
    return Decimal(0) if output.rework_of_defect_id is not None else output.good_quantity + output.defect_quantity


def check_pieces(operation: ProductionOperation, good: Decimal, defect: Decimal = Decimal(0)) -> None:
    """Годные и брак сдачи (сдача, исправление, «Уже сделано», после доработки): конечные, не меньше нуля, в сумме
    больше нуля; у штучной операции — целые (обход 08.12, myops-02: «0,5 шт» жгута расходилась дробью по этапам)."""
    if not good.is_finite() or not defect.is_finite() or good < 0 or defect < 0 or good + defect <= 0:
        raise ProductionValidationError("Сумма годных и брака должна быть положительной")
    if operation.output_unit == PIECES and (good != good.to_integral_value() or defect != defect.to_integral_value()):
        raise ProductionValidationError("Годные и брак — целое число штук")


def material_operation(task: ProductionTask) -> ProductionOperation:
    """Операция, на которую идут складские партии комплекта. Решение 5 ARCH-TRACK: исходный блок берёт строки
    комплекта, привязанные к нему, непривязанные — первый исходный блок. Строки к блокам в задании пока не
    привязаны, поэтому весь комплект — первой по номеру операции без входов (в цепочке это этап 1, как сегодня)."""
    return min((item for item in task.operations if not item.inputs), key=lambda item: item.position)


def _box_by_label(raw: str, uow: ExecutionUnitOfWork) -> ProductionBox:
    """Коробка по номеру (000123-4) или по коду с коробки (180К.11·КБ1·13.10·Б07·3, разделители любые)."""
    try:
        number = validate_box_number(raw)
    except ProductionValidationError as error:
        found = list(uow.boxes.by_code(raw))
        if len(found) == 1:
            return found[0]
        if len(found) > 1:
            raise ProductionValidationError(f"Код «{str(raw).strip()}» подходит к нескольким коробкам — введите его с точками, как на коробке.") from error
        raise ProductionValidationError(f"«{str(raw).strip()}» — нет такой коробки: введите код с коробки или номер 000123-4.") from error
    box = uow.boxes.by_number(number)
    if box is None:
        raise ProductionValidationError(f"Коробки {number} нет в учёте.")
    return box


def _input_boxes(numbers: Sequence[str], item: str, previous_position: int | tuple[int, ...], uow: ExecutionUnitOfWork, task_id: UUID | None = None) -> list[ProductionBox]:
    """prodCheckInputs_: boxes by the numbers (or box codes) as typed, repeats skipped, first refusal reason raised."""
    seen: set[UUID] = set()
    boxes: list[ProductionBox] = []
    for raw in numbers:
        if not str(raw or "").strip():
            continue
        box = _box_by_label(raw, uow)
        if box.id in seen:
            continue
        seen.add(box.id)
        error = box.input_error(item=item, previous_position=previous_position, task_id=task_id)
        if error:
            raise ProductionValidationError(error)
        boxes.append(box)
    return boxes


def end_own_downtime(uow, worker: Actor, actor: Actor, now: datetime, *, task_id: UUID | None = None,
                     task_number: str = "", started: str = "",
                     within: tuple[frozenset[UUID], frozenset[UUID]] | None = None) -> list[str]:
    """Простой и работа не идут одновременно (walk 08.12, myops F4): начало работы — «Начать» операции, группы резки
    или прогона станка — заканчивает открытый простой самого исполнителя (любого его задания) в этот момент, иначе
    одни минуты считались бы и простоем, и работой. Простой задания целиком (отметил мастер) не трогается — о нём
    только предупреждение. started — какая работа начата (для журнала). within — (задания, операции): кончается только
    простой, отмеченный на этих операциях (или на этих заданиях без операции); прогон станка не закрывает простой
    другого задания (решение координатора, ревью #1325). Возвращает предупреждения для экрана."""
    repository = getattr(uow, "downtimes", None)
    if repository is None:
        return []
    ended: list[str] = []
    stops: list[str] = []
    for item in repository.open_all():
        if item.equipment_id is not None:
            continue
        if item.operator_id == worker.id:
            if within is not None and not (item.operation_id in within[1] if item.operation_id is not None
                                           else item.task_id in within[0]):
                continue
            try:
                closed = item.close(now, actor.id, actor.name)
                repository.close(closed)
            except (DowntimeConflict, ProductionValidationError):
                continue  # закончили другим нажатием (или часы назад) — работа начинается всё равно
            uow.audit.add(AuditEvent(
                id=uuid4(), aggregate_id=item.task_id or item.id, event_type="production.downtime_ended",
                actor=actor, occurred_at=now,
                details={"downtime_id": str(item.id), "reason": item.reason.value, "comment": item.comment,
                         "operator_id": str(item.operator_id), "task_number": item.task_number,
                         "ended_by_work": started},
            ))
            where = " · ".join(part for part in (item.project, item.item, item.stage) if part)
            ended.append(f"Простой «{item.reason_name}» ({where}) закончен: начата работа.")
        elif item.operator_id is None and task_id is not None and item.task_id == task_id:
            stops.append(f"Задание {task_number} отмечено простоем целиком («{item.reason_name}») — закончить его может мастер.")
    return ended + stops


def start_work(command: StartWorkCommand, uow: ExecutionUnitOfWork, notes: list[str] | None = None) -> WorkSession:
    """«Начать работу». notes — сюда пишутся предупреждения для экрана (закончен простой исполнителя)."""
    notes = notes if notes is not None else []
    with uow:
        lock_reflow_projects(uow, (command.task_id,), command.now)
        worker = _worker(command)
        replayed = _replayed(command, WorkEvent.START, uow)
        if replayed is not None:
            return replayed
        if uow.work.current(worker.id) is not None:
            raise ProductionValidationError("Сначала завершите или отмените текущую работу")
        task, operation = _task_operation(command.task_id, command.operation_id, worker, uow)
        if getattr(uow, "cutting", None) is not None:
            uow.cutting.assert_standalone(operation.id)
        stages = input_stages(task, operation)
        takes_kit = operation.id == material_operation(task).id
        if not stages and command.box_numbers:
            # Операция без входов (начало ветки) начинается с комплекта, коробок других этапов она не берёт.
            raise ProductionValidationError(
                "Первая операция не берёт коробки предыдущего этапа" if takes_kit
                else f"Этап {operation.position} — начало ветки: коробки других этапов он не берёт",
            )
        if takes_kit:
            # SUPPLYMAP начинает первый этап без выданного комплекта; выданные партии — по желанию, для родословной.
            if command.materials and task.fulfillment_request_id is None:
                raise ProductionValidationError("Задание не связано с заявкой выдачи")
            if command.materials and uow.materials.request_status(task.fulfillment_request_id) not in (FulfillmentStatus.ISSUED, FulfillmentStatus.PARTLY_ISSUED, FulfillmentStatus.DONE):
                raise ProductionValidationError("Комплект по заявке ещё не выдан в производство")
            if len({item.fulfillment_line_id for item in command.materials}) != len(command.materials):
                raise ProductionValidationError("Одна позиция выдачи указана дважды")
            # line order = «Вернуть на склад» lock order (fulfillment lock_lines): no deadlock between the two
            for item in sorted(command.materials, key=lambda material: material.fulfillment_line_id):
                source = uow.materials.source(task.fulfillment_request_id, item.fulfillment_line_id)
                if source is None:
                    raise ProductionValidationError("Позиция выдачи не найдена")
                amount = Decimal(item.quantity)
                if not amount.is_finite() or amount <= 0 or amount > source.available:
                    raise ProductionValidationError("Недостаточно доступного остатка позиции выдачи")
        elif command.materials:
            raise ProductionValidationError("Складские партии берёт только первая операция")
        inputs: tuple[WorkInput, ...] = ()
        if stages:
            # prodWorkStart_: оператор вводит номера входных коробок; штуки берутся из них при сдаче.
            # Сетевой график: коробки — с любого этапа-входа операции, а не только с предыдущего номера.
            if not command.box_numbers:
                raise ProductionValidationError(f"Введи номера входных коробок с {stages_text(stages)}.")
            boxes = _input_boxes(command.box_numbers, task.item, tuple(stage.position for stage in stages), uow, task.id)
            missing = missing_stages(stages, boxes) if len(stages) > 1 else ()
            if missing:
                # Сборка из нескольких полуфабрикатов начинается, только когда есть коробки каждого входа.
                raise ProductionValidationError(
                    f"Нет входных коробок с {stages_text(missing, named=True)}: "
                    "операция собирается из полуфабрикатов всех входящих этапов.",
                )
            inputs = tuple(WorkInput(box.id, box.available) for box in boxes)
        notes.extend(end_own_downtime(uow, worker, command.actor, command.now, task_id=task.id, task_number=task.number,
                                      started=str(task.id)))
        session = WorkSession.start(task.id, operation.id, worker.id, command.now)
        if getattr(uow, "cutting", None) is not None:
            uow.cutting.freeze(operation.id, command.now)
        uow.work.save(session)
        uow.work.add_inputs(session.id, inputs)
        uow.work.add_material_inputs(session.id, command.materials)
        _audit(session.id, "production.work_started", command.actor, command.now, {
            "task_id": str(task.id), "operation_id": str(operation.id),
            "inputs": [str(item.box_id) for item in inputs],
            "materials": {str(item.fulfillment_line_id): str(item.quantity) for item in command.materials},
        }, uow, worker)
        _log(uow, command, session, WorkEvent.START, task, operation)
        if command.card_versions is not None:
            # Версия шаблона, по которой начали (владелец 17.10): только первое начало, дальше запись не меняется.
            uow.work.record_card_versions(operation.id, command.card_versions)
        # «Взял»: окно доли начинается сейчас, работа после неё сдвигается или подтягивается.
        record_fact(
            uow, task_id=task.id, operation_id=operation.id, operator_id=worker.id,
            actor=command.actor, now=command.now, started=True,
        )
        uow.commit()
        return session


def _session(command: SessionCommand, uow: ExecutionUnitOfWork) -> WorkSession:
    session = uow.work.get(command.session_id)
    if session is None:
        raise KeyError(f"Work session not found: {command.session_id}")
    if getattr(uow, "cutting", None) is not None and uow.cutting.for_session(session.id):
        raise ProductionValidationError("Работа относится к группе резки — используйте карточку группы")
    if session.operator_id != _worker(command).id:
        raise ProductionValidationError("Работа принадлежит другому оператору")
    return session


def _session_task(session: WorkSession, uow: ExecutionUnitOfWork) -> tuple[ProductionTask, ProductionOperation]:
    task = uow.production.get(session.task_id)
    if task is None:
        raise KeyError(f"Production task not found: {session.task_id}")
    return task, task.operation(session.operation_id)


def _session_step(command: SessionCommand, uow: ExecutionUnitOfWork, event: WorkEvent, audit_type: str) -> WorkSession:
    """Пауза / продолжить: сессия исполнителя, строка журнала времени, запись в журнал действий."""
    with uow:
        replayed = _replayed(command, event, uow, command.session_id)
        if replayed is not None:
            return replayed
        current = _session(command, uow)
        session = current.pause(command.now) if event is WorkEvent.PAUSE else current.resume(command.now)
        uow.work.save(session)
        task, operation = _session_task(session, uow)
        _log(uow, command, session, event, task, operation)
        _audit(session.id, audit_type, command.actor, command.now, {}, uow, _worker(command))
        uow.commit()
        return session


def pause_work(command: SessionCommand, uow: ExecutionUnitOfWork) -> WorkSession:
    return _session_step(command, uow, WorkEvent.PAUSE, "production.work_paused")


def resume_work(command: SessionCommand, uow: ExecutionUnitOfWork) -> WorkSession:
    return _session_step(command, uow, WorkEvent.RESUME, "production.work_resumed")


def cancel_work(command: SessionCommand, uow: ExecutionUnitOfWork) -> WorkSession:
    with uow:
        replayed = _replayed(command, WorkEvent.CANCEL, uow, command.session_id)
        if replayed is not None:
            return replayed
        session = _session(command, uow)
        # prodWorkToggle_ drop: входные коробки при начале не резервируются, отменять нечего.
        uow.production.lock_projects((session.task_id,))
        cancelled = session.cancel()
        uow.work.save(cancelled)
        task, operation = _session_task(session, uow)
        _log(uow, command, cancelled, WorkEvent.CANCEL, task, operation)
        _audit(cancelled.id, "production.work_cancelled", command.actor, command.now, {}, uow, _worker(command))
        release_fact(uow, task_id=session.task_id, operation_id=session.operation_id, operator_id=session.operator_id, now=command.now)
        uow.commit()
        return cancelled


def submit_work(command: SubmitWorkCommand, uow: ExecutionUnitOfWork) -> tuple[WorkSession, ProductionBox, ProductionOutput, DefectRecord | None]:
    return submit_and_continue(command, uow)[:4]


def _continue_key(command) -> str | None:
    key = str(command.idempotency_key or "").strip()
    return f"{key}:continue" if key else None


def submit_and_continue(command: SubmitWorkCommand, uow: ExecutionUnitOfWork) -> tuple[WorkSession, ProductionBox, ProductionOutput, DefectRecord | None, WorkSession | None]:
    """Сдача; с `continue_work` — и новая работа той же операции (None — продолжать нечего: этап или коробки кончились)."""
    with uow:
        worker = _worker(command)
        replayed = _replayed(command, WorkEvent.FINISH, uow, command.session_id)
        if replayed is not None:
            output = uow.outputs.for_session(replayed.id)
            box = uow.boxes.get(output.output_box_id) if output is not None else None
            if output is None or box is None:
                raise ConcurrentProductionUpdate("Сдача по этому ключу не найдена — обновите страницу")
            entry = uow.work_log.by_key(key) if (key := _continue_key(command)) else None
            continued = uow.work.get(entry.session_id) if entry is not None else None
            return replayed, box, output, uow.defects.active_for_outputs((output.id,)), continued
        session = _session(command, uow)
        if session.status not in (WorkStatus.ACTIVE, WorkStatus.PAUSED):
            # Повтор сдачи с другим ключом (галочку «Продолжаю…» переключили после потерянного ответа): работа уже
            # сдана — отдаём ту сдачу, до того как сдача взяла бы номер коробки (в PostgreSQL — дыра в номерах).
            return _handed_in(command, session, worker, uow)
        lock_reflow_projects(uow, (session.task_id,), command.now)
        task, operation = _task_operation(session.task_id, session.operation_id, worker, uow)
        done = uow.outputs.total_for_operation(operation.id)
        mine = sum((
            _made(item) for item in uow.outputs.active_for_tasks((task.id,))
            if item.operation_id == operation.id and item.operator_id == worker.id
        ), Decimal(0))
        closing = closing_boxes(command.close_full_boxes, task, command.now, uow)
        result = record_work_output(command, uow, session, task, operation,
                                    materials=tuple(uow.work.material_inputs(session.id)))
        continued = None
        if command.continue_work:
            handed = Decimal(command.good_quantity) + Decimal(command.defect_quantity)
            continued = _continue_work(command, uow, session, task, operation, done=done + handed, mine=mine + handed)
        finished, box, output, defect = result
        box = closing(box)
        uow.commit()
        return finished, box, output, defect, continued


def _handed_in(command: SubmitWorkCommand, session: WorkSession, worker: Actor, uow: ExecutionUnitOfWork):
    """Закрытая работа: повтор её сдачи — только с теми же числами (годные, брак и характер брака); тогда — та сдача
    (коробка, брак) и работа, начатая этой сдачей, если она идёт. Другие числа — не повтор, а новая сдача из устаревшего
    окна (второй планшет): отказ, ничего не записано."""
    output = uow.outputs.for_session(session.id)
    box = uow.boxes.get(output.output_box_id) if output is not None else None
    if output is None or box is None:
        raise ProductionValidationError("Работа уже закончена без сдачи — обновите страницу")
    defect = uow.defects.active_for_outputs((output.id,))
    character = str(command.defect_character or "").strip()
    same = (Decimal(command.good_quantity) == output.good_quantity and Decimal(command.defect_quantity) == output.defect_quantity
            and (not character or defect is None or defect.character == character))
    if not same:
        raise ProductionValidationError(
            f"Работа уже сдана: {_count(output.good_quantity + output.defect_quantity)} шт в коробке {box.code or box.number} — обновите страницу",
        )
    # Продолженная этой сдачей работа начата в тот же момент, что закончена сдача (одна транзакция).
    current = uow.work.current(worker.id)
    continued = current if (current is not None and current.task_id == session.task_id and current.operation_id == session.operation_id
                            and current.started_at == output.finished_at) else None
    return session, box, output, defect, continued


def _continue_work(command: SubmitWorkCommand, uow: ExecutionUnitOfWork, session: WorkSession, task: ProductionTask,
                   operation: ProductionOperation, *, done: Decimal, mine: Decimal) -> WorkSession | None:
    """«Продолжаю эту работу»: новая работа той же операции с входными коробками сданной, в которых ещё есть штуки.
    Не начинается, если этап сдан целиком, своя доля сдана или во входных коробках ничего не осталось. Складские
    партии первой операции не переносятся: их расход уже записан этой сдачей (вторая сдача записала бы его ещё раз)."""
    worker = _worker(command)
    if done >= operation_quantity(task, operation):
        return None
    share = operation.share_of(worker.id)
    if share is not None and share.quantity is not None and mine / unit_factor(task, operation) >= share.quantity:
        return None
    stages = input_stages(task, operation)
    inputs: tuple[WorkInput, ...] = ()
    if stages:
        positions = tuple(stage.position for stage in stages)
        boxes = [box for item in uow.work.inputs(session.id) if (box := uow.boxes.get(item.box_id)) is not None
                 and box.available > 0 and not box.input_error(item=task.item, previous_position=positions, task_id=task.id)]
        if not boxes or (len(stages) > 1 and missing_stages(stages, boxes)):
            return None
        inputs = tuple(WorkInput(box.id, box.available) for box in boxes)
    # Как start_work: операция группы резки начинается только с карточки группы. Отказ не откатывает саму сдачу —
    # просто не продолжаем (проверка до любой записи новой работы).
    if getattr(uow, "cutting", None) is not None:
        try:
            uow.cutting.assert_standalone(operation.id)
        except ProductionValidationError:
            return None
    started = WorkSession.start(task.id, operation.id, worker.id, command.now)
    if getattr(uow, "cutting", None) is not None:
        uow.cutting.freeze(operation.id, command.now)
    uow.work.save(started)
    uow.work.add_inputs(started.id, inputs)
    _audit(started.id, "production.work_started", command.actor, command.now, {
        "task_id": str(task.id), "operation_id": str(operation.id),
        "inputs": [str(item.box_id) for item in inputs], "materials": {}, "continued_from": str(session.id),
    }, uow, worker)
    _log(uow, replace(command, idempotency_key=_continue_key(command)), started, WorkEvent.START, task, operation)
    # Как start_work: «взял». Доля уже взята первым «Начать» — record_fact её не двигает (окно доли идёт с того начала),
    # вызов оставлен для одинакового пути с start_work (бригада без плана, будущие правила «взял»).
    record_fact(uow, task_id=task.id, operation_id=operation.id, operator_id=worker.id,
                actor=command.actor, now=command.now, started=True)
    return started


def record_work_output(command, uow, session, task, operation, *, materials=(), close_session=True, running=None):
    """Write one PF output inside the caller transaction; group work keeps its single session open."""
    worker = _worker(command)
    good = Decimal(command.good_quantity)
    defect = Decimal(command.defect_quantity)
    check_pieces(operation, good, defect)
    done = uow.outputs.total_for_operation(operation.id)
    mine = sum((
        _made(item) for item in uow.outputs.active_for_tasks((task.id,))
        if item.operation_id == operation.id and item.operator_id == worker.id
    ), Decimal(0))
    # Сетевой график: операция сдаёт тираж × штук её полуфабриката на изделие (в цепочке — тираж).
    factor = unit_factor(task, operation)
    required = operation_quantity(task, operation)
    if done + good + defect > required:
        left = max(Decimal(0), required - done)
        raise ProductionValidationError(
            f"Больше, чем в задании: уже сдано {_count(done)} из {_count(required)}, осталось {_count(left)}.",
        )
    inputs: tuple[WorkInput, ...] = ()
    stages = input_stages(task, operation)
    positions = tuple(stage.position for stage in stages)
    if stages:
        # prodWorkSubmit_: входные проверяем ещё раз — пока шла работа, коробку мог забрать напарник;
        # годные + брак берутся из них по порядку ввода (prodPick_) — с каждого входа × его штук на одну.
        sources = []
        for item in uow.work.inputs(session.id):
            box = uow.boxes.get(item.box_id)
            if box is None:
                raise ProductionValidationError("Входная коробка исчезла")
            error = box.input_error(item=task.item, previous_position=positions, task_id=task.id)
            if error:
                raise ProductionValidationError(error)
            sources.append(box)
        inputs = take_inputs(stages, sources, good + defect, over_inputs=bool(getattr(command, "over_inputs", False)))
    # Штуки выхода без входной коробки (сдача сверх коробок с подтверждением) — в журнал, мастер увидит на карточке.
    unbacked = unbacked_inputs(stages, inputs, {}, good + defect) if stages else Decimal(0)
    output_box = ProductionBox.submitted(
        task_id=task.id, operation_id=operation.id, item=task.item,
        operation_position=operation.position, operator_id=worker.id,
        number=uow.boxes.reserve_number(), good=good, actor=worker.name, now=command.now,
        code=uow.boxes.reserve_code(project=task.project, item=task.item, operator_id=worker.id, day=shop_day(command.now)),
    )
    running = session.running_seconds(command.now) if running is None else running
    completed = session.complete(command.now)
    output = ProductionOutput(
        id=uuid4(), session_id=session.id if close_session else None, task_id=task.id,
        operation_id=operation.id, operator_id=worker.id,
        started_at=session.started_at if close_session else command.now, finished_at=command.now,
        pause_seconds=completed.pause_seconds if close_session else 0, good_quantity=good,
        defect_quantity=defect, output_box_id=output_box.id,
    )
    defect_record = None
    if defect > 0:
        defect_record = DefectRecord.create(
            number=uow.defects.reserve_number(), output_id=output.id,
            source_box_id=output_box.id, task_id=task.id,
            operation_id=operation.id, operator_id=worker.id,
            quantity=defect, character=command.defect_character,
            description=command.defect_description, created_at=command.now,
        )
    for item in inputs:
        source = uow.boxes.get(item.box_id)
        if source is None:
            raise ProductionValidationError("Входная коробка исчезла")
        uow.boxes.save(source.reserve(
            item.quantity, item=task.item, previous_position=positions,
        ).consume(item.quantity))
        uow.consumption.add(ConsumptionEdge(
            id=uuid4(), source_box_id=item.box_id, target_box_id=output_box.id,
            quantity=item.quantity, output_id=output.id,
        ))
    if task.fulfillment_request_id is not None:
        for item in materials:
            source = uow.materials.source(task.fulfillment_request_id, item.fulfillment_line_id)
            if source is None:
                raise ProductionValidationError("Позиция выдачи исчезла")
            uow.materials.add_consumption(MaterialConsumption(
                id=uuid4(), fulfillment_line_id=item.fulfillment_line_id,
                target_box_id=output_box.id, quantity=item.quantity,
                output_id=output.id, grn=source.grn, package=source.package,
            ))
    uow.boxes.save(output_box)
    if close_session:
        uow.work.save(completed)
    uow.outputs.add(output)
    if defect_record is not None:
        uow.defects.save(defect_record)
    _audit(output.id, "production.output_recorded", command.actor, command.now, {
        "task_id": str(task.id), "operation_id": str(operation.id),
        "good": str(good), "defect": str(defect), "box_id": str(output_box.id),
        "inputs": {str(item.box_id): _count(item.quantity) for item in inputs},
        "unbacked": _count(unbacked), "over_inputs": bool(getattr(command, "over_inputs", False)),
    }, uow, worker)
    # Сдача в журнал времени: факт сессии без пауз и норма на сданные штуки (подготовка — в первой сдаче).
    _log(
        uow, command, completed, WorkEvent.FINISH, task, operation, good=good, defect=defect, running=running,
        earned=earned_norm_seconds(operation.seconds_per_unit, operation.setup_seconds, good + defect, first=mine == 0),
    )
    # Сдал свои штуки — «закончил»: окно доли кончается сейчас; не всё — конец по оставшимся штукам.
    # План считает штуки в изделиях задания: полуфабрикат «2 на одну» переводится в изделия.
    record_fact(
        uow, task_id=task.id, operation_id=operation.id, operator_id=worker.id,
        actor=command.actor, now=command.now,
        mine=(mine + good + defect) / factor, total=(done + good + defect) / factor,
    )
    return completed, output_box, output, defect_record


@dataclass(frozen=True)
class ManualOutputCommand:
    """Ввод готовых мастером (владелец, 20.10.2026: «люди уже начали работать и сделали какое-то кол-во — нужен ручной
    ввод и отбития готовых»): штуки, сделанные мимо терминала, без сессии и без времени работы."""
    task_id: UUID
    operation_id: UUID
    good_quantity: Decimal
    actor: Actor
    now: datetime
    # Монтажник, чьи это штуки (назначен на этап); None — без исполнителя, запись мастера.
    performer: Actor | None = field(default=None, kw_only=True)
    # Входов в учёте не хватает — этапы-входы «отбиваются готовыми» на нехватку (по цепочке вверх), запись мастера.
    fill_inputs: bool = field(default=False, kw_only=True)
    close_full_boxes: BoxCloser | None = field(default=None, kw_only=True)


def _manual_sources(task: ProductionTask, positions: tuple[int, ...], uow: ExecutionUnitOfWork) -> list[ProductionBox]:
    """Коробки этапов-входов задания, которые можно взять, — старые первыми."""
    boxes = [
        box for box in uow.boxes.list(task_id=task.id, limit=10_000)
        if box.operation_position in positions and not box.input_error(item=task.item, previous_position=positions, task_id=task.id)
    ]
    return sorted(boxes, key=lambda box: (box.created_at, box.number or ""))


def _close_open_work(
    task: ProductionTask, operation: ProductionOperation, operator_ids: Sequence[UUID],
    command: ManualOutputCommand, uow: ExecutionUnitOfWork, closed: list[str],
) -> None:
    """Открытая работа этапа, которую закрыл ввод готовых (владелец 20.10: «удали из активных»), отменяется, как
    «Отменить» на терминале: в журнале времени — отмена, «взял» без своих штук снимается."""
    for operator_id in dict.fromkeys(operator_ids):
        session = uow.work.current(operator_id)
        if session is None or session.task_id != task.id or session.operation_id != operation.id:
            continue
        operator = uow.operators.get(operator_id)
        performer = Actor(id=operator_id, name=operator.name if operator else "?", department=operator.department if operator else "")
        step = SessionCommand(session_id=session.id, actor=command.actor, now=command.now, performer=performer)
        cancelled = session.cancel()
        uow.work.save(cancelled)
        _log(uow, step, cancelled, WorkEvent.CANCEL, task, operation)
        _audit(cancelled.id, "production.work_cancelled", command.actor, command.now, {"reason": "ввод готовых"}, uow, performer)
        release_fact(uow, task_id=task.id, operation_id=operation.id, operator_id=operator_id, now=command.now)
        closed.append(f"{performer.name} (этап {operation.position})")


def _enter_output(
    task: ProductionTask, operation: ProductionOperation, worker: Actor, good: Decimal,
    command: ManualOutputCommand, uow: ExecutionUnitOfWork, filled: list[ProductionBox], closed: list[str],
    moved: list[str] | None = None,
) -> tuple[ProductionBox, ProductionOutput]:
    if getattr(uow, "cutting", None) is not None:
        uow.cutting.assert_standalone(operation.id)
    check_pieces(operation, good)  # и отбитый вход: у штучной операции — только целые штуки
    done = uow.outputs.total_for_operation(operation.id)
    required = operation_quantity(task, operation)
    label = f"Этап {operation.position} «{stage_name(operation.stage)}»"
    if done + good > required:
        left = max(Decimal(0), required - done)
        raise ProductionValidationError(
            f"{label}: уже сдано {_count(done)} из {_count(required)}, осталось {_count(left)}.",
        )
    stages = input_stages(task, operation)
    positions = tuple(stage.position for stage in stages)
    sources = _manual_sources(task, positions, uow) if stages else []
    short = []
    for stage in stages:
        have = sum((box.available for box in sources if box.operation_position == stage.position), Decimal(0))
        need = good * stage.per_unit
        if have >= need:
            continue
        if not command.fill_inputs:
            short.append(f"{stage.label} — есть {_count(have)}, нужно {_count(need)}")
            continue
        # Отбиваются целые штуки (обход 08.12, F06): «на одну» 0,5 давало «этап 1 — 1.5 шт». Недостача — вверх до целого:
        # нужное этапа-входа тоже целое вверх (`required_units`), поэтому целая штука помещается в его остаток, а не
        # поместилась — отказ «уже сдано N из M» (ревью #1344: дробь больше не пишется).
        source = task.operation(stage.operation_id)
        fill = need - have
        if source.output_unit == PIECES:
            fill = fill.to_integral_value(rounding=ROUND_CEILING)
        box, _ = _enter_output(task, source, command.actor, fill, command, uow, filled, closed, moved)
        filled.append(box)
        sources.append(box)
    if short:
        raise ProductionValidationError(
            f"{label}: в учёте не хватает полуфабрикатов: {'; '.join(short)}. "
            "Введите готовые на этих этапах или отметьте «Пропущенные этапы-входы отбить готовыми».",
        )
    inputs = take_inputs(stages, sources, good) if stages else ()
    output_box = ProductionBox.submitted(
        task_id=task.id, operation_id=operation.id, item=task.item,
        operation_position=operation.position, operator_id=worker.id,
        number=uow.boxes.reserve_number(), good=good, actor=worker.name, now=command.now,
        code=uow.boxes.reserve_code(project=task.project, item=task.item, operator_id=worker.id, day=shop_day(command.now)),
    )
    output = ProductionOutput(
        id=uuid4(), session_id=None, task_id=task.id,
        operation_id=operation.id, operator_id=worker.id,
        started_at=command.now, finished_at=command.now, pause_seconds=0,
        good_quantity=good, defect_quantity=Decimal(0), output_box_id=output_box.id,
    )
    uow.boxes.save(output_box)
    uow.outputs.add(output)
    for item in inputs:
        source = uow.boxes.get(item.box_id)
        if source is None:
            raise ProductionValidationError("Входная коробка исчезла")
        uow.boxes.save(source.reserve(item.quantity, item=task.item, previous_position=positions).consume(item.quantity))
        uow.consumption.add(ConsumptionEdge(
            id=uuid4(), source_box_id=item.box_id, target_box_id=output_box.id,
            quantity=item.quantity, output_id=output.id,
        ))
    _audit(output.id, "production.output_entered", command.actor, command.now, {
        "task_id": str(task.id), "operation_id": str(operation.id), "good": str(good),
        "box_id": str(output_box.id), "manual": True,
    }, uow, worker)
    # Штуки монтажника двигают его план, как сдача с терминала (без доли — плана нет, record_fact ничего не делает).
    factor = unit_factor(task, operation)
    mine = sum((
        _made(item) for item in uow.outputs.active_for_tasks((task.id,))
        if item.operation_id == operation.id and item.operator_id == worker.id
    ), Decimal(0))
    lines = record_fact(
        uow, task_id=task.id, operation_id=operation.id, operator_id=worker.id,
        actor=command.actor, now=command.now, mine=mine / factor, total=(done + good) / factor,
    )
    if moved is not None:
        moved.extend(line for line in lines if line not in moved)
    # Штуки монтажника записаны — его открытая работа по этапу закрывается; этап сдан целиком — у всех на нём.
    _close_open_work(task, operation, operation.operator_ids if done + good >= required else (worker.id,), command, uow, closed)
    return output_box, output


def record_manual_output(
    command: ManualOutputCommand, uow: ExecutionUnitOfWork, moved: list[str] | None = None,
) -> tuple[ProductionBox, ProductionOutput, tuple[ProductionBox, ...], tuple[str, ...]]:
    """Готовые штуки этапа без терминала: коробка сданных, входы — из коробок этапов-входов задания (старые первыми).
    Журнал времени не пишется: времени работы нет, «факт / норма» монтажника эти штуки не трогают. Ошибся —
    коробку возвращают и исправляют, как любую сдачу. Открытая работа, которую закрыли эти штуки, отменяется.
    Возвращает коробку, запись, коробки отбитых входов и чья открытая работа снята; в moved (если передан) —
    строки «Сдвинуто: …» о работе, которую переставил остаток доли (обход 17.12, PROD-17)."""
    with uow:
        result = enter_manual_output(command, uow, moved)
        uow.commit()
        return result


def enter_manual_output(
    command: ManualOutputCommand, uow: ExecutionUnitOfWork, moved: list[str] | None = None,
) -> tuple[ProductionBox, ProductionOutput, tuple[ProductionBox, ...], tuple[str, ...]]:
    """Ввод готовых внутри открытой единицы работы, без коммита: тот же путь для «Уже сделано» по заданию и по КБ
    без задания на доске мастера (задание создаётся там же, одной транзакцией — board.record_board_output)."""
    lock_reflow_projects(uow, (command.task_id,), command.now)
    task = uow.production.get(command.task_id)
    if task is None:
        raise KeyError(f"Production task not found: {command.task_id}")
    if task.status is not ProductionStatus.RUNNING:
        raise ProductionValidationError(f"Задание {task.number} не в работе — готовые не вводятся")
    if task.handed_to:
        raise ProductionValidationError(f"Задание {task.number} отдано в {task.handed_to} — там «Сдано N шт»")
    operation = task.operation(command.operation_id)
    if command.performer is not None and command.performer.id not in operation.operator_ids:
        raise ProductionValidationError(f"{command.performer.name} не назначен(а) на этот этап")
    good = Decimal(command.good_quantity)
    if not good.is_finite() or good <= 0 or (operation.output_unit == PIECES and good != good.to_integral_value()):
        raise ProductionValidationError("Готовых — целое число штук больше нуля")
    filled: list[ProductionBox] = []
    closed: list[str] = []
    closing = closing_boxes(command.close_full_boxes, task, command.now, uow)
    box, output = _enter_output(task, operation, _worker(command), good, command, uow, filled, closed, moved)
    return closing(box), output, tuple(filled), tuple(closed)


def confirm_box(command: BoxCommand, uow: ExecutionUnitOfWork) -> ProductionBox:
    """Подтверждение мастером — до 13.10.2026, без маршрута API: подтверждает ОТК (quality.inspect_box), а коробки
    остальных операций годятся на вход сразу после сдачи. Остаётся ради старых событий журнала и их отката."""
    with uow:
        box = _box(command, uow)
        updated = box.confirm(command.actor.name, command.now)
        uow.boxes.save(updated)
        _audit(box.id, "production.box_confirmed", command.actor, command.now, {"number": box.number}, uow)
        uow.commit()
        return updated


def return_box(command: ReturnBoxCommand, uow: ExecutionUnitOfWork) -> ProductionBox:
    """«Вернуть…» — действие ОТК (владелец, 13.10.2026): сданная коробка, из которой ещё ничего не брали и которую ОТК
    не принимал, уходит монтажнику на исправление; после «Исправить» она снова «Закрыта оператором» (коробка последней
    операции — снова в очереди ОТК). Взятую на вход или принятую ОТК вернуть нельзя (`return_to_operator`); коробку, чьё место
    в очереди ОТК нужно принятым или проверяемым изделиям, — тоже (`qc_items.hand_in_hold`). Под замком задания, как решения ОТК."""
    with uow:
        uow.production.lock(_box(command, uow).task_id)
        box = _box(command, uow, fresh=True)
        if uow.qc.by_box(box.id) is not None:
            raise ProductionValidationError("Коробка уже принята ОТК — вернуть её нельзя")
        # Коробка R «Сдать после доработки» брака коробки (`qc_pieces`): сдач у неё нет — «Исправить» её не исправит,
        # она застряла бы «Возвращена»; ошибочную сдачу отменяет «Отменить сдачу после доработки».
        from .qc_pieces import journal_box_refusal

        if refusal := journal_box_refusal(uow, box):
            raise ProductionValidationError(refusal)
        updated = box.return_to_operator(command.reason)
        from .qc_items import hand_in_hold

        if hold := hand_in_hold(uow, uow.production.get(box.task_id), box, command.etk_unread):
            raise ProductionValidationError(f"Коробку {box.code or box.number} не вернуть: {hold}")
        uow.boxes.save(updated)
        _audit(box.id, "production.box_returned", command.actor, command.now, {
            "number": box.number, "reason": str(command.reason or "").strip(),
        }, uow)
        uow.commit()
        return updated


def correct_box(command: CorrectBoxCommand, uow: ExecutionUnitOfWork) -> tuple[ProductionBox, ProductionOutput, DefectRecord | None]:
    """SUPPLYMAP `prodWorkFix_`: a new output replaces one output of a returned box.

    The box quantity is replaced, not topped up; the difference in pieces is taken from or given back to
    the same input boxes; the replaced output stays on record but drops out of every sum.
    The box is back in the ОТК queue: items already decided take their places now (`qc_items.full_box_closing`).
    """
    with uow:
        uow.production.lock(_box(command, uow).task_id)
        box = _box(command, uow, fresh=True)
        replaced = uow.outputs.get(command.output_id)
        if replaced is None or replaced.output_box_id != box.id:
            raise ProductionValidationError("Запись выработки не относится к этой коробке")
        if uow.outputs.is_superseded(replaced.id):
            raise ProductionValidationError("Запись выработки уже исправлена — исправляйте последнюю")
        good = Decimal(command.good_quantity)
        defect = Decimal(command.defect_quantity)
        worker = _worker(command)
        corrected_box = box.correct(
            replaced_good=replaced.good_quantity, good=good,
            operator_id=worker.id, actor=worker.name, now=command.now,
        )
        task, operation = _task_operation(box.task_id, box.operation_id, worker, uow)
        closing = closing_boxes(command.close_full_boxes, task, command.now, uow)
        check_pieces(operation, good, defect)
        lineage = uow.outputs.lineage(replaced.id)
        rework_of = replaced.rework_of_defect_id
        if rework_of is not None:
            _check_rework_correction(rework_of, replaced.good_quantity, good, defect, uow)
            replaced_total = Decimal(0)  # сдача после доработки — штуки из брака, в «сделано» операции не входила
        else:
            if defect != replaced.defect_quantity:
                _refuse_reworked_defect(lineage, uow)
            replaced_total = replaced.good_quantity + replaced.defect_quantity
        done = uow.outputs.total_for_operation(operation.id) - replaced_total
        required = operation_quantity(task, operation)
        if rework_of is None and done + good + defect > required:
            left = max(Decimal(0), required - done)
            raise ProductionValidationError(
                f"Больше, чем в задании: уже сдано {_count(done)} из {_count(required)}, осталось {_count(left)}.",
            )
        output = ProductionOutput(
            id=uuid4(), session_id=None, task_id=task.id,
            operation_id=operation.id, operator_id=worker.id,
            started_at=command.now, finished_at=command.now, pause_seconds=0,
            good_quantity=good, defect_quantity=defect, output_box_id=box.id,
            correction_of_id=replaced.id, rework_of_defect_id=rework_of,
        )
        # Added first so every row below that references it flushes after it.
        uow.outputs.add(output)
        delta = good + defect - replaced_total
        moves: tuple[WorkInput, ...] = ()
        taken: tuple[WorkInput, ...] = ()
        # Сдача после доработки входов не брала — исправление их тоже не трогает.
        stages = input_stages(task, operation) if rework_of is None else ()
        if stages and delta != 0:
            # Разница в штуках выхода — с каждого входа × его штук на одну, из тех же коробок.
            taken = tuple(uow.consumption.net_into(box.id, lineage))
            known = {item.box_id: source for item in taken if (source := uow.boxes.get(item.box_id)) is not None}
            moves = correction_moves(stages, taken, known, delta, before=replaced_total, over_inputs=command.over_inputs)
            for item in moves:
                source = uow.boxes.get(item.box_id)
                if source is None:
                    raise ProductionValidationError("Входная коробка исчезла")
                if delta > 0:
                    moved = source.reserve(
                        item.quantity, item=task.item, previous_position=tuple(stage.position for stage in stages),
                    ).consume(item.quantity)
                else:
                    moved = source.give_back(item.quantity)
                uow.boxes.save(moved)
                uow.consumption.add(ConsumptionEdge(
                    id=uuid4(), source_box_id=item.box_id, target_box_id=box.id,
                    quantity=item.quantity if delta > 0 else -item.quantity, output_id=output.id,
                ))
        defect_record = None
        if defect != replaced.defect_quantity:
            previous_defect = uow.defects.active_for_outputs(lineage)
            if defect > 0:
                defect_record = DefectRecord.create(
                    number=uow.defects.reserve_number(), output_id=output.id,
                    source_box_id=box.id, task_id=task.id,
                    operation_id=operation.id, operator_id=worker.id,
                    quantity=defect, character=command.defect_character,
                    description=command.defect_description, created_at=command.now,
                )
                uow.defects.save(defect_record)
            if previous_defect is not None:
                uow.defects.save(previous_defect.mark_replaced(output.id))
        uow.boxes.save(corrected_box)
        _audit(box.id, "production.box_corrected", command.actor, command.now, {
            "number": box.number, "replaced_output_id": str(replaced.id), "output_id": str(output.id),
            "good": [str(replaced.good_quantity), str(good)],
            "defect": [str(replaced.defect_quantity), str(defect)],
            "inputs": {str(item.box_id): str(item.quantity if delta > 0 else -item.quantity) for item in moves},
            # Штук выхода без входной коробки после исправления (сдача сверх коробок): мастер увидит на карточке.
            # Входы не трогали (штуки те же или нет входов) — не считали: None.
            "unbacked": _count(unbacked_inputs(stages, (*taken, *(WorkInput(item.box_id, item.quantity if delta > 0 else -item.quantity) for item in moves)),
                                            {}, good + defect)) if stages and delta != 0 else None,
            "over_inputs": command.over_inputs,
            "defect_number": defect_record.number if defect_record else None,
        }, uow, worker)
        corrected_box = closing(corrected_box)
        uow.commit()
        return corrected_box, output, defect_record


def closing_boxes(closer: BoxCloser | None, task: ProductionTask | None, now: datetime, uow) -> Callable[[ProductionBox], ProductionBox]:
    """Сдача даст места в очереди ОТК: полные коробки решённых изделий закроются. Звать под замком, до записи; вернувшееся —
    после записи коробки: → коробка, как она стала."""
    close = closer(uow, task) if closer is not None and task is not None else None
    return lambda box: (uow.boxes.fresh(box.id) or box) if close is not None and close(now, CLOSED_BY_HAND_IN) else box


def _box(command: BoxCommand, uow: ExecutionUnitOfWork, *, fresh: bool = False) -> ProductionBox:
    """`fresh` — значения после замка задания, а не прочитанные до него (`inspect_box_in_transaction`)."""
    box = (getattr(uow.boxes, "fresh", uow.boxes.get) if fresh else uow.boxes.get)(command.box_id)
    if box is None:
        raise KeyError(f"Production box not found: {command.box_id}")
    if box.version != command.expected_version:
        raise ProductionValidationError("Коробка изменилась после загрузки формы")
    return box


def handoff_box(command: HandoffBoxCommand, uow: ExecutionUnitOfWork) -> tuple[ProductionBox, FinishedGood, FinishedGoodsReceipt]:
    with uow:
        box = _box(command, uow)
        if uow.finished_goods_receipts.by_box(box.id) is not None:
            raise ProductionValidationError("Коробка уже сдана на склад готовой продукции")
        task = uow.production.get(box.task_id)
        if task is None:
            raise KeyError(f"Production task not found: {box.task_id}")
        # Сетевой график: изделие выходит из финальной операции (её полуфабрикат не берёт никто), а не из max номера.
        if box.operation_id != task.final_operation.id:
            raise ProductionValidationError("На склад ГП сдаётся только последняя операция маршрута")
        inspection = uow.qc.by_box(box.id)
        if inspection is None:
            raise ProductionValidationError("Перед сдачей на склад ГП коробку должен принять ОТК")
        good = uow.goods.get(command.finished_good_id)
        if good is None:
            raise KeyError(f"Finished good not found: {command.finished_good_id}")
        task_item = task.item.upper().replace(" ", "")
        good_item = good.item_index.upper().replace(" ", "")
        if task.project != good.project or not (
            task_item == good_item or task_item.endswith(f".{good_item}") or task_item.endswith(f"-{good_item}")
        ):
            raise ProductionValidationError("Коробка не соответствует позиции готовой продукции")
        quantity = box.available
        from app.workflows.finished_goods import accept_into_stock, ConcurrentShippingUpdate
        try:
            updated_good = accept_into_stock(uow, good, quantity, received_at=command.now.date(),
                actor=command.actor, now=command.now, id_seed=box.id,
                reason=f"Коробка {box.number or box.id}; ОТК {inspection.id}")
        except ShippingValidationError as error:
            raise ProductionValidationError(str(error)) from error
        except ConcurrentShippingUpdate as error:
            raise ConcurrentProductionUpdate(str(error)) from error
        updated_box = box.handoff()
        act = next(item for item in uow.goods.acts([good.id])[good.id]
                   if item.move_id == uuid5(box.id, f"{good.id}:accept:production"))
        grn = act.grn
        receipt = FinishedGoodsReceipt(
            id=uuid4(), source_box_id=box.id, finished_good_id=good.id,
            grn=grn, quantity=quantity, received_at=command.now,
        )
        uow.boxes.save(updated_box)
        uow.finished_goods_receipts.add(receipt)
        uow.serials.mark_handed(box.id, grn)
        _audit(box.id, "production.box_handed_to_finished_goods", command.actor, command.now, {
            "finished_good_id": str(good.id), "grn": grn, "quantity": str(quantity),
        }, uow)
        uow.commit()
        return updated_box, updated_good, receipt


def _check_rework_correction(defect_id: UUID, replaced_good: Decimal, good: Decimal, defect: Decimal, uow) -> None:
    """Исправление сдачи после доработки: только годные и не больше, чем по браку ещё можно доработать. Решение по браку
    уже не «Доработка» («Списать остаток доработки» — «Списание», ревью #1362 п. 1) — только вниз: списанные штуки в
    годные не возвращаются, акт остаётся верным."""
    if defect != 0:
        raise ProductionValidationError("В сдаче после доработки брака нет — новый брак сдайте обычной сдачей")
    record = uow.defects.get(defect_id)
    if record is None:
        raise KeyError(f"Production defect not found: {defect_id}")
    if good > replaced_good and uow.defects.dispositions((defect_id,)).get(defect_id) is not DefectDisposition.REWORK:
        raise ProductionValidationError(
            f"Остаток по браку {record.number} списан — вернуть в годные нельзя: годных можно оставить не больше "
            f"{_count(replaced_good)} шт")
    left = record.quantity - (uow.outputs.reworked(defect_id) - replaced_good)
    if good > left:
        raise ProductionValidationError(
            f"По браку {record.number} доработать можно {_count(max(left, Decimal(0)))} шт — {_count(good)} больше")


def _refuse_reworked_defect(lineage: tuple[UUID, ...], uow) -> None:
    """Брак сдачи, по которому уже сдавали после доработки, не меняется ни вниз, ни вверх (ревью #1344, блокер):
    исправление заменило бы запись брака новой, доработанное по старой осталось бы годными, а по новой можно было бы
    доработать всё заново — годных этапа стало бы больше тиража. Доработанное считается по всей цепочке записей брака
    этой сдачи (`reworked_along`). Сдачу после доработки до нуля не исправить (CHECK 0263: годных больше нуля),
    поэтому путь один: годные этой сдачи исправляются, новый брак сдаётся отдельной сдачей."""
    reworked = uow.outputs.reworked_along(lineage)
    if reworked <= 0:
        return
    record = uow.defects.active_for_outputs(lineage)
    raise ProductionValidationError(
        f"По браку {record.number if record is not None else 'этой сдачи'} уже сдано после доработки {_count(reworked)} шт"
        " — брак этой сдачи не изменить: исправьте только годные, новый брак сдайте отдельной сдачей",
    )


def hand_in_rework(command: ReworkHandInCommand, uow: ExecutionUnitOfWork) -> tuple[ProductionBox, ProductionOutput, DefectRecord]:
    """«Сдать после доработки» (обход 08.12, PB-2a, план B п. 3): брак с решением «Доработка» возвращается годными той
    же операции — новая коробка сданных, входы не берутся (штуки уже взяты той сдачей, где случился брак). Не больше
    «брак − уже доработано» (`DefectRecord.rework_handed`); «сделано» операции не растёт (`total_for_operation` вычитает
    доработанное), поэтому тираж не превысить. Под замком проекта, как сдача; версия записи брака — защита от двух
    сдач по одной форме.

    Ключ повтора (ревью #1344): id сдачи выводится из записи брака и ключа (uuid5), поэтому повтор после потерянного
    ответа находит уже записанную сдачу под тем же замком — с теми же числами отдаёт её (та же коробка, новый номер не
    берётся), с другими — отказ; две записи с одним ключом не даст и первичный ключ сдачи."""
    with uow:
        record = uow.defects.get(command.defect_id)
        if record is None:
            raise KeyError(f"Production defect not found: {command.defect_id}")
        lock_reflow_projects(uow, (record.task_id,), command.now)
        uow.production.lock(record.task_id)
        key = str(command.idempotency_key or "").strip()
        output_id = uuid5(record.id, f"rework:{key}") if key else uuid4()
        if key and (replayed := _rework_replayed(command, output_id, record, uow)) is not None:
            return replayed
        if record.version != command.expected_version:
            raise ConcurrentProductionUpdate("Запись брака изменилась после загрузки формы — обновите страницу")
        worker = _worker(command)
        task = uow.production.get(record.task_id)
        if task is None:
            raise KeyError(f"Production task not found: {record.task_id}")
        if command.master and command.performer is None:
            # Мастер записывает сам, как «Уже сделано»: задание в работе, назначение на этап не нужно.
            if task.status is not ProductionStatus.RUNNING:
                raise ProductionValidationError(f"Задание {task.number} не в работе — сдавать после доработки нельзя")
            operation = task.operation(record.operation_id)
        else:
            task, operation = _task_operation(record.task_id, record.operation_id, worker, uow)
        closing = closing_boxes(command.close_full_boxes, task, command.now, uow)
        quantity = Decimal(command.quantity)
        check_pieces(operation, quantity)
        disposition = uow.defects.dispositions((record.id,)).get(record.id)
        updated = record.rework_handed(disposition, uow.outputs.reworked(record.id), quantity)
        box = ProductionBox.submitted(
            task_id=task.id, operation_id=operation.id, item=task.item,
            operation_position=operation.position, operator_id=worker.id,
            number=uow.boxes.reserve_number(), good=quantity, actor=worker.name, now=command.now,
            code=uow.boxes.reserve_code(project=task.project, item=task.item, operator_id=worker.id, day=shop_day(command.now)),
        )
        output = ProductionOutput(
            id=output_id, session_id=None, task_id=task.id, operation_id=operation.id, operator_id=worker.id,
            started_at=command.now, finished_at=command.now, pause_seconds=0,
            good_quantity=quantity, defect_quantity=Decimal(0), output_box_id=box.id, rework_of_defect_id=record.id,
        )
        uow.boxes.save(box)
        uow.outputs.add(output)
        uow.defects.save(updated)
        _audit(output.id, "production.rework_handed_in", command.actor, command.now, {
            "task_id": str(task.id), "operation_id": str(operation.id), "defect_id": str(record.id),
            "defect_number": record.number, "good": str(quantity), "box_id": str(box.id),
        }, uow, worker)
        box = closing(box)
        uow.commit()
        return box, output, updated


def _rework_replayed(command: ReworkHandInCommand, output_id: UUID, record: DefectRecord, uow,
                     ) -> tuple[ProductionBox, ProductionOutput, DefectRecord] | None:
    """Сдача после доработки с этим ключом уже записана: те же штуки — она же (коробка, запись брака сейчас), другие —
    отказ «Уже сдано после доработки: N шт в коробке …». Сдачу с этим ключом мастер отменил (`production.rework_cancelled`
    на её id, ревью #1362 п. 3) — отказ 409, повтор не сдаёт её заново. Нет такой — None, сдаётся заново."""
    output = uow.outputs.get(output_id)
    if output is None:
        if uow.audit.for_aggregate(output_id, ("production.rework_cancelled",)):
            raise ConcurrentProductionUpdate(
                f"Сдачу после доработки по браку {record.number} отменил мастер — обновите страницу и, если штуки "
                "действительно доработаны, сдайте их заново")
        return None
    box = uow.boxes.get(output.output_box_id)
    if box is None:
        raise ProductionValidationError("Сдача после доработки уже записана без коробки — обновите страницу")
    if Decimal(command.quantity) != output.good_quantity:
        raise ProductionValidationError(
            f"Уже сдано после доработки: {_count(output.good_quantity)} шт в коробке {box.code or box.number}"
            f" по браку {record.number} — обновите страницу",
        )
    return box, output, record


def decide_defect(command: DecideDefectCommand, uow: ExecutionUnitOfWork) -> tuple[DefectRecord, DefectDecision]:
    with uow:
        defect = uow.defects.get(command.defect_id)
        if defect is None:
            raise KeyError(f"Production defect not found: {command.defect_id}")
        if defect.version != command.expected_version:
            raise ProductionValidationError("Запись брака изменилась после загрузки формы")
        act_reference = str(command.act_reference or "").strip()
        if not act_reference:
            raise ProductionValidationError("Для решения по браку укажите акт или основание")
        updated = defect.decide()
        decision = DefectDecision(
            id=uuid4(), defect_id=defect.id, disposition=command.disposition,
            decided_by=command.actor.name, decided_at=command.now,
            act_reference=act_reference,
        )
        uow.defects.save(updated)
        uow.defects.add_decision(decision)
        _audit(defect.id, "production.defect_decided", command.actor, command.now, {
            "number": defect.number, "disposition": command.disposition.value,
            "act_reference": act_reference,
        }, uow)
        uow.commit()
        return updated, decision


# Коробка сдачи после доработки, которую ещё можно убрать: её никто не взял и не проверял (ОТК ставит «Подтверждена»).
_CANCELLABLE_BOX = frozenset({BoxStatus.OPEN, BoxStatus.OPERATOR_CLOSED, BoxStatus.RETURNED})


def _reason(text: str, what: str) -> str:
    clean = str(text or "").strip()
    if not clean:
        raise ProductionValidationError(f"Укажите причину: {what}")
    if len(clean) > 2000:
        raise ProductionValidationError("Причина — не длиннее 2000 знаков")
    return clean


def cancel_rework_hand_in(command: CancelReworkCommand, uow: ExecutionUnitOfWork) -> tuple[DefectRecord, ProductionBox, ProductionOutput]:
    """«Отменить сдачу после доработки…» (PB-2a-B2 п. 1): сдача после доработки, записанная по ошибке (1 шт, а на деле
    0), убирается вместе со своей коробкой — штуки снова «осталось доработать» по браку, этап дальше больше не видит их
    достижимыми. Исправить её до 0 нельзя (CHECK 0263: годных больше нуля), поэтому — удаление, как откат теста убирает
    сдачу тестирующего, но командой с причиной и записью в журнал действий (`production.rework_cancelled`, всё о сдаче).

    Можно, пока на коробку никто не опирается: её не взял следующий этап (расход, вход работы), не принял ОТК, она не на
    складе ГП, в ней нет серийных номеров (`holds`), её место в очереди ОТК не нужно принятым и проверяемым изделиям
    (`qc_items.hand_in_hold`); задание в работе; решение по браку всё ещё «Доработка». Под замком
    проекта, как сдача; версия записи брака — защита от устаревшей формы."""
    reason = _reason(command.reason, "почему отменяется сдача после доработки")
    with uow:
        output = uow.outputs.get(command.output_id)
        if output is None or output.rework_of_defect_id is None:
            raise KeyError(f"Rework hand-in not found: {command.output_id}")
        lock_reflow_projects(uow, (output.task_id,), command.now)
        record = uow.defects.get(output.rework_of_defect_id)
        if record is None:
            raise KeyError(f"Production defect not found: {output.rework_of_defect_id}")
        if record.version != command.expected_version:
            raise ConcurrentProductionUpdate("Запись брака изменилась после загрузки формы — обновите страницу")
        if uow.outputs.is_superseded(output.id):
            raise ConcurrentProductionUpdate("Сдачу после доработки исправили — обновите страницу")
        task = uow.production.get(output.task_id)
        if task is None:
            raise KeyError(f"Production task not found: {output.task_id}")
        if task.status is not ProductionStatus.RUNNING:
            raise ProductionValidationError(
                f"Задание {task.number} не в работе — сдачу после доработки не отменить (сначала «Вернуть в работу»)")
        box = uow.boxes.get(output.output_box_id)
        if box is None:
            raise KeyError(f"Production box not found: {output.output_box_id}")
        label = f"коробку {box.code or box.number}"
        if any(item.rework_of_defect_id != record.id for item in uow.outputs.active_for_box(box.id)):
            raise ProductionValidationError(f"В {label} есть не только эта сдача после доработки — отменить нельзя")
        reasons = list(uow.boxes.holds(box.id))
        from .qc_items import hand_in_hold

        # Место в очереди ОТК: принятые изделия, чьи коробки ещё не закрыты, его не теряют.
        if hold := hand_in_hold(uow, task, box, command.etk_unread):
            reasons.append(hold)
        if box.status not in _CANCELLABLE_BOX:
            reasons.insert(0, f"она «{box.status.value}»")
        elif box.consumed or box.reserved or box.rejected:
            reasons.insert(0, "из неё уже брали штуки")
        if reasons:
            raise ProductionValidationError(
                f"Сдачу после доработки по браку {record.number} не отменить: {label} — {'; '.join(dict.fromkeys(reasons))}")
        updated = record.rework_cancelled(uow.defects.dispositions((record.id,)).get(record.id))
        # Строки удаляются: всё о сдаче — в журнал (ревью #1362 п. 2). Сдача с исправлениями — цепочка записей;
        # событие пишется на ПЕРВУЮ (её id выведен из ключа повтора), чтобы повтор с тем же ключом нашёл отмену (п. 3).
        lineage = uow.outputs.lineage(output.id)
        operator = uow.operators.get(output.operator_id) if hasattr(uow, "operators") else None
        uow.boxes.delete_with_outputs(box.id)
        uow.defects.save(updated)
        _audit(lineage[-1], "production.rework_cancelled", command.actor, command.now, {
            "task_id": str(task.id), "operation_id": str(output.operation_id), "defect_id": str(record.id),
            "defect_number": record.number, "good": _count(output.good_quantity), "box_id": str(box.id),
            "box": box.code or box.number, "operator_id": str(output.operator_id),
            "operator_name": getattr(operator, "name", "") or "",
            "handed_in_at": output.finished_at.isoformat(), "reason": reason,
            "output_id": str(output.id), "outputs": [str(item) for item in lineage],
        }, uow)
        uow.commit()
        return updated, box, output


def scrap_rework_rest(command: ScrapReworkRestCommand, uow: ExecutionUnitOfWork) -> tuple[DefectRecord, Decimal]:
    """«Списать остаток доработки…» (PB-2a-B2 п. 3): остаток брака с решением «Доработка», который оказался браком, —
    «Списание»: строка «Брак на доработке, осталось N» больше не висит, этапы дальше не ждут доработки, недостача
    задания (#1344) считается как у списанного брака. Решение по записи одно (UNIQUE) — оно меняется на «Списание»,
    основание дописывается к акту («…; остаток N шт списан: причина»); прежнее решение — в журнале действий
    (`production.defect_rest_scrapped`). Право — то же, что у решения по браку (правка производства)."""
    reason = _reason(command.reason, "почему остаток доработки списывается")
    with uow:
        record = uow.defects.get(command.defect_id)
        if record is None:
            raise KeyError(f"Production defect not found: {command.defect_id}")
        lock_reflow_projects(uow, (record.task_id,), command.now)
        record = uow.defects.get(command.defect_id)
        if record.version != command.expected_version:
            raise ConcurrentProductionUpdate("Запись брака изменилась после загрузки формы — обновите страницу")
        previous = uow.defects.decision(record.id)
        reworked = uow.outputs.reworked(record.id)
        updated, left = record.rest_scrapped(previous.disposition if previous else None, reworked)
        decision = DefectDecision(
            id=previous.id, defect_id=record.id, disposition=DefectDisposition.SCRAP,
            decided_by=command.actor.name, decided_at=command.now,
            act_reference=f"{previous.act_reference}; остаток {_count(left)} шт списан: {reason}",
        )
        uow.defects.replace_decision(decision)
        uow.defects.save(updated)
        _audit(record.id, "production.defect_rest_scrapped", command.actor, command.now, {
            "number": record.number, "scrapped": _count(left), "reworked": _count(reworked), "reason": reason,
            "before": {"disposition": previous.disposition.value, "decided_by": previous.decided_by,
                       "decided_at": previous.decided_at.isoformat(), "act_reference": previous.act_reference},
        }, uow)
        uow.commit()
        return updated, left
