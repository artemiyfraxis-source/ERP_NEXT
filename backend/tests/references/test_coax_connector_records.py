"""«Коаксиальные разъёмы» — своя таблица `coax_connector_records` (0254): записи базы живут только там, репозиторий читает
и пишет их там, журнал «Склад → база данных» по-прежнему находит запись, перезагрузка зеркала кладёт их туда же.
Миграция: копия с теми же id, сверка, отказ на расхождении с реестром и на ключе операции, откат."""

import importlib.util
import inspect
import sqlite3
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from sqlalchemy import select

from app.modules.references.domain import ReferenceValidationError, TechOperationTab
from app.modules.references.infrastructure import (
    CoaxConnectorRecordRow, RECORD_ROWS, SqlAlchemyReferencesUnitOfWork, TechOperationRecordRow,
)
from app.workflows import etk_refresh
from tests.references.test_reference_registry import (  # noqa: F401 — fixtures
    NOW, _journal, _link, _live, _record, _registry, _save, lot, sessions,
)
from tests.references.test_stock_links_migration import LOT, _insert
from tests.shipping.test_pack_decision_migration import _config


def _tables(sessions, record_id) -> tuple[bool, bool]:
    """(in tech_operation_records, in coax_connector_records)"""
    with sessions() as session:
        return (session.get(TechOperationRecordRow, record_id) is not None,
                session.get(CoaxConnectorRecordRow, record_id) is not None)


def test_coax_records_live_only_in_their_own_table(sessions):
    assert RECORD_ROWS["coax"] is CoaxConnectorRecordRow
    record = _record("coax", "SMA-J-RG316", coaxArticle="SMA-J-RG316")
    _save(sessions, record)
    assert _tables(sessions, record.id) == (False, True)
    assert _registry(sessions) == {record.id: "coax"} == _live(sessions)

    _save(sessions, replace(record, fields={**record.fields, "coaxWire": "RG316"}))
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        assert uow.tech_operations.get(record.id).fields["coaxWire"] == "RG316"
        assert [item.id for item in uow.tech_operations.list(tab=TechOperationTab.COAX, query="sma", limit=5)] == [record.id]
        assert uow.tech_operations.counts() == {TechOperationTab.COAX: 1}
        uow.tech_operations.delete(record.id)
        uow.commit()
    assert _tables(sessions, record.id) == (False, False)
    assert _registry(sessions) == {}


def test_the_journal_link_of_a_coax_record_still_resolves(sessions, lot):
    record = _record("coax", "SMA-J-RG316")
    _save(sessions, record)
    link = _link(sessions, lot, record)
    _save(sessions, replace(record, fields={**record.fields, "coaxWire": "RG316"}))
    assert _journal(sessions, link) == (record.id, "coax")
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        assert uow.tech_operations.get(record.id).tab is TechOperationTab.COAX


@pytest.mark.parametrize("target", ["op", "ter"])
def test_a_move_to_another_table_and_back_keeps_the_id(sessions, lot, target):
    record = _record("coax", "Переезд")
    _save(sessions, record)
    link = _link(sessions, lot, record)
    _save(sessions, replace(record, tab=TechOperationTab(target)))
    assert _tables(sessions, record.id) == ((True, False) if target == "op" else (False, False))
    assert _registry(sessions) == {record.id: target} == _live(sessions)
    _save(sessions, replace(record, tab=TechOperationTab.COAX))
    assert _tables(sessions, record.id) == (False, True)
    assert _registry(sessions) == {record.id: "coax"} == _live(sessions)
    assert _journal(sessions, link) == (record.id, "coax")


def test_no_coax_row_goes_back_into_the_shared_table(sessions):
    with sessions() as session:
        session.add(TechOperationRecordRow(id=uuid4(), tab="coax", display_text="x", normalized_search="x",
                                           source_sheet="", sort_key="x", fields={}))
        with pytest.raises(ReferenceValidationError, match="coax_connector_records"):
            session.flush()


def test_a_mirror_reload_puts_coax_rows_into_their_table(sessions):
    coax = replace(_record("coax", "SMA-J-RG316"), mirror_key="m-coax", edited_in_erp=False)
    op = replace(_record("op", "Обжим"), mirror_key="m-op", edited_in_erp=False)

    def load(*records, **options):
        with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
            uow.tech_operations.replace(records, schema_version=1, source_updated_at=None, imported_at=NOW, **options)
            uow.commit()

    load(coax, op)
    assert _tables(sessions, coax.id) == (False, True) and _tables(sessions, op.id) == (True, False)
    edited = replace(coax, fields={**coax.fields, "coaxWire": "RG316"}, edited_in_erp=True)
    _save(sessions, edited)
    load(replace(coax, id=uuid4()), replace(op, id=uuid4()), preserve_erp_edits=True)  # the ERP edit survives
    with sessions() as session:
        rows = session.scalars(select(CoaxConnectorRecordRow)).all()
        assert [(row.id, row.fields.get("coaxWire")) for row in rows] == [(coax.id, "RG316")]
    load(op)  # a reload without «Коаксиальные разъёмы» drops them
    with sessions() as session:
        assert session.scalars(select(CoaxConnectorRecordRow)).all() == []
    assert sorted(_registry(sessions).values()) == ["op"]


def test_a_coax_write_queues_the_etk_refresh(sessions):
    with sessions() as session:
        session.add(CoaxConnectorRecordRow(id=uuid4(), tab="coax", display_text="x", normalized_search="x",
                                           source_sheet="", sort_key="x", fields={}))
        assert "coax_connector_records" in etk_refresh._touched(session)[etk_refresh.REASON_REFERENCE]


# --- the migration ---

BEFORE = "0253_terminal_records"
AFTER = "0254_coax_connector_records"
COLUMNS = "id, tab, display_text, normalized_search, source_sheet, sort_key, fields, mirror_key, edited_in_erp"


def _migration():
    path = Path(__file__).resolve().parents[2] / "migrations" / "versions" / "0254_coax_connector_records.py"
    spec = importlib.util.spec_from_file_location("migration_0254", path)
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
    path = tmp_path / "coax.db"
    config = _config(path)
    command.upgrade(config, BEFORE)
    ids = {name: uuid4().hex for name in ("coax1", "coax2", "ter", "op", "stray")}
    with sqlite3.connect(path) as connection:
        connection.execute(
            "INSERT INTO warehouse_lots (id, version, warehouse, grn, package, article, series, name, item_type, purpose,"
            " unit, storage_location, inbound, written_off, reserved, source_receiving_ids)"
            " VALUES (?, 1, 'ЦАР', 'FRX.26.0000042', '', 'SMA-J-RG316', '', 'Разъём', '', '', 'шт', '', 5, 0, 0, '[]')",
            (LOT,))
        _row(connection, "tech_operation_records", ids["coax1"], "coax", '{"coaxArticle": "SMA-J-RG316"}')
        _row(connection, "tech_operation_records", ids["coax2"], "coax", '{"coaxArticle": "N-J-RG58"}')
        _row(connection, "terminal_records", ids["ter"], "ter")
        _row(connection, "tech_operation_records", ids["op"], "op")
        if unregistered:
            _row(connection, "tech_operation_records", ids["stray"], "coax", register=False)
        _insert(connection, "j1", record=ids["coax1"], tab="coax")
        _insert(connection, "j2", record=ids["ter"], tab="ter")
    return path, config, ids


def _rows(path, table, where=""):
    with sqlite3.connect(path) as connection:
        return sorted(connection.execute(f"SELECT {COLUMNS} FROM {table} {where}").fetchall())


def _dump(path, table):
    with sqlite3.connect(path) as connection:
        return sorted(connection.execute(f"SELECT * FROM {table}").fetchall())


def test_migration_moves_the_coax_rows_with_their_ids_and_rolls_back(tmp_path, monkeypatch, capsys):
    path, config, ids = _seeded(tmp_path, monkeypatch)
    coax = _rows(path, "tech_operation_records", "WHERE tab = 'coax'")
    assert len(coax) == 2
    tech, ters = _dump(path, "tech_operation_records"), _dump(path, "terminal_records")
    registry, journal = _dump(path, "reference_records"), _dump(path, "reference_stock_links")

    command.upgrade(config, AFTER)
    printed = capsys.readouterr().out
    assert ("coax rows tech_operation_records 2 -> 0, coax_connector_records 0 -> 2 (same ids); reference_records coax "
            "2 -> 2; reference_stock_links rows with record_tab coax 1") in printed
    assert _rows(path, "coax_connector_records") == coax
    assert _rows(path, "tech_operation_records", "WHERE tab = 'coax'") == []
    assert {row[0] for row in _rows(path, "tech_operation_records")} == {ids["op"]}
    assert _dump(path, "terminal_records") == ters
    assert _dump(path, "reference_records") == registry and _dump(path, "reference_stock_links") == journal
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        ddl = connection.execute("SELECT sql FROM sqlite_master WHERE name = 'coax_connector_records'").fetchone()[0]
        assert "ck_coax_connector_records_tab" in ddl and "fk_coax_connector_records_owner" in ddl
        with pytest.raises(sqlite3.IntegrityError):  # only «Коаксиальные разъёмы» here
            connection.execute(f"INSERT INTO coax_connector_records ({COLUMNS}) VALUES (?, 'ter', 'x', 'x', '', 'x', "
                               "'{}', '', 0)", (ids["stray"],))

    command.downgrade(config, BEFORE)
    assert "coax rows coax_connector_records 2 -> dropped, tech_operation_records 0 -> 2" in capsys.readouterr().out
    with sqlite3.connect(path) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert "coax_connector_records" not in tables
    assert _dump(path, "tech_operation_records") == tech and _dump(path, "terminal_records") == ters
    assert _dump(path, "reference_records") == registry and _dump(path, "reference_stock_links") == journal
    command.upgrade(config, AFTER)  # and again
    assert _rows(path, "coax_connector_records") == coax


def test_migration_stops_on_a_coax_row_outside_the_registry_and_changes_nothing(tmp_path, monkeypatch):
    path, config, ids = _seeded(tmp_path, monkeypatch, unregistered=True)
    tech = _dump(path, "tech_operation_records")

    with pytest.raises(RuntimeError, match=rf"0254_coax_connector_records остановлена, ничего не изменено: .*без записи "
                                           rf"в реестре: {ids['stray']}; в реестре без строки: нет"):
        command.upgrade(config, AFTER)
    with sqlite3.connect(path) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (BEFORE,)
    assert "coax_connector_records" not in tables
    assert _dump(path, "tech_operation_records") == tech


def test_migration_stops_when_an_operation_link_points_at_a_coax_row(tmp_path, monkeypatch):
    """`equipment_operation_links.operation_id` → tech_operation_records ON DELETE CASCADE: the move would delete it."""
    path, config, ids = _seeded(tmp_path, monkeypatch)
    model = uuid4().hex
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA foreign_keys = OFF")
        columns = [row[1] for row in connection.execute("PRAGMA table_info(equipment_operation_links)")]
        values = {"operation_id": ids["coax1"], "op_column": "Машина", "position": 0, "model_id": model}
        connection.execute(f"INSERT INTO equipment_operation_links ({', '.join(columns)}) VALUES "
                           f"({', '.join('?' for _ in columns)})", [values.get(name, "") for name in columns])
    tech = _dump(path, "tech_operation_records")

    with pytest.raises(RuntimeError, match=rf"0254_coax_connector_records остановлена, ничего не изменено: "
                                           rf"equipment_operation_links.operation_id ссылается на 1 строк "
                                           rf"«Коаксиальных разъёмов» — {ids['coax1']}"):
        command.upgrade(config, AFTER)
    assert _dump(path, "tech_operation_records") == tech
    assert len(_dump(path, "equipment_operation_links")) == 1


def test_the_migration_keeps_coax_rows_out_of_the_shared_table_on_postgresql():
    module = _migration()
    assert (module.NOT_COAX, module.TAB, module.MOVED_ROWS) == (
        "ck_tech_operation_records_not_coax", "coax", {"tech_operation_records": ("coax_connector_records",)})
    assert set(module.COLUMNS) == {column.name for column in CoaxConnectorRecordRow.__table__.columns}
    assert module.DESTRUCTIVE is False
    upgrade, downgrade = inspect.getsource(module.upgrade), inspect.getsource(module.downgrade)
    assert "ADD CONSTRAINT {NOT_COAX} CHECK (tab <> '{TAB}')" in upgrade
    assert upgrade.index("SET CONSTRAINTS ALL IMMEDIATE") < upgrade.index("ADD CONSTRAINT {NOT_COAX}")
    assert "DROP CONSTRAINT IF EXISTS {NOT_COAX}" in downgrade


def test_rows_seeded_at_0253_go_through_0254_and_back(tmp_path, monkeypatch):
    """The CI migrations job: seed head-1, upgrade, downgrade, upgrade (tests.migrations.seed_any_revision); the seeded
    shared table holds БД.ОП rows only, the operation links point at them; registered coax rows added by hand move."""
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
    with sqlite3.connect(path) as connection:
        for _ in range(3):
            _row(connection, "tech_operation_records", uuid4().hex, "coax")
    coax = _rows(path, "tech_operation_records", "WHERE tab = 'coax'")
    assert len(coax) == 3
    command.upgrade(config, AFTER)
    assert _rows(path, "coax_connector_records") == coax
    command.downgrade(config, BEFORE)
    assert _rows(path, "tech_operation_records", "WHERE tab = 'coax'") == coax
    command.upgrade(config, AFTER)
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT count(*) FROM equipment_operation_links").fetchone()[0] > 0
        assert connection.execute("SELECT count(*) FROM tech_operation_records WHERE tab = 'coax'").fetchone() == (0,)
    # Seeded at 0254 (head-1 of the next migration): no shared-table row of a base with a table of its own.
    fresh = tmp_path / "seeded-0254.db"
    command.upgrade(_config(fresh), AFTER)
    engine = create_engine(f"sqlite+pysqlite:///{fresh.as_posix()}")
    try:
        seed(engine)
    finally:
        engine.dispose()
    with sqlite3.connect(fresh) as connection:
        assert connection.execute("SELECT DISTINCT tab FROM tech_operation_records").fetchall() == [("op",)]
        assert connection.execute("SELECT count(*) FROM coax_connector_records").fetchone()[0] > 0
        orphans = connection.execute(
            "SELECT count(*) FROM reference_records r WHERE NOT EXISTS (SELECT 1 FROM tech_operation_records t WHERE"
            " t.id = r.id AND t.tab = r.tab)" + "".join(
                f" AND NOT EXISTS (SELECT 1 FROM {table} t WHERE t.id = r.id)"
                for table in ("terminal_records", "lug_records", "coax_connector_records"))).fetchone()
        assert orphans == (0,)
