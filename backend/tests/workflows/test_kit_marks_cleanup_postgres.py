"""Снятие маркировки из комплектов и кладовщик одновременно, на PostgreSQL: кто записал первым, тот и прав, второй
отказан целиком. Своя схема в loopback-базе erp_stock_test (CI, migrations-pg); без ERP_TEST_POSTGRES_URL пропускается."""

from __future__ import annotations

import os
import threading
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.orm.exc import StaleDataError
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

import app.main  # noqa: F401 — вся схема
from dataclasses import replace

from app.modules.fulfillment.domain import FulfillmentStatus
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentUnitOfWork
from app.shared.persistence import create_schema
from tests.workflows.test_kit_marks_cleanup import MARK, events, line, picked, put, run, stored


@pytest.fixture()
def factory():
    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        pytest.skip("ERP_TEST_POSTGRES_URL is not set (kit marks cleanup not verified on PostgreSQL)")
    url = make_url(raw)
    if url.host not in {"localhost", "127.0.0.1", "::1"} or url.database != "erp_stock_test" or url.query:
        pytest.fail("PostgreSQL tests require loopback database erp_stock_test without URL options")
    url = url.set(drivername="postgresql+psycopg")
    schema = f"erp_kit_marks_{uuid4().hex}"
    admin = create_engine(url, poolclass=NullPool)
    engine = create_engine(url, poolclass=NullPool, connect_args={
        "options": f"-cstatement_timeout=30000 -clock_timeout=20000 -csearch_path={schema}",
    })
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))
    try:
        create_schema(engine)
        sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
        yield lambda: SqlAlchemyFulfillmentUnitOfWork(sessions)
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


def mark_found(request):
    """The storekeeper: «есть, не заведено» on the mark."""
    return replace(request, version=request.version + 1, lines=tuple(
        item.mark_off_book() if item.name == MARK else item for item in request.lines
    ))


def test_a_mark_covered_between_the_read_and_the_write_stops_the_whole_run(factory):
    first = put(factory, 1, line("DB-9M"), line(MARK))
    second = put(factory, 2, line("DB-9M"), line(MARK))

    def racing():
        uow = factory()
        enter = uow.__enter__

        class Raced:
            def __enter__(self):
                enter()
                add, done = uow.fulfillment.add, []

                def add_after_the_storekeeper(request):
                    if request.id == second.id and not done:
                        done.append(True)
                        with factory() as other:
                            other.fulfillment.add(mark_found(second))
                            other.commit()
                    return add(request)

                uow.fulfillment.add = add_after_the_storekeeper
                return uow

            def __exit__(self, *error):
                return uow.__exit__(*error)

        return Raced()

    result = run(racing, apply=True)

    assert not result.applied and "ничего не записано" in result.error
    assert stored(factory, first) == first and events(factory) == []
    assert [item.off_book for item in stored(factory, second).lines] == [False, True]
    again = run(factory, apply=True)  # the covered mark stays, the other kit is cleaned
    assert [plan.kb for plan in again.plans] == ["КБ1"]


def test_the_storekeeper_who_comes_second_is_refused_and_nothing_is_lost(factory):
    kit = put(factory, 1, picked("DB-9M"), line(MARK), status=FulfillmentStatus.UNDERFILLED)
    refused: list[BaseException] = []

    def storekeeper():
        try:
            with factory() as uow:
                uow.fulfillment.get(kit.id)
                read.set()
                cleaned.wait(20)
                uow.fulfillment.add(mark_found(kit))
                uow.commit()
        except BaseException as error:  # noqa: BLE001 — checked below
            refused.append(error)

    read, cleaned = threading.Event(), threading.Event()
    thread = threading.Thread(target=storekeeper)
    thread.start()
    assert read.wait(20)
    applied = run(factory, apply=True)
    cleaned.set()
    thread.join(30)

    assert applied.applied and [type(error) for error in refused] == [StaleDataError]
    assert [item.name for item in stored(factory, kit).lines] == ["DB-9M"]
    assert run(factory, apply=True, undo=applied.run_id).applied
    assert [item.name for item in stored(factory, kit).lines] == ["DB-9M", MARK]
