"""Opt-in real PostgreSQL proof of the read-only production unit of work (T1, prod 23.11); isolated schema in loopback
erp_stock_test only (CI job migrations-pg).

A read runs in a REPEATABLE READ, READ ONLY transaction and never takes the global production-resources advisory lock,
so it neither queues behind a writer nor — read inside a writer on the same thread — waits for its own outer lock.
Every switched GET runs here on seeded data: a FOR UPDATE / write in it fails in PostgreSQL itself, an advisory lock
(lock_project_run, resources.acquire) in the unit of work's own guard."""

from __future__ import annotations

import os
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

from app.modules.production import resource_infrastructure
from app.modules.production.infrastructure import (
    ProductionTaskRow, ReadOnlyProductionUnitOfWork, SqlAlchemyProductionReadUnitOfWork, SqlAlchemyProductionUnitOfWork,
)
from app.modules.production.resource_claims import ResourcesBusy
from app.modules.production.resource_infrastructure import ResourceGenerationRow, SqlAlchemyResourceClaims
from app.shared.advisory_lock import lock_project_run
from app.shared.persistence import create_schema
from app.workflows.production_resource_context import production_resources
from tests.production.test_read_uow import seeded_app, sweep_switched_gets

ADVISORY_HELD = text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND pid = pg_backend_pid()")


@pytest.fixture
def engine():
    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        pytest.skip("ERP_TEST_POSTGRES_URL is not set (read-only production unit of work not verified on PostgreSQL)")
    url = make_url(raw)
    if url.drivername not in {"postgresql", "postgresql+psycopg"} or url.host not in {"localhost", "127.0.0.1", "::1"} \
            or url.database != "erp_stock_test" or url.query:
        pytest.fail("Read UoW tests require PostgreSQL on loopback, database erp_stock_test, no URL options")
    url = url.set(drivername="postgresql+psycopg")
    schema = f"erp_read_uow_{uuid4().hex}"
    options = {"connect_timeout": 5, "hostaddr": "::1" if url.host == "::1" else "127.0.0.1",
               "options": "-cstatement_timeout=15000 -clock_timeout=10000 -cidle_in_transaction_session_timeout=30000"}
    admin = create_engine(url, poolclass=NullPool, connect_args=options)
    result = create_engine(url, poolclass=NullPool, isolation_level="READ COMMITTED",
                           connect_args={**options, "options": options["options"] + f" -csearch_path={schema}"})
    created = False
    try:
        with admin.begin() as connection:
            connection.execute(CreateSchema(schema))
        created = True
        create_schema(result)
        with Session(result) as session:
            session.add(ResourceGenerationRow(id=1, version=0))
            session.commit()
        yield result
    finally:
        result.dispose()
        if created:
            with admin.begin() as connection:
                connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


def test_read_uow_is_a_read_only_snapshot_without_the_resource_lock(engine):
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    with SqlAlchemyProductionReadUnitOfWork(sessions, production_resources) as uow:
        assert uow.session.execute(text("SELECT current_setting('transaction_read_only')")).scalar() == "on"
        assert uow.session.execute(text("SELECT current_setting('transaction_isolation')")).scalar() == "repeatable read"
        assert list(uow.production.list(10)) == []
        assert uow.session.execute(ADVISORY_HELD).scalar() == 0
        with pytest.raises(ReadOnlyProductionUnitOfWork):
            uow.resources.acquire()  # the global production-resources lock never reaches the database
        with pytest.raises(ReadOnlyProductionUnitOfWork):
            lock_project_run(uow.session, "591K.3")
        assert uow.session.execute(ADVISORY_HELD).scalar() == 0
    with SqlAlchemyProductionReadUnitOfWork(sessions) as uow:
        # Past the ORM guard (a raw connection statement) PostgreSQL itself refuses: 25006 read_only_sql_transaction.
        with pytest.raises(DBAPIError) as refused:
            uow.session.connection().execute(select(ProductionTaskRow.id).with_for_update())
        assert getattr(refused.value.orig, "sqlstate", None) == "25006"
    with SqlAlchemyProductionReadUnitOfWork(sessions) as uow:
        with pytest.raises(DBAPIError) as refused:
            uow.session.connection().execute(text("UPDATE production_resource_generation SET version = version + 1"))
        assert getattr(refused.value.orig, "sqlstate", None) == "25006"
        with pytest.raises(ReadOnlyProductionUnitOfWork):
            uow.commit()
    with SqlAlchemyProductionUnitOfWork(sessions, production_resources) as uow:  # the writer still takes it (sanity)
        assert uow.session.execute(ADVISORY_HELD).scalar() == 1
        assert uow.session.execute(text("SELECT current_setting('transaction_read_only')")).scalar() == "off"


def test_a_read_inside_a_writer_on_the_same_thread_does_not_wait_for_its_lock(engine, monkeypatch):
    """Prod 23.11: a nested production UoW waited for the advisory lock its own outer UoW held. A nested WRITER still
    would (here: 503 after a short wait); a nested READ takes no lock and answers at once."""
    monkeypatch.setattr(resource_infrastructure, "LOCK_WAIT", "300ms")
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    with SqlAlchemyProductionUnitOfWork(sessions, production_resources) as writer:
        assert writer.session.execute(ADVISORY_HELD).scalar() == 1
        with pytest.raises(ResourcesBusy):
            with SqlAlchemyProductionUnitOfWork(sessions, production_resources):
                pass
        with SqlAlchemyProductionReadUnitOfWork(sessions, production_resources) as reader:
            assert reader.session.get(ResourceGenerationRow, 1).version == 0
            assert list(reader.production.list(10)) == []
        assert SqlAlchemyResourceClaims(writer.session).generation() == 0  # the outer writer is intact


def test_every_switched_get_runs_read_only_on_seeded_postgres(engine):
    with seeded_app(engine, production_resources) as (client, ids):
        sweep_switched_gets(client, ids)
