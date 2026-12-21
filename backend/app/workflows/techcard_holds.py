"""Что держит карточку техкарты проекта: по чему её нельзя удалить («Удалить карточку ТК»).

Карточка проекта удаляется, только пока на неё ничего не опирается. Этот порт читает таблицы соседних модулей
(задания, план проекта, комплектация, резервы, готовая продукция) в сессии вызывающего: проверка и удаление идут в одной
транзакции (techcards.application.delete_project_techcard). Возвращает русские причины — по одной на то, что держит.
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.fulfillment.domain import item_index_key
from app.modules.fulfillment.infrastructure import FulfillmentKitReserveRow, FulfillmentRequestRow
from app.modules.production.infrastructure import ProductionPlanEventRow, ProductionTaskRow
from app.modules.shipping.infrastructure import FinishedGoodRow
from app.modules.techcards.project_cards import ProjectTechcard
from app.shared.project_number import normalize_project_number


def _same_item(left: str | None, right: str | None) -> bool:
    return item_index_key(left) == item_index_key(right)


def _count(session: Session, statement) -> int:
    return int(session.scalar(statement) or 0)


def neighbour_holds(session: Session, card: ProjectTechcard) -> list[str]:
    """Причины от соседних модулей: задание производства, события плана, заявка и резервы комплектации, готовая
    продукция. Задание тянет за собой серийные номера, коробки и записи ОТК — отдельно их не ищем."""
    holds: list[str] = []
    key = normalize_project_number(card.project)
    with session.no_autoflush:
        tasks = _count(session, select(func.count()).select_from(ProductionTaskRow).where(
            ProductionTaskRow.techcard_id == card.id))
        if tasks:
            holds.append(f"по ней есть задания производства ({tasks}) — вместе с ними серийные номера и записи ОТК")
        events = [
            row for row in session.execute(select(ProductionPlanEventRow.project, ProductionPlanEventRow.item_index).where(
                ProductionPlanEventRow.item_index != ""))
            if normalize_project_number(row.project) == key and _same_item(row.item_index, card.item_index)
        ]
        if events:
            holds.append(f"в плане проекта есть записи по {card.item_index} ({len(events)})")
        requests = [
            row for row in session.execute(select(FulfillmentRequestRow.item_index).where(
                FulfillmentRequestRow.project_key == key, FulfillmentRequestRow.item_index.is_not(None),
                FulfillmentRequestRow.status != "Отменена"))
            if _same_item(row.item_index, card.item_index)
        ]
        if requests:
            holds.append(f"по {card.item_index} есть заявка на комплектацию ({len(requests)})")
        reserves = [
            row for row in session.execute(select(FulfillmentKitReserveRow.project, FulfillmentKitReserveRow.item_index).where(
                FulfillmentKitReserveRow.item_index != "",
                FulfillmentKitReserveRow.released_at.is_(None)))
            if normalize_project_number(row.project) == key and _same_item(row.item_index, card.item_index)
        ]
        if reserves:
            holds.append(f"по {card.item_index} есть действующий резерв комплектующих ({len(reserves)})")
        goods = [
            row for row in session.execute(select(FinishedGoodRow.project, FinishedGoodRow.item_index).where(FinishedGoodRow.item_index != ""))
            if normalize_project_number(row.project) == key and _same_item(row.item_index, card.item_index)
        ]
        if goods:
            holds.append(f"по {card.item_index} есть готовая продукция на складе")
    return holds
