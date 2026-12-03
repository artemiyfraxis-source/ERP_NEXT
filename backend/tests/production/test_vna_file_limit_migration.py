"""Миграция 0234: файл замера КСВН и трасса сеанса ВАЦ — до 6 МиБ; откат возвращает схему 0233 один в один и отказывает,
если уже записан файл больше 2 МиБ."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from app.modules.production.vna_sessions import ARTIFACT_LIMIT
from app.modules.production.vswr import VSWR_FILE_LIMIT

BACKEND = Path(__file__).resolve().parents[2]
BEFORE, AFTER = "0233_finished_stock_lots", "0234_vna_file_limit"
TABLES = ("production_vswr_measurements", "production_vna_artifacts")


def _config(path: Path) -> Config:
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", f"sqlite+pysqlite:///{path.as_posix()}")
    return config


def _schema(path: Path) -> dict[str, str]:
    with sqlite3.connect(path) as db:
        return {name: db.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone()[0]
                for name in TABLES}


def test_limit_is_six_mib_in_code_and_schema_and_downgrade_restores_0233(tmp_path, monkeypatch):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "erp.db"
    command.upgrade(_config(path), BEFORE)
    before = _schema(path)
    assert all("BETWEEN 1 AND 2097152" in sql for sql in before.values())
    command.upgrade(_config(path), AFTER)
    after = _schema(path)
    assert ARTIFACT_LIMIT == VSWR_FILE_LIMIT == 6291456
    assert all("BETWEEN 1 AND 6291456" in sql and "2097152" not in sql for sql in after.values())
    with sqlite3.connect(path) as db:  # 4,5 МБ — развёртка ~20001 точки на четырёх трассах — теперь помещается
        db.execute("PRAGMA foreign_keys = OFF")
        db.execute("SELECT length(?) BETWEEN 1 AND 6291456", (b"x" * 4_500_000,)).fetchone()
    command.downgrade(_config(path), BEFORE)
    assert _schema(path) == before


def test_downgrade_refuses_when_a_file_over_two_mib_is_stored(tmp_path, monkeypatch):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "erp.db"
    command.upgrade(_config(path), AFTER)
    with sqlite3.connect(path) as db:
        columns = [row[1] for row in db.execute("PRAGMA table_info(production_vna_artifacts)")]
        db.execute("PRAGMA foreign_keys = OFF")
        db.execute("PRAGMA ignore_check_constraints = ON")
        _insert_minimal(db, columns, b"x" * (3 * 1024 * 1024))
    with pytest.raises(RuntimeError, match="больше 2 МиБ"):
        command.downgrade(_config(path), BEFORE)


def _insert_minimal(db: sqlite3.Connection, columns: list[str], content: bytes) -> None:
    """Строка артефакта в обход прочих ограничений: проверяется только отказ отката по размеру."""
    info = {row[1]: row for row in db.execute("PRAGMA table_info(production_vna_artifacts)")}
    values = []
    for name in columns:
        if name == "content":
            values.append(content)
        elif name == "id":
            values.append("00000000000000000000000000000001")
        else:
            values.append(0 if "INT" in str(info[name][2]).upper() or "NUM" in str(info[name][2]).upper() else "x")
    db.execute(f"INSERT INTO production_vna_artifacts ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})", values)
