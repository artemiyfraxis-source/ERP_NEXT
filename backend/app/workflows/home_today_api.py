"""HTTP: главная «Сегодня» (RD5a, UX-проход 09.12.2026) — «Мои дела» сотрудника одним запросом, только чтение.

Строка — одно дело, которое ждёт этого человека: сколько, ближайшая дата, подсказка (первые номера) и куда вести
(раздел + параметры адреса). Строка считается, только когда у человека есть ПРАВКА раздела, где это дело делают
(`section_allowed(..., "edit")`): счётчик не открывает того, что человеку не открыто, и не зовёт читателя делать
чужую работу. Пустые строки приходят с нулём — экран пишет их одной строкой «Пусто: …».

Операции монтажника на сегодня сюда не входят: экран берёт их у `GET /api/production/my` (то же, что «Мои задания»).
Межмодульное чтение (приёмка, комплектация, отгрузка, производство, ОТК, техкарты, журнал, вход) — здесь, в workflows.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import date, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.fulfillment.domain import FulfillmentStatus
from app.modules.fulfillment.infrastructure import FulfillmentRequestRow
from app.modules.production.api import production_read_uow_factory
from app.modules.production.infrastructure import (
    ProductionHolidayRow, ProductionInstrumentRow, ProductionPlanProjectRow,
)
from app.modules.production.plan import work_days_left
from app.modules.production.qc_items import final_boxes
from app.modules.production.domain import ProductionStatus
from app.modules.production.traceability import InstrumentKind, InstrumentStatus
from app.modules.receiving.domain import ReceivingStatus
from app.modules.receiving.infrastructure import ReceivingLineRow
from app.modules.shipping.domain import ShipmentStatus, gap_labels, shipping_gap_codes
from app.modules.shipping.infrastructure import ShipmentRow, SqlAlchemyShipmentRepository
from app.modules.techcards.infrastructure import ProjectTechcardRow
from app.modules.techcards.project_cards import TechcardStatus
from app.shared.clock import MOSCOW, moscow_now
from app.shared.http_auth import Principal, authenticated_principal, section_allowed
from app.shared.project_number import normalize_project_number

router = APIRouter(prefix="/api/today", tags=["today"])

# «Сроки горят» (ux-manager, «Главная»): дедлайн прошёл или до него меньше 5 рабочих дней.
HOT_WORK_DAYS = 5
# Поверка СИ «истекает»: срок поверки в ближайшие 30 дней или уже прошёл.
VERIFICATION_SOON_DAYS = 30
HINTS = 3

PIECES = ("позиция", "позиции", "позиций")
REQUESTS = ("заявка", "заявки", "заявок")
SHIPMENTS = ("отправка", "отправки", "отправок")
BOXES = ("коробка", "коробки", "коробок")
INSTRUMENTS = ("прибор", "прибора", "приборов")
PROJECTS = ("проект", "проекта", "проектов")
CARDS = ("ЭТК", "ЭТК", "ЭТК")
FAILURES = ("сбой", "сбоя", "сбоев")
LOCKS = ("блокировка", "блокировки", "блокировок")

G_ADMIN, G_QC, G_RECEIVING, G_KITTING, G_SHIPPING = (
    "Администрирование", "ОТК", "Приёмка", "Комплектация и выдача", "Отгрузка")
G_PROJECTS, G_TECHCARDS = "Проекты", "Техкарты"


def _row(key: str, group: str, label: str, forms: tuple[str, str, str], section: str, action: str, *,
         count: int = 0, date_value: date | None = None, date_label: str = "", hint: str = "",
         params: dict[str, str] | None = None, today: date | None = None, extra: str = "") -> dict[str, Any]:
    return {
        "key": key, "group": group, "label": label, "count": count, "forms": list(forms),
        "date": date_value.isoformat() if date_value else None, "date_label": date_label,
        "overdue": bool(date_value and today and date_value < today),
        "hint": hint, "extra": extra, "section": section, "params": params or {}, "action": action,
    }


def _first(values: Iterable[str], limit: int = HINTS) -> str:
    seen: list[str] = []
    for value in values:
        text = str(value or "").strip()
        if text and text not in seen:
            seen.append(text)
    shown = ", ".join(seen[:limit])
    return f"{shown} и ещё {len(seen) - limit}" if len(seen) > limit else shown


def _earliest(values: Iterable[date | None]) -> date | None:
    return min((value for value in values if value is not None), default=None)


def _day(value: Any) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return (value.astimezone(MOSCOW) if value.tzinfo else value).date()
    return value


def _may(principal: Principal, *sections: str) -> bool:
    return section_allowed(principal, sections, "edit")


def _see(principal: Principal, *sections: str) -> bool:
    return section_allowed(principal, sections, "view")


# --- Склад: приёмка, комплектация и выдача, отгрузка ------------------------------------------------------------------


def _receiving(session: Session, today: date) -> list[dict]:
    line = ReceivingLineRow
    rows = session.execute(select(line.status, line.supplier, line.expected_arrival, line.warehouse_event_emitted).where(
        line.status.in_((ReceivingStatus.IN_TRANSIT.value, ReceivingStatus.WAITING.value,
                         ReceivingStatus.QUARANTINE.value, ReceivingStatus.ACCEPTED.value)),
    ).order_by(line.expected_arrival, line.created_at)).all()
    waiting = [row for row in rows if row.status in (ReceivingStatus.IN_TRANSIT.value, ReceivingStatus.WAITING.value)]
    quarantine = [row for row in rows if row.status == ReceivingStatus.QUARANTINE.value]
    to_stock = [row for row in rows if row.status == ReceivingStatus.ACCEPTED.value and not row.warehouse_event_emitted]
    return [
        _row("receiving_wait", G_RECEIVING, "Принять поставку", PIECES, "receiving", "Принять", count=len(waiting),
             date_value=_earliest(row.expected_arrival for row in waiting), date_label="ждём",
             hint=_first(row.supplier for row in waiting), today=today),
        _row("receiving_quarantine", G_RECEIVING, "Решить по карантину", PIECES, "receiving", "Открыть",
             count=len(quarantine), hint=_first(row.supplier for row in quarantine)),
        _row("receiving_to_stock", G_RECEIVING, "Разложить принятое", PIECES, "receiving", "Разложить",
             count=len(to_stock), hint=_first(row.supplier for row in to_stock)),
    ]


_TO_PICK = (FulfillmentStatus.NEW.value, FulfillmentStatus.UNDERFILLED.value)
_TO_ISSUE = (FulfillmentStatus.COMPLETE.value, FulfillmentStatus.READY.value, FulfillmentStatus.PARTLY_ISSUED.value)


def _kit_label(row) -> str:
    kb = f"КБ{row.item_index}" if row.item_index and str(row.item_index).isdigit() else (row.item_index or "")
    # Ключ проекта есть не у старых заявок: тогда назначение («614К.1 / КБ2»), без него — номер заявки.
    return " · ".join(part for part in (row.project_key or "", kb) if part) or (row.purpose or "").strip() or row.number


def _kitting(principal: Principal, session: Session, today: date) -> list[dict]:
    request = FulfillmentRequestRow
    rows = session.execute(select(request.number, request.status, request.deadline, request.project_key,
                                  request.item_index, request.purpose).where(request.status.in_(_TO_PICK + _TO_ISSUE))
                           .order_by(request.deadline, request.created_at)).all()
    found: list[dict] = []
    if _may(principal, "fulfillment"):
        pick = [row for row in rows if row.status in _TO_PICK]
        found.append(_row("kit_pick", G_KITTING, "Набрать комплект", REQUESTS, "kitting", "Набрать", count=len(pick),
                          date_value=_earliest(row.deadline for row in pick), date_label="срок",
                          hint=_first(_kit_label(row) for row in pick), today=today))
    if _may(principal, "handout"):
        issue = [row for row in rows if row.status in _TO_ISSUE]
        found.append(_row("kit_issue", G_KITTING, "Выдать в цех", REQUESTS, "kitting", "Выдать", count=len(issue),
                          date_value=_earliest(row.deadline for row in issue), date_label="срок",
                          hint=_first(_kit_label(row) for row in issue), today=today))
    return found


_OPEN_SHIPMENTS = (ShipmentStatus.NEW.value, ShipmentStatus.ASSEMBLED.value, ShipmentStatus.PACKED.value)


def _project_of(shipment) -> str:
    return next((line.project for line in shipment.lines if line.project), "") or shipment.number


def _shipping(principal: Principal, session: Session, today: date) -> list[dict]:
    """Склад отгружает всё открытое, кроме упакованного, что ждёт данных менеджера; менеджер вносит эти данные
    (то же правило, что карточка доски «Приёмка с производства»: пробелы `shipping_gaps` без трека и DN)."""
    ids = list(session.scalars(select(ShipmentRow.id).where(ShipmentRow.status.in_(_OPEN_SHIPMENTS))))
    repository = SqlAlchemyShipmentRepository(session)
    shipments = [shipment for shipment in map(repository.get, ids) if shipment is not None]
    shipments.sort(key=lambda item: (item.deadline or date.max, item.number))

    def manager_gaps(shipment) -> tuple[str, ...]:
        if shipment.status is not ShipmentStatus.PACKED:
            return ()
        return gap_labels(shipping_gap_codes(shipment, with_track=False))

    found: list[dict] = []
    if _may(principal, "shipping_goods"):
        ready = [item for item in shipments if not manager_gaps(item)]
        due = sum(1 for item in ready if item.deadline is not None and item.deadline <= today)
        found.append(_row("ship_out", G_SHIPPING, "Собрать и отгрузить", SHIPMENTS, "intake", "Открыть",
                          count=len(ready), date_value=_earliest(item.deadline for item in ready), date_label="срок",
                          hint=_first(_project_of(item) for item in ready), today=today,
                          extra=f"на сегодня {due}" if due else ""))
    if _may(principal, "shipping"):
        waiting = [item for item in shipments if manager_gaps(item)]
        gaps = _first(gap for item in waiting for gap in manager_gaps(item))
        found.append(_row("ship_data", G_SHIPPING, "Внести данные отправки", SHIPMENTS, "intake", "Внести",
                          count=len(waiting), date_value=_earliest(item.deadline for item in waiting),
                          date_label="срок", hint=_first(_project_of(item) for item in waiting), today=today,
                          extra=f"нет: {gaps}" if gaps else ""))
    return found


# --- ОТК -------------------------------------------------------------------------------------------------------------


def _qc_boxes(uow, today: date) -> dict:
    """Сданные и не принятые ОТК коробки финальной операции (то, что доска ОТК ставит в «Ждут проверки»)."""
    boxes = list(uow.qc_reviews.queue_boxes())
    tasks = uow.production.get_many({box.task_id for box in boxes})
    waiting = []
    for task in tasks.values():
        if task.status is ProductionStatus.CANCELLED:
            continue
        waiting += final_boxes([box for box in boxes if box.task_id == task.id], task)
    pieces = sum(int(box.available) for box in waiting)
    handed = _earliest(_day(box.closed_at or box.created_at) for box in waiting)
    labels = (f"{tasks[box.task_id].project} · КБ{tasks[box.task_id].item}" for box in waiting)
    return _row("qc_boxes", G_QC, "Проверить коробки", BOXES, "quality", "Проверить", count=len(waiting),
                date_value=handed, date_label="сдана", hint=_first(labels), extra=f"{pieces} шт" if pieces else "")


def _instruments(session: Session, today: date) -> dict:
    item = ProductionInstrumentRow
    rows = session.execute(select(item.inventory_number, item.name, item.verification_due).where(
        item.kind == InstrumentKind.MEASURING.value, item.status != InstrumentStatus.INACTIVE.value,
        item.verification_due.is_not(None),
    ).order_by(item.verification_due)).all()
    limit = today + timedelta(days=VERIFICATION_SOON_DAYS)
    soon = [row for row in rows if (_day(row.verification_due) or date.max) <= limit]
    return _row("instruments_due", G_QC, "Отдать на поверку", INSTRUMENTS, "references", "Открыть",
                count=len(soon), date_value=_earliest(_day(row.verification_due) for row in soon),
                date_label="поверка до", hint=_first(f"{row.inventory_number} {row.name}" for row in soon),
                params={"tab": "ob_measuring"}, today=today)


# --- Проекты (менеджер) и техкарты (технолог) ------------------------------------------------------------------------


def _open_plan_projects(session: Session) -> list:
    plan = ProductionPlanProjectRow
    return list(session.execute(select(plan.project, plan.deadline, plan.status).where(plan.terminal.is_(False))
                                .order_by(plan.deadline, plan.project)).all())


def _projects(principal: Principal, session: Session, projects: list, today: date) -> list[dict]:
    holidays = set(session.scalars(select(ProductionHolidayRow.day)))
    hot = [row for row in projects if row.deadline is not None
           and (work_days_left(row.deadline, today, holidays) or 0) < HOT_WORK_DAYS]
    without = [row for row in projects if row.deadline is None]
    # «Сроки горят» ведут в «Производственный план» (там блокеры и этапы), без его права — в «Проекты».
    target = "prodplan" if _see(principal, "production") else "projects"
    return [
        _row("deadlines_hot", G_PROJECTS, "Сроки горят", PROJECTS, target, "Открыть", count=len(hot),
             date_value=_earliest(row.deadline for row in hot), date_label="дедлайн",
             hint=_first(row.project for row in hot), today=today),
        _row("no_deadline", G_PROJECTS, "Задать дедлайн", PROJECTS, "projects", "Открыть", count=len(without),
             hint=_first(row.project for row in without),
             params={"project": without[0].project} if len(without) == 1 else None),
    ]


def _techcards(session: Session, projects: list, today: date) -> list[dict]:
    card = ProjectTechcardRow
    drafts = session.execute(select(card.project, card.item_index, card.deadline).where(
        card.status == TechcardStatus.DRAFT.value).order_by(card.deadline, card.project)).all()
    with_cards = {normalize_project_number(value) for value in session.scalars(select(card.project).distinct())}
    without = [row for row in projects if normalize_project_number(row.project) not in with_cards]
    return [
        _row("etk_draft", G_TECHCARDS, "Выпустить ЭТК", CARDS, "techcards", "Открыть", count=len(drafts),
             date_value=_earliest(row.deadline for row in drafts), date_label="срок",
             hint=_first(f"{row.project} · {row.item_index}" for row in drafts), today=today),
        _row("no_techcard", G_TECHCARDS, "Собрать ЭТК проекта", PROJECTS, "projects", "Открыть", count=len(without),
             date_value=_earliest(row.deadline for row in without), date_label="дедлайн",
             hint=_first(row.project for row in without), today=today,
             params={"project": without[0].project} if len(without) == 1 else None),
    ]


# --- Администрирование -----------------------------------------------------------------------------------------------


def _background(request: Request, now: datetime) -> dict | None:
    factory = getattr(request.app.state, "operations_uow_factory", None)
    if not callable(factory):
        return None
    from app.modules.operations.application import background_health

    health, counts = background_health(now, factory())
    # Остановленные сообщения очереди плюс красные группы заданий; без них, но с жалобой проверки — сами жалобы.
    failures = int(counts.get("dead", 0) or 0) + sum(1 for group in health.groups if group.status == "red")
    if not failures and not health.ok:
        failures = max(1, len(health.problems))
    return _row("jobs_failed", G_ADMIN, "Разобрать сбои фоновых заданий", FAILURES, "operations", "Открыть",
                count=failures, hint=_first(health.problems, 2))


def _login_locks(request: Request, now: datetime) -> dict | None:
    factory = getattr(request.app.state, "identity_uow_factory", None)
    if not callable(factory):
        return None
    from app.modules.identity.application import login_locks

    locks = login_locks(now, factory())
    accounts = len(locks.accounts)
    return _row("login_locks", G_ADMIN, "Снять блокировки входа", LOCKS, "staff", "Открыть",
                count=accounts + locks.devices,
                hint=", ".join(part for part in (f"сотрудников: {accounts}" if accounts else "",
                                                 f"адресов: {locks.devices}" if locks.devices else "") if part))


@router.get("")
def today_rows(
    request: Request,
    principal: Annotated[Principal, Depends(authenticated_principal)],
    now: Annotated[datetime, Depends(moscow_now)],
) -> dict:
    """«Мои дела»: строки по правам человека (правка раздела, где дело делают), в порядке групп экрана."""
    today = now.date()
    rows: list[dict] = []
    if principal.service:
        return {"today": today.isoformat(), "rows": rows}
    if principal.full_access:
        rows += [row for row in (_background(request, now), _login_locks(request, now)) if row]
    elif _see(principal, "operations"):
        rows += [row for row in (_background(request, now),) if row]
    wants_store = _may(principal, "receiving", "fulfillment", "handout", "shipping_goods", "shipping")
    wants_plan = _may(principal, "projects", "techcards")
    wants_qc = _may(principal, "quality")
    if wants_store or wants_plan or wants_qc:
        factory: Callable = production_read_uow_factory(request)
        with factory() as uow:
            session: Session = uow.session
            if wants_qc:
                rows.append(_qc_boxes(uow, today))
                rows.append(_instruments(session, today))
            if _may(principal, "receiving"):
                rows += _receiving(session, today)
            if _may(principal, "fulfillment", "handout"):
                rows += _kitting(principal, session, today)
            if _may(principal, "shipping_goods", "shipping"):
                rows += _shipping(principal, session, today)
            if wants_plan:
                projects = _open_plan_projects(session)
                if _may(principal, "projects"):
                    rows += _projects(principal, session, projects, today)
                if _may(principal, "techcards"):
                    rows += _techcards(session, projects, today)
    return {"today": today.isoformat(), "rows": rows}
