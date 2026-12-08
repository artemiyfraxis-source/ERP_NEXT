"""Диаметры СПР.КАБ — у каждой базы своя таблица (0256): «СПР.КАБ · коаксиал» в `coax_dia_records`, «СПР.КАБ · AWG» в
`awg_dia_records`. Записи живут только там, репозиторий читает и пишет их там (генератор ЭТК получает D1–D3 в том же
порядке), перенос между базами сохраняет id и запись реестра, перезагрузка зеркала кладёт их туда же. Журнал «Склад →
база данных» на диаметры не ссылается (его CHECK не пускает эти базы) и миграцией не трогается. Миграция: копия с
теми же id по каждой базе, сверка, отказ без изменений на расхождении с реестром в любой одной базе и на ключе
операции, откат обеих."""

import importlib.util
import inspect
import sqlite3
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from sqlalchemy import select

from app.modules.references.application import coax_dia_rows
from app.modules.references.domain import ReferenceValidationError, TechOperationTab
from app.modules.references.infrastructure import (
    AwgDiaRecordRow, CoaxDiaRecordRow, RECORD_ROWS, SqlAlchemyReferencesUnitOfWork, TechOperationRecordRow,
)
from app.workflows import etk_refresh
from tests.references.test_reference_registry import (  # noqa: F401 — fixtures
    NOW, _live, _record, _registry, _save, sessions,
)
from tests.references.test_stock_links_migration import LOT, _insert
from tests.shipping.test_pack_decision_migration import _config

ROWS = {"kab_coax": CoaxDiaRecordRow, "kab_awg": AwgDiaRecordRow}
TABLES = {"kab_coax": "coax_dia_records", "kab_awg": "awg_dia_records"}


def _where(sessions, record_id) -> set[str]:
    """The tables holding `record_id` (the shared one included)."""
    with sessions() as session:
        return {model.__tablename__ for model in (TechOperationRecordRow, *ROWS.values())
                if session.get(model, record_id) is not None}


def test_the_two_diameter_bases_have_their_own_tables():
    assert {tab: RECORD_ROWS[tab] for tab in ROWS} == ROWS
    assert {tab: model.__tablename__ for tab, model in ROWS.items()} == TABLES
    # The structured AWG table (0089) keeps its name and stays apart.
    assert "wire_gauges" not in TABLES.values()
    # After 0256 the shared table keeps only БД.ОП, БД.МАТ and the frozen БД.ОБ archive.
    assert {tab.value for tab in TechOperationTab} - set(RECORD_ROWS) >= {"op", "ob"}
    assert not {"op", "ob"} & set(RECORD_ROWS)  # «Материалы»: live rows own a table since 0260, the archive stays


@pytest.mark.parametrize("tab", list(ROWS))
def test_diameter_records_live_only_in_their_own_table(sessions, tab):
    record = _record(tab, "RG-316", Кабель="RG-316", D1="0,5")
    _save(sessions, record)
    assert _where(sessions, record.id) == {TABLES[tab]}
    assert _registry(sessions) == {record.id: tab} == _live(sessions)

    _save(sessions, replace(record, fields={**record.fields, "D1": "0,51"}))
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        assert uow.tech_operations.get(record.id).fields["D1"] == "0,51"
        assert [item.id for item in uow.tech_operations.list(tab=TechOperationTab(tab), query="rg-316", limit=5)] == [
            record.id]
        assert uow.tech_operations.counts() == {TechOperationTab(tab): 1}
        uow.tech_operations.delete(record.id)
        uow.commit()
    assert _where(sessions, record.id) == set()
    assert _registry(sessions) == {}


def test_the_etk_generator_reads_the_coax_diameters_in_their_order(sessions):
    rows = [_record("kab_coax", f"RG-{index}", Кабель=f"RG-{index}", D1=str(index)) for index in (3, 1, 2)]
    _save(sessions, *(replace(row, sort_key=f"0000{index}") for index, row in enumerate(rows)))
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        assert [row["Кабель"] for row in coax_dia_rows(uow)][:3] == ["RG-3", "RG-1", "RG-2"]


@pytest.mark.parametrize("target", ["kab_awg", "op"])
def test_a_move_from_coax_diameters_and_back_keeps_the_id(sessions, target):
    record = _record("kab_coax", "RG-316")
    _save(sessions, record)
    _save(sessions, replace(record, tab=TechOperationTab(target)))
    assert _where(sessions, record.id) == {TABLES.get(target, "tech_operation_records")}
    assert _registry(sessions) == {record.id: target} == _live(sessions)
    _save(sessions, replace(record, tab=TechOperationTab.KAB_COAX))
    assert _where(sessions, record.id) == {"coax_dia_records"}
    assert _registry(sessions) == {record.id: "kab_coax"} == _live(sessions)


@pytest.mark.parametrize("tab", list(ROWS))
def test_no_diameter_row_goes_back_into_the_shared_table(sessions, tab):
    with sessions() as session:
        session.add(TechOperationRecordRow(id=uuid4(), tab=tab, display_text="x", normalized_search="x",
                                           source_sheet="", sort_key="x", fields={}))
        with pytest.raises(ReferenceValidationError, match=TABLES[tab]):
            session.flush()


def test_a_mirror_reload_puts_diameter_rows_into_their_tables(sessions):
    loaded = {tab: replace(_record(tab, f"Строка {tab}"), mirror_key=f"m-{tab}", edited_in_erp=False) for tab in ROWS}
    op = replace(_record("op", "Обжим"), mirror_key="m-op", edited_in_erp=False)

    def load(*records, **options):
        with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
            uow.tech_operations.replace(records, schema_version=1, source_updated_at=None, imported_at=NOW, **options)
            uow.commit()

    load(*loaded.values(), op)
    assert {tab: _where(sessions, record.id) for tab, record in loaded.items()} == {
        tab: {TABLES[tab]} for tab in ROWS}
    coax = loaded["kab_coax"]
    _save(sessions, replace(coax, fields={**coax.fields, "D1": "0,5"}, edited_in_erp=True))
    load(*(replace(record, id=uuid4()) for record in loaded.values()), replace(op, id=uuid4()), preserve_erp_edits=True)
    with sessions() as session:  # the ERP edit survives under its id; the rest reloaded, each in its own table
        assert {row.id: row.fields.get("D1") for row in session.scalars(select(CoaxDiaRecordRow))} == {coax.id: "0,5"}
        assert all(len(session.scalars(select(model)).all()) == 1 for model in ROWS.values())
        assert session.scalars(select(TechOperationRecordRow.tab)).all() == ["op"]
    load(op)  # a reload without the diameter tables drops them
    with sessions() as session:
        assert all(session.scalars(select(model)).all() == [] for model in ROWS.values())
    assert sorted(_registry(sessions).values()) == ["op"]


@pytest.mark.parametrize("tab", list(ROWS))
def test_a_diameter_write_queues_the_etk_refresh(sessions, tab):
    with sessions() as session:
        session.add(ROWS[tab](id=uuid4(), tab=tab, display_text="x", normalized_search="x", source_sheet="",
                              sort_key="x", fields={}))
        assert TABLES[tab] in etk_refresh._touched(session)[etk_refresh.REASON_REFERENCE]


# --- the migration ---

BEFORE = "0255_cable_records"
AFTER = "0256_dia_records"
COLUMNS = "id, tab, display_text, normalized_search, source_sheet, sort_key, fields, mirror_key, edited_in_erp"
COUNTS = {"kab_coax": 3, "kab_awg": 2}


def _migration():
    path = Path(__file__).resolve().parents[2] / "migrations" / "versions" / "0256_dia_records.py"
    spec = importlib.util.spec_from_file_location("migration_0256", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _row(connection, table, identifier, tab, fields="{}", *, register=True):
    connection.execute(f"INSERT INTO {table} ({COLUMNS}) VALUES (?, ?, ?, ?, '', ?, ?, ?, ?)",
                       (identifier, tab, f"Строка {tab}", tab, f"k-{identifier}", fields, f"m-{identifier[:6]}", 1))
    if register:
        connection.execute("INSERT INTO reference_records (id, tab) VALUES (?, ?)", (identifier, tab))


def _seeded(tmp_path, monkeypatch, *, stray=None):
    """Rows of both diameter bases in the shared table, a coax cable and a БД.ОП operation beside them; `stray` — one
    more row of that base without its registry row."""
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "dia.db"
    config = _config(path)
    command.upgrade(config, BEFORE)
    ids = {tab: [uuid4().hex for _ in range(count)] for tab, count in COUNTS.items()}
    ids.update(cab_coax=[uuid4().hex], op=[uuid4().hex], stray=[uuid4().hex])
    with sqlite3.connect(path) as connection:
        connection.execute(
            "INSERT INTO warehouse_lots (id, version, warehouse, grn, package, article, series, name, item_type, purpose,"
            " unit, storage_location, inbound, written_off, reserved, source_receiving_ids)"
            " VALUES (?, 1, 'ЦАР', 'FRX.26.0000042', '', 'RG316', '', 'Кабель', '', '', 'м', '', 5, 0, 0, '[]')",
            (LOT,))
        for tab in COUNTS:
            for index, identifier in enumerate(ids[tab]):
                _row(connection, "tech_operation_records", identifier, tab, f'{{"Кабель": "{tab}-{index}"}}')
        _row(connection, "coax_cable_records", ids["cab_coax"][0], "cab_coax")
        _row(connection, "tech_operation_records", ids["op"][0], "op")
        if stray:
            _row(connection, "tech_operation_records", ids["stray"][0], stray, register=False)
        _insert(connection, "j1", record=ids["cab_coax"][0], tab="cab_coax")  # the journal holds no diameter row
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


def test_migration_moves_both_diameter_bases_with_their_ids_and_rolls_back(tmp_path, monkeypatch, capsys):
    path, config, ids = _seeded(tmp_path, monkeypatch)
    moving = {tab: _rows(path, "tech_operation_records", f"WHERE tab = '{tab}'") for tab in COUNTS}
    assert {tab: len(rows) for tab, rows in moving.items()} == COUNTS
    tech, cables = _dump(path, "tech_operation_records"), _dump(path, "coax_cable_records")
    registry, journal = _dump(path, "reference_records"), _dump(path, "reference_stock_links")

    command.upgrade(config, AFTER)
    printed = capsys.readouterr().out
    for tab, count in COUNTS.items():
        assert (f"{tab} rows tech_operation_records {count} -> 0, {TABLES[tab]} 0 -> {count} (same ids); "
                f"reference_records {tab} {count} -> {count}; reference_stock_links rows with record_tab {tab} 0"
                ) in printed
        assert _rows(path, TABLES[tab]) == moving[tab]
    assert {row[0] for row in _rows(path, "tech_operation_records")} == set(ids["op"])
    assert _dump(path, "coax_cable_records") == cables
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
    assert _dump(path, "tech_operation_records") == tech and _dump(path, "coax_cable_records") == cables
    assert _dump(path, "reference_records") == registry and _dump(path, "reference_stock_links") == journal
    command.upgrade(config, AFTER)  # and again
    assert all(_rows(path, TABLES[tab]) == moving[tab] for tab in COUNTS)


@pytest.mark.parametrize("stray", list(COUNTS))
def test_migration_stops_on_a_mismatch_in_any_one_base_and_changes_nothing(tmp_path, monkeypatch, stray):
    path, config, ids = _seeded(tmp_path, monkeypatch, stray=stray)
    tech = _dump(path, "tech_operation_records")

    with pytest.raises(RuntimeError, match=rf"0256_dia_records остановлена, ничего не изменено: .*без записи "
                                           rf"в реестре: {ids['stray'][0]}; в реестре без строки: нет"):
        command.upgrade(config, AFTER)
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (BEFORE,)
    assert not set(TABLES.values()) & _table_names(path)
    assert _dump(path, "tech_operation_records") == tech


def test_migration_stops_on_an_odd_diameter_row_and_changes_nothing(tmp_path, monkeypatch):
    path, config, ids = _seeded(tmp_path, monkeypatch)
    with sqlite3.connect(path) as connection:
        connection.execute("UPDATE tech_operation_records SET material_group = 'x' WHERE id = ?", (ids["kab_awg"][1],))
    tech = _dump(path, "tech_operation_records")
    with pytest.raises(RuntimeError, match=r"остановлена, ничего не изменено: у 1 строк «СПР.КАБ · AWG» есть архив"):
        command.upgrade(config, AFTER)
    assert not set(TABLES.values()) & _table_names(path)
    assert _dump(path, "tech_operation_records") == tech


def test_migration_stops_when_an_operation_link_points_at_a_diameter_row(tmp_path, monkeypatch):
    """`equipment_operation_links.operation_id` → tech_operation_records ON DELETE CASCADE: the move would delete it."""
    path, config, ids = _seeded(tmp_path, monkeypatch)
    model = uuid4().hex
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA foreign_keys = OFF")
        columns = [row[1] for row in connection.execute("PRAGMA table_info(equipment_operation_links)")]
        values = {"operation_id": ids["kab_coax"][0], "op_column": "Машина", "position": 0, "model_id": model}
        connection.execute(f"INSERT INTO equipment_operation_links ({', '.join(columns)}) VALUES "
                           f"({', '.join('?' for _ in columns)})", [values.get(name, "") for name in columns])
    tech = _dump(path, "tech_operation_records")

    with pytest.raises(RuntimeError, match=rf"0256_dia_records остановлена, ничего не изменено: "
                                           rf"equipment_operation_links.operation_id ссылается на 1 строк "
                                           rf"«СПР.КАБ · коаксиал» — {ids['kab_coax'][0]}"):
        command.upgrade(config, AFTER)
    assert _dump(path, "tech_operation_records") == tech
    assert not set(TABLES.values()) & _table_names(path)
    assert len(_dump(path, "equipment_operation_links")) == 1


def test_the_migration_keeps_diameter_rows_out_of_the_shared_table_on_postgresql():
    module = _migration()
    assert module.down_revision == BEFORE
    assert module.NOT_TAB == {tab: f"ck_tech_operation_records_not_{tab}" for tab in COUNTS}
    assert {tab: name for tab, (name, _label) in module.TABS.items()} == TABLES
    assert module.MOVED_ROWS == {"tech_operation_records": tuple(TABLES.values())}
    assert all(len(name) <= 63 for name in module.NOT_TAB.values())
    for model in ROWS.values():
        assert set(module.COLUMNS) == {column.name for column in model.__table__.columns}
    assert module.DESTRUCTIVE is False
    upgrade, downgrade = inspect.getsource(module.upgrade), inspect.getsource(module.downgrade)
    assert "ADD CONSTRAINT {NOT_TAB[tab]} CHECK (tab <> '{tab}')" in upgrade
    assert upgrade.count("SET CONSTRAINTS ALL IMMEDIATE") == 1
    assert upgrade.index("_guard(") < upgrade.index("op.create_table(")
    assert upgrade.index("SET CONSTRAINTS ALL IMMEDIATE") < upgrade.index("ADD CONSTRAINT {NOT_TAB[tab]}")
    assert "DROP CONSTRAINT IF EXISTS {NOT_TAB[tab]}" in downgrade


def test_rows_seeded_at_0255_go_through_0256_and_back(tmp_path, monkeypatch):
    """The CI migrations job: seed head-1, upgrade, downgrade, upgrade (tests.migrations.seed_any_revision); registered
    diameter rows added by hand move, the seeded operation links keep pointing at БД.ОП rows."""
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
        assert connection.execute("SELECT count(*) FROM tech_operation_records WHERE tab IN ('kab_coax', 'kab_awg')"
                                  ).fetchone() == (0,)
    # Seeded at 0256 (head-1 of the next migration): the shared table holds only БД.ОП / БД.МАТ (and the БД.ОБ archive).
    fresh = tmp_path / "seeded-0256.db"
    command.upgrade(_config(fresh), AFTER)
    engine = create_engine(f"sqlite+pysqlite:///{fresh.as_posix()}")
    try:
        seed(engine)
    finally:
        engine.dispose()
    owned = ("terminal_records", "lug_records", "coax_connector_records", "wire_records", "coax_cable_records",
             "multi_cable_records", "lan_cable_records", *TABLES.values())
    with sqlite3.connect(fresh) as connection:
        assert {row[0] for row in connection.execute("SELECT DISTINCT tab FROM tech_operation_records")} <= {
            "op", "mat", "ob"}
        assert connection.execute("SELECT count(*) FROM tech_operation_records WHERE tab = 'op'").fetchone()[0] > 0
        assert all(connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0] > 0 for table in TABLES.values())
        orphans = connection.execute(
            "SELECT count(*) FROM reference_records r WHERE NOT EXISTS (SELECT 1 FROM tech_operation_records t WHERE"
            " t.id = r.id AND t.tab = r.tab)" + "".join(
                f" AND NOT EXISTS (SELECT 1 FROM {table} t WHERE t.id = r.id)" for table in owned)).fetchone()
        assert orphans == (0,)
