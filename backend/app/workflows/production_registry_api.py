"""«Производство» → «Реестр изделий» (владелец 02.12.2026: «где хранилище всех сборок с их заводскими номерами — не вижу»;
v2 после просмотра на сервере: группы по заказу и КБ, колонки по типу сборки, карточка КБ, без отменённых заданий).

Список — группа на КБ заказа (проект → КБ): наименование, количество, изделия по статусам, сколько проверено и принято,
паспорта, период, чем контролировали. Группы — свежие первыми (последнее событие изделия). Карточка КБ
(`/kb`) — «что и как мерится»: чек-лист ОТК из ЭТК задания (что, норма, чем, по какой методике), ревизия ЭТК и основание
нормы, режим КСВН («каждое», «1 из N», «не проверять»), и изделия с результатами ровно тех проверок, что есть в плане:
у коаксиальной сборки — КСВН и затухание с нормами, у жгута — прозвонка, изоляция, размеры; КСВН там, где плана КСВН нет,
не показывается.

Склад ГП ведёт КБ штуками и серийных номеров не трогает, поэтому статусы «Сдано на ГП» и «Отгружено» (владелец 07.12.2026:
отгруженные КБ в реестре не видны) не хранятся, а выводятся при чтении по строке `finished_goods` той же КБ (ключ
`kit_stage_key`): из подходящих изделий (не «Брак», не «На доработке», не отменённое задание; сначала «Сдано на ГП», затем
«Принято ОТК», затем «В работе»; внутри — по заданию и позиции) первые `отгружено` получают «Отгружено», следующие
`принято − отгружено` — «Сдано на ГП». Такое изделие помечено `derived`, записанный статус — в `stored_status`; отгруженное
без решения ОТК — `no_qc` («без ОТК»). КБ, принятые или отгруженные без заводских номеров (до 14.10.2026), идут группами
`no_serials` со штуками склада; счётчики и вкладки статусов — в штуках. У каждой группы `goods` — строка склада ГП и дата
последней отгрузки. Изделия отменённых заданий в реестр не идут (`cancelled=true` — показать); статус такого изделия — «Задание отменено»,
а не «В работе». Только чтение по таблицам доски ОТК, «Паспортов» и «Приёмки с производства»; миграции нет. Видят
просмотр «Производства» или «ОТК» (вход тот же, что у «Паспортов»). Дата изделия — решение ОТК, без него — последний
замер КСВН, без него — запуск задания (по Москве). Изделий в цехе тысячи: строки читаются колонками (без файлов замеров
и PDF), отбираются и листаются в Python.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select

from app.modules.production.api import production_uow_factory, techcards_uow_factory
from app.modules.production.autoplan_api import references_uow_factory
from app.modules.production.domain import ProductionStatus
from app.modules.production.infrastructure import (
    ProductionBoxRow,
    ProductionQcReviewCheckRow,
    ProductionQcReviewRow,
    ProductionSerialRow,
    ProductionTaskRow,
    ProductionVswrMeasurementRow,
)
from app.modules.production.passport_documents import SqlAlchemyPassportDocumentRepository
from app.modules.production.qc_items import STATE_NAMES, ReviewState
from app.modules.production.vswr import HELD, HELD_NAME, VERDICT_NAMES, VswrVerdict, readiness
from app.modules.production.plan import kit_stage_key
from app.modules.shipping.infrastructure import FinishedGoodMoveRow, FinishedGoodRow
from app.shared.clock import MOSCOW, as_utc, moscow_now
from app.shared.http_auth import Principal
from app.shared.public_url import item_passport_url
from app.workflows.coax_vswr_api import _task, passport_print_principal

router = APIRouter(prefix="/api/production/registry", tags=["production"])
logger = logging.getLogger(__name__)
registry_principal = passport_print_principal   # просмотр «Производства» или «ОТК» — как у «Паспортов»

STATUSES = ("В работе", "Принято ОТК", "Сдано на ГП", "Отгружено", "Брак", "На доработке")
CANCELLED_STATUS = "Задание отменено"
ACCEPTED = frozenset({"Принято ОТК", "Сдано на ГП"})
NOT_SHIPPABLE = frozenset({"Брак", "На доработке", CANCELLED_STATUS})   # такие изделия склад ГП «не отгружал»
SHIP_ORDER = {"Сдано на ГП": 0, "Принято ОТК": 1, "В работе": 2}
LOSS_NAMES = {"pass": "Годно", "fail": "Не годно"}
CHECK_NAMES = {"visual": "Осмотр", "dimensions": "Размеры", "marking": "Маркировка", "vswr": "КСВН",
               "continuity": "Прозвонка", "insulation": "Изоляция", "passport": "Паспорт"}
CHECK_ORDER = tuple(CHECK_NAMES)
MAX_LIMIT = 500

Factory = Annotated[Callable[[], Any], Depends(production_uow_factory)]
StatusFilter = Annotated[Literal["", "В работе", "Принято ОТК", "Сдано на ГП", "Отгружено", "Брак", "На доработке",
                                 "Задание отменено"],
                         Query()]


def _number(value: Decimal | None) -> float | None:
    return float(value) if value is not None else None


def _day(value: datetime | None) -> date | None:
    return as_utc(value).astimezone(MOSCOW).date() if value is not None else None


def _fold(text: str) -> str:
    return text.casefold().replace("ё", "е")


def _goods_state(good) -> str:
    """Состояние КБ на складе ГП (штуки КБ, не изделия: склад считает КБ числом)."""
    accepted, packed, sent = good.accepted or 0, good.shipped or 0, good.sent or 0
    if accepted > 0 and sent >= accepted:
        return "Отгружено"
    if sent > 0:
        return "Частично отгружено"
    if accepted > 0 and packed >= accepted:
        return "Упаковано"
    return "На складе ГП"


def _vswr_verdict(measured) -> dict[str, str]:
    """КСВН вердикт строки реестра: «held» — «Годно» через переход без подтверждённых данных ждёт контролёра."""
    if readiness(measured.verdict, measured.loss_verdict or "", measured.verdict_manual, measured.file_meta) == HELD:
        return {"verdict": HELD, "verdict_name": HELD_NAME}
    return {"verdict": measured.verdict, "verdict_name": VERDICT_NAMES.get(VswrVerdict(measured.verdict), measured.verdict)}


def _latest_by_attempt(rows) -> dict[UUID, Any]:
    latest: dict[UUID, Any] = {}
    for row in rows:
        if row.serial_id not in latest or row.attempt > latest[row.serial_id].attempt:
            latest[row.serial_id] = row
    return latest


def _items(session, *, cancelled: bool, project: str | None = None, item: str | None = None) -> list[dict[str, Any]]:
    """Изделия заданий со всем, что о них известно; `cancelled` — и изделия отменённых заданий."""
    serial, task = ProductionSerialRow, ProductionTaskRow
    query = select(
        serial.id, serial.position, serial.status, serial.factory_number, serial.current_box_id, serial.finished_goods_grn,
        task.id.label("task_id"), task.number.label("task_number"), task.status.label("task_status"), task.quantity,
        task.project, task.item, task.name, task.created_at, task.techcard_revision, task.qc_norm_revision,
    ).join(task, task.id == serial.task_id)
    if not cancelled:
        query = query.where(task.status != ProductionStatus.CANCELLED.value)
    if project is not None:
        query = query.where(task.project == project)
    if item is not None:
        query = query.where(task.item == item)
    pairs = session.execute(query).all()
    if not pairs:
        return []
    ids = [row.id for row in pairs]
    chunks = [ids[start:start + 500] for start in range(0, len(ids), 500)]
    measure = ProductionVswrMeasurementRow
    measurements = _latest_by_attempt(row for chunk in chunks for row in session.execute(select(
        measure.serial_id, measure.attempt, measure.max_vswr, measure.max_vswr_mhz, measure.norm_vswr_max,
        measure.verdict, measure.loss_peak_db, measure.loss_norm_db, measure.loss_verdict, measure.measured_at,
        measure.verdict_manual, measure.file_meta,
    ).where(measure.serial_id.in_(chunk))).all())
    review = ProductionQcReviewRow
    reviews = _latest_by_attempt(row for chunk in chunks for row in session.execute(select(
        review.id, review.serial_id, review.attempt, review.state, review.etk_revision, review.inspector_name,
        review.decided_at, review.defect_number).where(review.serial_id.in_(chunk))).all())
    checks: dict[UUID, dict[str, dict[str, Any]]] = defaultdict(dict)
    review_ids = [row.id for row in reviews.values()]
    for start in range(0, len(review_ids), 500):
        for row in session.execute(select(
                ProductionQcReviewCheckRow.review_id, ProductionQcReviewCheckRow.kind, ProductionQcReviewCheckRow.result,
                ProductionQcReviewCheckRow.value, ProductionQcReviewCheckRow.checked_by, ProductionQcReviewCheckRow.checked_at,
        ).where(ProductionQcReviewCheckRow.review_id.in_(review_ids[start:start + 500]))).all():
            checks[row.review_id][row.kind] = {
                "result": row.result, "value": row.value or "", "checked_by": row.checked_by or "",
                "checked_at": row.checked_at.isoformat() if row.checked_at else None}
    box_ids = {row.current_box_id for row in pairs if row.current_box_id is not None}
    boxes = {row.id: row for row in session.execute(select(
        ProductionBoxRow.id, ProductionBoxRow.number, ProductionBoxRow.code).where(ProductionBoxRow.id.in_(box_ids))).all()} \
        if box_ids else {}
    grns = {row.finished_goods_grn for row in pairs if row.finished_goods_grn}
    goods = {row.grn: row for row in session.scalars(select(FinishedGoodRow).where(FinishedGoodRow.grn.in_(grns)))} \
        if grns else {}
    documents = SqlAlchemyPassportDocumentRepository(session).latest_by_serial(ids)

    result = []
    for row in pairs:
        measured = measurements.get(row.id)
        decided = reviews.get(row.id)
        document = documents.get(row.id)
        box = boxes.get(row.current_box_id) if row.current_box_id else None
        good = goods.get(row.finished_goods_grn) if row.finished_goods_grn else None
        decision_at = decided.decided_at if decided is not None else None
        activity = decision_at or (measured.measured_at if measured is not None else None) or row.created_at
        revision = decided.etk_revision if decided is not None and decided.etk_revision is not None else (
            row.qc_norm_revision if row.qc_norm_revision is not None else row.techcard_revision)
        task_cancelled = row.task_status == ProductionStatus.CANCELLED.value
        qc_ok = row.status in ACCEPTED or (
            row.status not in ("Брак", "На доработке") and decided is not None and decided.state == ReviewState.ACCEPTED.value)
        # Отменили задание — его незаконченные изделия не «в работе» (владелец 02.12, 708К. КБ11–13).
        status = CANCELLED_STATUS if task_cancelled and row.status in ("В работе", "На доработке") else row.status
        result.append({
            "serial_id": str(row.id), "factory_number": row.factory_number, "position": row.position,
            "project": row.project, "item": row.item, "name": row.name or "",
            "task_id": str(row.task_id), "task_number": row.task_number, "task_cancelled": task_cancelled,
            "task_quantity": row.quantity, "task_created_at": row.created_at,
            "task_revision": row.qc_norm_revision if row.qc_norm_revision is not None else row.techcard_revision,
            "etk_revision": revision, "status": status, "stored_status": status, "derived": False, "no_qc": False,
            "qc_ok": qc_ok, "activity": as_utc(activity), "date": _day(activity).isoformat(),
            "checks": checks.get(decided.id, {}) if decided is not None else {},
            "vswr": None if measured is None else {
                "max_vswr": _number(measured.max_vswr), "max_vswr_mhz": _number(measured.max_vswr_mhz),
                # «Годно», ждущее подтверждения контролёра (`vswr.readiness`), — не «Годно».
                **_vswr_verdict(measured),
                "loss_db": _number(measured.loss_peak_db), "loss_norm_db": _number(measured.loss_norm_db),
                "loss_verdict": measured.loss_verdict, "loss_verdict_name": LOSS_NAMES.get(measured.loss_verdict, ""),
                "measured_at": measured.measured_at.isoformat(),
            },
            "qc": None if decided is None else {
                "state": decided.state, "state_name": STATE_NAMES.get(ReviewState(decided.state), decided.state),
                "decided_at": decision_at.isoformat() if decision_at else None,
                "inspector": decided.inspector_name or "", "defect_number": decided.defect_number,
            },
            "passport": None if document is None else {
                "version": document.version, "issued_at": document.issued_at.isoformat(),
                "pdf_url": f"/api/production/vswr/tasks/{row.task_id}/serials/{row.position}/passport.pdf",
                "public_url": item_passport_url(document.factory_number),
            },
            "box": None if box is None else {"number": box.number, "code": box.code},
            "goods": None if row.finished_goods_grn is None else {
                "grn": row.finished_goods_grn,
                "state": _goods_state(good) if good is not None else "",
                "accepted": _number(good.accepted) if good is not None else None,
                "sent": _number(good.sent) if good is not None else None,
                "location": good.location if good is not None else "",
            },
        })
    return result


def _goods_by_kb(session) -> dict[str, dict[str, Any]]:
    """Склад ГП по КБ (`kit_stage_key`): строка, первый и последний ход журнала и последний ход «в отгружено». Строк ~300,
    ходы — двумя агрегатами, не построчно."""
    moves = FinishedGoodMoveRow
    span = {row.finished_good_id: (row.first, row.last) for row in session.execute(select(
        moves.finished_good_id, func.min(moves.occurred_at).label("first"), func.max(moves.occurred_at).label("last"),
    ).group_by(moves.finished_good_id)).all()}
    shipped = {row.finished_good_id: row.last for row in session.execute(select(
        moves.finished_good_id, func.max(moves.occurred_at).label("last"),
    ).where(moves.to_state == "shipped").group_by(moves.finished_good_id)).all()}
    result = {}
    columns = (FinishedGoodRow.id, FinishedGoodRow.project, FinishedGoodRow.item_index, FinishedGoodRow.name, FinishedGoodRow.grn,
               FinishedGoodRow.ordered, FinishedGoodRow.accepted, FinishedGoodRow.shipped, FinishedGoodRow.sent,
               FinishedGoodRow.received_at)
    for good in session.execute(select(*columns)).all():   # колонками: строки живут после закрытия сессии
        first, last = span.get(good.id, (None, None))
        result[kit_stage_key(good.project, good.item_index)] = {
            "row": good, "first": first, "last": last, "shipped": shipped.get(good.id)}
    return result


def _goods_info(entry: dict[str, Any] | None) -> dict[str, Any] | None:
    """Строка склада ГП для группы: штуки КБ (не изделия) и дата последней отгрузки."""
    if entry is None:
        return None
    good = entry["row"]
    return {"grn": good.grn or "", "ordered": _number(good.ordered), "accepted": _number(good.accepted),
            "packed": _number(good.shipped), "sent": _number(good.sent), "state": _goods_state(good),
            "shipped_at": _day(entry["shipped"]).isoformat() if entry["shipped"] is not None else None}


def _derive_statuses(items: list[dict[str, Any]], goods: dict[str, dict[str, Any]]) -> dict[str, dict[str, int]]:
    """«Сдано на ГП» и «Отгружено» изделий КБ — из штук склада ГП (не хранятся; см. docstring модуля). Меняет `items`.
    Возвращает штуки склада, которым изделий КБ не хватило (приняли сверх тиража заданий, часть сделана до номеров), по
    ключу КБ: они не теряются, а идут в счётчики группы и вкладок как «без номеров»."""
    extra: dict[str, dict[str, int]] = {}
    by_kb: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in items:
        by_kb[kit_stage_key(item["project"], item["item"])].append(item)
    for key, group in by_kb.items():
        entry = goods.get(key)
        if entry is None:
            continue
        sent, accepted = int(entry["row"].sent or 0), int(entry["row"].accepted or 0)
        fit = sorted((item for item in group if item["status"] not in NOT_SHIPPABLE and not item["task_cancelled"]),
                     key=lambda item: (SHIP_ORDER.get(item["status"], 3), item["task_number"], item["position"]))
        shipped = min(sent, len(fit))
        handed = min(max(accepted - sent, 0), len(fit) - shipped)
        for index, item in enumerate(fit[:shipped + handed]):
            item["status"] = "Отгружено" if index < shipped else "Сдано на ГП"
            item["derived"] = True
            item["no_qc"] = index < shipped and not item["qc_ok"]
        rest = {"Отгружено": sent - shipped, "Сдано на ГП": max(accepted - sent, 0) - handed}
        if any(rest.values()):
            extra[key] = rest
    return extra


def _no_serial_group(entry: dict[str, Any]) -> dict[str, Any]:
    """КБ, принятая или отгруженная складом без заводских номеров: штуки склада вместо изделий."""
    good = entry["row"]
    sent, accepted = int(good.sent or 0), int(good.accepted or 0)
    received = datetime.combine(good.received_at, time.min, tzinfo=UTC) if good.received_at else None
    first = as_utc(received) if received else (as_utc(entry["first"]) if entry["first"] is not None else None)
    last = as_utc(entry["last"]) if entry["last"] is not None else first   # даты группы: приёмка … последний ход журнала
    counts = {name: 0 for name in (*STATUSES, CANCELLED_STATUS)}
    counts["Отгружено"], counts["Сдано на ГП"] = sent, max(accepted - sent, 0)
    return {
        "key": f"{good.project}␟{good.item_index}", "project": good.project, "item": good.item_index, "name": good.name or "",
        "tasks": [], "quantity": int(good.ordered or 0), "items": 0, "counts": counts, "numbered": 0, "measured": 0,
        "passed": 0, "no_qc": 0, "passports": 0, "controls": [], "date_from": _day(first).isoformat() if first else "",
        "date_to": _day(last).isoformat() if last else "", "last": last.isoformat() if last else "",
        "cancelled": False, "no_serials": True, "unnumbered": 0, "goods": _goods_info(entry),
    }


def _no_serial_groups(items: list[dict[str, Any]], goods: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Группы КБ склада ГП с принятым или отгруженным, у которых изделий в реестре нет."""
    have = {kit_stage_key(item["project"], item["item"]) for item in items}
    return [_no_serial_group(entry) for key, entry in goods.items()
            if key not in have and ((entry["row"].accepted or 0) > 0 or (entry["row"].sent or 0) > 0)]


def _keep_group(group: dict[str, Any], *, q: str, project: str, date_from: date | None, date_to: date | None) -> bool:
    """Отбор группы без изделий: проект, слова по проекту, КБ и наименованию, период пересекается с датами группы."""
    if _fold(project.strip()) and _fold(group["project"]) != _fold(project.strip()):
        return False
    if (date_from or date_to) and not group["date_to"]:
        return False
    if date_from and group["date_to"] < date_from.isoformat():
        return False
    if date_to and group["date_from"] > date_to.isoformat():
        return False
    text = _fold(f"{group['project']} {group['item']} {group['name']}")
    return all(word in text for word in _fold(q).split())


def _public(item: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in item.items()
            if key not in ("activity", "task_created_at", "task_quantity", "task_revision", "qc_ok")}


def _matches(item: dict[str, Any], words: list[str]) -> bool:
    text = _fold(" ".join(str(value or "") for value in (
        item["factory_number"], item["project"], item["item"], item["name"], item["task_number"])))
    return all(word in text for word in words)


def _controls(items: list[dict[str, Any]]) -> list[str]:
    """Чем изделия КБ проверяли (виды проверок попыток ОТК и замер КСВН) — по порядку чек-листа."""
    seen = {kind for item in items for kind in item["checks"]} | ({"vswr"} if any(item["vswr"] for item in items) else set())
    return [kind for kind in CHECK_ORDER if kind in seen]


def _group(project: str, kb: str, items: list[dict[str, Any]], goods: dict[str, Any] | None = None,
           extra: dict[str, int] | None = None, status: str = "") -> dict[str, Any]:
    """Группа КБ; `extra` — штуки склада без изделий (см. `_derive_statuses`), в счётчики — по выбранному статусу."""
    tasks: dict[str, dict[str, Any]] = {}
    for item in items:
        tasks.setdefault(item["task_id"], {"id": item["task_id"], "number": item["task_number"],
                                           "quantity": item["task_quantity"], "cancelled": item["task_cancelled"]})
    counts = {name: 0 for name in (*STATUSES, CANCELLED_STATUS)}
    for item in items:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    unnumbered = 0
    for name, pieces in (extra or {}).items():
        if not status or name == status:
            counts[name] += pieces
            unnumbered += pieces
    shipped = as_utc(goods["shipped"]) if goods is not None and goods["shipped"] is not None else None
    moments = [item["activity"] for item in items] + ([shipped] if shipped else [])
    if not items and goods is not None:   # под вкладкой статуса — только штуки склада без изделий: даты из журнала склада
        moments += [as_utc(goods[key]) for key in ("first", "last") if goods[key] is not None]
    dates = sorted([item["date"] for item in items] or [_day(moment).isoformat() for moment in moments]) or [""]
    return {
        "key": f"{project}␟{kb}", "project": project, "item": kb,
        "name": next((item["name"] for item in items if item["name"]), (goods["row"].name or "") if goods is not None else ""),
        "tasks": sorted(tasks.values(), key=lambda task: task["number"]),
        "quantity": sum(task["quantity"] for task in tasks.values() if not task["cancelled"]),
        "items": len(items), "counts": counts,
        "numbered": sum(bool(item["factory_number"]) for item in items),
        "measured": sum(bool(item["vswr"] or item["checks"]) for item in items),
        "passed": sum(item["qc_ok"] for item in items),
        "no_qc": sum(item["no_qc"] for item in items),   # отгружено без решения ОТК
        "passports": sum(item["passport"] is not None for item in items),
        "controls": _controls(items),
        "date_from": dates[0], "date_to": dates[-1],
        "last": max(moments).isoformat() if moments else "",
        "cancelled": bool(tasks) and all(task["cancelled"] for task in tasks.values()),
        "no_serials": False, "unnumbered": unnumbered, "goods": _goods_info(goods),
    }


def _filter(items: list[dict[str, Any]], *, q: str, project: str, date_from: date | None,
            date_to: date | None) -> list[dict[str, Any]]:
    """Отбор изделий без статуса: поиск по словам, проект, период по дате изделия."""
    words = [word for word in _fold(q).split() if word]
    wanted_project = _fold(project.strip())

    def kept(item: dict[str, Any]) -> bool:
        if wanted_project and _fold(item["project"]) != wanted_project:
            return False
        if date_from and item["date"] < date_from.isoformat():
            return False
        if date_to and item["date"] > date_to.isoformat():
            return False
        return not words or _matches(item, words)

    return [item for item in items if kept(item)]


@router.get("")
def production_registry(
    _principal: Annotated[Principal, Depends(registry_principal)],
    uow_factory: Factory,
    q: Annotated[str, Query(max_length=200)] = "",
    project: Annotated[str, Query(max_length=255)] = "",
    status: StatusFilter = "",
    date_from: date | None = None,
    date_to: date | None = None,
    cancelled: bool = False,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 100,
) -> dict:
    """Группы «проект → КБ» с изделиями по отбору, свежие первыми; `counts` — изделия по статусам без фильтра статуса,
    `projects` — проекты реестра для фильтра."""
    with uow_factory() as uow:
        items = _items(uow.session, cancelled=cancelled)
        goods = _goods_by_kb(uow.session)
    extra = _derive_statuses(items, goods)
    empty_groups = _no_serial_groups(items, goods)
    projects = sorted({item["project"] for item in items} | {group["project"] for group in empty_groups}, key=_fold)
    before_status = _filter(items, q=q, project=project, date_from=date_from, date_to=date_to)
    bare = [group for group in empty_groups if _keep_group(group, q=q, project=project, date_from=date_from, date_to=date_to)]
    counts = {name: 0 for name in (*STATUSES, CANCELLED_STATUS)}
    for item in before_status:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    # Штуки склада без изделий КБ — к одной (первой) группе КБ под отбором, чтобы два написания проекта не удвоили их.
    owner: dict[str, tuple[str, str]] = {}
    for item in before_status:
        owner.setdefault(kit_stage_key(item["project"], item["item"]), (item["project"], item["item"]))
    for key in owner:
        for name, pieces in extra.get(key, {}).items():
            counts[name] += pieces
    for group in bare:   # штуки склада без изделий
        for name in ("Сдано на ГП", "Отгружено"):
            counts[name] += group["counts"][name]
    found = [item for item in before_status if not status or item["status"] == status]
    # Под вкладкой статуса у группы без номеров — только штуки этого статуса, как у групп с изделиями.
    bare = [{**group, "counts": {name: (value if name == status else 0) for name, value in group["counts"].items()}}
            if status else group for group in bare if not status or group["counts"].get(status)]
    by_group: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for item in found:
        by_group[(item["project"], item["item"])].append(item)
    extra_of = {raw: extra.get(key, {}) for key, raw in owner.items()}
    for raw, rest in extra_of.items():   # КБ, у которой под вкладкой статуса есть только штуки склада без изделий
        if status and rest.get(status) and raw not in by_group:
            by_group[raw] = []
    groups = [_group(project_name, kb, group, goods.get(kit_stage_key(project_name, kb)), extra_of.get((project_name, kb)), status)
              for (project_name, kb), group in by_group.items()]
    groups.extend(bare)
    groups.sort(key=lambda group: (group["project"], group["item"]))
    groups.sort(key=lambda group: group["last"], reverse=True)   # свежие первыми
    pieces = sum(group["counts"][name] for group in bare for name in (("Сдано на ГП", "Отгружено") if not status else (status,)))
    pieces += sum(group["unnumbered"] for group in groups if not group["no_serials"])
    return {"groups": groups[offset:offset + limit], "total": len(groups), "items": len(found) + pieces, "offset": offset,
            "limit": limit, "counts": counts, "projects": projects}


def _plan(task_id: str, factory, techcards, refs, now: datetime) -> dict[str, Any] | None:
    """Чек-лист ОТК КБ из ЭТК задания — тот, по которому карточка изделия ОТК открывает попытку."""
    from app.workflows.qc_items_api import _checklist
    from app.workflows.qc_plan_api import build_plan

    task = _task(factory, UUID(task_id))
    with factory() as uow:
        serials = list(uow.serials.list_for_task(task.id))
    if not serials:
        return None
    plan, context = build_plan(task, now, factory, techcards, refs)
    checks = _checklist(plan, context, serials[0])
    vswr = plan.get("vswr") or None
    loss = context.get("loss_norm") or {}
    return {
        "task_number": task.number,
        "etk": plan["etk"],
        "checks": [{"kind": check.kind, "title": check.title, "criterion": check.criterion, "source": check.source,
                    "tools": check.tools, "required": check.required} for check in checks],
        "vswr": None if vswr is None else {
            "mode": vswr["mode"], "every": vswr.get("every"), "norm": vswr.get("norm_vswr_max"),
            "band_mhz": vswr.get("band_mhz"), "norm_status": vswr.get("norm_status"), "norm_reason": vswr.get("norm_reason"),
            "basis": context.get("basis"), "source": context.get("source"),
            "loss_norm_db": loss.get("loss_max_db"), "loss_reason": loss.get("reason") or "",
        },
        "instruments": [{"name": entry.get("name") or "", "number": entry.get("inventory_number") or "",
                         "purpose": entry.get("purpose") or ""} for entry in plan.get("instruments") or ()],
        "missing_instruments": list(plan.get("missing_instruments") or ()),
    }


def _plans(items: list[dict[str, Any]], factory, techcards, refs, now: datetime) -> tuple[dict[str, Any] | None, list[str], str]:
    """(план ОТК последнего неотменённого задания КБ, виды проверок по всем ревизиям ЭТК заданий КБ, ошибка плана).
    Задания на разных ревизиях ЭТК: колонки — объединение видов проверок, план считается раз на ревизию. Сломанная ЭТК
    или справочник не роняют карточку: план пустой, причина — в `plan_error`, колонки — по записанным проверкам."""
    live = [entry for entry in items if not entry["task_cancelled"]] or items
    by_revision: dict[Any, dict[str, Any]] = {}
    for entry in sorted(live, key=lambda entry: entry["task_created_at"], reverse=True):
        by_revision.setdefault(entry["task_revision"], entry)
    latest = max(live, key=lambda entry: entry["task_created_at"])
    primary: dict[str, Any] | None = None
    kinds: set[str] = set()
    errors: list[str] = []
    for revision, entry in by_revision.items():
        try:
            plan = _plan(entry["task_id"], factory, techcards, refs, now)
        except Exception as error:  # noqa: BLE001 — карточка КБ только читает: план не собрался — показать без него
            logger.exception("registry: ОТК-план задания %s (ЭТК ред. %s) не собран", entry["task_number"], revision)
            errors.append(f"план ОТК задания {entry['task_number']} не собран: {error}")
            continue
        if plan is None:
            continue
        if entry["task_id"] == latest["task_id"]:
            primary = plan
        kinds.update(check["kind"] for check in plan["checks"]
                     if not (check["kind"] == "vswr" and plan["vswr"] is not None and plan["vswr"]["mode"] == "none"))
    return primary, [kind for kind in CHECK_ORDER if kind in kinds], "; ".join(errors)


@router.get("/kb")
def production_registry_kb(
    _principal: Annotated[Principal, Depends(registry_principal)],
    uow_factory: Factory,
    techcards: Annotated[Callable[[], Any] | None, Depends(techcards_uow_factory)],
    refs: Annotated[Callable[[], Any] | None, Depends(references_uow_factory)],
    now: Annotated[datetime, Depends(moscow_now)],
    project: Annotated[str, Query(min_length=1, max_length=255)],
    item: Annotated[str, Query(min_length=1, max_length=255)],
    cancelled: bool = False,
    q: Annotated[str, Query(max_length=200)] = "",
    status: StatusFilter = "",
    date_from: date | None = None,
    date_to: date | None = None,
) -> dict:
    """Карточка КБ: что и как мерится (план ОТК из ЭТК её заданий) и изделия КБ по тому же отбору, что у списка
    (поиск, статус, период), с результатами этих проверок."""
    with uow_factory() as uow:
        items = _items(uow.session, cancelled=cancelled, project=project, item=item)
        goods = _goods_by_kb(uow.session)
    extra = _derive_statuses(items, goods)
    if not items:
        entry = goods.get(kit_stage_key(project, item))
        if entry is not None and ((entry["row"].accepted or 0) > 0 or (entry["row"].sent or 0) > 0):
            return {**_no_serial_group(entry), "shown": 0, "plan": None, "plan_error": "", "columns": [], "rows": []}
        raise HTTPException(status_code=404, detail=f"У КБ {item} проекта {project} нет изделий")
    plan, planned, plan_error = _plans(items, uow_factory, techcards, refs, now)
    shown = [entry for entry in _filter(items, q=q, project="", date_from=date_from, date_to=date_to)
             if not status or entry["status"] == status]
    # Колонки — проверки плана КБ (все её ревизии ЭТК); без плана — те, что записаны в попытках ОТК и замерах.
    columns = planned or _controls(items)
    if "vswr" not in columns and any(entry["vswr"] for entry in items):
        columns = [kind for kind in CHECK_ORDER if kind in {*columns, "vswr"}]
    shown.sort(key=lambda entry: (entry["task_number"], entry["position"]))
    # Шапка — вся КБ; строки — изделия по отбору списка (`shown` из `items`).
    return {**_group(project, item, items, goods.get(kit_stage_key(project, item)), extra.get(kit_stage_key(project, item))), "shown": len(shown), "plan": plan, "plan_error": plan_error,
            "columns": columns, "rows": [_public(entry) for entry in shown]}
