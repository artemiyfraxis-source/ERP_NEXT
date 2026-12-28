"""«Приход на склад» (owner 23.10.2026): a delivery header and its lines accepted one by one.

The storekeeper opens a delivery (склад, поставщик, счёт, УПД, назначение по умолчанию, скан УПД), then types the lines
— ideally only article and quantity, the rest is filled from the last lot of the article, the reference DB, the
purchasing nomenclature and the procurement line of the invoice. «Принять» on a line asks for the place and the number
of bags: the line becomes ONE lot through the quick entry's own path (`manual_lot` + `place_manual_lots`: the same row
checks, category GRN allocation and `warehouse.manually_received` event, now with the delivery header), and one label job
with that many copies goes to the print queue in the same transaction. A label that cannot be made never costs the
lot: the lot stays, `label_error` says why."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from io import BytesIO
from pathlib import PurePath
from uuid import UUID, uuid4

from sqlalchemy import text

from app.shared.advisory_lock import lock_key
from app.shared.clock import SHOP_TZ, as_utc
from app.shared.doc_reader.pages import PICTURE_FORMATS, PIXELS_MAX, PictureTooLarge, check_picture
from app.shared.doc_reader.quantities import journal_note
from app.shared.pdf_pages import more_pages_than
from app.shared.events import AuditEvent
from app.shared.rack_layout_lock import is_postgres
from app.shared.file_types import sniffed_type
from app.shared.identity import Actor

from . import receipt_learning, scan_jobs
from .application import ManualStockItem, UnitOfWork, manual_command_fingerprint, manual_lot, place_manual_lots, receipt_audit
from .acceptance import acceptance_event_id, accepted_result
from .grn import GrnCategory, GrnConflict, fingerprint_body
from .domain import (
    RECEIPT_SCAN_PATH,
    ReceiptConflict,
    ReceiptHeader,
    StockLot,
    WarehouseReceipt,
    WarehouseValidationError,
)
from .label_jobs import COPIES_MAX, add_job
from .reference_fields import listed_item_type
from .rack_layout_save import rack_layout_held
from .labels.settings import DEFAULT_PRINT_SETTINGS
from .labels_application import lot_layout_in, tspl_job

RECEIPTS_LIST_LIMIT = 100
SCAN_FILE_LIMIT = 20 * 1024 * 1024
SCAN_KINDS = {"application/pdf": ".pdf", "image/jpeg": ".jpg", "image/png": ".png"}
PLACES_LIMIT = 5
LOT_INFO_FIELDS = ("name", "series", "item_type", "unit", "manufacturer", "datasheet", "certificate", "description",
                   "storage_conditions")
ARTICLE_INFO_FIELDS = (*LOT_INFO_FIELDS, "expiry_date")


class ExpectedInReceiving(RuntimeError):
    """The line is already on its way through «Приёмка»: accepting it here too would count it twice (409)."""


class WireColourUnclear(WarehouseValidationError):
    """A hookup wire whose name nobody looked at says another colour than the document, or its colour is not known (422)."""


# (the lot to be, the lots of its article) → the question about its colour, '' — none, and whether it is a hookup wire
# (`wire_names`). It reads nothing: it runs in the acceptance's transaction, under the rack-layout lock.
WireCheck = Callable[[StockLot, Sequence[StockLot]], tuple[str, bool]]


# (delivery, article) → the receiving line awaiting it (anything with `order_number` and `supplier`) or None.
ExpectedLookup = Callable[[WarehouseReceipt, str], object | None]


# «—» in «№ УПД»: the delivery came without a УПД, so there is no scan to ask for either.
NO_UPD = frozenset({"—", "–", "-"})


def purchase_document(upd_number: str, invoice_number: str) -> str:
    """«УПД № 123» / «счёт № СЧ-45» — the paper that makes a delivery a purchase; '' — none (a «—» УПД is none)."""
    upd, invoice = str(upd_number or "").strip(), str(invoice_number or "").strip()
    return f"УПД № {upd}" if upd and upd not in NO_UPD else f"счёт № {invoice}" if invoice else ""


def check_line(uow: UnitOfWork, receipt: WarehouseReceipt, item: ManualStockItem) -> ManualStockItem:
    """What a line needs before it becomes a lot (owner's intake checks, 03.12.2026): a bought production material
    (PPM) needs the delivery's № УПД (or «—») and, with a number, the scan or ЭДО file — the other routes carry their
    own basis in the ГРН context (акт, документ передачи) or need no papers (GOS / PAM / R&D, contract 23.11); every line
    has a «Тип» from the list (the dictionary, then the types already on the stock — `listed_item_type`, the same rule as
    «Правка строки»), a «Наименование» and a «Место» (owner's audit 23.11: lots without type, name or place). Returns
    the line with the type spelled as the list spells it."""
    if str(item.grn_category or "") == GrnCategory.OLD.value:
        # OLD — an old balance WITHOUT documents (0266): a delivery with a УПД or an invoice is a purchase.
        document = purchase_document(receipt.upd_number, receipt.invoice_number)
        if document:
            raise WarehouseValidationError(f"У поставки есть {document}: это покупка, а не старый остаток — выберите "
                                           "категорию покупки (PPM, PAM, GOS)")
    if str(item.grn_category or "") == GrnCategory.PPM.value:
        upd = receipt.upd_number.strip()
        if not upd:
            raise WarehouseValidationError("Укажите № УПД поставки или «—», если УПД нет")
        if upd not in NO_UPD and not receipt.scan_file.strip():
            raise WarehouseValidationError("Приложите скан или файл УПД поставки")
    missing = [label for label, value in (("тип", item.item_type), ("наименование", item.name),
                                          ("единицу", item.unit), ("место", item.storage_location))
               if not str(value or "").strip()]
    if missing:
        raise WarehouseValidationError("Укажите " + (", ".join(missing[:-1]) + " и " if len(missing) > 1 else "")
                                       + missing[-1])
    listed = listed_item_type(uow, item.item_type)
    if listed is None:
        raise WarehouseValidationError(f"Тип «{str(item.item_type).strip()}» не из списка: выберите тип из списка")
    return replace(item, item_type=listed)


def expected_text(found) -> str:
    supplier = f" ({found.supplier})" if found.supplier else ""
    return f"Позиция ожидается в Приёмке: заказ {found.order_number or '—'}{supplier}. Принять здесь всё равно?"


def _audit(uow, receipt: WarehouseReceipt, event_type: str, actor: Actor, now: datetime, **more) -> None:
    uow.audit.add(AuditEvent(
        id=uuid4(), aggregate_id=receipt.id, event_type=event_type, actor=actor, occurred_at=now,
        details={**receipt_audit(receipt), "warehouse": receipt.warehouse, "purpose": receipt.purpose,
                 "prd_number": receipt.prd_number,
                 "prd_date": receipt.prd_date.isoformat() if receipt.prd_date else "", **more},
    ))


def create_receipt(uow: UnitOfWork, header: ReceiptHeader, actor: Actor, now: datetime) -> WarehouseReceipt:
    return open_or_create_receipt(uow, header, actor, now).receipt


# A delivery has no «closed» state of its own. It is open while it is not finished: a read УПД scan of N lines with all N
# on stock is finished; without a read scan nothing says so — it stays open this long after its last accepted row
# (after its creation while nothing is accepted).
OPEN_RECEIPT_IDLE = timedelta(days=7)
# How many deliveries of one warehouse and № УПД are looked at (newest first) to find the open one.
SAME_UPD_LOOKUP = 20
# SQLite (tests, preview, the shop PC) is one process: this lock stands in for PostgreSQL's advisory lock below.
_create_guard = threading.Lock()
_QUOTES = str.maketrans("", "", "«»\"'“”„")


def supplier_key(name: str) -> str:
    """«ООО "Ромашка"» ≡ ООО «Ромашка» ≡ ооо  ромашка — the same supplier for finding an open delivery."""
    return " ".join(str(name or "").translate(_QUOTES).casefold().split())


def same_upd(a: WarehouseReceipt, b: WarehouseReceipt) -> bool:
    """The same paper УПД: warehouse, № and date equal, the supplier by name (and by ИНН when both have one)."""
    if (a.warehouse, a.upd_number.strip(), a.upd_date) != (b.warehouse, b.upd_number.strip(), b.upd_date):
        return False
    if a.supplier_inn and b.supplier_inn and a.supplier_inn != b.supplier_inn:
        return False
    return supplier_key(a.supplier) == supplier_key(b.supplier)


@dataclass(frozen=True)
class OpenedReceipt:
    receipt: WarehouseReceipt
    found: bool  # an open delivery of the same УПД was returned, nothing was created
    lots_count: int
    earlier: tuple = ()  # (delivery, lot) of the other deliveries of the same УПД — see `earlier_lots`


def open_or_create_receipt(uow: UnitOfWork, header: ReceiptHeader, actor: Actor, now: datetime) -> OpenedReceipt:
    """«Поставка»: a delivery of a supplier + № УПД + date that already has an open one on this warehouse (two tabs, two
    PCs, a reload typing the same УПД) gets THAT delivery back, never a second one. Find-or-create is serialized per
    warehouse and № УПД (PostgreSQL advisory lock for the transaction; a process lock on SQLite). No № УПД or «—» —
    nothing identifies the paper: always a new delivery."""
    receipt = WarehouseReceipt.create(header, now=now, created_by=actor.name)
    upd = receipt.upd_number.strip()
    keyed = bool(upd) and upd not in NO_UPD
    with _create_guard, uow:
        session = getattr(uow, "session", None)
        finder = getattr(uow.receipts, "with_upd", None)
        if keyed and finder is not None:
            if session is not None and is_postgres(session):
                session.execute(text("SELECT pg_advisory_xact_lock(:key)"),
                                {"key": lock_key("warehouse-receipt-upd", f"{receipt.warehouse}|{upd}")})
            for current in finder(receipt.warehouse, upd, SAME_UPD_LOOKUP):
                if same_upd(current, receipt):
                    count = uow.receipts.lots_count([current.id]).get(current.id, 0)
                    if _open_in(uow, current, count, now):
                        return OpenedReceipt(receipt=current, found=True, lots_count=count, earlier=tuple(earlier_lots(uow, current)))
        uow.receipts.add(receipt)
        _audit(uow, receipt, "warehouse.receipt_created", actor, now)
        earlier = tuple(earlier_lots(uow, receipt))
        uow.commit()
    return OpenedReceipt(receipt=receipt, found=False, lots_count=0, earlier=earlier)


def update_receipt(
    uow: UnitOfWork, receipt_id: UUID, version: int, header: ReceiptHeader, actor: Actor, now: datetime,
) -> tuple[WarehouseReceipt, int]:
    """The header retyped under its version (ReceiptConflict — someone saved it first). Returns it and its lot count."""
    with uow:
        current = uow.receipts.get(receipt_id)
        if current is None:
            raise KeyError("Приход не найден")
        if current.version != version:
            raise ReceiptConflict("Приход изменён другим пользователем: обновите и повторите")
        if current.is_closed:
            raise ReceiptConflict(closed_text(current))
        count = uow.receipts.lots_count([receipt_id]).get(receipt_id, 0)
        document = purchase_document(header.upd_number, header.invoice_number)
        if count and document and any(lot.grn_category == GrnCategory.OLD.value for lot in uow.receipts.lots(receipt_id)):
            # 0266: an old balance went on stock without ВК because it had no documents — a УПД or an invoice added
            # afterwards would record a purchase as an old balance.
            raise WarehouseValidationError(f"В поставке уже приняты старые остатки (OLD) без документов: {document} "
                                           "ей не добавить — оформите покупку отдельной поставкой")
        updated = current.edited(header, now=now, has_lots=count > 0)
        uow.receipts.save(updated)
        _audit(uow, updated, "warehouse.receipt_edited", actor, now)
        uow.commit()
    return updated, count


def recent_receipts(uow: UnitOfWork, limit: int = 20) -> list[tuple[WarehouseReceipt, int]]:
    """The newest deliveries with their accepted line counts (to continue one)."""
    with uow:
        receipts = uow.receipts.recent(max(1, min(limit, RECEIPTS_LIST_LIMIT)))
        counts = uow.receipts.lots_count([receipt.id for receipt in receipts])
    return [(receipt, counts.get(receipt.id, 0)) for receipt in receipts]


def moment(value: datetime) -> datetime:
    """A stored moment as an aware UTC value. ERP writes `shop_now()`; SQLite hands it back without its zone (the
    shop wall time), PostgreSQL as timestamptz — a naive one is shop time, never UTC."""
    return as_utc(value if value.tzinfo is not None and value.utcoffset() is not None else value.replace(tzinfo=SHOP_TZ))


def delivery_open(*, upd_lines: int, accepted: int, created_at: datetime, last_accepted_at: datetime | None,
                  now: datetime) -> bool:
    """Still being accepted. A read УПД scan of `upd_lines` lines: open until all of them are on stock, however old. No
    read scan: open for OPEN_RECEIPT_IDLE after its last accepted row (its creation while none is). Moments compared
    as aware UTC values (`moment`): a naive / aware mix never shifts the window by the shop offset."""
    if upd_lines:
        return accepted < upd_lines
    return moment(last_accepted_at or created_at) + OPEN_RECEIPT_IDLE >= moment(now)


def _open_in(uow, receipt: WarehouseReceipt, accepted: int, now: datetime) -> bool:
    from .scan_reading import reading_from_json

    if receipt.is_closed:  # «Закрыть поставку…»: never offered and never joined again
        return False

    file_id = scan_file_id(receipt.scan_file) if receipt.scan_file else None
    reading = reading_from_json(uow.receipts.recognition(file_id)) if file_id is not None else None
    last = getattr(uow.receipts, "last_accepted_at", None)
    return delivery_open(upd_lines=len(reading.lines) if reading is not None else 0, accepted=accepted,
                         created_at=receipt.created_at, last_accepted_at=last(receipt.id) if last and accepted else None,
                         now=now)


def _line_key(article: str, name: str) -> str:
    return " ".join(str(article or name or "").split()).casefold()


def _unaccepted_in(uow, receipt: WarehouseReceipt) -> dict:
    """What the read УПД scan of `receipt` has that is not on stock yet, read in the CALLER's transaction:
    `{lines, accepted, missing: [«артикул — наим.»], finished}`. Every lot of the delivery closes exactly ONE scan line
    (the first still open one that matches its article, supplier article or УПД name). No read scan: `lines` is 0, nothing
    is listed and the delivery is not «finished» (nothing says all of it is on stock)."""
    from .scan_reading import reading_from_json

    file_id = scan_file_id(receipt.scan_file) if receipt.scan_file else None
    reading = reading_from_json(uow.receipts.recognition(file_id)) if file_id is not None else None
    scanned = list(reading.lines) if reading is not None else []
    unmatched = list(scanned)
    for lot in uow.receipts.lots(receipt.id):
        keys = {_line_key(lot.article, lot.name), _line_key(getattr(lot, "supplier_article", ""), ""),
                _line_key(getattr(lot, "upd_name", ""), "")} - {""}
        for index, line in enumerate(unmatched):
            if _line_key(line.article, line.name) in keys:
                del unmatched[index]
                break
    missing = [" — ".join(part for part in (str(line.article or "").strip(), str(line.name or "").strip()) if part)
               for line in unmatched]
    return {"lines": len(scanned), "accepted": len(scanned) - len(missing), "missing": missing,
            "finished": bool(scanned) and not missing}


def unaccepted_lines(uow: UnitOfWork, receipt_id: UUID) -> dict:
    with uow:
        receipt = uow.receipts.get(receipt_id)
        if receipt is None:
            raise KeyError("Приход не найден")
        return _unaccepted_in(uow, receipt)


CLOSED_HINT = "Чтобы принять оставшееся, начните новую поставку с тем же УПД."


def closed_text(receipt: WarehouseReceipt) -> str:
    return f"Поставка закрыта ({receipt.closed_reason}). {CLOSED_HINT}"


def close_receipt(uow: UnitOfWork, receipt_id: UUID, reason: str, actor: Actor, now: datetime) -> WarehouseReceipt:
    """«Закрыть поставку…»: a delivery that will never get all its lines. Journaled with the reason and what was not
    accepted; moves no stock. The delivery's row is locked first (the statement every acceptance of it starts with), and
    the not-accepted lines are counted in the same transaction: a line accepted at that moment is either in the count or
    refused as «поставка закрыта», never on stock in a closed delivery that names it not accepted."""
    with uow:
        receipt_learning.lock_acceptance(uow.session, receipt_id)
        receipt = uow.receipts.get(receipt_id)
        if receipt is None:
            raise KeyError("Приход не найден")
        closed = receipt.closed(reason, by=actor.name, now=now)  # a blank / long reason, already closed
        state = _unaccepted_in(uow, receipt)
        if state["finished"]:
            raise ReceiptConflict("Поставка принята целиком — закрывать нечего")
        uow.receipts.save(closed)
        _audit(uow, closed, "warehouse.receipt_closed", actor, now, reason=closed.closed_reason,
               lines=state["lines"], accepted=state["accepted"], missing="; ".join(state["missing"]))
        uow.commit()
    return closed


def earlier_lots(uow: UnitOfWork, receipt: WarehouseReceipt) -> list[tuple[WarehouseReceipt, StockLot]]:
    """The lots of the OTHER deliveries of the same paper УПД (a closed one, whose lines a new delivery would otherwise
    offer to accept a second time): the window compares typed rows with them."""
    upd = receipt.upd_number.strip()
    finder = getattr(uow.receipts, "with_upd", None)
    if finder is None or not upd or upd in NO_UPD:
        return []
    found = []
    for other in finder(receipt.warehouse, upd, SAME_UPD_LOOKUP):
        if other.id != receipt.id and same_upd(other, receipt):
            found += [(other, lot) for lot in uow.receipts.lots(other.id)]
    return found


def continuable(uow: UnitOfWork, listed: Sequence[tuple[WarehouseReceipt, int]], now: datetime) -> set[UUID]:
    """The deliveries «Продолжить поставку» offers: the open ones (`delivery_open`) — the same rule find-or-create uses."""
    with uow:
        return {receipt.id for receipt, count in listed if _open_in(uow, receipt, count, now)}


def receipt_with_lots(uow: UnitOfWork, receipt_id: UUID) -> tuple[WarehouseReceipt, list[StockLot]]:
    with uow:
        receipt = uow.receipts.get(receipt_id)
        if receipt is None:
            raise KeyError("Приход не найден")
        return receipt, uow.receipts.lots(receipt_id)


def receipt_earlier(uow: UnitOfWork, receipt_id: UUID) -> list[tuple[WarehouseReceipt, StockLot]]:
    with uow:
        receipt = uow.receipts.get(receipt_id)
        return earlier_lots(uow, receipt) if receipt is not None else []


def lot_receipts(uow: UnitOfWork, lots: Iterable[StockLot]) -> dict[UUID, WarehouseReceipt]:
    """The delivery of each lot of a page, read once for the whole page (no lot of a delivery — no read at all)."""
    ids = {lot.receipt_id for lot in lots if lot.receipt_id is not None}
    if not ids:
        return {}
    with uow:
        receipts = getattr(uow, "receipts", None)
        return receipts.by_ids(ids) if receipts is not None else {}


@dataclass(frozen=True)
class AcceptLineCommand:
    receipt_id: UUID
    item: ManualStockItem  # its warehouse is ignored: the delivery's wins
    labels: int
    confirm_expected: bool
    actor: Actor
    now: datetime
    acceptance_id: UUID | None = None
    learning: receipt_learning.LearningChoice | None = None
    confirm_color: bool = False  # the storekeeper typed or confirmed the name of the row himself
    reading: dict | None = None  # what the storekeeper answered about a doubtful quantity: for the journal only


@dataclass(frozen=True)
class AcceptedLine:
    receipt: WarehouseReceipt
    lot: StockLot
    label_job_id: UUID | None
    label_error: str


def _queue_labels(uow, lot: StockLot, copies: int, actor: Actor, now: datetime) -> tuple[UUID | None, str]:
    """One job with `copies` labels of the new lot, in the transaction of the lot. Any failure to make the label is
    reported, never raised: the lot is on stock either way and «Этикетка…» prints it later."""
    session = getattr(uow, "session", None)
    if session is None:
        return None, "Партия принята; очередь печати недоступна — напечатайте этикетку из карточки партии"
    try:
        with session.begin_nested():
            settings = uow.label_settings.load() or DEFAULT_PRINT_SETTINGS
            tspl = tspl_job(lot_layout_in(session, lot, now, settings), settings, copies)
            job_id = add_job(session, tspl=tspl, copies=copies, kind="lot", lot_id=lot.id, created_by=actor.name,
                             now=now)
            # the first print of the lot, journaled like every other print (the lot's history reads it from here)
            uow.audit.add(AuditEvent(
                id=uuid4(), aggregate_id=lot.id, event_type="warehouse.lot_label_requested", actor=actor, occurred_at=now,
                details={"lot_id": str(lot.id), "copies": copies, "job_id": str(job_id), "repeat": False, "ordinal": 1,
                         "by": actor.name, "source": "delivery"}))
            session.flush()
        return job_id, ""
    except Exception as error:  # noqa: BLE001 — a label (fonts, settings, layout) must never cost the accepted lot
        return None, f"Партия принята, этикетка не поставлена в очередь: {error}"


def awaited_text(lines) -> str:
    """The 409 of an old balance whose article is also awaited in «Приёмка» (starts as `expected_text`: the screen offers
    the confirmation on it)."""
    named = "; ".join(f"заказ {line.order_number or '—'}{f' ({line.supplier})' if line.supplier else ''}, "
                      f"{format(Decimal(line.quantity).normalize(), 'f')} {line.unit}".strip() for line in lines[:5])
    more = f" и ещё {len(lines) - 5}" if len(lines) > 5 else ""
    return (f"Позиция ожидается в Приёмке: {named}{more}. Это старый остаток, а не эта поставка? Подтвердите — "
            "поставка из Приёмки останется ждать")


def accept_receipt_line(
    command: AcceptLineCommand, uow: UnitOfWork, expected: ExpectedLookup | None = None,
    *, context_validator=None, awaited: Callable[[str], list] | None = None, wire_check: WireCheck | None = None,
) -> AcceptedLine:
    """«Принять»: the line → one lot of the delivery (НАЗНАЧЕНИЕ: the line's, else the delivery's, else «Склад») and its
    labels into the print queue, one transaction. Row errors are WarehouseValidationError (422); the line awaited in
    «Приёмка» is ExpectedInReceiving (409) until the storekeeper confirms it."""
    # 0 — the lot goes on stock without a label job: «Поставка» prints with its own «Печать» in the row (owner 10.12)
    if not 0 <= command.labels <= COPIES_MAX:
        raise WarehouseValidationError(f"Этикеток — от 0 до {COPIES_MAX}")
    if command.acceptance_id is None:
        raise WarehouseValidationError("Нужен стабильный номер операции приёмки")
    # The line's place is checked (check_line / manual_lot / place_manual_lots) against the layout read in this
    # transaction under the shared rack-layout lock — not a cached one up to 15 s old.
    with uow, rack_layout_held(uow):
        receipt_learning.lock_acceptance(uow.session, command.receipt_id)
        request_fingerprint = fingerprint_body({"receipt_id": str(command.receipt_id),
            "item": manual_command_fingerprint((command.item,)), "labels": command.labels,
            "confirm_expected": command.confirm_expected,
            # only when given: a row sent before the flag existed replays by its old fingerprint
            **({"confirm_color": True} if command.confirm_color else {}),
            "learning": receipt_learning.request_snapshot(command)["learning"]})
        replay = accepted_result(uow, command.acceptance_id)
        if replay is not None:
            if replay["request_fingerprint"] != request_fingerprint:
                raise GrnConflict("Повтор приёмки с тем же номером содержит другие данные")
            return AcceptedLine(receipt=uow.receipts.get(command.receipt_id),
                lot=uow.warehouse.get(UUID(replay["lot_id"])),
                label_job_id=UUID(replay["label_job_id"]) if replay["label_job_id"] else None,
                label_error=replay["label_error"])
        if command.learning is not None:
            previous = receipt_learning.previous_acceptance(uow.session, command)
            if previous is not None:
                result = previous.accepted
                return AcceptedLine(
                    receipt=uow.receipts.get(previous.receipt_id), lot=uow.warehouse.get(previous.lot_id),
                    label_job_id=UUID(result["label_job_id"]) if result["label_job_id"] else None,
                    label_error=result["label_error"],
                )
        receipt = uow.receipts.get(command.receipt_id)
        if receipt is None:
            raise KeyError("Приход не найден")
        if receipt.is_closed:
            raise ReceiptConflict(closed_text(receipt))
        item = replace(
            check_line(uow, receipt, command.item), warehouse=receipt.warehouse,
            purpose=str(command.item.purpose or "").strip() or receipt.purpose,
        )
        draft = manual_lot(item, receipt)
        question, of_a_wire = "", True
        if wire_check is not None:
            question, of_a_wire = wire_check(draft, [lot for lot, _ in uow.warehouse.article_lots(draft.article)])
            if question and not command.confirm_color:
                raise WireColourUnclear(question)
        old = draft.grn_category == GrnCategory.OLD.value
        if (old or not command.confirm_expected) and expected is not None:
            found = expected(receipt, draft.article)
            if found is not None and old:
                # A purchased line (ordered, awaited in «Приёмка») is never an old balance — not even when confirmed.
                raise WarehouseValidationError(f"Позиция ожидается в Приёмке по заказу {found.order_number or '—'}: "
                                               "закупку не принять как старый остаток (OLD)")
            if found is not None:
                raise ExpectedInReceiving(expected_text(found))
        if old and not command.confirm_expected and awaited is not None:
            # An old balance names no supplier or invoice: the article alone finds what is on order. Legitimate (old
            # stock of an article also ordered), but only confirmed, naming the order — never a silent double count.
            lines = awaited(draft.article)
            if lines:
                raise ExpectedInReceiving(awaited_text(lines))
        [placed] = place_manual_lots(uow, [(0, draft)], command.actor, command.now, receipt,
            operation_ids={0: str(command.acceptance_id)}, context_validator=context_validator,
            request_details={"labels": command.labels, "confirm_expected": command.confirm_expected,
                             "learning": receipt_learning.request_snapshot(command)["learning"]})
        job_id, label_error = (_queue_labels(uow, placed.lot, command.labels, command.actor, command.now)
                               if command.labels else (None, ""))
        if command.learning is not None:
            receipt_learning.confirm_line(uow.session, command, receipt, placed.lot, job_id, label_error)
        uow.audit.add(AuditEvent(id=acceptance_event_id(command.acceptance_id), aggregate_id=placed.lot.id,
            event_type="grn.receipt_accepted", actor=command.actor, occurred_at=command.now,
            details={"receipt_id": str(receipt.id), "acceptance_id": str(command.acceptance_id),
                     "lot_id": str(placed.lot.id), "request_fingerprint": request_fingerprint,
                     "label_job_id": str(job_id) if job_id else "", "label_error": label_error,
                     **({"reading": journal_note(command.reading, placed.lot.inbound)} if command.reading else {}),
                     # who (the actor) confirmed which name for which printed line, and what he was asked
                     **({"wire_colour": {"question": question.rsplit(". ", 1)[0], "name": placed.lot.name,
                                         "document": placed.lot.upd_name, **({} if of_a_wire else {"wire": False})}} if question else {})}))
        uow.commit()
    return AcceptedLine(receipt=receipt, lot=placed.lot, label_job_id=job_id, label_error=label_error)


def acceptance_of(uow: UnitOfWork, receipt_id: UUID, acceptance_id: UUID) -> AcceptedLine | None:
    """What one row's «Принять» (by its stable acceptance id) put on stock in this delivery, or None — nothing yet. The
    window asks it after an answer that did not arrive or a 409 «другие данные»: the row is shown accepted with its
    ГРН and never offered as a new line (a new id would make a second lot)."""
    with uow:
        replay = accepted_result(uow, acceptance_id)
        if replay is None or replay.get("receipt_id") != str(receipt_id):
            return None
        lot = uow.warehouse.get(UUID(replay["lot_id"]))
        if lot is None:
            return None
        return AcceptedLine(receipt=uow.receipts.get(receipt_id), lot=lot,
                            label_job_id=UUID(replay["label_job_id"]) if replay.get("label_job_id") else None,
                            label_error=replay.get("label_error", ""))


def checked_scan(file_name: str, content: bytes) -> tuple[str, str]:
    """A scan ERP keeps: its file name (a default one when none came) and what the bytes are (PDF / JPG / PNG)."""
    if not content:
        raise WarehouseValidationError("Файл не передан")
    if len(content) > SCAN_FILE_LIMIT:
        raise WarehouseValidationError("Скан УПД больше 20 МБ")
    kind = sniffed_type(content)
    if kind not in SCAN_KINDS:
        raise WarehouseValidationError("Скан УПД — файл PDF, JPG или PNG")
    if kind != "application/pdf":
        _check_pixels(content, PIXELS_MAX)
    return str(file_name or "").strip() or f"УПД{SCAN_KINDS[kind]}", kind


def _check_pixels(content: bytes, limit: int) -> None:
    try:
        check_picture(content, limit)
    except PictureTooLarge as error:
        raise WarehouseValidationError(str(error)) from None


def as_pdf(name: str, kind: str, content: bytes, *, max_pixels: int | None = None) -> tuple[str, str, bytes]:
    """A scan is kept as PDF (owner 23.10.2026: «хранить надо PDF»): a JPG / PNG becomes a one-page PDF at its own
    resolution (300 dpi when the picture says none). A picture Pillow cannot open is kept as it came.

    More pixels than PIXELS_MAX, or than `max_pixels`, — WarehouseValidationError: the size is read from the header
    before anything is decoded. With `max_pixels` (printing on the МФУ, review of PR #1005) the picture must also open."""
    if kind == "application/pdf":
        return name, kind, content
    from PIL import Image  # only a picture scan needs it

    _check_pixels(content, max_pixels or PIXELS_MAX)
    try:
        with Image.open(BytesIO(content), formats=PICTURE_FORMATS) as picture:
            dpi = picture.info.get("dpi") or (300, 300)
            page = picture if picture.mode in ("L", "RGB") else picture.convert("RGB")
            buffer = BytesIO()
            page.save(buffer, "PDF", resolution=float(dpi[0]) or 300.0)
    except (OSError, ValueError, SyntaxError):  # SyntaxError — Pillow's «broken PNG file»
        if not max_pixels:
            return name, kind, content
        raise WarehouseValidationError("Картинка не читается — загрузите PDF, JPG или PNG") from None
    return str(PurePath(name).with_suffix(".pdf")), "application/pdf", buffer.getvalue()


def store_scan(uow: UnitOfWork, file_name: str, content: bytes, actor: Actor, now: datetime) -> scan_jobs.ScanJob:
    """«Файл…»: the УПД scan kept in the database (as PDF) with a done scan job pointing at it, one transaction — the
    job is the screen's handle while the file is being read (a model takes 8–100 s, longer than a request may)."""
    name, kind, content = as_pdf(*checked_scan(file_name, content), content)
    file_id = uuid4()
    with uow:
        uow.receipts.add_file(file_id, name, kind, content, actor.name, now)
        uow.session.flush()  # the file row before the job points at it
        job = scan_jobs.add_done_job(uow.session, file_id=file_id, requested_by=actor.name, now=now)
        uow.commit()
    return job


def store_edo_file(uow: UnitOfWork, file_name: str, kind: str, content: bytes, actor: Actor,
                   now: datetime) -> scan_jobs.ScanJob:
    """«Файл…» with an ЭДО УПД (XML or ZIP): kept as it came — the delivery's document, never converted — with a done
    scan job; its answer is stored at once by the caller (the file is read exactly, no model)."""
    if len(content) > SCAN_FILE_LIMIT:
        raise WarehouseValidationError("Файл УПД больше 20 МБ")
    suffix = ".zip" if kind == "application/zip" else ".xml"
    file_id = uuid4()
    with uow:
        uow.receipts.add_file(file_id, str(file_name or "").strip() or f"УПД{suffix}", kind, content, actor.name, now)
        uow.session.flush()  # the file row before the job points at it
        job = scan_jobs.add_done_job(uow.session, file_id=file_id, requested_by=actor.name, now=now)
        uow.commit()
    return job


def store_job_scan(uow: UnitOfWork, job_id: UUID, file_name: str, content: bytes, now: datetime) -> str:
    """The scanner agent's file for a claimed job: kept like a hand-uploaded scan (in the name of the storekeeper who
    pressed the button) and the job done, one transaction; returns the file's link. A file ERP does not keep fails the
    job with the reason and raises WarehouseValidationError; KeyError / ScanJobClosed — no such job / not claimed."""
    try:
        name, kind = checked_scan(file_name, content)
    except WarehouseValidationError as error:
        scan_jobs.fail_job(uow, job_id, error=str(error), now=now)
        raise
    name, kind, content = as_pdf(name, kind, content)
    file_id = uuid4()
    with uow:
        session = uow.session
        job = scan_jobs.open_for_result(session, job_id, now)
        uow.receipts.add_file(file_id, name, kind, content, job.requested_by, now)
        session.flush()  # the file row before the job points at it
        scan_jobs.finish_with_file(session, job_id, file_id, now)
        uow.commit()
    return f"{RECEIPT_SCAN_PATH}{file_id}"


SCAN_PAGES_MAX = 20  # sheets of one document; the screens refuse more before the upload (`useUpdScan.ts` SHEETS_MAX)
EDO_KINDS = ("application/xml", "text/xml", "application/zip")
MERGED_PAGES_MAX = 200  # pages of the merged PDF: a stored «sheet» may itself be a PDF of several


@dataclass(frozen=True)
class MergedScan:
    job: scan_jobs.ScanJob  # done, pointing at the merged file
    pages: list[UUID]  # the files of the sheets, in page order


def scan_file_id(link: str) -> UUID | None:
    """The file of a scan link («/api/stock/receipts/files/<id>»); None — not one."""
    link = str(link)
    tail = link[len(RECEIPT_SCAN_PATH):] if link.startswith(RECEIPT_SCAN_PATH) else ""
    try:
        return UUID(tail)
    except ValueError:
        return None


def merge_scans(uow: UnitOfWork, links: Sequence[str], actor: Actor, now: datetime) -> MergedScan:
    """A multi-page УПД scanned sheet by sheet (the flatbed has no feeder): the stored scans, in page order, become ONE
    PDF kept as a new file «УПД.pdf» with a done scan job on it (one transaction). Foreign link / unreadable file /
    over MERGED_PAGES_MAX pages / over 20 MB — WarehouseValidationError."""
    from pypdf import PdfReader, PdfWriter  # only a merge needs it

    if not 2 <= len(links) <= SCAN_PAGES_MAX:
        raise WarehouseValidationError(f"Листов {len(links)}, а склеить можно от 2 до {SCAN_PAGES_MAX}")
    writer = PdfWriter()
    pages: list[UUID] = []
    for link in links:
        page_id = scan_file_id(link)
        found = scan_file(uow, page_id) if page_id is not None else None
        if found is None:
            raise WarehouseValidationError("Скан не найден — загрузите страницу заново")
        name, content = found
        kind = sniffed_type(content)
        try:
            _name, kind, content = as_pdf(name, kind, content)
            if kind != "application/pdf":
                raise ValueError(kind)
            reader = PdfReader(BytesIO(content))
            if more_pages_than(reader, MERGED_PAGES_MAX - len(writer.pages)):
                raise WarehouseValidationError(f"В склеенном скане больше {MERGED_PAGES_MAX} страниц — склеить можно "
                                               f"до {MERGED_PAGES_MAX}")
            for page in reader.pages:
                writer.add_page(page)
        except WarehouseValidationError:
            raise
        except Exception:  # noqa: BLE001 — pypdf raises many types on damaged files
            raise WarehouseValidationError("Страницу скана не удалось прочитать — загрузите её заново") from None
        pages.append(page_id)
    buffer = BytesIO()
    writer.write(buffer)
    merged = buffer.getvalue()
    if len(merged) > SCAN_FILE_LIMIT:
        raise WarehouseValidationError("Скан УПД больше 20 МБ")
    file_id = uuid4()
    with uow:
        uow.receipts.add_file(file_id, "УПД.pdf", "application/pdf", merged, actor.name, now)
        uow.session.flush()
        job = scan_jobs.add_done_job(uow.session, file_id=file_id, requested_by=actor.name, now=now)
        uow.commit()
    return MergedScan(job=job, pages=pages)


def scan_file(uow: UnitOfWork, file_id: UUID) -> tuple[str, bytes] | None:
    with uow:
        return uow.receipts.file(file_id)


def scan_labels(uow: UnitOfWork, file_ids: Sequence[UUID]) -> dict[UUID, tuple[str, str]]:
    """The stored files' names and content types."""
    with uow:
        return uow.receipts.file_labels(file_ids)


def scan_is_edo(uow: UnitOfWork, link: str) -> bool:
    """The delivery's document is an ЭДО file (XML / ZIP): read exactly, there is no scan to read again."""
    file_id = scan_file_id(link)
    return file_id is not None and scan_labels(uow, [file_id]).get(file_id, ("", ""))[1] in EDO_KINDS


def scan_remark(uow: UnitOfWork, link: str) -> str:
    """What was said of the delivery's document when it was read: «Лист 2 «счёт.pdf» — не УПД»; «» — nothing."""
    from .scan_foreign import file_words

    file_id = scan_file_id(link)
    if file_id is None:
        return ""
    with uow:
        return file_words(uow.session, file_id, uow.receipts.recognition(file_id))


def scan_recognition(uow: UnitOfWork, file_id: UUID) -> str:
    """The reading kept with the scan file ('' — not read yet)."""
    with uow:
        return uow.receipts.recognition(file_id)


UPD_LLM_EDITABLE = ("base_url", "model", "fallback_model", "effort")


def upd_llm_settings(uow: UnitOfWork) -> dict:
    """The saved «Распознавание УПД» settings ({} — never saved), the key included: server side only."""
    with uow:
        return uow.upd_llm_settings.load()


def save_upd_llm_settings(uow: UnitOfWork, values: dict, actor: Actor, now: datetime) -> dict:
    """`values`: the editable fields, and `api_key` only when it changes ('' — removed). The journal gets who changed
    what, never the key."""
    with uow:
        before = uow.upd_llm_settings.load()
        uow.upd_llm_settings.save(values, now, actor.name)
        changed = [name for name in UPD_LLM_EDITABLE if name in values and values[name] != before.get(name, "")]
        parts = [f"{name} = {values[name] or 'по умолчанию'}" for name in changed]
        if "api_key" in values and values["api_key"] != before.get("api_key", ""):
            parts.append("ключ API заменён" if values["api_key"] else "ключ API удалён")
        uow.audit.add(AuditEvent(
            id=uuid4(), aggregate_id=UUID(int=0), event_type="warehouse.upd_llm_settings_saved", actor=actor,
            occurred_at=now, details={"message": "; ".join(parts) or "без изменений"},
        ))
        saved = uow.upd_llm_settings.load()
        uow.commit()
    return saved


@dataclass(frozen=True)
class ArticleFacts:
    info: dict | None
    places: list[str]
    lots: tuple[StockLot, ...] = ()  # the lots of the article, the newest first


def article_facts(
    uow: UnitOfWork,
    article: str,
    warehouse: str | None,
    others: Sequence[tuple[str, dict | None]],
) -> ArticleFacts:
    """What «Приход на склад» fills for a typed article: the last lot of it first (every passport field but the expiry
    — a new lot has its own), then `others` in their order — each fills only what is still empty. `source` names
    whatever filled something. `places` — where the article lies with a balance (in `warehouse` when given), the most
    recent first."""
    with uow:
        lots = uow.warehouse.article_lots(article)
    info = {name: "" for name in LOT_INFO_FIELDS}
    info["expiry_date"] = None
    sources: list[str] = []

    def fill(label: str, values: dict | None) -> None:
        if not values:
            return
        filled = False
        for name in ARTICLE_INFO_FIELDS:
            value = values.get(name)
            if value in (None, "") or info[name] not in (None, ""):
                continue
            info[name] = value.isoformat() if isinstance(value, date) else str(value).strip()
            filled = filled or bool(info[name])
        if filled:
            sources.append(label)

    if lots:
        last = lots[0][0]
        fill(f"партия {last.grn}", {name: getattr(last, name) for name in LOT_INFO_FIELDS})
    for label, values in others:
        fill(label, values)
    places = list(dict.fromkeys(
        lot.storage_location for lot, _ in lots
        if lot.balance > 0 and lot.storage_location and (not warehouse or lot.warehouse == warehouse)
    ))[:PLACES_LIMIT]
    return ArticleFacts(info={**info, "source": ", ".join(sources)} if sources else None, places=places,
                        lots=tuple(lot for lot, _ in lots))
