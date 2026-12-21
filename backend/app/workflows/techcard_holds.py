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
Задание производства берёт тот же замок проекта при создании (`_lock_projects`), так что единственная ссылка по id —
`production_tasks.techcard_id` — защищена. ОСТАТОЧНАЯ ГОНКА (решено): заявка или резерв комплектации, созданные одновременно
с удалением пустой карточки, остаются — они ссылаются на КБ текстом, а не на карточку; карточка появится снова при
открытии генератора. Замок в `fulfillment.add` не берём: горячий путь склада и обратный порядок замков.
Черновик генератора или сборки по КБ, тронутый за последние 24 часа, ДЕРЖИТ карточку (называется кто и когда); старые
уходят вместе с карточкой и перечисляются в окне подтверждения.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.modules.fulfillment.domain import item_index_key
from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.fulfillment.infrastructure import FulfillmentKitReserveRow, FulfillmentRequestRow
from app.modules.production.infrastructure import (
    ProductionArchiveItemRow, ProductionPlanEventRow, ProductionTaskRow,
)
from app.modules.shipping.infrastructure import FinishedGoodRow, ShipmentLineRow
from app.modules.techcards.project_cards import ProjectTechcard
from app.modules.techcards.assembly_drafts_infrastructure import AssemblyDraftRow
from app.modules.techcards.generator_drafts_infrastructure import GeneratorDraftRow
from app.shared.clock import MOSCOW, as_utc
from app.shared.project_number import digit_stem, normalize_project_number


FRESH_DRAFT = timedelta(hours=24)


def _text_matches(session: Session, statement, card: ProjectTechcard, project_column, key_column=None) -> int:
    """Rows of `select(project, item)` that name this card's project and КБ (both normalised). The project is cut in SQL
    first — by the normalised key column where the table has one (NULL rows are checked in Python), else by a LIKE on
    the project number's digits — so only the project's own rows reach Python."""
    key = normalize_project_number(card.project)
    wanted = item_index_key(card.item_index)
    if key_column is not None:
        statement = statement.where(or_(key_column == key, key_column.is_(None)))
    elif digit_stem(key):
        statement = statement.where(project_column.like(f"%{digit_stem(key)}%"))
    return sum(
        1 for project, item in session.execute(statement)
        if normalize_project_number(project) == key and item_index_key(item) == wanted
    )


def _when(value: datetime) -> str:
    return as_utc(value).astimezone(MOSCOW).strftime("%d.%m %H:%M")


def draft_state(session: Session, card: ProjectTechcard, now: datetime) -> tuple[list[str], list[str]]:
    """(fresh, old) drafts of the card's КБ as words: «черновик генератора: Иванов И., 21.12 14:05». A fresh one (touched in
    the last 24 hours) holds the card; the old ones go with it. Assembly drafts of status final are not here (they hold)."""
    key, wanted = normalize_project_number(card.project), item_index_key(card.item_index)
    found: list[tuple[datetime, str]] = []
    with session.no_autoflush:
        for row, name in session.execute(
            select(GeneratorDraftRow, IdentityUserRow.name).join(IdentityUserRow, IdentityUserRow.id == GeneratorDraftRow.user_id)
            .where(GeneratorDraftRow.project.like(f"%{digit_stem(key)}%") if digit_stem(key) else GeneratorDraftRow.project != "")
        ):
            if normalize_project_number(row.project) == key and item_index_key(row.item_index) == wanted:
                found.append((row.updated_at, f"черновик генератора: {name}, {_when(row.updated_at)}"))
        for row in session.scalars(select(AssemblyDraftRow).where(
                AssemblyDraftRow.status == "draft",
                AssemblyDraftRow.project.like(f"%{digit_stem(key)}%") if digit_stem(key) else AssemblyDraftRow.project != "")):
            if normalize_project_number(row.project) == key and item_index_key(row.item_index) == wanted:
                found.append((row.updated_at, f"черновик сборки: {row.author}, {_when(row.updated_at)}"))
    border = as_utc(now) - FRESH_DRAFT
    fresh = [text for at, text in sorted(found, key=lambda item: item[0]) if as_utc(at) >= border]
    old = [text for at, text in sorted(found, key=lambda item: item[0]) if as_utc(at) < border]
    return fresh, old


def neighbour_holds(session: Session, card: ProjectTechcard) -> list[str]:
    holds: list[str] = []
    kb = card.item_index
    with session.no_autoflush:
        by_id = int(session.scalar(select(func.count()).select_from(ProductionTaskRow).where(
            ProductionTaskRow.techcard_id == card.id)) or 0)
        by_text = _text_matches(session, select(ProductionTaskRow.project, ProductionTaskRow.item).where(
            ProductionTaskRow.item != ""), card, ProductionTaskRow.project, ProductionTaskRow.project_key)
        if by_id or by_text:
            holds.append(f"по {kb} есть задания производства — вместе с ними серийные номера и записи ОТК")
        count = _text_matches(session, select(ProductionPlanEventRow.project, ProductionPlanEventRow.item_index).where(
            ProductionPlanEventRow.item_index != ""), card, ProductionPlanEventRow.project)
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
            FulfillmentKitReserveRow.item_index != "", FulfillmentKitReserveRow.released_at.is_(None)), card, FulfillmentKitReserveRow.project)
        if count:
            holds.append(f"по {kb} есть действующий резерв комплектующих ({count})")
        if _text_matches(session, select(FinishedGoodRow.project, FinishedGoodRow.item_index).where(
                FinishedGoodRow.item_index != ""), card, FinishedGoodRow.project, FinishedGoodRow.project_key):
            holds.append(f"по {kb} есть готовая продукция на складе")
        if _text_matches(session, select(ShipmentLineRow.project, ShipmentLineRow.item_index).where(
                ShipmentLineRow.item_index != ""), card, ShipmentLineRow.project, ShipmentLineRow.project_key):
            holds.append(f"по {kb} есть позиции отгрузки")
        if _text_matches(session, select(ProductionArchiveItemRow.project, ProductionArchiveItemRow.item_index).where(
                ProductionArchiveItemRow.item_index != ""), card, ProductionArchiveItemRow.project):
            holds.append(f"по {kb} есть изделия в архиве готовой продукции")
    return holds
