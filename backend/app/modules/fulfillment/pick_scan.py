"""Набор по скану ГРН на доске комплектов: отсканированная партия идёт к позиции проекта с тем же артикулом, КБ по
порядку (КБ1, КБ2 … КБ10), через существующую `bind_project_lots` — те же правила резерва, тот же журнал привязок.

Партии, которой не хватает, резервируется сколько есть; ответ говорит, сколько ещё ждёт («КБ5 ждёт ещё 12 шт»).
Партия, которой нет ни в одной ждущей позиции проекта, отклоняется — тогда позицию подбирают вручную. Отмена снимает
резерв каждой привязки скана существующим `unbind_lot`.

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
    UnbindLotCommand,
    UnitOfWork,
    bind_project_lots,
    unbind_lot,
)
from .domain import FulfillmentRequest, FulfillmentValidationError, kb_number, kb_of, project_of

ZERO = Decimal("0")


class PickScanRefused(FulfillmentValidationError):
    """Скан не набран: текст для кладовщика («подбери вручную»), HTTP 422 как любая ошибка проверки комплектации."""


@dataclass(frozen=True)
class PickLotCommand:
    project: str
    lot_id: UUID
    actor: Actor
    now: datetime
    # Версии заявок проекта, которые показывала доска; None — текущие (скан идёт сразу, без загруженного экрана).
    versions: Mapping[UUID, int] | None = None


@dataclass(frozen=True)
class PickScanResult:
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
    bindings: tuple[ProjectBinding, ...]  # для отмены (`undo_pick`)
    versions: dict[UUID, int]  # версии затронутых заявок после скана — отмена сверяет их
    message: str


@dataclass(frozen=True)
class UndoPickCommand:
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


def project_requests(requests: Iterable[FulfillmentRequest], project: str) -> list[FulfillmentRequest]:
    """Открытые заявки проекта в порядке КБ."""
    key = project_key(project)
    return sorted((request for request in requests if project_key(project_of(request.purpose)) == key), key=_kb_order)


def choose_position(lot: StockLot, requests: Sequence[FulfillmentRequest]) -> tuple[str, str] | None:
    """Позиция (артикул, наименование) первой по порядку КБ ждущей строки, которой партия точно соответствует
    (`article_match`: тот же артикул или наименование = артикул партии, без учёта регистра, пробелов и
    кириллицы/латиницы). Нечёткие совпадения скан не набирает — их подбирают вручную. None — ни одной."""
    for request in requests:
        for line in request.lines:
            if not line.waiting:
                continue
            found = article_match.match_lot(line.article, line.name, lot.article, lot.name)
            if found is not None and found.kind == article_match.EXACT:
                return line.article, line.name
    return None


def _has_position(lot: StockLot, requests: Sequence[FulfillmentRequest]) -> bool:
    return any(
        (found := article_match.match_lot(line.article, line.name, lot.article, lot.name)) is not None
        and found.kind == article_match.EXACT
        for request in requests for line in request.lines
    )


def _label(lot: StockLot) -> str:
    code = f"{lot.grn} {lot.package}".strip()
    what = lot.article or lot.name
    return f"{code} ({what})" if what else code


def _waiting(requests: Sequence[FulfillmentRequest], item: tuple[str, str]) -> tuple[Decimal, str, Decimal]:
    """(ждёт всего, первая ждущая КБ, сколько ждёт она) по позиции `item`."""
    total, first_kb, first_need = ZERO, "", ZERO
    for request in requests:
        need = sum((line.requirement for line in request.lines if line.waiting and _item(line) == item), ZERO)
        if need <= 0:
            continue
        total += need
        if not first_kb:
            first_kb, first_need = kb_of(request.purpose) or request.number, need
    return total, first_kb, first_need


def pick_message(lot: StockLot, bindings: Sequence[ProjectBinding], unit: str,
                 remaining: Decimal, waiting_kb: str, waiting_kb_need: Decimal) -> str:
    reserved = sum((item.quantity for item in bindings), ZERO)
    kbs = ", ".join(dict.fromkeys(item.kb or item.number for item in bindings))
    unit = f" {unit}" if unit else ""
    text = f"{lot.grn}{' ' + lot.package if lot.package else ''} → {kbs}: зарезервировано {_number(reserved)}{unit}."
    if remaining > 0:
        text += f" {waiting_kb} ждёт ещё {_number(waiting_kb_need)}{unit}"
        if remaining > waiting_kb_need:
            text += f", всего по проекту не хватает {_number(remaining)}{unit}"
        text += "."
    return text


def pick_lot(command: PickLotCommand, uow_factory: Callable[[], UnitOfWork]) -> PickScanResult:
    """Партия `lot_id` → ждущая позиция проекта с тем же артикулом, КБ по порядку; резерв — `bind_project_lots`
    (одна транзакция на все КБ позиции). Нет такой позиции — `PickScanRefused`."""
    project = str(command.project or "").strip()
    if not project:
        raise PickScanRefused("Не выбран проект — набор по скану идёт в проект")
    with uow_factory() as uow:
        lot = uow.warehouse.get(command.lot_id)
        if lot is None:
            raise PickScanRefused("Партия не найдена на складе — подбери позицию вручную")
        requests = project_requests(uow.fulfillment.open_requests(), project)
    item = choose_position(lot, requests)
    if item is None:
        if _has_position(lot, requests):
            raise PickScanRefused(
                f"{_label(lot)}: в проекте {project} эта позиция уже набрана — ни одна КБ её не ждёт"
            )
        raise PickScanRefused(
            f"{_label(lot)}: в заявках проекта {project} нет ждущей позиции с этим артикулом — подбери позицию вручную"
        )
    wanted = (item[0].strip().casefold(), item[1].strip().casefold())
    involved = [request for request in requests if any(line.waiting and _item(line) == wanted for line in request.lines)]
    versions = dict(command.versions) if command.versions is not None else {}
    for request in involved:
        versions.setdefault(request.id, request.version)
    result = bind_project_lots(BindProjectLotsCommand(
        project=project, article=item[0], name=item[1], lot_ids=(lot.id,), off_book=False,
        versions=versions, actor=command.actor, now=command.now,
    ), uow_factory())
    saved = {request.id: request for request in result.requests}
    after = [saved.get(request.id, request) for request in requests]
    remaining, waiting_kb, waiting_kb_need = _waiting(after, wanted)
    first = result.bound[0]
    return PickScanResult(
        lot_id=lot.id, grn=lot.grn, package=lot.package, article=item[0], name=item[1],
        request_id=first.request_id, line_id=first.line_id, kb=first.kb,
        reserved=sum((binding.quantity for binding in result.bound), ZERO),
        remaining=remaining, waiting_kb=waiting_kb, waiting_kb_need=waiting_kb_need, unit=result.unit,
        bindings=result.bound, versions={request.id: request.version for request in result.requests},
        message=pick_message(lot, result.bound, result.unit, remaining, waiting_kb, waiting_kb_need),
    )


def undo_pick(command: UndoPickCommand, uow_factory: Callable[[], UnitOfWork]) -> tuple[FulfillmentRequest, ...]:
    """Отмена скана: резерв каждой его привязки снимается существующим `unbind_lot` (последняя первой). Версия заявки
    сверяется с той, что вернул скан, и растёт на шаг после каждого снятия; заявку изменили после скана —
    `ConcurrentFulfillmentUpdate`. Каждое снятие — своя транзакция (как кнопка «снять» у строки)."""
    versions = dict(command.versions)
    updated: dict[UUID, FulfillmentRequest] = {}
    for binding in reversed(command.bindings):
        if binding.lot_id is None:
            continue
        if binding.request_id not in versions:
            raise PickScanRefused("Нет версии заявки скана — обнови экран и сними резерв вручную")
        request = unbind_lot(UnbindLotCommand(
            request_id=binding.request_id, expected_version=versions[binding.request_id],
            actor=command.actor, now=command.now, line_id=binding.line_id,
        ), uow_factory())
        versions[binding.request_id] = request.version
        updated[request.id] = request
    return tuple(updated.values())
