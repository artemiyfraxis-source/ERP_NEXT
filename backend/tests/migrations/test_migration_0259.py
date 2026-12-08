"""Migration 0259: the misreceipt → finished goods link tables, the additive UNIQUE keys that carry their composite
foreign keys, and a downgrade that refuses to lose recorded conversions."""

import sqlite3
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

AFTER = "0259_misreceipt_to_finished"
TABLES = ("finished_goods_misreceipts", "finished_goods_misreceipt_lots")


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


def _uniques(path: Path, table: str) -> set[tuple[str, ...]]:
    engine = sa.create_engine(f"sqlite+pysqlite:///{path.as_posix()}")
    try:
        return {tuple(item["column_names"]) for item in sa.inspect(engine).get_unique_constraints(table)}
    finally:
        engine.dispose()


def _tables(path: Path) -> set[str]:
    with sqlite3.connect(path) as connection:
        return {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def test_upgrade_adds_empty_link_tables_and_the_keys_their_foreign_keys_need(database):
    before = {table: _uniques(database, table) for table in ("finished_goods_acts", "warehouse_writeoffs")}
    command.upgrade(_config(database), AFTER)
    assert set(TABLES) <= _tables(database)
    assert _uniques(database, "finished_goods_acts") == before["finished_goods_acts"] | {("id", "quantity")}
    assert _uniques(database, "warehouse_writeoffs") == before["warehouse_writeoffs"] | {("id", "lot_id", "quantity")}
    with sqlite3.connect(database) as connection:
        assert all(connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0 for table in TABLES)


def test_downgrade_refuses_while_a_conversion_exists_and_is_clean_when_empty(database):
    command.upgrade(_config(database), AFTER)
    with sqlite3.connect(database) as connection:  # keys off: only the downgrade guard is under test here
        connection.execute(
            "INSERT INTO finished_goods_misreceipts (id, version, finished_good_id, act_id, article, quantity, reason,"
            " fingerprint, actor, actor_id, created_at) VALUES ('m1', 1, 'g1', 'a1', 'A', 5, 'r', 'f', 'Кладовщик',"
            " 'u1', '2026-12-08 10:00:00')")
    with pytest.raises(RuntimeError, match="Откат 0259 невозможен"):
        command.downgrade(_config(database), BEFORE)
    assert set(TABLES) <= _tables(database)
    with sqlite3.connect(database) as connection:
        connection.execute("DELETE FROM finished_goods_misreceipts")
    command.downgrade(_config(database), BEFORE)
    assert not set(TABLES) & _tables(database)
    assert ("id", "quantity") not in _uniques(database, "finished_goods_acts")
    assert ("id", "lot_id", "quantity") not in _uniques(database, "warehouse_writeoffs")
    command.upgrade(_config(database), AFTER)
    assert set(TABLES) <= _tables(database)
