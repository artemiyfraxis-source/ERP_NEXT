"""Что держит карточку техкарты проекта: по чему её нельзя удалить («Удалить карточку ТК»).

Карточка проекта удаляется, только пока на неё ничего не опирается. Этот порт читает таблицы соседних модулей в сессии
вызывающего: проверка и удаление идут в одной транзакции ПОД замком проекта (`lock_project_run`, берётся первым —
techcards.application.delete_project_techcard). Возвращает русские причины — по одной на то, что держит.

Держат (по тексту «проект + КБ», как они сами хранят изделие; номер проекта и КБ сравниваются нормализованно):
  задание производства (по `techcard_id` и по тексту — серийные номера, коробки и записи ОТК висят на задании);
  записи плана проекта по КБ; заявка на комплектацию (не отменённая); действующий резерв комплектующих;
  готовая продукция, позиции отгрузки и архивные изделия.
НЕ держат (решено): `project_tasks` (задача модулю «сделать что-то по КБ» — дело КБ, а не карточки: КБ остаётся в составе
проекта), `shipping_pack_permissions` и `shipping_item_addressees` (настройки отгрузки КБ: не ссылаются на карточку и
переживают её).
Писатели, создающие держателя (задание, заявка/резерв комплектации), берут тот же замок проекта — см. их `add`.
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.fulfillment.domain import item_index_key
from app.modules.fulfillment.infrastructure import FulfillmentKitReserveRow, FulfillmentRequestRow
from app.modules.production.infrastructure import (
    ProductionArchiveItemRow, ProductionPlanEventRow, ProductionTaskRow,
)
from app.modules.shipping.infrastructure import FinishedGoodRow, ShipmentLineRow
from app.modules.techcards.project_cards import ProjectTechcard
from app.shared.project_number import normalize_project_number


def _text_matches(session: Session, statement, card: ProjectTechcard) -> int:
    """Rows of `select(project, item)` that name this card's project and КБ (both normalised)."""
    key = normalize_project_number(card.project)
    wanted = item_index_key(card.item_index)
    return sum(
        1 for project, item in session.execute(statement)
        if normalize_project_number(project) == key and item_index_key(item) == wanted
    )


def neighbour_holds(session: Session, card: ProjectTechcard) -> list[str]:
    holds: list[str] = []
    kb = card.item_index
    with session.no_autoflush:
        by_id = int(session.scalar(select(func.count()).select_from(ProductionTaskRow).where(
            ProductionTaskRow.techcard_id == card.id)) or 0)
        by_text = _text_matches(session, select(ProductionTaskRow.project, ProductionTaskRow.item).where(
            ProductionTaskRow.item != ""), card)
        if by_id or by_text:
            holds.append(f"по {kb} есть задания производства — вместе с ними серийные номера и записи ОТК")
        count = _text_matches(session, select(ProductionPlanEventRow.project, ProductionPlanEventRow.item_index).where(
            ProductionPlanEventRow.item_index != ""), card)
        if count:
            holds.append(f"в плане проекта есть записи по {kb} ({count})")
        key = normalize_project_number(card.project)
        requests = [
            row for row in session.execute(select(FulfillmentRequestRow.item_index).where(
                FulfillmentRequestRow.project_key == key, FulfillmentRequestRow.item_index.is_not(None),
                FulfillmentRequestRow.status != "Отменена"))
            if item_index_key(row.item_index) == item_index_key(kb)
        ]
        if requests:
            holds.append(f"по {kb} есть заявка на комплектацию ({len(requests)})")
        count = _text_matches(session, select(FulfillmentKitReserveRow.project, FulfillmentKitReserveRow.item_index).where(
            FulfillmentKitReserveRow.item_index != "", FulfillmentKitReserveRow.released_at.is_(None)), card)
        if count:
            holds.append(f"по {kb} есть действующий резерв комплектующих ({count})")
        if _text_matches(session, select(FinishedGoodRow.project, FinishedGoodRow.item_index).where(
                FinishedGoodRow.item_index != ""), card):
            holds.append(f"по {kb} есть готовая продукция на складе")
        if _text_matches(session, select(ShipmentLineRow.project, ShipmentLineRow.item_index).where(
                ShipmentLineRow.item_index != ""), card):
            holds.append(f"по {kb} есть позиции отгрузки")
        if _text_matches(session, select(ProductionArchiveItemRow.project, ProductionArchiveItemRow.item_index).where(
                ProductionArchiveItemRow.item_index != ""), card):
            holds.append(f"по {kb} есть изделия в архиве готовой продукции")
    return holds
