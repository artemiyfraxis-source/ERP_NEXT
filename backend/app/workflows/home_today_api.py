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
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.modules.fulfillment.domain import FulfillmentStatus
from app.modules.fulfillment.infrastructure import FulfillmentRequestRow
from app.modules.production.api import production_read_uow_factory
from app.modules.production.infrastructure import ProductionInstrumentRow
from app.modules.production.instrument_validity import due_day
from app.modules.production.plan import PROJECT_TERMINALS, summarize_journal, work_days_left
from app.modules.production.qc_items import final_boxes
from app.modules.production.domain import ProductionStatus
from app.modules.production.traceability import InstrumentKind, InstrumentStatus
from app.modules.receiving.domain import ReceivingStatus
from app.modules.receiving.infrastructure import ReceivingLineRow
from app.modules.shipping.domain import (
    DeliveryTerms, Shipment, ShipmentStatus, UpdType, gap_labels, shipping_gap_codes,
)
from app.modules.shipping.infrastructure import ShipmentLineRow, ShipmentRow
from app.modules.techcards.project_cards import TechcardStatus
from app.shared.clock import shop_day, shop_now
from app.shared.http_auth import Principal, authenticated_principal, section_allowed
from app.shared.project_number import normalize_project_number
from app.workflows import project_kitset
from app.workflows.production_plan import plan_project_closed, project_deadline
from app.workflows.project_deadlines import burning, shop_calendar

router = APIRouter(prefix="/api/today", tags=["today"])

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
        return shop_day(value)
    return value


def _may(principal: Principal, *sections: str) -> bool:
    return section_allowed(principal, sections, "edit")


def _see(principal: Principal, *sections: str) -> bool:
    return section_allowed(principal, sections, "view")


# --- Склад: приёмка, комплектация и выдача, отгрузка ------------------------------------------------------------------


def _receiving(session: Session, today: date) -> list[dict]:
    line = ReceivingLineRow
    open_statuses = (ReceivingStatus.IN_TRANSIT.value, ReceivingStatus.WAITING.value, ReceivingStatus.QUARANTINE.value)
    # Принятое и уже разложенное (вся история приёмки) не читается: только открытые строки и «Принято» без склада.
    rows = session.execute(select(line.status, line.supplier, line.expected_arrival).where(or_(
        line.status.in_(open_statuses),
        and_(line.status == ReceivingStatus.ACCEPTED.value, line.warehouse_event_emitted.is_(False)),
    )).order_by(line.expected_arrival, line.created_at)).all()
    waiting = [row for row in rows if row.status in (ReceivingStatus.IN_TRANSIT.value, ReceivingStatus.WAITING.value)]
    quarantine = [row for row in rows if row.status == ReceivingStatus.QUARANTINE.value]
    to_stock = [row for row in rows if row.status == ReceivingStatus.ACCEPTED.value]
    return [
        _row("receiving_wait", G_RECEIVING, "Принять поставку", PIECES, "receiving", "Принять", count=len(waiting),
             date_value=_earliest(row.expected_arrival for row in waiting), date_label="ждём",
             hint=_first(row.supplier for row in waiting), today=today),
        _row("receiving_quarantine", G_RECEIVING, "Решить по карантину", PIECES, "receiving", "Решить",
             count=len(quarantine), hint=_first(row.supplier for row in quarantine)),
        _row("receiving_to_stock", G_RECEIVING, "Разложить принятое", PIECES, "receiving", "Разложить",
             count=len(to_stock), hint=_first(row.supplier for row in to_stock)),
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
    rows = session.execute(select(request.number, request.status, request.deadline, request.project_key,
                                  request.item_index, request.purpose).where(request.status.in_(_TO_PICK + _TO_ISSUE))
                           .order_by(request.deadline, request.created_at)).all()
    found: list[dict] = []
    if _may(principal, "fulfillment"):
        pick = [row for row in rows if row.status in _TO_PICK]
        found.append(_row("kit_pick", G_KITTING, "Набрать комплект", REQUESTS, "kitting", "Набрать", count=len(pick),
                          date_value=_earliest(row.deadline for row in pick), date_label="срок",
                          hint=_first(_kit_label(row) for row in pick), today=today,
                          params=_place("q", (row.project_key for row in pick), {"q": pick[0].number} if pick else None)))
    if _may(principal, "handout"):
        issue = [row for row in rows if row.status in _TO_ISSUE]
        found.append(_row("kit_issue", G_KITTING, "Выдать в цех", REQUESTS, "kitting", "Выдать", count=len(issue),
                          date_value=_earliest(row.deadline for row in issue), date_label="срок",
                          hint=_first(_kit_label(row) for row in issue), today=today,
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

    found: list[dict] = []
    if _may(principal, "shipping_goods"):
        ready = [item for item in shipments if not manager_gaps(item)]
        due = sum(1 for item in ready if item.deadline is not None and item.deadline <= today)
        found.append(_row("ship_out", G_SHIPPING, "Собрать и отгрузить", SHIPMENTS, "intake", "Отгрузить",
                          count=len(ready), date_value=_earliest(item.deadline for item in ready), date_label="срок",
                          hint=_first(_project_of(item) for item in ready), today=today,
                          extra=f"на сегодня {due}" if due else "",
                          params=_place("q", (_project_of(item) for item in ready),
                                        {"shipment": str(ready[0].id)} if ready else None)))
    if _may(principal, "shipping"):
        waiting = [item for item in shipments if manager_gaps(item)]
        gaps = _first(gap for item in waiting for gap in manager_gaps(item))
        found.append(_row("ship_data", G_SHIPPING, "Внести данные отправки", SHIPMENTS, "intake", "Внести",
                          count=len(waiting), date_value=_earliest(item.deadline for item in waiting),
                          date_label="срок", hint=_first(_project_of(item) for item in waiting), today=today,
                          extra=f"нет: {gaps}" if gaps else "",
                          params={"view": "data", **_place("q", (_project_of(item) for item in waiting),
                                                           {"shipment": str(waiting[0].id)} if waiting else None)}))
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
    labels = (f"{tasks[box.task_id].project} · {_kb(tasks[box.task_id].item)}" for box in waiting)
    return _row("qc_boxes", G_QC, "Проверить коробки", BOXES, "quality", "Проверить", count=len(waiting),
                date_value=handed, date_label="сдана", hint=_first(labels), extra=f"{pieces} шт" if pieces else "")


def _instruments(session: Session, today: date) -> dict:
    item = ProductionInstrumentRow
    rows = session.execute(select(item.inventory_number, item.name, item.verification_due).where(
        item.kind == InstrumentKind.MEASURING.value, item.status != InstrumentStatus.INACTIVE.value,
        item.verification_due.is_not(None),
    ).order_by(item.verification_due)).all()
    limit = today + timedelta(days=VERIFICATION_SOON_DAYS)
    soon = [row for row in rows if due_day(row.verification_due) <= limit]
    return _row("instruments_due", G_QC, "Отдать на поверку", INSTRUMENTS, "references", "Отдать",
                count=len(soon), date_value=_earliest(due_day(row.verification_due) for row in soon),
                date_label="поверка до", hint=_first(f"{row.inventory_number} {row.name}" for row in soon),
                params={"tab": "ob_measuring"}, today=today)


# --- Проекты (менеджер) и техкарты (технолог) ------------------------------------------------------------------------


_CLOSED_STAGES = frozenset({"Отгружено", *PROJECT_TERMINALS})


class _Project:
    """Проект списка «Проекты» (карточка набора) с теми же фактами, что у списка и плана: срок — журнал → реестр →
    техкарты (`project_deadline`), закрыт — запись журнала сильнее реестра (`plan_project_closed`) или этап
    «Отгружено» / «Отменён» по лестнице (`kitset_stages`)."""

    __slots__ = ("project", "deadline", "days_left", "closed", "has_card")

    def __init__(self, project, deadline, days_left, closed, has_card):
        self.project, self.deadline, self.days_left, self.closed, self.has_card = (
            project, deadline, days_left, closed, has_card)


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
        ))
    projects.sort(key=lambda item: (item.deadline or date.max, item.project))
    return projects, list(facts.cards)


def _projects(principal: Principal, projects: list[_Project], today: date) -> list[dict]:
    open_projects = [item for item in projects if not item.closed]
    hot = [item for item in open_projects if burning(item.days_left)]
    without = [item for item in open_projects if item.deadline is None]
    # «Сроки горят» ведут в «Производственный план» (там блокеры и этапы), без его права — в «Проекты».
    target = "prodplan" if _see(principal, "production") else "projects"
    return [
        _row("deadlines_hot", G_PROJECTS, "Сроки горят", PROJECTS, target, "Проверить", count=len(hot),
             date_value=_earliest(item.deadline for item in hot), date_label="дедлайн",
             hint=_first(item.project for item in hot), today=today),
        _row("no_deadline", G_PROJECTS, "Задать дедлайн", PROJECTS, "projects", "Задать", count=len(without),
             hint=_first(item.project for item in without),
             params={"project": without[0].project} if len(without) == 1 else None),
    ]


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
             params=_place("project", (card.project for card in drafts), {"card": str(drafts[0].id)} if drafts else None)),
        _row("no_techcard", G_TECHCARDS, "Собрать ЭТК проекта", PROJECTS, "projects", "Собрать", count=len(without),
             date_value=_earliest(item.deadline for item in without), date_label="дедлайн",
             hint=_first(item.project for item in without), today=today,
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
    return _row("jobs_failed", G_ADMIN, "Разобрать сбои фоновых заданий", FAILURES, "operations", "Разобрать",
                count=failures, hint=_first(health.problems, 2))


def _login_locks(request: Request, now: datetime) -> dict | None:
    factory = getattr(request.app.state, "identity_uow_factory", None)
    if not callable(factory):
        return None
    from app.modules.identity.application import login_locks

    locks = login_locks(now, factory())
    accounts = len(locks.accounts)
    return _row("login_locks", G_ADMIN, "Снять блокировки входа", LOCKS, "staff", "Снять",
                count=accounts + locks.devices,
                hint=", ".join(part for part in (f"сотрудников: {accounts}" if accounts else "",
                                                 f"адресов: {locks.devices}" if locks.devices else "") if part))


@router.get("")
def today_rows(
    request: Request,
    principal: Annotated[Principal, Depends(authenticated_principal)],
    now: Annotated[datetime, Depends(shop_now)],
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
    if wants_store or wants_qc:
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
    # «Проекты» и «Техкарты» считаются отдельно (`/projects`): экран показывает остальное сразу, эти группы — «считаю…».
    return {"today": today.isoformat(), "rows": rows, "later": ["projects"] if wants_plan else []}


@router.get("/projects")
def today_project_rows(
    request: Request,
    principal: Annotated[Principal, Depends(authenticated_principal)],
    now: Annotated[datetime, Depends(shop_now)],
) -> dict:
    """Строки «Проекты» (сроки горят, задать дедлайн) и «Техкарты» (выпустить ЭТК, собрать ЭТК проекта) — по правке
    «Проектов» / «Техкарт»; без них — пусто и без чтения базы."""
    today = now.date()
    rows: list[dict] = []
    if principal.service or not _may(principal, "projects", "techcards"):
        return {"today": today.isoformat(), "rows": rows}
    projects, cards = _plan_projects(request, today)
    if _may(principal, "projects"):
        rows += _projects(principal, projects, today)
    if _may(principal, "techcards"):
        rows += _techcards(projects, cards, today)
    return {"today": today.isoformat(), "rows": rows}
