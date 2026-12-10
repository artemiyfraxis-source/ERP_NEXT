"""Migration 0263: «Выполнено» с недостачей и сдача после доработки — столбцы, CHECK, нулевая недостача у всех строк,
откат и повтор."""

import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine

from tests.migrations.seed_any_revision import seed

AFTER = "0263_production_short_and_rework"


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


def _counts(connection) -> tuple[int, int]:
    return (connection.execute("SELECT count(*) FROM production_tasks").fetchone()[0],
            connection.execute("SELECT count(*) FROM production_outputs").fetchone()[0])


def _columns(connection, table: str) -> set[str]:
    return {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}


def test_upgrade_keeps_every_row_with_no_shortfall_and_the_checks_hold(database):
    with sqlite3.connect(database) as connection:
        before = _counts(connection)
        done = connection.execute("SELECT id, quantity FROM production_tasks WHERE quantity >= 2 LIMIT 1").fetchone()
        running = connection.execute("SELECT id FROM production_tasks WHERE id <> ? LIMIT 1", (done[0],)).fetchone()
        connection.execute("UPDATE production_tasks SET status = 'Выполнено', finished_at = '2026-12-01 10:00:00', "
                           "finished_by = 'Мастер', finish_basis = 'stages' WHERE id = ?", (done[0],))
        connection.execute("UPDATE production_tasks SET status = 'Запущено', finished_at = NULL, finished_by = NULL, "
                           "finish_basis = NULL WHERE id = ?", (running[0],))
        assert connection.execute("SELECT count(*) FROM production_outputs").fetchone()[0] > 0

    command.upgrade(_config(database), AFTER)

    with sqlite3.connect(database) as connection:
        assert _counts(connection) == before
        assert connection.execute("SELECT count(*) FROM production_tasks WHERE finished_short <> 0").fetchone() == (0,)
        assert connection.execute(
            "SELECT count(*) FROM production_outputs WHERE rework_of_defect_id IS NOT NULL").fetchone() == (0,)
        connection.execute("UPDATE production_tasks SET finished_short = 1 WHERE id = ?", (done[0],))
        for change, task_id in (("finished_short = 1", running[0]), (f"finished_short = {done[1] + 1}", done[0]),
                                ("finished_short = -1", done[0])):
            with pytest.raises(sqlite3.IntegrityError, match="ck_production_tasks_finished_short"):
                connection.execute(f"UPDATE production_tasks SET {change} WHERE id = ?", (task_id,))
        output, defect = connection.execute(
            "SELECT o.id, d.id FROM production_outputs o, production_defects d LIMIT 1").fetchone()
        with pytest.raises(sqlite3.IntegrityError, match="ck_production_outputs_rework"):
            connection.execute("UPDATE production_outputs SET rework_of_defect_id = ?, defect_quantity = 1, "
                               "session_id = NULL WHERE id = ?", (defect, output))


def test_downgrade_drops_the_columns_and_upgrade_again_restores_them(database):
    with sqlite3.connect(database) as connection:
        before = _counts(connection)
    config = _config(database)
    command.upgrade(config, AFTER)
    command.downgrade(config, BEFORE)
    with sqlite3.connect(database) as connection:
        assert _counts(connection) == before
        assert "finished_short" not in _columns(connection, "production_tasks")
        assert "rework_of_defect_id" not in _columns(connection, "production_outputs")
    command.upgrade(config, AFTER)
    with sqlite3.connect(database) as connection:
        assert _counts(connection) == before
        assert "finished_short" in _columns(connection, "production_tasks")
