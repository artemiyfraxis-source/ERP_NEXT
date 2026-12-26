"""Миграция 0281: прежние задания сканирования остаются как были и получают false, 0 и пусто; второе ждущее «Прочитать заново» на тот же
файл, третья попытка и отметки не у готового задания на УПД невозможны; откат убирает три колонки, строки целы; схема — как у модели.
На PostgreSQL — то же, если задан ERP_TEST_POSTGRES_URL."""

from __future__ import annotations

import os
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.pool import NullPool

from app.modules.warehouse.scan_jobs import ScanJobRow

AFTER, TABLE = "0281_scan_job_reread", "warehouse_scan_jobs"
FILE = "10000000-0000-4000-8000-000000000001"


def _config(url: str) -> Config:
    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", url)
    return config


REVISION = ScriptDirectory.from_config(_config("sqlite://")).get_revision(AFTER)
BEFORE = REVISION.down_revision


@pytest.fixture(params=["sqlite", "postgresql"])
def base(request, tmp_path, monkeypatch):
    """(alembic config, engine) of a database at the previous revision."""
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    if request.param == "sqlite":
        url, drop = f"sqlite+pysqlite:///{(tmp_path / 'erp.db').as_posix()}", None
    else:
        raw = os.environ.get("ERP_TEST_POSTGRES_URL")
        if raw is None:
            pytest.skip("ERP_TEST_POSTGRES_URL is not set (0281 not verified on PostgreSQL)")
        root = make_url(raw).set(drivername="postgresql+psycopg")
        if root.host not in {"localhost", "127.0.0.1", "::1"} or root.database != "erp_stock_test":
            pytest.fail("ERP_TEST_POSTGRES_URL requires PostgreSQL on loopback, database erp_stock_test", pytrace=False)
        name = f"erp_0281_{uuid4().hex[:12]}"
        admin = create_engine(root, isolation_level="AUTOCOMMIT", poolclass=NullPool)
        with admin.connect() as connection:
            connection.execute(text(f"CREATE DATABASE {name}"))
        url = root.set(database=name).render_as_string(hide_password=False)

        def drop() -> None:
            with admin.connect() as connection:
                connection.execute(text(f"DROP DATABASE {name} WITH (FORCE)"))
            admin.dispose()

    config = _config(url)
    command.upgrade(config, BEFORE)
    engine = create_engine(url, poolclass=NullPool)
    try:
        yield config, engine
    finally:
        engine.dispose()
        if drop:
            drop()


def _add(engine, **values) -> None:
    file_id = FILE if engine.dialect.name == "postgresql" else FILE.replace("-", "")
    row = {"id": uuid4().hex, "status": "done", "requested_by": "Кладовщик", "created_at": "2026-12-20 10:00:00", "claimed_at": "2026-12-20 10:00:00",
           "finished_at": "2026-12-20 10:00:00", "file_id": file_id, "result": "", **values}
    with engine.begin() as connection:
        connection.execute(text(f"INSERT INTO {TABLE} ({', '.join(row)}) VALUES ({', '.join(':' + name for name in row)})"), row)


def _old_rows(engine) -> None:
    file_id = FILE if engine.dialect.name == "postgresql" else FILE.replace("-", "")
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO warehouse_receipt_files (id, file_name, content_type, size, content, uploaded_by, uploaded_at) VALUES "
                                "(:id, 'УПД.pdf', 'application/pdf', 1, :content, 'Агент', '2026-12-20 10:00:00')"), {"id": file_id, "content": b"%"})
    for result in ("", "", '{"lines": []}'):  # one file, several jobs: two of them never answered
        _add(engine, result=result)
    _add(engine, status="failed", file_id=None, error="Отменено")


def _rows(engine, columns: str = "*") -> list:
    with engine.connect() as connection:
        return [tuple(row) for row in connection.execute(text(f"SELECT {columns} FROM {TABLE} ORDER BY id"))]


OLD = "id, status, requested_by, created_at, claimed_at, finished_at, file_id, error, result, kind, purpose"


def test_old_jobs_stay_and_the_marks_go_back(base):
    config, engine = base
    _old_rows(engine)
    before = _rows(engine)
    command.upgrade(config, AFTER)
    assert _rows(engine, "reread, attempts, picked_up_at") == [(False, 0, None)] * 4
    kept = _rows(engine, OLD)
    _add(engine, reread=True, attempts=2)
    command.downgrade(config, BEFORE)
    assert len(_rows(engine)) == 5 and set(before) <= set(_rows(engine))
    command.upgrade(config, AFTER)
    assert _rows(engine, "reread, attempts, picked_up_at") == [(False, 0, None)] * 5 and set(kept) <= set(_rows(engine, OLD))


def test_what_the_base_refuses(base):
    config, engine = base
    _old_rows(engine)
    command.upgrade(config, AFTER)
    _add(engine, reread=True)
    pending = {"status": "pending", "claimed_at": None, "finished_at": None, "file_id": None}
    for broken in ({"reread": True}, {"attempts": 3}, {"attempts": -1}, {"picked_up_at": "2026-12-26 10:00:00"}, {**pending, "reread": True}, {**pending, "attempts": 1}):
        with pytest.raises(IntegrityError):
            _add(engine, **broken)
    for good in ({"reread": True, "result": "{}"}, {"attempts": 2, "picked_up_at": "2026-12-26 10:00:00"}, pending):
        _add(engine, **good)


def test_the_schema_is_the_models(base):
    config, engine = base
    command.upgrade(config, AFTER)
    inspector = inspect(engine)
    columns = {column["name"]: column["nullable"] for column in inspector.get_columns(TABLE)}
    assert columns["reread"] is False and columns["attempts"] is False and columns["picked_up_at"] is True
    checks = {check["name"] for check in inspector.get_check_constraints(TABLE)}
    assert {str(item.name) for item in ScanJobRow.__table__.constraints if str(item.name).startswith("ck_")} == checks
    model = {index.name: index for index in ScanJobRow.__table__.indexes}
    assert {index["name"] for index in inspector.get_indexes(TABLE)} == set(model)
    where = str(model["uq_warehouse_scan_jobs_reread_waiting"].dialect_options["postgresql"]["where"])
    assert where == REVISION.module.WAITING
    expressions = {str(item.name): str(item.sqltext) for item in ScanJobRow.__table__.constraints if str(item.name) in REVISION.module.CHECKS}
    assert expressions == REVISION.module.CHECKS and REVISION.module.DESTRUCTIVE is False
