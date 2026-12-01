"""0226_production_passport_documents: архив выданных паспортов качества (решение 27.11.2026 «PDF-архив + бумага»)."""

import hashlib
import sqlite3
from uuid import uuid4

from alembic import command
from sqlalchemy import create_engine
import pytest

from tests.migrations.seed_any_revision import seed
from tests.production.test_box_luhn_migration import _config

PARENT = "0225_coax_cable_makers"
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



def _measurement(db):
    return db.execute("SELECT id FROM production_vswr_measurements LIMIT 1").fetchone()


def test_existing_measurements_are_backfilled_as_loss_undefined(database):
    _config_, path = database
    with sqlite3.connect(path) as db:
        rows = db.execute("SELECT loss_peak_db, loss_peak_mhz, loss_norm_db, loss_verdict "
                          "FROM production_vswr_measurements").fetchall()
    assert rows and all(row == (None, None, None, "undefined") for row in rows)


@pytest.mark.parametrize(("values", "ok"), [
    ((2.14, 5991.7, 2.3, "pass"), True),
    ((2.4, 5991.7, 2.3, "fail"), True),
    ((2.14, 5991.7, None, "undefined"), True),     # нормы нет — только undefined
    ((2.4, 5991.7, 2.3, "pass"), False),           # пик выше нормы — не «pass»
    ((2.14, 5991.7, 2.3, "fail"), False),          # пик в норме — не «fail»
    ((2.14, 5991.7, 2.3, "undefined"), False),     # норма и пик есть — решение обязательно
    ((2.14, 5991.7, None, "pass"), False),         # без нормы решения нет
    ((None, None, 2.3, "pass"), False),            # без пика решения нет
    ((2.14, None, 2.3, "pass"), False),            # пик без частоты
    ((2.14, 5991.7, 0, "pass"), False),            # норма > 0
    ((2.14, 5991.7, 2.3, "maybe"), False),
])
def test_the_loss_check_keeps_the_verdict_consistent_with_peak_and_norm(database, values, ok):
    """0226: решение по затуханию — из пика и нормы; несогласованную строку база не примет."""
    _config_, path = database
    with sqlite3.connect(path) as db:
        (measurement_id,) = _measurement(db)
        update = ("UPDATE production_vswr_measurements SET loss_peak_db = ?, loss_peak_mhz = ?, loss_norm_db = ?, "
                  "loss_verdict = ? WHERE id = ?")
        if ok:
            db.execute(update, (*values, measurement_id))
        else:
            with pytest.raises(sqlite3.IntegrityError, match="ck_production_vswr_loss"):
                db.execute(update, (*values, measurement_id))
