"""«Материалы» (БД.МАТ) — живые строки в своей таблице (0260): `consumable_records`. Живая запись живёт только там,
репозиторий читает и пишет её там с той же формой (группа «other», статус «unknown»), перенос в «Термоусадку» /
«Оболочки» и обратно сохраняет id, запись реестра и журнал, перезагрузка зеркала кладёт строки туда же. Архив 0183
(`material_archived`) остаётся замороженным в общей таблице, вне реестра и вне списков — как и до 0260. Миграция: копия
живых строк с теми же id, архив не трогается, отказ без изменений на чужой группе / статусе / модели и на расхождении с
реестром, откат с группой «other» и статусом «unknown»."""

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
    ConsumableRecordRow, CoveringRecordRow, HeatShrinkRecordRow, RECORD_ROWS, ReferenceStockLinkRow,
    SqlAlchemyReferencesUnitOfWork, TechOperationRecordRow,
)
from app.workflows import etk_refresh
from tests.references.test_reference_registry import (  # noqa: F401 — fixtures
    NOW, _journal, _link, _live, _record, _registry, _save, lot, sessions,
)
from tests.references.test_stock_links_migration import LOT, _insert
from tests.shipping.test_pack_decision_migration import _config

TABLE = "consumable_records"
SOLDER = {"Наименование": "Припой ПОС-61", "Группа": "припой/флюс"}


def _where(sessions, record_id) -> set[str]:
    """The tables holding `record_id` (the shared one and the two material catalogs included)."""
    with sessions() as session:
        return {model.__tablename__ for model in (TechOperationRecordRow, ConsumableRecordRow, HeatShrinkRecordRow,
                                                  CoveringRecordRow) if session.get(model, record_id) is not None}


def _archived(sessions, **fields):
    """A frozen 0183 archive row: handed to «Термоусадка», classified, outside the registry."""
    row = TechOperationRecordRow(id=uuid4(), tab="mat", display_text="ТУТ 8/4 архив", normalized_search="тут 8/4 архив",
                                 source_sheet="", sort_key="ТУТ 8/4", fields={"Наименование": "ТУТ 8/4", **fields},
                                 material_archived=True, material_group="tut", classification_status="classified")
    with sessions() as session:
        session.add(row)
        session.commit()
    return row.id


def test_live_materials_have_their_own_table():
    assert RECORD_ROWS["mat"] is ConsumableRecordRow and ConsumableRecordRow.__tablename__ == TABLE
    assert {column.name for column in ConsumableRecordRow.__table__.columns} == {
        "id", "tab", "display_text", "normalized_search", "source_sheet", "sort_key", "fields", "mirror_key",
        "edited_in_erp"}
    # After 0260 the shared table keeps only БД.ОП, the «Материалы» archive and the frozen БД.ОБ archive.
    assert not {"op", "ob"} & set(RECORD_ROWS)


def test_a_live_material_lives_only_in_its_table_with_the_same_record_shape(sessions):
    record = _record("mat", "Припой ПОС-61", **SOLDER)
    _save(sessions, record)
    assert _where(sessions, record.id) == {TABLE}
    assert _registry(sessions) == {record.id: "mat"} == _live(sessions)

    _save(sessions, replace(record, fields={**record.fields, "Примечание": "правка"}))
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        got = uow.tech_operations.get(record.id)
        assert (got.tab, got.fields["Примечание"]) == (TechOperationTab.MATERIAL, "правка")
        assert (got.material_group, got.classification_status, got.equipment_model_id) == ("other", "unknown", None)
        [listed] = uow.tech_operations.list(tab=TechOperationTab.MATERIAL, query="пос-61", limit=5)
        assert (listed.id, listed.material_group, listed.classification_status) == (record.id, "other", "unknown")
        assert uow.tech_operations.counts() == {TechOperationTab.MATERIAL: 1}
        uow.tech_operations.delete(record.id)
        uow.commit()
    assert _where(sessions, record.id) == set()
    assert _registry(sessions) == {}


def test_the_archive_stays_frozen_in_the_shared_table_and_out_of_the_lists(sessions):
    live = _record("mat", "Флюс ФКСп", Наименование="Флюс ФКСп", Группа="припой/флюс")
    _save(sessions, live)
    archived = _archived(sessions)
    assert _where(sessions, archived) == {"tech_operation_records"}
    assert _registry(sessions) == {live.id: "mat"} == _live(sessions)
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        assert uow.tech_operations.get(archived) is None
        assert [item.id for item in uow.tech_operations.list(tab=TechOperationTab.MATERIAL, query="", limit=10)] == [
            live.id]
        assert [item.id for item in uow.tech_operations.list(tab=None, query="тут", limit=10)] == []
        assert uow.tech_operations.counts() == {TechOperationTab.MATERIAL: 1}


def test_no_live_material_goes_back_into_the_shared_table(sessions):
    with sessions() as session:
        session.add(TechOperationRecordRow(id=uuid4(), tab="mat", display_text="x", normalized_search="x",
                                           source_sheet="", sort_key="x", fields={}, material_group="other",
                                           classification_status="unknown"))
        with pytest.raises(ReferenceValidationError, match=TABLE):
            session.flush()


@pytest.mark.parametrize(("group", "target", "table", "column"), [
    ("ТУТ", "heat_shrink", "heat_shrink_records", "heat_shrink_id"),
    ("гофра", "cov", "covering_records", "covering_id"),
])
def test_a_move_to_a_material_catalog_keeps_the_id_and_the_journal(sessions, lot, group, target, table, column):
    record = _record("mat", "Материал")
    _save(sessions, record)
    link = _link(sessions, lot, record)

    _save(sessions, replace(record, fields={**record.fields, "Группа": group}))
    assert _where(sessions, record.id) == {table}  # the new row written, the live «Материалы» row deleted
    assert _registry(sessions) == {} == _live(sessions)
    with sessions() as session:
        row = session.get(ReferenceStockLinkRow, link)
        assert (getattr(row, column), row.record_id, row.record_tab) == (record.id, None, target)
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        assert uow.tech_operations.get(record.id).tab.value == target


@pytest.mark.parametrize(("group", "target", "table"), [
    ("ТУТ", "heat_shrink", "heat_shrink_records"), ("гофра", "cov", "covering_records")])
def test_a_material_moved_out_and_back_lands_in_its_table(sessions, lot, group, target, table):
    record = _record("mat", "Материал")
    _save(sessions, record)
    link = _link(sessions, lot, record)
    _save(sessions, replace(record, fields={**record.fields, "Группа": group}))
    assert _where(sessions, record.id) == {table}

    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:  # «Перенести в Материалы»: a move under the same id
        moved = uow.tech_operations._move(uow.tech_operations._row(record.id), ConsumableRecordRow,
                                          replace(record, tab=TechOperationTab.MATERIAL))
        assert isinstance(moved, ConsumableRecordRow)
        uow.commit()
    assert _where(sessions, record.id) == {TABLE}
    assert _registry(sessions) == {record.id: "mat"} == _live(sessions)
    assert _journal(sessions, link) == (record.id, "mat")


def test_a_mirror_reload_puts_live_materials_into_their_table(sessions):
    material = replace(_record("mat", "Припой", **SOLDER), mirror_key="m-mat", edited_in_erp=False)
    op = replace(_record("op", "Обжим"), mirror_key="m-op", edited_in_erp=False)
    archived = _archived(sessions)

    def load(*records, **options):
        with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
            uow.tech_operations.replace(records, schema_version=1, source_updated_at=None, imported_at=NOW, **options)
            uow.commit()

    load(material, op)
    assert _where(sessions, material.id) == {TABLE}
    _save(sessions, replace(material, fields={**material.fields, "Примечание": "ERP"}, edited_in_erp=True))
    load(replace(material, id=uuid4()), replace(op, id=uuid4()), preserve_erp_edits=True)
    with sessions() as session:  # the ERP edit survives under its id
        assert {row.id: row.fields.get("Примечание") for row in session.scalars(select(ConsumableRecordRow))} == {
            material.id: "ERP"}
    load(op)  # a reload without «Материалы» drops the live rows, never the archive
    with sessions() as session:
        assert session.scalars(select(ConsumableRecordRow)).all() == []
        assert sorted(session.scalars(select(TechOperationRecordRow.tab))) == ["mat", "op"]
        assert session.get(TechOperationRecordRow, archived).material_archived
    assert sorted(_registry(sessions).values()) == ["op"]


def test_a_live_material_write_queues_the_etk_refresh(sessions):
    with sessions() as session:
        session.add(ConsumableRecordRow(id=uuid4(), tab="mat", display_text="x", normalized_search="x", source_sheet="",
                                        sort_key="x", fields={}))
        assert TABLE in etk_refresh._touched(session)[etk_refresh.REASON_REFERENCE]


# --- the migration ---

BEFORE = "0259_misreceipt_to_finished"
AFTER = "0260_consumable_records"
COLUMNS = "id, tab, display_text, normalized_search, source_sheet, sort_key, fields, mirror_key, edited_in_erp"
LIVE = 3


def _migration():
    path = Path(__file__).resolve().parents[2] / "migrations" / "versions" / "0260_consumable_records.py"
    spec = importlib.util.spec_from_file_location("migration_0260", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _row(connection, identifier, *, archived=False, group="other", status="unknown", register=True, tab="mat"):
    connection.execute(
        f"INSERT INTO tech_operation_records ({COLUMNS}, material_archived, material_group, classification_status)"
        " VALUES (?, ?, ?, ?, '', ?, ?, ?, 1, ?, ?, ?)",
        (identifier, tab, f"Строка {identifier[:6]}", tab, f"k-{identifier}", '{"Группа": "припой/флюс"}',
         f"m-{identifier[:6]}", int(archived), group, status))
    if register:
        connection.execute("INSERT INTO reference_records (id, tab) VALUES (?, ?)", (identifier, tab))


def _seeded(tmp_path, monkeypatch, *, odd=None, stray=False):
    """Live and archived «Материалы» rows and a БД.ОП operation in the shared table; the journal holds a live material.
    `odd` — (group, status) of one more live row; `stray` — one more live row without its registry row."""
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "mat.db"
    config = _config(path)
    command.upgrade(config, BEFORE)
    ids = {"live": [uuid4().hex for _ in range(LIVE)], "archived": [uuid4().hex for _ in range(2)],
           "op": [uuid4().hex], "extra": [uuid4().hex]}
    with sqlite3.connect(path) as connection:
        connection.execute(
            "INSERT INTO warehouse_lots (id, version, warehouse, grn, package, article, series, name, item_type, purpose,"
            " unit, storage_location, inbound, written_off, reserved, source_receiving_ids)"
            " VALUES (?, 1, 'ЦАР', 'FRX.26.0000042', '', 'ПОС-61', '', 'Припой', '', '', 'кг', '', 5, 0, 0, '[]')",
            (LOT,))
        for identifier in ids["live"]:
            _row(connection, identifier)
        for identifier in ids["archived"]:
            _row(connection, identifier, archived=True, group="tut", status="classified", register=False)
        _row(connection, ids["op"][0], tab="op", group="", status="")
        if odd:
            _row(connection, ids["extra"][0], group=odd[0], status=odd[1])
        if stray:
            _row(connection, ids["extra"][0], register=False)
        _insert(connection, "j1", record=ids["live"][0], tab="mat")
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


def test_migration_moves_the_live_materials_keeps_the_archive_and_rolls_back(tmp_path, monkeypatch, capsys):
    path, config, ids = _seeded(tmp_path, monkeypatch)
    live = "WHERE tab = 'mat' AND material_archived = 0"
    moving = _rows(path, "tech_operation_records", live)
    assert len(moving) == LIVE
    archive = _dump(path, "tech_operation_records")
    archive = [row for row in archive if row[0] in ids["archived"] or row[0] in ids["op"]]
    tech = _dump(path, "tech_operation_records")
    registry, journal = _dump(path, "reference_records"), _dump(path, "reference_stock_links")

    command.upgrade(config, AFTER)
    printed = capsys.readouterr().out
    assert (f"live mat rows tech_operation_records {LIVE} -> 0, {TABLE} 0 -> {LIVE} (same ids); archived mat rows "
            f"tech_operation_records 2 -> 2; reference_records mat {LIVE} -> {LIVE}; reference_stock_links rows with "
            "record_tab mat 1") in printed
    assert _rows(path, TABLE) == moving
    assert _dump(path, "tech_operation_records") == archive  # the archive and БД.ОП as they were
    assert _dump(path, "reference_records") == registry and _dump(path, "reference_stock_links") == journal
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        ddl = connection.execute("SELECT sql FROM sqlite_master WHERE name = ?", (TABLE,)).fetchone()[0]
        assert f"ck_{TABLE}_tab" in ddl and f"fk_{TABLE}_owner" in ddl
        with pytest.raises(sqlite3.IntegrityError):  # only «Материалы» here
            connection.execute(f"INSERT INTO {TABLE} ({COLUMNS}) VALUES (?, 'op', 'x', 'x', '', 'x', '{{}}', '', 0)",
                               (ids["op"][0],))
        with pytest.raises(sqlite3.IntegrityError, match="frozen"):  # the archive stays frozen
            connection.execute("DELETE FROM tech_operation_records WHERE id = ?", (ids["archived"][0],))

    command.downgrade(config, BEFORE)
    printed = capsys.readouterr().out
    assert (f"live mat rows {TABLE} {LIVE} -> dropped, tech_operation_records 0 -> {LIVE}; archived mat rows "
            "tech_operation_records 2 -> 2") in printed
    assert TABLE not in _table_names(path)
    assert _dump(path, "tech_operation_records") == tech  # group «other», status «unknown» back
    assert _dump(path, "reference_records") == registry and _dump(path, "reference_stock_links") == journal
    command.upgrade(config, AFTER)  # and again
    assert _rows(path, TABLE) == moving


@pytest.mark.parametrize("odd", [("tut", "unknown"), ("other", "classified"), ("", "")])
def test_migration_stops_on_a_live_row_with_another_group_or_status_and_changes_nothing(tmp_path, monkeypatch, odd):
    path, config, ids = _seeded(tmp_path, monkeypatch, odd=odd)
    tech = _dump(path, "tech_operation_records")
    with pytest.raises(RuntimeError, match=rf"0260_consumable_records остановлена, ничего не изменено: у 1 живых строк "
                                           rf"«Материалы» есть модель .* — {ids['extra'][0]}"):
        command.upgrade(config, AFTER)
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (BEFORE,)
    assert TABLE not in _table_names(path)
    assert _dump(path, "tech_operation_records") == tech


def test_migration_stops_on_a_live_row_with_an_equipment_model_and_changes_nothing(tmp_path, monkeypatch):
    """The CHECK of 0171 already keeps a model off a non-БД.ОБ row; the guard still refuses one that got past it."""
    path, config, ids = _seeded(tmp_path, monkeypatch)
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA ignore_check_constraints = ON")
        connection.execute("UPDATE tech_operation_records SET equipment_model_id = ? WHERE id = ?",
                           (uuid4().hex, ids["live"][0]))
    tech = _dump(path, "tech_operation_records")
    with pytest.raises(RuntimeError, match=rf"0260_consumable_records остановлена, ничего не изменено: у 1 живых строк "
                                           rf"«Материалы» есть модель .* — {ids['live'][0]}"):
        command.upgrade(config, AFTER)
    assert TABLE not in _table_names(path)
    assert _dump(path, "tech_operation_records") == tech


def test_migration_stops_on_a_live_row_outside_the_registry_and_changes_nothing(tmp_path, monkeypatch):
    path, config, ids = _seeded(tmp_path, monkeypatch, stray=True)
    tech = _dump(path, "tech_operation_records")
    with pytest.raises(RuntimeError, match=rf"остановлена, ничего не изменено: живые строки «Материалы» не сошлись с "
                                           rf"реестром — без записи в реестре: {ids['extra'][0]}; в реестре без строки: нет"):
        command.upgrade(config, AFTER)
    assert TABLE not in _table_names(path)
    assert _dump(path, "tech_operation_records") == tech


def test_migration_stops_when_an_operation_link_points_at_a_live_material(tmp_path, monkeypatch):
    path, config, ids = _seeded(tmp_path, monkeypatch)
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA foreign_keys = OFF")
        columns = [row[1] for row in connection.execute("PRAGMA table_info(equipment_operation_links)")]
        values = {"operation_id": ids["live"][1], "op_column": "Машина", "position": 0, "model_id": uuid4().hex}
        connection.execute(f"INSERT INTO equipment_operation_links ({', '.join(columns)}) VALUES "
                           f"({', '.join('?' for _ in columns)})", [values.get(name, "") for name in columns])
    tech = _dump(path, "tech_operation_records")
    with pytest.raises(RuntimeError, match=rf"equipment_operation_links.operation_id ссылается на 1 живых строк "
                                           rf"«Материалы» — {ids['live'][1]}"):
        command.upgrade(config, AFTER)
    assert _dump(path, "tech_operation_records") == tech
    assert TABLE not in _table_names(path)


def test_the_migration_keeps_live_materials_out_of_the_shared_table_on_postgresql():
    module = _migration()
    assert module.down_revision == BEFORE and module.revision == AFTER
    assert module.LIVE_MAT_MOVED == "ck_tech_operation_records_live_mat_moved"
    assert module.MOVED_ROWS == {"tech_operation_records": (TABLE,)}
    assert set(module.COLUMNS) == {column.name for column in ConsumableRecordRow.__table__.columns}
    assert module.DESTRUCTIVE is False
    upgrade, downgrade = inspect.getsource(module.upgrade), inspect.getsource(module.downgrade)
    assert "ADD CONSTRAINT {LIVE_MAT_MOVED} CHECK (tab <> '{TAB}' OR \"\n                           \"material_archived)" \
        in upgrade
    assert upgrade.count("SET CONSTRAINTS ALL IMMEDIATE") == 1
    assert upgrade.index("_guard(") < upgrade.index("op.create_table(")
    assert upgrade.index("SET CONSTRAINTS ALL IMMEDIATE") < upgrade.index("ADD CONSTRAINT {LIVE_MAT_MOVED}")
    assert "DROP CONSTRAINT IF EXISTS {LIVE_MAT_MOVED}" in downgrade


def test_rows_seeded_at_0259_go_through_0260_and_back(tmp_path, monkeypatch):
    """The CI migrations job: seed head-1, upgrade, downgrade, upgrade (tests.migrations.seed_any_revision); live
    materials added by hand move, archived ones stay; seeded at 0260 the shared table holds no live «Материалы» row."""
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
        _row(connection, uuid4().hex)
        _row(connection, uuid4().hex, archived=True, group="tut", status="classified", register=False)
    live = "WHERE tab = 'mat' AND material_archived = 0"
    moving = _rows(path, "tech_operation_records", live)
    archived = _rows(path, "tech_operation_records", "WHERE material_archived = 1")
    command.upgrade(config, AFTER)
    assert _rows(path, TABLE) == moving
    command.downgrade(config, BEFORE)
    assert _rows(path, "tech_operation_records", live) == moving
    command.upgrade(config, AFTER)
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT count(*) FROM equipment_operation_links").fetchone()[0] > 0
        assert connection.execute(f"SELECT count(*) FROM tech_operation_records {live}").fetchone() == (0,)
    assert _rows(path, "tech_operation_records", "WHERE material_archived = 1") == archived

    fresh = tmp_path / "seeded-0260.db"
    command.upgrade(_config(fresh), AFTER)
    engine = create_engine(f"sqlite+pysqlite:///{fresh.as_posix()}")
    try:
        seed(engine)
    finally:
        engine.dispose()
    with sqlite3.connect(fresh) as connection:
        assert connection.execute(f"SELECT count(*) FROM tech_operation_records {live}").fetchone() == (0,)
        assert connection.execute("SELECT count(*) FROM tech_operation_records WHERE tab = 'op'").fetchone()[0] > 0
        assert connection.execute(f"SELECT count(*) FROM {TABLE}").fetchone()[0] > 0
