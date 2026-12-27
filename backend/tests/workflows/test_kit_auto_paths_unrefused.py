"""Обход комплектации 26.12.2026: новые правила ручного ввода (предупреждение о прошедшем сроке, «штуки — целым числом»,
сразу «Укомплектован») не касаются автоматических путей. Срок здесь давно прошёл, потребность — дробь в штуках, а
отправка проекта, «Обновить из расчёта», пересчёт заявки и приход партии отвечают и пишут то же, что раньше."""

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.modules.fulfillment.application import (
    BindArrivedLotCommand, CreateFulfillmentCommand, ResizeToRunCommand, bind_arrived_lot, create_fulfillment,
    resize_to_run,
)
from app.modules.fulfillment.domain import FulfillmentLine, FulfillmentStatus, ItemNeed
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentUnitOfWork
from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.kitsets import CalcKitset, KitLot
from app.modules.warehouse.domain import StockLot
from app.shared.persistence import create_schema
from app.workflows import project_kitset as flow
from tests.workflows.test_kitset_issue_once import ACTOR, NOW, kitset, requests

PAST = date(2020, 1, 1)
PROJECT = "180К.11"


@pytest.fixture()
def sessions():
    engine = create_engine(
        "sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    create_schema(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False)
    engine.dispose()


@pytest.fixture()
def factory(sessions):
    return lambda: SqlAlchemyFulfillmentUnitOfWork(sessions)


def stock(factory, quantity: str, article: str, grn: str = "FRX.26.0000001") -> StockLot:
    lot = StockLot.create(
        warehouse="ЦАР", grn=grn, package="", name=article, item_type="Комплектующие", purpose="Склад", unit="шт",
        quantity=Decimal(quantity), storage_location="1F4", source_receiving_ids=(f"r-{grn}",), article=article,
    )
    with factory() as uow:
        uow.warehouse.add(lot)
        uow.commit()
    return lot


def overdue(factory, *lots: StockLot, need: str = "2.5"):
    return create_fulfillment(CreateFulfillmentCommand(
        idempotency_key="overdue", purpose=f"{PROJECT} · КБ1 · Жгут", deadline=PAST,
        lines=(FulfillmentLine.create(article="KD-1", name="Гильза", unit="шт", requirement=Decimal(need)),),
        lot_ids=tuple(lot.id for lot in lots), actor=ACTOR, now=NOW,
    ), factory())


def test_sending_an_overdue_project_to_kitting(factory):
    lot = stock(factory, "10", "43025-0400")
    card = kitset(PROJECT, 2)
    first, second = card.assemblies
    picked = replace(first, components=(replace(first.components[0], lot=KitLot(lot.id, lot.warehouse, lot.grn)),))
    result = flow.issue_from_kitset(replace(card, assemblies=(picked, second)), PAST, ACTOR, NOW, factory)

    assert [item["index"] for item in result.created] == ["КБ1", "КБ2"]
    kb1, kb2 = requests(factory)
    assert {kb1.deadline, kb2.deadline} == {PAST}
    # Партия спецификации привязывается отдельным шагом, как и раньше; КБ без партии — «Новая».
    assert (kb1.status, kb2.status) == (FulfillmentStatus.COMPLETE, FulfillmentStatus.NEW)
    with factory() as uow:
        assert uow.warehouse.get(lot.id).reserved == Decimal("4")


def test_a_created_request_covered_in_full_stays_new_unless_a_person_picked_the_lots(factory):
    lot = stock(factory, "10", "KD-1")
    request = overdue(factory, lot)
    assert (request.status, request.at_work, request.lines[0].reserved) == (FulfillmentStatus.NEW, None, Decimal("2.5"))


def test_refreshing_a_project_from_its_calculation_with_an_overdue_request_open(sessions, factory):
    before = overdue(factory)
    techcards = lambda: SqlAlchemyTechcardsUnitOfWork(sessions)  # noqa: E731
    card = kitset(PROJECT, 1)
    for run in ("2", "3"):
        flow.load_kitset(flow.LoadKitsetCommand(
            data=CalcKitset(project=PROJECT, customer="Заказчик", calc_source="",
                            assemblies=(replace(card.assemblies[0], run=Decimal(run)),)),
            number="", deadline=PAST, ship={}, actor=ACTOR, now=NOW,
        ), techcards, None, None)
    with techcards() as uow:
        assert uow.kitsets.get(PROJECT).assemblies[0].run == Decimal("3")
    assert requests(factory) == [before]


def test_recounting_an_overdue_request_to_a_fractional_need(factory):
    before = overdue(factory)
    resized = resize_to_run(ResizeToRunCommand(
        request_id=before.id, expected_version=before.version,
        needs=(ItemNeed(article="KD-1", name="Гильза", unit="шт", need=Decimal("3.75")),),
        run_from="2", run_to="3", kb_quantity=3, actor=ACTOR, now=NOW,
    ), factory())
    assert [line.requirement for line in resized.lines] == [Decimal("3.75")]
    assert (resized.deadline, resized.status) == (PAST, FulfillmentStatus.NEW)


def test_an_arrival_binds_a_fraction_of_a_piece_to_an_overdue_request(factory):
    request = overdue(factory)
    lot = stock(factory, "1.5", "KD-1")
    with factory() as uow:
        result = bind_arrived_lot(BindArrivedLotCommand(
            project=PROJECT, lot_id=lot.id, quantity=Decimal("1.5"), articles=("KD-1",), names=(), actor=ACTOR, now=NOW,
        ), uow)
        uow.commit()
    assert [binding.quantity for binding in result.bound] == [Decimal("1.5")]
    (stored,) = requests(factory)
    assert stored.id == request.id
    assert [(line.requirement, line.reserved) for line in stored.lines] == [
        (Decimal("1.5"), Decimal("1.5")), (Decimal("1"), Decimal("0"))]
