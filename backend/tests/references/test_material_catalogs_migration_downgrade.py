"""Second half of test_material_catalogs_migration.py (split for the CI shard balance, 04.12.2026); see that file for context."""

import importlib.util
import sqlite3
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command

from app.modules.references.material_catalogs import route

from tests.migrations.check_seeded_downgrade import evidence
from tests.references.test_stock_links_migration import _insert
from tests.references.test_material_catalogs_migration import (  # noqa: F401 — helpers and fixtures shared with the first half
    BEFORE,
    material_db,
)


@pytest.mark.parametrize("change", ["payload", "group", "status", "delete", "create", "move", "duplicate", "orphan_link"])
def test_lossy_downgrade_refuses_before_any_schema_or_data_change(material_db, change):
    path, config, ids, engine, _, _ = material_db
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA foreign_keys=ON")
        if change in ("payload", "group", "status"):
            assignment = {"payload": "fields='{}'", "group": "material_group='ttk'",
                          "status": "classification_status='unknown'"}[change]
            connection.execute(f"UPDATE heat_shrink_records SET {assignment} WHERE id=?", (ids[0],))
        elif change == "delete":
            connection.execute("DELETE FROM heat_shrink_records WHERE id=?", (ids[0],))
        elif change == "create":
            connection.execute("INSERT INTO heat_shrink_records SELECT ?,tab,display_text,normalized_search,source_sheet,"
                "sort_key,fields,mirror_key,edited_in_erp,equipment_model_id,material_group,classification_status "
                "FROM heat_shrink_records WHERE id=?", (uuid4().hex, ids[0]))
        elif change in ("move", "duplicate"):
            connection.execute("INSERT INTO covering_records SELECT id,'cov',display_text,normalized_search,source_sheet,"
                "sort_key,fields,mirror_key,edited_in_erp,equipment_model_id,'other',classification_status "
                "FROM heat_shrink_records WHERE id=?", (ids[0],))
            if change == "move":
                connection.execute("UPDATE reference_stock_links SET covering_id=heat_shrink_id,heat_shrink_id=NULL,"
                                   "record_tab='cov' WHERE heat_shrink_id=?", (ids[0],))
                connection.execute("DELETE FROM heat_shrink_records WHERE id=?", (ids[0],))
        else:
            _insert(connection, uuid4().hex, record=None, tab="heat_shrink")
        triggers = connection.execute("SELECT name,sql FROM sqlite_master WHERE type='trigger' ORDER BY name").fetchall()
    before = evidence(engine)
    with pytest.raises(RuntimeError, match="forward repair"):
        command.downgrade(config, BEFORE)
    assert evidence(engine) == before
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT name,sql FROM sqlite_master WHERE type='trigger' ORDER BY name").fetchall() == triggers


@pytest.mark.parametrize("fields", [
    {"Наименование": "ТУТ 8/4", "Группа": "ТУТ"},
    {"Наименование": "ТУТ клеевая", "Группа": "ТУТ"},
    {"Наименование": "Термоусадочная трубка", "Группа": "Новое", "Клеевой слой": "да"},
    {"Наименование": "СТТК", "Клеевой слой": "да"},
    {"Наименование": "Клей adhesive", "Группа": "Клей"},
    {"Наименование": "ТУТ", "Раздел оболочек": "Ленты"},
    {"Наименование": "ТУТ", "Раздел оболочек": "Ошибка"},
    {"Наименование": "Лента тканевая"},
    {"Наименование": "Плетёнка", "Раздел оболочек": "плетёнка"},
    {"Наименование": "Неизвестно"},
])
def test_frozen_migration_classifier_agrees_with_write_routing(fields):
    path = Path(__file__).parents[2] / "migrations/versions/0183_material_catalogs_cutover.py"
    spec = importlib.util.spec_from_file_location("material_cutover", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.classify(fields) == route(fields)
