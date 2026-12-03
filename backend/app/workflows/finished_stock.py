"""Запас готовой продукции без заказа (владелец 02.12.2026): «+ Приход ГП на склад».

Партия запаса (`finished_goods_stock_lots`, модуль Shipping) — готовые изделия на складе ГП без КБ заказа:
* остаток (`leftover`) — сделано под заказ КБ, лишнее осталось; КБ-источник — ссылка для истории, счётчики КБ не меняются;
* на склад (`stock`) — сделано без заказа, артикул/наименование/ед. вводит кладовщик (подсказки — `stock_items`);
* излишек (`surplus`) — цех сдал больше заказа КБ: часть до заказа идёт в КБ, остальное партией сама
  (`app.modules.shipping.application.accept_into_stock`).

У каждой партии свой ГРН из общего реестра в той же транзакции (`allocate_stock_lot`): остаток и излишек — категория по
проекту КБ-источника (FRX, НИОКР — R&D), «на склад» — FRX, где заказ и документ приёмки — сама партия. Партия «годная»,
как только лежит на складе (ОТК-гейта нет, владелец 02.12): решение RELEASED от кладовщика, как у приёмки из
производства. Межмодульное (реестр ГРН склада) — только здесь."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from uuid import NAMESPACE_URL, UUID, uuid5

from sqlalchemy.exc import IntegrityError

from app.modules.shipping.application import ConcurrentShippingUpdate
from app.modules.shipping.domain import (
    LotOrigin, ShippingValidationError, StockLot, kb_lot_article, lot_origin_text,
)
from app.shared.clock import as_utc
from app.shared.events import AuditEvent
from app.shared.identity import Actor

from .article_key import comparison_code_key
from .finished_goods import production_grn_category

STOCK_LOT_NAMESPACE = uuid5(NAMESPACE_URL, "erp-next:shipping:finished-stock-lot")
SOURCE_KIND = "finished_goods_stock_lot"
RECEIVED_EVENT = "shipping.stock_lot_received"
STOCK_PURPOSE_MAX = 512
QUALITY_BASIS = {
    LotOrigin.LEFTOVER: "Приход остатка ГП на склад",
    LotOrigin.STOCK: "Приход ГП на склад без заказа",
    LotOrigin.SURPLUS: "Излишек при приёмке из производства",
}


def stock_lot_id(idempotency_key: str) -> UUID:
    return uuid5(STOCK_LOT_NAMESPACE, idempotency_key)


def _plain(value: Decimal) -> str:
    return format(Decimal(value).normalize(), "f")


def allocate_stock_lot(session, lot: StockLot, project: str | None = None) -> StockLot:
    """ГРН партии запаса в транзакции её прихода: повтор той же партии (тот же id и тело) — тот же номер."""
    from app.shared.project_identity import ProjectIdentityConflict, stable_project_key
    from .grn_allocation import (
        GrnCapacityExceeded, GrnCategory, GrnConflict, GrnContext, GrnRequest, fingerprint_body, grn_allocator,
    )
    reason = lot.reason.strip()[:STOCK_PURPOSE_MAX]
    if lot.origin is LotOrigin.STOCK:
        category, purpose, project_id = GrnCategory.FRX, reason, None
        order = str(lot.id)
    else:
        if not str(project or "").strip():
            raise ShippingValidationError("Для остатка и излишка нужен проект КБ-источника")
        category, purpose = production_grn_category(session, project)
        try:
            project_id = stable_project_key(session, project)
        except ProjectIdentityConflict as error:
            raise ShippingValidationError(f"История переименований проекта {project} неоднозначна: {error}") from error
        order = project_id
        purpose = purpose or reason
    context = GrnContext(project=project_id, production_order=order, acceptance_document=str(lot.id), purpose=purpose)
    request = GrnRequest(category=category, source_kind=SOURCE_KIND, source_op_id=str(lot.id), context=context,
        body_fingerprint=fingerprint_body({
            "origin": lot.origin.value, "origin_good_id": str(lot.origin_good_id) if lot.origin_good_id else None,
            "article": lot.article, "name": lot.name, "unit": lot.unit, "quantity": _plain(lot.quantity),
            "received_at": lot.received_at.isoformat(), "location": lot.location, "reason": lot.reason,
        }))
    try:
        identity = grn_allocator(session).allocate(request, registered_at=as_utc(lot.created_at))
    except GrnConflict as error:
        raise ConcurrentShippingUpdate(str(error)) from error
    except GrnCapacityExceeded as error:
        raise ShippingValidationError(str(error)) from error
    return replace(
        lot, grn=identity.number, grn_id=identity.id, grn_category=identity.category.value,
        grn_context=identity.context.payload(), grn_contract_version=1, material_owner_id=None,
        quality_state="RELEASED", quality_basis=f"{QUALITY_BASIS[lot.origin]}, партия {lot.id}",
        quality_decided_by=lot.actor_id, quality_decided_at=lot.created_at, quality_version=1, expiry_required=False,
    )


# ── Приход ──────────────────────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ReceiveStockLotCommand:
    idempotency_key: str
    origin: LotOrigin
    quantity: Decimal
    reason: str
    actor: Actor
    now: datetime
    good_id: UUID | None = None
    article: str = ""
    name: str = ""
    unit: str = ""
    location: str = ""
    received_at: date | None = None


@dataclass(frozen=True)
class StockLotView:
    lot: StockLot
    project: str = ""
    item_index: str = ""
    replayed: bool = False

    @property
    def origin_text(self) -> str:
        return lot_origin_text(self.lot.origin, self.project, self.item_index)


def _same(planned: StockLot, stored: StockLot, received_given: bool) -> bool:
    keys = ("origin", "origin_good_id", "article", "name", "unit", "quantity", "location", "reason")
    return all(getattr(planned, key) == getattr(stored, key) for key in keys) and (
        not received_given or planned.received_at == stored.received_at)


def receive_stock_lot(command: ReceiveStockLotCommand, uow_factory: Callable[[], object]) -> StockLotView:
    """«+ Приход ГП на склад»: партия остатка (от КБ) или сделанного на склад — со своим ГРН, одной транзакцией.
    Повтор с тем же ключом — та же партия и ГРН; тот же ключ с другим телом — отказ."""
    key = str(command.idempotency_key or "").strip()
    if not key:
        raise ShippingValidationError("Не передан ключ повтора (Idempotency-Key)")
    origin = LotOrigin(command.origin)
    if origin is LotOrigin.SURPLUS:
        raise ShippingValidationError("Излишек цеха принимается сам — при приёмке из производства сверх заказа КБ")
    lot_id = stock_lot_id(key)
    with uow_factory() as uow:
        project = item_index = ""
        if origin is LotOrigin.LEFTOVER:
            if command.good_id is None:
                raise ShippingValidationError("Для остатка выберите КБ, откуда он")
            good = uow.goods.get(command.good_id)
            if good is None:
                raise KeyError("КБ-источник остатка не найдена")
            project, item_index = good.project, good.item_index
            if good.remaining > 0:
                raise ShippingValidationError(
                    f"По {good.project} {good.item_index} на складе уже числится {_plain(good.remaining)} {good.unit} — "
                    "оформите их через упаковку, а не как остаток")
            article, name, unit = kb_lot_article(good.article, good.project, good.item_index), good.name, good.unit
        else:
            if command.good_id is not None:
                raise ShippingValidationError("Запас «на склад, без заказа» не ссылается на КБ")
            article, name, unit = command.article, command.name, command.unit
        planned = StockLot.create(
            id=lot_id, origin=origin, origin_good_id=command.good_id, article=article, name=name, unit=unit,
            quantity=command.quantity, reason=command.reason, received_at=command.received_at or command.now.date(),
            actor=command.actor.name, actor_id=command.actor.id, created_at=command.now, location=command.location,
        )
        stored = uow.goods.stock_lot(lot_id)
        if stored is not None:
            if not _same(planned, stored, command.received_at is not None):
                raise ConcurrentShippingUpdate("Этот ключ повтора уже использован для другого прихода — обновите страницу")
            return StockLotView(stored, project, item_index, replayed=True)
        lot = uow.goods.prepare_stock_lot(planned, project or None)
        uow.goods.add_stock_lot(lot)
        uow.audit.add(AuditEvent(
            id=uuid5(lot.id, "received"), aggregate_id=lot.id, event_type=RECEIVED_EVENT, actor=command.actor,
            occurred_at=command.now, details={
                "idempotency_key": key, "origin": lot.origin.value, "grn": lot.grn, "article": lot.article,
                "quantity": _plain(lot.quantity), "reason": lot.reason,
                **({"good_id": str(lot.origin_good_id), "project": project, "item_index": item_index}
                   if lot.origin_good_id else {}),
                **({"location": lot.location} if lot.location else {}),
            },
        ))
        try:
            uow.commit()
        except IntegrityError as error:
            raise ConcurrentShippingUpdate("Приход уже записан параллельным запросом — обновите страницу") from error
        return StockLotView(lot, project, item_index)


# ── Чтение ──────────────────────────────────────────────────────────────────────────────────────────────────────


def stock_lots(uow_factory: Callable[[], object], *, article: str = "", free_only: bool = False) -> list[StockLotView]:
    """Партии запаса, старые первыми; `article` — по ключу сравнения артикула (при чтении, не хранится)."""
    wanted = comparison_code_key(article) if str(article or "").strip() else ""
    with uow_factory() as uow:
        rows = uow.goods.stock_lots(free_only=free_only)
    return [StockLotView(lot, project, item_index) for lot, project, item_index in rows
            if not wanted or comparison_code_key(lot.article) == wanted]


@dataclass(frozen=True)
class StockItem:
    article: str
    name: str
    unit: str
    last_project: str = ""
    last_item_index: str = ""
    last_customer: str = ""
    last_date: date | None = None

    @property
    def last_text(self) -> str:
        if not self.last_project:
            return "последний раз — на склад, без заказа"
        where = " · ".join(part for part in (self.last_project, self.last_item_index) if part)
        return f"последний раз делали для {where}" + (f" ({self.last_customer})" if self.last_customer else "")


def stock_items(uow_factory: Callable[[], object], query: str = "", limit: int = 30) -> list[StockItem]:
    """Что приходовать: артикул, наименование, ед. из истории готовой продукции (КБ заказов и прежние партии запаса) —
    по одному на (артикул, наименование, ед.), с тем, для кого делали в последний раз; свежие первыми."""
    needle = str(query or "").strip().casefold()
    with uow_factory() as uow:
        history = uow.goods.item_history()
        lots = uow.goods.stock_lots()
    found: dict[tuple[str, str, str], StockItem] = {}

    def offer(item: StockItem) -> None:
        if not item.article.strip() or not item.name.strip():
            return
        if needle and needle not in item.article.casefold() and needle not in item.name.casefold():
            return
        key = (comparison_code_key(item.article) or item.article.strip().casefold(), item.name.strip().casefold(),
               item.unit.strip().casefold())
        held = found.get(key)
        if held is None or (item.last_date or date.min) > (held.last_date or date.min):
            found[key] = item

    for article, name, unit, project, item_index, customer, received_at in history:
        offer(StockItem(str(article or "").strip(), str(name or "").strip(), str(unit or "").strip(),
                        str(project or ""), str(item_index or ""), str(customer or "").strip(), received_at))
    for lot, project, item_index in lots:
        offer(StockItem(lot.article, lot.name, lot.unit, project, item_index, "", lot.received_at))
    items = sorted(found.values(), key=lambda item: (item.last_date or date.min, item.article), reverse=True)
    return items[:limit]
