"""Провода и кабели — у каждой базы своя таблица (0255): «Монтажные провода» в `wire_records`, «Коаксиальные кабели» в
`coax_cable_records`, «Многожильные кабели» в `multi_cable_records`, «Кабели Ethernet» в `lan_cable_records`. Записи живут
только там, репозиторий читает и пишет их там, перенос между базами («Перенести в …») сохраняет id и ссылку журнала,
перезагрузка зеркала кладёт их туда же. Миграция: копия с теми же id по каждой базе, сверка, отказ без изменений на
расхождении с реестром в любой одной базе и на ключе операции, откат всех четырёх."""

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
    CoaxCableRecordRow, LanCableRecordRow, MultiCableRecordRow, RECORD_ROWS, SqlAlchemyReferencesUnitOfWork,
    TechOperationRecordRow, WireRecordRow,
)
from app.workflows import etk_refresh
from tests.references.test_reference_registry import (  # noqa: F401 — fixtures
    NOW, _journal, _link, _live, _record, _registry, _save, lot, sessions,
)
from tests.references.test_stock_links_migration import LOT, _insert
from tests.shipping.test_pack_decision_migration import _config

ROWS = {"prov": WireRecordRow, "cab_coax": CoaxCableRecordRow, "cab_multi": MultiCableRecordRow,
        "cab_lan": LanCableRecordRow}
TABLES = {"prov": "wire_records", "cab_coax": "coax_cable_records", "cab_multi": "multi_cable_records",
          "cab_lan": "lan_cable_records"}


def _where(sessions, record_id) -> set[str]:
    """The tables holding `record_id` (the shared one included)."""
    with sessions() as session:
        return {model.__tablename__ for model in (TechOperationRecordRow, *ROWS.values())
                if session.get(model, record_id) is not None}


def test_the_four_bases_have_their_own_tables():
    assert {tab: RECORD_ROWS[tab] for tab in ROWS} == ROWS
    assert {tab: model.__tablename__ for tab, model in ROWS.items()} == TABLES
    # Unrelated structured tables (0089) keep their names.
    assert not {"coax_cables", "hookup_wires", "wire_gauges"} & set(TABLES.values())


@pytest.mark.parametrize("tab", list(ROWS))
def test_cable_records_live_only_in_their_own_table(sessions, tab):
    record = _record(tab, "UL1007 22AWG", Марка="UL1007 22AWG")
    _save(sessions, record)
    assert _where(sessions, record.id) == {TABLES[tab]}
    assert _registry(sessions) == {record.id: tab} == _live(sessions)

    _save(sessions, replace(record, fields={**record.fields, "Цвета": "красный"}))
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        assert uow.tech_operations.get(record.id).fields["Цвета"] == "красный"
        assert [item.id for item in uow.tech_operations.list(tab=TechOperationTab(tab), query="ul1007", limit=5)] == [
            record.id]
        assert uow.tech_operations.counts() == {TechOperationTab(tab): 1}
        uow.tech_operations.delete(record.id)
        uow.commit()
    assert _where(sessions, record.id) == set()
    assert _registry(sessions) == {}


@pytest.mark.parametrize("target", ["cab_coax", "cab_multi", "cab_lan", "op"])
def test_a_move_from_wires_and_back_keeps_the_id_and_the_journal(sessions, lot, target):
    record = _record("prov", "МГТФ 0,12")
    _save(sessions, record)
    link = _link(sessions, lot, record)
    _save(sessions, replace(record, tab=TechOperationTab(target)))
    assert _where(sessions, record.id) == {TABLES.get(target, "tech_operation_records")}
    assert _registry(sessions) == {record.id: target} == _live(sessions)
    assert _journal(sessions, link)[0] == record.id
    _save(sessions, replace(record, tab=TechOperationTab.WIRE))
    assert _where(sessions, record.id) == {"wire_records"}
    assert _registry(sessions) == {record.id: "prov"} == _live(sessions)
    assert _journal(sessions, link) == (record.id, "prov")


@pytest.mark.parametrize("tab", list(ROWS))
def test_no_cable_row_goes_back_into_the_shared_table(sessions, tab):
    with sessions() as session:
        session.add(TechOperationRecordRow(id=uuid4(), tab=tab, display_text="x", normalized_search="x",
                                           source_sheet="", sort_key="x", fields={}))
        with pytest.raises(ReferenceValidationError, match=TABLES[tab]):
            session.flush()


def test_a_mirror_reload_puts_cable_rows_into_their_tables(sessions):
    loaded = {tab: replace(_record(tab, f"Марка {tab}"), mirror_key=f"m-{tab}", edited_in_erp=False) for tab in ROWS}
    op = replace(_record("op", "Обжим"), mirror_key="m-op", edited_in_erp=False)

    def load(*records, **options):
        with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
            uow.tech_operations.replace(records, schema_version=1, source_updated_at=None, imported_at=NOW, **options)
            uow.commit()

    load(*loaded.values(), op)
    assert {tab: _where(sessions, record.id) for tab, record in loaded.items()} == {
        tab: {TABLES[tab]} for tab in ROWS}
    wire = loaded["prov"]
    _save(sessions, replace(wire, fields={**wire.fields, "Цвета": "синий"}, edited_in_erp=True))
    load(*(replace(record, id=uuid4()) for record in loaded.values()), replace(op, id=uuid4()), preserve_erp_edits=True)
    with sessions() as session:  # the ERP edit survives under its id; the rest reloaded, each in its own table
        assert {row.id: row.fields.get("Цвета") for row in session.scalars(select(WireRecordRow))} == {wire.id: "синий"}
        assert all(len(session.scalars(select(model)).all()) == 1 for model in ROWS.values())
        assert session.scalars(select(TechOperationRecordRow.tab)).all() == ["op"]
    load(op)  # a reload without wires and cables drops them
    with sessions() as session:
        assert all(session.scalars(select(model)).all() == [] for model in ROWS.values())
    assert sorted(_registry(sessions).values()) == ["op"]


@pytest.mark.parametrize("tab", list(ROWS))
def test_a_cable_write_queues_the_etk_refresh(sessions, tab):
    with sessions() as session:
        session.add(ROWS[tab](id=uuid4(), tab=tab, display_text="x", normalized_search="x", source_sheet="",
                              sort_key="x", fields={}))
        assert TABLES[tab] in etk_refresh._touched(session)[etk_refresh.REASON_REFERENCE]


# --- the migration ---

BEFORE = "0254_coax_connector_records"
AFTER = "0255_cable_records"
COLUMNS = "id, tab, display_text, normalized_search, source_sheet, sort_key, fields, mirror_key, edited_in_erp"
COUNTS = {"prov": 3, "cab_coax": 2, "cab_multi": 1, "cab_lan": 2}


def _migration():
    path = Path(__file__).resolve().parents[2] / "migrations" / "versions" / "0255_cable_records.py"
    spec = importlib.util.spec_from_file_location("migration_0255", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _row(connection, table, identifier, tab, fields="{}", *, register=True):
    connection.execute(f"INSERT INTO {table} ({COLUMNS}) VALUES (?, ?, ?, ?, '', ?, ?, ?, ?)",
                       (identifier, tab, f"Строка {tab}", tab, f"k-{identifier}", fields, f"m-{identifier[:6]}", 1))
    if register:
        connection.execute("INSERT INTO reference_records (id, tab) VALUES (?, ?)", (identifier, tab))


def _seeded(tmp_path, monkeypatch, *, stray=None):
    """Rows of every cable base in the shared table, a coax connector and a БД.ОП operation beside them; `stray` — one
    more row of that base without its registry row."""
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "cables.db"
    config = _config(path)
    command.upgrade(config, BEFORE)
    ids = {tab: [uuid4().hex for _ in range(count)] for tab, count in COUNTS.items()}
    ids.update(coax=[uuid4().hex], op=[uuid4().hex], stray=[uuid4().hex])
    with sqlite3.connect(path) as connection:
        connection.execute(
            "INSERT INTO warehouse_lots (id, version, warehouse, grn, package, article, series, name, item_type, purpose,"
            " unit, storage_location, inbound, written_off, reserved, source_receiving_ids)"
            " VALUES (?, 1, 'ЦАР', 'FRX.26.0000042', '', 'UL1007', '', 'Провод', '', '', 'м', '', 5, 0, 0, '[]')",
            (LOT,))
        for tab in COUNTS:
            for index, identifier in enumerate(ids[tab]):
                _row(connection, "tech_operation_records", identifier, tab, f'{{"Марка": "{tab}-{index}"}}')
        _row(connection, "coax_connector_records", ids["coax"][0], "coax")
        _row(connection, "tech_operation_records", ids["op"][0], "op")
        if stray:
            _row(connection, "tech_operation_records", ids["stray"][0], stray, register=False)
        _insert(connection, "j1", record=ids["prov"][0], tab="prov")
        _insert(connection, "j2", record=ids["cab_coax"][0], tab="cab_coax")
    return path, config, ids


def _rows(path, table, where=""):
    with sqlite3.connect(path) as connection:
        return sorted(connection.execute(f"SELECT {COLUMNS} FROM {table} {where}").fetchall())


def _dump(path, table):
    with sqlite3.connect(path) as connection:
        return sorted(connection.execute(f"SELECT * FROM {table}").fetchall())


def _table_names(path) -> set[str]:
    with sqlite3.connect(path) as connection:
        return {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def test_migration_moves_every_cable_base_with_its_ids_and_rolls_back(tmp_path, monkeypatch, capsys):
    path, config, ids = _seeded(tmp_path, monkeypatch)
    moving = {tab: _rows(path, "tech_operation_records", f"WHERE tab = '{tab}'") for tab in COUNTS}
    assert {tab: len(rows) for tab, rows in moving.items()} == COUNTS
    tech, coax = _dump(path, "tech_operation_records"), _dump(path, "coax_connector_records")
    registry, journal = _dump(path, "reference_records"), _dump(path, "reference_stock_links")

    command.upgrade(config, AFTER)
    printed = capsys.readouterr().out
    for tab, count in COUNTS.items():
        links = 1 if tab in ("prov", "cab_coax") else 0
        assert (f"{tab} rows tech_operation_records {count} -> 0, {TABLES[tab]} 0 -> {count} (same ids); "
                f"reference_records {tab} {count} -> {count}; reference_stock_links rows with record_tab {tab} {links}"
                ) in printed
        assert _rows(path, TABLES[tab]) == moving[tab]
    assert {row[0] for row in _rows(path, "tech_operation_records")} == set(ids["op"])
    assert _dump(path, "coax_connector_records") == coax
    assert _dump(path, "reference_records") == registry and _dump(path, "reference_stock_links") == journal
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        for tab, table in TABLES.items():
            ddl = connection.execute("SELECT sql FROM sqlite_master WHERE name = ?", (table,)).fetchone()[0]
            assert f"ck_{table}_tab" in ddl and f"fk_{table}_owner" in ddl
            with pytest.raises(sqlite3.IntegrityError):  # only its own base here
                connection.execute(f"INSERT INTO {table} ({COLUMNS}) VALUES (?, 'op', 'x', 'x', '', 'x', '{{}}', '', 0)",
                                   (ids["stray"][0],))

    command.downgrade(config, BEFORE)
    printed = capsys.readouterr().out
    for tab, count in COUNTS.items():
        assert f"{tab} rows {TABLES[tab]} {count} -> dropped, tech_operation_records 0 -> {count}" in printed
    assert not set(TABLES.values()) & _table_names(path)
    assert _dump(path, "tech_operation_records") == tech and _dump(path, "coax_connector_records") == coax
    assert _dump(path, "reference_records") == registry and _dump(path, "reference_stock_links") == journal
    command.upgrade(config, AFTER)  # and again
    assert all(_rows(path, TABLES[tab]) == moving[tab] for tab in COUNTS)


@pytest.mark.parametrize("stray", list(COUNTS))
def test_migration_stops_on_a_mismatch_in_any_one_base_and_changes_nothing(tmp_path, monkeypatch, stray):
    path, config, ids = _seeded(tmp_path, monkeypatch, stray=stray)
    tech = _dump(path, "tech_operation_records")

    with pytest.raises(RuntimeError, match=rf"0255_cable_records остановлена, ничего не изменено: .*без записи "
                                           rf"в реестре: {ids['stray'][0]}; в реестре без строки: нет"):
        command.upgrade(config, AFTER)
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (BEFORE,)
    assert not set(TABLES.values()) & _table_names(path)
    assert _dump(path, "tech_operation_records") == tech


def test_migration_stops_on_an_odd_cable_row_and_changes_nothing(tmp_path, monkeypatch):
    path, config, ids = _seeded(tmp_path, monkeypatch)
    with sqlite3.connect(path) as connection:
        connection.execute("UPDATE tech_operation_records SET material_group = 'x' WHERE id = ?", (ids["cab_lan"][1],))
    tech = _dump(path, "tech_operation_records")
    with pytest.raises(RuntimeError, match=rf"остановлена, ничего не изменено: у 1 строк «Кабелей Ethernet» есть архив"):
        command.upgrade(config, AFTER)
    assert not set(TABLES.values()) & _table_names(path)
    assert _dump(path, "tech_operation_records") == tech


def test_migration_stops_when_an_operation_link_points_at_a_cable_row(tmp_path, monkeypatch):
    """`equipment_operation_links.operation_id` → tech_operation_records ON DELETE CASCADE: the move would delete it."""
    path, config, ids = _seeded(tmp_path, monkeypatch)
    model = uuid4().hex
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA foreign_keys = OFF")
        columns = [row[1] for row in connection.execute("PRAGMA table_info(equipment_operation_links)")]
        values = {"operation_id": ids["cab_multi"][0], "op_column": "Машина", "position": 0, "model_id": model}
        connection.execute(f"INSERT INTO equipment_operation_links ({', '.join(columns)}) VALUES "
                           f"({', '.join('?' for _ in columns)})", [values.get(name, "") for name in columns])
    tech = _dump(path, "tech_operation_records")

    with pytest.raises(RuntimeError, match=rf"0255_cable_records остановлена, ничего не изменено: "
                                           rf"equipment_operation_links.operation_id ссылается на 1 строк "
                                           rf"«Многожильных кабелей» — {ids['cab_multi'][0]}"):
        command.upgrade(config, AFTER)
    assert _dump(path, "tech_operation_records") == tech
    assert not set(TABLES.values()) & _table_names(path)
    assert len(_dump(path, "equipment_operation_links")) == 1


def test_the_migration_keeps_cable_rows_out_of_the_shared_table_on_postgresql():
    module = _migration()
    assert module.NOT_TAB == {tab: f"ck_tech_operation_records_not_{tab}" for tab in COUNTS}
    assert {tab: name for tab, (name, _label) in module.TABS.items()} == TABLES
    assert module.MOVED_ROWS == {"tech_operation_records": tuple(TABLES.values())}
    assert all(len(name) <= 63 for name in module.NOT_TAB.values())
    for model in ROWS.values():
        assert set(module.COLUMNS) == {column.name for column in model.__table__.columns} - {"mark_twin_key", "color_key"}  # the last two: 0284
    assert module.DESTRUCTIVE is False
    upgrade, downgrade = inspect.getsource(module.upgrade), inspect.getsource(module.downgrade)
    assert "ADD CONSTRAINT {NOT_TAB[tab]} CHECK (tab <> '{tab}')" in upgrade
    assert upgrade.count("SET CONSTRAINTS ALL IMMEDIATE") == 1
    assert upgrade.index("_guard(") < upgrade.index("op.create_table(")
    assert upgrade.index("SET CONSTRAINTS ALL IMMEDIATE") < upgrade.index("ADD CONSTRAINT {NOT_TAB[tab]}")
    assert "DROP CONSTRAINT IF EXISTS {NOT_TAB[tab]}" in downgrade


def test_rows_seeded_at_0254_go_through_0255_and_back(tmp_path, monkeypatch):
    """The CI migrations job: seed head-1, upgrade, downgrade, upgrade (tests.migrations.seed_any_revision); registered
    cable rows added by hand move, the seeded operation links keep pointing at БД.ОП rows."""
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
        for tab in COUNTS:
            _row(connection, "tech_operation_records", uuid4().hex, tab)
    moving = {tab: _rows(path, "tech_operation_records", f"WHERE tab = '{tab}'") for tab in COUNTS}
    command.upgrade(config, AFTER)
    assert all(_rows(path, TABLES[tab]) == moving[tab] for tab in COUNTS)
    command.downgrade(config, BEFORE)
    assert all(_rows(path, "tech_operation_records", f"WHERE tab = '{tab}'") == moving[tab] for tab in COUNTS)
    command.upgrade(config, AFTER)
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT count(*) FROM equipment_operation_links").fetchone()[0] > 0
        assert connection.execute("SELECT count(*) FROM tech_operation_records WHERE tab IN ('prov', 'cab_coax', "
                                  "'cab_multi', 'cab_lan')").fetchone() == (0,)
    # Seeded at 0255 (head-1 of the next migration): no shared-table row of a base with a table of its own.
    fresh = tmp_path / "seeded-0255.db"
    command.upgrade(_config(fresh), AFTER)
    engine = create_engine(f"sqlite+pysqlite:///{fresh.as_posix()}")
    try:
        seed(engine)
    finally:
        engine.dispose()
    owned = ("terminal_records", "lug_records", "coax_connector_records", *TABLES.values())
    with sqlite3.connect(fresh) as connection:
        assert not {row[0] for row in connection.execute("SELECT DISTINCT tab FROM tech_operation_records")} & {
            "prov", "cab_coax", "cab_multi", "cab_lan", "coax", "ter", "lug"}
        assert all(connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0] > 0 for table in TABLES.values())
        orphans = connection.execute(
            "SELECT count(*) FROM reference_records r WHERE NOT EXISTS (SELECT 1 FROM tech_operation_records t WHERE"
            " t.id = r.id AND t.tab = r.tab)" + "".join(
                f" AND NOT EXISTS (SELECT 1 FROM {table} t WHERE t.id = r.id)" for table in owned)).fetchone()
        assert orphans == (0,)
