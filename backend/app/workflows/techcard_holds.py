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

from collections import Counter
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.modules.fulfillment.domain import item_index_key
from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.fulfillment.infrastructure import FulfillmentKitReserveRow, FulfillmentRequestRow
from app.modules.production.infrastructure import (
    ProductionArchiveItemRow, ProductionPlanEventRow, ProductionTaskRow,
)
from app.modules.shipping.infrastructure import FinishedGoodRow, ShipmentLineRow
from app.modules.techcards.card_holds import Hold
from app.modules.techcards.project_cards import ProjectTechcard
from app.modules.techcards.assembly_drafts_infrastructure import AssemblyDraftRow
from app.modules.techcards.generator_drafts_infrastructure import GeneratorDraftRow
from app.shared.clock import SHOP_TZ, as_utc
from app.shared.project_number import digit_stem, normalize_project_number


FRESH_DRAFT = timedelta(hours=24)


def _pairs(session: Session, statement, cards: list[ProjectTechcard], project_column, key_column=None) -> Counter:
    """How many rows name each (normalised project, КБ) of `cards` — ONE statement for all the cards. The projects are
    cut in SQL first: by the normalised key column where the table has one (NULL rows are checked in Python), else by a
    LIKE on each project number's digits, so only the cards' own projects' rows reach Python."""
    keys = {normalize_project_number(card.project) for card in cards}
    if key_column is not None:
        statement = statement.where(or_(key_column.in_(keys), key_column.is_(None)))
    else:
        stems = {digit_stem(key) for key in keys}
        if "" not in stems:
            statement = statement.where(or_(*[project_column.like(f"%{stem}%") for stem in sorted(stems)]))
    found: Counter = Counter()
    for project, item in session.execute(statement):
        found[(normalize_project_number(project), item_index_key(item))] += 1
    return found


def _when(value: datetime) -> str:
    return as_utc(value).astimezone(SHOP_TZ).strftime("%d.%m %H:%M")


def bulk_draft_state(
    session: Session, cards: list[ProjectTechcard], now: datetime,
) -> dict[UUID, tuple[list[Hold], list[str]]]:
    """Per card: (holds from drafts touched in the last 24 hours, old drafts that would go with the card as words —
    «черновик генератора: Иванов И., 21.12 14:05»). Two statements for all the cards. Final assembly results are not
    here (the repository's own holds)."""
    stems = {digit_stem(normalize_project_number(card.project)) for card in cards}
    cut = (lambda column: or_(*[column.like(f"%{stem}%") for stem in sorted(stems)])) if "" not in stems else (lambda column: column != "")
    found: dict[tuple[str, str], list[tuple[datetime, str, str]]] = {}
    with session.no_autoflush:
        for project, item, at, name in session.execute(
            select(GeneratorDraftRow.project, GeneratorDraftRow.item_index, GeneratorDraftRow.updated_at, IdentityUserRow.name)
            .join(IdentityUserRow, IdentityUserRow.id == GeneratorDraftRow.user_id).where(cut(GeneratorDraftRow.project))
        ):
            found.setdefault((normalize_project_number(project), item_index_key(item)), []).append((at, "генератора", name))
        for project, item, at, author in session.execute(
            select(AssemblyDraftRow.project, AssemblyDraftRow.item_index, AssemblyDraftRow.updated_at, AssemblyDraftRow.author)
            .where(AssemblyDraftRow.status == "draft", cut(AssemblyDraftRow.project))
        ):
            found.setdefault((normalize_project_number(project), item_index_key(item)), []).append((at, "сборки", author))
    border = as_utc(now) - FRESH_DRAFT
    result: dict[UUID, tuple[list[Hold], list[str]]] = {}
    for card in cards:
        rows = sorted(found.get((normalize_project_number(card.project), item_index_key(card.item_index)), []), key=lambda item: item[0])
        fresh = [Hold(f"черновик {who}", f"черновик {kind}: {who}, {_when(at)}",
                      "Дождитесь, пока человек закончит работу в генераторе; через 24 часа без правок черновик карточку не держит.")
                 for at, kind, who in rows if as_utc(at) >= border]
        old = [f"черновик {kind}: {who}, {_when(at)}" for at, kind, who in rows if as_utc(at) < border]
        result[card.id] = (fresh, old)
    return result


def bulk_neighbour_holds(session: Session, cards: list[ProjectTechcard]) -> dict[UUID, list[Hold]]:
    """The neighbour modules' holders of every card in `cards`, in a fixed number of statements (not one per card)."""
    if not cards:
        return {}
    ids = [card.id for card in cards]
    with session.no_autoflush:
        by_id = set(session.scalars(select(ProductionTaskRow.techcard_id).where(ProductionTaskRow.techcard_id.in_(ids))))
        tasks = _pairs(session, select(ProductionTaskRow.project, ProductionTaskRow.item).where(
            ProductionTaskRow.item != ""), cards, ProductionTaskRow.project, ProductionTaskRow.project_key)
        plan = _pairs(session, select(ProductionPlanEventRow.project, ProductionPlanEventRow.item_index).where(
            ProductionPlanEventRow.item_index != ""), cards, ProductionPlanEventRow.project)
        keys = {normalize_project_number(card.project) for card in cards}
        requests: Counter = Counter()
        for key, item in session.execute(select(FulfillmentRequestRow.project_key, FulfillmentRequestRow.item_index).where(
                FulfillmentRequestRow.project_key.in_(keys), FulfillmentRequestRow.item_index.is_not(None),
                FulfillmentRequestRow.status != "Отменена")):
            requests[(key, item_index_key(item))] += 1
        reserves = _pairs(session, select(FulfillmentKitReserveRow.project, FulfillmentKitReserveRow.item_index).where(
            FulfillmentKitReserveRow.item_index != "", FulfillmentKitReserveRow.released_at.is_(None)),
            cards, FulfillmentKitReserveRow.project)
        goods = _pairs(session, select(FinishedGoodRow.project, FinishedGoodRow.item_index).where(
            FinishedGoodRow.item_index != ""), cards, FinishedGoodRow.project, FinishedGoodRow.project_key)
        shipments = _pairs(session, select(ShipmentLineRow.project, ShipmentLineRow.item_index).where(
            ShipmentLineRow.item_index != ""), cards, ShipmentLineRow.project, ShipmentLineRow.project_key)
        archive = _pairs(session, select(ProductionArchiveItemRow.project, ProductionArchiveItemRow.item_index).where(
            ProductionArchiveItemRow.item_index != ""), cards, ProductionArchiveItemRow.project)
    result: dict[UUID, list[Hold]] = {}
    for card in cards:
        where = (normalize_project_number(card.project), item_index_key(card.item_index))
        kb = card.item_index
        holds: list[Hold] = []
        if card.id in by_id or tasks[where]:
            holds.append(Hold("задания", f"по {kb} есть задания производства — вместе с ними серийные номера и записи ОТК",
                              "Задания ведёт производство: пока они есть, карточка нужна."))
        if plan[where]:
            holds.append(Hold("план проекта", f"в плане проекта есть записи по {kb}",
                              "Записи плана ведёт планирование проекта (раздел «Проекты»)."))
        if requests[where]:
            holds.append(Hold("заявка", f"по {kb} есть заявка на комплектацию",
                              "Заявку на комплектацию закрывает склад: отмените её в «Комплектации»."))
        if reserves[where]:
            holds.append(Hold("резерв", f"по {kb} есть действующий резерв комплектующих",
                              f"Резерв {kb} снимает склад в «Комплектации»."))
        if goods[where]:
            holds.append(Hold("готовая продукция", f"по {kb} есть готовая продукция на складе",
                              "Готовую продукцию ведёт склад готовой продукции."))
        if shipments[where]:
            holds.append(Hold("отгрузка", f"по {kb} есть позиции отгрузки", "Отгрузку ведёт отдел отгрузки."))
        if archive[where]:
            holds.append(Hold("архив ГП", f"по {kb} есть изделия в архиве готовой продукции",
                              "Архив готовой продукции ведёт склад готовой продукции."))
        result[card.id] = holds
    return result


def neighbour_holds(session: Session, card: ProjectTechcard) -> list[Hold]:
    return bulk_neighbour_holds(session, [card])[card.id]
