"""Набор «на весь заказ» одной строкой на позицию (владелец 10.12.2026: «если есть дублирующие позиции, то нам бы сделать
так, чтобы можно было привязывать сразу на все КБ, а тут идёт разбивка»).

Позиция проекта — одинаковые артикул, наименование и единица (`unit_key`) во всех КБ. Одно действие над позицией
резервирует партии всем КБ, которые её ещё ждут: КБ по порядку номеров (КБ1, КБ2 … КБ10, без КБ — последней; так же
доска перечисляет КБ проекта и так же идёт `bind_project_lots` / скан ГРН), внутри КБ — её ждущие строки, партии по ГРН.
Каждая строка получает своё ровно тем же `_fill_line_fifo`, что «Взять» строки КБ или выбор партии строке: те же правила
резерва (`_reserve_for_kit`: «Со склада» проекта, резерв техкарты своей КБ, ДОСТУПНО), то же расщепление строки на
взятую часть и ждущий остаток, тот же журнал привязок. Модель данных не меняется: заявка на КБ, строка, резерв партии.

Вся раскладка — одна транзакция: версии всех затронутых заявок сверяются до записи, любая не та или позиции уже нечего
брать — `ConcurrentFulfillmentUpdate` / отказ, не записано ничего; повтор того же запроса после успеха получает 409
(версии ушли вперёд) и ничего не пишет.

`found_items` — то же самое без записи: сколько возьмёт одно «Взять» (`take`) и кому (`kbs[].take`), чтобы кнопка
строки и итог «в резерв» говорили ровно то, что запишет `take_items`."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from app.modules.warehouse.domain import StockLot
from app.shared.identity import Actor
from app.shared.units import unit_key

from .application import (
    ConcurrentFulfillmentUpdate,
    ProjectBinding,
    UnitOfWork,
    _audit_auto_complete,
    _fill_line_fifo,
    kit_lot_refusal,
    refuse_duplicate_kits,
)
from .domain import (
    FulfillmentLine, FulfillmentRequest, FulfillmentValidationError, item_index_key, kb_of, unit_mismatch,
)
from .pick_found import (
    ABSENT, FOUND, PICKED, SIMILAR, FoundLot, FoundPosition, _Budget, _found_lot, _Holders, _lot_order, _Matches,
    _project_positions, _qty,
)
from .pick_scan import project_requests, same_lot_unit

ZERO = Decimal("0")
SHORT = "short"  # точные партии есть, но всем КБ не хватает: «Взять» берёт сколько есть, КБ по порядку


def item_key(article: str, name: str, unit: str) -> str:
    """Ключ позиции проекта: артикул и наименование без регистра и крайних пробелов, единица по `unit_key`."""
    return "|".join((str(article or "").strip().casefold(), str(name or "").strip().casefold(), unit_key(unit)))


def _line_key(line: FulfillmentLine) -> str:
    return item_key(line.article, line.name, line.unit)


@dataclass(frozen=True)
class ItemKb:
    """Одна КБ позиции: сколько нужно, сколько уже взято (строки с партией, «есть, не заведено», выданное), сколько ждёт
    и сколько ей даст «Взять» сейчас."""

    request_id: UUID
    kb: str
    need: Decimal
    taken: Decimal
    waiting: Decimal
    take: Decimal = ZERO


@dataclass(frozen=True)
class FoundItem:
    key: str
    article: str
    name: str
    unit: str
    kbs: tuple[ItemKb, ...]  # КБ по порядку
    need: Decimal
    taken: Decimal
    waiting: Decimal
    take: Decimal  # сколько резервирует одно «Взять» (точные партии, КБ по порядку)
    group: str  # found | short | similar | absent | picked
    note: str  # similar: почему «похоже»; short: «не хватает: КБ4 — 90 м, КБ5 — 120 м»
    match: str
    lots: tuple[FoundLot, ...]  # found/short — точные партии с `take`; similar — показанные первой ждущей строке
    line_ids: tuple[UUID, ...]  # ждущие строки, КБ по порядку
    picked_ids: tuple[UUID, ...] = ()  # взятые строки (партия, «есть, не заведено», выдано) — для «Снять резерв» по КБ и ГРН


def _exact_lots(matches: _Matches, line: FulfillmentLine, issuable) -> list[StockLot]:
    """Точные выдаваемые партии позиции в её единице, по ГРН — тот же выбор, что у «найдено» (`_project_positions`):
    наименование что-то нашло — только точные по наименованию, иначе — по артикулу КД."""
    item = matches.item(line)
    pool = item.named_exact if item.named else item.article_exact
    return sorted((lot for lot in pool if same_lot_unit(lot, line) and issuable(lot)), key=_lot_order)


def short_note(kbs: Sequence[ItemKb], unit: str) -> str:
    """«не хватает: КБ4 — 90 м, КБ5 — 120 м» — КБ, которым «Взять» не закроет потребность, и сколько им не хватит."""
    unit = f" {unit}" if unit else ""
    parts = [f"{kb.kb or '—'} — {_qty(kb.waiting - kb.take)}{unit}" for kb in kbs if kb.waiting - kb.take > 0]
    return f"не хватает: {', '.join(parts)}" if parts else ""


def _items(
    uow, project: str, requests: Sequence[FulfillmentRequest], by_id: Mapping[UUID, StockLot], holders: _Holders,
    matches: _Matches, on_date: date, positions: Sequence[FoundPosition],
) -> list[FoundItem]:
    """Позиции проекта одной строкой: строки всех КБ с тем же ключом, КБ по порядку (`requests` уже в нём). `take` —
    раскладка точных партий по ждущим строкам в этом порядке на общем бюджете (как `_reserve_for_kit`)."""
    refused: dict[UUID, bool] = {}

    def issuable(lot: StockLot) -> bool:
        if lot.id not in refused:
            refused[lot.id] = kit_lot_refusal(lot, project, uow, on_date) is not None
        return not refused[lot.id]

    position_of = {position.line_id: position for position in positions}
    order: list[str] = []
    lines_of: dict[str, list[tuple[FulfillmentRequest, FulfillmentLine]]] = {}
    for request in requests:
        for line in request.lines:
            key = _line_key(line)
            if key not in lines_of:
                order.append(key)
                lines_of[key] = []
            lines_of[key].append((request, line))

    budget = _Budget(by_id, holders, project)
    result: list[FoundItem] = []
    for key in order:
        pairs = lines_of[key]
        first = pairs[0][1]
        waiting_pairs = [(request, line) for request, line in pairs if line.waiting]
        lots = _exact_lots(matches, waiting_pairs[0][1], issuable) if waiting_pairs else []
        takes: dict[UUID, Decimal] = {}  # партия → сколько возьмёт позиция
        free_first: dict[UUID, Decimal] = {}
        kb_take: dict[UUID, Decimal] = {}
        for request, line in waiting_pairs:
            kb = kb_of(request.purpose)
            kb_key = item_index_key(kb) if kb else ""
            need = line.requirement
            for lot in lots:
                if need <= 0:
                    break
                free = budget.free(lot.id, kb_key)
                free_first.setdefault(lot.id, free)
                give = min(need, free)
                if give <= 0:
                    continue
                budget.take(lot.id, kb_key, give)
                takes[lot.id] = takes.get(lot.id, ZERO) + give
                kb_take[request.id] = kb_take.get(request.id, ZERO) + give
                need -= give
        kbs: dict[UUID, ItemKb] = {}
        for request, line in pairs:
            current = kbs.get(request.id) or ItemKb(request_id=request.id, kb=kb_of(request.purpose), need=ZERO,
                                                    taken=ZERO, waiting=ZERO, take=kb_take.get(request.id, ZERO))
            kbs[request.id] = replace(
                current, need=current.need + line.requirement,
                taken=current.taken + (ZERO if line.waiting else line.requirement),
                waiting=current.waiting + (line.requirement if line.waiting else ZERO),
            )
        item_kbs = tuple(kbs.values())
        waiting = sum((kb.waiting for kb in item_kbs), ZERO)
        take = sum(takes.values(), ZERO)
        similar = next((position_of[line.id] for _request, line in waiting_pairs
                        if line.id in position_of and position_of[line.id].group == SIMILAR), None)
        by_lot = {lot.id: lot for lot in lots}
        exact_shown = tuple(
            _found_lot(by_lot[lot_id], free_first.get(lot_id, ZERO), amount,
                       matches.item(first).match_of.get(lot_id))
            for lot_id, amount in sorted(takes.items(), key=lambda pair: _lot_order(by_lot[pair[0]]))
        )
        if waiting <= 0:
            group, note, match, shown = PICKED, "", "", _bound_lots(pairs, by_id)
        elif take >= waiting:
            group, note, shown = FOUND, "", exact_shown
            match = shown[0].match if shown else ""
        elif take > 0:
            group, note, shown = SHORT, short_note(item_kbs, first.unit), exact_shown
            match = shown[0].match if shown else ""
        elif similar is not None:
            group, note, match, shown = SIMILAR, similar.note, similar.match, similar.lots
        else:
            group, note, match, shown = ABSENT, "", "", ()
        taken = sum((kb.taken for kb in item_kbs), ZERO)
        if group in (SIMILAR, ABSENT) and taken > 0:
            # Часть уже взята, точных партий больше нет: строка говорит, каким КБ и сколько не хватает (следующая партия
            # продолжит с них), а не «партия занята» — её держат КБ этого же заказа.
            note = short_note(item_kbs, first.unit)
        result.append(FoundItem(
            key=key, article=first.article, name=first.name, unit=first.unit, kbs=item_kbs,
            need=sum((kb.need for kb in item_kbs), ZERO), taken=taken,
            waiting=waiting, take=min(take, waiting), group=group, note=note, match=match, lots=tuple(shown),
            line_ids=tuple(line.id for _request, line in waiting_pairs),
            picked_ids=tuple(line.id for _request, line in pairs if not line.waiting),
        ))
    return result


def _bound_lots(pairs, by_id: Mapping[UUID, StockLot]) -> tuple[FoundLot, ...]:
    """Партии, которые уже держат строки позиции (для «ГРН» взятой строки), без повторов."""
    seen: dict[UUID, FoundLot] = {}
    for _request, line in pairs:
        if line.lot is None or line.lot.lot_id in seen:
            continue
        stock = by_id.get(line.lot.lot_id)
        seen[line.lot.lot_id] = FoundLot(
            lot_id=line.lot.lot_id, grn=line.lot.grn, package=line.lot.package, free=ZERO,
            place=stock.storage_location if stock else line.lot.storage_location,
            warehouse=stock.warehouse if stock else line.lot.warehouse,
        )
    return tuple(seen.values())


def found_with_items(uow: UnitOfWork, project: str, on_date: date) -> tuple[list[FoundPosition], list[FoundItem]]:
    """Окно проекта: строки по КБ (как `found_positions`) и позиции одной строкой. Только чтение."""
    requests = project_requests(list(uow.fulfillment.open_requests()), project)
    if not requests:
        return [], []
    lots = list(uow.warehouse.filtered(include_zero=False))
    by_id = {lot.id: lot for lot in lots}
    holders = _Holders(uow, lots)
    matches = _Matches([lot for lot in lots if lot.balance > 0])
    positions = _project_positions(uow, project, requests, by_id, holders, matches, on_date)
    return positions, _items(uow, project, requests, by_id, holders, matches, on_date, positions)


@dataclass(frozen=True)
class TakeItem:
    article: str
    name: str
    unit: str
    # Партия, которую выбрал человек («Выбрать…») или скан коробки: идёт первой. `only_lot` — только она (выбор
    # партии), иначе за ней остальные точные партии позиции (скан закрепил коробку, остальное — как «Взять»).
    lot_id: UUID | None = None
    only_lot: bool = False


@dataclass(frozen=True)
class TakeItemsCommand:
    project: str
    items: tuple[TakeItem, ...]
    versions: Mapping[UUID, int]
    actor: Actor
    now: datetime


@dataclass(frozen=True)
class ItemOutcome:
    name: str
    unit: str
    bound: tuple[ProjectBinding, ...]
    short: tuple[tuple[str, Decimal], ...]  # КБ, которым не хватило, и сколько

    @property
    def taken(self) -> Decimal:
        return sum((item.quantity for item in self.bound), ZERO)


@dataclass(frozen=True)
class TakeItemsResult:
    items: tuple[ItemOutcome, ...]
    requests: tuple[FulfillmentRequest, ...]


_STALE = "Заявки проекта изменились после загрузки — обновите экран"


def take_items(command: TakeItemsCommand, uow: UnitOfWork) -> TakeItemsResult:
    """«Взять» позиции на весь заказ: всё или ничего. Каждая позиция раскладывается по своим ждущим строкам, КБ по
    порядку, существующим `_fill_line_fifo`; ни одна позиция ничего не получила бы, заявка изменилась, появилась
    заявка, которой не было на экране, партия не выдаётся или в другой единице — отказ, не записано ничего."""
    project = str(command.project or "").strip()
    if not project:
        raise FulfillmentValidationError("Не выбран проект")
    if not command.items:
        raise FulfillmentValidationError("Не отмечено ни одной позиции")
    keys = [item_key(item.article, item.name, item.unit) for item in command.items]
    if len(set(keys)) != len(keys):
        raise FulfillmentValidationError("Позиция отмечена дважды — обновите экран")
    with uow:
        requests = project_requests(list(uow.fulfillment.open_requests()), project)
        refuse_duplicate_kits(requests)
        wanted = set(keys)
        involved = [request for request in requests
                    if any(line.waiting and _line_key(line) in wanted for line in request.lines)]
        for request in involved:
            if command.versions.get(request.id) != request.version:
                raise ConcurrentFulfillmentUpdate(_STALE)
        lots = list(uow.warehouse.filtered(include_zero=False))
        current_lots = {lot.id: lot for lot in lots}
        matches = _Matches([lot for lot in lots if lot.balance > 0])
        refused: dict[UUID, str | None] = {}

        def refusal(lot: StockLot) -> str | None:
            if lot.id not in refused:
                refused[lot.id] = kit_lot_refusal(lot, project, uow, command.now.date())
            return refused[lot.id]

        saved: dict[UUID, FulfillmentRequest] = {}
        outcomes: list[ItemOutcome] = []
        for item, key in zip(command.items, keys):
            label = item.name or item.article
            waiting_lines = [(request, line) for request in requests for line in request.lines
                             if line.waiting and _line_key(line) == key]
            if not waiting_lines:
                raise ConcurrentFulfillmentUpdate(f"«{label}»: позицию уже набрали — обновите экран")
            targets = [(request.id, line.id) for request, line in waiting_lines]
            first_line = waiting_lines[0][1]
            exact = _exact_lots(matches, first_line, lambda lot: refusal(lot) is None)
            order: list[StockLot] = []
            if item.lot_id is not None:
                chosen = current_lots.get(item.lot_id) or uow.warehouse.get(item.lot_id)
                if chosen is None:
                    raise KeyError(f"Warehouse lot not found: {item.lot_id}")
                mismatch = unit_mismatch(chosen.unit, first_line.unit)
                if mismatch:
                    raise FulfillmentValidationError(f"«{label}», {chosen.grn}: {mismatch}")
                reason = refusal(chosen)
                if reason is not None:
                    raise FulfillmentValidationError(f"«{label}», {chosen.grn}: {reason}")
                current_lots.setdefault(chosen.id, chosen)
                order.append(chosen)
            if not item.only_lot:
                order += [lot for lot in exact if lot.id != item.lot_id]
            if not order:
                raise FulfillmentValidationError(f"«{label}»: на складе нет точной партии — выберите партию")
            bound: list[ProjectBinding] = []
            short: dict[str, Decimal] = {}
            for request_id, line_id in targets:
                request = saved.get(request_id) or next(row for row in requests if row.id == request_id)
                request, left, filled = _fill_line_fifo(
                    request, line_id, [current_lots[lot.id] for lot in order], current_lots, None,
                    command.actor, command.now, uow, {"project": project, "pick": "item"},
                )
                saved[request_id] = request
                bound.extend(filled)
                if left > 0:
                    kb = kb_of(request.purpose) or request.number
                    short[kb] = short.get(kb, ZERO) + left
            if not bound:
                raise FulfillmentValidationError(f"«{label}»: у партий нет доступного остатка — обновите экран")
            outcomes.append(ItemOutcome(name=label, unit=first_line.unit, bound=tuple(bound), short=tuple(short.items())))

        results: list[FulfillmentRequest] = []
        originals = {request.id: request for request in requests}
        for request_id, request in saved.items():
            original = originals[request_id]
            if request is original:
                continue
            # Каждая привязка двигала версию; заявка изменилась один раз — один шаг версии, как ждёт экран.
            request = replace(request, version=original.version + 1).stamped(command.now)
            _audit_auto_complete(original, request, command.actor, command.now, uow)
            uow.fulfillment.add(request)
            results.append(request)
        uow.commit()
        return TakeItemsResult(items=tuple(outcomes), requests=tuple(results))


def take_message(result: TakeItemsResult) -> str:
    """«НВИ 1,5-4: взято 830 шт — КБ1 400, КБ2 300, КБ3 130; не хватает: КБ3 — 470 шт.»"""
    parts = []
    for item in result.items:
        unit = f" {item.unit}" if item.unit else ""
        per_kb: dict[str, Decimal] = {}
        for binding in item.bound:
            name = binding.kb or binding.number
            per_kb[name] = per_kb.get(name, ZERO) + binding.quantity
        text = f"«{item.name}»: взято {_qty(item.taken)}{unit}"
        if len(per_kb) > 1:
            text += " — " + ", ".join(f"{name} {_qty(amount)}" for name, amount in per_kb.items())
        elif per_kb:
            text += f" — {next(iter(per_kb))}"
        if item.short:
            text += "; не хватает: " + ", ".join(f"{name} — {_qty(amount)}{unit}" for name, amount in item.short)
        parts.append(text)
    return ". ".join(parts) + "."
