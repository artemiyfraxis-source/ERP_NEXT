"""Резерв при выборе ГРН в спецификации (T1, 06.10.2026): a lot picked for a spec row is reserved for the project's
КБ at once; a re-pick moves the reserve, a cleared ГРН / a dropped row / a deleted project releases it, the kit request
takes it over without counting the goods twice."""

from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.db_integrity import take_snapshot
from app.main import app
from app.modules.fulfillment.application import HoldKitReserveCommand, hold_kit_reserve
from app.modules.fulfillment.infrastructure import (
    FulfillmentKitReserveRow,
    FulfillmentLineRow,
    SqlAlchemyFulfillmentUnitOfWork,
)
from app.modules.procurement.domain import StockCover
from app.modules.procurement.infrastructure import SqlAlchemyProcurementUnitOfWork
from app.modules.production.infrastructure import SqlAlchemyProductionUnitOfWork
from app.modules.requests.infrastructure import SqlAlchemyUnitOfWork
from app.modules.shipping.infrastructure import SqlAlchemyShippingUnitOfWork
from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
from app.modules.warehouse.domain import StockLot
from app.shared.clock import shop_now, shop_today
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import AuditEventRow, create_schema
from app.workflows import kitset_reserve
from app.workflows.procurement_stock import SqlAlchemyProcurementStockUnitOfWork
from tests.factories import Actor
from tests.techcards.calc_sheets import FakeSheets, calc_sheets, grid


STATE = (
    "production_uow_factory", "techcards_uow_factory", "fulfillment_uow_factory",
    "shipping_uow_factory", "uow_factory", "procurement_uow_factory", "procurement_stock_uow_factory",
)
CALC = "https://docs.google.com/spreadsheets/d/1AbC-calc_id/edit#gid=0"
PROJECT = "708К.4"
ART = "43025-0400"  # КБ1: 2 шт на изделие × тираж 10, штучное без брака → на партию 20


def lot(grn: str, quantity: str, unit: str = "шт") -> StockLot:
    return StockLot.create(
        warehouse="ЦАР", grn=grn, package="", name="Корпус Molex 43025-0400", item_type="Комплектующие",
        purpose="Склад", unit=unit, quantity=Decimal(quantity), storage_location="1F4",
        source_receiving_ids=(f"receiving-{grn}",), article=ART,
    )


@pytest.fixture()
def env():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    app.state.production_uow_factory = lambda: SqlAlchemyProductionUnitOfWork(sessions)
    app.state.techcards_uow_factory = lambda: SqlAlchemyTechcardsUnitOfWork(sessions)
    app.state.fulfillment_uow_factory = lambda: SqlAlchemyFulfillmentUnitOfWork(sessions)
    app.state.shipping_uow_factory = lambda: SqlAlchemyShippingUnitOfWork(sessions)
    app.state.uow_factory = lambda: SqlAlchemyUnitOfWork(sessions)
    app.state.procurement_uow_factory = lambda: SqlAlchemyProcurementUnitOfWork(sessions)
    app.state.procurement_stock_uow_factory = lambda: SqlAlchemyProcurementStockUnitOfWork(sessions)
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=UUID("40000000-0000-0000-0000-000000000001"), name="Технолог", department="Производство"),
        email="engineer@example.test", roles=frozenset({"engineer"}), permissions={"projects": "edit"},
    )
    app.dependency_overrides[shop_now] = lambda: datetime(2026, 10, 6, 10, 0)
    app.dependency_overrides[shop_today] = lambda: datetime(2026, 10, 6).date()
    app.state.kitset_sheets_reader = FakeSheets()
    client = TestClient(app)
    assert client.post("/api/techcards/kitsets/load", json={"url": CALC}).status_code == 200
    yield client, engine
    del app.state.kitset_sheets_reader
    for name in (authenticated_principal, shop_now, shop_today):
        app.dependency_overrides.pop(name, None)
    for name in STATE:
        delattr(app.state, name)
    engine.dispose()


def put(*lots: StockLot) -> None:
    with app.state.fulfillment_uow_factory() as uow:
        for item in lots:
            uow.warehouse.add(item)
        uow.commit()


def stored(item: StockLot) -> StockLot:
    with app.state.fulfillment_uow_factory() as uow:
        return uow.warehouse.get(item.id)


def reserves(engine, active_only: bool = True) -> list[FulfillmentKitReserveRow]:
    with Session(engine) as session:
        query = select(FulfillmentKitReserveRow).order_by(FulfillmentKitReserveRow.created_at)
        if active_only:
            query = query.where(FulfillmentKitReserveRow.quantity > 0)
        return list(session.scalars(query))


def binding(item: StockLot | None, **extra) -> dict | None:
    if item is None:
        return None
    return {"lot_id": str(item.id), "warehouse": item.warehouse, "grn": item.grn, "package": item.package, **extra}


def save(client, item: StockLot | None, *, per: str = "2", index: str = "КБ1", art: str = ART, **lot_extra):
    return client.put(f"/api/techcards/kitsets/{PROJECT}/lines", json={"edits": [{
        "index": index, "art": art, "per": per, "scrap": "0", "lot": binding(item, **lot_extra),
    }]})


def component(client, art: str = ART, index: str = "КБ1") -> dict:
    card = client.get(f"/api/techcards/kitsets/{PROJECT}").json()
    assembly = next(item for item in card["assemblies"] if item["index"] == index)
    return next(item for item in assembly["components"] if item["art"] == art)


def assert_clean(engine) -> None:
    """db_integrity: no lot holds less РЕЗЕРВ than its holders, nothing negative, no reserve without its lot."""
    counts = take_snapshot(engine)["counts"]
    bad = {key: value for key, value in counts.items() if value and key != "lot_key_constraint_missing"}
    assert bad == {}


def test_pick_reserves_min_of_batch_and_free_and_other_projects_see_less(env):
    client, engine = env
    small, big = lot("FRX.26.0000001", "15"), lot("FRX.26.0000002", "30")
    put(small, big)

    assert save(client, small).status_code == 200
    [held] = reserves(engine)
    assert (held.project, held.item_index, held.article, held.lot_id, held.quantity, held.unit) == (
        PROJECT, "КБ1", ART, small.id, Decimal("15"), "шт",
    )  # the lot holds 15 of the 20 needed: partial
    assert (stored(small).reserved, stored(small).available) == (Decimal("15"), Decimal("0"))
    row = component(client)
    assert row["reserve"] == {
        "quantity": "15", "unit": "шт", "lot_id": str(small.id), "warehouse": "ЦАР", "grn": small.grn, "package": "",
    }
    own = client.get("/api/techcards/kitsets/lots", params={"q": "43025", "project": PROJECT}).json()["lots"]
    other = client.get("/api/techcards/kitsets/lots", params={"q": "43025", "project": "709К.1"}).json()["lots"]
    assert {item["grn"]: item["available"] for item in own} == {small.grn: "15", big.grn: "30"}
    assert {item["grn"]: item["available"] for item in other} == {big.grn: "30"}  # 0 free for another project

    assert save(client, big).status_code == 200  # whole batch fits: 20 of 30
    [held] = reserves(engine)
    assert (held.lot_id, held.quantity) == (big.id, Decimal("20"))
    assert (stored(big).reserved, stored(big).available) == (Decimal("20"), Decimal("10"))
    assert_clean(engine)


def test_repick_moves_the_reserve_and_clear_releases_it(env):
    client, engine = env
    first, second = lot("FRX.26.0000001", "40"), lot("FRX.26.0000002", "40")
    put(first, second)

    save(client, first)
    save(client, second)
    [held] = reserves(engine)
    assert (held.lot_id, held.quantity) == (second.id, Decimal("20"))
    assert (stored(first).reserved, stored(second).reserved) == (Decimal("0"), Decimal("20"))
    released = [row for row in reserves(engine, active_only=False) if row.lot_id == first.id]
    assert [(row.quantity, row.released_at is not None) for row in released] == [(Decimal("0"), True)]

    save(client, second, per="3")  # «на партию» 30: the reserve follows the row's need
    assert [row.quantity for row in reserves(engine)] == [Decimal("30")]
    assert stored(second).reserved == Decimal("30")

    save(client, second, per="3")  # an unchanged row leaves the reserve as it is
    assert len(reserves(engine, active_only=False)) == 3

    assert save(client, None).status_code == 200
    assert reserves(engine) == []
    assert stored(second).reserved == Decimal("0")
    assert component(client)["lot"] is None and component(client)["reserve"] is None
    with Session(engine) as session:
        events = list(session.scalars(select(AuditEventRow.event_type).where(AuditEventRow.aggregate_id == second.id)))
    assert events.count("warehouse.kit_reserve_held") == 2 and events.count("warehouse.kit_reserve_released") == 2
    assert_clean(engine)


def test_units_mismatch_binds_the_grn_without_a_reserve(env):
    client, engine = env
    metres = lot("FRX.26.0000003", "100", unit="м")
    put(metres)

    assert save(client, metres).status_code == 200
    assert component(client)["lot"]["grn"] == metres.grn
    assert component(client)["reserve"] is None
    assert reserves(engine) == [] and stored(metres).reserved == Decimal("0")


def test_stale_lot_version_is_refused_with_409_and_nothing_moves(env):
    client, engine = env
    item = lot("FRX.26.0000001", "40")
    put(item)
    shown = client.get("/api/techcards/kitsets/lots", params={"q": "43025", "project": PROJECT}).json()["lots"]
    assert shown[0]["version"] == 1
    with app.state.fulfillment_uow_factory() as uow:  # the storekeeper moves the lot after the list was loaded
        uow.warehouse.add(uow.warehouse.get(item.id).reserve(Decimal("1")))
        uow.commit()

    refused = save(client, item, version=shown[0]["version"])

    assert refused.status_code == 409, refused.text
    assert component(client)["lot"] is None
    assert reserves(engine) == [] and stored(item).reserved == Decimal("1")
    fresh = client.get("/api/techcards/kitsets/lots", params={"q": "43025", "project": PROJECT}).json()["lots"]
    assert save(client, item, version=fresh[0]["version"]).status_code == 200
    assert [row.quantity for row in reserves(engine)] == [Decimal("20")]
    # the binding is kept: a later edit of the same row with the old version shown does not recheck the lot
    assert save(client, item, per="2", version=1).status_code == 200


def test_failed_kitset_save_gives_the_reserve_back(env, monkeypatch):
    client, engine = env
    item = lot("FRX.26.0000001", "40")
    put(item)
    original = kitset_reserve.sync_rows

    def sync_then_someone_saves(*args, **kwargs):
        result = original(*args, **kwargs)
        with app.state.techcards_uow_factory() as uow:  # another tab saves the card meanwhile
            current = uow.kitsets.get(PROJECT)
            uow.kitsets.save(current.with_edits([], who="Другой", now=datetime(2026, 10, 6, 10, 1))[0])
            uow.commit()
        return result

    monkeypatch.setattr(kitset_reserve, "sync_rows", sync_then_someone_saves)
    refused = save(client, item)
    monkeypatch.setattr(kitset_reserve, "sync_rows", original)

    assert refused.status_code == 409
    assert component(client)["lot"] is None
    assert reserves(engine) == [] and stored(item).reserved == Decimal("0")  # no orphan reserve
    assert_clean(engine)


def test_refresh_releases_a_dropped_row_and_recounts_a_changed_run(env):
    client, engine = env
    housing = lot("FRX.26.0000001", "100")
    contact = StockLot.create(
        warehouse="ЦАР", grn="FRX.26.0000002", package="", name="Контакт 43030", item_type="Комплектующие",
        purpose="Склад", unit="шт", quantity=Decimal("100"), storage_location="1F5",
        source_receiving_ids=("receiving-contact",), article="43030-0007",
    )
    put(housing, contact)
    save(client, housing)  # КБ1: 20
    assert client.put(f"/api/techcards/kitsets/{PROJECT}/lines", json={"edits": [{
        "index": "КБ2", "art": "43030-0007", "per": "8", "scrap": "0", "lot": binding(contact),
    }]}).status_code == 200  # КБ2: 8 × 4 = 32
    assert sorted(row.quantity for row in reserves(engine)) == [Decimal("20"), Decimal("32")]

    sheets = calc_sheets()
    sheets["СПЯ"] = grid([row for row in sheets["СПЯ"] if row[1] != ART])  # the housing left the calculation
    sheets["ЗКЗ"] = grid([row if row[1] != "КБ2" else [2, "КБ2", "Жгут сигнальный", 5, 1] for row in sheets["ЗКЗ"]])
    app.state.kitset_sheets_reader = FakeSheets(sheets)
    refreshed = client.post("/api/techcards/kitsets/load", json={"url": CALC, "number": PROJECT})

    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["res"]["reserve_error"] == ""
    [held] = reserves(engine)
    assert (held.item_index, held.article, held.quantity) == ("КБ2", "43030-0007", Decimal("40"))  # 8 × 5
    assert (stored(housing).reserved, stored(contact).reserved) == (Decimal("0"), Decimal("40"))
    assert_clean(engine)


def test_refresh_keeps_the_reserve_of_an_article_that_stands_twice(env):
    """Две строки одного артикула, ГРН на обе: обновление из того же расчёта резерв не снимает (раньше — молча), а у
    строк, которых в расчёте больше нет, снятый ГРН называет ответ."""
    client, engine = env

    def refresh(*per):
        sheets = calc_sheets()
        sheets["СПЯ"] = grid([
            sheets["СПЯ"][0], *(["КБ1", ART, "Разъём", "Корпус Molex", value, "Склад"] for value in per)])
        app.state.kitset_sheets_reader = FakeSheets(sheets)
        answer = client.post("/api/techcards/kitsets/load", json={"url": CALC, "number": PROJECT})
        assert answer.status_code == 200, answer.text
        return answer.json()["res"]["notes"]

    refresh("2", "3")
    assert refresh("2", "3") == []
    housing = lot("FRX.26.0000001", "100")
    put(housing)
    picked = client.put(f"/api/techcards/kitsets/{PROJECT}/lines", json={"edits": [
        {"index": "КБ1", "art": ART, "pos": 0, "lot": binding(housing)}]})
    assert picked.status_code == 200, picked.text
    assert [row.quantity for row in reserves(engine)] == [Decimal("50")]

    assert refresh("2", "3") == []
    assert [row.quantity for row in reserves(engine)] == [Decimal("50")]
    said = refresh("7", "2", "3")  # строк стало три: ГРН ни на какую из них не переходит, резерв снят и назван
    assert said == [
        f"КБ1, артикул {ART}: в расчёте изменилось число строк — значения взяты из расчёта. Было: «Корпус Molex» на 1 шт 2; "
        "ГРН FRX.26.0000001 снят с «Корпус Molex»; «Корпус Molex» на 1 шт 3; ГРН FRX.26.0000001 снят с «Корпус Molex». "
        "Проверьте и задайте заново."]
    assert reserves(engine) == [] and stored(housing).reserved == 0
    card = client.get(f"/api/techcards/kitsets/{PROJECT}").json()["assemblies"][0]["components"]
    assert [(row["per"], row["lot"], row["reserve"]) for row in card] == [("7", None, None), ("2", None, None), ("3", None, None)]
    with Session(engine) as session:  # экран закрыли — снятый ГРН находится в журнале
        loaded = [row.details for row in session.scalars(select(AuditEventRow).where(
            AuditEventRow.event_type == "techcards.kitset_loaded").order_by(AuditEventRow.occurred_at))]
    assert [details["notes"] for details in loaded if "notes" in details][-1] == said[0]
    assert_clean(engine)


def test_refresh_does_not_backfill_bindings_without_a_reserve(env):
    client, engine = env
    item = lot("FRX.26.0000001", "100")
    put(item)
    save(client, item)
    with app.state.fulfillment_uow_factory() as uow:  # a binding from before T1: the ГРН without a reserve
        for reserve in kitset_reserve.reserves_by_row(PROJECT, app.state.fulfillment_uow_factory)[("КБ1", ART)]:
            uow.kit_reserves.add(reserve.release(datetime(2026, 10, 6, 9, 0)))
        uow.warehouse.add(uow.warehouse.get(item.id).release_reserve(Decimal("20")))
        uow.commit()

    assert client.post("/api/techcards/kitsets/load", json={"url": CALC, "number": PROJECT}).status_code == 200

    assert reserves(engine) == [] and stored(item).reserved == Decimal("0")
    assert component(client)["lot"]["grn"] == item.grn


def test_deleted_project_releases_its_reserves(env):
    client, engine = env
    item = lot("FRX.26.0000001", "100")
    put(item)
    save(client, item)
    assert stored(item).reserved == Decimal("20")

    deleted = client.delete(f"/api/techcards/kitsets/{PROJECT}")

    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["res"]["reserve_error"] == ""
    assert reserves(engine) == [] and stored(item).reserved == Decimal("0")
    assert_clean(engine)


def test_issue_takes_the_reserve_over_without_counting_twice(env):
    client, engine = env
    item = lot("FRX.26.0000001", "15")
    put(item)
    save(client, item)
    assert stored(item).reserved == Decimal("15")

    issued = client.post(f"/api/techcards/kitsets/{PROJECT}/issue", json={"deadline": "2026-10-20", "indexes": ["КБ1", "КБ2"]})

    assert issued.status_code == 200, issued.text
    assert issued.json()["reserve_error"] == ""
    assert reserves(engine) == []
    [taken] = reserves(engine, active_only=False)
    assert (taken.consumed, taken.consumed_by.startswith("REQ.")) == (Decimal("15"), True)
    with Session(engine) as session:
        kit_held = session.scalar(
            select(func.coalesce(func.sum(FulfillmentLineRow.reserved), 0)).where(FulfillmentLineRow.lot_id == item.id)
        )
    assert Decimal(str(kit_held)) == Decimal("15")
    assert (stored(item).reserved, stored(item).available) == (Decimal("15"), Decimal("0"))  # РЕЗЕРВ stays the same

    # the КБ is in kitting now: a later edit of its row does not hold the goods a second time
    assert save(client, item, per="3").status_code == 200
    assert reserves(engine) == [] and stored(item).reserved == Decimal("15")
    assert_clean(engine)


class _Store:
    def __init__(self, items=()):
        self.items = {item.id: item for item in items}

    def get(self, item_id):
        return self.items.get(item_id)

    def add(self, item):
        self.items[item.id] = item

    def active_on_lots(self, lot_ids):
        return [item for item in self.items.values() if item.lot_id in lot_ids and item.quantity > 0]

    def for_project(self, project):
        return [item for item in self.items.values() if item.project == project]


class _Audit:
    def add(self, item):
        pass


class _Uow:
    def __init__(self, lots, covers=()):
        self.warehouse, self.kit_reserves, self.stock_covers = _Store(lots), _Store(), _Store(covers)
        self.audit = _Audit()


def test_hold_leaves_out_what_the_projects_stock_cover_already_holds():
    """The kit takes the project's «Со склада» cover first: the techcard reserve holds only the rest of the need."""
    item = lot("FRX.26.0000001", "40").reserve(Decimal("12"))
    cover = StockCover(
        id=UUID("60000000-0000-0000-0000-000000000001"), line_id=UUID("60000000-0000-0000-0000-000000000002"),
        legacy_id="SM-1", project_reference=PROJECT, lot_id=item.id, warehouse=item.warehouse, grn=item.grn,
        package="", storage_location="1F4", unit="шт", quantity=Decimal("12"),
        created_at=datetime(2026, 10, 6, 9, 0), created_by="Снабженец",
    )
    uow = _Uow([item], [cover])
    command = HoldKitReserveCommand(
        project=PROJECT, item_index="КБ1", article=ART, lot_id=item.id, quantity=Decimal("20"), unit="шт",
        actor=Actor(name="Технолог", department="Производство"), now=datetime(2026, 10, 6, 10, 0),
    )

    held = hold_kit_reserve(command, uow)

    assert held.quantity == Decimal("8")  # 20 needed − 12 under the cover
    assert uow.warehouse.get(item.id).reserved == Decimal("20")
    other = hold_kit_reserve(replace(command, project="709К.1"), uow)
    assert other.quantity == Decimal("20")  # another project's need: the cover is not its own
    assert uow.warehouse.get(item.id).reserved == Decimal("40")


def test_a_tolling_row_never_wants_a_reserve_even_with_a_bound_grn():
    from app.modules.techcards.kitsets import KitAssembly, KitComponent, KitLot, Kitset

    lot = KitLot(lot_id=None, warehouse="ЦАР", grn="ГРН-1")
    kitset = Kitset(
        project="800К.1", customer="АО «Новый»", calc_source="partner:800К.1",
        assemblies=(KitAssembly("КБ1", "Жгут", Decimal("10"), (
            KitComponent("P", "Провод", per_unit=Decimal("2"), lot=lot),
            KitComponent("Q", "Провод", per_unit=Decimal("1"), lot=lot, tolling=True),
        )),),
        updated_at=datetime(2026, 12, 4), updated_by="ERP партнёра", created_at=datetime(2026, 12, 4),
    )
    assert list(kitset_reserve.row_wants(kitset)) == [kitset_reserve.row_key("КБ1", "P")]


def _marked_card(*components):
    from app.modules.techcards.kitsets import KitAssembly, Kitset

    return Kitset(
        project="820К.1", customer="АО «Новый»", calc_source="", assemblies=(
            KitAssembly("КБ1", "Жгут", Decimal("10"), tuple(components)),
        ), updated_at=datetime(2026, 12, 22), updated_by="Т", created_at=datetime(2026, 12, 22),
    )


def test_a_printed_mark_wants_a_reserve_only_with_a_grn_bound_to_it():
    from app.modules.techcards.kitsets import KitComponent, KitLot

    wire = KitComponent("P", "Провод", per_unit=Decimal("2"))
    mark = KitComponent("Маркировка 2/1мм", "ТУТ", per_unit=Decimal("4"))
    bound = replace(mark, article="Маркировка кабеля", lot=KitLot(None, "ЦАР", "ГРН-1"))

    wants = kitset_reserve.row_wants(_marked_card(wire, mark, bound))

    assert list(wants) == [kitset_reserve.row_key("КБ1", "P"), kitset_reserve.row_key("КБ1", "Маркировка кабеля")]


def test_marks_left_in_an_old_kit_request_are_named_apart_from_old_quantities():
    from app.modules.fulfillment.domain import FulfillmentLine, FulfillmentRequest
    from app.modules.techcards.kitsets import KitComponent

    card = _marked_card(
        KitComponent("P", "Разъём", name="P", per_unit=Decimal("2")),
        KitComponent("Маркировка 2/1мм", "ТУТ", name="Маркировка 2/1мм", per_unit=Decimal("4")),
    )

    def request(need: str, *marks: FulfillmentLine):
        return FulfillmentRequest.create(
            number="REQ.26.0000001", source_idempotency_key="k", source_fingerprint="f",
            created_at=datetime(2026, 12, 22), requester="Т", purpose="820К.1 · КБ1 · Жгут", deadline=datetime(2026, 12, 30).date(),
            lines=(FulfillmentLine.create(article="P", name="P", unit="шт", requirement=Decimal(need)), *marks),
        )

    mark = FulfillmentLine.create(article="Маркировка 2/1мм", name="Маркировка 2/1мм", unit="шт", requirement=Decimal("40"))
    named = {"index": "КБ1", "no": "REQ.26.0000001", "status": "Новая"}
    # A waiting mark keeps the kit from «Укомплектован»: the card offers the recount that drops it.
    assert kitset_reserve.open_stale_kits(card, [request("20", mark)]) == [{**named, "marks": 1, "old_quantities": False}]
    assert kitset_reserve.open_stale_kits(card, [request("20", mark.mark_off_book())]) == []
    assert kitset_reserve.open_stale_kits(card, [request("30", mark)]) == [{**named, "marks": 1, "old_quantities": True}]
    assert kitset_reserve.open_stale_kits(card, [request("30", mark.mark_off_book())]) == [named]
    other = replace(mark, article="ТУТ 2/1", name="ТУТ 2/1")
    assert kitset_reserve.open_stale_kits(card, [request("20", other)]) == [named]


def test_a_kit_of_waiting_marks_only_is_to_be_cancelled_not_recounted():
    from app.modules.fulfillment.domain import FulfillmentLine, FulfillmentRequest
    from app.modules.techcards.kitsets import KitComponent

    mark = KitComponent("Маркировка 2/1мм", "ТУТ", name="Маркировка 2/1мм", per_unit=Decimal("4"))
    request = FulfillmentRequest.create(
        number="REQ.26.0000001", source_idempotency_key="k", source_fingerprint="f", created_at=datetime(2026, 12, 22),
        requester="Т", purpose="820К.1 · КБ1 · Жгут", deadline=datetime(2026, 12, 30).date(),
        lines=(FulfillmentLine.create(article=mark.article, name=mark.name, unit="шт", requirement=Decimal("40")),),
    )
    (only,) = kitset_reserve.open_stale_kits(_marked_card(mark), [request])
    assert (only["marks"], only["only_marks"]) == (1, True)
    # The composition has something to pick: a recount puts it in and drops the mark.
    (more,) = kitset_reserve.open_stale_kits(_marked_card(mark, KitComponent("P", "Разъём", per_unit=Decimal("2"))), [request])
    assert more["marks"] == 1 and "only_marks" not in more


def test_the_card_names_the_printed_mark_rows_and_no_others(env):
    from app.modules.techcards.kitsets import KitComponent, KitLot

    client, _ = env
    bound = lot("FRX.26.0000001", "15")
    put(bound)
    with app.state.techcards_uow_factory() as uow:
        card = uow.kitsets.get(PROJECT)
        first, *rest = card.assemblies
        rows = (
            KitComponent("Маркировка 2/1мм", name="Маркировка 2/1мм", type="ТУТ", per_unit=Decimal("4")),
            KitComponent("Маркировка кабеля", name="Маркировка кабеля", per_unit=Decimal("1"),
                         lot=KitLot(bound.id, bound.warehouse, bound.grn)),
            KitComponent("TAG-01", name="Маркировка жгута", type="Маркировка", per_unit=Decimal("2")),
        )
        uow.kitsets.save(replace(card, assemblies=(replace(first, components=first.components + rows), *rest)))
        uow.commit()

    flags = {art: component(client, art)["printer_mark"] for art in (ART, *(row.article for row in rows))}

    assert flags == {ART: False, "Маркировка 2/1мм": True, "Маркировка кабеля": False, "TAG-01": False}
