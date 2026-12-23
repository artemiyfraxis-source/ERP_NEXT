"""Shared allocator: transaction ownership, concurrency, retries and immutable contracts."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime
import os
from threading import Barrier
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, create_mock_engine, func, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app.shared.clock import SHOP_TZ
from app.modules.warehouse.grn import (
    GrnCapacityExceeded, GrnCategory, GrnConflict, GrnContext, GrnRequest, fingerprint_body,
)
from app.modules.warehouse.grn_registry import GrnCounterRow, GrnRegistryRow, MaterialOwnerRow, SqlAlchemyGrnAllocator
from app.modules.warehouse.infrastructure import StockLotRow, WarehouseReceiptRow, WarehouseSequenceRow
from app.shared.persistence import Base
from app.workflows.grn_allocation import grn_allocator

NOW = datetime(2026, 11, 23, 12, tzinfo=UTC)
OWNER = uuid4()
TABLES = [MaterialOwnerRow.__table__, GrnCounterRow.__table__, GrnRegistryRow.__table__, WarehouseSequenceRow.__table__,
          WarehouseReceiptRow.__table__, StockLotRow.__table__]
# Categories numbered by the per-category counters (OLD continues the `manual:{year}` queue — its own tests below).
COUNTED = [category for category in GrnCategory if category != GrnCategory.OLD]


def request(category=GrnCategory.PPM, *, operation=None, source="warehouse_receipt", **changes):
    context = {
        GrnCategory.PPM: GrnContext(), GrnCategory.PAM: GrnContext(equipment="ОБ.099"),
        GrnCategory.GOS: GrnContext(purpose="Уборка цеха"),
        GrnCategory.SUB: GrnContext(subcontractor="contractor:42", production_order="591К.3", acceptance_document="Акт 12"),
        GrnCategory.CSM: GrnContext(owner_id=OWNER, customer_order="customer-order:17", transfer_document="Передача 6"),
        GrnCategory.FRX: GrnContext(production_order="591К.3", acceptance_document="act:12"),
        GrnCategory.RD: GrnContext(project="591К", purpose="Опытный образец"),
        GrnCategory.OLD: GrnContext(),
    }[category]
    return GrnRequest(**{"category": category, "source_kind": source, "source_op_id": operation or str(uuid4()),
                         "context": context, "body_fingerprint": fingerprint_body({"article": "A", "quantity": "2"}), **changes})


@pytest.fixture(params=["sqlite", "postgresql"])
def sessions(request, tmp_path):
    admin, schema = None, None
    if request.param == "sqlite":
        engine = create_engine(f"sqlite+pysqlite:///{(tmp_path / 'grn.db').as_posix()}", connect_args={"timeout": 20})
    else:
        raw = os.environ.get("ERP_TEST_POSTGRES_URL")
        if not raw:
            pytest.skip("ERP_TEST_POSTGRES_URL is not configured; concurrency also runs on SQLite")
        url = make_url(raw)
        if url.drivername not in {"postgresql", "postgresql+psycopg"} or url.host not in {"localhost", "127.0.0.1", "::1"} or url.database != "erp_stock_test" or url.query:
            pytest.fail("GRN PostgreSQL tests require loopback erp_stock_test without URL options")
        url = url.set(drivername="postgresql+psycopg")
        schema = f"grn_test_{uuid4().hex}"
        args = {"connect_timeout": 5, "hostaddr": "::1" if url.host == "::1" else "127.0.0.1",
                "options": "-cstatement_timeout=20000 -clock_timeout=10000"}
        admin = create_engine(url, connect_args=args)
        with admin.begin() as connection:
            connection.execute(CreateSchema(schema))
        engine = create_engine(url, connect_args={**args, "options": args["options"] + f" -csearch_path={schema}"})
    try:
        Base.metadata.create_all(engine, tables=TABLES)
        factory = sessionmaker(engine)
        with factory.begin() as session:
            session.add(MaterialOwnerRow(id=OWNER, display_name="Заказчик", legal_identity="ИНН:1234567890"))
        yield factory
    finally:
        engine.dispose()
        if admin is not None:
            with admin.begin() as connection:
                connection.execute(DropSchema(schema, cascade=True))
            admin.dispose()


def test_all_prefixes_independent_years_and_literal_ampersand(sessions):
    with sessions.begin() as session:
        allocator = grn_allocator(session)
        for category in COUNTED:
            first = allocator.allocate(request(category), registered_at=NOW)
            second = allocator.allocate(request(category), registered_at=NOW)
            following = allocator.allocate(request(category), registered_at=NOW.replace(year=2027))
            assert (first.number, second.number, following.number) == (
                f"{category}.26.000001", f"{category}.26.000002", f"{category}.27.000001")
        assert session.scalar(select(func.count()).select_from(GrnCounterRow)) == 14


def test_shop_new_year_and_retry_keeps_first_registration(sessions):
    command = request()
    # Новый год цеха (Берлин, зимой UTC+1) — 23:00 UTC 31.12: номер ГРН берёт год по времени цеха.
    before = datetime(2026, 12, 31, 22, 59, 59, tzinfo=UTC)
    after = datetime(2026, 12, 31, 23, 0, 0, tzinfo=UTC)
    with sessions.begin() as session:
        allocator = grn_allocator(session)
        original = allocator.allocate(command, registered_at=before)
    with sessions.begin() as session:
        allocator = grn_allocator(session)
        assert allocator.allocate(command, registered_at=after) == original
        assert allocator.allocate(request(), registered_at=after).number == "PPM.27.000001"


@pytest.mark.parametrize("change", ["category", "context", "body"])
def test_changed_retry_conflicts_without_consuming_serial(sessions, change):
    command = request()
    with sessions.begin() as session:
        original = grn_allocator(session).allocate(command, registered_at=NOW)
    changes = {"category": {"category": GrnCategory.GOS, "context": GrnContext(purpose="Уборка")},
               "context": {"context": GrnContext(project="Другой проект")},
               "body": {"body_fingerprint": fingerprint_body({"quantity": "3"})}}[change]
    with sessions.begin() as session:
        with pytest.raises(GrnConflict):
            grn_allocator(session).allocate(replace(command, **changes), registered_at=NOW)
        assert grn_allocator(session).allocate(command, registered_at=NOW) == original
        assert grn_allocator(session).allocate(request(), registered_at=NOW).serial == 2


def test_rollback_covers_counter_identity_and_other_caller_writes(sessions):
    operation = request()
    with sessions() as session:
        with pytest.raises(RuntimeError, match="caller failure"):
            with session.begin():
                grn_allocator(session).allocate(operation, registered_at=NOW)
                session.add(MaterialOwnerRow(id=uuid4(), display_name="Rollback", legal_identity="rollback"))
                session.flush()
                raise RuntimeError("caller failure")
    with sessions.begin() as session:
        assert session.scalar(select(func.count()).select_from(GrnRegistryRow)) == 0
        assert session.scalar(select(func.count()).select_from(GrnCounterRow)) == 0
        assert session.scalar(select(func.count()).select_from(MaterialOwnerRow)) == 1
        assert grn_allocator(session).allocate(operation, registered_at=NOW).serial == 1


def test_explicit_transaction_and_aware_clock_required(sessions):
    with sessions() as session:
        with pytest.raises(RuntimeError, match="open transaction"):
            grn_allocator(session).allocate(request(), registered_at=NOW)
        with session.begin():
            with pytest.raises(ValueError, match="часовым поясом"):
                grn_allocator(session).allocate(request(), registered_at=NOW.replace(tzinfo=None))


def test_capacity_is_a_hard_limit_and_retry_is_still_allowed(sessions):
    with sessions.begin() as session:
        session.add(GrnCounterRow(category="PPM", full_year=2026, last_serial=999998))
    command = request()
    with sessions.begin() as session:
        allocator = grn_allocator(session)
        assert allocator.allocate(command, registered_at=NOW).number == "PPM.26.999999"
        with pytest.raises(GrnCapacityExceeded):
            allocator.allocate(request(), registered_at=NOW)
        assert allocator.allocate(command, registered_at=NOW).serial == 999999
        assert allocator.allocate(request(GrnCategory.GOS), registered_at=NOW).serial == 1


def test_mixed_batch_order_retry_and_atomic_failure(sessions):
    commands = (request(GrnCategory.RD), request(), request(GrnCategory.GOS), request())
    with sessions.begin() as session:
        allocator = grn_allocator(session)
        first = allocator.allocate_many(commands, registered_at=NOW)
        assert [item.category for item in first] == [item.category for item in commands]
        assert allocator.allocate_many(commands, registered_at=NOW) == first
        with pytest.raises(GrnConflict):
            allocator.allocate_many((request(GrnCategory.PAM), replace(commands[0], body_fingerprint="f" * 64)), registered_at=NOW)
        assert session.scalar(select(GrnCounterRow.last_serial).where(GrnCounterRow.category == "PAM")) is None


@pytest.mark.parametrize("same_operation", [False, True])
def test_first_and_steady_state_concurrency_across_flows(sessions, same_operation):
    barrier = Barrier(4)
    shared = request(operation="retry")

    def allocate(worker):
        barrier.wait(timeout=10)
        result = []
        for _ in range(4):
            command = shared if same_operation else request(source=("warehouse_receipt", "receiving", "finished_goods_act")[worker % 3])
            with sessions.begin() as session:
                result.append(grn_allocator(session).allocate(command, registered_at=NOW))
        return result

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = [item for batch in pool.map(allocate, range(4)) for item in batch]
    with sessions.begin() as session:
        expected = 1 if same_operation else 16
        assert len({item.id for item in results}) == expected
        assert sorted({item.serial for item in results}) == list(range(1, expected + 1))
        assert session.scalar(select(GrnCounterRow.last_serial)) == expected
        assert session.scalar(select(func.count()).select_from(GrnRegistryRow)) == expected


def test_changed_body_concurrency_preserves_winner(sessions):
    barrier = Barrier(4)

    def allocate(worker):
        barrier.wait(timeout=10)
        with sessions.begin() as session:
            try:
                return grn_allocator(session).allocate(request(operation="one", body_fingerprint=fingerprint_body({"q": worker})), registered_at=NOW)
            except GrnConflict:
                return None

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(allocate, range(4)))
    assert sum(item is not None for item in results) == 1
    with sessions.begin() as session:
        assert session.scalar(select(GrnCounterRow.last_serial)) == 1


@pytest.mark.parametrize("category", COUNTED[1:])
def test_category_context_is_required(category):
    with pytest.raises(ValueError):
        request(category, context=GrnContext())


def test_frozen_contract_and_canonical_hash():
    command = request()
    with pytest.raises(FrozenInstanceError):
        command.category = GrnCategory.CSM
    with pytest.raises(FrozenInstanceError):
        command.context.owner_id = OWNER
    assert fingerprint_body({"a": 1, "b": "R&D"}) == fingerprint_body({"b": "R&D", "a": 1})
    with pytest.raises(ValueError):
        fingerprint_body({"quantity": float("nan")})


def test_replay_normalizes_postgresql_session_timezone_to_contract_utc():
    command = request()
    session = Mock()
    session.execute.return_value.mappings.return_value.one_or_none.return_value = {
        "id": uuid4(), "number": "PPM.26.000001", "category": "PPM", "full_year": 2026, "serial": 1,
        "request_fingerprint": command.fingerprint, "registered_at": NOW.astimezone(SHOP_TZ),
        "source_kind": command.source_kind, "source_op_id": command.source_op_id, **command.context.payload(),
    }
    identity = SqlAlchemyGrnAllocator(session)._existing(command)
    assert identity.registered_at == NOW
    assert identity.registered_at.tzinfo is UTC


def test_postgresql_statement_has_atomic_first_insert_and_bounded_returning():
    engine = create_mock_engine("postgresql+psycopg://", lambda *args: None)
    with Session(engine) as session:
        counter = GrnCounterRow.__table__
        statement = SqlAlchemyGrnAllocator(session)._insert(counter).values(category="PPM", full_year=2026, last_serial=1)
        statement = statement.on_conflict_do_update(index_elements=[counter.c.category, counter.c.full_year],
            set_={"last_serial": counter.c.last_serial + 1}, where=counter.c.last_serial < 999999).returning(counter.c.last_serial)
        sql = str(statement.compile(dialect=engine.dialect))
        assert "ON CONFLICT (category, full_year) DO UPDATE" in sql
        assert "WHERE warehouse_grn_counters.last_serial <" in sql
        assert "RETURNING warehouse_grn_counters.last_serial" in sql


# ── OLD · старые остатки (без документов), 0266 ──


def _legacy_old(session, number: str) -> None:
    """A number carried over at the start: a legacy identity without a category (0218)."""
    session.add(GrnRegistryRow(id=uuid4(), number=number, is_legacy=True, source_kind="legacy",
                               source_op_id=f"warehouse_lots:{uuid4().hex}"))


def _queue(session, year: int = 2026):
    return session.scalar(select(WarehouseSequenceRow.value).where(WarehouseSequenceRow.name == f"manual:{year}"))


def test_old_continues_the_manual_queue_with_seven_digits_and_a_retry_keeps_its_number(sessions):
    with sessions.begin() as session:
        session.add(WarehouseSequenceRow(name="manual:2026", value=120))
    command = request(GrnCategory.OLD)
    with sessions.begin() as session:
        allocator = grn_allocator(session)
        first = allocator.allocate(command, registered_at=NOW)
        second = allocator.allocate(request(GrnCategory.OLD), registered_at=NOW)
        assert (first.number, first.serial, second.number) == ("OLD.26.0000121", 121, "OLD.26.0000122")
        assert allocator.allocate(command, registered_at=NOW) == first
        assert allocator.allocate(request(GrnCategory.OLD), registered_at=NOW.replace(year=2027)).number == "OLD.27.0000001"
        assert _queue(session) == 122
        # The per-category counters are not touched by OLD.
        assert session.scalar(select(func.count()).select_from(GrnCounterRow)) == 0


def test_old_never_repeats_a_number_when_the_queue_is_missing_or_behind(sessions):
    with sessions.begin() as session:
        _legacy_old(session, "OLD.26.0000050")
        session.add(StockLotRow(id=uuid4(), version=1, warehouse="ЦАР", grn="OLD.26.0000077", package="", article="A",
                                series="", name="Перенесённый остаток", item_type="Комплектующие", purpose="Склад",
                                unit="шт", storage_location="1A1", inbound=1, written_off=0, reserved=0,
                                source_receiving_ids=[]))
    with sessions.begin() as session:
        # No queue row at all: above the highest number on stock (a lot carried over after 0218 has no registry row).
        assert grn_allocator(session).allocate(request(GrnCategory.OLD), registered_at=NOW).number == "OLD.26.0000078"
        assert _queue(session) == 78
    with sessions.begin() as session:
        session.execute(WarehouseSequenceRow.__table__.update().values(value=10))
    with sessions.begin() as session:
        # The queue fell behind (10): the registry already has 78 — the next is 79, and the queue catches up.
        assert grn_allocator(session).allocate(request(GrnCategory.OLD), registered_at=NOW).number == "OLD.26.0000079"
        assert _queue(session) == 79


def _stock_lot(session, grn: str) -> None:
    session.add(StockLotRow(id=uuid4(), version=1, warehouse="ЦАР", grn=grn, package="", article="A", series="",
                            name="Перенесённый остаток", item_type="Комплектующие", purpose="Склад", unit="шт",
                            storage_location="1A1", inbound=1, written_off=0, reserved=0, source_receiving_ids=[]))


def test_old_floor_counts_non_canonical_numbers_by_their_leading_digits(sessions):
    with sessions.begin() as session:
        _stock_lot(session, "OLD.26.0000120")
        _stock_lot(session, "OLD.26.0000900/2")  # non-canonical, higher: must not be skipped
        _stock_lot(session, "OLD.26.abc")  # no number at all: ignored, no crash
        _stock_lot(session, "OLD.25.0005000")  # another year
    with sessions.begin() as session:
        assert grn_allocator(session).allocate(request(GrnCategory.OLD), registered_at=NOW).number == "OLD.26.0000901"


def test_old_floor_over_seven_digits_is_a_hard_stop(sessions):
    with sessions.begin() as session:
        _stock_lot(session, "OLD.26.12345678")
    with sessions.begin() as session:
        with pytest.raises(GrnCapacityExceeded, match="9999999"):
            grn_allocator(session).allocate(request(GrnCategory.OLD), registered_at=NOW)


def test_old_parallel_entries_get_distinct_consecutive_numbers(sessions):
    with sessions.begin() as session:
        _legacy_old(session, "OLD.26.0000300")
    barrier = Barrier(4)

    def allocate(_worker):
        barrier.wait(timeout=10)
        result = []
        for _ in range(4):
            with sessions.begin() as session:
                result.append(grn_allocator(session).allocate(request(GrnCategory.OLD), registered_at=NOW).number)
        return result

    with ThreadPoolExecutor(max_workers=4) as pool:
        numbers = [item for batch in pool.map(allocate, range(4)) for item in batch]
    assert sorted(numbers) == [f"OLD.26.{serial:07d}" for serial in range(301, 317)]
    with sessions.begin() as session:
        assert _queue(session) == 316
        assert session.scalar(select(func.count()).select_from(GrnRegistryRow).where(GrnRegistryRow.category == "OLD")) == 16


def test_old_number_form_is_enforced_by_the_database(sessions):
    """ck_grn_canonical_number: seven digits for OLD only; six for every other category."""
    from sqlalchemy.exc import IntegrityError
    rows = (("OLD.26.000123", "OLD", 123), ("PPM.26.0000123", "PPM", 123))
    for number, category, serial in rows:
        with pytest.raises(IntegrityError):
            with sessions.begin() as session:
                session.add(GrnRegistryRow(id=uuid4(), number=number, category=category, full_year=2026, serial=serial,
                                           is_legacy=False, source_kind="warehouse_receipt", source_op_id=str(uuid4()),
                                           request_fingerprint="a" * 64, registered_at=NOW))


def test_old_needs_no_context_and_takes_no_owner():
    assert request(GrnCategory.OLD).context == GrnContext()
    with pytest.raises(ValueError, match="CSM"):
        request(GrnCategory.OLD, context=GrnContext(owner_id=OWNER))
