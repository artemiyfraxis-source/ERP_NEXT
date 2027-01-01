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
from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.orm.exc import StaleDataError
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

import app.main  # noqa: F401 — вся схема
from app.modules.fulfillment.api import _guarded, _handing
from app.modules.fulfillment.application import (
    BindLotCommand, ConcurrentFulfillmentUpdate, CreateFulfillmentCommand, HandOutCommand, HandOutItem, HoldKitReserveCommand,
    active_kit_reserves, bind_lot, create_fulfillment, hand_out, hold_kit_reserve, kit_requests_of,
)
from app.modules.fulfillment.domain import FulfillmentLine, HandoutKind, Receiver
from app.modules.fulfillment.infrastructure import FulfillmentKitReserveRow, SqlAlchemyFulfillmentUnitOfWork
from app.modules.fulfillment.pick_found import BindFoundCommand, bind_found
from app.modules.fulfillment.pick_items import TakeItem, TakeItemsCommand, take_items
from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.kitsets import KitAssembly, KitComponent, KitLot, Kitset
from app.modules.warehouse.domain import StockLot
from app.modules.warehouse.infrastructure import WriteOffEntryRow
from app.shared.persistence import create_schema
from app.workflows import kitset_reserve
from app.workflows.project_kitset import issue_from_kitset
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


def sent(stand, project):
    """«Отправить на комплектацию» as the API does it: the kit takes the reserve over, then the rows are synced."""
    with stand.cards() as uow:
        kitset = uow.kitsets.get(project)
    issue_from_kitset(kitset, date(2027, 1, 15), BY, NOW, stand.stock, indexes=["КБ1"])
    assert kitset_reserve.resync_project(project, BY, NOW, stand.cards, stand.stock) == ""


def settled(stand, item, project):
    """One need, held once: the kit request alone holds the lot — 50 м — and no techcard reserve stands next to it."""
    reserved, held = state(stand, item)
    assert project not in held and reserved == sum(held.values()) == Decimal("50")


def resync(stand, project, factory):
    with stand.cards() as uow:
        kitset = uow.kitsets.get(project)
    return kitset_reserve.sync_rows(project, kitset, [kitset_reserve.row_key("КБ1", ART)], BY, NOW, factory)


def test_a_send_that_starts_while_the_reserve_is_written_waits_and_takes_it_over(stand):
    """Первой — правка: резерв пишется под замком проекта, заявка создаётся после него и забирает его."""
    item = shelf(stand, "500")
    card(stand, "801К.1", item)
    sending = threading.Thread(target=sent, args=(stand, "801К.1"))

    def start_and_see_it_wait():
        sending.start()
        sending.join(2)
        assert sending.is_alive()  # the creation of the request waits for our transaction
        with stand.stock() as uow:
            assert not uow.fulfillment.list(limit=10)

    factory, raced = between_read_and_write(stand, start_and_see_it_wait)
    assert resync(stand, "801К.1", factory) == [] and raced == [True]
    sending.join(60)
    assert not sending.is_alive()
    settled(stand, item, "801К.1")


def test_a_reserve_written_after_a_send_holds_nothing_next_to_the_request(stand):
    """Первой — отправка: заявка уже есть, когда резерв берёт замок проекта."""
    item = shelf(stand, "500")
    card(stand, "801К.1", item)
    resync(stand, "801К.1", stand.stock)
    done = []

    def factory():
        # The second transaction of `sync_rows` is the one that writes: the send commits right before it.
        if len(done) == 1:
            sent(stand, "801К.1")
        done.append(True)
        return stand.stock()

    assert resync(stand, "801К.1", factory) == []
    settled(stand, item, "801К.1")


@pytest.mark.parametrize("moment", ["before the request is read", "after the request is read"])
def test_a_manual_request_with_the_lot_between_the_reads(stand, moment):
    """Ручная заявка КБ с этой партией (`POST /api/issues` с `lot_ids`) замок проекта не берёт: записалась до чтения
    заявки — видна в нём, после — партия сдвинута, запись резерва отказана и считается заново."""
    item = shelf(stand, "500")
    card(stand, "801К.1", item)
    done = []

    def manual():
        if not done:
            done.append(True)
            line = FulfillmentLine.create(article=ART, name=ART, unit="м", requirement=Decimal("50"))
            create_fulfillment(CreateFulfillmentCommand(
                idempotency_key=f"manual:{uuid4()}", purpose="801К.1 · КБ1 · Жгут", deadline=date(2027, 1, 15), lines=(line,),
                lot_ids=(item.id,), actor=BY, now=NOW), stand.stock())

    def factory():
        uow = stand.stock()
        enter = uow.__enter__

        class Raced:
            def __enter__(self):
                enter()
                read = uow.fulfillment.live_kit_request

                def raced(*kit):
                    if moment.startswith("before"):
                        manual()
                    found = read(*kit)
                    if moment.startswith("after"):
                        manual()
                    return found

                uow.fulfillment.live_kit_request = raced
                return uow

            def __exit__(self, *error):
                return uow.__exit__(*error)

        return Raced()

    assert resync(stand, "801К.1", factory) == [] and done == [True]
    settled(stand, item, "801К.1")


def test_an_edit_of_the_row_and_a_send_at_once(stand):
    item = shelf(stand, "500")
    for turn in range(4):
        project = f"80{turn}К.1"
        card(stand, project, item)
        resync(stand, project, stand.stock)
        failed = together(
            lambda: kitset_reserve.save_rows(
                project, [{"index": "КБ1", "art": ART, "pos": 0, "per": "4"}], BY, NOW, stand.cards, stand.stock),
            lambda: sent(stand, project))
        # The send may be refused («состав изменился»); whoever won, the project holds the need of the row once.
        assert failed[0] is None or isinstance(failed[0], kitset_reserve.ConcurrentKitsetUpdate), failed
        reserved, held = state(stand, item)
        assert reserved == sum(held.values())
        with stand.stock() as uow:
            kits = kit_requests_of(uow.fulfillment.for_project(project), project)
            lines = sum((line.reserved for kit in kits.values() for line in kit.lines), Decimal("0"))
        assert not (kits and held.get(project)), (failed, held)
        assert held.get(project, Decimal("0")) + lines <= Decimal("70")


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


def test_two_people_press_issue_at_once_and_the_lot_is_written_off_once(stand):
    """Окно «Выдать в цех» открыто у двоих: одна и та же КБ уходит в цех один раз, второй получает отказ."""
    item = shelf(stand, "60")
    kit = create_fulfillment(CreateFulfillmentCommand(
        idempotency_key="kit", purpose="800К.1 · КБ1 · Жгут", deadline=date(2026, 12, 29), actor=BY, now=NOW, kb_quantity=20,
        lines=(FulfillmentLine.create(article=ART, name=ART, unit="м", requirement=Decimal("40")),)), stand.stock())
    kit = bind_lot(BindLotCommand(kit.id, kit.version, BY, NOW, kit.lines[0].id, item.id), stand.stock())

    def press():
        hand_out(HandOutCommand(
            items=(HandOutItem(kit.id, kit.version, HandoutKind.PORTION, 5),), actor=BY, now=NOW,
            received_by=Receiver.of("Мастер")), stand.stock())

    failed = together(press, press)

    assert [error for error in failed if error is None] == [None], failed
    # Ответ 409 каждому из этих отказов даёт маршрут (`_handing`).
    refused = next(error for error in failed if error is not None)
    assert isinstance(refused, (ConcurrentFulfillmentUpdate, StaleDataError, OperationalError)), repr(refused)
    with stand.stock() as uow:
        lot = uow.warehouse.get(item.id)
        assert (lot.written_off, lot.reserved) == (Decimal("10"), Decimal("30"))
        assert uow.fulfillment.get(kit.id).pieces_issued == 5
        assert [row.quantity for row in uow.session.scalars(select(WriteOffEntryRow))] == [Decimal("10")]


def test_two_storekeepers_on_two_kits_with_the_same_lots_in_opposite_order(stand):
    """КБ1 берёт партию А, потом Б, КБ2 — Б, потом А, и нажали разом: каждый держит то, чего ждёт другой. База рвёт
    петлю — одна КБ выдана целиком, по второй ответ 409 «ничего не выдано» и ни одной строки; повтор проходит."""
    lots = {}
    for grn in ("FRX.26.0000001", "FRX.26.0000002"):
        lots[grn] = StockLot.create(
            warehouse="ЦАР", grn=grn, package="", name=grn, item_type="Комплектующие", purpose="Склад", unit="шт",
            quantity=Decimal("100"), storage_location="2A1", source_receiving_ids=(grn,), article=grn)
        with stand.stock() as uow:
            uow.warehouse.add(lots[grn])
            uow.commit()

    def kit(kb, needs):
        made = create_fulfillment(CreateFulfillmentCommand(
            idempotency_key=kb, purpose=f"800К.1 · {kb} · Жгут", deadline=date(2026, 12, 29), actor=BY, now=NOW,
            lines=tuple(FulfillmentLine.create(article=grn, name=grn, unit="шт", requirement=Decimal(need)) for grn, need in needs)),
            stand.stock())
        for line in list(made.lines):
            made = bind_lot(BindLotCommand(made.id, made.version, BY, NOW, line.id, lots[line.name].id), stand.stock())
        return made

    first = kit("КБ1", (("FRX.26.0000001", "10"), ("FRX.26.0000002", "20")))
    second = kit("КБ2", (("FRX.26.0000002", "3"), ("FRX.26.0000001", "4")))
    both_hold_one = threading.Barrier(2)

    class Paused(SqlAlchemyFulfillmentUnitOfWork):
        """Первая партия записана в базу, вторая ещё нет — и так, пока второй кладовщик не там же."""

        def __enter__(self):
            super().__enter__()
            add, seen = self.warehouse.add, []

            def held(lot):
                add(lot)
                seen.append(lot)
                if len(seen) == 1:
                    self.session.flush()
                    both_hold_one.wait(20)

            self.warehouse.add = held
            return self

    def paused():
        return Paused(stand.sessions)

    def press(request, factory):
        return _handing(lambda: hand_out(HandOutCommand(
            items=(HandOutItem(request.id, request.version),), actor=BY, now=NOW, received_by=Receiver.of("Мастер")), factory()))

    def before(request):
        with stand.stock() as uow:
            return uow.fulfillment.get(request.id)

    untouched = {request.id: before(request) for request in (first, second)}
    failed = together(lambda: press(first, paused), lambda: press(second, paused))

    assert sorted(error is None for error in failed) == [False, True], failed
    error = next(error for error in failed if error is not None)
    assert isinstance(error, HTTPException) and error.status_code == 409, repr(error)
    assert error.detail == "Заявку или её партии меняли одновременно с вами. Ничего не выдано."
    assert error.__cause__.orig.sqlstate == "40P01"  # именно взаимная блокировка: у проигранной версии текст тот же
    issued, refused = (first, second) if failed[0] is None else (second, first)

    def written_off(*requests):
        need = {grn: sum((line.requirement for request in requests for line in request.lines if line.name == grn), Decimal("0")) for grn in lots}
        with stand.stock() as uow:
            rows = sorted((row.reason, row.grn, row.quantity) for row in uow.session.scalars(select(WriteOffEntryRow)))
            assert rows == sorted((f"Выдача {request.number}", line.name, line.requirement) for request in requests for line in request.lines)
            assert {grn: uow.warehouse.get(lot.id).written_off for grn, lot in lots.items()} == need
            assert {grn: uow.warehouse.get(lot.id).reserved for grn, lot in lots.items()} == {
                grn: sum((line.requirement for request in (first, second) if request not in requests for line in request.lines if line.name == grn),
                         Decimal("0")) for grn in lots}

    written_off(issued)
    assert before(refused) == untouched[refused.id]

    press(refused, stand.stock)
    written_off(first, second)


@pytest.mark.parametrize("way", ["take-items", "bind-found"])
@pytest.mark.parametrize("who", ["at once", "801 first", "802 first"])
def test_two_storekeepers_take_two_projects_whose_reserves_lie_on_each_others_lots(stand, way, who):
    """Обоим нужно по 15. Партия А: 10 свободно и 5 в резерве 802К.1, партия Б: 10 свободно и 5 в резерве 801К.1. Кто бы ни
    нажал первым, каждый начинает со своего резерва, склада хватает обоим, и ни одна партия не держит больше, чем есть."""
    lots = []
    for grn, owner in (("FRX.26.0000001", "802К.1"), ("FRX.26.0000002", "801К.1")):
        item = StockLot.create(
            warehouse="ЦАР", grn=grn, package="", name=ART, item_type="Провод", purpose="Склад", unit="м",
            quantity=Decimal("15"), storage_location="2A1", source_receiving_ids=(grn,), article=ART)
        with stand.stock() as uow:
            uow.warehouse.add(item)
            uow.commit()
        with stand.stock() as uow:
            hold_kit_reserve(HoldKitReserveCommand(
                project=owner, item_index="КБ1", article=ART, lot_id=item.id, quantity=Decimal("5"), unit="м", actor=BY, now=NOW), uow)
            uow.commit()
        lots.append(item)
    kits = {project: create_fulfillment(CreateFulfillmentCommand(
        idempotency_key=project, purpose=f"{project} · КБ1 · Жгут", deadline=date(2027, 1, 15), actor=BY, now=NOW,
        lines=(FulfillmentLine.create(article=ART, name=ART, unit="м", requirement=Decimal("15")),)), stand.stock())
        for project in ("801К.1", "802К.1")}

    def press(project):
        versions = {kits[project].id: kits[project].version}
        if way == "bind-found":
            return bind_found(BindFoundCommand(project=project, actor=BY, now=NOW, versions=versions), stand.stock())
        return take_items(TakeItemsCommand(
            project=project, items=(TakeItem(ART, ART, "м"),), versions=versions, actor=BY, now=NOW), stand.stock())

    if who == "at once":
        failed = dict(zip(kits, together(*(lambda project=project: press(project) for project in kits))))
        assert None in failed.values(), failed
        for project, error in failed.items():  # проигравший гонку получает «обновите экран» и жмёт ещё раз
            if error is not None:
                assert isinstance(error, (ConcurrentFulfillmentUpdate, StaleDataError, OperationalError)), repr(error)
                press(project)
    else:
        for project in sorted(kits, reverse=who.startswith("802")):
            press(project)

    with stand.stock() as uow:
        assert [uow.warehouse.get(item.id).reserved for item in lots] == [Decimal("15"), Decimal("15")]
        assert not active_kit_reserves(uow, "801К.1") and not active_kit_reserves(uow, "802К.1")  # свой резерв ушёл в набор
        taken = {project: {line.lot.lot_id: line.reserved for line in uow.fulfillment.get(kit.id).lines if line.lot}
                 for project, kit in kits.items()}
    assert all(sum(got.values()) == Decimal("15") for got in taken.values())
    # Сначала свой резерв, дальше свободное по ГРН: 801К.1 — 5 из Б и 10 из А, 802К.1 — 5 из А и её же 10.
    if who == "801 first":
        assert taken["801К.1"] == {lots[0].id: Decimal("10"), lots[1].id: Decimal("5")}
    if who == "802 first":
        assert taken["802К.1"] == {lots[0].id: Decimal("15")}


def test_two_picks_that_walk_two_lots_in_opposite_order_one_is_told_to_repeat(stand):
    """801К.1 берёт КБ1 свой резерв на партии Б, потом КБ2 партию А, а 802К.1 — А, потом Б, и нажали разом: каждый держит то,
    чего ждёт другой. База рвёт петлю: один взял всё, второму 409 «повторите» и ни одной записи; повтор проходит."""
    lots = []
    for grn, quantity in (("FRX.26.0000001", "10"), ("FRX.26.0000002", "15")):
        item = StockLot.create(
            warehouse="ЦАР", grn=grn, package="", name=ART, item_type="Провод", purpose="Склад", unit="м",
            quantity=Decimal(quantity), storage_location="2A1", source_receiving_ids=(grn,), article=ART)
        with stand.stock() as uow:
            uow.warehouse.add(item)
            uow.commit()
        lots.append(item)
    with stand.stock() as uow:
        hold_kit_reserve(HoldKitReserveCommand(
            project="801К.1", item_index="КБ1", article=ART, lot_id=lots[1].id, quantity=Decimal("5"), unit="м", actor=BY, now=NOW), uow)
        uow.commit()
    kits = [create_fulfillment(CreateFulfillmentCommand(
        idempotency_key=f"{project}:{kb}", purpose=f"{project} · {kb} · Жгут", deadline=date(2027, 1, 15), actor=BY, now=NOW,
        lines=(FulfillmentLine.create(article=ART, name=ART, unit="м", requirement=Decimal(need)),)), stand.stock())
        for project, kb, need in (("801К.1", "КБ1", "5"), ("801К.1", "КБ2", "5"), ("802К.1", "КБ1", "15"))]
    both_hold_one, walked = threading.Barrier(2), {"801К.1": [], "802К.1": []}

    def press(project, paused):
        class Paused(SqlAlchemyFulfillmentUnitOfWork):
            """Первая партия записана в базу, вторая ещё нет — и так, пока второй кладовщик не там же."""

            def __enter__(self):
                super().__enter__()
                add = self.warehouse.add

                def held(lot):
                    add(lot)
                    walked[project].append(lot.id)
                    if paused and len(walked[project]) == 1:
                        self.session.flush()
                        both_hold_one.wait(20)

                self.warehouse.add = held
                return self

        versions = {kit.id: kit.version for kit in kits if kit.purpose.startswith(project)}
        return _guarded(lambda: take_items(TakeItemsCommand(
            project=project, items=(TakeItem(ART, ART, "м"),), versions=versions, actor=BY, now=NOW), Paused(stand.sessions)))

    def reserved():
        with stand.stock() as uow:
            return (tuple(uow.warehouse.get(item.id).reserved for item in lots),
                    [sum((line.reserved for line in uow.fulfillment.get(kit.id).lines), Decimal(0)) for kit in kits])

    failed = dict(zip(walked, together(lambda: press("801К.1", True), lambda: press("802К.1", True))))

    assert walked["801К.1"][:2] == [lots[1].id, lots[0].id] and walked["802К.1"][:2] == [lots[0].id, lots[1].id]
    (lost,) = [project for project, error in failed.items() if error is not None]
    assert isinstance(failed[lost], HTTPException), repr(failed[lost])
    assert (failed[lost].status_code, failed[lost].detail) == (409, "Склад изменился — повторите")
    if lost == "802К.1":  # победитель взял всё своё, от проигравшего — ни одной записи
        assert reserved() == ((Decimal("5"), Decimal("5")), [Decimal("5"), Decimal("5"), Decimal("0")])
    else:
        assert reserved() == ((Decimal("10"), Decimal("10")), [Decimal("0"), Decimal("0"), Decimal("15")])

    press(lost, False)
    assert reserved() == ((Decimal("10"), Decimal("15")), [Decimal("5"), Decimal("5"), Decimal("15")])
