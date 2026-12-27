"""Transactional finished-goods intake and shipment use cases."""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
from typing import Callable, Protocol, Sequence
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from app.shared.clock import SHOP_TZ
from app.shared.events import AuditEvent, OutboxMessage
from app.shared.file_types import is_signature, is_upd_document, stored_content_type
from app.shared.identity import Actor
from app.shared.project_number import normalize_project_number
from app.shared.units import unit_key
from app.shared.notifications import (
    PROJECT_MANAGER_AUDIENCE,
    STOREKEEPER_AUDIENCE,
    NotificationOutbox,
    notification_requested,
    place,
    publish_notification,
)

from .customers_references import (
    KINDS, at_kept_card, chosen_records, moved_to_kept, project_customer_name, shipment_records, taken_from_card, without_stale_records,
)
from .domain import (
    ADDRESSEE_CARD_FIELDS, ID_FIELDS, ItemAddressee, delivery_records, item_delivery, kept_records,
    HISTORY_CORRECTION_LIMITS, AcceptanceAct, normalize_phone_input, ActStock, DeliveryTerms, GoodLots, FinishedGood, GoodMove, GoodsState, MoveContext, MoveKind, PackPermission, ProjectAddressee, ProjectAssembly, Shipment, ShipmentLine,
    ShipmentStatus, ShippingValidationError, StockLot, LotOrigin, LotTransfer, kb_lot_article, StoredFile, UpdType, balance_moves, check_boxes, effective_address, packed_by_index,
    PICKUP_HIDES, is_pickup, refuse_pickup_words, no_upd_offered, shipping_gaps, plan_project_queue, whole_order_accepted, require_whole, BeyondOrder, boxes_with_added, upd_identity, upd_text,
)


class ConcurrentShippingUpdate(RuntimeError):
    pass


class ShippingPermissionError(PermissionError):
    """Часть команды, которую этой роли делать нельзя: отказ всей команде (HTTP 403)."""


def order_remainder(good: FinishedGood, shipments: Sequence[Shipment], exclude: UUID | None = None) -> Decimal:
    """Сколько заказа ещё не занято: `ordered − набрано в отправки (shipped) − обещано открытыми заявками, но не набрано`.
    Две заявки по 40 при заказе 40 — вторая уже сверх остатка, даже пока обе не набраны. `exclude` — отправка, которую
    правят или в которую упаковывают: её собственное недобранное не вычитается."""
    promised = sum((
        line.shortage
        for other in shipments if other.id != exclude and other.status in ACTIVE_SHIPMENT_STATUSES
        for line in other.lines if line.finished_good_id == good.id
    ), Decimal("0"))
    return max(good.ordered - good.shipped - promised, Decimal("0"))


def check_beyond_order(uow, wanted: Sequence[tuple[FinishedGood, Decimal]], confirmed: bool, exclude: UUID | None = None) -> None:
    """Количество КБ больше остатка заказа — предупреждение, не запрет: заказчик мог попросить больше, чем в заказе
    (владелец 17.12.2026: «заявка на 999 при заказе 40» создавалась молча)."""
    if confirmed:
        return
    rows = []
    loaded: dict[str, Sequence[Shipment]] = {}  # отправки проекта читаются один раз на запрос, не на КБ
    for good, amount in wanted:
        if good.project not in loaded:
            loaded[good.project] = uow.shipments.for_project(good.project)
        remainder = order_remainder(good, loaded[good.project], exclude)
        if amount > remainder:
            rows.append({"good_id": str(good.id), "project": good.project, "item_index": good.item_index,
                         "ordered": _plain(good.ordered), "remainder": _plain(remainder), "requested": _plain(amount)})
    if rows:
        raise BeyondOrder(rows)


class ShippingConflict(RuntimeError):
    """Команда не подходит к нынешнему состоянию записи (HTTP 409): например, откат приёмки уже упакованного."""


# SUPPLYMAP ограничения не задаёт (Drive принимает что угодно); ERP держит файл в базе — 20 МБ.
UPD_FILE_LIMIT = 20 * 1024 * 1024


class FinishedGoodsRepository(Protocol):
    def get(self, good_id: UUID) -> FinishedGood | None: ...
    def by_key(self, project: str, item_index: str) -> FinishedGood | None: ...
    def list(self, limit: int = 500) -> Sequence[FinishedGood]: ...
    def add(self, good: FinishedGood, move: MoveContext | None = None) -> tuple[GoodMove, ...]: ...
    def prepare_act(self, good: FinishedGood, moves: tuple[GoodMove, ...]) -> AcceptanceAct | None: ...
    def record_act(self, good: FinishedGood, moves: tuple[GoodMove, ...], act: AcceptanceAct | None = None) -> AcceptanceAct | None: ...
    def acts(self, good_ids: Sequence[UUID]) -> dict[UUID, tuple[AcceptanceAct, ...]]: ...
    def act_owner(self, grn: str) -> UUID | None: ...
    def move_exists(self, move_id: UUID) -> bool: ...
    def by_project(self, project: str) -> Sequence[FinishedGood]: ...
    def for_project(self, project: str) -> Sequence[FinishedGood]: ...
    def project_customers(self) -> Sequence[tuple[str, str]]: ...
    def in_shipments(self, good_ids: Sequence[UUID]) -> set[UUID]: ...
    def in_journal(self, good_ids: Sequence[UUID]) -> set[UUID]: ...
    def remove(self, good_id: UUID) -> None: ...
    def lock(self, good_id: UUID) -> int | None: ...
    def lock_stock_lot(self, lot_id: UUID) -> StockLot | None: ...
    def assign_stock_lot(self, lot: StockLot) -> None: ...
    def add_lot_transfer(self, transfer: LotTransfer) -> None: ...
    def transfers(self, good_ids: Sequence[UUID]) -> dict[UUID, tuple[LotTransfer, ...]]: ...


class ShipmentRepository(Protocol):
    def get(self, shipment_id: UUID) -> Shipment | None: ...
    def list(self, limit: int = 200) -> Sequence[Shipment]: ...
    def for_project(self, project: str) -> Sequence[Shipment]: ...
    def reserve_number(self, day: date) -> str: ...
    def document_sequence(self, project: str) -> int: ...
    def add(self, shipment: Shipment) -> None: ...
    def open_for_project(self, project: str) -> Sequence[Shipment]: ...
    def created_details(self, shipment_id: UUID) -> dict | None: ...
    def event_details(self, event_id: UUID) -> dict | None: ...
    def pack_raises(self, shipment_id: UUID) -> list[list[str]]: ...
    def packers(self, shipment_id: UUID) -> list[tuple[UUID, str]]: ...
    def taken_from_acts(self, act_ids: Sequence[UUID]) -> dict[UUID, Decimal]: ...
    def taken_from_transfers(self, transfer_ids: Sequence[UUID]) -> dict[UUID, Decimal]: ...


class ProjectAddresseeRepository(Protocol):
    def get(self, project: str) -> ProjectAddressee | None: ...
    def list(self, projects: Sequence[str] | None = None) -> Sequence[ProjectAddressee]: ...
    def add(self, addressee: ProjectAddressee) -> None: ...


class AppendOnlyRepository(Protocol):
    def add(self, item) -> None: ...


class ItemAddresseeRepository(Protocol):
    def get(self, project: str, item_index: str) -> ItemAddressee | None: ...
    def for_project(self, project: str) -> Sequence[ItemAddressee]: ...
    def add(self, item: ItemAddressee) -> None: ...


class PackPermissionRepository(Protocol):
    def get(self, project: str, item_index: str) -> PackPermission | None: ...
    def for_project(self, project: str) -> Sequence[PackPermission]: ...
    def add(self, permission: PackPermission) -> None: ...


class UpdFileRepository(Protocol):
    def add(self, stored: StoredFile, content: bytes) -> None: ...
    def get(self, file_id: UUID) -> tuple[StoredFile, bytes] | None: ...
    def names(self, file_ids: Sequence[UUID]) -> dict[UUID, str]: ...


class CustomerDirectory(Protocol):
    """Справочник заказчиков (`customers_infrastructure`): записи ведёт человек, накопленное пополняется при записи данных
    доставки; новых заказчиков запись данных доставки не заводит."""
    def remember(self, **values) -> object: ...
    def for_project(self, project: str) -> object | None: ...
    def find(self, name: object, inn: object = None) -> object | None: ...
    def link_project(self, project: str, customer: object, now: datetime) -> None: ...
    def summaries(self) -> list: ...
    def project_keys(self, customer_id) -> list[str]: ...


class UnitOfWork(Protocol):
    files: UpdFileRepository
    goods: FinishedGoodsRepository
    shipments: ShipmentRepository
    addressees: ProjectAddresseeRepository
    item_addressees: ItemAddresseeRepository
    pack_permissions: PackPermissionRepository
    audit: AppendOnlyRepository
    outbox: NotificationOutbox
    customers: CustomerDirectory
    def __enter__(self): ...
    def __exit__(self, exc_type, exc, traceback): ...
    def commit(self) -> None: ...
    def lock_projects(self, projects: Sequence[str]) -> None: ...
    def packing_order(self, project: str) -> dict[str, Decimal]: ...


@dataclass(frozen=True)
class RegisterGoodCommand:
    project: str
    item_index: str
    customer: str
    article: str
    name: str
    ordered: Decimal
    unit: str
    note: str
    actor: Actor
    now: datetime


@dataclass(frozen=True)
class QueueProjectCommand:
    project: str
    customer: str
    assemblies: tuple[ProjectAssembly, ...]
    actor: Actor
    now: datetime


@dataclass(frozen=True)
class QueueProjectResult:
    added: int
    updated: int
    skipped: tuple[str, ...]


@dataclass(frozen=True)
class DropProjectCommand:
    project: str
    actor: Actor
    now: datetime


@dataclass(frozen=True)
class DropProjectResult:
    deleted: int
    kept: int


@dataclass(frozen=True)
class DropKbCommand:
    project: str
    item_index: str
    actor: Actor
    now: datetime


@dataclass(frozen=True)
class DropKbResult:
    # The КБ's row went (no movement, named nowhere).
    deleted: bool
    # The КБ's row stayed: accepted, packed or shipped goods, or a row a shipment or the goods journal names.
    kept: FinishedGood | None = None


@dataclass(frozen=True)
class ShipBeforeErpCommand:
    """Перенос: столько КБ проекта уже отгружено в Google (итог по листу цеха, не приращение)."""
    project: str
    item_index: str
    total: Decimal
    actor: Actor
    now: datetime


@dataclass(frozen=True)
class AcceptGoodCommand:
    good_id: UUID
    expected_version: int
    quantity: Decimal
    received_at: date
    actor: Actor
    now: datetime
    # Сколько всего можно принять по КБ (сдано цехом; без заданий в ERP — тираж) и как это назвать в отказе;
    # None — без предела (приёмка до регистра, тесты домена).
    limit: Decimal | None = None
    limit_basis: str = "сдано цехом"
    reason: str = ""
    location: str = ""


@dataclass(frozen=True)
class RequestedGood:
    good_id: UUID
    quantity: Decimal
    # ГРН акта приёмки, из которого набрать (выбран явно); пусто — акты КБ по FIFO.
    grn: str = ""


@dataclass(frozen=True)
class StockLotRequest:
    """Взять в КБ заявки штуки партии запаса без заказа (0233): передача в той же транзакции, что и заявка."""

    lot_id: UUID
    good_id: UUID
    quantity: Decimal


@dataclass(frozen=True)
class CreateShipmentCommand:
    """Empty inputs resolve KB/project defaults once; new shipments keep that snapshot."""

    customer: str
    receiver: str
    shipping_point: str
    contact: str
    phone: str
    terms: DeliveryTerms | None
    carrier: str
    deadline: date | None
    upd_type: UpdType | None
    upd_number: str
    upd_date: date | None
    upd_url: str
    note: str
    lines: tuple[RequestedGood, ...]
    actor: Actor
    now: datetime
    no_docs: bool = False
    # Отправку заводит менеджер («Отгрузка» на правку): его отправка — само решение упаковывать (договорено 29.10.2026):
    # при заведении она поднимает лимит упаковки КБ на своё количество (`_raise_for_request`), так что склад набирает
    # её и позже, когда цех сдаст, без отдельного разрешения; отмена отдаёт поднятое и не использованное.
    grant_pack: bool = False
    # Project packing historically used the project number when no receiver/customer was known.
    receiver_fallback: str = ""
    # Запас без заказа в КБ заявки (владелец 02.12.2026): передаётся до набора, набор берёт его первым.
    stock_lots: tuple[StockLotRequest, ...] = ()
    # Ключ повтора «Заявки на отгрузку»: повтор — та же заявка без второй передачи, другое тело — отказ.
    idempotency_key: str = ""
    # Количество больше остатка заказа допущено явно (см. `check_beyond_order`).
    confirm_beyond_order: bool = False
    # Записи справочника заказчиков: их текст встаёт в отправку вместо присланного.
    address_id: UUID | None = None
    contact_id: UUID | None = None


@dataclass(frozen=True)
class SetProjectAddresseeCommand:
    """Card edit: only the sent keys change, an empty value erases (`portalShipProjectSet`)."""

    project: str
    fields: dict
    expected_version: int | None
    actor: Actor
    now: datetime
    # Справочник заказчиков пополняют правки людей; массовая нормализация вида счётчики применений не увеличивает.
    track_directory: bool = True


@dataclass(frozen=True)
class ShipmentCommand:
    shipment_id: UUID
    expected_version: int
    actor: Actor
    now: datetime


@dataclass(frozen=True)
class ShipCommand(ShipmentCommand):
    """«Отгрузить»; с `missing_reason` — «Отгрузить без данных» (владелец 18.11.2026): только полный доступ, с причиной."""
    missing_reason: str | None = None
    allowed_missing: bool = False
    ship_date: date | None = None


@dataclass(frozen=True)
class UnpickCommand(ShipmentCommand):
    line_id: UUID


@dataclass(frozen=True)
class PickCommand(ShipmentCommand):
    """«Набрать»: строка → ГРН акта, из которого её набрать (выбран явно); остальные строки — акты КБ по FIFO."""
    grns: dict[UUID, str] = field(default_factory=dict)


@dataclass(frozen=True)
class RollbackShippedCommand(ShipmentCommand):
    """Откат «Отгружено» — только руководитель (администратор), всегда с причиной."""
    reason: str
    allowed: bool


@dataclass(frozen=True)
class UpdateDocumentsCommand(ShipmentCommand):
    upd_type: UpdType | None
    upd_number: str
    upd_date: date | None
    upd_url: str
    track_number: str | None


@dataclass(frozen=True)
class HistoryCorrectionCommand(ShipmentCommand):
    fields: dict[str, object]
    reason: str
    source: str
    allowed: bool


@dataclass(frozen=True)
class EditHeadCommand(ShipmentCommand):
    """Patch shipment fields; only legacy shipments interpret blanks as inheritance."""
    fields: dict
    refresh_delivery: bool = False
    track_directory: bool = True


@dataclass(frozen=True)
class SetRequestedCommand(ShipmentCommand):
    line_id: UUID
    quantity: Decimal


@dataclass(frozen=True)
class IssueDocumentCommand(ShipmentCommand):
    document: str


@dataclass(frozen=True)
class LayOutCommand(ShipmentCommand):
    boxes: tuple[dict, ...]
    tk_note: str


@dataclass(frozen=True)
class SetTkNoteCommand(ShipmentCommand):
    tk_note: str


@dataclass(frozen=True)
class PackProjectCommand:
    """`portalShipPack`: «Упаковать» в карточке проекта — отправка из того, что лежит на складе ГП."""

    project: str
    lines: tuple[RequestedGood, ...]
    actor: Actor
    now: datetime


@dataclass(frozen=True)
class ShippedResult:
    shipment: Shipment
    why: str


def _audit(aggregate_id: UUID, event_type: str, actor: Actor, now: datetime, details: dict, uow: UnitOfWork) -> None:
    uow.audit.add(AuditEvent(
        id=uuid4(), aggregate_id=aggregate_id, event_type=event_type,
        actor=actor, occurred_at=now, details=details,
    ))


def _good(good_id: UUID, version: int, uow: UnitOfWork) -> FinishedGood:
    good = uow.goods.get(good_id)
    if good is None:
        raise KeyError(f"Finished good not found: {good_id}")
    if good.version != version:
        raise ConcurrentShippingUpdate("Позиция готовой продукции изменилась после загрузки формы")
    return good


def _shipment(shipment_id: UUID, version: int, uow: UnitOfWork) -> Shipment:
    shipment = uow.shipments.get(shipment_id)
    if shipment is None:
        raise KeyError(f"Shipment not found: {shipment_id}")
    if shipment.version != version:
        raise ConcurrentShippingUpdate("Отгрузка изменилась после загрузки формы")
    return shipment


def _packing_shipment(
    shipment_id: UUID, version: int, uow: UnitOfWork, *, validate_delivery: bool = False,
) -> Shipment:
    shipment = _shipment(shipment_id, version, uow)
    uow.lock_projects([line.project for line in shipment.lines])
    # The discovery read may have preceded another packing transaction's commit.
    shipment = _shipment(shipment_id, version, uow)
    # Validate live legacy destinations before any picking, packing or dispatch mutation.
    # Editing or returning a shipment must remain possible to resolve a conflict.
    if validate_delivery and shipment.delivery_snapshot_at is None:
        _resolve_destinations(shipment.lines, uow,
                              {key: getattr(shipment, key) for key in ADDRESSEE_CARD_FIELDS if key not in shipment.inherited},
                              shipment.customer)
    return shipment


def register_good(command: RegisterGoodCommand, uow: UnitOfWork) -> FinishedGood:
    with uow:
        uow.lock_projects([command.project])
        if uow.goods.by_key(command.project.strip(), command.item_index.strip()) is not None:
            raise ShippingValidationError("Такая КБ проекта уже есть в готовой продукции")
        good = FinishedGood.create(
            project=command.project, item_index=command.item_index, customer=command.customer,
            article=command.article, name=command.name, ordered=command.ordered,
            unit=command.unit, note=command.note,
        )
        uow.goods.add(good)
        _remember_delivery(uow, good.project, command.actor, command.now)
        _audit(good.id, "shipping.good_registered", command.actor, command.now, {"project": good.project, "item_index": good.item_index}, uow)
        uow.commit()
        return good


def queue_project(command: QueueProjectCommand, uow: UnitOfWork) -> QueueProjectResult:
    """`shipQueueForProject_`: the project card puts one finished-goods row per КБ in the queue.

    Called on project creation and on every «Обновить из расчёта», hence idempotent.
    """
    project = command.project.strip()
    if not project:
        raise ShippingValidationError("Не указан проект")
    with uow:
        uow.lock_projects([project])
        plan = plan_project_queue(command.assemblies, list(uow.goods.by_project(project)))
        for assembly in plan.add:
            good = FinishedGood.create(
                project=project, item_index=assembly.item_index, customer=command.customer,
                article=assembly.article, name=assembly.name.strip() or assembly.article.strip() or assembly.item_index,
                ordered=assembly.run, unit="шт",
            )
            uow.goods.add(good)
            _audit(good.id, "shipping.good_queued", command.actor, command.now, {"project": project, "item_index": good.item_index, "ordered": str(good.ordered)}, uow)
        for current, run in plan.update:
            uow.goods.add(current.reorder(run))
            _audit(current.id, "shipping.good_reordered", command.actor, command.now, {"from": str(current.ordered), "to": str(run)}, uow)
        uow.commit()
        return QueueProjectResult(added=len(plan.add), updated=len(plan.update), skipped=plan.skipped)


def drop_project(command: DropProjectCommand, uow: UnitOfWork) -> DropProjectResult:
    """`shipGpDropProject_`: the card is gone, rows without movement go with it.

    Accepted or shipped goods stay: they are real products whose balance outlives the card. A row
    already named in a shipment also stays, since the shipment line refers to it.
    """
    project = command.project.strip()
    if not project:
        return DropProjectResult(deleted=0, kept=0)
    with uow:
        uow.lock_projects([project])
        goods = list(uow.goods.by_project(project))
        ids = [good.id for good in goods]
        referenced = uow.goods.in_shipments(ids) | uow.goods.in_journal(ids)
        deleted = kept = 0
        for good in goods:
            if good.has_movement or good.id in referenced:
                kept += 1
                continue
            uow.goods.remove(good.id)
            _audit(good.id, "shipping.good_dropped", command.actor, command.now, {"project": project, "item_index": good.item_index}, uow)
            deleted += 1
        uow.commit()
        return DropProjectResult(deleted=deleted, kept=kept)


def drop_kb(command: DropKbCommand, uow: UnitOfWork) -> DropKbResult:
    """«КБ снята с заказа»: `drop_project` for one КБ — its finished-goods row goes when nothing moved, so its
    «Заказано» leaves the register. A row with accepted, packed or shipped goods, or one a shipment or the goods journal
    names, stays and comes back in ``kept`` (the caller refuses the exclusion). No row — nothing to do."""
    project = command.project.strip()
    key = command.item_index.strip().upper()
    if not project or not key:
        return DropKbResult(deleted=False)
    with uow:
        uow.lock_projects([project])
        goods = [good for good in uow.goods.for_project(project) if good.item_index.strip().upper() == key]
        ids = [good.id for good in goods]
        referenced = uow.goods.in_shipments(ids) | uow.goods.in_journal(ids)
        kept = next((good for good in goods if good.has_movement or good.sent > 0 or good.id in referenced), None)
        if kept is not None:
            return DropKbResult(deleted=False, kept=kept)
        for good in goods:
            uow.goods.remove(good.id)
            _audit(good.id, "shipping.good_dropped", command.actor, command.now, {
                "project": good.project, "item_index": good.item_index, "why": "kb_excluded",
            }, uow)
        uow.commit()
        return DropKbResult(deleted=bool(goods))


def ship_before_erp(command: ShipBeforeErpCommand, uow: UnitOfWork) -> FinishedGood:
    """Отгруженное до ERP — в регистр ГП как пришедшее и уехавшее; повтор с тем же итогом ничего не меняет."""
    with uow:
        uow.lock_projects([command.project])
        good = uow.goods.by_key(command.project.strip(), command.item_index.strip())
        if good is None:
            raise ShippingValidationError(f"В готовой продукции нет КБ {command.item_index} проекта {command.project}")
        updated = good.ship_before_erp(command.total)
        if updated is not good:
            uow.goods.add(updated, _context(command.actor, command.now, reason="отгружено до ERP (лист цеха)"))
            _audit(good.id, "shipping.shipped_before_erp", command.actor, command.now, {
                "total": str(command.total), "added": str(updated.before_erp - good.before_erp),
            }, uow)
            uow.commit()
        return updated


def _context(actor: Actor, now: datetime, **values) -> MoveContext:
    return MoveContext(actor=actor.name, actor_id=actor.id, occurred_at=now, **values)


def _plain(value: Decimal) -> str:
    return format(Decimal(value).normalize(), "f")


def accept_good(command: AcceptGoodCommand, uow: UnitOfWork) -> FinishedGood:
    with uow:
        good = _good(command.good_id, command.expected_version, uow)
        updated = accept_into_stock(
            uow, good, command.quantity, received_at=command.received_at, actor=command.actor, now=command.now,
            limit=command.limit, limit_basis=command.limit_basis, reason=command.reason, location=command.location,
        )
        uow.commit()
        return updated


def accept_into_stock(
    uow, good: FinishedGood, quantity: Decimal, *, received_at: date, actor: Actor, now: datetime,
    limit: Decimal | None = None, limit_basis: str = "сдано цехом", reason: str = "", id_seed: UUID | None = None,
    location: str = "", beyond_tasks: dict | None = None,
) -> FinishedGood:
    """«Принято складом» без фиксации: в производстве → принято, не больше `limit` всего по КБ (сдано цехом).
    Зовут приёмка одной КБ и пакетная «Из производства» — фиксирует вызывающий. `location` — место хранения КБ на
    складе ГП: непустое заменяет прежнее, пустое его оставляет. `beyond_tasks` — подтверждение приёмки сверх сданного
    по заданиям (кто, сдано N, принято M) — в аудит приёмки.

    Излишек (владелец 02.12.2026): с пределом (приёмка из производства) в КБ идёт только то, что заказу ещё нужно
    (`ordered − accepted`), остальное — сама, отдельной партией запаса без заказа (`surplus`, свой ГРН и этикетка).
    Принятое излишком входит в предел: те же сданные цехом штуки второй раз не принимаются; переданное в КБ из запаса
    (`transferred`) — не от цеха и в предел не входит, а в заказ (`ordered − accepted`) входит.

    Строка КБ блокируется до чтения излишка (SELECT … FOR UPDATE, сверка версии) и получает новую версию даже при
    приёмке целиком в излишек: две приёмки одной КБ идут по очереди, а ключи повтора от версии у них разные."""
    amount = Decimal(quantity)
    if not amount.is_finite() or amount <= 0:
        raise ShippingValidationError(f"{good.project} {good.item_index}: количество должно быть больше нуля")
    require_whole(good.unit, amount, f"{good.project} {good.item_index}",
                  closing=(good.ordered - good.accepted, limit - good.accepted if limit is not None else Decimal("0")))
    if uow.goods.lock(good.id) != good.version:
        raise ConcurrentShippingUpdate(f"{good.project} {good.item_index}: позиция готовой продукции изменилась — обновите страницу")
    surplus_before = uow.goods.surplus_totals([good.id]).get(good.id, Decimal("0")) if limit is not None else Decimal("0")
    from_shop = good.accepted - good.transferred
    if limit is not None and from_shop + surplus_before + amount > limit:
        left = max(limit - from_shop - surplus_before, Decimal("0"))
        raise ShippingValidationError(
            f"{good.project} {good.item_index}: {limit_basis} {_plain(limit)} {good.unit}, уже принято "
            f"{_plain(from_shop)}" + (f" и излишком {_plain(surplus_before)}" if surplus_before else "")
            + f" — принять можно ещё {_plain(left)}"
        )
    into_kb, surplus = amount, Decimal("0")
    if limit is not None and good.accepted + amount > good.ordered:
        into_kb = max(good.ordered - good.accepted, Decimal("0"))
        surplus = amount - into_kb
    seed = id_seed or uuid5(good.id, f"accept:v{good.version}")
    updated, grn = good, None
    if into_kb > 0:
        context = _context(actor, now, reason=reason, id_seed=seed)
        updated = good.accept(into_kb, received_at, good.grn or "GRN.pending", location)
        act = uow.goods.prepare_act(updated, balance_moves(good, updated, context, normalize_project_number(good.project)))
        if good.grn is None:
            from app.workflows.receiving_stock import GRN_FIELDS
            updated = replace(updated, grn=act.grn, **{name: getattr(act, name) for name in GRN_FIELDS})
        uow.goods.record_act(updated, uow.goods.add(updated, context), act)
        grn = act.grn
    else:
        # Целиком в излишек: счётчики КБ те же, но версия новая — следующая приёмка не повторит эту.
        updated = replace(good, version=good.version + 1)
        uow.goods.add(updated)
    # После акта КБ: первый ГРН приёмки — у КБ, излишек получает следующий.
    lot = _accept_surplus(uow, good, surplus, received_at=received_at, actor=actor, now=now, reason=reason,
                          seed=seed, location=location) if surplus > 0 else None
    _audit(good.id, "shipping.good_accepted", actor, now, {
        "quantity": str(into_kb), **({"grn": grn} if grn else {}), **({"reason": reason} if reason else {}),
        **({"location": updated.location} if updated.location != good.location else {}),
        **({"beyond_tasks": beyond_tasks} if beyond_tasks else {}),
        **({"surplus": {"quantity": _plain(surplus), "grn": lot.grn, "lot_id": str(lot.id)}} if lot else {}),
    }, uow)
    return updated


def _accept_surplus(uow, good: FinishedGood, quantity: Decimal, *, received_at: date, actor: Actor, now: datetime,
                    reason: str, seed: UUID, location: str) -> StockLot:
    """Излишек цеха сверх заказа КБ — партией запаса без заказа со ссылкой на КБ, свой ГРН в этой же транзакции."""
    why = f"Излишек цеха сверх заказа {good.project} {good.item_index}: заказано {_plain(good.ordered)} {good.unit}"
    lot = StockLot.create(
        id=uuid5(seed, f"{good.id}:surplus"), origin=LotOrigin.SURPLUS, origin_good_id=good.id,
        article=kb_lot_article(good.article, good.project, good.item_index), name=good.name, unit=good.unit,
        quantity=quantity, reason=f"{why}; {reason}" if reason else why, received_at=received_at, actor=actor.name,
        actor_id=actor.id, created_at=now, location=str(location or "").strip() or good.location,
    )
    lot = uow.goods.prepare_stock_lot(lot, good.project)
    uow.goods.add_stock_lot(lot)
    uow.audit.add(AuditEvent(
        id=uuid5(lot.id, "received"), aggregate_id=lot.id, event_type="shipping.stock_lot_received", actor=actor,
        occurred_at=now, details={
            "origin": lot.origin.value, "grn": lot.grn, "article": lot.article, "quantity": _plain(lot.quantity),
            "reason": lot.reason, "good_id": str(good.id), "project": good.project, "item_index": good.item_index,
            **({"location": lot.location} if lot.location else {}),
        },
    ))
    return lot


@dataclass(frozen=True)
class ItemAddresseeChange:
    item_index: str
    version: int
    fields: dict
    inherit: tuple[str, ...] = ()


def item_addressee_id(project: str, item_index: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"shipping-item-addressee:{project}:{item_index}")


def set_item_addressees(project: str, changes: Sequence[ItemAddresseeChange], actor: Actor, now: datetime,
                        uow: UnitOfWork, catalog: Callable) -> Sequence[ItemAddressee]:
    project = normalize_project_number(project)
    if not project or not changes or len({change.item_index for change in changes}) != len(changes):
        raise ShippingValidationError("Укажите проект и КБ без повторов")
    with uow:
        uow.lock_projects([project])
        known = catalog(uow, project)
        name, card = project_customer_name(uow, project), uow.addressees.get(project)
        pending = []
        for change in changes:
            if change.item_index not in known:
                raise ShippingValidationError(f"КБ {change.item_index} не относится к проекту {project}")
            current = uow.item_addressees.get(project, change.item_index) or ItemAddressee(project, change.item_index)
            if change.version != current.version:
                raise ConcurrentShippingUpdate(f"Доставка {change.item_index} изменилась после загрузки формы")
            try:
                fields, chosen, _ = chosen_records(
                    uow, change.fields, current, project, name, current.receiver or (card.receiver if card is not None else ""))
                edited = current.edit(fields, change.inherit, chosen, card)
            except ValueError as error:
                raise ShippingValidationError(str(error)) from error
            pending.append((current, edited))
        result = []
        for current, edited in pending:
            if edited != current:
                edited = replace(edited, version=current.version + 1, updated_by=actor.name, updated_at=now)
                uow.item_addressees.add(edited)
                _audit(item_addressee_id(project, edited.item_index),
                       "shipping.item_addressee_set", actor, now,
                       {"project": project, "item_index": edited.item_index, "version": edited.version,
                        "overridden": sorted(edited.overridden), **_before_after(current, edited, ADDRESSEE_CARD_FIELDS)}, uow)
            result.append(edited)
        uow.commit()
        return result


def _resolve_destinations(lines, uow: UnitOfWork, own: dict | None = None, customer: str = "",
                          cards: dict | None = None, receiver_fallback: str = "") -> dict:
    """Resolve every requested KB before reserving numbers, permissions, or stock."""
    return _resolve_delivery(lines, uow, own, customer, cards, receiver_fallback)[0]


def _resolve_delivery(lines, uow: UnitOfWork, own: dict | None = None, customer: str = "",
                      cards: dict | None = None, receiver_fallback: str = "") -> tuple[dict, dict]:
    """(текст доставки, ссылки на справочник, откуда он) — одни на все КБ; ссылка у всех та же или никакой."""
    resolved, records = [], []
    sources = dict(cards or {})
    items = {}
    for line in lines:
        key = normalize_project_number(line.project)
        if key not in sources:
            sources[key] = uow.addressees.get(line.project)
        if key not in items:
            items[key] = {item.item_index: item for item in uow.item_addressees.for_project(line.project)}
        good = uow.goods.get(line.finished_good_id)
        item = items[key].get(line.item_index)
        address, provenance = item_delivery(sources[key], item, customer or (good.customer if good else "") or receiver_fallback, own)
        resolved.append(address)
        records.append(delivery_records(sources[key], item, provenance))
    if not resolved:
        raise ShippingValidationError("Не выбрано ни одной позиции с количеством")
    if any(address != resolved[0] for address in resolved[1:]):
        names = ", ".join(dict.fromkeys(f"{line.project} / {line.item_index}" for line in lines))
        raise ShippingValidationError(f"Разные данные доставки у КБ: {names}. Создайте отдельные отправки или задайте общий адрес отправки.")
    return resolved[0], {key: value if all(other[key] == value for other in records) else None for key, value in records[0].items()}


def _stored_receiver(lines, uow: UnitOfWork) -> str:
    """Организация, которую отправка взяла бы у доставки КБ или карточек проектов."""
    for line in lines:
        item, card = uow.item_addressees.get(line.project, line.item_index), uow.addressees.get(line.project)
        for source in (item, card):
            if source is not None and source.receiver.strip():
                return source.receiver
    return ""


# Заявка с ключом повтора получает id из ключа: первичный ключ сам не даст завести её дважды.
CREATE_SHIPMENT_NAMESPACE = uuid5(NAMESPACE_URL, "erp-next:shipping:create-shipment")


def create_shipment_id(idempotency_key: str) -> UUID:
    return uuid5(CREATE_SHIPMENT_NAMESPACE, idempotency_key)


def create_shipment_fingerprint(command: CreateShipmentCommand) -> str:
    """Отпечаток тела заявки: тот же ключ с другим телом — отказ, а не чужой результат."""
    def text(value) -> str | None:
        if value is None:
            return None
        return value.value if hasattr(value, "value") else (value.isoformat() if hasattr(value, "isoformat") else str(value))
    body = {
        "actor": str(command.actor.id),
        **{key: text(getattr(command, key)) for key in (
            "customer", "receiver", "shipping_point", "contact", "phone", "terms", "carrier", "deadline", "upd_type",
            "upd_number", "upd_date", "upd_url", "note", "receiver_fallback")},
        "no_docs": command.no_docs, "grant_pack": command.grant_pack,
        "lines": [[str(line.good_id), _plain(line.quantity), line.grn.strip()] for line in command.lines],
        "stock_lots": [[str(item.lot_id), str(item.good_id), _plain(item.quantity)] for item in command.stock_lots],
        # Записи справочника — только когда выбраны: отпечатки прежних запросов не меняются.
        **{key: str(getattr(command, key)) for key in ID_FIELDS if getattr(command, key) is not None},
    }
    return sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def create_shipment(command: CreateShipmentCommand, uow: UnitOfWork) -> Shipment:
    """«Заявка на отгрузку». С ключом повтора — заявка с id из ключа: повтор с тем же телом отдаёт её же (запас второй
    раз не передаётся), с другим — отказ. Заявка с запасом без заказа без ключа не заводится."""
    if str(command.phone or "").strip():  # телефон из запроса — одна форма или отказ; телефон из карточки проекта не трогается
        command = replace(command, phone=normalize_phone_input(command.phone))
    key = str(command.idempotency_key or "").strip()
    if command.stock_lots and not key:
        raise ShippingValidationError("Не передан ключ повтора (Idempotency-Key)")
    with uow:
        if not key:
            shipment = _create_shipment(command, uow)
            uow.commit()
            return shipment
        shipment_id, fingerprint = create_shipment_id(key), create_shipment_fingerprint(command)
        goods = [uow.goods.get(line.good_id) for line in command.lines]
        uow.lock_projects([good.project for good in goods if good is not None])
        existing = uow.shipments.get(shipment_id)
        if existing is not None:
            if (uow.shipments.created_details(shipment_id) or {}).get("fingerprint") != fingerprint:
                raise ConcurrentShippingUpdate("Этот ключ повтора уже использован для другой заявки — обновите страницу")
            return existing
        shipment = _create_shipment(command, uow, shipment_id=shipment_id,
                                    details={"idempotency_key": key, "fingerprint": fingerprint})
        uow.commit()
        return shipment


def _create_shipment(
    command: CreateShipmentCommand, uow: UnitOfWork, *, shipment_id: UUID | None = None, details: dict | None = None,
) -> Shipment:
    """Заведение отправки без фиксации: её фиксирует вызывающий вместе с остальными шагами."""
    if len({line.good_id for line in command.lines}) != len(command.lines):
        raise ShippingValidationError("Позиция готовой продукции указана дважды")
    found = [uow.goods.get(line.good_id) for line in command.lines]
    if command.stock_lots and len({normalize_project_number(good.project) for good in found if good is not None}) > 1:
        raise ShippingValidationError(
            "Заявка с запасом без заказа — только по одному проекту: разделите КБ разных проектов на отдельные заявки")
    uow.lock_projects([good.project for good in found if good is not None])
    check_beyond_order(uow, [(good, Decimal(line.quantity)) for good, line in zip(found, command.lines) if good is not None],
                       command.confirm_beyond_order)
    lines = []
    for requested in command.lines:
        good = uow.goods.get(requested.good_id)
        if good is None:
            raise KeyError(f"Finished good not found: {requested.good_id}")
        lines.append(ShipmentLine.create(good, requested.quantity))
    if not lines:
        raise ShippingValidationError("Не выбрано ни одной позиции с количеством")
    name = command.customer.strip() or project_customer_name(uow, lines[0].project)
    own, chosen, _ = chosen_records(uow, {
        **{key: getattr(command, key) for key in ADDRESSEE_CARD_FIELDS},
        **{key: getattr(command, key) for key in ID_FIELDS if getattr(command, key) is not None},
    }, None, lines[0].project, name, _stored_receiver(lines, uow))
    values, records = _resolve_delivery(lines, uow, own, command.customer, receiver_fallback=command.receiver_fallback)
    # Окно присылает и подставленное из карточки проекта и доставки КБ: стоявшее там раньше заявку не останавливает.
    refuse_pickup_words(own, values["terms"], *(source for line in lines for source in (
        uow.addressees.get(line.project), uow.item_addressees.get(line.project, line.item_index))))
    if chosen.get("contact_id"):
        values["phone"] = own["phone"]  # у выбранного получателя телефона может не быть — телефон карточки не его
    records, customer_id = shipment_records(uow, {**records, **chosen}, values, lines[0].project, name)
    card = uow.addressees.get(lines[0].project)
    # Document defaults must also agree across projects; never attach the first project's UPD silently.
    documents = []
    for project in dict.fromkeys(line.project for line in lines):
        source = uow.addressees.get(project)
        number, day = (str(command.upd_number or "").strip(), command.upd_date)
        if not number:
            number, day = _card_upd_number(source, values["upd_type"], uow) or (number, day)
        documents.append((number, day, str(command.upd_url or "").strip() or _card_upd(source, values["upd_type"], uow)))
    if any(document != documents[0] for document in documents[1:]):
        raise ShippingValidationError("Разные УПД у КБ: " + ", ".join(f"{line.project} / {line.item_index}" for line in lines))
    address = effective_address(**values, project=None)
    upd_number, upd_date, upd_url = documents[0]
    shipment = Shipment.create(
        number=uow.shipments.reserve_number(command.now.date()), created_at=command.now,
        customer=command.customer, receiver=address.receiver, shipping_point=address.shipping_point,
        contact=address.contact, phone=address.phone, terms=address.terms,
        carrier=address.carrier, upd_type=address.upd_type,
        # Срок и комментарий, не заданные в заявке, — из плана отгрузки карточки проекта (копия на момент заведения).
        deadline=command.deadline or (card.plan_date if card is not None else None),
        upd_number=upd_number, upd_date=upd_date,
        upd_url=upd_url,
        manager=command.actor.name, note=str(command.note or "").strip() or (card.note if card is not None else ""),
        lines=tuple(lines),
        manager_id=command.actor.id, inherited=frozenset(), id=shipment_id, delivery_snapshot_at=command.now,
        records=records, customer_id=customer_id,
    )
    uow.shipments.add(shipment)
    transferred = _transfer_stock_lots(shipment, command.stock_lots, command.actor, command.now, uow)
    if shipment.upd_url:
        _notify_upd(shipment, command.now, uow)
    raised = _raise_for_request(shipment, command.actor, command.now, uow) if command.grant_pack else []
    _audit(shipment.id, "shipping.created", command.actor, command.now, {
        "number": shipment.number, "inherited": sorted(address.inherited), **(details or {}),
        **taken_from_card(uow, shipment),
        # Насколько отправка менеджера подняла лимиты упаковки [[проект, КБ, штук]] — отмена отдаёт неиспользованное.
        **({"pack_raised": raised} if raised else {}),
        **({"stock_lots": transferred} if transferred else {}),
    }, uow)
    # Shipment.gs shipRequestCreate_: набор сразу при заведении, затем PL/DN → «Упакована»;
    # noDocs → остаётся «Собрана». Цех ещё ничего не сдал — заявка «Новая» и ждёт.
    shipment, taken = _pick(
        shipment, command.actor, command.now, uow, {line.good_id: line.grn for line in command.lines},
    )
    if taken and not command.no_docs:
        shipment = _pack(shipment, command.actor, command.now, uow)
    return shipment


STOCK_LOT_TRANSFERRED = "shipping.stock_lot_transferred"


def _transfer_stock_lots(
    shipment: Shipment, requests: Sequence[StockLotRequest], actor: Actor, now: datetime, uow: UnitOfWork,
) -> list[dict]:
    """Запас без заказа в КБ заявки — в транзакции её заведения, до набора (владелец 02.12.2026). На каждую партию:
    партия под блокировкой (перечитана, версия сверяется при записи), свободно ≥ q, тот же артикул, что у КБ (ключ
    сравнения), принято КБ + q ≤ заказано; затем передано из партии += q, КБ принято и «из запаса» += q ходом «transfer»,
    строка передачи с этой заявкой и событие журнала. Любой отказ — ничего не записано (откат всей заявки)."""
    if not requests:
        return []
    from app.workflows.article_key import comparison_code_key

    if len({(item.lot_id, item.good_id) for item in requests}) != len(requests):
        raise ShippingValidationError("Партия запаса указана для одной КБ дважды")
    lines = {line.finished_good_id: line for line in shipment.lines}
    wanted: dict[UUID, Decimal] = {}
    for item in requests:
        amount = Decimal(item.quantity)
        if not amount.is_finite() or amount <= 0:
            raise ShippingValidationError("Количество из запаса должно быть больше нуля")
        require_whole(next((line.unit for line in shipment.lines if line.finished_good_id == item.good_id), ""), amount,
                      "Количество из запаса")
        if amount.as_tuple().exponent < -6:
            raise ShippingValidationError("Количество из запаса: не более 6 знаков после запятой")
        line = lines.get(item.good_id)
        if line is None:
            raise ShippingValidationError("Запас без заказа можно взять только в КБ этой заявки")
        wanted[item.good_id] = wanted.get(item.good_id, Decimal("0")) + amount
    for good_id, amount in wanted.items():
        line = lines[good_id]
        if amount > line.requested:
            raise ShippingValidationError(
                f"{line.project} {line.item_index}: из запаса {_plain(amount)} {line.unit} — больше, чем в заявке "
                f"({_plain(line.requested)})")
    lots: dict[UUID, StockLot] = {}
    for lot_id in sorted({item.lot_id for item in requests}, key=str):
        lot = uow.goods.lock_stock_lot(lot_id)
        if lot is None:
            raise KeyError(f"Партия запаса ГП не найдена: {lot_id}")
        if lot.quality_state not in (None, "RELEASED", "NOT_REQUIRED"):
            raise ShippingValidationError(f"Партия {lot.grn}: нет решения о годности — в заявку не берётся")
        lots[lot_id] = lot
    goods: dict[UUID, FinishedGood] = {}
    for good_id in sorted(wanted, key=str):
        if uow.goods.lock(good_id) is None:
            raise KeyError(f"Finished good not found: {good_id}")
        goods[good_id] = uow.goods.get(good_id)
    written: list[dict] = []
    for item in requests:
        lot, good = lots[item.lot_id], goods[item.good_id]
        article = kb_lot_article(good.article, good.project, good.item_index)
        if (comparison_code_key(lot.article) or lot.article.strip().casefold()) != (
                comparison_code_key(article) or article.strip().casefold()):
            raise ShippingValidationError(
                f"Партия {lot.grn}: артикул {lot.article} не совпадает с артикулом {good.project} {good.item_index} "
                f"({article})")
        if lot.unit.strip().casefold() != good.unit.strip().casefold():
            raise ShippingValidationError(
                f"Партия {lot.grn}: единица «{lot.unit}» не совпадает с единицей {good.project} {good.item_index} "
                f"«{good.unit}»")
        amount = Decimal(item.quantity)
        lots[item.lot_id] = lot = lot.assign(amount)
        uow.goods.assign_stock_lot(lot)
        goods[item.good_id] = updated = good.transfer_in(amount)
        seed = uuid5(shipment.id, f"stock-lot:{lot.id}:{good.id}")
        moves = uow.goods.add(updated, _context(actor, now, shipment_id=shipment.id, id_seed=seed))
        move = next(move for move in moves if move.kind is MoveKind.TRANSFER)
        transfer = LotTransfer(
            id=uuid5(seed, "transfer"), lot_id=lot.id, finished_good_id=good.id, move_id=move.id, quantity=amount,
            shipment_id=shipment.id, actor=actor.name, actor_id=actor.id, created_at=now, grn=lot.grn,
        )
        uow.goods.add_lot_transfer(transfer)
        details = {
            "transfer_id": str(transfer.id), "lot_id": str(lot.id), "grn": lot.grn, "good_id": str(good.id),
            "project": good.project, "item_index": good.item_index, "quantity": _plain(amount),
            "shipment_id": str(shipment.id), "shipment": shipment.number,
        }
        uow.audit.add(AuditEvent(id=uuid5(seed, "audit"), aggregate_id=lot.id, event_type=STOCK_LOT_TRANSFERRED,
                                 actor=actor, occurred_at=now, details=details))
        written.append({key: details[key] for key in ("lot_id", "grn", "good_id", "quantity")})
    return written


def _card_upd(card: ProjectAddressee | None, upd_type: UpdType | None, uow: UnitOfWork) -> str:
    """Бумажная УПД, приложенная к данным отправки заранее (владелец 14.10.2026), — новой отправке с бумажной УПД.
    Один файл — одной отправке: ушёл с другой (не отменённой) отправкой проекта — следующей нужен свой."""
    if card is None or not card.upd_url or upd_type != UpdType.PAPER:
        return ""
    taken = any(
        other.upd_url == card.upd_url and other.status != ShipmentStatus.CANCELLED
        for other in uow.shipments.for_project(card.project)
    )
    return "" if taken else card.upd_url


def _card_upd_number(
    card: ProjectAddressee | None, upd_type: UpdType | None, uow: UnitOfWork,
) -> tuple[str, date | None] | None:
    """№ и дата УПД карточки проекта (0162) — новой отправке без своего №, как `_card_upd` с файлом. «Без УПД» номер не
    берёт; номер, уже стоящий в другой (не отменённой) отправке проекта, второй раз не выдаётся."""
    if card is None or not card.upd_number or upd_type == UpdType.NONE:
        return None
    taken = any(
        other.upd_number == card.upd_number and other.status != ShipmentStatus.CANCELLED
        for other in uow.shipments.for_project(card.project)
    )
    return None if taken else (card.upd_number, card.upd_date)


@dataclass(frozen=True)
class PackPermissionChange:
    item_index: str
    quantity: Decimal
    version: int


@dataclass(frozen=True)
class SetPackPermissionsCommand:
    project: str
    lines: tuple[PackPermissionChange, ...]
    actor: Actor
    now: datetime


def set_pack_permissions(
    command: SetPackPermissionsCommand, uow: UnitOfWork,
    known_items: Callable[[UnitOfWork, str], set[str]],
) -> tuple[PackPermission, ...]:
    project = normalize_project_number(command.project)
    if not project or not command.lines:
        raise ShippingValidationError("Укажите проект и КБ с разрешённым количеством")
    if len({line.item_index for line in command.lines}) != len(command.lines):
        raise ShippingValidationError("КБ указана дважды")
    with uow:
        uow.lock_projects([project])
        known = known_items(uow, project)
        goods = uow.goods.for_project(project)
        changes = []
        for line in command.lines:
            if line.item_index not in known:
                raise ShippingValidationError(f"{line.item_index}: КБ не найдена в проекте")
            consumed = sum((good.shipped for good in goods if good.item_index == line.item_index), Decimal("0"))
            for good in goods:
                if good.item_index == line.item_index:  # старый дробный заказ закрывается лимитом «весь заказ»
                    require_whole(good.unit, line.quantity, line.item_index, closing=(good.ordered, consumed))
            current = uow.pack_permissions.get(project, line.item_index) or PackPermission(
                project, line.item_index, quantity=consumed,
            )
            if current.version != line.version:
                raise ConcurrentShippingUpdate("Разрешение упаковки изменилось — обновите страницу")
            updated = current.change(line.quantity, consumed, command.actor.name, command.now)
            changes.append((current, updated))
        if _record_pack_permissions(project, changes, command.actor, command.now, uow):
            uow.commit()
        return tuple(updated for _, updated in changes)


def _record_pack_permissions(
    project: str, changes: Sequence[tuple[PackPermission, PackPermission]], actor: Actor, now: datetime, uow: UnitOfWork,
    shipment: Shipment | None = None,
) -> bool:
    """Запись изменённых лимитов упаковки одного проекта без фиксации: строка, событие журнала на каждую КБ и одно
    уведомление кладовщикам. `shipment` — лимит поднят отправкой менеджера (её набором). Изменений нет — False."""
    changed = [(current, updated) for current, updated in changes if updated is not current]
    for current, updated in changed:
        uow.pack_permissions.add(updated)
        _audit(uuid5(NAMESPACE_URL, f"erp-next:packing:{project}:{updated.item_index}"),
               "shipping.pack_permission_changed", actor, now, {
                   "project": project, "item_index": updated.item_index,
                   "before": _plain(current.quantity), "quantity": _plain(updated.quantity), "version": updated.version,
                   **({"shipment": shipment.number, "shipment_id": str(shipment.id)} if shipment is not None else {}),
               }, uow)
    if not changed:
        return False
    items = [updated for _, updated in changed]
    fingerprint = sha256(json.dumps(
        [project, sorted((item.item_index, item.version) for item in items)], ensure_ascii=False,
    ).encode("utf-8")).hexdigest()
    why = f" отправкой {shipment.label}" if shipment is not None else ""
    publish_notification(uow.outbox, notification_requested(
        key=f"shipping:pack-permissions:{fingerprint}", now=now,
        title=f"Разрешения упаковки: проект {project}",
        body=(f"{actor.name}: изменены{why} общие лимиты упаковки по КБ (включая уже упакованное и отгруженное):\n"
              + "\n".join(f"{item.item_index}: {format(item.quantity.normalize(), 'f')}" for item in items)),
        kind="ship", reference=project, audiences=(STOREKEEPER_AUDIENCE,), link=place("intake", q=project),
    ))
    return True


ACTIVE_SHIPMENT_STATUSES = frozenset({ShipmentStatus.NEW, ShipmentStatus.ASSEMBLED, ShipmentStatus.PACKED})


def _consumed(uow: UnitOfWork, project: str, item_index: str) -> Decimal:
    """Израсходовано лимита КБ: упаковано, включая отгруженное (`FinishedGood.shipped`)."""
    return sum((good.shipped for good in uow.goods.for_project(project) if good.item_index == item_index), Decimal("0"))


def _packing_limits(uow: UnitOfWork, project: str) -> dict[str, Decimal]:
    resolver = getattr(uow, "packing_order", None)
    planned = resolver(project) if resolver else {}
    goods = uow.goods.for_project(project)
    complete = whole_order_accepted(goods, planned)
    limits = {}
    for index in {good.item_index for good in goods}:
        accepted = sum((good.accepted for good in goods if good.item_index == index), Decimal("0"))
        consumed = sum((good.shipped for good in goods if good.item_index == index), Decimal("0"))
        permission = uow.pack_permissions.get(project, index) or PackPermission(project, index)
        limits[index] = max(permission.effective_quantity(accepted, consumed, complete) - consumed, Decimal("0"))
    return limits


def _promised(uow: UnitOfWork, project: str, item_index: str, *, exclude: UUID) -> Decimal:
    """Обещано другими активными отправками КБ и ещё не набрано (их недобранное «Заказано»)."""
    key = normalize_project_number(project)
    return sum((
        line.shortage
        for other in uow.shipments.for_project(project)
        if other.id != exclude and other.status in ACTIVE_SHIPMENT_STATUSES
        for line in other.lines
        if normalize_project_number(line.project) == key and line.item_index == item_index
    ), Decimal("0"))


def _raise_for_request(shipment: Shipment, actor: Actor, now: datetime, uow: UnitOfWork) -> list[list[str]]:
    """Отправка менеджера — решение упаковывать (29.10.2026): лимит КБ поднимается до «израсходовано + обещано другими
    активными отправками + количество этой отправки», не ниже прежнего. Журнал и уведомление — как у явного разрешения.
    Возвращает, на сколько поднят каждый лимит: [[проект, КБ, штук]] — для отмены."""
    need: dict[tuple[str, str], Decimal] = {}
    for line in shipment.lines:
        key = (normalize_project_number(line.project), line.item_index)
        need[key] = need.get(key, Decimal("0")) + line.shortage
    uow.lock_projects([line.project for line in shipment.lines])
    grants: dict[str, list[tuple[PackPermission, PackPermission]]] = {}
    raised: list[list[str]] = []
    for (project, item_index), amount in need.items():
        if amount <= 0:
            continue
        consumed = _consumed(uow, project, item_index)
        target = consumed + _promised(uow, project, item_index, exclude=shipment.id) + amount
        current = uow.pack_permissions.get(project, item_index) or PackPermission(project, item_index, quantity=consumed)
        if current.version and current.quantity >= target:
            continue
        updated = current.change(max(target, current.quantity), consumed, actor.name, now)
        if updated is current:
            continue
        grants.setdefault(project, []).append((current, updated))
        raised.append([project, item_index, _plain(updated.quantity - current.quantity)])
    for project, changes in grants.items():
        _record_pack_permissions(project, changes, actor, now, uow, shipment=shipment)
    return raised


def _return_raised(shipment: Shipment, actor: Actor, now: datetime, uow: UnitOfWork) -> None:
    """Отмена отправки менеджера отдаёт поднятое ею и не использованное: лимит КБ — минус её прибавка, но не ниже
    «израсходовано после возврата набранного + обещано другими активными отправками». Зовётся до возврата на склад."""
    # Подъёмы при заведении, при упаковке в эту отправку и пришедшие с объединённой — одной суммой на КБ.
    raised: dict[tuple[str, str], Decimal] = {}
    for project, item_index, amount in uow.shipments.pack_raises(shipment.id):
        raised[(project, item_index)] = raised.get((project, item_index), Decimal("0")) + Decimal(amount)
    back: dict[tuple[str, str], Decimal] = {}
    for line in shipment.lines:
        key = (normalize_project_number(line.project), line.item_index)
        back[key] = back.get(key, Decimal("0")) + line.picked
    grants: dict[str, list[tuple[PackPermission, PackPermission]]] = {}
    for (project, item_index), amount in raised.items():
        current = uow.pack_permissions.get(project, item_index)
        if current is None:
            continue
        consumed = max(_consumed(uow, project, item_index) - back.get((project, item_index), Decimal("0")), Decimal("0"))
        floor = consumed + _promised(uow, project, item_index, exclude=shipment.id)
        target = max(current.quantity - Decimal(amount), floor)
        if target >= current.quantity:
            continue
        grants.setdefault(project, []).append((current, current.change(target, consumed, actor.name, now)))
    for project, changes in grants.items():
        _record_pack_permissions(project, changes, actor, now, uow, shipment=shipment)


def _good_lots(
    goods: dict[UUID, FinishedGood], chosen: dict[UUID, str], uow: UnitOfWork, shipment_id: UUID | None = None,
) -> dict[UUID, GoodLots]:
    """Свободные штуки актов приёмки каждой КБ (владелец 06.11.2026): акт за вычетом откатов в производство и взятого
    строками отправок; порядок FIFO — дата акта, затем номер. Остаток сверх актов — на первый ГРН КБ. ГРН, выбранный
    явно (`chosen`: КБ → ГРН), оставляет только свой акт (или передачу запаса с этим ГРН).

    Передачи запаса без заказа в КБ (0233) — такие же партии под ГРН партии запаса: свободно = передано − взятое
    строками. Переданные для этой заявки (`shipment_id`) идут первыми, остальные (например, от отменённой заявки) —
    после актов."""
    acts = uow.goods.acts(list(goods))
    transfers = uow.goods.transfers(list(goods))
    taken = uow.shipments.taken_from_acts([act.id for items in acts.values() for act in items])
    taken_moved = uow.shipments.taken_from_transfers([item.id for items in transfers.values() for item in items])
    stock: dict[UUID, GoodLots] = {}
    for good_id, good in goods.items():
        ordered = sorted(acts.get(good_id, ()), key=lambda act: (act.received_at, act.created_at, act.grn))
        entries = tuple(
            ActStock(act.id, act.grn, max(act.net - taken.get(act.id, Decimal("0")), Decimal("0")))
            for act in ordered if act.released
        )
        moved = [ActStock(None, item.grn, max(item.quantity - taken_moved.get(item.id, Decimal("0")), Decimal("0")), item.id)
                 for item in transfers.get(good_id, ())]
        own = tuple(entry for entry, item in zip(moved, transfers.get(good_id, ()))
                    if shipment_id is not None and item.shipment_id == shipment_id)
        rest = tuple(entry for entry in moved if entry not in own)
        moved_free = sum((entry.free for entry in moved), Decimal("0"))
        pool = (*own, *entries, *rest)
        first = next((entry for entry in entries if entry.grn == good.grn), entries[0] if entries else None)
        fallback = first or ActStock(None, good.grn or "", Decimal("0"))
        wanted = str(chosen.get(good_id) or "").strip()
        if wanted:
            matching = [entry for entry in pool if entry.grn.casefold() == wanted.casefold()]
            if not matching:
                raise ShippingValidationError(f"{good.item_index}: ГРН {wanted} — не акт приёмки этой КБ")
            entry = next((entry for entry in matching if entry.free > 0), None)
            if entry is None:
                raise ShippingValidationError(f"{good.item_index}: по ГРН {wanted} свободных штук нет")
            stock[good_id] = GoodLots(acts=(entry,), fallback=entry, available=entry.free)
        else:
            available = None
            if any(act.grn_contract_version for act in ordered):
                available = sum((entry.free for entry in entries), Decimal("0")) + moved_free
                # Only historical stock may have units predating the acceptance-act register.
                if good.grn_contract_version is None:
                    represented = sum((max(act.net - taken.get(act.id, Decimal("0")), Decimal("0"))
                                       for act in ordered), Decimal("0")) + moved_free
                    available += max(good.remaining - represented, Decimal("0"))
                    fallback = ActStock(None, good.grn or "", Decimal("0"))
            elif moved and not ordered and not good.grn:
                # КБ только из запаса: кроме передач брать не из чего.
                available = moved_free
            stock[good_id] = GoodLots(acts=pool, fallback=fallback, available=available)
    return stock


def _pick(
    shipment: Shipment, actor: Actor, now: datetime, uow: UnitOfWork, chosen: dict[UUID, str] | None = None,
    only: dict[UUID, Decimal] | None = None,
) -> tuple[Shipment, dict[UUID, Decimal]]:
    """Набор недобранного из склада ГП. Лимит упаковки КБ проверяется только по тому, что набирается сейчас
    (min(остаток ГП, недобрано)): заявка вперёд производства ничего не набирает и лимита не требует; набор сверх
    лимита — отказ. Отправка менеджера поднимает лимит при заведении (`_raise_for_request`), не здесь.
    Штуки берутся из актов приёмки КБ по FIFO (`_good_lots`) в том же наборе; `chosen` — КБ → ГРН акта, выбранный явно:
    набор этой КБ — только из него и не больше его свободных штук (лимит сверяется с этим же количеством).
    `only` — КБ → сколько набрать сейчас (упаковка в существующую отправку): остальное недобранное отправки не трогается."""
    chosen = {good_id: grn for good_id, grn in (chosen or {}).items() if str(grn or "").strip()}
    uow.lock_projects([line.project for line in shipment.lines])
    # Lock and refresh stock before taking immutable goods/lot snapshots; a correction may have
    # committed while we were waiting. Reusing the discovery snapshot could undo that correction.
    project_limits = {
        project: _packing_limits(uow, project)
        for project in sorted({normalize_project_number(line.project) for line in shipment.lines})
    }
    goods = {line.finished_good_id: uow.goods.get(line.finished_good_id) for line in shipment.lines}
    if any(good is None for good in goods.values()):
        raise ShippingValidationError("Позиция готовой продукции больше не существует")
    typed = {good_id: good for good_id, good in goods.items() if good is not None}
    taking = {
        good_id: max(min(good.remaining, sum(
            (line.shortage for line in shipment.lines if line.finished_good_id == good_id), Decimal("0"),
        )), Decimal("0"))
        for good_id, good in typed.items()
    }
    if only is not None:
        taking = {good_id: min(amount, max(Decimal(only.get(good_id, 0)), Decimal("0"))) for good_id, amount in taking.items()}
    stock = _good_lots(typed, chosen, uow, shipment.id)
    for good_id, lots in stock.items():
        if lots.available is not None:
            taking[good_id] = min(taking[good_id], lots.available)
    for good_id in chosen:
        if good_id in stock:
            taking[good_id] = min(taking[good_id], stock[good_id].fallback.free)
    # Сколько реально достанется строкам: вторую передачу той же партии в строку набор не берёт (`GoodLots.take`),
    # поэтому лимит упаковки сверяется с пробным набором, а не со свободным по КБ.
    _, reachable = shipment.pick(dict(taking), dict(stock)) if any(taking.values()) else (shipment, {})
    for good_id, grn in chosen.items():
        if taking.get(good_id, Decimal("0")) > reachable.get(good_id, Decimal("0")):
            raise ShippingValidationError(f"ГРН {grn} уже в этой строке из другой передачи — наберите отдельной отправкой")
    taking = {good_id: reachable.get(good_id, Decimal("0")) for good_id in taking}
    keys = {good_id: (normalize_project_number(good.project), good.item_index) for good_id, good in typed.items()}
    picking: dict[tuple[str, str], Decimal] = {}
    for good_id, key in keys.items():
        picking[key] = picking.get(key, Decimal("0")) + taking[good_id]
    budgets: dict[tuple[str, str], Decimal] = {}
    for key, amount in picking.items():
        budgets[key] = Decimal("0")
        if amount <= 0:
            continue
        good = next(typed[good_id] for good_id, item in keys.items() if item == key)
        budgets[key] = project_limits[key[0]].get(key[1], Decimal("0"))
        if amount > budgets[key]:
            raise ShippingValidationError(
                f"{good.item_index}: к упаковке разрешено ещё {format(budgets[key].normalize(), 'f')} {good.unit}; "
                "уменьшите количество или измените разрешение",
            )
    available = {}
    for good_id, key in keys.items():
        available[good_id] = min(taking[good_id], budgets[key])
        budgets[key] -= available[good_id]
    updated, taken = shipment.pick(available, dict(stock))
    for good_id, quantity in taken.items():
        uow.goods.add(typed[good_id].take(quantity), _context(actor, now, shipment_id=shipment.id))
    if taken:
        uow.shipments.add(updated)
        _audit(shipment.id, "shipping.picked", actor, now, {
            **{str(key): str(value) for key, value in taken.items()},
            "lots": {str(line.id): {lot.grn: _plain(lot.quantity) for lot in line.lots}
                     for line in updated.lines if line.finished_good_id in taken},
        }, uow)
    return updated, taken


def _document_suffix(shipment: Shipment, uow: UnitOfWork) -> str:
    """Общий хвост номеров PL и DN: уже выданный номер парного документа сохраняется, иначе — следующий по проекту."""
    for number, prefix in ((shipment.pl_number, "PL"), (shipment.dn_number, "DN")):
        if number.startswith(prefix):
            return number[len(prefix):]
    # Общая отправка нескольких проектов: «828К.+533К.11-1», последовательность первого проекта.
    projects = list(dict.fromkeys(line.project for line in shipment.lines if line.picked > 0))\
        or list(dict.fromkeys(line.project for line in shipment.lines))
    return f"{'+'.join(projects)}-{uow.shipments.document_sequence(projects[0])}"


def _pack(shipment: Shipment, actor: Actor, now: datetime, uow: UnitOfWork, *, with_dn: bool = True) -> Shipment:
    suffix = _document_suffix(shipment, uow)
    updated = shipment.pack(f"PL{suffix}", f"DN{suffix}" if with_dn and not shipment.dn_number else "", now.date())
    uow.shipments.add(updated)
    _audit(shipment.id, "shipping.packed", actor, now, {"pl": updated.pl_number, "dn": updated.dn_number}, uow)
    return updated


def issue_document(command: IssueDocumentCommand, uow: UnitOfWork) -> Shipment:
    """«Сформировать» PL или DN отдельно (владелец 20.11.2026): PL — упаковка (статус «Упакована», DN не выдаётся),
    DN — номер без смены статуса. Парный номер сохраняет общий хвост."""
    with uow:
        shipment = _packing_shipment(command.shipment_id, command.expected_version, uow, validate_delivery=True)
        if command.document == "pl":
            if shipment.pl_number:
                raise ShippingValidationError(f"PL уже сформирован: {shipment.pl_number}")
            updated = _pack(shipment, command.actor, command.now, uow, with_dn=False)
        else:
            if not any(line.picked > 0 for line in shipment.lines):
                raise ShippingValidationError("Нельзя сформировать DN: ни одна позиция не набрана")
            updated = shipment.issue_dn(f"DN{_document_suffix(shipment, uow)}")
            uow.shipments.add(updated)
            _audit(shipment.id, "shipping.dn_issued", command.actor, command.now, {"dn": updated.dn_number}, uow)
        uow.commit()
        return updated


def _before_after(before, after, fields) -> dict:
    """Прежние и новые значения изменённых полей — в событие аудита (`before_<поле>` / `after_<поле>`)."""
    def text(value) -> str:
        return "" if value is None else str(getattr(value, "value", value))
    details = {}
    for key in sorted(fields):
        if hasattr(before, key) and text(getattr(before, key)) != text(getattr(after, key)):
            details[f"before_{key}"], details[f"after_{key}"] = text(getattr(before, key)), text(getattr(after, key))
    return details


def _remember_delivery(uow: UnitOfWork, project: str, actor: Actor, now: datetime, *, customer: str = "", source=None):
    """Справочник заказчиков (01.12.2026): каждая запись данных доставки пополняет накопленное у заказчика — если он в
    справочнике есть. Название, которого там нет, остаётся текстом проекта: заказчика заводит человек. Проект привязан к
    тому, чей он (`project_customer_name`), а пока ГП нет — остаётся у прежнего; `customer` — заказчик самой отправки.
    `source` — карточка или отправка: текст, взятый из самого справочника, не копится. Проект этим сохранением уходит от прежнего
    заказчика — ссылки на его записи сперва сняты тем же правилом, что у команд справочника (`leave_former_customer`). Ответ — `source`, каким он записан теперь."""
    from .customers_application import leave_former_customer

    own = project_customer_name(uow, project)
    name = customer.strip() or own
    if not name:
        known = uow.customers.for_project(project)
        name = known.name if known is not None else ""
    if not name:
        return source
    released = leave_former_customer(uow, project, own or name, actor, now)
    if released and source is not None:  # снятая ссылка была и у того, что сохраняют: его текст копится у нового заказчика
        source = uow.addressees.get(source.project) if isinstance(source, ProjectAddressee) else uow.shipments.get(source.id)

    def unlinked(former) -> None:
        _audit(former.id, "shipping.customer_project_unlinked", actor, now, {
            "customer": former.name, "project": project, "source": own or name, **({"released": str(released)} if released else {})}, uow)

    values = {} if source is None else {
        "address": "" if source.address_id else source.shipping_point, "contact": "" if source.contact_id else source.contact,
        "phone": "" if source.contact_id else source.phone, "carrier": source.carrier,
        "upd_type": source.upd_type.value if source.upd_type else None}
    uow.customers.remember(project=project, customer=name, now=now, project_name=own or name, unlinked=unlinked, **values)
    return source


def _addressee_id(project: str) -> UUID:
    return uuid5(NAMESPACE_URL, "erp-next:shipping:project-addressee:" + project)


def set_project_addressee(command: SetProjectAddresseeCommand, uow: UnitOfWork) -> ProjectAddressee:
    return store_project_addressee(command, uow)[0]


def store_project_addressee(command: SetProjectAddresseeCommand, uow: UnitOfWork) -> tuple[ProjectAddressee, tuple[str, ...]]:
    """(карточка, слова ответа: доставка КБ, разошедшаяся с карточкой, и упакованные отправки, где осталась прежняя)."""
    with uow:
        uow.lock_projects([command.project])
        current, updated, words = _set_project_addressee(command, uow)
        if updated is not current:
            uow.commit()
        return updated, words


def _set_project_addressee(command: SetProjectAddresseeCommand, uow: UnitOfWork) -> tuple[ProjectAddressee, ProjectAddressee, tuple[str, ...]]:
    """Правка карточки без фиксации: (было, стало, слова ответа); без изменений — тот же объект и слов нет."""
    project = str(command.project or "").strip()
    current = uow.addressees.get(project) or ProjectAddressee.empty(project)
    if command.expected_version is not None and command.expected_version != current.version:
        raise ConcurrentShippingUpdate("Адресат проекта изменился после загрузки формы")
    fields, chosen, _ = chosen_records(uow, command.fields, current, project, project_customer_name(uow, project), current.receiver)
    try:
        edited = current.edit(fields, chosen)
    except ValueError as error:
        if isinstance(error, ShippingValidationError):
            raise
        raise ShippingValidationError("Недопустимое значение поля адресата") from error
    if not edited.differs(current):
        return current, current, ()
    updated = replace(edited, version=current.version + 1, updated_by=command.actor.name, updated_at=command.now)
    # Карточке пишет справочник (выбрали запись) — сначала снимок бумаге. Правка руками — как всегда: без него.
    kept = freeze_papers(project, current, updated, command.actor, command.now, uow) if any(chosen.get(key) for key in ID_FIELDS) else ()
    uow.addressees.add(updated)
    _audit(_addressee_id(project), "shipping.addressee_set", command.actor, command.now, {
        "project": project, "fields": sorted({**command.fields, **fields}),
        **_before_after(current, updated, {**command.fields, **fields}),
    }, uow)
    if command.track_directory:
        updated = _remember_delivery(uow, project, command.actor, command.now, source=updated)
    if updated.note != current.note:
        publish_notification(uow.outbox, notification_requested(
            key=f"shipping:warehouse-comment:{project}:v{updated.version}", now=command.now,
            title=f"Комментарий для склада: проект {project}",
            body=(f"{command.actor.name}: проект {project}\n"
                  + (updated.note or "Комментарий для склада очищен")),
            kind="ship", reference=project, audiences=(STOREKEEPER_AUDIENCE,), link=place("intake", q=project),
        ))
    follow_card(project, updated, command.actor, command.now, uow)
    words = _settle_own_delivery(current, updated, command.actor, command.now, uow)
    return current, updated, tuple(filter(None, (*words, kept_notice(kept))))


OWN_DELIVERY_LABELS = {"shipping_point": "адрес доставки", "carrier": "перевозчик", "terms": "способ доставки"}


def _settle_own_delivery(before: ProjectAddressee, after: ProjectAddressee, actor: Actor, now: datetime, uow: UnitOfWork) -> list[str]:
    """Проекту сменили способ доставки, адрес или перевозчика, а у части КБ доставка своя (INT-01, INT-26). Проект перевели на
    самовывоз — КБ, у которых условие проекта, теряют свои адрес и перевозчика вместе с ним: их никто больше не видит, и
    позже груз уехал бы по ним; что было — в событии журнала КБ. Остальное своё остаётся, ответ называет КБ: груз уедет по нему, а не по карточке."""
    if not any(getattr(before, key) != getattr(after, key) for key in ("terms", *PICKUP_HIDES)):
        return []
    dropped, own = {}, {}
    named = lambda keys: ", ".join(OWN_DELIVERY_LABELS[key] for key in keys)  # noqa: E731
    for item in uow.item_addressees.for_project(after.project):
        held = [key for key in item.own_delivery() if getattr(item, key) != getattr(after, key)]
        if item.terms_under(after.terms) == DeliveryTerms.PICKUP:
            # Старая карточка «условий нет, перевозчик «Самовывоз»» и была самовывозом: ничего не перевели — ничего и не снимаем.
            if not is_pickup(before.terms, before.carrier) and "terms" not in item.overridden and item.own_delivery():
                cleared = replace(item.without_hidden_delivery(), version=item.version + 1, updated_by=actor.name, updated_at=now)
                uow.item_addressees.add(cleared)
                _audit(item_addressee_id(item.project, item.item_index), "shipping.item_addressee_set", actor, now, {
                    "project": item.project, "item_index": item.item_index, "version": cleared.version, "overridden": sorted(cleared.overridden),
                    "reason": "проект переведён на самовывоз", **_before_after(item, cleared, PICKUP_HIDES)}, uow)
                dropped.setdefault(named(item.own_delivery()), []).append(item.item_index)
        elif held:
            own.setdefault(named(held), []).append(item.item_index)
    return [*(f"Самовывоз: убрано своё у {', '.join(items)} — {what}" for what, items in dropped.items()),
            *(f"Своя доставка остаётся у {', '.join(items)} — {what}" for what, items in own.items())]


def _delivery_line(text: Mapping[str, object], fields: Sequence[str]) -> str:
    return "; ".join(str(getattr(text[key], "value", text[key]) or "—") for key in fields)


def audit_frozen(before: Shipment, after: Shipment, now_text: Mapping[str, object], actor: Actor, now: datetime, uow: UnitOfWork) -> None:
    """«Зафиксирована прежняя доставка»: что осталось в отправке — разошедшееся с карточкой или справочником и взятое печатью
    из карточки — и что там теперь."""
    kept = after.delivery()
    moved = [key for key in ADDRESSEE_CARD_FIELDS if key in now_text and (now_text[key] or "") != (kept[key] or "")]
    fields = moved or [key for key in ADDRESSEE_CARD_FIELDS if (kept[key] or "") != (getattr(before, key) or "")]
    _audit(before.id, "shipping.head_frozen", actor, now, {
        "project": before.lines[0].project if before.lines else "", **({"kept": _delivery_line(kept, fields)} if fields else {}),
        **({"card_now": _delivery_line(now_text, moved)} if moved else {})}, uow)


def freeze_papers(project: str, before: ProjectAddressee, after: ProjectAddressee, actor: Actor, now: datetime, uow: UnitOfWork) -> tuple[str, ...]:
    """БУМАГА САМА НЕ МЕНЯЕТСЯ. Перед любой записью, которую справочник делает в карточку проекта (правка записи, выбор в
    карточке, разбор накопленного и его возврат), каждая отправка проекта на бумаге (`Shipment.holds_text`: упакована,
    уехала, закрыта, выдан PL/DN, записан трек) без снимка доставки получает снимок ровно того, что печатает
    `documents._delivery_fields` сейчас: пустое печать брала из карточки — и взяла бы новое. Отменённые не печатают. Второй
    раз делать нечего. Дальше отправку меняет только человек — в ней самой. Ответ — неотгруженные, у которых новая
    доставка карточки разошлась с напечатанной: выбрать её в них может человек."""
    kept = []
    for shipment in uow.shipments.without_snapshot(project):
        if not shipment.holds_text:
            continue
        active = shipment.status in ACTIVE_SHIPMENT_STATUSES
        moved = shipment.follow(after).paper_text(after)
        frozen = shipment.frozen(before, now)
        if active:
            frozen = without_stale_records(uow, frozen)
        uow.shipments.add(frozen)
        audit_frozen(shipment, frozen, moved, actor, now, uow)
        if active and moved != frozen.delivery():
            kept.append(paper_label(shipment))
    return tuple(kept)


def kept_notice(labels: Sequence[str], what: str = "Прежняя доставка осталась") -> str:
    return f"{what} в упакованных отправках: {', '.join(dict.fromkeys(labels))}. Нужна новая — выберите её в самой отправке" if labels else ""


def paper_label(shipment: Shipment) -> str:
    return shipment.pl_number or shipment.dn_number or shipment.label


def follow_card(project: str, card: ProjectAddressee, actor: Actor, now: datetime, uow: UnitOfWork) -> None:
    """Прежние отправки без снимка доставки идут за карточкой проекта, пока не уехали."""
    for shipment in uow.shipments.open_for_project(project):
        followed = shipment.follow(card)
        if followed is not shipment:
            uow.shipments.add(followed)
            _audit(shipment.id, "shipping.head_followed_project", actor, now, {"project": project}, uow)


def _card(shipment: Shipment, uow: UnitOfWork) -> ProjectAddressee | None:
    return uow.addressees.get(shipment.lines[0].project) if shipment.lines else None


def _customer_name(shipment: Shipment, uow: UnitOfWork) -> str:
    return shipment.customer.strip() or (project_customer_name(uow, shipment.lines[0].project) if shipment.lines else "")


def edit_shipment_head(command: EditHeadCommand, uow: UnitOfWork) -> Shipment:
    with uow:
        shipment = _packing_shipment(command.shipment_id, command.expected_version, uow)
        fields = command.fields
        if command.refresh_delivery:
            if fields:
                raise ShippingValidationError("Обновление доставки КБ выполняется отдельно от правки полей")
            fields, records = _resolve_delivery(shipment.lines, uow, customer=shipment.customer)
            if shipment.status in {ShipmentStatus.SHIPPED, ShipmentStatus.CLOSED, ShipmentStatus.CANCELLED}:
                raise ShippingValidationError("Обновить доставку можно только до отгрузки")
            updated = replace(shipment, **fields, inherited=frozenset(), delivery_snapshot_at=command.now,
                              version=shipment.version + 1)
            records, customer_id = shipment_records(uow, records, fields, shipment.lines[0].project, _customer_name(shipment, uow))
            updated = updated.with_records(kept_records(shipment, updated, records), customer_id)
            if not updated.receiver:
                raise ShippingValidationError("Организация не может быть пустой")
        else:
            if shipment.status not in ACTIVE_SHIPMENT_STATUSES:
                shipment.edit_head({}, None)  # уехавшая отправка — отказ раньше, чем разбор выбранной записи
            fields, chosen, customer_id = chosen_records(
                uow, fields, shipment, shipment.lines[0].project if shipment.lines else "", _customer_name(shipment, uow),
                shipment.receiver)
            updated = shipment.edit_head(fields, _card(shipment, uow), chosen, customer_id)
            fields = {**command.fields, **fields}
        if updated is shipment:
            return shipment
        uow.shipments.add(updated)
        if updated.lines and command.track_directory:
            updated = _remember_delivery(uow, updated.lines[0].project, command.actor, command.now, customer=updated.customer, source=updated)
        _audit(shipment.id, "shipping.head_edited", command.actor, command.now,
               {"fields": sorted(fields), "refresh_delivery": command.refresh_delivery,
                **(taken_from_card(uow, updated) if command.refresh_delivery else {}),
                **_before_after(shipment, updated, fields)}, uow)
        if updated.note != shipment.note:
            publish_notification(uow.outbox, notification_requested(
                key=f"shipping:shipment-warehouse-comment:{updated.id}:v{updated.version}", now=command.now,
                title=f"Комментарий для склада: {updated.label}",
                body=(f"{command.actor.name}: {updated.label}\n"
                      + (updated.note or "Комментарий для склада очищен")),
                kind="ship", reference=updated.label, audiences=(STOREKEEPER_AUDIENCE,), link=shipment_place(updated),
            ))
        uow.commit()
        return updated


def set_tk_note(command: SetTkNoteCommand, uow: UnitOfWork) -> Shipment:
    """«Для перевозчика» без коробов: та же проверка версии, тот же журнал правки шапки и то же уведомление складу,
    что у комментария для склада; короба, PL/DN и статус отправки не трогает."""
    with uow:
        shipment = _packing_shipment(command.shipment_id, command.expected_version, uow)
        updated = shipment.set_tk_note(command.tk_note)
        if updated is shipment:
            return shipment
        uow.shipments.add(updated)
        _audit(shipment.id, "shipping.head_edited", command.actor, command.now,
               {"fields": ["tk_note"], "refresh_delivery": False}, uow)
        publish_notification(uow.outbox, notification_requested(
            key=f"shipping:shipment-carrier-comment:{updated.id}:v{updated.version}", now=command.now,
            title=f"Комментарий для перевозчика: {updated.label}",
            body=(f"{command.actor.name}: {updated.label}\n"
                  + (updated.tk_note or "Комментарий для перевозчика очищен")),
            kind="ship", reference=updated.label, audiences=(STOREKEEPER_AUDIENCE,), link=shipment_place(updated),
        ))
        uow.commit()
        return updated


def pick_shipment(command: ShipmentCommand, uow: UnitOfWork) -> Shipment:
    with uow:
        shipment = _packing_shipment(command.shipment_id, command.expected_version, uow, validate_delivery=True)
        grns = getattr(command, "grns", None) or {}
        lines = {line.id: line.finished_good_id for line in shipment.lines}
        if set(grns) - set(lines):
            raise ShippingValidationError("Позиция отгрузки не найдена")
        updated, taken = _pick(
            shipment, command.actor, command.now, uow, {lines[line_id]: grn for line_id, grn in grns.items()},
        )
        if taken:
            uow.commit()
        return updated


def unpick_line(command: UnpickCommand, uow: UnitOfWork) -> Shipment:
    with uow:
        shipment = _packing_shipment(command.shipment_id, command.expected_version, uow)
        updated, good_id, quantity = shipment.unpick(command.line_id)
        good = uow.goods.get(good_id)
        if good is None:
            raise ShippingValidationError("Позиция готовой продукции больше не существует")
        uow.goods.add(good.put_back(quantity), _context(command.actor, command.now, shipment_id=shipment.id))
        uow.shipments.add(updated)
        _audit(shipment.id, "shipping.unpicked", command.actor, command.now, {"line_id": str(command.line_id), "quantity": str(quantity)}, uow)
        uow.commit()
        return updated


def pack_shipment(command: ShipmentCommand, uow: UnitOfWork) -> Shipment:
    with uow:
        shipment = _packing_shipment(command.shipment_id, command.expected_version, uow, validate_delivery=True)
        updated = _pack(shipment, command.actor, command.now, uow)
        uow.commit()
        return updated


def shipment_place(shipment: Shipment) -> dict[str, str]:
    """Where a notification about one shipment leads: its card in the shipping journal, as «Поиск по ERP» opens it."""
    projects = " ".join(dict.fromkeys(line.project for line in shipment.lines))
    return place("intake", tab="journal", q=shipment.pl_number or projects, shipment=shipment.id)


def _notify_documents(before: Shipment, after: Shipment, now: datetime, uow: UnitOfWork) -> None:
    # Shipment.gs:840-850: the storekeeper types the track, the manager waits for it. Recipient is the
    # shipment's manager; no matching user → every project manager (`shipTrackRecipients_`).
    if after.track_number and after.track_number != before.track_number:
        publish_notification(uow.outbox, notification_requested(
            key=f"shipping:{after.id}:track:v{after.version}",
            now=now,
            title=f"Трек: {after.label}",
            body=(
                f"{after.label} ушла. Трек-номер: {after.track_number}"
            ),
            kind="ship",
            reference=after.label,
            link=shipment_place(after),
            user_ids=(after.manager_id,),
            audiences=() if after.manager_id else (PROJECT_MANAGER_AUDIENCE,),
        ))
    if after.upd_url and after.upd_url != before.upd_url:
        _notify_upd(after, now, uow)


def _notify_upd(shipment: Shipment, now: datetime, uow: UnitOfWork) -> None:
    """Shipment.gs:888 `shipUpdAttach_`: storekeepers print the УПД, so a newly attached file goes to them — also
    a УПД link given already in the new shipment (OP-1: before, nobody heard of that file)."""
    items = ", ".join(f"{line.item_index} × {line.requested.normalize():f}" for line in shipment.lines)
    publish_notification(uow.outbox, notification_requested(
        key=f"shipping:{shipment.id}:upd:v{shipment.version}",
        now=now,
        title=f"УПД к отправке {shipment.label}",
        body=(
            f"Менеджер приложил УПД{f' № {shipment.upd_number}' if shipment.upd_number else ''} к отправке "
            f"{shipment.label} ({items}).\nФайл: {shipment.upd_url}"
        ),
        kind="ship",
        reference=shipment.label,
        link=shipment_place(shipment),
        audiences=(STOREKEEPER_AUDIENCE,),
    ))


def notify_dispatch_gaps(uow, project: str, items: Sequence[str], key: str, now: datetime) -> bool:
    """Склад принял КБ проекта, а данных отправки нет (владелец 14.10.2026) — менеджеру проекта, один раз на приёмку.

    Менеджер проекта — менеджер последней не отменённой отправки проекта (как трек уходит менеджеру отправки); отправок
    нет — все менеджеры проектов (`shipTrackRecipients_`). `uow` — с `addressees`, `shipments` и `outbox` в той же
    транзакции, что и приёмка."""
    card = uow.addressees.get(project) or ProjectAddressee.empty(project)
    gaps = card.dispatch_gaps()
    if not gaps:
        return False
    shipments = [item for item in uow.shipments.for_project(project) if item.status != ShipmentStatus.CANCELLED and item.manager_id]
    manager_id = max(shipments, key=lambda item: item.created_at).manager_id if shipments else None
    kbs = ", ".join(dict.fromkeys(str(item).strip() for item in items if str(item).strip()))
    return publish_notification(uow.outbox, notification_requested(
        key=f"shipping:dispatch-gaps:{key}:{project}",
        now=now,
        title=f"Нет данных отправки: проект {project}",
        body=(
            f"Приняли на склад КБ {kbs} проекта {project}, а данных отправки нет: {', '.join(gaps)}. "
            "Заполните в „Приёмке с производства“ → „Данные отправки“."
        ),
        kind="ship",
        reference=project,
        link=place("intake", q=project),
        user_ids=(manager_id,),
        audiences=() if manager_id else (PROJECT_MANAGER_AUDIENCE,),
    ))


@dataclass(frozen=True)
class AttachUpdCommand(ShipmentCommand):
    file_name: str
    content_type: str
    content: bytes


UPD_FILE_URL_PREFIX = "/api/shipping/files/"


def upd_file_url(file_id: UUID) -> str:
    return f"{UPD_FILE_URL_PREFIX}{file_id}"


def attach_upd_file(command: AttachUpdCommand, uow: UnitOfWork) -> Shipment:
    """`shipUpdAttach_`: файл кладётся в хранилище, ссылка встаёт в отправку, кладовщикам — уведомление."""
    check_upd_file(command.content, command.file_name)
    with uow:
        shipment = _packing_shipment(command.shipment_id, command.expected_version, uow)
        updated = _attach_upd(shipment, command.file_name, command.content_type, command.content, command.actor, command.now, uow)
        uow.commit()
        return updated


@dataclass(frozen=True)
class AttachCardUpdCommand:
    """Файл бумажной УПД к данным отправки проекта — отправки ещё нет; ссылку в карточку ставит её правка."""

    project: str
    file_name: str
    content_type: str
    content: bytes
    actor: Actor
    now: datetime


def store_card_upd_file(command: AttachCardUpdCommand, uow: UnitOfWork) -> StoredFile:
    """То же хранилище, что у файлов УПД отправок: файл помечен проектом, имя — как его приложили."""
    check_upd_file(command.content, command.file_name)
    project = str(command.project or "").strip()
    if not project:
        raise ShippingValidationError("Не указан проект")
    name = str(command.file_name or "").strip().replace("/", "_").replace("\\", "_")[:512] or "УПД"
    stored = StoredFile(
        id=uuid4(), shipment_id=None, project=project, file_name=name,
        content_type=stored_content_type(command.content), size=len(command.content),
        uploaded_by=command.actor.name, uploaded_at=command.now,
    )
    with uow:
        uow.files.add(stored, command.content)
        _audit(_addressee_id(project), "shipping.addressee_upd_stored", command.actor, command.now, {
            "project": project, "file_id": str(stored.id), "name": name,
        }, uow)
        uow.commit()
    return stored


def check_upd_file(content: bytes, file_name: str = "") -> None:
    if not content:
        raise ShippingValidationError("Файл не передан.")
    if len(content) > UPD_FILE_LIMIT:
        raise ShippingValidationError("Файл УПД больше 20 МБ.")
    if not is_upd_document(content):  # сначала содержимое: настоящий документ под именем «….sig» — документ
        raise ShippingValidationError(SIGNATURE_FILE if is_signature(content, file_name) else NOT_UPD_FILE)


NOT_UPD_FILE = "Это не файл УПД: нужен PDF, фото или скан (JPG, PNG) либо файл ЭДО (XML, ZIP)"
SIGNATURE_FILE = "Это файл подписи, а не УПД: приложите сам документ (PDF, XML или ZIP из ЭДО)"
FAKE_UPD_FILE = "Нельзя закрыть: приложенный файл — не УПД. Замените его на PDF, фото или файл ЭДО"


def _closed(shipment: Shipment, uow: UnitOfWork) -> Shipment:
    """Закрытие с УПД, который и правда документ (INT-04): приложенный до проверки содержимого текст или пропавший файл отправку
    не закрывают. Ссылку не на хранилище ERP (перенесённые отправки) проверить нечем — ей верим, как раньше."""
    closed = shipment.close()
    if shipment.upd_url.startswith(UPD_FILE_URL_PREFIX):
        try:
            found = uow.files.get(UUID(shipment.upd_url[len(UPD_FILE_URL_PREFIX):]))
        except ValueError:
            found = None
        if found is None or not is_upd_document(found[1]):
            raise ShippingValidationError(FAKE_UPD_FILE)
    return closed


def not_closed_why(shipment: Shipment, uow: UnitOfWork) -> str:
    """Почему отгруженная со всеми данными не закрылась: экран видит заполненные № и файл, причину знает только сервер. Файл
    читается лишь у такой отправки — остальные закрылись сами или им ещё чего-то не хватает, и это видно по полям."""
    if shipment.status != ShipmentStatus.SHIPPED:
        return ""
    try:
        shipment.close()
    except ShippingValidationError:
        return ""
    try:
        _closed(shipment, uow)
    except ShippingValidationError as error:
        return str(error)
    return ""


def _attach_upd(
    shipment: Shipment, file_name: str, content_type: str, content: bytes, actor: Actor, now: datetime, uow: UnitOfWork,
) -> Shipment:
    original = str(file_name or "").strip()
    extension = original[original.rfind("."):] if "." in original else ""
    project = shipment.lines[0].project if shipment.lines else ""
    name = " ".join(part for part in (
        "УПД", f"№ {shipment.upd_number}" if shipment.upd_number else "", shipment.pl_number or project,
    ) if part) + extension
    stored = StoredFile(
        id=uuid4(), shipment_id=shipment.id, file_name=name,
        content_type=stored_content_type(content),
        size=len(content), uploaded_by=actor.name, uploaded_at=now,
    )
    updated = shipment.attach_upd(upd_file_url(stored.id))
    uow.files.add(stored, content)
    uow.shipments.add(updated)
    _audit(shipment.id, "shipping.upd_attached", actor, now, {"file_id": str(stored.id), "name": name}, uow)
    _notify_documents(shipment, updated, now, uow)
    return _close_if_complete(updated, actor, now, uow)


def correct_shipment_history(command: HistoryCorrectionCommand, uow: UnitOfWork) -> Shipment:
    if not command.allowed:
        raise ShippingPermissionError("Исправлять историю отгрузки может только администратор")
    for value, label in ((command.reason, "причину"), (command.source, "источник")):
        if not isinstance(value, str) or not value.strip() or len(value) > 2000:
            raise ShippingValidationError(f"Укажите {label} исправления (от 1 до 2000 символов)")
    with uow:
        shipment = _shipment(command.shipment_id, command.expected_version, uow)  # уехавшую не меняет ни справочник, ни упаковка
        updated = shipment.correct_history(command.fields)
        if updated == shipment:
            return shipment
        details = {"reason": command.reason.strip(), "source": command.source.strip()}
        for prefix, item in (("before", shipment), ("after", updated)):
            details[f"{prefix}_version"] = str(item.version)
            details[f"{prefix}_inherited"] = ",".join(sorted(item.inherited))
            for key in HISTORY_CORRECTION_LIMITS:
                details[f"{prefix}_{key}"] = getattr(item, key)
        uow.shipments.add(updated)
        _audit(shipment.id, "shipping.history_corrected", command.actor, command.now, details, uow)
        updated = _close_if_complete(updated, command.actor, command.now, uow)
        uow.commit()
        return updated


def normalize_shipment_history(command: HistoryCorrectionCommand, uow: UnitOfWork) -> Shipment:
    """Правка вида данных доставки отгруженной/закрытой отправки (`address_normalize --apply`): пробелы, сокращения, кавычки.
    Как `correct_shipment_history`, но статус не трогает — закрытая остаётся закрытой, отгруженная отгруженной; в журнале
    свой тип события с прежними и новыми значениями."""
    if not command.allowed:
        raise ShippingPermissionError("Править историю отгрузки может только администратор")
    with uow:
        shipment = _shipment(command.shipment_id, command.expected_version, uow)  # уехавшую не меняет ни справочник, ни упаковка
        updated = shipment.correct_history(command.fields, respelling=True)
        if updated == shipment:
            return shipment
        details = {"reason": command.reason.strip(), "source": command.source.strip(), "status": shipment.status.value}
        for prefix, item in (("before", shipment), ("after", updated)):
            details[f"{prefix}_version"] = str(item.version)
            for key in command.fields:
                details[f"{prefix}_{key}"] = getattr(item, key)
        uow.shipments.add(updated)
        _audit(shipment.id, "shipping.history_normalized", command.actor, command.now, details, uow)
        uow.commit()
        return updated


def update_documents(command: UpdateDocumentsCommand, uow: UnitOfWork) -> Shipment:
    with uow:
        shipment = _packing_shipment(command.shipment_id, command.expected_version, uow)
        track = command.track_number
        if track is None and shipment.status == ShipmentStatus.SHIPPED:
            track = shipment.track_number
        updated = shipment.update_documents(
            upd_type=command.upd_type, upd_number=command.upd_number,
            upd_date=command.upd_date, upd_url=command.upd_url,
            track_number=track or "", card=_card(shipment, uow),
        )
        updated = _off_paper(updated, command.actor, command.now, uow)
        uow.shipments.add(updated)
        _audit(shipment.id, "shipping.documents_updated", command.actor, command.now, {}, uow)
        _notify_documents(shipment, updated, command.now, uow)
        updated = _close_if_complete(updated, command.actor, command.now, uow)
        uow.commit()
        return updated


def mark_shipped(command: ShipmentCommand, uow: UnitOfWork) -> ShippedResult:
    """`shipShipped_`: одна кнопка склада — дата отгрузки и сразу «Закрыта», если для этого всё есть.

    `ShipCommand.missing_reason` — отгрузка без данных доставки: руководитель, причина обязательна, пробелы — в аудит;
    закрывается отправка сама, когда всё внесено (`_close_if_complete`)."""
    reason = getattr(command, "missing_reason", None)
    ship_date = getattr(command, "ship_date", None)
    if reason is not None:
        if not getattr(command, "allowed_missing", False):
            raise ShippingPermissionError(SHIP_WITHOUT_DATA_DENIED)
        if not str(reason).strip():
            raise ShippingValidationError("Укажите, почему отгружаете без данных")
    if ship_date is not None and reason is None:
        raise ShippingValidationError("Дату отгрузки задают только при «Отгрузить без данных»")
    if ship_date is not None and ship_date > command.now.date():
        raise ShippingValidationError("Дата отгрузки не может быть в будущем")
    with uow:
        shipment = _packing_shipment(command.shipment_id, command.expected_version, uow, validate_delivery=True)
        result = _mark_shipped(
            shipment, command.actor, command.now, uow,
            missing_reason=None if reason is None else str(reason).strip(), day=ship_date,
        )
        uow.commit()
        return result


# КБ уехала целиком (владелец 03.12.2026: отгруженное задание не висит «Запущено»): сообщение очереди в той же
# транзакции, что отгрузка; задания цеха этой КБ закрывает `workflows/shipped_tasks.py`. Только на переходе
# «не целиком → целиком»: частичная отгрузка и отгрузка сверх уже уехавшей КБ сообщений не пишут.
GOODS_SHIPPED_OUT_TOPIC = "shipping.goods_shipped_out"


def shipped_moment(day: date | None, recorded: datetime) -> datetime:
    """Момент отгрузки: введённая дата отгрузки («Отгрузить без данных» задним числом) со временем записи; без даты
    или с датой записи — сам момент записи (координатор 04.12.2026: задание закрывается по факту отгрузки)."""
    local = recorded.astimezone(SHOP_TZ) if recorded.tzinfo is not None else recorded
    if day is None or day >= local.date():
        return recorded
    return datetime.combine(day, local.timetz())


def publish_shipped_out(
    good: FinishedGood, shipment: Shipment, actor: Actor, now: datetime, uow: UnitOfWork, *, at: datetime | None = None,
) -> None:
    """`at` — когда отправка уехала, если это не сейчас (исправление позиции в уехавшей)."""
    uow.outbox.add(OutboxMessage(
        # Версия строки ГП различает повторную отгрузку той же КБ после отката «Отгружено».
        id=uuid4(), topic=GOODS_SHIPPED_OUT_TOPIC,
        idempotency_key=f"{GOODS_SHIPPED_OUT_TOPIC}:{shipment.id}:{good.id}:v{good.version}", created_at=now,
        payload={
            "good_id": str(good.id), "project": good.project, "item_index": good.item_index,
            "shipment_id": str(shipment.id), "shipped_at": (at or shipped_moment(shipment.shipped_at, now)).isoformat(),
            "actor_id": str(actor.id), "actor_name": actor.name, "actor_department": actor.department,
        },
    ))


def _close_if_complete(shipment: Shipment, actor: Actor, now: datetime, uow: UnitOfWork) -> Shipment:
    if shipment.status != ShipmentStatus.SHIPPED:
        return shipment
    try:
        closed = _closed(shipment, uow)
    except ShippingValidationError:
        return shipment
    uow.shipments.add(closed)
    _audit(shipment.id, "shipping.closed", actor, now, {"auto": True}, uow)
    return closed


def _mark_shipped(
    shipment: Shipment, actor: Actor, now: datetime, uow: UnitOfWork, *,
    missing_reason: str | None = None, day: date | None = None,
) -> ShippedResult:
    acts = uow.goods.acts([line.finished_good_id for line in shipment.lines])
    for line in shipment.lines:
        selected = {lot.act_id for lot in line.lots}
        for act in acts.get(line.finished_good_id, ()):
            if act.id in selected or (not selected and act.net > 0):
                act.assert_released()
    gaps = shipping_gaps(shipment) if missing_reason is not None else ()
    if missing_reason is not None and no_upd_offered(shipment):
        # Владелец 18.11.2026: полный доступ с причиной разрешает «без УПД» этой же отгрузкой, без PIN.
        shipment = shipment.approve_no_upd(actor.name, now)
        _audit(shipment.id, "shipping.no_upd_approved", actor, now,
               {"via": "shipped_with_gaps", "reason": missing_reason}, uow)
    updated = shipment.mark_shipped(day or now.date(), allow_missing=missing_reason is not None)
    uow.shipments.add(updated)
    sent: dict[UUID, Decimal] = {}
    for line in updated.lines:
        if line.picked > 0:
            sent[line.finished_good_id] = sent.get(line.finished_good_id, Decimal("0")) + line.picked
    for good_id, quantity in sent.items():
        good = uow.goods.get(good_id)
        if good is None:
            raise ShippingValidationError("Позиция готовой продукции больше не существует")
        dispatched = good.dispatch(quantity)
        uow.goods.add(dispatched, _context(actor, now, shipment_id=shipment.id))
        if dispatched.shipped_out and not good.shipped_out:
            publish_shipped_out(dispatched, updated, actor, now, uow)
    _audit(shipment.id, "shipping.shipped", actor, now, {}, uow)
    if missing_reason is not None:
        _audit(shipment.id, "shipping.shipped_with_gaps", actor, now,
               {"gaps": list(gaps), "reason": missing_reason, "ship_date": (day or now.date()).isoformat()}, uow)
    updated = _close_if_complete(updated, actor, now, uow)
    why = ""
    if updated.status == ShipmentStatus.SHIPPED:
        try:
            _closed(updated, uow)
        except ShippingValidationError as error:
            why = str(error)
    return ShippedResult(shipment=updated, why=why)


def set_requested(command: SetRequestedCommand, uow: UnitOfWork) -> Shipment:
    with uow:
        shipment = _packing_shipment(command.shipment_id, command.expected_version, uow)
        updated = shipment.set_requested(command.line_id, command.quantity)
        uow.shipments.add(updated)
        _audit(shipment.id, "shipping.requested_changed", command.actor, command.now, {
            "line_id": str(command.line_id), "quantity": str(command.quantity),
        }, uow)
        uow.commit()
        return updated


def lay_out_shipment(command: LayOutCommand, uow: UnitOfWork) -> Shipment:
    """«Сформировать отгрузочные» / «Перевыпустить» (`portalShipDocs`): короба и примечания для ТК.

    Документов ещё нет — переход в «Упакована» с номерами PL/DN; есть — номера сохраняются.
    """
    with uow:
        shipment = _packing_shipment(command.shipment_id, command.expected_version, uow, validate_delivery=True)
        boxes = check_boxes(packed_by_index(shipment.lines), list(command.boxes), shipment.boxes)
        updated = shipment.lay_out(boxes, command.tk_note)
        uow.shipments.add(updated)
        _audit(shipment.id, "shipping.boxes_laid_out", command.actor, command.now, {"places": len(boxes)}, uow)
        if not updated.pl_number:
            updated = _pack(updated, command.actor, command.now, uow)
        uow.commit()
        return updated


def pack_project(command: PackProjectCommand, uow: UnitOfWork) -> Shipment:
    """`shipPackProject_`: отмеченное количество, не больше остатка ГП, адресат — из карточки проекта."""
    project = str(command.project or "").strip()
    with uow:
        uow.lock_projects([project])
        limits = _packing_limits(uow, project)
        goods = {good.id: good for good in uow.goods.for_project(project)}
        if not goods:
            raise ShippingValidationError(f"У проекта {project} нет строк готовой продукции.")
        if not command.lines or len({line.good_id for line in command.lines}) != len(command.lines):
            raise ShippingValidationError("Выберите КБ с количеством без повторов")
        for requested in command.lines:
            if requested.good_id not in goods:
                raise ShippingValidationError("Позиция не относится к проекту")
            good = goods[requested.good_id]
            allowed = limits.get(good.item_index, Decimal("0"))
            require_whole(good.unit, requested.quantity, good.item_index, closing=(good.remaining,))
            if requested.quantity <= 0 or requested.quantity > min(good.remaining, allowed):
                raise ShippingValidationError(f"{good.item_index}: количество превышает остаток или разрешение упаковки")
        customer = next(iter(goods.values())).customer
        shipment = _create_shipment(CreateShipmentCommand(
            customer=customer, receiver="", receiver_fallback=project,
            shipping_point="", contact="", phone="",
            terms=None, carrier="", deadline=None, upd_type=None, upd_number="", upd_date=None, upd_url="",
            note="", lines=command.lines, actor=command.actor, now=command.now, no_docs=True, confirm_beyond_order=True,
        ), uow)
        uow.commit()
        return shipment


@dataclass(frozen=True)
class ProjectShipLine:
    good_id: UUID
    version: int
    quantity: Decimal
    grn: str = ""


@dataclass(frozen=True)
class UpdUpload:
    file_name: str
    content_type: str
    content: bytes


@dataclass(frozen=True)
class ProjectShipCommand:
    """«Отгрузить» / «Упаковать, отгрузить позже» в карточке проекта — одной транзакцией.

    Карточка адресата (если правлена), отправка, файл УПД и, при `ship`, отгрузка с автозакрытием либо
    записываются все, либо ничего. `as_manager` — у пользователя «Отгрузка» на правку: только он правит карточку проекта
    и поднимает лимит упаковки. Срок и № УПД вносит и кладовщик; PL выдаётся сразу обоим — отправка «Упакована».
    """

    idempotency_key: str
    project: str
    lines: tuple[ProjectShipLine, ...]
    addressee_version: int
    addressee_fields: dict
    deadline: date | None
    upd_number: str
    upd_date: date | None
    upd_file: UpdUpload | None
    ship: bool
    as_manager: bool
    actor: Actor
    now: datetime
    # «Куда упаковать» (владелец 03.12.2026): открытая отправка проекта с той же доставкой и её версия; пусто — новая.
    shipment_id: UUID | None = None
    shipment_version: int | None = None
    confirm_beyond_order: bool = False


@dataclass(frozen=True)
class ProjectShipResult:
    shipment: Shipment
    why: str
    replayed: bool = False
    # Упаковано в существующую отправку; `reissued` — у неё уже были PL/DN: состав изменился, их перепечатывают.
    added: bool = False
    reissued: bool = False
    # У отправки уже был УПД (№, файл или «без УПД»): его состав теперь должен включать и новые КБ.
    warning: str = ""


# Отправка «Отгрузить» получает id из ключа повтора: первичный ключ сам не даст завести её дважды.
PROJECT_SHIP_NAMESPACE = uuid5(NAMESPACE_URL, "erp-next:shipping:project-ship")


def project_ship_id(idempotency_key: str) -> UUID:
    return uuid5(PROJECT_SHIP_NAMESPACE, idempotency_key)


def project_ship_fingerprint(command: ProjectShipCommand) -> str:
    """Отпечаток тела запроса: тот же ключ с другим телом — отказ, а не чужой результат."""
    body = {
        "actor": str(command.actor.id), "project": str(command.project or "").strip(),
        # ГРН — только когда выбран явно: отпечатки прежних запросов не меняются.
        "lines": [[str(line.good_id), line.version, format(Decimal(line.quantity).normalize(), "f"),
                   *([line.grn.strip()] if line.grn.strip() else [])] for line in command.lines],
        "addressee_version": command.addressee_version,
        "addressee": {key: command.addressee_fields[key] for key in sorted(command.addressee_fields)},
        "deadline": command.deadline.isoformat() if command.deadline else None,
        "upd_number": str(command.upd_number or "").strip(),
        "upd_date": command.upd_date.isoformat() if command.upd_date else None,
        "upd_file": None if command.upd_file is None else [
            command.upd_file.file_name, command.upd_file.content_type, sha256(command.upd_file.content).hexdigest(),
        ],
        "ship": command.ship, "as_manager": command.as_manager,
        # Цель — только когда выбрана: отпечатки прежних запросов не меняются.
        **({"into": [str(command.shipment_id), command.shipment_version]} if command.shipment_id is not None else {}),
    }
    return sha256(json.dumps(body, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _replayed(shipment: Shipment, uow: UnitOfWork) -> ProjectShipResult:
    why = ""
    if shipment.status == ShipmentStatus.SHIPPED:
        try:
            _closed(shipment, uow)
        except ShippingValidationError as error:
            why = str(error)
    return ProjectShipResult(shipment=shipment, why=why, replayed=True)


def ship_project(command: ProjectShipCommand, uow: UnitOfWork) -> ProjectShipResult:
    key = str(command.idempotency_key or "").strip()
    if not key:
        raise ShippingValidationError("Не передан ключ повтора (Idempotency-Key)")
    project = str(command.project or "").strip()
    if not project:
        raise ShippingValidationError("Не указан проект")
    if command.upd_file is not None:
        check_upd_file(command.upd_file.content, command.upd_file.file_name)
    if not command.as_manager and command.addressee_fields:
        raise ShippingPermissionError("Карточку проекта заполняет менеджер (раздел «Отгрузка»)")
    into = command.shipment_id
    if into is not None and (command.ship or command.upd_file is not None or str(command.upd_number or "").strip()
                             or command.deadline is not None):
        raise ShippingValidationError(
            "В существующую отправку только упаковывают: срок, УПД и отгрузка вносятся в её данные")
    if into is not None and command.shipment_version is None:
        raise ShippingValidationError("Не передана версия отправки, в которую упаковывают")
    fingerprint = project_ship_fingerprint(command)
    shipment_id = project_ship_id(key)
    with uow:
        if into is None:
            uow.lock_projects([project])
        else:
            # Отправка может быть общей для нескольких проектов: все её проекты блокируются вместе.
            found = uow.shipments.get(into)
            if found is None:
                raise KeyError(f"Shipment not found: {into}")
            uow.lock_projects([project, *(line.project for line in found.lines)])
        existing = uow.shipments.get(shipment_id)
        added = uow.shipments.event_details(pack_into_event_id(key))
        if existing is not None or added is not None:
            details = uow.shipments.created_details(shipment_id) if existing is not None else added
            if (details or {}).get("fingerprint") != fingerprint:
                raise ConcurrentShippingUpdate("Этот ключ повтора уже использован для другой отгрузки — обновите страницу")
            if existing is not None:
                return _replayed(existing, uow)
            target = uow.shipments.get(UUID(added["shipment_id"]))
            if target is None:
                raise KeyError(f"Shipment not found: {added['shipment_id']}")
            return replace(_replayed(target, uow), added=True, reissued=bool(added.get("reissue")),
                           warning=str(added.get("warning") or ""))

        said: tuple[str, ...] = ()
        # Всё проверяется до первой записи: версия КБ, проект, остаток, версия карточки.
        if not command.lines:
            raise ShippingValidationError("Не выбрано ни одной позиции с количеством")
        if len({line.good_id for line in command.lines}) != len(command.lines):
            raise ShippingValidationError("Позиция готовой продукции указана дважды")
        requested: list[RequestedGood] = []
        wanted: list[tuple[FinishedGood, Decimal]] = []
        for line in command.lines:
            good = _good(line.good_id, line.version, uow)
            if normalize_project_number(good.project) != normalize_project_number(project):
                raise ShippingValidationError(f"{good.item_index} не относится к проекту {project}")
            quantity = Decimal(line.quantity)
            if not quantity > 0:
                raise ShippingValidationError(f"{good.item_index}: количество должно быть больше нуля")
            require_whole(good.unit, quantity, good.item_index, closing=(good.remaining,))
            wanted.append((good, quantity))
            requested.append(RequestedGood(good_id=good.id, quantity=quantity, grn=line.grn))
        check_beyond_order(uow, wanted, command.confirm_beyond_order, exclude=command.shipment_id)
        for good, quantity in wanted:
            if quantity > good.remaining:
                raise ConcurrentShippingUpdate(f"{good.item_index}: на складе ГП только {format(good.remaining.normalize(), 'f')} {good.unit}")
        current = uow.addressees.get(project) or ProjectAddressee.empty(project)
        if current.version != command.addressee_version:
            raise ConcurrentShippingUpdate("Адресат проекта изменился после загрузки формы")

        if command.addressee_fields:
            proposed = current.edit(*chosen_records(
                uow, command.addressee_fields, current, project, project_customer_name(uow, project), current.receiver)[:2])
            _resolve_destinations(
                [ShipmentLine.create(uow.goods.get(line.good_id), line.quantity) for line in requested], uow,
                cards={normalize_project_number(project): proposed},
            )
            _, _, said = _set_project_addressee(SetProjectAddresseeCommand(
                project=project, fields=command.addressee_fields, expected_version=command.addressee_version,
                actor=command.actor, now=command.now,
            ), uow)
            if into is not None and found.version == command.shipment_version and any(command.addressee_fields.get(key) for key in ID_FIELDS):
                # Отправку, в которую упаковывают, только что зафиксировали сами: сверка версии с экраном уже пройдена.
                command = replace(command, shipment_version=uow.shipments.get(into).version)
        customer = next((good.customer for good in uow.goods.for_project(project) if good.customer), "")
        if into is not None:
            result = _pack_into(command, project, tuple(requested), customer, key, fingerprint, uow)
            uow.commit()
            return replace(result, warning=". ".join(filter(None, (result.warning, *said))))
        # New consignments freeze the resolved KB/project destination at creation.
        shipment = _create_shipment(CreateShipmentCommand(
            customer=customer, receiver="", receiver_fallback=project,
            shipping_point="", contact="", phone="", terms=None, carrier="", upd_type=None,
            deadline=command.deadline,
            upd_number=command.upd_number.strip(),
            upd_date=command.upd_date if command.upd_number.strip() else None,
            upd_url="", note="", lines=tuple(requested), actor=command.actor, now=command.now,
            # PL выдаётся сразу и кладовщику (владелец 27.11): отправка уходит в «Упакована», как у менеджера.
            # Отправка редактора («Отгрузка» или «Отгрузка — склад») — решение упаковывать: поднимает лимит КБ (владелец 27.11).
            no_docs=False, grant_pack=True, confirm_beyond_order=True,  # уже сверено выше
        ), uow, shipment_id=shipment_id, details={"idempotency_key": key, "fingerprint": fingerprint, "project": project})
        if command.upd_file is not None:
            shipment = _attach_upd(
                shipment, command.upd_file.file_name, command.upd_file.content_type, command.upd_file.content,
                command.actor, command.now, uow,
            )
        why = ""
        if command.ship:
            shipped = _mark_shipped(shipment, command.actor, command.now, uow)
            shipment, why = shipped.shipment, shipped.why
        uow.commit()
        return ProjectShipResult(shipment=shipment, why=why, warning=". ".join(said))


PIECES_ADDED = "shipping.pieces_added"
MERGED_IN = "shipping.merged_in"
MERGED_AWAY = "shipping.merged"


def pack_into_event_id(idempotency_key: str) -> UUID:
    """Событие «упаковано в отправку» получает id из ключа повтора: первичный ключ журнала не даст записать его дважды."""
    return uuid5(PROJECT_SHIP_NAMESPACE, f"pack-into:{idempotency_key}")


def _pack_into(
    command: ProjectShipCommand, project: str, requested: tuple[RequestedGood, ...], customer: str, key: str,
    fingerprint: str, uow: UnitOfWork,
) -> ProjectShipResult:
    """Упаковка в открытую отправку проекта (владелец 03.12.2026: «одним лотом отправляем — так не должно быть»
    [двух PL]). Без фиксации; вызывающий уже заблокировал проекты отправки, проверил КБ, остатки и карточку.

    Строки добавляются (или растёт «Заказано» строки той же КБ), набирается ровно выбранное по тем же правилам, что у
    новой отправки (лимит упаковки поднимается отправкой редактора, акты по FIFO или выбранный ГРН); не хватило — отказ
    всей операции. Затем «Упакована» с прежними номерами PL/DN (нет — выдаются), новые штуки — новым местом в конец
    мест, событие журнала с ключом повтора. PL/DN печатаются из текущей отправки, поэтому перепечатанные уже содержат
    добавленное (`reissued`)."""
    target = _packing_shipment(command.shipment_id, command.shipment_version, uow, validate_delivery=True)
    label = target.pl_number or target.label
    if not any(normalize_project_number(line.project) == normalize_project_number(project) for line in target.lines):
        raise ShippingValidationError(f"{label} — отправка другого проекта: упакуйте новой отправкой")
    if target.status not in ACTIVE_SHIPMENT_STATUSES:
        raise ShippingValidationError(f"{label}: отправка {target.status.value.lower()} — упакуйте новой отправкой")
    goods: list[tuple[FinishedGood, Decimal]] = []
    for item in requested:
        good = uow.goods.get(item.good_id)
        if good is None:
            raise KeyError(f"Finished good not found: {item.good_id}")
        goods.append((good, Decimal(item.quantity)))
    delivery, records = _resolve_delivery([ShipmentLine.create(good, quantity) for good, quantity in goods], uow, {},
                                          customer, receiver_fallback=project)
    grown = target.add_pieces(goods, delivery, *shipment_records(uow, records, delivery, project, customer))
    uow.shipments.add(grown)
    raised = _raise_for_request(grown, command.actor, command.now, uow)
    picked, taken = _pick(grown, command.actor, command.now, uow, {item.good_id: item.grn for item in requested},
                          only={good.id: quantity for good, quantity in goods})
    for good, quantity in goods:
        got = taken.get(good.id, Decimal("0"))
        if got != quantity:
            raise ShippingValidationError(
                f"{good.item_index}: свободно к упаковке только {_plain(got)} {good.unit} из {_plain(quantity)} — "
                "уменьшите количество")
    # Перевыпускается только то, что было: DN — если он у отправки был (без PL отправку упаковывают с PL, как новую).
    packed = _pack(picked, command.actor, command.now, uow, with_dn=bool(target.dn_number))
    added: dict[str, Decimal] = {}
    for good, quantity in goods:
        added[good.item_index] = added.get(good.item_index, Decimal("0")) + quantity
    shipment = packed.lay_out(boxes_with_added(target, added), packed.tk_note)
    uow.shipments.add(shipment)
    reissued = bool(target.pl_number or target.dn_number)
    warning = (f"Проверьте {upd_text(target)} — в нём должны быть и новые КБ ({', '.join(added)})"
               if upd_identity(target) != ("", "", False) else "")
    uow.audit.add(AuditEvent(
        id=pack_into_event_id(key), aggregate_id=target.id, event_type=PIECES_ADDED, actor=command.actor,
        occurred_at=command.now, details={
            "idempotency_key": key, "fingerprint": fingerprint, "project": project, "shipment_id": str(target.id),
            "lines": [[str(good.id), good.item_index, _plain(quantity)] for good, quantity in goods],
            "goods": [str(good.id) for good, _ in goods], **({"warning": warning} if warning else {}),
            "status_before": target.status.value, "pl": shipment.pl_number, "dn": shipment.dn_number,
            "reissue": reissued, "places": len(shipment.boxes), **({"pack_raised": raised} if raised else {}),
            **taken_from_card(uow, grown, target),
        },
    ))
    return ProjectShipResult(shipment=shipment, why="", added=True, reissued=reissued, warning=warning)


@dataclass(frozen=True)
class MergeShipmentsCommand(ShipmentCommand):
    """«Объединить с PL…»: отправка `shipment_id` переходит в `into_id`; версии обеих — с экрана."""
    into_id: UUID
    into_version: int


def _picked_by_good(shipments: Sequence[Shipment]) -> dict[UUID, Decimal]:
    totals: dict[UUID, Decimal] = {}
    for shipment in shipments:
        for line in shipment.lines:
            totals[line.finished_good_id] = totals.get(line.finished_good_id, Decimal("0")) + line.picked
    return {good_id: amount for good_id, amount in totals.items() if amount}


def _lots_by_source(shipments: Sequence[Shipment]) -> dict[tuple, Decimal]:
    totals: dict[tuple, Decimal] = {}
    for shipment in shipments:
        for line in shipment.lines:
            for lot in line.lots:
                key = (line.finished_good_id, lot.grn, lot.act_id, lot.transfer_id)
                totals[key] = totals.get(key, Decimal("0")) + lot.quantity
    return totals


def merge_shipments(command: MergeShipmentsCommand, uow: UnitOfWork) -> Shipment:
    """Объединение двух открытых отправок одного проекта с одной доставкой (владелец 03.12.2026): строки, партии ГРН и
    места переходят в `into_id`, исходная — «Отменена» с пометкой «Объединена с …». Склад ГП не двигается: штуки остаются
    упакованными, набранное каждой КБ и штуки каждой партии по двум отправкам до и после равны (сверяется перед
    записью). Подъём лимита упаковки исходной переходит к итоговой (вернётся при её отмене)."""
    with uow:
        source, target = uow.shipments.get(command.shipment_id), uow.shipments.get(command.into_id)
        if source is None:
            raise KeyError(f"Shipment not found: {command.shipment_id}")
        if target is None:
            raise KeyError(f"Shipment not found: {command.into_id}")
        uow.lock_projects([line.project for line in (*source.lines, *target.lines)])
        source = _shipment(command.shipment_id, command.expected_version, uow)
        target = _shipment(command.into_id, command.into_version, uow)
        projects = {normalize_project_number(line.project) for line in source.lines}
        if not projects or projects != {normalize_project_number(line.project) for line in target.lines}:
            raise ShippingValidationError("Объединить можно только отправки одного проекта")
        merged, emptied = target.absorb(source)
        if _picked_by_good((merged, emptied)) != _picked_by_good((source, target)) \
                or _lots_by_source((merged, emptied)) != _lots_by_source((source, target)):
            raise ShippingValidationError("Объединение изменило бы набранное — отменено")
        merged = _off_paper(merged, command.actor, command.now, uow)
        raised = uow.shipments.pack_raises(source.id)
        uow.shipments.add(emptied)
        uow.shipments.add(merged)
        moved = [[line.item_index, _plain(line.picked)] for line in source.lines if line.picked > 0]
        _audit(merged.id, MERGED_IN, command.actor, command.now, {
            "from": source.pl_number or source.number, "from_id": str(source.id), "lines": moved,
            "goods": sorted({str(line.finished_good_id) for line in source.lines if line.picked > 0}),
            "pl": merged.pl_number, "dn": merged.dn_number, "reissue": bool(merged.pl_number or merged.dn_number),
            **({"pack_raised": raised} if raised else {}),
        }, uow)
        _audit(source.id, MERGED_AWAY, command.actor, command.now, {
            "into": merged.pl_number or merged.number, "into_id": str(merged.id), "lines": moved,
        }, uow)
        uow.commit()
        return merged


def close_shipment(command: ShipmentCommand, uow: UnitOfWork) -> Shipment:
    with uow:
        shipment = _packing_shipment(command.shipment_id, command.expected_version, uow)
        updated = _closed(shipment, uow)
        uow.shipments.add(updated)
        _audit(shipment.id, "shipping.closed", command.actor, command.now, {}, uow)
        uow.commit()
        return updated


def cancel_shipment(command: ShipmentCommand, uow: UnitOfWork) -> Shipment:
    with uow:
        shipment = _packing_shipment(command.shipment_id, command.expected_version, uow)
        updated, released = shipment.cancel()
        _return_raised(shipment, command.actor, command.now, uow)
        for good_id, quantity in released.items():
            good = uow.goods.get(good_id)
            if good is None:
                raise ShippingValidationError("Позиция готовой продукции больше не существует")
            uow.goods.add(good.put_back(quantity), _context(command.actor, command.now, shipment_id=shipment.id))
        uow.shipments.add(updated)
        _audit(shipment.id, "shipping.cancelled", command.actor, command.now, {}, uow)
        uow.commit()
        return updated


@dataclass(frozen=True)
class ApproveNoUpdCommand(ShipmentCommand):
    """Разрешение «отгрузить без УПД»: кто разрешил (PIN и право проверены в workflows/ship_no_upd.py)."""
    approver_id: UUID
    approver_name: str


def check_no_upd(command: ShipmentCommand, uow: UnitOfWork) -> Shipment:
    """Можно ли разрешать (версия формы, статус, ещё не разрешено) — до того, как тратить попытку PIN."""
    with uow:
        shipment = _packing_shipment(command.shipment_id, command.expected_version, uow)
    shipment.approve_no_upd(command.actor.name or "проверка", command.now)
    return shipment


def approve_no_upd(command: ApproveNoUpdCommand, uow: UnitOfWork) -> Shipment:
    with uow:
        shipment = _packing_shipment(command.shipment_id, command.expected_version, uow)
        updated = shipment.approve_no_upd(command.approver_name, command.now)
        uow.shipments.add(updated)
        _audit(shipment.id, "shipping.no_upd_approved", command.actor, command.now, {
            "approver_id": str(command.approver_id), "approver": command.approver_name,
        }, uow)
        uow.commit()
        return updated


SHIP_WITHOUT_DATA_DENIED = "Отгрузить без данных может только руководитель (администратор)"
ROLLBACK_SHIPPED_DENIED = "Откатить «Отгружено» может только руководитель (администратор)"


def _back_to_work(shipment: Shipment, actor: Actor, now: datetime, uow: UnitOfWork) -> Shipment:
    """Отправка снова в работе, а запись справочника с тех пор исправили: ссылка снята, текст остаётся вписанным. Без снимка её
    пустое печать берёт из карточки — сначала снимок. Карточку заказчика объединили с другой — ссылка переходит на запись остающейся:
    дальше её правка до отправки доходит."""
    moved = without_stale_records(uow, at_kept_card(uow, shipment))
    if moved == shipment:
        return shipment
    updated = moved
    if any(getattr(shipment, key) is not None and getattr(moved, key) is None for key in KINDS):
        base = shipment if shipment.delivery_snapshot_at is not None else replace(shipment.frozen(_card(shipment, uow), now), version=shipment.version)
        updated = without_stale_records(uow, at_kept_card(uow, base))
        audit_frozen(shipment, updated, _record_text(shipment, uow), actor, now, uow)
    if updated.customer_id is not None and updated.customer_id != shipment.customer_id:
        _audit(shipment.id, "shipping.head_customer_merged", actor, now, {
            "project": shipment.lines[0].project if shipment.lines else "", "customer": uow.customers.customer(updated.customer_id).name,
            "moved_from": uow.customers.customer(shipment.customer_id).name, **moved_to_kept(uow, shipment, updated)}, uow)
    return updated


def _off_paper(shipment: Shipment, actor: Actor, now: datetime, uow: UnitOfWork) -> Shipment:
    """Отправка больше не бумага, но никуда не уезжала (стёрли трек, взяла доставку у упакованной): меняется, только если карточку её
    заказчика объединили с другой."""
    return shipment if shipment.holds_text or at_kept_card(uow, shipment) == shipment else _back_to_work(shipment, actor, now, uow)


def _record_text(shipment: Shipment, uow: UnitOfWork) -> dict[str, object]:
    """Что стоит сейчас в записях справочника, на которые ссылается отправка."""
    address = uow.customers.record_by_id("address", shipment.address_id) if shipment.address_id else None
    contact = uow.customers.record_by_id("contact", shipment.contact_id) if shipment.contact_id else None
    return {**({"shipping_point": address.text} if address is not None else {}),
            **({"contact": contact.person, "phone": contact.phone} if contact is not None else {})}


def rollback_shipped(command: RollbackShippedCommand, uow: UnitOfWork) -> Shipment:
    """Откат «Отгружено» (ошибочно нажали «Отгрузить»): отправка снова «Упакована», её штуки по КБ — из «Отгружено» в
    «Упаковано» ходами отката с причиной. Только руководитель; возврат от заказчика — не это (вне регистра)."""
    if not command.allowed:
        raise ShippingPermissionError(ROLLBACK_SHIPPED_DENIED)
    reason = str(command.reason or "").strip()
    if not reason:
        raise ShippingValidationError("Укажите причину отката")
    with uow:
        shipment = _packing_shipment(command.shipment_id, command.expected_version, uow)
        updated = _back_to_work(shipment.unship(), command.actor, command.now, uow)
        back: dict[UUID, Decimal] = {}
        for line in shipment.lines:
            if line.picked > 0:
                back[line.finished_good_id] = back.get(line.finished_good_id, Decimal("0")) + line.picked
        for good_id, quantity in back.items():
            good = uow.goods.get(good_id)
            if good is None:
                raise ShippingValidationError("Позиция готовой продукции больше не существует")
            uow.goods.add(good.undispatch(quantity), _context(
                command.actor, command.now, shipment_id=shipment.id, reason=reason, correction=True,
            ))
        uow.shipments.add(updated)
        _audit(shipment.id, "shipping.ship_rolled_back", command.actor, command.now, {
            "reason": reason, "from": shipment.status.value, "to": updated.status.value,
            **({"no_upd_approval_cleared": shipment.no_upd_approved_by} if shipment.no_upd_approved_by else {}),
            "quantities": {str(key): _plain(value) for key, value in back.items()},
        }, uow)
        uow.commit()
        return updated


ROLLBACK_ACCEPTANCE_DENIED = "Откатить приёмку может только руководитель (администратор)"
ROLLBACK_ACCEPTANCE_NAMESPACE = uuid5(NAMESPACE_URL, "erp-next:shipping:rollback-acceptance")


@dataclass(frozen=True)
class RollbackAcceptanceCommand:
    """«Откатить приёмку» акта (ГРН): все его штуки, ещё числящиеся принятыми, — снова «В производстве». Только
    руководитель, с причиной; ключ повтора делает повтор той же команды безвредным."""

    grn: str
    reason: str
    allowed: bool
    idempotency_key: str
    actor: Actor
    now: datetime


@dataclass(frozen=True)
class RollbackAcceptanceResult:
    good: FinishedGood
    grn: str
    quantity: Decimal
    replayed: bool = False


MISRECEIPT_ACT_ROLLBACK = ("Это акт перевода ошибочного прихода в ГП — откатывается он «Отменить перевод» в окне «В готовую "
                           "продукцию…» карточки партии на складе (списанная целиком — с отметкой «показывать нулевые»): "
                           "штуки вернутся на партии")


def roll_back_act(uow, good: FinishedGood, acts: Sequence[AcceptanceAct], index: int, *, reason: str, actor: Actor,
                  now: datetime, seed: UUID) -> FinishedGood:
    """Ход «Принято складом → В производстве» на все штуки акта `acts[index]` (его `net`) без фиксации; проекты КБ
    вызывающий уже заблокировал (`lock_projects`). Отказ (ShippingConflict): акт уже откачен, после него есть
    неоткаченный акт, его штуки набраны / упакованы / уехали или на складе их уже меньше."""
    act = acts[index]
    if act.net <= 0:
        raise ShippingConflict(f"Приёмка по {act.grn} уже откачена")
    later = next((item for item in acts[index + 1:] if item.net > 0), None)
    if later is not None:
        raise ShippingConflict(
            f"После {act.grn} есть приёмка {later.grn} ({_plain(later.net)} {good.unit}) — сначала откатите её"
        )
    taken = uow.shipments.taken_from_acts([act.id]).get(act.id, Decimal("0"))
    if taken > 0 or act.net > good.remaining:
        raise ShippingConflict(
            f"{act.grn}: штуки уже набраны в отправку, упакованы или отгружены — сначала верните их на склад"
        )
    updated = good.unaccept(act.net)
    uow.goods.add(updated, _context(actor, now, reason=reason, correction=True, id_seed=seed))
    return updated


def rollback_acceptance(command: RollbackAcceptanceCommand, uow: UnitOfWork) -> RollbackAcceptanceResult:
    """Откат ошибочной приёмки (20.11: 708К. КБ20 приняли 14 «вне заданий» при одной сданной — откатывали скриптом).

    Акт откатывается целиком (его `net`): ход отката «Принято складом → В производстве» через журнал ГП, как у
    «Откатить отгрузку»; `roll_back_acts` снимает откат с самого нового акта, поэтому откатывают начиная с последнего
    акта КБ. Отказ (409): акт уже откачен, после него есть неоткаченный акт, штуки акта набраны / упакованы / уехали
    или на складе их уже меньше. Повтор с тем же ключом ничего не пишет и возвращает сделанное."""
    if not command.allowed:
        raise ShippingPermissionError(ROLLBACK_ACCEPTANCE_DENIED)
    reason = str(command.reason or "").strip()
    if not reason:
        raise ShippingValidationError("Укажите причину отката приёмки")
    key = str(command.idempotency_key or "").strip()
    if not key:
        raise ShippingValidationError("Не передан ключ повтора (Idempotency-Key)")
    grn = str(command.grn or "").strip()
    # Ключ, акт и причина задают id хода: тот же ключ с другой причиной — уже не повтор, а новый откат (409, акт откачен).
    seed = uuid5(ROLLBACK_ACCEPTANCE_NAMESPACE, f"{key}|{grn}|{reason}")
    with uow:
        good_id = uow.goods.act_owner(grn)
        if good_id is None:
            raise KeyError(f"Акт приёмки {grn} не найден")
        found = uow.goods.get(good_id)
        if found is None:
            raise KeyError(f"Finished good not found: {good_id}")
        uow.lock_projects([found.project])
        good = uow.goods.get(good_id)  # после блокировки проекта: упаковка могла успеть взять штуки
        acts = uow.goods.acts([good.id]).get(good.id, ())
        index = next((number for number, act in enumerate(acts) if act.grn == grn), None)
        if index is None:
            raise KeyError(f"Акт приёмки {grn} не найден")
        act = acts[index]
        move_id = uuid5(seed, f"{good.id}:{MoveKind.CORRECTION.value}:{GoodsState.ACCEPTED.value}")
        if uow.goods.move_exists(move_id):
            return RollbackAcceptanceResult(good=good, grn=act.grn, quantity=act.rolled_back, replayed=True)
        misreceipt = getattr(uow.goods, "misreceipt_of_act", None)
        if act.net > 0 and callable(misreceipt) and misreceipt(act.id) is not None:
            raise ShippingConflict(MISRECEIPT_ACT_ROLLBACK)
        updated = roll_back_act(uow, good, acts, index, reason=reason, actor=command.actor, now=command.now, seed=seed)
        uow.audit.add(AuditEvent(
            id=uuid5(seed, "accept-rolled-back"), aggregate_id=good.id, event_type="shipping.accept_rolled_back",
            actor=command.actor, occurred_at=command.now, details={
                "grn": act.grn, "act_id": str(act.id), "project": good.project, "item_index": good.item_index,
                "quantity": _plain(act.net), "act_quantity": _plain(act.quantity), "reason": reason,
                "idempotency_key": key,
            },
        ))
        uow.commit()
        return RollbackAcceptanceResult(good=updated, grn=act.grn, quantity=act.net)
