"""Доска набора комплектов: что из позиций проекта уже лежит на складе («найдено»), что похоже («похоже»), чего нет
(«нет») и что уже набрано («набрано») — и «набрать найденное» одной транзакцией.

Сопоставление партий — тот же `article_match`, что у «Возможно есть» и скана ГРН: «найдено» — точное совпадение (тот же
артикул или наименование = артикул партии, та же единица), и свободного остатка таких партий хватает на всю строку с
учётом строк КБ раньше неё (КБ по порядку, партии по ГРН — как резервирует `bind_project_lots`). Короткая партия, другая
единица или нечёткое совпадение — «похоже»: такую позицию кладовщик подбирает сам. Свободное — ДОСТУПНО плюс резервы
самого проекта («Со склада» и техкарты любой его КБ), как у «Возможно есть».

«Набрать найденное» резервирует строки группы «найдено» (все или выбранные) существующим `_fill_line_fifo` — те же
правила резерва и журнал привязок, что у «Привязать партии проекта»; версии заявок сверяются, любая изменилась —
`ConcurrentFulfillmentUpdate`, не записано ничего."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import Decimal
from uuid import UUID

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
    free_for_project,
    project_reserve_by_lot,
    refuse_duplicate_kits,
)
from .domain import FulfillmentLine, FulfillmentRequest, FulfillmentValidationError, kb_of
from .pick_scan import project_requests

ZERO = Decimal("0")
FOUND, SIMILAR, ABSENT, PICKED = "found", "similar", "absent", "picked"
GROUPS = (FOUND, SIMILAR, ABSENT, PICKED)
LOTS_SHOWN = 10


@dataclass(frozen=True)
class FoundLot:
    lot_id: UUID
    grn: str
    package: str
    free: Decimal  # сколько проект может взять из партии (для «найдено» — до этой строки, после КБ раньше неё)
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
    # «найдено»: все точные партии позиции по ГРН — их отдаёт «набрать найденное» (не для ответа экрану).
    exact_ids: tuple[UUID, ...] = field(default=(), compare=False)


def _item(line: FulfillmentLine) -> tuple[str, str]:
    return str(line.article or "").strip().casefold(), str(line.name or "").strip().casefold()


def _same_unit(lot: StockLot, line: FulfillmentLine) -> bool:
    return str(lot.unit or "").strip().casefold() == str(line.unit or "").strip().casefold()


def _lot_order(lot: StockLot) -> tuple:
    return _natural_key(lot.grn), _natural_key(lot.package), str(lot.id)


def _found_lot(lot: StockLot, free: Decimal) -> FoundLot:
    return FoundLot(lot_id=lot.id, grn=lot.grn, package=lot.package, free=free, place=lot.storage_location)


def found_positions(uow: UnitOfWork, project: str) -> list[FoundPosition]:
    """Каждая строка открытых заявок проекта (КБ по порядку) с группой и партиями. Только чтение в переданном UoW."""
    requests = project_requests(uow.fulfillment.open_requests(), project)
    if not requests:
        return []
    lots = uow.warehouse.filtered(include_zero=False)
    held = project_reserve_by_lot(uow, lots, project)
    by_id = {lot.id: lot for lot in lots}
    free_of = {lot.id: free_for_project(lot, held) for lot in lots}
    free_lots = [lot for lot in lots if free_of[lot.id] > 0]
    budget = dict(free_of)  # что осталось в партии после строк КБ раньше
    matches: dict[tuple[str, str], list] = {}
    result: list[FoundPosition] = []
    for request in requests:
        kb = kb_of(request.purpose)
        for line in request.lines:
            base = dict(line_id=line.id, request_id=request.id, kb=kb, article=line.article, name=line.name,
                        unit=line.unit, need=line.requirement)
            if not line.waiting:
                bound = by_id.get(line.lot.lot_id) if line.lot else None
                lots_shown = () if line.lot is None else (FoundLot(
                    lot_id=line.lot.lot_id, grn=line.lot.grn, package=line.lot.package,
                    free=free_of.get(line.lot.lot_id, ZERO),
                    place=bound.storage_location if bound else line.lot.storage_location,
                ),)
                result.append(FoundPosition(**base, group=PICKED, lots=lots_shown))
                continue
            key = _item(line)
            if key not in matches:
                matches[key] = article_match.candidates(line.article, line.name, free_lots)
            found = matches[key]
            exact = sorted(
                (lot for match, lot in found if match.kind == article_match.EXACT and _same_unit(lot, line)),
                key=_lot_order,
            )
            if exact and sum((budget[lot.id] for lot in exact), ZERO) >= line.requirement:
                need, taken = line.requirement, []
                for lot in exact:
                    if need <= 0:
                        break
                    give = min(need, budget[lot.id])
                    if give <= 0:
                        continue
                    taken.append(_found_lot(lot, budget[lot.id]))
                    budget[lot.id] -= give
                    need -= give
                result.append(FoundPosition(
                    **base, group=FOUND, lots=tuple(taken), exact_ids=tuple(lot.id for lot in exact),
                ))
            elif found:
                result.append(FoundPosition(**base, group=SIMILAR, lots=tuple(
                    _found_lot(lot, free_of[lot.id]) for _match, lot in found[:LOTS_SHOWN]
                )))
            else:
                result.append(FoundPosition(**base, group=ABSENT, lots=()))
    return result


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
    versions: Mapping[UUID, int] | None = None  # версии заявок, которые показывала доска; None — текущие


@dataclass(frozen=True)
class BindFoundResult:
    positions: int  # сколько строк «найдено» зарезервировано
    bound: tuple[ProjectBinding, ...]
    requests: tuple[FulfillmentRequest, ...]


def bind_found(command: BindFoundCommand, uow: UnitOfWork) -> BindFoundResult:
    """«Набрать найденное»: строки группы «найдено» (все или `line_ids`) получают свои точные партии в одной
    транзакции. Заявка изменилась после загрузки доски или выбранная строка уже не «найдено» — 409, ничего не записано."""
    project = str(command.project or "").strip()
    if not project:
        raise FulfillmentValidationError("Не выбран проект")
    with uow:
        positions = found_positions(uow, project)
        found = [position for position in positions if position.group == FOUND]
        if command.line_ids is not None:
            gone = command.line_ids - {position.line_id for position in found}
            if gone:
                raise ConcurrentFulfillmentUpdate("Позиции на складе изменились после загрузки — обнови экран")
            found = [position for position in found if position.line_id in command.line_ids]
        if not found:
            raise FulfillmentValidationError("Найденных на складе позиций нет — набирать нечего")
        versions = dict(command.versions or {})
        for request_id, version in versions.items():
            current = uow.fulfillment.get(request_id)
            if current is None or current.version != version:
                raise ConcurrentFulfillmentUpdate("Заявки проекта изменились после загрузки — обнови экран")
        requests = project_requests(uow.fulfillment.open_requests(), project)
        refuse_duplicate_kits(requests)
        involved_ids = {position.request_id for position in found}
        if command.versions is not None:
            unseen = [request.number for request in requests if request.id in involved_ids and request.id not in versions]
            if unseen:
                raise ConcurrentFulfillmentUpdate(
                    f"В проекте появились заявки, которых нет на экране ({', '.join(unseen)}) — обнови экран"
                )
        lines_of: dict[UUID, list[FoundPosition]] = {}
        for position in found:
            lines_of.setdefault(position.request_id, []).append(position)
        current_lots: dict[UUID, StockLot] = {}
        for position in found:
            for lot_id in position.exact_ids:
                if lot_id not in current_lots:
                    lot = uow.warehouse.get(lot_id)
                    if lot is None:
                        raise ConcurrentFulfillmentUpdate("Партия пропала со склада — обнови экран")
                    current_lots[lot_id] = lot
        bound: list[ProjectBinding] = []
        saved: list[FulfillmentRequest] = []
        reserved_positions = 0
        for request in requests:
            if request.id not in lines_of:
                continue
            original = request
            for position in lines_of[request.id]:
                lots = [current_lots[lot_id] for lot_id in position.exact_ids]
                request, _short, filled = _fill_line_fifo(
                    request, position.line_id, lots, current_lots, None, command.actor, command.now, uow,
                    {"project": project, "pick": "found"},
                )
                bound.extend(filled)
                reserved_positions += 1 if filled else 0
            if request is not original:
                request = replace(request, version=original.version + 1).stamped(command.now)
                _audit_auto_complete(original, request, command.actor, command.now, uow)
                uow.fulfillment.add(request)
                saved.append(request)
        if not bound:
            raise FulfillmentValidationError("У найденных партий нет доступного остатка — обнови экран")
        uow.commit()
        return BindFoundResult(positions=reserved_positions, bound=tuple(bound), requests=tuple(saved))
