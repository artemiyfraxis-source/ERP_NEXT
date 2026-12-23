"""Две ночи перевода стрелок 2027 года, в которые `now ± срок` по стенным часам промахивается на час, и обычное утро: сроки в
будни те же, что были.

`NIGHTS` проверяются на обеих базах. `EDGES` — первые минуты повторного часа и последние первого — только на PostgreSQL:
SQLite хранит стенные часы без пояса и не отличает 02:59 первого прохода от 02:59 второго."""

from datetime import UTC, datetime, timedelta
import os

import pytest

from app.shared.clock import SHOP_TZ

NIGHTS = {
    "weekday-10:00": datetime(2026, 12, 22, 10, tzinfo=SHOP_TZ),
    "to-summer-03:01": datetime(2027, 3, 28, 3, 1, tzinfo=SHOP_TZ),
    "to-winter-02:30-again": datetime(2027, 10, 31, 2, 30, tzinfo=SHOP_TZ, fold=1),
}
EDGES = {
    "to-winter-02:01-again": datetime(2027, 10, 31, 2, 1, tzinfo=SHOP_TZ, fold=1),
    "to-winter-02:59-first": datetime(2027, 10, 31, 2, 59, 59, tzinfo=SHOP_TZ),
}
_CHECKED = {**NIGHTS, **(EDGES if os.environ.get("ERP_TEST_POSTGRES_URL") else {})}
on_switch_nights = pytest.mark.parametrize("now", _CHECKED.values(), ids=_CHECKED)
in_python = pytest.mark.parametrize("now", {**NIGHTS, **EDGES}.values(), ids={**NIGHTS, **EDGES})   # без базы: края — всегда


def later(now: datetime, real: timedelta) -> datetime:
    """Часы цеха через `real` настоящего времени (назад — отрицательное), посчитано без помощников приложения."""
    return (now.astimezone(UTC) + real).astimezone(SHOP_TZ)
