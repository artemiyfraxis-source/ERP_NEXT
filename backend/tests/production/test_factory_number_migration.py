"""0222_production_serial_factory_number: заводской номер FRX.<проект>.<изделие>.<k> на изделии (владелец 27.11.2026)."""

import sqlite3
from uuid import uuid4

from alembic import command
from sqlalchemy import create_engine
import pytest

from tests.migrations.seed_any_revision import seed
from tests.production.test_box_luhn_migration import _config

PARENT = "0221_vna_calibration_only_check"
REVISION = "0222_production_serial_factory_number"


def _rows(db):
    return db.execute("SELECT id, serial_number, task_id, position, status FROM production_serials ORDER BY id").fetchall()


@pytest.fixture()
def database(tmp_path, monkeypatch):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "serials.db"
    config = _config(path)
    command.upgrade(config, PARENT)
    engine = create_engine(f"sqlite+pysqlite:///{path.as_posix()}")
    try:
        seed(engine, rows=3)
    finally:
        engine.dispose()
    with sqlite3.connect(path) as db:
        before = _rows(db)
    assert before
    command.upgrade(config, REVISION)
    return config, path, before


def _number(db, row_id, k, product, number):
    db.execute("UPDATE production_serials SET item_serial = ?, product_designation = ?, factory_number = ? WHERE id = ?",
               (k, product, number, row_id))


def _serial(db, position):
    task = db.execute("SELECT task_id FROM production_serials LIMIT 1").fetchone()[0]
    row_id = uuid4().hex
    db.execute("INSERT INTO production_serials (id, serial_number, task_id, position, status) VALUES (?, ?, ?, ?, ?)",
               (row_id, f"ПЗ-9999-{position:04d}", task, 100 + position, "Изготовлено"))
    return row_id


def test_existing_serials_survive_with_empty_factory_numbers(database):
    _config_, path, before = database
    with sqlite3.connect(path) as db:
        assert _rows(db) == before
        assert db.execute("SELECT count(*) FROM production_serials WHERE item_serial IS NOT NULL "
                          "OR product_designation IS NOT NULL OR factory_number IS NOT NULL").fetchone() == (0,)
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


@pytest.mark.parametrize(("k", "product", "number"), [
    (3, "КБ1", "FRX.831К.КБ1.3"),
    (7, "34.226", "FRX.831К.34.226.7"),
    (12, "120907/AA", "FRX.708К.4.120907/AA.12"),
    (1, "A-1", "FRX.1.A-1.1"),
])
def test_both_designation_forms_are_accepted(database, k, product, number):
    _config_, path, _before = database
    with sqlite3.connect(path) as db:
        _number(db, _serial(db, 1), k, product, number)
