"""Миграция 0243: ограничение автоматического вердикта КСВН пускает «годно» первого замера выше нормы в пределах U."""

import sqlite3

from alembic import command
from sqlalchemy import create_engine

from app.modules.production.infrastructure import VSWR_AUTO_VERDICT
from tests.migrations.seed_any_revision import seed
from tests.production.test_box_luhn_migration import _config

PARENT = "0242_techcard_partner_projects"
REVISION = "0243_vswr_one_measurement"


def _counts(db: sqlite3.Connection) -> dict[str, int]:
    tables = [row[0] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT IN ('alembic_version', 'sqlite_sequence')"
    )]
    return {table: db.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0] for table in tables}


def _table_sql(db: sqlite3.Connection) -> str:
    return db.execute("SELECT sql FROM sqlite_master WHERE name = 'production_vswr_measurements'").fetchone()[0]


def test_migration_widens_only_the_auto_verdict_check_and_keeps_every_row(tmp_path, monkeypatch):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "vswr-one-measurement.db"
    config = _config(path)
    command.upgrade(config, PARENT)
    engine = create_engine(f"sqlite+pysqlite:///{path.as_posix()}")
    try:
        seed(engine, rows=2)
    finally:
        engine.dispose()
    with sqlite3.connect(path) as db:
        before, old_sql = _counts(db), _table_sql(db)
    assert "uncertainty IS NOT NULL AND max_vswr <= norm_vswr_max + uncertainty" not in old_sql.split("repeat_of IS NOT NULL")[0]

    command.upgrade(config, REVISION)

    with sqlite3.connect(path) as db:
        assert _counts(db) == before
        new_sql = _table_sql(db)
    # The model and the migration state one rule: a first measurement may pass above the norm within its U.
    assert VSWR_AUTO_VERDICT in new_sql
    assert "verdict = 'border'" in new_sql   # rows stored «на границе» before 04.12.2026 stay valid

    command.downgrade(config, PARENT)
    with sqlite3.connect(path) as db:
        assert _counts(db) == before and VSWR_AUTO_VERDICT not in _table_sql(db)
    command.upgrade(config, REVISION)
