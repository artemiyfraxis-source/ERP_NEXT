"""«Наконечники» — своя таблица `lug_records` (0252): записи базы живут только там, репозиторий читает и пишет их там,
перенос ter ↔ lug переходит между таблицами с тем же id и журналом, проверки карточки контакта держат и эту таблицу,
перезагрузка зеркала кладёт их туда же. Миграция: копия с теми же id, сверка, отказ на расхождении с реестром, откат."""

import importlib.util
import sqlite3
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from sqlalchemy import exc, select

from app.modules.references.domain import ReferenceValidationError, TechOperationTab
from app.modules.references.infrastructure import (
    LugRecordRow, RECORD_ROWS, SqlAlchemyReferencesUnitOfWork, TechOperationRecordRow,
    terminal_card_checks,
)
from app.workflows import etk_refresh
from tests.references.test_reference_registry import (  # noqa: F401 — fixtures
    NOW, _journal, _link, _live, _record, _registry, _save, lot, sessions,
)
from tests.references.test_stock_links_migration import LOT, _insert
from tests.shipping.test_pack_decision_migration import _config

BAD_CARD = {"terGender": "Мама", "terInsOdFrom": "3", "terInsOdTo": "1", "terDatasheet": "ftp://x"}


def _tables(sessions, record_id) -> tuple[bool, bool]:
    """(in tech_operation_records, in lug_records)"""
    with sessions() as session:
        return (session.get(TechOperationRecordRow, record_id) is not None,
                session.get(LugRecordRow, record_id) is not None)


def test_lug_records_live_only_in_their_own_table(sessions):
    assert RECORD_ROWS["lug"] is LugRecordRow
    record = _record("lug", "НШВИ 1.5-8", terArticle="НШВИ 1.5-8")
    _save(sessions, record)
    assert _tables(sessions, record.id) == (False, True)
    assert _registry(sessions) == {record.id: "lug"} == _live(sessions)

    _save(sessions, replace(record, fields={**record.fields, "terManufacturer": "КВТ"}))
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        assert uow.tech_operations.get(record.id).fields["terManufacturer"] == "КВТ"
        assert [item.id for item in uow.tech_operations.list(tab=TechOperationTab.LUG, query="ншви", limit=5)] == [record.id]
        terminals = uow.tech_operations.list(tab=(TechOperationTab.TERMINAL, TechOperationTab.LUG), query="", limit=5)
        assert [item.id for item in terminals] == [record.id]
        uow.tech_operations.delete(record.id)
        uow.commit()
    assert _tables(sessions, record.id) == (False, False)
    assert _registry(sessions) == {}


@pytest.mark.parametrize("start, target", [("ter", "lug"), ("lug", "ter")])
def test_a_move_crosses_the_tables_with_the_same_id_and_journal(sessions, lot, start, target):
    record = _record(start, "Переезд")
    _save(sessions, record)
    link = _link(sessions, lot, record)

    _save(sessions, replace(record, tab=TechOperationTab(target)))
    # «Терминалы» have a table of their own too since 0253 (test_terminal_records.py): neither shared nor lug_records
    assert _tables(sessions, record.id) == ((False, True) if target == "lug" else (False, False))
    assert _registry(sessions) == {record.id: target} == _live(sessions)
    assert _journal(sessions, link) == (record.id, start)


def test_the_contact_card_checks_hold_on_lug_records(sessions):
    with sessions() as session:
        session.add(LugRecordRow(id=uuid4(), tab="lug", display_text="x", normalized_search="x", source_sheet="",
                                 sort_key="x", fields=BAD_CARD))
        with pytest.raises(exc.IntegrityError, match="ck_lug_records_ter"):
            session.commit()


def test_no_lug_row_goes_back_into_the_shared_table(sessions):
    with sessions() as session:
        session.add(TechOperationRecordRow(id=uuid4(), tab="lug", display_text="x", normalized_search="x",
                                           source_sheet="", sort_key="x", fields={}))
        with pytest.raises(ReferenceValidationError, match="lug_records"):
            session.flush()


def test_a_mirror_reload_puts_lug_rows_into_their_table(sessions):
    lug = replace(_record("lug", "НКИ 1.5-4"), mirror_key="m-lug", edited_in_erp=False)
    ter = replace(_record("ter", "SXH-001T"), mirror_key="m-ter", edited_in_erp=False)

    def load(*records, **options):
        with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
            uow.tech_operations.replace(records, schema_version=1, source_updated_at=None, imported_at=NOW, **options)
            uow.commit()

    load(lug, ter)
    assert _tables(sessions, lug.id) == (False, True) and _tables(sessions, ter.id) == (False, False)  # ter: own table, 0253
    edited = replace(lug, fields={**lug.fields, "terManufacturer": "КВТ"}, edited_in_erp=True)
    _save(sessions, edited)
    load(replace(lug, id=uuid4()), replace(ter, id=uuid4()), preserve_erp_edits=True)  # the ERP edit survives
    with sessions() as session:
        rows = session.scalars(select(LugRecordRow)).all()
        assert [(row.id, row.fields.get("terManufacturer")) for row in rows] == [(lug.id, "КВТ")]
    load(ter)  # a reload without «Наконечники» drops them
    with sessions() as session:
        assert session.scalars(select(LugRecordRow)).all() == []
    assert sorted(_registry(sessions).values()) == ["ter"]


def test_a_lug_write_queues_the_etk_refresh(sessions):
    with sessions() as session:
        session.add(LugRecordRow(id=uuid4(), tab="lug", display_text="x", normalized_search="x", source_sheet="",
                                 sort_key="x", fields={}))
        assert "lug_records" in etk_refresh._touched(session)[etk_refresh.REASON_REFERENCE]


# --- the migration ---

BEFORE = "0251_reference_record_registry"
AFTER = "0252_lug_records"
COLUMNS = "id, tab, display_text, normalized_search, source_sheet, sort_key, fields, mirror_key, edited_in_erp"


def _migration():
    path = Path(__file__).resolve().parents[2] / "migrations" / "versions" / "0252_lug_records.py"
    spec = importlib.util.spec_from_file_location("migration_0252", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _tech(connection, identifier, tab, fields="{}", *, register=True):
    connection.execute(f"INSERT INTO tech_operation_records ({COLUMNS}) VALUES (?, ?, ?, ?, '', ?, ?, ?, ?)",
                       (identifier, tab, f"Строка {tab}", tab, f"k-{identifier}", fields, f"m-{identifier[:6]}", 1))
    if register:
        connection.execute("INSERT INTO reference_records (id, tab) VALUES (?, ?)", (identifier, tab))


def _seeded(tmp_path, monkeypatch, *, unregistered=False):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "lug.db"
    config = _config(path)
    command.upgrade(config, BEFORE)
    ids = {name: uuid4().hex for name in ("ter", "lug1", "lug2", "op", "stray")}
    with sqlite3.connect(path) as connection:
        connection.execute(
            "INSERT INTO warehouse_lots (id, version, warehouse, grn, package, article, series, name, item_type, purpose,"
            " unit, storage_location, inbound, written_off, reserved, source_receiving_ids)"
            " VALUES (?, 1, 'ЦАР', 'FRX.26.0000042', '', 'SXH-001T', '', 'Контакт', '', '', 'шт', '', 5, 0, 0, '[]')", (LOT,))
        _tech(connection, ids["ter"], "ter")
        _tech(connection, ids["lug1"], "lug", '{"terArticle": "НШВИ 1.5-8", "terGender": "Female"}')
        connection.execute("PRAGMA ignore_check_constraints = ON")  # a row 0165 left outside the card checks
        _tech(connection, ids["lug2"], "lug", '{"terGender": "Мама"}')
        connection.execute("PRAGMA ignore_check_constraints = OFF")
        _tech(connection, ids["op"], "op")
        if unregistered:
            _tech(connection, ids["stray"], "lug", register=False)
        _insert(connection, "j1", record=ids["lug1"], tab="lug")
        _insert(connection, "j2", record=ids["ter"], tab="ter")
    return path, config, ids


def _rows(path, table, where=""):
    with sqlite3.connect(path) as connection:
        return sorted(connection.execute(f"SELECT {COLUMNS} FROM {table} {where}").fetchall())


def _dump(path, table):
    with sqlite3.connect(path) as connection:
        return sorted(connection.execute(f"SELECT * FROM {table}").fetchall())


def test_migration_moves_the_lug_rows_with_their_ids_and_rolls_back(tmp_path, monkeypatch, capsys):
    path, config, ids = _seeded(tmp_path, monkeypatch)
    lugs = _rows(path, "tech_operation_records", "WHERE tab = 'lug'")
    tech = _dump(path, "tech_operation_records")
    registry, journal = _dump(path, "reference_records"), _dump(path, "reference_stock_links")

    command.upgrade(config, AFTER)
    printed = capsys.readouterr().out
    assert ("lug rows tech_operation_records 2 -> 0, lug_records 0 -> 2 (same ids); reference_records lug 2 -> 2; "
            "reference_stock_links rows with record_tab lug 1; rows outside the card checks 1") in printed
    assert _rows(path, "lug_records") == lugs
    assert _rows(path, "tech_operation_records", "WHERE tab = 'lug'") == []
    assert {row[0] for row in _rows(path, "tech_operation_records")} == {ids["ter"], ids["op"]}
    assert _dump(path, "reference_records") == registry and _dump(path, "reference_stock_links") == journal
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        checks = connection.execute("SELECT sql FROM sqlite_master WHERE name = 'lug_records'").fetchone()[0]
        assert all(name in checks for name in ("ck_lug_records_tab", "ck_lug_records_ter_gender",
                                               "ck_lug_records_ter_ins_od", "ck_lug_records_ter_datasheet"))
        with pytest.raises(sqlite3.IntegrityError):  # the card checks hold for new rows
            connection.execute(f"INSERT INTO lug_records ({COLUMNS}) VALUES (?, 'lug', 'x', 'x', '', 'x', ?, '', 0)",
                               (ids["stray"], '{"terGender": "Мама"}'))

    command.downgrade(config, BEFORE)
    assert "lug rows lug_records 2 -> dropped, tech_operation_records 0 -> 2" in capsys.readouterr().out
    with sqlite3.connect(path) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert "lug_records" not in tables
    assert _dump(path, "tech_operation_records") == tech
    assert _dump(path, "reference_records") == registry and _dump(path, "reference_stock_links") == journal
    command.upgrade(config, AFTER)  # and again
    assert _rows(path, "lug_records") == lugs


def test_migration_stops_on_a_lug_row_outside_the_registry_and_changes_nothing(tmp_path, monkeypatch):
    path, config, ids = _seeded(tmp_path, monkeypatch, unregistered=True)
    tech = _dump(path, "tech_operation_records")

    with pytest.raises(RuntimeError, match=rf"0252_lug_records остановлена, ничего не изменено: .*без записи в реестре: "
                                           rf"{ids['stray']}; в реестре без строки: нет"):
        command.upgrade(config, AFTER)
    with sqlite3.connect(path) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (BEFORE,)
    assert "lug_records" not in tables
    assert _dump(path, "tech_operation_records") == tech


@pytest.mark.parametrize("dialect", ["sqlite", "postgresql"])
def test_the_migration_holds_the_card_checks_of_the_app(dialect):
    module = _migration()
    assert module._card_checks(dialect, "lug_records", "") == terminal_card_checks(dialect, "lug_records", "")
    assert module._card_checks(dialect, "tech_operation_records", module.SOURCE_OTHER) == terminal_card_checks(dialect)
    assert set(module.COLUMNS) == {column.name for column in LugRecordRow.__table__.columns}

