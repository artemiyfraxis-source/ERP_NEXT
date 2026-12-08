"""Скан этикетки ГРН на доске набора комплектов: разбор кода — правилами склада (`warehouse.scan`: латиница и кириллица,
русская раскладка сканера, поиск по хвосту «.26.0000001» с любым написанием префикса), набор — `fulfillment.pick_scan`.
Комплектация модуль склада напрямую не импортирует (test_architecture_imports), поэтому склейка здесь."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from datetime import date, datetime
from uuid import UUID

from app.modules.fulfillment.application import kit_key, kit_lot_refusal
from app.modules.fulfillment.domain import project_of
from app.modules.fulfillment.pick_scan import (
    PickLotCommand,
    PickScanRefused,
    PickScanResult,
    _item,
    choose_position,
    lot_for_waiting,
    other_kb_refusal,
    pick_lot,
    project_requests,
    same_lot_unit,
    unit_mismatch,
)
from app.modules.procurement.domain import project_key
from app.modules.production.plan import kit_stage_key
from app.modules.warehouse.domain import StockLot, WarehouseValidationError
from app.modules.warehouse.scan import lot_matches, parse_scan
from app.shared.identity import Actor

from .kit_start import kit_starts_many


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


def _single_lot(lots: list[StockLot], refusal: Callable[[StockLot], str | None]) -> StockLot:
    """Выдаваемая партия скана: не выдаваемые пакеты (удержание, карантин, срок, чужое давальческое) пропускаются;
    не осталось ни одного — отказ с причиной первого, несколько выдаваемых пакетов — нужен скан этикетки пакета."""
    reasons = [(lot, refusal(lot)) for lot in lots]
    usable = [lot for lot, reason in reasons if reason is None]
    if not usable:
        lot, reason = reasons[0]
        code = f"{lot.grn} {lot.package}".strip()
        raise PickScanRefused(f"{code}: {reason} — подберите вручную")
    if len(usable) > 1:
        packages = ", ".join(lot.package or "—" for lot in usable)
        raise PickScanRefused(
            f"У ГРН {usable[0].grn} несколько пакетов ({packages}) — отсканируй этикетку пакета или подбери вручную"
        )
    return usable[0]


def _issuable(on_date: date) -> Callable[[StockLot], str | None]:
    """Партия выдаётся хоть какому-то проекту (без проверки владельца давальческого — её делает выбор проекта)."""
    def refusal(lot: StockLot) -> str | None:
        try:
            lot.assert_issuable(on_date=on_date)
        except WarehouseValidationError as error:
            return str(error)
        return None
    return refusal


def pick_scan(
    project: str, code: str, actor: Actor, now: datetime, uow_factory: Callable[[], object],
    versions: Mapping[UUID, int] | None = None,
) -> PickScanResult:
    """Скан в окне проекта → партия → резерв под ждущую позицию проекта (`pick_lot`). `versions` — заявки этого проекта,
    которые показывало окно (чужие не сверяются)."""
    with uow_factory() as uow:
        lot = _single_lot(scanned_lots(uow, code), lambda lot: kit_lot_refusal(lot, project, uow, now.date()))
    return pick_lot(PickLotCommand(project=project, lot_id=lot.id, actor=actor, now=now, versions=versions),
                    uow_factory)


def _project_order(project: str) -> tuple:
    """«180К.11» после «180К.2»: номер проекта по числам."""
    return tuple(
        (0, int(part), "") if part.isdigit() else (1, 0, part.casefold())
        for part in re.split(r"(\d+)", project_key(project)) if part
    )


def scan_project(uow, lot: StockLot, requests, production_factory: Callable[[], object] | None, on_date: date) -> str:
    """Проект для скана без выбранного проекта, среди проектов, где партию точно ждёт открытая позиция в той же единице
    и которым партия выдаётся и хоть что-то из неё свободно:
    1) проект, который держит или владеет партией («Со склада» проекта или резерв техкарты ждущей КБ — не чужой КБ
       того же проекта; давальческое — его);
    2) чья ждущая КБ раньше всех уходит в цех (самое раннее `planned_start` живого задания; без плана — в конце);
    3) номер проекта.
    Нигде не ждут — отказ «подберите вручную» (ждут только в другой единице — отказ про единицу; партию целиком
    держит резерв техкарты другой КБ ждущего проекта — отказ, какой КБ)."""
    by_project: dict[str, list] = {}
    for request in requests:
        project = project_of(request.purpose).strip()
        if project:
            by_project.setdefault(project_key(project), []).append(request)
    candidates: list[tuple[str, list, tuple[str, str], bool]] = []
    mismatch: str | None = None
    held_by_kb: str | None = None
    for group in by_project.values():
        project = project_of(group[0].purpose).strip()
        ordered = project_requests(group, project)
        item = choose_position(lot, ordered)
        if item is None:
            mismatch = mismatch or unit_mismatch(lot, ordered)
            continue
        if kit_lot_refusal(lot, project, uow, on_date) is not None:
            continue
        wanted = (item[0].strip().casefold(), item[1].strip().casefold())
        found = lot_for_waiting(uow, lot, project, ordered, wanted)
        if not found.takes:
            if found.other_kbs:
                held_by_kb = held_by_kb or other_kb_refusal(lot, project, found.other_kbs)
            continue
        owns = lot.grn_category == "CSM" and lot.grn_contract_version is not None  # прошёл проверку владельца
        candidates.append((project, ordered, wanted, owns or found.holds))
    if not candidates:
        raise PickScanRefused(
            held_by_kb or mismatch or "Нет позиции под эту партию ни в одном наборе — подберите вручную"
        )
    starts = kit_starts_many(production_factory, [project for project, *_rest in candidates])
    ranked: list[tuple] = []
    for project, ordered, wanted, holds in candidates:
        planned = [
            start.planned_start for request in ordered
            if any(line.waiting and _item(line) == wanted and same_lot_unit(lot, line) for line in request.lines)
            and (found := kit_key(request.purpose)) is not None
            and (start := starts.get(kit_stage_key(*found))) is not None and start.planned_start is not None
        ]
        earliest = min(planned) if planned else None
        ranked.append(((not holds, earliest is None, earliest or datetime.min, _project_order(project)), project))
    return min(ranked, key=lambda pair: pair[0])[1]


def pick_scan_any(
    code: str, actor: Actor, now: datetime, uow_factory: Callable[[], object],
    production_factory: Callable[[], object] | None,
) -> tuple[str, PickScanResult]:
    """Скан ГРН с доски без выбранного проекта: партия → проект (`scan_project`) → резерв по текущим версиям заявок —
    скан действует на физическую партию, а не на прежний вид доски."""
    with uow_factory() as uow:
        lot = _single_lot(scanned_lots(uow, code), _issuable(now.date()))
        project = scan_project(uow, lot, list(uow.fulfillment.open_requests()), production_factory, now.date())
    return project, pick_lot(PickLotCommand(project=project, lot_id=lot.id, actor=actor, now=now), uow_factory)
