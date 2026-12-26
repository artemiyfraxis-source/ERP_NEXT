"""0278_vna_port_cables: one new table; what was there stays as it was, and the frozen CHECKs are those of the model."""

from importlib import import_module
from pathlib import Path

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import create_engine, func, inspect, select, table

from app.modules.production.vna_port_cables import PORT_CHECKS, VnaPortCablesRow
from tests.migrations.seed_any_revision import seed

PARENT, REVISION = "0274_vna_control_standard", "0278_vna_port_cables"
MIGRATION = import_module(f"migrations.versions.{REVISION}")


def test_the_frozen_checks_are_those_of_the_model():
    assert MIGRATION.PORT_CHECKS == PORT_CHECKS and MIGRATION.TABLE == VnaPortCablesRow.__tablename__ and MIGRATION.DESTRUCTIVE is False


def test_up_and_down_touch_no_row(tmp_path, monkeypatch):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    config = Config(Path(__file__).parents[2] / "alembic.ini")
    config.set_main_option("sqlalchemy.url", f"sqlite+pysqlite:///{(tmp_path / 'ports.db').as_posix()}")
    command.upgrade(config, PARENT)
    engine = create_engine(config.get_main_option("sqlalchemy.url"))

    def counts():
        with engine.connect() as connection:
            return {name: connection.scalar(select(func.count()).select_from(table(name)))
                    for name in inspect(connection).get_table_names() if name != "alembic_version"}
    try:
        seed(engine, rows=2)
        before = counts()
        command.upgrade(config, REVISION)
        assert counts() == {**before, MIGRATION.TABLE: 0}
        columns = {c["name"]: c["nullable"] for c in inspect(engine).get_columns(MIGRATION.TABLE)}
        assert columns == {c.name: c.nullable for c in VnaPortCablesRow.__table__.columns}
        command.downgrade(config, PARENT)
        assert counts() == before
    finally:
        engine.dispose()


@pytest.mark.parametrize("name", ["cable1_id", "cable2_id", "adapter1_id", "adapter2_id", "vna_id"])
def test_a_card_that_stands_on_a_port_cannot_be_deleted(name):
    key, = VnaPortCablesRow.__table__.c[name].foreign_keys
    assert key.target_fullname == "production_instruments.id" and key.ondelete == "RESTRICT"


@pytest.mark.parametrize("rows, seeded, adapters", [(2, 0, False), (3, 3, False), (6, 6, True)])
def test_the_next_migration_is_tried_over_rows_of_this_table(tmp_path, monkeypatch, rows, seeded, adapters):
    """The generic seeder gives one parent to every foreign key of a row; here the cards must differ."""
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    config = Config(Path(__file__).parents[2] / "alembic.ini")
    config.set_main_option("sqlalchemy.url", f"sqlite+pysqlite:///{(tmp_path / 'seeded.db').as_posix()}")
    command.upgrade(config, REVISION)
    engine = create_engine(config.get_main_option("sqlalchemy.url"))
    try:
        assert seed(engine, rows=rows).get(MIGRATION.TABLE, 0) == seeded
        with engine.connect() as connection:
            found = connection.scalar(select(func.count(VnaPortCablesRow.adapter1_id)))
        assert found == (seeded if adapters else 0)
    finally:
        engine.dispose()
