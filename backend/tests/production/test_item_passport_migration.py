"""0234_item_passport_basis: паспорт любого изделия, принятого ОТК, — основание «review:…» или «box:…» без замера."""

import hashlib
import sqlite3
from uuid import uuid4

from alembic import command
from sqlalchemy import create_engine
import pytest

from tests.migrations.seed_any_revision import seed
from tests.production.test_box_luhn_migration import _config

PARENT = "0233_finished_stock_lots"
REVISION = "0234_item_passport_basis"
PDF = b"%PDF-1.3 item passport"


@pytest.fixture()
def database(tmp_path, monkeypatch):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "item-passports.db"
    config = _config(path)
    command.upgrade(config, PARENT)
    engine = create_engine(f"sqlite+pysqlite:///{path.as_posix()}")
    try:
        seed(engine, rows=3)
    finally:
        engine.dispose()
    with sqlite3.connect(path) as db:
        before = db.execute("SELECT id, basis_key, sha256 FROM production_passport_documents ORDER BY id").fetchall()
    command.upgrade(config, REVISION)
    with sqlite3.connect(path) as db:
        # Пересборка таблицы SQLite переносит выданные паспорта как есть; дальше тесты пишут в пустой архив.
        assert db.execute("SELECT id, basis_key, sha256 FROM production_passport_documents ORDER BY id").fetchall() == before
        db.execute("DELETE FROM production_passport_documents")   # триггер 0226 запрещает только UPDATE
    return config, path


def _insert(db, basis, *, version=1, pdf=PDF):
    serial_id = db.execute("SELECT id FROM production_serials LIMIT 1").fetchone()[0]
    db.execute(
        "INSERT INTO production_passport_documents (id, serial_id, measurement_id, basis_key, version, factory_number, "
        "file_name, pdf, sha256, issued_at, issued_by) VALUES (?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?)",
        (uuid4().hex, serial_id, basis, version, "FRX.591К.3.КБ1.1", "Паспорт.pdf", pdf, hashlib.sha256(pdf).hexdigest(),
         "2026-12-03 10:00:00+03:00", "Контролёр"))


def test_a_review_or_box_basis_is_allowed_without_a_measurement_and_anything_else_is_not(database):
    _config_, path = database
    with sqlite3.connect(path) as db:
        _insert(db, f"review:{uuid4()}")
        _insert(db, f"box:{uuid4()}", version=2)
        _insert(db, "sample:abc", version=3)
        for basis in ("not-a-basis", "reviews", "box"):
            with pytest.raises(sqlite3.IntegrityError):
                _insert(db, basis, version=9)
        # Остальные ограничения 0226 остались: версия ≥ 1, UNIQUE (изделие, версия), PDF не пустой.
        with pytest.raises(sqlite3.IntegrityError):
            _insert(db, f"box:{uuid4()}", version=0)
        with pytest.raises(sqlite3.IntegrityError):
            _insert(db, f"box:{uuid4()}", version=1)
        with pytest.raises(sqlite3.IntegrityError):
            _insert(db, f"box:{uuid4()}", version=5, pdf=b"")
        db.commit()
        # Триггер запрета UPDATE пережил пересборку таблицы SQLite.
        with pytest.raises(sqlite3.IntegrityError, match="не меняется"):
            db.execute("UPDATE production_passport_documents SET issued_by = 'другой'")
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute("SELECT count(*) FROM sqlite_master WHERE type = 'index' "
                          "AND name = 'ix_production_passport_documents_serial_id'").fetchone() == (1,)


def test_down_refuses_while_an_item_passport_is_archived_and_up_down_up_works_on_an_empty_archive(database):
    config, path = database
    with sqlite3.connect(path) as db:
        _insert(db, f"review:{uuid4()}")
        db.commit()
    with pytest.raises(RuntimeError, match="0234"):
        command.downgrade(config, PARENT)
    with sqlite3.connect(path) as db:
        db.execute("DELETE FROM production_passport_documents")   # триггер 0226 запрещает только UPDATE
        db.commit()
    command.downgrade(config, PARENT)
    with sqlite3.connect(path) as db:
        with pytest.raises(sqlite3.IntegrityError):
            _insert(db, f"review:{uuid4()}")
        _insert(db, "sample:abc")
        db.commit()
        with pytest.raises(sqlite3.IntegrityError, match="не меняется"):
            db.execute("UPDATE production_passport_documents SET issued_by = 'другой'")
        db.execute("DELETE FROM production_passport_documents")   # триггер 0226 запрещает только UPDATE
        db.commit()
    command.upgrade(config, REVISION)
    with sqlite3.connect(path) as db:
        _insert(db, f"box:{uuid4()}")
