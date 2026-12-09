"""Срок поверки (аттестации) СИ — единственное место, где решается «действует / до 30 дней / просрочена».

«Поверка до DD.MM.YYYY» — последний допустимый день, включительно (как читается свидетельство). Сравниваются ДАТЫ
по календарю цеха (Europe/Moscow): не часы браузера и не UTC сервера. Срок хранится как 00:00 дня «до» — время
суток в нём ничего не значит, берётся только дата.
"""

from datetime import date, datetime, time
from typing import Literal

from app.shared.clock import MOSCOW

SOON_DAYS = 30
Validity = Literal["valid", "soon", "expired"]


def shop_today(moment: datetime) -> date:
    """Календарная дата цеха; момент без пояса считается московским временем (как и `moscow_now`)."""
    return moment.astimezone(MOSCOW).date() if moment.tzinfo is not None else moment.date()


def due_day(due: datetime | date) -> date:
    """Календарный день срока. Момент с поясом переводится в Москву (`2026-12-09T00:00:00+03:00` — это 9-е, а не 8-е по UTC);
    без пояса — уже московская дата."""
    if isinstance(due, datetime):
        return due.astimezone(MOSCOW).date() if due.tzinfo is not None else due.date()
    return due


def stored_due(due: datetime | None) -> datetime | None:
    """Срок поверки хранится календарной датой — 00:00 по Москве, без пояса, что бы ни прислал клиент."""
    return None if due is None else datetime.combine(due_day(due), time())


def validity_of(due: datetime | date | None, moment: datetime) -> Validity | None:
    """None — срока нет. «expired» — со следующего дня после «до»; «soon» — осталось не больше 30 дней, ещё действует."""
    if due is None:
        return None
    left = (due_day(due) - shop_today(moment)).days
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
