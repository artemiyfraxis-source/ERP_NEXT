"""Миграция 0242: таблица связей проектов с ERP партнёра создаётся пустой, держит ограничения и уходит при откате."""

import sqlite3

import pytest
from alembic import command
from sqlalchemy import create_engine

from tests.migrations.seed_any_revision import seed
from tests.production.test_box_luhn_migration import _config

PARENT = "0241_instrument_number_history"
REVISION = "0242_techcard_partner_projects"
TABLE = "techcard_partner_projects"
STATE_TABLE = "techcard_partner_feed_state"

_ROW = (
    "INSERT INTO techcard_partner_projects (id, project_key, partner_number, version, stage, invoiced_at, paid_at, "
    "last_seen_at, missing_polls, missing_since, adopted_at, last_applied_version, our_project_key, created_at, updated_at) "
    "VALUES (?, ?, ?, ?, '', '2026-11-20', NULL, '2026-12-04 10:00:00', ?, ?, ?, ?, ?, "
    "'2026-12-04 10:00:00', '2026-12-04 10:00:00')"
)


def _counts(db: sqlite3.Connection) -> dict[str, int]:
    tables = [row[0] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT IN ('alembic_version', 'sqlite_sequence')"
    )]
    return {table: db.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0] for table in tables}


def test_migration_creates_the_empty_table_with_its_checks_and_drops_only_it(tmp_path, monkeypatch):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "partner-projects.db"
    config = _config(path)
    command.upgrade(config, PARENT)
    engine = create_engine(f"sqlite+pysqlite:///{path.as_posix()}")
    try:
        seed(engine, rows=2)
    finally:
        engine.dispose()
    with sqlite3.connect(path) as db:
        before = _counts(db)

    command.upgrade(config, REVISION)

    with sqlite3.connect(path) as db:
        after = _counts(db)
        assert after.pop(TABLE) == 0
        assert after.pop(STATE_TABLE) == 0
        assert after == before
        db.execute(_ROW, ("a1", "708К.1", "708К.", "hash-1", 0, None, None, None, None))
        db.execute(_ROW, ("a2", "591К.3", "591К.3", "hash-2", 3, "2026-12-04 09:00:00", "2026-12-01 10:00:00", "hash-2", "591К.3"))
        assert db.execute(f"SELECT missing_polls, stage FROM {TABLE} WHERE id = 'a1'").fetchone() == (0, "")
        for values in (
            ("b1", "708К.1", "708К.1", "hash-3", 0, None, None, None, None),  # второй строки на проект нет
            ("b2", "100К.1", "100К.1", "hash-3", -1, "2026-12-04 09:00:00", None, None, None),
            ("b3", "100К.1", "100К.1", "hash-3", 1, None, None, None, None),
            ("b4", "100К.1", "100К.1", "hash-3", 0, "2026-12-04 09:00:00", None, None, None),
            ("b5", "100К.1", "100К.1", "hash-3", 0, None, None, "hash-3", None),
            ("b6", "", "100К.1", "hash-3", 0, None, None, None, None),
            ("b7", "100К.1", "", "hash-3", 0, None, None, None, None),
            ("b8", "100К.1", "100К.1", "", 0, None, None, None, None),
            ("b9", "100К.1", "100К.1", "hash-3", 0, None, "2026-12-01 10:00:00", None, None),  # на ведении — без нашего проекта нельзя
            ("b10", "100К.1", "100К.1", "hash-3", 0, None, None, None, "591К.3"),  # наш проект уже привязан
        ):
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(_ROW, values)
        for statement in (
            f"UPDATE {TABLE} SET project_key = NULL WHERE id = 'a1'",
            f"UPDATE {TABLE} SET last_seen_at = NULL WHERE id = 'a1'",
            f"UPDATE {TABLE} SET missing_polls = 0 WHERE id = 'a2'",
            f"UPDATE {TABLE} SET adopted_at = NULL WHERE id = 'a2'",
        ):
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(statement)

        db.execute(f"INSERT INTO {STATE_TABLE} (id) VALUES (1)")
        assert db.execute(
            f"SELECT previous_size, last_poll_at, last_status, last_nonempty_at FROM {STATE_TABLE}"
        ).fetchone() == (0, None, "", None)
        for statement in (
            f"INSERT INTO {STATE_TABLE} (id) VALUES (2)",  # строка состояния одна
            f"INSERT INTO {STATE_TABLE} (id) VALUES (1)",
            f"UPDATE {STATE_TABLE} SET previous_size = -1",
            f"UPDATE {STATE_TABLE} SET previous_size = NULL",
            f"UPDATE {STATE_TABLE} SET last_status = NULL",
        ):
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(statement)

    command.downgrade(config, PARENT)

    with sqlite3.connect(path) as db:
        assert _counts(db) == before
