"""Migration 0249: the handout table «Получил» — its constraints, no backfill, and the downgrade that refuses to lose
recorded receivers."""

import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

AFTER = "0249_fulfillment_handouts"


def _config(database_path: Path) -> Config:
    config = Config(Path(__file__).parents[2] / "alembic.ini")
    config.set_main_option("sqlalchemy.url", f"sqlite+pysqlite:///{database_path.as_posix()}")
    return config


BEFORE = ScriptDirectory.from_config(_config(Path("unused.db"))).get_revision(AFTER).down_revision


@pytest.fixture()
def database(tmp_path, monkeypatch):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "erp.db"
    command.upgrade(_config(path), BEFORE)
    return path


def _connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def _request(connection, request_id: str, number: str, status: str = "КБ Выдана") -> None:
    connection.execute(
        "INSERT INTO fulfillment_requests (id, number, source_idempotency_key, source_fingerprint, version, created_at,"
        " requester, purpose, status, kind) VALUES (?, ?, ?, 'f', 1, '2026-12-01 09:00:00', 'Мастер',"
        " '715К.3 · КБ1 · Жгут', ?, 'main')",
        (request_id, number, f"key-{request_id}", status),
    )


def _handout(connection, handout_id: str, request_id: str, seq: int, kind: str = "whole", pieces=None,
             receiver: str = "Иванов", staff: str | None = None, issued_by: str = "Кладовщик") -> None:
    connection.execute(
        "INSERT INTO fulfillment_handouts (id, request_id, seq, kind, pieces, issued_at, issued_by, receiver_name,"
        " receiver_staff_id) VALUES (?, ?, ?, ?, ?, '2026-12-08 10:00:00', ?, ?, ?)",
        (handout_id, request_id, seq, kind, pieces, issued_by, receiver, staff),
    )


def _tables(connection) -> set[str]:
    return {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def test_upgrade_adds_an_empty_table_whose_constraints_hold(database):
    with _connect(database) as connection:
        _request(connection, "r1", "REQ.26.0000001")

    command.upgrade(_config(database), AFTER)

    with _connect(database) as connection:
        assert connection.execute("SELECT COUNT(*) FROM fulfillment_handouts").fetchone() == (0,)  # no backfill
        _handout(connection, "h1", "r1", 1, staff="5a0f2b8e1c3d4e5f8a9b0c1d2e3f4a5b")
        _handout(connection, "h2", "r1", 2, kind="portion", pieces=3)
        _handout(connection, "h3", "r1", 3, kind="picked")
        _handout(connection, "h4", "r1", 4, kind="extra")
        for statement in (
            lambda: _handout(connection, "x1", "r1", 1),  # UNIQUE(request_id, seq)
            lambda: _handout(connection, "x2", "r1", 5, kind="return"),  # unknown kind
            lambda: _handout(connection, "x3", "r1", 5, kind="portion"),  # a portion without pieces
            lambda: _handout(connection, "x4", "r1", 5, kind="portion", pieces=0),
            lambda: _handout(connection, "x5", "r1", 5, kind="whole", pieces=1),  # pieces on a whole handout
            lambda: _handout(connection, "x6", "r1", 5, receiver="   "),  # blank receiver
            lambda: _handout(connection, "x7", "r1", 5, issued_by=" "),  # blank issuer
            lambda: _handout(connection, "x8", "r1", 0),  # seq from 1
            lambda: _handout(connection, "x9", "missing", 1),  # FK to the request
        ):
            with pytest.raises(sqlite3.IntegrityError):
                statement()
        connection.execute("DELETE FROM fulfillment_requests WHERE id = 'r1'")  # ON DELETE CASCADE
        assert connection.execute("SELECT COUNT(*) FROM fulfillment_handouts").fetchone() == (0,)


def test_downgrade_refuses_while_handouts_exist_then_drops_the_table(database):
    command.upgrade(_config(database), AFTER)
    with _connect(database) as connection:
        _request(connection, "r1", "REQ.26.0000001")
        _handout(connection, "h1", "r1", 1)

    with pytest.raises(RuntimeError, match="Откат 0249 невозможен"):
        command.downgrade(_config(database), BEFORE)

    with _connect(database) as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (AFTER,)
        connection.execute("DELETE FROM fulfillment_handouts")
    command.downgrade(_config(database), BEFORE)
    with _connect(database) as connection:
        assert "fulfillment_handouts" not in _tables(connection)
        assert connection.execute("SELECT COUNT(*) FROM fulfillment_requests").fetchone() == (1,)
