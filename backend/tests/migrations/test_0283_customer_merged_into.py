"""0283: с какой карточкой объединили эту — вверх, вниз, вверх на засеянной базе: каждая прежняя строка та же, объединённых нет; вернуть
объединённую и объединить с собой не даёт база; откат отказывает, пока есть хоть одна объединённая."""

from __future__ import annotations

import shutil

import pytest
from alembic import command
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.exc import IntegrityError

from app.modules.shipping.customers_infrastructure import CustomerRow
from tests.migrations.check_seeded_downgrade import evidence
from tests.migrations.seed_any_revision import seed
from tests.shipping.test_pack_decision_migration import _config

BEFORE, HEAD = "0282_customer_name_decisions", "0283_customer_merged_into"
A, B, C = (f"{number:032x}" for number in (0xA1, 0xB1, 0xC1))
MERGE = "UPDATE shipping_customers SET archived_at = '2026-12-27', merged_into_id = :into WHERE id = :id"


@pytest.fixture(scope="module")
def seeded(tmp_path_factory):
    """База на 0282: строки во всех таблицах и три заказчика — действующие и архивный, с тем, что на них ссылается."""
    path = tmp_path_factory.mktemp("merged-0283") / "seeded.db"
    with pytest.MonkeyPatch.context() as patch:
        patch.delenv("ERP_DATABASE_URL", raising=False)
        command.upgrade(_config(path), BEFORE)
    engine = create_engine(f"sqlite+pysqlite:///{path.as_posix()}")
    seed(engine)
    with engine.begin() as db:
        for identifier, inn, key, archived in ((A, "7700000016", "ромашка", None), (B, None, "василек", None), (C, "7700000016", "ромашка", "2026-12-20")):
            db.execute(text("INSERT INTO shipping_customers (id, inn, name_key, name, last_project, created_at, updated_at, archived_at) VALUES "
                            "(:id, :inn, :key, :key, '', '2026-12-01', '2026-12-01', :archived)"), {"id": identifier, "inn": inn, "key": key, "archived": archived})
            db.execute(text("INSERT INTO shipping_customer_names (customer_id, name_key, name, created_at) VALUES (:id, :key, :key, '2026-12-01')"),
                       {"id": identifier, "key": key})
            db.execute(text("INSERT INTO shipping_customer_projects (project_key, customer_id, project, linked_at) VALUES (:id, :id, :id, '2026-12-02')"), {"id": identifier})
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


def _customers(engine, columns):
    with engine.connect() as db:
        return sorted(tuple(row) for row in db.execute(text(f"SELECT {columns} FROM shipping_customers")))


def test_up_down_up_keeps_every_row(database):
    config, engine = database
    columns = ", ".join(column["name"] for column in inspect(engine).get_columns("shipping_customers"))
    before, whole = _customers(engine, columns), evidence(engine)
    command.upgrade(config, HEAD)
    after = evidence(engine)
    assert _customers(engine, columns) == before and _customers(engine, "merged_into_id") == [(None,)] * len(before)
    untouched = whole.keys() - {"shipping_customers", "alembic_version"}
    assert {name: after[name] for name in untouched} == {name: whole[name] for name in untouched}
    command.downgrade(config, BEFORE)
    assert evidence(engine) == whole
    command.upgrade(config, HEAD)
    assert evidence(engine) == after


@pytest.mark.parametrize("statement,values", [
    ("UPDATE shipping_customers SET merged_into_id = :into WHERE id = :id", {"id": A, "into": B}),  # действующая
    ("UPDATE shipping_customers SET merged_into_id = :into WHERE id = :id", {"id": C, "into": C}),  # сама с собой
    ("UPDATE shipping_customers SET merged_into_id = :into WHERE id = :id", {"id": C, "into": f"{0xF1:032x}"}),  # такой нет
    ("UPDATE shipping_customers SET archived_at = NULL WHERE id = :id", {"id": B}),  # вернуть объединённую
    ("DELETE FROM shipping_customers WHERE id = :id", {"id": A}),  # удалить остающуюся
])
def test_the_database_keeps_a_merged_card_merged(database, statement, values):
    config, engine = database
    command.upgrade(config, HEAD)
    with engine.begin() as db:
        db.execute(text(MERGE), {"id": B, "into": A})
    before = evidence(engine)
    with pytest.raises(IntegrityError), engine.begin() as db:
        db.execute(text(statement), values)
    assert evidence(engine) == before


def test_the_downgrade_refuses_to_lose_a_merge(database):
    config, engine = database
    command.upgrade(config, HEAD)
    with engine.begin() as db:
        db.execute(text(MERGE), {"id": B, "into": A})
    before = evidence(engine)
    with pytest.raises(RuntimeError, match="Откат 0283 невозможен: объединённых карточек заказчиков — 1"):
        command.downgrade(config, BEFORE)
    assert evidence(engine) == before


def test_the_model_and_the_migration_say_the_same(database):
    config, engine = database
    command.upgrade(config, "head")
    schema, table = inspect(engine), CustomerRow.__table__
    assert {column["name"]: column["nullable"] for column in schema.get_columns(table.name)} == {column.name: bool(column.nullable) for column in table.columns}
    named = {item["name"]: item["sqltext"] for item in schema.get_check_constraints(table.name)}
    assert named == {item.name: str(item.sqltext) for item in table.constraints if (item.name or "").startswith("ck_")}
    assert {item["name"] for item in schema.get_indexes(table.name)} == {item.name for item in table.indexes}
    (key,) = schema.get_foreign_keys(table.name)
    assert (key["name"], key["constrained_columns"], key["referred_table"], key["options"]) == (
        "fk_shipping_customers_merged_into", ["merged_into_id"], "shipping_customers", {"ondelete": "RESTRICT"})
