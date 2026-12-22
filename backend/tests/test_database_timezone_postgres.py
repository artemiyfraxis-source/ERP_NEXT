"""Пояс сессии PostgreSQL задаёт приложение при подключении (`build_engine`, `-c timezone=<SHOP_TZ>`), не
`postgresql.conf` сервера: в нём timestamptz отдаётся моментом в поясе цеха, в нём же читается время без пояса, им же
считается дата отправки в списке отгрузок. Срок поверки, записанный до перехода полуночью прежнего пояса (21:00 UTC), и
новый полдень цеха читаются одной календарной датой. Только loopback erp_stock_test (CI job migrations-pg)."""

from __future__ import annotations

import os
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import Column, DateTime, Integer, MetaData, Table, func, select, text
from sqlalchemy.engine import make_url

from app.database import build_engine, session_options
from app.modules.production.instrument_validity import due_day, stored_day, validity_of
from app.shared.clock import SHOP_TZ


def _pg_url() -> str:
    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        pytest.skip("ERP_TEST_POSTGRES_URL is not set (session time zone not verified on PostgreSQL)")
    url = make_url(raw)
    if url.drivername not in {"postgresql", "postgresql+psycopg"} or url.host not in {"localhost", "127.0.0.1", "::1"} \
            or url.database != "erp_stock_test" or url.query:
        pytest.fail("Session time zone tests require PostgreSQL on loopback, database erp_stock_test, no URL options")
    return url.set(drivername="postgresql+psycopg").render_as_string(hide_password=False)


def test_the_connect_options_name_the_shop_zone_only_for_postgresql():
    assert session_options("postgresql+psycopg://erp@localhost/erp") == {"options": f"-c timezone={SHOP_TZ.key}"}
    assert session_options("sqlite:///erp.db") == {"check_same_thread": False}


@pytest.fixture
def engine():
    engine = build_engine(_pg_url())
    yield engine
    engine.dispose()


def test_the_session_zone_is_the_shop_zone_whatever_the_server_default(engine):
    with engine.connect() as connection:
        assert connection.execute(text("SHOW timezone")).scalar() == SHOP_TZ.key
        moment = connection.execute(text("SELECT TIMESTAMPTZ '2026-12-22 12:00:00+00'")).scalar()
    assert moment.tzinfo is SHOP_TZ and moment.hour == 13      # зимой Берлин UTC+1
    with engine.connect() as connection:                       # каждое новое соединение пула — тоже
        assert connection.execute(text("SHOW timezone")).scalar() == SHOP_TZ.key


def test_a_pgtz_in_the_environment_does_not_move_the_session_zone(monkeypatch):
    # libpq applies PGTZ after the startup options: the app sets the zone once more on every new connection.
    monkeypatch.setenv("PGTZ", "UTC")
    engine = build_engine(_pg_url())
    try:
        with engine.connect() as connection:
            assert connection.execute(text("SHOW timezone")).scalar() == SHOP_TZ.key
            connection.rollback()   # the zone is set outside the first transaction: a rollback keeps it
            assert connection.execute(text("SHOW timezone")).scalar() == SHOP_TZ.key
    finally:
        engine.dispose()


def test_verification_dates_written_before_and_after_the_switch_read_the_same_day(engine):
    table = Table("tz_probe", MetaData(), Column("id", Integer, primary_key=True),
                  Column("at", DateTime(timezone=True)), prefixes=["TEMPORARY"])
    with engine.connect() as connection:
        table.create(connection)
        connection.execute(table.insert(), [
            {"id": 1, "at": datetime(2026, 12, 8, 21, tzinfo=UTC)},    # «2026-12-09» прежней сессией (полночь UTC+3)
            {"id": 2, "at": datetime(2026, 12, 9)},                    # без пояса — полночь пояса цеха
            {"id": 3, "at": stored_day(date(2026, 12, 9))},            # новая запись — полдень цеха
            {"id": 4, "at": datetime(2027, 6, 30, 21, tzinfo=UTC)},    # «2027-07-01» прежней сессией, летом
        ])
        rows = dict(connection.execute(select(table.c.id, table.c.at)).all())
        utc = dict(connection.execute(select(table.c.id, func.timezone("UTC", table.c.at))).all())
        days = dict(connection.execute(select(table.c.id, func.date(func.timezone(SHOP_TZ.key, table.c.at)))).all())
    assert utc[2] == datetime(2026, 12, 8, 23) and utc[3] == datetime(2026, 12, 9, 11)
    assert rows[1] == datetime(2026, 12, 8, 22, tzinfo=SHOP_TZ)      # прежняя полночь — 22:00 накануне по Берлину
    assert days[1] == date(2026, 12, 8)                              # голая дата ошиблась бы на день…
    assert {key: due_day(value) for key, value in rows.items()} == {   # …чтение дня поверки — нет
        1: date(2026, 12, 9), 2: date(2026, 12, 9), 3: date(2026, 12, 9), 4: date(2027, 7, 1)}
    last_day, next_day = datetime(2026, 12, 9, 23, 30, tzinfo=SHOP_TZ), datetime(2026, 12, 10, 0, 30, tzinfo=SHOP_TZ)
    for key in (1, 2, 3):
        assert (validity_of(rows[key], last_day), validity_of(rows[key], next_day)) == ("soon", "expired")


@pytest.mark.parametrize("day", [date(2027, 3, 28), date(2027, 10, 31)], ids=str)
def test_the_three_stored_shapes_read_their_day_on_the_switch_days(engine, day):
    table = Table("tz_shapes", MetaData(), Column("id", Integer, primary_key=True),
                  Column("at", DateTime(timezone=True)), prefixes=["TEMPORARY"])
    shapes = {1: datetime.combine(day, datetime.min.time(), UTC) - timedelta(hours=3),   # полночь прежнего пояса
              2: datetime.combine(day, datetime.min.time(), SHOP_TZ),                    # полночь цеха
              3: stored_day(day)}                                                         # полдень цеха
    with engine.connect() as connection:
        table.create(connection)
        connection.execute(table.insert(), [{"id": key, "at": value} for key, value in shapes.items()])
        rows = dict(connection.execute(select(table.c.id, table.c.at)).all())
    assert {key: due_day(value) for key, value in rows.items()} == {1: day, 2: day, 3: day}
