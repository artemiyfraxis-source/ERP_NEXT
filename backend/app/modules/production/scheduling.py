"""Pure automatic task scheduling ported from SUPPLYMAP ProdSchedule.gs.

Сетевой график (ARCH-TRACK-2): операции задания идут по графу входов, а не по номерам. Операция планируется после
всех своих входов: её ранний старт — самый поздний из допустимых стартов по каждому входу (с передаточной партией —
после первой партии входа, как в цепочке ProdSchedule.gs). Параллельные ветки встают одновременно на разных людей.
Цепочка (каждая операция берёт предыдущую по номеру) планируется ровно как раньше."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from math import ceil
from typing import Mapping
from uuid import UUID

from .domain import (
    BusyInterval,
    DEFAULT_SHIFT,
    OperationInput,
    OperatorSkill,
    ProductionOperation,
    ProductionTask,
    ProductionValidationError,
    WorkShift,
    clock_between,
    work_rate,
    add_work_seconds,
    plan_operation,
)


class AllStagesDone(ProductionValidationError):
    """Все этапы задания сданы: в предпросмотре — отказ с этим текстом, в «Применить» — ничего не меняется."""


@dataclass(frozen=True)
class ScheduledOperation:
    operation_id: UUID
    position: int
    operator_ids: tuple[UUID, ...]
    start: datetime
    finish: datetime
    automatic: bool


@dataclass(frozen=True)
class ScheduleVariant:
    transfer_batch: int
    operations: tuple[ScheduledOperation, ...]
    first_ready: datetime
    start: datetime
    finish: datetime
    idle_seconds: int
    warnings: tuple[str, ...]


def work_seconds_between(
    start: datetime,
    finish: datetime,
    holidays: frozenset[date],
    shift: WorkShift = DEFAULT_SHIFT,
) -> int:
    """Чистые секунды работы между моментами: секунды смены на часах × доля чистой работы."""
    return int(clock_between(start, finish, holidays, shift) * work_rate(shift))


def network_order(operations: tuple[ProductionOperation, ...]) -> tuple[ProductionOperation, ...]:
    """Топологический порядок по входам: операция — после всех своих входов; из готовых первой идёт меньший номер
    (цепочка остаётся в порядке номеров, ветки — в порядке номеров технолога)."""
    by_id = {operation.id: operation for operation in operations}
    waiting = {
        operation.id: {item.input_operation_id for item in operation.inputs if item.input_operation_id in by_id}
        for operation in operations
    }
    result: list[ProductionOperation] = []
    while waiting:
        ready = [by_id[operation_id] for operation_id, sources in waiting.items() if not sources]
        if not ready:
            raise ProductionValidationError("Схема этапов задания замкнута в цикл")
        current = min(ready, key=lambda operation: operation.position)
        result.append(current)
        del waiting[current.id]
        for sources in waiting.values():
            sources.discard(current.id)
    return tuple(result)


def upstream_ids(operations: tuple[ProductionOperation, ...], operation_id: UUID) -> frozenset[UUID]:
    """Все операции, чей полуфабрикат доходит до этой (входы, их входы, …). В цепочке — все меньшие номера."""
    inputs = {operation.id: [item.input_operation_id for item in operation.inputs] for operation in operations}
    found: set[UUID] = set()
    pending = list(inputs.get(operation_id, ()))
    while pending:
        current = pending.pop()
        if current in found or current == operation_id:
            continue
        found.add(current)
        pending.extend(inputs.get(current, ()))
    return frozenset(found)


def waited_input(task: ProductionTask, operation_id: UUID) -> ProductionOperation | None:
    """Вход с планом, которого операция ждёт дольше всех: на каждой входной ветке — ближайшая операция с плановым
    окном, из них — кончающая позже всех. В цепочке — ближайший по номеру этап с планом, как раньше."""
    by_id = {operation.id: operation for operation in task.operations}
    nearest: dict[UUID, ProductionOperation] = {}
    seen: set[UUID] = set()
    pending = [item.input_operation_id for item in task.operation(operation_id).inputs]
    while pending:
        current = pending.pop()
        if current in seen or current not in by_id:
            continue
        seen.add(current)
        operation = by_id[current]
        if operation.planned_finish is not None:
            nearest[current] = operation
        else:
            pending.extend(item.input_operation_id for item in operation.inputs)
    if not nearest:
        return None
    return max(nearest.values(), key=lambda operation: (operation.planned_finish, operation.position))


def edge_batch(edge: OperationInput, transfer_batch: int) -> int:
    """Передаточная партия ребра (решение 4): своя на ребре, иначе — партия варианта задания."""
    return ceil(edge.transfer_batch) if edge.transfer_batch is not None else transfer_batch


def batch_sizes(quantity: int) -> tuple[int, ...]:
    if quantity <= 0:
        raise ProductionValidationError("Количество должно быть больше нуля")
    minimum = max(1, ceil(quantity / 200))
    values = [
        quantity,
        ceil(quantity * Decimal("0.25")),
        ceil(quantity * Decimal("0.10")),
        ceil(quantity * Decimal("0.05")),
        ceil(quantity * Decimal("0.01")),
        minimum,
    ]
    return tuple(sorted({max(minimum, value) for value in values}, reverse=True))


def _skill(
    skills: dict[str, dict[UUID, OperatorSkill]],
    operation_code: str,
    operator_id: UUID,
) -> OperatorSkill | None:
    return skills.get(operation_code, {}).get(operator_id)


def _codes(operation_code: str | tuple[str, ...]) -> tuple[str, ...]:
    """Один код операции или коды ПФ (ProductionOperation.skill_codes)."""
    return (operation_code,) if isinstance(operation_code, str) else (tuple(operation_code) or ("",))


def _allowed(
    skills: dict[str, dict[UUID, OperatorSkill]],
    operation_code: str | tuple[str, ...],
    operator_id: UUID,
) -> bool:
    # prodSkillOf_: while no row exists for the operation code the matrix is not filled yet and
    # admission is not checked; once one row exists, an operator without an allowed row is not admitted.
    # A ПФ needs admission to every code of its operations.
    for code in _codes(operation_code):
        by_code = skills.get(code)
        if not by_code:
            continue
        skill = by_code.get(operator_id)
        if skill is None or not skill.allowed:
            return False
    return True


def _rate(
    skills: dict[str, dict[UUID, OperatorSkill]],
    operation_code: str | tuple[str, ...],
    operator_ids: tuple[UUID, ...],
) -> Decimal:
    # A ПФ goes at the fitter's lowest coefficient among its codes.
    return sum(
        min(
            (_skill(skills, code, operator_id).coefficient if _skill(skills, code, operator_id) is not None else Decimal(1))
            for code in _codes(operation_code)
        )
        for operator_id in operator_ids
    )


def _speed(rate: Decimal) -> Decimal:
    """Сумма коэффициентов исполнителей как есть: медленнее нормы (0,5) — вдвое дольше; без коэффициента — норма."""
    return rate if rate > 0 else Decimal(1)


def chain_start(
    previous: ProductionOperation,
    previous_plan: ScheduledOperation,
    previous_rate: Decimal,
    current: ProductionOperation,
    current_rate: Decimal,
    quantity: int,
    transfer_batch: int,
    holidays: frozenset[date],
    shift: WorkShift = DEFAULT_SHIFT,
    *,
    previous_factor: Decimal = Decimal(1),
    current_factor: Decimal = Decimal(1),
    previous_quantity: int | None = None,
    current_quantity: int | None = None,
    previous_setup: Decimal | None = None,
    current_setup: Decimal | None = None,
) -> datetime:
    """Ранний старт операции по входу (ProdSchedule.gs): после первой передаточной партии входа, и так, чтобы её
    последняя партия не обогнала конец входа. quantity и партия — в изделиях задания; время на одно изделие — норма
    на штуку × штук полуфабриката на изделие (previous_factor / current_factor) / коэффициент исполнителей.

    previous_quantity / current_quantity — сколько изделий осталось сделать входу и потребителю у начатого этапа, а
    previous_setup / current_setup — их подготовка (у начатого 0): окно начатого этапа — только на остаток (обход 17.12,
    PROD-09), и партии считаются по нему же. Без них — весь тираж и подготовка операций, как раньше."""
    inbound = previous_quantity if previous_quantity is not None else quantity
    outbound = current_quantity if current_quantity is not None else quantity
    before = previous.setup_seconds if previous_setup is None else previous_setup
    setup = current.setup_seconds if current_setup is None else current_setup
    batch = max(1, min(transfer_batch, outbound))
    batches = ceil(outbound / batch)
    last = outbound - (batches - 1) * batch
    previous_unit = previous.seconds_per_unit * previous_factor / _speed(previous_rate)
    current_unit = current.seconds_per_unit * current_factor / _speed(current_rate)
    first_offset = before + max(1, min(transfer_batch, inbound)) * previous_unit - setup
    tail_offset = Decimal(work_seconds_between(
        previous_plan.start, previous_plan.finish, holidays, shift,
    )) - setup - (outbound - last) * current_unit
    offset = ceil(max(Decimal(0), first_offset, tail_offset))
    return add_work_seconds(previous_plan.start, offset, holidays, shift) if offset else previous_plan.start


def _merged(intervals: tuple[BusyInterval, ...]) -> tuple[tuple[datetime, datetime], ...]:
    ordered = sorted(
        ((item.start, item.finish) for item in intervals if item.finish > item.start),
        key=lambda item: item[0],
    )
    result: list[list[datetime]] = []
    for start, finish in ordered:
        if result and start <= result[-1][1]:
            result[-1][1] = max(result[-1][1], finish)
        else:
            result.append([start, finish])
    return tuple((item[0], item[1]) for item in result)


def idle_seconds(
    operator_ids: tuple[UUID, ...],
    busy: dict[UUID, tuple[BusyInterval, ...]],
    start: datetime,
    finish: datetime,
    holidays: frozenset[date],
    shift: WorkShift = DEFAULT_SHIFT,
) -> int:
    window = work_seconds_between(start, finish, holidays, shift)
    total = 0
    for operator_id in operator_ids:
        used = sum(
            work_seconds_between(max(span_start, start), min(span_finish, finish), holidays, shift)
            for span_start, span_finish in _merged(busy.get(operator_id, ()))
        )
        total += max(0, window - used)
    return total


def schedule_task(
    *,
    task: ProductionTask,
    transfer_batch: int,
    team: tuple[UUID, ...],
    skills: dict[str, dict[UUID, OperatorSkill]],
    busy: dict[UUID, tuple[BusyInterval, ...]],
    now: datetime,
    holidays: frozenset[date],
    shift: WorkShift = DEFAULT_SHIFT,
    max_crew: int = 1,
    replan: bool = False,
    done: frozenset[UUID] = frozenset(),
    remaining: Mapping[UUID, Decimal] | None = None,
    pinned: frozenset[UUID] = frozenset(),
    machines: Mapping[UUID, frozenset[str]] | None = None,
    machine_busy: Mapping[str, tuple[BusyInterval, ...]] | None = None,
) -> ScheduleVariant:
    """Вариант плана задания при передаточной партии transfer_batch.

    done — сданные этапы (обход 17.12, PROD-09): не планируются и в вариант не входят, их полуфабрикат уже готов.
    remaining — штуки операции, которые осталось сделать у начатых этапов (нужное минус сданное): этап планируется
    только на них и без подготовки (она позади). pinned — этапы, которые кто-то взял в работу: остаются на своём окне
    и при replan (идущую работу авторасчёт не двигает). machines — станки операций задания, machine_busy — их занятость
    другой работой: этап не встаёт на занятый станок, этапы задания на одном станке идут друг за другом (ревью #1470).
    Без них — всё как раньше: каждый этап на весь тираж, станки не учитываются."""
    if task.status.value == "Отменено":
        raise ProductionValidationError(f"Задание {task.number} отменено — планировать нельзя")
    if not task.operations:
        raise ProductionValidationError("В задании нет операций")
    occupied = {operator_id: list(intervals) for operator_id, intervals in busy.items()}
    remaining = remaining or {}
    machines = machines or {}
    on_machine: dict[str, list[BusyInterval]] = {key: list(value) for key, value in (machine_busy or {}).items()}
    fixed_ids = {
        operation.id for operation in task.operations
        if operation.id not in done
        and (not replan or operation.id in pinned)
        and operation.operator_ids and operation.planned_start and operation.planned_finish
    }
    if done and all(operation.id in done for operation in task.operations):
        raise AllStagesDone(f"Все этапы задания {task.number} сданы — планировать нечего")
    for operation in task.operations:
        # Сданный этап, чьё окно ещё впереди, держит людей (и их резервации) до конца окна.
        if operation.id not in fixed_ids and operation.id not in done:
            continue
        # Занятость — по долям: у раздробленной по штукам операции у каждого своё окно.
        for share in operation.shares:
            if share.planned_start is None or share.planned_finish is None:
                continue
            occupied.setdefault(share.operator_id, []).append(BusyInterval(
                f"{task.number} · этап {operation.position}",
                share.planned_start, share.planned_finish,
            ))

    plans: dict[UUID, ScheduledOperation] = {}
    rates: dict[UUID, Decimal] = {}
    by_id = {operation.id: operation for operation in task.operations}
    factors = task.unit_factors
    warnings: list[str] = []
    crew_limit = max(1, min(5, max_crew))
    # Остаток начатых этапов в изделиях задания — для партий между этапами (chain_start).
    left = {key: ceil(value / factors[key]) for key, value in remaining.items()}

    def ready(operation: ProductionOperation, rate: Decimal) -> list[tuple[ProductionOperation, datetime]]:
        """Допустимый старт по каждому входу: после первой передаточной партии входа (chain_start ProdSchedule.gs)."""
        return [
            (by_id[edge.input_operation_id], chain_start(
                by_id[edge.input_operation_id], plans[edge.input_operation_id], rates[edge.input_operation_id],
                operation, rate, task.quantity, edge_batch(edge, transfer_batch), holidays, shift,
                previous_factor=factors[edge.input_operation_id], current_factor=factors[operation.id],
                previous_quantity=left.get(edge.input_operation_id), current_quantity=left.get(operation.id),
                previous_setup=Decimal(0) if edge.input_operation_id in left else None,
                current_setup=Decimal(0) if operation.id in left else None,
            ))
            for edge in operation.inputs if edge.input_operation_id in plans
        ]

    for operation in network_order(task.operations):
        if operation.id in done:
            continue
        if operation.id in fixed_ids:
            placed = ScheduledOperation(
                operation.id, operation.position, operation.operator_ids,
                operation.planned_start, operation.planned_finish, False,
            )
            current_rate = _rate(skills, operation.skill_codes, placed.operator_ids)
            for source, needed in ready(operation, current_rate):
                if placed.start < needed:
                    warnings.append(
                        f"Этап {operation.position} назначен раньше готовности деталей с этапа "
                        f"{source.position}"
                    )
        else:
            candidates = tuple(
                operator_id for operator_id in team
                if _allowed(skills, operation.skill_codes, operator_id)
            )
            if not candidates:
                raise ProductionValidationError(
                    f"Этап {operation.position} ({operation.code or operation.stage}): "
                    "нет допущенных операторов — заведите компетенции"
                )

            # Занятость станков этапа — препятствие для любого состава (как своя занятость каждого человека).
            blocked = tuple(item for key in machines.get(operation.id, ()) for item in on_machine.get(key, ()))

            def fit(crew: tuple[UUID, ...]) -> ScheduledOperation:
                rate = _rate(skills, operation.skill_codes, crew)
                earliest = max([now, *(needed for _, needed in ready(operation, rate))])
                plan = plan_operation(
                    operation=replace(operation, setup_seconds=Decimal(0)) if operation.id in remaining else operation,
                    quantity=remaining.get(operation.id, task.operation_units(operation.id)), operator_ids=crew,
                    requested_start=None, earliest_start=earliest,
                    busy={key: (*occupied.get(key, ()), *blocked) for key in {*occupied, *crew}},
                    holidays=holidays, shift=shift, operator_rate=rate,
                )
                assert plan.start is not None and plan.finish is not None
                return ScheduledOperation(
                    operation.id, operation.position, crew, plan.start, plan.finish, True,
                )

            placed = min((fit((operator_id,)) for operator_id in candidates), key=lambda item: (item.finish, item.start))
            while len(placed.operator_ids) < crew_limit:
                grown = [
                    fit((*placed.operator_ids, operator_id)) for operator_id in candidates
                    if operator_id not in placed.operator_ids
                ]
                improving = [item for item in grown if item.finish < placed.finish]
                if not improving:
                    break
                placed = min(improving, key=lambda item: (item.finish, item.start))
            current_rate = _rate(skills, operation.skill_codes, placed.operator_ids)
            for operator_id in placed.operator_ids:
                occupied.setdefault(operator_id, []).append(BusyInterval(
                    f"{task.number} · этап {operation.position}", placed.start, placed.finish,
                ))
        for key in machines.get(operation.id, ()):
            on_machine.setdefault(key, []).append(BusyInterval(
                f"{task.number} · этап {operation.position}", placed.start, placed.finish,
            ))
        plans[operation.id] = placed
        rates[operation.id] = current_rate

    result = [plans[operation.id] for operation in task.operations if operation.id in plans]
    # Первые изделия выходят из финальной операции — той, чей полуфабрикат никто не берёт.
    last_operation = task.final_operation
    last_plan = plans.get(last_operation.id)
    if last_plan is None:
        first_ready = max(item.finish for item in result)
    else:
        first_duration = ceil(
            (Decimal(0) if last_operation.id in left else last_operation.setup_seconds)
            + task.operation_units(last_operation.id, min(transfer_batch, left.get(last_operation.id, task.quantity)))
            * last_operation.seconds_per_unit / _speed(rates[last_operation.id])
        )
        first_ready = min(
            last_plan.finish,
            add_work_seconds(last_plan.start, first_duration, holidays, shift),
        )
    start = min(item.start for item in result)
    finish = max(item.finish for item in result)
    if task.deadline and finish.date() > task.deadline:
        warnings.append("Готово позже дедлайна")
    operators = tuple(dict.fromkeys(
        operator_id for item in result for operator_id in item.operator_ids
    ))
    return ScheduleVariant(
        transfer_batch=max(1, min(transfer_batch, task.quantity)),
        operations=tuple(result), first_ready=first_ready, start=start, finish=finish,
        idle_seconds=idle_seconds(
            operators, {key: tuple(value) for key, value in occupied.items()},
            start, finish, holidays, shift,
        ),
        warnings=tuple(warnings),
    )


def schedule_variants(**kwargs) -> tuple[ScheduleVariant, ...]:
    task: ProductionTask = kwargs["task"]
    variants = [
        schedule_task(transfer_batch=batch, **kwargs)
        for batch in batch_sizes(task.quantity)
    ]
    kept = [
        variant for index, variant in enumerate(variants)
        if index == 0 or not any(
            other.first_ready <= variant.first_ready
            and other.finish <= variant.finish
            and (
                other.first_ready < variant.first_ready
                or other.finish < variant.finish
                or other.transfer_batch > variant.transfer_batch
            )
            for other_index, other in enumerate(variants) if other_index != index
        )
    ]
    return tuple(kept[:5])
