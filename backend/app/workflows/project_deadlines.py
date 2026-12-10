"""«Срок горит» — одно правило для главной «Сегодня» (RD5a) и списка «Проекты» (RD5b, UX-проход 09.12.2026).

Горит проект, у которого до дедлайна осталось не больше `BURNING_WORK_DAYS` рабочих дней по календарю цеха (праздники и
рабочие дни смены) или дедлайн уже прошёл. Рабочие дни считает `production.plan.work_days_left`, календарь —
`shop_calendar`; оба экрана берут отсюда и порог, и календарь, чтобы цифры совпадали."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import date
from typing import Any

logger = logging.getLogger(__name__)

BURNING_WORK_DAYS = 5
WEEKDAYS = (0, 1, 2, 3, 4)


def burning(work_days_left: int | None) -> bool:
    """Дедлайн прошёл или до него не больше пяти рабочих дней; без дедлайна не горит."""
    return work_days_left is not None and work_days_left <= BURNING_WORK_DAYS


def shop_calendar(production_uow: Callable[[], Any] | None) -> tuple[frozenset[date], tuple[int, ...]]:
    """Праздники и рабочие дни смены цеха; без цеха или при сбое календаря — пн–пт без праздников."""
    if production_uow is None:
        return frozenset(), WEEKDAYS
    try:
        with production_uow() as uow:
            return frozenset(uow.calendar.holidays()), tuple(uow.calendar.shift().weekdays)
    except Exception:  # noqa: BLE001 — a broken calendar must not take the screen down
        logger.warning("shop calendar unreadable", exc_info=True)
        return frozenset(), WEEKDAYS
