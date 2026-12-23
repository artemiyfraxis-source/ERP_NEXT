"""Opt-in real PostgreSQL races of the СИ label queue (#1583); isolated schema in loopback erp_stock_test only.

The print agent (`claim`), the bench and the registry meet on the same rows: the row locks of `open_instrument_jobs`,
SKIP LOCKED of the claim, its DELETE of labels past WAITING_MAX and the lock of the СИ card are what keeps an old verdict
from printing after a new one. SQLite has none of them."""

from concurrent.futures import ThreadPoolExecutor, TimeoutError as Running
from datetime import UTC, datetime, timedelta
import os
from threading import Barrier, Event
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

import app.main  # noqa: F401 — every table the foreign keys point to
from app.modules.production.infrastructure import ProductionInstrumentFileRow, ProductionInstrumentRow
from app.modules.production.rf_infrastructure import RfDetailsRow, RfInterfaceRow
from app.modules.warehouse.infrastructure import SqlAlchemyWarehouseUnitOfWork
from app.modules.warehouse.label_jobs import (
    LEASE, WAITING_MAX, LabelAgentRow, LabelJobRow, claim, instrument_job_states, report,
)
from app.shared.events import Actor
from app.shared.persistence import AuditEventRow, Base
from app.workflows import instrument_labels as labels
from tests.warehouse.test_label_jobs import SWITCH_MORNINGS, instrument_label_waits_twelve_real_hours

NOW = datetime(2026, 12, 22, 7, tzinfo=UTC)
ACTOR = Actor(id=uuid4(), name="ОТК", department="ОТК")
MEASURED = "test.measured"
OLD, NEW = b"OLD", b"NEW"


def _closure(*tables):
    seen, stack = {}, list(tables)
    while stack:
        current = stack.pop()
        if current.name not in seen:
            seen[current.name] = current
            stack.extend(key.column.table for key in current.foreign_keys)
    return list(seen.values())


@pytest.fixture
def sessions():
    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        pytest.skip("ERP_TEST_POSTGRES_URL is not set (СИ label queue concurrency not verified)")
    url = make_url(raw)
    if url.drivername not in {"postgresql", "postgresql+psycopg"} or url.host not in {"localhost", "127.0.0.1", "::1"} \
            or url.database != "erp_stock_test" or url.query:
        pytest.fail("Label queue tests require PostgreSQL on loopback, database erp_stock_test, no URL options")
    url = url.set(drivername="postgresql+psycopg")
    schema = f"erp_labels_{uuid4().hex}"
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
        Base.metadata.create_all(engine, tables=_closure(
            ProductionInstrumentRow.__table__, ProductionInstrumentFileRow.__table__, AuditEventRow.__table__,
            LabelJobRow.__table__, LabelAgentRow.__table__,
            RfDetailsRow.__table__, RfInterfaceRow.__table__))   # the card's role chooses its label
        yield sessionmaker(engine, expire_on_commit=False)
    finally:
        engine.dispose()
        if created:
            with admin.begin() as connection:
                connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


@pytest.fixture
def card(sessions, monkeypatch):
    """A СИ whose label content is its newest measurement as the printing transaction sees it."""
    def content(item, session, today=None):
        return session.scalar(select(AuditEventRow.details).where(
            AuditEventRow.aggregate_id == item.id, AuditEventRow.event_type == MEASURED)
            .order_by(AuditEventRow.occurred_at.desc()).limit(1))["body"].encode()
    monkeypatch.setattr(labels, "_content", content)
    monkeypatch.setattr(labels, "_settings", lambda session: None)
    monkeypatch.setattr(labels, "layout_in", lambda session, value, settings: value)
    monkeypatch.setattr(labels, "tspl_job", lambda layout, settings, copies: layout)
    with sessions.begin() as session:
        session.add(LabelAgentRow(id=1, last_seen=NOW, host="Склад", printer="TSC"))
    return _card(sessions, "СИ.035")


def _card(sessions, number):
    item_id = uuid4()
    with sessions.begin() as session:
        session.add(ProductionInstrumentRow(
            id=item_id, version=1, inventory_number=number, name="Переход", instrument_type="Переход",
            kind="Принадлежность", category="ВО", status="Действует", serial_number=number))
        measured(session, item_id, OLD, NOW - timedelta(days=1))
    return item_id


def measured(session, item_id, body, at=NOW):
    session.add(AuditEventRow(id=uuid4(), aggregate_id=item_id, event_type=MEASURED, actor_id=ACTOR.id, actor_name="ОТК",
                              actor_department="ОТК", occurred_at=at, details={"body": body.decode()}))
    session.flush()


def put(session, item_id, now=NOW, copies=1, press=False):
    ids = item_id if isinstance(item_id, list) else [item_id]
    return labels.queue_instrument_labels_in(session, ids, copies, ACTOR, now, wait_for_printer=True, press=press)


def print_label(sessions, item_id, now=NOW, **kwargs):
    with sessions.begin() as session:
        return put(session, item_id, now, **kwargs)


def take(sessions, now=NOW, uow=None):
    job = claim(uow or SqlAlchemyWarehouseUnitOfWork(sessions), printer="TSC", host="Склад", now=now)
    return job and job.tspl


def queue(sessions):
    with sessions() as session:
        return sorted((row.status, bytes(row.tspl)) for row in session.scalars(select(LabelJobRow)))


class HeldUnitOfWork(SqlAlchemyWarehouseUnitOfWork):
    """The agent's request stopped right before its COMMIT."""

    def __init__(self, sessions):
        super().__init__(sessions)
        self.reached, self.release = Event(), Event()

    def commit(self):
        self.reached.set()
        assert self.release.wait(9)
        super().commit()


def still_waits(future):
    with pytest.raises(Running):
        future.result(timeout=0.7)


def test_a_press_waits_for_the_claim_in_progress_and_is_refused(sessions, card):
    print_label(sessions, card)
    held = HeldUnitOfWork(sessions)
    with ThreadPoolExecutor(2) as pool:
        claimed = pool.submit(take, sessions, NOW, held)
        assert held.reached.wait(9)
        pressed = pool.submit(print_label, sessions, card, NOW + timedelta(seconds=1), press=True)
        still_waits(pressed)
        held.release.set()
        assert claimed.result(timeout=9) == OLD
        with pytest.raises(labels.LabelPrinting):
            pressed.result(timeout=9)
    assert queue(sessions) == [("taken", OLD)]


def test_a_claim_skips_the_label_being_replaced_and_then_gets_only_the_new_one(sessions, card):
    print_label(sessions, card)
    with sessions.begin() as bench:
        measured(bench, card, NEW)
        put(bench, card, NOW + timedelta(seconds=1))
        assert take(sessions, NOW + timedelta(seconds=2)) is None
    assert [take(sessions, NOW + timedelta(seconds=3)) for _ in range(2)] == [NEW, None]


def test_a_press_before_the_twelve_hour_delete_keeps_the_label(sessions, card):
    first = print_label(sessions, card)
    late = NOW + WAITING_MAX + timedelta(hours=1)
    with ThreadPoolExecutor(1) as pool:
        with sessions.begin() as session:
            assert put(session, card, late, press=True) == {**first, "status": "waiting"}
            claimed = pool.submit(take, sessions, late + timedelta(seconds=1))
            still_waits(claimed)
        assert claimed.result(timeout=9) == OLD


def test_a_press_after_the_twelve_hour_delete_queues_a_new_label(sessions, card):
    first = print_label(sessions, card)
    late = NOW + WAITING_MAX + timedelta(hours=1)
    held = HeldUnitOfWork(sessions)
    with ThreadPoolExecutor(2) as pool:
        claimed = pool.submit(take, sessions, late, held)
        assert held.reached.wait(9)
        pressed = pool.submit(print_label, sessions, card, late, press=True)
        still_waits(pressed)
        held.release.set()
        assert claimed.result(timeout=9) is None
        assert pressed.result(timeout=9)["job_ids"] != first["job_ids"]
    assert queue(sessions) == [("pending", OLD)]


@pytest.mark.parametrize("alive", [True, False])
def test_an_outdated_label_in_the_agents_hands_prints_at_most_once(sessions, card, alive):
    print_label(sessions, card)
    job = claim(SqlAlchemyWarehouseUnitOfWork(sessions), printer="TSC", host="Склад", now=NOW)
    with sessions.begin() as bench:
        measured(bench, card, NEW)
        put(bench, card, NOW + timedelta(seconds=1))
    assert queue(sessions) == [("pending", NEW), ("taken", OLD)]
    if alive:
        report(SqlAlchemyWarehouseUnitOfWork(sessions), job.id, ok=True, error="", now=NOW + timedelta(seconds=2))
    later = NOW + LEASE + timedelta(seconds=1)
    assert [take(sessions, later) for _ in range(2)] == [NEW, None]
    assert queue(sessions) == ([("printed", OLD)] if alive else []) + [("taken", NEW)]


def test_a_withdrawn_label_in_the_agents_hands_is_not_handed_out_again(sessions, card):
    print_label(sessions, card)
    take(sessions)
    with sessions.begin() as bench:
        labels.withdraw_instrument_labels_in(bench, [card], NOW + timedelta(seconds=1))
    assert take(sessions, NOW + LEASE + timedelta(seconds=1)) is None and queue(sessions) == []


def test_a_registry_print_during_the_bench_record_prints_the_new_label(sessions, card):
    """The registry request started first but reads the content only after the bench committed."""
    with ThreadPoolExecutor(1) as pool:
        with sessions.begin() as bench:
            measured(bench, card, NEW)
            put(bench, card, NOW + timedelta(seconds=1))
            registry = pool.submit(print_label, sessions, card, NOW)
            still_waits(registry)
        registry.result(timeout=9)
    assert queue(sessions) == [("pending", NEW)] * 2


def test_a_bench_record_during_a_registry_print_replaces_its_label(sessions, card):
    def bench_record():
        with sessions.begin() as bench:
            measured(bench, card, NEW)
            put(bench, card, NOW + timedelta(seconds=1))
    with ThreadPoolExecutor(1) as pool:
        with sessions.begin() as registry:
            put(registry, card)
            bench = pool.submit(bench_record)
            still_waits(bench)
        bench.result(timeout=9)
    assert queue(sessions) == [("pending", NEW)]


def test_batches_in_opposite_order_do_not_deadlock(sessions, card):
    batch = [card, *(_card(sessions, f"СИ.{number}") for number in range(101, 106))]
    start = Barrier(2)

    def run(ids):
        start.wait(9)
        return print_label(sessions, ids)
    with ThreadPoolExecutor(2) as pool:
        for _round in range(5):
            for future in [pool.submit(run, batch), pool.submit(run, batch[::-1])]:
                future.result(timeout=15)
    assert queue(sessions) == [("pending", OLD)] * 60


def test_job_states_on_the_real_engine(sessions, card):
    ids = print_label(sessions, card, copies=2)["job_ids"]
    take(sessions)
    with sessions() as session:
        now = instrument_job_states(session, [*ids, str(uuid4())], NOW)
        later = instrument_job_states(session, ids, NOW + WAITING_MAX + timedelta(seconds=1))
        assert instrument_job_states(session, [], NOW) == {}
    assert set(now) == set(ids) and sorted(now.values()) == [("pending", None), ("taken", None)]
    assert set(later.values()) == {("expired", None)}


@pytest.mark.parametrize("now", SWITCH_MORNINGS, ids=("to-summer", "to-winter"))
def test_a_label_waits_twelve_real_hours_on_the_switch_nights(sessions, now):
    instrument_label_waits_twelve_real_hours(sessions, now)
