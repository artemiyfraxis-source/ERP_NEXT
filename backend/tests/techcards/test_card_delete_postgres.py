"""«Удалить карточку ТК» против одновременной сборки той же карточки — на настоящем PostgreSQL (блокировка проекта):
выигрывает одна из операций, строки-сироты и воскресшей карточки нет. Без ERP_TEST_POSTGRES_URL пропускается."""

from __future__ import annotations

import os
import threading
from datetime import datetime
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.orm.exc import StaleDataError
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

from app.modules.techcards.application import (
    ChangeProjectTechcardCommand, CreateProjectTechcardCommand, RebuildProjectTechcardCommand, create_project_techcard,
    delete_project_techcard, rebuild_project_techcard,
)
from app.modules.techcards.infrastructure import (
    ProjectTechcardRow, SqlAlchemyTechcardRepository, SqlAlchemyTechcardsUnitOfWork,
)
from app.shared.persistence import create_schema
from app.modules.fulfillment.domain import KitReserve
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentUnitOfWork
from app.modules.production.domain import ProductionOperation, ProductionTask
from app.modules.production.infrastructure import SqlAlchemyProductionUnitOfWork
from app.modules.techcards.project_cards import TechcardValidationError
from decimal import Decimal
from tests.factories import Actor

NOW = datetime(2026, 12, 21, 9, 0)
DOCUMENT = {"schema_version": 1, "operations": [{"code": "10", "connector": "A", "name": "Обработка A", "time": 10}]}


def _pg_url():
    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        pytest.skip("ERP_TEST_POSTGRES_URL is not set (card delete not verified on PostgreSQL)")
    url = make_url(raw)
    if url.drivername not in {"postgresql", "postgresql+psycopg"} or url.host not in {"localhost", "127.0.0.1", "::1"} \
            or url.database != "erp_stock_test" or url.query:
        pytest.fail("Card delete tests require PostgreSQL on loopback, database erp_stock_test, no URL options")
    return url.set(drivername="postgresql+psycopg")


@pytest.fixture
def pg_sessions():
    url = _pg_url()
    schema = f"erp_card_delete_{uuid4().hex}"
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


def test_a_delete_holding_the_project_lock_beats_a_waiting_build_and_leaves_no_row(pg_sessions, monkeypatch):
    actor = Actor(id=uuid4(), name="Тест", department="")
    card = create_project_techcard(CreateProjectTechcardCommand(
        project="621К.2", item_index="КБ1", product_name="Жгут", source_calculation="", deadline=None, actor=actor, now=NOW,
    ), SqlAlchemyTechcardsUnitOfWork(pg_sessions))
    locked, release = threading.Event(), threading.Event()
    real = SqlAlchemyTechcardRepository.delete_card

    def delete_then_wait(self, current):
        result = real(self, current)  # the project lock and the DELETE are taken; the commit has not happened yet
        locked.set()
        assert release.wait(15)
        return result

    monkeypatch.setattr(SqlAlchemyTechcardRepository, "delete_card", delete_then_wait)
    outcome: dict[str, object] = {}

    def delete():
        try:
            delete_project_techcard(ChangeProjectTechcardCommand(
                card_id=card.id, expected_version=card.version, actor=actor, now=NOW), SqlAlchemyTechcardsUnitOfWork(pg_sessions))
            outcome["delete"] = "ok"
        except Exception as error:  # noqa: BLE001
            outcome["delete"] = error

    def build():
        assert locked.wait(15)
        try:
            rebuild_project_techcard(RebuildProjectTechcardCommand(
                card_id=card.id, expected_version=card.version, actor=actor, now=NOW, document=DOCUMENT),
                SqlAlchemyTechcardsUnitOfWork(pg_sessions))
            outcome["build"] = "ok"
        except Exception as error:  # noqa: BLE001
            outcome["build"] = error

    threads = [threading.Thread(target=delete), threading.Thread(target=build)]
    for thread in threads:
        thread.start()
    assert locked.wait(15)
    threads[1].join(1.0)
    assert threads[1].is_alive(), "the build must wait for the project lock held by the delete"
    release.set()
    for thread in threads:
        thread.join(20)
    assert outcome["delete"] == "ok"
    assert isinstance(outcome["build"], StaleDataError)
    with pg_sessions() as session:
        assert session.scalars(select(ProjectTechcardRow)).first() is None


def _card(pg_sessions, actor):
    return create_project_techcard(CreateProjectTechcardCommand(
        project="621К.2", item_index="КБ1", product_name="Жгут", source_calculation="", deadline=None, actor=actor, now=NOW,
    ), SqlAlchemyTechcardsUnitOfWork(pg_sessions))


def _reserve(sessions, added, release):
    with SqlAlchemyFulfillmentUnitOfWork(sessions) as uow:
        uow.kit_reserves.add(KitReserve(
            id=uuid4(), project="621к.2", item_index="КБ1", article="A", lot_id=uuid4(), warehouse="ЦАР", grn="G",
            package="", unit="шт", quantity=Decimal(1), created_at=NOW, created_by="t"))
        uow.session.flush()
        added.set()
        assert release.wait(15)
        uow.commit()


def _task(sessions, added, release):
    operation = ProductionOperation.create(position=1, code="OP", stage="Резка", description="", seconds_per_unit=Decimal(1),
                                           setup_seconds=Decimal(0), quantity=1)
    task = ProductionTask.create(
        number="ПЗ-1", source_idempotency_key="k", source_fingerprint="f", project="621К.2", item="КБ1", name="Жгут", quantity=1,
        fulfillment_request_id=None, deadline=None, launched_by="t", operations=(operation,), created_at=NOW)
    with SqlAlchemyProductionUnitOfWork(sessions) as uow:
        uow.production.add(task)
        uow.session.flush()
        added.set()
        assert release.wait(15)
        uow.commit()


@pytest.mark.parametrize("holder", [_reserve, _task], ids=["kit-reserve", "production-task"])
def test_a_holder_created_in_parallel_is_never_orphaned_by_the_delete(pg_sessions, holder):
    """The holder's writer holds the project lock before it flushes; the delete waits for it, then sees the holder
    and refuses. Never a deleted card with a holder created «between» the check and the DELETE."""
    actor = Actor(id=uuid4(), name="Тест", department="")
    card = _card(pg_sessions, actor)
    added, release = threading.Event(), threading.Event()
    outcome: dict[str, object] = {}
    writer = threading.Thread(target=holder, args=(pg_sessions, added, release))
    writer.start()
    assert added.wait(15)

    def delete():
        try:
            delete_project_techcard(ChangeProjectTechcardCommand(
                card_id=card.id, expected_version=card.version, actor=actor, now=NOW), SqlAlchemyTechcardsUnitOfWork(pg_sessions))
            outcome["delete"] = "ok"
        except Exception as error:  # noqa: BLE001
            outcome["delete"] = error

    deleter = threading.Thread(target=delete)
    deleter.start()
    deleter.join(1.0)
    assert deleter.is_alive(), "the delete must wait for the project lock held by the holder's writer"
    release.set()
    writer.join(20)
    deleter.join(20)
    assert isinstance(outcome["delete"], TechcardValidationError)
    with pg_sessions() as session:
        assert session.get(ProjectTechcardRow, card.id) is not None
