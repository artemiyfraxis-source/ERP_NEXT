"""Миграция 0258: причина повторного измерения КСВН (СТО ФРАК-002 п. 12.4.1) — старые строки как есть, новые с причиной."""

import sqlite3
import uuid

import pytest
from alembic import command
from sqlalchemy import create_engine

from app.modules.production.infrastructure import VSWR_REMEASURE_REQUIRED, VSWR_REMEASURE_TEXT
from tests.migrations.seed_any_revision import seed
from tests.production.test_box_luhn_migration import _config

PARENT = "0256_dia_records"
REVISION = "0258_vswr_remeasure_reason"
TABLE = "production_vswr_measurements"


def _counts(db: sqlite3.Connection) -> dict[str, int]:
    tables = [row[0] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT IN ('alembic_version', 'sqlite_sequence')"
    )]
    return {table: db.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0] for table in tables}


def _table_sql(db: sqlite3.Connection) -> str:
    return db.execute(f"SELECT sql FROM sqlite_master WHERE name = '{TABLE}'").fetchone()[0]


def _copy_as_attempt(db: sqlite3.Connection, attempt: int, **values) -> None:
    """A copy of the first measurement as a later attempt of the same item (a re-measure)."""
    columns = [row[1] for row in db.execute(f"PRAGMA table_info({TABLE})")]
    source = dict(zip(columns, db.execute(f"SELECT * FROM {TABLE} ORDER BY attempt LIMIT 1").fetchone()))
    # An incomplete «fail» by the rule: valid under every other check, so only the reason rule decides.
    source.update(id=uuid.uuid4().hex, attempt=attempt, evidence_key=uuid.uuid4().hex * 2, verdict_manual=0, repeat_of=None,
                  repeat_set=None, verdict="fail", complete=0, port_mapping='{"1": "A"}', required_ends='["A"]',
                  end_results="[]", **values)
    db.execute(f"INSERT INTO {TABLE} ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})",
               [source[column] for column in columns])


def test_migration_keeps_old_re_measures_and_requires_the_reason_from_now_on(tmp_path, monkeypatch):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "vswr-remeasure.db"
    config = _config(path)
    command.upgrade(config, PARENT)
    engine = create_engine(f"sqlite+pysqlite:///{path.as_posix()}")
    try:
        seed(engine, rows=2)
    finally:
        engine.dispose()
    with sqlite3.connect(path) as db:
        if not db.execute(f"SELECT count(*) FROM {TABLE}").fetchone()[0]:
            pytest.skip("the seeder made no VSWR measurement at this revision")
        _copy_as_attempt(db, 2)   # a re-measure recorded before 0258: no reason, never gets one
        db.commit()
        before = _counts(db)
        old_re_measures = db.execute(f"SELECT count(*) FROM {TABLE} WHERE attempt > 1").fetchone()[0]
    assert old_re_measures >= 1

    command.upgrade(config, REVISION)

    with sqlite3.connect(path) as db:
        assert _counts(db) == before
        sql = _table_sql(db)
        assert VSWR_REMEASURE_TEXT in sql and VSWR_REMEASURE_REQUIRED in sql   # the model and the migration state one rule
        assert db.execute(f"SELECT count(*) FROM {TABLE} WHERE attempt > 1 AND remeasure_reason IS NULL").fetchone()[0] == old_re_measures
        with pytest.raises(sqlite3.IntegrityError, match="ck_production_vswr_remeasure_reason"):
            _copy_as_attempt(db, 3)
        db.rollback()
        with pytest.raises(sqlite3.IntegrityError, match="ck_production_vswr_remeasure_reason_text"):
            _copy_as_attempt(db, 3, remeasure_reason=" с пробелом")
        db.rollback()
        _copy_as_attempt(db, 3, remeasure_reason="момент затяжки не соответствует")
        db.commit()

    with pytest.raises(RuntimeError, match="12.4.1"):   # a stored reason is never dropped by a downgrade
        command.downgrade(config, PARENT)
    with sqlite3.connect(path) as db:
        db.execute(f"DELETE FROM {TABLE} WHERE attempt = 3")
        db.commit()
    command.downgrade(config, PARENT)
    with sqlite3.connect(path) as db:
        assert _counts(db) == before and "remeasure_reason" not in _table_sql(db)
    command.upgrade(config, REVISION)
