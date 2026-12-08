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
from app.modules.production.qc_items import SAMPLE_MODES, accepted_by_batch, latest_reviews, vswr_withheld
from app.modules.production.vswr import HELD as VSWR_HELD, HELD_NAME
from app.modules.techcards.etk_builder import otk_control, vswr_in_sample
from app.shared.http_auth import Principal, section_allowed
from app.shared.public_url import item_passport_url
from app.shared.project_number import normalize_project_number
from app.workflows.coax_passport_archive import OTK_ACCEPTED
from app.workflows.batch_passport import _accepted, batch_summary
from app.workflows.coax_vswr_api import NORM_KEY, _task_etk, coax_config, etk_control, passport_print_principal
from app.workflows.otk_sample import OtkState, vswr_requirement

router = APIRouter(prefix="/api/production/passports", tags=["production"])
passports_principal = passport_print_principal   # один вход: просмотр «Производства» или «ОТК»

ISSUED, READY, REJECTED, UNMEASURED, NO_NUMBER = "issued", "ready", "rejected", "unmeasured", "no_number"
NOT_ACCEPTED = "not_accepted"   # изделие ещё не принято ОТК (паспорт — после приёмки, и у измеренной сборки тоже)
REFUSED = "refused"   # паспорт на партию не выдаётся: в партии изделия без того, что требует план контроля ЭТК
BORDER = "border"   # «на границе допуска» (СТО ФРАК-002-2026 п. 13.3): паспорта нет до перемера или решения контролёра
# «Годно» через переход без подтверждённых данных (СТО ФРАК-002, #1151): паспорта нет до подтверждения контролёра.
HELD = "held"
ACCEPTED_OPEN_BOX = "accepted_open_box"   # принято по изделию, коробка ещё не принята: паспорт уже напечатан
PASSPORT_STATUSES = (ISSUED, READY, ACCEPTED_OPEN_BOX)
# Старый «на границе» (до 04.12.2026): состояние серии рядом со статусом `border` (ревью #1260) — реестр не называет
# действие, которое сервер запретит. Перемер, который тоже на границе (`repeat_of`), ждёт решения контролёра
# (`vswr.awaiting_controller`: готовность `border` уже значит, что затухание не брак); иначе разрешён новый замер.
BORDER_OPEN, BORDER_AWAITING = "open", "awaiting_controller"
BORDER_REASONS = {BORDER_OPEN: "старый замер «на границе» (до 04.12.2026) — нужен новый замер",
                  BORDER_AWAITING: "старый замер «на границе» (до 04.12.2026), перемер тоже на границе — ждёт решения контролёра"}
REASONS = {REJECTED: "не принято ОТК", NOT_ACCEPTED: "не принято ОТК", REFUSED: "паспорт на партию не выдаётся", ACCEPTED_OPEN_BOX: "Принято, коробка не закрыта", BORDER: "на границе — требуется перемер", HELD: HELD_NAME, UNMEASURED: "не измерено",
           NO_NUMBER: "номер не выдан"}


def _needs_control(item: RegisterItem) -> bool:
    """Контроль КСВН из ЭТК нужен лишь изделию, статус которого от него зависит (`_status`): без номера, архива, замера
    и приёмки ОТК. У остальных статус не зависит от ЭТК — открывать её не нужно."""
    # Изделие вне выборки «1 из N», уже принятое ОТК, тоже судится по выборке партии (`_status` проверяет её раньше
    # приёмки) — поэтому приёмка ОТК ЭТК не отменяет, отменяют только свой замер или выданный паспорт.
    return bool(item.factory_number) and item.document is None and item.verdict is None


def _etk_facts(techcards_factory, items: list[RegisterItem]) -> tuple[dict[Any, dict[str, Any] | None], dict[Any, Any]]:
    """(«Контроль КСВН» заданий, задания с паспортом на партию → {required: требует ли ЭТК замер КСВН изделия до
    паспорта или None — `otk_sample.vswr_requirement`, state: «Контроль ОТК» ЭТК, by_batch: паспорт только у принятых
    «партией ОТК»}). Контроль КСВН — у заданий, где он влияет на статус (выборка «1 из N» даёт паспорт изделиям вне
    выборки); ЭТК не коаксиальной сборки — None: КСВН не меряется, паспорт — по приёмке ОТК. Паспорт на партию — ЭТК
    «Контроль ОТК» 1 шт. на партию / 1 из N / без проверки, а при «каждое изделие» — если есть принятые «партией ОТК»
    (QUALITY-06). ЭТК читается один раз на (карточка, ревизия) на весь запрос."""
    needed = {item.task_id for item in items if _needs_control(item)}
    by_batch_tasks = {item.task_id for item in items if item.by_batch}
    controls: dict[Any, dict[str, Any] | None] = {}
    batch: dict[Any, Any] = {}
    by_etk: dict[Any, tuple[dict[str, Any] | None, bool, Any, Any]] = {}
    for item in items:
        if item.task_id in controls:
            continue
        key = (item.techcard_id, item.techcard_revision) if item.techcard_id else (item.project, item.item, item.techcard_revision)
        if key not in by_etk:
            task = SimpleNamespace(techcard_id=item.techcard_id, techcard_revision=item.techcard_revision,
                                   project=item.project, item=item.item)
            document, _etk, _current = _task_etk(techcards_factory, task)
            norm = document.get(NORM_KEY) if isinstance(document.get(NORM_KEY), dict) else {}
            coax = coax_config(document) is not None or bool(norm)
            control = etk_control(document, norm) if coax else None
            otk = otk_control(document)
            by_etk[key] = (control, otk["mode"] in SAMPLE_MODES, vswr_requirement(control, document), OtkState(otk))
        control, sampled, required, state = by_etk[key]
        controls[item.task_id] = control if item.task_id in needed else None
        if sampled or item.task_id in by_batch_tasks:
            batch[item.task_id] = {"required": required, "state": state, "by_batch": not sampled}
    return controls, batch


def _status(item: RegisterItem, control: dict[str, Any] | None, sample: list[RegisterItem]) -> str:
    """Как `item_passport.serial_passport`: сборка с замером (или выборкой партии) — по замеру, как раньше; без замера —
    паспорт изделия по приёмке ОТК."""
    if not item.factory_number:
        return NO_NUMBER
    if item.document is not None:
        return ISSUED
    if item.conceded and item.item_accepted:
        # «Использовать как есть» — паспорт с решением о несоответствии, с замером или без.
        return READY if item.status in OTK_ACCEPTED else ACCEPTED_OPEN_BOX
    verdict = item.verdict
    if control is not None and verdict is None and control.get("mode") == "sample" and not vswr_in_sample(control, item.position):
        measured = [unit.verdict for unit in sample if unit.verdict]
        if measured:
            if all(value == "pass" for value in measured):
                return READY if item.status in OTK_ACCEPTED else ACCEPTED_OPEN_BOX if item.item_accepted else NOT_ACCEPTED
            if "fail" in measured:
                return REJECTED
            return BORDER if "border" in measured else HELD if VSWR_HELD in measured else REJECTED
    if verdict == "pass":
        # Годный замер — ещё не паспорт: до решения ОТК его нет (QUALITY-22), «готов к выдаче» — только принятому.
        return READY if item.status in OTK_ACCEPTED else ACCEPTED_OPEN_BOX if item.item_accepted else NOT_ACCEPTED
    if verdict is not None:
        return {"border": BORDER, VSWR_HELD: HELD}.get(verdict, REJECTED)
    if control is not None and control.get("mode") != "none" and vswr_in_sample(control, item.position):
        # ЭТК велит мерить это изделие: без годного замера паспорта нет, даже принятому ОТК (координатор 03.12.2026).
        return UNMEASURED
    if item.status in OTK_ACCEPTED:
        return READY
    if item.item_accepted:
        return ACCEPTED_OPEN_BOX
    if control is not None and control.get("mode") != "none":
        return UNMEASURED
    return NOT_ACCEPTED


def _border_state(item: RegisterItem, sample: list[RegisterItem]) -> str:
    """Состояние старой серии «на границе» строки реестра: своя последняя запись или (паспорт по выборке) — записи
    образцов: есть открытая серия — новый замер разрешён, иначе все ждут контролёра."""
    units = [item] if item.verdict == BORDER else [unit for unit in sample if unit.verdict == BORDER]
    return BORDER_OPEN if not units or any(not unit.repeat for unit in units) else BORDER_AWAITING


def _rows(items: list[RegisterItem], controls: Mapping[Any, dict[str, Any] | None],
          batches: Mapping[Any, Mapping[str, Any]]) -> list[tuple[RegisterItem, str]]:
    """(изделие, состояние паспорта). Изделие задания с паспортом на партию — по паспорту партии: выдан, принято (готов
    к выдаче) или не принято ОТК."""
    by_task: dict[Any, list[RegisterItem]] = defaultdict(list)
    for item in items:
        by_task[item.task_id].append(item)
    result = []
    for item in items:
        control = controls[item.task_id]
        if item.task_id in batches and (not batches[item.task_id]["by_batch"] or item.by_batch):
            batch = batches[item.task_id]
            accepted = item.factory_number is not None and item.factory_number in batch["accepted"]
            result.append((item, NO_NUMBER if not item.factory_number else REFUSED if accepted and batch["refused"] else
                           (ISSUED if batch["issued_version"] else READY) if accepted else NOT_ACCEPTED))
            continue
        sample = [unit for unit in by_task[item.task_id] if control is not None and vswr_in_sample(control, unit.position)]
        result.append((item, _status(item, control, sample)))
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
            latest = latest_reviews(list(uow.qc_reviews.for_task(task_id)))
            withheld = vswr_withheld(serials, latest, list(uow.vswr.list_for_task(task_id)), facts["required"])
            summary = batch_summary(uow, task, serials, latest, withheld, by_batch=facts["by_batch"],
                                    required=facts["required"], state=facts["state"])
            accepted = {serial.factory_number for serial in serials if serial.factory_number
                        and _accepted(serial, latest.get(serial.id)) and serial.id not in withheld
                        and (not facts["by_batch"] or accepted_by_batch(latest.get(serial.id)))}
        refused = summary["refused"]
        status = (REFUSED if refused else ISSUED if summary["issued_version"] else READY if summary["available"]
                  else NOT_ACCEPTED)
        result[task_id] = {
            "task_id": str(task_id), "item": task.item, "name": task.name or "", "number": summary["number"],
            "quantity": refused["quantity"] if refused else summary["quantity"], "task_quantity": task.quantity,
            "numbers": summary["numbers"],
            "status": status, "reason": refused["text"] if refused else REASONS.get(status, ""),
            "version": summary["issued_version"], "by_batch": facts["by_batch"], "refused": bool(refused),
            "issued_at": summary["issued_at"], "pdf_url": summary["pdf_url"],
            "public_url": item_passport_url(summary["first"]) if summary["available"] and summary["first"] else "",
            "accepted": accepted, "issued_version": summary["issued_version"],
            "issued_quantity": summary["issued_quantity"],
        }
    return result


def _shown(batch: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in batch.items()
            if key not in ("accepted", "issued_version", "issued_quantity", "by_batch", "refused")}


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
    dates = [item.document.issued_at if item.document else item.measured_at for item, _status in rows]
    dates = [value for value in dates if value is not None]
    return _day(max(dates)) if dates else None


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
    controls, batch_ids = _etk_facts(techcards_factory, items)
    batches = _batches(uow_factory, batch_ids)
    projects = []
    for project, group in by_project.items():
        rows = _rows(group, controls, batches)
        projects.append({
            "project": project, "customer": customer_of(project),
            "items": len(rows), "passports": sum(status in PASSPORT_STATUSES for _item, status in rows),
            "issued": sum(status == ISSUED for _item, status in rows), "last_date": _last(rows),
        })
    projects.sort(key=lambda row: (row["last_date"] or "", row["project"]), reverse=True)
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
    controls, batch_ids = _etk_facts(techcards_factory, items)
    batches = _batches(uow_factory, batch_ids)
    rows = _rows(items, controls, batches)
    customer_of = _customers(uow_factory)
    can_edit = section_allowed(principal, ("quality",), "edit")   # «Перевыпустить» — только тем, кто вправе (ОТК, админ)
    kbs: dict[str, dict[str, Any]] = {}
    for item, status in sorted(rows, key=lambda pair: (pair[0].item, _k(pair[0]))):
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
        border_state = _border_state(item, [unit for unit in items if unit.task_id == item.task_id
                                            and controls[item.task_id] is not None
                                            and vswr_in_sample(controls[item.task_id], unit.position)]) if status == BORDER else None
        kb["items"].append({
            "factory_number": item.factory_number, "status": status,
            "reason": BORDER_REASONS[border_state] if border_state else REASONS.get(status, ""), "border_state": border_state,
            "issued_at": item.document.issued_at.isoformat() if item.document else None,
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
        "items": len(rows), "passports": sum(status in PASSPORT_STATUSES for _item, status in rows),
        "kbs": list(kbs.values()),
    }
