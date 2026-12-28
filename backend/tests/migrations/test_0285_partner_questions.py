"""Миграция 0285: вопросы «партнёр изменил КБ, по которой уже работали» — пустая таблица, прежние строки на месте, каждая проверка и оба
частичных UNIQUE, схема как у модели, откат и повтор. На PostgreSQL — то же, если задан ERP_TEST_POSTGRES_URL."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.pool import NullPool

from app.db_integrity import compare, take_snapshot
from app.modules.techcards.partner_question_infrastructure import PartnerQuestionRow
from tests.migrations.seed_any_revision import seed

AFTER, TABLE = "0285_partner_questions", "techcard_partner_questions"
DIGEST = "a" * 64


def _config(url: str) -> Config:
    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", url)
    return config


BEFORE = ScriptDirectory.from_config(_config("sqlite://")).get_revision(AFTER).down_revision


@pytest.fixture(scope="module", params=["sqlite", "postgresql"])
def seeded(request, tmp_path_factory):
    """→ make(): the address of a fresh copy of one seeded database at the previous revision."""
    names, admin = [], None
    if request.param == "sqlite":
        folder = tmp_path_factory.mktemp("questions-0285")
        address = lambda name: f"sqlite+pysqlite:///{(folder / name).as_posix()}"  # noqa: E731
        copy = lambda name: shutil.copyfile(folder / "seeded", folder / name)  # noqa: E731
        first = "seeded"
    else:
        raw = os.environ.get("ERP_TEST_POSTGRES_URL")
        if raw is None:
            pytest.skip("ERP_TEST_POSTGRES_URL is not set (0285 not verified on PostgreSQL)")
        root = make_url(raw).set(drivername="postgresql+psycopg")
        if root.host not in {"localhost", "127.0.0.1", "::1"} or root.database != "erp_stock_test":
            pytest.fail("ERP_TEST_POSTGRES_URL requires PostgreSQL on loopback, database erp_stock_test", pytrace=False)
        admin = create_engine(root, isolation_level="AUTOCOMMIT", poolclass=NullPool)
        first = f"erp_0285_{uuid4().hex[:12]}"
        address = lambda name: root.set(database=name).render_as_string(hide_password=False)  # noqa: E731
        copy = lambda name: _create(admin, name, first)  # noqa: E731
        names.append(first)
        _create(admin, first)

    def make() -> str:
        names.append(name := f"erp_0285_{uuid4().hex[:12]}")
        copy(name)
        return address(name)
    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.delenv("ERP_DATABASE_URL", raising=False)
            command.upgrade(_config(address(first)), BEFORE)
        engine = create_engine(address(first), poolclass=NullPool)
        assert seed(engine).get("techcard_kitsets")
        engine.dispose()
        yield make
    finally:
        if admin is not None:
            for name in names:
                with admin.connect() as connection:
                    connection.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
            admin.dispose()


def _create(admin, name: str, template: str = "") -> None:
    with admin.connect() as connection:
        connection.execute(text(f"CREATE DATABASE {name}" + (f" TEMPLATE {template}" if template else "")))


@pytest.fixture
def base(seeded, monkeypatch):
    """(alembic config, engine) of a seeded database at the previous revision."""
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    url = seeded()
    engine = create_engine(url, poolclass=NullPool)
    yield _config(url), engine
    engine.dispose()


def _count(engine, table: str) -> int:
    with engine.connect() as connection:
        return connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()


SIDE = json.dumps({"index": "КБ5", "name": "Сборка", "run": "1", "components": []}, ensure_ascii=False)


def _insert(engine, **changes) -> str:
    row_id = uuid4()
    row = {"id": str(row_id) if engine.dialect.name == "postgresql" else row_id.hex, "project_key": "777К.2", "project": "777К.2",
           "item_index": "КБ5", "kind": "changed", "partner_number": "777К.2", "partner": SIDE, "ours": SIDE, "digest": DIGEST,
           "why": "ЭТК выдана", "asked_at": "2026-12-28 10:00:00", "decision": None, "decided_by": None, "decided_at": None, **changes}
    with engine.begin() as connection:
        connection.execute(text(f"INSERT INTO {TABLE} ({', '.join(row)}) VALUES ({', '.join(':' + name for name in row)})"), row)
    return row["id"]


DONE = {"decision": "kept", "decided_by": "Технолог", "decided_at": "2026-12-28 11:00:00"}


def test_the_table_comes_empty_nothing_else_moves_and_it_goes_and_comes_again(base):
    config, engine = base
    before = take_snapshot(engine)
    cards, links = _count(engine, "techcard_kitsets"), _count(engine, "techcard_partner_projects")
    assert cards and links
    command.upgrade(config, AFTER)
    assert (_count(engine, TABLE), _count(engine, "techcard_kitsets"), _count(engine, "techcard_partner_projects")) == (0, cards, links)
    assert [line for line in compare(before, take_snapshot(engine)) if "а последняя миграция" not in line] == []
    _insert(engine)
    command.downgrade(config, BEFORE)
    assert TABLE not in inspect(engine).get_table_names()
    command.upgrade(config, AFTER)
    assert _count(engine, TABLE) == 0


def test_the_schema_is_the_models(base):
    config, engine = base
    command.upgrade(config, AFTER)
    seen, table = inspect(engine), PartnerQuestionRow.__table__
    assert {(item["name"], item["nullable"]) for item in seen.get_columns(TABLE)} == {(item.name, item.nullable) for item in table.columns}
    assert {(item["name"], bool(item["unique"])) for item in seen.get_indexes(TABLE)} == {(item.name, bool(item.unique)) for item in table.indexes}
    assert {item["name"] for item in seen.get_check_constraints(TABLE)} == {
        item.name for item in table.constraints if type(item).__name__ == "CheckConstraint"}


@pytest.mark.parametrize("values, check", [
    ({"kind": "moved"}, "kind"), ({"kind": "dropped"}, "sides"), ({"partner": None}, "sides"), ({"ours": None}, "sides"),
    ({"kind": "new"}, "sides"), ({"kind": "new", "ours": None, "partner": None}, "sides"),
    ({**DONE, "decision": "maybe"}, "decision"), ({"decision": "kept"}, "decided"), ({**DONE, "decided_by": None}, "decided"),
    ({**DONE, "decision": None}, "decided"), ({**DONE, "decided_at": "2026-12-28 09:00:00"}, "decided_after"),
    ({"item_index": ""}, "index"), ({"item_index": "  "}, "index"), ({"item_index": "kb5"}, "index"), ({"project_key": ""}, "index"),
    ({"digest": "a" * 63}, "digest"),
])
def test_every_check_refuses_a_bad_row(base, values, check):
    config, engine = base
    command.upgrade(config, AFTER)
    with pytest.raises(IntegrityError, match=f"ck_{TABLE}_{check}"):
        _insert(engine, **values)


def test_one_open_question_per_kb_and_history_stays_as_rows(base):
    config, engine = base
    command.upgrade(config, AFTER)
    _insert(engine)
    for repeat in ({}, {"digest": "b" * 64}, {"kind": "dropped", "partner": None}):
        with pytest.raises(IntegrityError, match="(?i)unique"):
            _insert(engine, **repeat)
    _insert(engine, kind="new", ours=None)  # his new КБ of the same index is another matter …
    with pytest.raises(IntegrityError, match="(?i)unique"):
        _insert(engine, kind="new", ours=None)  # … and there is one of it too
    _insert(engine, item_index="КБ6")
    _insert(engine, project_key="778К.1")
    for decision in ("kept", "accepted", "withdrawn"):
        _insert(engine, **DONE | {"decision": decision})
    with engine.begin() as connection:
        connection.execute(text(f"UPDATE {TABLE} SET decision = 'kept', decided_by = 'Т', decided_at = '2026-12-28 12:00:00' "
                                "WHERE decision IS NULL AND kind = 'changed' AND item_index = 'КБ5' AND project_key = '777К.2'"))
    _insert(engine)  # decided — the next version may ask
    assert _count(engine, TABLE) == 8


def test_the_seeder_fills_the_table_for_the_next_migration(base):
    config, engine = base
    command.upgrade(config, AFTER)
    assert seed(engine).get(TABLE)
