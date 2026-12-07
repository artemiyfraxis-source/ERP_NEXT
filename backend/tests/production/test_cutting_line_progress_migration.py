"""0245 is additive: line progress of a combined group member; constraints hold outside the application."""

import sqlite3
from uuid import uuid4

import pytest
from alembic import command

from tests.production.test_box_luhn_migration import _config
from tests.production.test_cutting_groups_migration import _group

BEFORE = "0244_agent_printer_connected"
AFTER = "0245_cutting_line_progress"


def test_line_progress_migration_up_down_and_constraints(tmp_path):
    path = tmp_path / "progress.db"
    config = _config(path)
    command.upgrade(config, BEFORE)
    with sqlite3.connect(path) as db:
        group = _group(db)
        before = db.execute("SELECT * FROM production_cutting_groups").fetchall()
    command.upgrade(config, AFTER)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT * FROM production_cutting_groups").fetchall() == before
        member = uuid4().hex
        db.execute("INSERT INTO production_cutting_line_progress VALUES (?, '1:1', 3, '2026-12-07 10:00:00')", (member,))
        with pytest.raises(sqlite3.IntegrityError):  # one row per member and line
            db.execute("INSERT INTO production_cutting_line_progress VALUES (?, '1:1', 4, '2026-12-07 10:00:00')",
                       (member,))
        with pytest.raises(sqlite3.IntegrityError):  # never below zero
            db.execute("INSERT INTO production_cutting_line_progress VALUES (?, '1:2', -1, '2026-12-07 10:00:00')",
                       (member,))
    with pytest.raises(RuntimeError, match="history"):
        command.downgrade(config, BEFORE)
    with sqlite3.connect(path) as db:
        db.execute("DELETE FROM production_cutting_line_progress")
    command.downgrade(config, BEFORE)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT name FROM sqlite_master WHERE name = 'production_cutting_line_progress'").fetchone() is None
        assert db.execute("SELECT * FROM production_cutting_groups").fetchall() == before
    command.upgrade(config, AFTER)
    assert group
