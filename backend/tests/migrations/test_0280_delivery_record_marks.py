"""0280: отметка «ссылку поставил разбор» — вверх, вниз, вверх на засеянной базе: строки те же, отметки пустые; отметка без
ссылки и на чужое значение не пишется; откат отказывает, пока отметки есть."""

from __future__ import annotations

import shutil

import pytest
from alembic import command
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.exc import IntegrityError

from app.modules.shipping.infrastructure import ItemAddresseeRow, ProjectAddresseeRow, ShipmentRow
from tests.migrations.check_seeded_downgrade import evidence
from tests.migrations.seed_any_revision import seed
from tests.migrations.test_0279_customers_directory import _rows as delivery_rows
from tests.shipping.test_pack_decision_migration import _config

BEFORE, HEAD = "0278_vna_port_cables", "0280_delivery_record_marks"
TABLES = (ProjectAddresseeRow, ItemAddresseeRow, ShipmentRow)
MARKS = ("address_value_id", "contact_value_id")


@pytest.fixture(scope="module")
def seeded(tmp_path_factory):
    path = tmp_path_factory.mktemp("marks-0280") / "seeded.db"
    with pytest.MonkeyPatch.context() as patch:
        patch.delenv("ERP_DATABASE_URL", raising=False)
        command.upgrade(_config(path), BEFORE)
    engine = create_engine(f"sqlite+pysqlite:///{path.as_posix()}")
    seed(engine)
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


def test_up_down_up_keeps_every_row(database):
    config, engine = database
    before, whole = delivery_rows(engine), evidence(engine)
    command.upgrade(config, HEAD)
    assert delivery_rows(engine) == before
    with engine.connect() as db:
        for table in TABLES:
            assert db.execute(text(f"SELECT count(*) FROM {table.__tablename__} WHERE " + " OR ".join(f"{mark} IS NOT NULL" for mark in MARKS))).scalar_one() == 0
    first = evidence(engine)
    command.downgrade(config, BEFORE)
    assert evidence(engine) == whole
    command.upgrade(config, HEAD)
    assert evidence(engine) == first


def test_a_mark_stands_only_beside_its_reference_and_blocks_the_downgrade(database):
    config, engine = database
    command.upgrade(config, HEAD)
    with engine.connect() as db:
        value = db.execute(text("SELECT id FROM shipping_customer_uses LIMIT 1")).scalar_one()
    for table in TABLES:
        for mark in MARKS:
            key = mark.replace("_value", "")
            for sql in (f"UPDATE {table.__tablename__} SET {key} = NULL, {mark} = :value", f"UPDATE {table.__tablename__} SET {mark} = 'nobody'"):
                with pytest.raises(IntegrityError), engine.begin() as db:
                    db.execute(text(sql), {"value": value} if ":value" in sql else {})
    with engine.begin() as db:
        db.execute(text("UPDATE shipping_project_addressees SET address_value_id = :value WHERE address_id IS NOT NULL"), {"value": value})
    before = evidence(engine)
    with pytest.raises(RuntimeError, match="Их снимет возврат этих решений"):
        command.downgrade(config, BEFORE)
    assert evidence(engine) == before
    with engine.begin() as db:  # уехавшую отправку возврат решения не освобождает — выход только копия базы
        db.execute(text("UPDATE shipments SET status = 'Закрыта', customer_id = (SELECT customer_id FROM shipping_customer_addresses ORDER BY id LIMIT 1), "
                        "address_id = (SELECT id FROM shipping_customer_addresses ORDER BY id LIMIT 1), address_value_id = :value"), {"value": value})
    with pytest.raises(RuntimeError, match="в уехавших, закрытых и отменённых отправках — 6.*восстановите копию базы"):
        command.downgrade(config, BEFORE)


def test_the_models_and_the_migration_say_the_same(database):
    config, engine = database
    command.upgrade(config, "head")  # модели — на сегодня: следующие миграции их дополняют
    schema = inspect(engine)
    for table in (row_class.__table__ for row_class in TABLES):
        assert {column["name"]: column["nullable"] for column in schema.get_columns(table.name)} == {
            column.name: bool(column.nullable) for column in table.columns}
        named = {item["name"]: item["sqltext"] for item in schema.get_check_constraints(table.name)}
        for mark in MARKS:
            name = f"ck_{table.name}_{mark.removesuffix('_id')}"
            assert named[name] == next(str(item.sqltext) for item in table.constraints if item.name == name)
        assert {f"ix_{table.name}_{mark}" for mark in MARKS} <= {item["name"] for item in schema.get_indexes(table.name)}
        assert {f"fk_{table.name}_{mark.removesuffix('_id')}" for mark in MARKS} <= {item["name"] for item in schema.get_foreign_keys(table.name)}
