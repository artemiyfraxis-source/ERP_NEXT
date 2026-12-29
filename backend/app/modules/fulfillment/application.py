"""Transactional production-kit reservation and handout use cases."""

from __future__ import annotations

from app.shared.project_identity import Aliases, stable_project_key, current_project_name, ProjectIdentityConflict

from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
import json
import re
from typing import Callable, Collection, Iterable, Mapping, Protocol, Sequence
from uuid import UUID, uuid4, uuid5

from app.modules.procurement.domain import StockCover, project_key
from app.modules.warehouse.domain import (
    ISSUE_WRITEOFF_AUTHOR,
    StockLot,
    WarehouseValidationError,
    WriteOffEntry,
    issue_writeoff_reason,
)
from app.shared.article_match import binding_kind
from app.shared.events import AuditEvent
from app.shared.identity import Actor
from app.shared.notifications import (
    SUPPLY_AUDIENCE,
    NotificationOutbox,
    notification_requested,
    place,
    publish_notification,
)
from app.shared.print_sheet import PrintSheet

from app.shared.units import same_unit_key

from .domain import unit_mismatch
from .domain import (
    DEFAULT_HANDOUT_PLACE,
    EXTRA_AFTER,
    KEEP_KB,
    DuplicateKitRequest,
    FulfillmentKind,
    FulfillmentLine,
    FulfillmentRequest,
    FulfillmentStatus,
    FulfillmentValidationError,
    HandoutKind,
    ItemNeed,
    KitReserve,
    LotSnapshot,
    OverReportCut,
    PortionTake,
    PositionName,
    RESIZE_FROM,
    Receiver,
    item_index_key,
    item_line_key,
    kb_number,
    kb_of,
    portion_group_key,
    project_of,
    require_whole_pieces,
    shown_quantity,
)


class ConcurrentFulfillmentUpdate(RuntimeError):
    pass


class NoFreeStock(FulfillmentValidationError):
    """The chosen lots have nothing left to reserve."""


class FulfillmentRepository(Protocol):
    def get(self, request_id: UUID) -> FulfillmentRequest | None: ...
    def by_idempotency_key(self, key: str) -> FulfillmentRequest | None: ...
    def next_number(self, year: int) -> str: ...
    def live_kit_request(self, project_key: str, item_index: str) -> FulfillmentRequest | None: ...
    def list(self, limit: int = 200, after_id: UUID | None = None) -> Sequence[FulfillmentRequest]: ...
    def for_project(self, project: str) -> Sequence[FulfillmentRequest]: ...
    # The kitting window: every request but «Отменена» of the project НАЗНАЧЕНИЕ names, free text too.
    def kits_of(self, project: str) -> Sequence[FulfillmentRequest]: ...
    def lots_by_ids(self, lot_ids: Collection[UUID]) -> dict[UUID, StockLot]: ...
    def add(self, request: FulfillmentRequest) -> None: ...
    def delete(self, request_id: UUID) -> None: ...
    # «Выдать набранное»: the given lines leave one request for another unchanged; all of them or none.
    def move_lines(self, line_ids: Sequence[UUID], from_request_id: UUID, to_request_id: UUID) -> None: ...
    def open_requests(self) -> Sequence[FulfillmentRequest]: ...
    # Read model for the ETK (`app.workflows.etk_lots`): (project_key, item_index, article, name, grn, package, request number).
    def issued_lots(self, kits: Sequence[tuple[str, str]]) -> Sequence[tuple[str, str, str, str, str, str, str]]: ...
    # «Вернуть на склад»: row locks on the lines being returned (production locks the same rows to take material).
    def lock_lines(self, request_id: UUID, line_ids: Sequence[UUID]) -> None: ...


class LineUseReader(Protocol):
    """What production already took from issued lines, in the caller's transaction: line id → consumed (posted
    reports) + held (material of active and paused work sessions). Lines production never touched may be missing.
    Implemented in `app.workflows.kit_consumed` — fulfillment does not import production."""

    def used(self, line_ids: Sequence[UUID]) -> dict[UUID, Decimal]: ...


class WarehouseRepository(Protocol):
    def get(self, lot_id: UUID) -> StockLot | None: ...
    def list(
        self,
        limit: int = 200,
        after_id: UUID | None = None,
        query: str = "",
        warehouse: str | None = None,
        include_zero: bool = False,
    ) -> Sequence[StockLot]: ...
    def filtered(
        self,
        query: str = "",
        warehouse: str | None = None,
        include_zero: bool = False,
    ) -> Sequence[StockLot]: ...
    def add(self, lot: StockLot) -> None: ...


class AppendOnlyRepository(Protocol):
    def add(self, item) -> None: ...


class AuditRepository(AppendOnlyRepository, Protocol):
    # «Отменить скан» reads the scan's own record back (`SCAN_BOUND` / `SCAN_UNDONE`) in its transaction.
    def for_aggregate(self, aggregate_id: UUID, event_types: tuple[str, ...]) -> Sequence[AuditEvent]: ...


class StockCoverRepository(Protocol):
    """Procurement «Со склада» reserves; optional on the unit of work (`stock_covers`), see `_project_covers`."""

    def active_on_lots(self, lot_ids: Sequence[UUID]) -> Sequence[StockCover]: ...
    def get(self, cover_id: UUID) -> StockCover | None: ...
    # Whether the cover's procurement line still takes «Со склада» back (not cancelled, ordered or bought).
    def cover_open(self, line_id: UUID) -> bool: ...
    def add(self, cover: StockCover) -> None: ...


class KitReserveRepository(Protocol):
    """Techcard reserves of a project КБ; optional on the unit of work (`kit_reserves`), see `_kit_reserves`."""

    def active_on_lots(self, lot_ids: Sequence[UUID]) -> Sequence[KitReserve]: ...
    def for_project(self, project: str) -> Sequence[KitReserve]: ...
    def get(self, reserve_id: UUID) -> KitReserve | None: ...
    def add(self, reserve: KitReserve) -> None: ...


class KitSites(Protocol):
    """Where a kit goes on the shop floor; optional on the unit of work (`kit_sites`), see `handout_place` and
    `mark_ready`. Without it a kit is announced to its requester only and offered «Зона выдачи»."""

    def site_of(self, request: FulfillmentRequest) -> str: ...
    def masters(self, site: str) -> Sequence[UUID]: ...
    def last_handout(self, site: str) -> str | None: ...


class UnitOfWork(Protocol):
    fulfillment: FulfillmentRepository
    warehouse: WarehouseRepository
    writeoffs: AppendOnlyRepository  # the warehouse СПИСАНИЕ journal
    audit: AuditRepository
    outbox: NotificationOutbox

    def __enter__(self): ...
    def __exit__(self, exc_type, exc, traceback): ...
    def commit(self) -> None: ...


@dataclass(frozen=True)
class CreateFulfillmentCommand:
    idempotency_key: str
    purpose: str
    deadline: date | None
    lines: tuple[FulfillmentLine, ...]
    actor: Actor
    now: datetime
    # The lot each line is picked from (IssueForm → queueIssueRequest items {wh, grn, pkt, qty}); None — no lot,
    # the line waits for a delivery. Empty — no line has a lot.
    lot_ids: tuple[UUID | None, ...] = ()
    # shortNote of queueIssueRequest: shortfalls known already while picking («нет на складе» of the calculation form).
    short_note: tuple[str, ...] = ()
    # MAIN — the kit of a КБ (one live per project + КБ); EXTRA — «Довыдача» on top of an issued kit.
    kind: FulfillmentKind = FulfillmentKind.MAIN
    # How many pieces the КБ is (the kitset run, `kb_quantity_of`): a main kit from a kitset is issued in portions by
    # it; None — a manual request, a «Довыдача»: issued whole only.
    kb_quantity: int | None = None
    # A person chose the lots himself («+ Заявка»): with every line covered the request is «Укомплектован» at once, as
    # after «Взять отмеченные». A request made from a project or a calculation stays «Новая».
    picked_by_hand: bool = False


@dataclass(frozen=True)
class VersionedFulfillmentCommand:
    request_id: UUID
    expected_version: int
    actor: Actor
    now: datetime


@dataclass(frozen=True)
class IssueCommand(VersionedFulfillmentCommand):
    """A handout of one request («Выдать комплект», «Выдать набранное»): who received it is required (owner 08.12.2026)."""

    received_by: Receiver


@dataclass(frozen=True)
class BindLotCommand(VersionedFulfillmentCommand):
    line_id: UUID
    lot_id: UUID


@dataclass(frozen=True)
class UnbindLotCommand(VersionedFulfillmentCommand):
    line_id: UUID


@dataclass(frozen=True)
class MarkReadyCommand(VersionedFulfillmentCommand):
    handout_location: str


@dataclass(frozen=True)
class MarkReturnedCommand(VersionedFulfillmentCommand):
    return_location: str


@dataclass(frozen=True)
class ReturnDisposition:
    line_id: UUID
    returned_good: Decimal
    defective_returned: Decimal
    defective_missing: Decimal
    storage_location: str | None = None


@dataclass(frozen=True)
class CompleteReturnCommand(VersionedFulfillmentCommand):
    lines: tuple[ReturnDisposition, ...]


@dataclass(frozen=True)
class OffBookCommand(VersionedFulfillmentCommand):
    """«есть, но не заведено» on one waiting line (`off_book=True`) or the mark removed (`off_book=False`)."""

    line_id: UUID
    off_book: bool = True
    # How much is on the shelf (owner 14.10.2026); None — the whole need. Less than the need splits the line.
    quantity: Decimal | None = None


@dataclass(frozen=True)
class AbsentCommand(VersionedFulfillmentCommand):
    """«нет на складе» on one line without a lot (`absent=True`) or the mark removed (`absent=False`)."""

    line_id: UUID
    absent: bool = True


@dataclass(frozen=True)
class BindProjectLotsCommand:
    """«Запросы на комплектацию»: one item (article + name) gets one or several lots for every КБ of the project at
    once, or «есть, но не заведено» on all its waiting lines. `versions` — the request versions the screen showed."""

    project: str
    article: str
    name: str
    lot_ids: tuple[UUID, ...]
    off_book: bool
    versions: dict[UUID, int]
    actor: Actor
    now: datetime
    # «Сколько есть?» (owner 14.10.2026): only this much of the waiting need is «есть, но не заведено», КБ in order,
    # the line where it runs out is split; None — every waiting line.
    off_book_quantity: Decimal | None = None
    # Скан ГРН (доска набора): only the waiting lines in this unit (`same_unit`) take the lot; None — every line.
    unit: str | None = None
    # Скан ГРН: the server's id of this scan. The bindings and what each took over from a reserve are written in the
    # same transaction as an audit event under it (`SCAN_BOUND`) — «отменить скан» reads them only from there.
    scan_id: UUID | None = None
    # Скан ГРН в заявку без проекта («708К.2 / КБ1», заведена вручную): only this request, `project` empty.
    request_id: UUID | None = None


COVER, KIT_RESERVE = "cover", "kit_reserve"
# The scan's record (aggregate and id = scan_id) and its undo marker (id derived from scan_id: the primary key lets
# only one undo of a scan ever be written, even when two arrive at once).
SCAN_BOUND, SCAN_UNDONE = "fulfillment.pick_scan_bound", "fulfillment.pick_scan_undone"


@dataclass(frozen=True)
class TakenReserve:
    """What one binding took over from a reserve already on the lot: a procurement «Со склада» cover (`COVER`) or a
    techcard reserve (`KIT_RESERVE`), its id and how much — «отменить скан» gives exactly that back."""

    source: str
    reserve_id: UUID
    quantity: Decimal


@dataclass(frozen=True)
class ProjectBinding:
    request_id: UUID
    number: str
    kb: str
    line_id: UUID
    quantity: Decimal
    lot_id: UUID | None = None
    grn: str | None = None
    off_book: bool = False
    taken: tuple[TakenReserve, ...] = ()


@dataclass(frozen=True)
class ProjectBindResult:
    bound: tuple[ProjectBinding, ...]
    short: Decimal  # the item's need the chosen lots did not cover: those lines keep waiting
    unit: str
    requests: tuple[FulfillmentRequest, ...]


def next_request_number(year: int, existing: Sequence[str], last_issued: int = 0) -> str:
    """The next REQ.YY.NNNNNNN: above every number of the year that exists and above the last one ever given out
    (`last_issued`, the year's counter), so a deleted request's number is never given out again."""
    prefix = f"REQ.{year % 100:02d}."
    used = [
        int(value[len(prefix) :])
        for value in existing
        if value.startswith(prefix) and value[len(prefix) :].isdigit()
    ]
    return f"{prefix}{max(max(used, default=0), last_issued) + 1:07d}"


def request_sequence(number: str) -> int:
    """REQ.26.0000018 → 18."""
    tail = str(number or "").rsplit(".", 1)[-1]
    return int(tail) if tail.isdigit() else 0


def kit_key(purpose: str | None) -> tuple[str, str] | None:
    """The project and КБ a kit request is for, normalized as the app compares them: НАЗНАЧЕНИЕ «180К.11 · КБ1 · …» →
    ('180К.11', 'КБ1'). A request without a project or without a КБ → None (any number of those may exist)."""
    project, kb = project_key(project_of(purpose or "")), kb_of(purpose or "")
    return (project, item_index_key(kb)) if project and kb else None


def _picked_lots(command: CreateFulfillmentCommand) -> tuple[UUID | None, ...]:
    if command.lot_ids and len(command.lot_ids) != len(command.lines):
        raise FulfillmentValidationError("Партии указаны не для каждой позиции")
    return command.lot_ids or (None,) * len(command.lines)


def _creation_fingerprint(command: CreateFulfillmentCommand) -> str:
    payload = {
        "purpose": str(command.purpose).strip(),
        "deadline": command.deadline.isoformat() if command.deadline else None,
        "lines": [
            {
                "article": line.article,
                "name": line.name,
                "unit": line.unit,
                "requirement": str(line.requirement),
                **({"lot_id": str(lot_id)} if lot_id else {}),
            }
            for line, lot_id in zip(command.lines, _picked_lots(command))
        ],
        **({"short_note": list(command.short_note)} if command.short_note else {}),
        **({"kind": command.kind.value} if command.kind is not FulfillmentKind.MAIN else {}),
        **({"kb_quantity": command.kb_quantity} if command.kb_quantity is not None else {}),
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256(encoded.encode("utf-8")).hexdigest()


def _versioned(
    request_id: UUID,
    expected_version: int,
    uow: UnitOfWork,
) -> FulfillmentRequest:
    request = uow.fulfillment.get(request_id)
    if request is None:
        raise KeyError(f"Fulfillment request not found: {request_id}")
    if request.version != expected_version:
        raise ConcurrentFulfillmentUpdate("Заявка изменилась после загрузки формы")
    return request


def _project_covers(uow: UnitOfWork, lot: StockLot, purpose: str) -> list[StockCover]:
    """«Со склада» reserves procurement lines of the kit's own project hold on the lot (owner 2026-10-04): the kit
    takes them over first. A cover always sits in the lot's РЕЗЕРВ, so a lot without one has none to look up. A unit
    of work without the procurement covers port (test fakes) takes none."""
    covers = getattr(uow, "stock_covers", None)
    project = project_of(purpose)
    if covers is None or not project or lot.reserved <= 0:
        return []
    return [cover for cover in covers.active_on_lots([lot.id]) if cover.serves_project(project)]


def _serves_kit(reserve: KitReserve, project: str, kb: str | None) -> bool:
    """A techcard reserve serves the project (any КБ when `kb` is None, else only that КБ)."""
    key = project_key(project)
    if not key or key != project_key(reserve.project):
        return False
    return kb is None or (bool(item_index_key(kb)) and item_index_key(kb) == item_index_key(reserve.item_index))


def _kit_reserves(uow: UnitOfWork, lot: StockLot, purpose: str) -> list[KitReserve]:
    """Techcard reserves the kit's own project + КБ hold on the lot: taken over right after the project's covers.
    A request without a project or a КБ, or a unit of work without the port (test fakes), takes none."""
    reserves = getattr(uow, "kit_reserves", None)
    project, kb = project_of(purpose), kb_of(purpose)
    if reserves is None or not project or not kb or lot.reserved <= 0:
        return []
    return [reserve for reserve in reserves.active_on_lots([lot.id]) if _serves_kit(reserve, project, kb)]


def kit_held_on_lot(uow, lot: StockLot, purpose: str) -> Decimal:
    """What the kit of `purpose` takes over first on the lot (`_reserve_for_kit`): its project's «Со склада» covers
    and the techcard reserves of its own КБ — not another КБ's. With ДОСТУПНО it is all the kit can get there."""
    held = sum((cover.quantity for cover in _project_covers(uow, lot, purpose)), Decimal("0"))
    return held + sum((reserve.quantity for reserve in _kit_reserves(uow, lot, purpose)), Decimal("0"))


def project_reserve_by_lot(
    uow, lots: Sequence[StockLot], project: str, kb: str | None = None,
) -> dict[UUID, Decimal]:
    """How much of each lot the project's own reserves hold — «Со склада» covers and techcard reserves (only those of
    `kb` when given, else of every КБ) — the part the project's kit takes first (`_reserve_for_kit`). Every preview and
    picker that shows what a kit can get from a lot adds it to ДОСТУПНО (other projects see plain ДОСТУПНО = БАЛАНС −
    РЕЗЕРВ, which already leaves the reserve out). Without a project or the ports → {}."""
    ids = [lot.id for lot in lots if lot.reserved > 0]
    if not project or not ids:
        return {}
    held: dict[UUID, Decimal] = {}
    covers = getattr(uow, "stock_covers", None)
    if covers is not None:
        for cover in covers.active_on_lots(ids):
            if cover.serves_project(project):
                held[cover.lot_id] = held.get(cover.lot_id, Decimal("0")) + cover.quantity
    reserves = getattr(uow, "kit_reserves", None)
    if reserves is not None:
        for reserve in reserves.active_on_lots(ids):
            if _serves_kit(reserve, project, kb):
                held[reserve.lot_id] = held.get(reserve.lot_id, Decimal("0")) + reserve.quantity
    return held


def reserve_holders(uow, lots: Sequence[StockLot]) -> dict[UUID, list[str]]:
    """Who holds the РЕЗЕРВ of each lot: «Со склада» covers by project, techcard reserves by «project КБ» — for the
    picker to show a lot that is all reserved for other projects (владелец 16.10: «на складе ищет другие позиции, а тут
    нет»). A lot whose reserve none of them explains (kit lines) gets nothing here. Without the ports → {}."""
    ids = [lot.id for lot in lots if lot.reserved > 0]
    holders: dict[UUID, list[str]] = {}
    if not ids:
        return holders
    covers = getattr(uow, "stock_covers", None)
    if covers is not None:
        for cover in covers.active_on_lots(ids):
            if cover.lot_id and cover.project_reference:
                holders.setdefault(cover.lot_id, []).append(cover.project_reference.strip())
    reserves = getattr(uow, "kit_reserves", None)
    if reserves is not None:
        for reserve in reserves.active_on_lots(ids):
            holders.setdefault(reserve.lot_id, []).append(f"{reserve.project} {reserve.item_index}".strip())
    return {lot_id: list(dict.fromkeys(names)) for lot_id, names in holders.items()}


def free_for_project(lot: StockLot, held: dict[UUID, Decimal]) -> Decimal:
    """What a kit of the project can take from the lot: ДОСТУПНО plus the project's own reserve on it."""
    return max(lot.available, Decimal("0")) + held.get(lot.id, Decimal("0"))


# ── Резерв техкарты: ГРН, выбранный в спецификации проекта (T1, 06.10.2026) ────


@dataclass(frozen=True)
class HoldKitReserveCommand:
    """One spec row (project + КБ + article) wants `quantity` («на партию», in the row's `unit`) from `lot_id`.
    `lot_id` None — the row holds nothing (ГРН cleared, units differ, the КБ already went to kitting).
    `expected_lot_version` — the lot version the picker showed: a pick against a lot changed since is refused."""

    project: str
    item_index: str
    article: str
    lot_id: UUID | None
    quantity: Decimal
    unit: str
    actor: Actor
    now: datetime
    expected_lot_version: int | None = None


def same_unit(left: str | None, right: str | None) -> bool:
    """«шт» ≡ «Шт.», «м» ≡ «m» ≡ «пог. м», «уп» ≡ «упак»: a spec row and a lot measured differently never reserve each
    other. One spelling table for kitting, procurement and the stock totals (`app.shared.units`)."""
    return same_unit_key(left, right)


def active_kit_reserves(uow, project: str) -> list[KitReserve]:
    """The project's techcard reserves that still hold something (every КБ). No port or no project → []."""
    reserves = getattr(uow, "kit_reserves", None)
    if reserves is None or not str(project or "").strip():
        return []
    return [reserve for reserve in reserves.for_project(project) if reserve.active]


def _row_reserves(uow, project: str, item_index: str, article: str) -> list[KitReserve]:
    kb, art = item_index_key(item_index), str(article or "").strip()
    return [
        reserve for reserve in active_kit_reserves(uow, project)
        if item_index_key(reserve.item_index) == kb and reserve.article.strip() == art
    ]


def kit_requests_by_kb(uow, project: str) -> dict[str, FulfillmentRequest]:
    """`item_index_key` → the kit request of that КБ of the project (any status but «Отменена»; the first one created
    if an old duplicate is still there)."""
    found: dict[str, FulfillmentRequest] = {}
    if not project_key(project):
        return found
    after, size = None, 500
    while True:
        page = list(uow.fulfillment.list(limit=size, after_id=after))
        for kb, request in kit_requests_of(page, project).items():
            found.setdefault(kb, request)
        if len(page) < size:
            return found
        after = page[-1].id


def kit_requests_of(requests: Iterable[FulfillmentRequest], project: str) -> dict[str, FulfillmentRequest]:
    """The `kit_requests_by_kb` rule over requests already read (in creation order) — e.g. the project's own
    `fulfillment.for_project`, without paging the whole base."""
    key = project_key(project)
    found: dict[str, FulfillmentRequest] = {}
    if not key:
        return found
    for request in requests:
        kb = kb_of(request.purpose)
        if (
            request.kind is FulfillmentKind.MAIN and request.status is not FulfillmentStatus.CANCELLED and kb
            and project_key(project_of(request.purpose)) == key
        ):
            found.setdefault(item_index_key(kb), request)
    return found


def kit_requested_kbs(uow, project: str) -> set[str]:
    """`item_index_key` of every КБ of the project that already has a kit request (any status but «Отменена»): its
    kit holds the lots itself, a techcard reserve next to it would count the same goods twice."""
    return set(kit_requests_by_kb(uow, project))


def refuse_duplicate_kits(requests: Sequence[FulfillmentRequest]) -> None:
    """Two live requests of one project for the same КБ would each take the item's full need from the same lots —
    the reserve doubles (prod 180К.11). Refuse before anything is written; the extra request is cancelled by hand."""
    by_kb: dict[tuple[str, str], list[FulfillmentRequest]] = {}
    for request in requests:
        key = kit_key(request.purpose)
        if key is not None and request.kind is FulfillmentKind.MAIN and request.status is not FulfillmentStatus.CANCELLED:
            by_kb.setdefault(key, []).append(request)
    doubled = [
        f"у {kb} {'две' if len(items) == 2 else len(items)} заявки {'/'.join(sorted(item.number for item in items))}"
        for (_, kb), items in sorted(by_kb.items(), key=lambda pair: _natural_key(pair[0][1]))
        if len(items) > 1
    ]
    if doubled:
        raise DuplicateKitRequest("; ".join(doubled) + " — отмените лишнюю, ничего не привязано")


def binding_details(kd_article: str, position_name: str, lot: StockLot, via: str) -> dict:
    """What a binding log event keeps (owner, 12.10.2026): the КД position, the lot it was bound to and how the two
    matched — `python -m app.workflows.article_bindings_report` turns these into the pairs that warehouse articles
    are normalized by. `match_kind`: exact · fuzzy-<rule> · manual (picked by search, no rule offered it)."""
    return {
        "kd_article": kd_article, "position_name": position_name, "lot_grn": lot.grn, "lot_package": lot.package or "",
        "lot_article": lot.article, "lot_name": lot.name,
        "match_kind": binding_kind(kd_article, position_name, lot.article, lot.name), "via": via,
    }


def _reserve_details(reserve: KitReserve, quantity: Decimal) -> dict:
    return {
        "quantity": format(quantity.normalize(), "f"), "unit": reserve.unit, "holder": reserve.label,
        "article": reserve.article, "grn": reserve.grn, "kit_reserve_id": str(reserve.id),
    }


def release_kit_reserves(
    reserves: Sequence[KitReserve], actor: Actor, now: datetime, uow, lots: dict[UUID, StockLot] | None = None,
    reason: str = "",
) -> dict[UUID, StockLot]:
    """Give the reserves back to their lots: РЕЗЕРВ goes down by what each still holds, the reserve keeps its trace
    (`released_at`). The lot is saved under its version, so a concurrent move of the lot refuses the whole step.
    ``reason`` — why, into the audit events. → the lots as saved (a caller reserving next on one of them goes on
    from that version)."""
    lots = {} if lots is None else lots
    for reserve in reserves:
        if not reserve.active:
            continue
        lot = lots.get(reserve.lot_id) or uow.warehouse.get(reserve.lot_id)
        if lot is not None:
            lot = lot.release_reserve(reserve.quantity)
            lots[lot.id] = lot
            uow.warehouse.add(lot)
        details = _reserve_details(reserve, reserve.quantity) | ({"reason": reason} if reason else {})
        uow.kit_reserves.add(reserve.release(now))
        uow.audit.add(AuditEvent(
            id=uuid4(), aggregate_id=reserve.lot_id, event_type="warehouse.kit_reserve_released",
            actor=actor, occurred_at=now, details=details,
        ))
        uow.audit.add(AuditEvent(
            id=uuid4(), aggregate_id=reserve.id, event_type="fulfillment.kit_reserve_released",
            actor=actor, occurred_at=now, details=details,
        ))
    return lots


def _project_covered(uow, lot: StockLot, project: str) -> Decimal:
    """What the project's procurement «Со склада» covers already hold on the lot: its kit takes them first, so the
    techcard reserve does not hold that part a second time."""
    covers = getattr(uow, "stock_covers", None)
    if covers is None or lot.reserved <= 0:
        return Decimal("0")
    return sum(
        (cover.quantity for cover in covers.active_on_lots([lot.id]) if cover.serves_project(project)), Decimal("0"),
    )


def _stock_scope(lot: StockLot, project: str, uow, aliases: Aliases | None = None) -> dict:
    """CSM belongs to the accepted production project, never to customer-name text. `aliases` — the rename history a caller
    with many lots and projects has already read."""
    if lot.grn_category != "CSM" or lot.grn_contract_version is None:
        return {}
    stable = project
    if hasattr(uow, "session"):
        try:
            if project_key(current_project_name(uow.session, project, aliases)) != project_key(project):
                raise WarehouseValidationError("Давальческий материал: выберите актуальный проект, прежнее имя не допускается")
            stable = stable_project_key(uow.session, project, aliases)
        except ProjectIdentityConflict as error:
            raise WarehouseValidationError("Неоднозначная история проекта давальческого материала") from error
    if not lot.csm_project_id or not project or project_key(stable) != project_key(lot.csm_project_id):
        raise WarehouseValidationError("Давальческий материал предназначен для другого проекта (заказа клиента)")
    return {"owner_id": lot.material_owner_id,
            "customer_order": (lot.grn_context or {}).get("customer_order"), "project_id": lot.csm_project_id}


def hold_kit_reserve(command: HoldKitReserveCommand, uow) -> KitReserve | None:
    """The spec row's techcard reserve follows its ГРН: one active reserve per project + КБ + article. Holds
    min(«на партию» − the project's covers on the lot, ДОСТУПНО + what this row already holds there) — partial when
    the lot has less; a lot in another unit holds nothing. A re-pick moves the reserve, `lot_id` None releases it, an
    unchanged row is left alone. The caller commits. → the active reserve, or None."""
    if getattr(uow, "kit_reserves", None) is None:
        return None
    project, item_index = str(command.project or "").strip(), str(command.item_index or "").strip()
    article = str(command.article or "").strip()
    if not project or not item_index or not article:
        raise FulfillmentValidationError("Для резерва техкарты нужны проект, КБ и артикул")
    current = _row_reserves(uow, project, item_index, article)
    lot = None
    if command.lot_id is not None:
        lot = uow.warehouse.get(command.lot_id)
        if lot is None:
            raise FulfillmentValidationError("Партия склада не найдена — выберите ГРН заново")
        if command.expected_lot_version is not None and lot.version != command.expected_lot_version:
            raise ConcurrentFulfillmentUpdate("Партия на складе изменилась после загрузки списка — обновите и выберите снова")
        lot.assert_issuable(on_date=command.now.date())
        lot.assert_owner(**_stock_scope(lot, project, uow))
    wanted = Decimal("0")
    if lot is not None and command.quantity > 0 and same_unit(command.unit, lot.unit):
        own = sum((reserve.quantity for reserve in current if reserve.lot_id == lot.id), Decimal("0"))
        need = command.quantity - _project_covered(uow, lot, project)
        wanted = max(min(need, max(lot.available, Decimal("0")) + own), Decimal("0"))
    if lot is not None and len(current) == 1 and current[0].lot_id == lot.id and current[0].quantity == wanted:
        return current[0]
    if not current and wanted <= 0:
        return None
    lots = release_kit_reserves(current, command.actor, command.now, uow, {lot.id: lot} if lot is not None else None)
    if wanted <= 0:
        return None
    held = lots[lot.id].reserve(wanted, **_stock_scope(lot, project, uow), on_date=command.now.date())
    uow.warehouse.add(held)
    reserve = KitReserve(
        id=uuid4(), project=project, item_index=item_index, article=article, lot_id=held.id,
        warehouse=held.warehouse, grn=held.grn, package=held.package, unit=held.unit, quantity=wanted,
        created_at=command.now, created_by=command.actor.name,
    )
    uow.kit_reserves.add(reserve)
    details = {**_reserve_details(reserve, wanted), **binding_details(reserve.article, "", held, "kitset")}
    uow.audit.add(AuditEvent(
        id=uuid4(), aggregate_id=held.id, event_type="warehouse.kit_reserve_held",
        actor=command.actor, occurred_at=command.now, details=details,
    ))
    uow.audit.add(AuditEvent(
        id=uuid4(), aggregate_id=reserve.id, event_type="fulfillment.kit_reserve_held",
        actor=command.actor, occurred_at=command.now, details=details,
    ))
    return reserve


def _take_over_covers(
    covers: Sequence[StockCover],
    amount: Decimal,
    request: FulfillmentRequest,
    lot: StockLot,
    actor: Actor,
    now: datetime,
    uow: UnitOfWork,
    taken: list[TakenReserve] | None = None,
) -> Decimal:
    """Move up to `amount` of those reserves to the kit line. The lot's РЕЗЕРВ does not change for that part — it
    only changes holder (procurement cover → kit line); the cover keeps how much and which request took it.
    `taken` collects what moved, for an undo."""
    left = amount
    for cover in covers:
        if left <= 0:
            break
        take = min(cover.quantity, left)
        uow.stock_covers.add(cover.consume(take, request.number))
        if taken is not None:
            taken.append(TakenReserve(COVER, cover.id, take))
        details = {
            "quantity": format(take.normalize(), "f"),
            "unit": cover.unit,
            "holder": cover.label,
            "procurement_line_id": str(cover.line_id),
            "cover_id": str(cover.id),
            "request": request.number,
        }
        uow.audit.add(AuditEvent(
            id=uuid4(), aggregate_id=lot.id, event_type="warehouse.procurement_reserve_taken_by_kit",
            actor=actor, occurred_at=now, details=details,
        ))
        uow.audit.add(AuditEvent(
            id=uuid4(), aggregate_id=cover.line_id, event_type="procurement.stock_cover_taken_by_kit",
            actor=actor, occurred_at=now, details={**details, "legacy_id": cover.legacy_id},
        ))
        left -= take
    return amount - left


def _take_over_kit_reserves(
    reserves: Sequence[KitReserve],
    amount: Decimal,
    request: FulfillmentRequest,
    lot: StockLot,
    actor: Actor,
    now: datetime,
    uow: UnitOfWork,
    taken: list[TakenReserve] | None = None,
) -> Decimal:
    """Move up to `amount` of the КБ's techcard reserves to the kit line — the lot's РЕЗЕРВ keeps that part, only the
    holder changes (techcard → kit line), as with `_take_over_covers`."""
    left = amount
    for reserve in reserves:
        if left <= 0:
            break
        take = min(reserve.quantity, left)
        uow.kit_reserves.add(reserve.consume(take, request.number))
        if taken is not None:
            taken.append(TakenReserve(KIT_RESERVE, reserve.id, take))
        details = {
            "quantity": format(take.normalize(), "f"),
            "unit": reserve.unit,
            "holder": reserve.label,
            "kit_reserve_id": str(reserve.id),
            "request": request.number,
        }
        uow.audit.add(AuditEvent(
            id=uuid4(), aggregate_id=lot.id, event_type="warehouse.kit_reserve_taken_by_kit",
            actor=actor, occurred_at=now, details=details,
        ))
        uow.audit.add(AuditEvent(
            id=uuid4(), aggregate_id=reserve.id, event_type="fulfillment.kit_reserve_taken",
            actor=actor, occurred_at=now, details=details,
        ))
        left -= take
    return amount - left


def _kit_lot_scope(lot: StockLot, project: str, uow, on_date: date, aliases: Aliases | None = None) -> dict:
    """The one gate before a kit of `project` reserves from the lot: the place is issuable (no hold, quarantine or
    expired shelf life) and customer-supplied material belongs to this project. → the owner scope for `reserve`;
    raises `WarehouseValidationError` otherwise."""
    scope = _stock_scope(lot, project, uow, aliases)
    lot.assert_issuable(on_date=on_date)
    lot.assert_owner(**scope)
    return scope


def kit_lot_refusal(lot: StockLot, project: str, uow, on_date: date, aliases: Aliases | None = None) -> str | None:
    """Why a kit of `project` may not reserve from the lot (the text `_reserve_for_kit` would refuse with), None — it
    may. «Найдено на складе», «Набрать найденное» and «Скан ГРН» skip such lots instead of failing on them."""
    try:
        _kit_lot_scope(lot, project, uow, on_date, aliases)
    except WarehouseValidationError as error:
        return str(error)
    return None


def _own_on_lots(uow, lots: Sequence[StockLot], purpose: str) -> tuple[dict[UUID, Decimal], dict[UUID, Decimal]]:
    """What the kit of `purpose` holds on each of the lots: (the techcard reserves of its own КБ, its project's «Со склада»
    covers) — `kit_held_on_lot` of many lots in one read of each."""
    project, kb = project_of(purpose), kb_of(purpose)
    ids = [lot.id for lot in lots if lot.reserved > 0]
    kit: dict[UUID, Decimal] = {}
    covered: dict[UUID, Decimal] = {}
    if not project or not ids:
        return kit, covered
    reserves, covers = getattr(uow, "kit_reserves", None), getattr(uow, "stock_covers", None)
    for reserve in reserves.active_on_lots(ids) if reserves is not None and kb else ():
        if _serves_kit(reserve, project, kb):
            kit[reserve.lot_id] = kit.get(reserve.lot_id, Decimal("0")) + reserve.quantity
    for cover in covers.active_on_lots(ids) if covers is not None else ():
        if cover.serves_project(project):
            covered[cover.lot_id] = covered.get(cover.lot_id, Decimal("0")) + cover.quantity
    return kit, covered


def own_first(
    need: Decimal, stages: Sequence[Sequence[UUID]], pools: Sequence[Mapping[UUID, Decimal]],
    limits: Mapping[UUID, Decimal] | None = None,
) -> dict[UUID, Decimal]:
    """How much an automatic pick takes from each lot (29.12.2026): what is the kit's own first, over ALL the lots of a
    stage — `pools` in order: the КБ's techcard reserve (nobody else may take it), the project's covers (its other КБ may),
    then ДОСТУПНО (everybody may) — each pool in the order of the lots, so the free stock still goes by ГРН. Else a free
    lot was taken while the own reserve lay idle on the next one, and another project was told «не хватает» though stock
    covered both. Usually one stage, all the lots; a lot a scan named and the lots the screen showed come as earlier
    stages and give all they can before the rest. `limits` — the most a lot may give."""
    plan: dict[UUID, Decimal] = {}
    for stage in stages:
        for pool in pools:
            for lot_id in stage:
                had = plan.get(lot_id, Decimal("0"))
                part = min(need, max(pool.get(lot_id, Decimal("0")), Decimal("0")))
                if limits is not None:
                    part = min(part, limits.get(lot_id, Decimal("0")) - had)
                if part > 0:
                    plan[lot_id] = had + part
                    need -= part
    return plan


def _reserve_for_kit(
    request: FulfillmentRequest,
    lot: StockLot,
    wanted: Decimal,
    actor: Actor,
    now: datetime,
    uow: UnitOfWork,
    taken_over: list[TakenReserve] | None = None,
    kit_first: bool = False,
) -> tuple[Decimal, StockLot]:
    """How much of `wanted` the kit gets from the lot: the project's «Со склада» reserve first, then the techcard
    reserve of its own project + КБ, then ДОСТУПНО. → (given, the lot to save). `taken_over` collects the reserves
    that changed holder. `kit_first` (an automatic pick, `own_first`) — the КБ's techcard reserve before the project's:
    the other КБ of the project may still need the latter."""
    scope = _kit_lot_scope(lot, project_of(request.purpose), uow, now.date())
    covers = _project_covers(uow, lot, request.purpose)
    reserves = _kit_reserves(uow, lot, request.purpose)
    held = sum((cover.quantity for cover in covers), Decimal("0"))
    held += sum((reserve.quantity for reserve in reserves), Decimal("0"))
    give = min(wanted, max(lot.available, Decimal("0")) + held)
    if give <= 0:
        return Decimal("0"), lot
    taken = Decimal("0")
    steps = ((_take_over_covers, covers), (_take_over_kit_reserves, reserves))
    for take_over, own in reversed(steps) if kit_first else steps:
        taken += take_over(own, give - taken, request, lot, actor, now, uow, taken_over)
    rest = give - taken
    # Even a pure transfer of an existing reserve must CAS against a concurrent quality decision.
    return give, (lot.reserve(rest, **scope, on_date=now.date()) if rest > 0
                  else replace(lot, version=lot.version + 1))


def _audit(
    request: FulfillmentRequest,
    event_type: str,
    actor: Actor,
    now: datetime,
    details: dict,
    uow: UnitOfWork,
) -> None:
    uow.audit.add(
        AuditEvent(
            id=uuid4(),
            aggregate_id=request.id,
            event_type=event_type,
            actor=actor,
            occurred_at=now,
            details=details,
        )
    )


def _audit_closed_on_issue(
    before: FulfillmentRequest,
    after: FulfillmentRequest,
    actor: Actor,
    now: datetime,
    uow: UnitOfWork,
) -> None:
    """A full issue closes the kit (owner 08.12.2026): «Готово» set by the issue gets the same journal entry as the
    old «Закрыть» button (`close_issued`), marked as closed by the issue."""
    if before.status is not FulfillmentStatus.DONE and after.status is FulfillmentStatus.DONE:
        _audit(after, "fulfillment.closed", actor, now, {"on_issue": True}, uow)


def _audit_auto_complete(
    before: FulfillmentRequest,
    after: FulfillmentRequest,
    actor: Actor,
    now: datetime,
    uow: UnitOfWork,
) -> None:
    """The pick closed the last open line: «Укомплектован» set by itself gets the same journal entry as the button."""
    if before.status is not FulfillmentStatus.COMPLETE and after.status is FulfillmentStatus.COMPLETE:
        _audit(after, "fulfillment.completed", actor, now, {"auto": True}, uow)


def _kit_sites(uow: UnitOfWork) -> KitSites | None:
    return getattr(uow, "kit_sites", None)


def handout_place(request: FulfillmentRequest, uow: UnitOfWork) -> str:
    """The place «Отправить на выдачу» offers (owner, G1-T3 05.10.2026): the last one used for a kit of the same
    site, otherwise «Зона выдачи». The storekeeper may change it before sending."""
    sites = _kit_sites(uow)
    if sites is None:
        return DEFAULT_HANDOUT_PLACE
    return sites.last_handout(sites.site_of(request)) or DEFAULT_HANDOUT_PLACE


def create_fulfillment(
    command: CreateFulfillmentCommand,
    uow: UnitOfWork,
) -> FulfillmentRequest:
    with uow:
        key = str(command.idempotency_key or "").strip()
        if not key:
            raise FulfillmentValidationError("Idempotency key обязателен")
        fingerprint = _creation_fingerprint(command)
        existing = uow.fulfillment.by_idempotency_key(key)
        if existing is not None:
            if existing.source_fingerprint != fingerprint:
                raise FulfillmentValidationError(
                    "Idempotency key уже использован для другой заявки"
                )
            return existing
        kit = kit_key(command.purpose) if command.kind is FulfillmentKind.MAIN else None
        live = uow.fulfillment.live_kit_request(*kit) if kit is not None else None
        if live is not None:
            raise DuplicateKitRequest(
                f"Заявка на {kit[1]} проекта {project_of(command.purpose)} уже есть: {live.number} («{live.state_word}»)"
            )
        request = FulfillmentRequest.create(
            number=uow.fulfillment.next_number(command.now.year),
            source_idempotency_key=key,
            source_fingerprint=fingerprint,
            requester=command.actor.name,
            requester_id=command.actor.id,
            purpose=command.purpose,
            deadline=command.deadline,
            lines=command.lines,
            created_at=command.now,
            kind=command.kind,
            kb_quantity=command.kb_quantity,
        )
        # issueCreateTasks_: a line with a picked lot reserves min(need, БАЛАНС − РЕЗЕРВ) right away; what the lot
        # does not cover becomes a row without a lot (waits for a delivery, shows in НЕДОБОР); a lot that is gone or
        # empty leaves the whole line waiting. The request stays «Новая» — except one whose lots a person chose and
        # which they cover in full (`picked_by_hand`, walkthrough 26.12: it waited for one more press).
        reserved = 0
        shortfall = [str(note).strip() for note in command.short_note if str(note).strip()]
        for line, lot_id in zip(command.lines, _picked_lots(command)):
            if lot_id is None:
                continue
            lot = uow.warehouse.get(lot_id)
            if lot is None:
                shortfall.append(f"{line.name}: партия не найдена на складе ({_display_number(line.requirement)})")
                continue
            refused = unit_mismatch(lot.unit, line.unit)
            if refused:  # the line waits; the need keeps its unit
                shortfall.append(f"{line.name} ({lot.grn}): {refused}")
                continue
            # The project's «Со склада» reserve on this lot counts as the kit's own (taken over first).
            give, reserved_lot = _reserve_for_kit(request, lot, line.requirement, command.actor, command.now, uow)
            if give < line.requirement:
                package = f"·пак.{lot.package}" if lot.package else ""
                shortfall.append(f"{line.name} ({lot.grn}{package}): −{_display_number(line.requirement - give)}")
            if give <= 0:
                continue
            snapshot = LotSnapshot(
                lot_id=lot.id,
                warehouse=lot.warehouse,
                grn=lot.grn,
                package=lot.package,
                storage_location=lot.storage_location,
            )
            request = request.bind_line(line.id, snapshot, give, lot.unit, touch=False)
            uow.warehouse.add(reserved_lot)
            reserved += 1
        written = bool(command.lot_ids or command.short_note)
        created = request
        if command.picked_by_hand and request.fully_reserved:
            request = request.mark_complete().stamped(command.now)
        request = replace(request, version=1, shortfall_note="; ".join(shortfall) if written else None)
        uow.fulfillment.add(request)
        _audit(request, "fulfillment.created", command.actor, command.now, {
            "number": request.number, "reserved": reserved, "shortfall": request.shortfall,
        }, uow)
        _audit_auto_complete(created, request, command.actor, command.now, uow)
        uow.commit()
        return request


@dataclass(frozen=True)
class ExtraIssueLine:
    article: str
    name: str
    unit: str
    quantity: Decimal


@dataclass(frozen=True)
class CreateExtraIssueCommand:
    """«Довыдать»: positions of an issued kit handed out on top of it, with the reason (owner, 10.10.2026: the kit
    goes out exactly to the need, a shortage is added later)."""

    request_id: UUID
    idempotency_key: str
    reason: str
    lines: tuple[ExtraIssueLine, ...]
    actor: Actor
    now: datetime
    deadline: date | None = None


def create_extra_issue(command: CreateExtraIssueCommand, uow: UnitOfWork) -> FulfillmentRequest:
    """An extra request («Довыдача») for chosen positions of a main kit that went to the shop: the same project and КБ,
    НАЗНАЧЕНИЕ «<kit> · Довыдача: <reason>», lines waiting for a lot like any new request. Not bound by the one-live-
    request-per-КБ rule; a КБ may get several. Positions are those of the kit (article + name + unit)."""
    reason = re.sub(r"\s+", " ", str(command.reason or "")).strip()
    if not reason:
        raise FulfillmentValidationError("Укажите причину довыдачи")
    if not command.lines:
        raise FulfillmentValidationError("Выберите позиции и количество для довыдачи")
    with uow:
        main = uow.fulfillment.get(command.request_id)
        if main is None:
            raise KeyError(f"Fulfillment request not found: {command.request_id}")
    if main.kind is not FulfillmentKind.MAIN:
        raise FulfillmentValidationError("Довыдают по основной заявке КБ, а не по довыдаче")
    if main.status not in EXTRA_AFTER:
        raise FulfillmentValidationError(
            f"Довыдать можно после выдачи комплекта, а заявка {main.number} — «{main.state_word}»"
        )
    known = {_item_key(line.article, line.name) + (line.unit.strip().casefold(),): line for line in main.lines}
    lines = []
    for item in command.lines:
        line = known.get(_item_key(item.article, item.name) + (str(item.unit or "").strip().casefold(),))
        if line is None:
            raise FulfillmentValidationError(f"«{item.name or item.article}» нет в комплекте {main.number}")
        require_whole_pieces(item.quantity, line.unit, f"«{line.name or line.article}»")
        lines.append(FulfillmentLine.create(
            article=line.article, name=line.name, unit=line.unit, requirement=item.quantity,
        ))
    return create_fulfillment(CreateFulfillmentCommand(
        idempotency_key=command.idempotency_key,
        purpose=f"{main.purpose} · Довыдача: {reason}"[:512],
        deadline=command.deadline or command.now.date(),
        lines=tuple(lines),
        actor=command.actor,
        now=command.now,
        kind=FulfillmentKind.EXTRA,
    ), uow)


@dataclass(frozen=True)
class CorrectLineUnitCommand(VersionedFulfillmentCommand):
    line_id: UUID
    unit: str
    quantity: Decimal | None
    reason: str


def correct_line_unit(command: CorrectLineUnitCommand, uow: UnitOfWork) -> FulfillmentRequest:
    """«Исправить единицу позиции» (review of #1297): the need's unit and quantity together, with a reason, journalled
    `fulfillment.line_unit_corrected` (before → after). The project's specification keeps its own unit — the window
    says so. A version that moved on → 409."""
    reason = " ".join(str(command.reason or "").split())
    if not reason:
        raise FulfillmentValidationError("Укажите причину: почему единица позиции неверна")
    if len(reason) > 500:
        raise FulfillmentValidationError("Причина — не длиннее 500 знаков")
    with uow:
        request = _versioned(command.request_id, command.expected_version, uow)
        updated, before = request.correct_line_unit(command.line_id, command.unit, command.quantity)
        updated = updated.stamped(command.now)
        after = next(line for line in updated.lines if line.id == command.line_id)
        uow.fulfillment.add(updated)
        _audit(updated, "fulfillment.line_unit_corrected", command.actor, command.now, {
            "line_id": str(before.id), "article": before.article, "name": before.name,
            "unit_before": before.unit, "unit_after": after.unit,
            "quantity_before": _display_number(before.requirement), "quantity_after": _display_number(after.requirement),
            "reason": reason,
        }, uow)
        uow.commit()
        return updated


def bind_lot(command: BindLotCommand, uow: UnitOfWork) -> FulfillmentRequest:
    with uow:
        request = _versioned(command.request_id, command.expected_version, uow)
        line = next((item for item in request.lines if item.id == command.line_id), None)
        if line is None:
            raise FulfillmentValidationError("Позиция заявки не найдена")
        lot = uow.warehouse.get(command.lot_id)
        if lot is None:
            raise KeyError(f"Warehouse lot not found: {command.lot_id}")
        # A lot in another unit is refused and the line keeps its unit (SUPPLYMAP issueAttachLot_ copied the lot's
        # ЕД.ИЗМ onto the line — owner's walk 09.12). The project's «Со склада» reserve on the lot is the kit's own:
        # taken over before ДОСТУПНО is touched.
        refused = unit_mismatch(lot.unit, line.unit)
        if refused:
            raise FulfillmentValidationError(f"«{line.name or line.article}»: {refused}")
        quantity, reserved_lot = _reserve_for_kit(request, lot, line.requirement, command.actor, command.now, uow)
        if quantity <= 0:
            raise FulfillmentValidationError("У выбранной партии нет доступного остатка")
        snapshot = LotSnapshot(
            lot_id=lot.id,
            warehouse=lot.warehouse,
            grn=lot.grn,
            package=lot.package,
            storage_location=lot.storage_location,
        )
        updated = request.bind_line(line.id, snapshot, quantity, lot.unit).stamped(command.now)
        uow.warehouse.add(reserved_lot)
        uow.fulfillment.add(updated)
        _audit(updated, "fulfillment.lot_bound", command.actor, command.now, {"line_id": str(line.id), "lot_id": str(lot.id), "quantity": str(quantity), **binding_details(line.article, line.name, lot, "line")}, uow)
        _audit_auto_complete(request, updated, command.actor, command.now, uow)
        uow.commit()
        return updated


def unbind_lot(command: UnbindLotCommand, uow: UnitOfWork) -> FulfillmentRequest:
    with uow:
        request = _versioned(command.request_id, command.expected_version, uow)
        line = next((item for item in request.lines if item.id == command.line_id), None)
        if line is None or line.lot is None or line.reserved <= 0:
            raise FulfillmentValidationError("У позиции нет резерва для снятия")
        lot = uow.warehouse.get(line.lot.lot_id)
        if lot is None:
            raise KeyError(f"Warehouse lot not found: {line.lot.lot_id}")
        updated = request.unbind_line(line.id).stamped(command.now)
        uow.warehouse.add(lot.release_reserve(line.reserved))
        uow.fulfillment.add(updated)
        _audit(updated, "fulfillment.lot_unbound", command.actor, command.now, {"line_id": str(line.id), "lot_id": str(lot.id), "quantity": str(line.reserved)}, uow)
        uow.commit()
        return updated


def _off_book_details(line: FulfillmentLine) -> dict:
    return {
        "line_id": str(line.id), "article": line.article, "name": line.name,
        "quantity": _display_number(line.requirement), "unit": line.unit,
    }


def set_off_book(command: OffBookCommand, uow: UnitOfWork) -> FulfillmentRequest:
    """«есть, но не заведено» on a waiting line, or the mark removed. Nothing on the warehouse moves; the audit keeps
    who, when and how much."""
    with uow:
        request = _versioned(command.request_id, command.expected_version, uow)
        line = next((item for item in request.lines if item.id == command.line_id), None)
        if line is None:
            raise FulfillmentValidationError("Позиция заявки не найдена")
        details = _off_book_details(line)
        if command.off_book:
            updated = request.mark_off_book(line.id, command.quantity).stamped(command.now)
            if command.quantity is not None and command.quantity != line.requirement:
                require_whole_pieces(command.quantity, line.unit, "Сколько есть")
            event = "fulfillment.off_book_marked"
            if command.quantity is not None:
                details["quantity"] = _display_number(Decimal(command.quantity))
        else:
            updated = request.clear_off_book(line.id).stamped(command.now)
            event = "fulfillment.off_book_cleared"
        uow.fulfillment.add(updated)
        _audit(updated, event, command.actor, command.now, details, uow)
        _audit_auto_complete(request, updated, command.actor, command.now, uow)
        uow.commit()
        return updated


def set_absent(command: AbsentCommand, uow: UnitOfWork) -> FulfillmentRequest:
    """«нет на складе» (owner 12.10.2026): the storekeeper confirms the part is physically absent. The line stays open
    as a shortage («ждут» on the КБ, НЕДОБОР «(нет на складе)»), «есть, но не заведено» on it is dropped; nothing on
    the warehouse moves. Supply hears it once per mark; the project's «Снабжение» counts the line short, so «Заказать
    недостающее» orders it (that order is idempotent by itself). A repeated press on a line already in the wanted
    state changes nothing — no version bump, no second audit or message — whatever version the screen sent."""
    with uow:
        request = uow.fulfillment.get(command.request_id)
        if request is None:
            raise KeyError(f"Fulfillment request not found: {command.request_id}")
        line = next((item for item in request.lines if item.id == command.line_id), None)
        if line is None:
            raise FulfillmentValidationError("Позиция заявки не найдена")
        if line.absent == command.absent:
            return request
        if request.version != command.expected_version:
            raise ConcurrentFulfillmentUpdate("Заявка изменилась после загрузки формы")
        updated = apply_absent(request, line, command.absent, command.actor, command.now).stamped(command.now)
        uow.fulfillment.add(updated)
        record_absent(updated, line, command.absent, command.actor, command.now, uow)
        uow.commit()
        return updated


def apply_absent(
    request: FulfillmentRequest, line: FulfillmentLine, absent: bool, actor: Actor, now: datetime,
) -> FulfillmentRequest:
    """The mark set (`absent`) or removed on one line of the request, in memory; the caller saves and records."""
    return request.mark_absent(line.id, actor.name, now) if absent else request.clear_absent(line.id)


def record_absent(
    saved: FulfillmentRequest, line: FulfillmentLine, absent: bool, actor: Actor, now: datetime, uow: UnitOfWork,
) -> None:
    """The audit event of «нет на складе» set or removed on `line` (as it was before), and supply told once per mark.
    `saved` is the request as saved (its final version names the message)."""
    details = _off_book_details(line)
    if absent and line.off_book:
        details["off_book_cleared"] = True
    _audit(saved, "fulfillment.absent_marked" if absent else "fulfillment.absent_cleared", actor, now, details, uow)
    if absent:
        kit = f"{saved.purpose}, заявка {saved.number}"
        publish_notification(uow.outbox, notification_requested(
            key=f"fulfillment:{saved.id}:absent:{line.id}:v{saved.version}",
            now=now,
            title=f"Нет на складе: {line.article or line.name}",
            body=(
                f"{line.name} — {_display_number(line.requirement)} {line.unit}. {kit}."
                f"\nОтметил: {actor.name}. Нужна закупка: проект → «Снабжение» → «Заказать недостающее»."
            ),
            kind="absent",
            reference=saved.number,
            audiences=(SUPPLY_AUDIENCE,),
            # «Заказать недостающее» is on the project's card (tab «Снабжение»), SHELL-10.
            link=place("projects", project=project_of(saved.purpose)) if project_of(saved.purpose) else None,
        ))


def _item_key(article: str, name: str) -> tuple[str, str]:
    """The screen's position key (FulfillmentPage ProjectPanel: «article|name», trimmed, case-insensitive)."""
    return str(article or "").strip().casefold(), str(name or "").strip().casefold()


def _natural_key(value: str) -> tuple:
    """«FRX.26.0000010» after «FRX.26.0000009»; «КБ10» after «КБ2»."""
    return tuple(
        (0, int(part), "") if part.isdigit() else (1, 0, part.casefold())
        for part in re.split(r"(\d+)", str(value or "")) if part
    )


def _kit_order(request: FulfillmentRequest) -> tuple:
    """КБ in natural order (КБ1, КБ2 … КБ10), a request without a КБ last; ties by request number."""
    number = kb_number(request.purpose)
    return (number is None, number or 0, request.number)


def _fill_line_fifo(
    request: FulfillmentRequest,
    line_id: UUID,
    lots: Sequence[StockLot],
    current_lots: dict[UUID, StockLot],
    budget: dict[UUID, Decimal] | None,
    actor: Actor,
    now: datetime,
    uow: UnitOfWork,
    details: dict,
    stages: Sequence[Sequence[UUID]] | None = None,
) -> tuple[FulfillmentRequest, Decimal, list[ProjectBinding]]:
    """One waiting line takes what the lots give, in the order given (`_reserve_for_kit`: the project's covers, then
    the КБ's techcard reserve, then ДОСТУПНО). A lot that falls short splits the line and the next lot takes the
    remainder. `current_lots` holds each lot as reserved so far in this transaction; `budget` (lot id → the most it
    may still give, None — no limit) caps a lot below its ДОСТУПНО. → (request, need left uncovered, bindings).

    `stages` — ERP picks the lots («Взять», «Набрать найденное»), not a person: how much each gives is `own_first` over
    these stages. A line writes its lots in the order given, but the next КБ may start from an earlier lot: two picks that
    walk two lots in opposite order are a deadlock PostgreSQL breaks (`api._guarded` → 409 «повторите», nothing written)."""
    kb = kb_of(request.purpose)
    line = next(row for row in request.lines if row.id == line_id)
    need, target = line.requirement, line_id
    if stages is not None:
        fitting = [current_lots[lot.id] for lot in lots if not unit_mismatch(current_lots[lot.id].unit, line.unit)]
        budget = own_first(need, stages, (
            *_own_on_lots(uow, fitting, request.purpose), {lot.id: lot.available for lot in fitting}), budget)
    bound: list[ProjectBinding] = []
    for candidate in lots:
        if need <= 0:
            break
        lot = current_lots[candidate.id]
        if unit_mismatch(lot.unit, line.unit):  # never covers a need in another unit: the line waits, НЕДОБОР says why
            request = request.noted_unit_skip(target, lot.grn, lot.unit)
            continue
        wanted = need if budget is None else min(need, budget.get(lot.id, Decimal("0")))
        if wanted <= 0:
            continue
        taken: list[TakenReserve] = []
        give, reserved_lot = _reserve_for_kit(request, lot, wanted, actor, now, uow, taken, kit_first=stages is not None)
        if give <= 0:
            continue
        before = {row.id for row in request.lines}
        request = request.bind_line(target, LotSnapshot(
            lot_id=lot.id, warehouse=lot.warehouse, grn=lot.grn, package=lot.package,
            storage_location=lot.storage_location,
        ), give, lot.unit)
        current_lots[lot.id] = reserved_lot
        uow.warehouse.add(reserved_lot)
        if budget is not None:
            budget[lot.id] = budget.get(lot.id, Decimal("0")) - give
        bound.append(ProjectBinding(
            request_id=request.id, number=request.number, kb=kb, line_id=target,
            quantity=give, lot_id=lot.id, grn=lot.grn, taken=tuple(taken),
        ))
        _audit(request, "fulfillment.lot_bound", actor, now, {
            "line_id": str(target), "lot_id": str(lot.id), "quantity": str(give), **details,
            **binding_details(line.article, line.name, lot, "project"),
        }, uow)
        need -= give
        if need > 0:  # the lot fell short: the split-off remainder waits for the next lot
            target = next(row.id for row in request.lines if row.id not in before)
    return request, max(need, Decimal("0")), bound


def bind_project_lots(command: BindProjectLotsCommand, uow: UnitOfWork) -> ProjectBindResult:
    """One item of a project gets the chosen lots for every КБ at once, in one transaction (owner 05.10.2026).

    КБ go in natural order, lots FIFO by ГРН number. Each waiting line of the item takes what the current lot gives
    (`_reserve_for_kit`: the project's covers, then the КБ's techcard reserve, then ДОСТУПНО); a lot that falls short
    splits the line and the next lot takes the remainder; what no lot covers stays a waiting line. Lines that already
    have a lot (or «есть, но не заведено») are left alone. `off_book` marks every waiting line of the item instead, or
    only `off_book_quantity` of it: КБ in the same order, the line where the quantity runs out is split like a short
    lot — its covered part is marked, the rest and the lines after it keep waiting (`short`)."""
    with uow:
        key = project_key(command.project)
        wanted_item = _item_key(command.article, command.name)
        if command.request_id is not None and key:
            raise FulfillmentValidationError("Заявка без проекта набирается без проекта")
        if not key and command.request_id is None:
            raise FulfillmentValidationError("Не указан проект")
        if not any(wanted_item):
            raise FulfillmentValidationError("Не указана позиция: артикул или наименование")
        lot_ids = tuple(dict.fromkeys(command.lot_ids))
        if command.off_book and lot_ids:
            raise FulfillmentValidationError("Либо партии, либо «есть, но не заведено» — не вместе")
        if not command.off_book and not lot_ids:
            raise FulfillmentValidationError("Выберите хотя бы одну партию")
        have = command.off_book_quantity
        if have is not None:
            have = Decimal(have)
            if not command.off_book:
                raise FulfillmentValidationError("Количество указывают только для «есть, но не заведено»")
            if not have.is_finite() or have <= 0:
                raise FulfillmentValidationError("Сколько есть — укажите число больше нуля")

        for request_id, version in command.versions.items():
            current = uow.fulfillment.get(request_id)
            if current is None or current.version != version:
                raise ConcurrentFulfillmentUpdate("Заявки проекта изменились после загрузки — обновите экран")

        def waiting(line: FulfillmentLine) -> bool:
            return (
                line.waiting and _item_key(line.article, line.name) == wanted_item
                and (command.unit is None or same_unit(line.unit, command.unit))
            )

        project_requests = [
            request for request in uow.fulfillment.open_requests()
            if (request.id == command.request_id and not project_of(request.purpose) if command.request_id is not None
                else project_key(project_of(request.purpose)) == key)
        ]
        refuse_duplicate_kits(project_requests)
        requests = sorted(
            (request for request in project_requests if any(waiting(line) for line in request.lines)),
            key=_kit_order,
        )
        if not requests:
            where = "В заявке" if command.request_id is not None else f"В заявках проекта {command.project}"
            raise FulfillmentValidationError(
                f"{where} нет позиций «{command.name or command.article}», ждущих партию"
            )
        unseen = [request.number for request in requests if request.id not in command.versions]
        if unseen:
            raise ConcurrentFulfillmentUpdate(
                f"В проекте появились заявки, которых нет на экране ({', '.join(unseen)}) — обновите экран"
            )
        if have is not None:
            waiting_lines = [line for request in requests for line in request.lines if waiting(line)]
            total = sum((line.requirement for line in waiting_lines), Decimal("0"))
            if have > total:
                unit_text = f" {waiting_lines[0].unit}" if waiting_lines else ""
                raise FulfillmentValidationError(
                    f"Есть {shown_quantity(have)}{unit_text}, а ждут только {shown_quantity(total)}{unit_text} — "
                    "укажите не больше"
                )
            if have != total:  # the whole wait is marked as it is, whatever the composition asked for
                require_whole_pieces(have, waiting_lines[0].unit, "Сколько есть")

        lots: list[StockLot] = []
        for lot_id in lot_ids:
            lot = uow.warehouse.get(lot_id)
            if lot is None:
                raise KeyError(f"Warehouse lot not found: {lot_id}")
            lots.append(lot)
        # «ГРН на все КБ»: a chosen lot in another unit than the need is refused outright, never bound silently.
        for lot in lots:
            for request in requests:
                line = next((row for row in request.lines if waiting(row) and unit_mismatch(lot.unit, row.unit)), None)
                if line is not None:
                    raise FulfillmentValidationError(
                        f"«{line.name or line.article}», {lot.grn}: {unit_mismatch(lot.unit, line.unit)}"
                    )
        lots.sort(key=lambda lot: (_natural_key(lot.grn), _natural_key(lot.package), str(lot.id)))
        current_lots = {lot.id: lot for lot in lots}

        bound: list[ProjectBinding] = []
        saved: list[FulfillmentRequest] = []
        short = Decimal("0")
        unit = ""
        for request in requests:
            original = request
            kb = kb_of(request.purpose)
            for line_id in [line.id for line in request.lines if waiting(line)]:
                line = next(row for row in request.lines if row.id == line_id)
                unit = unit or line.unit
                if command.off_book:
                    part = line.requirement if have is None else min(line.requirement, have)
                    if part <= 0:  # the quantity ran out on an earlier line: this one keeps waiting
                        short += line.requirement
                        continue
                    request = request.mark_off_book(line_id, None if part == line.requirement else part)
                    if have is not None:
                        have -= part
                    short += line.requirement - part
                    bound.append(ProjectBinding(
                        request_id=request.id, number=request.number, kb=kb, line_id=line_id,
                        quantity=part, off_book=True,
                    ))
                    _audit(request, "fulfillment.off_book_marked", command.actor, command.now, {
                        **_off_book_details(line), "quantity": _display_number(part), "project": command.project,
                    }, uow)
                    continue
                request, need, filled = _fill_line_fifo(
                    request, line_id, lots, current_lots, None, command.actor, command.now, uow,
                    {"project": command.project}, [lot_ids] if command.scan_id is not None else None,
                )
                bound.extend(filled)
                short += need
            if request is not original:
                # Every bind bumped the version; the request changed once — one version step, as the screen expects.
                request = replace(request, version=original.version + 1).stamped(command.now)
                _audit_auto_complete(original, request, command.actor, command.now, uow)
                uow.fulfillment.add(request)
                saved.append(request)
        if not bound:
            raise NoFreeStock("У выбранных партий нет доступного остатка")
        if command.scan_id is not None:
            _record_scan(command, bound, uow)
        uow.commit()
        return ProjectBindResult(bound=tuple(bound), short=short, unit=unit, requests=tuple(saved))


def _record_scan(command: BindProjectLotsCommand, bound: Sequence[ProjectBinding], uow: UnitOfWork) -> None:
    """The scan's own record: every binding it made and what each took over from a «Со склада» cover or a techcard
    reserve — the only source «отменить скан» trusts."""
    uow.audit.add(AuditEvent(
        id=command.scan_id, aggregate_id=command.scan_id, event_type=SCAN_BOUND, actor=command.actor,
        occurred_at=command.now, details={
            "project": command.project,
            "bindings": [
                {
                    "request_id": str(binding.request_id), "number": binding.number, "kb": binding.kb,
                    "line_id": str(binding.line_id), "lot_id": str(binding.lot_id), "grn": binding.grn,
                    "quantity": str(binding.quantity),
                    "taken": [
                        {"source": item.source, "reserve_id": str(item.reserve_id), "quantity": str(item.quantity)}
                        for item in binding.taken
                    ],
                }
                for binding in bound if binding.lot_id is not None
            ],
        },
    ))


def _scan_bindings(details: dict) -> tuple[ProjectBinding, ...]:
    return tuple(
        ProjectBinding(
            request_id=UUID(item["request_id"]), number=item["number"], kb=item["kb"], line_id=UUID(item["line_id"]),
            quantity=Decimal(item["quantity"]), lot_id=UUID(item["lot_id"]), grn=item.get("grn"),
            taken=tuple(
                TakenReserve(taken["source"], UUID(taken["reserve_id"]), Decimal(taken["quantity"]))
                for taken in item.get("taken", ())
            ),
        )
        for item in details.get("bindings", ())
    )


@dataclass(frozen=True)
class UndoBindingsCommand:
    """«Отменить скан»: the scan's id (`scan_id` the scan returned) and the request versions it returned. What the
    scan bound and took over comes only from its record (`SCAN_BOUND`), never from the screen.
    `spec_wants(reserve)` — whether the techcard spec row still asks for that reserve's lot (the techcards module
    answers it, through the workflow); None — not known here, the reserve's own state decides."""

    project: str
    scan_id: UUID
    versions: dict[UUID, int]
    actor: Actor
    now: datetime
    spec_wants: Callable[[KitReserve], bool] | None = None


def _changed_since_scan(what: str) -> ConcurrentFulfillmentUpdate:
    return ConcurrentFulfillmentUpdate(f"{what} изменилось после скана — обновите экран и снимите резерв вручную")


def _cover_takes_back(
    item: TakenReserve, request: FulfillmentRequest, lot: StockLot, uow: UnitOfWork,
) -> StockCover | None:
    """The «Со склада» cover the binding took `item` from, if it can hold it again: on this lot, of the request's
    project, not released, still showing that this request consumed that much, and its procurement line still open
    for «Со склада» (not cancelled, ordered or bought — `cover_open`). Else None."""
    covers = getattr(uow, "stock_covers", None)
    cover = covers.get(item.reserve_id) if covers is not None else None
    if (
        cover is None or cover.lot_id != lot.id or not cover.serves_project(project_of(request.purpose))
        or cover.released_at is not None or cover.consumed < item.quantity
        or request.number not in cover.consumed_by.split(", ")
    ):
        return None
    return cover if covers.cover_open(cover.line_id) else None


def _kit_reserve_takes_back(
    item: TakenReserve, request: FulfillmentRequest, lot: StockLot, uow: UnitOfWork,
    spec_wants: Callable[[KitReserve], bool] | None,
) -> KitReserve | None:
    """The techcard reserve the binding took `item` from, if it can hold it again: on this lot, of the request's
    project and КБ, not released, still showing that this request consumed that much, the only reserve of its spec
    row (a row re-picked since holds another — no second), and the spec row still asking for this lot. Else None."""
    reserves = getattr(uow, "kit_reserves", None)
    reserve = reserves.get(item.reserve_id) if reserves is not None else None
    if (
        reserve is None or reserve.lot_id != lot.id
        or not _serves_kit(reserve, project_of(request.purpose), kb_of(request.purpose))
        or reserve.released_at is not None or reserve.consumed < item.quantity
        or request.number not in reserve.consumed_by.split(", ")
    ):
        return None
    if any(other.id != reserve.id for other in _row_reserves(uow, reserve.project, reserve.item_index, reserve.article)):
        return None
    if spec_wants is not None and not spec_wants(reserve):
        return None
    return reserve


def _give_back_taken(
    binding: ProjectBinding, request: FulfillmentRequest, lot: StockLot, actor: Actor, now: datetime, uow: UnitOfWork,
    spec_wants: Callable[[KitReserve], bool] | None = None,
) -> Decimal:
    """Each reserve the binding took over (from the scan's record) goes back to its holder if that holder can still
    hold it (`_cover_takes_back`, `_kit_reserve_takes_back`): the cover or the techcard reserve gets the quantity
    again (`give_back`) and the lot's РЕЗЕРВ keeps it. A holder that can't — cancelled line, cleared spec row,
    released reserve — gets nothing: that part leaves the lot's РЕЗЕРВ with the rest. → how much went back."""
    returned = Decimal("0")
    for item in binding.taken:
        if item.quantity <= 0:
            raise FulfillmentValidationError("Количество возврата в резерв должно быть больше нуля")
        if item.source == COVER:
            cover = _cover_takes_back(item, request, lot, uow)
            if cover is None:
                continue
            uow.stock_covers.add(cover.give_back(item.quantity, request.number))
            details = {
                "quantity": format(item.quantity.normalize(), "f"), "unit": cover.unit, "holder": cover.label,
                "procurement_line_id": str(cover.line_id), "cover_id": str(cover.id), "request": request.number,
            }
            uow.audit.add(AuditEvent(
                id=uuid4(), aggregate_id=lot.id, event_type="warehouse.procurement_reserve_returned_by_kit",
                actor=actor, occurred_at=now, details=details,
            ))
            uow.audit.add(AuditEvent(
                id=uuid4(), aggregate_id=cover.line_id, event_type="procurement.stock_cover_returned_by_kit",
                actor=actor, occurred_at=now, details={**details, "legacy_id": cover.legacy_id},
            ))
        elif item.source == KIT_RESERVE:
            reserve = _kit_reserve_takes_back(item, request, lot, uow, spec_wants)
            if reserve is None:
                continue
            uow.kit_reserves.add(reserve.give_back(item.quantity, request.number))
            details = {**_reserve_details(reserve, item.quantity), "request": request.number}
            uow.audit.add(AuditEvent(
                id=uuid4(), aggregate_id=lot.id, event_type="warehouse.kit_reserve_returned_by_kit",
                actor=actor, occurred_at=now, details=details,
            ))
            uow.audit.add(AuditEvent(
                id=uuid4(), aggregate_id=reserve.id, event_type="fulfillment.kit_reserve_returned",
                actor=actor, occurred_at=now, details=details,
            ))
        else:
            raise FulfillmentValidationError("Неизвестный источник резерва")
        returned += item.quantity
    if returned > binding.quantity:
        raise FulfillmentValidationError("Вернуть в резервы больше, чем взяла позиция, нельзя")
    return returned


def undo_project_bindings(command: UndoBindingsCommand, uow: UnitOfWork) -> tuple[FulfillmentRequest, ...]:
    """«Отменить скан» in ONE transaction — every binding comes off or none does. The bindings and what each took
    over are read from the scan's record (`SCAN_BOUND`, written with the scan); a scan already undone (`SCAN_UNDONE`)
    → `ConcurrentFulfillmentUpdate`. A binding's request must belong to the project and stand at the version the scan
    returned, its line must still hold exactly that lot and quantity with nothing issued; otherwise
    `ConcurrentFulfillmentUpdate` and nothing is written. What the binding took over goes back to its holder if that
    holder can still hold it (`_give_back_taken`); the rest leaves the lot's РЕЗЕРВ. Each touched request steps one
    version, as after the scan."""
    key = project_key(command.project)
    if not key:
        raise FulfillmentValidationError("Не указан проект")
    with uow:
        events = uow.audit.for_aggregate(command.scan_id, (SCAN_BOUND, SCAN_UNDONE))
        record = next((event for event in events if event.event_type == SCAN_BOUND), None)
        if record is None or project_key(record.details.get("project", "")) != key:
            raise FulfillmentValidationError("Скан не найден — отмените привязку вручную")
        if any(event.event_type == SCAN_UNDONE for event in events):
            raise ConcurrentFulfillmentUpdate("Скан уже отменён — обновите экран")
        bindings = list(_scan_bindings(record.details))
        if not bindings:
            raise FulfillmentValidationError("Скан ничего не зарезервировал — отменять нечего")
        originals: dict[UUID, FulfillmentRequest] = {}
        for binding in bindings:
            if binding.request_id in originals:
                continue
            request = uow.fulfillment.get(binding.request_id)
            if request is None:
                raise ConcurrentFulfillmentUpdate("Заявка скана не найдена — обновите экран")
            if project_key(project_of(request.purpose)) != key:
                raise FulfillmentValidationError(f"Заявка {request.number} не из проекта {command.project}")
            if command.versions.get(request.id) != request.version:
                raise _changed_since_scan("Заявка")
            originals[request.id] = request
        current = dict(originals)
        lots: dict[UUID, StockLot] = {}
        for binding in reversed(bindings):
            request = current[binding.request_id]
            line = next((row for row in request.lines if row.id == binding.line_id), None)
            if (
                line is None or line.lot is None or line.lot.lot_id != binding.lot_id
                or line.reserved != binding.quantity or line.issued != 0
            ):
                raise _changed_since_scan("Позиция")
            lot = lots.get(binding.lot_id) or uow.warehouse.get(binding.lot_id)
            if lot is None:
                raise ConcurrentFulfillmentUpdate("Партия пропала со склада — обновите экран")
            returned = _give_back_taken(
                binding, request, lot, command.actor, command.now, uow, command.spec_wants,
            )
            rest = binding.quantity - returned
            lot = lot.release_reserve(rest) if rest > 0 else replace(lot, version=lot.version + 1)
            lots[lot.id] = lot
            uow.warehouse.add(lot)
            current[request.id] = request.unbind_line(line.id)
            _audit(request, "fulfillment.lot_unbound", command.actor, command.now, {
                "line_id": str(line.id), "lot_id": str(lot.id), "quantity": str(binding.quantity),
                "returned_to_holders": str(returned), "freed": str(rest), "via": "scan_undo",
                "scan_id": str(command.scan_id),
            }, uow)
        saved: list[FulfillmentRequest] = []
        for request_id, original in originals.items():
            request = replace(current[request_id], version=original.version + 1).stamped(command.now)
            uow.fulfillment.add(request)
            saved.append(request)
        uow.audit.add(AuditEvent(
            id=uuid5(command.scan_id, SCAN_UNDONE), aggregate_id=command.scan_id, event_type=SCAN_UNDONE,
            actor=command.actor, occurred_at=command.now, details={"project": command.project},
        ))
        uow.commit()
        return tuple(saved)


@dataclass(frozen=True)
class BindArrivedLotCommand:
    """A lot that just arrived, bought for `project`: what it is (КД articles and names of the purchase and the lot)
    and how much arrived — the most the arrival binds, so free stock already on a topped-up lot stays free. `accepts` —
    the caller's say on a waiting line that is the arrived item (its colour is not the lot's): False — the line is not
    bound but named in `ArrivedLotResult.passed_over`; None — every such line."""

    project: str
    lot_id: UUID
    quantity: Decimal
    articles: tuple[str, ...]
    names: tuple[str, ...]
    actor: Actor
    now: datetime
    accepts: Callable[[FulfillmentLine, StockLot], bool] | None = None


@dataclass(frozen=True)
class ArrivedKit:
    """One kit request of the project the arrival reached: how many of its lines it bound, how many still wait."""

    request: FulfillmentRequest
    kb: str
    lines: int
    quantity: Decimal
    missing: int

    @property
    def complete(self) -> bool:
        return self.missing == 0


@dataclass(frozen=True)
class ArrivedLotResult:
    kits: tuple[ArrivedKit, ...]
    bound: tuple[ProjectBinding, ...]
    short: Decimal  # need of the matching lines the arrival did not cover
    # The waiting lines `accepts` turned down, КБ in natural order, and the lot they were compared with.
    passed_over: tuple[tuple[FulfillmentRequest, FulfillmentLine], ...] = ()
    lot: StockLot | None = None


def _text_key(value: str | None) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip().casefold()


def arrival_matches(line: FulfillmentLine, articles: Sequence[str], names: Sequence[str]) -> bool:
    """Is the waiting kit line the item that arrived? The КД article is the key kit and purchase share
    (techcards `supply_lines`): a line with an article matches only by article; a line without one — by name."""
    article = _text_key(line.article)
    if article:
        return article in {_text_key(value) for value in articles if _text_key(value)}
    name = _text_key(line.name)
    return bool(name) and name in {_text_key(value) for value in names if _text_key(value)}


def bind_arrived_lot(command: BindArrivedLotCommand, uow: UnitOfWork) -> ArrivedLotResult:
    """An arrival binds itself to the waiting kit lines of the project it was bought for (owner 05.10.2026).

    Runs inside the caller's open unit of work and does not commit: the outbox consumer commits it together with its
    message, so a message is applied once. The lines are those of the project's open requests that still wait for a
    lot and are the arrived item (`arrival_matches`, and `command.accepts` has nothing against); КБ in natural order,
    each line takes what the lot gives (`_fill_line_fifo` — the project's own reserves, then ДОСТУПНО; never another
    project's reserve), at most the arrived quantity in all. Kits of other projects and lines that already have a lot
    are not touched."""
    empty = ArrivedLotResult(kits=(), bound=(), short=Decimal("0"))
    key = project_key(command.project)
    if not key or command.quantity <= 0:
        return empty
    lot = uow.warehouse.get(command.lot_id)
    if lot is None:
        return empty

    def arrived(line: FulfillmentLine) -> bool:
        return line.waiting and arrival_matches(line, command.articles, command.names)

    def waiting(line: FulfillmentLine) -> bool:
        return arrived(line) and (command.accepts is None or command.accepts(line, lot))

    project_requests = [
        request for request in uow.fulfillment.open_requests() if project_key(project_of(request.purpose)) == key
    ]
    # A doubled КБ refuses the whole arrival: the consumer marks the message failed and retries it later, after the
    # storekeeper cancelled the extra request.
    refuse_duplicate_kits(project_requests)
    requests = sorted(
        (request for request in project_requests if any(waiting(line) for line in request.lines)),
        key=_kit_order,
    )
    passed_over = tuple(
        (request, line) for request in sorted(project_requests, key=_kit_order) for line in request.lines
        if arrived(line) and not waiting(line)
    )
    current_lots = {lot.id: lot}
    budget = {lot.id: command.quantity}
    kits: list[ArrivedKit] = []
    bound: list[ProjectBinding] = []
    short = Decimal("0")
    for request in requests:
        original = request
        filled_here: list[ProjectBinding] = []
        for line_id in [line.id for line in request.lines if waiting(line)]:
            request, need, filled = _fill_line_fifo(
                request, line_id, (lot,), current_lots, budget, command.actor, command.now, uow,
                {"project": command.project, "source": "arrival"},
            )
            filled_here.extend(filled)
            short += need
        if request is original:
            continue
        if not filled_here:
            # Only НЕДОБОР got a new note (a lot in another unit): saved as is, no version step — whoever edits the kit
            # meanwhile gets no 409 — and no arrival is reported for it (review of #1297).
            uow.fulfillment.add(replace(request, version=original.version))
            continue
        request = replace(request, version=original.version + 1).stamped(command.now)
        uow.fulfillment.add(request)
        bound.extend(filled_here)
        kits.append(ArrivedKit(
            request=request,
            kb=kb_of(request.purpose),
            lines=len(filled_here),
            quantity=sum((item.quantity for item in filled_here), Decimal("0")),
            missing=len(request.open_lines()),
        ))
    return ArrivedLotResult(kits=tuple(kits), bound=tuple(bound), short=short, passed_over=passed_over, lot=lot)


def _send_to_handout(
    request: FulfillmentRequest,
    handout_location: str,
    actor: Actor,
    now: datetime,
    uow: UnitOfWork,
    *,
    notify: bool = True,
) -> FulfillmentRequest:
    """«Укомплектован» → «Готов к выдаче» inside the caller's unit of work (no commit). `notify=False` — the kit is
    handed out in the same action, so nobody is told to come and pick it up; the audit keeps the place and the site."""
    updated = request.mark_ready(handout_location).stamped(now)
    uow.fulfillment.add(updated)
    sites = _kit_sites(uow)
    site = sites.site_of(updated) if sites is not None else ""
    details: dict = {"handout_location": updated.handout_location}
    if site:  # `last_handout` of the site reads it back for the next kit
        details["site"] = site
    if not notify:
        details["with_issue"] = True
    _audit(updated, "fulfillment.ready", actor, now, details, uow)
    if notify:
        masters = tuple(sites.masters(site)) if sites is not None else ()
        # Issue.gs:459-474: the requester learns the kit is ready and where to pick it up; the masters of the kit's
        # site learn it too (owner, G1-T3 05.10.2026). One message, recipients de-duplicated: a master who requested
        # the kit himself gets it once.
        publish_notification(uow.outbox, notification_requested(
            key=f"fulfillment:{updated.id}:ready:v{updated.version}",
            now=now,
            title=f"Заявка {updated.number} готова к получению",
            body=(
                f"Заявка {updated.number} укомплектована и ждёт выдачи, место: {updated.handout_location}."
                f"\nНазначение: {updated.purpose}"
            ),
            kind="ready",
            reference=updated.number,
            user_ids=(updated.requester_id, *masters),
        ))
    return updated


def mark_ready(command: MarkReadyCommand, uow: UnitOfWork) -> FulfillmentRequest:
    with uow:
        request = _versioned(command.request_id, command.expected_version, uow)
        updated = _send_to_handout(request, command.handout_location, command.actor, command.now, uow)
        uow.commit()
        return updated


def _receiver_details(receiver: Receiver) -> dict:
    return {"name": receiver.name, "staff_id": str(receiver.staff_id) if receiver.staff_id else None}


def _hand_out(
    request: FulfillmentRequest,
    actor: Actor,
    now: datetime,
    uow: UnitOfWork,
    lots: dict[UUID, StockLot],
    receiver: Receiver,
    kind: HandoutKind | None = None,
) -> FulfillmentRequest:
    """«Готов к выдаче» → «Готово» (a full issue closes the kit, owner 08.12.2026) inside the caller's unit of work (no
    commit): reserve → списано on every lot,
    one СПИСАНИЕ row per position, and the handout record with its receiver. `lots` holds each lot as posted so far in
    this transaction — two kits of one batch on the same lot write off one after the other, never from the same stale
    balance. `kind` — the handout kind; None: «Довыдача» for an extra request, the whole kit otherwise."""
    if kind is None:
        kind = HandoutKind.EXTRA if request.kind is FulfillmentKind.EXTRA else HandoutKind.WHOLE
    updated = request.mark_issued().stamped(now).handed_out(kind, receiver, now, actor.name)
    posted: dict[UUID, StockLot] = {}
    for line in request.lines:
        if line.off_book:  # «есть, но не заведено»: no lot, no stock movement, no СПИСАНИЕ row
            continue
        if line.lot is None:
            raise FulfillmentValidationError("У позиции не выбрана партия")
        lot = lots.get(line.lot.lot_id) or uow.warehouse.get(line.lot.lot_id)
        if lot is None:
            raise KeyError(f"Warehouse lot not found: {line.lot.lot_id}")
        lots[lot.id] = posted[lot.id] = lot.issue_reserved(
            line.reserved, **_stock_scope(lot, project_of(request.purpose), uow), on_date=now.date())
        uow.warehouse.add(lots[lot.id])
    # Issue.gs:475-502: one СПИСАНИЕ row per issued position, ОСТАТОК ПОСЛЕ = the lot balance once the
    # whole request is posted (two positions on one lot both show the final balance).
    for line in request.lines:
        if line.off_book or line.reserved <= 0:
            continue
        lot = posted[line.lot.lot_id]
        uow.writeoffs.add(WriteOffEntry.for_lot(
            lot,
            kind="issue",
            quantity=line.reserved,
            name=line.name,
            reason=issue_writeoff_reason(request.number),
            purpose="",
            author=ISSUE_WRITEOFF_AUTHOR,
            actor_id=actor.id,
            actor_name=actor.name,
            occurred_at=now,
            remaining_after=lot.balance,
            source_key=f"fulfillment-issue:{line.id}",
        ))
    uow.fulfillment.add(updated)
    off_book = [
        {"line_id": str(line.id), "article": line.article, "name": line.name,
         "quantity": _display_number(line.issued), "unit": line.unit}
        for line in updated.lines if line.off_book
    ]
    _audit(updated, "fulfillment.issued", actor, now, {
        "lines": len(updated.lines), **({"off_book": off_book} if off_book else {}),
        "received_by": _receiver_details(receiver),
    }, uow)
    _audit_closed_on_issue(request, updated, actor, now, uow)
    return updated


def issue_fulfillment(
    command: IssueCommand,
    uow: UnitOfWork,
) -> FulfillmentRequest:
    with uow:
        request = _versioned(command.request_id, command.expected_version, uow)
        updated = _hand_out(request, command.actor, command.now, uow, {}, command.received_by)
        uow.commit()
        return updated


@dataclass(frozen=True)
class PartialIssueResult:
    issued: FulfillmentRequest  # the main kit, «КБ Выдана» with the issued lines only
    extra: FulfillmentRequest  # the «Довыдача» holding every line that still waits


def _line_brief(line: FulfillmentLine, quantity: Decimal) -> dict:
    return {
        "line_id": str(line.id), "article": line.article, "name": line.name, "unit": line.unit,
        "quantity": _display_number(quantity), "grn": line.lot.grn if line.lot else None,
        **({"off_book": True} if line.off_book else {}), **({"absent": True} if line.absent else {}),
    }


def issue_picked(command: IssueCommand, uow: UnitOfWork) -> PartialIssueResult:
    """«Выдать набранное» (owner 17.11.2026): a main kit at «Новая»/«Недоукомплектован» hands out the lines already
    picked and leaves the rest to a «Довыдача», in one transaction."""
    with uow:
        request = _versioned(command.request_id, command.expected_version, uow)
        result = _hand_out_picked(request, command.actor, command.now, uow, {}, command.received_by)
        uow.commit()
        return result


def _hand_out_picked(
    request: FulfillmentRequest,
    actor: Actor,
    now: datetime,
    uow: UnitOfWork,
    lots: dict[UUID, StockLot],
    receiver: Receiver,
) -> PartialIssueResult:
    """«Выдать набранное» of one kit inside the caller's unit of work (no commit).

    The open lines move into a new extra request of the same project and КБ unchanged — their lots and reserves too,
    so nothing moves on the warehouse for them (`FulfillmentRequest.remainder_of`). The main kit keeps the covered
    lines, becomes «Укомплектован» and goes the way «Выдать выбранные» takes it: sent to the handout place the site
    used last (`handout_place`, no «готов к получению» message) and issued at once by `_hand_out` — the same
    reserve → списано and СПИСАНИЕ rows as any issue, for the covered lines only. A КБ with a quantity is refused
    before anything is written (`split_picked`): it goes out only in portions («Выдать на N шт»)."""
    kept, open_lines = request.split_picked()
    key = f"partial-issue:{request.id}:v{request.version}"
    extra = FulfillmentRequest.remainder_of(
        request, open_lines,
        number=uow.fulfillment.next_number(now.year),
        source_idempotency_key=key,
        source_fingerprint=sha256(key.encode("utf-8")).hexdigest(),
        created_at=now,
    ).stamped(now)
    # The extra exists first (without lines), the open lines move over explicitly, then both are saved: the main
    # kit no longer holds them, the extra holds them as they are.
    uow.fulfillment.add(replace(extra, lines=()))
    uow.fulfillment.move_lines([line.id for line in open_lines], request.id, extra.id)
    uow.fulfillment.add(extra)
    _audit(extra, "fulfillment.created", actor, now, {
        "number": extra.number,
        "reserved": sum(1 for line in extra.lines if line.reserved > 0),
        "shortfall": extra.shortfall,
        "from_request": request.number,
        "partial_issue": True,
    }, uow)
    sent = _send_to_handout(kept, handout_place(kept, uow), actor, now, uow, notify=False)
    issued = _hand_out(sent, actor, now, uow, lots, receiver, HandoutKind.PICKED)
    _audit(issued, "fulfillment.issued_partial", actor, now, {
        "issued": [_line_brief(line, line.issued) for line in issued.lines],
        "moved": [_line_brief(line, line.requirement) for line in extra.lines],
        "extra_id": str(extra.id),
        "extra_number": extra.number,
    }, uow)
    return PartialIssueResult(issued=issued, extra=extra)


# What «Выдать комплект» takes (owner 06.10.2026): a fully picked kit, sent to the handout point or not yet.
ISSUABLE = frozenset({FulfillmentStatus.COMPLETE, FulfillmentStatus.READY})


def kit_label(request: FulfillmentRequest) -> str:
    """«КБ2 (REQ.26.0000020)» — how a batch names the kit it stopped on; a request without a КБ — its number."""
    kb = kb_of(request.purpose)
    return f"{kb} ({request.number})" if kb else request.number


@dataclass(frozen=True)
class IssueBatchCommand:
    """«Выдать выбранные»: the kits of one screen, each with the version the screen showed."""

    versions: tuple[tuple[UUID, int], ...]
    actor: Actor
    now: datetime
    received_by: Receiver  # one receiver takes every kit of the batch


def _refuse_status(request: FulfillmentRequest) -> str:
    if request.status in {FulfillmentStatus.NEW, FulfillmentStatus.UNDERFILLED}:
        total = len(request.lines)
        if request.open_lines():
            return f"комплект не собран, набрано {total - len(request.open_lines())} из {total} позиций"
        return "комплект не передан к выдаче"
    if request.status in {FulfillmentStatus.ISSUED, FulfillmentStatus.RETURNED, FulfillmentStatus.DONE}:
        return "уже выдана"
    return f"заявку «{request.state_word}» не выдают"


@dataclass(frozen=True)
class HandOutItem:
    """One КБ of a handout with the version the screen showed: the whole kit, `pieces` more pieces of it, or its picked
    lines (the rest goes to a «Довыдача»)."""

    request_id: UUID
    version: int
    kind: HandoutKind = HandoutKind.WHOLE  # WHOLE, PORTION or PICKED; a whole «Довыдача» is WHOLE here too
    pieces: int | None = None  # PORTION only


@dataclass(frozen=True)
class HandOutCommand:
    """«Выдать в цех»: every КБ ticked in the one issue window, each handed out its own way, to one receiver."""

    items: tuple[HandOutItem, ...]
    actor: Actor
    now: datetime
    received_by: Receiver


@dataclass(frozen=True)
class HandedOut:
    item: HandOutItem
    request: FulfillmentRequest  # after the handout
    written_off: tuple[FulfillmentLine, ...]  # the lines this handout took from lots («есть, не заведено» has none)
    extra: FulfillmentRequest | None = None  # the «Довыдача» of a picked part


NOTHING_ISSUED = "Ничего не выдано."


def hand_out(command: HandOutCommand, uow: UnitOfWork) -> tuple[HandedOut, ...]:
    """Hand out several kits at once — the whole order or the КБ ticked (owner 06.10.2026) — in one transaction.

    Every kit is checked before anything moves: it exists, still has the version the screen showed (a repeated or
    double-clicked call finds the version moved on and is refused, so nothing is written off twice) and a whole kit is
    fully picked. Each kit goes out exactly as its own command does it: `_hand_out_whole`, `_hand_out_portion`,
    `_hand_out_picked`, one after another in КБ order over one shared lot map. Any refusal names the КБ and rolls
    everything back: nothing is issued."""
    with uow:
        if not command.items:
            raise FulfillmentValidationError("Не выбрано ни одной заявки для выдачи")
        if len({item.request_id for item in command.items}) != len(command.items):
            raise FulfillmentValidationError("Заявка указана в выдаче дважды")
        picked: list[tuple[HandOutItem, FulfillmentRequest]] = []
        for item in command.items:
            request = uow.fulfillment.get(item.request_id)
            if request is None:
                raise KeyError("Заявка на выдачу не найдена — обновите экран")
            if request.version != item.version:
                raise ConcurrentFulfillmentUpdate(
                    f"{kit_label(request)}: заявка изменилась после загрузки — обновите экран. {NOTHING_ISSUED}"
                )
            if item.kind is not HandoutKind.PORTION and item.pieces is not None:
                raise FulfillmentValidationError(f"{kit_label(request)}: штуки указывают только при выдаче по штукам. {NOTHING_ISSUED}")
            if item.kind is HandoutKind.WHOLE and (request.status not in ISSUABLE or not request.fully_reserved):
                reason = _refuse_status(request) if request.status not in ISSUABLE else "комплект собран не целиком"
                raise FulfillmentValidationError(f"{kit_label(request)}: {reason}. {NOTHING_ISSUED}")
            picked.append((item, request))
        lots: dict[UUID, StockLot] = {}
        done: list[HandedOut] = []
        for item, request in sorted(picked, key=lambda pair: _kit_order(pair[1])):
            try:
                done.append(_hand_out_item(item, request, command, uow, lots))
            except (FulfillmentValidationError, WarehouseValidationError) as error:
                text = str(error).removesuffix(NOTHING_ISSUED).rstrip(" .")
                raise type(error)(f"{kit_label(request)}: {text}. {NOTHING_ISSUED}") from error
        uow.commit()
        return tuple(done)


def _hand_out_item(
    item: HandOutItem, request: FulfillmentRequest, command: HandOutCommand, uow: UnitOfWork, lots: dict[UUID, StockLot],
) -> HandedOut:
    by = (command.actor, command.now, uow, lots, command.received_by)
    if item.kind is HandoutKind.PORTION:
        updated, takes = _hand_out_portion(request, item.pieces, *by)
        return HandedOut(item, updated, tuple(take.line for take in takes if not take.line.off_book))
    if item.kind is HandoutKind.PICKED:
        result = _hand_out_picked(request, *by)
        updated, extra = result.issued, result.extra
    else:
        updated, extra = _hand_out_whole(request, *by), None
    return HandedOut(item, updated, tuple(line for line in updated.lines if not line.off_book and line.issued > 0), extra)


def _hand_out_whole(
    request: FulfillmentRequest,
    actor: Actor,
    now: datetime,
    uow: UnitOfWork,
    lots: dict[UUID, StockLot],
    receiver: Receiver,
) -> FulfillmentRequest:
    """A whole kit: a «Укомплектован» one is sent to the handout point first (place: `handout_place`, «Отправлена на
    выдачу» stamped, no «готов к получению» message) and handed out at once."""
    if request.status is FulfillmentStatus.COMPLETE:
        request = _send_to_handout(request, handout_place(request, uow), actor, now, uow, notify=False)
    return _hand_out(request, actor, now, uow, lots, receiver)


def issue_batch(command: IssueBatchCommand, uow: UnitOfWork) -> tuple[FulfillmentRequest, ...]:
    """«Выдать выбранные»: whole kits only (`hand_out`)."""
    return tuple(done.request for done in hand_out(HandOutCommand(
        items=tuple(HandOutItem(request_id, version) for request_id, version in command.versions),
        actor=command.actor, now=command.now, received_by=command.received_by,
    ), uow))


@dataclass(frozen=True)
class IssuePortionCommand(VersionedFulfillmentCommand):
    """«Выдать на N шт»: `pieces` more pieces of the КБ go to the shop, to `received_by`."""

    pieces: int
    received_by: Receiver


def portion_preview(request_id: UUID, pieces: int, uow: UnitOfWork) -> tuple[FulfillmentRequest, tuple[PortionTake, ...]]:
    """What «выдать на `pieces` шт» would take, line by line — read only; the screen shows it and never rounds itself."""
    with uow:
        request = uow.fulfillment.get(request_id)
        if request is None:
            raise KeyError(f"Fulfillment request not found: {request_id}")
        return request, request.portion_plan(pieces)


def _take_brief(take: PortionTake) -> dict:
    line = take.line
    return {
        "line_id": str(take.issued_line_id) if take.issued_line_id else None, "from_line_id": str(line.id),
        "article": line.article, "name": line.name, "unit": line.unit, "quantity": _display_number(take.quantity),
        "grn": line.lot.grn if line.lot else None, **({"off_book": True} if line.off_book else {}),
    }


def issue_portion(command: IssuePortionCommand, uow: UnitOfWork) -> FulfillmentRequest:
    """«Выдать на N шт» (owner 07.12.2026) in one transaction. The version the screen showed is checked first: a double
    click finds it moved on (409), nothing is written."""
    with uow:
        request = _versioned(command.request_id, command.expected_version, uow)
        updated, _ = _hand_out_portion(request, command.pieces, command.actor, command.now, uow, {}, command.received_by)
        uow.commit()
        return updated


def _hand_out_portion(
    request: FulfillmentRequest,
    pieces: int | None,
    actor: Actor,
    now: datetime,
    uow: UnitOfWork,
    lots: dict[UUID, StockLot],
    receiver: Receiver,
) -> tuple[FulfillmentRequest, tuple[PortionTake, ...]]:
    """A portion of one kit inside the caller's unit of work (no commit): the request takes the portion
    (`issue_portion`), every lot line it took from posts reserve → списано for that quantity (one shared lot map: two
    lines on one lot post one after the other) and one СПИСАНИЕ row per new issued line, `source_key`
    fulfillment-issue:<issued line id> — a new id per portion, so the UNIQUE journal key holds and a replay can't post
    twice. «Есть, но не заведено» moves no stock."""
    updated, takes = request.issue_portion(pieces)
    updated = updated.stamped(now).handed_out(HandoutKind.PORTION, receiver, now, actor.name, pieces=pieces)
    project = project_of(request.purpose)
    posted: dict[UUID, StockLot] = {}
    for take in takes:
        line = take.line
        if line.off_book:  # «есть, но не заведено»: no lot, no stock movement, no СПИСАНИЕ row
            continue
        if line.lot is None:
            raise FulfillmentValidationError(f"«{line.name}»: у позиции не выбрана партия")
        lot = lots.get(line.lot.lot_id) or uow.warehouse.get(line.lot.lot_id)
        if lot is None:
            raise KeyError(f"Warehouse lot not found: {line.lot.lot_id}")
        lots[lot.id] = posted[lot.id] = lot.issue_reserved(
            take.quantity, **_stock_scope(lot, project, uow), on_date=now.date())
        uow.warehouse.add(lots[lot.id])
    for take in takes:
        line = take.line
        if line.off_book:
            continue
        lot = posted[line.lot.lot_id]
        uow.writeoffs.add(WriteOffEntry.for_lot(
            lot,
            kind="issue",
            quantity=take.quantity,
            name=line.name,
            reason=issue_writeoff_reason(request.number),
            purpose="",
            author=ISSUE_WRITEOFF_AUTHOR,
            actor_id=actor.id,
            actor_name=actor.name,
            occurred_at=now,
            remaining_after=lot.balance,
            source_key=f"fulfillment-issue:{take.issued_line_id}",
        ))
    uow.fulfillment.add(updated)
    _audit(updated, "fulfillment.issued_portion", actor, now, {
        "key": f"portion:{request.id}:v{request.version}",
        "pieces": pieces,
        "before": request.pieces_issued,
        "after": updated.pieces_issued,
        "kb_quantity": updated.kb_quantity,
        "status": updated.status.value,
        "lines": [_take_brief(take) for take in takes],
        "received_by": _receiver_details(receiver),
    }, uow)
    _audit_closed_on_issue(request, updated, actor, now, uow)
    return updated, takes


@dataclass(frozen=True)
class ConfirmOverReportCommand(VersionedFulfillmentCommand):
    """The handout confirms `pieces` of the over-report; `delivered` — pieces of the КБ the shop handed in, read by the
    caller from production just before (the domain refuses more than delivered − issued)."""

    pieces: int
    delivered: int


@dataclass(frozen=True)
class OverReportResult:
    request: FulfillmentRequest
    cut: OverReportCut


def confirm_over_report(command: ConfirmOverReportCommand, uow: UnitOfWork) -> OverReportResult:
    """«Сдано больше, чем выдано» confirmed (owner 07.12.2026): the КБ shrinks by the confirmed pieces
    (`FulfillmentRequest.confirm_over_report`) and every lot reserve the cut took goes back to its lot (newest ГРН
    first). Issued lines, write-offs, the kitset run and ГП «Заказано» are untouched; production and close are never
    refused by this."""
    with uow:
        request = _versioned(command.request_id, command.expected_version, uow)
        updated, cut = request.confirm_over_report(command.pieces, command.delivered)
        updated = updated.stamped(command.now)
        _release_cut(cut, uow)
        uow.fulfillment.add(updated)
        _audit(updated, "fulfillment.over_report_confirmed", command.actor, command.now, {
            "excess": command.pieces,
            "delivered": command.delivered,
            "pieces_issued": updated.pieces_issued,
            "kb_quantity": f"{request.kb_quantity} → {updated.kb_quantity}",
            **_cut_brief(cut),
            "status": updated.status.value,
        }, uow)
        _audit_auto_complete(request, updated, command.actor, command.now, uow)
        _audit_closed_on_issue(request, updated, command.actor, command.now, uow)
        uow.commit()
        return OverReportResult(request=updated, cut=cut)


def _release_cut(cut: OverReportCut, uow: UnitOfWork) -> None:
    """Every lot reserve a cut took goes back to its lot (one shared lot map: two lines on one lot release in turn)."""
    lots: dict[UUID, StockLot] = {}
    for item in cut.released:
        lot_id = item.line.lot.lot_id
        lot = lots.get(lot_id) or uow.warehouse.get(lot_id)
        if lot is None:
            raise KeyError(f"Warehouse lot not found: {lot_id}")
        lots[lot_id] = lot.release_reserve(item.quantity)
        uow.warehouse.add(lots[lot_id])


def _cut_brief(cut: OverReportCut) -> dict:
    return {
        "released": [
            {"line_id": str(item.line.id), "lot": str(item.line.lot.lot_id), "grn": item.line.lot.grn,
             "name": item.line.name, "unit": item.line.unit, "quantity": _display_number(item.quantity)}
            for item in cut.released
        ],
        "cut_waiting": _display_number(cut.waiting),
        "cut_off_book": _display_number(cut.off_book),
    }


@dataclass(frozen=True)
class CloseRemainderCommand(VersionedFulfillmentCommand):
    reason: str = ""


def close_remainder(command: CloseRemainderCommand, uow: UnitOfWork) -> OverReportResult:
    """«Закрыть остаток» (owner 07.12.2026): a partly issued КБ whose production stopped becomes the pieces issued —
    every reserve not handed out goes back to its lot, the waiting need is dropped, the kit is «Готово» (a return is
    «Вернуть на склад»). Issued lines and write-offs are untouched. The КБ before the close and who / when / why stay on
    the request and in the journal (owner's walk 09.12). No reason → 422; a version that moved on → 409."""
    with uow:
        request = _versioned(command.request_id, command.expected_version, uow)
        updated, cut = request.close_remainder(command.reason, command.actor.name, command.now)
        updated = updated.stamped(command.now)
        _release_cut(cut, uow)
        uow.fulfillment.add(updated)
        _audit(updated, "fulfillment.remainder_closed", command.actor, command.now, {
            "pieces_issued": updated.pieces_issued,
            "kb_quantity": f"{request.kb_quantity} → {updated.kb_quantity}",
            "kb_before": request.kb_quantity,
            "kb_after": updated.kb_quantity,
            "reason": updated.remainder_closed.reason,
            **_cut_brief(cut),
            "status": updated.status.value,
        }, uow)
        _audit_closed_on_issue(request, updated, command.actor, command.now, uow)
        uow.commit()
        return OverReportResult(request=updated, cut=cut)


def mark_returned(command: MarkReturnedCommand, uow: UnitOfWork) -> FulfillmentRequest:
    with uow:
        request = _versioned(command.request_id, command.expected_version, uow)
        updated = request.mark_returned(command.return_location).stamped(command.now)
        uow.fulfillment.add(updated)
        _audit(updated, "fulfillment.returned", command.actor, command.now, {
            "return_location": updated.return_location,
        }, uow)
        uow.commit()
        return updated


def complete_return(command: CompleteReturnCommand, uow: UnitOfWork) -> FulfillmentRequest:
    with uow:
        if len({line.line_id for line in command.lines}) != len(command.lines):
            raise FulfillmentValidationError("Позиция возврата указана дважды")
        # The legacy «Разнести…» of a «КБ Выдана» row has the same cap as «Вернуть на склад»: what production used or
        # holds cannot come back — lines locked first (production's order), then read.
        uow.fulfillment.lock_lines(command.request_id, [line.line_id for line in command.lines])
        request = _versioned(command.request_id, command.expected_version, uow)
        by_id = {line.line_id: line for line in command.lines}
        updated = request.complete_return({
            line.line_id: (
                line.returned_good,
                line.defective_returned,
                line.defective_missing,
            )
            for line in command.lines
        }).stamped(command.now)
        original_by_id = {line.id: line for line in request.lines}
        _refuse_return_of_used(command.lines, original_by_id, uow)
        for disposition in command.lines:
            original = original_by_id[disposition.line_id]
            if original.off_book:  # no lot to put anything back on; «годное» > 0 is refused by settle_return
                continue
            if original.lot is None:
                raise FulfillmentValidationError("У позиции не сохранена выданная партия")
            if disposition.returned_good <= 0 and not str(disposition.storage_location or "").strip():
                continue
            lot = uow.warehouse.get(original.lot.lot_id)
            if lot is None:
                raise KeyError(f"Warehouse lot not found: {original.lot.lot_id}")
            if disposition.returned_good > 0:
                lot = lot.return_writeoff(disposition.returned_good, **_stock_scope(lot, project_of(request.purpose), uow))
            if str(disposition.storage_location or "").strip():
                lot = lot.move(str(disposition.storage_location))
            uow.warehouse.add(lot)
        uow.fulfillment.add(updated)
        _audit(updated, "fulfillment.return_completed", command.actor, command.now, {
            "returned_good": str(sum((line.returned_good for line in command.lines), Decimal("0"))),
            "defective_returned": str(sum((line.defective_returned for line in command.lines), Decimal("0"))),
            "defective_missing": str(sum((line.defective_missing for line in command.lines), Decimal("0"))),
        }, uow)
        uow.commit()
        return updated


@dataclass(frozen=True)
class ReturnToStockCommand(VersionedFulfillmentCommand):
    """«Вернуть на склад»: per issued line, what comes back now (added to earlier returns)."""

    lines: tuple[ReturnDisposition, ...]


def return_writeoff_reason(request_number: str) -> str:
    """ОСНОВАНИЕ of a return row: «Возврат » + the request number (a return row's basis starts with «Возврат»)."""
    return f"Возврат {str(request_number).strip()}"


def _refuse_return_of_used(
    dispositions: Sequence[ReturnDisposition],
    original_by_id: dict[UUID, FulfillmentLine],
    uow: UnitOfWork,
) -> None:
    """What the shop already reported (consumed) or holds in a running work session cannot come back: per line, the
    return entered now (good + defect back + defect missing) ≤ issued − returned before − used by production. The
    reader runs in this transaction after `lock_lines`. No reader wired (a unit of work without production) → 0."""
    reader: LineUseReader | None = getattr(uow, "line_use", None)
    if reader is None:
        return
    wanted = [item for item in dispositions
              if Decimal(item.returned_good) + Decimal(item.defective_returned) + Decimal(item.defective_missing) > 0]
    if not wanted:
        return
    used = reader.used([item.line_id for item in wanted])
    for item in wanted:
        line = original_by_id[item.line_id]
        taken = Decimal(used.get(item.line_id) or 0)
        if taken <= 0:
            continue
        settled = line.returned_good + line.defective_returned + line.defective_missing
        room = max(line.issued - settled - taken, Decimal("0"))
        entered = Decimal(item.returned_good) + Decimal(item.defective_returned) + Decimal(item.defective_missing)
        if entered > room:
            raise FulfillmentValidationError(
                f"«{line.name}»: вернуть можно не больше {_display_number(room)} {line.unit}: остальное цех уже "
                "израсходовал или держит в работе"
            )


def return_to_stock(command: ReturnToStockCommand, uow: UnitOfWork) -> FulfillmentRequest:
    """«Вернуть на склад» (owner 08.12.2026) in one transaction, one step: the request adds the entered quantities to
    each sent line (`FulfillmentRequest.return_to_stock`, status unchanged), the good quantity goes back into the
    line's own lot (`return_writeoff`, the same stock scope as `complete_return`) with one «Возврат» row of the
    СПИСАНИЕ journal per line, and `storage_location`, when given, moves that lot — exactly as `complete_return`
    does. Defects are recorded only. What production already used or holds of a line cannot come back
    (`_refuse_return_of_used`, under the lines' row locks). A version that moved on → 409; a refusal writes nothing."""
    with uow:
        if len({line.line_id for line in command.lines}) != len(command.lines):
            raise FulfillmentValidationError("Позиция возврата указана дважды")
        # Lock first, then read: production reports material against these rows under the same lock.
        uow.fulfillment.lock_lines(command.request_id, [line.line_id for line in command.lines])
        request = _versioned(command.request_id, command.expected_version, uow)
        updated = request.return_to_stock({
            line.line_id: (line.returned_good, line.defective_returned, line.defective_missing)
            for line in command.lines
        })
        original_by_id = {line.id: line for line in request.lines}
        _refuse_return_of_used(command.lines, original_by_id, uow)
        project = project_of(request.purpose)
        lots: dict[UUID, StockLot] = {}
        returned: list[tuple[FulfillmentLine, Decimal]] = []
        for disposition in command.lines:
            original = original_by_id[disposition.line_id]
            place = str(disposition.storage_location or "").strip()
            if original.off_book:  # no lot to put anything back on; «годное» > 0 is refused by add_return
                if place:
                    raise FulfillmentValidationError(
                        f"«{original.name}» выдана как «есть, не заведено» — у неё нет партии, место хранения не задать"
                    )
                continue
            good = Decimal(disposition.returned_good)
            if good <= 0 and not place:
                continue
            if original.lot is None:
                raise FulfillmentValidationError(f"«{original.name}»: у позиции не сохранена выданная партия")
            lot = lots.get(original.lot.lot_id) or uow.warehouse.get(original.lot.lot_id)
            if lot is None:
                raise KeyError(f"Warehouse lot not found: {original.lot.lot_id}")
            if good > 0:
                lot = lot.return_writeoff(good, **_stock_scope(lot, project, uow))
                returned.append((original, good))
            if place:
                lot = lot.move(place)
            lots[lot.id] = lot
            uow.warehouse.add(lot)
        for line, good in returned:
            lot = lots[line.lot.lot_id]
            uow.writeoffs.add(WriteOffEntry.for_lot(
                lot,
                kind="return",
                quantity=good,
                name=line.name,
                reason=return_writeoff_reason(request.number),
                # the request number, like the issue row's basis: the lot's «Откуда» nets the return against the issue
                purpose=request.number,
                author=command.actor.name,
                actor_id=command.actor.id,
                actor_name=command.actor.name,
                occurred_at=command.now,
                remaining_after=lot.balance,
                source_key=f"fulfillment-return:{line.id}:v{request.version}",
            ))
        uow.fulfillment.add(updated)
        _audit(updated, "fulfillment.returned_to_stock", command.actor, command.now, {
            "returned_good": _display_number(sum((Decimal(line.returned_good) for line in command.lines), Decimal("0"))),
            "defective_returned": _display_number(
                sum((Decimal(line.defective_returned) for line in command.lines), Decimal("0"))),
            "defective_missing": _display_number(
                sum((Decimal(line.defective_missing) for line in command.lines), Decimal("0"))),
            "lines": [
                {"line_id": str(line.line_id), "name": original_by_id[line.line_id].name,
                 "returned_good": _display_number(Decimal(line.returned_good)),
                 "defective_returned": _display_number(Decimal(line.defective_returned)),
                 "defective_missing": _display_number(Decimal(line.defective_missing))}
                for line in command.lines
            ],
            "status": updated.status.value,
        }, uow)
        uow.commit()
        return updated


def cancel_fulfillment(
    command: VersionedFulfillmentCommand,
    uow: UnitOfWork,
) -> FulfillmentRequest:
    with uow:
        request = _versioned(command.request_id, command.expected_version, uow)
        updated = cancel_request_in(request, command.actor, command.now, uow)
        if updated is request:
            return request
        uow.commit()
        return updated


def cancel_request_in(
    request: FulfillmentRequest, actor: Actor, now: datetime, uow, details: dict | None = None,
    lots: dict[UUID, StockLot] | None = None,
) -> FulfillmentRequest:
    """The body of `cancel_fulfillment` inside the caller's transaction (the caller commits): the request goes to
    «Отменена», each line's РЕЗЕРВ goes back to its lot (stock itself does not move), one audit event. ``lots`` —
    lots already changed in this transaction (two requests on one lot go on from its saved version). An already
    closed request comes back as it is."""
    updated = request.cancel()
    if updated == request:
        return request
    updated = updated.stamped(now)
    lots = {} if lots is None else lots
    for line in request.lines:
        if line.lot is None or line.reserved <= 0:
            continue
        lot = lots.get(line.lot.lot_id) or uow.warehouse.get(line.lot.lot_id)
        if lot is None:
            raise KeyError(f"Warehouse lot not found: {line.lot.lot_id}")
        lot = lot.release_reserve(line.reserved)
        lots[lot.id] = lot
        uow.warehouse.add(lot)
    uow.fulfillment.add(updated)
    _audit(updated, "fulfillment.cancelled", actor, now, dict(details or {}), uow)
    return updated


def return_to_kitting(command: VersionedFulfillmentCommand, uow: UnitOfWork) -> FulfillmentRequest:
    """«Вернуть в комплектацию»: «Готов к выдаче» → «Укомплектован», the reserves stay where they are."""
    with uow:
        request = _versioned(command.request_id, command.expected_version, uow)
        updated = request.return_to_kitting().stamped(command.now)
        uow.fulfillment.add(updated)
        _audit(updated, "fulfillment.returned_to_kitting", command.actor, command.now, {
            "handout_location": request.handout_location or "", "status": updated.status.value,
        }, uow)
        uow.commit()
        return updated


@dataclass(frozen=True)
class ResizeToRunCommand(VersionedFulfillmentCommand):
    """The КБ's run changed: every position of the kit takes its new need (`FulfillmentRequest.resized`)."""

    needs: tuple[ItemNeed, ...]
    run_from: str = ""
    run_to: str = ""
    # The КБ's new piece count (`kb_quantity_of` of the new run; None — not whole); KEEP_KB — leave it as it is.
    kb_quantity: int | None | object = KEEP_KB


@dataclass(frozen=True)
class RenamePositionsCommand:
    """A person saved the composition of a КБ with a changed «Наименование»: `rows` — the whole КБ (`PositionName`).
    `assemblies` — every assembly of the project with the КБ's number («КБ1», «КБ1А»): a request knows the number only
    (`kit_key`), so with more than one it is not told whose rows it was made of."""

    project: str
    item_index: str
    rows: tuple[PositionName, ...]
    actor: Actor
    now: datetime
    assemblies: tuple[str, ...] = ()


@dataclass(frozen=True)
class RequestRename:
    """One request after a composition rename: `positions` it took over («было → стало»), or — with a `reason` — the names
    it kept."""

    number: str
    item_index: str
    status: FulfillmentStatus
    kind: FulfillmentKind
    positions: tuple[str, ...]
    reason: str = ""
    # An open main kit whose article could not be told apart: the person recounts it.
    unclear: bool = False
    # ГРН the renamed lines are on: the lot was picked under the old name, the person checks it is the same part.
    lots: tuple[str, ...] = ()


_CLOSED_KITS = frozenset({
    FulfillmentStatus.ISSUED, FulfillmentStatus.RETURNED, FulfillmentStatus.DONE, FulfillmentStatus.CANCELLED,
})


def why_name_stays(request: FulfillmentRequest) -> str:
    """Why nothing in the composition reaches the names of this request; '' — a recount does. A «Довыдача» is never
    recounted by the composition, so the person is not sent to do it."""
    if request.kind is FulfillmentKind.EXTRA:
        return "пересчёт по спецификации довыдачу не меняет"
    if request.status is FulfillmentStatus.READY:
        return "комплект на полке выдачи — верните его в комплектацию и пересчитайте заявку"
    if request.status is FulfillmentStatus.PARTLY_ISSUED:
        return "комплект уже выдан частично"
    return ""


def rename_positions_in(command: RenamePositionsCommand, uow) -> tuple[RequestRename, ...]:
    """The requests of the КБ — the main one and every «Довыдача» — take the name the person has just given a row, inside
    the caller's transaction (the caller commits): all of it or none, the composition save included. Only
    `uow.fulfillment` and `uow.audit` are used. A kit on the handout shelf or partly out and an article whose positions
    cannot be told apart (`rename_plan`) keep their names and come back with the reason; a closed or cancelled request is
    history and is not mentioned."""
    key = kit_key(f"{command.project} · {command.item_index}")
    if key is None:
        return ()
    done: list[RequestRename] = []
    for request in uow.fulfillment.of_kbs_locked(key[0], [key[1]]):
        if request.status in _CLOSED_KITS:
            continue
        plan = request.rename_plan(command.rows)

        def outcome(positions: Iterable[str], reason: str = "", unclear: bool = False) -> RequestRename:
            return RequestRename(number=request.number, item_index=command.item_index, status=request.status,
                                 kind=request.kind, positions=tuple(dict.fromkeys(positions)), reason=reason,
                                 unclear=unclear)

        stays = why_name_stays(request)
        if len(command.assemblies) > 1:
            touched = [*(line.name for line in request.lines if line.id in plan.names),
                       *(value for _article, names, _several in plan.unclear for value in names)]
            if touched:
                shared = " и ".join(command.assemblies)
                done.append(outcome(touched, stays or f"у {shared} один номер — пересчитайте заявку", unclear=not stays))
            continue
        for article, names, several in plan.unclear:
            why = f"у артикула {article} несколько строк" if several else f"в заявке артикул {article} назван иначе"
            done.append(outcome(names, stays or f"{why} — пересчитайте заявку", unclear=not stays))
        if request.status not in RESIZE_FROM:
            kept = [line.name for line in request.lines if line.id in plan.names]
            if kept:
                done.append(outcome(kept, stays))
        elif plan.names:
            updated = request.renamed(plan.names)
            uow.fulfillment.add(updated)
            positions = tuple(dict.fromkeys(
                (f"{line.article}: " if line.article else "") + f"«{line.name}» → «{plan.names[line.id]}»"
                for line in request.lines if line.id in plan.names
            ))
            _audit(updated, "fulfillment.positions_renamed", command.actor, command.now, {
                "number": updated.number, "positions": list(positions), "reason": "правка состава проекта",
            }, uow)
            done.append(replace(outcome(positions), lots=tuple(dict.fromkeys(
                line.lot.grn for line in request.lines if line.id in plan.names and line.lot is not None))))
    return tuple(done)


def need_changes(request: FulfillmentRequest, updated: FulfillmentRequest) -> dict[str, str]:
    """{позиция: «было → стало»} потребности заявки — что пересчитал новый тираж КБ (аудит и окно «Изменить тираж»)."""
    before, after = _needs_by_item(request), _needs_by_item(updated)
    return {
        after.get(key, before.get(key))[0]: (
            f"{_display_number(before[key][1]) if key in before else '0'} → "
            f"{_display_number(after[key][1]) if key in after else '0'}"
        )
        for key in {*before, *after}
        if before.get(key, ("", Decimal("0")))[1] != after.get(key, ("", Decimal("0")))[1]
    }


def _needs_by_item(request: FulfillmentRequest) -> dict[tuple[str, str], tuple[str, Decimal]]:
    found: dict[tuple[str, str], tuple[str, Decimal]] = {}
    for line in request.lines:
        key = item_line_key(line.article, line.name)
        name, total = found.get(key, (line.name, Decimal("0")))
        found[key] = (name, total + line.requirement)
    return found


def _refuse_after_extra(request: FulfillmentRequest, uow: UnitOfWork) -> None:
    """A «Довыдача» of the КБ (after «Выдать набранное» the open lines live there) holds part of the need the main kit
    no longer lists: resizing the main kit alone would ask for that part twice — the person adds a «Довыдача»."""
    key = kit_key(request.purpose)
    if key is None:
        return
    extra = next((
        item for item in uow.fulfillment.for_project(project_of(request.purpose))
        if item.kind is FulfillmentKind.EXTRA and item.status is not FulfillmentStatus.CANCELLED
        and kit_key(item.purpose) == key
    ), None)
    if extra is not None:
        raise FulfillmentValidationError(
            f"По заявке {request.number} уже оформлена довыдача {extra.number} — недостающее под новый тираж "
            "оформите довыдачей."
        )


def resize_to_run(command: ResizeToRunCommand, uow: UnitOfWork) -> FulfillmentRequest:
    """A new run of the КБ reaches its kit request: waiting lines grow or shrink to the new need. Nothing to change
    → the request as it was, no write."""
    with uow:
        request = _versioned(command.request_id, command.expected_version, uow)
        _refuse_after_extra(request, uow)
        resized = request.resized(command.needs, command.kb_quantity)
        if resized is request:
            return request
        updated = resized.stamped(command.now)
        uow.fulfillment.add(updated)
        items = need_changes(request, updated)
        _audit(updated, "fulfillment.resized_to_run", command.actor, command.now, {
            "run": f"{command.run_from} → {command.run_to}", "status": updated.status.value, "items": items,
            **({"kb_quantity": f"{request.kb_quantity} → {updated.kb_quantity}"}
               if updated.kb_quantity != request.kb_quantity else {}),
        }, uow)
        uow.commit()
        return updated


def complete_kit(command: VersionedFulfillmentCommand, uow: UnitOfWork) -> FulfillmentRequest:
    """FF-3: «Укомплектован» is pressed by the picker (PortalApp ISS_ACT_LABEL_ «✅ Укомплектован»)."""
    with uow:
        request = _versioned(command.request_id, command.expected_version, uow)
        completed = request.mark_complete()
        if completed is request:  # the last pick completed it already: nothing to write
            return request
        updated = completed.stamped(command.now)
        uow.fulfillment.add(updated)
        _audit(updated, "fulfillment.completed", command.actor, command.now, {}, uow)
        uow.commit()
        return updated


def close_issued(command: VersionedFulfillmentCommand, uow: UnitOfWork) -> FulfillmentRequest:
    """«КБ Выдана» → «Готово» without a return (ISS_MODES_.give.next); the write-off already happened at issue."""
    with uow:
        request = _versioned(command.request_id, command.expected_version, uow)
        updated = request.close_issued().stamped(command.now)
        uow.fulfillment.add(updated)
        _audit(updated, "fulfillment.closed", command.actor, command.now, {}, uow)
        uow.commit()
        return updated


@dataclass(frozen=True)
class DeleteFulfillmentCommand:
    request_id: UUID
    actor: Actor
    now: datetime


@dataclass(frozen=True)
class DeletedFulfillment:
    number: str
    lines: int
    freed: int  # lines whose reserve went back (the journal's number)
    positions: int = 0  # positions a person sees: a position split between lots counts once
    freed_lots: int = 0


def delete_fulfillment(command: DeleteFulfillmentCommand, uow: UnitOfWork) -> DeletedFulfillment:
    """FF-5, Issue.gs issueDelete_: an issued position forbids deleting (it is the write-off document); every
    reserve goes back to its lot; the request and its lines disappear. The administrator gate lives in the API."""
    with uow:
        request = uow.fulfillment.get(command.request_id)
        if request is None:
            raise KeyError(f"Fulfillment request not found: {command.request_id}")
        issued = position_count(line for line in request.lines if line.issued > 0)
        if issued:
            raise FulfillmentValidationError(
                f"Заявка {request.number} уже выдавалась (позиций с выдачей: {issued}). "
                "Удалять её нельзя — это документ проведённого списания. Оформите возврат."
            )
        freed = 0
        freed_lots: set[UUID] = set()
        for line in request.lines:
            if line.lot is None or line.reserved <= 0:
                continue
            lot = uow.warehouse.get(line.lot.lot_id)
            if lot is None:
                raise KeyError(f"Warehouse lot not found: {line.lot.lot_id}")
            uow.warehouse.add(lot.release_reserve(line.reserved))
            freed += 1
            freed_lots.add(line.lot.lot_id)
        uow.fulfillment.delete(request.id)
        _audit(request, "fulfillment.deleted", command.actor, command.now, {
            "number": request.number, "lines": len(request.lines), "freed": freed,
        }, uow)
        uow.commit()
        return DeletedFulfillment(number=request.number, lines=len(request.lines), freed=freed,
                                  positions=position_count(request.lines), freed_lots=len(freed_lots))


def position_count(lines: Iterable[FulfillmentLine]) -> int:
    """How many positions the lines are, as the windows count them: article + name + unit; the lots, marks and issued
    parts of one position are one."""
    return len({portion_group_key(line) for line in lines})


def _display_number(value: Decimal) -> str:
    return format(value.normalize(), "f")


# Печатные бланки (браузерная печать — см. app.shared.print_sheet). Портированы из SUPPLYMAP
# Issue.gs: buildIssueDoc_ (295-308) — `issue_sheet.py` — и buildIssueReturnDoc (572-587). Чтение, без транзакции.

def picked_differs(kd_article: str, lot_article: str, kd_name: str = "", lot_name: str = "") -> bool:
    """«Замена» (владелец 17.12.2026): взята партия другой детали — другой размер, сечение, число контактов или цвет,
    названные с обеих сторон, или другой код (`pick_relation`). То же написание иначе, уточнение артикула и «не
    сравнить» заменой не считаются; у позиции без артикула КД сравнивать не с чем. Другой цвет, названный в артикуле или
    наименовании обеих сторон, — замена и при том же артикуле (28.12.2026)."""
    from .pick_relation import REPLACED, relation
    return relation(kd_article, lot_article, kd_name, lot_name) == REPLACED


def picked_text(kd_article: str, lot_article: str, kd_name: str = "", lot_name: str = "") -> str:
    """«Набрано» на печатном листе: артикул партии из базы, у замены — «(замена)», у другого цвета — и цвет."""
    from .pick_relation import picked_article
    shown = picked_article(kd_article, kd_name, lot_article, lot_name)
    return f"{shown} (замена)" if picked_differs(kd_article, lot_article, kd_name, lot_name) else shown


def build_issue_return_sheet(request: FulfillmentRequest, now: datetime) -> PrintSheet:
    """«Лист возврата по заявке №…»: только выданные позиции, столбцы возврата/брака пустые —
    заполняются от руки при физической раскладке, до цифрового `complete_return`."""
    if not any(line.issued > 0 for line in request.lines):
        raise FulfillmentValidationError("По заявке ещё нет выданных позиций")
    columns = (
        "№", "Наименование", "ГРН", "Пакет", "Выдано", "Возвр.", "Брак в.", "Брак н.",
        "Место хранения", "✓ / новое место",
    )
    rows: list[tuple[str, ...]] = []
    index = 0
    for line in request.lines:
        if line.issued <= 0:
            continue
        index += 1
        grn = "есть, не заведено" if line.off_book else (line.lot.grn if line.lot else "")
        package = line.lot.package if line.lot else ""
        place = line.lot.storage_location if line.lot else ""
        rows.append((
            str(index), line.name, grn, package, shown_quantity(line.issued),
            "", "", "", place, "",
        ))
    return PrintSheet(
        title=f"ЛИСТ ВОЗВРАТА ПО ЗАЯВКЕ {request.number}",
        subtitle=f"Сформирован: {now.strftime('%d.%m.%Y %H:%M')}",
        columns=columns,
        rows=tuple(rows),
        sign="Разложил: ______________________        Дата: ______________",
    )
