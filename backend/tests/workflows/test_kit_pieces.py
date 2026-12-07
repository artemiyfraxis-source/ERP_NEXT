"""«Сдано» цехом по КБ для выдачи частями (владелец 07.12.2026): читается как в приёмке ГП, одним чтением на проект."""

from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.modules.fulfillment.domain import FulfillmentKind, FulfillmentStatus
from app.modules.production.application import LaunchProductionCommand, launch_production
from app.modules.production.domain import ProductionOperation
from app.modules.production.infrastructure import SqlAlchemyProductionReadUnitOfWork, SqlAlchemyProductionUnitOfWork
from app.shared.persistence import create_schema
from app.workflows.kit_pieces import delivered_pieces_for, delivered_pieces_reader, over_reported
from tests.factories import Actor

NOW = datetime(2026, 12, 7, 9, 0)
MASTER = Actor(name="Мастер", department="Производство")


def _request(purpose="180К.11 · КБ1 · жгут", *, kb_quantity=5, kind=FulfillmentKind.MAIN):
    return SimpleNamespace(id=uuid4(), purpose=purpose, kb_quantity=kb_quantity, kind=kind, status=FulfillmentStatus.PARTLY_ISSUED)


@pytest.fixture()
def sessions():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    engine.dispose()


def _launch(sessions, project, item, quantity, *, done=False):
    operation = ProductionOperation.create(
        position=1, code="OP-01", stage="Сборка", description="", seconds_per_unit=Decimal("10"),
        setup_seconds=Decimal("0"), quantity=quantity,
    )
    return launch_production(LaunchProductionCommand(
        idempotency_key=f"{project}-{item}", project=project, item=item, name="Жгут", quantity=quantity,
        fulfillment_request_id=None, deadline=date(2026, 12, 20), operations=(operation,), actor=MASTER, now=NOW,
    ), SqlAlchemyProductionUnitOfWork(sessions))


def test_no_production_wired_or_no_quantity_gives_none():
    plain = _request(kb_quantity=None)
    extra = _request(kind=FulfillmentKind.EXTRA)
    assert delivered_pieces_for([plain], None) == {plain.id: None}
    assert delivered_pieces_for([_request()], None).popitem()[1] is None
    result = delivered_pieces_for([plain, extra], lambda: None)
    assert result == {plain.id: None, extra.id: None}
    assert delivered_pieces_reader(None)(_request()) is None


def test_kb_without_production_tasks_has_no_delivered_pieces(sessions):
    request = _request()
    assert delivered_pieces_for([request], lambda: SqlAlchemyProductionReadUnitOfWork(sessions)) == {request.id: None}


def test_delivered_is_read_by_the_kb_key_one_read_per_project(sessions):
    _launch(sessions, "180К.11", "КБ1", 5)
    other = _launch(sessions, "180К.11", "КБ2", 3)
    mine, theirs, plain = _request(), _request("180К.11 · КБ2 · жгут", kb_quantity=3), _request(kb_quantity=None)
    result = delivered_pieces_for([mine, theirs, plain], lambda: SqlAlchemyProductionReadUnitOfWork(sessions))
    assert other.item == "КБ2"
    # tasks exist but nothing is handed in yet: a number (0), not None — «сдано 0»
    assert result == {mine.id: 0, theirs.id: 0, plain.id: None}
    assert delivered_pieces_reader(lambda: SqlAlchemyProductionReadUnitOfWork(sessions))(mine) == 0


def test_over_reported_is_never_negative_and_null_without_a_reading():
    assert over_reported(None, 2, 0) is None
    assert over_reported(5, 3, 0) == 2
    assert over_reported(2, 3, 0) == 0


def test_over_reported_subtracts_the_pieces_already_confirmed():
    # КБ 10, 4 issued, 6 handed in, 2 confirmed → nothing left to confirm (review of #1217)
    assert over_reported(6, 4, 2) == 0
    assert over_reported(7, 4, 2) == 1
    assert over_reported(5, 4, 2) == 0
