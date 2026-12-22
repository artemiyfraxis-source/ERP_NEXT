"""Срок поверки (аттестации) СИ — единственное место, где решается «действует / до 30 дней / просрочена».

«Поверка до DD.MM.YYYY» — последний допустимый день, включительно (как читается свидетельство). Сравниваются ДАТЫ
по календарю цеха (`SHOP_TZ`): не часы браузера и не UTC сервера.

Даты поверки (`verified_at`, `verification_due`) хранятся моментом (timestamptz), смысл у них — только календарный день.
Новые пишутся полднем дня по времени цеха (`stored_day`): полдень читается той же датой в любом поясе ±11 ч. Старые
записаны полуночью в поясе прежней сессии базы — по времени цеха это 22:00–23:00 предыдущего дня. Поэтому день момента
с поясом читается от момента + 6 ч (`due_day`): старая полночь, новый полдень и полночь цеха дают одну и ту же дату.
Без миграции. Значение без пояса (SQLite, «2026-12-09» от клиента) — дата как записана.
"""

from datetime import date, datetime, time, timedelta
from typing import Literal

from app.shared.clock import SHOP_TZ, as_utc, shop_day

SOON_DAYS = 30
Validity = Literal["valid", "soon", "expired"]
# Сдвиг чтения дня: момент от 18:00 предыдущего дня до 17:59 этого дня по времени цеха — этот день. Полночь прежнего
# пояса (на 1–2 ч раньше полуночи цеха) и новый полдень оба внутри; сдвиг считается по UTC, не по часам на стене.
READ_SHIFT = timedelta(hours=6)
STORED_AT = time(12)


def due_day(due: datetime | date) -> date:
    """Календарный день даты поверки. С поясом — день по времени цеха от момента + 6 ч; без пояса — дата как записана."""
    if isinstance(due, datetime):
        if due.tzinfo is None or due.utcoffset() is None:
            return due.date()
        return shop_day(as_utc(due) + READ_SHIFT)
    return due


def stored_day(value: datetime | date | None) -> datetime | None:
    """Дата поверки для записи: 12:00 её календарного дня по времени цеха, с поясом, что бы ни прислал клиент
    («2026-12-09», «2026-12-08T21:00:00Z», «2026-12-09T00:00:00+01:00»)."""
    return None if value is None else datetime.combine(due_day(value), STORED_AT, SHOP_TZ)


def day_text(value: datetime | date | None) -> str | None:
    """Дата поверки в ответе API и в снимках документов — просто дата «YYYY-MM-DD»; нет — None."""
    return None if value is None else due_day(value).isoformat()


def validity_of(due: datetime | date | None, moment: datetime) -> Validity | None:
    """None — срока нет. «expired» — со следующего дня после «до»; «soon» — осталось не больше 30 дней, ещё действует."""
    if due is None:
        return None
    left = (due_day(due) - shop_day(moment)).days
    if left < 0:
        return "expired"
    return "soon" if left <= SOON_DAYS else "valid"


def is_expired(due: datetime | date | None, moment: datetime) -> bool:
    return validity_of(due, moment) == "expired"


def shown_status(status: str, due: datetime | date | None, moment: datetime, *, dated: bool = True) -> str:
    """Статус для списка. Дата сильнее текста только у «Действует»: действующий с истёкшим сроком — «Просрочена», с сроком
    до 30 дней — «До 30 дней». «Не используется» и «Поверка не подтверждена» (состояния не по дате) остаются как есть.
    `dated=False` — у записи срок не ведётся (ВО, принадлежность, средство контроля)."""
    if status != "Действует" or not dated:
        return status
    return {"expired": "Просрочена", "soon": "До 30 дней"}.get(validity_of(due, moment) or "", status)
