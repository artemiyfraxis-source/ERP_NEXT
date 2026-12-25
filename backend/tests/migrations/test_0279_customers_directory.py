"""0279: справочник заказчиков — вверх, вниз, снова вверх на засеянной базе: строк столько же, текст доставки каждой карточки
и отправки тот же до знака, у каждого названия одна строка; откат отказывает, когда есть введённое человеком."""

from __future__ import annotations

import importlib.util
import shutil
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import create_engine, inspect, text

from app.modules.shipping import customers_infrastructure as models
from app.modules.shipping.infrastructure import SHIPMENT_CUSTOMER_CHECK
from tests.migrations.check_seeded_downgrade import evidence
from tests.migrations.seed_any_revision import seed
from tests.shipping.test_pack_decision_migration import _config

BEFORE, HEAD = "0273_evidence_rows_immutable", "0279_customers_directory"
DELIVERY = "receiver, shipping_point, contact, phone, terms, carrier"
TEXT = {  # всё, что было в этих таблицах до 0279
    "shipments": f"id, number, version, status, customer, {DELIVERY}, inherited_fields, delivery_snapshot_at",
    "shipping_project_addressees": f"project, version, {DELIVERY}, customer_address, updated_at",
    "shipping_item_addressees": f"project_key, item_index, version, {DELIVERY}, override_fields, updated_at",
    "shipping_customers": "id, inn, name_key, name, last_project, upd_type, created_at, updated_at",
    "shipping_customer_uses": "id, customer_id, kind, key, value, extra, uses, last_used_at, last_project",
    "shipping_customer_projects": "project_key, customer_id, project, linked_at",
}
A, B, C, D = (f"{number:032x}" for number in (0xA1, 0xB1, 0xC1, 0xD1))


def _module():
    path = next((Path(__file__).parents[2] / "migrations" / "versions").glob("0279_*.py"))
    spec = importlib.util.spec_from_file_location("migration_0279", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _rows(engine):
    with engine.connect() as db:
        return {table: sorted(tuple(row) for row in db.execute(text(f"SELECT {columns} FROM {table}"))) for table, columns in TEXT.items()}


@pytest.fixture(scope="module")
def seeded(tmp_path_factory):
    """База на 0273: строки во всех таблицах и четыре заказчика — двое с одним названием и разными ИНН, третий без ИНН."""
    path = tmp_path_factory.mktemp("customers-0279") / "seeded.db"
    with pytest.MonkeyPatch.context() as patch:
        patch.delenv("ERP_DATABASE_URL", raising=False)
        command.upgrade(_config(path), BEFORE)
    engine = create_engine(f"sqlite+pysqlite:///{path.as_posix()}")
    seed(engine)
    with engine.begin() as db:
        for identifier, inn, key, name in ((A, "7700000016", "ромашка", "ООО «Ромашка»"), (B, "7700000023", "ромашка", "Ромашка"),
                                           (C, "5000000031", "ип иванов", "ИП Иванов"), (D, None, "ип иванов", "ИП Иванов")):
            db.execute(text("INSERT INTO shipping_customers (id, inn, name_key, name, last_project, created_at, updated_at) VALUES "
                            "(:id, :inn, :key, :name, '901К.1', '2026-12-01 09:00:00', '2026-12-02 09:00:00')"),
                       {"id": identifier, "inn": inn, "key": key, "name": name})
        db.execute(text("UPDATE shipments SET customer = ' ООО \"Ромашка\" ', receiver = 'Склад  №2', shipping_point = 'самовывоз', "
                        "contact = 'сами заберут', phone = '—', carrier = 'сдек'"))
    engine.dispose()
    return path


@pytest.fixture
def database(seeded, tmp_path, monkeypatch):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "erp.db"
    shutil.copyfile(seeded, path)
    engine = create_engine(f"sqlite+pysqlite:///{path.as_posix()}")
    yield _config(path), engine
    engine.dispose()


def test_up_down_up_keeps_every_row_and_every_delivery_text(database):
    config, engine = database
    before, whole = _rows(engine), evidence(engine)
    assert all(before.values()), "засеяны все таблицы"
    command.upgrade(config, HEAD)
    assert _rows(engine) == before
    with engine.connect() as db:
        names = {row.name_key: row.customer_id for row in db.execute(text("SELECT name_key, customer_id FROM shipping_customer_names"))}
        assert (names.pop("ромашка"), names.pop("ип иванов")) == (None, D)  # два ИНН — ничьё; без ИНН — раньше остальных
        assert names == {row.name_key: row.id for row in db.execute(text(
            "SELECT name_key, id FROM shipping_customers WHERE name_key NOT IN ('ромашка', 'ип иванов')"))}
        for table in ("shipping_customer_addresses", "shipping_customer_contacts"):
            assert db.execute(text(f"SELECT count(*) FROM {table}")).scalar_one() == 0  # из накопленного записи не создаются
        assert db.execute(text("SELECT count(*) FROM shipping_customer_uses WHERE decision IS NOT NULL OR version <> 1")).scalar_one() == 0
        assert db.execute(text("SELECT count(*) FROM shipping_customers WHERE verified_at IS NOT NULL OR archived_at IS NOT NULL "
                               "OR kpp IS NOT NULL OR version <> 1")).scalar_one() == 0
        for table in ("shipments", "shipping_project_addressees", "shipping_item_addressees"):
            assert db.execute(text(f"SELECT count(*) FROM {table} WHERE address_id IS NOT NULL OR contact_id IS NOT NULL")).scalar_one() == 0
        assert db.execute(text("SELECT count(*) FROM shipments WHERE customer_id IS NOT NULL")).scalar_one() == 0
    first = evidence(engine)
    command.downgrade(config, BEFORE)
    assert evidence(engine) == whole  # схема и каждая строка каждой таблицы — прежние
    command.upgrade(config, HEAD)
    assert evidence(engine) == first


@pytest.mark.parametrize("entered,what", [
    ("UPDATE shipping_customers SET comment = 'Звонить заранее' WHERE id = :a", "реквизиты"),
    ("UPDATE shipping_customers SET archived_at = '2026-12-25' WHERE id = :a", "архив"),
    ("INSERT INTO shipping_customer_addresses (id, customer_id, text, key, is_main, created_at, version) "
     "VALUES ('01', :a, 'г. Тула', 'г тула', 0, '2026-12-25', 1)", "адреса"),
    ("INSERT INTO shipping_customer_contacts (id, customer_id, person, key, is_main, created_at, version) "
     "VALUES ('01', :a, 'Иванов', 'иванов|', 0, '2026-12-25', 1)", "получатели"),
    ("UPDATE shipping_customer_uses SET decision = 'hidden', decided_at = '2026-12-25', decided_by = 'Менеджер'", "разобранные"),
    ("UPDATE shipping_customers SET name = 'АО «Василёк»', name_key = 'ао василек' WHERE id = :d", None),
    ("UPDATE shipments SET customer_id = :a", "ссылки отправок"),
    ("INSERT INTO shipping_customer_names (name_key, customer_id, name, created_at) VALUES ('старое', :a, 'Старое', '2026-12-25')", "прежние названия"),
])
def test_downgrade_refuses_to_lose_what_people_entered(database, entered, what):
    config, engine = database
    command.upgrade(config, HEAD)
    with engine.begin() as db:
        db.execute(text(entered), {name: value for name, value in (("a", A), ("d", D)) if f":{name}" in entered})
    before = evidence(engine)
    if what is None:  # «ИП Иванов» остаётся названием другого заказчика — терять нечего
        command.downgrade(config, BEFORE)
        return
    with pytest.raises(RuntimeError, match=f"Откат 0279 невозможен.*{what}"):
        command.downgrade(config, BEFORE)
    assert evidence(engine) == before


def test_the_models_and_the_migration_say_the_same(database):
    module = _module()
    assert module.DESTRUCTIVE is False and module.down_revision == BEFORE
    for mine, theirs in ((module.CUSTOMER_CHECKS, models.CUSTOMER_CHECKS), (module.NAME_CHECKS, models.NAME_CHECKS),
                         (module.ADDRESS_CHECKS, models.ADDRESS_CHECKS), (module.CONTACT_CHECKS, models.CONTACT_CHECKS),
                         (module.USE_CHECKS, models.USE_CHECKS)):
        assert mine.items() <= theirs.items()
    assert module.SHIPMENT_CHECK == SHIPMENT_CUSTOMER_CHECK
    config, engine = database
    command.upgrade(config, HEAD)
    schema = inspect(engine)
    for table in (*(row_class.__table__ for row_class in (
            models.CustomerRow, models.CustomerNameRow, models.CustomerAddressRow, models.CustomerContactRow, models.CustomerUseRow)),
                  *(models.Base.metadata.tables[name] for name in ("shipments", "shipping_project_addressees", "shipping_item_addressees"))):
        assert {column["name"]: column["nullable"] for column in schema.get_columns(table.name)} == {
            column.name: bool(column.nullable) for column in table.columns}, table.name
        assert {index["name"]: (index["column_names"], bool(index["unique"]), str(index.get("dialect_options", {}).get("sqlite_where", "")))
                for index in schema.get_indexes(table.name) if not index["name"].startswith("sqlite_")} == {
            index.name: ([column.name for column in index.columns], index.unique, str(index.dialect_options["sqlite"].get("where") if
                         index.dialect_options["sqlite"].get("where") is not None else "")) for index in table.indexes}, table.name
        assert {item["name"] for item in schema.get_foreign_keys(table.name)} >= {
            key.name for key in table.foreign_key_constraints if key.name}, table.name
