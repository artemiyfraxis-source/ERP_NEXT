"""Резерв при выборе ГРН в спецификации проекта (T1, 06.10.2026).

A technologist picks a warehouse lot for a spec row (project + КБ + article): the lot is reserved for that КБ at once,
so other projects see less ДОСТУПНО. Techcards keep the binding in the kitset JSON, fulfillment keeps the reserve
(`KitReserve`); this workflow keeps the two in step across the modules:

- a row save holds the reserve first and saves the kitset after; a failed save gives the reserve back to the stored
  state of the rows (never an orphan reserve);
- «Обновить из расчёта», «Отправить на комплектацию» and the project's deletion re-check only rows that already hold
  a reserve: a dropped row or a deleted project releases it, a КБ with its kit request releases what the kit did not
  take. Rows bound before T1 get no reserve here (no backfill) — only on their next save or in their kit request;
- one article on several rows of a КБ is one reserve: the ГРН is picked in its first row and held for the need of every
  row that takes it (`_shares`), and the picked ГРН is written to those rows, so the kit request binds each of them;
- a person's new «Наименование» of a row goes to the КБ's kit requests in the transaction of the save (`_follow_names`).
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from app.modules.fulfillment.application import (
    HoldKitReserveCommand,
    RenamePositionsCommand,
    RequestRename,
    active_kit_reserves,
    hold_kit_reserve,
    kit_key,
    kit_requested_kbs,
    same_unit,
    kit_requests_of,
    project_reserve_by_lot,
    rename_positions_in,
    why_name_stays,
)
from app.modules.fulfillment.domain import (
    RESIZE_FROM, FulfillmentStatus, KitReserve, PositionName, item_index_key, item_line_key,
)
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentRepository
from app.modules.techcards.kitsets import (
    KitAssembly, Kitset, KitComponent, KitLot, KitsetNotFound, component_unit, is_printed_mark, is_printer_consumable,
    KitsetVersionConflict, index_key, issue_tasks, project_key,
)
from app.shared.advisory_lock import lock_project_run
from app.shared.identity import Actor
from app.shared.persistence import lost_race

_log = logging.getLogger(__name__)

RowKey = tuple[str, str]  # (item_index_key(КБ), артикул)
# A row save that met another save of the card (another tab, this screen's previous autosave) is applied again over the
# fresh card this many times in all before the conflict reaches the person (обход 17.12, PRJ-02).
SAVE_ATTEMPTS = 3


_NAMED_IN = RESIZE_FROM | {FulfillmentStatus.READY, FulfillmentStatus.PARTLY_ISSUED}


class ConcurrentKitsetUpdate(RuntimeError):
    """The kitset changed between reading the rows and saving them."""


@dataclass(frozen=True)
class RowWant:
    item_index: str
    article: str
    lot: KitLot | None
    batch: Decimal
    unit: str


def row_key(item_index: str, article: str) -> RowKey:
    return item_index_key(item_index), str(article or "").strip()


def _same_binding(left: KitLot | None, right: KitLot | None) -> bool:
    """One lot: by id, or by ГРН + пакет when a binding is older than lot ids."""
    if left is None or right is None:
        return left is right
    if left.lot_id and right.lot_id:
        return left.lot_id == right.lot_id
    return (left.grn, left.package or "") == (right.grn, right.package or "")


def _picked_from_stock(component: KitComponent) -> bool:
    """Customer material (partner `tolling`) is never ours to hold, even with a ГРН a person bound; the marking printer's
    own tape and marks are not picked."""
    return bool(component.article.strip()) and not component.tolling and not is_printer_consumable(component)


def _article_rows(assembly: KitAssembly) -> dict[str, list[KitComponent]]:
    """Article → its rows of the КБ that are picked from the stock, in the order of the composition."""
    rows: dict[str, list[KitComponent]] = {}
    for component in assembly.components:
        if _picked_from_stock(component):
            rows.setdefault(component.article.strip(), []).append(component)
    return rows


def _shares(lead: KitComponent, row: KitComponent, reference_units: Mapping[str, str] | None) -> bool:
    """`row` takes the ГРН of the article's first row `lead`: no other lot of its own and the same unit. Nothing else can
    be told of two rows of one article — which part of the kit each belongs to is not in the composition."""
    return row is lead or (
        (row.lot is None or _same_binding(row.lot, lead.lot))
        and same_unit(component_unit(row, reference_units), component_unit(lead, reference_units))
    )


def row_wants(kitset: Kitset | None, reference_units: Mapping[str, str] | None = None) -> dict[RowKey, RowWant]:
    """What every article of a КБ asks for: the ГРН of its first row and «на партию» (`batch`) of all the rows that take
    it, each rounded as the kit request rounds it. Of two assemblies with one КБ number («КБ1», «КБ1А») the first wins."""
    wants: dict[RowKey, RowWant] = {}
    if kitset is None:
        return wants
    for assembly in kitset.live_assemblies:
        for article, (lead, *others) in _article_rows(assembly).items():
            key = row_key(assembly.index, article)
            if key in wants:
                continue
            unit = component_unit(lead, reference_units)
            batch = lead.batch(assembly.run, unit=unit)
            for row in others:
                if _shares(lead, row, reference_units):
                    batch += row.batch(assembly.run, unit=component_unit(row, reference_units))
            wants[key] = RowWant(item_index=assembly.index, article=article, lot=lead.lot, batch=batch, unit=unit)
    return wants


def row_reserves(
    assembly: KitAssembly, held: Mapping[RowKey, list[KitReserve]], reference_units: Mapping[str, str] | None = None,
) -> dict[int, tuple[list[KitReserve], Decimal | None]]:
    """For the card: place of a row → (the reserves of its article, how much of them falls on the row). Rows that take one
    ГРН are filled in order, so every cell reads «its share of its need»; None — the row shares with no one."""
    leads = lot_leads(assembly, reference_units)
    shared = {*leads, *leads.values()}
    left: dict[int, Decimal] = {}
    found: dict[int, tuple[list[KitReserve], Decimal | None]] = {}
    for place, row in enumerate(assembly.components):
        reserves = held.get(row_key(assembly.index, row.article)) or []
        if not reserves or place not in shared:
            found[place] = reserves, None
            continue
        lead = leads.get(place, place)
        rest = left.setdefault(lead, sum((item.quantity for item in reserves), Decimal("0")))
        share = min(rest, row.batch(assembly.run, unit=component_unit(row, reference_units)))
        left[lead] = rest - share
        found[place] = reserves, share
    return found


def lot_notes(
    kitset: Kitset, requests: Iterable[Any], held: Mapping[RowKey, list[KitReserve]],
    fulfillment_uow: Callable[[], Any] | None, reference_units: Mapping[str, str] | None = None,
) -> dict[tuple[int, int], dict[str, str]]:
    """For the card: (place of the assembly, place of the row) with a picked ГРН and no techcard reserve on it → why, as it
    is: `short` for the cell, `text` for its hint. Rows that take the ГРН of the first row are not listed. Reads only."""
    notes: dict[tuple[int, int], dict[str, str]] = {}
    if fulfillment_uow is None:
        return notes
    live = kit_requests_of(requests, kitset.project)
    ordered = {id(item) for item in kitset.live_assemblies}
    with fulfillment_uow() as uow:
        for at, assembly in enumerate(kitset.assemblies):
            leads = lot_leads(assembly, reference_units)
            for place, row in enumerate(assembly.components):
                if row.lot is None or place in leads or any(
                        _same_binding(row.lot, KitLot(item.lot_id, item.warehouse, item.grn, item.package))
                        for item in held.get(row_key(assembly.index, row.article)) or ()):
                    continue
                short, text = _why_no_reserve(uow, kitset.project, assembly, row, live.get(item_index_key(assembly.index)),
                                              id(assembly) in ordered, reference_units)
                notes[at, place] = {"short": short, "text": text}
    return notes


def _why_no_reserve(
    uow, project: str, assembly: KitAssembly, row: KitComponent, request: Any, ordered: bool,
    reference_units: Mapping[str, str] | None,
) -> tuple[str, str]:
    grn, unit = row.lot.grn, component_unit(row, reference_units)
    if not ordered:
        return "КБ снята", "КБ снята с заказа — резерва нет"
    if row.tolling:
        return "давальческий", "давальческий материал — со склада не берётся"
    need = row.batch(assembly.run, unit=unit)
    if need <= 0:
        return "не нужен", "на партию нужно 0 — резервировать нечего"
    if request is not None:
        lines = [line for line in request.lines if line.lot is not None
                 and line.article.strip().casefold() == row.article.strip().casefold()
                 and _same_binding(row.lot, KitLot(line.lot.lot_id, line.lot.warehouse, line.lot.grn, line.lot.package or ""))]
        issued = sum((line.issued for line in lines), Decimal("0"))
        reserved = sum((line.reserved for line in lines if line.issued <= 0), Decimal("0"))
        if reserved > 0:
            return f"в заявке {_amount(reserved, unit)}", f"держит заявка {request.number}: {_amount(reserved, unit)}"
        if issued > 0:
            return f"выдано {_amount(issued, unit)}", f"выдано по заявке {request.number}: {_amount(issued, unit)}"
        return "в заявке нет", f"КБ отправлена ({request.number}), под этой партией в заявке ничего не стоит — партию берут в «Наборе»"
    stock = _resolve_lot(uow, row.lot)
    if stock is None:
        return "нет на складе", f"партии {grn} на складе нет"
    if not same_unit(unit, stock.unit):
        return f"партия в {stock.unit}", f"партия {grn} учтена в другой единице ({stock.unit}, а позиция — {unit}): резерв не ставится"
    covered = (project_reserve_by_lot(uow, [stock], project).get(stock.id, Decimal("0")) - sum(
        (item.quantity for item in active_kit_reserves(uow, project) if item.lot_id == stock.id), Decimal("0")))
    if covered >= need:
        return "держит закупка", "партию держит резерв «Со склада» закупки этого проекта"
    if stock.available <= 0:
        return "свободного нет", f"в партии {grn} нет свободного остатка"
    return "не в резерве", f"в партии свободно {_amount(stock.available, stock.unit)}, под эту строку резерва нет"


def lot_leads(assembly: KitAssembly, reference_units: Mapping[str, str] | None = None) -> dict[int, int]:
    """For the card: place of a row → place of the article's first row whose ГРН it takes. Rows with a ГРН picker of their
    own (every first row) are not listed."""
    first: dict[str, int] = {}
    found: dict[int, int] = {}
    for place, row in enumerate(assembly.components):
        lead = first.setdefault(row.article.strip(), place)
        if lead != place and _picked_from_stock(row) and not assembly.components[lead].tolling \
                and _shares(assembly.components[lead], row, reference_units):
            found[place] = lead
    return found


def _with_picked_lots(
    before: Kitset, after: Kitset, edits: Iterable[dict[str, Any]], reference_units: Mapping[str, str] | None,
) -> Kitset:
    """The ГРН a person has just picked (or cleared) in one row goes to the other rows of the article that take it, so the
    kit request binds every one of them. A row holding another lot keeps it."""
    # Without a place `with_edits` has edited every row of the article already.
    picks = [edit for edit in edits if edit.get("pos") is not None and edit.get("lot") is not None]
    if not picks:
        return after
    # By the PLACE of the assembly in the card: a calculation may list one КБ index twice, and the two are not one.
    assemblies = list(after.assemblies)
    for edit in picks:
        old, place = before.assembly(edit["index"]), int(edit["pos"])
        at = next((i for i, item in enumerate(before.assemblies) if item is old), None)
        if at is None:
            continue
        new = assemblies[at]
        lead, was = new.components[place], old.components[place].lot
        rows = list(new.components)
        for other, row in enumerate(rows):
            if other != place and row.article.strip() == lead.article.strip() and _picked_from_stock(row) \
                    and (row.lot is None or _same_binding(row.lot, was)) \
                    and same_unit(component_unit(row, reference_units), component_unit(lead, reference_units)):
                rows[other] = replace(row, lot=lead.lot)
        assemblies[at] = replace(new, components=tuple(rows))
    return replace(after, assemblies=tuple(assemblies))


def share_lots_for_kit(
    kitset: Kitset, indexes: Iterable[str], actor: Actor, now: datetime,
    techcards_uow: Callable[[], Any], fulfillment_uow: Callable[[], Any],
    *, reference_units: Mapping[str, str] | None = None,
) -> Kitset:
    """Before «Отправить на комплектацию»: a card whose ГРН was picked while it stayed in the first row only (saved before
    27.12.2026) gives it to the other rows that take it — else the kit request binds the first row alone and shows a
    shortage next to a full shelf. Nothing to give — nothing is written. A КБ that already has its kit request is left as
    it is. Raises `ConcurrentKitsetUpdate` when the card has changed since it was read. → the card to send."""
    chosen = {index_key(index) for index in indexes}

    def shared(assembly: KitAssembly) -> KitAssembly:
        lots = {}
        for lead, *others in _article_rows(assembly).values():
            if lead.lot is not None:
                lots.update({id(row): lead.lot for row in others
                             if row.lot is None and _shares(lead, row, reference_units)})
        if not lots:
            return assembly
        return replace(assembly, components=tuple(
            replace(row, lot=lots[id(row)]) if id(row) in lots else row for row in assembly.components))

    live = {index_key(item.index) for item in kitset.live_assemblies}
    assemblies = tuple(
        shared(item) if index_key(item.index) in chosen & live else item for item in kitset.assemblies)
    if assemblies == kitset.assemblies:
        return kitset
    with fulfillment_uow() as uow:
        sent = kit_requested_kbs(uow, kitset.project)
    assemblies = tuple(old if item_index_key(old.index) in sent else new
                       for old, new in zip(kitset.assemblies, assemblies, strict=True))
    if assemblies == kitset.assemblies:
        return kitset
    updated = replace(kitset, assemblies=assemblies, updated_at=now, updated_by=actor.name, version=kitset.version + 1)
    _store(kitset, updated, [], {}, actor, now, techcards_uow, None)
    return updated


def _resolve_lot(uow, lot: KitLot):
    """The stock lot of a binding: by id, else by ГРН + пакет (a binding saved before lot ids), as the kit request."""
    stock = uow.warehouse.get(lot.lot_id) if lot.lot_id else None
    if stock is None and lot.grn:
        stock = next((
            item for item in uow.warehouse.list(limit=50, query=lot.grn)
            if item.grn == lot.grn and (item.package or "") == (lot.package or "")
        ), None)
    return stock


def sync_rows(
    project: str,
    kitset: Kitset | None,
    keys: Iterable[RowKey] | None,
    actor: Actor,
    now: datetime,
    fulfillment_uow: Callable[[], Any],
    *,
    versions: Mapping[RowKey, int] | None = None,
    strict: bool = True,
    reference_units: Mapping[str, str] | None = None,
) -> list[str]:
    """Bring the reserves of `keys` in line with the rows of `kitset` (None — the project is gone: release).
    `keys` None — only the rows that hold a reserve now (no backfill). Each row in its own transaction.
    `strict` raises the first failure; otherwise the failures come back as text and the other rows go on."""
    return [f"{key[0]} · {key[1]}: {error}" for key, error in _sync_rows(
        project, kitset, keys, actor, now, fulfillment_uow, versions=versions, strict=strict,
        reference_units=reference_units,
    )]


def _sync_rows(
    project: str, kitset: Kitset | None, keys: Iterable[RowKey] | None, actor: Actor, now: datetime,
    fulfillment_uow: Callable[[], Any], *, versions: Mapping[RowKey, int] | None = None, strict: bool = True,
    reference_units: Mapping[str, str] | None = None,
) -> list[tuple[RowKey, str]]:
    """`sync_rows` with the row of every failure."""
    wants = row_wants(kitset, reference_units)
    with fulfillment_uow() as uow:
        held = {row_key(reserve.item_index, reserve.article) for reserve in active_kit_reserves(uow, project)}
        # nothing held and nothing to hold → the row is left out
        todo = sorted(
            key for key in (held if keys is None else set(keys))
            if key in held or (key in wants and wants[key].lot is not None)
        )
    errors: list[tuple[RowKey, str]] = []
    for key in todo:
        want, seen = wants.get(key), (versions or {}).get(key)
        for attempt in range(1, SAVE_ATTEMPTS + 1):
            try:
                with fulfillment_uow() as uow:
                    stock = None
                    if want is not None and want.lot is not None:
                        _lock_project(uow, project)
                        # The lot first, the request second: a manual request with lots takes no project lock. Written
                        # before the second read it is seen there, after it — it moved the lot, and our write is refused.
                        stock = _resolve_lot(uow, want.lot)
                        if stock is not None and _kit_sent(uow, project, key[0]):
                            stock = None
                    hold_kit_reserve(HoldKitReserveCommand(
                        project=project, item_index=want.item_index if want else key[0], article=key[1],
                        lot_id=stock.id if stock is not None else None,
                        quantity=want.batch if want else Decimal("0"), unit=want.unit if want else "",
                        actor=actor, now=now, expected_lot_version=seen,
                    ), uow)
                    uow.commit()
            except Exception as error:
                # Someone moved the lot between our read and write (a storekeeper's pick, another КБ): nothing of ours is
                # written. No lot version shown to a person to hold to — the row is counted again from what is left.
                if seen is None and attempt < SAVE_ATTEMPTS and lost_race(error):
                    continue
                if strict:
                    raise
                _log.exception("kit reserve %s %s %s", project, *key)
                errors.append((key, str(error)))
            break
    return errors


def _lock_project(uow, project: str) -> None:
    """The project lock «Отправить на комплектацию» creates a request under (`_StillOrdered`): a request created first is
    seen by `_kit_sent` and the row holds nothing next to it; one created after us finds our reserve and takes it over."""
    session = getattr(uow, "session", None)
    if session is not None:
        lock_project_run(session, project)


def _kit_sent(uow, project: str, kb: str) -> bool:
    """The КБ has its kit request, read in the transaction that writes the reserve."""
    kit = kit_key(f"{project} · {kb}")
    return kit is not None and uow.fulfillment.live_kit_request(*kit) is not None


def _amount(value: Decimal, unit: str) -> str:
    text = format(value.normalize(), "f").replace(".", ",")
    return f"{text} {unit}".strip()


def retake_reserves(
    kitset: Kitset, indexes: Iterable[str], actor: Actor, now: datetime, fulfillment_uow: Callable[[], Any],
    *, reference_units: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """КБ returned to the order by «Обновить из расчёта»: their reserves were given back when they left it, so
    `sync_rows` without keys does not see them. Takes them again from what the lots have now. → {КБ: what a person must
    know — which ГРН are held again, which position holds none or not all of its need, and why}; a КБ without a picked
    ГРН is not listed."""
    chosen = {index_key(index) for index in indexes}
    wants = {key: want for key, want in row_wants(kitset, reference_units).items()
             if want.lot is not None and want.batch > 0 and index_key(want.item_index) in chosen}
    if not wants:
        return {}
    failed = dict(_sync_rows(kitset.project, kitset, wants, actor, now, fulfillment_uow, strict=False,
                             reference_units=reference_units))
    names = {row_key(assembly.index, article): _row_name(rows[0])
             for assembly in kitset.live_assemblies for article, rows in _article_rows(assembly).items()}
    taken: dict[str, list[str]] = {}
    missed: dict[str, list[str]] = {}
    with fulfillment_uow() as uow:
        kitted = kit_requested_kbs(uow, kitset.project)
        active = active_kit_reserves(uow, kitset.project)
        for key, want in wants.items():
            stock = _resolve_lot(uow, want.lot)
            held = sum((item.quantity for item in active if row_key(item.item_index, item.article) == key), Decimal("0"))
            # What the project's own «Со склада» covers hold on the lot goes to its kit first: no second reserve for it.
            covered = Decimal("0") if stock is None else (
                project_reserve_by_lot(uow, [stock], kitset.project).get(stock.id, Decimal("0"))
                - sum((item.quantity for item in active if item.lot_id == stock.id), Decimal("0")))
            short = want.batch - held - max(covered, Decimal("0"))
            if held > 0:
                taken.setdefault(want.item_index, []).append(f"{want.lot.grn} ({_amount(held, want.unit)})")
            if short <= 0:
                continue
            if key[0] in kitted:
                why = "ГРН держит заявка на комплектацию"
            elif key in failed:
                why = failed[key].rstrip(".")
            elif stock is None:
                why = f"партии {want.lot.grn} нет на складе"
            elif not same_unit(want.unit, stock.unit):
                why = f"партия {want.lot.grn} в другой единице ({stock.unit})"
            elif held > 0:
                why = f"не хватает {_amount(short, want.unit)}"
            else:
                why = f"в {want.lot.grn} свободного нет"
            missed.setdefault(want.item_index, []).append(f"«{names.get(key) or want.article}» — {why}")
    told = {}
    for want in wants.values():
        index = want.item_index
        parts = [
            *([f"Резерв ГРН взят снова: {', '.join(taken[index])}."] if index in taken else []),
            *([f"Резерв {'взят не весь' if index in taken else 'не взят'}: {'; '.join(missed[index])}."]
              if index in missed else []),
        ]
        if parts:
            told[index] = " ".join(parts)
    return told


def _binding(lot: KitLot | None) -> tuple[str, str, str] | None:
    if lot is None:
        return None
    return str(lot.lot_id or ""), lot.grn, lot.package


def _picked_versions(current: Kitset, edits: Iterable[dict[str, Any]]) -> tuple[list[RowKey], dict[RowKey, int]]:
    """The edited rows and, for a row whose ГРН changes, the lot version the picker showed (`lot.version`)."""
    before = row_wants(current)
    keys: list[RowKey] = []
    versions: dict[RowKey, int] = {}
    for edit in edits:
        key = row_key(edit.get("index") or "", edit.get("art") or "")
        keys.append(key)
        lot = edit.get("lot")
        if not isinstance(lot, dict) or lot.get("version") in (None, ""):
            continue
        old = before.get(key)
        new = (str(lot.get("lot_id") or ""), str(lot.get("grn") or "").strip(), str(lot.get("package") or "").strip())
        if old is None or _binding(old.lot) != new:
            try:
                versions[key] = int(lot["version"])
            except (TypeError, ValueError):
                continue
    return keys, versions


def save_rows(
    project: str,
    edits: list[dict[str, Any]],
    actor: Actor,
    now: datetime,
    techcards_uow: Callable[[], Any],
    fulfillment_uow: Callable[[], Any] | None,
    *, reference_units: Mapping[str, str] | None = None,
) -> tuple[Kitset, int, Kitset, tuple[RequestRename, ...]]:
    """`portalKitsetSave` with the reserve: the edited rows' reserves first, then the kitset under its version. If the
    reserve or the save fails, the rows' reserves go back to what the stored kitset says, and the failure is raised.
    The card saved by someone else in between: the same row edits go again over the fresh card (`SAVE_ATTEMPTS` in
    all) — an edit names whole cells of its rows, so this is the order the two saves would have had one after the
    other. A cell the edit's `base` says was different is refused on every attempt (`KitsetCellConflict`).
    The lot version the picker showed is checked on the first attempt only: a retry comes after that attempt held the
    reserve (and its restore gave it back), which raised the lot's version itself; the retry still takes the same lot
    by id and holds no more than its ДОСТУПНО (`hold_kit_reserve`). → (saved card, rows updated, the card the edits
    were applied to, what a changed «Наименование» did to the kit requests)."""
    for attempt in range(1, SAVE_ATTEMPTS + 1):
        with techcards_uow() as uow:
            current = uow.kitsets.get(project)
        if current is None:
            raise KitsetNotFound(f"Карточка набора «{project}» не найдена")
        updated, count = current.with_edits(edits, who=actor.name, now=now)
        updated = _with_picked_lots(current, updated, edits, reference_units)
        keys, versions = _picked_versions(current, edits)
        if attempt > 1:
            versions = {}
        try:
            renames = _store(current, updated, keys, versions, actor, now, techcards_uow, fulfillment_uow,
                             reference_units=reference_units, follow_names=fulfillment_uow is not None)
        except ConcurrentKitsetUpdate:
            if attempt == SAVE_ATTEMPTS:
                raise
            continue
        return updated, count, current, renames
    raise AssertionError("unreachable")


def _row_name(component: KitComponent) -> str:
    """The name a kit request writes for a row (`issue_tasks`)."""
    return component.name.strip() or component.article.strip()


def _renamed_kbs(before: Kitset, after: Kitset) -> list[tuple[str, tuple[str, ...], tuple[PositionName, ...]]]:
    """КБ with a changed name: (the assembly edited, every assembly with its number, all rows of them, old name → new one).
    A row edit never moves rows (`Kitset.with_edits`), so a row is compared with itself: the row at its place."""
    found: dict[str, tuple[str, tuple[str, ...], tuple[PositionName, ...]]] = {}
    for old, new in zip(before.live_assemblies, after.live_assemblies, strict=True):
        kb = item_index_key(new.index)
        if kb in found or [_row_name(row) for row in old.components] == [_row_name(row) for row in new.components]:
            continue
        found[kb] = new.index, tuple(item.index for item in _same_kb(after, kb)), tuple(
            PositionName(article=was.article.strip(), before=_row_name(was), after=_row_name(now_))
            for was_kb, now_kb in zip(_same_kb(before, kb), _same_kb(after, kb), strict=True)
            for was, now_ in zip(was_kb.components, now_kb.components, strict=True)
        )
    return list(found.values())


def _same_kb(kitset: Kitset, kb: str) -> tuple[KitAssembly, ...]:
    """Every assembly of the card with this КБ number, also one «снята с заказа»: «КБ1» and «КБ1А» are one КБ for a kit
    request (`kit_key`)."""
    return tuple(assembly for assembly in kitset.assemblies if item_index_key(assembly.index) == kb)


def names_not_in_composition(request: Any, assemblies: Iterable[KitAssembly]) -> dict[tuple[str, str], str]:
    """Positions of a request whose КД article is in the КБ's composition, but under other names only: {position: the name
    it has in the request}. Says that they differ, not which row is which. All rows count, also those with no need."""
    rows = [(component.article, _row_name(component)) for assembly in assemblies for component in assembly.components]
    named = {item_line_key(article, name) for article, name in rows}
    articles = {key[0] for key in named} - {""}
    found: dict[tuple[str, str], str] = {}
    for line in request.lines:
        key = item_line_key(line.article, line.name)
        if key[0] in articles and key not in named:
            found.setdefault(key, line.name)
    return found


class _RequestsIn:
    """The kit requests and the journal in the session of the composition save: one transaction for both."""

    def __init__(self, uow):
        self.fulfillment, self.audit = SqlAlchemyFulfillmentRepository(uow.session), uow.audit


def _follow_names(
    uow, before: Kitset, after: Kitset, actor: Actor, now: datetime,
) -> tuple[RequestRename, ...]:
    """The kit requests of a КБ take the names a person has just given its rows (owner 24.12.2026: the request showed
    the КД wire, the picker looked for it). Called after the card is written, before the commit."""
    return tuple(
        outcome for index, assemblies, rows in _renamed_kbs(before, after)
        for outcome in rename_positions_in(RenamePositionsCommand(
            project=after.project, item_index=index, assemblies=assemblies, rows=rows, actor=actor, now=now,
        ), _RequestsIn(uow))
    )


def stale_kit_requests(
    before: Kitset, after: Kitset, edits: Iterable[dict[str, Any]], fulfillment_uow: Callable[[], Any] | None,
    *, reference_units: Mapping[str, str] | None = None,
) -> list[dict[str, str]]:
    """КБ whose live kit request keeps the old quantities after a spec edit (prod 17.12: 312 м in the request, 1248 м
    needed): an edited row's «на партию» changed and its КБ already has a kit request (any status but «Отменена»). A
    spec edit never resizes the request; the same run again (`PUT /run`) does — but only from the statuses the request
    itself resizes from (`RESIZE_FROM`): `resizable` False — issued, partly issued or on the shelf, the shortage goes
    out as «Довыдача». Reads only the project's requests. → [{index, no, status, resizable}]."""
    if fulfillment_uow is None:
        return []
    old, new = _article_needs(before, reference_units), _article_needs(after, reference_units)
    changed: dict[str, str] = {}
    for edit in edits:
        assembly = after.assembly(edit.get("index") or "")
        if assembly is None:
            continue
        key = index_key(assembly.index), str(edit.get("art") or "").strip()
        if old.get(key) != new.get(key):
            changed.setdefault(item_index_key(assembly.index), assembly.index)
    if not changed:
        return []
    with fulfillment_uow() as uow:
        live = kit_requests_of(uow.fulfillment.for_project(after.project), after.project)
    tasks = _tasks(after, reference_units)
    return [
        {"index": index, "no": live[kb].number, "status": live[kb].status.value,
         "resizable": live[kb].status in RESIZE_FROM}
        for kb, index in changed.items() if kb in live and _quantities_differ(live[kb], tasks.get(kb))
    ]


def _article_needs(
    kitset: Kitset, reference_units: Mapping[str, str] | None,
) -> dict[tuple[str, str], tuple[Decimal, ...]]:
    """(КБ, article) → the need of every row of it the kit request would list, in the order of the rows."""
    needs: dict[tuple[str, str], tuple[Decimal, ...]] = {}
    for task in issue_tasks(kitset, set(), reference_units=reference_units):
        for item in task.items:
            key = index_key(task.index), item.article
            needs[key] = (*needs.get(key, ()), item.need)
    return needs


def _tasks(kitset: Kitset, reference_units: Mapping[str, str] | None) -> dict[str, Any]:
    return {item_index_key(task.index): task for task in issue_tasks(kitset, set(), reference_units=reference_units)}


def _items(task: Any) -> tuple:
    return task.items if task is not None else ()


def _waiting_marks(request: Any, task: Any) -> int:
    """Lines of a kit request that still wait for a printed mark the composition no longer sends to the kit: a recount
    drops them, and until then the kit cannot become «Укомплектован»."""
    listed = {item_line_key(item.article, item.name) for item in _items(task)}
    return sum(
        line.waiting and item_line_key(line.article, line.name) not in listed and is_printed_mark(line.article, line.name)
        for line in request.lines
    )


def _quantities_differ(request: Any, task: Any, *, but: Collection[str] = ()) -> bool:
    return bool(_quantity_changes(request, task, but=but))


def _quantity_changes(request: Any, task: Any, *, but: Collection[str] = ()) -> list[dict[str, Any]]:
    """→ [{article, name, unit, was, need}], the request's positions first. Empty — nothing differs.

    The request asks for other QUANTITIES than the КБ's composition, position by position (article + name). A
    position whose unit differs between the request and the composition (prod: ТВ-40 «шт» against «м») is not
    compared — that is a unit question, not an old quantity. A printed mark the composition no longer sends to the
    kit (`is_printer_consumable`) is not an old quantity either: a request made before that rule still lists it.
    `but` — articles left out: their names differ, so a difference by name proves nothing about quantities."""
    named: dict[tuple[str, str], tuple[str, str, str]] = {}
    have: dict[tuple[str, str], Decimal] = {}
    have_units: dict[tuple[str, str], set[str]] = {}
    for line in request.lines:
        key = item_line_key(line.article, line.name)
        have[key] = have.get(key, Decimal("0")) + line.requirement
        have_units.setdefault(key, set()).add(line.unit)
        named.setdefault(key, (line.article, line.name, line.unit))
    want: dict[tuple[str, str], Decimal] = {}
    want_units: dict[tuple[str, str], str] = {}
    for item in (task.items if task is not None else ()):
        key = item_line_key(item.article, item.name)
        want[key] = want.get(key, Decimal("0")) + item.need
        want_units[key] = item.unit
        named[key] = (item.article, item.name, item.unit)
    changes = []
    for key in dict.fromkeys((*have, *want)):
        if key[0] in but:
            continue
        if key in have and key in want and not all(same_unit(unit, want_units[key]) for unit in have_units[key]):
            continue
        if key not in want and is_printed_mark(*key):
            continue
        was, need = have.get(key, Decimal("0")), want.get(key, Decimal("0"))
        if was != need:
            article, name, unit = named[key]
            changes.append({"article": article, "name": name, "unit": unit, "was": was, "need": need})
    return changes


def add_row(
    project: str,
    index: str,
    component: KitComponent,
    actor: Actor,
    now: datetime,
    techcards_uow: Callable[[], Any],
    fulfillment_uow: Callable[[], Any] | None,
) -> tuple[Kitset, bool]:
    """Технолог добавил комплектующее в КБ: строка набора без ГРН (резервировать нечего). Второе — КБ уже отправлена на
    комплектацию: живая заявка новую строку не получит, недостающее выдаёт «Довыдать»."""
    with techcards_uow() as uow:
        current = uow.kitsets.get(project)
    if current is None:
        raise KitsetNotFound(f"Карточка набора «{project}» не найдена")
    updated = current.with_component(index, component, who=actor.name, now=now)
    _store(current, updated, [], {}, actor, now, techcards_uow, None)
    kitted = False
    if fulfillment_uow is not None:
        with fulfillment_uow() as uow:
            kitted = item_index_key(index) in kit_requested_kbs(uow, project)
    return updated, kitted


def remove_row(
    project: str,
    index: str,
    article: str,
    actor: Actor,
    now: datetime,
    techcards_uow: Callable[[], Any],
    fulfillment_uow: Callable[[], Any] | None,
    *, reference_units: Mapping[str, str] | None = None,
) -> Kitset:
    """Убрать строку технолога; её резерв ГРН, если строку успели привязать, снимается."""
    with techcards_uow() as uow:
        current = uow.kitsets.get(project)
    if current is None:
        raise KitsetNotFound(f"Карточка набора «{project}» не найдена")
    updated = current.without_component(index, article, who=actor.name, now=now)
    _store(current, updated, [row_key(index, article)], {}, actor, now, techcards_uow, fulfillment_uow,
           reference_units=reference_units)
    return updated


def _store(
    current: Kitset, updated: Kitset, keys: list[RowKey], versions: dict[RowKey, int], actor: Actor, now: datetime,
    techcards_uow: Callable[[], Any], fulfillment_uow: Callable[[], Any] | None,
    *, reference_units: Mapping[str, str] | None = None, follow_names: bool = False,
) -> tuple[RequestRename, ...]:
    """The rows' reserves first, then the kitset under its version; on a failure the reserves go back to the stored
    kitset and the failure is raised. `follow_names` — changed names go to the kit requests with the kitset."""
    project = current.project
    renames: tuple[RequestRename, ...] = ()
    try:
        if fulfillment_uow is not None:
            sync_rows(updated.project, updated, keys, actor, now, fulfillment_uow,
                      versions=versions, reference_units=reference_units)
        try:
            with techcards_uow() as uow:
                if uow.kitsets.get(project) is None:
                    raise KitsetNotFound(f"Карточка набора «{project}» не найдена")
                # Checked under the project lock: a save that waited for it never writes over the one it waited for.
                uow.kitsets.save(updated, expected_version=current.version)
                if follow_names:
                    renames = _follow_names(uow, current, updated, actor, now)
                uow.commit()
        except (KitsetVersionConflict, StaleDataError, DBAPIError) as error:
            # The requests are locked in creation order, a bulk pick writes them in its own: PostgreSQL may break the
            # circle by stopping us. Nothing is written then, the save goes again (`save_rows`).
            if isinstance(error, DBAPIError) and (isinstance(error, IntegrityError) or not lost_race(error)):
                raise
            raise ConcurrentKitsetUpdate("Карточка проекта изменена конкурентно — обновите") from error
    except Exception:
        if fulfillment_uow is not None:
            _restore(current.project, keys, actor, now, techcards_uow, fulfillment_uow, reference_units=reference_units)
        raise
    return renames


def _restore(
    project: str, keys: list[RowKey], actor: Actor, now: datetime,
    techcards_uow: Callable[[], Any], fulfillment_uow: Callable[[], Any],
    *, reference_units: Mapping[str, str] | None = None,
) -> None:
    """After a failed save: the rows' reserves follow the kitset as stored (gone — released)."""
    try:
        with techcards_uow() as uow:
            stored = uow.kitsets.get(project)
        errors = sync_rows(project, stored, keys, actor, now, fulfillment_uow,
                           strict=False, reference_units=reference_units)
        if errors:
            _log.error("kit reserve restore %s: %s", project, "; ".join(errors))
    except Exception:  # noqa: BLE001 — the original failure is what the person sees
        _log.exception("kit reserve restore %s", project)


def stale_changes(
    kitset: Kitset, requests: Iterable[Any], *, reference_units: Mapping[str, str] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """КБ (`item_index_key`) → what a recount of its live kit request would change, position by position «было → нужно»."""
    live, tasks = kit_requests_of(requests, kitset.project), _tasks(kitset, reference_units)
    found = {}
    for assembly in kitset.live_assemblies:
        kb = item_index_key(assembly.index)
        if kb in live and kb not in found:
            names = names_not_in_composition(live[kb], _same_kb(kitset, kb))
            found[kb] = _quantity_changes(live[kb], tasks.get(kb), but={article for article, _name in names})
    return found


def made_kbs(kitset: Kitset, goods: Iterable[Any]) -> dict[str, Decimal]:
    """КБ (`item_index_key`) whose whole run finished goods have accepted → how much. Nothing is picked for it any more:
    a recount would ask the warehouse for material for goods already made (обход 26.12.2026, 663К.2). Two assemblies under
    one КБ number are never called made: accepted goods do not say which of them."""
    accepted: dict[str, Decimal] = {}
    for good in goods:
        kb = item_index_key(good.item_index)
        accepted[kb] = accepted.get(kb, Decimal("0")) + Decimal(good.accepted or 0)
    return {
        kb: accepted[kb] for assembly in kitset.live_assemblies
        if (kb := item_index_key(assembly.index)) in accepted
        and 0 < assembly.run <= accepted[kb] and len(_same_kb(kitset, kb)) == 1
    }


def open_stale_kits(
    kitset: Kitset, requests: Iterable[Any], *, reference_units: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    """КБ whose open kit request (a status it is resized from, `RESIZE_FROM`) asks for other quantities than the spec
    now (`_quantities_differ`), or whose names differ from it (`names_not_in_composition` → `other_names`): there a recount replaces what still
    waits and is refused while an old name holds a ГРН. The card shows it until the request is recounted — here or anywhere else. A request that refuses to be resized is not reported here (the save's
    answer says «Довыдача»). `requests` — the project's kit requests already read (the card's facts). →
    [{index, no, status}]; a request with waiting printed marks (`_waiting_marks`) is listed too, with `marks` — how
    many lines — and `old_quantities` — whether other quantities are old as well; `only_marks` — nothing else is in the
    request, a recount would empty it and is refused: the person cancels it."""
    live = kit_requests_of(requests, kitset.project)
    live = {kb: request for kb, request in live.items() if request.status in RESIZE_FROM}
    if not live:
        return []
    tasks = _tasks(kitset, reference_units)
    stale = []
    for assembly in kitset.live_assemblies:
        kb = item_index_key(assembly.index)
        request = live.get(kb)
        if request is None:
            continue
        names = names_not_in_composition(request, _same_kb(kitset, kb))
        differ = _quantities_differ(request, tasks.get(kb), but={article for article, _name in names})
        marks = _waiting_marks(request, tasks.get(kb))
        if not (differ or marks or names):
            continue
        stale.append({
            "index": assembly.index, "no": request.number, "status": request.status.value,
            **({"old_quantities": differ} if marks or names else {}),
            **({"marks": marks} if marks else {}),
            **({"other_names": list(names.values())} if names else {}),
            **({"only_marks": True} if marks == len(request.lines) and not _items(tasks.get(kb)) else {}),
        })
    return stale


def requests_with_other_names(kitset: Kitset, requests: Iterable[Any]) -> list[dict[str, Any]]:
    """Requests no recount reaches now that ask for a part by a name the КБ's composition does not have: an open
    «Довыдача», a main kit on the handout shelf or partly out. The card says it for as long as it is so. The others are
    `open_stale_kits`; closed and cancelled ones are history. → [{index, no, status, kind, positions, reason}]."""
    found = []
    live = {item_index_key(assembly.index) for assembly in kitset.live_assemblies}
    for request in requests:
        key = kit_key(request.purpose)
        reason = why_name_stays(request)
        if key is None or key[0] != project_key(kitset.project) or key[1] not in live or not reason \
                or request.status not in _NAMED_IN:
            continue
        names = names_not_in_composition(request, _same_kb(kitset, key[1]))
        if names:
            found.append({"index": key[1], "no": request.number, "status": request.status.word,
                          "kind": request.kind.value, "positions": list(names.values()), "reason": reason})
    return found


def resync_project(
    project: str, actor: Actor, now: datetime,
    techcards_uow: Callable[[], Any], fulfillment_uow: Callable[[], Any] | None,
    *, reference_units: Mapping[str, str] | None = None,
) -> str:
    """After «Обновить из расчёта» / «Отправить на комплектацию»: the rows holding a reserve follow the stored kitset —
    a dropped row releases, a changed run re-counts, a КБ with its kit request gives back what the kit did not take.
    Never fails the step it follows: the failures come back as text ('' — none)."""
    if fulfillment_uow is None:
        return ""
    try:
        with techcards_uow() as uow:
            kitset = uow.kitsets.get(project)
        return "; ".join(sync_rows(
            kitset.project if kitset is not None else project, kitset, None, actor, now, fulfillment_uow, strict=False,
            reference_units=reference_units,
        ))
    except Exception as error:  # noqa: BLE001
        _log.exception("kit reserve resync %s", project)
        return str(error)


def release_project(project: str, actor: Actor, now: datetime, fulfillment_uow: Callable[[], Any] | None) -> str:
    """The project is deleted: every techcard reserve it holds goes back to its lot. Failures come back as text."""
    if fulfillment_uow is None:
        return ""
    try:
        return "; ".join(sync_rows(project, None, None, actor, now, fulfillment_uow, strict=False))
    except Exception as error:  # noqa: BLE001 — the card is already deleted, the answer must arrive
        _log.exception("kit reserve release %s", project)
        return str(error)


def spec_wants(project: str, techcards_uow: Callable[[], Any] | None) -> Callable[[KitReserve], bool] | None:
    """«Отменить скан»: whether the spec row of a techcard reserve still asks for that reserve's lot — the row is
    there, not customer material, its ГРН is that lot (by id, else ГРН + пакет). A row cleared or re-picked since the
    scan → False: the reserve is not revived, its part goes to free stock. No techcards port → None (not known)."""
    if techcards_uow is None:
        return None
    with techcards_uow() as uow:
        kitset = uow.kitsets.get(project)
    wants = row_wants(kitset)

    def wanted(reserve: KitReserve) -> bool:
        want = wants.get(row_key(reserve.item_index, reserve.article))
        lot = want.lot if want is not None else None
        if lot is None:
            return False
        if lot.lot_id is not None:
            return lot.lot_id == reserve.lot_id
        return bool(lot.grn) and lot.grn == reserve.grn and (lot.package or "") == (reserve.package or "")

    return wanted


def reserves_by_row(project: str, fulfillment_uow: Callable[[], Any] | None) -> dict[RowKey, list[KitReserve]]:
    """The card shows what each row holds: {(КБ, артикул): active reserves}."""
    if fulfillment_uow is None:
        return {}
    with fulfillment_uow() as uow:
        reserves = active_kit_reserves(uow, project)
    rows: dict[RowKey, list[KitReserve]] = {}
    for reserve in reserves:
        rows.setdefault(row_key(reserve.item_index, reserve.article), []).append(reserve)
    return rows
