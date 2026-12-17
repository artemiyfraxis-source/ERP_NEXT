"""Migration 0267: двусторонняя печать документов — прежние задания остаются как печатались (двусторонние только
паспорта), паспорт без duplex невозможен, откат убирает колонку."""

import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

AFTER = "0267_document_print_duplex"
JOBS = "warehouse_document_print_jobs"


def _config(database_path: Path) -> Config:
    config = Config(Path(__file__).parents[2] / "alembic.ini")
    config.set_main_option("sqlalchemy.url", f"sqlite+pysqlite:///{database_path.as_posix()}")
    return config


BEFORE = ScriptDirectory.from_config(_config(Path("unused.db"))).get_revision(AFTER).down_revision

INSERT = (f"INSERT INTO {JOBS} (id, created_at, created_by, title, source, pdf, sha256, pages, copies, target_machine_id, "
          "target_printer, status, error, color) VALUES (?, '2026-12-17 10:00:00', 'Склад', 'Док.pdf', ?, x'25504446', ?, "
          "?, 1, 'pc-1', 'МФУ', 'pending', '', 1)")


def _job(connection, number: int, source: str, pages: int) -> None:
    connection.execute(INSERT, (f"{number:032x}", source, "a" * 64, pages))


@pytest.fixture()
def database(tmp_path, monkeypatch):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "erp.db"
    command.upgrade(_config(path), BEFORE)
    with sqlite3.connect(path) as connection:
        for number, (source, pages) in enumerate([("upload", 3), ("upload", 1), ("scan", 2), ("passport", 2), ("test", 1)], 1):
            _job(connection, number, source, pages)
    return path


def _duplex(connection) -> dict:
    return {row[0]: row[1] for row in connection.execute(f"SELECT source || id, duplex FROM {JOBS}")}


def test_old_jobs_stay_as_they_were_printed_and_only_passports_are_duplex(database):
    command.upgrade(_config(database), AFTER)
    with sqlite3.connect(database) as connection:
        rows = connection.execute(f"SELECT source, duplex FROM {JOBS} ORDER BY id").fetchall()
    assert rows == [("upload", 0), ("upload", 0), ("scan", 0), ("passport", 1), ("test", 0)]


def test_a_passport_cannot_be_simplex_and_a_plain_job_can_be_either(database):
    command.upgrade(_config(database), AFTER)
    with sqlite3.connect(database) as connection:
        insert = INSERT.replace("status, error, color)", "status, error, color, duplex)").replace("'pending', '', 1)", "'pending', '', 1, ?)")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(insert, (f"{10:032x}", "passport", "b" * 64, 1, 0))
        connection.execute(insert, (f"{11:032x}", "passport", "b" * 64, 1, 1))
        connection.execute(insert, (f"{12:032x}", "upload", "b" * 64, 1, 0))
        connection.execute(insert, (f"{13:032x}", "upload", "b" * 64, 4, 1))


def test_downgrade_drops_the_column_and_upgrade_again_restores_the_passports(database):
    command.upgrade(_config(database), AFTER)
    command.downgrade(_config(database), BEFORE)
    with sqlite3.connect(database) as connection:
        assert "duplex" not in [row[1] for row in connection.execute(f"PRAGMA table_info({JOBS})")]
        assert connection.execute(f"SELECT count(*) FROM {JOBS}").fetchone()[0] == 5
    command.upgrade(_config(database), AFTER)
    with sqlite3.connect(database) as connection:
        assert connection.execute(f"SELECT count(*) FROM {JOBS} WHERE duplex").fetchone()[0] == 1
