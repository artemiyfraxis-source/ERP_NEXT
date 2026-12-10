"""Migration 0264: «Закрыть поставку…» — три столбца, CHECK «все или ни одного», у существующих поставок пусто, откат и повтор."""

import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine

from tests.migrations.seed_any_revision import seed

AFTER = "0264_warehouse_receipt_closed"


def _config(database_path: Path) -> Config:
    config = Config(Path(__file__).parents[2] / "alembic.ini")
    config.set_main_option("sqlalchemy.url", f"sqlite+pysqlite:///{database_path.as_posix()}")
    return config


BEFORE = ScriptDirectory.from_config(_config(Path("unused.db"))).get_revision(AFTER).down_revision
NEW = {"closed_at", "closed_by", "closed_reason"}


@pytest.fixture()
def database(tmp_path, monkeypatch):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "erp.db"
    command.upgrade(_config(path), BEFORE)
    engine = create_engine(f"sqlite+pysqlite:///{path.as_posix()}")
    try:
        seed(engine)
    finally:
        engine.dispose()
    return path


def _columns(connection) -> set[str]:
    return {row[1] for row in connection.execute("PRAGMA table_info(warehouse_receipts)")}


def _counts(connection) -> tuple[int, int]:
    return (connection.execute("SELECT count(*) FROM warehouse_receipts").fetchone()[0],
            connection.execute("SELECT count(*) FROM warehouse_lots").fetchone()[0])


def test_upgrade_keeps_every_row_open_and_the_check_holds(database):
    with sqlite3.connect(database) as connection:
        before = _counts(connection)
        assert not NEW & _columns(connection)
    command.upgrade(_config(database), AFTER)
    with sqlite3.connect(database) as connection:
        assert _counts(connection) == before
        assert NEW <= _columns(connection)
        assert connection.execute("SELECT count(*) FROM warehouse_receipts WHERE closed_at IS NOT NULL").fetchone()[0] == 0
        insert = ("INSERT INTO warehouse_receipts (id, version, warehouse, created_at, created_by, updated_at, "
                  "closed_at, closed_by, closed_reason) VALUES (?, 1, 'ЦАР', '2026-12-10', 'К', '2026-12-10', ?, ?, ?)")
        connection.execute(insert, ("a" * 32, "2026-12-10", "К", "Строка принята отдельно"))
        for values in ((None, "К", "причина"), ("2026-12-10", None, "причина"), ("2026-12-10", "К", None),
                       ("2026-12-10", "К", "  ")):
            with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
                connection.execute(insert, ("b" * 32, *values))


def test_downgrade_and_upgrade_again(database):
    command.upgrade(_config(database), AFTER)
    command.downgrade(_config(database), BEFORE)
    with sqlite3.connect(database) as connection:
        assert not NEW & _columns(connection)
    command.upgrade(_config(database), AFTER)
    with sqlite3.connect(database) as connection:
        assert NEW <= _columns(connection)
