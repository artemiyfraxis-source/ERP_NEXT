"""«Печать заявки» — лист, с которым кладовщик идёт к полкам (обход 26.12.2026, KIT-01 / KIT-02).

Лист говорит то же, что окно набора: взятая строка — место и ГРН своей партии; ещё не взятая, но найденная — место и ГРН
партии, которую предлагает «Взять»; похожая — партия с пометкой «проверьте» и причиной внизу. «Недобор» — только то, чего
на складе не нашли (или отметили «нет на складе»), с количеством. Что уже ушло в цех, стоит в «Выдано» и второй раз не
набирается: «Набрать» — только остаток. Строки идут по месту хранения, выданные целиком и отсутствующие — в конце.

Чистая раскладка без чтения базы: партии (`stock`) и ответ «найдено» (`offers`) передаёт вызывающий; без них строка без
партии «ждёт поставки»."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from app.modules.warehouse.domain import StockLot
from app.shared.print_sheet import PrintSheet

from .application import _natural_key, own_first, picked_text
from .domain import FulfillmentLine, FulfillmentRequest, plural, portion_group_key, shown_quantity, unit_mismatch
from .pick_found import FOUND, SIMILAR, FoundLot, FoundPosition

ZERO = Decimal("0")
NOTHING = "—"
COLUMNS = (
    "№", "Артикул КД", "Набрано", "Наименование", "ГРН", "Пакет", "Нужно", "Выдано", "Набрать", "Ед.",
    "Место хранения", "✓",
)
_TO_PICK, _MISSING, _GONE = range(3)


@dataclass
class _Row:
    line: FulfillmentLine
    grn: str
    package: str = ""
    picked: str = ""  # «Набрано»: артикул взятой партии
    warehouse: str = ""
    location: str = ""
    on_shelf: bool = False  # есть куда идти: партия на складе
    need: Decimal = ZERO
    issued: Decimal = ZERO
    pick: Decimal = ZERO
    unknown: bool = False  # сколько набрать, сказать нельзя (партия в другой единице)

    @property
    def group(self) -> int:
        if self.pick > 0 or self.unknown:
            return _TO_PICK
        return _GONE if self.issued > 0 else _MISSING

    @property
    def order(self) -> tuple:
        placed = self.group == _TO_PICK and bool(self.location)
        return self.group, not placed, self.warehouse if placed else "", _natural_key(self.location) if placed else ()

    def cells(self, index: int) -> tuple[str, ...]:
        # К выданному целиком идти незачем: место на листе — только у того, что ещё набирают.
        place = f"{self.location or 'без места'} · {self.warehouse}" if self.on_shelf and self.group == _TO_PICK else ""
        return (
            str(index), self.line.article or "", self.picked, self.line.name, self.grn, self.package,
            shown_quantity(self.need), shown_quantity(self.issued) if self.issued > 0 else NOTHING,
            shown_quantity(self.pick) if self.pick > 0 else NOTHING, self.line.unit, place, "",
        )


@dataclass
class _Sheet:
    stock: Mapping[UUID, StockLot]
    offers: Mapping[UUID, FoundPosition]
    rows: list[_Row] = field(default_factory=list)
    missing: dict[tuple, tuple[str, Decimal, str, str]] = field(default_factory=dict)  # позиция → имя, сколько, единица, почему
    doubts: list[str] = field(default_factory=list)
    offered: set[tuple] = field(default_factory=set)  # позиции, партии которых ещё не в резерве этой заявки
    held: dict[tuple, _Row] = field(default_factory=dict)
    # Предложенная партия: сколько в ней было свободно до первой строки заявки и сколько лист уже отдал строкам.
    free: dict[UUID, Decimal] = field(default_factory=dict)
    given: dict[UUID, Decimal] = field(default_factory=dict)

    def add(self, line: FulfillmentLine) -> None:
        if line.lot is None and not line.off_book:
            self._waiting(line)
        else:
            self._held(line)

    def _held(self, line: FulfillmentLine) -> None:
        """Строка с партией или «есть, не заведено», в том числе выданная: выданная часть и остаток одной партии (выдача
        «на N шт» делит строку) — одна строка листа."""
        key = (*portion_group_key(line), line.lot.lot_id if line.lot else None)
        row = self.held.get(key)
        if row is None:
            if line.lot is None:
                row = _Row(line, "есть, не заведено")
            else:
                lot = self.stock.get(line.lot.lot_id)  # партию могли переложить после резерва: место — как сейчас
                row = _Row(
                    line, line.lot.grn, line.lot.package,
                    picked_text(line.article, lot.article, line.name, lot.name) if lot else "",
                    lot.warehouse if lot else line.lot.warehouse,
                    lot.storage_location if lot else line.lot.storage_location, on_shelf=True,
                )
            self.held[key] = row
            self.rows.append(row)
        row.need += line.requirement
        if line.issued > 0:
            row.issued += line.issued
            return
        row.pick += line.requirement if line.off_book else line.reserved
        if not line.off_book:
            self._short(line, line.requirement - line.reserved)

    def _waiting(self, line: FulfillmentLine) -> None:
        offer = self.offers.get(line.id)
        if line.absent:
            self._nothing(line, line.requirement, "— нет на складе —")
        elif offer is not None and offer.group in (FOUND, SIMILAR) and self._offered(line, offer):
            self.offered.add(portion_group_key(line))
        else:
            self._nothing(line, line.requirement, why=offer.note if offer is not None else "")

    def _nothing(self, line: FulfillmentLine, quantity: Decimal, words: str = "— ждём поставки —", why: str = "") -> None:
        if quantity > 0:
            self.rows.append(_Row(line, words, need=quantity))
            self._short(line, quantity, why)

    def _offered(self, line: FulfillmentLine, offer: FoundPosition) -> bool:
        """Партии, которые предлагает «Взять»: сколько из какой оно возьмёт (`offer.lots`, сначала свой резерв), дальше все
        точные по ГРН — что осталось после строк выше; похожая — первая, с «проверьте». False — брать неоткуда
        (предложенное уже отдано строке выше)."""
        need = line.requirement
        left = {lot.lot_id: self._left(lot) for lot in offer.exact_lots}
        shown = {lot.lot_id: lot.take for lot in offer.lots} if offer.group == FOUND else {}
        parts = own_first(need, [tuple(left)], (shown, left), left)
        for lot in offer.exact_lots:
            give = parts.get(lot.lot_id, ZERO)
            if give > 0:
                self._offer_row(line, lot, lot.grn, give, give)
                need -= give
        if need < line.requirement:
            self._nothing(line, need)  # партии мало: остаток строки ждёт поставку
            return True
        lot = next((lot for lot in offer.lots if self._left(lot) > 0), None)
        if lot is None or offer.exact_lots:
            return False
        stock = self.stock.get(lot.lot_id)
        other_unit = stock is not None and bool(unit_mismatch(stock.unit, line.unit))
        give = ZERO if other_unit else min(need, self._left(lot))
        self._offer_row(line, lot, f"{lot.grn} — проверьте", need, give, unknown=other_unit)
        what = ", ".join(part for part in dict.fromkeys((stock.article, stock.name)) if part) if stock is not None else ""
        why = f"партия в {stock.unit}, нужно в {line.unit}" if other_unit else offer.note.removesuffix(" — проверьте")
        if ZERO < give < need:
            why += f"; в партии {shown_quantity(give)} из {_amount(need, line.unit)}"
        self.doubts.append(f"{line.name} — {lot.grn}{f' «{what}»' if what else ''}: {why}")
        return True

    def _offer_row(self, line, lot: FoundLot, grn: str, need: Decimal, pick: Decimal, unknown: bool = False) -> None:
        self.rows.append(_Row(line, grn, lot.package, "", lot.warehouse, lot.place, on_shelf=True, need=need, pick=pick,
                              unknown=unknown))
        self.given[lot.lot_id] = self.given.get(lot.lot_id, ZERO) + pick

    def _left(self, lot: FoundLot) -> Decimal:
        """Свободное у «найдено» уже уменьшено строками выше, у «похоже» — нет, поэтому счёт идёт от первого увиденного."""
        return self.free.setdefault(lot.lot_id, lot.free) - self.given.get(lot.lot_id, ZERO)

    def _short(self, line: FulfillmentLine, quantity: Decimal, why: str = "") -> None:
        if quantity <= 0:
            return
        key = portion_group_key(line)
        name, before, unit, reason = self.missing.get(key, (line.name, ZERO, line.unit, ""))
        self.missing[key] = (name, before + quantity, unit, reason or why)


def _amount(value: Decimal, unit: str) -> str:
    return f"{shown_quantity(value)} {unit}".strip()


def _issued_words(request: FulfillmentRequest) -> str:
    """« · выдано 5 из 20 шт» — у КБ с количеством, часть которой (или вся) ушла в цех."""
    whole = request.remainder_closed.kb_quantity if request.remainder_closed is not None else request.kb_quantity
    if whole is None or request.pieces_issued <= 0:
        return ""
    return f" · выдано {request.pieces_issued} из {whole} шт"


def build_issue_print_sheet(
    request: FulfillmentRequest, now: datetime, stock: Mapping[UUID, StockLot] | None = None,
    offers: Mapping[UUID, FoundPosition] | None = None,
) -> PrintSheet:
    """`stock` — партии строк и предложенные, как их помнит склад; `offers` — ответ «найдено» по id ждущей строки."""
    sheet = _Sheet(stock or {}, offers or {})
    for line in request.lines:
        sheet.add(line)
    rows = sorted(sheet.rows, key=lambda row: row.order)
    notes = []
    if sheet.missing:
        notes.append("НЕДОБОР (на складе не хватило): " + "; ".join(
            f"{name} — {_amount(quantity, unit)}{f' ({why})' if why else ''}"
            for name, quantity, unit, why in sheet.missing.values()))
    if sheet.doubts:
        notes.append("ПРОВЕРЬТЕ ПАРТИЮ: " + "; ".join(sheet.doubts))
    if sheet.offered:
        count = plural(len(sheet.offered), "позиция", "позиции", "позиций")
        notes.append(f"ЕЩЁ НЕ ВЗЯТО В ERP: {count} — место и ГРН показаны по складу, партии не зарезервированы")
    return PrintSheet(
        title=f"ЗАЯВКА НА ВЫДАЧУ {request.number}",
        subtitle=(
            f"Дата: {now.strftime('%d.%m.%Y %H:%M')} · Заявитель: {request.requester or '—'} · "
            f"Назначение: {request.purpose or '—'} · "
            f"Дедлайн: {request.deadline.strftime('%d.%m.%Y') if request.deadline else '—'}{_issued_words(request)}"
        ),
        columns=COLUMNS,
        rows=tuple(row.cells(index) for index, row in enumerate(rows, start=1)),
        note=". ".join(notes),
        sign="Набрал: ______________    Выдал: ______________    Получил: ______________    Дата: ________",
    )
