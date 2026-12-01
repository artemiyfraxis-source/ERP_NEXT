"""0226_production_passport_documents: архив выданных паспортов качества (решение 27.11.2026 «PDF-архив + бумага»)."""

import hashlib
import sqlite3
from uuid import uuid4

from alembic import command
from sqlalchemy import create_engine
import pytest

from tests.migrations.seed_any_revision import seed
from tests.production.test_box_luhn_migration import _config

PARENT = "0222_production_serial_factory_number"
REVISION = "0226_production_passport_documents"
PDF = b"%PDF-1.3 passport"


@pytest.fixture()
def database(tmp_path, monkeypatch):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "passports.db"
    config = _config(path)
    command.upgrade(config, PARENT)
    engine = create_engine(f"sqlite+pysqlite:///{path.as_posix()}")
    try:
        seed(engine, rows=3)
    finally:
        engine.dispose()
    command.upgrade(config, REVISION)
    return config, path


def _serial(db):
    return db.execute("SELECT id FROM production_serials LIMIT 1").fetchone()[0]


def _insert(db, serial_id, *, version=1, basis="sample:abc", sha=None, pdf=PDF, number="FRX.591К.3.КБ1.1"):
    db.execute(
        "INSERT INTO production_passport_documents (id, serial_id, measurement_id, basis_key, version, factory_number, "
        "file_name, pdf, sha256, issued_at, issued_by) VALUES (?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?)",
        (uuid4().hex, serial_id, basis, version, number, "Паспорт.pdf", pdf, sha or hashlib.sha256(pdf).hexdigest(),
         "2026-12-01 10:00:00+03:00", "Контролёр"))


def test_up_down_up_on_seeded_data_and_the_table_starts_empty(database):
    config, path = database
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM production_passport_documents").fetchone() == (0,)
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    command.downgrade(config, PARENT)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT name FROM sqlite_master WHERE name LIKE '%passport_documents%'").fetchall() == []
    command.upgrade(config, REVISION)
    with sqlite3.connect(path) as db:
        _insert(db, _serial(db))


def test_issued_document_cannot_be_updated(database):
    _config_, path = database
    with sqlite3.connect(path) as db:
        _insert(db, _serial(db))
        db.commit()
        with pytest.raises(sqlite3.IntegrityError, match="не меняется"):
            db.execute("UPDATE production_passport_documents SET pdf = ?", (b"%PDF other",))


@pytest.mark.parametrize("change", [
    {"sha": "short"},                       # SHA-256 — 64 знака
    {"pdf": b""},                           # пустой PDF
    {"version": 0},                         # версия ≥ 1
    {"basis": "not-a-sample"},              # без замера основание — только выборка
    {"number": "ПЗ-0083-0001"},             # только заводской номер FRX
])
def test_constraints_refuse_bad_rows(database, change):
    _config_, path = database
    with sqlite3.connect(path) as db:
        with pytest.raises(sqlite3.IntegrityError):
            _insert(db, _serial(db), **change)


def test_one_document_per_basis_and_per_version(database):
    _config_, path = database
    with sqlite3.connect(path) as db:
        serial = _serial(db)
        _insert(db, serial)
        with pytest.raises(sqlite3.IntegrityError):
            _insert(db, serial, version=2)            # то же основание
        with pytest.raises(sqlite3.IntegrityError):
            _insert(db, serial, basis="sample:new")   # та же версия
        _insert(db, serial, version=2, basis="sample:new")


def test_downgrade_refuses_while_passports_are_archived(database):
    config, path = database
    with sqlite3.connect(path) as db:
        _insert(db, _serial(db))
    with pytest.raises(RuntimeError, match="выданных паспортов"):
        command.downgrade(config, PARENT)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM production_passport_documents").fetchone() == (1,)
