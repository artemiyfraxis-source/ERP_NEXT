"""Скан этикетки ГРН на доске набора комплектов: разбор кода — правилами склада (`warehouse.scan`: латиница и кириллица,
русская раскладка сканера, поиск по хвосту «.26.0000001» с любым написанием префикса), набор — `fulfillment.pick_scan`.
Комплектация модуль склада напрямую не импортирует (test_architecture_imports), поэтому склейка здесь."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from datetime import date, datetime
from uuid import UUID

from app.modules.fulfillment.application import kit_key, kit_lot_refusal
from app.modules.fulfillment.domain import kb_number, kit_title, plural, project_of
from app.modules.fulfillment.pick_scan import (
    PickLotCommand,
    PickScanRefused,
    PickScanResult,
    ScanReason,
    _item,
    _label,
    choose_position,
    lot_for_waiting,
    other_colour_refused,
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
from app.shared import article_match
from app.shared.identity import Actor

from .kit_start import kit_starts_many


def scanned_lots(uow, code: str) -> list[StockLot]:
    """Партии отсканированного ГРН (с пакетом — одна, без пакета — все пакеты) с остатком. Не ГРН — отказ."""
    scanned = parse_scan(code)
    if scanned.grn is None:
        raise PickScanRefused(
            f"«{scanned.text or '—'}» — не этикетка ГРН: отсканируйте ГРН партии или подберите позицию вручную",
            ScanReason.NOT_A_GRN,
        )
    lots = [
        lot for lot in uow.warehouse.with_grn_ending(scanned.grn.tail)
        if lot_matches(scanned.grn, lot.grn, lot.package)
    ]
    if not lots:
        raise PickScanRefused(f"ГРН {scanned.text} не найден на складе — подберите позицию вручную", ScanReason.LOT_NOT_FOUND)
    with_stock = [lot for lot in lots if lot.balance > 0]
    if not with_stock:
        raise PickScanRefused(f"ГРН {scanned.text}: партия пуста — на складе ничего не осталось", ScanReason.LOT_EMPTY)
    return with_stock


def _single_lot(lots: list[StockLot], refusal: Callable[[StockLot], str | None]) -> StockLot:
    """Выдаваемая партия скана: не выдаваемые пакеты (удержание, карантин, срок, чужое давальческое) пропускаются;
    не осталось ни одного — отказ с причиной первого, несколько выдаваемых пакетов — нужен скан этикетки пакета."""
    reasons = [(lot, refusal(lot)) for lot in lots]
    usable = [lot for lot, reason in reasons if reason is None]
    if not usable:
        lot, reason = reasons[0]
        code = f"{lot.grn} {lot.package}".strip()
        raise PickScanRefused(f"{code}: {reason} — подберите вручную", ScanReason.NOT_ISSUABLE)
    if len(usable) > 1:
        packages = ", ".join(lot.package or "—" for lot in usable)
        raise PickScanRefused(
            f"У ГРН {usable[0].grn} несколько пакетов ({packages}) — отсканируйте этикетку пакета или подберите вручную",
            ScanReason.SEVERAL_PACKAGES,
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


def _manual_order(request) -> tuple:
    """Заявки без проекта — после проектов, по номеру заявки."""
    return (1, 0, request.number)


def _waiting_where(lot: StockLot, ordered, wanted: tuple[str, str]) -> str:
    """«728К.2 · КБ1» — the first kit (in order) whose waiting line is this position in the lot's unit."""
    request = next((
        request for request in ordered
        if any(line.waiting and _item(line) == wanted and same_lot_unit(lot, line) for line in request.lines)
    ), ordered[0])
    return kit_title(request.purpose, request.number)


def lookalike_refusal(lot: StockLot, requests) -> PickScanRefused | None:
    """Партия только похожа на ждущую позицию (нечёткое совпадение `article_match`, как «на складе похожее» в окне):
    скан её сам не берёт (похожее проверяет человек), но отказ называет проект и КБ, где её ждут, и кнопку окна — «Выбрать…» (окно проекта) или «Выбрать ГРН» (окно заявки).
    Та же деталь другого цвета — отказ называет оба цвета (`other_colour_refused`), а не «похожа»: по-настоящему похожая
    позиция идёт первой. Не похожа ни на одну — None."""
    found = []
    for request in requests:
        for line in request.lines:
            if not line.waiting:
                continue
            match = article_match.match_lot(line.article, line.name, lot.article, lot.name)
            if match is not None and match.kind != article_match.EXACT:
                project = project_of(request.purpose)
                order = (0, _project_order(project)) if project else _manual_order(request)
                colour = match.rule == article_match.OTHER_COLOUR
                found.append(((colour, order, kb_number(request.purpose) or 0, request.number), request, line))
    if not found:
        return None
    (colour, *_order), request, line = min(found, key=lambda item: item[0])
    where = kit_title(request.purpose, request.number)
    if colour:
        return other_colour_refused(lot, request, line, where)
    others = len({item[1].id for item in found}) - 1
    more = f" и ещё {plural(others, 'заявка', 'заявки', 'заявок')}" if others else ""
    # The kit window of a project names the button «Выбрать…», the window of a request without one — «Выбрать ГРН».
    button = "«Выбрать…»" if project_of(request.purpose) else "«Выбрать ГРН»"
    return PickScanRefused(
        f"{_label(lot)} только похожа на «{line.name or line.article}» ({where}{more}) — проверьте партию и возьмите "
        f"через {button}", ScanReason.LOOKALIKE,
    )


def scan_project(
    uow, lot: StockLot, requests, production_factory: Callable[[], object] | None, on_date: date,
) -> tuple[str, UUID | None]:
    """Куда идёт скан без выбранного проекта — (проект, None) или ("", заявка без проекта), среди тех, где партию точно
    ждёт открытая позиция в той же единице и которым партия выдаётся и хоть что-то из неё свободно:
    1) проект, который держит или владеет партией («Со склада» проекта или резерв техкарты ждущей КБ — не чужой КБ
       того же проекта; давальческое — его);
    2) чья ждущая КБ раньше всех уходит в цех (самое раннее `planned_start` живого задания; без плана — в конце);
    3) номер проекта; заявки без проекта («708К.2 / КБ1», заведены вручную) — каждая сама по себе, после проектов.
    Нигде не ждут — отказ «подберите вручную» (ждут только в другой единице — отказ про единицу; партию целиком
    держит резерв техкарты другой КБ ждущего проекта — отказ, какой КБ; партия только похожа — отказ с проектом и КБ,
    где её ждут)."""
    requests = list(requests)
    by_project: dict[str, list] = {}
    manual: list = []
    for request in requests:
        project = project_of(request.purpose).strip()
        if project:
            by_project.setdefault(project_key(project), []).append(request)
        else:
            manual.append(request)
    candidates: list[tuple[str, list, tuple[str, str], bool, object]] = []
    mismatch: str | None = None
    held_by_kb: str | None = None
    # The lot IS the awaited position but may not go there (customer material of another project, nothing free): that
    # reason beats «только похожа» about a neighbour position (coordinator review of #1444).
    exact_refusal: tuple[str, ScanReason] | None = None
    groups = [(project_of(group[0].purpose).strip(), None, group) for group in by_project.values()]
    groups += [("", request, [request]) for request in sorted(manual, key=lambda request: request.number)]
    for project, single, group in groups:
        ordered = project_requests(group, project) if single is None else group
        item = choose_position(lot, ordered)
        if item is None:
            mismatch = mismatch or unit_mismatch(lot, ordered)
            continue
        wanted = (item[0].strip().casefold(), item[1].strip().casefold())
        refusal = kit_lot_refusal(lot, project, uow, on_date)
        if refusal is not None:
            exact_refusal = exact_refusal or (
                f"{_label(lot)}: {refusal} ({_waiting_where(lot, ordered, wanted)}) — подберите вручную",
                ScanReason.NOT_ISSUABLE,
            )
            continue
        found = lot_for_waiting(uow, lot, project, ordered, wanted)
        if not found.takes:
            if found.other_kbs:
                held_by_kb = held_by_kb or other_kb_refusal(lot, project, found.other_kbs)
            else:
                exact_refusal = exact_refusal or (
                    f"{_label(lot)}: свободного нет — вся партия в резерве ({_waiting_where(lot, ordered, wanted)} её "
                    "ждёт) — подберите другую партию вручную",
                    ScanReason.NO_FREE_STOCK,
                )
            continue
        owns = lot.grn_category == "CSM" and lot.grn_contract_version is not None  # прошёл проверку владельца
        candidates.append((project, ordered, wanted, owns or found.holds, single))
    if not candidates:
        if held_by_kb:
            raise PickScanRefused(held_by_kb, ScanReason.HELD_BY_OTHER_KB)
        if mismatch:
            raise PickScanRefused(mismatch, ScanReason.UNIT_MISMATCH)
        if exact_refusal:
            raise PickScanRefused(*exact_refusal)
        lookalike = lookalike_refusal(lot, requests)
        if lookalike:
            raise lookalike
        raise PickScanRefused(
            "Нет позиции под эту партию ни в одном наборе — подберите вручную", ScanReason.NO_WAITING_POSITION)
    starts = kit_starts_many(production_factory, [project for project, *_rest in candidates if project])
    ranked: list[tuple] = []
    for project, ordered, wanted, holds, single in candidates:
        planned = [
            start.planned_start for request in ordered
            if any(line.waiting and _item(line) == wanted and same_lot_unit(lot, line) for line in request.lines)
            and (found := kit_key(request.purpose)) is not None
            and (start := starts.get(kit_stage_key(*found))) is not None and start.planned_start is not None
        ]
        earliest = min(planned) if planned else None
        order = _manual_order(single) if single is not None else (0, _project_order(project))
        ranked.append((
            (not holds, earliest is None, earliest or datetime.min, order),
            (project, single.id if single is not None else None),
        ))
    return min(ranked, key=lambda pair: pair[0])[1]


def pick_scan_any(
    code: str, actor: Actor, now: datetime, uow_factory: Callable[[], object],
    production_factory: Callable[[], object] | None,
) -> tuple[str, PickScanResult]:
    """Скан ГРН с доски без выбранного проекта: партия → проект или заявка без проекта (`scan_project`) → резерв по
    текущим версиям заявок — скан действует на физическую партию, а не на прежний вид доски."""
    with uow_factory() as uow:
        lot = _single_lot(scanned_lots(uow, code), _issuable(now.date()))
        project, request_id = scan_project(
            uow, lot, list(uow.fulfillment.open_requests()), production_factory, now.date(),
        )
    return project, pick_lot(
        PickLotCommand(project=project, lot_id=lot.id, actor=actor, now=now, request_id=request_id), uow_factory,
    )
