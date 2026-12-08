"""Когда придёт недостающая позиция КБ (доска «Комплектация и выдача», колонка «Ждёт поставки»): у позиции заявки нет
связи с закупкой, поэтому ищем по проекту и артикулу среди открытых строк закупки — самая ранняя ожидаемая дата
поставщика (`expected_arrival`), без неё — самая ранняя плановая (`planned_date`, «нужно к»). Открытая строка — всё,
кроме «Готово» (принята), «Отменено» и «Карантин» (товар уже на складе, ждёт входного контроля — не «в пути»).
Артикул — `design_article` строки закупки (так же сверяет `arrival_kits`). Только чтение; модули друг друга не
импортируют — их склеивает этот workflow."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import UUID

from app.modules.fulfillment.domain import FulfillmentLine, FulfillmentRequest, FulfillmentStatus, project_of
from app.modules.procurement.application import UnitOfWork as ProcurementUnitOfWork
from app.modules.procurement.domain import ProcurementLine, ProcurementStatus, project_key

_CLOSED = frozenset({ProcurementStatus.DONE, ProcurementStatus.CANCELLED, ProcurementStatus.QUARANTINE})
_WAITING_REQUESTS = frozenset({FulfillmentStatus.NEW, FulfillmentStatus.UNDERFILLED})


@dataclass(frozen=True)
class KitArrival:
    day: date
    kind: str  # "expected" — дата поставщика; "planned" — плановая дата закупки
    source: str | None  # номер заказа / счёта закупки, по которому ждём


def _article(value: object) -> str:
    return " ".join(str(value or "").split()).casefold()


def _source(line: ProcurementLine) -> str | None:
    for value in (line.order_number, line.invoice_number):
        text = str(value or "").strip()
        if text:
            return text
    return None


def is_short(line: FulfillmentLine) -> bool:
    """Позиция не закрыта: отмечена «нет на складе» или требование больше резерва и выданного."""
    return line.absent_at is not None or line.requirement - line.reserved - line.issued > Decimal("0")


def best_arrival(candidates: Iterable[ProcurementLine]) -> KitArrival | None:
    """Самая ранняя ожидаемая дата среди открытых строк; нет ни одной — самая ранняя плановая; номер — той же строки."""
    expected = [line for line in candidates if line.status not in _CLOSED and line.expected_arrival is not None]
    if expected:
        line = min(expected, key=lambda item: (item.expected_arrival, item.created_at))
        return KitArrival(line.expected_arrival, "expected", _source(line))
    planned = [line for line in candidates if line.status not in _CLOSED and line.planned_date is not None]
    if planned:
        line = min(planned, key=lambda item: (item.planned_date, item.created_at))
        return KitArrival(line.planned_date, "planned", _source(line))
    return None


def arrivals_for_requests(
    requests: Iterable[FulfillmentRequest], procurement_factory: Callable[[], ProcurementUnitOfWork] | None,
) -> dict[UUID, KitArrival | None]:
    """Позиция заявки («Новая» / «Недоукомплектован», нет на складе или не хватает) → когда её ждать; остальные
    позиции — None. Строки закупки читаются по одному разу на проект страницы; нет фабрики закупки — всё None."""
    wanted: dict[UUID, tuple[str, str]] = {}  # line id → (ключ проекта, артикул)
    for request in requests:
        if request.status not in _WAITING_REQUESTS:
            continue
        project = project_key(project_of(request.purpose))
        if not project:
            continue
        for line in request.lines:
            article = _article(line.article)
            if article and is_short(line):
                wanted[line.id] = (project, article)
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
        result[line_id] = best_arrival(by_key.get(key, ()))
    return result
