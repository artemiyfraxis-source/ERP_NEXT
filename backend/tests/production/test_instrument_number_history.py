"""История номеров реестра СИ (0241): псевдоним прежнего номера, запрет повторной выдачи, ограничения таблицы."""

import sqlite3
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from alembic import command
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError

from app.main import app
from app.modules.production.infrastructure import ProductionInstrumentRow
from app.modules.production.instrument_number_history import InstrumentNumberHistoryRow, record_number_change
from app.modules.production.quality import INSTRUMENT_RENUMBERED, next_instrument_number, next_instrument_numbers
from app.shared.persistence import AuditEventRow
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
    assert reused.status_code == 422, reused.text
    assert reused.json()["detail"].startswith("Номер СИ.118 — прежний номер записи ВО.001;")
    for spelling in ("СИ.118", "си.118", " СИ.118 ", "CИ.118"):
        taken = client.patch(f"{URL}/{first['id']}", json={"version": 1, "inventory_number": spelling})
        assert taken.status_code == 422 and "прежний номер записи ВО.001" in taken.json()["detail"], (spelling, taken.text)
    with app.state.production_uow_factory() as uow:
        assert uow.instruments.by_inventory_number("си.118").id == UUID(adapter["id"])
    live = client.post(URL, json={"inventory_number": "си.117", "name": "Переход", "kind": "Принадлежность"})
    assert live.status_code == 422 and "уже есть" in live.json()["detail"]


def test_manual_number_change_records_the_old_number_like_the_script(production_api):
    """Карточка: ВО.001 → ВО.050 — прежний ВО.001 в истории, событие аудита, повторно не выдаётся ни другой записи,
    ни этой; смена одного написания («во.050» → «ВО.050») номер не меняет и историю не пишет."""
    client, _ = production_api
    _as({"quality": "edit", "production": "view"})
    adapter = _create(client, "ВО.001")
    other = _create(client, "ВО.002")
    moved = client.patch(f"{URL}/{adapter['id']}", json={"version": 1, "inventory_number": "во.050"})
    assert moved.status_code == 200, moved.text
    assert moved.json()["instrument"]["previous_numbers"] == ["ВО.001"]
    assert moved.json()["instrument"]["inventory_number"] == "ВО.050"  # каноническое написание
    spelled = client.patch(f"{URL}/{adapter['id']}", json={"version": 2, "inventory_number": "ВО.050"})
    assert spelled.status_code == 200 and spelled.json()["instrument"]["previous_numbers"] == ["ВО.001"]
    with app.state.production_uow_factory() as uow:
        rows = uow.session.scalars(select(InstrumentNumberHistoryRow)).all()
        assert [(row.instrument_id, row.old_number, row.new_number) for row in rows] == [
            (UUID(adapter["id"]), "ВО.001", "ВО.050")]
        events = uow.session.scalars(select(AuditEventRow).where(
            AuditEventRow.event_type == INSTRUMENT_RENUMBERED)).all()
        assert [(event.details["old"], event.details["new"], event.details["source"]) for event in events] == [
            ("ВО.001", "ВО.050", "quality")]
        assert uow.instruments.by_inventory_number("ВО.001").id == UUID(adapter["id"])
        assert next_instrument_number(uow.instruments, InstrumentCategory.AUXILIARY) == "ВО.051"
    for target, version, whose in ((other["id"], 1, "записи ВО.050"), (adapter["id"], 3, "этой записи")):
        reused = client.patch(f"{URL}/{target}", json={"version": version, "inventory_number": "ВО.1"})
        assert reused.status_code == 422, reused.text
        assert reused.json()["detail"].startswith(f"Номер ВО.001 — прежний номер {whose};")


def test_a_new_or_changed_number_is_saved_in_its_canonical_spelling(production_api):
    """«во.7» сохраняется как «ВО.007»: следующий номер серии и поиск видят один номер. Нестандартный номер, который уже
    хранится, правка других полей не меняет."""
    client, _ = production_api
    _as({"quality": "edit", "production": "view"})
    assert _create(client, "  во.7 ")["inventory_number"] == "ВО.007"
    assert _create(client, "CИ.12", kind="Средство измерений", instrument_type="Прибор", status="Поверка не подтверждена")["inventory_number"] == "СИ.012"  # латинская «C»
    odd = _create(client, "ВО-014")
    assert odd["inventory_number"] == "ВО-014"
    with app.state.production_uow_factory() as uow:
        assert next_instrument_numbers(uow.instruments) == {"СИ": "СИ.013", "ИО": "ИО.001", "ВО": "ВО.008"}
    legacy = _create(client, "ВО.050")
    with app.state.production_uow_factory() as uow:  # номер, записанный до 04.12.2026 нестандартно
        row = uow.session.get(ProductionInstrumentRow, UUID(legacy["id"]))
        row.inventory_number = "ВО.0050"
        uow.commit()
    edited = client.patch(f"{URL}/{legacy['id']}", json={"version": 1, "notes": "без смены номера"})
    assert edited.status_code == 200 and edited.json()["instrument"]["inventory_number"] == "ВО.0050", edited.text
    assert edited.json()["instrument"]["previous_numbers"] == []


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
