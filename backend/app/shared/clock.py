"""The shop clock: ONE time zone for every business date, deadline and time the server shows or prints.

The shop works in Berlin (owner 22.12.2026). `ERP_SHOP_TZ` (an IANA name, default `Europe/Berlin`) is read once at
import; an unknown name stops the start. Every «today», day boundary and shown time goes through these helpers — never
the process zone (`datetime.now()`, `date.today()`) and never a fixed offset.

Berlin keeps summer time: two days a year last 23 and 25 hours. Durations go through `as_utc` (subtracting two values of
one ZoneInfo compares wall clocks and ignores the switch); a day ends at `shop_midnight(day + 1 day)`, never `+ 24 h`.

A naive moment is shop wall-clock time (SQLite keeps no zone; the app writes `shop_now()`), except in `as_utc`, which
keeps its legacy rule «naive = UTC».
"""

import os
from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import Depends


SHOP_TZ_ENV = "ERP_SHOP_TZ"
DEFAULT_SHOP_TZ = "Europe/Berlin"


def shop_zone(name: str | None) -> ZoneInfo:
    """The zone named by `ERP_SHOP_TZ`; empty — Berlin. A name the tz database does not know is a start error."""
    raw = (name or "").strip() or DEFAULT_SHOP_TZ
    try:
        return ZoneInfo(raw)
    except (ZoneInfoNotFoundError, ValueError, TypeError) as error:
        raise RuntimeError(f"{SHOP_TZ_ENV}={raw!r}: нужно имя часового пояса IANA, например {DEFAULT_SHOP_TZ}") from error


SHOP_TZ = shop_zone(os.getenv(SHOP_TZ_ENV))


def shop_now() -> datetime:
    return datetime.now(SHOP_TZ)


def as_utc(value: datetime) -> datetime:
    """Return an aware UTC value, treating legacy/test naive values as UTC."""
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def shop_moment(value: datetime) -> datetime:
    """The moment as aware shop time; a naive one is already the shop wall clock (SQLite, `shop_now()` written)."""
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=SHOP_TZ)
    return value.astimezone(SHOP_TZ)


def shop_wall(moment: datetime) -> datetime:
    """The shop wall clock of a moment without a zone — the stamp an issued document keeps (`…_local` columns, 0271): it
    is printed as written and never converted again, whatever the shop zone becomes later."""
    return shop_moment(moment).replace(tzinfo=None)


def shop_day(moment: datetime) -> date:
    """The shop calendar day of a moment (`…T00:30:00+00:00` in winter is 01:30 in Berlin — that day, not by UTC)."""
    return shop_moment(moment).date()


def shop_today(now: Annotated[datetime | None, Depends(shop_now)] = None) -> date:
    """Today in the shop. A FastAPI dependency over `shop_now` (an override of `shop_now` moves it too) and a plain
    call: `shop_today()`."""
    return shop_day(now if now is not None else shop_now())


def shop_midnight(day: date) -> datetime:
    """00:00 of the shop day, aware. A day is [shop_midnight(day), shop_midnight(day + 1 day)) — 23, 24 or 25 hours."""
    return datetime.combine(day, time.min, SHOP_TZ)


def shop_ago(now: datetime, duration: timedelta) -> datetime:
    """The moment `duration` of REAL time before `now`, in the zone of `now`. `now - duration` steps the wall clock: over
    the two DST nights «12 h ago» would be 11 or 13. The zone stays that of `now` because SQLite keeps its wall clock; a
    zone-less `now` has no switch to cross."""
    if now.tzinfo is None or now.utcoffset() is None:
        return now - duration
    return (as_utc(now) - duration).astimezone(now.tzinfo)


# A calendar DATE kept as a moment (timestamptz): instrument verification dates, legacy write-off rows. Written before the
# shop moved to Berlin (22.12.2026) it is the old zone's midnight — 22:00 or 23:00 of the previous shop day; written now it
# is shop noon or shop midnight. The day of the moment SIX hours later is the written date in all three shapes.
WRITTEN_DAY_SHIFT = timedelta(hours=6)


def written_day(moment: datetime) -> date:
    """The calendar date a date-as-moment value was written for. Zone-less — the date as written."""
    if moment.tzinfo is None or moment.utcoffset() is None:
        return moment.date()
    return shop_day(as_utc(moment) + WRITTEN_DAY_SHIFT)


# Deprecated names, kept while open branches still import them (PR #628, `vitya/hybrid`). They are the SAME
# objects as the shop ones, so a FastAPI dependency override of either name overrides both. New code never uses them.
MOSCOW = SHOP_TZ
moscow_now = shop_now
moscow_today = shop_today
