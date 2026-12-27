"""0282: «не заказчик» и «у кого забрали проект» — вверх, вниз, вверх на засеянной базе: каждая прежняя строка та же, решений и
отметок нет; второе решение на написание не пишется; откат отказывает, пока есть что терять."""

from __future__ import annotations

import shutil

import pytest
from alembic import command
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.exc import IntegrityError

from app.modules.shipping.customers_infrastructure import CustomerProjectRow, DismissedNameRow
from tests.migrations.check_seeded_downgrade import evidence
from tests.migrations.seed_any_revision import seed
from tests.migrations.test_0279_customers_directory import _rows
from tests.shipping.test_pack_decision_migration import _config

BEFORE, HEAD = "0280_delivery_record_marks", "0282_customer_name_decisions"
A, B = (f"{number:032x}" for number in (0xA1, 0xB1))
DECISION = "INSERT INTO shipping_dismissed_names (id, name_key, inn, name, decided_at, decided_by) VALUES (:id, :key, :inn, :name, '2026-12-27', :by)"
ROW = {"id": A, "key": "обучение", "inn": "", "name": "Обучение", "by": "Менеджер"}


@pytest.fixture(scope="module")
def seeded(tmp_path_factory):
    path = tmp_path_factory.mktemp("names-0282") / "seeded.db"
    with pytest.MonkeyPatch.context() as patch:
        patch.delenv("ERP_DATABASE_URL", raising=False)
        command.upgrade(_config(path), BEFORE)
    engine = create_engine(f"sqlite+pysqlite:///{path.as_posix()}")
    seed(engine)
    with engine.begin() as db:
        for identifier, key in ((A, "ромашка"), (B, "василек")):
            db.execute(text("INSERT INTO shipping_customers (id, name_key, name, last_project, created_at, updated_at) VALUES "
                            "(:id, :key, :key, '', '2026-12-01', '2026-12-01')"), {"id": identifier, "key": key})
        for number in range(64):  # связей столько, сколько на сервере
            db.execute(text("INSERT INTO shipping_customer_projects (project_key, customer_id, project, linked_at) VALUES (:key, :who, :key, '2026-12-02')"),
                       {"key": f"{100 + number}К.1", "who": A if number % 2 else B})
    engine.dispose()
    return path


@pytest.fixture
def database(seeded, tmp_path, monkeypatch):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "erp.db"
    shutil.copyfile(seeded, path)
    engine = create_engine(f"sqlite+pysqlite:///{path.as_posix()}")
    event.listen(engine, "connect", lambda connection, _record: connection.execute("PRAGMA foreign_keys = ON"))
    yield _config(path), engine
    engine.dispose()


def _one(engine, sql):
    with engine.connect() as db:
        return db.execute(text(sql)).scalar_one()


def test_up_down_up_keeps_every_row(database):
    config, engine = database
    before, whole = _rows(engine), evidence(engine)
    assert len(before["shipping_customer_projects"]) >= 64
    command.upgrade(config, HEAD)
    after = evidence(engine)
    assert _rows(engine) == before and _one(engine, "SELECT count(*) FROM shipping_dismissed_names") == 0
    assert _one(engine, "SELECT count(*) FROM shipping_customer_projects WHERE moved_from_id IS NOT NULL") == 0
    untouched = whole.keys() - {"shipping_customer_projects", "alembic_version"}
    assert {name: after[name] for name in untouched} == {name: whole[name] for name in untouched}
    command.downgrade(config, BEFORE)
    assert evidence(engine) == whole
    command.upgrade(config, HEAD)
    assert evidence(engine) == after


@pytest.mark.parametrize("bad", [{"id": B}, {"key": ""}, {"name": " "}, {"inn": "77"}, {"inn": "77000000AA"}, {"by": ""}])
def test_the_database_refuses_a_bad_decision(database, bad):
    config, engine = database
    command.upgrade(config, HEAD)
    with engine.begin() as db:
        db.execute(text(DECISION), ROW)
        db.execute(text(DECISION), {**ROW, "id": f"{0xC1:032x}", "inn": "7700000016"})  # то же название с ИНН — другое написание
    with pytest.raises(IntegrityError), engine.begin() as db:
        db.execute(text(DECISION), {**ROW, "id": f"{0xD1:032x}", "key": "другое", **bad, **({"key": ROW["key"]} if "id" in bad else {})})


@pytest.mark.parametrize("entered", ["decision", "moved"])
def test_the_downgrade_refuses_to_lose_a_decision(database, entered):
    config, engine = database
    command.upgrade(config, HEAD)
    with engine.begin() as db:
        if entered == "decision":
            db.execute(text(DECISION), ROW)
        else:
            db.execute(text("UPDATE shipping_customer_projects SET moved_from_id = :b WHERE customer_id = :a"), {"a": A, "b": B})
    before = evidence(engine)
    with pytest.raises(RuntimeError, match="Откат 0282 невозможен"):
        command.downgrade(config, BEFORE)
    assert evidence(engine) == before


def test_the_models_and_the_migration_say_the_same(database):
    config, engine = database
    command.upgrade(config, "head")
    schema = inspect(engine)
    for table in (DismissedNameRow.__table__, CustomerProjectRow.__table__):
        assert {column["name"]: column["nullable"] for column in schema.get_columns(table.name)} == {
            column.name: bool(column.nullable) for column in table.columns}
        named = {item["name"]: item["sqltext"] for item in schema.get_check_constraints(table.name)}
        assert named == {item.name: str(item.sqltext) for item in table.constraints if (item.name or "").startswith("ck_")}
    assert [item["name"] for item in schema.get_unique_constraints("shipping_dismissed_names")] == ["uq_shipping_dismissed_names_spelling"]
    assert "ix_shipping_customer_projects_moved_from_id" in {item["name"] for item in schema.get_indexes("shipping_customer_projects")}
    assert "fk_shipping_customer_projects_moved_from" in {item["name"] for item in schema.get_foreign_keys("shipping_customer_projects")}
