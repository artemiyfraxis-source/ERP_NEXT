"""Role/site-scoped reads. No current-techcard fallback or client-supplied employee scope."""

import json
from dataclasses import dataclass
from uuid import UUID

from app.shared.http_auth import Principal, section_allowed

from .recipes import trial_verdict
from .application import SITE_UNKNOWN, SITES, SetupOperationUnavailable, SetupPermissionError, site_master_of


@dataclass(frozen=True)
class MachineChoice:
    id: UUID  # the БД.ОБ unit
    name: str
    model: str
    site: str
    inventory_number: str = ""
    operator_set: bool = False  # БД.ОБ «Кто налаживает» = «Сам оператор»: a technician task never reaches the machine tile


@dataclass(frozen=True)
class ExecutorChoice:
    id: UUID
    name: str
    site: str


@dataclass(frozen=True)
class SetupViewer:
    actor_id: UUID
    site: str
    can_assign: bool
    writable: bool
    site_master: bool = False  # «Мастер площадки» of `site`: may also confirm readiness (owner 19.11.2026)


def read_viewer(uow, *, principal):
    with uow:
        person = _reader(principal, uow.context)
        master = person.site_master and person.site in {"ЦАР", "ЖУК"}
        # «Наладка оборудования» on view only (eqsetup, owner 20.11.2026): the screen reads, its buttons stay hidden.
        writable = principal.viewer is None and section_allowed(principal, ("eqsetup",), "edit")
        return SetupViewer(person.actor.id, person.site, principal.full_access or master, writable, master)


def _page(limit, offset):
    if type(limit) is not int or not 1 <= limit <= 200 or type(offset) is not int or offset < 0:
        raise ValueError("Неверные параметры страницы")


def _machine_scope(machine_id, principal, person, context):
    machine = context.machine(machine_id)
    if machine is None or machine.site not in {"ЦАР", "ЖУК"}:
        raise KeyError("Физический станок с известной площадкой не найден")
    if not principal.full_access and person.site != machine.site:
        raise SetupPermissionError("Станок другой площадки недоступен")
    return machine


def _reader(principal, context):
    if not isinstance(principal, Principal) or principal.service:
        raise SetupPermissionError("Нужна личная сессия сотрудника")
    person = context.person(principal.actor.id)
    if person is None or not person.active or person.actor.id != principal.actor.id:
        raise SetupPermissionError("Сотрудник неактивен или не найден")
    return person


def _may_read(principal, person, task, context):
    if principal.full_access:
        return
    machine = context.machine(task.machine_id)
    if machine is not None and machine.site in {"ЦАР", "ЖУК"} and person.site == machine.site and (person.site_master or task.technician_id == person.actor.id):
        return
    raise SetupPermissionError("Задание наладки недоступно сотруднику")


@dataclass(frozen=True)
class TaskView:
    """A task with what the reader needs to recognise it: project, item, operation name and the full label."""

    task: object
    operation: dict


def _described(uow, *tasks):
    """Views of these tasks; every operation label is resolved in ONE batched read, never task by task."""
    infos = uow.context.describe_operations(tuple(task.operation for task in tasks))
    return tuple(TaskView(task, info) for task, info in zip(tasks, infos, strict=True))


def read_task(task_id, uow, *, principal):
    with uow:
        person = _reader(principal, uow.context)
        task = uow.tasks.get(task_id)
        if task is None:
            raise KeyError("Задание наладки не найдено")
        _may_read(principal, person, task, uow.context)
        return _described(uow, task)[0]


def describe_task(task, uow):
    """The view of a task the caller has just written (no read check: the write itself was allowed)."""
    with uow:
        return _described(uow, task)[0]


def list_tasks(uow, *, principal, limit=100, offset=0):
    _page(limit, offset)
    with uow:
        person = _reader(principal, uow.context)
        scope = {}
        if not principal.full_access:
            scope["machine_ids"] = uow.context.machine_ids_for_site(person.site)
            if not person.site_master:
                scope["technician_id"] = person.actor.id
        return _described(uow, *uow.tasks.list(**scope, limit=limit, offset=offset))


def list_operations(uow, *, principal, limit=100, after=None):
    """The issued operations that need a machine — what «Назначить наладку» offers (hand work needs no setup).
    Only whoever may assign setup reads them. Paged by a keyset cursor (`after` = the `next_cursor` of the previous
    page): a task of another site is filtered out before the page is cut, so nothing silently falls off the end."""
    if type(limit) is not int or not 1 <= limit <= 200:
        raise ValueError("Неверные параметры страницы")
    with uow:
        person = _reader(principal, uow.context)
        if not (principal.full_access or site_master_of(person, person.site)):
            raise SetupPermissionError("Назначать наладку может мастер площадки")
        return uow.context.setup_operations(site=None if principal.full_access else person.site, limit=limit, after=after)


def read_readiness(task_id, uow, *, principal):
    """How the task was confirmed ready: by ("trials" / "configuration"), who, when, the verdicts and — for an override — the reason. None until then."""
    with uow:
        person = _reader(principal, uow.context)
        task = uow.tasks.get(task_id)
        if task is None:
            raise KeyError("Задание наладки не найдено")
        _may_read(principal, person, task, uow.context)
        events = uow.audit.for_aggregate(task.id, ("equipment_setup.ready",))
        if not events:
            return None
        event = events[-1]
        details = event.details
        return {"by": details.get("by", "trials"), "who": event.actor.name, "at": event.occurred_at, "override": details.get("override") == "true",
                "without_trials": json.loads(details.get("without_trials") or "[]"),
                "reason": details.get("override_reason", ""), "out_of_tolerance": json.loads(details.get("out_of_tolerance") or "[]"),
                "verdicts": json.loads(details.get("verdicts") or "[]")}


def list_machines(uow, *, principal, limit=100, offset=0, operation=None):
    _page(limit, offset)
    with uow:
        person = _reader(principal, uow.context)
        site = None if principal.full_access else person.site
        eligible = None
        if operation is not None:
            resolved = uow.context.issued_operation(operation)
            if resolved is None:
                raise KeyError("Точная выданная операция не найдена")
            if resolved.site:
                if not principal.full_access and resolved.site != person.site:
                    raise SetupPermissionError("Операция другой площадки недоступна")
                site = resolved.site
            elif not principal.full_access and person.site not in SITES:
                # The task fixes no site yet; the chosen machine will, but only among the viewer's own site.
                raise SetupOperationUnavailable(SITE_UNKNOWN)
            eligible = resolved.eligible_machine_ids
        return uow.context.machine_choices(site=site, eligible_ids=eligible, limit=limit, offset=offset)


def list_executors(machine_id, uow, *, principal, limit=100, offset=0):
    _page(limit, offset)
    with uow:
        person = _reader(principal, uow.context)
        machine = _machine_scope(machine_id, principal, person, uow.context)
        # No new technician role is inferred. These are active same-site identities,
        # not a promise of free time; command-time resource guards still apply.
        own_id = None if principal.full_access or person.site_master else person.actor.id
        return uow.context.executor_choices(site=machine.site, own_id=own_id, limit=limit, offset=offset)


def list_recipes(machine_id, uow, *, principal, limit=100, offset=0):
    _page(limit, offset)
    with uow:
        person = _reader(principal, uow.context)
        _machine_scope(machine_id, principal, person, uow.context)
        return uow.recipes.list_versions(machine_id, limit=limit, offset=offset)


def read_recipe(recipe_id, version, uow, *, principal):
    with uow:
        person = _reader(principal, uow.context)
        recipe = uow.recipes.get(recipe_id, version)
        if recipe is None:
            raise KeyError("Версия рецепта не найдена")
        _machine_scope(recipe.machine_id, principal, person, uow.context)
        return recipe


def list_trials(task_id, uow, *, principal, limit=100, offset=0):
    _page(limit, offset)
    with uow:
        person = _reader(principal, uow.context)
        task = uow.tasks.get(task_id)
        if task is None:
            raise KeyError("Задание наладки не найдено")
        _may_read(principal, person, task, uow.context)
        trials = uow.recipes.trials(task.id, limit=limit, offset=offset)
        # Each trial is judged by the recipe version it is pinned to, not by whatever recipe a screen has loaded.
        versions = {}
        for trial in trials:
            key = (trial.recipe_id, trial.recipe_version)
            if key not in versions:
                versions[key] = uow.recipes.get(*key)
        return tuple((trial, trial_verdict(versions[(trial.recipe_id, trial.recipe_version)], trial)) for trial in trials)


def readable_setup(machine_id, tasks, context, *, principal):
    """The open tasks of one machine this employee may read, which of them they may confirm («Настроено по заданию»:
    the assignee or the master of the machine's site) and whether its setup journal is theirs to read — the same rules
    as the task list: an administrator reads everything; otherwise only a machine of their own site, the site master
    all its tasks, anyone else only the tasks assigned to them. Another site or no personal session → ((), set(), False)."""
    try:
        person = _reader(principal, context)
        if not principal.full_access:
            _machine_scope(machine_id, principal, person, context)
    except (SetupPermissionError, KeyError):
        return (), set(), False
    machine = context.machine(machine_id)
    master = machine is not None and site_master_of(person, machine.site)
    readable, confirmable = [], set()
    for task in tasks:
        try:
            _may_read(principal, person, task, context)
        except SetupPermissionError:
            continue
        readable.append(task)
        if principal.viewer is None and (master or (task.technician_id == person.actor.id
                                                    and machine is not None and person.site == machine.site)):
            confirmable.add(task.id)
    return tuple(readable), confirmable, True


def may_record_by_hand(machine_id, context, *, principal):
    """«Настроено вручную»: an administrator on any machine; anyone else with a personal session only on a machine of
    their own site (a machine with no known site — whoever may edit the screen)."""
    person = _reader(principal, context)
    if principal.full_access or context.machine(machine_id) is None:
        return
    _machine_scope(machine_id, principal, person, context)
