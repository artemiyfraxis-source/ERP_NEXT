"""«Ждёт поставки» доски: чего не хватает набираемым КБ — одним списком по всем проектам (владелец 29.12.2026).

Не хватает строке = её остаток минус то, что ей даст склад. Склад — тот же, что у «найдено» и «Взять» (`pick_found`,
`pick_items`): точная выдаваемая партия в единице строки, из неё — ДОСТУПНО, «Со склада» проекта и резерв техкарты своей
КБ. «Похожее», другой цвет и другая единица строку не закрывают. Позиция, которую просто ещё не набрали, но она лежит,
в список не попадает.

Разница с окном проекта одна: там каждый проект считается так, будто он на складе один, а здесь свободный остаток
раздаётся ОДИН раз на все проекты — по сроку заявки (просроченные первыми; срок один — раньше созданная). Иначе 200 шт
на складе «хватало» бы двум проектам, которым нужно по 200, и список промолчал бы.

Строка с отметкой «нет на складе» ждёт весь остаток, что бы ни говорил остаток в ERP: кладовщик смотрел на полку. Так же её
считает карточка («Не хватает»). «Есть, не заведено» — не нехватка.

Только чтение: заявки, партии и резервы — по одному чтению на всё, ничего не хранится."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import UUID

from app.modules.procurement.domain import project_key
from app.modules.warehouse.domain import StockLot
from app.shared.article_match import compact, fold
from app.shared.colours import colour_text, text_colours
from app.shared.units import unit_key

from .application import UnitOfWork, kit_lot_refusal
from .domain import FulfillmentLine, FulfillmentRequest, FulfillmentStatus, item_index_key, kb_of, project_of
from .pick_found import _Budget, _Holders, _Matches
from .pick_items import _exact_lots
from .pick_relation import _spelling

ZERO = Decimal("0")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")


@dataclass(frozen=True)
class Lacking:
    """Чего и сколько ждёт одна строка заявки."""

    request_id: UUID
    line_id: UUID
    item: str  # ключ строки общего списка: у одной детали он один во всех заявках (`item_of`)
    article: str
    name: str
    colour: str  # цвет, который называет строка: у проводов всех цветов один артикул
    unit: str
    quantity: Decimal


def being_picked(request: FulfillmentRequest) -> bool:
    """Заявка стоит в «Набирается» или «Ждёт поставки» — правило `columnOf` доски (`fulfillmentBoardModel.ts`), случаи
    обеих сторон — `frontend/src/fulfillmentColumn.cases.json`. «Не начата» — другая колонка: к ней ещё не
    подходили, и ждать поставку ей рано."""
    if request.status is FulfillmentStatus.UNDERFILLED:
        return True
    if request.status is not FulfillmentStatus.NEW:
        return False
    opened = request.open_lines()
    return any(line.lot is not None or line.off_book for line in request.lines) or bool(opened) and all(
        line.absent for line in opened)


def item_of(line: FulfillmentLine) -> str:
    """Одна деталь — одна строка списка: артикул (без регистра, двойников и разделителей), единица и цвет; без артикула —
    наименование. Артикул, который сам по себе не размер — метраж («ПВАМ», «UL1007») или слово без цифры («SMA»), —
    различают ещё числа наименования: «ПВАМ 0,5» и «ПВАМ 0,75» не складываются."""
    unit, colour = unit_key(line.unit), colour_text(text_colours(line.article, line.name))
    code = compact(line.article)
    if not code:
        return "|".join(("", fold(line.name), unit, colour))
    numbers = ""
    if unit == unit_key("м") or len(code) < 4 or not any(char.isdigit() for char in code):
        named = Counter(_plain(found) for found in _NUMBER.findall(line.name))
        numbers = " ".join(sorted((named - Counter(_plain(found) for found in _NUMBER.findall(line.article))).elements()))
    return "|".join((_spelling(line.article), numbers, unit, colour))


def _plain(number: str) -> str:
    return format(Decimal(number.replace(",", ".")).normalize(), "f")


def _by_deadline(request: FulfillmentRequest) -> tuple:
    return request.deadline is None, request.deadline or date.max, request.created_at, request.number


def shortage(uow: UnitOfWork, on_date: date) -> list[Lacking]:
    """Недостающее каждой строки набираемых заявок, заявки по сроку."""
    requests = sorted((request for request in uow.fulfillment.open_requests() if being_picked(request)), key=_by_deadline)
    if not requests:
        return []
    lots = list(uow.warehouse.filtered(include_zero=False))
    return lacking(requests, lots, _Holders(uow, lots), lambda lot, project: kit_lot_refusal(lot, project, uow, on_date) is None)


def lacking(requests: Iterable[FulfillmentRequest], lots: list[StockLot], holders: _Holders, issuable) -> list[Lacking]:
    """Раздача склада строкам `requests` в их порядке: свободное партии общее на всех, «Со склада» — своё у проекта, резерв
    техкарты — у КБ. `issuable(lot, project)` — партия выдаётся этому проекту."""
    by_id = {lot.id: lot for lot in lots}
    matches = _Matches([lot for lot in lots if lot.balance > 0])
    budgets: dict[str, _Budget] = {}
    free: dict[UUID, Decimal] | None = None
    allowed: dict[tuple[UUID, str], bool] = {}
    result: list[Lacking] = []
    for request in requests:
        project = project_of(request.purpose)
        key = project_key(project)
        budget = budgets.get(key)
        if budget is None:
            budget = budgets[key] = _Budget(by_id, holders, project)
            free = budget.available if free is None else free
            budget.available = free

        def given(lot: StockLot) -> bool:
            if (lot.id, key) not in allowed:
                allowed[lot.id, key] = issuable(lot, project)
            return allowed[lot.id, key]

        kb = kb_of(request.purpose)
        kb_key = item_index_key(kb) if kb else ""
        for line in request.open_lines():
            need = line.requirement - line.reserved
            if line.waiting and not line.absent:
                for lot in _exact_lots(matches, line, given):
                    take = min(need, budget.free(lot.id, kb_key))
                    if take > 0:
                        budget.take(lot.id, kb_key, take)
                        need -= take
                    if need <= 0:
                        break
            if need > 0:
                result.append(Lacking(
                    request_id=request.id, line_id=line.id, item=item_of(line), article=line.article, name=line.name,
                    colour=colour_text(text_colours(line.article, line.name)), unit=line.unit, quantity=need,
                ))
    return result
