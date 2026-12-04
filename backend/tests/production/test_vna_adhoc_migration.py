"""0223_vna_adhoc_assembly: a bench item «сборка из базы» (owner, 01.12.2026) — up, down, up."""

from itertools import count
from pathlib import Path
import sqlite3
from uuid import uuid4

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import create_engine

from tests.migrations.seed_any_revision import seed
from tests.production.test_vna_bench_migration import _first, _session

PARENT = "0222_production_serial_factory_number"
REVISION = "0223_vna_adhoc_assembly"
ADHOC = '{"connector_a": "SMA-C174P", "connector_b": "SMA-C316F", "cable": "RG-316", "length_mm": 150}'


@pytest.fixture()
def database(tmp_path, monkeypatch):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "adhoc.db"
    config = Config(Path(__file__).parents[2] / "alembic.ini")
    config.set_main_option("sqlalchemy.url", f"sqlite+pysqlite:///{path.as_posix()}")
    command.upgrade(config, PARENT)
    engine = create_engine(config.get_main_option("sqlalchemy.url"))
    try:
        seed(engine, rows=2)
    finally:
        engine.dispose()
    with sqlite3.connect(path) as db:
        db.execute("UPDATE production_vna_sessions SET state='recorded'")
        bench = _session(db, purpose="bench", task_id=None, operation_id=None, product_position=None, state="ready")
        instrument = _first(db, "production_instruments")

    versions = count(10)   # UNIQUE (session_id, expected_version): never a random pick

    def item(db, **changes):
        values = dict(id=uuid4().hex, session_id=bench["id"], command_id=uuid4().hex,
                      run_id=uuid4().hex, group_id=uuid4().hex, connection_no=1, kind="instrument", target="dut",
                      instrument_id=instrument, result="{}", created_at="2026-12-01 10:00:00")
        values.update(changes)
        db.execute("INSERT INTO production_vna_commands (id, session_id, expected_version, expected_step, op, args,"
                   " status, result, result_hash, created_at) VALUES (?, ?, ?, 0, 'capture', '{}', 'done', '{}', '',"
                   " '2026-12-01')", (values["command_id"], bench["id"], next(versions)))
        values["artifact_id"] = uuid4().hex
        db.execute("INSERT INTO production_vna_artifacts (id, session_id, command_id, file_name, content, sha256, evidence,"
                   " created_at) VALUES (?, ?, ?, 'trace.s2p', x'01', ?, '{}', '2026-12-01')",
                   (values["artifact_id"], bench["id"], values["command_id"], values["artifact_id"] * 2))
        db.execute("INSERT INTO production_vna_bench_items (" + ",".join(values) + ") VALUES (" +
                   ",".join("?" for _ in values) + ")", list(values.values()))
        return values

    with sqlite3.connect(path) as db:
        with pytest.raises(sqlite3.IntegrityError):   # before 0223 there is no such kind
            item(db, kind="adhoc", instrument_id=None)
        old = item(db, verdict="pass")
    command.upgrade(config, REVISION)
    return config, path, item, old


def test_adhoc_items_hold_their_description_and_old_rows_survive(database):
    config, path, item, old = database
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA foreign_keys=ON")
        assert db.execute("SELECT kind, adhoc FROM production_vna_bench_items WHERE id = ?", (old["id"],)).fetchone() == ("instrument", None)
        first = item(db, kind="adhoc", instrument_id=None, adhoc=ADHOC, verdict="border")
        item(db, kind="adhoc", instrument_id=None, adhoc=ADHOC, verdict="border", connection_no=2, group_id=first["group_id"])
        for changes in ({"kind": "adhoc", "instrument_id": None},                              # no description
                        {"adhoc": ADHOC},                                                       # description on a СИ
                        {"kind": "adhoc", "adhoc": ADHOC},                                      # with a СИ
                        {"kind": "adhoc", "instrument_id": None, "adhoc": ADHOC, "target": "port1"},
                        {"kind": "adhoc", "instrument_id": None, "adhoc": ADHOC, "task_id": _first(db, "production_tasks"),
                         "product_position": 1},                                                # an assembly has a task
                        {"kind": "adhoc", "instrument_id": None, "adhoc": ADHOC, "recorded_at": "2026-12-01 10:00:00"}):
            with pytest.raises(sqlite3.IntegrityError):
                item(db, **changes)
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)


def test_downgrade_refuses_while_adhoc_rows_exist_and_round_trips_without_them(database):
    config, path, item, old = database
    command.downgrade(config, "0222_production_serial_factory_number")   # no adhoc rows yet: clean round trip
    with sqlite3.connect(path) as db:
        columns = [row[1] for row in db.execute("PRAGMA table_info(production_vna_bench_items)")]
        assert "adhoc" not in columns and db.execute("SELECT count(*) FROM production_vna_bench_items").fetchone() == (1,)
    command.upgrade(config, REVISION)
    with sqlite3.connect(path) as db:
        item(db, kind="adhoc", instrument_id=None, adhoc=ADHOC)
    with pytest.raises(RuntimeError, match="сборки из базы"):
        command.downgrade(config, "0222_production_serial_factory_number")
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM production_vna_bench_items WHERE kind = 'adhoc'").fetchone() == (1,)
