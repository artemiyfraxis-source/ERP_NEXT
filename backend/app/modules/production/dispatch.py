"""Раздача операций монтажникам по дням и сдвиг плана по факту (владелец, 30.09).

SUPPLYMAP ставит операцию ровно с выбранного часа и только показывает конфликты (prodPlan_). Экрану мастера этого мало:
«не могу загрузить большую задачу, которая не влезает, чтобы она на следующий день тоже пошла». Здесь операция встаёт
в первое свободное время монтажника с выбранного момента, хвост уходит на следующие рабочие дни, а его работа после
неё сдвигается. Отметки «взял»/«закончил» двигают план по факту: раньше — следующие задания подтягиваются, позже —
сдвигаются, в том числе следующие этапы той же сборки у других монтажников.

Решено агентом (SUPPLYMAP такого не умеет, RUNLOG): операция идёт одним непрерывным куском рабочего времени; позже
закончил — следующая работа сдвигается ровно настолько, насколько мешает; раньше — подтягивается только та, что стояла
вплотную (не дальше часа работы после закончившейся): задание, которое мастер нарочно поставил на другой день, стоит."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from heapq import heapify, heappop, heappush
from math import ceil
from typing import Iterable
from uuid import UUID

from app.shared.clock import MOSCOW

from .domain import (
    OperationInput,
    OperationShare,
    OperatorSkill,
    ProductionOperation,
    ProductionStatus,
    ProductionTask,
    ProductionValidationError,
    WorkShift,
    add_work_seconds,
    advance_clock,
    clock_between,
    clock_seconds,
    next_working_moment,
    operation_duration_seconds,
    rewind_clock,
    skill_of,
)
from .scheduling import upstream_ids, work_seconds_between

# План округляется до минуты: работа, начатая в пределах минуты после конца другой, идёт за ней.
SEQUENCE_TOLERANCE = timedelta(seconds=60)
# «Раньше закончил» подтягивает работу, стоявшую не дальше часа работы после закончившейся.
PULL_GAP_SECONDS = 60 * 60

# Ключ узла плана: (операция, монтажник) для доли по штукам, (операция, None) — для бригады с одним окном.
NodeKey = tuple[UUID, UUID | None]


@dataclass(frozen=True)
class MachineOccupancy:
    """Станки в плане (PB-PAST, ревью #1470): какие станки держит каждая операция и все резервации станков — те же
    строки, что проверяются при записи (resource_infrastructure.replace_plans), с операцией-владельцем (None — не
    производственное назначение: наладка и т. п.). Учёт ресурсов выключен — пусто."""
    by_operation: dict[tuple[UUID, UUID], frozenset[str]]  # (операция, человек) → станки его назначения
    reservations: tuple[tuple[str, datetime, datetime, UUID | None], ...]
    names: dict[str, str]
    # (операция, человек) → назначение. Станок назначения резервируется ОДНИМ окном — от начала первой доли его людей
    # до конца последней (resource_assignment_infrastructure._plans; «станки заняты до завершения всей работы
    # операции»): план видит то же окно (hull), а не отдельные доли.
    groups: dict[tuple[UUID, UUID], UUID] = field(default_factory=dict)

    @classmethod
    def empty(cls) -> MachineOccupancy:
        return cls({}, (), {})

    def group(self, operation_id: UUID, operator_ids: Iterable[UUID]) -> UUID | None:
        return next((self.groups[(operation_id, person)] for person in operator_ids if (operation_id, person) in self.groups), None)

    def label(self, key: str) -> str:
        return self.names.get(key) or key[:8]


@dataclass(frozen=True)
class DispatchCalendar:
    holidays: frozenset[date]
    shift: WorkShift
    absences: dict[UUID, tuple[tuple[datetime, datetime], ...]]
    machines: MachineOccupancy = MachineOccupancy({}, (), {})

    def machines_of(self, operation_id: UUID, operator_ids: Iterable[UUID] | None = None) -> frozenset[str]:
        """Станки операции у этих людей (None — у всех её исполнителей)."""
        people = None if operator_ids is None else set(operator_ids)
        return frozenset(
            machine for (operation, person), machines in self.machines.by_operation.items()
            if operation == operation_id and (people is None or person in people) for machine in machines
        )

    def held(self, node: Node) -> set:
        """Ресурсы узла плана: его люди и станки их назначения."""
        return {*node.operator_ids, *self.machines_of(node.operation.id, node.operator_ids)}

    def foreign(self, machines, live: set[UUID], reference: datetime) -> list[tuple[datetime, datetime, str, UUID | None]]:
        """Резервации станков machines, чьих операций нет среди живых узлов плана (их окна план не двигает), — в поясе
        reference: (начало, конец, станок, операция)."""
        return [
            (wall_time(start, reference), wall_time(finish, reference), key, owner)
            for key, start, finish, owner in self.machines.reservations
            if key in machines and owner not in live
        ]


@dataclass(frozen=True)
class Progress:
    """Факт выработки: сдано по операции всего и каждым монтажником (годные + брак, без исправленных записей) —
    в штуках операции, как сдаёт монтажник (не в изделиях: «2 на изделие» сдаёт вдвое больше тиража)."""
    by_operation: dict[UUID, Decimal]
    by_operator: dict[tuple[UUID, UUID], Decimal]

    @classmethod
    def empty(cls) -> Progress:
        return cls({}, {})


@dataclass(frozen=True)
class Node:
    key: NodeKey
    task: ProductionTask
    operation: ProductionOperation
    operator_ids: tuple[UUID, ...]
    quantity: int | None
    start: datetime
    finish: datetime
    fixed: bool


@dataclass(frozen=True)
class Move:
    task: ProductionTask
    operation: ProductionOperation
    operator_ids: tuple[UUID, ...]
    start: datetime
    finish: datetime
    # Не нашлось окна мимо идущей работы тех же людей — окно встало внахлёст, мастеру это сообщается.
    overlap: str = ""


def shop_time(value: datetime | None) -> datetime | None:
    """Введённый момент с поясом (браузер смотрящего шлёт «…+01:00») — во время цеха: смена, конец дня и выходные
    считаются по московскому календарю, а не по часам того, кто ввёл. Наивное — уже время цеха."""
    if value is None or value.tzinfo is None or value.utcoffset() is None:
        return value
    return value.astimezone(MOSCOW)


def wall_time(value: datetime, reference: datetime) -> datetime:
    """Момент резервации (с поясом) в поясе reference; наивный reference — время цеха без пояса."""
    if reference.tzinfo is None:
        return value.astimezone(MOSCOW).replace(tzinfo=None)
    return value.astimezone(reference.tzinfo)


def local(value: datetime | None, reference: datetime) -> datetime | None:
    """Момент в поясе «сейчас»: SQLite отдаёт время без пояса, PostgreSQL — в поясе соединения. Смена считается
    по часам цеха, поэтому всё переводится в пояс reference до расчёта."""
    if value is None:
        return None
    if reference.tzinfo is None:
        return value.replace(tzinfo=None) if value.tzinfo is not None else value
    if value.tzinfo is None:
        return value.replace(tzinfo=reference.tzinfo)
    return value.astimezone(reference.tzinfo)


def localize(task: ProductionTask, reference: datetime) -> ProductionTask:
    return replace(task, operations=tuple(
        operation.with_shares(tuple(replace(
            share,
            planned_start=local(share.planned_start, reference),
            planned_finish=local(share.planned_finish, reference),
            started_at=local(share.started_at, reference),
            finished_at=local(share.finished_at, reference),
        ) for share in operation.shares), operation.assigned_by)
        for operation in task.operations
    ))


def rate_of(skills: dict[str, dict[UUID, OperatorSkill]], code: str | tuple[str, ...], operator_ids: Iterable[UUID]) -> Decimal:
    """Сумма коэффициентов исполнителей (prodOpDurationSec_); без допуска или строки компетенций — 1."""
    return sum((skill_of(skills, code, operator_id).coefficient for operator_id in operator_ids), Decimal(0))


def share_seconds(
    task: ProductionTask,
    operation: ProductionOperation,
    quantity: int | None,
    operator_ids: tuple[UUID, ...],
    skills: dict[str, dict[UUID, OperatorSkill]],
) -> int:
    """Норма доли: подготовка + штучное время на штуки операции для своих изделий (бригада — для всего задания)
    / коэффициенты. Ветка «2 на изделие» делает вдвое больше штук — и идёт вдвое дольше."""
    return operation_duration_seconds(
        operation, task.operation_units(operation.id, quantity),
        operator_rate=rate_of(skills, operation.skill_codes, operator_ids),
    )


def plan_floor(now: datetime, calendar: DispatchCalendar) -> datetime:
    """Самое раннее, куда сервер ставит новое или сдвинутое окно (обход 17.12, PB-PAST): «сейчас», а вне смены
    (до начала, в перерыве, после конца, в выходной или праздник) — ближайший рабочий момент. Прошлое не планируется:
    снятие, назначение, авторасчёт и «Уже сделано» не ставят работу в прошедшие дни."""
    return next_working_moment(now, calendar.holidays, calendar.shift)


def _live(task: ProductionTask) -> bool:
    return task.status is ProductionStatus.RUNNING and not task.handed_to


# Затянувшаяся доля (владелец, 22.10: «нет заданий которые идут долго»): взятая и не сданная доля, чей план истёк,
# занимает монтажника и дальше — от «сейчас» на остаток своей нормы, не меньше часа его работы.
OVERRUN_FLOOR_SECONDS = 60 * 60


@dataclass(frozen=True)
class LoadClock:
    """«Сейчас» для загрузки монтажников: момент, календарь цеха, компетенции и сданное. По нему затянувшаяся доля
    держит монтажника после своего плана (overrun_window); план в базе при этом не переписывается."""
    now: datetime
    calendar: DispatchCalendar
    skills: dict[str, dict[UUID, OperatorSkill]]
    progress: Progress


def remaining_seconds(
    operation: ProductionOperation,
    units: Decimal,
    operator_ids: tuple[UUID, ...],
    skills: dict[str, dict[UUID, OperatorSkill]],
) -> int:
    """Норма на оставшиеся units штук операции: штучное время / коэффициенты исполнителей, без подготовки — она
    позади, работа уже взята (как share_seconds, но на остаток)."""
    rate = rate_of(skills, operation.skill_codes, operator_ids)
    return ceil(operation.seconds_per_unit * max(units, Decimal(0)) / (rate if rate > 0 else Decimal(1)))


def share_group(operation: ProductionOperation, share: OperationShare) -> tuple[OperationShare, ...]:
    """Доли с общим окном: бригада (штуки не разделены) — вся бригада, иначе — сама доля."""
    if share.quantity is None:
        return tuple(item for item in operation.shares if item.quantity is None)
    return (share,)


def overrun_window(
    task: ProductionTask,
    operation: ProductionOperation,
    shares: Iterable[OperationShare],
    clock: LoadClock | None,
) -> tuple[datetime, datetime] | None:
    """Окно, которое затянувшаяся доля (или бригада) занимает у монтажника: взята («взял»), не сдана целиком, план
    кончился раньше «сейчас». Тогда она идёт от «сейчас» на норму несданных штук (доля минус сданное ею; у бригады —
    вся операция минус сданное), не меньше OVERRUN_FLOOR_SECONDS работы, по смене, праздникам и отсутствиям — как
    плановое окно. Пауза работы монтажника не освобождает: доля всё ещё его. None — доля идёт по своему плану
    (не взята, сдана, план ещё не кончился). Задания — в поясе clock.now (localize)."""
    if clock is None or not _live(task):
        return None
    planned = [item for item in shares if item.planned_start is not None and item.planned_finish is not None]
    if not planned or not any(item.started_at is not None and item.finished_at is None for item in planned):
        return None
    if max(item.planned_finish for item in planned) >= clock.now:
        return None
    progress = clock.progress
    whole = task.required_units(operation.id)
    done = progress.by_operation.get(operation.id, Decimal(0))
    if task.stage_done(operation.id, done):
        return None
    if planned[0].quantity is None:
        units = whole - done
    else:
        share = planned[0]
        units = task.operation_units(operation.id, share.quantity) - progress.by_operator.get(
            (operation.id, share.operator_id), Decimal(0),
        )
    if units <= 0:
        return None
    people = tuple(item.operator_id for item in planned)
    seconds = max(OVERRUN_FLOOR_SECONDS, remaining_seconds(operation, units, people, clock.skills))
    return _clear_of_absences(clock.now, seconds, people, clock.calendar)


def nodes_of(
    tasks: Iterable[ProductionTask],
    progress: Progress,
    clock: LoadClock | None = None,
) -> dict[NodeKey, Node]:
    """Узлы плана: доли с плановым окном в живых заданиях. Бригада — один узел: её окно общее.
    Закреплены (не двигаются) начатые и законченные доли и выполненные операции. С clock затянувшаяся доля стоит
    окном от «сейчас» (overrun_window), а не истёкшим планом."""
    result: dict[NodeKey, Node] = {}
    for task in tasks:
        if not _live(task):
            continue
        for operation in task.operations:
            planned = [share for share in operation.shares if share.planned_start and share.planned_finish]
            if not planned:
                continue
            # Сдано в штуках операции против нужного по заданию (`stage_done`, сверху вниз): ветка «2 на изделие»
            # готова, когда сдано вдвое больше тиража.
            done = task.stage_done(operation.id, progress.by_operation.get(operation.id, Decimal(0)))

            def fixed(share: OperationShare) -> bool:
                return (
                    done or share.started_at is not None or share.finished_at is not None
                    or progress.by_operator.get((operation.id, share.operator_id), Decimal(0)) > 0
                )

            crew = [share for share in planned if share.quantity is None]
            if crew:
                window = overrun_window(task, operation, crew, clock) or (
                    min(share.planned_start for share in crew), max(share.planned_finish for share in crew),
                )
                result[(operation.id, None)] = Node(
                    (operation.id, None), task, operation, tuple(share.operator_id for share in crew), None,
                    *window, any(fixed(share) for share in crew),
                )
            for share in planned:
                if share.quantity is None:
                    continue
                window = overrun_window(task, operation, (share,), clock) or (share.planned_start, share.planned_finish)
                result[(operation.id, share.operator_id)] = Node(
                    (operation.id, share.operator_id), task, operation, (share.operator_id,), share.quantity,
                    *window, fixed(share),
                )
    return result


def _clear_of_absences(
    start: datetime,
    seconds: int,
    operator_ids: tuple[UUID, ...],
    calendar: DispatchCalendar,
) -> tuple[datetime, datetime]:
    start = next_working_moment(start, calendar.holidays, calendar.shift)
    for _ in range(200):
        finish = add_work_seconds(start, seconds, calendar.holidays, calendar.shift)
        hits = [
            until for operator_id in operator_ids
            for since, until in calendar.absences.get(operator_id, ())
            if since < finish and start < until
        ]
        if not hits:
            return start, finish
        start = next_working_moment(max(hits), calendar.holidays, calendar.shift)
    raise ProductionValidationError("Не нашлось рабочего окна без отсутствий")


def machine_hulls(nodes: Iterable[Node], windows: dict, calendar: DispatchCalendar) -> dict:
    """Окна станков так, как их резервирует запись: (назначение, станок) → [начало, конец, закреплено, узлы] — от начала
    первой доли людей назначения до конца последней (по плану и по затянувшемуся окну от «сейчас»)."""
    nodes = list(nodes)
    result: dict = {}

    def taken(node: Node) -> bool:
        return any(share.started_at is not None for share in node.operation.shares if share.operator_id in node.operator_ids)

    # Как запись (_plans): взятые доли не растягивают окно, если у назначения есть не взятые.
    ahead = {
        calendar.machines.group(node.operation.id, node.operator_ids) for node in nodes if not taken(node)
    }
    for node in nodes:
        group = calendar.machines.group(node.operation.id, node.operator_ids)
        if group is None or (group in ahead and taken(node)):
            continue
        start, finish = windows[node.key]
        stored = [
            (share.planned_start, share.planned_finish) for share in node.operation.shares
            if share.operator_id in node.operator_ids and share.planned_start is not None and share.finished_at is None
        ]
        start = min([start, *(item[0] for item in stored)])
        finish = max([finish, *(item[1] for item in stored)])
        for machine in calendar.machines_of(node.operation.id, node.operator_ids):
            entry = result.setdefault((group, machine), [start, finish, False, []])
            entry[0], entry[1] = min(entry[0], start), max(entry[1], finish)
            entry[2] = entry[2] or node.fixed
            entry[3].append(node.key)
    return result


def _hull_hits(hulls: dict, machines, group, start: datetime, finish: datetime, floor: datetime) -> list[datetime]:
    """Концы окон станков других назначений, на которые залезает [start, finish): закреплённых или начавшихся раньше."""
    return [
        until for (other, machine), (since, until, fixed, _) in hulls.items()
        if machine in machines and other != group and since < finish and start < until
        and (fixed or max(since, floor) < start)
    ]


def place(
    *,
    tasks: Iterable[ProductionTask],
    task: ProductionTask,
    operation: ProductionOperation,
    operator_id: UUID,
    quantity: int | None,
    requested_start: datetime,
    calendar: DispatchCalendar,
    skills: dict[str, dict[UUID, OperatorSkill]],
    progress: Progress,
    now: datetime | None = None,
    machines: frozenset[str] | None = None,
) -> tuple[datetime, datetime]:
    """Окно доли монтажника с выбранного момента (machines — станки, выбранные в этой же команде; None — его нынешнее
    назначение): первое время, где она не залезает на уже идущую работу
    (начатую раньше этого момента, начатую по факту — затянувшуюся тоже, от «сейчас», — или прежние этапы этой же
    сборки), и не раньше его прежних этапов этой сборки. now — «сейчас» для затянувшейся работы (без него — только
    плановые окна). Прежние этапы — те, чей полуфабрикат доходит до этой операции по схеме (в цепочке — все
    меньшие номера); параллельная ветка той же сборки — просто другая работа монтажника. Работа, что стоит позже,
    не мешает — её потом сдвигает reflow. Хвост — на следующие рабочие дни, отсутствия (отпуск, больничный)
    перепрыгиваются."""
    seconds = share_seconds(task, operation, quantity, (operator_id,), skills)
    machine = calendar.machines_of(operation.id, (operator_id,)) if machines is None else machines
    held = {operator_id, *machine}
    every = nodes_of(tasks, progress, LoadClock(now, calendar, skills, progress) if now else None)
    hulls = machine_hulls(every.values(), {key: (node.start, node.finish) for key, node in every.items()}, calendar)
    own = calendar.machines.group(operation.id, (operator_id,)) if machines is None else None
    floor = plan_floor(now or requested_start, calendar)
    # Другие доли этой же операции на том же станке — тоже препятствие: станок один (ревью #1470).
    others = [
        node for node in every.values()
        if node.key != (operation.id, operator_id)
        and calendar.held(node) & (held if node.operation.id != operation.id else machine)
    ]
    foreign = calendar.foreign(machine, {node.operation.id for node in every.values()} | {operation.id}, requested_start)
    upstream = upstream_ids(task.operations, operation.id)
    earlier = [node for node in others if node.task.id == task.id and node.operation.id in upstream and operator_id in node.operator_ids]
    start = _whole_minute(max([requested_start, *(node.finish for node in earlier)]), calendar)
    for _ in range(500):
        finish = add_work_seconds(start, seconds, calendar.holidays, calendar.shift)
        hits = [
            node.finish for node in others
            if node.start < finish and start < node.finish
            and (node.start < start or node.fixed or node in earlier or node.operation.id == operation.id)
        ] + [until for since, until in calendar.absences.get(operator_id, ()) if since < finish and start < until] + [
            until for since, until, _, _ in foreign if since < finish and start < until
        ] + _hull_hits(hulls, machine, own, start, finish, floor)
        if not hits:
            return start, finish
        start = _whole_minute(max(hits), calendar)
    raise ProductionValidationError("Не нашлось окна для операции в пределах календаря")


def free_slot(
    *,
    tasks: Iterable[ProductionTask],
    operation: ProductionOperation,
    operator_ids: tuple[UUID, ...],
    seconds: int,
    earliest: datetime,
    now: datetime,
    calendar: DispatchCalendar,
    skills: dict[str, dict[UUID, OperatorSkill]],
    progress: Progress,
    task: ProductionTask | None = None,
) -> tuple[datetime, datetime]:
    """Первое окно бригады не раньше earliest, где она не залезает на закреплённую работу кого-то из людей (взятую —
    затянувшуюся тоже, от «сейчас», — сданную), на не начатую работу, что по плану начинается раньше (в прошлом — с
    «сейчас»), и на отсутствия. Остальная не начатая работа людей не мешает: её сдвигает reflow за это окно — правило то
    же, что у reflow (иначе окно встаёт за работой, а reflow её же двигает дальше — дыра и ложное «Сдвинуто»).
    С task мешают и прежние этапы этой сборки у тех же людей (как в place): их reflow за потребителя не сдвинет."""
    upstream = upstream_ids(task.operations, operation.id) if task is not None else frozenset()
    # Следующие этапы этой сборки (не взятые) не мешают: reflow всё равно ставит их за этим окном.
    downstream = {
        item.id for item in task.operations if operation.id in upstream_ids(task.operations, item.id)
    } if task is not None else set()
    floor = plan_floor(now, calendar)
    machine = calendar.machines_of(operation.id, operator_ids)
    held = {*operator_ids, *machine}
    every = nodes_of(tasks, progress, LoadClock(now, calendar, skills, progress))
    hulls = machine_hulls(every.values(), {key: (node.start, node.finish) for key, node in every.items()}, calendar)
    own = calendar.machines.group(operation.id, operator_ids)
    others = [
        node for node in every.values()
        if not (node.operation.id == operation.id and set(node.operator_ids) & set(operator_ids))
        and calendar.held(node) & (held if node.operation.id != operation.id else machine)
        and not (task is not None and node.task.id == task.id and node.operation.id in downstream and not node.fixed)
    ]
    # Станок занят тем, чего план не двигает (наладка, не живые задания), — как отсутствие.
    foreign = calendar.foreign(machine, {node.operation.id for node in every.values()} | {operation.id}, now)
    # Сначала — место, которое никого не сдвигает (ревью #1470, п. 3 и 5): окно в щели между работой тех же людей и
    # станка. Если такое есть в пределах GAP_HORIZON рабочего времени от earliest — берём его: вставка в начало плотной
    # очереди (после праздника, отпуска) двигала её всю — сотни долей. Нет — как раньше, работа после окна сдвигается.
    quiet = _quiet_slot(others, hulls, machine, own, operator_ids, calendar, foreign, seconds, earliest)
    if quiet is not None:
        return quiet
    start = _whole_minute(earliest, calendar)
    for _ in range(500):
        finish = add_work_seconds(start, seconds, calendar.holidays, calendar.shift)
        hits = [
            node.finish for node in others
            if (node.fixed or max(node.start, floor) < start
                or (task is not None and node.task.id == task.id and node.operation.id in upstream))
            and node.start < finish and start < node.finish
        ] + [
            until for operator_id in operator_ids for since, until in calendar.absences.get(operator_id, ())
            if since < finish and start < until
        ] + [until for since, until, _, _ in foreign if since < finish and start < until] + _hull_hits(
            hulls, machine, own, start, finish, floor)
        if not hits:
            return start, finish
        start = _whole_minute(max(hits), calendar)
    raise ProductionValidationError("Не нашлось окна для операции в пределах календаря")


# Насколько дальше «сейчас» (в рабочих секундах смены) окно может уйти, чтобы никого не сдвинуть.
GAP_HORIZON_SECONDS = 3 * 8 * 3600


def _quiet_slot(others, hulls, machine, own, operator_ids, calendar, foreign, seconds, earliest):
    """Первое окно не раньше earliest, где ничто тех же людей и станка не стоит (любая работа — препятствие), если оно
    начинается не дальше GAP_HORIZON_SECONDS рабочего времени от earliest; иначе None."""
    start = _whole_minute(earliest, calendar)
    limit = advance_clock(start, GAP_HORIZON_SECONDS, calendar.holidays, calendar.shift)
    for _ in range(500):
        if start > limit:
            return None
        finish = add_work_seconds(start, seconds, calendar.holidays, calendar.shift)
        hits = [node.finish for node in others if node.start < finish and start < node.finish] + [
            until for operator_id in operator_ids for since, until in calendar.absences.get(operator_id, ())
            if since < finish and start < until
        ] + [until for since, until, _, _ in foreign if since < finish and start < until] + [
            until for (other, key), (since, until, _, _) in hulls.items()
            if key in machine and other != own and since < finish and start < until
        ]
        if not hits:
            return start, finish
        start = _whole_minute(max(hits), calendar)
    return None


def _whole_minute(moment: datetime, calendar: DispatchCalendar) -> datetime:
    """Рабочий момент с точностью до минуты (вверх): план показывается в часах и минутах."""
    moment = next_working_moment(moment, calendar.holidays, calendar.shift)
    if moment.second or moment.microsecond:
        moment = next_working_moment(
            moment.replace(second=0, microsecond=0) + timedelta(minutes=1), calendar.holidays, calendar.shift,
        )
    return moment


def _batch(edge: OperationInput, task: ProductionTask) -> int:
    """Передаточная партия стрелки в изделиях задания: своя на ребре, иначе — всё задание (конец → начало).
    Партия, выбранная в авторасчёте, в задании не хранится; нахлёст, который она дала, reflow держит как запас."""
    return max(1, ceil(edge.transfer_batch)) if edge.transfer_batch is not None else task.quantity


def ready_by_input(
    consumer: Node,
    consumer_clock: int,
    edge: OperationInput,
    windows: Iterable[tuple[Node, tuple[datetime, datetime]]],
    calendar: DispatchCalendar,
) -> datetime:
    """Самый ранний старт потребителя i по стрелке j→i при окнах долей входа j (p — партия стрелки, τ — время одного
    изделия по окну на часах): start-lag S_i ≥ S_j + p·τ_j — первая партия входа готова (у раздробленного входа —
    у доли, что даст её раньше всех); finish-lag F_i ≥ F_j + p·τ_i — последняя партия потребителя не обгоняет конец
    входа. Партия целиком — ровно «после конца входа». consumer_clock — длительность потребителя на часах."""
    holidays, shift = calendar.holidays, calendar.shift
    batch = _batch(edge, consumer.task)
    first: datetime | None = None
    last: datetime | None = None
    for node, (start, finish) in windows:
        pieces = node.quantity or node.task.quantity
        ready = finish if batch >= pieces else advance_clock(
            start, ceil(Decimal(batch) * clock_between(start, finish, holidays, shift) / pieces), holidays, shift,
        )
        first = ready if first is None else min(first, ready)
        last = finish if last is None else max(last, finish)
    assert first is not None and last is not None
    pieces = consumer.quantity or consumer.task.quantity
    tail = consumer_clock - ceil(Decimal(min(batch, pieces)) * consumer_clock / pieces)
    return max(first, rewind_clock(last, tail, holidays, shift))


def _hard_bound(
    consumer: Node,
    consumer_clock: int,
    edge: OperationInput,
    windows: list[tuple[Node, tuple[datetime, datetime]]],
    calendar: DispatchCalendar,
) -> datetime:
    """Самый ранний старт потребителя при любом нахлёсте: после первого изделия входа (у раздробленного — у доли, что
    даст его раньше всех) и так, чтобы потребитель не кончился раньше входа (старт ≥ конец входа − его длительность на
    часах). Нахлёст мастера или авторасчёта с малой партией этим не отменяется."""
    holidays, shift = calendar.holidays, calendar.shift
    batch = 1
    first = min(
        finish if batch >= (node.quantity or node.task.quantity) else advance_clock(
            start, ceil(Decimal(batch) * clock_between(start, finish, holidays, shift) / (node.quantity or node.task.quantity)),
            holidays, shift,
        )
        for node, (start, finish) in windows
    )
    last = max(finish for _, (_, finish) in windows)
    return max(first, rewind_clock(last, consumer_clock, holidays, shift))


def input_floor(
    *,
    tasks: Iterable[ProductionTask],
    task: ProductionTask,
    operation: ProductionOperation,
    operator_ids: tuple[UUID, ...],
    quantity: int | None,
    seconds: int,
    now: datetime,
    calendar: DispatchCalendar,
    skills: dict[str, dict[UUID, OperatorSkill]],
    progress: Progress,
) -> datetime | None:
    """Самый ранний старт окна операции по входам при любом нахлёсте (_hard_bound по каждой стрелке); None — у входов
    нет плана. Окно, что не двигается, а только меняет длину (остаток после «Уже сделано»), не кончается раньше входа."""
    nodes = nodes_of(tasks, progress, LoadClock(now, calendar, skills, progress))
    span = clock_seconds(seconds, calendar.shift)
    consumer = Node((operation.id, None), task, operation, operator_ids, quantity, now, now, False)
    bounds = []
    for edge in operation.inputs:
        windows = [
            (node, (node.start, node.finish)) for node in nodes.values()
            if node.task.id == task.id and node.operation.id == edge.input_operation_id
            and not task.stage_done(edge.input_operation_id, progress.by_operation.get(edge.input_operation_id, Decimal(0)))
        ]
        if windows:
            bounds.append(_hard_bound(consumer, span, edge, windows, calendar))
    return max(bounds, default=None)


def inputs_ready(
    *,
    tasks: Iterable[ProductionTask],
    task: ProductionTask,
    operation: ProductionOperation,
    operator_ids: tuple[UUID, ...],
    quantity: int | None,
    now: datetime,
    calendar: DispatchCalendar,
    skills: dict[str, dict[UUID, OperatorSkill]],
    progress: Progress,
    seconds: int | None = None,
) -> datetime | None:
    """Самый ранний старт операции по её входам с их нынешними окнами (ready_by_input по каждой стрелке); None — у
    входов нет плана. Окно, перенесённое из прошлого в «сейчас», не встаёт раньше полуфабриката, который ещё делают.
    quantity — изделий в окне (None — весь тираж), seconds — его норма (None — норма доли на quantity): у начатого
    этапа окно на остаток, и готовность входов считается на него же."""
    nodes = nodes_of(tasks, progress, LoadClock(now, calendar, skills, progress))
    if seconds is None:
        seconds = share_seconds(task, operation, quantity, operator_ids, skills)
    span = clock_seconds(seconds, calendar.shift)
    consumer = Node((operation.id, None), task, operation, operator_ids, quantity, now, now, False)
    readies = []
    for edge in operation.inputs:
        windows = [
            (node, (node.start, node.finish)) for node in nodes.values()
            if node.task.id == task.id and node.operation.id == edge.input_operation_id
        ]
        if windows:
            readies.append(ready_by_input(consumer, span, edge, windows, calendar))
    return max(readies, default=None)


def _network_order(
    nodes: dict[NodeKey, Node],
    by_operation: dict[UUID, list[NodeKey]],
    rank,
) -> list[NodeKey]:
    """Узлы по рангу, но каждый — после долей всех своих входов (план внахлёст может ставить сборку раньше входа)."""
    waiting = {
        key: {other for edge in node.operation.inputs for other in by_operation.get(edge.input_operation_id, ())}
        for key, node in nodes.items()
    }
    consumers: dict[NodeKey, list[NodeKey]] = {}
    for key, inputs in waiting.items():
        for source in inputs:
            consumers.setdefault(source, []).append(key)
    left = {key: len(inputs) for key, inputs in waiting.items()}
    heap = [(rank(key), key) for key, count in left.items() if not count]
    heapify(heap)
    order: list[NodeKey] = []
    while heap:
        _, key = heappop(heap)
        order.append(key)
        for consumer in consumers.get(key, ()):
            left[consumer] -= 1
            if not left[consumer]:
                heappush(heap, (rank(consumer), consumer))
    seen = set(order)
    return order + sorted((key for key in nodes if key not in seen), key=rank)


def reflow(
    *,
    tasks: Iterable[ProductionTask],
    sources: dict[NodeKey, tuple[datetime, datetime] | None],
    pull: bool,
    now: datetime,
    calendar: DispatchCalendar,
    skills: dict[str, dict[UUID, OperatorSkill]],
    progress: Progress,
) -> dict[NodeKey, Move]:
    """Сдвиг плана (_reflow_once), затем окна станков: назначение резервирует станок одним окном от первой доли до
    последней (machine_hulls). Если тронутое назначение теперь залезает на окно станка другого — не закреплённого и не
    тронутого — назначения, работа того сдвигается за ним, и сдвиг идёт дальше по её людям и схеме (до 5 кругов)."""
    tasks = {task.id: task for task in tasks}
    moves: dict[NodeKey, Move] = {}
    current = dict(sources)
    for _ in range(5):
        found = _reflow_once(tasks=tasks.values(), sources=current, pull=pull, now=now, calendar=calendar,
                             skills=skills, progress=progress)
        moves.update(found)
        for task_id in {move.task.id for move in found.values()}:
            tasks[task_id] = apply_moves(tasks[task_id], [move for move in found.values() if move.task.id == task_id])
        if not calendar.machines.groups:
            break
        nodes = nodes_of(tasks.values(), progress, LoadClock(now, calendar, skills, progress))
        windows = {key: (node.start, node.finish) for key, node in nodes.items()}
        hulls = machine_hulls(nodes.values(), windows, calendar)
        touched = set(found) | set(current) | set(moves)
        pushed: dict[NodeKey, tuple[datetime, datetime]] = {}
        for (group, machine), (start, finish, _, keys) in hulls.items():
            if not touched & set(keys):
                continue
            for (other, same), (since, until, fixed, members) in hulls.items():
                if same != machine or other == group or fixed or touched & set(members) or not (since < finish and start < until):
                    continue
                for key in members:
                    node = nodes[key]
                    if key in pushed or node.fixed:
                        continue
                    seconds = share_seconds(node.task, node.operation, node.quantity, node.operator_ids, skills)
                    moved = _clear_of_absences(max(finish, plan_floor(now, calendar), node.start), seconds, node.operator_ids, calendar)
                    if moved != windows[key]:
                        pushed[key] = windows[key]
                        moves[key] = Move(node.task, node.operation, node.operator_ids, *moved)
                        tasks[node.task.id] = apply_moves(tasks[node.task.id], [moves[key]])
        if not pushed:
            break
        current = pushed
    return moves


def _reflow_once(
    *,
    tasks: Iterable[ProductionTask],
    sources: dict[NodeKey, tuple[datetime, datetime] | None],
    pull: bool,
    now: datetime,
    calendar: DispatchCalendar,
    skills: dict[str, dict[UUID, OperatorSkill]],
    progress: Progress,
) -> dict[NodeKey, Move]:
    """Сдвиг плана после изменения окон sources (в tasks они уже новые; значение — окно до изменения, None — доля
    поставлена впервые). Работа того же монтажника, стоявшая после изменённой, сдвигается, если теперь мешает; при
    pull (факт «раньше») подтягивается, если стояла вплотную.

    Связь по схеме входов — по каждой стрелке j→i с запаздываниями (ready_by_input): этап встаёт не раньше готовности
    первой партии входа и так, чтобы его хвост не обогнал конец входа; за ним — его потребители до финальной операции.
    Нахлёст сверх этого, который мастер поставил сам (или дал авторасчёт с меньшей партией), сохраняется как запас:
    опоздал вход на час — сборка уходит на час, а не остаётся на месте и не встаёт «после конца». Новая доля связь по
    схеме не двигает: следующий этап той же сборки мог нарочно идти внахлёст."""
    holidays, shift = calendar.holidays, calendar.shift
    floor = plan_floor(now, calendar)
    nodes = nodes_of(tasks, progress, LoadClock(now, calendar, skills, progress))
    old = {key: (node.start, node.finish) for key, node in nodes.items()}
    placed: set[NodeKey] = set()
    for key, before in sources.items():
        if key not in nodes:
            continue
        if before is None:
            old[key] = (nodes[key].start, nodes[key].start)
            placed.add(key)
        else:
            old[key] = before
    new = {key: (node.start, node.finish) for key, node in nodes.items()}
    # Работа связана по ресурсам: по людям и по станкам операции (станок общий для разных людей).
    by_operator: dict[object, list[NodeKey]] = {}
    by_operation: dict[UUID, list[NodeKey]] = {}
    held = {key: calendar.held(node) for key, node in nodes.items()}
    live = {node.operation.id for node in nodes.values()}
    for key, node in nodes.items():
        for resource in held[key]:
            by_operator.setdefault(resource, []).append(key)
        by_operation.setdefault(node.operation.id, []).append(key)
    order = _network_order(
        nodes, by_operation, lambda key: (old[key][0], 0 if key in sources else 1, old[key][1], str(key)),
    )
    index = {key: position for position, key in enumerate(order)}

    moves: dict[NodeKey, Move] = {}
    for key in order:
        node = nodes[key]
        if key in sources or node.fixed:
            continue
        start, _ = old[key]
        before = {
            other for resource in held[key] for other in by_operator[resource]
            if other != key and index[other] < index[key] and old[other][1] <= start + SEQUENCE_TOLERANCE
        }
        # Изменённое или уже сдвинутое окно тех же людей, вставшее на эту работу не позже её начала (не раньше «сейчас»:
        # не начатая работа в прошлом всё равно начнётся не раньше), — эта работа идёт за ним, даже если стояла раньше.
        before |= {
            other for resource in held[key] for other in by_operator[resource]
            if other != key and (other in sources or other in moves) and new[other] != old[other]
            and new[other][0] <= max(start, floor) and new[other][0] < old[key][1] and start < new[other][1]
        }
        edges = [
            (edge, [other for other in by_operation.get(edge.input_operation_id, ()) if other not in placed])
            for edge in node.operation.inputs
        ]
        # Связь по схеме двигает этап, только если изменился его вход: давнее нарушение порядка (вход затянулся) — не
        # повод двигать этап, который задели по другой причине (ревью #1470: команда трогает только своё).
        edges = [(edge, others) for edge, others in edges if others]
        if not any(new[other] != old[other] for _, others in edges for other in others):
            edges = []
        changed = [other for other in before if new[other] != old[other]]
        if not changed and not edges:
            continue
        seconds = share_seconds(node.task, node.operation, node.quantity, node.operator_ids, skills)
        # Работу двигает только то, что теперь на неё залезает (ревью #1470: окно, перенесённое из прошлого в «сейчас»,
        # не тащит за собой всю просроченную работу тех же людей — она остаётся с отметкой «план устарел»).
        lower = max((
            new[other][1] for other in before if new[other][0] < old[key][1] and start < new[other][1]
        ), default=None)
        lower_pull = max((new[other][1] for other in before), default=None)
        pullable = pull and any(
            new[other][1] < old[other][1]
            and work_seconds_between(old[other][1], start, holidays, shift) <= PULL_GAP_SECONDS
            for other in changed
        )
        if edges:
            span = clock_seconds(seconds, shift)
            was = max(
                ready_by_input(node, span, edge, [(nodes[other], old[other]) for other in others], calendar)
                for edge, others in edges
            )
            ready = max(
                ready_by_input(node, span, edge, [(nodes[other], new[other]) for other in others], calendar)
                for edge, others in edges
            )
            # Запас нахлёста: на сколько рабочего времени этап по плану стоял раньше готовности своих входов. Не начатая
            # работа в прошлом всё равно начнётся не раньше «сейчас» — время до него запасом не считается (иначе вход,
            # затянувшийся до «сейчас», давал «запас» в дни и этап вставал раньше своего входа).
            ahead = clock_between(max(start, floor), was, holidays, shift)
            bound = rewind_clock(ready, ahead, holidays, shift) if ahead else ready
            if ahead:
                # Запас не уводит этап раньше первой партии входа и не даёт ему кончиться раньше входа.
                bound = max(bound, *(
                    _hard_bound(node, span, edge, [(nodes[other], new[other]) for other in others], calendar)
                    for edge, others in edges
                ))
            lower = bound if lower is None else max(lower, bound)
            lower_pull = bound if lower_pull is None else max(lower_pull, bound)
            pullable = pullable or (
                pull and ready < was and work_seconds_between(was, start, holidays, shift) <= PULL_GAP_SECONDS
            )
        if lower is not None and lower > start:
            # Сдвинутое окно — не раньше «сейчас» по смене: цепочка от окна в прошлом не остаётся просроченной.
            target = max(lower, floor)
        elif pullable and lower_pull is not None:
            target = max(lower_pull, floor)
            if target >= start:
                continue
        else:
            continue
        # Сдвигаемое окно — не раньше первого изделия каждого входа и не с концом раньше входа, в том числе входа, чью
        # долю только что поставили (связь по схеме она не двигает, но и обогнать её сдвигом нельзя).
        hard = [
            _hard_bound(node, clock_seconds(seconds, shift), edge, [(nodes[other], new[other]) for other in others], calendar)
            for edge in node.operation.inputs
            if (others := by_operation.get(edge.input_operation_id, ()))
        ]
        target = max([target, *hard])
        moved = _clear_of_absences(target, seconds, node.operator_ids, calendar)
        # Мимо уже решённой работы тех же людей — закреплённой (взятой — затянувшейся тоже, от «сейчас»), окон, с которых
        # начался сдвиг, и работы раньше по очереди: окно, перенесённое в «сейчас», не встаёт поверх неё.
        overlap = ""
        foreign = calendar.foreign(calendar.machines_of(node.operation.id, node.operator_ids), live, now)
        for _ in range(200):
            hits = [
                other for resource in held[key] for other in by_operator[resource]
                if other != key and (other in sources or nodes[other].fixed or index[other] < index[key])
                and new[other][0] < moved[1] and moved[0] < new[other][1]
            ]
            busy = [until for since, until, _, _ in foreign if since < moved[1] and moved[0] < until]
            if not hits and not busy:
                break
            moved = _clear_of_absences(max([*(new[other][1] for other in hits), *busy]), seconds, node.operator_ids, calendar)
        else:
            overlap = ", ".join(sorted({
                f"{nodes[other].task.number} · этап {nodes[other].operation.position}" for other in hits
            } | {f"станок {calendar.machines.label(machine)} {_moment_text(since)}–{_moment_text(until)}"
                 for since, until, machine, _ in foreign if since < moved[1] and moved[0] < until}))
        if moved == old[key]:
            continue
        new[key] = moved
        moves[key] = Move(node.task, node.operation, node.operator_ids, *moved, overlap)
    return moves


def _moment_text(value: datetime) -> str:
    return f"{value:%d.%m %H:%M}"


def apply_moves(task: ProductionTask, moves: Iterable[Move]) -> ProductionTask:
    """Новые окна долей в задании (версия не меняется — её поднимает вызывающий один раз)."""
    windows: dict[UUID, dict[UUID, tuple[datetime, datetime]]] = {}
    for move in moves:
        for operator_id in move.operator_ids:
            windows.setdefault(move.operation.id, {})[operator_id] = (move.start, move.finish)
    if not windows:
        return task
    return replace(task, operations=tuple(
        operation.with_shares(tuple(
            replace(share, planned_start=windows[operation.id][share.operator_id][0],
                    planned_finish=windows[operation.id][share.operator_id][1])
            if share.operator_id in windows[operation.id] else share
            for share in operation.shares
        ), operation.assigned_by) if operation.id in windows else operation
        for operation in task.operations
    ))


@dataclass(frozen=True)
class Split:
    others: tuple[OperationShare, ...]  # доли остальных после раздела
    resized: frozenset[UUID]  # у кого изменились штуки — окно пересчитать от прежнего начала
    dropped: frozenset[UUID]  # у кого забрали все штуки


def split_shares(
    operation: ProductionOperation,
    task_quantity: int,
    operator_id: UUID,
    quantity: int,
) -> Split:
    """Штуки монтажнику. Бригада превращается в доли поровну на то, что осталось. Не хватает свободных штук —
    забираем у тех, кто заканчивает позже всех (так операция скорее закончится). У начатых и законченных долей
    штуки не забираются: монтажник уже работает, иначе ему не сдать выработку."""
    if quantity <= 0 or quantity > task_quantity:
        raise ProductionValidationError(f"Штук должно быть от 1 до {task_quantity}")
    others = [share for share in operation.shares if share.operator_id != operator_id]
    locked = {share.operator_id for share in others if share.started_at is not None or share.finished_at is not None}
    pieces = {share.operator_id: share.quantity for share in others}
    if others and others[0].quantity is None:
        rest = task_quantity - quantity
        for position, share in enumerate(others):
            pieces[share.operator_id] = rest // len(others) + (1 if position < rest % len(others) else 0)
        if any((pieces[value] or 0) <= 0 for value in locked):
            raise ProductionValidationError("Столько штук не раздать: кто уже взял операцию, остаётся с ней — дай меньше штук")
    excess = sum(value or 0 for value in pieces.values()) + quantity - task_quantity
    latest_first = sorted(
        (share for share in others if share.operator_id not in locked),
        key=lambda share: share.planned_finish.timestamp() if share.planned_finish else float("-inf"),
        reverse=True,
    )
    for share in latest_first:
        if excess <= 0:
            break
        take = min(excess, pieces[share.operator_id] or 0)
        pieces[share.operator_id] = (pieces[share.operator_id] or 0) - take
        excess -= take
    if excess > 0:
        raise ProductionValidationError("Столько штук не раздать: у начатых и законченных долей штуки не забираются — дай меньше штук")
    return Split(
        tuple(replace(share, quantity=pieces[share.operator_id]) for share in others if (pieces[share.operator_id] or 0) > 0),
        frozenset(share.operator_id for share in others if share.quantity != pieces[share.operator_id] and (pieces[share.operator_id] or 0) > 0),
        frozenset(share.operator_id for share in others if (pieces[share.operator_id] or 0) <= 0),
    )


def remainder(operation: ProductionOperation, task_quantity: int) -> int:
    """Нераспределённые штуки операции (бригада и «вся операция» — всё распределено)."""
    if not operation.shares:
        return task_quantity
    if not operation.split:
        return 0
    return max(0, task_quantity - sum(share.quantity or 0 for share in operation.shares))
