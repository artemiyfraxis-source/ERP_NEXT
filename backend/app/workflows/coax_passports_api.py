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
from collections.abc import Callable
from datetime import datetime
from types import SimpleNamespace
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query

from app.modules.production.api import production_uow_factory, techcards_uow_factory
from app.modules.production.passport_documents import RegisterItem, passport_register
from app.modules.techcards.etk_builder import vswr_in_sample
from app.shared.http_auth import Principal
from app.shared.public_url import item_passport_url
from app.shared.project_number import normalize_project_number
from app.workflows.coax_passport_archive import OTK_ACCEPTED
from app.workflows.coax_vswr_api import NORM_KEY, _task_etk, coax_config, etk_control, passport_print_principal

router = APIRouter(prefix="/api/production/passports", tags=["production"])
passports_principal = passport_print_principal   # один вход: просмотр «Производства» или «ОТК»

ISSUED, READY, REJECTED, UNMEASURED, NO_NUMBER = "issued", "ready", "rejected", "unmeasured", "no_number"
NOT_ACCEPTED = "not_accepted"   # изделие без замера КСВН ещё не принято ОТК (паспорт — после приёмки)
BORDER = "border"   # «на границе допуска» (СТО ФРАК-002-2026 п. 13.3): паспорта нет до перемера или решения контролёра
ACCEPTED_OPEN_BOX = "accepted_open_box"   # принято по изделию, коробка ещё не принята: паспорт уже напечатан
PASSPORT_STATUSES = (ISSUED, READY, ACCEPTED_OPEN_BOX)
REASONS = {REJECTED: "не принято ОТК", NOT_ACCEPTED: "не принято ОТК", ACCEPTED_OPEN_BOX: "Принято, коробка не закрыта", BORDER: "на границе — требуется перемер", UNMEASURED: "не измерено",
           NO_NUMBER: "номер не выдан"}


def _needs_control(item: RegisterItem) -> bool:
    """Контроль КСВН из ЭТК нужен лишь изделию, статус которого от него зависит (`_status`): без номера, архива, замера
    и приёмки ОТК. У остальных статус не зависит от ЭТК — открывать её не нужно."""
    # Изделие вне выборки «1 из N», уже принятое ОТК, тоже судится по выборке партии (`_status` проверяет её раньше
    # приёмки) — поэтому приёмка ОТК ЭТК не отменяет, отменяют только свой замер или выданный паспорт.
    return bool(item.factory_number) and item.document is None and item.verdict is None


def _controls(techcards_factory, items: list[RegisterItem]) -> dict[Any, dict[str, Any] | None]:
    """«Контроль КСВН» заданий, у которых он влияет на статус (выборка «1 из N» даёт паспорт изделиям вне выборки); ЭТК
    не коаксиальной сборки — None: КСВН не меряется, паспорт — по приёмке ОТК. ЭТК читается один раз на (карточка,
    ревизия); у остальных заданий — None (в `_status` не используется)."""
    needed = {item.task_id for item in items if _needs_control(item)}
    controls: dict[Any, dict[str, Any] | None] = {}
    by_etk: dict[Any, dict[str, Any] | None] = {}
    for item in items:
        if item.task_id in controls:
            continue
        if item.task_id not in needed:
            controls[item.task_id] = None
            continue
        key = (item.techcard_id, item.techcard_revision) if item.techcard_id else (item.project, item.item, item.techcard_revision)
        if key not in by_etk:
            task = SimpleNamespace(techcard_id=item.techcard_id, techcard_revision=item.techcard_revision,
                                   project=item.project, item=item.item)
            document, _etk, _current = _task_etk(techcards_factory, task)
            norm = document.get(NORM_KEY) if isinstance(document.get(NORM_KEY), dict) else {}
            coax = coax_config(document) is not None or bool(norm)
            by_etk[key] = etk_control(document, norm) if coax else None
        controls[item.task_id] = by_etk[key]
    return controls


def _status(item: RegisterItem, control: dict[str, Any] | None, sample: list[RegisterItem]) -> str:
    """Как `item_passport.serial_passport`: сборка с замером (или выборкой партии) — по замеру, как раньше; без замера —
    паспорт изделия по приёмке ОТК."""
    if not item.factory_number:
        return NO_NUMBER
    if item.document is not None:
        return ISSUED
    verdict = item.verdict
    if control is not None and verdict is None and control.get("mode") == "sample" and not vswr_in_sample(control, item.position):
        measured = [unit.verdict for unit in sample if unit.verdict]
        if measured:
            if all(value == "pass" for value in measured):
                return READY
            return BORDER if "border" in measured and "fail" not in measured else REJECTED
    if verdict is not None:
        return {"pass": READY, "border": BORDER}.get(verdict, REJECTED)
    if item.status in OTK_ACCEPTED:
        return READY
    if item.item_accepted:
        return ACCEPTED_OPEN_BOX
    if control is not None and control.get("mode") != "none":
        return UNMEASURED
    return NOT_ACCEPTED


def _rows(techcards_factory, items: list[RegisterItem]) -> list[tuple[RegisterItem, str]]:
    controls = _controls(techcards_factory, items)
    by_task: dict[Any, list[RegisterItem]] = defaultdict(list)
    for item in items:
        by_task[item.task_id].append(item)
    result = []
    for item in items:
        control = controls[item.task_id]
        sample = [unit for unit in by_task[item.task_id] if control is not None and vswr_in_sample(control, unit.position)]
        result.append((item, _status(item, control, sample)))
    return result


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
    projects = []
    for project, group in by_project.items():
        rows = _rows(techcards_factory, group)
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
    _principal: Annotated[Principal, Depends(passports_principal)],
    uow_factory: Annotated[Callable[[], Any], Depends(production_uow_factory)],
    techcards_factory: Annotated[Callable[[], Any] | None, Depends(techcards_uow_factory)],
) -> dict:
    """Карточка проекта: КБ проекта, под каждой — изделия по заводским номерам с состоянием паспорта."""
    with uow_factory() as uow:
        items = passport_register(uow.session, project)
    if not items:
        raise HTTPException(status_code=404, detail=f"У проекта {project} нет изделий с замером КСВН, приёмкой ОТК или паспортом")
    rows = _rows(techcards_factory, items)
    customer_of = _customers(uow_factory)
    kbs: dict[str, dict[str, Any]] = {}
    for item, status in sorted(rows, key=lambda pair: (pair[0].item, _k(pair[0]))):
        kb = kbs.setdefault(item.item, {"item": item.item, "name": item.name, "items": []})
        has_pdf = status in PASSPORT_STATUSES
        kb["items"].append({
            "factory_number": item.factory_number, "status": status, "reason": REASONS.get(status, ""),
            "issued_at": item.document.issued_at.isoformat() if item.document else None,
            "version": item.document.version if item.document else None,
            "measured_on": _day(item.measured_at),
            "public_url": item_passport_url(item.factory_number) if has_pdf else "",
            "pdf_url": f"/api/production/vswr/tasks/{item.task_id}/serials/{item.position}/passport.pdf" if has_pdf else "",
        })
    return {
        "project": project, "customer": customer_of(project),
        "items": len(rows), "passports": sum(status in PASSPORT_STATUSES for _item, status in rows),
        "kbs": list(kbs.values()),
    }
