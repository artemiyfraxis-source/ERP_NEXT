"""Migration 0265: «КБ снята с заказа» — пустая таблица, каждая проверка и частичный UNIQUE, откат и повтор."""

import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine

from tests.migrations.seed_any_revision import seed

AFTER = "0265_kit_exclusions"
TABLE = "techcard_kit_exclusions"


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
    engine = create_engine(f"sqlite+pysqlite:///{path.as_posix()}")
    try:
        seed(engine)
    finally:
        engine.dispose()
    return path


def _tables(connection) -> set[str]:
    return {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def _kitsets(connection) -> int:
    return connection.execute("SELECT count(*) FROM techcard_kitsets").fetchone()[0]


INSERT = (f"INSERT INTO {TABLE} (id, project_key, project, item_index, reason, excluded_by, excluded_at, restored_by, "
          "restored_at) VALUES (?, '663К.3', '663К.3', ?, ?, 'Технолог', ?, ?, ?)")


def _row(number: int, index="КБ4", reason="Снята заказчиком", at="2026-12-10 10:00:00.000000", by=None, back=None):
    return (f"{number:032x}", index, reason, at, by, back)


def test_upgrade_creates_an_empty_table_and_leaves_the_cards(database):
    with sqlite3.connect(database) as connection:
        cards = _kitsets(connection)
        assert TABLE not in _tables(connection)
    command.upgrade(_config(database), AFTER)
    with sqlite3.connect(database) as connection:
        assert TABLE in _tables(connection)
        assert connection.execute(f"SELECT count(*) FROM {TABLE}").fetchone()[0] == 0
        assert _kitsets(connection) == cards


@pytest.mark.parametrize("values", [
    _row(2, index=""),
    _row(2, index="  "),
    _row(2, index="kb4"),
    _row(2, reason=""),
    _row(2, reason="   "),
    _row(2, by="Технолог"),
    _row(2, back="2026-12-11 10:00:00.000000"),
    _row(2, by="Технолог", back="2026-12-09 10:00:00.000000"),
])
def test_every_check_refuses_a_bad_row(database, values):
    command.upgrade(_config(database), AFTER)
    with sqlite3.connect(database) as connection:
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            connection.execute(INSERT, values)


@pytest.mark.parametrize("column", ["project_key", "project", "item_index", "reason", "excluded_by", "excluded_at"])
def test_required_columns_are_not_null(database, column):
    command.upgrade(_config(database), AFTER)
    with sqlite3.connect(database) as connection:
        connection.execute(INSERT, _row(1))
        with pytest.raises(sqlite3.IntegrityError, match="NOT NULL"):
            connection.execute(f"UPDATE {TABLE} SET {column} = NULL")


def test_one_live_exclusion_per_kb_and_history_stays_as_rows(database):
    command.upgrade(_config(database), AFTER)
    with sqlite3.connect(database) as connection:
        connection.execute(INSERT, _row(1))
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            connection.execute(INSERT, _row(2))
        connection.execute(INSERT, _row(3, index="КБ3"))  # another КБ of the project
        connection.execute(
            f"UPDATE {TABLE} SET restored_by = 'Технолог', restored_at = '2026-12-11 10:00:00.000000' WHERE id = ?",
            (f"{1:032x}",),
        )
        connection.execute(INSERT, _row(4, at="2026-12-12 10:00:00.000000"))  # excluded again: a new row
        connection.execute(  # a restored row and the live one coexist
            INSERT, _row(5, by="Технолог", back="2026-12-11 12:00:00.000000"),
        )
        live = connection.execute(f"SELECT count(*) FROM {TABLE} WHERE restored_at IS NULL AND item_index = 'КБ4'")
        assert live.fetchone()[0] == 1
        assert connection.execute(f"SELECT count(*) FROM {TABLE}").fetchone()[0] == 4


def test_postgresql_refuses_a_lower_case_cyrillic_index():
    """SQLite's UPPER folds ASCII only, so «кб4» passes the CHECK there; PostgreSQL folds Cyrillic and refuses it.
    Opt-in like the other PostgreSQL tests: loopback database erp_stock_test, an isolated schema dropped afterwards."""
    import os
    from uuid import uuid4

    from sqlalchemy import text
    from sqlalchemy.engine import make_url
    from sqlalchemy.exc import IntegrityError
    from sqlalchemy.pool import NullPool
    from sqlalchemy.schema import CreateSchema, DropSchema

    from app.modules.techcards.kitset_infrastructure import KitExclusionRow

    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        pytest.skip("ERP_TEST_POSTGRES_URL is not set (PostgreSQL CHECK not verified)")
    url = make_url(raw)
    if url.host not in {"localhost", "127.0.0.1", "::1"} or url.database != "erp_stock_test":
        pytest.fail("PostgreSQL tests require loopback database erp_stock_test")
    url = url.set(drivername="postgresql+psycopg")
    schema = f"erp_kit_exclusions_{uuid4().hex}"
    admin = create_engine(url, poolclass=NullPool)
    engine = create_engine(url, poolclass=NullPool, connect_args={"options": f"-csearch_path={schema}"})
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))
    try:
        KitExclusionRow.__table__.create(engine)
        insert = text(f"INSERT INTO {TABLE} (id, project_key, project, item_index, reason, excluded_by, excluded_at) "
                      "VALUES (:id, '663К.3', '663К.3', :index, 'Снята', 'Т', now())")
        with engine.begin() as connection:
            connection.execute(insert, {"id": uuid4(), "index": "КБ4"})
        with pytest.raises(IntegrityError, match="ck_techcard_kit_exclusions_index"):
            with engine.begin() as connection:
                connection.execute(insert, {"id": uuid4(), "index": "кб4"})
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


def test_seeder_fills_the_new_table_for_the_next_migration(tmp_path, monkeypatch):
    """CI seeds head-1 before the next migration: the table must take the seeder's rows under its checks."""
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "head.db"
    command.upgrade(_config(path), AFTER)
    engine = create_engine(f"sqlite+pysqlite:///{path.as_posix()}")
    try:
        seed(engine)
    finally:
        engine.dispose()
    with sqlite3.connect(path) as connection:
        assert connection.execute(f"SELECT count(*) FROM {TABLE}").fetchone()[0] > 0


def test_downgrade_drops_the_table_and_upgrade_again(database):
    command.upgrade(_config(database), AFTER)
    with sqlite3.connect(database) as connection:
        connection.execute(INSERT, _row(1))
    command.downgrade(_config(database), BEFORE)
    with sqlite3.connect(database) as connection:
        assert TABLE not in _tables(connection)
    command.upgrade(_config(database), AFTER)
    with sqlite3.connect(database) as connection:
        assert TABLE in _tables(connection)
        assert connection.execute(f"SELECT count(*) FROM {TABLE}").fetchone()[0] == 0
