"""Архивные заводские номера КБ, отгруженных до номеров (0246, владелец 07.12.2026): номер из SQL миграции совпадает
с `factory_number()`, поиск по скану — точным совпадением, распределитель заданий идёт после архива, объём 400 000 шт."""

from datetime import UTC, datetime
import importlib.util
from pathlib import Path
import time
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.modules.production.application import LaunchProductionCommand, launch_production
from app.modules.production.domain import ProductionValidationError
from app.modules.production.archive_numbers import (ARCHIVE_BLOCK_ID, ARCHIVE_IN_STOCK, ARCHIVE_SHIPPED, archive_block,
                                                    stored_number_candidates)
from app.modules.production.infrastructure import SqlAlchemyProductionUnitOfWork
from app.modules.production.traceability import factory_number
from app.shared.persistence import create_schema
from tests.production.test_network_execution import MASTER, NOW, _op

_MIGRATION = Path(__file__).parents[2] / "migrations" / "versions" / "0246_archive_factory_numbers.py"
_spec = importlib.util.spec_from_file_location("migration_0246", _MIGRATION)
migration = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(migration)
CREATED = datetime(2026, 12, 7, 9, tzinfo=UTC)


def _engine(url="sqlite+pysqlite:///:memory:"):
    engine = create_engine(url, connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    return engine


def _good(connection, project, item_index, accepted, sent=0):
    good_id = uuid4()
    connection.execute(text(
        "INSERT INTO finished_goods (id, version, project, item_index, customer, article, name, ordered, unit, accepted,"
        " shipped, note, sent, before_erp, location, transferred)"
        " VALUES (:id, 1, :project, :item, 'Заказчик', 'А-1', 'Жгут', :qty, 'шт', :qty, :sent, '', :sent, 0, '', 0)"),
        {"id": good_id.hex, "project": project, "item": item_index, "qty": accepted, "sent": sent})
    return good_id


def _archive(connection, project, item_index, pieces, *, first=1, shipped=0):
    good_id = _good(connection, project, item_index, pieces, shipped)
    migration.fill_items(connection, good_id=good_id, project=project, item_index=item_index,
                         designation=migration.kb_designation(item_index), first=first, pieces=pieces,
                         shipped=shipped, now=CREATED)
    return good_id


@pytest.mark.parametrize(("project", "item_index"), [
    ("591K.3", "КБ1"), ("831К. ", "КБ-2"), ("708к.4", "591K.3.КБ12"), (" 2000 K ", "KB 7"), ("180К.11", "КБ1"),
])
def test_the_migration_sql_builds_exactly_the_python_factory_number(project, item_index):
    engine = _engine()
    with engine.begin() as connection:
        good_id = _archive(connection, project, item_index, 12, first=9, shipped=5)
        rows = connection.execute(text(
            "SELECT item_serial, product_designation, factory_number, status FROM production_archive_items"
            " WHERE finished_good_id = :id ORDER BY item_serial"), {"id": good_id.hex}).all()
    designation = migration.kb_designation(item_index)
    assert [(k, product, number) for k, product, number, _status in rows] == [
        (k, designation, factory_number(project, designation, k)) for k in range(9, 21)]
    assert [status for *_rest, status in rows] == [ARCHIVE_SHIPPED] * 5 + [ARCHIVE_IN_STOCK] * 7
    assert migration.factory_project(project) == factory_number(project, "КБ1", 1)[4:-6]


def test_scan_forms_map_to_the_stored_number():
    assert stored_number_candidates("frx.591k.3.кб1.007") == ["FRX.591К.3.КБ1.7"]
    assert stored_number_candidates(" № FRX.591К.3.КБ1.7 ") == ["FRX.591К.3.КБ1.7"]
    assert stored_number_candidates("FRX.591K.3.KB1.7") == ["FRX.591К.3.КВ1.7", "FRX.591К.3.КБ1.7"]
    assert stored_number_candidates("FRX.708K.4.120907/aa.12") == [factory_number("708К.4", "120907/AA", 12)]
    assert stored_number_candidates("ПЗ-0001-0003") == [] and stored_number_candidates("") == []
    assert archive_block(0, "КБ1") == {} and archive_block(350, "КБ1") == {ARCHIVE_BLOCK_ID: (1, 350, "КБ1")}


def _factory(engine):
    return lambda: SqlAlchemyProductionUnitOfWork(sessionmaker(bind=engine, expire_on_commit=False, class_=Session))


@pytest.fixture()
def engine():
    return _engine()


def test_lookups_counts_and_pages_read_by_index_and_never_find_a_task_item(engine):
    factory = _factory(engine)
    with engine.begin() as connection:
        good = _archive(connection, "591К.3", "КБ1", 30, first=4, shipped=10)
        _archive(connection, "591K.3", "КБ-1", 5, first=34)   # the same factory project spelled with a Latin K
        other = _archive(connection, "700К.1", "КБ1", 3)
    with factory() as uow:
        found = uow.serials.archive_by_factory_number("frx.591k.3.кб1.012")
        assert (found.finished_good_id, found.item_serial, found.factory_number, found.status) == (
            good, 12, "FRX.591К.3.КБ1.12", ARCHIVE_SHIPPED)
        assert uow.serials.archive_by_factory_number("FRX.591K.3.KB1.20").item_serial == 20   # «KB» typed in Latin
        assert uow.serials.archive_by_factory_number("FRX.591К.3.КБ1.3") is None             # before the range
        assert uow.serials.archive_by_factory_number("ПЗ-0001-0001") is None
        # An archive number is no task item: the serial lookups and the public passport (by_factory_number) say «нет».
        assert uow.serials.by_factory_number("FRX.591К.3.КБ1.12") is None
        assert uow.qc_reviews.find_serials("FRX.591К.3.КБ1.12") == []
        assert uow.serials.archive_counts([good, other, uuid4()]) == {
            good: {ARCHIVE_SHIPPED: 10, ARCHIVE_IN_STOCK: 20}, other: {ARCHIVE_IN_STOCK: 3}}
        page = uow.serials.archive_page(good, 25, 10)
        assert [item.item_serial for item in page] == [29, 30, 31, 32, 33]
        assert uow.serials.archive_page(good, 0, 0) == []
        assert uow.serials.archive_last_serial("591K.3.", "КБ1") == 38
        assert uow.serials.archive_last_serial("700К.1", "КБ2") == 0 and uow.serials.archive_last_serial("", "КБ1") == 0


def _launch(factory, project, item, key):
    return launch_production(LaunchProductionCommand(
        idempotency_key=key, project=project, item=item, name="Жгут", quantity=3, fulfillment_request_id=None,
        deadline=None, operations=(_op(1, "Нарезка"),), actor=MASTER, now=NOW,
    ), factory())


def _numbers(factory, task_id):
    with factory() as uow:
        return [unit.factory_number for unit in uow.serials.list_for_task(task_id)]


def test_a_new_task_of_an_archived_kb_counts_after_the_archive(engine):
    factory = _factory(engine)
    with engine.begin() as connection:
        _archive(connection, "591К.3", "КБ1", 350, shipped=350)
    first = _launch(factory, "591K.3", "591K.3.КБ1", "a")
    assert _numbers(factory, first.id) == [f"FRX.591К.3.КБ1.{k}" for k in (351, 352, 353)]
    second = _launch(factory, "591K.3", "591K.3.КБ1", "b")
    assert _numbers(factory, second.id) == [f"FRX.591К.3.КБ1.{k}" for k in (354, 355, 356)]
    other = _launch(factory, "591K.3", "591K.3.КБ2", "c")     # another изделие of the project starts from 1
    assert _numbers(factory, other.id) == [f"FRX.591К.3.КБ2.{k}" for k in (1, 2, 3)]


def test_volume_400k_archive_items_of_one_kb(tmp_path):
    """Объём (владелец: заказы по 350 000 шт ещё будут); запуск отдельно: `-k volume`."""
    engine = _engine(f"sqlite+pysqlite:///{(tmp_path / 'volume.db').as_posix()}")
    started = time.perf_counter()
    with engine.begin() as connection:
        good = _archive(connection, "35К.М.35", "КБ1", 400_000, shipped=350_000)
    fill = time.perf_counter() - started
    with _factory(engine)() as uow:
        started = time.perf_counter()
        found = uow.serials.archive_by_factory_number("frx.35k.m.35.кб1.0399999")
        lookup = time.perf_counter() - started
        started = time.perf_counter()
        counts = uow.serials.archive_counts([good])
        count = time.perf_counter() - started
        started = time.perf_counter()
        last = uow.serials.archive_last_serial("35К.М.35", "КБ1")
        page = uow.serials.archive_page(good, 399_990, 50)
        tail = time.perf_counter() - started
    print(f"\n400 000 archive items: fill {fill:.2f} s, lookup {lookup * 1000:.1f} ms, counts {count * 1000:.1f} ms, "
          f"last k + deep page {tail * 1000:.1f} ms")
    assert found is not None and found.item_serial == 399_999 and found.status == ARCHIVE_IN_STOCK
    assert counts == {good: {ARCHIVE_SHIPPED: 350_000, ARCHIVE_IN_STOCK: 50_000}}
    assert last == 400_000 and [item.item_serial for item in page] == list(range(399_991, 400_001))
    assert fill < 30 and lookup < 1 and count < 1 and tail < 1


def test_an_archive_number_is_never_given_to_a_task_item(engine):
    factory = _factory(engine)
    with engine.begin() as connection:
        _archive(connection, "591К.3", "КБ1", 5)
    task = _launch(factory, "591K.3", "ПФ2", "pf")      # not a КБ: launched without numbers
    with factory() as uow:
        uow.serials.ensure_task(task.id, task.number, task.quantity)
        with pytest.raises(ProductionValidationError, match="архивному изделию"):
            uow.serials.assign_factory_numbers(task.id, "КБ1", {1: (5, "FRX.591К.3.КБ1.5")})
    assert not any(_numbers(factory, task.id))
