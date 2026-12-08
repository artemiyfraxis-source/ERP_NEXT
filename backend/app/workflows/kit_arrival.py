"""Когда придёт недостающая позиция КБ (доска «Комплектация и выдача», колонка «Ждёт поставки»): у позиции заявки нет
связи с закупкой, поэтому ищем по проекту и артикулу среди открытых строк закупки. Показываем самую раннюю дату, которая
не в прошлом: сначала ожидаемую поставщика (`expected_arrival`), без неё — плановую (`planned_date`, «нужно к»). Когда
будущих дат нет вовсе, берём самую свежую просроченную и помечаем `overdue` (срок прошёл — это не ожидание). «Сегодня» —
по часам магазина (Europe/Moscow), не по браузеру. В расчёте только позиции, отмеченные «нет на складе». Открытая строка — всё,
кроме «Готово» (принята), «Отменено» и «Карантин» (товар уже на складе, ждёт входного контроля — не «в пути»).
Артикул — `design_article` строки закупки (так же сверяет `arrival_kits`). Только чтение; модули друг друга не
импортируют — их склеивает этот workflow."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from app.modules.fulfillment.domain import FulfillmentLine, FulfillmentRequest, FulfillmentStatus, project_of
from app.modules.procurement.application import UnitOfWork as ProcurementUnitOfWork
from app.modules.procurement.domain import ProcurementLine, ProcurementStatus, project_key

_CLOSED = frozenset({ProcurementStatus.DONE, ProcurementStatus.CANCELLED, ProcurementStatus.QUARANTINE})
_MOSCOW = ZoneInfo("Europe/Moscow")
_WAITING_REQUESTS = frozenset({FulfillmentStatus.NEW, FulfillmentStatus.UNDERFILLED})


@dataclass(frozen=True)
class KitArrival:
    day: date
    kind: str  # "expected" — дата поставщика; "planned" — плановая дата закупки
    source: str | None  # номер заказа / счёта закупки, по которому ждём
    overdue: bool = False  # дата уже в прошлом (по Москве) и будущих нет: «срок прошёл», а не ожидание


def _article(value: object) -> str:
    return " ".join(str(value or "").split()).casefold()


def _source(line: ProcurementLine) -> str | None:
    for value in (line.order_number, line.invoice_number):
        text = str(value or "").strip()
        if text:
            return text
    return None


def shop_today() -> date:
    """Сегодня по часам магазина (Москва)."""
    return datetime.now(_MOSCOW).date()


def best_arrival(candidates: Iterable[ProcurementLine], today: date | None = None) -> KitArrival | None:
    """Ближайшая дата не в прошлом среди открытых строк: ожидаемая поставщика, нет её — плановая; номер — той же строки.
    Будущих дат нет — самая свежая просроченная (ожидаемая раньше плановой) с пометкой `overdue`."""
    today = today or shop_today()
    dated = []  # (строка, дата, вид): у строки с ожидаемой датой плановая вытеснена ею
    for line in candidates:
        if line.status in _CLOSED:
            continue
        if line.expected_arrival is not None:
            dated.append((line, line.expected_arrival, "expected"))
        elif line.planned_date is not None:
            dated.append((line, line.planned_date, "planned"))
    for kind in ("expected", "planned"):
        future = [item for item in dated if item[2] == kind and item[1] >= today]
        if future:
            line, day, _kind = min(future, key=lambda item: (item[1], item[0].created_at))
            return KitArrival(day, kind, _source(line))
    for kind in ("expected", "planned"):
        past = [item for item in dated if item[2] == kind]
        if past:
            line, day, _kind = max(past, key=lambda item: (item[1], item[0].created_at))
            return KitArrival(day, kind, _source(line), overdue=True)
    return None


def arrivals_for_requests(
    requests: Iterable[FulfillmentRequest], procurement_factory: Callable[[], ProcurementUnitOfWork] | None,
    today: date | None = None,
) -> dict[UUID, KitArrival | None]:
    """Позиция заявки («Новая» / «Недоукомплектован», отмечена «нет на складе») → когда её ждать; остальные
    позиции в ответе не участвуют. Строки закупки читаются по одному разу на проект страницы; нет фабрики закупки — всё None."""
    wanted: dict[UUID, tuple[str, str]] = {}  # line id → (ключ проекта, артикул)
    for request in requests:
        if request.status not in _WAITING_REQUESTS:
            continue
        project = project_key(project_of(request.purpose))
        if not project:
            continue
        for line in request.lines:
            article = _article(line.article)
            if article and line.absent_at is not None:
                wanted[line.id] = (project, article)
    today = today or shop_today()
    result: dict[UUID, KitArrival | None] = {line_id: None for line_id in wanted}
    if not wanted or not callable(procurement_factory):
        return result
    by_key: dict[tuple[str, str], list[ProcurementLine]] = {}
    with procurement_factory() as uow:
        for project in sorted({project for project, _ in wanted.values()}):
            for line in uow.procurement.for_project(project):
                if line.status in _CLOSED:
                    continue
                key = (project_key(line.project_reference), _article(line.design_article))
                if key[0] == project and key[1]:
                    by_key.setdefault(key, []).append(line)
    for line_id, key in wanted.items():
        result[line_id] = best_arrival(by_key.get(key, ()), today)
    return result
