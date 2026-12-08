"""«Терминалы» — своя таблица `terminal_records` (0253): записи базы живут только там, репозиторий читает и пишет их там,
перенос ter ↔ lug идёт между двумя собственными таблицами с тем же id и журналом, проверки карточки контакта держат и эту
таблицу, перезагрузка зеркала кладёт их туда же. Миграция: копия с теми же id, сверка, отказ на расхождении с реестром,
откат."""

import importlib.util
import inspect
import sqlite3
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from sqlalchemy import exc, select

from app.modules.references.domain import ReferenceValidationError, TechOperationTab
from app.modules.references.infrastructure import (
    LugRecordRow, RECORD_ROWS, SqlAlchemyReferencesUnitOfWork, TechOperationRecordRow, TerminalRecordRow,
    terminal_card_checks,
)
from app.workflows import etk_refresh
from tests.references.test_lug_records import BAD_CARD
from tests.references.test_reference_registry import (  # noqa: F401 — fixtures
    NOW, _journal, _link, _live, _record, _registry, _save, lot, sessions,
)
from tests.references.test_stock_links_migration import LOT, _insert
from tests.shipping.test_pack_decision_migration import _config


def _tables(sessions, record_id) -> tuple[bool, bool, bool]:
    """(in tech_operation_records, in terminal_records, in lug_records)"""
    with sessions() as session:
        return (session.get(TechOperationRecordRow, record_id) is not None,
                session.get(TerminalRecordRow, record_id) is not None,
                session.get(LugRecordRow, record_id) is not None)


def test_ter_records_live_only_in_their_own_table(sessions):
    assert RECORD_ROWS["ter"] is TerminalRecordRow
    record = _record("ter", "SXH-001T", terArticle="SXH-001T")
    _save(sessions, record)
    assert _tables(sessions, record.id) == (False, True, False)
    assert _registry(sessions) == {record.id: "ter"} == _live(sessions)

    _save(sessions, replace(record, fields={**record.fields, "terManufacturer": "JST"}))
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        assert uow.tech_operations.get(record.id).fields["terManufacturer"] == "JST"
        assert [item.id for item in uow.tech_operations.list(tab=TechOperationTab.TERMINAL, query="sxh", limit=5)] == [record.id]
        assert uow.tech_operations.counts() == {TechOperationTab.TERMINAL: 1}
        uow.tech_operations.delete(record.id)
        uow.commit()
    assert _tables(sessions, record.id) == (False, False, False)
    assert _registry(sessions) == {}


def test_both_terminal_bases_read_together_from_their_tables(sessions):
    ter, lug = _record("ter", "SXH-001T"), _record("lug", "НШВИ 1.5-8")
    _save(sessions, ter, lug)
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        terminals = uow.tech_operations.list(tab=(TechOperationTab.TERMINAL, TechOperationTab.LUG), query="", limit=5)
        assert {item.id: item.tab.value for item in terminals} == {ter.id: "ter", lug.id: "lug"}


@pytest.mark.parametrize("start, target", [("ter", "lug"), ("lug", "ter")])
def test_a_move_between_the_two_own_tables_keeps_the_id_and_journal(sessions, lot, start, target):
    record = _record(start, "Переезд")
    _save(sessions, record)
    link = _link(sessions, lot, record)

    _save(sessions, replace(record, tab=TechOperationTab(target)))
    assert _tables(sessions, record.id) == ((False, False, True) if target == "lug" else (False, True, False))
    assert _registry(sessions) == {record.id: target} == _live(sessions)
    assert _journal(sessions, link) == (record.id, start)


@pytest.mark.parametrize("target", ["op", "coax"])
def test_a_move_to_the_shared_table_and_back_keeps_the_id(sessions, target):
    record = _record("ter", "Переезд")
    _save(sessions, record)
    _save(sessions, replace(record, tab=TechOperationTab(target)))
    assert _tables(sessions, record.id)[1:] == (False, False)
    assert _registry(sessions) == {record.id: target}
    _save(sessions, replace(record, tab=TechOperationTab.TERMINAL))
    assert _tables(sessions, record.id)[1] is True
    assert _registry(sessions) == {record.id: "ter"} == _live(sessions)


def test_the_contact_card_checks_hold_on_terminal_records(sessions):
    with sessions() as session:
        session.add(TerminalRecordRow(id=uuid4(), tab="ter", display_text="x", normalized_search="x", source_sheet="",
                                      sort_key="x", fields=BAD_CARD))
        with pytest.raises(exc.IntegrityError, match="ck_terminal_records_ter"):
            session.commit()


def test_no_ter_row_goes_back_into_the_shared_table(sessions):
    with sessions() as session:
        session.add(TechOperationRecordRow(id=uuid4(), tab="ter", display_text="x", normalized_search="x",
                                           source_sheet="", sort_key="x", fields={}))
        with pytest.raises(ReferenceValidationError, match="terminal_records"):
            session.flush()


def test_a_mirror_reload_puts_ter_rows_into_their_table(sessions):
    ter = replace(_record("ter", "SXH-001T"), mirror_key="m-ter", edited_in_erp=False)
    lug = replace(_record("lug", "НКИ 1.5-4"), mirror_key="m-lug", edited_in_erp=False)

    def load(*records, **options):
        with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
            uow.tech_operations.replace(records, schema_version=1, source_updated_at=None, imported_at=NOW, **options)
            uow.commit()

    load(ter, lug)
    assert _tables(sessions, ter.id) == (False, True, False) and _tables(sessions, lug.id) == (False, False, True)
    edited = replace(ter, fields={**ter.fields, "terManufacturer": "JST"}, edited_in_erp=True)
    _save(sessions, edited)
    load(replace(ter, id=uuid4()), replace(lug, id=uuid4()), preserve_erp_edits=True)  # the ERP edit survives
    with sessions() as session:
        rows = session.scalars(select(TerminalRecordRow)).all()
        assert [(row.id, row.fields.get("terManufacturer")) for row in rows] == [(ter.id, "JST")]
    load(lug)  # a reload without «Терминалы» drops them
    with sessions() as session:
        assert session.scalars(select(TerminalRecordRow)).all() == []
    assert sorted(_registry(sessions).values()) == ["lug"]


def test_a_ter_write_queues_the_etk_refresh(sessions):
    with sessions() as session:
        session.add(TerminalRecordRow(id=uuid4(), tab="ter", display_text="x", normalized_search="x", source_sheet="",
                                      sort_key="x", fields={}))
        assert "terminal_records" in etk_refresh._touched(session)[etk_refresh.REASON_REFERENCE]


# --- the migration ---

BEFORE = "0252_lug_records"
AFTER = "0253_terminal_records"
COLUMNS = "id, tab, display_text, normalized_search, source_sheet, sort_key, fields, mirror_key, edited_in_erp"


def _migration():
    path = Path(__file__).resolve().parents[2] / "migrations" / "versions" / "0253_terminal_records.py"
    spec = importlib.util.spec_from_file_location("migration_0253", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _row(connection, table, identifier, tab, fields="{}", *, register=True):
    connection.execute(f"INSERT INTO {table} ({COLUMNS}) VALUES (?, ?, ?, ?, '', ?, ?, ?, ?)",
                       (identifier, tab, f"Строка {tab}", tab, f"k-{identifier}", fields, f"m-{identifier[:6]}", 1))
    if register:
        connection.execute("INSERT INTO reference_records (id, tab) VALUES (?, ?)", (identifier, tab))


def _seeded(tmp_path, monkeypatch, *, unregistered=False):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "ter.db"
    config = _config(path)
    command.upgrade(config, BEFORE)
    ids = {name: uuid4().hex for name in ("ter1", "ter2", "lug", "op", "stray")}
    with sqlite3.connect(path) as connection:
        connection.execute(
            "INSERT INTO warehouse_lots (id, version, warehouse, grn, package, article, series, name, item_type, purpose,"
            " unit, storage_location, inbound, written_off, reserved, source_receiving_ids)"
            " VALUES (?, 1, 'ЦАР', 'FRX.26.0000042', '', 'SXH-001T', '', 'Контакт', '', '', 'шт', '', 5, 0, 0, '[]')", (LOT,))
        _row(connection, "tech_operation_records", ids["ter1"], "ter", '{"terArticle": "SXH-001T", "terGender": "Female"}')
        connection.execute("PRAGMA ignore_check_constraints = ON")  # a row 0165 left outside the card checks
        _row(connection, "tech_operation_records", ids["ter2"], "ter", '{"terGender": "Мама"}')
        connection.execute("PRAGMA ignore_check_constraints = OFF")
        _row(connection, "lug_records", ids["lug"], "lug")
        _row(connection, "tech_operation_records", ids["op"], "op")
        if unregistered:
            _row(connection, "tech_operation_records", ids["stray"], "ter", register=False)
        _insert(connection, "j1", record=ids["ter1"], tab="ter")
        _insert(connection, "j2", record=ids["lug"], tab="lug")
    return path, config, ids


def _rows(path, table, where=""):
    with sqlite3.connect(path) as connection:
        return sorted(connection.execute(f"SELECT {COLUMNS} FROM {table} {where}").fetchall())


def _dump(path, table):
    with sqlite3.connect(path) as connection:
        return sorted(connection.execute(f"SELECT * FROM {table}").fetchall())


def test_migration_moves_the_ter_rows_with_their_ids_and_rolls_back(tmp_path, monkeypatch, capsys):
    path, config, ids = _seeded(tmp_path, monkeypatch)
    ters = _rows(path, "tech_operation_records", "WHERE tab = 'ter'")
    assert len(ters) == 2
    tech, lugs = _dump(path, "tech_operation_records"), _dump(path, "lug_records")
    registry, journal = _dump(path, "reference_records"), _dump(path, "reference_stock_links")

    command.upgrade(config, AFTER)
    printed = capsys.readouterr().out
    assert ("ter rows tech_operation_records 2 -> 0, terminal_records 0 -> 2 (same ids); reference_records ter 2 -> 2; "
            "reference_stock_links rows with record_tab ter 1; rows outside the card checks 1") in printed
    assert _rows(path, "terminal_records") == ters
    assert _rows(path, "tech_operation_records", "WHERE tab = 'ter'") == []
    assert {row[0] for row in _rows(path, "tech_operation_records")} == {ids["op"]}
    assert _dump(path, "lug_records") == lugs
    assert _dump(path, "reference_records") == registry and _dump(path, "reference_stock_links") == journal
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        checks = connection.execute("SELECT sql FROM sqlite_master WHERE name = 'terminal_records'").fetchone()[0]
        assert all(name in checks for name in ("ck_terminal_records_tab", "ck_terminal_records_ter_gender",
                                               "ck_terminal_records_ter_ins_od", "ck_terminal_records_ter_datasheet"))
        with pytest.raises(sqlite3.IntegrityError):  # the card checks hold for new rows
            connection.execute(f"INSERT INTO terminal_records ({COLUMNS}) VALUES (?, 'ter', 'x', 'x', '', 'x', ?, '', 0)",
                               (ids["stray"], '{"terGender": "Мама"}'))

    command.downgrade(config, BEFORE)
    assert "ter rows terminal_records 2 -> dropped, tech_operation_records 0 -> 2" in capsys.readouterr().out
    with sqlite3.connect(path) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert "terminal_records" not in tables
    assert _dump(path, "tech_operation_records") == tech and _dump(path, "lug_records") == lugs
    assert _dump(path, "reference_records") == registry and _dump(path, "reference_stock_links") == journal
    command.upgrade(config, AFTER)  # and again
    assert _rows(path, "terminal_records") == ters


def test_migration_stops_on_a_ter_row_outside_the_registry_and_changes_nothing(tmp_path, monkeypatch):
    path, config, ids = _seeded(tmp_path, monkeypatch, unregistered=True)
    tech = _dump(path, "tech_operation_records")

    with pytest.raises(RuntimeError, match=rf"0253_terminal_records остановлена, ничего не изменено: .*без записи в "
                                           rf"реестре: {ids['stray']}; в реестре без строки: нет"):
        command.upgrade(config, AFTER)
    with sqlite3.connect(path) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (BEFORE,)
    assert "terminal_records" not in tables
    assert _dump(path, "tech_operation_records") == tech


@pytest.mark.parametrize("dialect", ["sqlite", "postgresql"])
def test_the_migration_holds_the_card_checks_of_the_app(dialect):
    module = _migration()
    assert module._card_checks(dialect, "terminal_records", "") == terminal_card_checks(dialect, "terminal_records", "")
    assert module._card_checks(dialect, "tech_operation_records", module.SOURCE_OTHER) == terminal_card_checks(dialect)
    assert set(module.COLUMNS) == {column.name for column in TerminalRecordRow.__table__.columns}


def test_the_migration_keeps_ter_rows_out_of_the_shared_table_on_postgresql():
    module = _migration()
    assert (module.NOT_TER, module.TAB, module.MOVED_ROWS) == (
        "ck_tech_operation_records_not_ter", "ter", {"tech_operation_records": ("terminal_records",)})
    upgrade, downgrade = inspect.getsource(module.upgrade), inspect.getsource(module.downgrade)
    assert "ADD CONSTRAINT {NOT_TER} CHECK (tab <> '{TAB}')" in upgrade
    assert "DROP CONSTRAINT IF EXISTS {NOT_TER}" in downgrade


def test_migration_stops_when_an_operation_link_points_at_a_ter_row(tmp_path, monkeypatch):
    """`equipment_operation_links.operation_id` → tech_operation_records ON DELETE CASCADE: the move would delete it."""
    path, config, ids = _seeded(tmp_path, monkeypatch)
    model = uuid4().hex
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA foreign_keys = OFF")
        columns = [row[1] for row in connection.execute("PRAGMA table_info(equipment_operation_links)")]
        values = {"operation_id": ids["ter1"], "op_column": "Машина", "position": 0, "model_id": model}
        connection.execute(f"INSERT INTO equipment_operation_links ({', '.join(columns)}) VALUES "
                           f"({', '.join('?' for _ in columns)})", [values.get(name, "") for name in columns])
    tech = _dump(path, "tech_operation_records")

    with pytest.raises(RuntimeError, match=rf"0253_terminal_records остановлена, ничего не изменено: "
                                           rf"equipment_operation_links.operation_id ссылается на 1 строк «Терминалов» — "
                                           rf"{ids['ter1']}"):
        command.upgrade(config, AFTER)
    assert _dump(path, "tech_operation_records") == tech
    assert len(_dump(path, "equipment_operation_links")) == 1


def test_rows_seeded_at_0252_go_through_0253_and_back(tmp_path, monkeypatch):
    """The CI migrations job: seed head-1, upgrade, downgrade, upgrade (tests.migrations.seed_any_revision); the seeded
    shared table holds registered «Терминалы» and БД.ОП rows, the operation links point at БД.ОП only."""
    from sqlalchemy import create_engine
    from tests.migrations.seed_any_revision import seed

    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "seeded.db"
    config = _config(path)
    command.upgrade(config, BEFORE)
    engine = create_engine(f"sqlite+pysqlite:///{path.as_posix()}")
    try:
        seed(engine)
    finally:
        engine.dispose()
    ters = _rows(path, "tech_operation_records", "WHERE tab = 'ter'")
    assert ters
    command.upgrade(config, AFTER)
    assert _rows(path, "terminal_records") == ters
    command.downgrade(config, BEFORE)
    assert _rows(path, "tech_operation_records", "WHERE tab = 'ter'") == ters
    command.upgrade(config, AFTER)
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT count(*) FROM equipment_operation_links").fetchone()[0] > 0
        assert connection.execute("SELECT count(*) FROM tech_operation_records WHERE tab = 'ter'").fetchone() == (0,)
    # Seeded at 0253 (head-1 of the next migration): no shared-table row of a base with a table of its own.
    fresh = tmp_path / "seeded-0253.db"
    command.upgrade(_config(fresh), AFTER)
    engine = create_engine(f"sqlite+pysqlite:///{fresh.as_posix()}")
    try:
        seed(engine)
    finally:
        engine.dispose()
    with sqlite3.connect(fresh) as connection:
        assert connection.execute("SELECT DISTINCT tab FROM tech_operation_records").fetchall() == [("op",)]
        assert connection.execute("SELECT count(*) FROM terminal_records").fetchone()[0] > 0
        orphans = connection.execute(
            "SELECT count(*) FROM reference_records r WHERE NOT EXISTS (SELECT 1 FROM tech_operation_records t WHERE"
            " t.id = r.id AND t.tab = r.tab) AND NOT EXISTS (SELECT 1 FROM terminal_records t WHERE t.id = r.id)"
            " AND NOT EXISTS (SELECT 1 FROM lug_records t WHERE t.id = r.id)").fetchone()
        assert orphans == (0,)
