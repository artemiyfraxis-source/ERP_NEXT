"""Скан этикетки ГРН на доске набора комплектов: разбор кода — правилами склада (`warehouse.scan`: латиница и кириллица,
русская раскладка сканера, поиск по хвосту «.26.0000001» с любым написанием префикса), набор — `fulfillment.pick_scan`.
Комплектация модуль склада напрямую не импортирует (test_architecture_imports), поэтому склейка здесь."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime
from uuid import UUID

from app.modules.fulfillment.pick_scan import PickLotCommand, PickScanRefused, PickScanResult, pick_lot
from app.modules.warehouse.domain import StockLot
from app.modules.warehouse.scan import lot_matches, parse_scan
from app.shared.identity import Actor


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
        lots = scanned_lots(uow, code)
    if len(lots) > 1:
        packages = ", ".join(lot.package or "—" for lot in lots)
        raise PickScanRefused(
            f"У ГРН {lots[0].grn} несколько пакетов ({packages}) — отсканируй этикетку пакета или подбери вручную"
        )
    return pick_lot(PickLotCommand(project=project, lot_id=lots[0].id, actor=actor, now=now, versions=versions),
                    uow_factory)
