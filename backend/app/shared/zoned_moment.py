"""A moment the browser sends for planning must name its zone («2026-12-23T10:00+01:00»).

A page opened before the shop zone changed (Moscow → Berlin, 22.12.2026) keeps sending the old wall clock without a zone:
`2026-12-23T12:00` meant 10:00 of today's shop time and would be planned two hours late. Nothing in the value tells the two
apart, so a zone-less planned start is refused and the page is asked to reload. Not for `/board/restore`: it echoes the
server's own «before» windows, which SQLite hands out without a zone."""

from datetime import datetime
from typing import Annotated

from fastapi import HTTPException
from pydantic import AfterValidator

STALE_PAGE = "Обновите страницу: версия системы изменилась"


def _with_zone(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        # HTTPException, not ValueError: the old page shows a plain `detail` string, not the list of field errors.
        raise HTTPException(status_code=422, detail=STALE_PAGE)
    return value


ZonedMoment = Annotated[datetime, AfterValidator(_with_zone)]
