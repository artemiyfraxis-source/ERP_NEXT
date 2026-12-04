"""История номеров реестра СИ (0241): псевдоним прежнего номера, запрет повторной выдачи, ограничения таблицы."""

import sqlite3
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from alembic import command
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError

from app.main import app
from app.modules.production.instrument_number_history import record_number_change
from app.modules.production.quality import next_instrument_number, next_instrument_numbers
from app.modules.production.traceability import InstrumentCategory
from tests.migrations.seed_any_revision import seed
from tests.production.test_box_luhn_migration import _config
from tests.production.test_instruments_api import _as, production_api  # noqa: F401 — фикстура

PARENT = "0240_instrument_category"
REVISION = "0241_instrument_number_history"
NOW = datetime(2026, 12, 4, 9, 0, tzinfo=timezone.utc)
URL = "/api/production/instruments"


def _create(client, number, **extra):
    body = {"inventory_number": number, "name": "Переход", "kind": "Принадлежность", **extra}
    response = client.post(URL, json=body)
    assert response.status_code == 200, response.text
    return response.json()["instrument"]


def _rename(instrument_id: UUID, old: str, new: str) -> None:
    """Как скрипт перенумерации: новый номер, версия +1, строка истории."""
    with app.state.production_uow_factory() as uow:
        stored = uow.instruments.get(instrument_id)
        from dataclasses import replace
        uow.instruments.save(replace(stored, inventory_number=new, version=stored.version + 1))
        record_number_change(uow.session, instrument_id, old, new, renamed_at=NOW, actor="Перенумерация ИО/ВО")
        uow.commit()


# --- псевдоним и следующий номер -------------------------------------------------------------------------------------


def test_old_number_finds_the_renamed_record_and_is_never_issued_again(production_api):
    client, _ = production_api
    _as({"quality": "edit", "production": "view"})
    first = _create(client, "СИ.117")
    adapter = _create(client, "СИ.118")
    _rename(UUID(adapter["id"]), "СИ.118", "ВО.001")

    with app.state.production_uow_factory() as uow:
        assert uow.instruments.by_inventory_number("ВО.001").id == UUID(adapter["id"])
        assert uow.instruments.by_inventory_number("СИ.118").id == UUID(adapter["id"])  # старая этикетка
        assert uow.instruments.by_inventory_number("СИ.117").id == UUID(first["id"])
        assert uow.instruments.by_inventory_number("СИ.119") is None
        # СИ.118 живого номера больше нет, но серия СИ продолжается после него, а ВО — после ВО.001.
        assert next_instrument_number(uow.instruments) == "СИ.119"
        assert next_instrument_number(uow.instruments, InstrumentCategory.AUXILIARY) == "ВО.002"
        assert next_instrument_numbers(uow.instruments) == {"СИ": "СИ.119", "ИО": "ИО.001", "ВО": "ВО.002"}
    assert client.get(URL + "/next-number").json()["by_category"]["СИ"] == "СИ.119"

    reused = client.post(URL, json={"inventory_number": "СИ.118", "name": "Переход", "kind": "Принадлежность"})
    assert reused.status_code == 422 and "прежний номер ВО.001" in reused.json()["detail"]
    taken = client.patch(f"{URL}/{first['id']}", json={"version": 1, "inventory_number": "СИ.118"})
    assert taken.status_code == 422


def test_payload_lists_previous_numbers(production_api):
    client, _ = production_api
    _as({"quality": "edit", "production": "view"})
    adapter = _create(client, "СИ.035")
    plain = _create(client, "СИ.036")
    _rename(UUID(adapter["id"]), "СИ.035", "ВО.001")
    listed = {item["id"]: item for item in client.get(URL).json()["instruments"]}
    assert listed[adapter["id"]]["previous_numbers"] == ["СИ.035"]
    assert listed[adapter["id"]]["inventory_number"] == "ВО.001"
    assert listed[plain["id"]]["previous_numbers"] == []
    edited = client.patch(f"{URL}/{adapter['id']}", json={"version": 2, "notes": "Переход N"})
    assert edited.status_code == 200, edited.text
    assert edited.json()["instrument"]["previous_numbers"] == ["СИ.035"]


def test_database_refuses_a_duplicate_old_number_and_an_unchanged_number(production_api):
    client, _ = production_api
    _as({"quality": "edit", "production": "view"})
    adapter = UUID(_create(client, "СИ.040")["id"])
    _rename(adapter, "СИ.040", "ВО.001")
    for old, new, actor in (("СИ.040", "ВО.002", "Скрипт"), ("ВО.001", "ВО.001", "Скрипт"), ("ВО.009", "ВО.010", " ")):
        with app.state.production_uow_factory() as uow:
            record_number_change(uow.session, adapter, old, new, renamed_at=NOW, actor=actor)
            with pytest.raises(IntegrityError):
                uow.session.flush()


# --- миграция ------------------------------------------------------------------------------------------------------


def test_migration_creates_the_history_with_its_checks_and_downgrade_keeps_recorded_numbers(tmp_path, monkeypatch):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "number-history.db"
    config = _config(path)
    command.upgrade(config, PARENT)
    engine = create_engine(f"sqlite+pysqlite:///{path.as_posix()}")
    try:
        seed(engine, rows=2)
    finally:
        engine.dispose()
    with sqlite3.connect(path) as db:
        before = db.execute("SELECT id, inventory_number, version FROM production_instruments ORDER BY id").fetchall()
        instrument = before[0][0]

    command.upgrade(config, REVISION)

    insert = ("INSERT INTO production_instrument_number_history (id, instrument_id, old_number, new_number, renamed_at, actor) "
              "VALUES (?, ?, ?, ?, '2026-12-04 09:00:00', ?)")
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA foreign_keys = ON")
        assert db.execute("SELECT id, inventory_number, version FROM production_instruments ORDER BY id").fetchall() == before
        assert db.execute("SELECT count(*) FROM production_instrument_number_history").fetchone() == (0,)
        db.execute(insert, (uuid4().hex, instrument, "СИ.035", "ВО.001", "Скрипт"))
        for values in (
            (uuid4().hex, instrument, "СИ.035", "ВО.002", "Скрипт"),  # UNIQUE old_number
            (uuid4().hex, instrument, "ВО.003", "ВО.003", "Скрипт"),  # CHECK old <> new
            (uuid4().hex, instrument, " ", "ВО.004", "Скрипт"),
            (uuid4().hex, instrument, "СИ.050", "", "Скрипт"),
            (uuid4().hex, instrument, "СИ.051", "ВО.005", ""),
            (uuid4().hex, instrument, "СИ.052", "ВО.006", None),
            (uuid4().hex, uuid4().hex, "СИ.053", "ВО.007", "Скрипт"),  # FK
        ):
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(insert, values)
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("DELETE FROM production_instruments WHERE id = ?", (instrument,))  # RESTRICT

    with pytest.raises(RuntimeError, match="прежних номеров"):
        command.downgrade(config, PARENT)
    with sqlite3.connect(path) as db:
        db.execute("DELETE FROM production_instrument_number_history")
    command.downgrade(config, PARENT)
    with sqlite3.connect(path) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert "production_instrument_number_history" not in tables
        assert db.execute("SELECT id, inventory_number, version FROM production_instruments ORDER BY id").fetchall() == before
