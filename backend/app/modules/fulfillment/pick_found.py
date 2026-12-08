"""Доска набора комплектов: что из позиций проекта уже лежит на складе («найдено»), что похоже («похоже»), чего нет
(«нет») и что уже набрано («набрано») — и «набрать найденное» одной транзакцией.

Сопоставление партий — тот же `article_match`, что у «Возможно есть» и скана ГРН. «Найдено» — ровно то, что «набрать
найденное» действительно возьмёт: точное совпадение (тот же артикул или наименование = артикул партии), та же единица
(`same_unit`), партия выдаётся (`kit_lot_refusal`: не на удержании, не в карантине, срок годности не истёк, давальческое —
только своего проекта), и строке хватает того, что даст ей `_reserve_for_kit`: ДОСТУПНО плюс «Со склада» её проекта
плюс резерв техкарты ЕЁ КБ — резерв техкарты другой КБ этой строке не свободен. Строки идут КБ по порядку, партии по
ГРН — как резервирует `_fill_line_fifo`, и найденная строка забирает свою часть у строк после неё. Короткая партия,
другая единица или нечёткое совпадение — «похоже»: такую позицию кладовщик подбирает сам.

«Набрать найденное» пересчитывает группы в своей транзакции и резервирует только строки, которые там «найдено» (все
или выбранные), существующим `_fill_line_fifo` — те же правила резерва и журнал привязок, что у «Привязать партии
проекта»; версии затронутых заявок сверяются, любая изменилась — `ConcurrentFulfillmentUpdate`, не записано ничего."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from app.modules.procurement.domain import project_key
from app.modules.warehouse.domain import StockLot
from app.shared import article_match
from app.shared.identity import Actor

from .application import (
    ConcurrentFulfillmentUpdate,
    ProjectBinding,
    UnitOfWork,
    _audit_auto_complete,
    _fill_line_fifo,
    _natural_key,
    kit_lot_refusal,
    refuse_duplicate_kits,
)
from .domain import FulfillmentLine, FulfillmentRequest, FulfillmentValidationError, item_index_key, kb_of
from .pick_scan import project_requests, same_lot_unit

ZERO = Decimal("0")
FOUND, SIMILAR, ABSENT, PICKED = "found", "similar", "absent", "picked"
GROUPS = (FOUND, SIMILAR, ABSENT, PICKED)
LOTS_SHOWN = 10
_CHUNK = 500


@dataclass(frozen=True)
class FoundLot:
    lot_id: UUID
    grn: str
    package: str
    free: Decimal  # сколько строка может взять из партии (для «найдено» — после строк КБ раньше неё)
    place: str


@dataclass(frozen=True)
class FoundPosition:
    line_id: UUID
    request_id: UUID
    kb: str
    article: str
    name: str
    unit: str
    need: Decimal
    group: str
    lots: tuple[FoundLot, ...]
    # «найдено»: точные выдаваемые партии позиции по ГРН — их отдаёт «набрать найденное» (не для ответа экрану).
    exact_ids: tuple[UUID, ...] = field(default=(), compare=False)


def _item(line: FulfillmentLine) -> tuple[str, str]:
    return str(line.article or "").strip().casefold(), str(line.name or "").strip().casefold()


def _lot_order(lot: StockLot) -> tuple:
    return _natural_key(lot.grn), _natural_key(lot.package), str(lot.id)


def _found_lot(lot: StockLot, free: Decimal) -> FoundLot:
    return FoundLot(lot_id=lot.id, grn=lot.grn, package=lot.package, free=free, place=lot.storage_location)


class _Holders:
    """Кто держит РЕЗЕРВ партий: «Со склада» по (партия, проект) и резервы техкарт по (партия, проект, КБ) — одно чтение
    на все партии (порциями), потом сколько угодно проектов."""

    def __init__(self, uow, lots: Sequence[StockLot]):
        self.covers: dict[tuple[UUID, str], Decimal] = {}
        self.kit: dict[tuple[UUID, str, str], Decimal] = {}
        ids = [lot.id for lot in lots if lot.reserved > 0]
        covers = getattr(uow, "stock_covers", None)
        reserves = getattr(uow, "kit_reserves", None)
        for start in range(0, len(ids), _CHUNK):
            chunk = ids[start:start + _CHUNK]
            for cover in covers.active_on_lots(chunk) if covers is not None else ():
                key = (cover.lot_id, project_key(cover.project_reference))
                if key[1]:
                    self.covers[key] = self.covers.get(key, ZERO) + cover.quantity
            for reserve in reserves.active_on_lots(chunk) if reserves is not None else ():
                kb = item_index_key(reserve.item_index)
                key = (reserve.lot_id, project_key(reserve.project), kb)
                if key[1] and kb:
                    self.kit[key] = self.kit.get(key, ZERO) + reserve.quantity


class _Budget:
    """Сколько каждая строка проекта ещё может взять из партии, так же как `_reserve_for_kit`: сначала «Со склада»
    проекта, потом резерв техкарты своей КБ, потом ДОСТУПНО (общее для всех КБ). `take` списывает взятое строкой."""

    def __init__(self, lots: Mapping[UUID, StockLot], holders: _Holders, project: str):
        self.key = project_key(project)
        self.available = {lot_id: max(lot.available, ZERO) for lot_id, lot in lots.items()}
        self.covers = {lot_id: amount for (lot_id, key), amount in holders.covers.items() if key == self.key}
        self.kit = {(lot_id, kb): amount for (lot_id, key, kb), amount in holders.kit.items() if key == self.key}

    def free(self, lot_id: UUID, kb: str) -> Decimal:
        return (self.available.get(lot_id, ZERO) + self.covers.get(lot_id, ZERO)
                + (self.kit.get((lot_id, kb), ZERO) if kb else ZERO))

    def take(self, lot_id: UUID, kb: str, amount: Decimal) -> None:
        for pool, key in ((self.covers, lot_id), (self.kit, (lot_id, kb)), (self.available, lot_id)):
            if amount <= 0:
                return
            if pool is self.kit and not kb:
                continue
            part = min(amount, pool.get(key, ZERO))
            if part > 0:
                pool[key] = pool[key] - part
                amount -= part


@dataclass(frozen=True)
class _Item:
    """Совпадения одной позиции со всеми партиями с остатком, по основанию («по наименованию» / «по артикулу») и уже
    по порядку `article_match.rank` (внутри — порядок партий), отдельно точные."""

    named: tuple[tuple[article_match.Match, StockLot], ...]
    named_exact: tuple[StockLot, ...]
    by_article: tuple[tuple[article_match.Match, StockLot], ...]
    article_exact: tuple[StockLot, ...]


class _Matches:
    """Совпадения `article_match` позиции со всеми партиями с остатком — `LotIndex` (тот же `match_lot`, без перебора
    всех пар), один раз на позицию, общий для всех проектов."""

    def __init__(self, lots: Sequence[StockLot]):
        self.index = article_match.LotIndex(lots)
        self.cache: dict[tuple[str, str], _Item] = {}

    def item(self, line: FulfillmentLine) -> _Item:
        key = _item(line)
        if key not in self.cache:
            ranked = sorted(self.index.matches(line.article, line.name), key=lambda pair: article_match.rank(pair[0]))
            named = tuple(pair for pair in ranked if pair[0].basis == "name")
            by_article = tuple(pair for pair in ranked if pair[0].basis != "name")
            self.cache[key] = _Item(
                named=named, named_exact=tuple(lot for match, lot in named if match.kind == article_match.EXACT),
                by_article=by_article,
                article_exact=tuple(lot for match, lot in by_article if match.kind == article_match.EXACT),
            )
        return self.cache[key]


def _project_positions(
    uow, project: str, requests: Sequence[FulfillmentRequest], by_id: Mapping[UUID, StockLot], holders: _Holders,
    matches: _Matches, on_date: date,
) -> list[FoundPosition]:
    """Группы строк проекта. Кандидаты строки — как `article_match.candidates` по партиям, из которых ЭТА строка может
    взять (свободно ей и выдаётся): нашлись такие по наименованию — только они, иначе по артикулу; точные из них в той
    же единице — для «найдено», первые `LOTS_SHOWN` по рангу — для «похоже»."""
    budget = _Budget(by_id, holders, project)
    refused: dict[UUID, bool] = {}

    def issuable(lot: StockLot) -> bool:
        if lot.id not in refused:
            refused[lot.id] = kit_lot_refusal(lot, project, uow, on_date) is not None
        return not refused[lot.id]

    result: list[FoundPosition] = []
    for request in requests:
        kb = kb_of(request.purpose)
        kb_key = item_index_key(kb) if kb else ""
        for line in request.lines:
            base = dict(line_id=line.id, request_id=request.id, kb=kb, article=line.article, name=line.name,
                        unit=line.unit, need=line.requirement)
            if not line.waiting:
                bound = by_id.get(line.lot.lot_id) if line.lot else None
                lots_shown = () if line.lot is None else (FoundLot(
                    lot_id=line.lot.lot_id, grn=line.lot.grn, package=line.lot.package,
                    free=budget.free(line.lot.lot_id, kb_key),
                    place=bound.storage_location if bound else line.lot.storage_location,
                ),)
                result.append(FoundPosition(**base, group=PICKED, lots=lots_shown))
                continue
            initial: dict[UUID, Decimal] = {}

            def free_here(lot: StockLot) -> bool:
                if lot.id not in initial:
                    initial[lot.id] = budget.free(lot.id, kb_key)
                return initial[lot.id] > 0 and issuable(lot)

            item = matches.item(line)
            by_name = any(free_here(lot) for _match, lot in item.named)
            pool, pool_exact = (item.named, item.named_exact) if by_name else (item.by_article, item.article_exact)
            exact = sorted(
                (lot for lot in pool_exact if same_lot_unit(lot, line) and free_here(lot)), key=_lot_order,
            )
            if exact and sum((budget.free(lot.id, kb_key) for lot in exact), ZERO) >= line.requirement:
                need, taken = line.requirement, []
                for lot in exact:
                    if need <= 0:
                        break
                    free = budget.free(lot.id, kb_key)
                    give = min(need, free)
                    if give <= 0:
                        continue
                    taken.append(_found_lot(lot, free))
                    budget.take(lot.id, kb_key, give)
                    need -= give
                result.append(FoundPosition(
                    **base, group=FOUND, lots=tuple(taken), exact_ids=tuple(lot.id for lot in exact),
                ))
                continue
            shown: list[FoundLot] = []
            for _match, lot in pool:
                if len(shown) >= LOTS_SHOWN:
                    break
                if free_here(lot):
                    shown.append(_found_lot(lot, initial[lot.id]))
            result.append(FoundPosition(**base, group=SIMILAR if shown else ABSENT, lots=tuple(shown)))
    return result


def found_by_project(uow: UnitOfWork, projects: Sequence[str], on_date: date) -> dict[str, list[FoundPosition]]:
    """Каждая строка открытых заявок каждого проекта (КБ по порядку) с группой и партиями — склад, резервы и заявки
    читаются ОДИН раз на все проекты; каждый проект считается сам по себе (как если бы на экране был только он). Только
    чтение в переданном UoW."""
    open_requests = list(uow.fulfillment.open_requests())
    wanted = {project: project_requests(open_requests, project) for project in dict.fromkeys(projects)}
    if not any(wanted.values()):
        return {project: [] for project in wanted}
    lots = list(uow.warehouse.filtered(include_zero=False))
    by_id = {lot.id: lot for lot in lots}
    holders = _Holders(uow, lots)
    matches = _Matches([lot for lot in lots if lot.balance > 0])
    return {
        project: _project_positions(uow, project, requests, by_id, holders, matches, on_date) if requests else []
        for project, requests in wanted.items()
    }


def found_positions(uow: UnitOfWork, project: str, on_date: date) -> list[FoundPosition]:
    """Позиции одного проекта (окно проекта)."""
    return found_by_project(uow, [project], on_date)[project]


def group_counts(positions: Sequence[FoundPosition]) -> dict[str, int]:
    counts = {group: 0 for group in GROUPS}
    for position in positions:
        counts[position.group] += 1
    return {**counts, "total": len(positions)}


@dataclass(frozen=True)
class BindFoundCommand:
    project: str
    actor: Actor
    now: datetime
    line_ids: frozenset[UUID] | None = None  # None — все строки группы «найдено»
    # Версии заявок, которые показывал экран. С `line_ids` сверяются только заявки этих строк (если даны); без
    # `line_ids` обязательны для каждой заявки, которую затронет набор.
    versions: Mapping[UUID, int] | None = None


@dataclass(frozen=True)
class BindFoundResult:
    positions: int  # сколько строк «найдено» зарезервировано целиком
    partial: int  # сколько получили только часть (остаток строки ждёт партию)
    bound: tuple[ProjectBinding, ...]
    requests: tuple[FulfillmentRequest, ...]


def bind_found(command: BindFoundCommand, uow: UnitOfWork) -> BindFoundResult:
    """«Набрать найденное»: группы пересчитываются в этой же транзакции (только строки проекта), строки «найдено» (все
    или `line_ids`) получают свои точные партии. Выбранная строка уже не «найдено» или версия затронутой заявки не та —
    409, ничего не записано."""
    project = str(command.project or "").strip()
    if not project:
        raise FulfillmentValidationError("Не выбран проект")
    if command.line_ids is None and command.versions is None:
        raise FulfillmentValidationError("Нет версий заявок с экрана — обнови экран")
    with uow:
        requests = project_requests(uow.fulfillment.open_requests(), project)
        refuse_duplicate_kits(requests)
        if not requests:
            raise FulfillmentValidationError("Найденных на складе позиций нет — набирать нечего")
        lots = list(uow.warehouse.filtered(include_zero=False))
        by_id = {lot.id: lot for lot in lots}
        positions = _project_positions(
            uow, project, requests, by_id, _Holders(uow, lots), _Matches([lot for lot in lots if lot.balance > 0]),
            command.now.date(),
        )
        found = [position for position in positions if position.group == FOUND]
        if command.line_ids is not None:
            gone = command.line_ids - {position.line_id for position in found}
            if gone:
                raise ConcurrentFulfillmentUpdate("Позиции на складе изменились после загрузки — обнови экран")
            found = [position for position in found if position.line_id in command.line_ids]
        if not found:
            raise FulfillmentValidationError("Найденных на складе позиций нет — набирать нечего")
        involved = {position.request_id for position in found}
        if command.versions is not None:
            for request in requests:
                if request.id not in involved:
                    continue
                if request.id not in command.versions:
                    raise ConcurrentFulfillmentUpdate(
                        f"В проекте появилась заявка, которой нет на экране ({request.number}) — обнови экран"
                    )
                if command.versions[request.id] != request.version:
                    raise ConcurrentFulfillmentUpdate("Заявки проекта изменились после загрузки — обнови экран")
        lines_of: dict[UUID, list[FoundPosition]] = {}
        for position in found:
            lines_of.setdefault(position.request_id, []).append(position)
        current_lots = dict(by_id)
        bound: list[ProjectBinding] = []
        saved: list[FulfillmentRequest] = []
        full = partial = 0
        for request in requests:
            if request.id not in lines_of:
                continue
            original = request
            for position in lines_of[request.id]:
                lots_of_line = [current_lots[lot_id] for lot_id in position.exact_ids]
                request, short, filled = _fill_line_fifo(
                    request, position.line_id, lots_of_line, current_lots, None, command.actor, command.now, uow,
                    {"project": project, "pick": "found"},
                )
                bound.extend(filled)
                if filled and short > 0:
                    partial += 1
                elif filled:
                    full += 1
            if request is not original:
                request = replace(request, version=original.version + 1).stamped(command.now)
                _audit_auto_complete(original, request, command.actor, command.now, uow)
                uow.fulfillment.add(request)
                saved.append(request)
        if not bound:
            raise FulfillmentValidationError("У найденных партий нет доступного остатка — обнови экран")
        uow.commit()
        return BindFoundResult(positions=full, partial=partial, bound=tuple(bound), requests=tuple(saved))

