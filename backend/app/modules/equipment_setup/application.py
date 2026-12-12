"""Setup commands and transaction ports; persistence and shared physical occupancy are not implemented here."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import Enum
from hashlib import sha256
import json
from typing import Protocol
from uuid import UUID, uuid4

from app.shared.events import AuditEvent, OutboxMessage
from app.shared.http_auth import Principal
from app.shared.identity import Actor
from app.shared.notifications import notification_requested

from .recipes import review
from .domain import IssuedOperationRef, RecipeVersionRef, SetupStatus, SetupTask, SetupTransition, SetupValidationError


class SetupPermissionError(PermissionError):
    pass


class ConcurrentSetupUpdate(RuntimeError):
    pass


class SetupResourceConflict(RuntimeError):
    """The shared production resource adapter rejected this setup command."""

    pass


class SetupCommandConflict(ConcurrentSetupUpdate):
    pass


class SetupOperationUnavailable(SetupResourceConflict):
    """The exact issued operation exists, but setup cannot be planned on it; the message names the reason."""

    pass


SITES = frozenset({"ЦАР", "ЖУК"})
SITE_UNKNOWN = "Площадка не определена — назначьте исполнителя или выберите станок"
NOT_A_MACHINE = "Обеспечивающее оборудование не налаживается как станок операции"


@dataclass(frozen=True)
class SetupPerson:
    """Server-loaded employee; eligibility is activity and site, never a guessed job title."""

    actor: Actor
    site: str
    active: bool
    site_master: bool = False


@dataclass(frozen=True)
class IssuedSetupOperation:
    """site is fixed by the task (handed_to, else its executors); "" means the chosen machine decides it."""

    operation: IssuedOperationRef
    site: str
    eligible_machine_ids: tuple[UUID, ...]


@dataclass(frozen=True)
class SetupMachine:
    """A БД.ОБ unit: id is its record, inventory_number only the display copy (it can be renumbered)."""

    id: UUID
    site: str
    inventory_number: str = ""
    operational: bool = True  # False: «обеспечивающее» (compressor, chiller…) — never set up as a machine


class SetupContext(Protocol):
    """Reads use the same transaction. None means missing, inactive source, or unresolved exact identity.

    issued_operation verifies the production task/operation and issued card revision/ETK position together:
    None only when they do not exist; SetupOperationUnavailable names why an existing one can't take setup.
    machine resolves one physical БД.ОБ unit by its id, never a model or an inventory number. recipe_exists verifies the pinned
    version's applicability to that machine. These values must be loaded by adapters, never API DTOs.
    """

    def person(self, user_id: UUID) -> SetupPerson | None: ...
    def issued_operation(self, reference: IssuedOperationRef) -> IssuedSetupOperation | None: ...
    def machine(self, machine_id: UUID) -> SetupMachine | None: ...
    def recipe_exists(self, reference: RecipeVersionRef, machine_id: UUID) -> bool: ...


class SetupRepository(Protocol):
    def get(self, task_id: UUID) -> SetupTask | None: ...
    def save(self, task: SetupTask, *, expected_version: int) -> None:
        """Atomic insert (expected_version=0) or CAS; mismatch raises ConcurrentSetupUpdate."""
        ...


class SetupReservations(Protocol):
    """One port for the shared production/setup occupancy adapter, within this UOW transaction.

    reserve atomically checks conflicting physical-machine occupancy and reserves the task's window;
    for an existing reservation it verifies/retains that same reservation. It raises on conflict.
    release removes only this task's setup reservation. Both roll back with task/audit/outbox writes.
    No implementation here establishes production overlap protection or PostgreSQL concurrency safety.
    """

    def reserve(self, task: SetupTask) -> None: ...
    def release(self, task: SetupTask) -> None: ...
    def block(self, task: SetupTask) -> None:
        """Release active technician; retain machine only when explicitly unavailable.

        This is an execution transition, never a side effect of changing a planned window.
        """
        ...


class SetupAction(str, Enum):
    START = "start"
    BLOCK = "block"
    RESUME = "resume"
    READY = "ready"
    CANCEL = "cancel"


def _command_fields(key: str, version: int, minimum: int) -> None:
    if not isinstance(key, str) or not key.strip() or len(key) > 128:
        raise SetupValidationError("Нужен ключ команды длиной от 1 до 128 символов")
    if key != key.strip():
        raise SetupValidationError("Ключ команды не должен содержать пробелы по краям")
    if type(version) is not int or version < minimum:
        raise SetupValidationError("Некорректная ожидаемая версия задания")


@dataclass(frozen=True)
class AssignSetupCommand:
    idempotency_key: str
    expected_version: int
    operation: IssuedOperationRef
    machine_id: UUID
    technician_id: UUID
    recipe: RecipeVersionRef
    planned_start: datetime
    planned_finish: datetime

    def __post_init__(self) -> None:
        _command_fields(self.idempotency_key, self.expected_version, 0)
        if self.expected_version != 0:
            raise SetupValidationError("Новое задание требует ожидаемую версию 0")
        # Reuse the pure snapshot's validation without inventing recipe parameters.
        SetupTask.create(
            operation=self.operation, machine_id=self.machine_id, technician_id=self.technician_id,
            recipe=self.recipe, planned_start=self.planned_start, planned_finish=self.planned_finish,
            now=self.planned_start,
        )


OVERRIDE_REASON_MAX = 300


@dataclass(frozen=True)
class ChangeSetupCommand:
    idempotency_key: str
    expected_version: int
    task_id: UUID
    action: SetupAction
    reason: str = ""
    machine_available: bool | None = None
    override: bool = False  # «Подтвердить готовность, несмотря на выход за допуск»: only with `reason`

    def __post_init__(self) -> None:
        _command_fields(self.idempotency_key, self.expected_version, 1)
        if not isinstance(self.task_id, UUID) or not self.task_id.int:
            raise SetupValidationError("Нужен UUID задания наладки")
        if not isinstance(self.action, SetupAction):
            raise SetupValidationError("Неизвестная команда наладки")
        if not isinstance(self.reason, str):
            raise SetupValidationError("Причина должна быть текстом")
        object.__setattr__(self, "reason", self.reason.strip())
        if self.action is SetupAction.BLOCK:
            if not self.reason or type(self.machine_available) is not bool:
                raise SetupValidationError("Укажите причину блокировки и доступность станка")
        elif self.machine_available is not None:
            raise SetupValidationError("Доступность станка указывается только при блокировке")
        if type(self.override) is not bool or (self.override and self.action is not SetupAction.READY):
            raise SetupValidationError("Выход за допуск подтверждается только при готовности наладки")
        if self.override and not 1 <= len(self.reason) <= OVERRIDE_REASON_MAX:
            raise SetupValidationError(f"Укажите причину выхода за допуск (до {OVERRIDE_REASON_MAX} знаков)")


@dataclass(frozen=True)
class SetupCommandReceipt:
    key: str
    fingerprint: str
    result: SetupTask


class SetupCommands(Protocol):
    def claim(self, key: str) -> SetupCommandReceipt | None:
        """Serialize this key (including absent keys) until commit/rollback, returning a prior receipt."""
        ...

    def add(self, receipt: SetupCommandReceipt) -> None: ...


class SetupTransitions(Protocol):
    def add(self, transition: SetupTransition) -> None: ...


class SetupAudit(Protocol):
    def add(self, event: AuditEvent) -> None: ...


class SetupOutbox(Protocol):
    def add(self, message: OutboxMessage) -> None: ...


class SetupUnitOfWork(Protocol):
    tasks: SetupRepository
    commands: SetupCommands
    context: SetupContext
    reservations: SetupReservations
    transitions: SetupTransitions
    audit: SetupAudit
    outbox: SetupOutbox

    def __enter__(self): ...
    def __exit__(self, exc_type, exc, traceback): ...
    def commit(self) -> None: ...


def _json_value(value):
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()
    if isinstance(value, UUID):
        return str(value)
    raise TypeError(f"Unsupported command value: {type(value).__name__}")


def _fingerprint(command: AssignSetupCommand | ChangeSetupCommand, actor_id: UUID) -> str:
    payload = {"command": type(command).__name__, "actor_id": actor_id, "payload": asdict(command)}
    return sha256(json.dumps(payload, sort_keys=True, default=_json_value).encode()).hexdigest()


def _actor(principal: Principal, context: SetupContext) -> SetupPerson:
    if not isinstance(principal, Principal) or principal.service or principal.viewer is not None:
        raise SetupPermissionError("Нужна действующая личная сессия сотрудника")
    person = context.person(principal.actor.id)
    if person is None or person.actor.id != principal.actor.id or not person.active:
        raise SetupPermissionError("Сотрудник неактивен или не найден")
    return person


def _site(context: SetupContext, task: SetupTask, *, require_eligible_technician: bool = True) -> str:
    operation = context.issued_operation(task.operation)
    machine = context.machine(task.machine_id)
    if operation is None or operation.operation != task.operation:
        raise SetupValidationError("Выданная операция и точная ревизия ЭТК не найдены")
    if machine is None or machine.id != task.machine_id:
        raise SetupValidationError("Физический станок не найден")
    if not machine.operational:
        raise SetupValidationError(NOT_A_MACHINE)
    # "" = the task fixes no site (no handed_to, no executor): the chosen machine's site decides.
    site = operation.site or machine.site
    if not operation.site and site not in SITES:
        raise SetupOperationUnavailable(SITE_UNKNOWN)
    if site not in SITES or machine.site != site:
        raise SetupPermissionError("Операция и станок должны быть с одной известной площадки")
    if require_eligible_technician:
        if task.machine_id not in operation.eligible_machine_ids:
            raise SetupValidationError("Станок не подходит выданной операции ЭТК")
        technician = context.person(task.technician_id)
        if technician is None or technician.actor.id != task.technician_id or not technician.active:
            raise SetupValidationError("Назначенный наладчик неактивен или не найден")
        if technician.site != site:
            raise SetupPermissionError("Назначенный наладчик должен быть с площадки операции и станка")
    return site


def _authorize(principal: Principal, person: SetupPerson, site: str, *, manager: bool, task: SetupTask) -> None:
    if manager:
        if principal.full_access or (person.site_master and person.site == site):
            return
        raise SetupPermissionError("Назначать и отменять наладку может мастер своей площадки или администратор")
    if person.actor.id != task.technician_id or person.site != site:
        raise SetupPermissionError("Переход выполняет только назначенный наладчик своей площадки")


READY_REFUSED = "Готовность наладки подтверждает назначенный наладчик или мастер площадки станка"


def site_master_of(person: SetupPerson, site: str) -> bool:
    """«Мастер площадки» of the task's site — the same notion as the task list and «Назначить наладку»."""
    return person.site_master and site in SITES and person.site == site


def _authorize_ready(person: SetupPerson, site: str, task: SetupTask) -> bool:
    """«Подтвердить готовность наладки» / «Настроено по заданию» (owner 19.11.2026): the assigned technician of the
    site or the master of the task's site. Returns whether the master confirms on the technician's behalf."""
    if person.actor.id == task.technician_id and person.site == site:
        return False
    if site_master_of(person, site):
        return True
    raise SetupPermissionError(READY_REFUSED)


def _authorize_action(principal: Principal, person: SetupPerson, site: str, action: SetupAction, task: SetupTask) -> bool:
    """Who may run an action; True — a site master confirms readiness for the technician."""
    if action is SetupAction.READY:
        return _authorize_ready(person, site, task)
    _authorize(principal, person, site, manager=action is SetupAction.CANCEL, task=task)
    return False


def _replay(command, actor_id: UUID, uow: SetupUnitOfWork) -> tuple[SetupTask | None, str]:
    fingerprint = _fingerprint(command, actor_id)
    receipt = uow.commands.claim(command.idempotency_key)
    if receipt is not None and receipt.fingerprint != fingerprint:
        raise SetupCommandConflict("Ключ команды уже использован для другого запроса")
    return (receipt.result if receipt is not None else None), fingerprint


_STATUS_LABELS = {
    SetupStatus.NEW: "Назначена", SetupStatus.IN_PROGRESS: "В работе", SetupStatus.BLOCKED: "Заблокирована",
    SetupStatus.READY: "Готова", SetupStatus.CANCELLED: "Отменена",
}


def _journal(task: SetupTask, person: SetupPerson, now: datetime, uow: SetupUnitOfWork, action: str,
             command_key: str, extra: dict[str, str] | None = None) -> None:
    uow.audit.add(AuditEvent(
        id=uuid4(), aggregate_id=task.id, event_type=f"equipment_setup.{action}",
        actor=person.actor, occurred_at=now,
        details={"version": str(task.version), "status": task.status.value, "command_key": command_key, **(extra or {})},
    ))


def _notify(task: SetupTask, now: datetime, uow: SetupUnitOfWork) -> None:
    machine = uow.context.machine(task.machine_id)
    label = (machine.inventory_number if machine is not None else "") or str(task.machine_id)
    message = notification_requested(
        key=f"equipment_setup:{task.id}:{task.version}", now=now,
        title="Задание наладки", body=f"Станок {label}: {_STATUS_LABELS[task.status]}",
        kind="equipment_setup", reference=str(task.id), user_ids=(task.technician_id,),
    )
    if message is not None:
        uow.outbox.add(message)


def _save(task: SetupTask, command, fingerprint: str, person: SetupPerson,
          now: datetime, uow: SetupUnitOfWork, action: str, extra: dict[str, str] | None = None) -> SetupTask:
    uow.tasks.save(task, expected_version=command.expected_version)
    _journal(task, person, now, uow, action, command.idempotency_key, extra)
    _notify(task, now, uow)
    uow.commands.add(SetupCommandReceipt(command.idempotency_key, fingerprint, task))
    uow.commit()
    return task


def assign_setup_task(command: AssignSetupCommand, uow: SetupUnitOfWork, *,
                      principal: Principal, now: datetime) -> SetupTask:
    with uow:
        person = _actor(principal, uow.context)
        prior, fingerprint = _replay(command, person.actor.id, uow)
        if prior is not None:
            site = _site(uow.context, prior, require_eligible_technician=False)
            _authorize(principal, person, site, manager=True, task=prior)
            return prior
        task = SetupTask.create(
            operation=command.operation, machine_id=command.machine_id, technician_id=command.technician_id,
            recipe=command.recipe, planned_start=command.planned_start, planned_finish=command.planned_finish,
            now=now,
        )
        site = _site(uow.context, task)
        _authorize(principal, person, site, manager=True, task=task)
        if not uow.context.recipe_exists(task.recipe, task.machine_id):
            raise SetupValidationError("Версия рецепта для станка не найдена")
        uow.reservations.reserve(task)
        return _save(task, command, fingerprint, person, now, uow, "assigned")


_ACTIONS = {
    SetupAction.START: (frozenset({SetupStatus.NEW}), SetupStatus.IN_PROGRESS),
    SetupAction.BLOCK: (frozenset({SetupStatus.IN_PROGRESS}), SetupStatus.BLOCKED),
    SetupAction.RESUME: (frozenset({SetupStatus.BLOCKED}), SetupStatus.IN_PROGRESS),
    SetupAction.READY: (frozenset({SetupStatus.IN_PROGRESS}), SetupStatus.READY),
    SetupAction.CANCEL: (frozenset({SetupStatus.NEW, SetupStatus.IN_PROGRESS, SetupStatus.BLOCKED}), SetupStatus.CANCELLED),
}


def change_setup_task(command: ChangeSetupCommand, uow: SetupUnitOfWork, *,
                      principal: Principal, now: datetime) -> SetupTask:
    with uow:
        person = _actor(principal, uow.context)
        prior, fingerprint = _replay(command, person.actor.id, uow)
        if prior is not None:
            site = _site(uow.context, prior, require_eligible_technician=False)
            _authorize_action(principal, person, site, command.action, prior)
            return prior
        task = uow.tasks.get(command.task_id)
        if task is None:
            raise SetupValidationError("Задание наладки не найдено")
        cancelling = command.action is SetupAction.CANCEL
        # A manager must still be able to release setup after the assignee leaves or changes site.
        site = _site(uow.context, task, require_eligible_technician=not cancelling)
        by_site_master = _authorize_action(principal, person, site, command.action, task)
        if task.version != command.expected_version:
            raise ConcurrentSetupUpdate("Задание наладки уже изменилось — обновите данные")
        extra = (_readiness(task, uow, by="trials", override=command.override, reason=command.reason, allow_missing=False)
                 if command.action is SetupAction.READY else None)
        updated = _move(task, command.action, person, now, uow, reason="" if command.override else command.reason,
                        machine_available=command.machine_available, by_site_master=by_site_master, ready=extra)
        return _save(updated, command, fingerprint, person, now, uow, command.action.value, extra)


def _names(items) -> str:
    return ", ".join(item.label.strip().casefold() for item in items)


def _readiness(task: SetupTask, uow: SetupUnitOfWork, *, by: str, override: bool, reason: str, allow_missing: bool) -> dict[str, str]:
    """The review every road to «Готова» goes through: the verdicts are recomputed here from the LAST trial of every checked
    parameter of the recipe version the task pins (never from what a screen shows). Out of tolerance → refused unless the
    person says so explicitly with a reason. No trial → refused on the button path (`by` = "trials"); on «Настроено по
    заданию» (`by` = "configuration", the shop is still testing, owner/coordinator 12.12.2026) it is allowed but recorded:
    the checked parameters without a trial go into the event. What was decided goes into `equipment_setup.ready`."""
    recipe = uow.recipes.get(task.recipe.recipe_id, task.recipe.version)
    if recipe is None:
        raise SetupValidationError("Версия рецепта задания не найдена")
    verdicts = review(recipe, uow.recipes.trials(task.id, limit=10_000, offset=0))
    missing = [item for item in verdicts if item.verdict == "missing"]
    bad = [item for item in verdicts if item.verdict == "bad"]
    if missing and not allow_missing:
        raise SetupValidationError(f"Нет проб: {_names(missing)} — запишите пробы")
    if bad and not override:
        raise SetupValidationError(f"Вне допуска: {_names(bad)} — поправьте станок и запишите пробу заново "
                                   "или подтвердите готовность с причиной")
    return {
        "by": by,
        "verdicts": json.dumps([asdict(item) for item in verdicts], ensure_ascii=False),
        "without_trials": json.dumps([item.label for item in missing], ensure_ascii=False),
        "override": "true" if bad else "false",
        "out_of_tolerance": json.dumps([item.label for item in bad], ensure_ascii=False),
        "override_reason": reason if bad else "",
    }


def _move(task: SetupTask, action: SetupAction, person: SetupPerson, now: datetime, uow: SetupUnitOfWork, *,
          reason: str = "", machine_available: bool | None = None, by_site_master: bool = False,
          ready: dict[str, str] | None = None) -> SetupTask:
    """One existing transition with its reservation change and transition fact (not yet saved). The only way into «Готова»:
    it takes the reviewed `ready` details (see `_readiness`) — a road to READY that skipped the review cannot be written."""
    allowed, target = _ACTIONS[action]
    if target is SetupStatus.READY and not (ready and ready.get("by")):
        raise SetupValidationError("Готовность наладки подтверждается только после проверки проб")
    if task.status not in allowed:
        raise SetupValidationError("Недопустимый переход статуса наладки")
    updated, transition = task.transition(
        target, actor_id=person.actor.id, now=now, reason=reason, machine_available=machine_available,
        by_site_master=by_site_master,
    )
    if action in {SetupAction.START, SetupAction.RESUME}:
        uow.reservations.reserve(updated)
    elif target is SetupStatus.BLOCKED:
        uow.reservations.block(updated)
    elif target in {SetupStatus.READY, SetupStatus.CANCELLED}:
        uow.reservations.release(updated)
    uow.transitions.add(transition)
    return updated


# «Настроено по заданию» (owner 19.11.2026): the way from each open status to «Готова» — the same transitions as the
# buttons «Начать наладку» / «Продолжить наладку» and «Подтвердить готовность наладки».
_TO_READY = {
    SetupStatus.NEW: (SetupAction.START, SetupAction.READY),
    SetupStatus.BLOCKED: (SetupAction.RESUME, SetupAction.READY),
    SetupStatus.IN_PROGRESS: (SetupAction.READY,),
}
TASK_CLOSED = "Задание наладки уже закрыто — откройте карточку заново"


def ready_by_configuration(task_id: UUID, expected_version: int | None, uow: SetupUnitOfWork, *, principal: Principal,
                           now: datetime, record: Callable[[SetupUnitOfWork, SetupTask], None],
                           override: bool = False, reason: str = "") -> SetupTask:
    """«Настроено по заданию»: the assigned technician of the machine's site — or the master of that site (owner
    19.11.2026; the transition facts and the journal name who it was) — states the machine is set. The task goes
    to «Готова» through the existing transitions (reservations, transition facts, journal, one notification) and
    `record(uow, task)` writes what the machine holds now — all in one transaction. `expected_version` — the task
    version the screen showed (None: not checked). The same review as the button runs (`_readiness`): trials that exist
    must pass — out of tolerance needs `override` and a `reason`; checked parameters without a trial do not block this road
    but are written to `equipment_setup.ready` (`by` = "configuration", `without_trials`)."""
    with uow:
        person = _actor(principal, uow.context)
        task = uow.tasks.get(task_id)
        if task is None:
            raise KeyError("Задание наладки не найдено")
        site = _site(uow.context, task)
        by_site_master = _authorize_ready(person, site, task)
        if expected_version is not None and task.version != expected_version:
            raise ConcurrentSetupUpdate("Задание наладки уже изменилось — обновите данные")
        steps = _TO_READY.get(task.status)
        if steps is None:
            raise ConcurrentSetupUpdate(TASK_CLOSED)
        extra = _readiness(task, uow, by="configuration", override=override, reason=reason.strip(), allow_missing=True)
        if override and not 1 <= len(reason.strip()) <= OVERRIDE_REASON_MAX and extra["override"] == "true":
            raise SetupValidationError(f"Укажите причину выхода за допуск (до {OVERRIDE_REASON_MAX} знаков)")
        for action in steps:
            final = action is SetupAction.READY
            updated = _move(task, action, person, now, uow, by_site_master=by_site_master, ready=extra if final else None)
            uow.tasks.save(updated, expected_version=task.version)
            _journal(updated, person, now, uow, action.value, f"configuration:{task.id}:{updated.version}", extra if final else None)
            task = updated
        record(uow, task)
        _notify(task, now, uow)
        uow.commit()
        return task
