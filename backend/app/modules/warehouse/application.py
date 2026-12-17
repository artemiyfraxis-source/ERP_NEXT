"""Transactional warehouse lot accounting."""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field, replace
from contextlib import ExitStack
from datetime import date, datetime, time, timedelta
from decimal import Decimal, DecimalException
from typing import Mapping, Protocol, Sequence
from uuid import UUID, uuid4

from app.shared.article_maker import split_article_maker, split_extras, with_extras
from app.shared.clock import MOSCOW
from app.shared.events import AuditEvent, OutboxMessage
from app.shared.identity import Actor
from app.shared.unit_mass import mass_per_unit, parse_number
from app.shared.units import unit_key
from app.shared.warehouse_location import (
    current_rack_layout,
    existing_shelf,
    next_free_number,
    places_on_shelf,
    remap_storage_location,
    storage_location_fits,
    storage_location_has_slot,
)

from .domain import (
    LOT_ROW_QUANTITIES,
    WAREHOUSES,
    StockLot,
    WarehouseReceipt,
    WarehouseValidationError,
    WriteOffEntry,
    lot_row_changes,
    normalize_location,
    normalize_location_as_is,
    normalize_location_code,
)
from .item_types import canonical_item_type
from .grn import NO_QC_CATEGORIES, OLD_QUALITY_BASIS, GrnCategory, GrnContext, GrnRequest, fingerprint_body
from .acceptance import (
    allocator_in, check_owner, claim_quick_acceptance, lot_by_grn, lot_for_identity, quick_result, quick_result_id,
)
from .journal import WRITEOFF_KIND_LABELS, event_text
from .rack_layout_save import rack_layout_held
from .scan import lot_matches, parse_scan, place_matches
from .stock_export import LegacyStockRow, LegacyWriteOffRow, parse_quantity


SYSTEM_ACTOR = Actor(id=UUID(int=0), name="ERP Integration", department="System")
LEGACY_IMPORT_ACTOR = Actor(
    id=UUID("00000000-0000-0000-0000-000000000019"), name="SUPPLYMAP import", department="System"
)
_OLD_GRN = re.compile(r"^OLD\.(\d{2})\.(\d{7})$")


class WarehouseRepository(Protocol):
    def get(self, lot_id: UUID) -> StockLot | None: ...
    def by_key(self, warehouse: str, grn: str, package: str) -> StockLot | None: ...
    def list(
        self,
        limit: int = 200,
        after_id: UUID | None = None,
        query: str = "",
        warehouse: str | None = None,
        include_zero: bool = False,
    ) -> Sequence[StockLot]: ...
    def count(
        self,
        query: str = "",
        warehouse: str | None = None,
        include_zero: bool = False,
    ) -> int: ...
    def filtered(
        self,
        query: str = "",
        warehouse: str | None = None,
        include_zero: bool = False,
    ) -> Sequence[StockLot]: ...
    def at_location(self, warehouse: str, storage_location: str) -> Sequence[StockLot]: ...
    def occupied_locations(self, warehouse: str) -> Sequence[str]: ...
    def reserve_manual_numbers(self, year: int, count: int) -> int: ...
    def ensure_manual_number(self, year: int, number: int) -> int: ...
    def every(self) -> Sequence[StockLot]: ...
    def audit_trail(self, lot_id: UUID) -> list[tuple[str, dict]]: ...
    def add(self, lot: StockLot) -> None: ...


class OutboxRepository(Protocol):
    def add(self, message: OutboxMessage) -> None: ...
    def by_idempotency_key(self, idempotency_key: str) -> OutboxMessage | None: ...
    def next_unpublished(self, topic: str, now: datetime) -> OutboxMessage | None: ...
    def mark_published(self, message_id: UUID, published_at: datetime) -> None: ...
    def mark_failed(self, message_id: UUID, failed_at: datetime, error: str) -> None: ...


class AppendOnlyRepository(Protocol):
    def add(self, item) -> None: ...


class UnitOfWork(Protocol):
    warehouse: WarehouseRepository
    writeoffs: AppendOnlyRepository  # the СПИСАНИЕ journal (SK-13)
    audit: AppendOnlyRepository
    outbox: OutboxRepository

    def __enter__(self): ...
    def __exit__(self, exc_type, exc, traceback): ...
    def commit(self) -> None: ...


class PoisonWarehouseMessage(RuntimeError):
    def __init__(self, message_id: UUID, reason: str):
        super().__init__(reason)
        self.message_id = message_id


class ConcurrentWarehouseUpdate(RuntimeError):
    pass


@dataclass(frozen=True)
class WriteOffCommand:
    lot_id: UUID
    expected_version: int
    quantity: Decimal
    purpose: str  # НАЗНАЧЕНИЕ: project number or the responsible person's surname
    reason: str  # ОСНОВАНИЕ: the class of the expense; empty means «Выдача»
    actor: Actor
    now: datetime
    entry_date: date | None = None  # ДАТА строки СПИСАНИЯ (Writeoff.html), None — сегодня
    writeoff_id: UUID = field(default_factory=uuid4)
    # The movement's key in the СПИСАНИЕ journal (UNIQUE there): a workflow's write-off that must happen once
    # («manual-job:{job}:{lot}»). Internal workflow capability; never accepted by the stock API.
    source_key: str | None = None


@dataclass(frozen=True)
class ReturnWriteOffCommand:
    lot_id: UUID
    expected_version: int
    quantity: Decimal
    source: str  # «откуда»: project number or the responsible person's surname
    reason: str
    actor: Actor
    now: datetime
    instrument_writeoff_id: UUID | None = None  # Internal workflow capability; never accepted by the stock API.
    # The return's key in the СПИСАНИЕ journal (UNIQUE there), e.g. «misreceipt-undo:{line}». Internal workflow
    # capability; never accepted by the stock API. A key already journalled refuses the return.
    source_key: str | None = None
    writeoff_id: UUID = field(default_factory=uuid4)


@dataclass(frozen=True)
class MoveLotCommand:
    lot_id: UUID
    expected_version: int
    storage_location: str
    actor: Actor
    now: datetime
    warehouse: str = ""  # target warehouse; empty or the lot's own → only the place changes


@dataclass(frozen=True)
class CorrectLotLocationCommand:
    lot_id: UUID
    expected_version: int
    storage_location: str
    actor: Actor
    now: datetime


@dataclass(frozen=True)
class EditLotIdentityCommand:
    lot_id: UUID
    expected_version: int
    article: str
    name: str
    series: str
    actor: Actor
    now: datetime


@dataclass(frozen=True)
class EditLotRowCommand:
    """Manual edit of a stock row (SK-7). `changes` holds only the fields to set, already typed for
    `StockLot.edit_row`; quantities are not among them (see `edit_lot_row`)."""

    lot_id: UUID
    expected_version: int
    changes: dict[str, object]
    actor: Actor
    now: datetime


@dataclass(frozen=True)
class MoveLocationCommand:
    warehouse: str
    source_location: str
    target_location: str
    actor: Actor
    now: datetime


@dataclass(frozen=True)
class ManualStockItem:
    warehouse: str  # empty → the first warehouse (ЦАР), as stock05NormItem_
    name: str
    item_type: str
    purpose: str  # empty → «Склад»
    unit: str  # required: an empty unit is the row's error
    quantity: Decimal | str | float | int | None  # read per row as icrNum_; the row is refused if not > 0
    storage_location: str
    article: str = ""
    series: str = ""
    # Lot passport, optional (SK-6). The mass comes as the weight of 1, 10 or 100 pieces, as typed
    # (Stock05.gs:98-105); ERP also takes the other passport fields at entry — SUPPLYMAP has them only
    # in the row edit (SK-7).
    mass_1: object = None
    mass_10: object = None
    mass_100: object = None
    expiry_date: date | None = None
    manufacturer: str = ""
    description: str = ""
    storage_conditions: str = ""
    datasheet: str = ""
    certificate: str = ""
    upd_name: str = ""  # a delivery line: the item row as the УПД prints it (the lot's «Наим. по УПД»)
    maker_article: str = ""  # «Артикул производителя»: a УПД line's article read off the name
    supplier_article: str = ""  # «Артикул поставщика»: a УПД line's «Код товара»
    grn_category: str | None = None
    grn_context: GrnContext = field(default_factory=GrnContext)
    expiry_required: bool = False


@dataclass(frozen=True)
class AddManualStockCommand:
    items: tuple[ManualStockItem, ...]
    actor: Actor
    now: datetime
    operation_id: UUID | None = None


MANUAL_STOCK_LIMIT = 200  # STOCK05_ADD_LIMIT_ (Stock05.gs:15)
MANUAL_STOCK_DEFAULT_PURPOSE = "Склад"  # STOCK05_DEFAULT_PURPOSE_
_MANUAL_GRN_PENDING = "GRN.pending"  # a row is checked before its number is allocated
_QUANTITY_STEP = Decimal("0.000001")  # Numeric(18, 6) of the stock columns
_QUANTITY_LIMIT = Decimal("1e12")


@dataclass(frozen=True)
class ManualStockAssigned:
    i: int  # 0-based index of the row in the request, as stock05Add_ reports it
    lot: StockLot


@dataclass(frozen=True)
class ManualStockRowError:
    i: int  # 0-based; the screen shows i + 1
    error: str


@dataclass(frozen=True)
class ManualStockResult:
    """stock05Add_: bad rows are skipped and reported, the good ones are entered."""

    assigned: tuple[ManualStockAssigned, ...]
    errors: tuple[ManualStockRowError, ...]

    @property
    def lots(self) -> list[StockLot]:
        return [row.lot for row in self.assigned]


def _lot_from_payload(payload: dict) -> StockLot:
    """The `warehouse.received` payload → the incoming lot. «XHP-4@JST» in the article is split: the lot keeps
    «XHP-4», the maker fills an empty «Производитель» (owner 23.10.2026); events before the split had no
    `manufacturer` key and stay valid."""
    split = split_article_maker(payload.get("article"))
    try:
        lot = StockLot.create(
            warehouse=str(payload["warehouse"]),
            grn=str(payload["grn"]),
            package=str(payload.get("package") or ""),
            name=str(payload["name"]),
            item_type=str(payload["item_type"]),
            purpose=str(payload["purpose"]),
            unit=str(payload["unit"]),
            quantity=Decimal(str(payload["quantity"])),
            storage_location=str(payload["storage_location"]),
            source_receiving_ids=(str(payload.get("receipt_id") or payload["receiving_line_id"]),),
            article=split.article,
            series=str(payload.get("series") or ""),
            expiry_date=date.fromisoformat(payload["expiry_date"]) if payload.get("expiry_date") else None,
            unit_mass_g=Decimal(str(payload["unit_mass_g"])) if payload.get("unit_mass_g") else None,
            manufacturer=str(payload.get("manufacturer") or "").strip() or split.maker,
            description=split_extras(split),
        )
        if payload.get("grn_id"):
            context = payload.get("grn_context")
            lot = replace(lot, grn_id=UUID(str(payload["grn_id"])), grn_category=payload.get("grn_category"),
                grn_context=context, grn_contract_version=payload.get("grn_contract_version"),
                material_owner_id=UUID(str(payload["material_owner_id"])) if payload.get("material_owner_id") else None,
                csm_project_id=payload.get("csm_project_id") or (
                    (context or {}).get("customer_order") if payload.get("grn_category") == "CSM" else None),
                quality_state=payload.get("quality_state"), quality_basis=payload.get("quality_basis"),
                quality_decided_by=UUID(str(payload["quality_decided_by"])) if payload.get("quality_decided_by") else None,
                quality_decided_at=datetime.fromisoformat(payload["quality_decided_at"]) if payload.get("quality_decided_at") else None,
                quality_version=payload.get("quality_version"), expiry_required=payload.get("expiry_required"))
            if lot.grn_contract_version is not None:
                lot.assert_owner(owner_id=lot.material_owner_id,
                                 customer_order=(context or {}).get("customer_order"), project_id=lot.csm_project_id)
        elif payload.get("grn_contract_version") is not None:
            raise WarehouseValidationError("Нет подтверждённой идентичности ГРН")
        return lot
    except (KeyError, ValueError, TypeError, DecimalException) as error:
        if isinstance(error, WarehouseValidationError):
            raise
        raise WarehouseValidationError(f"Invalid warehouse.received payload: {error}") from error


def _audit_value(value) -> str:
    if value is None:
        return ""
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format(value.normalize(), "f")
    return str(value)


LOT_ARRIVED_TOPIC = "fulfillment.lot_arrived"


def _emit_lot_arrived(uow: UnitOfWork, lot: StockLot, incoming: StockLot, payload: dict, now: datetime) -> None:
    """Stock arrived on the lot (a new lot or a top-up): the kit requests waiting for it may take it
    (`workflows/arrival_kits.py`). Once per receipt — the receipt id the lot counts the arrival by."""
    receipt_id = incoming.source_receiving_ids[0]
    key = f"warehouse:{receipt_id}:lot_arrived"
    if uow.outbox.by_idempotency_key(key) is not None:
        return
    uow.outbox.add(OutboxMessage(
        id=uuid4(),
        topic=LOT_ARRIVED_TOPIC,
        idempotency_key=key,
        created_at=now,
        payload={
            "lot_id": str(lot.id),
            "receipt_id": receipt_id,
            "receiving_line_id": str(payload.get("receiving_line_id") or ""),
            "warehouse": lot.warehouse,
            "grn": lot.grn,
            "package": lot.package,
            "quantity": format(incoming.inbound.normalize(), "f"),
        },
    ))


_MISSING_PLACE = re.compile(r"^Места \S+ нет")


def _received_failure(text: str) -> str:
    """The refusal «Операции» show for a delivery that could not go on stock. A place the layout no longer has gets the
    way out: the handed-over line is closed for placement, so the place comes back to the layout and the message is
    retried."""
    if _MISSING_PLACE.match(text):
        return f"{text} Верните место в «Раскладку» склада и нажмите «Повторить» в «Операциях»."
    return text


def dispatch_next_warehouse_received(now: datetime, uow: UnitOfWork) -> StockLot | None:
    """A delivery handed over by «Приёмка» → its lot. The place is checked under the shared rack-layout lock against
    the layout read in this transaction: a layout save waits for it, or it waits for the save and sees the new
    layout. The lock is taken only once a message is found (and locked): an empty queue never waits for a save."""
    with uow, ExitStack() as held:
        message = uow.outbox.next_unpublished("warehouse.received", now)
        if message is None:
            return None
        held.enter_context(rack_layout_held(uow))  # the place below is checked under it
        try:
            incoming = _lot_from_payload(message.payload)
            existing = uow.warehouse.by_key(incoming.warehouse, incoming.grn, incoming.package)
            if incoming.grn_id is not None:
                if existing is None and incoming.grn_contract_version is not None:
                    existing = lot_by_grn(uow, incoming.grn_id, incoming.grn, incoming.warehouse, incoming.package)
                if existing is not None and (existing.grn_id != incoming.grn_id
                        or existing.material_owner_id != incoming.material_owner_id
                        or existing.csm_project_id != incoming.csm_project_id):
                    raise WarehouseValidationError("Приход не совпадает с идентичностью, владельцем или проектом партии")
            lot = incoming if existing is None else existing.receive(
                incoming.inbound,
                incoming.source_receiving_ids[0],
                article=incoming.article,
                series=incoming.series,
                purpose=incoming.purpose,
                storage_location=incoming.storage_location,
                expiry_date=incoming.expiry_date,
                unit_mass_g=incoming.unit_mass_g,
                manufacturer=incoming.manufacturer,
            )
        except WarehouseValidationError as error:
            reason = _received_failure(str(error))
            uow.outbox.mark_failed(message.id, now, reason)
            uow.commit()
            raise PoisonWarehouseMessage(message.id, reason) from error
        uow.warehouse.add(lot)
        if existing is None or lot != existing:
            details = {"grn": lot.grn, "package": lot.package, "quantity": str(incoming.inbound)}
            if existing is not None:
                for field_name in ("storage_location", "purpose", "expiry_date", "unit_mass_g"):
                    old, new = getattr(existing, field_name), getattr(lot, field_name)
                    if old != new:
                        details[f"{field_name}_from"], details[f"{field_name}_to"] = _audit_value(old), _audit_value(new)
            uow.audit.add(
                AuditEvent(
                    id=uuid4(),
                    aggregate_id=lot.id,
                    event_type="warehouse.received",
                    actor=SYSTEM_ACTOR,
                    occurred_at=now,
                    details=details,
                )
            )
            _emit_lot_arrived(uow, lot, incoming, message.payload, now)
        uow.outbox.mark_published(message.id, now)
        uow.commit()
        return lot


def dispatch_next_supplier_return(now: datetime, uow: UnitOfWork) -> StockLot | None:
    """RC-6: Receiving asks to write off the returned quantity of an accepted lot (SupplierReturn.gs
    supplierReturnJournalAppend_ → processWriteoffs_). The row goes to the СПИСАНИЕ journal as
    «Возврат поставщику», НАЗНАЧЕНИЕ is the supplier. A lot gone or short since the request is a
    poison message: the receiving side already changed status, the operator sees the refusal."""
    with uow:
        message = uow.outbox.next_unpublished("warehouse.supplier_return_requested", now)
        if message is None:
            return None
        payload = message.payload
        try:
            try:
                quantity = Decimal(str(payload["quantity"]))
                warehouse = str(payload["warehouse"]).strip()
                grn = str(payload["grn"]).strip()
                package = str(payload.get("package") or "").strip()
                reason = str(payload["reason"]).strip()
                actor = Actor(
                    id=UUID(str(payload["actor_id"])),
                    name=str(payload.get("actor_name") or "").strip(),
                    department="",
                )
            except (KeyError, ValueError, TypeError, DecimalException) as error:
                raise WarehouseValidationError(
                    f"Invalid warehouse.supplier_return_requested payload: {error}"
                ) from error
            current = uow.warehouse.by_key(warehouse, grn, package)
            if current is None:
                label = grn + (f" (пакет {package})" if package else "")
                raise WarehouseValidationError(f"Партии {label} нет на складе {warehouse}")
            updated = current.write_off(quantity, disposal=True, **current.owner_claim())
        except WarehouseValidationError as error:
            uow.outbox.mark_failed(message.id, now, str(error))
            uow.commit()
            raise PoisonWarehouseMessage(message.id, str(error)) from error
        supplier = str(payload.get("supplier") or "").strip()
        uow.warehouse.add(updated)
        uow.writeoffs.add(WriteOffEntry.for_lot(
            updated, kind="supplier_return", quantity=quantity, reason=reason,
            purpose=supplier or "Поставщик", author=actor.name, actor_id=actor.id,
            actor_name=actor.name, occurred_at=now, remaining_after=updated.balance,
            source_key=message.idempotency_key,
        ))
        uow.audit.add(
            AuditEvent(
                id=uuid4(), aggregate_id=updated.id, event_type="warehouse.returned_to_supplier",
                actor=actor, occurred_at=now,
                details={
                    "quantity": str(quantity),
                    "reason": reason,
                    "receiving_line_id": str(payload.get("receiving_line_id") or ""),
                },
            )
        )
        uow.outbox.mark_published(message.id, now)
        uow.commit()
        return updated


def _manual_unit_mass(item: ManualStockItem) -> Decimal | None:
    try:
        return mass_per_unit(item.mass_1, item.mass_10, item.mass_100)
    except ValueError as error:
        raise WarehouseValidationError(str(error)) from error


def edited_unit_mass(text: str) -> Decimal | None:
    """МАССА 1 ШТ from the row edit: empty → no mass; otherwise a number read as icrNum_ and rounded as the
    quick entry rounds it. SUPPLYMAP writes the cell text as typed; ERP keeps a number, so a text that is
    not a number is refused instead of stored, and zero means «no mass» as everywhere in the lot."""
    raw = str(text or "").strip()
    if not raw:
        return None
    value = parse_number(raw)
    if math.isnan(value) or math.isinf(value):
        raise WarehouseValidationError(f"Масса 1 шт — не число: «{raw}»")
    if value < 0:
        raise WarehouseValidationError("Масса 1 шт не может быть отрицательной")
    try:
        return mass_per_unit(raw)
    except ValueError as error:
        raise WarehouseValidationError(str(error)) from error


def _manual_quantity(value: object) -> Decimal:
    if isinstance(value, Decimal):
        quantity = value
    else:
        number = parse_number(value)
        quantity = Decimal("NaN") if math.isnan(number) or math.isinf(number) else Decimal(repr(number))
    if quantity.is_nan() or quantity <= 0:
        raise WarehouseValidationError("кол-во должно быть больше нуля")
    if quantity >= _QUANTITY_LIMIT:
        raise WarehouseValidationError("кол-во слишком большое")
    if quantity != quantity.quantize(_QUANTITY_STEP):
        raise WarehouseValidationError("кол-во — не больше 6 знаков после запятой")
    return quantity


def manual_lot(item: ManualStockItem, receipt: WarehouseReceipt | None = None) -> StockLot:
    """One quick-entry row → a lot without its number yet (stock05NormItem_ + placeFits_, Stock05.gs:74-109,
    744-757). SUPPLYMAP texts where it has them; the rest are ERP's own lot checks. A line of a delivery
    («Приход на склад») points at its receipt and carries it as its source. «XHP-4@JST» typed as the article is
    split: the lot keeps «XHP-4», «JST» fills an empty «Производитель», «##6000» / a note go to «Описание»
    (owner 23.10.2026)."""
    split = split_article_maker(item.article)
    article, name = split.article, item.name.strip()
    if not article and not name:
        raise WarehouseValidationError("пустой артикул")
    quantity = _manual_quantity(item.quantity)
    if not item.unit.strip():  # no silent «шт» (owner's walk 09.12: wire went to stock in pieces)
        raise WarehouseValidationError(f"«{article or name}»: укажите единицу измерения (шт, м, упак…)")
    warehouse = item.warehouse.strip() or WAREHOUSES[0]
    if warehouse not in WAREHOUSES:
        raise WarehouseValidationError(f"неизвестный склад «{warehouse}»")
    if not str(item.storage_location or "").strip():
        raise WarehouseValidationError("укажи стеллаж, полку и № на полке")
    try:
        category = GrnCategory(item.grn_category)
        item.grn_context.validate(category)
    except (TypeError, ValueError) as error:
        raise WarehouseValidationError(f"Укажите категорию и контекст ГРН: {error}") from error
    draft = StockLot.create(
        warehouse=warehouse,
        grn=_MANUAL_GRN_PENDING,
        package="",
        name=name,
        item_type=canonical_item_type(item.item_type),  # stock05NormItem_: «ТуТ» → «Термоусадочная трубка»
        purpose=item.purpose.strip() or MANUAL_STOCK_DEFAULT_PURPOSE,
        unit=item.unit.strip(),
        quantity=quantity,
        storage_location=item.storage_location,
        source_receiving_ids=(f"manual:{receipt.id if receipt is not None else uuid4()}",),
        receipt_id=receipt.id if receipt is not None else None,
        article=article,  # empty → the name (StockLot.create, Warehouse.gs:522)
        series=item.series,
        unit_mass_g=_manual_unit_mass(item),
        expiry_date=item.expiry_date,
        manufacturer=str(item.manufacturer or "").strip() or split.maker,
        description=with_extras(item.description, split_extras(split)),
        storage_conditions=item.storage_conditions,
        datasheet=item.datasheet,
        certificate=item.certificate,
        upd_name=item.upd_name if receipt is not None else "",
        maker_article=item.maker_article,
        supplier_article=item.supplier_article,
    )
    return replace(draft, grn_category=category.value, grn_context=item.grn_context.payload(),
                   grn_contract_version=1, material_owner_id=item.grn_context.owner_id,
                   expiry_required=item.expiry_required, quality_state="IQH", quality_version=1)


# «Ед.» too (walk 09.12): no silent «шт» — the same order and words as `receipts_application.check_line`.
MANUAL_REQUIRED_FIELDS = (("тип", "item_type"), ("наименование", "name"), ("единицу", "unit"),
                          ("место", "storage_location"))


def require_manual_fields(item: ManualStockItem) -> ManualStockItem:
    """A lot entered by hand names its «Тип», «Наименование», «Ед.» and «Место» (owner's audit 23.11: lots without type,
    name or place; walk 09.12: a lot without a unit went to stock in «шт») — the rule «Приход на склад» applies per line (`receipts_application.check_line`). Automatic arrivals
    (a «Приёмка» line, finished goods, a reopened kit) carry what their source has and are not checked here."""
    missing = [label for label, key in MANUAL_REQUIRED_FIELDS if not str(getattr(item, key) or "").strip()]
    if missing:
        raise WarehouseValidationError("Укажите " + (", ".join(missing[:-1]) + " и " if len(missing) > 1 else "")
                                       + missing[-1])
    return item


def add_manual_stock(command: AddManualStockCommand, uow: UnitOfWork, *, context_validator=None) -> ManualStockResult:
    """Quick entry (stock05Add_, Stock05.gs:734-794): every row is checked on its own; a bad row is skipped and
    reported as {i, error}, the good ones get category numbers and are committed together. A row without «Тип»,
    «Наименование» or «Место» is a bad row (`require_manual_fields`)."""
    if command.operation_id is None:
        raise WarehouseValidationError("Нужен стабильный номер операции приёмки")
    if not command.items:
        raise WarehouseValidationError("Добавьте хотя бы одну позицию")
    if len(command.items) > MANUAL_STOCK_LIMIT:
        raise WarehouseValidationError(f"За раз не больше {MANUAL_STOCK_LIMIT} позиций.")
    with uow, rack_layout_held(uow):  # the rows' places are checked against the layout as saved now
        claim_quick_acceptance(uow, command.operation_id, manual_command_fingerprint(command.items), command.actor, command.now)
        replay = quick_result(uow, command.operation_id)
        if replay is not None:
            return ManualStockResult(
                assigned=tuple(ManualStockAssigned(i=row["i"], lot=uow.warehouse.get(UUID(row["lot_id"])))
                               for row in replay["assigned"]),
                errors=tuple(ManualStockRowError(**row) for row in replay["errors"]))
        good: list[tuple[int, StockLot]] = []
        errors: list[ManualStockRowError] = []
        for index, item in enumerate(command.items):
            try:
                good.append((index, manual_lot(require_manual_fields(item))))
            except WarehouseValidationError as error:
                errors.append(ManualStockRowError(i=index, error=str(error)))
        assigned = place_manual_lots(uow, good, command.actor, command.now,
                                    operation_ids={i: f"{command.operation_id}:{i:03d}" for i, _ in good},
                                    context_validator=context_validator) if good else []
        uow.audit.add(AuditEvent(id=quick_result_id(command.operation_id), aggregate_id=command.operation_id,
            event_type="grn.quick_accepted", actor=command.actor, occurred_at=command.now,
            details={"assigned": [{"i": row.i, "lot_id": str(row.lot.id)} for row in assigned],
                     "errors": [asdict(row) for row in errors]}))
        uow.commit()
        return ManualStockResult(assigned=tuple(assigned), errors=tuple(errors))


def manual_command_fingerprint(items: Sequence[ManualStockItem]) -> str:
    def json_value(value):
        if isinstance(value, dict):
            return {key: json_value(item) for key, item in value.items()}
        if isinstance(value, (tuple, list)):
            return [json_value(item) for item in value]
        if isinstance(value, (Decimal, UUID, date)):
            return _audit_value(value)
        if isinstance(value, float) and not math.isfinite(value):
            return str(value)
        return value.strip() if isinstance(value, str) else value
    rows = []
    for item in items:
        row = asdict(item)
        try:
            row["quantity"] = _audit_value(_manual_quantity(item.quantity))
        except WarehouseValidationError:
            pass  # Invalid rows still participate in the immutable command body.
        rows.append(json_value(row))
    return fingerprint_body({"items": rows})


def receipt_audit(receipt: WarehouseReceipt) -> dict[str, str]:
    """The delivery header as the arrival event of its lot keeps it (the «Журнал склада» reads it back)."""
    return {
        "receipt_id": str(receipt.id),
        "supplier": receipt.supplier,
        "invoice_number": receipt.invoice_number,
        "invoice_date": receipt.invoice_date.isoformat() if receipt.invoice_date else "",
        "upd_number": receipt.upd_number,
        "upd_date": receipt.upd_date.isoformat() if receipt.upd_date else "",
    }


def place_manual_lots(
    uow: UnitOfWork,
    drafts: Sequence[tuple[int, StockLot]],
    actor: Actor,
    now: datetime,
    receipt: WarehouseReceipt | None = None,
    *,
    operation_ids: Mapping[int, str],
    context_validator=None,
    request_details: dict | None = None,
) -> list[ManualStockAssigned]:
    """Allocate/replay a physical acceptance in the same transaction as stock and audit. The place of a new lot is
    checked again under the shared rack-layout lock: a draft made before the lock may name a place a layout save has
    just removed (a replayed lot is returned as it is)."""
    with rack_layout_held(uow):  # the lock lasts to the end of the transaction
        layout = current_rack_layout()
    requests, checked = [], []
    for index, draft in drafts:
        context_data = dict(draft.grn_context)
        if context_data.get("owner_id") is not None:
            context_data["owner_id"] = UUID(context_data["owner_id"])
        context = GrnContext(**context_data)
        category = GrnCategory(draft.grn_category)
        if context_validator is not None:
            context = context_validator(uow, category, context)
        elif category in {GrnCategory.CSM, GrnCategory.RD}:
            raise WarehouseValidationError("Недоступна проверка проекта производства")
        if category == GrnCategory.CSM:
            check_owner(uow, context.owner_id)
            draft = replace(draft, csm_project_id=context.customer_order)
        draft = replace(draft, grn_context=context.payload())
        body = {key: value for key, value in asdict(draft).items() if key not in {
            "id", "version", "grn", "source_receiving_ids", "grn_id", "quality_state", "quality_basis",
            "quality_decided_by", "quality_decided_at", "quality_version",
        }}
        body = {key: _audit_value(value) if isinstance(value, (Decimal, UUID, date)) else value
                for key, value in body.items()}
        body["receipt"] = receipt_audit(receipt) if receipt else None
        body["request"] = request_details
        requests.append(GrnRequest(category=category,
            source_kind="warehouse_receipt" if receipt else "warehouse_quick", source_op_id=operation_ids[index],
            context=context, body_fingerprint=fingerprint_body(body)))
        checked.append((index, draft))
    identities = allocator_in(uow).allocate_many(tuple(requests), registered_at=(
        now.replace(tzinfo=MOSCOW) if now.tzinfo is None else now))
    assigned = []
    for (index, draft), identity in zip(checked, identities, strict=True):
        previous = lot_for_identity(uow, identity, draft.warehouse)
        if previous is not None:
            assigned.append(ManualStockAssigned(i=index, lot=previous))
            continue
        if not storage_location_fits(draft.storage_location, layout):
            raise WarehouseValidationError(f"Места {draft.storage_location} нет: проверь номер стеллажа и полку.")
        grn = identity.number
        lot = replace(draft, grn=grn, grn_id=identity.id,
                      source_receiving_ids=(f"{identity.source_kind}:{identity.source_op_id}",))
        if identity.category.value in NO_QC_CATEGORIES:
            lot = replace(lot, quality_state="NOT_REQUIRED",
                          quality_basis=OLD_QUALITY_BASIS if identity.category == GrnCategory.OLD else
                                        f"ВК не требуется: маршрут {identity.category.value}; "
                                        f"{identity.context.purpose or identity.context.equipment or identity.context.project or identity.context.production_order or ''}",
                          quality_decided_by=actor.id, quality_decided_at=now)
        elif not ((lot.expiry_required and lot.expiry_date is None) or (lot.expiry_date and lot.expiry_date < now.date())):
            # ВК проводит кладовщик при приёмке (владелец 01.12).
            lot = replace(lot, quality_state="RELEASED", quality_basis="ВК при приёмке: кладовщик",
                          quality_decided_by=actor.id, quality_decided_at=now)
        uow.warehouse.add(lot)
        uow.audit.add(
            AuditEvent(
                id=uuid4(),
                aggregate_id=lot.id,
                event_type="warehouse.manually_received",
                actor=actor,
                occurred_at=now,
                details={
                    "grn": grn,
                    "quantity": _audit_value(lot.inbound),
                    "storage_location": lot.storage_location,
                    "grn_id": str(identity.id), "category": identity.category.value,
                    "quality_state": lot.quality_state, "quality_basis": lot.quality_basis or "",
                    **(receipt_audit(receipt) if receipt is not None else {}),
                },
            )
        )
        assigned.append(ManualStockAssigned(i=index, lot=lot))
    return assigned


@dataclass(frozen=True)
class DecideQualityCommand:
    lot_id: UUID
    expected_version: int
    expected_quality_version: int
    state: str
    basis: str
    actor: Actor
    now: datetime


def decide_quality(command: DecideQualityCommand, uow: UnitOfWork) -> StockLot:
    with uow:
        current = _versioned(command.lot_id, command.expected_version, uow)
        if current.quality_version != command.expected_quality_version:
            raise ConcurrentWarehouseUpdate("Решение ОТК изменилось: обновите партию")
        updated = current.decide_quality(command.state, command.basis, command.actor.id, command.now)
        uow.warehouse.add(updated)
        state_text = {"IQH": "Ожидает ВК", "QTN": "Карантин", "RELEASED": "Годен",
                      "REJECTED": "Не годен", "NOT_REQUIRED": "ВК не требуется"}[updated.quality_state]
        # Reuse the existing Russian journal presentation for a passport change.
        uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=current.id, event_type="warehouse.row_edited",
            actor=command.actor, occurred_at=command.now,
            details={"from": current.quality_state, "to": updated.quality_state, "basis": updated.quality_basis,
                     "changes": f"Входной контроль: {state_text} (всё место)", "reason": updated.quality_basis,
                     "scope": "whole_place", "grn": current.grn, "package": current.package,
                     "balance": str(current.balance), "quality_version": str(updated.quality_version)}))
        uow.commit()
        return updated


LotKey = tuple[str, str, str]


@dataclass(frozen=True)
class ImportLegacyStockCommand:
    """WH-IMPORT: bring SUPPLYMAP ЦАР/ЖУК rows in as lots. `reconcile_keys` are the sheet keys the importer
    could not take; their ERP state is read back too, so the report compares every sheet row.

    `sync` is the top-up («догрузка»): a lot the import made and ERP never moved is brought to the sheet
    values (a `warehouse.legacy_synced` event; a lot Google moved to the other warehouse follows it), and new
    СПИСАНИЕ rows join its history. A lot ERP has moved stays as it is: when Google left its ПРИХОД/СПИСАНО as
    the last run brought them, ERP is simply ahead (`erp_ahead`); when Google changed them too, it is a conflict
    to settle by hand, and its new СПИСАНИЕ rows are listed (`history_not_synced`), not journalled.
    A sheet row finds the lot made from it by the import mark, wherever ERP has moved it since."""

    lots: tuple[LegacyStockRow, ...]
    writeoffs: tuple[LegacyWriteOffRow, ...]
    source: str
    now: datetime
    actor: Actor = LEGACY_IMPORT_ACTOR
    dry_run: bool = False
    reconcile_keys: tuple[LotKey, ...] = ()
    sync: bool = False


@dataclass
class LegacyStockImportResult:
    created: list[LegacyStockRow] = field(default_factory=list)
    unchanged: list[LegacyStockRow] = field(default_factory=list)
    conflicts: list[tuple[LegacyStockRow, str]] = field(default_factory=list)
    rejected: list[tuple[LegacyStockRow, str]] = field(default_factory=list)
    reserve_not_transferred: list[LegacyStockRow] = field(default_factory=list)
    history_imported: int = 0
    history_for_existing_lots: int = 0
    history_without_lot: list[LegacyWriteOffRow] = field(default_factory=list)
    erp_lots: dict[LotKey, StockLot | None] = field(default_factory=dict)
    manual_numbers: dict[int, int] = field(default_factory=dict)
    synced: list[tuple[LegacyStockRow, list[tuple[str, str, str, str]]]] = field(default_factory=list)
    history_synced: int = 0
    missing_in_sheet: list[StockLot] = field(default_factory=list)
    # ERP moved the lot after the import, Google left its ПРИХОД/СПИСАНО as they were: ERP kept, not a conflict.
    erp_ahead: list[tuple[LegacyStockRow, str]] = field(default_factory=list)
    # New СПИСАНИЕ rows of a lot ERP has moved or made itself: listed for a manual check, not journalled.
    history_not_synced: list[LegacyWriteOffRow] = field(default_factory=list)
    committed: bool = False


LEGACY_SOURCE_PREFIX = "supplymap-import:"


def legacy_import_source_id(key: LotKey) -> str:
    return LEGACY_SOURCE_PREFIX + ":".join(key)


def _is_imported(lot: StockLot) -> bool:
    return any(source.startswith(LEGACY_SOURCE_PREFIX) for source in lot.source_receiving_ids)


def _legacy_differences(lot: StockLot, row: LegacyStockRow) -> list[str]:
    if not _is_imported(lot):
        return ["партия уже есть в ERP и заведена не импортом"]
    expected = {
        "СКЛАД": (lot.warehouse, row.warehouse),
        "ПРИХОД": (lot.inbound, row.inbound),
        "СПИСАНО": (lot.written_off, row.written_off),
        "МЕСТО ХРАНЕНИЯ": (lot.storage_location, normalize_location_as_is(row.storage_location)),
        "АРТИКУЛ": (lot.article, row.article or row.name),
        "НАИМЕНОВАНИЕ": (lot.name, row.name),
        "ПАРТИЯ ПОСТАВЩИКА": (lot.series, row.series),
        "ТИП": (lot.item_type, row.item_type),
        "НАЗНАЧЕНИЕ": (lot.purpose, row.purpose),
        "ЕД.ИЗМ": (lot.unit, row.unit),
        "МАССА 1 ШТ, Г": (lot.unit_mass_g, row.unit_mass_g),
        "СРОК ГОДНОСТИ": (lot.expiry_date, row.expiry_date),
        "ПРОИЗВОДИТЕЛЬ": (lot.manufacturer, row.manufacturer),
        "DATASHEET": (lot.datasheet, row.datasheet),
        "СЕРТИФИКАТ": (lot.certificate, row.certificate),
        "ОПИСАНИЕ": (lot.description, row.description),
        "УСЛОВИЯ ХРАНЕНИЯ": (lot.storage_conditions, row.storage_conditions),
    }
    return [label for label, (erp, sheet) in expected.items() if erp != sheet]


LEGACY_EVENTS = frozenset({
    "warehouse.legacy_imported", "warehouse.legacy_writeoff_history", "warehouse.legacy_synced",
})
LEGACY_SYNC_REASON = "догрузка из Google"


def _legacy_row_values(row: LegacyStockRow) -> dict[str, object]:
    """The sheet row as `StockLot.edit_row` changes — the fields `_legacy_differences` compares."""
    return {
        "inbound": row.inbound, "written_off": row.written_off, "storage_location": row.storage_location,
        "article": row.article or row.name, "name": row.name, "series": row.series, "item_type": row.item_type,
        "purpose": row.purpose, "unit": row.unit, "unit_mass_g": row.unit_mass_g, "expiry_date": row.expiry_date,
        "manufacturer": row.manufacturer, "datasheet": row.datasheet, "certificate": row.certificate,
        "description": row.description, "storage_conditions": row.storage_conditions,
    }


def _import_version(trail: list[tuple[str, dict]]) -> int | None:
    """The lot version the last import run left. Runs before the top-up did not record it: the import made the
    lot at version 1 and wrote СПИСАНО off once (one more version) when it was above zero."""
    version = None
    for event_type, details in trail:
        if event_type not in ("warehouse.legacy_imported", "warehouse.legacy_synced"):
            continue
        if details.get("version"):
            version = int(details["version"])
        elif event_type == "warehouse.legacy_imported":
            version = 1 + (1 if parse_quantity(str(details.get("written_off") or "0")) > 0 else 0)
    return version


def _trail_quantity(value: object) -> Decimal | None:
    try:
        return Decimal(str(value).replace(" ", "").replace(",", "."))
    except (DecimalException, ValueError):
        return None


def _google_quantity_changes(trail: list[tuple[str, dict]], row: LegacyStockRow) -> list[str]:
    """How the sheet's ПРИХОД/СПИСАНО moved since the last import run brought them («СПИСАНО 2 → 4»). The runs
    record them in `legacy_imported` (inbound, written_off) and `legacy_synced` (<field>_to when it changed).
    No record → the sheet is taken as changed, so a lot ERP moved is never overwritten on a guess."""
    last: dict[str, Decimal | None] = {}
    for event_type, details in trail:
        if event_type == "warehouse.legacy_imported":
            last = {name: _trail_quantity(details.get(name, "")) for name in ("inbound", "written_off")}
        elif event_type == "warehouse.legacy_synced" and last:
            for name in ("inbound", "written_off"):
                if f"{name}_to" in details:
                    last[name] = _trail_quantity(details[f"{name}_to"])
    changes = []
    for name, column in (("inbound", "ПРИХОД"), ("written_off", "СПИСАНО")):
        was, now = last.get(name), getattr(row, name)
        if was != now:
            shown = "?" if was is None else format(was.normalize(), "f").replace(".", ",")
            changes.append(f"{column} {shown} → {format(now.normalize(), 'f').replace('.', ',')}")
    return changes


def _erp_movements(lot: StockLot, trail: list[tuple[str, dict]], uow: UnitOfWork) -> str:
    """What ERP itself did to an imported lot ("" — nothing: the lot is still what the import left)."""
    own_events = [event_type for event_type, _ in trail if event_type not in LEGACY_EVENTS]
    own_writeoffs = [entry for entry in uow.writeoffs.for_lot(lot.id) if entry.kind != "legacy"]
    found = []
    if own_events:
        found.append(f"событий {len(own_events)}")
    if own_writeoffs:
        found.append(f"списаний и выдач {len(own_writeoffs)}")
    if lot.reserved:
        found.append(f"резерв {format(lot.reserved.normalize(), 'f')}")
    if not found and lot.version != _import_version(trail):
        found.append("партия менялась")
    return ", ".join(found)


def _writeoff_signature(quantity: Decimal, reason: str, purpose: str, author: str) -> tuple[str, str, str, str]:
    return (format(Decimal(quantity).normalize(), "f"), str(reason or "").strip(), str(purpose or "").strip(),
            str(author or "").strip())


def _legacy_lot(row: LegacyStockRow) -> StockLot:
    lot = StockLot.create(
        warehouse=row.warehouse, grn=row.grn, package=row.package, name=row.name,
        item_type=row.item_type, purpose=row.purpose, unit=row.unit, quantity=row.inbound,
        storage_location=row.storage_location, source_receiving_ids=(legacy_import_source_id(row.key),),
        article=row.article, series=row.series, location_as_is=True,
        unit_mass_g=row.unit_mass_g, expiry_date=row.expiry_date, manufacturer=row.manufacturer,
        description=row.description, storage_conditions=row.storage_conditions, datasheet=row.datasheet,
        certificate=row.certificate,
    )
    # СПИСАНО goes through the domain write-off, so the lot obeys the same balance rules as any other.
    return lot.write_off(row.written_off) if row.written_off > 0 else lot


def legacy_writeoff_date(text: str, fallback: datetime) -> datetime:
    """ДАТА of a СПИСАНИЕ row as the sheet shows it («dd.MM.yyyy», maybe with a time; SUPPLYMAP writes Moscow
    time) → a Moscow datetime. Unreadable → `fallback` (the import time); the sheet text stays in the audit."""
    value = str(text or "").strip()
    for pattern in ("%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%d.%m.%Y", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, pattern).replace(tzinfo=MOSCOW)
        except ValueError:
            continue
    return fallback


def _legacy_remaining(text: str) -> Decimal | None:
    try:
        return parse_quantity(text) if str(text or "").strip() else None
    except ValueError:
        return None


def _journal_legacy_writeoff(
    writeoff: LegacyWriteOffRow, lot: StockLot, command: ImportLegacyStockCommand, uow: UnitOfWork
) -> None:
    """A СПИСАНИЕ row of the export becomes a journal row as it was: history, it moves no quantity."""
    if writeoff.quantity <= 0:
        return
    entry = WriteOffEntry.for_lot(
        lot, kind="legacy", quantity=writeoff.quantity, reason=writeoff.reason, purpose=writeoff.purpose,
        author=writeoff.author, actor_id=command.actor.id, actor_name=command.actor.name,
        occurred_at=legacy_writeoff_date(writeoff.date, command.now),
        remaining_after=_legacy_remaining(writeoff.remaining_after), posted=writeoff.is_posted,
        source_key=f"supplymap-writeoff:{command.source}:{writeoff.row_number}",
    )
    uow.writeoffs.add(replace(entry, unit=writeoff.unit or lot.unit))


def _find_imported_lot(
    row: LegacyStockRow, by_mark: dict[str, StockLot], sheet_keys: set[LotKey], uow: UnitOfWork,
) -> StockLot | None:
    """The ERP lot of a sheet row: the lot the import made from this row (by its mark — a whole-lot transfer in ERP
    changes СКЛАД, the key, so the key alone would make a second lot), else the lot at the key, else a lot the
    import made from the same ГРН+ПАКЕТ in the other warehouse that the sheet no longer has there (Google moved
    the row to this warehouse)."""
    lot = by_mark.get(legacy_import_source_id(row.key))
    if lot is None:
        lot = uow.warehouse.by_key(*row.key)
    if lot is None:
        for warehouse in WAREHOUSES:
            other = (warehouse, row.grn, row.package)
            candidate = by_mark.get(legacy_import_source_id(other))
            if warehouse != row.warehouse and other not in sheet_keys and candidate is not None \
                    and (candidate.warehouse, candidate.grn, candidate.package) == other:
                lot = candidate
                break
    return lot


def _sync_legacy_lot(
    existing: StockLot, row: LegacyStockRow, command: ImportLegacyStockCommand, uow: UnitOfWork,
) -> tuple[StockLot, list[LotRowChange]]:
    """A lot ERP never moved follows the sheet row, СКЛАД included (Google moved the whole row); the lot then also
    carries the import mark of its new key."""
    relocated = existing.warehouse != row.warehouse
    base = existing
    if relocated:
        occupied = uow.warehouse.by_key(*row.key)
        if occupied is not None and occupied.id != existing.id:
            raise WarehouseValidationError(f"на складе {row.warehouse} уже есть другая партия с этим ГРН и пакетом")
        mark = legacy_import_source_id(row.key)
        sources = existing.source_receiving_ids
        base = replace(existing, warehouse=row.warehouse,
                       source_receiving_ids=sources if mark in sources else (*sources, mark))
    updated = base.edit_row(_legacy_row_values(row))
    if updated.version == existing.version:
        updated = replace(updated, version=existing.version + 1)
    changes = ([("warehouse", "СКЛАД", existing.warehouse, row.warehouse)] if relocated else []) \
        + lot_row_changes(base, updated)
    details: dict[str, object] = {
        "source": command.source, "sheet": row.sheet, "row": str(row.row_number),
        "grn": updated.grn, "package": updated.package, "warehouse": updated.warehouse,
        "reason": LEGACY_SYNC_REASON, "version": str(updated.version),
        "changes": "; ".join(f"{column}: «{was or '—'}» → «{now or '—'}»" for _, column, was, now in changes),
    }
    for field_name, _, was, now in changes:
        details[f"{field_name}_from"], details[f"{field_name}_to"] = was, now
    uow.warehouse.add(updated)
    uow.audit.add(AuditEvent(
        id=uuid4(), aggregate_id=updated.id, event_type="warehouse.legacy_synced",
        actor=command.actor, occurred_at=command.now, details=details,
    ))
    return updated, changes


def import_legacy_stock(command: ImportLegacyStockCommand, uow: UnitOfWork) -> LegacyStockImportResult:
    """Idempotent: a rerun over the same export changes nothing; over a newer one it adds only the difference.

    Quantities come from the stock sheet (ПРИХОД, СПИСАНО); РЕЗЕРВ is not transferred. The СПИСАНИЕ journal
    is history only: its rows become audit events and journal rows and move no quantity.
    One transaction for the whole import; dry_run runs the same path and rolls it back.
    """
    result = LegacyStockImportResult()
    with uow:
        by_mark: dict[str, StockLot] = {}
        for lot in uow.warehouse.every():
            for source in lot.source_receiving_ids:
                if source.startswith(LEGACY_SOURCE_PREFIX):
                    by_mark[source] = lot
        sheet_keys = {row.key for row in command.lots} | set(command.reconcile_keys)
        created_lots: dict[LotKey, StockLot] = {}
        found: dict[LotKey, StockLot] = {}  # sheet key → the ERP lot it already has (as it is after this run)
        claimed: set[UUID] = set()
        untouched: dict[UUID, StockLot] = {}  # sync: imported lots ERP never moved — their history is topped up
        for row in command.lots:
            existing = _find_imported_lot(row, by_mark, sheet_keys, uow)
            if existing is not None:
                if existing.id in claimed:
                    result.rejected.append((row, "эта партия ERP уже сопоставлена другой строке листа"))
                    continue
                claimed.add(existing.id)
                found[row.key] = existing
                differences = _legacy_differences(existing, row)
                imported = _is_imported(existing)
                trail = uow.warehouse.audit_trail(existing.id) if command.sync and imported else []
                movements = _erp_movements(existing, trail, uow) if command.sync and imported else ""
                if command.sync and imported and not movements:
                    untouched[existing.id] = existing
                if not differences:
                    result.unchanged.append(row)
                elif not command.sync or not imported:
                    result.conflicts.append((row, "расходится с ERP: " + ", ".join(differences)))
                elif movements:
                    google = _google_quantity_changes(trail, row)
                    if existing.warehouse != row.warehouse \
                            and legacy_import_source_id(row.key) not in existing.source_receiving_ids:
                        google.insert(0, f"СКЛАД {existing.warehouse} → {row.warehouse}")
                    if google:
                        result.conflicts.append((row, (
                            f"в ERP уже были движения ({movements}), в Google после загрузки: {', '.join(google)} — "
                            "партия не тронута, сверить вручную; расходится с Google: " + ", ".join(differences))))
                    else:
                        result.erp_ahead.append((row, movements))
                else:
                    try:
                        updated, changes = _sync_legacy_lot(existing, row, command, uow)
                    except WarehouseValidationError as error:
                        result.rejected.append((row, str(error)))
                        continue
                    found[row.key] = untouched[existing.id] = updated
                    result.synced.append((row, changes))
                continue
            try:
                lot = _legacy_lot(row)
            except WarehouseValidationError as error:
                result.rejected.append((row, str(error)))
                continue
            uow.warehouse.add(lot)
            uow.audit.add(AuditEvent(
                id=uuid4(), aggregate_id=lot.id, event_type="warehouse.legacy_imported",
                actor=command.actor, occurred_at=command.now,
                details={
                    "source": command.source, "sheet": row.sheet, "row": str(row.row_number),
                    "grn": lot.grn, "package": lot.package, "inbound": str(lot.inbound),
                    "written_off": str(lot.written_off), "storage_location": lot.storage_location,
                    "version": str(lot.version),
                },
            ))
            created_lots[row.key] = lot
            result.created.append(row)
            if row.reserved > 0:
                result.reserve_not_transferred.append(row)

        # СПИСАНИЕ rows a lot does not hold yet. Row numbers and the export stamp move between exports, so a row is
        # matched by what it says (КОЛ-ВО, ОСНОВАНИЕ, НАЗНАЧЕНИЕ, КТО), counted per lot. A row's СКЛАД is where the
        # lot was then: a lot moved since is still found by its import mark.
        held: dict[UUID, Counter] = {}
        for writeoff in command.writeoffs:
            lot = created_lots.get(writeoff.key)
            if lot is not None:
                result.history_imported += 1
            else:
                lot = found.get(writeoff.key) or by_mark.get(legacy_import_source_id(writeoff.key))
                if lot is None:
                    result.history_without_lot.append(writeoff)
                    continue
                if writeoff.quantity <= 0:
                    result.history_for_existing_lots += 1
                    continue
                if lot.id not in held:
                    held[lot.id] = Counter(_writeoff_signature(e.quantity, e.reason, e.purpose, e.author)
                                           for e in uow.writeoffs.for_lot(lot.id) if e.kind == "legacy")
                signature = _writeoff_signature(writeoff.quantity, writeoff.reason, writeoff.purpose, writeoff.author)
                if held[lot.id][signature] > 0:
                    held[lot.id][signature] -= 1
                    result.history_for_existing_lots += 1
                    continue
                if lot.id not in untouched:
                    result.history_not_synced.append(writeoff)
                    continue
                lot = untouched[lot.id]
                result.history_synced += 1
            uow.audit.add(AuditEvent(
                id=uuid4(), aggregate_id=lot.id, event_type="warehouse.legacy_writeoff_history",
                actor=command.actor, occurred_at=command.now,
                details={
                    "source": command.source, "row": str(writeoff.row_number), "date": writeoff.date,
                    "quantity": str(writeoff.quantity), "unit": writeoff.unit, "reason": writeoff.reason,
                    "purpose": writeoff.purpose, "author": writeoff.author, "posted": writeoff.posted,
                    "remaining_after": writeoff.remaining_after,
                },
            ))
            _journal_legacy_writeoff(writeoff, lot, command, uow)

        # ERP hands out manual OLD.YY.NNNNNNN numbers from its own sequence; it must start after the
        # imported ones, or the next manual entry would reuse a live SUPPLYMAP GRN.
        highest: dict[int, int] = defaultdict(int)
        for row in command.lots:
            match = _OLD_GRN.fullmatch(row.grn)
            if match:
                year = 2000 + int(match.group(1))
                highest[year] = max(highest[year], int(match.group(2)))
        for year, number in sorted(highest.items()):
            result.manual_numbers[year] = uow.warehouse.ensure_manual_number(year, number)

        # The lot each sheet row has in ERP as it is now (a lot ERP moved to the other warehouse included).
        for key in (*(row.key for row in command.lots), *command.reconcile_keys):
            known = found.get(key) or by_mark.get(legacy_import_source_id(key))
            result.erp_lots[key] = uow.warehouse.get(known.id) if known is not None else uow.warehouse.by_key(*key)
        if command.sync:
            # Imported lots no sheet row has: reported only, ERP keeps them as they are.
            listed = {lot.id for lot in result.erp_lots.values() if lot is not None}
            result.missing_in_sheet = [lot for lot in uow.warehouse.every() if lot.id not in listed and _is_imported(lot)]
        if not command.dry_run:
            uow.commit()
            result.committed = True
    return result


def _versioned(lot_id: UUID, expected_version: int, uow: UnitOfWork) -> StockLot:
    lot = uow.warehouse.get(lot_id)
    if lot is None:
        raise KeyError(f"Warehouse lot not found: {lot_id}")
    if lot.version != expected_version:
        raise ConcurrentWarehouseUpdate("Партия изменилась после загрузки формы")
    return lot


WRITEOFF_DEFAULT_REASON = "Выдача"
# Taking stock OUT (scrap, loss, inventory) is decided by the REASON alone, never by the free «Назначение» text: the
# server fixes the destination, and only these fixed destinations may lift a quarantine / rejection / expiry hold.
# Any other write-off is an issue: full hold check, and customer material goes only to its own project.
DISPOSAL_DESTINATIONS = {"Брак": "Утилизация — брак", "Порча": "Утилизация — порча", "Недостача": "Недостача",
                         "Инвентаризация": "Инвентаризация"}


def _assert_csm_purpose(lot: StockLot, purpose: str, uow) -> None:
    """Customer material issued from stock goes only to the CURRENT name of the project it was received for."""
    if lot.grn_category != "CSM" or lot.grn_contract_version is None:
        return
    from app.shared.project_identity import ProjectIdentityConflict, current_project_name, stable_project_key
    from app.shared.project_number import normalize_project_number, project_from_purpose
    target = project_from_purpose(purpose)
    expected = lot.csm_project_id
    try:
        if hasattr(uow, "session") and target:
            if normalize_project_number(current_project_name(uow.session, target) or "") != normalize_project_number(target):
                raise WarehouseValidationError("Давальческий материал: выберите актуальный проект, прежнее имя не допускается")
            target = stable_project_key(uow.session, target) or target
        if hasattr(uow, "session"):
            expected = stable_project_key(uow.session, lot.csm_project_id)
    except ProjectIdentityConflict as error:
        raise WarehouseValidationError("Неоднозначная история проекта давальческого материала") from error
    if not target or normalize_project_number(target) != normalize_project_number(expected or ""):
        raise WarehouseValidationError("Давальческий материал: назначение должно быть проектом заказа клиента")


INSTRUMENT_WRITEOFF_PREFIX = "Принадлежности СИ"
INSTRUMENT_RETURN_MESSAGE = "Это принадлежность СИ — верните её через Качество → Средства измерения"
# Перевод ошибочного прихода в ГП (workflows/misreceipt_to_finished.py): списание и возврат отмены несут эти ключи
# журнала и основания; штуки, ушедшие в акт ГП, обычным «Вернуть на склад» / «Отменить последнее» не возвращаются —
# иначе они числились бы и на партии, и в ГП.
MISRECEIPT_SOURCE_PREFIX = "misreceipt:"
MISRECEIPT_UNDO_PREFIX = "misreceipt-undo:"
MISRECEIPT_REASON_PREFIX = "Ошибочный приход → ГП"
MISRECEIPT_UNDO_REASON_PREFIX = "Возврат: отмена перевода в ГП"
MISRECEIPT_RETURN_MESSAGE = ("Эти штуки переведены в готовую продукцию — вернуть их можно только «Отменить перевод» в окне "
                             "«В готовую продукцию…» карточки партии")


def misreceipt_outstanding(entries) -> Decimal:
    """Штук партии, ушедших в ГП переводом ошибочного прихода и ещё не возвращённых его отменой."""
    out = sum((entry.quantity for entry in entries if entry.posted and entry.kind == "writeoff"
               and str(entry.source_key or "").startswith(MISRECEIPT_SOURCE_PREFIX)), Decimal(0))
    back = sum((entry.quantity for entry in entries if entry.posted and entry.kind == "return"
                and str(entry.source_key or "").startswith(MISRECEIPT_UNDO_PREFIX)), Decimal(0))
    return max(Decimal(0), out - back)


def _day_text(day: date) -> str:
    return day.strftime("%d.%m.%Y")


def _moscow(moment: datetime) -> datetime:
    """A moment in Moscow time. A naive one is the wall clock it was written with (SQLite keeps no zone)."""
    return moment.replace(tzinfo=MOSCOW) if moment.tzinfo is None else moment.astimezone(MOSCOW)


def _arrival(uow: UnitOfWork, lot_id: UUID) -> tuple[datetime, str] | None:
    """(when, event type) of the lot's first arrival event in Moscow time, None — unknown."""
    arrival = getattr(uow.warehouse, "arrival", None)
    found = arrival(lot_id) if arrival is not None else None
    return None if found is None else (_moscow(found[0]), found[1])


def _received_day(uow: UnitOfWork, lot_id: UUID) -> date | None:
    """The Moscow day the lot came on stock (its first arrival event), None — unknown."""
    found = _arrival(uow, lot_id)
    return None if found is None else found[0].date()


def _check_writeoff_date(command: WriteOffCommand, uow: UnitOfWork) -> datetime | None:
    """STK-02: the ДАТА of a write-off row is neither after today nor before the lot came on stock — a later date
    would sit on top of the journal for good, an earlier one would take out what was not there yet. A lot carried
    over from the SUPPLYMAP sheets «came» on the day of the transfer: the text says so. Returns the arrival moment."""
    day = command.entry_date
    if day is None:
        return None
    today = command.now.date()
    if day > today:
        raise WarehouseValidationError(f"Дата списания {_day_text(day)} позже сегодняшней ({_day_text(today)}).")
    found = _arrival(uow, command.lot_id)
    if found is not None and day < found[0].date():
        what = "переноса партии в ERP" if found[1] == "warehouse.legacy_imported" else "прихода партии"
        raise WarehouseValidationError(f"Дата списания {_day_text(day)} раньше {what} ({_day_text(found[0].date())}).")
    return found[0] if found is not None else None


def _dated_back(day: date, now: datetime, arrived: datetime | None) -> datetime:
    """The moment of a row dated back to `day`: that day at the current Moscow time, never before the lot's arrival
    (a lot received at 15:00 and written off «the same day» next morning at 10:00 is journaled at 15:00:01)."""
    moment = datetime.combine(day, _moscow(now).time(), tzinfo=MOSCOW)
    # One second after the arrival: the journal lists ties events first, newest first, so a write-off at the very
    # moment of the receipt would read as if it came before it.
    if arrived is None:
        return moment
    # …but never past the entered day: the cap is the last microsecond of it, and never before the receipt itself
    # (a receipt at 23:59:59.3 must not get a write-off 0,3 s ahead of it).
    cap = max(datetime.combine(day, time(23, 59, 59, 999999), tzinfo=MOSCOW), arrived)
    return min(max(moment, arrived + timedelta(seconds=1)), cap)


def write_off(command: WriteOffCommand, uow: UnitOfWork) -> StockLot:
    """SUPPLYMAP stock05Writeoff_: НАЗНАЧЕНИЕ is required on the server, an empty ОСНОВАНИЕ is «Выдача».
    A `source_key` already in the journal refuses the whole write-off: the journal skips a known key silently, so the
    lot must not be written off a second time either. The row's ДАТА: from the lot's receipt day to today (STK-02)."""
    reason = str(command.reason or "").strip() or WRITEOFF_DEFAULT_REASON
    disposal = reason in DISPOSAL_DESTINATIONS
    purpose = DISPOSAL_DESTINATIONS[reason] if disposal else str(command.purpose or "").strip()
    if not purpose:
        raise WarehouseValidationError("Укажи назначение: номер проекта или фамилию ответственного.")
    with uow:
        if command.source_key is not None and uow.writeoffs.by_source_key(command.source_key) is not None:
            raise ConcurrentWarehouseUpdate("Это списание уже проведено")
        current = _versioned(command.lot_id, command.expected_version, uow)
        arrived = _check_writeoff_date(command, uow)
        # Scrap, loss and inventory take stock out: a quality hold / rejection / expiry must not trap it.
        if not disposal:
            _assert_csm_purpose(current, purpose, uow)
        updated = current.write_off(command.quantity, on_date=command.now.date(), **current.owner_claim(),
                                    disposal=disposal)
        uow.warehouse.add(updated)
        uow.writeoffs.add(replace(WriteOffEntry.for_lot(
            updated, kind="writeoff", quantity=command.quantity, reason=reason, purpose=purpose,
            author=command.actor.name, actor_id=command.actor.id, actor_name=command.actor.name,
            occurred_at=(
                _dated_back(command.entry_date, command.now, arrived)
                if command.entry_date and command.entry_date != command.now.date()
                else command.now
            ),
            remaining_after=updated.balance, source_key=command.source_key,
        ), id=command.writeoff_id))
        uow.audit.add(
            AuditEvent(
                id=uuid4(), aggregate_id=updated.id, event_type="warehouse.written_off",
                actor=command.actor, occurred_at=command.now,
                details={"quantity": str(command.quantity), "reason": reason, "purpose": purpose},
            )
        )
        uow.commit()
        return updated


_RETURN_REASON = re.compile(r"^\s*возврат", re.IGNORECASE)


def return_reason(reason: str) -> str:
    """SUPPLYMAP writeoffIsReturn_ / stock05Return_: a return is told apart by a basis starting with «Возврат»,
    so a basis without it is prefixed rather than stored as a plain write-off text."""
    text = str(reason or "").strip()
    if _RETURN_REASON.match(text):
        return text
    return f"Возврат: {text}" if text else "Возврат"


def return_writeoff(command: ReturnWriteOffCommand, uow: UnitOfWork) -> StockLot:
    """SUPPLYMAP stock05Return_ + writeoffAppend_: the unused part comes back to the lot it left from."""
    source = str(command.source or "").strip()
    if not source:
        raise WarehouseValidationError("Укажи, откуда возврат: номер проекта или фамилия ответственного.")
    reason = return_reason(command.reason)
    with uow:
        current = _versioned(command.lot_id, command.expected_version, uow)
        entries = uow.writeoffs.for_lot(current.id)
        protected = {entry.id: entry for entry in entries if entry.posted and entry.kind == "writeoff"
                     and (entry.purpose.startswith(INSTRUMENT_WRITEOFF_PREFIX) or entry.reason.startswith(INSTRUMENT_WRITEOFF_PREFIX))}
        return_key = None
        if command.instrument_writeoff_id is not None:
            original = protected.get(command.instrument_writeoff_id)
            if original is None or command.quantity != original.quantity:
                raise WarehouseValidationError("Не найдено исходное списание принадлежности СИ")
            return_key = f"instrument-return:{original.id}"
            if any(entry.source_key == return_key for entry in entries):
                raise WarehouseValidationError("Принадлежность СИ уже возвращена на склад")
            source = original.purpose
        else:
            return_keys = {f"instrument-return:{key}" for key in protected}
            returned = sum((entry.quantity for entry in entries if entry.posted and entry.kind == "return"
                            and (entry.purpose.startswith(INSTRUMENT_WRITEOFF_PREFIX)
                                 or entry.source_key in return_keys)), Decimal(0))
            outstanding = max(Decimal(0), sum((entry.quantity for entry in protected.values()), Decimal(0)) - returned)
            if (source.startswith(INSTRUMENT_WRITEOFF_PREFIX) or str(command.reason or "").strip().startswith(INSTRUMENT_WRITEOFF_PREFIX)
                    or (outstanding > 0 and command.quantity > current.written_off - outstanding)):
                raise WarehouseValidationError(INSTRUMENT_RETURN_MESSAGE)
            if command.source_key is not None:
                if any(entry.source_key == command.source_key for entry in entries):
                    raise WarehouseValidationError("Этот возврат уже проведён")
                return_key = command.source_key
            else:
                converted = misreceipt_outstanding(entries)
                if converted > 0 and command.quantity > current.written_off - outstanding - converted:
                    raise WarehouseValidationError(MISRECEIPT_RETURN_MESSAGE)
        if command.quantity > 0 and command.quantity > current.written_off:
            label = current.grn + (f" (пакет {current.package})" if current.package else "")
            unit = f" {current.unit}" if current.unit else ""
            raise WarehouseValidationError(
                f"Больше списанного: по {label} списано {format(current.written_off.normalize(), 'f')}{unit}"
                " — вернуть можно только их. Если это НЕ возврат, а новый приход, заведи позицию через"
                " «Внести позиции»."
            )
        updated = current.return_writeoff(command.quantity, **current.owner_claim())
        uow.warehouse.add(updated)
        uow.writeoffs.add(replace(WriteOffEntry.for_lot(
            updated, kind="return", quantity=command.quantity, reason=reason, purpose=source,
            author=command.actor.name, actor_id=command.actor.id, actor_name=command.actor.name,
            occurred_at=command.now, remaining_after=updated.balance, source_key=return_key,
        ), id=command.writeoff_id))
        uow.audit.add(
            AuditEvent(
                id=uuid4(), aggregate_id=updated.id, event_type="warehouse.writeoff_returned",
                actor=command.actor, occurred_at=command.now,
                details={"quantity": str(command.quantity), "reason": reason, "purpose": source,
                         **({"instrument_writeoff_id": str(command.instrument_writeoff_id)} if command.instrument_writeoff_id else {})},
            )
        )
        uow.commit()
        return updated


def move_lot(command: MoveLotCommand, uow: UnitOfWork) -> StockLot:
    """SUPPLYMAP stock05Move_: a new place and/or the whole lot to the other warehouse."""
    target = str(command.warehouse or "").strip()
    place = str(command.storage_location or "").strip()
    if not place and not target:
        raise WarehouseValidationError("Укажи новое место или склад.")
    with uow, rack_layout_held(uow):
        current = _versioned(command.lot_id, command.expected_version, uow)
        if not target or target == current.warehouse:
            if not place:
                return current
            updated = current.move(place)
            if updated == current:
                return current
            event_type = "warehouse.moved"
            details = {"from": current.storage_location, "to": updated.storage_location}
        else:
            updated = current.transfer(target, place)
            occupied = uow.warehouse.by_key(updated.warehouse, updated.grn, updated.package)
            if occupied is not None and occupied.id != updated.id:
                label = updated.grn + (f"/{updated.package}" if updated.package else "")
                raise WarehouseValidationError(
                    f"На складе {updated.warehouse} уже есть партия {label}: перемещение слило бы "
                    "две партии. Проверь оба склада."
                )
            event_type = "warehouse.transferred"
            details = {
                "from_warehouse": current.warehouse, "to_warehouse": updated.warehouse,
                "from": current.storage_location, "to": updated.storage_location,
                "grn": updated.grn, "package": updated.package,
                "inbound": str(updated.inbound), "written_off": str(updated.written_off),
                "balance": str(updated.balance),
            }
        uow.warehouse.add(updated)
        uow.audit.add(
            AuditEvent(
                id=uuid4(), aggregate_id=updated.id, event_type=event_type,
                actor=command.actor, occurred_at=command.now, details=details,
            )
        )
        uow.commit()
        return updated


def correct_lot_location(command: CorrectLotLocationCommand, uow: UnitOfWork) -> StockLot:
    with uow, rack_layout_held(uow):
        current = _versioned(command.lot_id, command.expected_version, uow)
        updated = current.correct_location(command.storage_location)
        if updated == current:
            return current
        uow.warehouse.add(updated)
        uow.audit.add(
            AuditEvent(
                id=uuid4(), aggregate_id=updated.id, event_type="warehouse.location_corrected",
                actor=command.actor, occurred_at=command.now,
                details={"from": current.storage_location, "to": updated.storage_location},
            )
        )
        uow.commit()
        return updated


def edit_lot_identity(command: EditLotIdentityCommand, uow: UnitOfWork) -> StockLot:
    with uow:
        current = _versioned(command.lot_id, command.expected_version, uow)
        updated = current.edit_identity(
            article=command.article,
            name=command.name,
            series=command.series,
        )
        if updated == current:
            return current
        uow.warehouse.add(updated)
        uow.audit.add(
            AuditEvent(
                id=uuid4(), aggregate_id=updated.id, event_type="warehouse.identity_edited",
                actor=command.actor, occurred_at=command.now,
                details={
                    "article": updated.article,
                    "name": updated.name,
                    "series": updated.series,
                },
            )
        )
        uow.commit()
        return updated


LotRowChange = tuple[str, str, str, str]  # field, sheet column, было, стало
ROW_EDIT_QUANTITY_REFUSAL = (
    "Количество правкой строки не меняется: ПРИХОД, СПИСАНО и РЕЗЕРВ меняются только операциями — "
    "приход, списание, возврат; резерв — через комплектацию."
)
ROW_EDIT_TYPE_HINT = "Тип — из справочника типов склада (Ещё → Типы)"


def _row_item_type(current: StockLot, raw: object, uow: UnitOfWork) -> str:
    """The type a row edit sets: unchanged or empty passes as sent; a new type must be one the form offers — the
    dictionary, then the canonical types already on the stock (`reference_fields.listed_item_type`, the same rule as
    «Приход на склад») — and is spelled as that list spells it. A legacy off-list type left as it is stays.
    Runs inside the caller's open unit of work."""
    text = str(raw if raw is not None else "").strip()
    if not text or text == current.item_type.strip():
        return text
    from .reference_fields import listed_item_type  # reference_fields imports this module

    listed = listed_item_type(uow, text)
    if listed is None:
        raise WarehouseValidationError(f"Тип «{text}» не из справочника. {ROW_EDIT_TYPE_HINT}.")
    return listed


def edit_lot_row(command: EditLotRowCommand, uow: UnitOfWork) -> tuple[StockLot, list[LotRowChange]]:
    """SUPPLYMAP stock05EditRow_: set the given fields, journal «было → стало» per field.
    Nothing changed → the lot as it was and no audit event («Изменений нет.»).

    Quantities are refused (warehouse audit, owner 23.11.2026; supersedes the hand edit of 23.10.2026): ПРИХОД,
    СПИСАНО and РЕЗЕРВ move only by operations, each with its own trace."""
    if set(command.changes) & set(LOT_ROW_QUANTITIES):
        raise WarehouseValidationError(ROW_EDIT_QUANTITY_REFUSAL)
    with uow, rack_layout_held(uow, "storage_location" in command.changes):
        current = _versioned(command.lot_id, command.expected_version, uow)
        values = dict(command.changes)
        if "item_type" in values:
            values["item_type"] = _row_item_type(current, values["item_type"], uow)
        updated = current.edit_row(values)
        changes = lot_row_changes(current, updated)
        if not changes:
            return current, []
        details = {
            "grn": updated.grn,
            "package": updated.package,
            "warehouse": updated.warehouse,
            "changes": "; ".join(f"{column}: «{was or '—'}» → «{now or '—'}»" for _, column, was, now in changes),
        }
        for field_name, _, was, now in changes:
            details[f"{field_name}_from"], details[f"{field_name}_to"] = was, now
        uow.warehouse.add(updated)
        uow.audit.add(
            AuditEvent(
                id=uuid4(), aggregate_id=updated.id, event_type="warehouse.row_edited",
                actor=command.actor, occurred_at=command.now, details=details,
            )
        )
        uow.commit()
        return updated, changes


def move_location(command: MoveLocationCommand, uow: UnitOfWork) -> list[StockLot]:
    warehouse = str(command.warehouse or "").strip()
    if warehouse not in {"ЦАР", "ЖУК"}:
        raise WarehouseValidationError("Неизвестный склад")
    source = normalize_location_code(command.source_location)
    target = normalize_location(command.target_location)
    if not storage_location_has_slot(source) and storage_location_has_slot(target):
        raise WarehouseValidationError("Место целиком переносится без ячейки")
    if source == target:
        raise WarehouseValidationError("Новое место совпадает со старым")
    with uow, rack_layout_held(uow):
        current_lots = list(uow.warehouse.at_location(warehouse, source))
        if not current_lots:
            raise WarehouseValidationError(f"На месте {source} ({warehouse}) ничего не лежит")
        moved = []
        for current in current_lots:
            remapped = remap_storage_location(current.storage_location, source, target)
            if remapped is None:
                continue
            updated = current.move(remapped)
            uow.warehouse.add(updated)
            uow.audit.add(AuditEvent(
                id=uuid4(), aggregate_id=updated.id, event_type="warehouse.location_moved",
                actor=command.actor, occurred_at=command.now,
                details={"from": current.storage_location, "to": updated.storage_location},
            ))
            moved.append(updated)
        if not moved:
            raise WarehouseValidationError(f"На месте {source} ({warehouse}) ничего не лежит")
        uow.commit()
        return moved


def warehouse_lots(
    uow: UnitOfWork,
    *,
    limit: int = 200,
    after_id: UUID | None = None,
    query: str = "",
    warehouse: str | None = None,
    include_zero: bool = False,
    sort: str | None = None,
    desc: bool = False,
    group: str = "",
    arrivals_out: dict | None = None,
) -> tuple[list[StockLot], int]:
    """`arrivals_out`, when given and the list is sorted by `received_on`, is filled with the acceptance day of every lot
    of the filter (`lot_arrivals`), so that the caller does not read the same events again for the page."""
    with uow:
        if after_id is not None and uow.warehouse.get(after_id) is None:
            raise KeyError(f"Warehouse cursor not found: {after_id}")
        if sort:
            # The order is the whole filter's, then the page is cut: the cursor is the last lot of the previous page.
            lots = uow.warehouse.filtered(query, warehouse, include_zero)
            receipts: dict = {}
            if sort in STOCK_RECEIPT_SORT_KEYS:  # the document columns read the lot's delivery, as the screen does
                ids = {lot.receipt_id for lot in lots if lot.receipt_id is not None}
                store = getattr(uow, "receipts", None)
                receipts = store.by_ids(ids) if ids and store is not None else {}
            arrived: dict = {}
            if sort == "received_on":  # the acceptance day of each lot, one statement for the whole filter
                from .labels_application import lot_arrivals
                arrived = lot_arrivals(uow, [lot.id for lot in lots])
                if arrivals_out is not None:
                    arrivals_out.update(arrived)
            lots = sort_stock_lots(lots, sort, desc, group, receipts, arrived)
            start = 0
            if after_id is not None:
                start = next((index + 1 for index, lot in enumerate(lots) if lot.id == after_id), len(lots))
            return lots[start:start + limit], len(lots)
        page = getattr(uow.warehouse, "page", None)
        if callable(page):  # one pass over the lots for the page and the count (SqlAlchemyWarehouseRepository)
            lots, total = page(limit, after_id, query, warehouse, include_zero)
            return list(lots), total
        lots = uow.warehouse.list(limit, after_id, query, warehouse, include_zero)
        return list(lots), uow.warehouse.count(query, warehouse, include_zero)


STOCK_RECEIPT_SORT_KEYS = ("invoice_number", "invoice_date", "upd_number", "upd_date", "prd_number", "prd_date")
STOCK_SORT_KEYS = (
    "type", "grn", "balance", "reserved", "available", "lots", "place", "received_on", "series", "article", "name", "warehouse",
    "maker", "maker_article", "supplier_article", "upd_name", "invoice_name", *STOCK_RECEIPT_SORT_KEYS,
)


def _natural(value: str) -> list:
    """Natural order like the screen's `Intl.Collator("ru", {numeric: true, sensitivity: "base"})`: digit runs by value."""
    return [int(part) if index % 2 else part.casefold() for index, part in enumerate(re.split(r"(\d+)", value))]


def sort_stock_lots(
    lots: list[StockLot], sort: str, desc: bool, group: str = "", receipts: Mapping[UUID, object] | None = None,
    arrived: Mapping[UUID, object] | None = None,
) -> list[StockLot]:
    """All lots in the order of the grouped stock table (frontend `warehouseGroups` + `compareArticles`): groups of the
    chosen grouping by name (the empty one last), inside a group the rows by the sorted column's value (numbers by
    value, text and dates naturally), ties by the article key, then the lot id. A row is ONE lot (owner 27.10.2026),
    so the value is the lot's own, never a sum over its article: otherwise the first page holds the top articles and
    the screen re-sorts an incomplete set (owner 28.10). The document columns read the lot's delivery (`receipts`)."""
    if sort not in STOCK_SORT_KEYS:
        raise ValueError(f"Unknown stock sort: {sort}")
    if group not in STOCK_GROUPS:
        raise ValueError(f"Unknown stock group: {group}")
    receipts = receipts or {}
    arrived = arrived or {}

    def value(lot: StockLot):
        if sort in ("balance", "reserved", "available"):
            return getattr(lot, sort)
        if sort == "lots":
            return 1
        if sort in STOCK_RECEIPT_SORT_KEYS:
            field = getattr(receipts.get(lot.receipt_id), sort, None) if lot.receipt_id is not None else None
            return _natural(field.isoformat() if hasattr(field, "isoformat") else str(field or ""))
        if sort == "received_on":  # ISO days sort as text; no known day (old lots, no event) — the empty text first
            day = arrived.get(lot.id)
            return _natural(day.isoformat() if day else "")
        attribute = {"type": "item_type", "place": "storage_location", "maker": "manufacturer"}.get(sort, sort)
        return _natural(str(getattr(lot, attribute) or ""))

    ordered = sorted(lots, key=lambda lot: (_natural(stock_article_key(lot)), str(lot.id)))
    ordered.sort(key=value, reverse=desc)
    group_of = {lot.id: stock_group_value(lot, group) for lot in ordered}
    ordered.sort(key=lambda lot: (not group_of[lot.id], _natural(group_of[lot.id])))
    return ordered


STOCK_GROUPS = ("", "type", "place", "name", "series", "grn")


@dataclass
class StockTotals:
    """Sums of the lots of one group or one article of a group: the numbers do not depend on how many lots a screen loaded."""

    balance: Decimal = Decimal(0)
    reserved: Decimal = Decimal(0)
    available: Decimal = Decimal(0)
    lots: int = 0
    units: set[str] = field(default_factory=set)
    articles: set[str] = field(default_factory=set)
    # The same sums split by unit key (`app.shared.units`; balance, reserve, available): metres, pieces and packs are
    # never added together.
    by_unit: dict[str, list[Decimal]] = field(default_factory=dict)

    def add(self, lot: StockLot, article: str) -> None:
        self.balance += lot.balance
        self.reserved += lot.reserved
        self.available += lot.available
        self.lots += 1
        if lot.unit:
            self.units.add(lot.unit)
        self.articles.add(article)
        sums = self.by_unit.setdefault(unit_key(lot.unit), [Decimal(0), Decimal(0), Decimal(0)])  # «М.» ≡ «м»
        sums[0] += lot.balance
        sums[1] += lot.reserved
        sums[2] += lot.available


def stock_article_key(lot: StockLot) -> str:
    """The article identity of the stock table (frontend `articleKey`): article or name, spaces folded, lower case."""
    identity = " ".join((lot.article or lot.name).split()).lower()
    return identity or f"\u0001грн {lot.grn}/{lot.package}"


def stock_group_value(lot: StockLot, group: str) -> str:
    """The group a lot sits in for the table «группировать» (frontend `warehouseGroups`); "" for no grouping."""
    if group == "type":
        value = lot.item_type
    elif group == "place":
        place = "".join(lot.storage_location.split()).upper()
        found = re.match(r"^(\d+[A-ZА-Я])", place)
        value = found.group(1) if found else lot.storage_location
    elif group == "name":
        value = lot.name
    elif group == "series":
        value = lot.series
    elif group == "grn":
        value = lot.grn
    else:
        value = ""
    return value.strip()


def warehouse_totals(
    uow: UnitOfWork,
    *,
    group: str = "",
    query: str = "",
    warehouse: str | None = None,
    include_zero: bool = False,
) -> tuple[dict[str, StockTotals], dict[tuple[str, str], StockTotals]]:
    """Totals per group and per (group, article) over all lots of the filter: what the grouped stock table shows."""
    if group not in STOCK_GROUPS:
        raise ValueError(f"Unknown stock group: {group}")
    with uow:
        lots = uow.warehouse.filtered(query, warehouse, include_zero)
    groups: dict[str, StockTotals] = {}
    articles: dict[tuple[str, str], StockTotals] = {}
    for lot in lots:
        value = stock_group_value(lot, group)
        article = stock_article_key(lot)
        groups.setdefault(value, StockTotals()).add(lot, article)
        articles.setdefault((value, article), StockTotals()).add(lot, article)
    return groups, articles


@dataclass(frozen=True)
class LotDestination:
    """Where a lot was written off to («Откуда» of its return): the sums are the journal's, not the lot's."""

    name: str
    written_off: Decimal
    returned: Decimal
    outstanding: Decimal
    unit: str
    last_date: datetime


def _destination_label(entry: WriteOffEntry) -> str:
    if entry.kind == "issue":  # a kitting issue names no НАЗНАЧЕНИЕ: its basis is «Выдача <номер заявки>»
        return re.sub(r"^\s*выдача\s*", "", entry.reason, flags=re.IGNORECASE).strip()
    return " ".join(str(entry.purpose or "").split())


def lot_destinations(lot_id: UUID, uow: UnitOfWork) -> list[LotDestination]:
    """Destinations (project number or surname) this lot was written off or issued to, with what is still out
    there (written off − returned from the same destination, case-insensitively), newest write-off first.
    Fully returned destinations and rows that name no destination are left out."""
    with uow:
        if uow.warehouse.get(lot_id) is None:
            raise KeyError(f"Warehouse lot not found: {lot_id}")
        entries = uow.writeoffs.for_lot(lot_id)
    groups: dict[str, dict] = {}
    for entry in sorted(entries, key=lambda item: item.occurred_at):
        if entry.kind == "supplier_return" or not entry.posted:
            continue
        is_return = entry.kind == "return" or (entry.kind == "legacy" and bool(_RETURN_REASON.match(entry.reason)))
        label = _destination_label(entry)
        if not label:
            continue
        group = groups.setdefault(label.casefold(), {
            "name": label, "out": Decimal("0"), "back": Decimal("0"), "unit": entry.unit, "last": None,
        })
        if is_return:
            group["back"] += entry.quantity
            continue
        group["name"], group["unit"] = label, entry.unit or group["unit"]
        group["out"] += entry.quantity
        group["last"] = entry.occurred_at
    result = [
        LotDestination(g["name"], g["out"], g["back"], g["out"] - g["back"], g["unit"], g["last"])
        for g in groups.values() if g["last"] is not None and g["out"] - g["back"] > 0
    ]
    return sorted(result, key=lambda item: item.last_date, reverse=True)


@dataclass(frozen=True)
class ShelfOccupancy:
    warehouse: str
    shelf: str
    occupied: list[str]  # rack codes on the shelf where a lot with a balance lies
    next_number: int | None  # smallest free № on the shelf; None when all 999 are taken


def shelf_occupancy(uow: UnitOfWork, warehouse: str, shelf: str) -> ShelfOccupancy:
    """SK-15: what lies on a shelf and where the next lot may go. Advice only — nothing is refused."""
    if warehouse not in WAREHOUSES:
        raise WarehouseValidationError("Неизвестный склад")
    try:
        code = existing_shelf(shelf)
    except ValueError as error:
        raise WarehouseValidationError(str(error)) from error
    with uow:
        used = list(uow.warehouse.occupied_locations(warehouse))
    return ShelfOccupancy(warehouse, code, places_on_shelf(used, code), next_free_number(used, code))


@dataclass(frozen=True)
class ScanResult:
    """kind «lot»: the lots of the scanned ГРН (one, or every package); «place»: what lies on the place."""

    kind: str
    code: str
    place: str
    lots: list[StockLot]


def scan_stock(uow: UnitOfWork, code: str) -> ScanResult:
    """Скан (Roller_Buyer /api/stock/scan): a ГРН → its lot(s), a place → the lots there.
    Nothing found → KeyError with the text for the storekeeper."""
    scanned = parse_scan(code)
    with uow:
        if scanned.grn is not None:
            lots = [
                lot for lot in uow.warehouse.with_grn_ending(scanned.grn.tail)
                if lot_matches(scanned.grn, lot.grn, lot.package)
            ]
            if lots:
                return ScanResult("lot", scanned.text, "", lots)
        elif scanned.place is not None:
            lots = [lot for lot in uow.warehouse.with_balance_near(scanned.place)
                    if place_matches(scanned.place, lot.storage_location)]
            return ScanResult("place", scanned.text, scanned.place, lots)
    raise KeyError(f"Не найдено: {scanned.text or '—'}")


# ── «Отменить последнее»: the last movement of a lot, taken back by a compensating entry ──────────────────
UNDO_WINDOW = timedelta(minutes=10)
UNDOABLE_EVENTS = frozenset({
    "warehouse.written_off", "warehouse.writeoff_returned", "warehouse.moved", "warehouse.transferred",
})
UNDO_WRITEOFF_REASON = "Возврат: отмена списания"
UNDO_RETURN_REASON = "Отмена возврата"


@dataclass(frozen=True)
class UndoLastCommand:
    lot_id: UUID
    expected_version: int
    actor: Actor
    now: datetime


@dataclass(frozen=True)
class UndoPreview:
    label: str  # «Списание 2 шт · FRX.001»
    occurred_at: datetime


def _age(now: datetime, then: datetime) -> timedelta:
    # SQLite keeps the wall time without a zone (Moscow, as written); PostgreSQL gives aware values.
    if then.tzinfo is None and now.tzinfo is not None:
        then = then.replace(tzinfo=now.tzinfo)
    elif now.tzinfo is None and then.tzinfo is not None:
        now = now.replace(tzinfo=then.tzinfo)
    return now - then


def _last_event(events: list[AuditEvent]) -> AuditEvent | None:
    """Newest first; of events written at the same instant a compensating one comes after the one it undoes."""
    if not events:
        return None
    tied = [event for event in events if event.occurred_at == events[0].occurred_at]
    undone = {str(event.details.get("undo_of")) for event in tied if event.details.get("undo_of")}
    return next((event for event in tied if str(event.id) not in undone), tied[0])


def _number_text(value: object) -> str:
    try:
        return format(Decimal(str(value)).normalize(), "f")
    except (ArithmeticError, ValueError):
        return str(value or "")


def _place_text(value: object) -> str:
    return str(value or "") or "без места"


def _undo_label(event: AuditEvent, lot: StockLot) -> str:
    details = event.details
    unit = f" {lot.unit}" if lot.unit else ""
    if event.event_type == "warehouse.written_off":
        return f"Списание {_number_text(details.get('quantity'))}{unit} · {details.get('purpose') or '—'}"
    if event.event_type == "warehouse.writeoff_returned":
        return f"Возврат {_number_text(details.get('quantity'))}{unit} · {details.get('purpose') or '—'}"
    if event.event_type == "warehouse.moved":
        return f"Перемещение {_place_text(details.get('from'))} → {_place_text(details.get('to'))}"
    return (f"Перемещение {details.get('from_warehouse')} → {details.get('to_warehouse')}, "
            f"место {_place_text(details.get('from'))} → {_place_text(details.get('to'))}")


def _undoable(lot: StockLot, actor: Actor, now: datetime, uow: UnitOfWork) -> AuditEvent:
    """The lot's last movement if the actor may take it back now; else WarehouseValidationError with the reason."""
    event = _last_event(list(uow.warehouse.recent_events(lot.id)))
    if event is None:
        raise WarehouseValidationError("По этой партии нечего отменять.")
    if event.details.get("undo_of"):
        raise WarehouseValidationError("Последнее движение — уже отмена. Если нужно, сделай действие заново.")
    if event.event_type.startswith("warehouse.misreceipt") or any(
            str(event.details.get(key) or "").startswith(prefix) for key in ("purpose", "reason")
            for prefix in (MISRECEIPT_REASON_PREFIX, MISRECEIPT_UNDO_REASON_PREFIX)):
        raise WarehouseValidationError("Это перевод ошибочного прихода в ГП — отменить его можно только «Отменить "
                                       "перевод» в окне «В готовую продукцию…» карточки партии")
    if event.event_type not in UNDOABLE_EVENTS:
        raise WarehouseValidationError(
            f"Последнее по партии — «{event_text(event.event_type, event.details)}»: отменить можно только списание, "
            "возврат или перемещение, сделанные в ERP."
        )
    if (event.details.get("instrument_writeoff_id")
            or any(str(event.details.get(key) or "").startswith(INSTRUMENT_WRITEOFF_PREFIX) for key in ("purpose", "reason"))):
        raise WarehouseValidationError(INSTRUMENT_RETURN_MESSAGE)
    # A kitting issue (and other journal rows) has no audit event on the lot: it must not hide behind the last one.
    later = [
        entry for entry in uow.writeoffs.for_lot(lot.id)
        if entry.kind not in ("writeoff", "return") and _age(entry.occurred_at, event.occurred_at) > timedelta(0)
    ]
    if later:
        kind = WRITEOFF_KIND_LABELS.get(later[-1].kind, later[-1].kind)
        raise WarehouseValidationError(f"После этого движения по партии уже была строка «{kind}» — отмена невозможна.")
    if event.actor.id != actor.id:
        raise WarehouseValidationError(f"Отменить может только тот, кто сделал движение: {event.actor.name}.")
    age = _age(now, event.occurred_at)
    if age > UNDO_WINDOW:
        minutes = int(age.total_seconds() // 60)
        raise WarehouseValidationError(
            f"Отменить можно в течение 10 минут — прошло {minutes} мин. Дальше — обычным списанием, возвратом или "
            "перемещением."
        )
    return event


def undo_preview(lot_id: UUID, actor: Actor, now: datetime, uow: UnitOfWork) -> UndoPreview:
    """What «Отменить последнее» would take back; WarehouseValidationError says why nothing can be."""
    with uow:
        lot = uow.warehouse.get(lot_id)
        if lot is None:
            raise KeyError(f"Warehouse lot not found: {lot_id}")
        event = _undoable(lot, actor, now, uow)
        return UndoPreview(_undo_label(event, lot), event.occurred_at)


def undo_last_movement(command: UndoLastCommand, uow: UnitOfWork) -> tuple[StockLot, str]:
    """Takes back the lot's last write-off, return or move (Roller_Buyer undoLastMove) with a compensating entry:
    the journal stays append-only, both rows are there, the compensating audit event names the one it undoes."""
    with uow:
        current = _versioned(command.lot_id, command.expected_version, uow)
        event = _undoable(current, command.actor, command.now, uow)
        label = _undo_label(event, current)
        details: dict = {"undo_of": str(event.id)}
        if event.event_type in ("warehouse.written_off", "warehouse.writeoff_returned"):
            quantity = Decimal(str(event.details.get("quantity")))
            purpose = str(event.details.get("purpose") or "")
            if event.event_type == "warehouse.written_off":
                if quantity > current.written_off:
                    raise WarehouseValidationError("Списанное уже изменилось — отмена невозможна.")
                updated = current.return_writeoff(quantity, **current.owner_claim())
                kind, reason, event_type = "return", UNDO_WRITEOFF_REASON, "warehouse.writeoff_returned"
            else:
                updated = current.write_off(quantity, disposal=True, **current.owner_claim())
                kind, reason, event_type = "writeoff", UNDO_RETURN_REASON, "warehouse.written_off"
            uow.writeoffs.add(WriteOffEntry.for_lot(
                updated, kind=kind, quantity=quantity, reason=reason, purpose=purpose,
                author=command.actor.name, actor_id=command.actor.id, actor_name=command.actor.name,
                occurred_at=command.now, remaining_after=updated.balance,
            ))
            details.update({"quantity": str(quantity), "reason": reason, "purpose": purpose})
        else:
            source_warehouse = str(event.details.get("from_warehouse") or current.warehouse)
            target_warehouse = str(event.details.get("to_warehouse") or current.warehouse)
            if current.warehouse != target_warehouse or current.storage_location != str(event.details.get("to") or ""):
                raise WarehouseValidationError("Партия уже не там, куда её переместили, — отмена невозможна.")
            updated = current.restore_place(source_warehouse, str(event.details.get("from") or ""))
            if updated.warehouse != current.warehouse:
                occupied = uow.warehouse.by_key(updated.warehouse, updated.grn, updated.package)
                if occupied is not None and occupied.id != updated.id:
                    raise WarehouseValidationError(
                        f"На складе {updated.warehouse} уже есть партия {updated.grn}: вернуть её туда нельзя."
                    )
            event_type = event.event_type
            details.update({"from": current.storage_location, "to": updated.storage_location})
            if event_type == "warehouse.transferred":
                details.update({
                    "from_warehouse": current.warehouse, "to_warehouse": updated.warehouse,
                    "grn": updated.grn, "package": updated.package, "inbound": str(updated.inbound),
                    "written_off": str(updated.written_off), "balance": str(updated.balance),
                })
        uow.warehouse.add(updated)
        uow.audit.add(AuditEvent(
            id=uuid4(), aggregate_id=updated.id, event_type=event_type, actor=command.actor,
            occurred_at=command.now, details=details,
        ))
        uow.commit()
        return updated, label
