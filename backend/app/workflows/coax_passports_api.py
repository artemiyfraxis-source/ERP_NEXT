"""«Производство» → «Паспорта» (владелец 01.12.2026: «в производстве добавить вкладку „Паспорта“, где они будут храниться;
там так же карточка проекта и к каждому заводскому номеру паспорт»).

Список — строка на проект: заказчик, сколько изделий с паспортом (выдан или готов к выдаче), всего изделий, последняя
дата. Карточка проекта — его КБ, под каждой изделия по заводским номерам: состояние паспорта и ссылки «Открыть»
(электронный паспорт), «PDF» (архив 0226), «Печать». Нет паспорта — почему: «номер не выдан», «не измерено», «не принято
ОТК». С 03.12.2026 (владелец: паспорт любому изделию, принятому ОТК) в реестре и задания без замера КСВН, где ОТК уже
приняло изделие: принятое изделие — «готов к выдаче» / «выдан», ещё не принятое — `not_accepted` «не принято ОТК». Номеров заданий «ПЗ-…» в ответе нет. Видят все с просмотром «Производства» или «ОТК»; печать права правки не
требует (печать «Годно» кладёт паспорт в архив — это выдача, а не правка).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Mapping
from datetime import datetime
from types import SimpleNamespace
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query

from app.modules.production.api import production_uow_factory, techcards_uow_factory
from app.modules.production.passport_documents import RegisterItem, passport_register
from app.modules.production.qc_items import (SAMPLE_MODES, VswrWitness, accepted_by_batch, latest_reviews,
                                             vswr_withheld, witness_of)
from app.modules.production.traceability import SerialStatus
from app.modules.production.vswr import HELD as VSWR_HELD, HELD_NAME
from app.modules.techcards.etk_builder import otk_control
from app.shared.http_auth import Principal, section_allowed
from app.shared.public_url import item_passport_url
from app.shared.project_number import normalize_project_number
from app.workflows.coax_passport_archive import otk_accepted_status
from app.workflows.batch_passport import _accepted, batch_summary
from app.workflows.coax_vswr_api import passport_print_principal
from app.workflows.otk_sample import ETK_UNREAD_TEXT, read_task_etk

router = APIRouter(prefix="/api/production/passports", tags=["production"])
passports_principal = passport_print_principal   # один вход: просмотр «Производства» или «ОТК»

ISSUED, READY, REJECTED, UNMEASURED, NO_NUMBER = "issued", "ready", "rejected", "unmeasured", "no_number"
REWORK = "rework"   # изделие «На доработке» (ОТК вернуло монтажнику): паспорта нет до сдачи после доработки
NOT_ACCEPTED = "not_accepted"   # изделие ещё не принято ОТК (паспорт — после приёмки, и у измеренной сборки тоже)
BORDER = "border"   # «на границе допуска» (СТО ФРАК-002-2026 п. 13.3): паспорта нет до перемера или решения контролёра
# «Годно» через переход без подтверждённых данных (СТО ФРАК-002, #1151): паспорта нет до подтверждения контролёра.
HELD = "held"
ACCEPTED_OPEN_BOX = "accepted_open_box"   # принято по изделию, коробка ещё не принята: паспорт уже напечатан
ETK_UNREAD = "etk_unread"   # ЭТК задания не прочитана (`otk_sample.EtkCase.UNREAD`): паспорта нет, выданный — «Выдан»
PASSPORT_STATUSES = (ISSUED, READY, ACCEPTED_OPEN_BOX)
# Старый «на границе» (до 04.12.2026): состояние серии рядом со статусом `border` (ревью #1260) — реестр не называет
# действие, которое сервер запретит. Перемер, который тоже на границе (`repeat_of`), ждёт решения контролёра
# (`vswr.awaiting_controller`: готовность `border` уже значит, что затухание не брак); иначе разрешён новый замер.
BORDER_OPEN, BORDER_AWAITING = "open", "awaiting_controller"
BORDER_REASONS = {BORDER_OPEN: "старый замер «на границе» (до 04.12.2026) — нужен новый замер",
                  BORDER_AWAITING: "старый замер «на границе» (до 04.12.2026), перемер тоже на границе — ждёт решения контролёра"}
REASONS = {REWORK: "после доработки — снова в ОТК", REJECTED: "не принято ОТК", NOT_ACCEPTED: "не принято ОТК", ACCEPTED_OPEN_BOX: "Принято, коробка не закрыта", BORDER: "на границе — требуется перемер", HELD: HELD_NAME, UNMEASURED: "не измерено",
           NO_NUMBER: "номер не выдан", ETK_UNREAD: ETK_UNREAD_TEXT}


Planned = Callable[[Any], "int | None"]


def _etk_facts(techcards_factory, items: list[RegisterItem]) -> tuple[dict[Any, Planned | None], dict[Any, dict[str, Any]]]:
    """(свидетель КСВН по плану ЭТК каждого задания — `otk_sample.document_vswr_rule(...).planned`, задания с паспортом
    на партию → {planned, by_batch}). Паспорт на партию — ЭТК «Контроль ОТК» 1 шт. на партию / 1 из N / без проверки,
    а при «каждое изделие» — у изделий, принятых «партией ОТК» (`by_batch`, QUALITY-06). ЭТК читается один раз на
    (карточка, ревизия) на весь запрос."""
    by_batch_tasks = {item.task_id for item in items if item.by_batch}
    planned: dict[Any, Planned | None] = {}   # None — ЭТК задания не прочитана
    batch: dict[Any, dict[str, Any]] = {}
    by_etk: dict[Any, tuple[Any, Any, bool]] = {}
    measured_tasks = {item.task_id for item in items if item.measured_at is not None}
    for item in items:
        if item.task_id in planned:
            continue
        key = (item.techcard_id, item.techcard_revision) if item.techcard_id else (item.project, item.item, item.techcard_revision)
        if key not in by_etk:
            task = SimpleNamespace(techcard_id=item.techcard_id, techcard_revision=item.techcard_revision,
                                   project=item.project, item=item.item)
            read = read_task_etk(techcards_factory, task)
            by_etk[key] = (read, otk_control(read.document)["mode"] in SAMPLE_MODES)
        read, sampled = by_etk[key]
        if read.unread:   # ЭТК не прочитана: строки задания — «ЭТК не прочитана» (`_rows`), паспорта на партию нет
            planned[item.task_id] = None
            continue
        rule = read.rule(item.task_id in measured_tasks).planned
        planned[item.task_id] = rule
        if sampled or item.task_id in by_batch_tasks:
            batch[item.task_id] = {"planned": rule, "by_batch": not sampled}
    return planned, batch


def _witness(item: RegisterItem, planned: Planned, by_position: Mapping[int, RegisterItem]) -> VswrWitness | None:
    """Правило свидетеля КСВН (`qc_items.witness_of`) по строкам реестра: свой замер — `standing`, образец — его замер
    первой попытки ОТК (`as_sample`)."""
    def sample(position: int) -> tuple[str, tuple[str | None, bool, bool]]:
        found = by_position.get(position)
        return ((found.factory_number or f"№ {position}") if found is not None else f"№ {position}",
                found.as_sample if found is not None else (None, False, False))

    return witness_of(item.position, item.factory_number or f"№ {item.position}",
                      planned(SimpleNamespace(position=item.position)), item.standing, sample)


def _status(item: RegisterItem, witness: VswrWitness | None) -> str:
    """Как `item_passport.serial_passport`: свидетель КСВН не годен — паспорта нет (почему: не измерено / на границе /
    ждёт подтверждения / брак); иначе — по приёмке ОТК."""
    if not item.factory_number:
        return NO_NUMBER
    if item.document is not None:
        return ISSUED
    # Решение ОТК по изделию — раньше замера: брак и доработка не «не измерено». «Допускается» (conceded) и принятое
    # после доработки уже не «Брак» / «На доработке» в статусе изделия, так что отдельной проверки им не нужно.
    if item.status == SerialStatus.DEFECT.value:
        return REJECTED
    if item.status == SerialStatus.REWORK.value:
        return REWORK
    if witness is not None and not witness.passes:
        if witness.outcome is None:
            return UNMEASURED
        return {"border": BORDER, VSWR_HELD: HELD}.get(witness.outcome, REJECTED)
    if item.conceded and item.item_accepted:
        # «Использовать как есть» — паспорт с решением о несоответствии (замер, которого требует ЭТК, — годный).
        return READY if otk_accepted_status(item.status, item.in_box) else ACCEPTED_OPEN_BOX
    if witness is not None:
        # QUALITY-22: годный замер — ещё не паспорт: PDF только у принятого ОТК (`item_passport.passport_available`);
        # принятое по изделию при открытой коробке — «Принято, коробка не закрыта».
        return READY if otk_accepted_status(item.status, item.in_box) else ACCEPTED_OPEN_BOX if item.item_accepted else NOT_ACCEPTED
    if otk_accepted_status(item.status, item.in_box):
        return READY
    if item.item_accepted:
        return ACCEPTED_OPEN_BOX
    return NOT_ACCEPTED


def _border_state(witness: VswrWitness, by_position: Mapping[int, RegisterItem]) -> str:
    """Состояние старой серии «на границе» строки реестра по записи свидетеля (своей или образца): открытая серия —
    новый замер разрешён, иначе ждёт контролёра."""
    unit = by_position.get(witness.position)
    return BORDER_OPEN if unit is None or not unit.repeat else BORDER_AWAITING


def _rows(items: list[RegisterItem], planned: Mapping[Any, Planned | None],
          batches: Mapping[Any, Mapping[str, Any]]) -> list[tuple[RegisterItem, str, VswrWitness | None]]:
    """(изделие, состояние паспорта, свидетель КСВН). Изделие задания с паспортом на партию — по паспорту партии: выдан,
    принято (готов к выдаче) или не принято ОТК."""
    by_task: dict[Any, dict[int, RegisterItem]] = defaultdict(dict)
    for item in items:
        by_task[item.task_id][item.position] = item
    result = []
    for item in items:
        if item.task_id in batches and (not batches[item.task_id]["by_batch"] or item.by_batch):
            # «Каждое изделие»: строкой паспорта на партию — только принятые «партией ОТК», прочие — своими строками.
            batch = batches[item.task_id]
            accepted = item.factory_number is not None and item.factory_number in batch["accepted"]
            result.append((item, NO_NUMBER if not item.factory_number else
                           (ISSUED if batch["issued_version"] else READY) if accepted else NOT_ACCEPTED, None))
            continue
        if planned[item.task_id] is None:   # ЭТК задания не прочитана — паспорта нет (выданный остаётся выданным)
            result.append((item, NO_NUMBER if not item.factory_number else ISSUED if item.document is not None
                           else ETK_UNREAD, None))
            continue
        witness = _witness(item, planned[item.task_id], by_task[item.task_id])
        result.append((item, _status(item, witness), witness))
    return result


def _batches(uow_factory, ids: Mapping[Any, Any]) -> dict[Any, dict[str, Any]]:
    """Задания реестра с паспортом на партию (владелец 03.12.2026): по заданию — номер «ПС.….П<n>», количество,
    номера, состояние (issued | ready | not_accepted), ссылки; `accepted` — заводские номера партии (для счётчиков).
    Изделия и решения ОТК читаются только у этих заданий; изделия без годного замера КСВН, которого требует ЭТК
    (`ids[task_id]`), в партию не входят."""
    result: dict[Any, dict[str, Any]] = {}
    for task_id, facts in ids.items():
        with uow_factory() as uow:
            task = uow.production.get(task_id)
            if task is None:
                continue
            serials = list(uow.serials.list_for_task(task_id))
            reviews = list(uow.qc_reviews.for_task(task_id))
            latest = latest_reviews(reviews)
            withheld = vswr_withheld(serials, reviews, uow.vswr.outcomes(task_id=task_id), facts["planned"])
            summary = batch_summary(uow, task, serials, latest, withheld, by_batch=facts["by_batch"])
            accepted = {serial.factory_number for serial in serials if serial.factory_number
                        and _accepted(serial, latest.get(serial.id)) and serial.id not in withheld
                        and (not facts["by_batch"] or accepted_by_batch(latest.get(serial.id)))}
        status = ISSUED if summary["issued_version"] else READY if summary["available"] else NOT_ACCEPTED
        result[task_id] = {
            "task_id": str(task_id), "item": task.item, "name": task.name or "", "number": summary["number"],
            "quantity": summary["quantity"], "task_quantity": task.quantity, "numbers": summary["numbers"],
            "status": status, "reason": REASONS.get(status, ""), "version": summary["issued_version"],
            "by_batch": facts["by_batch"],
            "issued_at": summary["issued_at"], "issued_local": summary["issued_local"], "pdf_url": summary["pdf_url"],
            "public_url": item_passport_url(summary["first"]) if summary["available"] and summary["first"] else "",
            "accepted": accepted, "issued_version": summary["issued_version"],
            "issued_quantity": summary["issued_quantity"],
        }
    return result


def _shown(batch: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in batch.items()
            if key not in ("accepted", "issued_version", "issued_quantity", "by_batch")}


def _customers(uow_factory) -> Callable[[str], str | None]:
    """Заказчик проекта из списка проектов плана — список читается один раз на запрос (как `coax_vswr_api._customer`:
    первый подходящий проект с непустым заказчиком); не задан — None."""
    with uow_factory() as uow:
        known: dict[str, str] = {}
        for plan in uow.plan_projects.list():
            customer = str(plan.customer or "").strip()
            if customer:
                known.setdefault(normalize_project_number(plan.project), customer)
    return lambda project: known.get(normalize_project_number(project))


def _day(value: datetime | None) -> str | None:
    return value.date().isoformat() if value is not None else None


def _last(rows: list[tuple[RegisterItem, str]]) -> str | None:
    """Последняя ВЫДАЧА паспорта проекта (`issued_local` архива — дата, как на листе); замер и приёмка сюда не входят —
    выдач не было, даты нет."""
    return _day(max((item.document.issued_local for item, _status, _w in rows if item.document is not None), default=None))


def _k(item: RegisterItem) -> tuple[int, str]:
    tail = (item.factory_number or "").rsplit(".", 1)[-1]
    return (int(tail) if tail.isdigit() else 10 ** 9 + item.position, item.factory_number or "")


@router.get("")
def passport_projects(
    _principal: Annotated[Principal, Depends(passports_principal)],
    uow_factory: Annotated[Callable[[], Any], Depends(production_uow_factory)],
    techcards_factory: Annotated[Callable[[], Any] | None, Depends(techcards_uow_factory)],
) -> dict:
    """Проекты с паспортами: строка на проект, свежие первыми."""
    with uow_factory() as uow:
        items = passport_register(uow.session)
    by_project: dict[str, list[RegisterItem]] = defaultdict(list)
    for item in items:
        by_project[item.project].append(item)
    customer_of = _customers(uow_factory)
    planned, batch_ids = _etk_facts(techcards_factory, items)
    batches = _batches(uow_factory, batch_ids)
    projects = []
    for project, group in by_project.items():
        rows = _rows(group, planned, batches)
        projects.append({
            "project": project, "customer": customer_of(project),
            "items": len(rows), "passports": sum(status in PASSPORT_STATUSES for _item, status, _witness_ in rows),
            "issued": sum(status == ISSUED for _item, status, _witness_ in rows), "last_issued": _last(rows),
            # Заводские номера изделий — для поиска по FRX… во вкладке «Паспорта» (в таблице не показываются).
            "numbers": sorted({item.factory_number for item, _status, _witness_ in rows if item.factory_number}),
        })
    projects.sort(key=lambda row: (row["last_issued"] or "", row["project"]), reverse=True)
    return {"projects": projects}


@router.get("/project")
def passport_project(
    project: Annotated[str, Query(min_length=1, max_length=255)],
    principal: Annotated[Principal, Depends(passports_principal)],
    uow_factory: Annotated[Callable[[], Any], Depends(production_uow_factory)],
    techcards_factory: Annotated[Callable[[], Any] | None, Depends(techcards_uow_factory)],
) -> dict:
    """Карточка проекта: КБ проекта, под каждой — изделия по заводским номерам с состоянием паспорта."""
    with uow_factory() as uow:
        items = passport_register(uow.session, project)
    if not items:
        raise HTTPException(status_code=404, detail=f"У проекта {project} нет изделий с замером КСВН, приёмкой ОТК или паспортом")
    planned, batch_ids = _etk_facts(techcards_factory, items)
    batches = _batches(uow_factory, batch_ids)
    rows = _rows(items, planned, batches)
    customer_of = _customers(uow_factory)
    can_edit = section_allowed(principal, ("quality",), "edit")   # «Перевыпустить» — только тем, кто вправе (ОТК, админ)
    kbs: dict[str, dict[str, Any]] = {}
    by_task: dict[Any, dict[int, RegisterItem]] = defaultdict(dict)
    for entry in items:
        by_task[entry.task_id][entry.position] = entry
    for item, status, witness in sorted(rows, key=lambda row: (row[0].item, _k(row[0]))):
        kb = kbs.setdefault(item.item, {"item": item.item, "name": item.name, "items": [], "batch": None, "batches": []})
        if item.task_id in batches and (not batches[item.task_id]["by_batch"] or item.by_batch):
            # Паспорт на партию: одна строка на задание вместо строк изделий (`batch` — последнее задание КБ); при
            # «каждое изделие» — только принятые «партией ОТК», принятые по одному остаются строками изделий.
            shown = _shown(batches[item.task_id])
            # Подсказка кнопке: паспорт выдан и состав партии с выдачи не менялся (точное основание проверяет сервер).
            shown["reissuable"] = bool(can_edit and shown["status"] == ISSUED
                                       and batches[item.task_id]["issued_quantity"] == shown["quantity"])
            if all(entry["task_id"] != shown["task_id"] for entry in kb["batches"]):
                kb["batches"].append(shown)
                kb["batch"] = shown
            continue
        has_pdf = status in PASSPORT_STATUSES
        border_state = (_border_state(witness, by_task[item.task_id])
                        if status == BORDER and witness is not None else None)
        kb["items"].append({
            "factory_number": item.factory_number, "status": status,
            "reason": BORDER_REASONS[border_state] if border_state else REASONS.get(status, ""), "border_state": border_state,
            "issued_at": item.document.issued_at.isoformat() if item.document else None,
            "issued_local": item.document.issued_local.isoformat() if item.document else None,
            "version": item.document.version if item.document else None,
            "measured_on": _day(item.measured_at),
            # «Перевыпустить»: право ОТК на правку и последняя версия архива — по нынешнему замеру изделия.
            "reissuable": bool(can_edit and status == ISSUED and item.document is not None
                               and item.document.measurement_id is not None
                               and item.document.measurement_id == item.measurement_id),
            "public_url": item_passport_url(item.factory_number) if has_pdf else "",
            "pdf_url": f"/api/production/vswr/tasks/{item.task_id}/serials/{item.position}/passport.pdf" if has_pdf else "",
        })
    return {
        "project": project, "customer": customer_of(project),
        "items": len(rows), "passports": sum(status in PASSPORT_STATUSES for _item, status, _witness_ in rows),
        "kbs": list(kbs.values()),
    }
