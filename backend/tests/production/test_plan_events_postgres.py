"""The plan journal's write path (PLAN-SRV): one writer per project journal, a stale stage change refused instead of
written over, a CHECK violation not mistaken for a lost sequence race.

Everything that needs no concurrency runs on SQLite too (so a mistake in the commands or fixtures fails locally); the
two-thread tests and the driver-error reading run on real PostgreSQL only: isolated schema in loopback erp_stock_test
(CI job migrations-pg)."""

from __future__ import annotations

import os
import threading
from datetime import datetime
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

from app.modules.production.infrastructure import ProductionPlanEventRow, SqlAlchemyProductionUnitOfWork
from app.modules.production.plan import PLAN_KINDS, KitStageNow, PlanEvent, plan_stage_change
from app.modules.production.plan_api import _is_sequence_conflict
from app.modules.production.plan_application import (
    AddPlanEventCommand, ChangeStageCommand, StageChangeConflict, add_plan_event, write_stage_change,
)
from app.shared.persistence import create_schema
from tests.factories import Actor

PROJECT = "708К.2"
NOW = datetime(2026, 12, 18, 9, 0)


def _pg_url():
    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        pytest.skip("ERP_TEST_POSTGRES_URL is not set (plan journal not verified on PostgreSQL)")
    url = make_url(raw)
    if url.drivername not in {"postgresql", "postgresql+psycopg"} or url.host not in {"localhost", "127.0.0.1", "::1"} \
            or url.database != "erp_stock_test" or url.query:
        pytest.fail("Plan journal tests require PostgreSQL on loopback, database erp_stock_test, no URL options")
    return url.set(drivername="postgresql+psycopg")


@pytest.fixture
def pg_sessions():
    url = _pg_url()
    schema = f"erp_plan_journal_{uuid4().hex}"
    options = {"connect_timeout": 5, "options": "-cstatement_timeout=20000 -clock_timeout=15000"}
    admin = create_engine(url, poolclass=NullPool, connect_args=options)
    # Every connection of this engine is bound to the test schema; each unit of work opens its own session.
    engine = create_engine(url, poolclass=NullPool, connect_args={**options, "options": options["options"] + f" -csearch_path={schema}"})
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


@pytest.fixture
def sqlite_sessions():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    engine.dispose()


@pytest.fixture(params=["sqlite", "postgres"])
def sessions(request):
    """The single-thread parts run on both engines."""
    return request.getfixturevalue("sqlite_sessions" if request.param == "sqlite" else "pg_sessions")


def _uow(sessions):
    return SqlAlchemyProductionUnitOfWork(sessions)


def _note(sessions, text):
    return add_plan_event(AddPlanEventCommand(
        project=PROJECT, kind="note", blocker="", text=text, deadline=None, known_projects=(PROJECT,),
        actor=Actor(name="Мастер", department="Производство"), now=NOW,
    ), _uow(sessions))


def _sequences(sessions):
    with _uow(sessions) as uow:
        return sorted(event.sequence for event in uow.plan_events.list(project=PROJECT))


def _stage_command(expected):
    plan = plan_stage_change((KitStageNow("КБ1", "Новый", False, "Новый", False),), "В работе")
    assert plan.changes and not plan.error
    return ChangeStageCommand(
        project=PROJECT, plan=plan, actor=Actor(name="Мастер", department="Производство"), now=NOW,
        expected_sequence=expected,
    )


def _stage_change(sessions, expected):
    with _uow(sessions) as uow:
        write_stage_change(_stage_command(expected), uow)
        uow.commit()


def _run_threads(*targets, timeout=30):
    """Run each target in its own thread; every exception is recorded and returned, a hung thread fails the test."""
    errors: list[BaseException] = []

    def wrap(target):
        def run():
            try:
                target()
            except BaseException as error:  # noqa: BLE001 — recorded, the caller asserts on it
                errors.append(error)
        return run

    threads = [threading.Thread(target=wrap(target), daemon=True) for target in targets]
    [thread.start() for thread in threads]
    return threads, errors


def _join(threads, timeout=30):
    for thread in threads:
        thread.join(timeout=timeout)
    assert not any(thread.is_alive() for thread in threads), "a writer thread hung"


def test_notes_get_consecutive_sequences_and_a_fresh_stage_change_writes(sessions):
    _note(sessions, "Раз")
    _note(sessions, "Два")
    _stage_change(sessions, expected=2)

    assert _sequences(sessions) == [1, 2, 3]


def test_a_stale_stage_change_is_refused_and_writes_nothing(sessions):
    _note(sessions, "Раз")
    _note(sessions, "Два")
    with pytest.raises(StageChangeConflict):
        _stage_change(sessions, expected=1)

    assert _sequences(sessions) == [1, 2]


def test_a_check_violation_is_not_a_lost_sequence_race_but_a_duplicate_number_is(sessions):
    def raw_event(sequence, kind):
        return ProductionPlanEventRow(
            id=uuid4(), project=PROJECT, sequence=sequence, occurred_at=NOW, who="Мастер", kind=kind,
            blocker="", text="", item_index="", value="", field="", from_value="", reason="",
        )

    with pytest.raises(IntegrityError) as caught:
        with sessions() as session:
            session.add(raw_event(1, "нет такого вида"))
            session.commit()
    assert not _is_sequence_conflict(caught.value)

    _note(sessions, "Первая")
    with pytest.raises(IntegrityError) as race:
        with sessions() as session:
            session.add(raw_event(1, PLAN_KINDS["note"]))
            session.commit()
    assert _is_sequence_conflict(race.value)


def test_two_writers_of_one_project_get_two_sequences_without_an_error(pg_sessions):
    barrier = threading.Barrier(2, timeout=10)  # a broken barrier raises inside the thread and is recorded

    def writer(text):
        def run():
            barrier.wait()
            _note(pg_sessions, text)
        return run

    threads, errors = _run_threads(writer("Раз"), writer("Два"))
    _join(threads)

    assert errors == []
    assert _sequences(pg_sessions) == [1, 2]


def test_a_stale_stage_change_waits_for_the_journal_lock_then_is_refused(pg_sessions):
    _note(pg_sessions, "Начало")  # the journal is at 1; the person's screen was read at 1
    holding, may_write = threading.Event(), threading.Event()
    outcome = []

    def holder():
        with _uow(pg_sessions) as uow:
            uow.plan_events.lock_journal(PROJECT)
            holding.set()
            assert may_write.wait(timeout=15), "the stage change never reached the lock test"
            event = uow.plan_events.add(PlanEvent(PROJECT, NOW, "Мастер", PLAN_KINDS["note"], text="Параллельная"))
            assert event.sequence == 2
            uow.commit()

    def stage_change():
        try:
            _stage_change(pg_sessions, expected=1)
            outcome.append("written")
        except StageChangeConflict:
            outcome.append("refused")

    first_threads, first_errors = _run_threads(holder)
    assert holding.wait(timeout=10)
    second_threads, second_errors = _run_threads(stage_change)
    second_threads[0].join(timeout=2)
    still_waiting = second_threads[0].is_alive()  # it waits for the journal lock instead of reading 1 and passing
    may_write.set()
    _join(first_threads + second_threads)

    assert first_errors == [] and second_errors == []
    assert still_waiting
    assert outcome == ["refused"]
    assert _sequences(pg_sessions) == [1, 2]
