"""scripts/sqlite_to_postgres.py: время без пояса из SQLite читается по названному поясу, а не по угаданному."""

import argparse
import importlib.util
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import Column, DateTime

_spec = importlib.util.spec_from_file_location(
    "sqlite_to_postgres", Path(__file__).parents[3] / "scripts" / "sqlite_to_postgres.py")
sqlite_to_postgres = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sqlite_to_postgres)


def test_a_naive_moment_is_read_in_the_named_zone():
    aware, plain = Column("at", DateTime(timezone=True)), Column("at", DateTime())
    old = sqlite_to_postgres.converter(aware, ZoneInfo("Asia/Istanbul"))           # UTC+3
    assert old("2026-12-10 11:30:00").astimezone(UTC) == datetime(2026, 12, 10, 8, 30, tzinfo=UTC)
    new = sqlite_to_postgres.converter(aware, ZoneInfo("Europe/Berlin"))
    assert new("2026-12-10 11:30:00").astimezone(UTC) == datetime(2026, 12, 10, 10, 30, tzinfo=UTC)
    assert new("2026-12-10T11:30:00Z") == datetime(2026, 12, 10, 11, 30, tzinfo=UTC) and new(None) is None
    # Колонка без пояса хранит стенное время как есть.
    assert sqlite_to_postgres.converter(plain, ZoneInfo("Asia/Istanbul"))("2026-12-10 11:30:00") == datetime(2026, 12, 10, 11, 30)


def test_the_source_zone_is_required_and_checked(monkeypatch, capsys):
    with pytest.raises(argparse.ArgumentTypeError, match="имя пояса IANA"):
        sqlite_to_postgres.source_zone("Нет/Такого")
    monkeypatch.setattr("sys.argv", ["sqlite_to_postgres.py", "--sqlite", "real.db"])
    with pytest.raises(SystemExit):
        sqlite_to_postgres.main()
    assert "--source-zone" in capsys.readouterr().err
