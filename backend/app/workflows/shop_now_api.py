"""HTTP: «Цех сейчас» — экран мастера участка (RD6, UX-проход 09.12.2026, макет production 04). Только чтение.

* `GET /api/production/shop-now` — открытие вкладки и «Обновить»: кто чем занят (из «Сегодня» участка —
  `production_today_api.shop_today`, без чтения проектов «Загрузки»), что ждёт начала и чем заблокировано (просроченные
  доли первыми), станки участка. Читает только живое: задания «Запущено», выданные ЭТК, наборы и запросы на
  комплектацию проектов заданий участка; закрытые КБ (тяжёлое чтение проектов) — только если у проекта участка есть КБ
  без ЭТК и без задания, и не чаще раза в минуту на процесс (`_closed`).
* `GET /api/production/shop-now/people` — то, что экран перечитывает раз в минуту: шапка, люди и станки.

Что можно сделать в строке, решает сервер по правам вызывающего: «Закончить простой» — мастер (правка «Производства»,
как `downtime_api.stop_downtime`) и только у простоя человека или задания, не станка и не группы резки; «Назначить…» и
«Набрать комплект…» — правка «Производства» / «Комплектации». Новых команд экран не добавляет."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime
from threading import Lock
from time import monotonic
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select

from app.modules.production import machines as rules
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

# ── Станок одним словом (PRINCIPLES §5; ревью #1353: пресс «Работа» выходил «стоит») ─────────────────────────────────
WORKING, STOPPED, SETUP, NO_LINK = "работает", "стоит", "наладка", "нет связи"
OFFLINE = "не подключён"  # ERP станок не видит вовсе — только числом «не подключены к ERP»

# Каждое состояние, которое сообщает декодер станка своего вида, — явно одним из четырёх слов. Чего нет в таблице
# (новое слово декодера, «Код 109») — «нет связи», а сырой текст — в подсказке ячейки: никогда не «стоит» наугад.
MACHINE_WORDS: dict[str, dict[str, str]] = {
    "ob019": {  # линия резки ОБ.019, `machines.OB019_STATES`
        "Не сброшен — нужен сброс": STOPPED, "Идёт сброс": STOPPED, "Готов, ждёт пуска": STOPPED,
        "Работает": WORKING, "Пауза": STOPPED, "Аварийный стоп": STOPPED,
        "Пучок готов": WORKING,  # между пучками тиража: линия в работе, ждёт снятия пучка
        "Тираж готов": STOPPED,
    },
    "ob099": {  # пресс BZW ОБ.099, `ob099._state`
        "Авария": STOPPED, "Сброс выполняется": STOPPED, "Нужен сброс": STOPPED,
        "Калибровка": SETUP, "Приработка": SETUP, "CMK-проверка": SETUP,
        "Работа": WORKING, "Готов": STOPPED, "Ожидание": STOPPED,
    },
    "marking": {  # маркиратор Godex на проводе, `machines_api._marking_word`
        "Печатает": WORKING, "Готов": STOPPED,
        "Нет связи с ПК": NO_LINK, "Принтер не на связи": NO_LINK,
    },
}
# Связь агента с ПК / ПЛК (`machines.LINK_TEXTS`) у станка любого вида: станок, может быть, и работает, но ERP его не
# слышит — «нет связи» с причиной в ячейке. «На связи» без слова состояния («—», «Нет данных ПЛК») — тоже «нет связи»:
# что делает станок, неизвестно, но к ERP он подключён и в «не подключены» не считается.
LINK_WORDS = {text: (OFFLINE if code in ("not_installed", "not_connected") else NO_LINK)
              for code, (text, _tone) in rules.LINK_TEXTS.items()}
LINK_WORDS.update({machines_api.NOT_CONNECTED["text"]: OFFLINE, "—": NO_LINK, "Нет данных ПЛК": NO_LINK})


def machine_word(kind: str, text: str, *, setup: bool = False, downtime: bool = False) -> str:
    """Состояние станка одним словом: наладка (задача наладки «В работе») сильнее того, что сообщает станок; открытый
    простой станка в ERP — «стоит» (причина — в ячейке «Станок сообщает»)."""
    if setup:
        return SETUP
    if downtime:
        return STOPPED
    word = MACHINE_WORDS.get(kind, {}).get(text) or LINK_WORDS.get(text)
    return word or NO_LINK


def _machines(session, chosen: str, now: datetime, downtimes) -> tuple[list[dict], int]:
    """Станки участка (без площадки в БД.ОБ — на каждом участке): подключённые к ERP, или в наладке, или в простое.
    Остальные — только числом «не подключены»: о них ERP сказать нечего. Маркираторы читаются пачкой."""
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
        reported = entry["state"]["text"]
        word = machine_word(entry["kind"], reported, setup=unit_id in in_setup, downtime=downtime is not None)
        if word == OFFLINE:
            offline += 1
            continue
        counter = entry["counter"]
        rows.append({
            "inventory": entry["inventory"], "name": entry["name"], "equipment_id": entry["equipment_id"], "state": word,
            "reported": reported, "alarm": entry["state"]["tone"] == "danger", "job": entry["job"],
            "done": counter["value"], "of": counter["of"], "today": counter["today"],
            "downtime": {"reason": downtime.reason_name, "since": moscow(downtime.started_at).isoformat()}
            if downtime is not None else None,
            "last_seen": entry["last_seen"],
        })
    order = (STOPPED, NO_LINK, SETUP, WORKING)
    rows.sort(key=lambda row: (order.index(row["state"]), not row["alarm"], row["inventory"]))
    return rows, offline


# ── Закрытые КБ: полное чтение проектов (≈1 с на проде) — не чаще раза в минуту на процесс ─────────────────────────
CLOSED_TTL = 60.0
_closed_lock = Lock()
_closed_slot: list[tuple[Any, float, frozenset[str]]] = []


def _closed(request: Request) -> frozenset[str]:
    """`closed_kbs` с памятью на 60 с — на ту же базу (фабрику техкарт приложения)."""
    factory = getattr(request.app.state, "techcards_uow_factory", None)
    moment = monotonic()
    with _closed_lock:
        if _closed_slot and _closed_slot[0][0] is factory and moment - _closed_slot[0][1] < CLOSED_TTL:
            return _closed_slot[0][2]
    value = closed_kbs(request)
    with _closed_lock:
        _closed_slot[:] = [(factory, moment, value)]
    return value


def _rights(principal: Principal) -> dict:
    master = section_allowed(principal, ("production",), "edit")
    return {"assign": master, "end_downtime": master,
            "pick_kit": section_allowed(principal, ("fulfillment",), "edit"),
            "issue_etk": section_allowed(principal, ("techcards",), "edit")}


def _live(body: dict, principal: Principal, uow_factory: Callable[[], UnitOfWork], now: datetime) -> dict:
    """Люди с правом «Закончить простой» в строке и станки участка."""
    can = _rights(principal)
    with uow_factory() as uow:
        session = uow.session
        downtimes = SqlAlchemyDowntimeRepository(session).open_all()
        ids = [item.id for item in downtimes if item.equipment_id is None]
        # Простой группы резки заканчивают в карточке группы (`stop_downtime` отказывает) — кнопки в строке нет.
        cutting = set(session.scalars(select(CuttingWorkRow.downtime_id).where(CuttingWorkRow.downtime_id.in_(ids)))) \
            if ids else set()
        machines, offline = _machines(session, body["site"], now, downtimes)
    endable = {str(item) for item in ids if item not in cutting} if can["end_downtime"] else set()
    for person in body["people"]:
        downtime = person.get("downtime")
        if downtime is not None:
            downtime["can_end"] = downtime["id"] in endable
    return {
        "today": body["today"], "now": body["now"], "working_day": body["working_day"], "shift": body["shift"],
        "site": body["site"], "sites": body["sites"], "can_switch": body["can_switch"], "can": can,
        "people": body["people"], "machines": machines, "machines_offline": offline, "endable": endable,
    }


@router.get("/people")
def shop_now_people(
    principal: Annotated[Principal, Depends(production_overview_principal)],
    now: Annotated[datetime, Depends(moscow_now)],
    today: Annotated[date, Depends(moscow_today)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_read_uow_factory)],
    site: Annotated[str, Query(max_length=40)] = "",
) -> dict:
    """Перечитывание раз в минуту: шапка, люди, станки — без «Ждёт и стоит» (его читают открытие и «Обновить»)."""
    body = shop_today(principal, now, today, uow_factory, None, None, frozenset(), site, people_only=True)
    live = _live(body, principal, uow_factory, now)
    live.pop("endable")
    return live


@router.get("")
def shop_now(
    request: Request,
    principal: Annotated[Principal, Depends(production_overview_principal)],
    now: Annotated[datetime, Depends(moscow_now)],
    today: Annotated[date, Depends(moscow_today)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(production_read_uow_factory)],
    techcards_factory: Annotated[Callable[[], Any] | None, Depends(techcards_uow_factory)],
    fulfillment_factory: Annotated[Callable[[], Any] | None, Depends(_fulfillment)],
    site: Annotated[str, Query(max_length=40)] = "",
) -> dict:
    body = shop_today(principal, now, today, uow_factory, techcards_factory, fulfillment_factory,
                      lambda: _closed(request), site)
    live = _live(body, principal, uow_factory, now)
    endable = live.pop("endable")

    # Что ждёт и стоит: сначала просроченные доли (плановый конец прошёл), потом задания с прошедшим сроком, потом
    # причины, по которым работа не может начаться. «since» — с какого времени стоит, «due» — какой срок прошёл.
    waiting = [{
        "kind": "late", "project": line["project"], "item": line["item"], "task_id": line["task_id"],
        "task_number": line["task_number"], "operation_id": line["operation_id"], "position": line["position"],
        "stage": line["stage"], "operator_name": line["operator_name"], "since": None, "due": line["planned_finish"],
        "reason": f"Плановый конец прошёл, осталось {line['remaining']:g} шт" if line["remaining"] else "Плановый конец прошёл",
        "remaining": line["remaining"], "fix": "task", "downtime_id": None, "can_end": False,
    } for line in body["overdue"]["operations"]]
    waiting += [{
        "kind": "task_late", "project": task["project"], "item": task["item"], "task_id": task["task_id"],
        "task_number": task["task_number"], "operation_id": None, "position": None, "stage": "",
        "operator_name": "", "since": None, "due": task["deadline"], "reason": f"Срок задания прошёл {task['days']} дн. назад",
        "remaining": None, "fix": "task", "downtime_id": None, "can_end": False,
    } for task in body["overdue"]["tasks"]]
    # Простой человека стоит строкой в «Людях» («простой» сильнее работы, `today.person_state`) со своим действием —
    # второй раз его не показываем; простой задания целиком (без человека) виден только здесь.
    in_people = {person["downtime"]["id"] for person in live["people"] if person.get("downtime")}
    waiting += [{
        **{key: item[key] for key in ("kind", "project", "item", "task_id", "task_number", "operation_id", "position",
                                      "stage", "operator_name", "since", "reason", "fix", "downtime_id")},
        "due": None, "remaining": None,
        "can_end": bool(item["downtime_id"]) and item["downtime_id"] in endable,
    } for item in body["stuck"] if not (item["kind"] == "downtime" and item["downtime_id"] in in_people)]

    return {**live, "waiting": waiting, "handed": body["handed"]}
