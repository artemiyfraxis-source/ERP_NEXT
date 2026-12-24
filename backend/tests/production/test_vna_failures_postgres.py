"""Two writers on one bench session after a failed command (22.12.2026): the operator's clicks, two browser tabs and the
agent's own answer meet on the same step. One of them wins, the other is told that the session has changed — never two
commands for the instrument, never a stop and a repeat together.

On a SQLite file in the ordinary run; with `ERP_TEST_POSTGRES_URL` on PostgreSQL 16, whose row lock production relies on
(`VnaSessionRepository.lock` — a conditional UPDATE that waits for the other transaction and then finds the row changed)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
import os
from threading import Barrier
import time
from types import SimpleNamespace
from uuid import uuid4

from fastapi import HTTPException
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

import app.main  # noqa: F401 — every table the foreign keys point to
from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production import vna_bench as bench
from app.modules.production import vna_failures as failures
from app.modules.production.infrastructure import ProductionInstrumentRow, SqlAlchemyProductionUnitOfWork
from app.modules.production.vna_check_infrastructure import VnaCheckRow
from app.modules.production.vna_session_infrastructure import (
    VnaArtifactRow, VnaBenchItemRow, VnaCommandRow, VnaSessionRepository, VnaSessionRow,
)
from app.modules.production.vna_sessions import SessionConflict
from app.shared.clock import SHOP_TZ, as_utc
from app.shared.persistence import AuditEventRow, Base
from app.workflows import vna_bench_api as api
from app.workflows import vna_bench_checks as checks

NOW = datetime(2026, 12, 22, 10, 18, tzinfo=UTC)
TIMED_OUT = "ВАЦ: The operation has timed out."


def _closure(*tables):
    seen, stack = {}, list(tables)
    while stack:
        current = stack.pop()
        if current.name not in seen:
            seen[current.name] = current
            stack.extend(key.column.table for key in current.foreign_keys)
    return list(seen.values())


TABLES = _closure(VnaSessionRow.__table__, VnaCommandRow.__table__, VnaArtifactRow.__table__, VnaBenchItemRow.__table__, AuditEventRow.__table__)


@pytest.fixture
def sessions(tmp_path):
    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        engine = create_engine(f"sqlite+pysqlite:///{(tmp_path / 'bench.db').as_posix()}", poolclass=NullPool,
                               connect_args={"timeout": 15})
        Base.metadata.create_all(engine, tables=TABLES)
        yield sessionmaker(engine, expire_on_commit=False)
        engine.dispose()
        return
    url = make_url(raw)
    if url.drivername not in {"postgresql", "postgresql+psycopg"} or url.host not in {"localhost", "127.0.0.1", "::1"} \
            or url.database != "erp_stock_test" or url.query:
        pytest.fail("Bench session tests require PostgreSQL on loopback, database erp_stock_test, no URL options")
    url = url.set(drivername="postgresql+psycopg")
    schema = f"erp_vna_{uuid4().hex}"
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
        Base.metadata.create_all(engine, tables=TABLES)
        yield sessionmaker(engine, expire_on_commit=False)
    finally:
        engine.dispose()
        if created:
            with admin.begin() as connection:
                connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


def bench_session(sessions, *, answered: bool):
    """A bench session on the reading of the device: its command failed (the operator decides) or is still with the agent."""
    user, vna, row_id, command_id = uuid4(), uuid4(), uuid4(), uuid4()
    with sessions.begin() as session:
        session.add(IdentityUserRow(id=user, login="otk", email="otk@example.test", name="Контролёр", department="ОТК",
                                    role="staff", site="ЦАР", active=True))
        session.add(ProductionInstrumentRow(
            id=vna, version=1, inventory_number="СИ.002", name="ВАЦ", instrument_type="ВАЦ", kind="Принадлежность",
            category="ВО", status="Действует", serial_number="99000001"))
        session.flush()
        step = bench.step("device_status", item=dict(kind="view"))
        session.add(VnaSessionRow(id=row_id, state="recovery_required" if answered else bench.executing_state("device_status"),
                                  version=5, step=1, operator_id=user, machine_id="pc-1", instrument_id=vna,
                                  instrument_serial="99000001", purpose="bench", snapshot={}, steps=[step, step],
                                  error=TIMED_OUT if answered else "", created_at=NOW, updated_at=NOW))
        session.flush()
        session.add(VnaCommandRow(id=command_id, session_id=row_id, expected_version=4 if answered else 5, expected_step=1,
                                  op="device_status", args={}, status="failed" if answered else "claimed", created_at=NOW,
                                  claimed_at=NOW, result={"error": TIMED_OUT} if answered else {}))
    return row_id, command_id


def meet(sessions, row_id, *writers):
    """Every writer reads the session, waits for the others, then writes in its own transaction."""
    start = Barrier(len(writers))

    def write(action):
        with sessions() as session:
            repository = VnaSessionRepository(session)
            row = repository.get(row_id)
            start.wait(10)
            try:
                action(repository, row)
                session.commit()
                return "done"
            except SessionConflict:
                session.rollback()
                return "changed"
    with ThreadPoolExecutor(len(writers)) as pool:
        return [answer.result(30) for answer in [pool.submit(write, action) for action in writers]]


def go_on(repository, row):
    """Any other action of the operator (`vna_bench_api._act`): the failed step is left behind, the next one starts."""
    repository.lock(row)
    repository.leave(row, NOW, own_version=False)
    repository.append(row, [bench.step("device_status", item=dict(kind="instrument"))], NOW)


def only_leave(repository, row):
    """An action that finds nothing to do on the instrument (the screen is there already) still leaves the step behind."""
    repository.lock(row)
    repository.leave(row, NOW, own_version=False)


def act(name):
    return lambda repository, row: repository.act(row, name, 5, 1, NOW)


PAIRS = {"go on / repeat": (go_on, act("retry")), "go on / stop": (go_on, act("abort")), "go on twice": (go_on, go_on),
         "leave / repeat": (only_leave, act("retry")), "leave twice": (only_leave, only_leave),
         "repeat twice": (act("retry"), act("retry")), "repeat / stop": (act("retry"), act("abort"))}


@pytest.mark.parametrize("first, second", PAIRS.values(), ids=PAIRS)
def test_two_clicks_on_a_failed_step_have_one_winner(sessions, first, second):
    row_id, _ = bench_session(sessions, answered=True)
    assert sorted(meet(sessions, row_id, first, second)) == ["changed", "done"]
    with sessions() as session:
        row = VnaSessionRepository(session).get(row_id)
        active = list(session.scalars(select(VnaCommandRow.op).where(VnaCommandRow.status.in_(("pending", "claimed")))))
        left = [step for step in row.steps if step.get("left")]
        assert len(active) == (row.state not in ("ready", "recovery_required"))
        assert (row.state == "aborting") == (active == ["abort"])
        assert len(left) <= 1 and all(step["left"] == failures.UNSENT for step in left)


def test_an_unsent_receipt_and_a_stop_have_one_winner(sessions):
    """The agent says «not sent» — the server sends the command again — while the operator stops the session."""
    row_id, command_id = bench_session(sessions, answered=False)
    receipt = lambda repository, row: repository.complete(row, command_id, 5, 1, None, TIMED_OUT, NOW, advance=False)  # noqa: E731
    assert sorted(meet(sessions, row_id, receipt, act("abort"))) == ["changed", "done"]
    with sessions() as session:
        row = VnaSessionRepository(session).get(row_id)
        active = list(session.scalars(select(VnaCommandRow.op).where(VnaCommandRow.status.in_(("pending", "claimed")))))
        assert active == (["abort"] if row.state == "aborting" else ["device_status"])


def test_the_same_receipt_twice_sends_the_command_again_once(sessions):
    """The agent repeats a receipt whose acknowledgement was lost: the second copy changes nothing."""
    row_id, command_id = bench_session(sessions, answered=False)
    receipt = lambda repository, row: repository.complete(row, command_id, 5, 1, None, TIMED_OUT, NOW, advance=False)  # noqa: E731
    answers = meet(sessions, row_id, receipt, receipt)
    assert "done" in answers
    with sessions() as session:
        rows = list(session.scalars(select(VnaCommandRow).order_by(VnaCommandRow.expected_version)))
        assert [(row.op, row.status) for row in rows] == [("device_status", "failed"), ("device_status", "pending")]
        # One more copy later — after the new command exists — is still only an acknowledgement.
        repository = VnaSessionRepository(session)
        assert repository.complete(repository.get(row_id), command_id, 5, 1, None, TIMED_OUT, NOW, advance=False) is None
        assert len(list(session.scalars(select(VnaCommandRow)))) == 2


def test_two_refused_presses_at_once_wear_the_cables_once(sessions, monkeypatch):
    """`vna_bench_api._book_refused` compares its mark under the lock of the session (`VnaSessionRepository.hold`): the second press
    waits for the first and reads what it has written."""
    row_id, _ = bench_session(sessions, answered=True)
    with sessions.begin() as session:
        session.get(VnaSessionRow, row_id).snapshot = dict(cables=[dict(instrument_id=str(uuid4()), end="B") for _ in range(2)])
    start, hold, counted = Barrier(2), VnaSessionRepository.hold, []

    def held(repository, session_id):
        start.wait(10)
        return hold(repository, session_id)

    def count(_uow, _source, entries, _row, _now):
        counted.append(entries)
        time.sleep(.3)   # the other one has asked for the lock by now
    monkeypatch.setattr(VnaSessionRepository, "hold", held)
    monkeypatch.setattr(api, "_count", count)
    press = api._Press("the same object", lambda _uow, row: [api._plane_end(cable) for cable in row.snapshot["cables"]])
    with ThreadPoolExecutor(2) as pool:
        for written in [pool.submit(api._book_refused, lambda: SqlAlchemyProductionUnitOfWork(sessions), row_id, press, api._never, 5, 2, NOW)
                        for _ in range(2)]:
            written.result(30)
    assert [len(entries) for entries in counted] == [2]
    with sessions() as session:
        assert session.get(VnaSessionRow, row_id).snapshot[api.REFUSED_BOOKED] == "the same object"


@pytest.mark.parametrize("check", ["control_standard", "kit_standards"])
@pytest.mark.parametrize("goes_on", [False, True], ids=["begun", "its next connection"])
def test_a_check_and_an_item_pressed_at_once_are_never_both_recorded(sessions, monkeypatch, check, goes_on):
    """Two windows over one screen, both with the version they have seen: a check is begun — or its next connection measured — in one, an
    item measured in the other. `vna_bench_api._act` compares the version under the lock of the session: one press is written down,
    the other answered that the session has changed. Else the piece of the check would be swept as the item (24.12.2026)."""
    row_id, _ = bench_session(sessions, answered=True)
    run = bench.run(check)
    with sessions.begin() as session:
        row = session.get(VnaSessionRow, row_id)
        row.state, row.error, row.step, operator = "ready", "", 2, row.operator_id
        if goes_on:
            row.steps, row.step = [*row.steps, bench.step("device_status", item=run)], 3
    start, lock = Barrier(2), VnaSessionRepository.lock

    def locked(repository, row):
        start.wait(10)   # both have read the session by now
        return lock(repository, row)
    monkeypatch.setattr(VnaSessionRepository, "lock", locked)
    monkeypatch.setattr(api, "_state", lambda *_args, **_more: {})   # what the window is answered: not of this test

    def press(item):
        def action(_uow, repository, row):
            api._version(row, 5)
            repository.append(row, [bench.step("device_status", item=item)], NOW)
        try:
            api._act(lambda: SqlAlchemyProductionUnitOfWork(sessions), row_id, SimpleNamespace(actor=SimpleNamespace(id=operator)), NOW, action)
            return "recorded"
        except HTTPException as refused:
            return refused.status_code, refused.detail["code"]
    item = bench.run("instrument")
    with ThreadPoolExecutor(2) as pool:
        answers = [answer.result(30) for answer in [pool.submit(press, one) for one in (run, item)]]
    assert sorted(answers, key=str) == [(409, "stale"), "recorded"]
    with sessions() as session:
        row = session.get(VnaSessionRow, row_id)
        written = [step["item"]["run_id"] for step in row.steps[3 if goes_on else 2:]]
        assert written == [[run, item][answers.index("recorded")]["run_id"]]
        assert len(list(session.scalars(select(VnaCommandRow).where(VnaCommandRow.status == "pending")))) == 1


def test_the_word_and_the_next_connection_at_once_leave_the_piece_on_the_cables(sessions, monkeypatch):
    """«Снято — к изделиям» in one window, «Измерить» of the check in the other, both with the version they have seen. One of them is told
    that the session has changed — and whichever it is, the control adapter may be on the cables after both: the word covers only the
    steps before it, and the press that came after it says so even when it is refused."""
    row_id, _ = bench_session(sessions, answered=True)
    run, calibration = bench.run("control_standard", number="ВО.004"), uuid4()
    pressed = {**bench.step("device_status", item=run), checks.PRESSED: dict(calibration=str(calibration), piece="ВО.004")}
    with sessions.begin() as session:
        row = session.get(VnaSessionRow, row_id)
        # The key of the calibration in force: which row it is of matters to nobody here.
        session.add(VnaCheckRow(id=calibration, instrument_id=row.instrument_id, kind="kit_standards", passed=True, performed_at=NOW, recorded_at=NOW, source="erp-vna-bench",
                                payload_hash="0" * 64, operator="", actor="", calibration_id="", acm_serial="", profile="", standard_inventory="СИ.003", reference="",
                                kit_ratio=0.5, note=""))
        session.flush()
        row.state, row.error, row.steps, row.step, operator = "ready", "", [*row.steps, pressed], 3, row.operator_id
        row.calibration_check_id, row.calibrated_at, row.calibration_temps, row.profile_hash = calibration, NOW, {}, "0" * 64
    start, lock = Barrier(2), VnaSessionRepository.lock

    def locked(repository, row):
        start.wait(10)   # both have read the session by now
        return lock(repository, row)
    monkeypatch.setattr(VnaSessionRepository, "lock", locked)
    monkeypatch.setattr(api, "_state", lambda *_args, **_more: {})
    factory, principal = lambda: SqlAlchemyProductionUnitOfWork(sessions), SimpleNamespace(actor=api.Actor(id=operator, name="Контролёр", department="ОТК"))

    def word():
        return checks.piece_removed(row_id, api.Version(version=5), principal, NOW, factory)

    def press():
        def action(_uow, repository, row):
            api._version(row, 5)
            repository.append(row, [pressed], NOW)
        return api._act(factory, row_id, principal, NOW, action, refused=lambda: checks._press_refused(factory, row_id, run["run_id"]))

    def told(asked):
        try:
            asked()
            return "recorded"
        except HTTPException as refused:
            return refused.status_code, refused.detail["code"]
    with ThreadPoolExecutor(2) as pool:
        answers = [answer.result(30) for answer in [pool.submit(told, one) for one in (word, press)]]
    assert sorted(answers, key=str) == [(409, "stale"), "recorded"]
    with factory() as uow:
        row = uow.session.get(VnaSessionRow, row_id)
        words = uow.audit.for_aggregate(row.instrument_id, (checks.REMOVED,))
        assert [one.details["steps"] for one in words] == ([3] if answers[0] == "recorded" else [])
        found = checks.on_the_cables(uow, row, VnaSessionRepository(uow.session).items(row.id), api._commands(uow, row))
        assert found.refusal == "На кабелях может стоять ВО.004 (проверка ВАЦ). Снимите его и подтвердите"


@pytest.mark.parametrize("now", (datetime(2027, 3, 28, 10, tzinfo=SHOP_TZ), datetime(2027, 10, 31, 10, tzinfo=SHOP_TZ)),
                         ids=("to-summer", "to-winter"))
def test_an_idle_bench_session_lives_twelve_real_hours_on_the_switch_nights(sessions, now):
    row_id, _command = bench_session(sessions, answered=True)
    limit = as_utc(now) - timedelta(hours=12)

    def idle_since(moment):
        with sessions.begin() as session:
            row = session.get(VnaSessionRow, row_id)
            row.state, row.updated_at = "ready", moment.astimezone(SHOP_TZ)
        with sessions.begin() as session:
            repository = VnaSessionRepository(session)
            due = repository.expiry_due(now)
            repository.expire(now)
            return due, repository.get(row_id).state
    assert idle_since(limit + timedelta(minutes=1)) == (False, "ready")
    assert idle_since(limit - timedelta(minutes=1)) == (True, "aborted")
