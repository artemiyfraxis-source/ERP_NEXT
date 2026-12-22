"""Миграция 0272 (исправление позиции ГП): на засеянной базе прежней ревизии строки не теряются и не меняются, новые
таблицы пустые, новый ход проходит только свои маршруты и с причиной; откат на пустых таблицах возвращает схему и строки
один в один, а с исправлением — отказ; схема миграции та же, что у моделей. То же на PostgreSQL —
`tests/workflows/test_goods_item_correction_postgres.py`."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect

import app.main  # noqa: F401 — вся схема моделей
from app.db_integrity import compare, take_snapshot
from app.shared.persistence import create_schema
from tests.migrations.check_seeded_downgrade import evidence
from tests.migrations.seed_any_revision import seed

BACKEND = Path(__file__).resolve().parents[2]
AFTER = "0272_item_corrections"
TABLES = ("finished_goods_item_corrections", "finished_goods_item_correction_shipments")


def _url(path: Path) -> str:
    return f"sqlite+pysqlite:///{path.as_posix()}"


def _config(path: Path) -> Config:
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", _url(path))
    return config


BEFORE = ScriptDirectory.from_config(_config(Path("unused.db"))).get_revision(AFTER).down_revision


def _with_engine(path: Path, action):
    engine = create_engine(_url(path))
    try:
        return action(engine)
    finally:
        engine.dispose()


@pytest.fixture(scope="module")
def seeded_before(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("item-corrections") / "before.db"
    with pytest.MonkeyPatch.context() as patch:
        patch.delenv("ERP_DATABASE_URL", raising=False)
        command.upgrade(_config(path), BEFORE)
    inserted = _with_engine(path, seed)
    assert inserted.get("finished_goods") and inserted.get("finished_goods_moves") and inserted.get("finished_goods_acts")
    return path


@pytest.fixture()
def database(seeded_before, tmp_path, monkeypatch) -> Path:
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "erp.db"
    shutil.copyfile(seeded_before, path)
    return path


def _rows(path: Path, *tables: str) -> dict[str, list]:
    with sqlite3.connect(path) as connection:
        return {table: connection.execute(f"SELECT * FROM {table} ORDER BY id").fetchall() for table in tables}


def test_upgrade_adds_empty_tables_and_keeps_every_row(database):
    kept = _rows(database, "finished_goods", "finished_goods_moves", "finished_goods_acts")
    before = _with_engine(database, take_snapshot)
    command.upgrade(_config(database), AFTER)
    after = _with_engine(database, take_snapshot)
    assert [line for line in compare(before, after) if "а последняя миграция" not in line] == []
    assert _rows(database, *kept) == kept
    assert {table: after["tables"][table] for table in TABLES} == dict.fromkeys(TABLES, 0)
    assert {table: count for table, count in after["tables"].items() if table not in TABLES} == before["tables"]
    assert {key: value for key, value in after["counts"].items() if value} == {}


def test_downgrade_on_seeded_rows_returns_the_schema_and_rows_exactly(database):
    same = _with_engine(database, evidence)
    config = _config(database)
    command.upgrade(config, AFTER)
    command.downgrade(config, BEFORE)
    assert _with_engine(database, evidence) == same
    command.upgrade(config, AFTER)
    assert _with_engine(database, take_snapshot)["revision"] == AFTER


_MOVE = (
    "INSERT INTO finished_goods_moves (id, finished_good_id, project_key, item_index, kind, quantity, from_state, to_state,"
    " actor, occurred_at, reason) VALUES (?, ?, 'p', 'КБ1', ?, 1, ?, ?, 'К', '2026-12-22 10:00:00', ?)"
)


def test_the_new_move_kind_has_its_own_routes_and_needs_a_reason(database):
    command.upgrade(_config(database), AFTER)
    with sqlite3.connect(database) as connection:
        good = connection.execute("SELECT id FROM finished_goods LIMIT 1").fetchone()[0]

        def move(kind, source, target, reason="не та КБ"):
            connection.execute(_MOVE, (uuid4().hex, good, kind, source, target, reason))

        states = ("production", "accepted", "packed", "shipped")
        for source, target in zip(states, states[1:]):
            move("reassign", source, target), move("reassign", target, source)
        for refused in (("reassign", "production", "packed"), ("reassign", "shipped", "production"), ("reassign", "accepted", "accepted"),
                        ("reassign", "production", "accepted", ""), ("accept", "accepted", "packed"), ("other", "production", "accepted")):
            with pytest.raises(sqlite3.IntegrityError):
                move(*refused)
        move("transfer", "production", "accepted", ""), move("accept", "production", "accepted", "")  # прежние — как были


def test_downgrade_refuses_while_a_correction_or_its_move_exists(database):
    command.upgrade(_config(database), AFTER)
    with sqlite3.connect(database) as connection:  # ключи выключены: проверяется только защита отката
        connection.execute(
            "INSERT INTO finished_goods_item_corrections (id, version, from_good_id, to_good_id, from_act_id, to_act_id, quantity,"
            " reason, fingerprint, snapshot, actor, actor_id, created_at) VALUES ('c1', 1, 'g1', 'g2', 'a1', 'a2', 5, 'r', 'f',"
            " '{}', 'Руководитель', 'u1', '2026-12-22 10:00:00')")
    with pytest.raises(RuntimeError, match="Откат 0272 невозможен"):
        command.downgrade(_config(database), BEFORE)
    with sqlite3.connect(database) as connection:
        connection.execute("DELETE FROM finished_goods_item_corrections")
        good = connection.execute("SELECT id FROM finished_goods LIMIT 1").fetchone()[0]
        connection.execute(_MOVE, ("m1", good, "reassign", "production", "accepted", "не та КБ"))
    with pytest.raises(RuntimeError, match="Откат 0272 невозможен"):
        command.downgrade(_config(database), BEFORE)
    with sqlite3.connect(database) as connection:
        connection.execute("DELETE FROM finished_goods_moves WHERE id = 'm1'")
    command.downgrade(_config(database), BEFORE)
    assert not set(TABLES) & set(_with_engine(database, lambda engine: inspect(engine).get_table_names()))


def test_the_migrated_schema_is_the_models_schema(database, tmp_path):
    """Модели и миграция описывают одно: колонки, ключи, UNIQUE, CHECK и индексы новых таблиц и новые ограничения старых."""
    command.upgrade(_config(database), AFTER)
    fresh = tmp_path / "models.db"
    _with_engine(fresh, create_schema)

    def shape(engine):
        inspector = inspect(engine)

        def of(table):
            return {
                "columns": [(column["name"], str(column["type"]), column["nullable"]) for column in inspector.get_columns(table)],
                "keys": sorted(((key["name"], tuple(key["constrained_columns"]), key["referred_table"], tuple(key["referred_columns"]),
                                 key["options"].get("ondelete")) for key in inspector.get_foreign_keys(table)), key=repr),
                "uniques": sorted(((item["name"], tuple(item["column_names"])) for item in inspector.get_unique_constraints(table)), key=repr),
                "checks": sorted(((item["name"], " ".join(item["sqltext"].split())) for item in inspector.get_check_constraints(table)), key=repr),
                "indexes": sorted(((item["name"], tuple(item["column_names"])) for item in inspector.get_indexes(table)), key=repr),
            }
        tables = {table: of(table) for table in TABLES}
        acts, moves = of("finished_goods_acts")["uniques"], dict(of("finished_goods_moves")["checks"])
        # Маршруты записаны в разном порядке — сравнивается набор.
        moves["ck_finished_goods_moves_route"] = sorted(moves["ck_finished_goods_moves_route"].split(" OR "))
        return tables, ("uq_finished_goods_acts_id_good", ("id", "finished_good_id")) in acts, moves

    migrated, modelled = _with_engine(database, shape), _with_engine(fresh, shape)
    assert migrated == modelled
