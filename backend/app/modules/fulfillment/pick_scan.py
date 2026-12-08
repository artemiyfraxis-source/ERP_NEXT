"""Набор по скану ГРН на доске комплектов: отсканированная партия идёт к позиции проекта с тем же артикулом и в той же
единице, КБ по порядку (КБ1, КБ2 … КБ10), через существующую `bind_project_lots` — те же правила резерва, тот же журнал
привязок.

Партии, которой не хватает, резервируется сколько есть; ответ говорит, сколько ещё ждёт («КБ5 ждёт ещё 12»). Партия,
которой нет ни в одной ждущей позиции проекта, в другой единице или не выдаваемая (удержание, карантин, срок, чужое
давальческое), отклоняется — тогда позицию подбирают вручную. Отмена (`undo_pick`) — одна транзакция
`undo_project_bindings`: снимает резерв каждой привязки и возвращает взятое из «Со склада» и резерва техкарты туда, откуда
взято.

Разбор этикетки и поиск партии по ГРН — в `app/workflows/kit_pick_scan.py`: модуль склада (`warehouse.scan`) отсюда
напрямую не импортируется (test_architecture_imports)."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from app.modules.procurement.domain import project_key
from app.modules.warehouse.domain import StockLot
from app.shared import article_match
from app.shared.identity import Actor

from .application import (
    BindProjectLotsCommand,
    ProjectBinding,
    UndoBindingsCommand,
    UnitOfWork,
    bind_project_lots,
    kit_lot_refusal,
    same_unit,
    undo_project_bindings,
)
from .domain import FulfillmentLine, FulfillmentRequest, FulfillmentValidationError, kb_number, kb_of, project_of

ZERO = Decimal("0")


class PickScanRefused(FulfillmentValidationError):
    """Скан не набран: текст для кладовщика («подбери вручную»), HTTP 422 как любая ошибка проверки комплектации."""


@dataclass(frozen=True)
class PickLotCommand:
    project: str
    lot_id: UUID
    actor: Actor
    now: datetime
    # Окно проекта: версии заявок ЭТОГО проекта, которые оно показывало (чужие не сверяются); None — текущие (скан с
    # доски действует на физическую партию, а не на прежний вид экрана).
    versions: Mapping[UUID, int] | None = None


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
    bindings: tuple[ProjectBinding, ...]  # для отмены (`undo_pick`), с тем, что взято из чужих резервов
    versions: dict[UUID, int]  # версии затронутых заявок после скана — отмена сверяет их
    message: str


@dataclass(frozen=True)
class UndoPickCommand:
    project: str
    bindings: tuple[ProjectBinding, ...]
    versions: Mapping[UUID, int]
    actor: Actor
    now: datetime


def _number(value: Decimal) -> str:
    text = format(Decimal(value).normalize(), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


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


def _has_position(lot: StockLot, requests: Sequence[FulfillmentRequest]) -> bool:
    return any(_exact(lot, line) for request in requests for line in request.lines)


def _label(lot: StockLot) -> str:
    code = f"{lot.grn} {lot.package}".strip()
    what = lot.article or lot.name
    return f"{code} ({what})" if what else code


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
                 remaining: Decimal, waiting_kb: str, waiting_kb_need: Decimal) -> str:
    """«FRX.26.0000002 → 663К.2 КБ1, КБ5: 40 шт; КБ5 ждёт ещё 12» — всегда с проектом и КБ."""
    reserved = sum((item.quantity for item in bindings), ZERO)
    kbs = ", ".join(dict.fromkeys(item.kb or item.number for item in bindings))
    unit = f" {unit}" if unit else ""
    code = f"{lot.grn}{' ' + lot.package if lot.package else ''}"
    text = f"{code} → {project} {kbs}: {_number(reserved)}{unit}"
    if remaining > 0:
        text += f"; {waiting_kb} ждёт ещё {_number(waiting_kb_need)}"
        if remaining > waiting_kb_need:
            text += f", всего не хватает {_number(remaining)}"
    return text


def pick_lot(command: PickLotCommand, uow_factory: Callable[[], UnitOfWork]) -> PickScanResult:
    """Партия `lot_id` → ждущая позиция проекта с тем же артикулом и в той же единице, КБ по порядку; резерв —
    `bind_project_lots` (одна транзакция на все КБ позиции). Нет такой позиции, другая единица, партия не выдаётся —
    `PickScanRefused`."""
    project = str(command.project or "").strip()
    if not project:
        raise PickScanRefused("Не выбран проект — набор по скану идёт в проект")
    with uow_factory() as uow:
        lot = uow.warehouse.get(command.lot_id)
        if lot is None:
            raise PickScanRefused("Партия не найдена на складе — подбери позицию вручную")
        requests = project_requests(uow.fulfillment.open_requests(), project)
        refusal = kit_lot_refusal(lot, project, uow, command.now.date())
    if refusal is not None:
        raise PickScanRefused(f"{_label(lot)}: {refusal} — подберите вручную")
    item = choose_position(lot, requests)
    if item is None:
        mismatch = unit_mismatch(lot, requests)
        if mismatch is not None:
            raise PickScanRefused(mismatch)
        if _has_position(lot, requests):
            raise PickScanRefused(
                f"{_label(lot)}: в проекте {project} эта позиция уже набрана — ни одна КБ её не ждёт"
            )
        raise PickScanRefused(
            f"{_label(lot)}: в заявках проекта {project} нет ждущей позиции с этим артикулом — подбери позицию вручную"
        )
    wanted = (item[0].strip().casefold(), item[1].strip().casefold())
    involved = [
        request for request in requests
        if any(line.waiting and _item(line) == wanted and same_lot_unit(lot, line) for line in request.lines)
    ]
    if command.versions is None:
        versions = {request.id: request.version for request in involved}
    else:  # только заявки этого проекта: чужие версии окно не показывало и не сверяет
        ours = {request.id for request in requests}
        versions = {request_id: version for request_id, version in command.versions.items() if request_id in ours}
    result = bind_project_lots(BindProjectLotsCommand(
        project=project, article=item[0], name=item[1], lot_ids=(lot.id,), off_book=False,
        versions=versions, actor=command.actor, now=command.now, unit=lot.unit,
    ), uow_factory())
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
        message=pick_message(project, lot, result.bound, result.unit, remaining, waiting_kb, waiting_kb_need),
    )


def undo_pick(command: UndoPickCommand, uow_factory: Callable[[], UnitOfWork]) -> tuple[FulfillmentRequest, ...]:
    """Отмена скана одной транзакцией (`undo_project_bindings`): все привязки снимаются или ни одна; взятое из «Со
    склада» и резерва техкарты возвращается туда же. Заявку или строку изменили после скана —
    `ConcurrentFulfillmentUpdate`."""
    return undo_project_bindings(UndoBindingsCommand(
        project=command.project, bindings=tuple(command.bindings), versions=dict(command.versions),
        actor=command.actor, now=command.now,
    ), uow_factory())
