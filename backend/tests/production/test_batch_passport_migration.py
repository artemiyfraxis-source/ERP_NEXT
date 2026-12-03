"""0236_batch_passport_documents: архив паспортов на партию — ограничения, UNIQUE, запрет UPDATE, откат."""

import hashlib
import sqlite3
from uuid import uuid4

from alembic import command
from sqlalchemy import create_engine
import pytest

from tests.migrations.seed_any_revision import seed
from tests.production.test_box_luhn_migration import _config

PARENT = "0235_item_passport_basis"
REVISION = "0236_batch_passport_documents"
PDF = b"%PDF-1.3 batch passport"


@pytest.fixture()
def database(tmp_path, monkeypatch):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "batch-passports.db"
    config = _config(path)
    command.upgrade(config, PARENT)
    engine = create_engine(f"sqlite+pysqlite:///{path.as_posix()}")
    try:
        seed(engine, rows=2)
    finally:
        engine.dispose()
    command.upgrade(config, REVISION)
    return config, path


def _insert(db, *, basis="batch:abc", version=1, number="ПС.591К.3.КБ1.П1", quantity=3, first="FRX.591К.3.КБ1.1",
            pdf=PDF, task_id=None):
    task_id = task_id or db.execute("SELECT id FROM production_tasks LIMIT 1").fetchone()[0]
    db.execute(
        "INSERT INTO production_batch_passport_documents (id, task_id, number, basis_key, version, quantity, "
        "first_factory_number, last_factory_number, file_name, pdf, sha256, issued_at, issued_by) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (uuid4().hex, task_id, number, basis, version, quantity, first, "FRX.591К.3.КБ1.3", "Паспорт.pdf", pdf,
         hashlib.sha256(pdf).hexdigest(), "2026-12-03 10:00:00+03:00", "Контролёр"))


def test_the_archive_holds_issued_batch_passports_and_refuses_bad_or_changed_rows(database):
    _config_, path = database
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA foreign_keys = ON")
        _insert(db)
        _insert(db, basis="batch:def", version=2)
        for bad in ({"basis": "batch:abc", "version": 3}, {"basis": "batch:x", "version": 2},
                    {"basis": "sample:x", "version": 4}, {"basis": "batch:", "version": 5},
                    {"basis": "batch:y", "version": 0}, {"basis": "batch:z", "version": 6, "number": "ПЗ-1"},
                    {"basis": "batch:w", "version": 7, "quantity": 0}, {"basis": "batch:v", "version": 8, "first": "123"},
                    {"basis": "batch:u", "version": 9, "pdf": b""}, {"basis": "batch:t", "version": 10, "task_id": uuid4().hex}):
            with pytest.raises(sqlite3.IntegrityError):
                _insert(db, **bad)
        # Номер первой выдачи — один на задание: другое задание с тем же номером не выдаётся, со своим — выдаётся.
        other = db.execute("SELECT id FROM production_tasks ORDER BY id LIMIT 1 OFFSET 1").fetchone()[0]
        first_task = db.execute("SELECT task_id FROM production_batch_passport_documents LIMIT 1").fetchone()[0]
        assert other != first_task
        with pytest.raises(sqlite3.IntegrityError, match="number"):
            _insert(db, basis="batch:s", task_id=other)
        _insert(db, basis="batch:s", task_id=other, number="ПС.591К.3.КБ1.П2")
        db.commit()
        with pytest.raises(sqlite3.IntegrityError, match="не меняется"):
            db.execute("UPDATE production_batch_passport_documents SET issued_by = 'другой'")
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        for index in ("ix_production_batch_passport_documents_task_id", "uq_production_batch_passport_number"):
            assert db.execute("SELECT count(*) FROM sqlite_master WHERE type = 'index' AND name = ?",
                              (index,)).fetchone() == (1,)


def test_down_refuses_while_a_batch_passport_is_archived_and_up_down_up_works_when_empty(database):
    config, path = database
    with sqlite3.connect(path) as db:
        _insert(db)
        db.commit()
    with pytest.raises(RuntimeError, match="0236"):
        command.downgrade(config, PARENT)
    with sqlite3.connect(path) as db:
        db.execute("DELETE FROM production_batch_passport_documents")   # триггер запрещает только UPDATE
        db.commit()
    command.downgrade(config, PARENT)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM sqlite_master WHERE name = 'production_batch_passport_documents'"
                          ).fetchone() == (0,)
    command.upgrade(config, REVISION)
    with sqlite3.connect(path) as db:
        _insert(db)
