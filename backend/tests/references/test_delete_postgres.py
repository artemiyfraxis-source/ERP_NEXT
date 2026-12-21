"""«База данных»: the delete of a record against the writers that use its text, on PostgreSQL (opt in with
ERP_TEST_POSTGRES_URL, database erp_stock_test, one schema per test). Locale C lowers no Cyrillic in SQL: the check
case-folds in Python."""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from decimal import Decimal
from threading import Event
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

from app.modules.references.application import delete_record
from app.modules.references.domain import ReferenceValidationError, TechOperationRecord, TechOperationTab
from app.modules.references.infrastructure import SqlAlchemyReferencesUnitOfWork
from app.modules.warehouse.domain import StockLot
from app.modules.warehouse.infrastructure import SqlAlchemyWarehouseUnitOfWork
from app.shared.identity import Actor
from app.shared.persistence import create_schema
from app.workflows.reference_usage import reference_usages

NOW = datetime(2026, 12, 21, 10, 0)
ACTOR = Actor(id=UUID(int=0), name="Тест", department="System")


@pytest.fixture()
def sessions():
    raw_url = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw_url is None:
        pytest.skip("ERP_TEST_POSTGRES_URL is not set (PostgreSQL reference tests)")
    url = make_url(raw_url).set(drivername="postgresql+psycopg")
    assert url.host in {"localhost", "127.0.0.1", "::1"} and url.database == "erp_stock_test"
    schema = f"erp_ref_{uuid4().hex}"
    args = {"connect_timeout": 5, "hostaddr": "127.0.0.1", "options": "-cstatement_timeout=20000 -clock_timeout=15000"}
    admin = create_engine(url, connect_args=args, poolclass=NullPool)
    engine = create_engine(url, poolclass=NullPool, connect_args={**args, "options": f"{args['options']} -csearch_path={schema}"})
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))
    try:
        create_schema(engine)
        yield sessionmaker(bind=engine, expire_on_commit=False)
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


def _record(sessions, mark: str) -> TechOperationRecord:
    record = TechOperationRecord.create(tab=TechOperationTab.CAB_MULTI, display_text=mark, search_text=mark,
                                        source_sheet="БД.ПРОВ", sort_key=mark, fields={"Марка": mark}, edited_in_erp=True)
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        uow.tech_operations.save(record)
        uow.commit()
    return record


def _lot(article: str) -> StockLot:
    return StockLot.create(
        warehouse="ЦАР", grn="FRX.26.0000077", package=str(uuid4().int % 10**9), name="Кабель", article=article,
        item_type="Комплектующие", purpose="FRX.001", unit="м", quantity=Decimal("10"), storage_location="1F4",
        source_receiving_ids=("20000000-0000-0000-0000-000000000001",))


def _delete(sessions, record):
    uow = SqlAlchemyReferencesUnitOfWork(sessions)
    return delete_record(record.id, ACTOR, NOW, uow, user_delete=True, find_usages=lambda found, ids, names: reference_usages(
        uow.session, found.id, found.tab.value, ids=ids, names=names))


def test_cyrillic_is_case_folded_in_python_not_by_the_c_locale_database(sessions):
    record = _record(sessions, "мгтф 0,12")
    with SqlAlchemyWarehouseUnitOfWork(sessions) as uow:
        uow.warehouse.add(_lot("МГТФ-0,12"))
        uow.commit()
    with pytest.raises(ReferenceValidationError, match="партия"):
        _delete(sessions, record)
    lookalike = _record(sessions, "ШВВП 2×0,5")  # the same letters, Latin «B»
    with SqlAlchemyWarehouseUnitOfWork(sessions) as uow:
        uow.warehouse.add(_lot("ШBВП 2×0,5"))
        uow.commit()
    assert _delete(sessions, lookalike).id == lookalike.id


def test_a_delete_waits_for_a_lot_being_written_and_then_refuses(sessions):
    record = _record(sessions, "RG-316 TEST")
    written, release = Event(), Event()

    def writer():
        with SqlAlchemyWarehouseUnitOfWork(sessions) as uow:
            uow.warehouse.add(_lot("rg 316 test"))  # takes the key's lock, row not committed
            written.set()
            assert release.wait(20)
            uow.commit()

    with ThreadPoolExecutor(2) as pool:
        lot_future = pool.submit(writer)
        assert written.wait(20)
        delete_future = pool.submit(lambda: _delete(sessions, record))
        with pytest.raises(TimeoutError):
            delete_future.result(timeout=1.5)  # the delete waits on the lock: it cannot check around the open insert
        release.set()
        lot_future.result(timeout=20)
        with pytest.raises(ReferenceValidationError, match="партия"):
            delete_future.result(timeout=20)


def test_a_lot_written_after_the_delete_waits_for_it(sessions):
    record = _record(sessions, "RG-58 TEST")
    done = Event()
    holder = SqlAlchemyReferencesUnitOfWork(sessions)
    holder.__enter__()
    from app.shared.text_key import lock_text_keys
    lock_text_keys(holder.session, ["RG-58 TEST"])  # the delete's lock, held
    with ThreadPoolExecutor(1) as pool:
        def writer():
            with SqlAlchemyWarehouseUnitOfWork(sessions) as uow:
                uow.warehouse.add(_lot("rg58test"))
                uow.commit()
            done.set()
        future = pool.submit(writer)
        assert not done.wait(1.5)
        holder.session.rollback()
        holder.__exit__(None, None, None)
        future.result(timeout=20)
    assert done.is_set() and record.id


@pytest.mark.parametrize("text", [
    "RG-316/U", "rg 316", "МгТФ 0,12", "МГТФ-0,12", "мгтф\u20130,12", "Ёлка", "ЁЖ-1", "ҐЄІЇ ґєії", "430300001", "43030-0001",
    "A\tB\nC", "  X  ", "AUD\u2212H\u20111", "A\u00a0B", "\u0410-1", "A-1", "ШВВП 2×0,5", "",
])
def test_sql_canonical_is_canonical_key_on_postgresql_with_the_c_locale(sessions, text):
    from sqlalchemy import literal, select
    from app.shared.text_key import canonical_key, sql_canonical
    with sessions() as session:
        assert session.execute(select(sql_canonical(literal(text), "postgresql"))).scalar() == canonical_key(text)


def test_the_check_stays_fast_on_postgresql_and_finds_a_spelling_variant(sessions):
    import time
    from app.modules.techcards.infrastructure import ProjectTechcardRow
    from app.modules.warehouse.infrastructure import _row
    sample = _lot("X-0")
    with sessions() as session:
        for index in range(20000):
            row = _row(sample)
            row.id, row.package, row.article, row.name = uuid4(), str(index), f"ART-{index:05d}-{index % 7}", f"Деталь {index}"
            session.add(row)
        padding = [{"article": f"P-{n}", "text": "Резка провода " * 6} for n in range(300)]
        for index in range(200):
            document = {"operations": [{"inputs": padding + ([{"article": "43030-0001"}] if index == 7 else [])}]}
            session.add(ProjectTechcardRow(id=uuid4(), version=1, project=f"P{index}К.1", item_index="КБ1", product_name="Жгут",
                                           source_calculation="", status="Выдана", revision=1, document=document,
                                           manual_operation_keys=[], created_at=NOW, updated_at=NOW))
        session.commit()
    with sessions() as session:
        started = time.perf_counter()
        found = reference_usages(session, uuid4(), "ter", ids=["430300001"])
        elapsed = time.perf_counter() - started
    assert found == ["ЭТК P7К.1 поз. КБ1, выдана"] and elapsed < 2.0, (found, elapsed)
    with sessions() as session:
        started = time.perf_counter()
        assert reference_usages(session, uuid4(), "ter", ids=["МГТФ 0,12"]) == []
        assert time.perf_counter() - started < 2.0
