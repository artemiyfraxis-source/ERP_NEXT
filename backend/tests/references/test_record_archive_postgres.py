"""Opt-in real PostgreSQL proof of «В архив» записи «Базы данных» (L15b); isolated schema in loopback erp_stock_test only (CI
job migrations-pg). What SQLite cannot show: the place label is a PostgreSQL concatenation, the usage search sets a
statement timeout inside its own read-only transaction and takes no advisory lock, an ETK document is plain JSON (a
non-breaking hyphen comes back from the driver as the character, the Python key folds it), the unique entry index refuses a
second «В архив» of the same record."""

from __future__ import annotations

import os
from datetime import datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

from app.modules.references.application import (
    CreateRecordCommand, RecordArchiveCommand, archived_record_reasons, create_record, set_record_archived,
)
from app.modules.references.domain import ReferenceEntry, ReferenceKind, TechOperationTab
from app.modules.references.infrastructure import SqlAlchemyReferencesUnitOfWork
from app.modules.references.load_mirror import ACTOR
from app.modules.techcards.infrastructure import ProjectTechcardRow
from app.modules.warehouse.domain import StockLot
from app.modules.warehouse.infrastructure import SqlAlchemyWarehouseUnitOfWork
from app.shared.persistence import create_schema
from app.workflows.reference_usage import record_usage

NOW = datetime(2026, 12, 22, 10, 0)
ADVISORY_HELD = text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND pid = pg_backend_pid()")


@pytest.fixture
def sessions():
    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        pytest.skip("ERP_TEST_POSTGRES_URL is not set («В архив» записей базы не проверен на PostgreSQL)")
    url = make_url(raw)
    if url.drivername not in {"postgresql", "postgresql+psycopg"} or url.host not in {"localhost", "127.0.0.1", "::1"} \
            or url.database != "erp_stock_test" or url.query:
        pytest.fail("Record archive tests require PostgreSQL on loopback, database erp_stock_test, no URL options")
    url = url.set(drivername="postgresql+psycopg")
    schema = f"erp_record_archive_{uuid4().hex}"
    options = {"connect_timeout": 5, "hostaddr": "::1" if url.host == "::1" else "127.0.0.1",
               "options": "-cstatement_timeout=15000 -clock_timeout=10000 -cidle_in_transaction_session_timeout=30000"}
    admin = create_engine(url, poolclass=NullPool, connect_args=options)
    engine = create_engine(url, poolclass=NullPool, isolation_level="READ COMMITTED",
                           connect_args={**options, "options": options["options"] + f" -csearch_path={schema}"})
    created = False
    try:
        with admin.begin() as connection:
            connection.execute(CreateSchema(schema))
        created = True
        create_schema(engine)
        yield sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    finally:
        engine.dispose()
        if created:
            with admin.begin() as connection:
                connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


def _terminal(sessions, article: str):
    return create_record(CreateRecordCommand(
        tab=TechOperationTab.TERMINAL, fields={"terArticle": article, "terSeries": "Micro-Fit"}, actor=ACTOR, now=NOW,
    ), SqlAlchemyReferencesUnitOfWork(sessions))


def test_usage_names_places_by_their_postgres_labels_without_a_lock_and_archiving_goes_on(sessions):
    record = _terminal(sessions, "43030-0001")
    lot = StockLot.create(
        warehouse="ЦАР", grn="FRX.26.0000091", package="1", name="Контакт", article="430300001", item_type="Комплектующие",
        purpose="FRX.001", unit="шт", quantity=Decimal("10"), storage_location="1F4",
        source_receiving_ids=("20000000-0000-0000-0000-000000000001",))
    with SqlAlchemyWarehouseUnitOfWork(sessions) as uow:
        uow.warehouse.add(lot)
        uow.commit()
    with sessions() as session:
        session.add(ProjectTechcardRow(
            id=uuid4(), version=1, project="713К.4", item_index="КБ1", product_name="Жгут", source_calculation="",
            status="Выдана", revision=1, document={"operations": [{"inputs": [{"article": "43030\u20110001"}]}]},
            manual_operation_keys=[], created_at=NOW, updated_at=NOW))
        session.commit()

    class Watched(SqlAlchemyReferencesUnitOfWork):
        def __exit__(self, *args):
            self.locks = self.session.scalar(ADVISORY_HELD)
            return super().__exit__(*args)

    seen: list[Watched] = []
    found = record_usage(record.id, lambda: seen.append(Watched(sessions)) or seen[-1])

    assert found == {"places": ["партия FRX.26.0000091", "ЭТК 713К.4 поз. КБ1, выдана"], "total": 2, "complete": True}
    assert seen[0].locks == 0

    set_record_archived(RecordArchiveCommand(record_id=record.id, reason="дубль", actor=ACTOR, now=NOW, archive=True),
                        SqlAlchemyReferencesUnitOfWork(sessions))
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        assert archived_record_reasons(uow) == {record.id: "дубль"}
        key = str(record.id)
        with pytest.raises(IntegrityError):  # the unique index: one archive entry per record
            uow.references.add(ReferenceEntry(uuid4(), ReferenceKind.RECORD_ARCHIVE, key, key, "второй раз", 1))


def test_a_slow_search_stops_at_the_budget_and_says_so(sessions):
    record = _terminal(sessions, "SLOW-1")
    found = record_usage(record.id, lambda: SqlAlchemyReferencesUnitOfWork(sessions), budget=0.0)
    assert found["complete"] is False
