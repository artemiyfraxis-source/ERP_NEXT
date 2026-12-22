"""HTTP: главная «Сегодня» (RD5a, UX-проход 09.12.2026) — «Мои дела» сотрудника одним запросом, только чтение.

Строка — один вид дела, который ждёт этого человека: сколько, ближайшая дата, подсказка (первые номера) и куда вести
за всеми сразу (раздел + параметры адреса). `items` — первые предметы дела (проект, заказ, задание, заявка), раньше
нужные сверху, у каждого свой адрес: кнопка строки открывает сам предмет; `more` — сколько предметов ещё. «Срок»
предмета — до какого дня сделать или когда ждём поставку; когда сдали — в `detail`. Сам счёт — у раздела, где это дело делают
(`procurement_today.today_page`, `production_today_api.shop_today`, `project_deadlines_api.unassigned_pf`, доска ОТК). Строка считается, только когда у человека есть ПРАВКА раздела, где это дело делают
(`section_allowed(..., "edit")`): счётчик не открывает того, что человеку не открыто, и не зовёт читателя делать
чужую работу. Пустые строки приходят с нулём — экран пишет их одной строкой «Пусто: …».

Операции монтажника на сегодня сюда не входят: экран берёт их у `GET /api/production/my` (то же, что «Мои задания»).
Межмодульное чтение (приёмка, комплектация, отгрузка, производство, ОТК, техкарты, журнал, вход) — здесь, в workflows.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from contextlib import nullcontext
from datetime import date, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.modules.fulfillment.domain import FulfillmentKind, FulfillmentStatus
from app.modules.fulfillment.infrastructure import FulfillmentRequestRow
from app.modules.procurement.api import procurement_purposes
from app.modules.production.api import production_read_uow_factory, shipped_task_ids, techcards_uow_factory
from app.modules.production.cutting_infrastructure import CuttingGroupRow, CuttingMemberRow
from app.modules.production.infrastructure import ProductionInstrumentRow
from app.modules.production.plan import (
    PROJECT_TERMINALS, kit_key_from_purpose, kit_stage_key, summarize_journal, work_days_left,
)
from app.modules.production.qc_items import final_boxes, in_qc, latest_reviews
from app.modules.production.domain import ProductionStatus
from app.modules.production.today import home_site, made_by, on_site
from app.modules.production.traceability import DefectStatus, InstrumentKind, InstrumentStatus
from app.modules.receiving.domain import ReceivingStatus
from app.modules.receiving.infrastructure import ReceivingLineRow
from app.modules.shipping.domain import (
    DeliveryTerms, Shipment, ShipmentStatus, UpdType, gap_labels, shipping_gap_codes,
)
from app.modules.shipping.infrastructure import ShipmentLineRow, ShipmentRow
from app.modules.techcards.etk_derive import open_warnings
from app.modules.techcards.project_cards import TechcardStatus
from app.shared.clock import MOSCOW, moscow_now
from app.shared.http_auth import Principal, authenticated_principal, section_allowed
from app.shared.project_number import normalize_project_number
from app.workflows import project_kitset
from app.workflows.procurement_today import order_followups, today_page
from app.workflows.production_plan import plan_project_closed, project_deadline
from app.workflows.production_today_api import PICKED, _fulfillment, shop_today
from app.workflows.project_deadlines import burning, shop_calendar
from app.workflows.project_deadlines_api import unassigned_pf
from app.workflows.qc_items_api import item_state
from app.workflows.shop_now_api import _closed

router = APIRouter(prefix="/api/today", tags=["today"])

# Поверка СИ «истекает»: срок поверки в ближайшие 30 дней или уже прошёл.
VERIFICATION_SOON_DAYS = 30
HINTS = 3
ITEMS = 3  # предметов вида дела на главной, остальные — в разделе («все N»)

PIECES = ("позиция", "позиции", "позиций")
REQUESTS = ("заявка", "заявки", "заявок")
SHIPMENTS = ("отправка", "отправки", "отправок")
BOXES = ("коробка", "коробки", "коробок")
INSTRUMENTS = ("прибор", "прибора", "приборов")
PROJECTS = ("проект", "проекта", "проектов")
CARDS = ("ЭТК", "ЭТК", "ЭТК")
FAILURES = ("сбой", "сбоя", "сбоев")
LOCKS = ("блокировка", "блокировки", "блокировок")
DELIVERIES = ("поставка", "поставки", "поставок")
OPERATIONS = ("операция", "операции", "операций")
STOPS = ("причина", "причины", "причин")
IDLES = ("простой", "простоя", "простоев")
TASKS = ("задание", "задания", "заданий")
DECISIONS = ("решение", "решения", "решений")
SUPPLIERS = ("поставщик", "поставщика", "поставщиков")
INVOICES = ("счёт", "счёта", "счетов")
DOCUMENTS = ("документ", "документа", "документов")
DAYS = ("день", "дня", "дней")

G_ADMIN, G_QC, G_RECEIVING, G_KITTING, G_SHIPPING = (
    "Администрирование", "ОТК", "Приёмка", "Комплектация и выдача", "Отгрузка")
G_PROJECTS, G_TECHCARDS = "Проекты", "Техкарты"
G_PROCUREMENT, G_SHOP = "Снабжение", "Цех"


def _row(key: str, group: str, label: str, forms: tuple[str, str, str], section: str, action: str, *,
         count: int = 0, date_value: date | None = None, date_label: str = "", hint: str = "",
         params: dict[str, str] | None = None, today: date | None = None, extra: str = "",
         items: Iterable[dict[str, Any]] | None = None, all_section: str = "") -> dict[str, Any]:
    """`items` — все предметы дела; в ответ идут первые по сроку. `all_section` — раздел «все N», если это не тот раздел работы, по которому дело относят к человеку."""
    found = sorted(items or (), key=lambda item: item["date"] or "9999")
    return {
        "key": key, "group": group, "label": label, "count": count, "forms": list(forms),
        "date": date_value.isoformat() if date_value else None, "date_label": date_label,
        "overdue": bool(date_value and today and date_value < today),
        "hint": hint, "extra": extra, "section": section, "params": params or {}, "action": action,
        **({"items": found[:ITEMS], "more": max(len(found) - ITEMS, 0), "all_section": all_section or section}
           if items is not None else {}),
    }


def _item(title: str, section: str, params: dict[str, str], *, detail: str = "", date_value: date | None = None,
          today: date | None = None, action: str = "") -> dict[str, Any]:
    """Предмет дела: что именно, подробности, срок и адрес, который открывает сам предмет. `action` — своя подпись
    кнопки, когда она ведёт к другому предмету, чем у соседних строк («К запросу», «К заданию»)."""
    return {
        **({"action": action} if action else {}),
        "title": title, "detail": detail, "date": date_value.isoformat() if date_value else None,
        "overdue": bool(date_value and today and date_value < today), "section": section, "params": params,
    }


def _merged(items: list[dict[str, Any]], detail: Callable[[list[dict[str, Any]]], str]) -> list[dict[str, Any]]:
    """Строки, которые открывают одно и то же (операции одного задания), — один предмет: ближайший срок и `detail`
    по всем его строкам."""
    groups: dict[tuple, list[dict[str, Any]]] = {}
    for item in items:
        groups.setdefault((item["section"], *sorted(item["params"].items())), []).append(item)
    return [found[0] if len(found) == 1 else {
        **min(found, key=lambda item: item["date"] or "9999"), "detail": detail(found),
    } for found in groups.values()]


def _words(count: int, forms: tuple[str, str, str]) -> str:
    tail, teens = count % 10, count % 100
    form = forms[0] if tail == 1 and teens != 11 else forms[1] if 2 <= tail <= 4 and not 12 <= teens <= 14 else forms[2]
    return f"{count} {form}"


def _join(*parts: object) -> str:
    return " · ".join(text for text in (str(part or "").strip() for part in parts) if text)


def _first(values: Iterable[str], limit: int = HINTS) -> str:
    seen: list[str] = []
    for value in values:
        text = str(value or "").strip()
        if text and text not in seen:
            seen.append(text)
    shown = ", ".join(seen[:limit])
    return f"{shown} и ещё {len(seen) - limit}" if len(seen) > limit else shown


def _place(filter_key: str, projects: Iterable[Any], single: dict[str, str] | None = None) -> dict[str, str]:
    """Адрес дела на экране: одно дело — параметр, что открывает его само (`single`); несколько дел одного проекта —
    фильтр экрана по проекту; дела разных проектов — без параметров (раздел открывается целиком)."""
    items = list(projects)
    if len(items) == 1 and single:
        return single
    names = {str(value or "").strip() for value in items}
    return {filter_key: next(iter(names))} if len(names) == 1 and "" not in names else {}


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


# Чипы очереди «Приёмки» (`ReceivingPage.QUEUE_CHIPS`): `&chip=` открывает экран с этим отбором, `&line=` — саму позицию.
QUARANTINE_CHIP = ReceivingStatus.QUARANTINE.value
TO_STOCK_CHIP = "Принято, не разложено"


# --- Склад: приёмка, комплектация и выдача, отгрузка ------------------------------------------------------------------


def _receiving(session: Session, today: date) -> list[dict]:
    line = ReceivingLineRow
    open_statuses = (ReceivingStatus.IN_TRANSIT.value, ReceivingStatus.WAITING.value, ReceivingStatus.QUARANTINE.value)
    # Принятое и уже разложенное (вся история приёмки) не читается: только открытые строки и «Принято» без склада.
    rows = session.execute(select(
        line.id, line.status, line.supplier, line.warehouse, line.name, line.article, line.expected_arrival,
    ).where(or_(
        line.status.in_(open_statuses),
        and_(line.status == ReceivingStatus.ACCEPTED.value, line.warehouse_event_emitted.is_(False)),
    )).order_by(line.expected_arrival, line.created_at)).all()
    # Поставка — как в «Ожидаются» Приёмки (`expectedGroups`): поставщик и склад.
    deliveries: dict[tuple[str, str], list] = {}
    for row in rows:
        if row.status in (ReceivingStatus.IN_TRANSIT.value, ReceivingStatus.WAITING.value):
            deliveries.setdefault((row.supplier, row.warehouse), []).append(row)

    def due(lines: list) -> bool:
        """Поставку пора принимать: что-то уже лежит («Ожидание») или день прихода настал."""
        return any(row.status == ReceivingStatus.WAITING.value or (row.expected_arrival or date.max) <= today
                   for row in lines)

    def delivery(lines: list, arrived: bool) -> dict:
        first = _earliest(row.expected_arrival for row in lines)
        here = next((row for row in lines if row.status == ReceivingStatus.WAITING.value), None) if arrived else None
        when = "" if arrived or first else "день прихода не указан"
        subject = here or lines[0]
        return _item(subject.supplier or "Без поставщика", "receiving", {"chip": subject.status, "line": str(subject.id)},
                     detail=_join(_words(len(lines), PIECES), when), today=today,
                     date_value=None if here and first and first > today else first)

    def position(row, chip: str) -> dict:
        return _item(row.name or row.article, "receiving", {"chip": chip, "line": str(row.id)}, detail=row.supplier)

    arrived = [lines for lines in deliveries.values() if due(lines)]
    expected = [lines for lines in deliveries.values() if not due(lines)]
    quarantine = [row for row in rows if row.status == ReceivingStatus.QUARANTINE.value]
    to_stock = [row for row in rows if row.status == ReceivingStatus.ACCEPTED.value]
    return [
        _row("receiving_wait", G_RECEIVING, "Принять поставку", DELIVERIES, "receiving", "Принять", count=len(arrived),
             date_value=_earliest(row.expected_arrival for lines in arrived for row in lines), date_label="ждём",
             hint=_first(lines[0].supplier for lines in arrived), today=today,
             items=[delivery(lines, True) for lines in arrived]),
        _row("receiving_quarantine", G_RECEIVING, "Решить по карантину", PIECES, "receiving", "Решить",
             count=len(quarantine), hint=_first(row.supplier for row in quarantine), params={"chip": QUARANTINE_CHIP},
             items=[position(row, QUARANTINE_CHIP) for row in quarantine]),
        _row("receiving_to_stock", G_RECEIVING, "Разложить принятое", PIECES, "receiving", "Разложить",
             count=len(to_stock), hint=_first(row.supplier for row in to_stock), params={"chip": TO_STOCK_CHIP},
             items=[position(row, TO_STOCK_CHIP) for row in to_stock]),
        # Ещё едет — делать нечего: строка без кнопки, открывается нажатием.
        _row("receiving_expected", G_RECEIVING, "Ждём поставку", DELIVERIES, "receiving", "", count=len(expected),
             hint=_first(lines[0].supplier for lines in expected), params={"chip": ReceivingStatus.IN_TRANSIT.value},
             items=[delivery(lines, False) for lines in expected]),
    ]


_TO_PICK = (FulfillmentStatus.NEW.value, FulfillmentStatus.UNDERFILLED.value)
_TO_ISSUE = (FulfillmentStatus.COMPLETE.value, FulfillmentStatus.READY.value, FulfillmentStatus.PARTLY_ISSUED.value)


def _kb(item: object) -> str:
    """«КБ2» из «2» или «КБ2» (индексы КБ хранятся и так, и так)."""
    text = str(item or "").strip()
    return f"КБ{text}" if text.isdigit() else text


def _kit_label(row) -> str:
    kb = _kb(row.item_index)
    # Ключ проекта есть не у старых заявок: тогда назначение («614К.1 / КБ2»), без него — номер заявки.
    return " · ".join(part for part in (row.project_key or "", kb) if part) or (row.purpose or "").strip() or row.number


def _kitting(principal: Principal, session: Session, today: date) -> list[dict]:
    request = FulfillmentRequestRow
    rows = session.execute(select(request.id, request.number, request.status, request.deadline, request.project_key,
                                  request.item_index, request.purpose).where(request.status.in_(_TO_PICK + _TO_ISSUE))
                           .order_by(request.deadline, request.created_at)).all()

    def asked(row) -> dict:
        return _item(_kit_label(row).replace(" / ", " · "), "kitting", {"q": row.number, "request": str(row.id)}, detail=row.number,
                     date_value=row.deadline, today=today)

    found: list[dict] = []
    if _may(principal, "fulfillment"):
        pick = [row for row in rows if row.status in _TO_PICK]
        found.append(_row("kit_pick", G_KITTING, "Набрать комплект", REQUESTS, "kitting", "Набрать", count=len(pick),
                          date_value=_earliest(row.deadline for row in pick), date_label="срок",
                          hint=_first(_kit_label(row) for row in pick), today=today, items=map(asked, pick),
                          params=_place("q", (row.project_key for row in pick), {"q": pick[0].number} if pick else None)))
    if _may(principal, "handout"):
        issue = [row for row in rows if row.status in _TO_ISSUE]
        found.append(_row("kit_issue", G_KITTING, "Выдать в цех", REQUESTS, "kitting", "Выдать", count=len(issue),
                          date_value=_earliest(row.deadline for row in issue), date_label="срок",
                          hint=_first(_kit_label(row) for row in issue), today=today, items=map(asked, issue),
                          params=_place("q", (row.project_key for row in issue), {"q": issue[0].number} if issue else None)))
    return found


_OPEN_SHIPMENTS = (ShipmentStatus.NEW.value, ShipmentStatus.ASSEMBLED.value, ShipmentStatus.PACKED.value)


def _open_shipments(session: Session) -> tuple[list[Shipment], dict]:
    """Открытые отправки двумя запросами (шапки + проект первой позиции), без коробок и строк: пробелам отправки
    (`shipping_gap_codes`) нужны только поля шапки."""
    rows = list(session.scalars(select(ShipmentRow).where(ShipmentRow.status.in_(_OPEN_SHIPMENTS))))
    projects: dict = {}
    if rows:
        for shipment_id, project in session.execute(select(ShipmentLineRow.shipment_id, ShipmentLineRow.project).where(
            ShipmentLineRow.shipment_id.in_([row.id for row in rows]),
        ).order_by(ShipmentLineRow.shipment_id, ShipmentLineRow.position)):
            if project:
                projects.setdefault(shipment_id, project)
    # Только шапка: `lines=()` и коробок нет. Правила пробелов (`shipping_gap_codes`) читают одни поля шапки — если они
    # начнут читать строки или коробки, цифры главной станут неверными (тест test_gap_rules_read_only_the_header).
    shipments = [Shipment(
        id=row.id, number=row.number, version=row.version, created_at=row.created_at, status=ShipmentStatus(row.status),
        customer=row.customer, receiver=row.receiver, shipping_point=row.shipping_point, contact=row.contact,
        phone=row.phone, terms=DeliveryTerms(row.terms) if row.terms else None, carrier=row.carrier,
        deadline=row.deadline, upd_type=UpdType(row.upd_type) if row.upd_type else None, upd_number=row.upd_number,
        upd_date=row.upd_date, upd_url=row.upd_url, pl_number=row.pl_number, dn_number=row.dn_number,
        track_number=row.track_number, packed_at=row.packed_at, shipped_at=row.shipped_at, manager=row.manager,
        note=row.note, lines=(), no_upd_approved_by=row.no_upd_approved_by or "",
        no_upd_approved_at=row.no_upd_approved_at,
    ) for row in rows]
    shipments.sort(key=lambda item: (item.deadline or date.max, item.number))
    return shipments, projects


def _shipping(principal: Principal, session: Session, today: date) -> list[dict]:
    """Склад отгружает всё открытое, кроме упакованного, что ждёт данных менеджера; менеджер вносит эти данные
    (то же правило, что карточка доски «Приёмка с производства»: пробелы `shipping_gaps` без трека и DN)."""
    shipments, projects = _open_shipments(session)

    def _project_of(shipment: Shipment) -> str:
        return projects.get(shipment.id) or shipment.number

    def manager_gaps(shipment) -> tuple[str, ...]:
        if shipment.status is not ShipmentStatus.PACKED:
            return ()
        return gap_labels(shipping_gap_codes(shipment, with_track=False))

    def parcel(shipment: Shipment, detail: str, **view: str) -> dict:
        return _item(_project_of(shipment), "intake", {**view, "shipment": str(shipment.id)}, detail=detail,
                     date_value=shipment.deadline, today=today)

    found: list[dict] = []
    if _may(principal, "shipping_goods"):
        ready = [item for item in shipments if not manager_gaps(item)]
        due = sum(1 for item in ready if item.deadline is not None and item.deadline <= today)
        found.append(_row("ship_out", G_SHIPPING, "Собрать и отгрузить", SHIPMENTS, "intake", "Отгрузить",
                          count=len(ready), date_value=_earliest(item.deadline for item in ready), date_label="срок",
                          hint=_first(_project_of(item) for item in ready), today=today,
                          extra=f"на сегодня {due}" if due else "",
                          items=[parcel(item, _join(item.number, item.customer)) for item in ready],
                          params=_place("q", (_project_of(item) for item in ready),
                                        {"shipment": str(ready[0].id)} if ready else None)))
    if _may(principal, "shipping"):
        waiting = [item for item in shipments if manager_gaps(item)]
        gaps = _first(gap for item in waiting for gap in manager_gaps(item))
        found.append(_row("ship_data", G_SHIPPING, "Внести данные отправки", SHIPMENTS, "intake", "Внести",
                          count=len(waiting), date_value=_earliest(item.deadline for item in waiting),
                          date_label="срок", hint=_first(_project_of(item) for item in waiting), today=today,
                          extra=f"нет: {gaps}" if gaps else "",
                          items=[parcel(item, f"нет: {', '.join(manager_gaps(item))}", view="data") for item in waiting],
                          params={"view": "data", **_place("q", (_project_of(item) for item in waiting),
                                                           {"shipment": str(waiting[0].id)} if waiting else None)}))
    return found


# --- ОТК -------------------------------------------------------------------------------------------------------------


def _qc_boxes(uow) -> dict:
    """Сданные и не принятые ОТК коробки финальной операции (то, что доска ОТК ставит в «Ждут проверки»; уехавшие КБ она
    не показывает — здесь их тоже нет). Предмет — задание (КБ): его карточку открывает кнопка."""
    boxes = list(uow.qc_reviews.queue_boxes())
    tasks = {key: task for key, task in uow.production.get_many({box.task_id for box in boxes}).items()
             if task.status is not ProductionStatus.CANCELLED}
    shipped = shipped_task_ids(uow, list(tasks.values()))
    waiting = {task.id: found for task in tasks.values() if task.id not in shipped
               and (found := final_boxes([box for box in boxes if box.task_id == task.id], task))}
    handed = {task_id: _earliest(_day(box.closed_at or box.created_at) for box in found)
              for task_id, found in waiting.items()}
    order = sorted(waiting, key=lambda task_id: (handed[task_id] or date.max, tasks[task_id].number))
    pieces = sum(int(box.available) for found in waiting.values() for box in found)

    def checked(task_id) -> dict:
        found, day = waiting[task_id], handed[task_id]
        return _item(_join(tasks[task_id].project, _kb(tasks[task_id].item)), "quality", {"task": str(task_id)},
                     detail=_join(f"{sum(int(box.available) for box in found)} шт", _words(len(found), BOXES),
                                  f"сдано {day:%d.%m}" if day else ""))

    return _row("qc_boxes", G_QC, "Проверить коробки", BOXES, "quality", "Проверить",
                count=sum(len(found) for found in waiting.values()),
                hint=_first(_join(tasks[task_id].project, _kb(tasks[task_id].item)) for task_id in order),
                extra=f"{pieces} шт" if pieces else "", items=map(checked, order))


def _instruments(session: Session, today: date) -> dict:
    item = ProductionInstrumentRow
    rows = session.execute(select(item.inventory_number, item.name, item.verification_due).where(
        item.kind == InstrumentKind.MEASURING.value, item.status != InstrumentStatus.INACTIVE.value,
        item.verification_due.is_not(None),
    ).order_by(item.verification_due)).all()
    limit = today + timedelta(days=VERIFICATION_SOON_DAYS)
    soon = [row for row in rows if (_day(row.verification_due) or date.max) <= limit]
    return _row("instruments_due", G_QC, "Отдать на поверку", INSTRUMENTS, "references", "Отдать",
                count=len(soon), date_value=_earliest(_day(row.verification_due) for row in soon),
                date_label="поверка до", hint=_first(f"{row.inventory_number} {row.name}" for row in soon),
                params={"tab": "ob_measuring"}, today=today,
                items=[_item(row.name, "references", {"tab": "ob_measuring", "si": row.inventory_number},
                             detail=row.inventory_number, date_value=_day(row.verification_due), today=today) for row in soon])


# --- Проекты (менеджер) и техкарты (технолог) ------------------------------------------------------------------------


_CLOSED_STAGES = frozenset({"Отгружено", *PROJECT_TERMINALS})


class _Project:
    """Проект списка «Проекты» (карточка набора) с теми же фактами, что у списка и плана: срок — журнал → реестр →
    техкарты (`project_deadline`), закрыт — запись журнала сильнее реестра (`plan_project_closed`) или этап
    «Отгружено» / «Отменён» по лестнице (`kitset_stages`)."""

    __slots__ = ("project", "deadline", "days_left", "closed", "has_card", "kbs", "since")

    def __init__(self, project, deadline, days_left, closed, has_card, kbs, since):
        self.project, self.deadline, self.days_left, self.closed, self.has_card, self.kbs, self.since = (
            project, deadline, days_left, closed, has_card, kbs, since)


def _plan_projects(request: Request, today: date) -> tuple[list[_Project], list]:
    """(проекты, техкарты) — один набор фактов `project_kitset.kitset_facts`, как у списка «Проекты»."""
    state = request.app.state
    techcards = getattr(state, "techcards_uow_factory", None)
    if not callable(techcards):
        return [], []
    production = production_read_uow_factory(request)
    # Целый набор фактов списка «Проекты» (≈1,2 с на проде): поэтому эти строки идут отдельным запросом
    # `GET /api/today/projects` после остальной главной. Карточки проектов читаются вместе с фактами — один раз.
    facts = project_kitset.kitset_facts(techcards, production, getattr(state, "fulfillment_uow_factory", None),
                                        getattr(state, "shipping_uow_factory", None))
    kitsets = list(facts.kitsets)
    stages = project_kitset.kitset_stages(kitsets, facts)
    journal = summarize_journal(facts.events)
    snapshots = {normalize_project_number(item.project): item for item in facts.projects}
    cards: dict[str, list] = {}
    for card in facts.cards:
        cards.setdefault(normalize_project_number(card.project), []).append(card)
    holidays, weekdays = shop_calendar(production)
    projects = []
    for kitset in kitsets:
        canon = normalize_project_number(kitset.project)
        entry, snapshot = journal.get(canon), snapshots.get(canon)
        deadline = project_deadline(entry, snapshot, cards.get(canon, ()))
        stage = stages[kitset.project][0]
        projects.append(_Project(
            kitset.project, deadline, work_days_left(deadline, today, holidays, weekdays),
            plan_project_closed(snapshot, entry) or stage.status in _CLOSED_STAGES, canon in cards,
            len(kitset.live_assemblies), _day(kitset.created_at),
        ))
    projects.sort(key=lambda item: (item.deadline or date.max, item.project))
    return projects, list(facts.cards)


def _left(days: int | None) -> str:
    """Сколько рабочих дней до срока; прошедший срок говорит сама дата."""
    if days is None or days < 0:
        return ""
    return "срок сегодня" if days == 0 else f"осталось {_words(days, ('рабочий день', 'рабочих дня', 'рабочих дней'))}"


def _projects(principal: Principal, projects: list[_Project], today: date) -> list[dict]:
    open_projects = [item for item in projects if not item.closed]
    hot = [item for item in open_projects if burning(item.days_left)]
    without = [item for item in open_projects if item.deadline is None]
    # «Сроки горят» ведут в «Производственный план» (там блокеры и этапы), без его права — в «Проекты».
    target = "prodplan" if _see(principal, "production") else "projects"

    def opened(item: _Project, detail: str = "") -> dict:
        # Сам проект открывает его карточка: у плана адреса одного проекта нет.
        return _item(item.project, "projects", {"project": item.project}, detail=detail, date_value=item.deadline,
                     today=today)

    return [
        _row("deadlines_hot", G_PROJECTS, "Сроки горят", PROJECTS, target, "Проверить", count=len(hot),
             date_value=_earliest(item.deadline for item in hot), date_label="дедлайн",
             hint=_first(item.project for item in hot), today=today,
             items=[opened(item, _left(item.days_left)) for item in hot]),
        _row("no_deadline", G_PROJECTS, "Задать дедлайн", PROJECTS, "projects", "Задать", count=len(without),
             hint=_first(item.project for item in without), 
             items=[opened(item, f"без срока с {item.since:%d.%m}" if item.since else "") for item in without],
             params={"project": without[0].project} if len(without) == 1 else None),
    ]


def _draft_state(document: dict | None) -> str:
    """Чего черновику не хватает до выпуска: сборки или решений по предупреждениям (те, что `issue` не пропустит)."""
    if not document:
        return "ЭТК не собрана"
    left = len(open_warnings(document))
    return f"не решено предупреждений: {left}" if left else "собрана, можно выпускать"


def _techcards(projects: list[_Project], cards: list, today: date) -> list[dict]:
    closed = {normalize_project_number(item.project) for item in projects if item.closed}
    drafts = sorted((card for card in cards if card.status is TechcardStatus.DRAFT
                     and normalize_project_number(card.project) not in closed),
                    key=lambda card: (card.deadline or date.max, card.project, card.item_index))
    without = [item for item in projects if not item.closed and not item.has_card]
    return [
        _row("etk_draft", G_TECHCARDS, "Выпустить ЭТК", CARDS, "techcards", "Выпустить", count=len(drafts),
             date_value=_earliest(card.deadline for card in drafts), date_label="срок",
             hint=_first(f"{card.project} · {card.item_index}" for card in drafts), today=today,
             items=[_item(_join(card.project, card.item_index), "techcards", {"card": str(card.id)}, detail=_draft_state(card.document),
                          date_value=card.deadline, today=today) for card in drafts],
             params=_place("project", (card.project for card in drafts), {"card": str(drafts[0].id)} if drafts else None)),
        _row("no_techcard", G_TECHCARDS, "Собрать ЭТК проекта", PROJECTS, "projects", "Собрать", count=len(without),
             date_value=_earliest(item.deadline for item in without), date_label="дедлайн",
             hint=_first(item.project for item in without), today=today,
             items=[_item(item.project, "projects", {"project": item.project}, detail=f"{item.kbs} КБ без ЭТК" if item.kbs else "",
                          date_value=item.deadline, today=today) for item in without],
             params={"project": without[0].project} if len(without) == 1 else None),
    ]


# --- Снабжение -------------------------------------------------------------------------------------------------------

# Раздел «Сегодня» закупщика → (единица, кнопка). Без кнопки — ждать, а не делать.
_BUYER: dict[str, tuple[tuple[str, str, str], str]] = {
    "late": (DELIVERIES, "Разобрать"), "arrive": (DELIVERIES, ""), "risk": (PROJECTS, "Проверить"),
    "rfq": (PROJECTS, "Запросить КП"), "quotes": (SUPPLIERS, "Напомнить"), "choose": (PROJECTS, "Выбрать"),
    "invoice": (PIECES, "Запросить счёт"), "pay": (INVOICES, "Оплатить"), "kaiten": (INVOICES, "Проверить"),
    "upd": (DOCUMENTS, "Сверить"), "quarantine": (DELIVERIES, ""), "available": (PIECES, "Взять"),
}
# Дни в этих разделах — не ожидание: опоздание поставки (оно же срок) и на сколько строка не успевает (сказано датами).
_BUYER_NOT_WAITING = frozenset({"late", "risk"})


def _procurement(request: Request, session: Session, principal: Principal, today: date) -> list[dict]:
    """Дела закупщика — разделы «Снабжение → Сегодня» (`procurement_today.today_page`): тот же счёт, те же строки и
    те же ссылки, что на его рабочем экране."""
    found = []
    sections = today_page(session, principal.actor.id, today, procurement_purposes(request))["sections"]
    # «Приедет сегодня–завтра» называет день словами («через 3 дня»), сама дата — у «Дожать» тех же заказов.
    arriving = {entry["order_number"]: entry["date"] for entry in order_followups(session, principal.actor.id, today)["arriving"]} \
        if any(section["key"] == "arrive" for section in sections) else {}
    for section in sections:
        key = section["key"]
        forms, action = _BUYER.get(key, (TASKS, "Посмотреть"))
        items = []
        for entry in section["items"]:
            link = dict(entry["link"] or {"tab": "today"})
            target = link.pop("section", "procurement")
            if key == "kaiten":  # у счёта Kaiten своей ссылки нет: реестр открывается с поиском по его названию
                link["q"] = entry["title"][:100]
            days = entry["days"]
            waited = f"ждёт {_words(days, DAYS)}" if days and key not in _BUYER_NOT_WAITING else ""
            day = today - timedelta(days=days) if key == "late" and days else None
            if key == "arrive" and (promised := arriving.get(link.get("order"))):
                day = date.fromisoformat(promised)
            items.append(_item(entry["title"], target, link, detail=_join(entry["detail"], waited), today=today,
                               date_value=day))
        row = _row(f"buy_{key}", G_PROCUREMENT, section["title"], forms, "procurement", action, count=section["count"],
                   date_value=_earliest(date.fromisoformat(item["date"]) for item in items if item["date"]),
                   date_label="обещали", hint=_first(item["title"] for item in items), params={"tab": "today"},
                   today=today, items=items)
        # Раздел отдаёт не все строки (`ITEMS_SENT`), а число — полное. УПД и свободные позиции — одной строкой на все.
        row["more"] = 0 if key in ("upd", "available") else max(section["count"] - len(row["items"]), 0)
        found.append(row)
    return found


# --- Цех (мастер) ----------------------------------------------------------------------------------------------------


def _shop(request: Request, uow, principal: Principal, now: datetime, today: date) -> list[dict]:
    """Дела мастера: «Цех сейчас» его участка (`shop_today`: просрочено, стоит, простои, отдано участку), ПФ без
    исполнителя (`unassigned_pf` — счёт «Сроков проектов») и брак без решения (колонка «Брак — решение» доски ОТК)."""
    body = shop_today(principal, now, today, lambda: nullcontext(uow), techcards_uow_factory(request),
                      _fulfillment(request), lambda: _closed(request))

    def kb(entry: dict) -> str:
        return _join(entry["project"], _kb(entry["item"]))

    def card(entry: dict) -> dict[str, str]:
        return {"task": entry["task_id"]} if entry["task_id"] else {"project": entry["project"]}

    kits = _kit_requests(request, {entry["project"] for entry in body["stuck"] if entry["fix"] == "issues"}) \
        if _see(principal, "fulfillment", "handout") else {}

    def place(entry: dict) -> tuple[str, dict[str, str], str]:
        """Предмет, который держит работу (запрос на комплект, ЭТК, проект), — если человеку он открыт; иначе карточка
        задания (проект на доске)."""
        kit = kits.get(kit_stage_key(entry["project"], entry["item"])) if entry["fix"] == "issues" else None
        if kit is not None:
            return "kitting", {"q": kit.number, "request": str(kit.id)}, "К запросу"
        if entry["fix"] == "techcards" and _see(principal, "techcards"):
            return "techcards", {"project": entry["project"]}, "К ЭТК"
        if entry["fix"] == "prodplan" and _see(principal, "projects"):
            return "projects", {"project": entry["project"]}, "К проекту"
        if entry["kind"] == "downtime" and not entry["task_id"]:
            return "production", {"view": "now"}, "К простою"
        return "production", card(entry), "К заданию" if entry["task_id"] else "К проекту"

    late = [_item(kb(line), "production", card(line), today=today, date_value=_day(datetime.fromisoformat(line["planned_finish"])),
                  detail=_join(line["stage"], line["operator_name"],
                               f"осталось {line['remaining']:g} шт" if line["remaining"] else ""))
            for line in body["overdue"]["operations"]]
    late += [_item(kb(task), "production", card(task), detail="срок задания прошёл", today=today,
                   date_value=date.fromisoformat(task["deadline"])) for task in body["overdue"]["tasks"]]
    idle = [entry for entry in body["stuck"] if entry["kind"] == "downtime"]
    stuck = [entry for entry in body["stuck"] if entry["kind"] != "downtime"]
    handed = [task for task in body["handed"] if task["remaining"] > 0]

    def stopped(entries: list[dict]) -> list[dict]:
        result = []
        for entry in entries:
            section, params, action = place(entry)
            who = entry["operator_name"] if entry["kind"] == "downtime" else ""
            result.append(_item(kb(entry) or who, section, params, action=action, detail=_join(entry["reason"], who)))
        return result

    now_view = {"view": "now"}

    def row(key: str, label: str, forms: tuple[str, str, str], action: str, items: list[dict], count: int | None = None,
            params: dict[str, str] | None = None, all_section: str = "") -> dict:
        return _row(key, G_SHOP, label, forms, "production", action, count=len(items) if count is None else count,
                    date_value=_earliest(date.fromisoformat(item["date"]) for item in items if item["date"]),
                    date_label="срок", hint=_first(item["title"] for item in items), today=today, items=items,
                    params=now_view if params is None else params, all_section=all_section)

    found = [
        row("shop_late", "Просрочено", OPERATIONS, "Разобрать", count=len(late), items=_merged(
            late, lambda same: _join(_words(len(same), OPERATIONS), f"первая — {same[0]['detail'].split(' · ')[0]}"))),
        row("shop_idle", "Простой", IDLES, "К простою", stopped(idle)),
        row("shop_unassigned", "Назначить исполнителя", PROJECTS, "Назначить", _unassigned(uow, body["site"], today),
            params={"view": "plan"}),
        row("shop_defects", "Решить по браку", DECISIONS, "Решить", _defects(uow, principal),
            params={}, all_section="quality" if _see(principal, "quality") else "production"),
        row("shop_handed", "Сдать отданное участку", TASKS, "Сдать", [
            _item(kb(task), "production", card(task), today=today,
                  detail=f"осталось {task['remaining']:g} из {task['quantity']:g} шт",
                  date_value=date.fromisoformat(task["deadline"]) if task["deadline"] else None) for task in handed]),
        row("shop_stuck", "Задание стоит", STOPS, "К заданию", count=len(stuck), items=_merged(
            stopped(stuck), lambda same: _join(same[0]["detail"], f"ещё {_words(len(same) - 1, STOPS)}"))),
    ]
    return [item for item in found if item["count"]]


def _kit_requests(request: Request, projects: set[str]) -> dict[str, Any]:
    """Не набранный запрос КБ (последний) — тот, что «Цех сейчас» называет в причине «Комплект КБ не набран»."""
    factory = _fulfillment(request)
    if factory is None or not projects:
        return {}
    with factory() as uow:
        requests = list(uow.fulfillment.for_projects(projects))
    return {key: item for item in requests if (key := kit_key_from_purpose(item.purpose))
            and item.kind is FulfillmentKind.MAIN and item.status not in PICKED
            and item.status is not FulfillmentStatus.CANCELLED}


def _unassigned(uow, site: str, today: date) -> list[dict]:
    """Проекты участка, где есть ПФ с операцией без исполнителя: сколько ПФ и ближайший срок этих заданий."""
    running = [task for task in uow.production.with_status(ProductionStatus.RUNNING) if not task.handed_to]
    if not running:
        return []
    ids = [task.id for task in running]
    site_of = {item.id: home_site(item.site) for item in uow.operators.list()}
    made, _by_operator = made_by(uow.outputs.active_for_tasks(tuple(ids)))
    # Операции групп резки назначают группой — тот же отбор, что у «Сроков проектов» (`project_deadlines_api.deadlines`).
    grouped = set(uow.session.scalars(
        select(CuttingMemberRow.operation_id).join(CuttingGroupRow, CuttingGroupRow.id == CuttingMemberRow.group_id)
        .where(CuttingMemberRow.task_id.in_(ids), CuttingMemberRow.state == "active", CuttingGroupRow.state != "cancelled")))
    waiting: dict[str, list] = {}
    for task in running:
        if on_site(task, site, site_of) and unassigned_pf([task], made, grouped):
            waiting.setdefault(task.project, []).append(task)
    return [_item(project, "production", {"project": project}, detail=f"{len(tasks)} ПФ без исполнителя", today=today,
                  date_value=_earliest(task.deadline for task in tasks)) for project, tasks in waiting.items()]


def _defects(uow, principal: Principal) -> list[dict]:
    """Брак без решения мастера — группы колонки «Брак — решение» доски ОТК (`qc_items_api.qc_board`): брак цеха, брак
    приёмки коробки и изделия с последней проверкой «Брак» (по заданию). Старый — сверху."""
    defects = [item for item in uow.defects.list()
               if item.status is DefectStatus.PENDING and not item.replaced_by_output_id]
    rejections = [item for item in uow.qc.list_rejections() if uow.qc.decision_for(item.id) is None]
    boxes = {item.box_id: uow.boxes.get(item.box_id) for item in rejections}
    latest = latest_reviews(uow.qc_reviews.board(datetime.max.replace(tzinfo=MOSCOW)))
    by_task: dict[Any, list] = {}
    for serial in uow.qc_reviews.serials(list(latest)):
        review = latest[serial.id]
        if in_qc(serial, review) and item_state(serial, review) == "rejected":
            by_task.setdefault(serial.task_id, []).append(serial)
    tasks = uow.production.get_many(list({*by_task, *(item.task_id for item in defects),
                                          *(box.task_id for box in boxes.values() if box)}))
    shipped = shipped_task_ids(uow, [tasks[task_id] for task_id in by_task if task_id in tasks])
    quality = _see(principal, "quality")

    def decided(task_id, detail: str, serial_id=None) -> dict:
        task = tasks.get(task_id)
        section, params = ("quality" if quality else "production"), {"task": str(task_id)} if task_id else {}
        if quality and serial_id:
            params = {"item": str(serial_id)}
        return _item(_join(task.project, _kb(task.item)) if task else "Брак", section, params, detail=detail)

    found = [(item.created_at, decided(item.task_id, _join(f"{float(item.quantity):g} шт", item.character)))
             for item in defects]
    found += [(item.inspected_at, decided(box.task_id if (box := boxes[item.box_id]) else None,
                                          _join(f"{item.rejected} шт", item.defect_character))) for item in rejections]
    for task_id, serials in by_task.items():
        if task_id in shipped:
            continue
        since = min(latest[serial.id].decided_at or datetime.max.replace(tzinfo=MOSCOW) for serial in serials)
        found.append((since, decided(task_id, _join(f"{len(serials)} шт", latest[serials[0].id].defect_character),
                                     serials[0].id if len(serials) == 1 else None)))
    return [item for _moment, item in sorted(found, key=lambda pair: str(pair[0]))]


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
    return _row("jobs_failed", G_ADMIN, "Разобрать сбои фоновых заданий", FAILURES, "operations", "К сбоям",
                count=failures, hint=_first(health.problems, 2),
                items=[_item(_words(failures, FAILURES), "operations", {}, detail=_first(health.problems, 2))])


def _login_locks(request: Request, now: datetime) -> dict | None:
    factory = getattr(request.app.state, "identity_uow_factory", None)
    if not callable(factory):
        return None
    from app.modules.identity.application import login_locks

    locks = login_locks(now, factory())
    accounts = len(locks.accounts)
    count = accounts + locks.devices
    who = ", ".join(part for part in (f"сотрудников: {accounts}" if accounts else "",
                                      f"адресов: {locks.devices}" if locks.devices else "") if part)
    return _row("login_locks", G_ADMIN, "Снять блокировки входа", LOCKS, "staff", "Снять", count=count, hint=who,
                items=[_item(_words(count, LOCKS), "staff", {}, detail=who)])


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
    wants_later = _may(principal, "projects", "techcards", "production")
    wants_qc = _may(principal, "quality")
    wants_buying = _may(principal, "procurement")
    if wants_store or wants_qc or wants_buying:
        factory: Callable = production_read_uow_factory(request)
        with factory() as uow:
            session: Session = uow.session
            if wants_buying:
                rows += _procurement(request, session, principal, today)
            if wants_qc:
                # Доску ОТК читает просмотр «Производства» (`qc_view_principal`): без него открыть коробку негде.
                if _see(principal, "production"):
                    rows.append(_qc_boxes(uow))
                rows.append(_instruments(session, today))
            if _may(principal, "receiving"):
                rows += _receiving(session, today)
            if _may(principal, "fulfillment", "handout"):
                rows += _kitting(principal, session, today)
            if _may(principal, "shipping_goods", "shipping"):
                rows += _shipping(principal, session, today)
    # «Цех», «Проекты» и «Техкарты» считаются отдельно (`/projects`): экран показывает остальное сразу, эти группы —
    # «считаю…».
    return {"today": today.isoformat(), "rows": rows, "later": ["projects"] if wants_later else []}


@router.get("/projects")
def today_project_rows(
    request: Request,
    principal: Annotated[Principal, Depends(authenticated_principal)],
    now: Annotated[datetime, Depends(moscow_now)],
) -> dict:
    """Долгие строки: «Цех» — по правке «Производства», «Проекты» (сроки горят, задать дедлайн) и «Техкарты» (выпустить
    ЭТК, собрать ЭТК проекта) — по правке «Проектов» / «Техкарт»; без них — пусто и без чтения базы."""
    today = now.date()
    rows: list[dict] = []
    if principal.service:
        return {"today": today.isoformat(), "rows": rows}
    if _may(principal, "production"):
        with production_read_uow_factory(request)() as uow:
            rows += _shop(request, uow, principal, now, today)
    if not _may(principal, "projects", "techcards"):
        return {"today": today.isoformat(), "rows": rows}
    projects, cards = _plan_projects(request, today)
    if _may(principal, "projects"):
        rows += _projects(principal, projects, today)
    if _may(principal, "techcards"):
        rows += _techcards(projects, cards, today)
    return {"today": today.isoformat(), "rows": rows}
