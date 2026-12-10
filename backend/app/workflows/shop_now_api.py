"""HTTP: «Цех сейчас» — экран мастера участка (RD6, UX-проход 09.12.2026, макет production 04). Только чтение.

Один запрос на открытие: кто чем занят сейчас (из «Сегодня» участка — `production_today_api.shop_today`, без чтения
проектов «Загрузки»), что ждёт начала и чем заблокировано (просроченные доли первыми), станки участка — работают,
стоят, в наладке, в простое. Что можно сделать в строке, решает сервер по правам вызывающего: «Закончить простой» —
мастер (правка «Производства», как `downtime_api.stop_downtime`) и только у простоя человека или задания, не станка и не
группы резки; «Назначить…» — правка «Производства». Новых команд экран не добавляет: строки ведут в карточку задания,
очередь монтажника, «Компетенции», техкарты, комплектацию, «Оборудование»."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from app.modules.production.api import closed_kbs, production_read_uow_factory, techcards_uow_factory
from app.modules.production.application import UnitOfWork
from app.modules.production.cutting_infrastructure import CuttingWorkRow
from app.modules.production.downtime import moscow
from app.modules.production.downtime_infrastructure import SqlAlchemyDowntimeRepository
from app.modules.production.machine_load import normalized_site
from app.modules.references.equipment import field
from app.shared.clock import moscow_now, moscow_today
from app.shared.http_auth import Principal, production_overview_principal, section_allowed
from app.workflows import machines_api
from app.workflows.production_today_api import _fulfillment, shop_today

router = APIRouter(prefix="/api/production/shop-now", tags=["production"])

# Одно состояние — одно слово (PRINCIPLES §5): что станок сообщает, сведено к словам экрана.
MACHINE_RUNNING = ("Работает", "Печатает")
MACHINE_ALARM = ("Аварийный стоп", "Авария")
NOT_CONNECTED = ("Не подключён", "Агент не установлен", "Нет подключения", "—")


def machine_word(text: str, tone: str, *, setup: bool, downtime: bool) -> str:
    """Состояние станка одним словом: наладка и простой сильнее того, что сообщает ПЛК."""
    if setup:
        return "наладка"
    if downtime:
        return "простой"
    if text in MACHINE_RUNNING:
        return "работает"
    if text in MACHINE_ALARM:
        return "авария"
    if text in NOT_CONNECTED:
        return "не подключён"
    if tone == "danger" or text.startswith("Нет связи") or "не отвечает" in text or text == "Нет данных ПЛК":
        return "нет связи"
    return "стоит"


def _machines(session, chosen: str, now: datetime, downtimes) -> tuple[list[dict], int]:
    """Станки участка (без площадки в БД.ОБ — на каждом участке): подключённые к ERP, или в наладке, или в простое.
    Остальные — только числом «не подключены»: о них ERP сказать нечего."""
    from app.modules.equipment_setup.infrastructure import SetupTaskRow

    equipment = machines_api._equipment(session)
    in_setup = set(session.scalars(select(SetupTaskRow.machine_id).where(SetupTaskRow.status == "InProgress")))
    stopped = {item.equipment_id: item for item in downtimes if item.equipment_id is not None}
    rows, offline = [], 0
    for entry in machines_api._machine_list(session, equipment, now):
        units = equipment.get(machines_api._inventory(entry["inventory"]), [])
        sites = {normalized_site(field(unit.fields or {}, machines_api.SITE_KEY)) for unit in units} - {""}
        if sites and chosen not in sites:
            continue
        unit_id = UUID(entry["equipment_id"]) if entry["equipment_id"] else None
        downtime = stopped.get(unit_id) if unit_id else None
        word = machine_word(entry["state"]["text"], entry["state"]["tone"], setup=unit_id in in_setup,
                            downtime=downtime is not None)
        if word == "не подключён":
            offline += 1
            continue
        counter = entry["counter"]
        rows.append({
            "inventory": entry["inventory"], "name": entry["name"], "equipment_id": entry["equipment_id"], "state": word,
            "reported": entry["state"]["text"], "job": entry["job"],
            "done": counter["value"], "of": counter["of"], "today": counter["today"],
            "downtime": {"reason": downtime.reason_name, "since": moscow(downtime.started_at).isoformat()}
            if downtime is not None else None,
            "last_seen": entry["last_seen"],
        })
    order = ("авария", "простой", "нет связи", "наладка", "стоит", "работает")
    rows.sort(key=lambda row: (order.index(row["state"]) if row["state"] in order else 99, row["inventory"]))
    return rows, offline


@router.get("")
def shop_now(
    principal: Annotated[Principal, Depends(production_overview_principal)],
    now: Annotated[datetime, Depends(moscow_now)],
    today: Annotated[date, Depends(moscow_today)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_read_uow_factory)],
    techcards_factory: Annotated[Callable[[], Any] | None, Depends(techcards_uow_factory)],
    fulfillment_factory: Annotated[Callable[[], Any] | None, Depends(_fulfillment)],
    closed: Annotated[frozenset[str], Depends(closed_kbs)],
    site: Annotated[str, Query(max_length=40)] = "",
) -> dict:
    body = shop_today(principal, now, today, uow_factory, techcards_factory, fulfillment_factory, closed, site)
    master = section_allowed(principal, ("production",), "edit")
    with uow_factory() as uow:
        session = uow.session
        downtimes = SqlAlchemyDowntimeRepository(session).open_all()
        ids = [item.id for item in downtimes if item.equipment_id is None]
        # Простой группы резки заканчивают в карточке группы (`stop_downtime` отказывает) — кнопки в строке нет.
        cutting = set(session.scalars(select(CuttingWorkRow.downtime_id).where(CuttingWorkRow.downtime_id.in_(ids)))) \
            if ids else set()
        machines, offline = _machines(session, body["site"], now, downtimes)
    endable = {str(item) for item in ids if item not in cutting} if master else set()

    for person in body["people"]:
        downtime = person.get("downtime")
        if downtime is not None:
            downtime["can_end"] = downtime["id"] in endable

    # Что ждёт и стоит: сначала просроченные доли (плановый конец прошёл), потом задания с прошедшим сроком, потом
    # причины, по которым работа не может начаться.
    waiting = [{
        "kind": "late", "project": line["project"], "item": line["item"], "task_id": line["task_id"],
        "task_number": line["task_number"], "operation_id": line["operation_id"], "position": line["position"],
        "stage": line["stage"], "operator_name": line["operator_name"], "since": line["planned_finish"],
        "reason": f"Плановый конец прошёл, осталось {line['remaining']:g} шт" if line["remaining"] else "Плановый конец прошёл",
        "remaining": line["remaining"], "fix": "task", "downtime_id": None, "can_end": False,
    } for line in body["overdue"]["operations"]]
    waiting += [{
        "kind": "task_late", "project": task["project"], "item": task["item"], "task_id": task["task_id"],
        "task_number": task["task_number"], "operation_id": None, "position": None, "stage": "",
        "operator_name": "", "since": task["deadline"], "reason": f"Срок задания прошёл {task['days']} дн. назад",
        "remaining": None, "fix": "task", "downtime_id": None, "can_end": False,
    } for task in body["overdue"]["tasks"]]
    # Простой человека уже стоит строкой в «Людях» со своим действием — второй раз его не показываем; простой задания
    # целиком (без человека) виден только здесь.
    in_people = {person["downtime"]["id"] for person in body["people"] if person.get("downtime")}
    waiting += [{
        **{key: item[key] for key in ("kind", "project", "item", "task_id", "task_number", "operation_id", "position",
                                      "stage", "operator_name", "since", "reason", "fix", "downtime_id")},
        "remaining": None, "can_end": bool(item["downtime_id"]) and item["downtime_id"] in endable,
    } for item in body["stuck"] if not (item["kind"] == "downtime" and item["downtime_id"] in in_people)]

    return {
        "today": body["today"], "now": body["now"], "working_day": body["working_day"], "shift": body["shift"],
        "site": body["site"], "sites": body["sites"], "can_switch": body["can_switch"],
        "can": {"assign": master, "end_downtime": master},
        "people": body["people"],
        "waiting": waiting,
        "handed": body["handed"],
        "machines": machines,
        "machines_offline": offline,
    }
