"""Резерв ГРН спецификации и чужое движение той же партии одновременно, на PostgreSQL: партия никогда не держит больше,
чем на ней есть, и никто не теряет свою запись молча. Своя схема в loopback-базе erp_stock_test (CI, migrations-pg); без
ERP_TEST_POSTGRES_URL пропускается."""

from __future__ import annotations

import os
import threading
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

import app.main  # noqa: F401 — вся схема
from app.modules.fulfillment.application import (
    BindLotCommand, CreateFulfillmentCommand, active_kit_reserves, bind_lot,
    create_fulfillment,
)
from app.modules.fulfillment.domain import FulfillmentLine
from app.modules.fulfillment.infrastructure import FulfillmentKitReserveRow, SqlAlchemyFulfillmentUnitOfWork
from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.kitsets import KitAssembly, KitComponent, KitLot, Kitset
from app.modules.warehouse.domain import StockLot
from app.shared.persistence import create_schema
from app.workflows import kitset_reserve
from tests.factories import Actor

NOW = datetime(2026, 12, 27, 10, 0)
BY = Actor(name="Технолог", department="Производство")
ART = "ПВАМ 1,5 чёрный"


@pytest.fixture()
def stand():
    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        pytest.skip("ERP_TEST_POSTGRES_URL is not set (kitset reserve races not verified on PostgreSQL)")
    url = make_url(raw)
    if url.host not in {"localhost", "127.0.0.1", "::1"} or url.database != "erp_stock_test" or url.query:
        pytest.fail("PostgreSQL tests require loopback database erp_stock_test without URL options")
    url = url.set(drivername="postgresql+psycopg")
    schema = f"erp_kitset_reserve_{uuid4().hex}"
    admin = create_engine(url, poolclass=NullPool)
    engine = create_engine(url, poolclass=NullPool, connect_args={
        "options": f"-cstatement_timeout=30000 -clock_timeout=20000 -csearch_path={schema}"})
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))
    try:
        create_schema(engine)
        sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
        yield SimpleNamespace(
            sessions=sessions, stock=lambda: SqlAlchemyFulfillmentUnitOfWork(sessions),
            cards=lambda: SqlAlchemyTechcardsUnitOfWork(sessions))
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


def shelf(stand, quantity: str) -> StockLot:
    item = StockLot.create(
        warehouse="ЦАР", grn="FRX.26.0000001", package="", name="Провод ПВАМ 1,5 чёрный", item_type="Провод",
        purpose="Склад", unit="м", quantity=Decimal(quantity), storage_location="2A1",
        source_receiving_ids=("receiving",), article=ART)
    with stand.stock() as uow:
        uow.warehouse.add(item)
        uow.commit()
    return item


def card(stand, project: str, item: StockLot | None = None) -> Kitset:
    """КБ1, тираж 10, two rows of one article: 2 and 3 м per piece — 50 м for the run."""
    lot = KitLot(item.id, item.warehouse, item.grn) if item is not None else None
    row = KitComponent(ART, "Провод", name=ART, per_unit=Decimal("2"), scrap_pct=Decimal("0"), lot=lot)
    kitset = Kitset(
        project=project, customer="Заказчик", calc_source="", created_at=NOW, updated_at=NOW, updated_by=BY.name,
        assemblies=(KitAssembly("КБ1", "Жгут", Decimal("10"), (row, replace(row, per_unit=Decimal("3")))),))
    with stand.cards() as uow:
        uow.kitsets.save(kitset)
        uow.commit()
        return uow.kitsets.get(project)


def state(stand, item: StockLot) -> tuple[Decimal, dict[str, Decimal]]:
    """РЕЗЕРВ of the lot and who holds it: project of a techcard reserve, number of a kit request."""
    held: dict[str, Decimal] = {}
    with stand.stock() as uow:
        for row in uow.session.scalars(select(FulfillmentKitReserveRow).where(FulfillmentKitReserveRow.quantity > 0)):
            held[row.project] = held.get(row.project, Decimal("0")) + row.quantity
        for request in uow.fulfillment.list(limit=100):
            taken = sum((line.reserved for line in request.lines if line.lot and line.lot.lot_id == item.id), Decimal("0"))
            if taken:
                held[request.number] = taken
        return uow.warehouse.get(item.id).reserved, held


def together(*works) -> list[BaseException | None]:
    """All at once; what each raised."""
    barrier, failed = threading.Barrier(len(works)), [None] * len(works)

    def go(place, work):
        barrier.wait(20)
        try:
            work()
        except BaseException as error:  # noqa: BLE001
            failed[place] = error

    threads = [threading.Thread(target=go, args=item) for item in enumerate(works)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    assert not any(thread.is_alive() for thread in threads)
    return failed


def between_read_and_write(stand, act):
    """The unit of work of the reserve; once, right before it writes the lot, `act` runs and commits."""
    done = []

    def factory():
        uow = stand.stock()
        enter = uow.__enter__

        class Raced:
            def __enter__(self):
                enter()
                add = uow.warehouse.add

                def late(item):
                    if not done:
                        done.append(True)
                        act()
                    return add(item)

                uow.warehouse.add = late
                return uow

            def __exit__(self, *error):
                return uow.__exit__(*error)

        return Raced()

    return factory, done


def request(stand, need: str):
    """A kit request of another project waiting for the same wire."""
    line = FulfillmentLine.create(article=ART, name=ART, unit="м", requirement=Decimal(need))
    return create_fulfillment(CreateFulfillmentCommand(
        idempotency_key=f"kit:{uuid4()}", purpose="900К.1 · КБ1 · Жгут", deadline=date(2027, 1, 15), lines=(line,),
        actor=BY, now=NOW), stand.stock())


def take(stand, kit, item):
    """«Взять» in «Набор»."""
    return bind_lot(BindLotCommand(
        request_id=kit.id, expected_version=kit.version, line_id=kit.lines[0].id, lot_id=item.id, actor=BY, now=NOW,
    ), stand.stock())


def test_two_projects_take_the_last_metres_of_one_lot(stand):
    item = shelf(stand, "60")
    for project in ("801К.1", "802К.1"):
        card(stand, project)
    lot = {"lot_id": str(item.id), "warehouse": item.warehouse, "grn": item.grn, "package": ""}

    def pick(project):
        return lambda: kitset_reserve.save_rows(
            project, [{"index": "КБ1", "art": ART, "pos": 0, "lot": lot}], BY, NOW, stand.cards, stand.stock)

    failed = together(pick("801К.1"), pick("802К.1"))

    assert failed == [None, None]
    reserved, held = state(stand, item)
    assert reserved == Decimal("60") and sorted(held.values()) == [Decimal("10"), Decimal("50")]


def test_two_rows_of_one_article_saved_at_once_leave_the_reserve_of_both(stand):
    item = shelf(stand, "500")
    card(stand, "801К.1", item)

    def save(pos, per):
        return lambda: kitset_reserve.save_rows(
            "801К.1", [{"index": "КБ1", "art": ART, "pos": pos, "per": per}], BY, NOW, stand.cards, stand.stock)

    failed = together(save(0, "4"), save(1, "6"))

    assert all(error is None or isinstance(error, kitset_reserve.ConcurrentKitsetUpdate) for error in failed)
    with stand.cards() as uow:
        stored = uow.kitsets.get("801К.1")
    (want,) = kitset_reserve.row_wants(stored).values()
    reserved, held = state(stand, item)
    assert reserved == held["801К.1"] == want.batch


def test_a_returned_kb_and_a_storekeeper_taking_the_same_lot(stand):
    """Возврат КБ «Обновить из расчёта» ↔ «Взять»: кладовщик записал между чтением и записью резерва — считается заново
    от того, что осталось, и нехватка названа."""
    item = shelf(stand, "60")
    kitset, kit = card(stand, "801К.1", item), request(stand, "40")
    factory, raced = between_read_and_write(stand, lambda: take(stand, kit, item))

    told = kitset_reserve.retake_reserves(kitset, ["КБ1"], BY, NOW, factory)

    assert raced == [True]
    assert told == {"КБ1": f"Резерв ГРН взят снова: {item.grn} (20 м). Резерв взят не весь: «{ART}» — не хватает 30 м."}
    assert state(stand, item) == (Decimal("60"), {"801К.1": Decimal("20"), kit.number: Decimal("40")})


def test_a_storekeeper_who_comes_second_gets_only_what_is_left(stand):
    item = shelf(stand, "60")
    kitset, kit = card(stand, "801К.1", item), request(stand, "40")
    retake = lambda: kitset_reserve.retake_reserves(kitset, ["КБ1"], BY, NOW, stand.stock)  # noqa: E731

    failed = together(retake, lambda: take(stand, kit, item))

    # The reserve is always settled; the storekeeper may be told «изменена» and presses again.
    assert failed[0] is None and (failed[1] is None or isinstance(failed[1], Exception))
    reserved, held = state(stand, item)
    assert reserved == sum(held.values()) <= Decimal("60") and held["801К.1"] >= Decimal("20")
    if failed[1] is not None:
        again = take(stand, kit, item)
        assert sum(line.reserved for line in again.lines) == Decimal("10")
    with stand.stock() as uow:
        assert len(active_kit_reserves(uow, "801К.1")) == 1


def test_a_send_that_shares_the_lot_never_writes_over_an_edit_of_the_card(stand):
    item = shelf(stand, "500")
    with stand.cards() as uow:
        fresh = card(stand, "801К.1", item)
        lead, other = fresh.assemblies[0].components
        uow.kitsets.save(replace(fresh, version=fresh.version + 1, assemblies=(
            replace(fresh.assemblies[0], components=(lead, replace(other, lot=None))),)))
        uow.commit()
        read = uow.kitsets.get("801К.1")
    kitset_reserve.save_rows(
        "801К.1", [{"index": "КБ1", "art": ART, "pos": 1, "per": "9"}], BY, NOW, stand.cards, stand.stock)

    with pytest.raises(kitset_reserve.ConcurrentKitsetUpdate):
        kitset_reserve.share_lots_for_kit(read, ["КБ1"], BY, NOW, stand.cards, stand.stock)
    with stand.cards() as uow:
        assert [row.per_unit for row in uow.kitsets.get("801К.1").assemblies[0].components] == [Decimal("2"), Decimal("9")]


