"""«Журнал склада» (SK-16): one newest-first list of what happened to the stock.

SUPPLYMAP Stock05.gs stock05Log_ (Portal.gs portalStock05Log, owner 22.09.2026) merges two roads: the traceability
Journal rows of stage «Склад» (receipt, move, row edit) and the СПИСАНИЕ sheet (write-offs and returns). In ERP the
first road is the warehouse audit events, the second the `warehouse_writeoffs` journal (SK-13), which also holds the
kitting issues. Audit events that only mirror a `warehouse_writeoffs` row are left out, so a movement is listed once.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, time
from decimal import Decimal
from typing import Protocol

from app.shared.clock import as_utc, shop_midnight, written_day

from .domain import WriteOffEntry


LEGACY_MIDNIGHT_UTC = time(21)  # 00:00 of the zone the ERP ran in before 22.12.2026 (UTC+3, no summer time)
JOURNAL_LIMIT = 400  # STOCK05_LOG_LIMIT_: the rest is reached by narrowing the search
# The same movement already sits in warehouse_writeoffs: listing the audit event too would double it.
MIRRORED_BY_WRITEOFFS = frozenset({
    "warehouse.written_off", "warehouse.writeoff_returned", "warehouse.legacy_writeoff_history",
    "warehouse.returned_to_supplier",
    # Перевод ошибочного прихода в ГП: строка СПИСАНИЯ / возврата партии уже называет КБ и акт.
    "warehouse.misreceipt_lot_to_finished", "warehouse.misreceipt_lot_returned",
})
WRITEOFF_KIND_LABELS = {
    "writeoff": "Списание",
    "return": "Возврат",
    "issue": "Выдача",
    "supplier_return": "Возврат поставщику",
}


@dataclass(frozen=True)
class JournalEvent:
    """A warehouse audit event with the lot it touched (grn/package/name/warehouse are empty when unknown)."""

    occurred_at: datetime
    event_type: str
    actor_name: str
    details: Mapping[str, object]
    grn: str = ""
    package: str = ""
    name: str = ""
    warehouse: str = ""


@dataclass(frozen=True)
class JournalRow:
    occurred_at: datetime
    kind: str  # «Приход», «Перемещение», «Правка», … (EVENT_KIND_LABELS), «Списание», «Возврат», «Выдача»
    lot: str  # «ГРН / ПАКЕТ»
    name: str
    event: str
    who: str
    warehouse: str


@dataclass(frozen=True)
class JournalPage:
    rows: tuple[JournalRow, ...]
    total: int
    truncated: int


class JournalReader(Protocol):
    def audit_events(self) -> list[JournalEvent]: ...
    def writeoff_entries(self) -> list[WriteOffEntry]: ...


# where a lot label print came from (`source` of the print request)
PRINT_SOURCES = {"delivery": "Поставка", "lot_card": "карточка партии", "printer": "принтер", "receipt": "печать по приходу"}


def _number(value: object) -> str:
    """A quantity as the journal shows it: no trailing zeros, a decimal comma («2,75»)."""
    try:
        amount = Decimal(str(value))
    except (ArithmeticError, ValueError):
        return str(value or "")
    return _comma(format(amount.normalize(), "f"))


_DECIMAL = re.compile(r"-?\d+\.\d+")


def _comma(text: str) -> str:
    """«2.75» → «2,75»; anything that is not a plain decimal number stays as it is."""
    return text.replace(".", ",") if _DECIMAL.fullmatch(text) else text


def _text(details: Mapping[str, object], key: str) -> str:
    value = details.get(key)
    return "" if value is None else str(value).strip()


def _route(details: Mapping[str, object]) -> str:
    return f"{_text(details, 'from') or '—'} → {_text(details, 'to') or '—'}"


_RECEIPT_CHANGES = (("storage_location", "место"), ("purpose", "назначение"), ("expiry_date", "срок годности"),
                    ("unit_mass_g", "масса 1 шт"))


def _day(value: str) -> str:
    """ГГГГ-ММ-ДД → ДД.ММ.ГГГГ; anything else as it is."""
    parts = value.split("-")
    return f"{parts[2]}.{parts[1]}.{parts[0]}" if len(parts) == 3 and all(part.isdigit() for part in parts) else value


# STK-12: a row edit keeps «КОЛОНКА: «было» → «стало»» with the SUPPLYMAP sheet column in capitals and raw values
# (domain.LOT_ROW_FIELDS, reference_fields, lot_names_refresh). The journal reads it back with the edit form's labels,
# dates as ДД.ММ.ГГГГ and numbers with a decimal comma; the stored text stays as written (old rows read the same way).
_COLUMN_LABELS = {
    "АРТИКУЛ": "Артикул номенклатуры",
    "АРТИКУЛ ПРОИЗВОДИТЕЛЯ": "Артикул производителя",
    "АРТИКУЛ ПОСТАВЩИКА": "Артикул поставщика",
    "ПАРТИЯ ПОСТАВЩИКА": "Партия поставщика",
    "НАИМЕНОВАНИЕ": "Наименование",
    "НАИМ. ПО УПД": "Наим. по УПД",
    "ТИП": "Тип",
    "ЕД.ИЗМ": "Ед. изм.",
    "НАЗНАЧЕНИЕ": "Назначение",
    "МЕСТО ХРАНЕНИЯ": "Место хранения",
    "МАССА 1 ШТ, Г": "Масса 1 шт, г",
    "СРОК ГОДНОСТИ": "Срок годности",
    "СРОК ГОДНОСТИ ОБЯЗАТЕЛЕН": "Срок годности обязателен",
    "ПРОИЗВОДИТЕЛЬ": "Производитель",
    "ОПИСАНИЕ": "Описание",
    "УСЛОВИЯ ХРАНЕНИЯ": "Условия хранения",
    "DATASHEET": "Datasheet",
    "СЕРТИФИКАТ": "Сертификат",
    "ПРИХОД": "Приход",
    "СПИСАНО": "Списано",
    "РЕЗЕРВ": "Резерв",
    "БАЛАНС": "Остаток",
}
_DATE_COLUMNS = frozenset({"СРОК ГОДНОСТИ"})
_NUMBER_COLUMNS = frozenset({"МАССА 1 ШТ, Г", "ПРИХОД", "СПИСАНО", "РЕЗЕРВ", "БАЛАНС"})
# A change starts the text or follows «; »; the longest column first, so «СРОК ГОДНОСТИ ОБЯЗАТЕЛЕН» is not read as
# «СРОК ГОДНОСТИ».
_COLUMN_START = re.compile(
    r"(?:^|(?<=; ))(" + "|".join(re.escape(column) for column in sorted(_COLUMN_LABELS, key=len, reverse=True))
    + r"): «"
)
_CHANGE = re.compile(r"(?s)(?P<column>.+?): «(?P<was>.*?)» → «(?P<now>.*)»")


def _cell(column: str, value: str) -> str:
    if column in _DATE_COLUMNS:
        return _day(value)
    if column in _NUMBER_COLUMNS:
        return _comma(value)
    return value


def _change_text(segment: str) -> str:
    match = _CHANGE.fullmatch(segment)
    if match is None or match["column"] not in _COLUMN_LABELS:
        return segment
    column = match["column"]
    return f"{_COLUMN_LABELS[column]}: «{_cell(column, match['was'])}» → «{_cell(column, match['now'])}»"


def readable_changes(text: str) -> str:
    """«МАССА 1 ШТ, Г: «—» → «2.75»; СРОК ГОДНОСТИ: «—» → «2020-01-01»» → «Масса 1 шт, г: «—» → «2,75»; Срок
    годности: «—» → «01.01.2020»». A text that holds no sheet column («Входной контроль: …») is kept as written."""
    starts = [match.start() for match in _COLUMN_START.finditer(text)]
    if not starts:
        return text
    pieces = [text[:starts[0]]] if starts[0] else []
    for index, start in enumerate(starts):
        end = starts[index + 1] - 2 if index + 1 < len(starts) else len(text)  # «; » before the next change
        pieces.append(_change_text(text[start:end]))
    head = pieces[0] if starts[0] else ""
    return head + "; ".join(pieces[1:] if starts[0] else pieces)


def _document(label: str, number: str, day: str) -> str:
    if not number and not day:
        return ""
    return label + (f" {number}" if number else "") + (f" от {_day(day)}" if day else "")


def _received_cell(key: str, value: str) -> str:
    if not value:
        return "—"
    return _day(value) if key == "expiry_date" else _comma(value) if key == "unit_mass_g" else value


def _receipt_text(details: Mapping[str, object]) -> str:
    """«· Приход: <поставщик> · УПД <№> от <дата> · счёт <№> от <дата>» of a lot accepted from a delivery; the parts
    the header left empty are left out."""
    if not _text(details, "receipt_id"):
        return ""
    supplier = _text(details, "supplier")
    parts = [
        f"Приход: {supplier}" if supplier else "",
        _document("УПД", _text(details, "upd_number"), _text(details, "upd_date")),
        _document("счёт", _text(details, "invoice_number"), _text(details, "invoice_date")),
    ]
    return "".join(f" · {part}" for part in parts if part)


def event_text(event_type: str, details: Mapping[str, object]) -> str:
    """СОБЫТИЕ of one warehouse audit event, in the words of the SUPPLYMAP Journal."""
    if event_type == "warehouse.received":
        changes = [
            f"{label}: {_received_cell(key, _text(details, f'{key}_from'))} → {_received_cell(key, _text(details, f'{key}_to'))}"
            for key, label in _RECEIPT_CHANGES if f"{key}_to" in details
        ]
        return "; ".join([f"Приход из приёмки: +{_number(details.get('quantity'))}", *changes])
    if event_type == "warehouse.manually_received":
        place = _text(details, "storage_location")
        return (f"Внесено вручную: +{_number(details.get('quantity'))}" + (f" · место {place}" if place else "")
                + _receipt_text(details))
    if event_type in ("warehouse.receipt_created", "warehouse.receipt_edited"):
        verb = "заведена" if event_type == "warehouse.receipt_created" else "изменена"
        return f"Поставка {verb}: склад {_text(details, 'warehouse') or '—'}" + _receipt_text(details)
    if event_type == "warehouse.receipt_closed":
        missing = _text(details, "missing")
        return (f"Поставка закрыта: принято {_number(details.get('accepted'))} из {_number(details.get('lines'))}"
                + (f"; не принята: {missing}" if missing else "") + f" · причина: {_text(details, 'reason')}"
                + _receipt_text(details))
    if event_type == "warehouse.legacy_imported":
        place = _text(details, "storage_location")
        return (f"Перенос остатков из SUPPLYMAP: приход {_number(details.get('inbound'))}, "
                f"списано {_number(details.get('written_off'))}") + (f" · место {place}" if place else "")
    if event_type == "warehouse.legacy_synced":
        return f"Догрузка из Google: {_text(details, 'changes') or '—'}"
    if event_type == "warehouse.moved":
        return f"Перемещение: {_route(details)}"
    if event_type == "warehouse.transferred":
        return (f"Перемещение на другой склад: {_text(details, 'from_warehouse')} → {_text(details, 'to_warehouse')}, "
                f"место {_route(details)}")
    if event_type == "warehouse.location_corrected":
        return f"Правка места: {_route(details)}"
    if event_type == "warehouse.location_moved":
        return f"Перенос места целиком: {_route(details)}"
    if event_type == "warehouse.identity_edited":
        parts = [f"{label}: {_text(details, key)}" for key, label in
                 (("article", "артикул"), ("name", "наименование"), ("series", "партия поставщика")) if _text(details, key)]
        return "Правка артикула и наименования" + (f": {'; '.join(parts)}" if parts else "")
    if event_type == "warehouse.row_edited":
        reason = _text(details, "reason")
        return f"Правка строки: {readable_changes(_text(details, 'changes')) or '—'}" + (f" ({reason})" if reason else "")
    if event_type == "warehouse.item_types_saved":
        return f"Справочник типов сохранён: {_text(details, 'count')}"
    if event_type == "warehouse.rack_layout_saved":
        return f"Склад 0.5: {_text(details, 'message')}"
    if event_type == "warehouse.label_settings_saved":
        return f"Печать этикеток: {_text(details, 'message')}"
    if event_type == "warehouse.upd_llm_settings_saved":
        return f"Распознавание УПД: {_text(details, 'message')}"
    if event_type == "warehouse.misreceipt_lot_to_finished":
        return (f"Переведено в ГП: {_number(details.get('quantity'))} → {_text(details, 'project')} "
                f"{_text(details, 'item_index')}, акт {_text(details, 'act_grn')}")
    if event_type == "warehouse.misreceipt_lot_returned":
        return f"Отмена перевода в ГП, акт {_text(details, 'act_grn')}: +{_number(details.get('quantity'))}"
    if event_type == "warehouse.lot_label_requested":
        copies = _number(details.get("copies"))
        ordinal = details.get("ordinal")
        who, where = _text(details, "by"), PRINT_SOURCES.get(_text(details, "source"), "")
        tail = "".join(f" · {part}" for part in (who, where) if part)
        if details.get("repeat"):
            return f"Этикетки напечатаны повторно: {copies} шт" + (f" · {ordinal}-й раз" if ordinal else "") + tail
        return f"Этикетки напечатаны: {copies} шт" + tail
    if event_type in _RESERVE_EVENTS:
        unit = _text(details, "unit")
        quantity = _number(details.get("quantity")) + (f" {unit}" if unit else "")
        return f"{_RESERVE_EVENTS[event_type]}: {quantity} · {_text(details, 'holder') or '—'}"
    return event_type


# «Со склада» of procurement lines (owner 2026-10-04): the lot's РЕЗЕРВ moves without a write-off row.
_RESERVE_EVENTS = {
    "warehouse.reserved_for_procurement": "Резерв «Со склада»",
    "warehouse.procurement_reserve_released": "Снят резерв «Со склада»",
    "warehouse.procurement_reserve_taken_by_kit": "Резерв «Со склада» передан в комплектацию",
}


# «Что» of an audit event (M1): the column tells receipts, moves, edits and settings apart, as it does write-offs,
# returns and issues. An event type not listed here stays «Событие».
EVENT_KIND_LABELS = {
    "warehouse.received": "Приход",
    "warehouse.manually_received": "Приход",
    "warehouse.receipt_created": "Поставка",
    "warehouse.receipt_edited": "Поставка",
    "warehouse.receipt_closed": "Поставка",
    "warehouse.legacy_imported": "Перенос",
    "warehouse.legacy_synced": "Перенос",
    "warehouse.moved": "Перемещение",
    "warehouse.transferred": "Перемещение",
    "warehouse.location_moved": "Перемещение",
    "warehouse.location_corrected": "Правка",
    "warehouse.identity_edited": "Правка",
    "warehouse.row_edited": "Правка",
    "warehouse.item_types_saved": "Настройка",
    "warehouse.rack_layout_saved": "Настройка",
    "warehouse.label_settings_saved": "Настройка",
    "warehouse.upd_llm_settings_saved": "Настройка",
    "warehouse.reserved_for_procurement": "Резерв",
    "warehouse.procurement_reserve_released": "Резерв",
    "warehouse.procurement_reserve_taken_by_kit": "Резерв",
    "warehouse.procurement_reserve_returned_by_kit": "Резерв",
    "warehouse.kit_reserve_held": "Резерв",
    "warehouse.kit_reserve_released": "Резерв",
    "warehouse.kit_reserve_taken_by_kit": "Резерв",
    "warehouse.kit_reserve_returned_by_kit": "Резерв",
    "warehouse.misreceipt": "Ошибочный приход",
    "warehouse.misreceipt_to_finished": "Ошибочный приход",
    "warehouse.misreceipt_undone": "Ошибочный приход",
    "warehouse.misreceipt_lot_to_finished": "Ошибочный приход",
    "warehouse.misreceipt_lot_returned": "Ошибочный приход",
    "warehouse.supplier_return_requested": "Возврат поставщику",
    "warehouse.lot_label_requested": "Этикетки",
}
EVENT_KIND_DEFAULT = "Событие"


def _event_row(event: JournalEvent) -> JournalRow:
    details = event.details or {}
    grn = event.grn or _text(details, "grn")
    package = event.package or _text(details, "package")
    warehouse = _text(details, "to_warehouse") or event.warehouse or _text(details, "warehouse")
    return JournalRow(
        occurred_at=event.occurred_at, kind=EVENT_KIND_LABELS.get(event.event_type, EVENT_KIND_DEFAULT),
        lot=grn + (f" / {package}" if package else ""),
        name=event.name, event=event_text(event.event_type, details), who=event.actor_name, warehouse=warehouse,
    )


def writeoff_moment(kind: str, occurred_at: datetime) -> datetime:
    """When a write-off row happened, as a screen shows it. A row carried over from the sheets often had a DATE only and was
    stored at midnight of the zone the ERP ran in before 22.12.2026 — exactly 21:00 UTC, 22:00 or 23:00 of the PREVIOUS
    shop day. Such a row is its written date, 00:00 shop time; a row with a real time, and every row the ERP wrote
    itself, stay the moment they are."""
    if (kind != "legacy" or occurred_at.tzinfo is None or occurred_at.utcoffset() is None
            or as_utc(occurred_at).time() != LEGACY_MIDNIGHT_UTC):
        return occurred_at
    return shop_midnight(written_day(occurred_at))


def _writeoff_row(entry: WriteOffEntry) -> JournalRow:
    """stock05Log_ СПИСАНИЕ branch: «−КОЛ-ВО ЕД · ОСНОВАНИЕ · НАЗНАЧЕНИЕ · проведено / ждёт проводки»."""
    sign = "+" if entry.kind == "return" else "−"
    event = (f"{sign}{_number(entry.quantity)} {entry.unit} · {entry.reason or '—'}"
             + (f" · {entry.purpose}" if entry.purpose else "")
             + (" · проведено" if entry.posted else " · ждёт проводки"))
    return JournalRow(
        occurred_at=writeoff_moment(entry.kind, entry.occurred_at), kind=WRITEOFF_KIND_LABELS.get(entry.kind, entry.kind),
        lot=entry.grn + (f" / {entry.package}" if entry.package else ""), name=entry.name, event=event,
        who=entry.author or entry.actor_name, warehouse=entry.warehouse,
    )


def _matches(row: JournalRow, words: list[str]) -> bool:
    haystack = " ".join((row.lot, row.name, row.event, row.who, row.warehouse, row.kind)).lower()
    return all(word in haystack for word in words)


def journal_page(
    events: Iterable[JournalEvent],
    writeoffs: Iterable[WriteOffEntry],
    query: str = "",
    limit: int = JOURNAL_LIMIT,
) -> JournalPage:
    """Every word of the query must appear (ГРН, наименование, событие, кто, склад, вид). Newest first; equal times
    keep the order events → write-offs, as the stable sort of stock05Log_ does."""
    words = str(query or "").lower().split()
    rows = [_event_row(event) for event in events if event.event_type not in MIRRORED_BY_WRITEOFFS]
    rows += [_writeoff_row(entry) for entry in writeoffs]
    found = [row for row in rows if _matches(row, words)]
    found.sort(key=lambda row: as_utc(row.occurred_at), reverse=True)  # stable: ties keep their order
    return JournalPage(rows=tuple(found[:limit]), total=len(found), truncated=max(0, len(found) - limit))


def warehouse_journal(uow, query: str = "", limit: int = JOURNAL_LIMIT) -> JournalPage:
    with uow:
        reader = uow.journal
        if not hasattr(reader, "writeoff_lines"):
            return journal_page(reader.audit_events(), reader.writeoff_entries(), query, limit)
        if str(query or "").split():
            # A search matches the rendered row text, so every row is read; light rows, no entities.
            return journal_page(reader.audit_events(), reader.writeoff_lines(), query, limit)
        # No search: the newest `limit` rows of the merged list come from the newest `limit` of each stream (both
        # already newest first, the sort is stable), and the total is two counts.
        page = journal_page(reader.audit_events(limit), reader.writeoff_lines(limit), "", limit)
        total = reader.totals()
        return JournalPage(rows=page.rows, total=total, truncated=max(0, total - limit))
