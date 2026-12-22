"""Migration 0268 (walk 21.12.2026, RQ-16): request prices ≥ 0 and planned date ≥ deadline in the database.

Old rows that break a rule are marked `legacy_unchecked` and keep moving through their statuses (the UPDATE of a
hand-off passes); new rows are refused; nothing else changes; the downgrade removes the column and the checks."""

import sqlite3
from datetime import datetime
from pathlib import Path
from uuid import UUID

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.modules.requests.application import HandoffRequestsCommand, handoff_requests
from app.modules.requests.infrastructure import SqlAlchemyUnitOfWork
from tests.factories import Actor

AFTER = "0268_request_checks"
BEFORE = "0267_document_print_duplex"
INSERT = (
    "INSERT INTO requests (id, legacy_id, creation_key, creation_index, creation_fingerprint, designation, status,"
    " version, created_at, actor_id, actor_name, actor_department, task_type, priority, purpose, delivery_point, name,"
    " item_type, category, quantity, unit, quality_document, procurement_deadline, planned_date, price, price_with_vat)"
    " VALUES (?, ?, ?, 0, 'f', 'RND.001', 'Новый', 1, '2026-10-06 16:36:50+03:00', ?, 'Орлова', 'Инженеры', 'Закупка',"
    " 'Срочно', 'RND', 'г. Москва, ул. 6-я Радиальная, д. 17', 'Провод', 'Провод', 'Общепром', 10, 'м', 'Нет', ?, ?,"
    " ?, ?)"
)
ROWS = {  # legacy id → deadline, planned, price, price with VAT
    "SM-OK": ("2026-10-12", "2026-10-20", "5.00", "6.00"),
    "SM-NO-PRICE": ("2026-10-12", "2026-10-12", None, None),
    "SM-NEGATIVE": ("2026-10-12", "2026-10-20", "-5.00", "6.00"),
    "SM-NEGATIVE-VAT": ("2026-10-12", "2026-10-20", "5.00", "-6.00"),
    "SM-PLANNED-EARLY": ("2027-02-01", "2026-12-22", "5.00", "6.00"),
}


def _config(path: Path) -> Config:
    config = Config(str(Path(__file__).parents[2] / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", f"sqlite+pysqlite:///{path.as_posix()}")
    return config


@pytest.fixture()
def database(tmp_path, monkeypatch):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "erp.db"
    command.upgrade(_config(path), BEFORE)
    with sqlite3.connect(path) as connection:
        for index, (legacy_id, values) in enumerate(ROWS.items()):
            connection.execute(INSERT, (f"{index + 1:032x}", legacy_id, f"k{index}", "a" * 32, *values))
    return path


def _flags(connection) -> dict[str, int]:
    return dict(connection.execute("SELECT legacy_id, legacy_unchecked FROM requests").fetchall())


def test_upgrade_marks_only_the_breaking_rows_and_changes_nothing_else(database):
    with sqlite3.connect(database) as connection:
        before = connection.execute("SELECT * FROM requests ORDER BY id").fetchall()
    command.upgrade(_config(database), AFTER)
    with sqlite3.connect(database) as connection:
        after = connection.execute("SELECT * FROM requests ORDER BY id").fetchall()
        assert _flags(connection) == {"SM-OK": 0, "SM-NO-PRICE": 0, "SM-NEGATIVE": 1, "SM-NEGATIVE-VAT": 1,
                                      "SM-PLANNED-EARLY": 1}
    assert [row[:-1] for row in after] == before  # the new column is last; every old value is kept


@pytest.mark.parametrize(("values", "check"), [
    (("2026-12-28", "2027-01-10", "-0.01", None), "ck_requests_price_not_negative"),
    (("2026-12-28", "2027-01-10", None, "-1"), "ck_requests_price_with_vat_not_negative"),
    (("2027-02-01", "2026-12-22", None, None), "ck_requests_planned_not_before_deadline"),
])
def test_a_new_row_breaking_a_rule_is_refused(database, values, check):
    command.upgrade(_config(database), AFTER)
    with sqlite3.connect(database) as connection:
        with pytest.raises(sqlite3.IntegrityError, match=check):
            connection.execute(INSERT, (f"{99:032x}", "SM-NEW", "k99", "b" * 32, *values))


def test_a_compliant_old_row_cannot_be_turned_bad_later(database):
    command.upgrade(_config(database), AFTER)
    with sqlite3.connect(database) as connection:
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            connection.execute("UPDATE requests SET price = -1 WHERE legacy_id = 'SM-OK'")


def test_old_breaking_requests_are_still_handed_over(database):
    command.upgrade(_config(database), AFTER)
    engine = create_engine(f"sqlite+pysqlite:///{database.as_posix()}")
    try:
        sessions = sessionmaker(bind=engine, expire_on_commit=False)
        ids = tuple(UUID(f"{index:032x}") for index in (3, 4, 5))  # negative, negative VAT, planned early
        handoff_requests(
            HandoffRequestsCommand(request_ids=ids, actor=Actor(name="Петров", department="Закупки"),
                                   now=datetime(2026, 12, 21, 10, 0)),
            SqlAlchemyUnitOfWork(sessions),
        )
    finally:
        engine.dispose()
    with sqlite3.connect(database) as connection:
        moved = connection.execute(
            "SELECT legacy_id, status, version, legacy_unchecked FROM requests WHERE legacy_id IN "
            "('SM-NEGATIVE', 'SM-NEGATIVE-VAT', 'SM-PLANNED-EARLY') ORDER BY legacy_id").fetchall()
    assert moved == [("SM-NEGATIVE", "В работе", 2, 1), ("SM-NEGATIVE-VAT", "В работе", 2, 1),
                     ("SM-PLANNED-EARLY", "В работе", 2, 1)]


def test_a_marked_row_brought_into_line_loses_the_mark_and_is_protected_again(database):
    """No edit path for prices and dates exists on 21.12.2026; `add` drops the mark the moment a row obeys the rules."""
    from dataclasses import replace

    command.upgrade(_config(database), AFTER)
    engine = create_engine(f"sqlite+pysqlite:///{database.as_posix()}")
    try:
        sessions = sessionmaker(bind=engine, expire_on_commit=False)
        with SqlAlchemyUnitOfWork(sessions) as uow:
            early = uow.requests.get(UUID(f"{5:032x}"))  # SM-PLANNED-EARLY
            uow.requests.add(replace(early, planned_date=early.procurement_deadline))
            negative = uow.requests.get(UUID(f"{3:032x}"))  # SM-NEGATIVE, unchanged values
            uow.requests.add(replace(negative, comment="ещё отмечена"))
            uow.commit()
    finally:
        engine.dispose()
    with sqlite3.connect(database) as connection:
        flags = _flags(connection)
        assert (flags["SM-PLANNED-EARLY"], flags["SM-NEGATIVE"]) == (0, 1)
        with pytest.raises(sqlite3.IntegrityError, match="ck_requests_planned_not_before_deadline"):
            connection.execute("UPDATE requests SET planned_date = '2026-01-01' WHERE legacy_id = 'SM-PLANNED-EARLY'")


def test_downgrade_removes_the_column_and_upgrade_again(database):
    command.upgrade(_config(database), AFTER)
    command.downgrade(_config(database), BEFORE)
    with sqlite3.connect(database) as connection:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(requests)")}
        assert "legacy_unchecked" not in columns
        connection.execute(INSERT, (f"{99:032x}", "SM-NEW", "k99", "b" * 32, "2027-02-01", "2026-12-22", "-1", None))
        connection.execute("DELETE FROM requests WHERE legacy_id = 'SM-NEW'")
        assert connection.execute("SELECT count(*) FROM requests").fetchone()[0] == len(ROWS)
    command.upgrade(_config(database), AFTER)
    with sqlite3.connect(database) as connection:
        assert sum(_flags(connection).values()) == 3


def test_postgresql_keeps_old_rows_moving_and_refuses_new_ones():
    """PostgreSQL rechecks a CHECK on every UPDATE of the row: the flag must let a marked old row be handed over.
    Opt-in like the other PostgreSQL tests: loopback database erp_stock_test, an isolated schema dropped afterwards."""
    import os
    from uuid import uuid4

    from sqlalchemy import text
    from sqlalchemy.engine import make_url
    from sqlalchemy.exc import IntegrityError
    from sqlalchemy.pool import NullPool
    from sqlalchemy.schema import CreateSchema, DropSchema

    from app.modules.procurement.infrastructure import ProcurementLineRow
    from app.modules.requests.infrastructure import RequestRow, SqlAlchemyRequestRepository
    from app.shared.persistence import OutboxMessageRow
    from app.workflows.procurement_stage import ProcurementLineStageLookup

    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        pytest.skip("ERP_TEST_POSTGRES_URL is not set (PostgreSQL CHECK not verified)")
    url = make_url(raw)
    if url.host not in {"localhost", "127.0.0.1", "::1"} or url.database != "erp_stock_test":
        pytest.fail("PostgreSQL tests require loopback database erp_stock_test")
    url = url.set(drivername="postgresql+psycopg")
    schema = f"erp_request_checks_{uuid4().hex}"
    admin = create_engine(url, poolclass=NullPool)
    engine = create_engine(url, poolclass=NullPool, connect_args={"options": f"-csearch_path={schema}"})
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))
    insert = text(
        "INSERT INTO requests (id, legacy_id, creation_key, creation_index, creation_fingerprint, designation, status,"
        " version, created_at, actor_id, actor_name, actor_department, task_type, priority, purpose, delivery_point,"
        " name, item_type, category, quantity, unit, quality_document, procurement_deadline, planned_date, price,"
        " legacy_unchecked) VALUES (:id, :legacy, :key, 0, 'f', 'RND.001', 'Новый', 1, now(), :actor, 'О', 'И',"
        " 'Закупка', 'Срочно', 'RND', 'Москва', 'Провод', 'Провод', 'Общепром', 10, 'м', 'Нет', '2027-02-01',"
        " '2026-12-22', :price, :flag)")
    try:
        for table in (RequestRow, OutboxMessageRow, ProcurementLineRow):
            table.__table__.create(engine)
        old = uuid4()
        with engine.begin() as connection:
            connection.execute(insert, {"id": old, "legacy": "SM-OLD", "key": "k1", "actor": uuid4(), "price": -5,
                                        "flag": True})
            connection.execute(text("UPDATE requests SET status = 'В работе', version = 2 WHERE id = :id"),
                               {"id": old})
        with pytest.raises(IntegrityError, match="ck_requests_p"):
            with engine.begin() as connection:
                connection.execute(insert, {"id": uuid4(), "legacy": "SM-NEW", "key": "k2", "actor": uuid4(),
                                            "price": -5, "flag": False})
        # The new reads of the list and of the retransfer guard (RQ-03/RQ-09) on the production engine.
        with engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO outbox_messages (id, topic, idempotency_key, created_at, payload, attempt_count) VALUES "
                "(:id, 'procurement.requested', :key, now(), '{}', 0)"), {"id": uuid4(), "key": f"request:{old}:procurement:v2"})
        sessions = sessionmaker(bind=engine)
        with sessions() as session:
            repository = SqlAlchemyRequestRepository(session)
            staged = ProcurementLineStageLookup(None).stage_aggregate()
            assert repository.list_page("Провод", "", 10, 0, staged)[:2] == ([old], 1)
            assert repository.list_page("Провод", "in_work", 10, 0, staged)[1] == 1
            assert repository.list_page("нет такого", "", 10, 0, staged)[3] == 0
            pending = repository.pending_procurement_transfers([old, uuid4()])
            assert list(pending) == [old] and [item.dead for item in pending[old]] == [False]
            assert repository.list_page("Провод", "", 10, 5, staged) == ([], 1, {"new": 0, "in_work": 1,
                "awaiting_invoice": 0, "to_pay": 0, "done": 0, "cancelled": 0}, 1)  # a page past the end
            assert [item.legacy_id for item in repository.by_ids([old])] == ["SM-OLD"]

    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


def test_outbox_idempotency_key_is_unique_in_the_migrated_database(database):
    """The retransfer race relies on it: two transfers of one request version cannot both be stored (since 0001)."""
    command.upgrade(_config(database), AFTER)
    insert = ("INSERT INTO outbox_messages (id, topic, idempotency_key, created_at, payload, attempt_count) "
              "VALUES (?, 'procurement.requested', 'request:x:procurement:v2', '2026-12-21 10:00:00', '{}', 0)")
    with sqlite3.connect(database) as connection:
        connection.execute(insert, ("a" * 32,))
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
            connection.execute(insert, ("b" * 32,))


def _postgres_schema(name: str):
    """Opt-in like the other PostgreSQL tests: loopback database erp_stock_test, an isolated schema."""
    import os

    from sqlalchemy.engine import make_url
    from sqlalchemy.pool import NullPool
    from sqlalchemy.schema import CreateSchema

    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        pytest.skip("ERP_TEST_POSTGRES_URL is not set (PostgreSQL not verified)")
    url = make_url(raw)
    if url.host not in {"localhost", "127.0.0.1", "::1"} or url.database != "erp_stock_test":
        pytest.fail("PostgreSQL tests require loopback database erp_stock_test")
    url = url.set(drivername="postgresql+psycopg")
    admin = create_engine(url, poolclass=NullPool)
    engine = create_engine(url, connect_args={"options": f"-csearch_path={name}"}, pool_size=4)
    with admin.begin() as connection:
        connection.execute(CreateSchema(name))
    return admin, engine


def test_postgresql_two_presses_at_once_store_one_repeat_and_refuse_the_other():
    """Two connections read the request at the same version and both press «Повторно в закупку»: exactly one new
    transfer is stored; the other loses on the version / the unique outbox key and its retry is refused (queued)."""
    import threading
    from decimal import Decimal
    from uuid import uuid4

    from fastapi import HTTPException
    from sqlalchemy import func, select, update
    from sqlalchemy.schema import DropSchema

    from app.modules.requests.api import _retry_transaction
    from app.modules.requests.application import CreateRequestsCommand, create_requests
    from app.modules.requests.domain import RequestDraft, ValidationError
    from app.modules.requests.infrastructure import RequestDesignationRow, RequestRow
    from app.modules.requests.retransfer import TRANSFER, ProcurementCover
    from app.shared.persistence import AuditEventRow, OutboxMessageRow

    schema = f"erp_retransfer_race_{uuid4().hex}"
    admin, engine = _postgres_schema(schema)
    try:
        for table in (RequestRow, RequestDesignationRow, AuditEventRow, OutboxMessageRow):
            table.__table__.create(engine)
        sessions = sessionmaker(bind=engine, expire_on_commit=False)
        buyer = Actor(name="Петров", department="Закупки")
        now = datetime(2026, 12, 21, 10, 0)
        (request,) = create_requests(CreateRequestsCommand(
            creation_key="race", actor=buyer, now=now, drafts=(RequestDraft(
                purpose="RND", delivery_point=None, name="Провод", item_type=None, quantity=Decimal("200"), unit="м",
                quality_document=None, procurement_deadline=datetime(2026, 12, 28).date(),
                planned_date=datetime(2027, 1, 10).date()),)), SqlAlchemyUnitOfWork(sessions))
        handoff_requests(HandoffRequestsCommand(request_ids=(request.id,), actor=buyer, now=now),
                         SqlAlchemyUnitOfWork(sessions))
        with sessions() as session:  # the consumer took the first transfer; purchasing then cancelled its line
            session.execute(update(OutboxMessageRow).values(published_at=now))
            session.commit()

        gate, lock, calls = threading.Barrier(2, timeout=30), threading.Lock(), []

        class Cancelled:
            def covers_for(self, ids):
                with lock:
                    calls.append(1)
                    first_round = len(calls) <= 2
                if first_round:
                    gate.wait()  # both transactions have read the request at the same version
                return {item: [ProcurementCover("Отменено", Decimal("200"), "м", TRANSFER)] for item in ids}

        outcomes = []

        def press():
            command = HandoffRequestsCommand(request_ids=(request.id,), actor=buyer, now=now, retransfer=True)
            try:
                messages = _retry_transaction(
                    lambda: handoff_requests(command, SqlAlchemyUnitOfWork(sessions), Cancelled()))
                outcomes.append(("ok", messages[0].idempotency_key))
            except (ValidationError, HTTPException) as error:
                outcomes.append(("refused", str(getattr(error, "detail", error))))

        threads = [threading.Thread(target=press) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(60)

        assert len(calls) >= 3, "the loser retried"
        assert sorted(kind for kind, _ in outcomes) == ["ok", "refused"], outcomes
        assert dict(outcomes)["ok"] == f"request:{request.id}:procurement:v3"
        assert "передача в очереди" in dict(outcomes)["refused"]
        with sessions() as session:
            keys = session.scalars(select(OutboxMessageRow.idempotency_key).order_by(OutboxMessageRow.idempotency_key))
            assert list(keys) == [f"request:{request.id}:procurement:v2", f"request:{request.id}:procurement:v3"]
            assert session.get(RequestRow, request.id).version == 3
            assert session.scalar(select(func.count()).select_from(AuditEventRow).where(
                AuditEventRow.event_type == "request.resent_to_procurement")) == 1
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


def test_postgresql_a_requeue_from_the_journal_never_lets_a_failed_transfer_be_bought_twice():
    """Two connections. (a) The journal requeues the dead letter between the repeat's read and its close: the repeat is
    refused. (b) The repeat has closed (and locked) the dead letter: the journal's requeue waits for the lock and then
    finds nothing dead to requeue. Either way one transfer reaches purchasing."""
    import threading
    import time
    from decimal import Decimal
    from uuid import uuid4

    from sqlalchemy import select, update
    from sqlalchemy.schema import DropSchema

    from app.modules.operations.infrastructure import SqlAlchemyOperationsRepository
    from app.modules.requests.application import CreateRequestsCommand, create_requests
    from app.modules.requests.domain import RequestDraft, ValidationError
    from app.modules.requests.infrastructure import RequestDesignationRow, RequestRow, SqlAlchemyRequestRepository
    from app.modules.requests.retransfer import TRANSFER, ProcurementCover
    from app.shared.persistence import AuditEventRow, OutboxMessageRow

    schema = f"erp_requeue_race_{uuid4().hex}"
    admin, engine = _postgres_schema(schema)
    original = SqlAlchemyRequestRepository.close_failed_transfers
    try:
        for table in (RequestRow, RequestDesignationRow, AuditEventRow, OutboxMessageRow):
            table.__table__.create(engine)
        sessions = sessionmaker(bind=engine, expire_on_commit=False)
        buyer = Actor(name="Петров", department="Закупки")
        now = datetime(2026, 12, 21, 10, 0)

        class NoLines:
            def covers_for(self, ids):
                return {item: [] for item in ids}

        def dead_request(key):
            (request,) = create_requests(CreateRequestsCommand(
                creation_key=key, actor=buyer, now=now, drafts=(RequestDraft(
                    purpose="RND", delivery_point=None, name="Провод", item_type=None, quantity=Decimal("5"),
                    unit="м", quality_document=None, procurement_deadline=datetime(2026, 12, 28).date(),
                    planned_date=datetime(2027, 1, 10).date()),)), SqlAlchemyUnitOfWork(sessions))
            handoff_requests(HandoffRequestsCommand(request_ids=(request.id,), actor=buyer, now=now),
                             SqlAlchemyUnitOfWork(sessions))
            with sessions() as session:
                session.execute(update(OutboxMessageRow).where(
                    OutboxMessageRow.idempotency_key.startswith(f"request:{request.id}:"))
                    .values(dead_lettered_at=now, attempt_count=5))
                session.commit()
                message_id = session.scalars(select(OutboxMessageRow.id).where(
                    OutboxMessageRow.idempotency_key.startswith(f"request:{request.id}:"))).one()
            return request, message_id

        def requeue(message_id):
            with sessions() as other:
                SqlAlchemyOperationsRepository(other).requeue_dead_letter(message_id, now)
                other.commit()

        def repeat(request):
            handoff_requests(HandoffRequestsCommand(request_ids=(request.id,), actor=buyer, now=now, retransfer=True,
                                                    replace_failed=True), SqlAlchemyUnitOfWork(sessions), NoLines())

        # (a) requeued between the read and the close
        first, first_message = dead_request("a")

        def requeued_first(self, request_id, moment):
            requeue(first_message)
            return original(self, request_id, moment)

        SqlAlchemyRequestRepository.close_failed_transfers = requeued_first
        with pytest.raises(ValidationError, match="Передача изменилась"):
            repeat(first)
        SqlAlchemyRequestRepository.close_failed_transfers = original
        with sessions() as session:
            assert session.get(OutboxMessageRow, first_message).dead_lettered_at is None
            assert session.get(RequestRow, first.id).version == 2

        # (b) the repeat holds the lock; the journal's requeue waits and then finds nothing dead
        second, second_message = dead_request("b")
        closed, outcome = threading.Event(), []

        def close_and_hold(self, request_id, moment):
            result = original(self, request_id, moment)
            closed.set()
            time.sleep(1.0)  # the journal is now blocked on the row lock
            return result

        def journal():
            closed.wait(30)
            try:
                requeue(second_message)
                outcome.append("requeued")
            except KeyError:
                outcome.append("nothing to requeue")

        SqlAlchemyRequestRepository.close_failed_transfers = close_and_hold
        thread = threading.Thread(target=journal)
        thread.start()
        repeat(second)
        thread.join(60)
        assert outcome == ["nothing to requeue"]
        with sessions() as session:
            row = session.get(OutboxMessageRow, second_message)
            assert row.published_at is not None and row.dead_lettered_at is not None
            assert session.get(RequestRow, second.id).version == 3
    finally:
        SqlAlchemyRequestRepository.close_failed_transfers = original
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()



@pytest.mark.parametrize("window", ["edit", "withdraw"])
def test_postgresql_the_request_window_and_in_procurement_at_once_one_wins(window):
    """RQ-10: two connections read the «Новый» request at the same version; one saves the window («Сохранить» or
    «Отозвать»), the other presses «В закупку». Exactly one wins on the version column; the loser's retry sees the
    winner. Purchasing never receives a withdrawn request, nor the quantity from before an edit that won."""
    import threading
    from decimal import Decimal
    from uuid import uuid4

    from fastapi import HTTPException
    from sqlalchemy import select
    from sqlalchemy.schema import DropSchema

    from app.modules.requests.api import _retry_transaction
    from app.modules.requests.application import (
        CreateRequestsCommand, EditRequestCommand, WithdrawRequestCommand, create_requests, edit_request,
        withdraw_request,
    )
    from app.modules.requests.domain import RequestDraft, RequestEdit, ValidationError
    from app.modules.requests.infrastructure import RequestDesignationRow, RequestRow
    from app.shared.persistence import AuditEventRow, OutboxMessageRow

    schema = f"erp_window_race_{uuid4().hex}"
    admin, engine = _postgres_schema(schema)
    try:
        for table in (RequestRow, RequestDesignationRow, AuditEventRow, OutboxMessageRow):
            table.__table__.create(engine)
        sessions = sessionmaker(bind=engine, expire_on_commit=False)
        owner = Actor(name="Орлова", department="КБ")
        now = datetime(2026, 12, 21, 10, 0)
        (request,) = create_requests(CreateRequestsCommand(
            creation_key="window-race", actor=owner, now=now, drafts=(RequestDraft(
                purpose="RND", delivery_point=None, name="Провод", item_type=None, quantity=Decimal("1.5"), unit="м",
                quality_document=None, procurement_deadline=datetime(2026, 12, 28).date(),
                planned_date=datetime(2027, 1, 10).date()),)), SqlAlchemyUnitOfWork(sessions))

        gate, lock, reads = threading.Barrier(2, timeout=30), threading.Lock(), []

        class Racing(SqlAlchemyUnitOfWork):
            """Both first transactions read the request, then wait for each other before writing."""

            def __enter__(self):
                uow = super().__enter__()
                read = uow.requests.get

                def get(request_id):
                    found = read(request_id)
                    with lock:
                        reads.append(1)
                        first_round = len(reads) <= 2
                    if first_round:
                        gate.wait()
                    return found

                uow.requests.get = get
                return uow

        edit = RequestEdit(
            delivery_point=request.delivery_point, name="Провод", item_type=request.item_type,
            quantity=Decimal("15"), unit="м", quality_document=request.quality_document,
            procurement_deadline=request.procurement_deadline, planned_date=request.planned_date,
        )
        outcomes: dict[str, str] = {}

        def save():
            if window == "edit":
                command = EditRequestCommand(request_id=request.id, expected_version=1, edit=edit, actor=owner, now=now)
                operation = lambda: edit_request(command, Racing(sessions))  # noqa: E731
            else:
                command = WithdrawRequestCommand(request_id=request.id, expected_version=1, actor=owner, now=now,
                                                 reason="Ошиблась")
                operation = lambda: withdraw_request(command, Racing(sessions))  # noqa: E731
            try:
                _retry_transaction(operation)
                outcomes["window"] = "ok"
            except (ValidationError, HTTPException) as error:
                outcomes["window"] = str(getattr(error, "detail", error))
            except Exception as error:  # noqa: BLE001 — a stale version is a refusal too
                outcomes["window"] = f"{type(error).__name__}: {error}"

        def hand_over():
            command = HandoffRequestsCommand(request_ids=(request.id,), actor=owner, now=now, as_buyer=False)
            try:
                _retry_transaction(lambda: handoff_requests(command, Racing(sessions)))
                outcomes["handoff"] = "ok"
            except (ValidationError, HTTPException) as error:
                outcomes["handoff"] = str(getattr(error, "detail", error))

        threads = [threading.Thread(target=save), threading.Thread(target=hand_over)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(60)

        assert len(reads) >= 3, "the loser read again"
        with sessions() as session:
            stored = session.get(RequestRow, request.id)
            messages = list(session.scalars(select(OutboxMessageRow)))
        if window == "withdraw":
            # Exactly one: withdrawn and never sent, or sent and the withdrawal refused.
            assert sorted(outcomes.values()).count("ok") == 1, outcomes
            if stored.status == "Отменено":
                assert messages == [] and outcomes["window"] == "ok"
            else:
                assert stored.status == "В работе" and len(messages) == 1
                assert "уже передана" in outcomes["window"] or "уже изменили" in outcomes["window"], outcomes
        else:
            assert outcomes["handoff"] == "ok"  # handing over an edited «Новый» request still works
            assert stored.status == "В работе" and len(messages) == 1
            sent = Decimal(messages[0].payload["calculated_quantity"])
            if outcomes["window"] == "ok":  # the edit won: purchasing gets the edited quantity
                assert stored.quantity == sent == Decimal("15")
            else:  # the hand-over won: the edit is refused, nothing stale is stored or sent
                assert stored.quantity == sent == Decimal("1.5")
                assert "уже передана" in outcomes["window"] or "уже изменили" in outcomes["window"], outcomes
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()
