"""Набор «на весь заказ» одной строкой на позицию (владелец 10.12.2026: «если есть дублирующие позиции, то нам бы сделать
так, чтобы можно было привязывать сразу на все КБ, а тут идёт разбивка»).

Позиция проекта — одинаковые артикул, наименование и единица (`unit_key`) во всех КБ. Одно действие над позицией
резервирует партии всем КБ, которые её ещё ждут: КБ по порядку номеров (КБ1, КБ2 … КБ10, без КБ — последней; так же
доска перечисляет КБ проекта и так же идёт `bind_project_lots` / скан ГРН), внутри КБ — её ждущие строки, партии:
сначала со своим резервом, потом свободные по ГРН (`own_first`).
Каждая строка получает своё ровно тем же `_fill_line_fifo`, что «Взять» строки КБ или выбор партии строке: те же правила
резерва (`_reserve_for_kit`: «Со склада» проекта, резерв техкарты своей КБ, ДОСТУПНО), то же расщепление строки на
взятую часть и ждущий остаток, тот же журнал привязок. Модель данных не меняется: заявка на КБ, строка, резерв партии.

Вся раскладка — одна транзакция: версии всех затронутых заявок сверяются до записи, любая не та или позиции уже нечего
брать — `ConcurrentFulfillmentUpdate` / отказ, не записано ничего.

Повтор. Нажатие несёт ключ повтора (`Idempotency-Key`, как сдача в производстве): повтор с тем же ключом (ответ потерян)
отдаёт первый результат из записи `ITEMS_TAKEN` и не пишет ничего; тот же ключ с другим телом — 409. Повтор БЕЗ ключа
после успеха не обязательно 409: КБ, которую первый вызов закрыл, выпадает из сверяемых заявок, а версия КБ, которой
не хватило, не менялась (партия 400, КБ1 — 400, КБ2 — 300: КБ2 ничего не получила) — повтор проходит сверку и получает
422 «нет доступного остатка» или берёт КБ2 НОВУЮ партию, если она пришла между вызовами. Двойного резерва нет: строку
ограничивает её потребность.

`mark_items_absent` — «Нет на складе» / снять отметку для всех ждущих строк позиции одной транзакцией, той же сверкой
версий.

`found_items` — то же самое без записи: сколько возьмёт одно «Взять» (`take`) и кому (`kbs[].take`), чтобы кнопка
строки и итог «в резерв» говорили ровно то, что запишет `take_items`."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
from uuid import NAMESPACE_URL, UUID, uuid5

from app.modules.warehouse.domain import StockLot
from app.shared.events import AuditEvent
from app.shared.identity import Actor
from app.shared.units import unit_key

from .application import (
    ConcurrentFulfillmentUpdate,
    ProjectBinding,
    UnitOfWork,
    _audit_auto_complete,
    _fill_line_fifo,
    _kit_order,
    _scan_bindings,
    apply_absent,
    kit_lot_refusal,
    record_absent,
    refuse_duplicate_kits,
)
from .domain import (
    FulfillmentLine, FulfillmentRequest, FulfillmentValidationError, item_index_key, kb_of, unit_mismatch,
)
from .pick_found import (
    ABSENT, FOUND, PICKED, SIMILAR, FoundLot, FoundPosition, _Budget, _found_lot, _Holders, _lot_order, _Matches,
    _project_positions, _qty,
)
from .pick_relation import REPLACED, other_colour, picked_article, relation, worst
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
    issued: Decimal = ZERO  # сколько из взятого уже ушло в цех
    closed: bool = False  # КБ больше не набирают: на полке выдачи или выдана (закрыта) — ждать ей нечего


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
    # «Набрано» (владелец 17.12.2026): артикулы партий, которые держат строки позиции, — из базы, без повторов, КБ по
    # порядку; `picked_relation` — худшее из сравнений с артикулом КД (`pick_relation`: same / refined / unsure /
    # replaced); `substitute` — «замена» (replaced). Ничего не взято — пусто.
    picked_articles: tuple[str, ...] = ()
    substitute: bool = False
    picked_relation: str = ""
    issued: Decimal = ZERO  # сколько из взятого уже ушло в цех, по всем КБ
    nothing_to_take: bool = False  # ждёт, партия на складе есть, но ни одной КБ из неё ничего не взять (`note` — почему)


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
    matches: _Matches, on_date: date, positions: Sequence[FoundPosition], closed: Sequence[FulfillmentRequest] = (),
) -> list[FoundItem]:
    """Позиции проекта одной строкой: строки всех КБ с тем же ключом, КБ по порядку (`requests` уже в нём). `take` —
    раскладка точных партий по ждущим строкам в этом порядке на общем бюджете (`own_first`). `closed` — КБ,
    которые уже не набирают (полка выдачи, выданные): они входят в «нужно» и «взято», но не ждут и ничего не берут."""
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
    gone_of: dict[str, list[tuple[FulfillmentRequest, FulfillmentLine]]] = {}
    for request in closed:
        for line in request.lines:
            gone_of.setdefault(_line_key(line), []).append((request, line))
    order += [key for key in gone_of if key not in lines_of]

    # Партии, которых на складе уже нет (остаток ноль), читаются одним запросом на весь заказ — для «Набрано».
    empty = {line.lot.lot_id for request in (*requests, *closed) for line in request.lines if line.lot is not None} - by_id.keys()
    known = {**by_id, **(uow.fulfillment.lots_by_ids(empty) if empty else {})}
    budget = _Budget(by_id, holders, project)
    result: list[FoundItem] = []
    for key in order:
        open_pairs, gone = lines_of.get(key, []), gone_of.get(key, [])
        pairs = open_pairs + gone
        first = pairs[0][1]
        waiting_pairs = [(request, line) for request, line in open_pairs if line.waiting]
        lots = _exact_lots(matches, waiting_pairs[0][1], issuable) if waiting_pairs else []
        takes: dict[UUID, Decimal] = {}  # партия → сколько возьмёт позиция
        free_first: dict[UUID, Decimal] = {}
        kb_take: dict[UUID, Decimal] = {}
        for request, line in waiting_pairs:
            kb = kb_of(request.purpose)
            kb_key = item_index_key(kb) if kb else ""
            for lot_id, give in budget.plan(lots, kb_key, line.requirement).items():
                lot = by_id[lot_id]
                free_first.setdefault(lot.id, budget.free(lot.id, kb_key))
                budget.take(lot.id, kb_key, give)
                takes[lot.id] = takes.get(lot.id, ZERO) + give
                kb_take[request.id] = kb_take.get(request.id, ZERO) + give
        kbs: dict[UUID, ItemKb] = {}
        for request, line in open_pairs:
            current = kbs.get(request.id) or ItemKb(request_id=request.id, kb=kb_of(request.purpose), need=ZERO,
                                                    taken=ZERO, waiting=ZERO, take=kb_take.get(request.id, ZERO))
            kbs[request.id] = replace(
                current, need=current.need + line.requirement,
                taken=current.taken + (ZERO if line.waiting else line.requirement),
                waiting=current.waiting + (line.requirement if line.waiting else ZERO),
                issued=current.issued + line.issued,
            )
        for request, line in gone:
            current = kbs.get(request.id) or ItemKb(request_id=request.id, kb=kb_of(request.purpose), need=ZERO,
                                                    taken=ZERO, waiting=ZERO, closed=True)
            kbs[request.id] = replace(
                current, need=current.need + line.requirement,
                taken=current.taken + (ZERO if line.waiting else line.requirement), issued=current.issued + line.issued,
            )
        place = {request.id: _kit_order(request) for request, _line in pairs}
        item_kbs = tuple(sorted(kbs.values(), key=lambda kb: place[kb.request_id]))
        waiting = sum((kb.waiting for kb in item_kbs), ZERO)
        take = sum(takes.values(), ZERO)
        found = [position_of[line.id] for _request, line in waiting_pairs if line.id in position_of]
        similar = next((position for position in found if position.group == SIMILAR), None)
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
            group, note, match, shown = ABSENT, next((position.note for position in found if position.note), ""), "", ()
        held = [position.nothing_to_take for position in found if position.group in (SIMILAR, ABSENT)]
        taken = sum((kb.taken for kb in item_kbs), ZERO)
        if group in (SIMILAR, ABSENT) and any(kb.taken > 0 for kb in item_kbs if not kb.closed):
            # Часть уже взята, точных партий больше нет: строка говорит, каким КБ и сколько не хватает (следующая партия
            # продолжит с них), а не «партия занята» — её держат КБ этого же заказа. Выданная КБ тут не в счёт: партию
            # ждущей ещё выбирать, и «проверьте» / «другая единица» важнее.
            note = short_note(item_kbs, first.unit)
        articles, relation_of = _picked(first, pairs, known)
        result.append(FoundItem(
            key=key, article=first.article, name=first.name, unit=first.unit, kbs=item_kbs,
            need=sum((kb.need for kb in item_kbs), ZERO), taken=taken,
            waiting=waiting, take=min(take, waiting), group=group, note=note, match=match, lots=tuple(shown),
            line_ids=tuple(line.id for _request, line in waiting_pairs),
            picked_ids=tuple(line.id for _request, line in pairs if not line.waiting),
            picked_articles=articles,
            substitute=relation_of == REPLACED,
            picked_relation=relation_of,
            issued=sum((kb.issued for kb in item_kbs), ZERO),
            nothing_to_take=group in (SIMILAR, ABSENT) and bool(held) and all(held),
        ))
    return result


def _picked(first: FulfillmentLine, pairs, known: Mapping[UUID, StockLot]) -> tuple[tuple[str, ...], str]:
    """Артикулы партий, взятых строками позиции, как их помнит склад (партия с нулевым остатком — тоже; у другого цвета —
    с цветом), и худшее из их сравнений с позицией."""
    seen: dict[str, str] = {}
    for _request, line in pairs:
        if line.lot is None:
            continue
        lot = known.get(line.lot.lot_id)
        article = picked_article(first.article, first.name, lot.article, lot.name) if lot is not None else ""
        if article:
            found = relation(first.article, lot.article, first.name, lot.name)
            seen[article] = worst((seen.get(article, ""), found))
    return tuple(seen), worst(seen.values())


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
    """Окно проекта: строки по КБ, которые ещё набирают (как `found_positions`), и позиции одной строкой по ВСЕМ КБ
    заказа — «нужно» и «взято» считают и те, что на полке выдачи или уже выданы (обход 26.12: их позиции пропадали).
    Только чтение."""
    requests = project_requests(list(uow.fulfillment.open_requests()), project)
    still_open = {request.id for request in requests}
    closed = [request for request in project_requests(uow.fulfillment.kits_of(project), project) if request.id not in still_open]
    if not requests and not closed:
        return [], []
    lots = list(uow.warehouse.filtered(include_zero=False))
    by_id = {lot.id: lot for lot in lots}
    holders = _Holders(uow, lots)
    matches = _Matches([lot for lot in lots if lot.balance > 0])
    positions = _project_positions(uow, project, requests, by_id, holders, matches, on_date)
    return positions, _items(uow, project, requests, by_id, holders, matches, on_date, positions, closed)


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
    # Ключ повтора одного нажатия (`Idempotency-Key`); None — без защиты от повтора (см. модуль).
    idempotency_key: str | None = None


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
    replayed: bool = False


# Запись нажатия «Взять» с ключом повтора: id и агрегат — из ключа (uuid5), первичный ключ журнала не даст записать
# нажатие дважды; в ней — отпечаток тела и что взято, повтор отдаёт это.
ITEMS_TAKEN = "fulfillment.items_taken"
_TAKE_NAMESPACE = uuid5(NAMESPACE_URL, "erp-next:fulfillment:take-items")


def take_record_id(idempotency_key: str) -> UUID:
    return uuid5(_TAKE_NAMESPACE, idempotency_key)


def _fingerprint(command: TakeItemsCommand, keys: Sequence[str]) -> str:
    """Отпечаток нажатия: тот же ключ с другим телом — отказ, а не чужой результат."""
    body = {
        "actor": str(command.actor.id), "project": str(command.project or "").strip().casefold(),
        "items": sorted([key, str(item.lot_id or ""), item.only_lot] for item, key in zip(command.items, keys)),
        "versions": sorted([str(request_id), version] for request_id, version in command.versions.items()),
    }
    return sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _kb_name(request: FulfillmentRequest) -> str:
    return kb_of(request.purpose) or request.number


def refuse_stale(involved: Sequence[FulfillmentRequest], versions: Mapping[UUID, int]) -> None:
    """Заявки, которые затрагивает действие, сверяются с версиями экрана; отказ называет КБ: «Изменилась заявка КБ3 —
    обновлено, проверьте и повторите», «Появилась заявка КБ5 — …» (её не было на экране)."""
    changed = [_kb_name(request) for request in involved
               if request.id in versions and versions[request.id] != request.version]
    unseen = [_kb_name(request) for request in involved if request.id not in versions]
    if not changed and not unseen:
        return
    parts = []
    if changed:
        parts.append(f"изменил{'ась заявка' if len(changed) == 1 else 'ись заявки'} {', '.join(changed)}")
    if unseen:
        parts.append(f"появил{'ась заявка' if len(unseen) == 1 else 'ись заявки'} {', '.join(unseen)}")
    text = "; ".join(parts)
    raise ConcurrentFulfillmentUpdate(f"{text[0].upper()}{text[1:]} — обновлено, проверьте и повторите")


def _replay(record: AuditEvent, fingerprint: str, uow: UnitOfWork) -> TakeItemsResult:
    """Повтор нажатия с тем же ключом: что взял первый вызов (из его записи) и заявки, какие они сейчас."""
    details = record.details
    if details.get("fingerprint") != fingerprint:
        raise ConcurrentFulfillmentUpdate("Ключ повтора уже использован другим действием — обновите экран")
    outcomes = tuple(
        ItemOutcome(
            name=item["name"], unit=item["unit"], bound=_scan_bindings(item),
            short=tuple((kb, Decimal(amount)) for kb, amount in item.get("short", ())),
        )
        for item in details.get("items", ())
    )
    requests = tuple(request for request_id in details.get("request_ids", ())
                     if (request := uow.fulfillment.get(UUID(request_id))) is not None)
    return TakeItemsResult(items=outcomes, requests=requests, replayed=True)


def _record_take(command: TakeItemsCommand, key: str, fingerprint: str, outcomes: Sequence[ItemOutcome],
                 saved: Sequence[FulfillmentRequest], uow: UnitOfWork) -> None:
    record_id = take_record_id(key)
    uow.audit.add(AuditEvent(
        id=record_id, aggregate_id=record_id, event_type=ITEMS_TAKEN, actor=command.actor, occurred_at=command.now,
        details={
            "project": command.project, "idempotency_key": key, "fingerprint": fingerprint,
            "request_ids": [str(request.id) for request in saved],
            "items": [{
                "name": outcome.name, "unit": outcome.unit,
                "short": [[kb, str(amount)] for kb, amount in outcome.short],
                "bindings": [{
                    "request_id": str(binding.request_id), "number": binding.number, "kb": binding.kb,
                    "line_id": str(binding.line_id), "lot_id": str(binding.lot_id), "grn": binding.grn,
                    "quantity": str(binding.quantity),
                    "taken": [{"source": taken.source, "reserve_id": str(taken.reserve_id),
                               "quantity": str(taken.quantity)} for taken in binding.taken],
                } for binding in outcome.bound],
            } for outcome in outcomes],
        },
    ))


def take_items(command: TakeItemsCommand, uow: UnitOfWork) -> TakeItemsResult:
    """«Взять» позиции на весь заказ: всё или ничего. Каждая позиция раскладывается по своим ждущим строкам, КБ по
    порядку, существующим `_fill_line_fifo`; ни одна позиция ничего не получила бы, заявка изменилась, появилась
    заявка, которой не было на экране, партия не выдаётся или в другой единице — отказ, не записано ничего.

    Порядок записи (= порядок блокировок строк партий в PostgreSQL): позиции по ключу `item_key` (артикул, наименование,
    единица), а не в порядке экрана; внутри позиции — КБ по номеру, строки КБ по порядку, партии: выбранная, затем по ГРН
    (`_lot_order`). Одного порядка партий на всю позицию нет: КБ1 берёт свой резерв на партии Б раньше, чем КБ2 — А. Два
    «Взять», которые идут по партиям навстречу (и встреча с `take_lines`, `bind_found`), — взаимная блокировка: PostgreSQL
    снимает одного (40P01), ответ — 409 «повторите», не записано ничего."""
    project = str(command.project or "").strip()
    if not project:
        raise FulfillmentValidationError("Не выбран проект")
    if not command.items:
        raise FulfillmentValidationError("Не отмечено ни одной позиции")
    keyed = sorted(((item_key(item.article, item.name, item.unit), item) for item in command.items),
                   key=lambda pair: pair[0])
    keys = [key for key, _item in keyed]
    if len(set(keys)) != len(keys):
        raise FulfillmentValidationError("Позиция отмечена дважды — обновите экран")
    replay_key = str(command.idempotency_key or "").strip()
    fingerprint = _fingerprint(command, [item_key(item.article, item.name, item.unit) for item in command.items])
    with uow:
        if replay_key:
            record_id = take_record_id(replay_key)
            record = next(iter(uow.audit.for_aggregate(record_id, (ITEMS_TAKEN,))), None)
            if record is not None:
                return _replay(record, fingerprint, uow)
        requests = project_requests(list(uow.fulfillment.open_requests()), project)
        refuse_duplicate_kits(requests)
        wanted = set(keys)
        involved = [request for request in requests
                    if any(line.waiting and _line_key(line) in wanted for line in request.lines)]
        refuse_stale(involved, command.versions)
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
        for key, item in keyed:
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
                colour = other_colour(first_line.article, first_line.name, chosen.article, chosen.name)
                if colour and not item.only_lot:  # скан коробки; выбранную человеком партию берём
                    raise FulfillmentValidationError(f"«{label}», {chosen.grn}: {colour} — возьмите через «Выбрать…»")
                current_lots.setdefault(chosen.id, chosen)
                order.append(chosen)
            if not item.only_lot:
                order += [lot for lot in exact if lot.id != item.lot_id]
            if not order:
                raise FulfillmentValidationError(f"«{label}»: на складе нет точной партии — выберите партию")
            stages = [[lot.id for lot in order if (lot.id == item.lot_id) is first] for first in (True, False)]
            bound: list[ProjectBinding] = []
            short: dict[str, Decimal] = {}
            for request_id, line_id in targets:
                request = saved.get(request_id) or next(row for row in requests if row.id == request_id)
                request, left, filled = _fill_line_fifo(
                    request, line_id, [current_lots[lot.id] for lot in order], current_lots, None,
                    command.actor, command.now, uow, {"project": project, "pick": "item"},
                    None if item.only_lot else stages,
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
        if replay_key:
            _record_take(command, replay_key, fingerprint, outcomes, results, uow)
        uow.commit()
        return TakeItemsResult(items=tuple(outcomes), requests=tuple(results))


@dataclass(frozen=True)
class AbsentItemsCommand:
    """«Нет на складе» (`absent=True`) или снять отметку для всех ждущих строк позиций проекта, всё или ничего."""

    project: str
    items: tuple[TakeItem, ...]
    absent: bool
    versions: Mapping[UUID, int]
    actor: Actor
    now: datetime


@dataclass(frozen=True)
class AbsentItemsResult:
    changed: int
    requests: tuple[FulfillmentRequest, ...]


def mark_items_absent(command: AbsentItemsCommand, uow: UnitOfWork) -> AbsentItemsResult:
    """«Нет на складе» из «⋯» строки «Весь заказ»: каждая ждущая строка позиции во всех КБ, ещё не в нужном состоянии,
    получает отметку (или теряет её) одной транзакцией — сверка версий её заявок, как у `take_items`; сбой на любой
    строке — не записано ничего. Те же правила, журнал и сообщение снабжению, что у отметки строки (`set_absent`).
    Отмечать нечего (уже так) — ничего не пишется, ответ говорит, что изменено 0 строк."""
    project = str(command.project or "").strip()
    if not project:
        raise FulfillmentValidationError("Не выбран проект")
    if not command.items:
        raise FulfillmentValidationError("Не отмечено ни одной позиции")
    wanted = {item_key(item.article, item.name, item.unit) for item in command.items}
    with uow:
        requests = project_requests(list(uow.fulfillment.open_requests()), project)
        targets = {
            request.id: [line for line in request.lines
                         if line.waiting and _line_key(line) in wanted and line.absent != command.absent]
            for request in requests
        }
        involved = [request for request in requests if targets[request.id]]
        refuse_stale(involved, command.versions)
        saved: list[FulfillmentRequest] = []
        changed = 0
        for original in involved:  # КБ по порядку
            request, done = original, []
            for line in targets[original.id]:
                # Отмеченная строка свободной не бывает, поэтому снятие отметки с одной строки (она сливается со
                # свободной строкой той же позиции) не убирает другую отмеченную; строка пропала — менять нечего.
                current = next((row for row in request.lines if row.id == line.id), None)
                if current is None or current.absent == command.absent:
                    continue
                request = apply_absent(request, current, command.absent, command.actor, command.now)
                done.append(current)
            # Каждая отметка двигала версию; заявка изменилась один раз — один шаг версии, как ждёт экран.
            request = replace(request, version=original.version + 1).stamped(command.now)
            uow.fulfillment.add(request)
            for line in done:
                record_absent(request, line, command.absent, command.actor, command.now, uow)
            changed += len(done)
            saved.append(request)
        uow.commit()
        return AbsentItemsResult(changed=changed, requests=tuple(saved))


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
