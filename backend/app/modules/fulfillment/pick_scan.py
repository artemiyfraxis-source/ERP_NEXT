"""Набор по скану ГРН на доске комплектов: отсканированная партия идёт к позиции проекта с тем же артикулом и в той же
единице, КБ по порядку (КБ1, КБ2 … КБ10), через существующую `bind_project_lots` — те же правила резерва, тот же журнал
привязок.

Заявка без проекта («708К.2 / КБ1», заведена вручную) набирается сама по себе — `PickLotCommand.request_id`; такой скан
отменяют снятием партии в окне заявки (записи скана для «отменить» нет: отмена идёт по проекту).

Партия другого цвета, чем названо в позиции, — не та же деталь, хотя артикул один (28.12.2026): скан её не берёт и
называет оба цвета, человек может взять её через «Выбрать…» (тогда она помечена «замена»).

Партии, которой не хватает, резервируется сколько есть; ответ говорит, сколько ещё ждёт («КБ5 ждёт ещё 12»). Партия,
которой нет ни в одной ждущей позиции проекта, в другой единице или не выдаваемая (удержание, карантин, срок, чужое
давальческое), отклоняется — тогда позицию подбирают вручную. Отмена (`undo_pick`) — одна транзакция
`undo_project_bindings` по `scan_id`: привязки и взятое из «Со склада» и резерва техкарты читаются только из записи скана
в журнале (пишется в той же транзакции, что и скан), не с экрана; взятое возвращается туда, откуда взято, если держатель
ещё может его держать, иначе — в свободный остаток партии.

Разбор этикетки и поиск партии по ГРН — в `app/workflows/kit_pick_scan.py`: модуль склада (`warehouse.scan`) отсюда
напрямую не импортируется (test_architecture_imports)."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import Enum
from uuid import UUID, uuid4

from app.modules.procurement.domain import project_key
from app.modules.warehouse.domain import StockLot, WarehouseValidationError
from app.shared import article_match
from app.shared.identity import Actor

from .application import (
    BindProjectLotsCommand,
    NoFreeStock,
    ProjectBinding,
    UndoBindingsCommand,
    UnitOfWork,
    bind_project_lots,
    kit_held_on_lot,
    kit_lot_refusal,
    same_unit,
    undo_project_bindings,
)
from .domain import (
    DuplicateKitRequest, FulfillmentLine, FulfillmentRequest, FulfillmentValidationError, KitReserve, item_index_key,
    kb_number, kb_of, kit_title, project_of, shown_quantity,
)

from .pick_relation import other_colour

ZERO = Decimal("0")


class ScanReason(str, Enum):
    """Почему скан не набран — код для экрана (`reason` в ответе 422 рядом с `detail`). По нему экран решает, предложить
    ли партию другому заказу; текст отказа можно переписать, код — нет."""

    NOT_A_GRN = "not_a_grn"  # отсканировано не ГРН
    LOT_NOT_FOUND = "lot_not_found"
    LOT_EMPTY = "lot_empty"  # партия на складе кончилась
    NOT_ISSUABLE = "not_issuable"  # удержание, карантин, срок, чужое давальческое
    SEVERAL_PACKAGES = "several_packages"  # нужен скан этикетки пакета
    NO_PROJECT = "no_project"
    REQUEST_GONE = "request_gone"  # заявки без проекта уже нет среди открытых
    NO_WAITING_POSITION = "no_waiting_position"  # в открытых заявках такой позиции нет
    ALREADY_PICKED = "already_picked"  # позиция здесь есть, но ни одна КБ её больше не ждёт
    LOOKALIKE = "lookalike"  # партия только похожа на ждущую позицию (в том числе другого цвета)
    UNIT_MISMATCH = "unit_mismatch"  # ждут, но в другой единице
    NO_FREE_STOCK = "no_free_stock"  # ждут, но партия вся в резерве
    HELD_BY_OTHER_KB = "held_by_other_kb"  # ждут, но партию держит резерв техкарты другой КБ этого проекта
    CHANGED = "changed"  # заявку или партию изменили, пока шёл скан


class PickScanRefused(FulfillmentValidationError):
    """Скан не набран: текст для кладовщика («подберите вручную») и код причины, HTTP 422 как любая ошибка проверки
    комплектации. Без кода отказ не создать. `rule` — правило сопоставления, когда отказ в нём (`other_colour`): текст
    тогда сам говорит, что делать, и экран свою подсказку не добавляет."""

    def __init__(self, text: str, reason: ScanReason, rule: str = ""):
        super().__init__(text)
        self.reason = ScanReason(reason)
        self.rule = rule


@dataclass(frozen=True)
class PickLotCommand:
    project: str
    lot_id: UUID
    actor: Actor
    now: datetime
    # Окно проекта: версии заявок ЭТОГО проекта, которые оно показывало (чужие не сверяются); None — текущие (скан с
    # доски действует на физическую партию, а не на прежний вид экрана).
    versions: Mapping[UUID, int] | None = None
    # Заявка без проекта (`project` пуст): набирается только она.
    request_id: UUID | None = None


@dataclass(frozen=True)
class PickScanResult:
    project: str
    lot_id: UUID
    grn: str
    package: str
    article: str  # позиция заявки, к которой пошла партия
    name: str
    request_id: UUID  # первая привязка скана: заявка, строка и КБ
    line_id: UUID
    kb: str
    reserved: Decimal  # сколько партия зарезервировала по всем КБ
    remaining: Decimal  # сколько этой позиции в проекте ещё ждёт партию после скана
    waiting_kb: str  # первая по порядку КБ, которая ещё ждёт ("" — ничего не ждёт)
    waiting_kb_need: Decimal  # сколько ждёт эта КБ
    unit: str
    bindings: tuple[ProjectBinding, ...]  # что скан привязал (для показа; отмена читает их из записи скана)
    versions: dict[UUID, int]  # версии затронутых заявок после скана — отмена сверяет их
    message: str
    scan_id: UUID | None = None  # запись скана в журнале (`SCAN_BOUND`) — по ней и только по ней идёт отмена


@dataclass(frozen=True)
class UndoPickCommand:
    project: str
    scan_id: UUID
    versions: Mapping[UUID, int]
    actor: Actor
    now: datetime
    spec_wants: Callable[[KitReserve], bool] | None = None  # строка спецификации ещё просит партию резерва


def _kb_order(request: FulfillmentRequest) -> tuple:
    """КБ по порядку номеров (КБ1, КБ2 … КБ10), заявка без КБ последней; при равенстве — номер заявки (как
    `bind_project_lots`)."""
    number = kb_number(request.purpose)
    return (number is None, number or 0, request.number)


def _item(line) -> tuple[str, str]:
    return str(line.article or "").strip().casefold(), str(line.name or "").strip().casefold()


def same_lot_unit(lot: StockLot, line: FulfillmentLine) -> bool:
    """Партия и строка в одной единице («шт» ≡ «Шт.», «м» ≡ «m», `same_unit`): иначе ни «найдено», ни скан её не
    берут."""
    return same_unit(lot.unit, line.unit)


def project_requests(requests: Iterable[FulfillmentRequest], project: str) -> list[FulfillmentRequest]:
    """Открытые заявки проекта в порядке КБ."""
    key = project_key(project)
    return sorted((request for request in requests if project_key(project_of(request.purpose)) == key), key=_kb_order)


def manual_request(requests: Iterable[FulfillmentRequest], request_id: UUID) -> list[FulfillmentRequest]:
    """Заявка без проекта по id — одна или ни одной (у заявки с проектом набор идёт по проекту)."""
    return [request for request in requests if request.id == request_id and not project_of(request.purpose)]


def _exact(lot: StockLot, line: FulfillmentLine) -> bool:
    found = article_match.match_lot(line.article, line.name, lot.article, lot.name)
    return found is not None and found.kind == article_match.EXACT


def waiting_exact(lot: StockLot, requests: Sequence[FulfillmentRequest]) -> list[FulfillmentLine]:
    """Ждущие строки (КБ по порядку), которым партия точно соответствует (`article_match`: тот же артикул или
    наименование = артикул партии, без учёта регистра, пробелов и кириллицы/латиницы), в любой единице. Нечёткие
    совпадения скан не набирает — их подбирают вручную."""
    return [line for request in requests for line in request.lines if line.waiting and _exact(lot, line)]


def choose_position(lot: StockLot, requests: Sequence[FulfillmentRequest]) -> tuple[str, str] | None:
    """Позиция (артикул, наименование) первой по порядку КБ ждущей строки, которой партия точно соответствует и в той
    же единице. None — ни одной."""
    line = next((line for line in waiting_exact(lot, requests) if same_lot_unit(lot, line)), None)
    return None if line is None else (line.article, line.name)


def unit_mismatch(lot: StockLot, requests: Sequence[FulfillmentRequest]) -> str | None:
    """Текст отказа, когда партию ждут только строки в другой единице; None — есть строка в той же или нет ни одной."""
    lines = waiting_exact(lot, requests)
    if not lines or any(same_lot_unit(lot, line) for line in lines):
        return None
    return (
        f"Единица партии ({lot.unit or '—'}) не совпадает с позицией ({lines[0].unit or '—'}) — подберите вручную"
    )


def other_colour_refused(lot: StockLot, request: FulfillmentRequest, line: FulfillmentLine, where: str) -> PickScanRefused:
    """Отказ скана партии другого цвета, один на окно и доску: «…: партия синяя, в КБ1 красный — возьмите через
    «Выбрать…»»; `where` — чья это позиция («КБ1», на доске — «728К.2 · КБ1»)."""
    text = f"{_label(lot)}: {other_colour(line.article, line.name, lot.article, lot.name, where)}"
    if not same_lot_unit(lot, line):
        text += f", единица партии ({lot.unit or '—'}) не совпадает с позицией ({line.unit or '—'}) — подберите вручную"
    else:  # кнопка окна проекта — «Выбрать…», окна заявки без проекта — «Выбрать ГРН»
        text += f" — возьмите через {'«Выбрать…»' if project_of(request.purpose) else '«Выбрать ГРН»'}"
    return PickScanRefused(text, ScanReason.LOOKALIKE, article_match.OTHER_COLOUR)


def other_colour_refusal(lot: StockLot, requests: Sequence[FulfillmentRequest]) -> PickScanRefused | None:
    """Партия — та же деталь другого цвета, чем ждёт первая по порядку КБ (сначала — строки в единице партии). None —
    цвет ни при чём."""
    waiting = [
        (request, line) for request in requests for line in request.lines
        if line.waiting and (found := article_match.match_lot(line.article, line.name, lot.article, lot.name)) is not None
        and found.rule == article_match.OTHER_COLOUR
    ]
    if not waiting:
        return None
    request, line = min(waiting, key=lambda pair: not same_lot_unit(lot, pair[1]))
    return other_colour_refused(lot, request, line, kb_of(request.purpose) or "КБ")


def _has_position(lot: StockLot, requests: Sequence[FulfillmentRequest]) -> bool:
    return any(_exact(lot, line) for request in requests for line in request.lines)


def _label(lot: StockLot) -> str:
    code = f"{lot.grn} {lot.package}".strip()
    what = lot.article or lot.name
    return f"{code} ({what})" if what else code


@dataclass(frozen=True)
class LotForWaiting:
    """Что партия даёт КБ проекта, ждущим позицию `wanted` в её единице."""

    takes: bool  # хоть одна ждущая КБ что-то получит: ДОСТУПНО, «Со склада» проекта, резерв техкарты этой КБ
    holds: bool  # своё на партии: «Со склада» проекта или резерв техкарты ждущей КБ (не чужой КБ)
    other_kbs: tuple[str, ...]  # КБ этого проекта, которые ничего не ждут, но держат партию резервом техкарты


def lot_for_waiting(
    uow, lot: StockLot, project: str, requests: Sequence[FulfillmentRequest], wanted: tuple[str, str],
) -> LotForWaiting:
    """Резерв техкарты считается только той КБ, что ждёт (`kit_held_on_lot`): резерв КБ2 не делает партию «своей»
    для КБ1 и ничего ей не даёт — `bind_project_lots` его не возьмёт."""
    waiting = [
        request for request in requests
        if any(line.waiting and _item(line) == wanted and same_lot_unit(lot, line) for line in request.lines)
    ]
    held = max((kit_held_on_lot(uow, lot, request.purpose) for request in waiting), default=ZERO)
    others: tuple[str, ...] = ()
    reserves = getattr(uow, "kit_reserves", None)
    if reserves is not None and lot.reserved > 0:
        mine = {item_index_key(kb_of(request.purpose)) for request in waiting}
        others = tuple(dict.fromkeys(
            reserve.item_index for reserve in reserves.active_on_lots([lot.id])
            if project_key(reserve.project) == project_key(project) and item_index_key(reserve.item_index) not in mine
        ))
    return LotForWaiting(takes=max(lot.available, ZERO) + held > 0, holds=held > 0, other_kbs=others)


def other_kb_refusal(lot: StockLot, project: str, kbs: Sequence[str]) -> str:
    return f"{_label(lot)}: партию держит резерв {', '.join(kbs)} проекта {project} — подберите вручную"


def _waiting(
    requests: Sequence[FulfillmentRequest], item: tuple[str, str], unit: str,
) -> tuple[Decimal, str, Decimal]:
    """(ждёт всего, первая ждущая КБ, сколько ждёт она) по позиции `item` в единице `unit`."""
    total, first_kb, first_need = ZERO, "", ZERO
    for request in requests:
        need = sum((
            line.requirement for line in request.lines
            if line.waiting and _item(line) == item and same_unit(line.unit, unit)
        ), ZERO)
        if need <= 0:
            continue
        total += need
        if not first_kb:
            first_kb, first_need = kb_of(request.purpose) or request.number, need
    return total, first_kb, first_need


def pick_message(project: str, lot: StockLot, bindings: Sequence[ProjectBinding], unit: str,
                 remaining: Decimal, waiting_kb: str, waiting_kb_need: Decimal, where: str | None = None) -> str:
    """«FRX.26.0000002 → 663К.2 КБ1, КБ5: 40 шт; КБ5 ждёт ещё 12» — всегда с проектом и КБ; `where` — готовое имя
    заявки без проекта («708К.2 · КБ1»)."""
    reserved = sum((item.quantity for item in bindings), ZERO)
    kbs = ", ".join(dict.fromkeys(item.kb or item.number for item in bindings))
    unit = f" {unit}" if unit else ""
    code = f"{lot.grn}{' ' + lot.package if lot.package else ''}"
    text = f"{code} → {where or f'{project} {kbs}'}: {shown_quantity(reserved)}{unit}"
    if remaining > 0:
        text += f"; {waiting_kb} ждёт ещё {shown_quantity(waiting_kb_need)}"
        if remaining > waiting_kb_need:
            text += f", всего не хватает {shown_quantity(remaining)}"
    return text


def _spent(lot: StockLot, project: str, requests: Sequence[FulfillmentRequest], uow_factory) -> str:
    """Кто держит партию, из которой этим заявкам больше ничего не взять, — словами строки окна; «» — взять ещё можно."""
    from .pick_found import _Holders  # pick_found сам берёт заявки проекта отсюда

    with uow_factory() as uow:
        if lot.available > 0 or any(kit_held_on_lot(uow, lot, request.purpose) > 0 for request in requests):
            return ""
        return _Holders(uow, [lot]).why(lot, project, requests)[1]


def pick_lot(command: PickLotCommand, uow_factory: Callable[[], UnitOfWork]) -> PickScanResult:
    """Партия `lot_id` → ждущая позиция проекта с тем же артикулом и в той же единице, КБ по порядку; резерв —
    `bind_project_lots` (одна транзакция на все КБ позиции). Нет такой позиции, другая единица, партия не выдаётся —
    `PickScanRefused`. `request_id` — заявка без проекта: только её строки, без записи для «отменить скан»."""
    project = str(command.project or "").strip()
    manual = command.request_id is not None
    if not project and not manual:
        raise PickScanRefused("Не выбран проект — набор по скану идёт в проект", ScanReason.NO_PROJECT)
    with uow_factory() as uow:
        lot = uow.warehouse.get(command.lot_id)
        if lot is None:
            raise PickScanRefused("Партия не найдена на складе — подберите позицию вручную", ScanReason.LOT_NOT_FOUND)
        opened = uow.fulfillment.open_requests()
        requests = manual_request(opened, command.request_id) if manual else project_requests(opened, project)
        if manual and not requests:
            raise PickScanRefused("Заявка не найдена среди открытых без проекта — обновите экран", ScanReason.REQUEST_GONE)
        refusal = kit_lot_refusal(lot, project, uow, command.now.date())
    where = kit_title(requests[0].purpose, requests[0].number) if manual else None
    if refusal is not None:
        raise PickScanRefused(f"{_label(lot)}: {refusal} — подберите вручную", ScanReason.NOT_ISSUABLE)
    item = choose_position(lot, requests)
    if item is None:
        mismatch = unit_mismatch(lot, requests)
        if mismatch is not None:
            raise PickScanRefused(mismatch, ScanReason.UNIT_MISMATCH)
        colour = other_colour_refusal(lot, requests)
        # Другой цвет, который человек уже взял сюда через «Выбрать…»: повторный скан той же коробки.
        taken = any(line.lot is not None and line.lot.lot_id == lot.id for request in requests for line in request.lines)
        if taken and colour is not None and (spent := _spent(lot, project, requests, uow_factory)):
            raise PickScanRefused(f"{_label(lot)}: {spent}", ScanReason.ALREADY_PICKED)
        if _has_position(lot, requests) or taken and colour is None:
            raise PickScanRefused(
                f"{_label(lot)}: в {where or f'проекте {project}'} эта позиция уже набрана — ни одна КБ её не ждёт",
                ScanReason.ALREADY_PICKED,
            )
        if colour is not None:
            raise colour
        raise PickScanRefused(
            f"{_label(lot)}: в {f'заявке {where}' if where else f'заявках проекта {project}'} нет ждущей позиции "
            "с этим артикулом — подберите позицию вручную", ScanReason.NO_WAITING_POSITION,
        )
    wanted = (item[0].strip().casefold(), item[1].strip().casefold())
    with uow_factory() as uow:
        found = lot_for_waiting(uow, lot, project, requests, wanted)
    if not found.takes and found.other_kbs:
        raise PickScanRefused(other_kb_refusal(lot, project, found.other_kbs), ScanReason.HELD_BY_OTHER_KB)
    involved = [
        request for request in requests
        if any(line.waiting and _item(line) == wanted and same_lot_unit(lot, line) for line in request.lines)
    ]
    if command.versions is None:
        versions = {request.id: request.version for request in involved}
    else:  # только заявки этого проекта: чужие версии окно не показывало и не сверяет
        ours = {request.id for request in requests}
        versions = {request_id: version for request_id, version in command.versions.items() if request_id in ours}
    scan_id = None if manual else uuid4()
    try:
        result = bind_project_lots(BindProjectLotsCommand(
            project=project, article=item[0], name=item[1], lot_ids=(lot.id,), off_book=False,
            versions=versions, actor=command.actor, now=command.now, unit=lot.unit, scan_id=scan_id,
            request_id=command.request_id,
        ), uow_factory())
    except DuplicateKitRequest:  # 409, как у любой записи по проекту с двумя заявками на одну КБ
        raise
    except NoFreeStock as error:
        raise PickScanRefused(str(error), ScanReason.NO_FREE_STOCK) from error
    except (FulfillmentValidationError, WarehouseValidationError) as error:
        # Всё это проверено выше на прежнем чтении: строку успели набрать или партию — удержать.
        raise PickScanRefused(str(error), ScanReason.CHANGED) from error
    saved = {request.id: request for request in result.requests}
    after = [saved.get(request.id, request) for request in requests]
    remaining, waiting_kb, waiting_kb_need = _waiting(after, wanted, lot.unit)
    first = result.bound[0]
    return PickScanResult(
        project=project, lot_id=lot.id, grn=lot.grn, package=lot.package, article=item[0], name=item[1],
        request_id=first.request_id, line_id=first.line_id, kb=first.kb,
        reserved=sum((binding.quantity for binding in result.bound), ZERO),
        remaining=remaining, waiting_kb=waiting_kb, waiting_kb_need=waiting_kb_need, unit=result.unit,
        bindings=result.bound, versions={request.id: request.version for request in result.requests},
        message=pick_message(project, lot, result.bound, result.unit, remaining, waiting_kb, waiting_kb_need, where),
        scan_id=scan_id,
    )


def undo_pick(command: UndoPickCommand, uow_factory: Callable[[], UnitOfWork]) -> tuple[FulfillmentRequest, ...]:
    """Отмена скана одной транзакцией (`undo_project_bindings`): привязки читаются из записи скана, все снимаются или
    ни одна; взятое из «Со склада» и резерва техкарты возвращается туда же, если держатель ещё может его держать.
    Заявку или строку изменили после скана, скан уже отменён — `ConcurrentFulfillmentUpdate`."""
    return undo_project_bindings(UndoBindingsCommand(
        project=command.project, scan_id=command.scan_id, versions=dict(command.versions),
        actor=command.actor, now=command.now, spec_wants=command.spec_wants,
    ), uow_factory())
