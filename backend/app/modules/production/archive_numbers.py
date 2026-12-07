"""Архивные заводские номера (владелец 07.12.2026: «так присвой им номера»).

КБ, отгруженные до заводских номеров (без изделий заданий), получают по строке на изделие в
`production_archive_items` (миграция 0246): номер FRX.<проект>.<изделие>.<k> присвоен в ERP задним числом и на
изделии не нанесён. Это не изделия заданий (`production_serials`): заданий и паспортов по ним нет. Новый запуск той же
КБ считает k после последнего архивного номера: два изделия с одним номером не появятся.

Объём (владелец: «заказы по 350 000 шт ещё будут»): номера читаются только по индексам — счётчики КБ через GROUP BY,
список КБ страницами по k, поиск по номеру — точным совпадением с UNIQUE (factory_number). Все изделия КБ в память
не читаются.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import re
from uuid import UUID

from .traceability import factory_number_key

ARCHIVE_REASON = "Отгружено до заводских номеров"
ARCHIVE_SHIPPED = "Отгружено"
ARCHIVE_IN_STOCK = "Сдано на ГП"
ARCHIVE_STATUSES = (ARCHIVE_IN_STOCK, ARCHIVE_SHIPPED)
# `mark_serial_range` takes occupied numbers as a task-id → block map; the archive block uses an id no task has.
ARCHIVE_BLOCK_ID = UUID("00000000-0000-0000-0000-00000000a246")
_KB_LATIN = re.compile(r"KB(?=\d)", re.IGNORECASE)


@dataclass(frozen=True)
class ArchiveItem:
    """Изделие КБ, отгруженной до заводских номеров: номер присвоен задним числом, на изделии не нанесён."""
    id: UUID
    finished_good_id: UUID
    project: str
    item_index: str
    product_designation: str
    item_serial: int
    factory_number: str
    status: str
    reason: str
    created_at: datetime


def stored_number_candidates(text: str) -> list[str]:
    """Хранимые формы заводского номера по скану или вводу (ключ скана 0222: регистр, пробелы, латинские двойники,
    нули в k; набранное латиницей «KB1» пробует и «КБ1»): поиск по ним — точное совпадение по UNIQUE-индексу.
    Не заводской номер — пусто."""
    texts = [str(text or "")]
    if _KB_LATIN.search(texts[0]):
        texts.append(_KB_LATIN.sub("КБ", texts[0]))
    found: list[str] = []
    for item in texts:
        key = factory_number_key(item)
        # The key maps the Latin «X» of «FRX.» to Cyrillic like any look-alike; stored numbers keep «FRX.».
        if key is not None and (number := f"FRX.{key[0][4:]}") not in found:
            found.append(number)
    return found


def archive_block(last_serial: int, designation: str) -> dict[UUID, tuple[int, int, str]]:
    """Занятые архивом номера (проект, изделие) для распределителя (`mark_serial_range`, ``stored``): (1, последний
    архивный k, изделие). Блок от 1 — новый k идёт после последнего архивного (решение main 07.12), не в промежутки."""
    return {ARCHIVE_BLOCK_ID: (1, last_serial, designation)} if last_serial >= 1 and designation else {}
