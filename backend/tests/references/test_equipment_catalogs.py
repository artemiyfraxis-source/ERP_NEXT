"""Physical catalog cutover, UUID ownership and all old equipment relation kinds."""

import json
import sqlite3
from dataclasses import replace
from datetime import datetime
from uuid import UUID, uuid4

import pytest
from alembic import command
from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.references.domain import EQUIPMENT_TABS, TechOperationRecord, TechOperationTab
from app.modules.references.equipment_catalogs import CATALOG_TABLES, CATALOG_TYPES
from app.modules.references.equipment_identity import SqlAlchemyEquipmentRepository
from app.modules.references.infrastructure import EquipmentUnitRow, SqlAlchemyTechOperationRepository
from tests.equipment_setup.test_unit_ids_migration import _unit, _setup_rows
from tests.shipping.test_pack_decision_migration import _config
from tests.references.test_api import references_api  # noqa: F401

KINDS = ("Оборудование", "Средства измерений", "Обеспечивающее оборудование", "Аппликаторы", "Матрицы", "Инструмент",
         "Обжимной инструмент", "Оборудование (ПР)")
RELATION_TABLES = ("equipment_unit_links", "equipment_setup_tasks", "equipment_setup_recipe_versions",
                   "production_active_resources", "production_resource_reservations", "production_resource_allocation_machines",
                   "equipment_models", "equipment_operation_links", "equipment_template_tools", "equipment_setup_commands")


def _table(connection, table: str, columns: tuple[str, ...] | None = None) -> tuple[tuple[str, ...], list]:
    """The rows of a table in the columns it had before the upgrade: a later migration may add a column (0216
    «Группа на экране» of equipment_models); what was there must stay as it was."""
    columns = columns or tuple(row[1] for row in connection.execute(f"PRAGMA table_info({table})"))
    return columns, sorted(connection.execute(f"SELECT {', '.join(columns)} FROM {table}").fetchall(), key=repr)


@pytest.fixture
def cutover_db(tmp_path, monkeypatch):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "catalogs.db"
    config = _config(path)
    command.upgrade(config, "0171_equipment_identity")
    ids = []
    with sqlite3.connect(path) as connection:
        for index, kind in enumerate(KINDS):
            unit_id = _unit(connection, f"ОБ.{index + 1:03}")
            fields = {"Тип": kind, "Инв. номер": f"ОБ.{index + 1:03}", "Наменование": "Исходное имя",
                      "Особое поле": "сохранить", "Подтип": "", "obType": kind}
            connection.execute("UPDATE tech_operation_records SET fields=?, mirror_key=?, edited_in_erp=1 WHERE id=?",
                               (json.dumps(fields, ensure_ascii=False), f"mirror-{index}", unit_id.hex))
            ids.append(unit_id)
        _setup_rows(connection, "ОБ.001", "ОБ.002")
        operation = uuid4()
        connection.execute("INSERT INTO tech_operation_records (id, tab, display_text, normalized_search, source_sheet, sort_key, fields)"
                           " VALUES (?, 'op', 'Операция', '', 'БД.ОП', '001', '{}')", (operation.hex,))
        model = connection.execute("SELECT equipment_model_id FROM tech_operation_records WHERE id=?", (ids[0].hex,)).fetchone()[0]
        connection.execute("INSERT INTO equipment_operation_links VALUES (?, 'Машина', 0, ?)", (operation.hex, model))
        connection.execute("INSERT INTO equipment_unit_links VALUES (?, 'tool', ?)", (ids[4].hex, ids[5].hex))
        connection.execute("INSERT INTO equipment_template_tools VALUES ('T1', 0, 'Станок', 'ОБ.001', 1, ?)", (model,))
        connection.execute("INSERT INTO reference_entries VALUES (?, 'custom_column', 'ob:Заметка', 'ob:заметка', 'Заметка', 0)",
                           (uuid4().hex,))
        connection.execute("INSERT INTO reference_stock_links (id, occurred_at, event, lot_id, warehouse, grn, package, article, name,"
                           " record_id, record_tab, record_text, changes, actor_id, actor_name)"
                           " VALUES (?, '2026-11-12', 'linked', ?, 'ЦАР', 'ГРН', '1', 'A', 'Имя', ?, 'ob', 'История', '[]', ?, 'Автор')",
                           (uuid4().hex, uuid4().hex, ids[0].hex, uuid4().hex))
    command.upgrade(config, "0178_rf_interfaces")
    return path, config, ids


@pytest.mark.parametrize("reclassified", [False, True], ids=["before-reclassify", "after-reclassify"])
def test_cutover_preserves_payloads_uuids_and_every_relation(cutover_db, reclassified):
    path, config, ids = cutover_db
    with sqlite3.connect(path) as connection:
        for index, kind, number in (
            (1, "Средства измерений" if reclassified else "Оборудование", "СИ.105" if reclassified else "ОБ.002"),
            (2, "Обеспечивающее оборудование" if reclassified else "Оборудование", "ОБ.003"),
        ):
            fields = json.loads(connection.execute("SELECT fields FROM tech_operation_records WHERE id=?", (ids[index].hex,)).fetchone()[0])
            fields.update({"Тип": kind, "obType": kind, "Инв. номер": number})
            connection.execute("UPDATE tech_operation_records SET fields=? WHERE id=?",
                               (json.dumps(fields, ensure_ascii=False), ids[index].hex))
        source = {row[0]: row for row in connection.execute("SELECT id, fields, mirror_key, edited_in_erp, equipment_model_id FROM tech_operation_records WHERE tab='ob'")}
        relations = {table: _table(connection, table) for table in RELATION_TABLES}
        assert all(rows for _, rows in relations.values()), "Every relation kind must have real rows before cutover"
    command.upgrade(config, "0216_equipment_screen_group")
    with sqlite3.connect(path) as connection:
        seen = set()
        for tab, table in CATALOG_TABLES.items():
            for row in connection.execute(f"SELECT id, fields, mirror_key, edited_in_erp, equipment_model_id FROM {table}"):
                assert row[0] not in seen
                seen.add(row[0])
                original = source[row[0]]
                assert json.loads(row[1]) == json.loads(original[1])
                assert row[2:] == original[2:]
        assert seen == {item.hex for item in ids}
        assert len(source) == connection.execute("SELECT count(*) FROM tech_operation_records WHERE tab='ob'").fetchone()[0]
        assert {table: _table(connection, table, columns) for table, (columns, _) in relations.items()} == relations
        assert connection.execute("SELECT catalog FROM equipment_units WHERE id=?", (ids[1].hex,)).fetchone()[0] == (
            "ob_measuring" if reclassified else "ob")
        assert connection.execute("SELECT catalog FROM equipment_units WHERE id=?", (ids[2].hex,)).fetchone()[0] == (
            "ob_support" if reclassified else "ob")
        for table in ("equipment_unit_links", "equipment_setup_tasks", "equipment_setup_recipe_versions",
                      "production_active_resources", "production_resource_reservations", "production_resource_allocation_machines"):
            targets = {row[2] for row in connection.execute(f"PRAGMA foreign_key_list({table})")}
            assert "equipment_units" in targets and "tech_operation_records" not in targets
        journal = connection.execute("SELECT record_id, equipment_unit_id, record_text FROM reference_stock_links").fetchone()
        assert journal == (None, ids[0].hex, "История")
        assert connection.execute("SELECT count(*) FROM reference_entries WHERE kind='custom_column'").fetchone()[0] == 6
        for sql in ("UPDATE tech_operation_records SET display_text='changed' WHERE tab='ob'",
                    "UPDATE tech_operation_records SET tab='op' WHERE tab='ob'",
                    "DELETE FROM tech_operation_records WHERE tab='ob'"):
            with pytest.raises(sqlite3.IntegrityError, match="frozen"):
                connection.execute(sql)


def test_untouched_cutover_downgrade_and_reupgrade_keep_every_relation(cutover_db):
    from tests.migrations.check_seeded_downgrade import evidence

    path, config, ids = cutover_db
    command.upgrade(config, "0180_equipment_catalogs_cutover")
    engine = create_engine(f"sqlite:///{path}")
    try:
        before = evidence(engine)
        command.downgrade(config, "0179_equipment_catalogs")
        with sqlite3.connect(path) as connection:
            assert connection.execute("SELECT count(*) FROM equipment_units").fetchone()[0] == 0
            assert connection.execute("SELECT count(*) FROM tech_operation_records WHERE tab='ob'").fetchone()[0] == len(ids)
            assert connection.execute("SELECT record_id, record_text FROM reference_stock_links").fetchone() == (ids[0].hex, "История")
        command.upgrade(config, "0180_equipment_catalogs_cutover")
        assert evidence(engine) == before
    finally:
        engine.dispose()


@pytest.mark.parametrize("change", ["edit", "delete", "insert", "binding"])
def test_cutover_downgrade_refuses_changed_live_data_without_any_mutation(cutover_db, change):
    from tests.migrations.check_seeded_downgrade import evidence

    path, config, ids = cutover_db
    # Snapshot 0180 itself: later downgrades may legitimately change schema before its guard is reached.
    command.upgrade(config, "0180_equipment_catalogs_cutover")
    engine = create_engine(f"sqlite:///{path}")
    try:
        # This is the 0180 rollback guard, not the current application schema. Mutate its
        # historical tables directly so later migrations cannot change what is exercised.
        if change != "binding":
            with sqlite3.connect(path) as connection:
                connection.row_factory = sqlite3.Row
                row = dict(connection.execute("SELECT * FROM equipment_machines WHERE id=?", (ids[7].hex,)).fetchone())
                if change == "edit":
                    fields = {**json.loads(row["fields"]), "Наменование": "Новое имя"}
                    connection.execute("UPDATE equipment_machines SET fields=? WHERE id=?", (json.dumps(fields), ids[7].hex))
                elif change == "delete":
                    connection.execute("DELETE FROM equipment_machines WHERE id=?", (ids[7].hex,))
                else:
                    row["id"] = uuid4().hex
                    row["fields"] = json.dumps({**json.loads(row["fields"]), "Инв. номер": "ОБ.900"})
                    connection.execute("INSERT INTO equipment_machines (" + ",".join(row) + ") VALUES (" +
                                       ",".join("?" for _ in row) + ")", tuple(row.values()))
        else:
            with sqlite3.connect(path) as connection:
                instrument_id = uuid4().hex
                connection.execute("INSERT INTO production_instruments (id, version, inventory_number, name, instrument_type, "
                    "kind, status) VALUES (?, 1, 'ОБ.002', 'Прибор', 'Вольтметр', 'Средство измерений', 'Поверка не подтверждена')",
                    (instrument_id,))
                connection.execute("INSERT INTO equipment_instrument_bindings VALUES (?, ?)", (ids[1].hex, instrument_id))
        before = evidence(engine)
        with pytest.raises(RuntimeError, match="cannot restore a stale archive"):
            command.downgrade(config, "0179_equipment_catalogs")
        assert evidence(engine) == before
    finally:
        engine.dispose()


def test_additive_schema_can_be_removed_before_cutover(cutover_db):
    path, config, _ = cutover_db
    command.upgrade(config, "0179_equipment_catalogs")
    command.downgrade(config, "0178_rf_interfaces")
    with sqlite3.connect(path) as connection:
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert not ({"equipment_units", "equipment_instrument_bindings", *CATALOG_TABLES.values()} & tables)
    command.upgrade(config, "0216_equipment_screen_group")


def test_unknown_type_blocks_before_any_copy(cutover_db):
    path, config, ids = cutover_db
    with sqlite3.connect(path) as connection:
        connection.execute("UPDATE tech_operation_records SET fields=? WHERE id=?",
                           (json.dumps({"Тип": "Непонятное", "Инв. номер": "ОБ.001"}), ids[0].hex))
    with pytest.raises(RuntimeError, match="unknown type") as error:
        command.upgrade(config, "0216_equipment_screen_group")
    assert ids[0].hex in str(error.value) or str(ids[0]) in str(error.value)
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT count(*) FROM equipment_units").fetchone()[0] == 0
