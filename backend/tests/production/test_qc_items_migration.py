"""0223: попытки ОТК изделий и их чек-лист — ограничения в базе, данные не меняются, откат не теряет решений ОТК."""

import sqlite3
from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import create_engine

from tests.migrations.seed_any_revision import seed

PARENT = "0222_production_serial_factory_number"
REVISION = "0223_production_qc_reviews"
REVIEW = ("INSERT INTO production_qc_reviews (id, serial_id, attempt, state, version, opened_at, inspector_id, "
          "inspector_name, decided_at, reason, defect_number, defect_character, defect_description, disposition, "
          "disposed_by, disposed_at, act_reference) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)")


def _config(path: Path) -> Config:
    config = Config(Path(__file__).parents[2] / "alembic.ini")
    config.set_main_option("sqlalchemy.url", f"sqlite+pysqlite:///{path.as_posix()}")
    return config


def _review(serial, attempt=1, state="open", **changes):
    row = dict(id=uuid4().hex, serial_id=serial, attempt=attempt, state=state, version=1, opened_at="2026-11-27 10:00:00",
               inspector_id=None, inspector_name="", decided_at=None, reason="", defect_number=None, defect_character="",
               defect_description="", disposition=None, disposed_by="", disposed_at=None, act_reference="")
    row.update(changes)
    return tuple(row.values())


def test_reviews_are_guarded_by_constraints_and_the_downgrade_keeps_qc_decisions(tmp_path, monkeypatch):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "qc-reviews.db"
    config = _config(path)
    command.upgrade(config, PARENT)
    engine = create_engine(f"sqlite+pysqlite:///{path.as_posix()}")
    try:
        seed(engine, rows=2)
    finally:
        engine.dispose()
    with sqlite3.connect(path) as db:
        serials_before = db.execute("SELECT * FROM production_serials ORDER BY id").fetchall()
        [user] = db.execute("SELECT id FROM identity_users LIMIT 1").fetchone()
    command.upgrade(config, REVISION)
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA foreign_keys=ON")
        assert db.execute("SELECT * FROM production_serials ORDER BY id").fetchall() == serials_before
        serial = serials_before[0][0]
        decided = dict(inspector_id=user, inspector_name="Контролёр", decided_at="2026-11-27 11:00:00")
        for bad in (
            _review(serial, attempt=0),
            _review(serial, state="closed"),
            _review(serial, state="accepted"),                                # решение без контролёра и времени
            _review(serial, state="rework", **decided),                       # доработка без причины
            _review(serial, state="rejected", **decided, defect_character="x", defect_description="y"),  # без номера
            _review(serial, state="accepted", **decided, disposition="Списание", disposed_at="2026-11-27 12:00:00",
                    disposed_by="Мастер", act_reference="Акт"),               # решение по браку не у брака
            _review(uuid4().hex),                                             # чужое изделие
        ):
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(REVIEW, bad)
        db.execute(REVIEW, _review(serial))
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(REVIEW, _review(serial, attempt=2))                    # вторая открытая попытка
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE production_serials SET status = 'Потерян' WHERE id = ?", (serial,))
        db.execute("UPDATE production_serials SET status = 'На доработке' WHERE id = ?", (serial,))
        db.commit()
    with pytest.raises(RuntimeError, match="откат потерял бы"):
        command.downgrade(config, PARENT)
    with sqlite3.connect(path) as db:
        db.execute("DELETE FROM production_qc_reviews")
        db.execute("UPDATE production_serials SET status = 'В работе' WHERE id = ?", (serial,))
        db.commit()
    command.downgrade(config, PARENT)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT name FROM sqlite_master WHERE name LIKE 'production_qc_review%'").fetchall() == []
        assert db.execute("SELECT * FROM production_serials ORDER BY id").fetchall() == serials_before
    command.upgrade(config, REVISION)
