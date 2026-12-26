"""Several API processes (ERP_API_WORKERS > 1, owner 26.10.2026): what one process starts must hold across all of them.

Two engines over one database stand for two API processes: each has its own connection pool, exactly as two uvicorn
workers do. SQLite runs everywhere (the process-lock fallback); PostgreSQL — the production path, a real advisory
lock — opts in with ERP_TEST_POSTGRES_URL (CI job migrations-pg)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, event, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

from app.database import build_engine, pool_options
from app.modules.identity import application as sign_in
from app.modules.identity import infrastructure as identity_store
from app.modules.identity import login_limits
from app.modules.identity.application import (
    LOGIN_FAIL_LIMIT, UNKNOWN_CLIENT, AuthenticationError, AuthenticationRateLimited, login, login_with_pin, release_login_locks,
    resolve_session,
)
from app.modules.identity.domain import IdentityUser, hash_password, hash_pin
from app.modules.identity.login_limits import PIN, SignInBusy, hold, sign_in_attempt
from app.modules.warehouse import scan_recognition
from app.modules.warehouse.infrastructure import SqlAlchemyWarehouseUnitOfWork, WarehouseReceiptFileRow
from app.modules.warehouse.scan_agents import ScanAgentRow
from app.modules.warehouse.scan_jobs import DONE, ScanJob, ScanJobRow, stored_result
from app.shared import device_logs
from app.shared.advisory_lock import advisory_lock, lock_key
from app.shared.identity import Actor
from app.shared.persistence import AuditEventRow, Base, OutboxMessageRow

NOW = datetime(2026, 10, 26, 12, 0, tzinfo=timezone.utc)
PLACES = {"new": login_limits.NEW_BROWSERS, "known": login_limits.KNOWN_BROWSERS}  # as production has them
TABLES = [WarehouseReceiptFileRow.__table__, ScanAgentRow.__table__, ScanJobRow.__table__]  # jobs point at their agent


def _postgres_url():
    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        pytest.skip("ERP_TEST_POSTGRES_URL is not set (PostgreSQL advisory-lock tests)")
    url = make_url(raw)
    if url.host not in {"localhost", "127.0.0.1", "::1"} or url.database != "erp_stock_test":
        pytest.fail("ERP_TEST_POSTGRES_URL requires PostgreSQL on loopback, database erp_stock_test", pytrace=False)
    return url.set(drivername="postgresql+psycopg")


@pytest.fixture(params=["sqlite", "postgresql"])
def two_processes(request, tmp_path):
    """Two engines on one database with the scan tables — two API processes."""
    if request.param == "sqlite":
        url = f"sqlite+pysqlite:///{tmp_path / 'erp.db'}"
        engines = [create_engine(url, connect_args={"check_same_thread": False}) for _ in range(2)]
        Base.metadata.create_all(engines[0], tables=TABLES)
        try:
            yield engines
        finally:
            for engine in engines:
                engine.dispose()
        return
    url = _postgres_url()
    schema = f"erp_workers_{uuid4().hex}"
    admin = create_engine(url, poolclass=NullPool)
    options = {"options": f"-csearch_path={schema} -clock_timeout=10000"}
    engines = [create_engine(url, connect_args=options) for _ in range(2)]
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))
    try:
        Base.metadata.create_all(engines[0], tables=TABLES)
        yield engines
    finally:
        for engine in engines:
            engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


def test_an_advisory_lock_held_by_one_process_is_held_for_the_other(two_processes):
    first, second = two_processes
    key = lock_key("test", uuid4())
    with advisory_lock(first, key) as got:
        assert got
        with advisory_lock(second, key, wait=False) as other:
            assert other is False
        with advisory_lock(second, lock_key("test", uuid4()), wait=False) as another_key:
            assert another_key  # another key is free
    with advisory_lock(second, key, wait=False) as other:
        assert other  # released on leaving the block


def test_a_waiting_process_gets_the_lock_once_the_holder_leaves(two_processes):
    first, second = two_processes
    key = lock_key("test", uuid4())
    order: list[str] = []
    entered = threading.Event()

    def holder():
        with advisory_lock(first, key):
            entered.set()
            time.sleep(0.3)
            order.append("first out")

    thread = threading.Thread(target=holder)
    thread.start()
    assert entered.wait(5)
    with advisory_lock(second, key):
        order.append("second in")
    thread.join(5)
    assert order == ["first out", "second in"]


def test_a_scan_is_recognised_once_when_the_upload_and_the_poll_land_in_two_processes(two_processes, monkeypatch):
    """The upload's background task runs in one API process, the screen's poll restarts the reading in another: the
    model (a paid call) reads once — the second process finds the lock taken and leaves; the answer is stored once."""
    first, second = two_processes
    file_id, job_id = uuid4(), uuid4()
    with first.begin() as connection:
        connection.execute(WarehouseReceiptFileRow.__table__.insert().values(
            id=file_id, file_name="upd.pdf", content_type="application/pdf", size=3, content=b"%PD",
            uploaded_by="Агент", uploaded_at=NOW))
        connection.execute(ScanJobRow.__table__.insert().values(
            id=job_id, status=DONE, requested_by="Кладовщик", created_at=NOW, claimed_at=NOW, finished_at=NOW,
            file_id=file_id, error="", result=""))
    calls: list[int] = []

    def slow_reading(_uow_factory, _file_id, _config):
        calls.append(1)
        time.sleep(0.4)  # a model reads for seconds: the other process arrives meanwhile
        return None

    monkeypatch.setattr(scan_recognition, "file_reading", slow_reading)
    monkeypatch.setattr(scan_recognition, "scan_answer",
                        lambda _sources, link, _reading: {"scan_file": link, "recognised": {}, "lines": [], "note": "ответ"})
    factories = [
        (lambda sessions=sessionmaker(bind=engine, expire_on_commit=False): SqlAlchemyWarehouseUnitOfWork(sessions))
        for engine in (first, second)
    ]
    job = ScanJob(id=job_id, status=DONE, error="", file_id=file_id, result="", requested_by="Кладовщик")
    start = threading.Barrier(2, timeout=10)

    def process(index: int) -> None:
        start.wait()
        scan_recognition.recognise_job(factories[index], scan_recognition.ScanSources(), job)

    threads = [threading.Thread(target=process, args=(index,)) for index in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert len(calls) == 1
    assert json.loads(stored_result(factories[1](), job_id))["note"] == "ответ"


# ── The sign-in: attempts at one account take turns (identity/login_limits.py) ─────────────────────────────────

FITTER = UUID("61000000-0000-0000-0000-000000000001")
FITTER_PIN, WRONG_PIN = "739164", "105382"
SIGN_IN_TABLES = [
    row.__table__ for row in (
        identity_store.IdentityUserRow, identity_store.IdentityCredentialRow, identity_store.IdentityIdentifierRow,
        identity_store.IdentityLevelAccessRow, identity_store.IdentityUserLevelAccessRow, identity_store.IdentitySessionRow,
        identity_store.IdentityLoginThrottleRow, AuditEventRow, OutboxMessageRow,
    )
]


@pytest.fixture
def doors(two_processes, monkeypatch):
    """The sign-in of two API processes over one database: a unit-of-work factory of each. All attempts of a burst are let
    in: these tests are about the turns they take, not about how many one process works on (`PLACES`)."""
    monkeypatch.setattr(login_limits, "NEW_BROWSERS", login_limits.Places(at_work=50, waiting=0))
    first, _ = two_processes
    Base.metadata.create_all(first, tables=SIGN_IN_TABLES)
    with sessionmaker(bind=first)() as session:
        identity_store.provision_user(session, IdentityUser(
            id=FITTER, login="fitter", email="fitter@example.test", name="Монтажник", department="Цех", role="staff",
            site=None, active=True, access_level="operator",
        ), hash_password("fitter-password"), pin_hash=hash_pin(FITTER_PIN))
        session.commit()
    return [
        (lambda sessions=sessionmaker(bind=engine, expire_on_commit=False): identity_store.SqlAlchemyIdentityUnitOfWork(sessions))
        for engine in two_processes
    ]


def _at_once(count: int, attempt) -> list[type]:
    """`attempt(index)` from `count` requests let go at one moment; what each was refused with."""
    start, refused = threading.Barrier(count, timeout=30), [None] * count

    def request(index: int) -> None:
        start.wait()
        try:
            attempt(index)
        except Exception as error:  # noqa: BLE001 — the test compares them
            refused[index] = type(error)

    threads = [threading.Thread(target=request, args=(index,)) for index in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    return refused


def _postgres_only(two_processes) -> None:
    if two_processes[0].dialect.name != "postgresql":
        pytest.skip("SQLite has a single writer: attempts at once are a matter of PostgreSQL")


def test_an_account_closed_by_one_process_is_closed_for_the_other(doors):
    for _ in range(LOGIN_FAIL_LIMIT):
        with pytest.raises(AuthenticationError, match="Неверный сотрудник или PIN"):
            login_with_pin(str(FITTER), WRONG_PIN, NOW, doors[0](), client_key=UNKNOWN_CLIENT)
    with pytest.raises(AuthenticationRateLimited):
        login_with_pin(str(FITTER), FITTER_PIN, NOW, doors[1](), client_key=UNKNOWN_CLIENT)
    assert login("fitter", "fitter-password", NOW, doors[1](), client_key=UNKNOWN_CLIENT).principal.actor.id == FITTER


def test_wrong_pins_sent_at_once_are_counted_one_by_one(two_processes, doors, monkeypatch):
    _postgres_only(two_processes)
    real = sign_in.record_miss

    def slowly(*args, **kwargs) -> None:
        time.sleep(0.05)  # time enough for every other request to see the same count, if they did not take turns
        real(*args, **kwargs)

    monkeypatch.setattr(sign_in, "record_miss", slowly)
    refused = _at_once(24, lambda index: login_with_pin(
        str(FITTER), WRONG_PIN, NOW, doors[index % 2](), client_key=UNKNOWN_CLIENT))
    assert sorted(kind.__name__ for kind in refused) == (
        ["AuthenticationError"] * LOGIN_FAIL_LIMIT + ["AuthenticationRateLimited"] * (24 - LOGIN_FAIL_LIMIT)
    )
    with sessionmaker(bind=two_processes[0])() as session:
        counters = {row.key: row.failures for row in session.scalars(select(identity_store.IdentityLoginThrottleRow))}
        failed = session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == "identity.login_failed")).all()
        closed = session.scalar(select(func.count()).where(AuditEventRow.event_type == "identity.login_rate_limited"))
    assert counters == {"pin:fitter": LOGIN_FAIL_LIMIT, "global:login": LOGIN_FAIL_LIMIT, "global:pin-day": LOGIN_FAIL_LIMIT}
    assert sorted(event.details["attempt"] for event in failed) == [str(n + 1) for n in range(LOGIN_FAIL_LIMIT)]
    assert closed == 1


def test_first_mistakes_of_different_people_at_once_are_all_counted(two_processes, doors):
    """The overall counter does not exist yet: every one of them would create it."""
    _postgres_only(two_processes)
    refused = _at_once(20, lambda index: login(
        f"nobody{index}", "wrong-password", NOW, doors[index % 2](), client_key=UNKNOWN_CLIENT))
    assert refused == [AuthenticationError] * 20
    with sessionmaker(bind=two_processes[0])() as session:
        assert session.get(identity_store.IdentityLoginThrottleRow, "global:login").failures == 20
        assert session.scalar(select(func.count()).where(AuditEventRow.event_type == "identity.login_failed")) == 20


def test_attempts_that_make_room_among_each_others_counters_do_not_wait_in_a_circle(two_processes, doors, monkeypatch):
    """Both logins have a counter already and only one is to be kept: each attempt would drop the other's. They go step by
    step together, so each holds what it has written while it looks for room."""
    _postgres_only(two_processes)
    names, wrong = ("one", "two"), "wrong-password"
    for name in names:
        with pytest.raises(AuthenticationError):
            login(name, wrong, NOW, doors[0](), client_key=UNKNOWN_CLIENT)
    monkeypatch.setattr(login_limits, "UNKNOWN_LOGINS_KEPT", 1)
    store, together = identity_store.SqlAlchemyIdentityRepository, threading.Barrier(2, timeout=10)

    def in_step(real, when=lambda *_args: True):
        def step(*args, **kwargs):
            done = real(*args, **kwargs)
            if when(*args):
                together.wait()
            return done
        return step

    monkeypatch.setattr(store, "add_failure", in_step(store.add_failure, lambda _store, key, *_rest: key.startswith("nobody:")))
    monkeypatch.setattr(store, "drop_unknown_logins", in_step(store.drop_unknown_logins))
    refused = _at_once(2, lambda index: login(names[index], wrong, NOW, doors[index](), client_key=UNKNOWN_CLIENT))
    assert refused == [AuthenticationError] * 2
    monkeypatch.undo()
    monkeypatch.setattr(login_limits, "UNKNOWN_LOGINS_KEPT", 1)
    with pytest.raises(AuthenticationError):
        login("three", wrong, NOW, doors[0](), client_key=UNKNOWN_CLIENT)
    with sessionmaker(bind=two_processes[0])() as session:
        counters = {row.key: row.failures for row in session.scalars(select(identity_store.IdentityLoginThrottleRow))}
    assert counters["global:login"] == 5 and len(counters) == 2  # and one of an unknown login: the last


def test_an_attempt_does_not_wait_for_its_turn_forever_and_the_rest_of_the_erp_does_not_wait_at_all(
    two_processes, doors, monkeypatch,
):
    _postgres_only(two_processes)
    monkeypatch.setattr(identity_store, "TURN_WAIT", "300ms")
    with doors[0]() as stuck:
        user = stuck.identity.user_by_id(FITTER)
        hold(stuck, sign_in_attempt(PIN, "", user, None, client_key=UNKNOWN_CLIENT))
        started = time.monotonic()
        with pytest.raises(SignInBusy, match="Повторите через несколько секунд"):
            login_with_pin(str(FITTER), FITTER_PIN, NOW, doors[1](), client_key=UNKNOWN_CLIENT)
        assert time.monotonic() - started < 5 and two_processes[1].pool.checkedout() == 0
        assert login("fitter", "fitter-password", NOW, doors[1](), client_key=UNKNOWN_CLIENT)
        # Only the wait for the turn is bounded: the transaction's own limit is put back for what it does next.
        assert stuck.session.scalar(text("SELECT current_setting('lock_timeout')")) == "10s"
    assert login_with_pin(str(FITTER), FITTER_PIN, NOW, doors[1](), client_key=UNKNOWN_CLIENT).principal.actor.id == FITTER


def test_a_burst_of_sign_ins_leaves_the_process_its_connections(two_processes, doors, monkeypatch):
    """Fifty at once, each at an account of its own, so they do not wait for each other's turn."""
    _postgres_only(two_processes)
    monkeypatch.setattr(login_limits, "NEW_BROWSERS", PLACES["new"])
    pool, taken, real = two_processes[0].pool, [], sign_in.record_miss

    def slowly(*args, **kwargs) -> None:
        taken.append(pool.checkedout())
        time.sleep(0.2)
        real(*args, **kwargs)

    monkeypatch.setattr(sign_in, "record_miss", slowly)
    refused = _at_once(50, lambda index: login(
        f"nobody{index}", "wrong-password", NOW, doors[0](), client_key=UNKNOWN_CLIENT))
    assert set(refused) == {AuthenticationError, SignInBusy} and refused.count(AuthenticationError) == len(taken)
    assert len(taken) >= 8 and max(taken) <= 2 and pool.checkedout() == 0  # two at work, six more waited for them


def test_a_shift_starts_at_ten_terminals_at_once_while_strangers_try(two_processes, doors, monkeypatch):
    """All of them come to one process. Whoever is on a device people have signed in on gets in."""
    _postgres_only(two_processes)
    monkeypatch.setattr(login_limits, "NEW_BROWSERS", PLACES["new"])
    monkeypatch.setattr(login_limits, "KNOWN_BROWSERS", PLACES["known"])
    crew, password, pin = [uuid4() for _ in range(10)], hash_password("any-password"), hash_pin(FITTER_PIN)
    with sessionmaker(bind=two_processes[0])() as session:
        for index, user_id in enumerate(crew):
            identity_store.provision_user(session, IdentityUser(
                id=user_id, login=f"crew{index}", email=f"crew{index}@example.test", name=f"Монтажник {index}", department="Цех",
                role="staff", site=None, active=True, access_level="operator",
            ), password, pin_hash=pin)
        session.commit()
    terminals = [
        login_with_pin(str(user_id), FITTER_PIN, NOW, doors[0](), client_key=UNKNOWN_CLIENT).secrets.browser for user_id in crew
    ]

    def one(index: int) -> None:
        if index < len(crew):
            login_with_pin(str(crew[index]), FITTER_PIN, NOW + timedelta(hours=9), doors[0](), client_key=UNKNOWN_CLIENT,
                           browser=terminals[index])
        else:
            login(f"nobody{index}", "wrong-password", NOW + timedelta(hours=9), doors[0](), client_key=UNKNOWN_CLIENT)

    refused = _at_once(40, one)
    assert refused[:10] == [None] * 10
    assert set(refused[10:]) == {AuthenticationError, SignInBusy}


def test_lifting_every_lock_during_an_attempt_does_not_wait_in_a_circle_with_it(two_processes, doors, monkeypatch):
    """The attempt has written one overall counter and has the other to write; the administrator is dropping both."""
    _postgres_only(two_processes)
    with pytest.raises(AuthenticationError):
        login_with_pin(str(FITTER), WRONG_PIN, NOW, doors[0](), client_key=UNKNOWN_CLIENT)
    with pytest.raises(AuthenticationError):  # writes only the first again: it now lies behind the second in the table
        login("fitter", "wrong-password", NOW, doors[0](), client_key=UNKNOWN_CLIENT)
    # The administrator's statements read the table as it lies, not by its key: so they do with production's collation.
    two_processes[1].dispose()

    @event.listens_for(two_processes[1], "connect")
    def no_index(connection, _record) -> None:
        connection.execute("SET enable_indexscan = off")
        connection.execute("SET enable_bitmapscan = off")
        connection.commit()

    store, written = identity_store.SqlAlchemyIdentityRepository, threading.Event()
    real = store.add_failure

    def add_failure(self, key, *args, **kwargs) -> int:
        count = real(self, key, *args, **kwargs)
        if key == login_limits.GLOBAL_KEY:
            written.set()
            time.sleep(0.5)  # the administrator's turn to come up against it
        return count

    monkeypatch.setattr(store, "add_failure", add_failure)

    def one(index: int) -> None:
        if index == 0:  # nobody's: its own counter is new, so the administrator does not stop at that one
            login_with_pin(str(uuid4()), WRONG_PIN, NOW, doors[0](), client_key=UNKNOWN_CLIENT)
        else:
            assert written.wait(20)
            release_login_locks(Actor(id=uuid4(), name="Администратор", department="ИТ"), NOW, doors[1]())

    assert _at_once(2, one) == [AuthenticationError, None]
    with sessionmaker(bind=two_processes[0])() as session:
        left = list(session.scalars(select(identity_store.IdentityLoginThrottleRow.key)))
    assert not [key for key in left if not key.startswith("nobody:")]


def test_what_was_opened_by_pin_is_told_by_the_journal(doors):
    later = NOW + timedelta(microseconds=1)
    by_pin = login_with_pin(str(FITTER), FITTER_PIN, NOW, doors[0](), client_key="t").session_token
    by_password = login("fitter", "fitter-password", later, doors[1](), client_key="t").session_token
    for ended in (1, 0):  # the second time there is nothing to end
        with doors[1]() as uow:
            assert uow.identity.end_pin_sessions(FITTER, later) == ended
            uow.commit()
        assert resolve_session(by_pin, later, doors[0]()) is None
        assert resolve_session(by_password, later, doors[0]()) is not None


def test_a_password_change_waits_for_a_sign_in_being_settled_and_ends_its_session(two_processes, doors, monkeypatch):
    """The change ends every session of the employee: one being opened with the old password must not slip past it."""
    _postgres_only(two_processes)

    def change() -> None:
        with doors[1]() as uow:
            uow.identity.user_for_update(FITTER)
            uow.identity.set_password(FITTER, hash_password("another-password"))
            uow.identity.revoke_user_sessions(FITTER, NOW)
            uow.commit()

    administrator = threading.Thread(target=change)
    real = identity_store.SqlAlchemyIdentityRepository.add_session

    def add_session(self, session) -> None:
        administrator.start()
        administrator.join(0.5)
        assert administrator.is_alive()  # it waits for this sign-in
        real(self, session)

    monkeypatch.setattr(identity_store.SqlAlchemyIdentityRepository, "add_session", add_session)
    assert login("fitter", "fitter-password", NOW, doors[0](), client_key=UNKNOWN_CLIENT)
    administrator.join(10)
    with sessionmaker(bind=two_processes[0])() as session:
        [row] = session.scalars(select(identity_store.IdentitySessionRow))
        assert row.revoked_at is not None and row.absolute_expires_at == NOW


def test_each_api_process_takes_its_pool_size_from_the_environment(monkeypatch):
    monkeypatch.setenv("ERP_DB_POOL_SIZE", "7")
    monkeypatch.setenv("ERP_DB_MAX_OVERFLOW", "3")
    assert pool_options() == {"pool_size": 7, "max_overflow": 3}
    engine = build_engine("postgresql+psycopg://erp:x@127.0.0.1:1/erp")  # never connects
    try:
        assert engine.pool.size() == 7
        assert engine.pool._max_overflow == 3
    finally:
        engine.dispose()
    monkeypatch.delenv("ERP_DB_POOL_SIZE")
    monkeypatch.delenv("ERP_DB_MAX_OVERFLOW")
    assert pool_options() == {}  # SQLAlchemy's 5 + 10, as before


@pytest.mark.parametrize("value", ["", "abc", "-1", "0"])
def test_a_broken_pool_size_stops_the_start(monkeypatch, value):
    monkeypatch.setenv("ERP_DB_POOL_SIZE", value)
    if value == "":
        assert pool_options() == {}
        return
    with pytest.raises(RuntimeError, match="ERP_DB_POOL_SIZE"):
        pool_options()


@pytest.mark.skipif(device_logs.fcntl is None, reason="flock: Linux only (the local Windows ERP runs one process)")
def test_a_device_journal_is_locked_for_the_other_api_processes(tmp_path):
    """Appending and trimming the journal holds a file lock another process cannot take meanwhile."""
    path = tmp_path / "scanner-log.txt"
    probe = (
        "import fcntl, sys\n"
        "handle = open(sys.argv[1], 'a')\n"
        "try:\n"
        "    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
        "except BlockingIOError:\n"
        "    sys.exit(3)\n"
    )
    lock_file = str(path) + ".lock"
    with device_logs._locked(path):
        assert subprocess.run([sys.executable, "-c", probe, lock_file]).returncode == 3
    assert subprocess.run([sys.executable, "-c", probe, lock_file]).returncode == 0
    device_logs._append(path, "строка\n", 1024)
    assert path.read_text(encoding="utf-8") == "строка\n"
