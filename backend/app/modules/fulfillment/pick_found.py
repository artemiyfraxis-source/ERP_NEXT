"""Доска набора комплектов: что из позиций проекта уже лежит на складе («найдено»), что похоже («похоже»), чего нет
(«нет») и что уже набрано («набрано») — и «набрать найденное» одной транзакцией.

Сопоставление партий — тот же `article_match`, что у «Возможно есть» и скана ГРН. «Найдено» — ровно то, что «набрать
найденное» действительно возьмёт: точное совпадение (тот же артикул или наименование = артикул партии), та же единица
(`same_unit`), партия выдаётся (`kit_lot_refusal`: не на удержании, не в карантине, срок годности не истёк, давальческое —
только своего проекта), и строке хватает того, что даст ей `_reserve_for_kit`: ДОСТУПНО плюс «Со склада» её проекта
плюс резерв техкарты ЕЁ КБ — резерв техкарты другой КБ этой строке не свободен. Строки идут КБ по порядку, партии —
сначала со своим резервом, потом свободные по ГРН (`own_first`), и найденная строка забирает свою часть у строк после
неё. Короткая партия, другая единица, другой цвет или нечёткое совпадение — «похоже»: такую позицию кладовщик подбирает сам. Партия есть, но
строке из неё не достанется ничего (вся уже взята, занята, не выдаётся) — `nothing_to_take`: выбирать нечего, а кто её держит, говорит
`note` («вся партия уже взята в этот заказ», обход 26.12).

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
from app.shared.colours import colour_text, text_colours
from app.shared.identity import Actor

from .application import (
    ConcurrentFulfillmentUpdate,
    ProjectBinding,
    UnitOfWork,
    _audit_auto_complete,
    _fill_line_fifo,
    _natural_key,
    kit_lot_refusal,
    own_first,
    refuse_duplicate_kits,
)
from .domain import (
    FulfillmentLine, FulfillmentRequest, FulfillmentValidationError, item_index_key, kb_of, project_of, shown_quantity,
)
from .pick_relation import other_colour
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
    warehouse: str = ""  # площадка (ЦАР / ЖУК): место «2B4» без неё неоднозначно
    take: Decimal = ZERO  # «найдено»: сколько строка возьмёт из этой партии — ровно это резервирует «Взять отмеченные»
    match: str = ""  # чем партия совпала (`article_match.Match.label`): «exact-name_article», «exact-name_kd», «exact», …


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
    # «Найдено»: точные выдаваемые партии позиции по ГРН — их отдаёт «набрать найденное» (не для ответа экрану).
    exact_ids: tuple[UUID, ...] = field(default=(), compare=False)
    # Все точные партии строки по ГРН и сколько свободно до неё — для листа набора: у «похоже» они есть, когда их не
    # хватает, и `lots` показывает не больше `LOTS_SHOWN` из них (не для ответа экрану).
    exact_lots: tuple[FoundLot, ...] = field(default=(), compare=False)
    # Почему «похоже» (окно набора пишет это в строке): «другая единица», «не хватает: есть 10 шт», «похожий артикул»;
    # кто держит партию, когда строке из неё ничего не взять (`nothing_to_take`).
    note: str = ""
    match: str = ""  # чем совпала первая партия строки (подпись «по наименованию» / «тот же артикул» на экране)
    # Партия позиции на складе есть, но взять из неё нечего — «Выбрать…» открыло бы пустой список. Группа при этом
    # прежняя («похоже» с партиями по нулю): экран, который признака не знает, показывает то же, что раньше.
    nothing_to_take: bool = False


def _item(line: FulfillmentLine) -> tuple[str, str]:
    return str(line.article or "").strip().casefold(), str(line.name or "").strip().casefold()


def _lot_order(lot: StockLot) -> tuple:
    return _natural_key(lot.grn), _natural_key(lot.package), str(lot.id)


def _found_lot(lot: StockLot, free: Decimal, take: Decimal = ZERO, match: article_match.Match | None = None) -> FoundLot:
    return FoundLot(lot_id=lot.id, grn=lot.grn, package=lot.package, free=free, place=lot.storage_location,
                    warehouse=lot.warehouse, take=take, match=match.label if match else "")


class _Holders:
    """Кто держит РЕЗЕРВ партий: «Со склада» по (партия, проект) и резервы техкарт по (партия, проект, КБ) — одно чтение
    на все партии (порциями), потом сколько угодно проектов."""

    def __init__(self, uow, lots: Sequence[StockLot]):
        self.covers: dict[tuple[UUID, str], Decimal] = {}
        self.kit: dict[tuple[UUID, str, str], Decimal] = {}
        self.uow = uow
        self.lines: dict[UUID, list[tuple[UUID, str, Decimal]]] | None = None
        self.ids = ids = [lot.id for lot in lots if lot.reserved > 0]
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

    def ours(self, lot_id: UUID, project: str, requests: Sequence[FulfillmentRequest]) -> Decimal:
        """Сколько резерва партии держит сам этот заказ: строки его заявок в любом состоянии (и на полке выдачи) и резервы
        техкарт его КБ. Заявка без проекта — только она сама. Строки читаются один раз и только когда спросили."""
        if self.lines is None:
            self.lines = {}
            for start in range(0, len(self.ids), _CHUNK):
                for request_id, _number, purpose, lot, _unit, reserved in self.uow.fulfillment.holders_on_lots(
                        self.ids[start:start + _CHUNK]):
                    self.lines.setdefault(lot, []).append((request_id, purpose, reserved))
        key, mine = project_key(project), {request.id for request in requests}
        lines = sum((reserved for request_id, purpose, reserved in self.lines.get(lot_id, ())
                     if request_id in mine or (key and project_key(project_of(purpose)) == key)), ZERO)
        kits = sum((amount for (lot, holder, _kb), amount in self.kit.items()
                    if key and lot == lot_id and holder == key), ZERO)
        return lines + kits

    def why(self, lot: StockLot, project: str, requests: Sequence[FulfillmentRequest]) -> tuple[bool, str]:
        """Кто держит партию, в которой свободного нет: вся в этом заказе, часть — или другие (тогда True). Одни слова у
        строки окна и у отказа скана (`pick_scan`)."""
        ours = self.ours(lot.id, project, requests)
        if ours >= lot.reserved:
            return False, f"вся партия уже взята в {'этот заказ' if project else 'эту заявку'}"
        if ours > 0:
            here = "этом заказе" if project else "этой заявке"
            return False, f"часть партии уже в {here}, остальное — в резерве у других заявок"
        return True, "в резерве у других заявок"


class _Budget:
    """Сколько каждая строка проекта ещё может взять из партий, так же как «Взять» (`own_first`): сначала своё на всех
    партиях — резерв техкарты своей КБ, «Со склада» проекта, — потом ДОСТУПНО по ГРН. `plan` — сколько из какой партии,
    `take` списывает взятое строкой."""

    def __init__(self, lots: Mapping[UUID, StockLot], holders: _Holders, project: str):
        self.key = project_key(project)
        self.available = {lot_id: max(lot.available, ZERO) for lot_id, lot in lots.items()}
        self.covers = {lot_id: amount for (lot_id, key), amount in holders.covers.items() if key == self.key}
        self.kit = {(lot_id, kb): amount for (lot_id, key, kb), amount in holders.kit.items() if key == self.key}

    def free(self, lot_id: UUID, kb: str) -> Decimal:
        return (self.available.get(lot_id, ZERO) + self.covers.get(lot_id, ZERO)
                + (self.kit.get((lot_id, kb), ZERO) if kb else ZERO))

    def plan(self, lots: Sequence[StockLot], kb: str, need: Decimal) -> dict[UUID, Decimal]:
        kit = {lot.id: self.kit.get((lot.id, kb), ZERO) for lot in lots} if kb else {}
        return own_first(need, [[lot.id for lot in lots]], (kit, self.covers, self.available))

    def take(self, lot_id: UUID, kb: str, amount: Decimal) -> None:
        for pool, key in ((self.kit, (lot_id, kb)), (self.covers, lot_id), (self.available, lot_id)):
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
    # Кандидаты, когда наименование что-то нашло (`article_match.narrow`): найденное по наименованию и, если оно только
    # похоже, партии того же артикула КД.
    named_pool: tuple[tuple[article_match.Match, StockLot], ...]
    # Точные по НАИМЕНОВАНИЮ (в т.ч. «name_kd»): только они дают «найдено», когда наименование что-то нашло — один артикул
    # КД без наименования никогда (владелец 13.10: «BL2018P-04 / Колодка SMP-04V-BC»).
    named_exact: tuple[StockLot, ...]
    by_article: tuple[tuple[article_match.Match, StockLot], ...]
    article_exact: tuple[StockLot, ...]
    match_of: Mapping[UUID, article_match.Match] = field(default_factory=dict, compare=False)


class _Matches:
    """Совпадения `article_match` позиции со всеми партиями с остатком — `LotIndex` (тот же `match_lot`, без перебора
    всех пар), один раз на позицию, общий для всех проектов."""

    def __init__(self, lots: Sequence[StockLot]):
        self.index = article_match.LotIndex(lots)
        self.cache: dict[tuple[str, str], _Item] = {}

    def item(self, line: FulfillmentLine) -> _Item:
        key = _item(line)
        if key not in self.cache:
            ranked = sorted(article_match.settle(line.name, self.index.matches(line.article, line.name)),
                            key=lambda pair: article_match.rank(pair[0]))
            named = tuple(pair for pair in ranked if pair[0].basis == "name")
            named_pool = tuple(article_match.narrow(ranked)) if named else ()
            by_article = tuple(pair for pair in ranked if pair[0].basis != "name")
            self.cache[key] = _Item(
                named=named, named_pool=named_pool,
                named_exact=tuple(lot for match, lot in named_pool
                                  if match.kind == article_match.EXACT and match.basis == "name"),
                by_article=by_article,
                article_exact=tuple(lot for match, lot in by_article if match.kind == article_match.EXACT),
                match_of={lot.id: match for match, lot in ranked},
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
    counted: dict[UUID, list[str]] = {}  # партия → КБ выше, которым её отдал этот расчёт (ещё не взято)

    def issuable(lot: StockLot) -> bool:
        if lot.id not in refused:
            refused[lot.id] = kit_lot_refusal(lot, project, uow, on_date) is not None
        return not refused[lot.id]

    def busy_why(lot: StockLot) -> tuple[bool, str]:
        """Почему из найденной партии строке ничего не взять: не выдаётся, отдана КБ выше, вся уже в этом заказе — или
        занята другими (True — держит её не этот заказ)."""
        refusal = kit_lot_refusal(lot, project, uow, on_date)
        if refusal:
            return True, refusal
        order = "этого заказа" if project else "этой заявки"
        if counted.get(lot.id):
            return False, f"свободный остаток партии посчитан для {', '.join(counted[lot.id])} {order}"
        return holders.why(lot, project, requests)

    def busy_note(lot: StockLot, by: str = "наименованию") -> str:
        elsewhere, why = busy_why(lot)
        return f"по {by} есть {lot.grn}, но занята: {why}" if elsewhere else f"{lot.grn}: {why}"

    def colour_note(line: FulfillmentLine, lot: StockLot, item: _Item, free_here) -> str:
        """Взять можно только другой цвет (`lot` — первая из таких): «другой цвет: партия синяя, в КБ красный»; своя партия
        на складе есть, но занята, — и это: «; красная FRX.26.0000002 — в резерве у других заявок»."""
        note = f"другой цвет: {other_colour(line.article, line.name, lot.article, lot.name)}"
        own = next((own for own in sorted(item.named_exact if item.named else item.article_exact, key=_lot_order)
                    if same_lot_unit(own, line) and not free_here(own)), None)
        if own is None:
            return note
        said = colour_text(text_colours(own.article, own.name), feminine=True) or "без цвета"
        return f"{note}; {said} {own.grn} — {busy_why(own)[1]}"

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
                    warehouse=bound.warehouse if bound else line.lot.warehouse,
                ),)
                result.append(FoundPosition(**base, group=PICKED, lots=lots_shown))
                continue
            initial: dict[UUID, Decimal] = {}

            def free_here(lot: StockLot) -> bool:
                if lot.id not in initial:
                    initial[lot.id] = budget.free(lot.id, kb_key)
                return initial[lot.id] > 0 and issuable(lot)

            item = matches.item(line)
            # Решение координатора RD3: запасной путь по артикулу КД — только когда наименование не нашло НИ ОДНОЙ партии
            # (ни свободной, ни занятой); нашло, но всё занято — «похоже» с причиной, не «найдено» по артикулу.
            by_name = bool(item.named)
            named_busy = by_name and not any(free_here(lot) for _match, lot in item.named)
            pool, pool_exact = (item.named_pool, item.named_exact) if by_name else (item.by_article, item.article_exact)
            exact = sorted(
                (lot for lot in pool_exact if same_lot_unit(lot, line) and free_here(lot)), key=_lot_order,
            )
            if exact and sum((budget.free(lot.id, kb_key) for lot in exact), ZERO) >= line.requirement:
                taken, plan = [], budget.plan(exact, kb_key, line.requirement)
                every = tuple(_found_lot(lot, budget.free(lot.id, kb_key), match=item.match_of.get(lot.id)) for lot in exact)
                for lot in exact:
                    give = plan.get(lot.id, ZERO)
                    if give <= 0:
                        continue
                    taken.append(_found_lot(lot, budget.free(lot.id, kb_key), give, item.match_of.get(lot.id)))
                    budget.take(lot.id, kb_key, give)
                    names = counted.setdefault(lot.id, [])
                    if (kb or request.number) not in names:
                        names.append(kb or request.number)
                result.append(FoundPosition(
                    **base, group=FOUND, lots=tuple(taken), exact_ids=tuple(lot.id for lot in exact), exact_lots=every,
                    match=taken[0].match if taken else "",
                ))
                continue
            shown: list[FoundLot] = []
            alike: StockLot | None = None  # первая из показанных
            colour = False  # …и она другого цвета (такие последние: других похожих нет)
            for match, lot in pool:
                if len(shown) >= LOTS_SHOWN:
                    break
                if free_here(lot):
                    if alike is None:
                        alike, colour = lot, match.rule == article_match.OTHER_COLOUR
                    shown.append(_found_lot(lot, initial[lot.id], match=match))
            other = colour_note(line, alike, item, free_here) if alike is not None and colour else ""
            if named_busy:
                nothing = not shown  # свободна партия того же артикула КД — выбрать есть из чего
                shown += [_found_lot(lot, ZERO, match=match)  # занята: строке не даёт ничего
                          for match, lot in item.named[:LOTS_SHOWN - len(shown)]]
                result.append(FoundPosition(
                    **base, group=SIMILAR, lots=tuple(shown), note=other or busy_note(item.named[0][1]),
                    match=shown[0].match if shown else "", nothing_to_take=nothing,
                ))
                continue
            article_only = [lot for match, lot in pool
                            if match.kind == article_match.EXACT and match.basis != "name" and free_here(lot)] if by_name else []
            result.append(FoundPosition(
                **base, group=SIMILAR if shown else ABSENT, lots=tuple(shown),
                note=_similar_note(line, exact, [lot for lot in pool_exact if free_here(lot)], article_only, shown,
                                   budget, kb_key, other) if shown
                else busy_note(pool_exact[0], "артикулу КД") if pool_exact else "",
                match=shown[0].match if shown else "",
                exact_lots=tuple(_found_lot(lot, initial[lot.id], match=item.match_of.get(lot.id)) for lot in exact),
                nothing_to_take=not shown and bool(pool_exact),
            ))
    return result


def _similar_note(
    line: FulfillmentLine, exact: Sequence[StockLot], exact_any_unit: Sequence[StockLot], article_only: Sequence[StockLot],
    shown: Sequence[FoundLot], budget: _Budget, kb_key: str, colour: str = "",
) -> str:
    """Почему позиция «похоже», а не «найдено»: точной партии не хватает, она в другой единице, совпал только артикул КД
    (наименование нашло другое — проверить глазами, владелец 13.10), партия другого цвета (`colour` — готовые слова) или совпадение
    нечёткое — по наименованию или по артикулу."""
    if exact:
        have = sum((budget.free(lot.id, kb_key) for lot in exact), ZERO)
        return f"не хватает: есть {_qty(have)} {line.unit}".strip()
    if exact_any_unit:
        return "другая единица"
    if article_only:
        return "тот же артикул КД, наименование другое — проверьте"
    if colour:
        return colour
    first = shown[0].match if shown else ""
    return "похоже по наименованию" if first.split("-", 1)[-1].startswith("name") and first.startswith("fuzzy") else "похожий артикул"


_qty = shown_quantity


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
        raise FulfillmentValidationError("Нет версий заявок с экрана — обновите экран")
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
                raise ConcurrentFulfillmentUpdate("Позиции на складе изменились после загрузки — обновите экран")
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
                        f"В проекте появилась заявка, которой нет на экране ({request.number}) — обновите экран"
                    )
                if command.versions[request.id] != request.version:
                    raise ConcurrentFulfillmentUpdate("Заявки проекта изменились после загрузки — обновите экран")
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
                # Сначала партии, которые «найдено» посчитало этой строке: набирают часть КБ — остальным остаётся их.
                request, short, filled = _fill_line_fifo(
                    request, position.line_id, lots_of_line, current_lots, dict(_take_order(position, ())), command.actor,
                    command.now, uow, {"project": project, "pick": "found"}, _take_stages(position),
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
            raise FulfillmentValidationError("У найденных партий нет доступного остатка — обновите экран")
        uow.commit()
        return BindFoundResult(positions=full, partial=partial, bound=tuple(bound), requests=tuple(saved))



def found_for_request(uow: UnitOfWork, request_id: UUID, on_date: date) -> list[FoundPosition]:
    """Строки одной заявки с группами (окно заявки: «есть на складе: место, ГРН» у ждущей строки). Заявка проекта
    считается вместе с остальными КБ проекта (как в окне проекта — те же партии, тот же порядок КБ), заявка без проекта —
    сама по себе. Только чтение; закрытая или чужая заявка — пусто."""
    open_requests = list(uow.fulfillment.open_requests())
    request = next((item for item in open_requests if item.id == request_id), None)
    if request is None:
        return []
    project = project_of(request.purpose)
    requests = project_requests(open_requests, project) if project else [request]
    lots = list(uow.warehouse.filtered(include_zero=False))
    by_id = {lot.id: lot for lot in lots}
    positions = _project_positions(
        uow, project, requests, by_id, _Holders(uow, lots), _Matches([lot for lot in lots if lot.balance > 0]), on_date,
    )
    return [position for position in positions if position.request_id == request_id]


@dataclass(frozen=True)
class TakeLinesCommand:
    """«Взять отмеченные»: строки (заявка, строка), отмеченные на экране, и версии их заявок, которые экран показывал."""

    lines: tuple[tuple[UUID, UUID], ...]
    versions: Mapping[UUID, int]
    actor: Actor
    now: datetime
    # Партии, которые экран закрепил за строкой (скан ГРН коробки): (заявка, строка) → ((партия, сколько | None — всё
    # нужное), …). Сервер берёт их первыми, если это точные выдаваемые партии строки в её единице, иначе — отказ строки.
    pins: Mapping[tuple[UUID, UUID], tuple[tuple[UUID, Decimal | None], ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class TakeLineOutcome:
    request_id: UUID
    line_id: UUID
    kb: str
    name: str
    unit: str
    taken: Decimal  # сколько зарезервировано строке (0 — отказ)
    grns: tuple[str, ...]
    refused: str  # почему не взято; "" — взято (целиком или частью — `short`)
    short: Decimal = ZERO  # сколько строке ещё не хватает после взятия


@dataclass(frozen=True)
class TakeLinesResult:
    outcomes: tuple[TakeLineOutcome, ...]
    requests: tuple[FulfillmentRequest, ...]

    @property
    def taken(self) -> int:
        """Строк, взятых целиком (взятая частью — «частично», не «взято»)."""
        return sum(1 for outcome in self.outcomes if not outcome.refused and outcome.short <= 0)


_STALE = "заявку изменили после загрузки — обновите экран"


def _take_order(
    position: FoundPosition, pins: Sequence[tuple[UUID, Decimal | None]],
    counted_for: Mapping[UUID, Sequence[str]] | None = None,
) -> list[tuple[UUID, Decimal]] | str:
    """Из каких партий и сколько берёт строка «найдено»: сначала закреплённые экраном (скан), потом ровно то, что экран
    показал строке (`position.lots[].take` — уже за вычетом КБ раньше неё), потом остальные точные партии по ГРН.
    Закреплённая партия не из точных выдаваемых партий строки (другой артикул, другая единица, удержание) или с
    количеством вне (0; потребность] — текст отказа."""
    need = position.need
    allowed = set(position.exact_ids)
    order: list[tuple[UUID, Decimal]] = []
    for lot_id, quantity in pins:
        if lot_id not in allowed:
            kbs = [kb for kb in (counted_for or {}).get(lot_id, ()) if kb and kb != position.kb]
            if kbs:
                return f"партия уже посчитана для {', '.join(kbs)} — снимите её там или возьмите другую"
            return "отсканированная партия не подходит строке (другой артикул, цвет, единица или не выдаётся) — выберите партию"
        if quantity is not None and not ZERO < quantity <= need:
            return "количество из партии — больше нуля и не больше нужного строке"
        order.append((lot_id, need if quantity is None else quantity))
    pinned = {lot_id for lot_id, _limit in order}
    order += [(lot.lot_id, lot.take) for lot in position.lots if lot.lot_id not in pinned and lot.take > 0]
    shown = {lot_id for lot_id, _limit in order}
    order += [(lot_id, need) for lot_id in position.exact_ids if lot_id not in shown]
    return order


def _take_stages(position: FoundPosition, pins: Sequence[tuple[UUID, Decimal | None]] = ()) -> list[list[UUID]]:
    """Порядок `_take_order` для `own_first`: каждая закреплённая партия, потом показанные вместе, потом остальные."""
    pinned = [lot_id for lot_id, _quantity in pins]
    shown = [lot.lot_id for lot in position.lots if lot.lot_id not in pinned]
    return [*([lot_id] for lot_id in pinned), shown, [lot_id for lot_id in position.exact_ids if lot_id not in (*pinned, *shown)]]


def _refusal(position: FoundPosition) -> str:
    if position.group == PICKED:
        return "уже набрана"
    if position.group == SIMILAR and not position.nothing_to_take:
        return f"{position.note or 'похожий артикул'} — выберите партию"
    return position.note or "на складе нет — ждёт поставки"


def take_lines(command: TakeLinesCommand, uow: UnitOfWork) -> TakeLinesResult:
    """«Взять отмеченные» — всё или с отчётом: группы пересчитываются в этой транзакции (как «Набрать найденное»), каждая
    отмеченная строка группы «найдено» получает свои точные партии существующим `_fill_line_fifo` (те же правила
    резерва, тот же журнал привязок). Строка, которую взять нельзя (уже набрана, «похоже», нет на складе, заявку
    изменили после загрузки, заявка закрыта), не валит остальные: ответ называет её и причину. Ничего не взято — ничего
    не записано."""
    wanted = list(dict.fromkeys(command.lines))
    if not wanted:
        raise FulfillmentValidationError("Не отмечено ни одной строки")
    with uow:
        open_requests = list(uow.fulfillment.open_requests())
        by_request = {request.id: request for request in open_requests}
        lots = list(uow.warehouse.filtered(include_zero=False))
        current_lots = {lot.id: lot for lot in lots}
        holders = _Holders(uow, lots)
        matches = _Matches([lot for lot in lots if lot.balance > 0])
        outcomes: dict[tuple[UUID, UUID], TakeLineOutcome] = {}

        def refuse(request_id: UUID, line_id: UUID, reason: str, position: FoundPosition | None = None) -> None:
            request = by_request.get(request_id)
            line = next((row for row in request.lines if row.id == line_id), None) if request else None
            outcomes[(request_id, line_id)] = TakeLineOutcome(
                request_id=request_id, line_id=line_id, kb=kb_of(request.purpose) if request else "",
                name=(position.name if position else line.name if line else ""),
                unit=(position.unit if position else line.unit if line else ""), taken=ZERO, grns=(), refused=reason,
            )

        groups: dict[str, list[tuple[UUID, UUID]]] = {}
        for request_id, line_id in wanted:
            request = by_request.get(request_id)
            if request is None:
                refuse(request_id, line_id, "заявка закрыта или отменена — обновите экран")
            elif command.versions.get(request_id) != request.version:
                refuse(request_id, line_id, _STALE)
            else:
                groups.setdefault(project_of(request.purpose), []).append((request_id, line_id))

        saved: dict[UUID, FulfillmentRequest] = {}
        bound_any = False
        for project, chosen in groups.items():
            requests = project_requests(open_requests, project) if project else sorted(
                {request_id: by_request[request_id] for request_id, _line in chosen}.values(),
                key=lambda request: request.number,
            )
            if project:
                refuse_duplicate_kits(requests)
            positions = {
                position.line_id: position
                for position in _project_positions(
                    uow, project, requests, current_lots, holders, matches, command.now.date(),
                )
            }
            picked_here = {line_id for _request, line_id in chosen}
            # Партия, которую расчёт «найдено» отдал строкам КБ выше (её у этой строки нет): скан такой партии называет
            # все эти КБ по порядку («для КБ1, КБ2»).
            counted_for: dict[UUID, list[str]] = {}
            for item in positions.values():
                if item.group == FOUND:
                    for lot in item.lots:
                        if lot.take > 0 and item.kb not in counted_for.setdefault(lot.lot_id, []):
                            counted_for[lot.lot_id].append(item.kb)
            # Порядок записи (= блокировок строк партий в PostgreSQL): КБ по номеру → строки КБ по порядку → партии
            # строки (закреплённая, показанные, остальные по ГРН). «Взять» на весь заказ (`pick_items.take_items`) идёт
            # позиция (по ключу) → КБ по номеру → партии КБ по ГРН; встречная блокировка двух путей — 40P01, ответ 409
            # «повторите», не записано ничего (`api._guarded`).
            for position in positions.values():  # КБ по порядку, как их считал «найдено»
                if position.line_id not in picked_here:
                    continue
                key = (position.request_id, position.line_id)
                if position.group != FOUND:
                    refuse(*key, _refusal(position), position)
                    continue
                order = _take_order(position, command.pins.get(key, ()), counted_for)
                if isinstance(order, str):
                    refuse(*key, order, position)
                    continue
                request = saved.get(position.request_id, by_request[position.request_id])
                request, short, filled = _fill_line_fifo(
                    request, position.line_id, [current_lots[lot_id] for lot_id, _limit in order], current_lots,
                    {lot_id: limit for lot_id, limit in order}, command.actor, command.now, uow,
                    {"project": project, "pick": "take"}, _take_stages(position, command.pins.get(key, ())),
                )
                if not filled:
                    refuse(*key, "у партии нет доступного остатка — обновите экран", position)
                    continue
                saved[position.request_id] = request
                bound_any = True
                outcomes[key] = TakeLineOutcome(
                    request_id=position.request_id, line_id=position.line_id, kb=position.kb, name=position.name,
                    unit=position.unit, taken=sum((item.quantity for item in filled), ZERO),
                    grns=tuple(dict.fromkeys(item.grn for item in filled)), refused="", short=short,
                )
            for key in chosen:
                if key not in outcomes:
                    refuse(*key, "строки нет в заявке — обновите экран")

        results: list[FulfillmentRequest] = []
        for request_id, request in saved.items():
            original = by_request[request_id]
            request = replace(request, version=original.version + 1).stamped(command.now)
            _audit_auto_complete(original, request, command.actor, command.now, uow)
            uow.fulfillment.add(request)
            results.append(request)
        if bound_any:
            uow.commit()
        return TakeLinesResult(
            outcomes=tuple(outcomes[key] for key in wanted),
            requests=tuple(results) if bound_any else (),
        )
