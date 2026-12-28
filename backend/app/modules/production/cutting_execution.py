"""Transactional execution of one cutting job with separate outputs for its original PFs."""

from copy import deepcopy
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import select

from app.modules.fulfillment.domain import FulfillmentStatus
from app.shared.events import AuditEvent
from .application import ConcurrentProductionUpdate, lock_reflow_projects, record_fact
from .cutting import BATCH_RECIPE_VERSION, cutting_project_label, digest
from .cutting_application import audit, check_access, describe_group, locked_group, row_behind
from .cutting_infrastructure import CuttingActionRow, CuttingOutputRow, CuttingWorkRow
from .domain import ProductionStatus, ProductionValidationError
from .downtime import Downtime, DowntimeReason
from .downtime_infrastructure import SqlAlchemyDowntimeRepository
from .execution import SessionCommand, SubmitWorkCommand, _card_versions, _log, closing_boxes, end_own_downtime, operation_quantity, record_work_output
from .cutting_batch import good_allowed, units_ready
from .traceability import MaterialInput, WorkSession, WorkStatus
from .worklog import WorkEvent


def _members(group, worker, uow):
    check_access(group, uow, worker)
    members = uow.cutting.members(group.id)
    if not members:
        raise ProductionValidationError("В группе нет активных КБ")
    result = []
    for member in members:
        task = uow.production.get(member.task_id)
        operation = task.operation(member.operation_id)
        if worker.id not in operation.operator_ids:
            raise PermissionError("Вся группа должна быть назначена одному исполнителю")
        if task.status not in (ProductionStatus.RUNNING, ProductionStatus.DONE):
            raise ProductionValidationError("Задание группы отменено")
        result.append((member, task, operation))
    return result


def _same_machines(group, members, worker, uow):
    if getattr(uow, "resources", None) is None:
        return
    from .resource_assignment_infrastructure import ResourceAllocationMemberRow, ResourceAllocationMachineRow
    bindings = []
    for _, _, operation in members:
        allocation = uow.session.scalar(select(ResourceAllocationMemberRow).where(
            ResourceAllocationMemberRow.operation_id == operation.id,
            ResourceAllocationMemberRow.operator_id == worker.id,
            ResourceAllocationMemberRow.current.is_(True)))
        if allocation is None:
            raise ProductionValidationError("Назначьте исполнителя и оборудование всей группы")
        # The SET of machines only: ETK positions differ between КБ of a combined group (owner 07.12).
        bindings.append(set(uow.session.scalars(select(ResourceAllocationMachineRow.machine_id).where(
            ResourceAllocationMachineRow.allocation_id == allocation.allocation_id))))
    if group.recipe_version == BATCH_RECIPE_VERSION:
        # A КБ whose ETK needs no machine is assigned without one (`machine_bindings`): only the bound КБ must agree.
        bindings = [binding for binding in bindings if binding]
    if any(binding != bindings[0] for binding in bindings[1:]):
        raise ProductionValidationError("Для общей резки назначьте одинаковое оборудование всем КБ")


def _start(group, members, actor, worker, now, key, uow):
    from .infrastructure import ProductionWorkSessionRow
    if uow.work.current(worker.id) or uow.cutting.work(group.id):
        raise ProductionValidationError("Сначала завершите текущую работу")
    ids = [operation.id for _, _, operation in members]
    if uow.session.scalar(select(ProductionWorkSessionRow.id).where(
            ProductionWorkSessionRow.operation_id.in_(ids),
            ProductionWorkSessionRow.status.in_((WorkStatus.ACTIVE.value, WorkStatus.PAUSED.value))).limit(1)):
        raise ProductionValidationError("КБ группы уже начата другим исполнителем")
    if all(uow.outputs.total_for_operation(op.id) >= operation_quantity(task, op) for _, task, op in members):
        raise ProductionValidationError("Группа уже выполнена")
    _same_machines(group, members, worker, uow)
    _, task, operation = next((member, task, op) for member, task, op in members
                              if uow.outputs.total_for_operation(op.id) < operation_quantity(task, op))
    notes = end_own_downtime(uow, worker, actor, now, task_id=task.id, task_number=task.number,
                             started=f"группа резки {group.number}")
    session = WorkSession.start(task.id, operation.id, worker.id, now)
    uow.work.save(session)
    uow.session.flush()
    work = CuttingWorkRow(session_id=session.id, group_id=group.id, closed=False, accounted_seconds=0)
    uow.session.add(work)
    group.state = "frozen"
    group.started_at = group.started_at or now
    _log(uow, SessionCommand(session.id, actor, now, performer=worker, idempotency_key=f"cut:{digest(key)}"),
         session, WorkEvent.START, task, operation)
    for member, child, operation in members:
        versions = _card_versions({"document": member.row_snapshot["document"]}, tuple(etk.position for etk in operation.etk_ops))
        uow.work.record_card_versions(operation.id, versions)
        if uow.outputs.total_for_operation(operation.id) < operation_quantity(child, operation):
            record_fact(uow, task_id=child.id, operation_id=operation.id, operator_id=worker.id,
                        actor=actor, now=now, started=True)
    return notes


def _materials(task, values, uow):
    """Selections are per submission and per KB; never borrow another request's entitlement."""
    materials = tuple(MaterialInput(UUID(item["fulfillment_line_id"]), Decimal(item["quantity"])) for item in values)
    if not materials:
        return ()
    if task.fulfillment_request_id is None or uow.materials.request_status(task.fulfillment_request_id) not in (FulfillmentStatus.ISSUED, FulfillmentStatus.PARTLY_ISSUED, FulfillmentStatus.DONE):
        raise ProductionValidationError("Комплект по заявке ещё не выдан в производство")
    if len({item.fulfillment_line_id for item in materials}) != len(materials):
        raise ProductionValidationError("Одна позиция выдачи указана дважды")
    # line order = «Вернуть на склад» lock order (fulfillment lock_lines): no deadlock between the two
    for item in sorted(materials, key=lambda material: material.fulfillment_line_id):
        source = uow.materials.source(task.fulfillment_request_id, item.fulfillment_line_id)
        if source is None or not item.quantity.is_finite() or item.quantity <= 0 or item.quantity > source.available:
            raise ProductionValidationError("Недостаточно доступного остатка позиции выдачи этого КБ")
    return materials


def _submit(group, members, work, session, payload, actor, worker, now, key, uow, closing, *, fill_lines=True):
    if session.status is not WorkStatus.ACTIVE:
        raise ProductionValidationError("Сначала закончите простой группы")
    rows = payload["rows"]
    selected = {row["member_id"]: row for row in rows}
    known = {str(member.id): (member, task, op) for member, task, op in members}
    if len(selected) != len(rows) or set(selected) - known.keys():
        raise ProductionValidationError("Выберите разные КБ этой группы")
    positive = []
    for identifier, row in selected.items():
        good, defect = Decimal(row["good_quantity"]), Decimal(row["defect_quantity"])
        if not good.is_finite() or not defect.is_finite() or good < 0 or defect < 0:
            raise ProductionValidationError("Укажите неотрицательные количества")
        if good != good.to_integral_value() or defect != defect.to_integral_value():
            raise ProductionValidationError("Годные и брак — целое число штук")
        if good + defect:
            positive.append((known[identifier], row, good, defect))
        elif row.get("materials"):
            raise ProductionValidationError("Материалы указывают только для сданных КБ")
    if not positive:
        raise ProductionValidationError("Укажите количество хотя бы для одного КБ")
    if fill_lines and group.recipe_version == BATCH_RECIPE_VERSION:
        _good_within_lines(positive, uow)
    elapsed = session.running_seconds(now)
    interval = max(0, elapsed - work.accounted_seconds)
    remaining = interval
    # Allocate only the interval since the previous submission, once across its outputs.
    weights = [max(Decimal(1), op.seconds_per_unit * (good + defect)) for (_, _, op), _, good, defect in positive]
    total_weight = sum(weights)
    results = []
    for index, ((member, task, op), row, good, defect) in enumerate(positive):
        if task.status is not ProductionStatus.RUNNING:
            raise ProductionValidationError("КБ уже закрыта")
        seconds = remaining if index == len(positive) - 1 else int(interval * weights[index] / total_weight)
        remaining -= seconds
        command = SubmitWorkCommand(session.id, actor, now, good, defect,
            row.get("defect_character", ""), row.get("defect_description", ""), performer=worker,
            idempotency_key=f"cut:{digest([key, str(member.id)])}")
        _, box, output, _ = record_work_output(command, uow, session, task, op,
            materials=_materials(task, row.get("materials", []), uow), close_session=False, running=seconds)
        box = closing[task.id](box)   # резка — последняя операция КБ: место в очереди ОТК занято решённым сразу
        uow.session.flush()
        uow.session.add(CuttingOutputRow(output_id=output.id, session_id=session.id,
                                        member_id=member.id, action_key=key))
        if fill_lines and group.recipe_version == BATCH_RECIPE_VERSION:
            fill_member_lines(member, operation_quantity(task, op), uow.outputs.total_for_operation(op.id), now, uow)
        uow.session.flush()
        results.append({"member_id": str(member.id), "output_id": str(output.id),
                        "box_id": str(box.id), "box_number": box.number,
                        # «Подпишите коробку» после сдачи группы (MYOPS-07): код и количество новой коробки.
                        "box_code": box.code, "quantity": format(Decimal(box.quantity).normalize(), "f"),
                        "item": box.item, "operation_position": box.operation_position,
                        "closed_at": box.closed_at.isoformat() if box.closed_at else None})
    work.accounted_seconds = elapsed
    if all(uow.outputs.total_for_operation(op.id) >= operation_quantity(task, op) for _, task, op in members):
        uow.work.save(session.complete(now))
        work.closed = True
    return results


def _good_within_lines(positive, uow):
    """A combined group hands in good sets through its lines («Готово» per cut); the КБ window adds good only for sets
    the ticked cuts already cover — never the whole КБ on a few ticked cuts. Defects stay free (a spoiled set)."""
    for (member, task, op), _, good, _ in positive:
        if not good:
            continue
        done = {key: value for (owner, key), value in uow.cutting.line_progress([member.id]).items() if owner == member.id}
        allowed = good_allowed(member.row_snapshot.get("lines") or [], done, operation_quantity(task, op),
                               uow.outputs.total_for_operation(op.id))
        if allowed is not None and good > allowed:
            raise ProductionValidationError(
                f"{task.item}: годных больше, чем отмечено отрезков ({allowed.normalize():f} шт) — "
                "отметьте «Готово» у строк группы")


def fill_member_lines(member, target, posted, now, uow):
    """Sets handed in through the КБ window («Брак…»: defects, and good typed there) of a combined group member count as
    made pieces (owner 07.12): every line of the member is raised to what the КБ has handed in in total (good + defects)
    × per_unit, capped at its plan — the lines never fall behind the КБ, so its remaining sets can still be ticked and
    posted; a line already ahead (pieces cut for a set not yet handed in) keeps its count."""
    lines = member.row_snapshot.get("lines") or []
    if not lines or posted <= 0:
        return
    done = uow.cutting.line_progress([member.id])
    for line in lines:
        per_unit = Decimal(line["per_unit"])
        current = done.get((member.id, line["key"]), Decimal(0))
        new = line_floor(per_unit, target, posted)
        if new > current:
            uow.cutting.set_line_progress(member.id, line["key"], new, now)


def line_floor(per_unit, target, posted):
    """Pieces of a line «Вернуть» may not go below: what the КБ already handed in (good + defects) × per_unit."""
    return min(per_unit * target, posted * per_unit)


def _line(group, members, work, session, payload, actor, worker, now, key, uow, closing):
    """«Готово» / «Вернуть» on one line of a combined group: adds `quantity` pieces to the line, capped at its plan and
    never below 0 nor below what the КБ already handed in (good + defects, `line_floor`). The КБ's whole units the lines
    now cover (min over its lines of ⌊done ÷ per_unit⌋) that are not yet posted go through `_submit` as good output of
    that КБ."""
    if group.recipe_version != BATCH_RECIPE_VERSION:
        raise ProductionValidationError("Построчно сдаётся только сводное задание")
    if session.status is not WorkStatus.ACTIVE:
        raise ProductionValidationError("Сначала закончите простой группы")
    found = {str(member.id): (member, task, op) for member, task, op in members}.get(str(payload["member_id"]))
    if found is None:
        raise ProductionValidationError("Этого КБ нет в задании")
    member, task, operation = found
    lines = member.row_snapshot.get("lines") or []
    line = next((item for item in lines if item["key"] == payload["line_key"]), None)
    if line is None:
        raise ProductionValidationError("Строки нет у этого КБ")
    quantity = Decimal(str(payload["quantity"]))
    if not quantity.is_finite() or quantity == 0 or quantity != quantity.to_integral_value():
        raise ProductionValidationError("Укажите целое число штук")
    target = operation_quantity(task, operation)
    per_unit = Decimal(line["per_unit"])
    plan = per_unit * target
    done = uow.cutting.line_progress([member.id])
    current = done.get((member.id, line["key"]), Decimal(0))
    posted = uow.outputs.total_for_operation(operation.id)
    floor = line_floor(per_unit, target, posted)
    if quantity > 0:
        new = min(plan, current + quantity)
    else:
        # A return stops at what the КБ handed in; it never raises a line that lags behind it.
        new = max(Decimal(0), current + quantity, min(floor, current))
    if new == current:
        if quantity > 0:
            raise ProductionValidationError("Строка уже выполнена")
        raise ProductionValidationError("Эти отрезки уже сданы в КБ — вернуть нельзя" if current > 0 else "Нечего вернуть")
    uow.cutting.set_line_progress(member.id, line["key"], new, now)
    progress = {key: value for (owner, key), value in done.items() if owner == member.id}
    progress[line["key"]] = new
    ready = min(units_ready(lines, progress), target)
    if ready <= posted:
        return []
    return _submit(group, members, work, session, {"rows": [{
        "member_id": str(member.id), "good_quantity": str(ready - posted), "defect_quantity": "0"}]},
        actor, worker, now, key, uow, closing, fill_lines=False)


def _downtime(group, members, work, session, action, payload, actor, worker, now, key, uow):
    repository = SqlAlchemyDowntimeRepository(uow.session)
    member, task, operation = next(row for row in members if row[2].id == session.operation_id)
    if action == "downtime/start":
        if work.downtime_id or session.status is not WorkStatus.ACTIVE:
            raise ProductionValidationError("У группы уже открыт простой")
        if any(repository.open_for_task(child.id) for _, child, _ in members):
            raise ProductionValidationError("У КБ уже открыт простой — сначала закончите его")
        item = Downtime(id=uuid4(), task_id=task.id, operation_id=operation.id,
            operator_id=worker.id, operator_name=worker.name, reason=DowntimeReason(payload["reason"]),
            comment=payload.get("comment", ""), started_at=now, started_by_id=actor.id,
            started_by_name=actor.name, project=cutting_project_label(task.project, member.row_snapshot.get("document")),
            task_number=group.number,
            item="Группа резки", stage="Заготовки")
        repository.add(item)
        work.downtime_id = item.id
        changed, event = session.pause(now), WorkEvent.PAUSE
    else:
        item = repository.get(work.downtime_id) if work.downtime_id else None
        if item is None:
            raise ProductionValidationError("У группы нет открытого простоя")
        repository.close(item.close(now, actor.id, actor.name))
        work.downtime_id = None
        changed, event = session.resume(now), WorkEvent.RESUME
    uow.work.save(changed)
    _log(uow, SessionCommand(session.id, actor, now, performer=worker, idempotency_key=f"cut:{digest(key)}"),
         changed, event, task, operation)


GROUP_DOWNTIME_ITEM = "Группа резки"


def _downtime_event(uow, event_type, item, actor, now):
    """Журнал задания видит простой группы так же, как простой операции (`downtime_api._audit`)."""
    uow.audit.add(AuditEvent(
        id=uuid4(), aggregate_id=item.task_id or item.id, event_type=event_type, actor=actor, occurred_at=now,
        details={"downtime_id": str(item.id), "reason": item.reason.value, "comment": item.comment,
                 "operator_id": str(item.operator_id) if item.operator_id else None, "task_number": item.task_number}))


def _holder(item):
    """Чей открытый простой мешает и кто его закончит — словами для оператора."""
    if item.operator_id is None:
        return f"мастер отметил простой всего задания ({item.reason_name}) — закончит мастер"
    return f"открыт простой: {item.operator_name or 'другой сотрудник'} ({item.reason_name}) — закончит он сам или мастер"


def _downtime_before_start(group, members, action, payload, actor, worker, now, uow):
    """Простой группы до «Начать» (walk 17.12, MYOPS-14): «нет материала» чаще всего бывает именно тогда. Сессии нет —
    ничего не ставится на паузу. Один простой на группу, как у начатой (`_downtime`): на задании и операции первой
    несданной КБ, `item` = «Группа резки», номер — номер группы; строка на каждую КБ умножила бы часы и случаи
    исполнителя в отчёте простоев. Задание, на котором уже открыт чужой простой (другого этапа или всего задания),
    группу не держит — берётся следующая КБ; держит только когда открыто на всех. «Закончить простой» закрывает свой
    простой группы (найдётся и когда его КБ тем временем сдана или вышла из группы); «Начать» — `end_own_downtime`."""
    repository = SqlAlchemyDowntimeRepository(uow.session)
    operations = {operation.id for _, _, operation in members}
    own = [item for item in repository.open_all()
           if item.equipment_id is None and item.operator_id == worker.id
           and (item.operation_id in operations
                or (item.item == GROUP_DOWNTIME_ITEM and item.task_number == group.number))]
    if action == "downtime/start":
        if own:
            raise ProductionValidationError("У группы уже открыт ваш простой — сначала закончите его")
        open_rows = [(member, task, operation) for member, task, operation in members
                     if task.status is ProductionStatus.RUNNING
                     and uow.outputs.total_for_operation(operation.id) < operation_quantity(task, operation)]
        if not open_rows:
            raise ProductionValidationError("Группа уже выполнена")
        held = []
        for member, task, operation in open_rows:
            other = repository.open_for_task(task.id)
            if other is not None:
                held.append((task, other))
                continue
            item = Downtime(id=uuid4(), task_id=task.id, operation_id=operation.id,
                operator_id=worker.id, operator_name=worker.name, reason=DowntimeReason(payload["reason"]),
                comment=payload.get("comment", ""), started_at=now, started_by_id=actor.id,
                started_by_name=actor.name, project=cutting_project_label(task.project, member.row_snapshot.get("document")),
                task_number=group.number, item=GROUP_DOWNTIME_ITEM, stage="Заготовки")
            repository.add(item)
            _downtime_event(uow, "production.downtime_started", item, actor, now)
            return
        task, other = held[0]
        if other.operator_id == worker.id:
            raise ProductionValidationError(
                f"{task.item}: у вас уже открыт простой «{other.reason_name}» по этому заданию — сначала закончите его")
        raise ProductionValidationError(f"{task.item}: {_holder(other)}. Простой группы отметить некуда")
    if not own:
        raise ProductionValidationError("У группы нет открытого простоя")
    for item in own:
        closed = item.close(now, actor.id, actor.name)
        repository.close(closed)
        _downtime_event(uow, "production.downtime_ended", closed, actor, now)


def execute_group(group_id, payload, action, key, actor, worker, now, uow, *, current_cards=None, close_full_boxes=None):
    with uow:
        initial = uow.cutting.get(group_id)
        if initial is None:
            raise KeyError("Группа резки не найдена")
        lock_reflow_projects(uow, (), now, projects=(initial.project_key,))
        initial = uow.cutting.get(group_id, lock=True)
        check_access(initial, uow, actor)
        members = _members(initial, worker, uow)
        fingerprint = digest([action, payload])
        replay = uow.session.get(CuttingActionRow, key)
        if replay:
            if replay.group_id != group_id or replay.operator_id != worker.id or replay.fingerprint != fingerprint:
                raise ConcurrentProductionUpdate("Ключ повтора использован другим действием")
            # Keep the recorded outcome, but display migrated numbers and the issued project spelling.
            result = deepcopy(replay.result)
            result["group"].update(number=initial.number, project=describe_group(initial, uow)["project"])
            return result
        group = locked_group(group_id, payload["version"], uow, actor, now)
        if action == "start" and group.state == "open":
            if any(row_behind(member, task) for member, task, _ in members):
                # 422, not 409: the cutting API shows 409 as a generic «обновите данные»; this needs the refresh button.
                raise ProductionValidationError(
                    "ЭТК задания новее строки группы — нажмите «Обновить из ЭТК», затем начните группу")
            if any(member.task_id not in (current_cards or {}) or current_cards[member.task_id][1] !=
                   member.row_snapshot.get("validated_card_version") for member, _, _ in members):
                raise ConcurrentProductionUpdate("ЭТК группы изменилась — требуется повторная проверка группы резки")
        # До записей: правило замера КСВН — из ЭТК, а её читает другая база (`execution.closing_boxes`).
        closing = {task.id: closing_boxes(close_full_boxes, task, now, uow) for _, task, _ in members} if action in ("submit", "line") else {}
        entry = CuttingActionRow(key=key, group_id=group.id, operator_id=worker.id, fingerprint=fingerprint, result={})
        uow.session.add(entry)
        uow.session.flush()
        outputs = []
        warnings: list[str] = []
        if action == "start":
            warnings = _start(group, members, actor, worker, now, key, uow)
        else:
            work = uow.cutting.work(group.id)
            session = uow.work.get(work.session_id) if work else None
            if session is None and action.startswith("downtime/"):
                _downtime_before_start(group, members, action, payload, actor, worker, now, uow)
            elif session is None or session.operator_id != worker.id:
                raise ProductionValidationError("Группа не начата этим исполнителем")
            elif action == "submit":
                outputs = _submit(group, members, work, session, payload, actor, worker, now, key, uow, closing)
            elif action == "line":
                outputs = _line(group, members, work, session, payload, actor, worker, now, key, uow, closing)
            else:
                _downtime(group, members, work, session, action, payload, actor, worker, now, key, uow)
        group.version += 1
        audit(group, action.replace("/", "_"), uow, actor, now, operator_id=str(worker.id), key=key)
        uow.session.flush()
        result = {"group": describe_group(group, uow), "outputs": outputs,
                  # warnings — закончен простой исполнителя при начале группы.
                  **({"warnings": warnings} if warnings else {})}
        entry.result = result
        uow.commit()
        return result
