"""Скан этикетки ГРН на доске набора комплектов: разбор кода — правилами склада (`warehouse.scan`: латиница и кириллица,
русская раскладка сканера, поиск по хвосту «.26.0000001» с любым написанием префикса), набор — `fulfillment.pick_scan`.
Комплектация модуль склада напрямую не импортирует (test_architecture_imports), поэтому склейка здесь."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from datetime import datetime
from uuid import UUID

from app.modules.fulfillment.application import kit_key
from app.modules.fulfillment.domain import project_of
from app.modules.fulfillment.pick_scan import (
    PickLotCommand,
    PickScanRefused,
    PickScanResult,
    choose_position,
    pick_lot,
    project_requests,
)
from app.modules.procurement.domain import project_key
from app.modules.production.plan import kit_stage_key
from app.modules.warehouse.domain import StockLot
from app.modules.warehouse.scan import lot_matches, parse_scan
from app.shared.identity import Actor

from .kit_start import kit_starts


def scanned_lots(uow, code: str) -> list[StockLot]:
    """Партии отсканированного ГРН (с пакетом — одна, без пакета — все пакеты) с остатком. Не ГРН — отказ."""
    scanned = parse_scan(code)
    if scanned.grn is None:
        raise PickScanRefused(
            f"«{scanned.text or '—'}» — не этикетка ГРН: отсканируй ГРН партии или подбери позицию вручную"
        )
    lots = [
        lot for lot in uow.warehouse.with_grn_ending(scanned.grn.tail)
        if lot_matches(scanned.grn, lot.grn, lot.package)
    ]
    if not lots:
        raise PickScanRefused(f"ГРН {scanned.text} не найден на складе — подбери позицию вручную")
    with_stock = [lot for lot in lots if lot.balance > 0]
    if not with_stock:
        raise PickScanRefused(f"ГРН {scanned.text}: партия пуста — на складе ничего не осталось")
    return with_stock


def pick_scan(
    project: str, code: str, actor: Actor, now: datetime, uow_factory: Callable[[], object],
    versions: Mapping[UUID, int] | None = None,
) -> PickScanResult:
    """Скан → партия → резерв под ждущую позицию проекта (`pick_lot`). ГРН без пакета, у которого несколько пакетов
    с остатком, — отказ: нужен скан этикетки пакета."""
    with uow_factory() as uow:
        lot = _single_lot(scanned_lots(uow, code))
    return pick_lot(PickLotCommand(project=project, lot_id=lot.id, actor=actor, now=now, versions=versions),
                    uow_factory)


def _single_lot(lots: list[StockLot]) -> StockLot:
    if len(lots) > 1:
        packages = ", ".join(lot.package or "—" for lot in lots)
        raise PickScanRefused(
            f"У ГРН {lots[0].grn} несколько пакетов ({packages}) — отсканируй этикетку пакета или подбери вручную"
        )
    return lots[0]


def _project_order(project: str) -> tuple:
    """«180К.11» после «180К.2»: номер проекта по числам."""
    return tuple(
        (0, int(part), "") if part.isdigit() else (1, 0, part.casefold())
        for part in re.split(r"(\d+)", project_key(project)) if part
    )


def scan_project(lot: StockLot, requests, production_factory: Callable[[], object] | None) -> str:
    """Проект для скана без выбранного проекта: среди проектов, где партию точно ждёт открытая позиция, — тот, чья
    ждущая КБ раньше всех уходит в цех (самое раннее `planned_start` живого задания); КБ без плана — в конце, при
    равенстве — по номеру проекта. Нигде не ждут — отказ «подберите вручную»."""
    by_project: dict[str, list] = {}
    for request in requests:
        project = project_of(request.purpose).strip()
        if project:
            by_project.setdefault(project_key(project), []).append(request)
    ranked: list[tuple] = []
    for key, group in by_project.items():
        project = project_of(group[0].purpose).strip()
        ordered = project_requests(group, project)
        item = choose_position(lot, ordered)
        if item is None:
            continue
        wanted = (item[0].strip().casefold(), item[1].strip().casefold())
        starts = kit_starts(production_factory, project)
        planned = [
            start.planned_start for request in ordered
            if any(line.waiting and (str(line.article or "").strip().casefold(), str(line.name or "").strip().casefold())
                   == wanted for line in request.lines)
            and (found := kit_key(request.purpose)) is not None
            and (start := starts.get(kit_stage_key(*found))) is not None and start.planned_start is not None
        ]
        earliest = min(planned) if planned else None
        ranked.append(((earliest is None, earliest or datetime.min, _project_order(project)), project))
    if not ranked:
        raise PickScanRefused("Нет позиции под эту партию ни в одном наборе — подберите вручную")
    return min(ranked, key=lambda pair: pair[0])[1]


def pick_scan_any(
    code: str, actor: Actor, now: datetime, uow_factory: Callable[[], object],
    production_factory: Callable[[], object] | None, versions: Mapping[UUID, int] | None = None,
) -> tuple[str, PickScanResult]:
    """Скан ГРН с доски без выбранного проекта: партия → проект (`scan_project`) → резерв, как в проектном скане."""
    with uow_factory() as uow:
        lot = _single_lot(scanned_lots(uow, code))
        requests = list(uow.fulfillment.open_requests())
    project = scan_project(lot, requests, production_factory)
    return project, pick_lot(
        PickLotCommand(project=project, lot_id=lot.id, actor=actor, now=now, versions=versions), uow_factory,
    )
