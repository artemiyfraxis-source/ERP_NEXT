"""Migration 0266: категория OLD в CHECK-ограничениях ГРН — строки не меняются, OLD только с 7 цифрами, остальные с 6,
триггеры неизменяемости на месте, откат возвращает прежние CHECK и отказывается при выданном OLD."""

import sqlite3
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine

from tests.migrations.seed_any_revision import seed

AFTER = "0266_grn_old_category"
TABLES = ("warehouse_grn_counters", "warehouse_grn_registry", "warehouse_lots", "warehouse_label_jobs")


def _config(database_path: Path) -> Config:
    config = Config(Path(__file__).parents[2] / "alembic.ini")
    config.set_main_option("sqlalchemy.url", f"sqlite+pysqlite:///{database_path.as_posix()}")
    return config


BEFORE = ScriptDirectory.from_config(_config(Path("unused.db"))).get_revision(AFTER).down_revision


@pytest.fixture()
def database(tmp_path, monkeypatch):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "erp.db"
    command.upgrade(_config(path), BEFORE)
    engine = create_engine(f"sqlite+pysqlite:///{path.as_posix()}")
    try:
        seed(engine)
    finally:
        engine.dispose()
    return path


def _snapshot(connection) -> dict:
    """Rows of every table touched and every trigger / index on them."""
    rows = {table: connection.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall() for table in TABLES}
    schema = sorted(connection.execute(
        "SELECT type, name, sql FROM sqlite_master WHERE type IN ('trigger', 'index') AND tbl_name IN "
        f"({', '.join('?' * len(TABLES))})", TABLES).fetchall())
    return {"rows": rows, "schema": schema}


def _registry(connection, number: str, category: str, serial: int, op: str) -> None:
    connection.execute(
        "INSERT INTO warehouse_grn_registry (id, number, category, full_year, serial, is_legacy, source_kind, "
        "source_op_id, request_fingerprint, registered_at) VALUES (?, ?, ?, 2026, ?, 0, 'warehouse_receipt', ?, ?, "
        "'2026-12-17 10:00:00')", (op.ljust(32, "0"), number, category, serial, op, "a" * 64))


def test_upgrade_keeps_rows_triggers_and_indexes(database):
    with sqlite3.connect(database) as connection:
        before = _snapshot(connection)
        assert all(before["rows"][table] for table in ("warehouse_grn_registry", "warehouse_lots"))
    command.upgrade(_config(database), AFTER)
    with sqlite3.connect(database) as connection:
        after = _snapshot(connection)
    assert after == before
    assert {name for kind, name, _sql in after["schema"] if kind == "trigger"} >= {
        "grn_registry_immutable_update", "grn_registry_immutable_delete", "grn_print_immutable"}


def test_old_takes_seven_digits_and_the_other_categories_keep_six(database):
    command.upgrade(_config(database), AFTER)
    with sqlite3.connect(database) as connection:
        _registry(connection, "OLD.26.0000123", "OLD", 123, "a1")
        _registry(connection, "PPM.26.000123", "PPM", 123, "a2")
        # OLD never uses the per-category counters: they keep refusing it.
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            connection.execute("INSERT INTO warehouse_grn_counters (category, full_year, last_serial) VALUES ('OLD', 2026, 0)")
        for number, category, serial, op in (("OLD.26.000124", "OLD", 124, "b1"), ("PPM.26.0000124", "PPM", 124, "b2"),
                                             ("PPM.26.1000000", "PPM", 1000000, "b3"), ("XYZ.26.000001", "XYZ", 1, "b4")):
            with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
                _registry(connection, number, category, serial, op)
        # The registry stays immutable after the rebuild.
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            connection.execute("UPDATE warehouse_grn_registry SET number = 'OLD.26.0000999' WHERE source_op_id = 'a1'")


def test_downgrade_restores_the_old_checks_and_upgrade_again(database):
    command.upgrade(_config(database), AFTER)
    with sqlite3.connect(database) as connection:
        after = _snapshot(connection)
    command.downgrade(_config(database), BEFORE)
    with sqlite3.connect(database) as connection:
        assert _snapshot(connection) == after
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            _registry(connection, "OLD.26.0000123", "OLD", 123, "c1")
    command.upgrade(_config(database), AFTER)
    with sqlite3.connect(database) as connection:
        assert _snapshot(connection) == after


def test_downgrade_refuses_once_old_was_issued(database):
    command.upgrade(_config(database), AFTER)
    with sqlite3.connect(database) as connection:
        _registry(connection, "OLD.26.0000123", "OLD", 123, "d1")
    with pytest.raises(RuntimeError, match="OLD"):
        command.downgrade(_config(database), BEFORE)


def test_old_on_the_migrated_postgresql_schema():
    """CI (migrations-pg, after «Empty database up to head»): on the schema the migrations built, an OLD number is
    allocated past a non-canonical one, the wrong digit counts and an OLD counter are refused — all in one transaction
    that is rolled back, so the database stays as migrated. Skipped without ERP_TEST_MIGRATED_URL."""
    import os
    from datetime import UTC, datetime
    from uuid import uuid4

    from sqlalchemy import text
    from sqlalchemy.engine import make_url
    from sqlalchemy.exc import IntegrityError
    from sqlalchemy.orm import Session
    from sqlalchemy.pool import NullPool

    from app.modules.warehouse.grn import GrnCategory, GrnContext, GrnRequest, fingerprint_body
    from app.modules.warehouse.grn_registry import SqlAlchemyGrnAllocator

    raw = os.environ.get("ERP_TEST_MIGRATED_URL")
    if raw is None:
        pytest.skip("ERP_TEST_MIGRATED_URL is not set (the migrated PostgreSQL schema is checked in CI)")
    url = make_url(raw)
    if url.host not in {"localhost", "127.0.0.1", "::1"} or url.database != "erp_fresh":
        pytest.fail("The migrated-schema test runs only on the loopback CI database erp_fresh")
    engine = create_engine(url.set(drivername="postgresql+psycopg"), poolclass=NullPool)
    try:
        with engine.connect() as connection:
            outer = connection.begin()
            try:
                # Схема от 0266 и новее: следующие миграции этот тест не ломают.
                assert str(connection.scalar(text("SELECT version_num FROM alembic_version")))[:4] >= AFTER[:4]
                connection.execute(text(
                    "INSERT INTO warehouse_grn_registry (id, number, is_legacy, source_kind, source_op_id) "
                    "VALUES (:id, 'OLD.26.0000050', true, 'legacy', 'warehouse_lots:pg-test')"), {"id": uuid4()})
                connection.execute(text(
                    "INSERT INTO warehouse_lots (id, version, warehouse, grn, package, article, series, name, item_type, "
                    "purpose, unit, storage_location, inbound, written_off, reserved, source_receiving_ids, manufacturer, "
                    "description, storage_conditions, datasheet, certificate, upd_name, invoice_name, maker_article, "
                    "supplier_article, grn_category) VALUES (:id, 1, 'ЦАР', 'OLD.26.0000077/1', '', 'A', '', 'Остаток', "
                    "'Комплектующие', 'Склад', 'шт', '1A1', 1, 0, 0, '[]', '', '', '', '', '', '', '', '', '', 'OLD')"),
                    {"id": uuid4()})
                session = Session(bind=connection)  # joins the outer transaction (rolled back below)
                session.begin()
                request = GrnRequest(category=GrnCategory.OLD, source_kind="warehouse_receipt", source_op_id=str(uuid4()),
                                     context=GrnContext(), body_fingerprint=fingerprint_body({"article": "A"}))
                identity = SqlAlchemyGrnAllocator(session).allocate(
                    request, registered_at=datetime(2026, 12, 17, 9, tzinfo=UTC))
                assert identity.number == "OLD.26.0000078"
                for sql in ("INSERT INTO warehouse_grn_registry (id, number, category, full_year, serial, is_legacy, "
                            "source_kind, source_op_id, request_fingerprint, registered_at) VALUES (:id, 'OLD.26.000079', "
                            "'OLD', 2026, 79, false, 'warehouse_receipt', :op, :fp, now())",
                            "INSERT INTO warehouse_grn_registry (id, number, category, full_year, serial, is_legacy, "
                            "source_kind, source_op_id, request_fingerprint, registered_at) VALUES (:id, 'PPM.26.0000079', "
                            "'PPM', 2026, 79, false, 'warehouse_receipt', :op, :fp, now())",
                            "INSERT INTO warehouse_grn_counters (category, full_year, last_serial) VALUES ('OLD', 2026, 0)"):
                    savepoint = connection.begin_nested()
                    with pytest.raises(IntegrityError):
                        connection.execute(text(sql), {"id": uuid4(), "op": str(uuid4()), "fp": "a" * 64})
                    savepoint.rollback()
                session.close()
            finally:
                outer.rollback()
    finally:
        engine.dispose()
