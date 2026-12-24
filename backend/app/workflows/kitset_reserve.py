"""Резерв при выборе ГРН в спецификации проекта (T1, 06.10.2026).

A technologist picks a warehouse lot for a spec row (project + КБ + article): the lot is reserved for that КБ at once,
so other projects see less ДОСТУПНО. Techcards keep the binding in the kitset JSON, fulfillment keeps the reserve
(`KitReserve`); this workflow keeps the two in step across the modules:

- a row save holds the reserve first and saves the kitset after; a failed save gives the reserve back to the stored
  state of the rows (never an orphan reserve);
- «Обновить из расчёта», «Отправить на комплектацию» and the project's deletion re-check only rows that already hold
  a reserve: a dropped row or a deleted project releases it, a КБ with its kit request releases what the kit did not
  take. Rows bound before T1 get no reserve here (no backfill) — only on their next save or in their kit request;
- a person's new «Наименование» of a row goes to the КБ's kit requests in the transaction of the save (`_follow_names`).
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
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
    rename_positions_in,
    why_name_stays,
)
from app.modules.fulfillment.domain import (
    RESIZE_FROM, FulfillmentStatus, KitReserve, PositionName, item_index_key, item_line_key,
)
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentRepository
from app.modules.techcards.kitsets import (
    KitAssembly, Kitset, KitComponent, KitLot, KitsetNotFound, component_unit, is_printed_mark, is_printer_consumable,
    KitsetVersionConflict, issue_tasks, project_key,
)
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


def row_wants(kitset: Kitset | None, reference_units: Mapping[str, str] | None = None) -> dict[RowKey, RowWant]:
    """What every spec row asks for: its ГРН and «на партию» (`batch`) in the row's unit. The first row of a key wins."""
    wants: dict[RowKey, RowWant] = {}
    if kitset is None:
        return wants
    for assembly in kitset.live_assemblies:
        for component in assembly.components:
            # Customer material (partner `tolling`) is never ours to hold, even with a ГРН a person bound.
            if component.tolling or is_printer_consumable(component):
                continue
            key = row_key(assembly.index, component.article)
            if key[1] and key not in wants:
                unit = component_unit(component, reference_units)
                wants[key] = RowWant(
                    item_index=assembly.index, article=key[1], lot=component.lot,
                    batch=component.batch(assembly.run, unit=unit), unit=unit,
                )
    return wants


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
    wants = row_wants(kitset, reference_units)
    with fulfillment_uow() as uow:
        held = {row_key(reserve.item_index, reserve.article) for reserve in active_kit_reserves(uow, project)}
        # nothing held and nothing to hold → the row is left out
        todo = sorted(
            key for key in (held if keys is None else set(keys))
            if key in held or (key in wants and wants[key].lot is not None)
        )
        kitted = kit_requested_kbs(uow, project) if any(key in wants and wants[key].lot for key in todo) else set()
    errors: list[str] = []
    for key in todo:
        want = wants.get(key)
        try:
            with fulfillment_uow() as uow:
                stock = None
                if want is not None and want.lot is not None and key[0] not in kitted:
                    stock = _resolve_lot(uow, want.lot)
                hold_kit_reserve(HoldKitReserveCommand(
                    project=project, item_index=want.item_index if want else key[0], article=key[1],
                    lot_id=stock.id if stock is not None else None,
                    quantity=want.batch if want else Decimal("0"), unit=want.unit if want else "",
                    actor=actor, now=now, expected_lot_version=(versions or {}).get(key),
                ), uow)
                uow.commit()
        except Exception as error:
            if strict:
                raise
            _log.exception("kit reserve %s %s %s", project, *key)
            errors.append(f"{key[0]} · {key[1]}: {error}")
    return errors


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
    old, new = row_wants(before, reference_units), row_wants(after, reference_units)
    changed: dict[str, str] = {}
    for edit in edits:
        key = row_key(edit.get("index") or "", edit.get("art") or "")
        was, now_ = old.get(key), new.get(key)
        if was is not None and now_ is not None and was.batch != now_.batch:
            changed.setdefault(key[0], now_.item_index)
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
    """The request asks for other QUANTITIES than the КБ's composition, position by position (article + name). A
    position whose unit differs between the request and the composition (prod: ТВ-40 «шт» against «м») is not
    compared — that is a unit question, not an old quantity. A printed mark the composition no longer sends to the
    kit (`is_printer_consumable`) is not an old quantity either: a request made before that rule still lists it.
    `but` — articles left out: their names differ, so a difference by name proves nothing about quantities."""
    have: dict[tuple[str, str], Decimal] = {}
    have_units: dict[tuple[str, str], set[str]] = {}
    for line in request.lines:
        key = item_line_key(line.article, line.name)
        have[key] = have.get(key, Decimal("0")) + line.requirement
        have_units.setdefault(key, set()).add(line.unit)
    want: dict[tuple[str, str], Decimal] = {}
    want_units: dict[tuple[str, str], str] = {}
    for item in (task.items if task is not None else ()):
        key = item_line_key(item.article, item.name)
        want[key] = want.get(key, Decimal("0")) + item.need
        want_units[key] = item.unit
    for key in set(have) | set(want):
        if key[0] in but:
            continue
        if key in have and key in want and not all(same_unit(unit, want_units[key]) for unit in have_units[key]):
            continue
        if key not in want and is_printed_mark(*key):
            continue
        if have.get(key, Decimal("0")) != want.get(key, Decimal("0")):
            return True
    return False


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
