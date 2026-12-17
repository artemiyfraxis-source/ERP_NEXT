"""Opt-in real PostgreSQL proof of the plan journal's write path (PLAN-SRV): one writer per project journal, a stale
stage change refused instead of written over, a CHECK violation not mistaken for a lost sequence race. Isolated schema
in loopback erp_stock_test only (CI job migrations-pg)."""

from __future__ import annotations

import os
import threading
from datetime import datetime
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

from app.modules.production.infrastructure import ProductionPlanEventRow, SqlAlchemyProductionUnitOfWork
from app.modules.production.plan import PLAN_KINDS, KitStageNow, plan_stage_change
from app.modules.production.plan_api import _is_sequence_conflict
from app.modules.production.plan_application import (
    AddPlanEventCommand, ChangeStageCommand, StageChangeConflict, add_plan_event, write_stage_change,
)
from app.shared.persistence import create_schema
from tests.factories import Actor

PROJECT = "708К.2"
NOW = datetime(2026, 12, 18, 9, 0)


@pytest.fixture
def sessions():
    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        pytest.skip("ERP_TEST_POSTGRES_URL is not set (plan journal not verified on PostgreSQL)")
    url = make_url(raw)
    if url.drivername not in {"postgresql", "postgresql+psycopg"} or url.host not in {"localhost", "127.0.0.1", "::1"} \
            or url.database != "erp_stock_test" or url.query:
        pytest.fail("Plan journal tests require PostgreSQL on loopback, database erp_stock_test, no URL options")
    url = url.set(drivername="postgresql+psycopg")
    schema = f"erp_plan_journal_{uuid4().hex}"
    options = {"connect_timeout": 5, "options": "-cstatement_timeout=20000 -clock_timeout=15000"}
    admin = create_engine(url, poolclass=NullPool, connect_args=options)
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


def _uow(sessions):
    return SqlAlchemyProductionUnitOfWork(sessions)


def _note(sessions, text):
    return add_plan_event(AddPlanEventCommand(
        project=PROJECT, kind="note", text=text, known_projects=(PROJECT,),
        actor=Actor(name="Мастер", department="Производство"), now=NOW,
    ), _uow(sessions))


def _sequences(sessions):
    with _uow(sessions) as uow:
        return sorted(event.sequence for event in uow.plan_events.list(project=PROJECT))


def test_two_writers_of_one_project_get_two_sequences_without_an_error(sessions):
    barrier = threading.Barrier(2, timeout=10)
    errors = []

    def write(text):
        try:
            barrier.wait()
            _note(sessions, text)
        except Exception as error:  # noqa: BLE001 — the point is that none is raised
            errors.append(error)

    threads = [threading.Thread(target=write, args=(text,)) for text in ("Раз", "Два")]
    [thread.start() for thread in threads]
    [thread.join(timeout=30) for thread in threads]

    assert errors == []
    assert _sequences(sessions) == [1, 2]


def _stage_command(expected):
    plan = plan_stage_change((KitStageNow("КБ1", "Новый", False, "Новый", False),), "В работе")
    return ChangeStageCommand(
        project=PROJECT, plan=plan, actor=Actor(name="Мастер", department="Производство"), now=NOW,
        expected_sequence=expected,
    )


def test_a_stale_stage_change_waits_for_the_journal_lock_and_is_refused(sessions):
    _note(sessions, "Начало")  # the journal is at 1; the person's screen was read at 1
    holding, written, outcome = threading.Event(), threading.Event(), []

    def writer():
        with _uow(sessions) as uow:
            uow.plan_events.lock_journal(PROJECT)
            holding.set()
            assert written.wait(timeout=10)
            event = _note_in(uow)
            uow.commit()
            assert event.sequence == 2

    def _note_in(uow):
        from app.modules.production.plan import PlanEvent

        return uow.plan_events.add(PlanEvent(PROJECT, NOW, "Мастер", PLAN_KINDS["note"], text="Параллельная"))

    def stage_change():
        try:
            with _uow(sessions) as uow:
                write_stage_change(_stage_command(1), uow)
                uow.commit()
            outcome.append("written")
        except StageChangeConflict:
            outcome.append("refused")

    first = threading.Thread(target=writer)
    first.start()
    assert holding.wait(timeout=10)
    second = threading.Thread(target=stage_change)
    second.start()
    second.join(timeout=1)
    assert second.is_alive()  # it waits for the journal lock instead of reading version 1 and passing
    written.set()
    first.join(timeout=30)
    second.join(timeout=30)

    assert outcome == ["refused"]
    assert _sequences(sessions) == [1, 2]


def test_a_check_violation_is_not_a_lost_sequence_race(sessions):
    with pytest.raises(IntegrityError) as caught:
        with sessions() as session:
            session.add(ProductionPlanEventRow(
                id=uuid4(), project=PROJECT, sequence=1, occurred_at=NOW, who="Мастер", kind="нет такого вида",
                blocker="", text="", item_index="", value="", field="", from_value="", reason="",
            ))
            session.commit()
    assert not _is_sequence_conflict(caught.value)

    _note(sessions, "Первая")
    with pytest.raises(IntegrityError) as race:
        with sessions() as session:
            session.add(ProductionPlanEventRow(
                id=uuid4(), project=PROJECT, sequence=1, occurred_at=NOW, who="Мастер", kind=PLAN_KINDS["note"],
                blocker="", text="Дубль номера", item_index="", value="", field="", from_value="", reason="",
            ))
            session.commit()
    assert _is_sequence_conflict(race.value)
