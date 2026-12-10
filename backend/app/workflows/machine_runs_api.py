"""HTTP: «Выполнение задания» on the ОБ.019 card (owner 19.11.2026, plan «Станки вне проекта», S2). Rules:
production/machine_runs.py; the write itself is the card's write queue (machine_writes_api.py), the start — the card's
«Пуск» (machine_control_api.py).

- `GET  /api/production/machines/card/{ОБ}/run` (view) → `{run, manual, link_ok, problem, can_edit, can_control}`: the
  machine's newest run with live progress (done of planned from T.Finish), the manual job running on it.
- `POST /api/production/machines/card/{ОБ}/run` (edit) `{kind: "cutting", group_id, length_mm, values?, confirm_state,
  expected_source, expected_active_run_id}` or `{kind: "manual", job_id, values?, confirm_state,
  expected_active_run_id}` → the queued write that starts a run. Cutting uses the source guard from the transfer
  preview; both kinds compare the active run UUID/null under the machine lock (409 → refresh and confirm again).
  Cutting without `values`
  writes the ETK plan (the same words as «Передать на станок»); with `values` — those (the drawing edited by hand) plus
  the ETK marking (422 «Маркировка: …» when it is blocked, nothing written). While a run of the job has no machine count
  (`done_unknown`) both are refused (422 «Счёт станка неизвестен — введите тираж») unless the operator typed «Тираж»
  himself: `values.total_set` with `typed_tirage: true`. A typed «Тираж» over the job's remaining (planned − known done,
  an upper bound while a count is unknown) by E needs `over_confirm: E` (else 422 «Сверх задания +E шт — подтвердите»),
  journalled with the write. Every kind is refused (409 «Сначала завершите прошлый прогон — введите, сколько нарезано»)
  while the machine's newest cutting run is open or lost with an unknown count (production/machine_runs.count_unknown);
  «Новый тираж» too.
  A manual job writes `values` plus its own order number «R-000001», product line and planned quantity.
- The same POST accepts `{kind: "wire", wire, values, expected_active_run_id, confirm_state}` for a standalone
  batch. Values include a positive quantity, length and all confirmed geometry. The client stages recipe/reference
  values before confirmation; this endpoint never injects later changes from the mutable wire recipe.
- `POST .../run/reset` `{expected_active_run_id, confirm_state}` prepares «Новый тираж»: preserves the old run's
  count, sets D22 to the fresh D649 counter and clears job/marking fields. With `{reset_counters: true, seen_total,
  seen_batch}` (owner 23.11.2026) the same one command first zeroes D649/D645 (runner 1.5.2, production/machine_writes
  `enqueue_reset_counters`) and writes the target 0; otherwise D649/D645 are not written.
- `POST /api/production/machines/card/{ОБ}/run/close` (edit) `{run_id, counted?}` for a cutting run (open, or a lost
  re-send — `run.lost`) → closed with the machine count, else with `counted` «сколько нарезано» (`count_source`
  operator; without it 422 while the machine count is unknown — GET shows `run.count_known`); the hand-in in «Мои
  задания» is pre-filled with it, the operator confirms there; for a manual run also
  `{version, good, defect, defect_reason, material, material_note}` → the manual job is finished (`count_source` plc, or
  «Вручную» with a mark: `counter_reset` when the counter went back, `counter_unread` when it was not read). Refused
  while the machine cuts (103/104/106): «Стоп» first. `counted` above the run's own tirage by E needs
  `count_over_confirm: E` (else 422 «Больше тиража прогона на +E шт — подтвердите»), journalled.
- `POST /api/production/machines/card/{ОБ}/runs/{run_id}/count` (edit) `{count, expected, reason, over_confirm?}` —
  «Исправить счёт»: the operator's count of a closed cutting run corrected (409 for a count the machine gave, 409 when
  `expected` is not the stored count, 409 while a run of the same job is open on the machine — its tirage came from the
  old count; the same over-tirage rule), kept in the run's `count_fixes` and journalled → the run view. The queue rows list such runs as `operator_counts`.
- `GET  /api/production/machines/runs/cutting/{group_id}` (view) → `{runs}`: closed machine runs of the group (and frozen
  lost re-sends) not handed in yet (no output of that length after the run closed), summed per length by the same
  count as the queue's «сделано» (machine_runs.job_count) — «Сдать группу» pre-fills from them."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.modules.production import machine_runs as runs
from app.modules.production import machine_writes as commands
from app.modules.production import machines as rules
from app.modules.production import manual_jobs as manual
from app.modules.production.api import production_uow_factory
from app.modules.production.execution import end_own_downtime
from app.modules.references.infrastructure import EquipmentMachineRow
from app.shared.clock import moscow_now
from app.shared.events import AuditEvent
from app.shared.http_auth import Principal
from app.shared.identity import Actor

from .machine_writes_api import (COUNT_UNKNOWN, _can_edit, _closed, _confirm, _enqueue, _journal, _link, _wire_choices,
                                 _wire_plan, can_control, confirm_active_run, confirmed_transfer_plan, ExpectedSource,
                                 locked_link, cutting_run, latin, machines_edit_principal, marking_writes,
                                 refuse_unknown_run, refuse_when_done, refuse_when_unknown, refuse_while_manual,
                                 settle_run, transfer_summary)
from .cutting_run_handins import group_runs, run_moment
from .machines_api import Reader
from .manual_jobs_api import view as manual_view
from .ob019_setup import wire_label

router = APIRouter(prefix="/api/production/machines", tags=["production"])
Factory = Annotated[Callable, Depends(production_uow_factory)]
Now = Annotated[datetime, Depends(moscow_now)]
Writer = Annotated[Principal, Depends(machines_edit_principal)]


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RunPayload(Payload):
    kind: Literal["cutting", "manual", "wire"]
    group_id: UUID | None = None
    length_mm: str = Field(default="", max_length=20)
    job_id: UUID | None = None
    wire: str = Field(default="", max_length=200)
    values: dict[str, str | int | float] = Field(default_factory=dict, max_length=len(rules.OB019_FIELDS))
    confirm_state: int | None = None
    expected_source: ExpectedSource | None = None
    expected_active_run_id: UUID | None = None
    # A typed «Тираж» over the job's remaining: the excess E the operator confirmed («Сверх задания +E шт»).
    over_confirm: int | None = Field(default=None, ge=0, le=100000)
    # «Тираж» typed by the operator (not the plan's): the only way to write a job whose «сделано» is unknown.
    typed_tirage: bool = False


class ResetPayload(Payload):
    expected_active_run_id: UUID | None
    confirm_state: int
    # «Обнулить счётчик» in the same confirmation (owner 23.11.2026): D649 / D645 → 0 first, then the new batch with the
    # target 0. `seen_*` — the counters the window showed («Сделано 2056 → 0, пучок 6 → 0»).
    reset_counters: bool = False
    seen_total: int | None = Field(default=None, ge=0, le=0xFFFFFFFF)
    seen_batch: int | None = Field(default=None, ge=0, le=0xFFFFFFFF)


class ClosePayload(Payload):
    run_id: UUID
    # A cutting run whose machine count is unknown (no fresh counter, counter reset): «сколько нарезано», шт.
    counted: int | None = Field(default=None, ge=0, le=100000)
    # `counted` above the run's own tirage: the excess E the operator confirmed («Больше тиража прогона на +E шт»).
    count_over_confirm: int | None = Field(default=None, ge=0, le=100000)
    # A manual run finishes its manual job.
    version: int | None = Field(default=None, ge=1)
    good: int | None = Field(default=None, ge=0, le=manual.LIMIT)
    defect: int = Field(default=0, ge=0, le=manual.LIMIT)
    defect_reason: str = Field(default="", max_length=300)
    material: Literal["pending", "not_issued", "issued"] = "pending"
    material_note: str = Field(default="", max_length=300)


def _live(session, equipment_id: UUID, now: datetime) -> tuple[dict[int, int], bool, str]:
    snapshot = session.get(rules.MachineSnapshotRow, equipment_id)
    code = rules.link_status(snapshot, now)
    return rules.snapshot_words(snapshot), code == "ok", "" if code == "ok" else rules.LINK_TEXTS[code][0]


def _manual_view(session, job: manual.ManualJobRow | None) -> dict | None:
    return None if job is None else manual_view(job, session.get(EquipmentMachineRow, job.equipment_id))


@router.get("/card/{inventory}/run")
def run_state(inventory: str, principal: Reader, factory: Factory, now: Now) -> dict:
    with factory() as uow:
        session = uow.session
        link = _link(session, inventory)
        commands.latest(session, link.equipment_id, now, limit=1)  # what timed out meanwhile shows as such
        settle_run(uow, link.equipment_id, now)
        words, link_ok, problem = _live(session, link.equipment_id, now)
        row = runs.current(session, link.equipment_id)
        view = runs.view(row, words, link_ok) if row is not None else None
        if view is not None:
            # «Завершить» takes the machine's count now; false — the screen asks «Сколько нарезано, шт» first.
            view["count_known"] = (runs.close_count(session, row, words, link_ok) is not None
                                   if runs.is_open(row) or runs.lost(row) else view["machine_count"] is not None)
        result = {"run": view,
                  "expected_active_run_id": str(row.id) if runs.is_open(row) else None,
                  "manual": _manual_view(session, manual.running(session, link.equipment_id)),
                  "link_ok": link_ok, "problem": problem, "can_edit": _can_edit(principal),
                  "can_control": can_control(principal)}
        uow.commit()
    return result


def _whole(value: object) -> int | None:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _wire_run(uow, link, payload: RunPayload, principal: Principal, now: datetime) -> dict:
    """Prepare a confirmed standalone batch; a resend changes only explicitly entered values."""
    session = uow.session
    if "expected_active_run_id" not in payload.model_fields_set:
        raise HTTPException(409, "Обновите карточку и подтвердите загрузку тиража")
    name = wire_label(payload.wire)
    choices = {item["label"].casefold(): item["label"] for item in _wire_choices(session, link)}
    if name.casefold() not in choices:
        raise HTTPException(422, "Выберите провод из справочника или сохранённых настроек")
    name = choices[name.casefold()]
    refuse_while_manual(session, link.equipment_id)
    previous = runs.current(session, link.equipment_id)
    same = runs.is_open(previous) and runs.same_job(runs.info(previous), runs.wire(name, "", None))
    old = runs.info(previous) if same else {}
    values: dict[str, object] = dict(payload.values)
    quantity = _whole(values.get("total_set"))
    if quantity is None:
        raise HTTPException(422, "Тираж: целое число штук больше нуля")
    length = str(values.get("length_mm", old.get("length_mm", "")))
    plan = _wire_plan(session, link, name, length)
    if not same:
        # The full reviewed geometry is authoritative. Recomputing recipe defaults here would silently inject
        # settings changed since the preview, including a speed omitted because it matched the machine then.
        required = ("length_mm", "strip_front_mm", "pull_front_mm", "strip_back_mm", "pull_back_mm",
                    "diameter_mm", "knife_back_mm")
        values = {**{item.key: item.value for item in marking_writes(plan, new_job=True)}, **values}
        missing = [rules.OB019_FIELDS[key].label for key in required if key not in values]
        if missing:
            raise HTTPException(422, "Для нового провода не задано: " + ", ".join(missing))
        values["order_number"] = ""
        values["order_quantity"] = 0
        values["product"] = plan["job"]["product"]
    run = runs.wire(name, length, quantity)
    run["expect"] = {**(old.get("expect") or {}), **runs.expect(values, empty=True)}
    writes = [commands.FieldWrite(key, value) for key, value in values.items()]
    return _enqueue(uow, link, principal, "transfer", writes, f"Загрузить тираж: {run['label']}", now, run=run)


def _over_remaining(plan: dict, payload: RunPayload) -> str:
    """A «Тираж» typed over the job's remaining (planned − known done) by E: 422 until the operator confirms exactly E;
    then journalled with the write («сверх задания +E шт»). While a run of the job has no count (`done_unknown`) the
    remaining is at most planned − known done: the same bound."""
    typed = _whole(payload.values.get("total_set"))
    if typed is None:
        return ""
    excess = typed - plan["quantity"]
    if excess <= 0:
        return ""
    if payload.over_confirm != excess:
        raise HTTPException(422, f"Сверх задания +{excess} шт — подтвердите")
    return f"; сверх задания +{excess} шт"


def _run_worker(uow, payload: RunPayload, principal: Principal) -> Actor | None:
    """Чей простой кончается с прогоном: исполнитель работы, а не тот, кто нажал за него (мастер запускает прогон
    монтажнику — кончается простой монтажника). Ручная работа — её исполнитель; резка — назначенный на операции группы
    (нажал один из них — он; назначен один — он; несколько и нажал не из них — неизвестно, простой не трогается);
    отдельная партия провода исполнителя не имеет — тот, кто нажал."""
    actor = principal.actor
    if payload.kind == "manual":
        job = uow.session.get(manual.ManualJobRow, payload.job_id) if payload.job_id else None
        if job is None:
            return None
        return actor if job.operator_id == actor.id else Actor(id=job.operator_id, name=job.operator_name, department="")
    if payload.kind == "cutting":
        if payload.group_id is None:
            return None
        people: list = []
        for member in uow.cutting.members(payload.group_id):
            task = uow.production.get(member.task_id)
            operation = next((item for item in task.operations if item.id == member.operation_id), None) if task else None
            if operation is not None:
                people.extend(operation.operator_ids)
        people = list(dict.fromkeys(people))
        if actor.id in people:
            return actor
        if len(people) != 1:
            return None
        operator = uow.operators.get(people[0])
        return Actor(id=people[0], name=operator.name if operator else "", department="")
    return actor


def _noted(result: dict, notes: list[str]) -> dict:
    """Ответ «Передать на станок» с предупреждениями (закончен простой того, кто начал прогон)."""
    return {**result, "warnings": notes} if notes else result


@router.post("/card/{inventory}/run")
def start_run(inventory: str, payload: RunPayload, principal: Writer, factory: Factory, now: Now) -> dict:
    with factory() as uow:
        session = uow.session
        link = locked_link(session, inventory)
        _confirm(session, link, payload.confirm_state)
        job = (runs.cutting(payload.group_id, payload.length_mm, "", None) if payload.kind == "cutting"
               else runs.wire(wire_label(payload.wire), "", None) if payload.kind == "wire"
               else runs.manual(payload.job_id, "", None))
        confirm_active_run(session, link.equipment_id, payload.expected_active_run_id, job)
        refuse_unknown_run(session, link.equipment_id, now)
        # Прогон станка — начало работы: открытый простой его исполнителя кончается (walk 08.12, myops F4); отказ ниже
        # откатывает и это.
        worker = _run_worker(uow, payload, principal)
        notes = (end_own_downtime(uow, worker, principal.actor, now, started=f"прогон станка {inventory}")
                 if worker is not None else [])
        if payload.kind == "wire":
            return _noted(_wire_run(uow, link, payload, principal, now), notes)
        if payload.kind == "cutting":
            if payload.group_id is None or not payload.length_mm.strip():
                raise HTTPException(422, "Выберите задание резки")
            refuse_while_manual(session, link.equipment_id)
            plan = confirmed_transfer_plan(session, link, payload.group_id, payload.length_mm,
                                           payload.expected_source, now)
            summary = transfer_summary(plan)
            if payload.values:
                # A finished job is refused here too: a «Тираж» typed over it would cut the batch twice.
                refuse_when_done(plan)
                if plan.get("done_unknown") and not (payload.typed_tirage and "total_set" in payload.values):
                    # The plan's «Тираж» sent back as a value is not the operator's: it could cut the unknown run again.
                    raise HTTPException(422, COUNT_UNKNOWN)
                summary += _over_remaining(plan, payload)
                # A size missing in the ETK comes with the values the first time (a re-send of the open run of this job,
                # e.g. «Тираж» changed, keeps what is on the machine); the ETK marking goes with them as without (a
                # blocked marking refuses the whole job, nothing is written). A marking value typed wins.
                typed = {field.label for key in payload.values if (field := rules.OB019_FIELDS.get(key)) is not None}
                last = runs.current(session, link.equipment_id)
                again = runs.is_open(last) and runs.same_job(runs.info(last), runs.cutting(payload.group_id,
                                                                                           payload.length_mm, "", None))
                # The open run of this job written again (e.g. «Тираж» only): its length, order and product stay as the
                # run wrote them (a length typed for a job the ETK lacked keeps its guard, the plan's is not written
                # back over the operator's) — unless typed now.
                kept = (runs.info(last) or {}).get("expect") if again else None
                missing = [] if again else [label for label in plan["blocking"] if label not in typed]
                if missing:
                    raise HTTPException(422, "В ЭТК не задано: " + ", ".join(missing))
                writes = [commands.FieldWrite(key, value) for key, value in payload.values.items()]
                # The job's length, order and product as the plan has them unless typed: what the run expects on the
                # machine before «Пуск» (production/machine_runs.start_blocker).
                identity = {row["key"]: row["value"] for row in plan["rows"] if row["key"] == "length_mm"} | {
                    key: plan["job"].get(key) for key in ("order_number", "product")}
                writes += [commands.FieldWrite(key, value) for key, value in identity.items()
                           if kept is None and key not in payload.values and value not in ("", None)]
                writes += [item for item in marking_writes(plan, new_job=not again) if item.key not in payload.values]
                run = cutting_run({**plan, "quantity": _whole(payload.values.get("total_set")) or plan["quantity"]},
                                  payload.length_mm, payload.values)
                if kept is not None:
                    run["expect"] = {**kept, **runs.expect(payload.values)}
            else:
                if plan["blocking"]:
                    raise HTTPException(422, "В ЭТК не задано: " + ", ".join(plan["blocking"]))
                refuse_when_done(plan)
                refuse_when_unknown(plan)
                writes = [commands.FieldWrite(row["key"], row["value"]) for row in plan["rows"] if row["value"] is not None]
                writes += [commands.FieldWrite(key, value) for key, value in plan["job"].items() if value not in ("", None)]
                current = runs.current(session, link.equipment_id)
                new_job = not (runs.is_open(current) and runs.same_job(runs.info(current), job))
                writes += marking_writes(plan, new_job=new_job)
                run = cutting_run(plan, payload.length_mm)
            return _noted(_enqueue(uow, link, principal, "transfer", writes, summary, now, run=run), notes)
        job = session.get(manual.ManualJobRow, payload.job_id) if payload.job_id else None
        if job is None or job.equipment_id != link.equipment_id:
            raise HTTPException(404, "Работа этого станка не найдена")
        if job.status != "running":
            raise HTTPException(409, f"Работа {manual.number_text(job.number)} уже "
                                     f"{manual.STATUS_TEXTS[job.status][0].lower()}")
        values: dict[str, object] = dict(payload.values)
        if job.length_mm is not None:
            values.setdefault("length_mm", format(job.length_mm, "f"))
        if job.quantity_planned:
            # Written again after part of it was made: only the rest (the run keeps counting from its first start).
            done = runs.done_before(session, link.equipment_id, runs.manual(job.id, "", None), now)
            values.setdefault("total_set", max(job.quantity_planned - done, 0))
        values.setdefault("order_number", manual.plc_number(job.number))
        product = " ".join(part for part in (job.wire, f"L{format(job.length_mm.normalize(), 'f')}"
                                             if job.length_mm is not None else "") if part)
        if product:
            values.setdefault("product", latin(product))
        writes = [commands.FieldWrite(key, value) for key, value in values.items()]
        label = " · ".join(part for part in (manual.number_text(job.number), job.wire,
                                             f"{format(job.length_mm.normalize(), 'f').replace('.', ',')} мм"
                                             if job.length_mm is not None else "") if part)
        run = {**runs.manual(job.id, label, _whole(values.get("total_set"))), "expect": runs.expect(values)}
        return _noted(_enqueue(uow, link, principal, "transfer", writes, f"Передать на станок: работа {label}", now,
                               run=run), notes)


@router.post("/card/{inventory}/run/reset")
def reset_run(inventory: str, payload: ResetPayload, principal: Writer, factory: Factory, now: Now) -> dict:
    """Explicit new-batch preparation: target equals the live counter; never write a PLC counter register."""
    with factory() as uow:
        session = uow.session
        link = locked_link(session, inventory)
        _confirm(session, link, payload.confirm_state)
        settle_run(uow, link.equipment_id, now)
        previous = runs.current(session, link.equipment_id, for_update=True)
        active = str(previous.id) if runs.is_open(previous) else None
        if active != (str(payload.expected_active_run_id) if payload.expected_active_run_id else None):
            raise HTTPException(409, "Задание на станке изменилось — обновите карточку и подтвердите новый тираж")
        refuse_while_manual(session, link.equipment_id)
        refuse_unknown_run(session, link.equipment_id, now)
        if runs.is_open(previous) and (previous.status in commands.OPEN or runs.pending(previous)):
            raise HTTPException(409, runs.CLOSE_CHECKING)
        if payload.reset_counters and (payload.seen_total is None or payload.seen_batch is None):
            raise HTTPException(422, "Обнуление счётчика: нужны показанные значения «сделано» и «пучок»")
        # Reuse the normal counter age, link and idle checks. Only the absolute target is used below.
        try:
            _, quantity = commands.quantity_as_target([commands.FieldWrite("total_set", 1)],
                session.get(rules.MachineSnapshotRow, link.equipment_id), now)
            if payload.reset_counters:
                quantity = {**quantity, "counter": 0}  # the counters become 0 first, the target follows them
            values = {"total_set": quantity["counter"], "order_quantity": 0, "order_number": "", "product": "",
                      **{item.key: item.value for item in marking_writes({}, new_job=True)}}
            writes = [commands.FieldWrite(key, value) for key, value in values.items()]
            if payload.reset_counters:
                row, expired = commands.enqueue_reset_counters(
                    session, equipment_id=link.equipment_id, seen_total=payload.seen_total,
                    seen_batch=payload.seen_batch, writes=writes,
                    summary=f"Новый тираж с обнулением счётчика: сделано {payload.seen_total} → 0, "
                            f"пучок {payload.seen_batch} → 0",
                    actor_id=principal.actor.id, actor_name=principal.actor.name, now=now)
            else:
                row, expired = commands.enqueue(session, equipment_id=link.equipment_id, purpose="settings",
                    writes=writes, summary="Новый тираж",
                    actor_id=principal.actor.id, actor_name=principal.actor.name, now=now)
        except commands.MachineCommandRefused as error:
            raise HTTPException(409, str(error)) from error
        except rules.MachineWriteInvalid as error:
            raise HTTPException(422, str(error)) from error
        _closed(uow, expired, principal.actor, now)
        # A lost re-send (not open, so not closed below) stops counting: the new batch's pieces are not its job's.
        runs.freeze_lost(session, link.equipment_id, now)
        if runs.is_open(previous):
            words, link_ok, _problem = _live(session, link.equipment_id, now)
            closed = runs.close(previous, words, link_ok, now, principal.actor.name, "Новый тираж")
            count = closed.get("machine_count")
            _journal(uow, link.equipment_id, "run_closed", principal.actor, now,
                     f"Задание завершено: {closed.get('label', '')} — "
                     + (f"по станку {count} шт" if count is not None else "счёт станка неизвестен"),
                     command_id=str(previous.id))
        _journal(uow, link.equipment_id, "write_queued", principal.actor, now,
                 (f"Новый тираж: обнулить счётчик (сделано {payload.seen_total} → 0, пучок {payload.seen_batch} → 0), "
                  "записать цель 0; очистить маркировку и связь с заданием") if payload.reset_counters else
                 f"Новый тираж: записать цель {quantity['counter']}; очистить маркировку и связь с заданием",
                 command_id=str(row.id))
        uow.commit()
        return commands.command_view(row)


@router.post("/card/{inventory}/run/close")
def close_run(inventory: str, payload: ClosePayload, principal: Writer, factory: Factory, now: Now) -> dict:
    with factory() as uow:
        session = uow.session
        link = locked_link(session, inventory)
        settle_run(uow, link.equipment_id, now)
        row = runs.current(session, link.equipment_id, for_update=True)  # a parallel close or re-send waits here
        kind = (runs.info(row) or {}).get("kind")
        # A lost re-send (its write failed or turned void, it still counts the job from its start) is closed here too.
        lost = runs.lost(row) and kind != "manual"
        if row is None or row.id != payload.run_id or not (runs.is_open(row) or lost):
            raise HTTPException(409, "Это задание на станке уже завершено или сменилось — обновите карточку")
        if row.status in commands.OPEN:
            raise HTTPException(409, "Задание ещё записывается на станок — дождитесь результата")
        if runs.pending(row):
            raise HTTPException(409, "Запись задания проверяется по счётчику станка — повторите через секунду")
        if kind == "manual" and (payload.version is None or payload.good is None):
            raise HTTPException(422, "Укажите годные и брак")
        words, link_ok, _problem = _live(session, link.equipment_id, now)
        frozen = "frozen_count" in (runs.info(row) or {})
        if runs.cutting_now(words, link_ok) and not frozen:  # a frozen count no longer moves with the machine
            raise HTTPException(409, runs.CUTTING)
        operator, over = None, ""
        if kind == "cutting" and runs.close_count(session, row, words, link_ok) is None:
            # A closed cutting run always has a count: «Сдать группу» and the job's «сделано» are taken from it.
            if payload.counted is None:
                raise HTTPException(422, COUNT_NEEDED)
            operator = payload.counted
            over = _over_tirage(runs.info(row) or {}, operator, payload.count_over_confirm)
        run = runs.close(row, words, link_ok, now, principal.actor.name, counted=operator, session=session)
        count = run["machine_count"]
        machine = ("счётчик станка сброшен" if run["reset"] else "счётчик станка не прочитан" if run["unread"]
                   else "")
        counted = (f"введено оператором {count} шт ({machine}){over}" if operator is not None
                   else f"по станку {count} шт" if count is not None else f"{machine} — вручную")
        job = None
        if run["kind"] == "manual":
            result = manual.Finish(payload.good, payload.defect, payload.defect_reason, payload.material,
                                   payload.material_note, machine_count=count)
            try:
                job = manual.finish(session, UUID(run["job_id"]), payload.version, result,
                                    actor_name=principal.actor.name, now=now, counter_reset=run["reset"],
                                    counter_unread=run["unread"])
            except KeyError as error:
                raise HTTPException(404, str(error.args[0])) from error
            except manual.ManualJobConflict as error:
                raise HTTPException(409, str(error)) from error
            except manual.ManualJobInvalid as error:
                raise HTTPException(422, str(error)) from error
            defect = f", брак {job.defect_quantity} ({job.defect_reason})" if job.defect_quantity else ""
            uow.audit.add(AuditEvent(
                id=uuid4(), aggregate_id=job.id, event_type="production.manual_job_finished", actor=principal.actor,
                occurred_at=now, details={"text": f"Завершена {manual.number_text(job.number)} с карточки станка: "
                                                  f"годных {job.good_quantity}{defect}; {counted}",
                                          "number": manual.number_text(job.number),
                                          "equipment_id": str(job.equipment_id)}))
        _journal(uow, link.equipment_id, "run_closed", principal.actor, now,
                 f"Задание завершено: {run.get('label', '')} — {counted}", command_id=str(row.id))
        result = {"run": runs.view(row, words, link_ok), "manual": _manual_view(session, job)}
        uow.commit()
    return result


COUNT_NEEDED = "Счёт станка неизвестен — введите, сколько нарезано"


def _over_tirage(run: dict, count: int, confirm: int | None) -> str:
    """An operator's count above the run's own tirage by E (a typo 120 for 12 would mark the job done and lock it):
    422 until the operator confirms exactly E; then journalled («больше тиража прогона +E шт»). The tirage unknown — no
    check."""
    excess = runs.over_tirage(run, count)
    if excess <= 0:
        return ""
    if confirm != excess:
        raise HTTPException(422, f"Больше тиража прогона на +{excess} шт — подтвердите")
    return f"; больше тиража прогона +{excess} шт"


class CountFixPayload(Payload):
    count: int = Field(ge=0, le=100000)
    # The count the screen showed: another correction meanwhile → 409.
    expected: int = Field(ge=0, le=100000)
    reason: str = Field(min_length=1, max_length=200)
    over_confirm: int | None = Field(default=None, ge=0, le=100000)
    # A count below what the hand-ins took from the run: the difference, confirmed on the screen (those pieces were
    # handed in from elsewhere — a КБ cut by hand while this run was open).
    below_confirm: int | None = Field(default=None, ge=0, le=100000)


FIX_BELOW_HANDED = "Из прогона сдано {taken} шт, по счёту {count} — {below} шт сданы не с этого прогона — подтвердите"


@router.post("/card/{inventory}/runs/{run_id}/count")
def fix_run_count(inventory: str, run_id: UUID, payload: CountFixPayload, principal: Writer, factory: Factory,
                  now: Now) -> dict:
    """«Исправить счёт»: the count an operator entered for a closed cutting run of this machine, corrected and
    journalled; the job's «сделано», its plan and the hand-in pre-fill follow (they read the run's count)."""
    with factory() as uow:
        session = uow.session
        link = locked_link(session, inventory)
        row = session.get(commands.MachineWriteRow, run_id)
        if row is None or row.equipment_id != link.equipment_id or runs.info(row) is None:
            raise HTTPException(404, "Прогон этого станка не найден")
        runs.lock(session, row)
        if runs.operator_count(row) is None:
            raise HTTPException(409, runs.FIX_ONLY_OPERATOR)
        run = runs.info(row)
        was = run.get("machine_count")
        if was != payload.expected:
            raise HTTPException(409, runs.FIXED_ALREADY)
        # Pieces of the run already handed in by some КБ of its length: all of them — no correction up; below them only
        # confirmed (09.12.2026: a КБ cut by hand and handed in while this run was open is charged to it — the machine
        # showed 30, really 10, 20 handed in; the uncovered part is no longer charged to this run).
        mine = next((item for item in group_runs(session, run.get("group_id")) if item.row.id == row.id), None)
        taken = int(mine.taken) if mine is not None else 0
        below = taken - payload.count if payload.count < taken else 0
        if mine is not None and not mine.offered and not below:
            raise HTTPException(409, runs.FIX_HANDED_IN)
        if runs.job_open(session, link.equipment_id, run):
            raise HTTPException(409, runs.FIX_WHILE_OPEN)
        reason = " ".join(payload.reason.split())
        if not reason:
            raise HTTPException(422, "Укажите причину исправления")
        if payload.count == was:
            raise HTTPException(422, "Новый счёт совпадает с прежним")
        if below and payload.below_confirm != below:
            raise HTTPException(422, FIX_BELOW_HANDED.format(taken=taken, count=payload.count, below=below))
        over = _over_tirage(run, payload.count, payload.over_confirm)
        if below:
            over += f"; сдано {taken} шт, из них {below} шт сданы не с этого прогона"
        fixed = runs.fix_count(row, payload.count, now, principal.actor.name, reason)
        _journal(uow, link.equipment_id, "run_count_fixed", principal.actor, now,
                 f"Счёт прогона исправлен: {fixed.get('label', '')} — было {was} → стало {payload.count} шт{over}; "
                 f"причина: {reason}", command_id=str(row.id))
        words, link_ok, _problem = _live(session, link.equipment_id, now)
        result = runs.view(row, words, link_ok)
        uow.commit()
    return result


@router.get("/runs/cutting/{group_id}")
def cutting_runs(group_id: UUID, _principal: Reader, factory: Factory) -> dict:
    """Machine runs of a cutting group with pieces not handed in yet — summed per length (a job cut in several runs, by
    one machine or more, is handed in at once). Pieces are taken per hand-in of each КБ (`cutting_run_handins`): a run
    of 30 for two КБ of 20 offers 10 after the first КБ is handed in."""
    with factory() as uow:
        session = uow.session
        links = {link.equipment_id: link.inventory_number for link in session.scalars(select(rules.MachineLinkRow))}
        found: dict[str, dict] = {}
        for item in group_runs(session, group_id):
            if not item.offered:
                continue
            run = runs.info(item.row)
            entry = found.setdefault(run["length_mm"], {
                "run_id": str(item.row.id), "inventory": "", "length_mm": run["length_mm"], "count": None, "runs": 0,
                "unknown": False, "closed_at": run_moment(run), "closed_by": run.get("closed_by", "")})
            entry["runs"] += 1
            inventory = links.get(item.row.equipment_id, "")
            if inventory and inventory not in entry["inventory"].split(", "):
                entry["inventory"] = ", ".join(part for part in (entry["inventory"], inventory) if part)
            if item.count is None:
                entry["unknown"] = True
            else:
                entry["count"] = (entry["count"] or 0) + int(item.left)
    return {"runs": list(found.values())}
