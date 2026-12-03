"""Миграция 0233 (запас ГП без заказа) на засеянной базе 0232: строки не теряются, сверка 0, новые CHECK держат плохие
состояния на уровне схемы, откат на пустых таблицах возвращает схему и строки 0232 один в один, а с партией — отказ."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine

from app.db_integrity import compare, take_snapshot
from tests.migrations.check_seeded_downgrade import evidence
from tests.migrations.seed_any_revision import seed

BACKEND = Path(__file__).resolve().parents[2]
BEFORE = "0232_control_instrument_kind"
AFTER = "0233_finished_stock_lots"
NEW_COUNTS = ("stock_lots_assigned_mismatch", "finished_goods_transferred_mismatch", "lot_transfers_move_mismatch",
              "lot_transfers_over_taken")


def _url(path: Path) -> str:
    return f"sqlite+pysqlite:///{path.as_posix()}"


def _config(path: Path) -> Config:
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", _url(path))
    return config


def _with_engine(path: Path, action):
    engine = create_engine(_url(path))
    try:
        return action(engine)
    finally:
        engine.dispose()


@pytest.fixture(scope="module")
def seeded_before(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("stock-lots") / "before.db"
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


def test_upgrade_keeps_every_row_and_the_new_counts_are_zero(database):
    before = _with_engine(database, take_snapshot)
    # До головы цепочки: compare сверяет ревизию с последней миграцией, а после 0233 их становится больше.
    command.upgrade(_config(database), "head")
    after = _with_engine(database, take_snapshot)
    # Сверка на ревизии 0233, а не на голове цепочки: строка «ревизия не последняя» — следствие более новых миграций.
    assert [line for line in compare(before, after) if "а последняя миграция" not in line] == []
    assert all(after["counts"][key] == 0 for key in NEW_COUNTS)
    assert after["tables"]["finished_goods_stock_lots"] == after["tables"]["finished_goods_lot_transfers"] == 0
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT count(*) FROM finished_goods WHERE transferred <> 0").fetchone() == (0,)


def test_downgrade_on_seeded_rows_returns_the_0232_schema_and_rows_exactly(database):
    same = _with_engine(database, evidence)
    config = _config(database)
    command.upgrade(config, AFTER)
    command.downgrade(config, BEFORE)
    assert _with_engine(database, evidence) == same
    command.upgrade(config, AFTER)
    assert _with_engine(database, take_snapshot)["revision"] == AFTER


def _ids(connection) -> tuple[str, str, str, str]:
    good, move, act = connection.execute(
        "SELECT a.finished_good_id, a.move_id, a.id FROM finished_goods_acts a LIMIT 1").fetchone()
    grn = connection.execute("SELECT id, category, number FROM warehouse_grn_registry LIMIT 1").fetchone()
    return good, move, act, grn


_LOT = (
    "INSERT INTO finished_goods_stock_lots (id, version, origin, origin_good_id, article, name, unit, quantity, assigned,"
    " location, reason, received_at, actor, actor_id, created_at, grn, grn_id, grn_category, grn_context,"
    " grn_contract_version, material_owner_id, quality_state, quality_basis, quality_decided_by, quality_decided_at,"
    " quality_version, expiry_required) VALUES (:id, 1, :origin, :good, :article, 'Жгут', 'шт', :quantity, :assigned,"
    " '', :reason, '2026-12-02', 'Кладовщик', :actor, '2026-12-02 10:00:00', :grn, :grn_id, 'FRX', '{}', 1, NULL,"
    " 'RELEASED', 'Приход', :actor, '2026-12-02 10:00:00', 1, 0)"
)


def _lot(connection, grn_number: str, **values) -> str:
    lot_id = uuid4().hex
    row = {"id": lot_id, "origin": "stock", "good": None, "article": "A-1", "quantity": 5, "assigned": 0,
           "reason": "Впрок", "actor": uuid4().hex, "grn": grn_number, "grn_id": uuid4().hex, **values}
    connection.execute(_LOT, row)
    return lot_id


def test_the_new_checks_refuse_bad_states_in_the_migrated_schema(database):
    command.upgrade(_config(database), AFTER)
    # Внешние ключи сырого sqlite3 выключены: проверяются только CHECK самой миграции.
    with sqlite3.connect(database) as connection:
        good, move, act, _grn = _ids(connection)
        lot = _lot(connection, "FRX.26.000001")
        for grn, values in enumerate((
            {"assigned": 6},                              # передано больше партии
            {"assigned": -1},
            {"origin": "leftover"},                       # остаток без КБ-источника
            {"origin": "surplus"},
            {"origin": "stock", "good": good},            # «на склад» со ссылкой на КБ
            {"origin": "other", "good": good},
            {"reason": " "},
            {"article": ""},
            {"quantity": 0},
        ), 2):
            with pytest.raises(sqlite3.IntegrityError):
                _lot(connection, f"FRX.26.{grn:06d}", **values)
        _lot(connection, "FRX.26.000100", origin="leftover", good=good)
        connection.execute(
            "INSERT INTO finished_goods_moves (id, finished_good_id, project_key, item_index, kind, quantity, from_state,"
            " to_state, actor, occurred_at, reason) VALUES (?, ?, 'p', 'КБ1', 'transfer', 1, 'production', 'accepted',"
            " 'К', '2026-12-02 10:00:00', '')", (uuid4().hex, good))
        with pytest.raises(sqlite3.IntegrityError):  # ход «transfer» — только «в производстве → принято»
            connection.execute(
                "INSERT INTO finished_goods_moves (id, finished_good_id, project_key, item_index, kind, quantity, from_state,"
                " to_state, actor, occurred_at, reason) VALUES (?, ?, 'p', 'КБ1', 'transfer', 1, 'accepted', 'packed',"
                " 'К', '2026-12-02 10:00:00', '')", (uuid4().hex, good))
        with pytest.raises(sqlite3.IntegrityError):  # передано из запаса больше принятого
            connection.execute("UPDATE finished_goods SET transferred = accepted + 1 WHERE id = ?", (good,))
        with pytest.raises(sqlite3.IntegrityError):  # передача в КБ — только положительная
            connection.execute(
                "INSERT INTO finished_goods_lot_transfers (id, lot_id, finished_good_id, move_id, quantity, actor, actor_id,"
                " created_at) VALUES (?, ?, ?, ?, 0, 'К', ?, '2026-12-02 10:00:00')",
                (uuid4().hex, lot, good, move, uuid4().hex))
        with pytest.raises(sqlite3.IntegrityError):  # партия строки отправки — из акта ИЛИ из передачи
            connection.execute(
                "INSERT INTO shipment_line_lots (id, line_id, act_id, position, grn, quantity, transfer_id)"
                " VALUES (?, ?, ?, 0, 'G', 1, ?)", (uuid4().hex, uuid4().hex, act, uuid4().hex))
        connection.rollback()


def test_downgrade_refuses_while_a_stock_lot_exists(database):
    config = _config(database)
    command.upgrade(config, AFTER)
    with sqlite3.connect(database) as connection:
        _lot(connection, "FRX.26.000001")
        connection.commit()
    kept = _with_engine(database, evidence)
    with pytest.raises(RuntimeError, match="Cannot erase finished-goods stock lots"):
        command.downgrade(config, BEFORE)
    assert _with_engine(database, evidence) == kept
