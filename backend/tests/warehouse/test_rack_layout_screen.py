"""«Раскладка» стеллажей с экрана склада (SUPPLYMAP portalStock05PlacesSave)."""

from datetime import datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.warehouse.domain import StockLot
from app.modules.warehouse.infrastructure import (
    SqlAlchemyRackLayoutStore, SqlAlchemyWarehouseUnitOfWork, WarehouseRackLayoutRow,
)
from app.shared.clock import moscow_now
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import create_schema
from app.shared.rack_layout_lock import set_saved_rack_layout_reader
from app.shared.warehouse_location import existing_storage_location, set_rack_layout_loader
from tests.factories import Actor

NOW = datetime(2026, 9, 29, 12, 0)


@pytest.fixture()
def client():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    store = SqlAlchemyRackLayoutStore(sessions)
    app.state.rack_layout_store = store
    app.state.warehouse_uow_factory = lambda: SqlAlchemyWarehouseUnitOfWork(sessions)
    set_rack_layout_loader(store.load)
    set_saved_rack_layout_reader(SqlAlchemyRackLayoutStore.read)  # as app/database.py does at start
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(name="Кладовщик", department="Склад"), email="keeper@example.test",
        roles=frozenset({"receiver"}), permissions={"warehouse": "edit"},
    )
    app.dependency_overrides[moscow_now] = lambda: NOW
    yield TestClient(app), sessions
    set_rack_layout_loader(None)
    set_saved_rack_layout_reader(None)
    app.dependency_overrides.pop(authenticated_principal, None)
    app.dependency_overrides.pop(moscow_now, None)
    del app.state.rack_layout_store
    del app.state.warehouse_uow_factory
    engine.dispose()


def test_default_layout_until_saved_then_the_saved_one_checks_places(client):
    http, _ = client
    assert http.get("/api/stock/rack-layout").json()["layout"] == {"racks": 32, "shelves": 26, "perRack": {}}

    saved = http.put("/api/stock/rack-layout", json={"racks": 5, "shelves": 7, "perRack": {"2": 3, "4": 7}})

    assert saved.status_code == 200, saved.text
    assert saved.json()["message"] == "Стеллажей: 5, полок по умолчанию: 7, особых стеллажей: 1."
    assert saved.json()["layout"] == {"racks": 5, "shelves": 7, "perRack": {"2": 3}}
    assert http.get("/api/stock/rack-layout").json()["layout"]["racks"] == 5
    assert existing_storage_location("5G1") == "5G1"
    with pytest.raises(ValueError, match="Места 6A1 нет"):
        existing_storage_location("6A1")
    with pytest.raises(ValueError, match="Места 2D1 нет"):
        existing_storage_location("2D1")


def test_invalid_layout_is_refused_with_the_supplymap_text(client):
    http, _ = client
    assert http.put("/api/stock/rack-layout", json={"racks": 100, "shelves": 7}).json()["detail"] == "Стеллажей должно быть от 1 до 99."
    assert http.put("/api/stock/rack-layout", json={"racks": 5, "shelves": 7, "perRack": {"9": 3}}).json()["detail"] == "Стеллажа №9 нет (всего 5)."


def test_save_is_journaled(client):
    http, sessions = client
    http.put("/api/stock/rack-layout", json={"racks": 5, "shelves": 7})
    from app.modules.warehouse.journal import warehouse_journal

    with SqlAlchemyWarehouseUnitOfWork(sessions) as uow:
        page = warehouse_journal(uow, "раскладка")
    assert [row.event for row in page.rows] == ["Склад 0.5: раскладка стеллажей — Стеллажей: 5, полок по умолчанию: 7."]


def _put_lots(sessions, *placed):
    with SqlAlchemyWarehouseUnitOfWork(sessions) as uow:
        for grn, place, quantity in placed:
            lot = StockLot.create(
                warehouse="ЦАР", grn=grn, package="", name="Позиция", item_type="Комплектующие", purpose="Склад",
                unit="шт", quantity=Decimal("5"), storage_location=place, source_receiving_ids=(f"r-{grn}",),
            )
            uow.warehouse.add(lot.write_off(Decimal("5")) if quantity == "0" else lot)
        uow.commit()


def test_a_layout_that_drops_places_with_lots_is_refused_with_the_lots(client):
    """STK-03: 2 racks × 2 shelves while lots lie on 4A1 and 2C3 — refused, the layout stays as it was."""
    http, sessions = client
    _put_lots(sessions, ("PPM.26.000009", "4A1", "5"), ("PPM.26.000003", "2C3", "5"), ("PPM.26.000001", "1A1", "5"),
              ("PPM.26.000007", "5A1", "0"))

    refused = http.put("/api/stock/rack-layout", json={"racks": 2, "shelves": 2})

    assert refused.status_code == 422
    assert refused.json()["detail"] == (
        "На стеллажах и полках, которых не будет в новой раскладке, лежат 2 партии: "
        "PPM.26.000003 — 2C3 (ЦАР); PPM.26.000009 — 4A1 (ЦАР). Сначала переместите их.")
    assert http.get("/api/stock/rack-layout").json()["layout"] == {"racks": 32, "shelves": 26, "perRack": {}}
    from app.modules.warehouse.journal import warehouse_journal

    with SqlAlchemyWarehouseUnitOfWork(sessions) as uow:
        assert not warehouse_journal(uow, "раскладка").rows


def test_a_layout_that_keeps_every_occupied_place_is_saved(client):
    http, sessions = client
    _put_lots(sessions, ("PPM.26.000009", "4A1", "5"), ("PPM.26.000007", "9Z1", "0"))

    shrunk = http.put("/api/stock/rack-layout", json={"racks": 4, "shelves": 1})
    grown = http.put("/api/stock/rack-layout", json={"racks": 40, "shelves": 26})

    assert shrunk.status_code == 200, shrunk.text
    assert grown.status_code == 200, grown.text
    assert http.get("/api/stock/rack-layout").json()["layout"] == {"racks": 40, "shelves": 26, "perRack": {}}


def test_a_lot_placed_after_the_lock_is_seen_by_the_same_transaction_and_refused(client, monkeypatch):
    """The check reads the lots after taking the layout lock and the save runs in that same transaction: a lot that
    lands on a removed place before the read (here: right inside the lock) refuses the layout; nothing is saved."""
    http, sessions = client
    from app.modules.warehouse import rack_layout_save

    real_lock = rack_layout_save.lock_rack_layout

    def lock_then_a_receipt_lands(session):
        row = real_lock(session)
        _put_lots(sessions, ("PPM.26.000009", "4A1", "5"))
        return row

    monkeypatch.setattr(rack_layout_save, "lock_rack_layout", lock_then_a_receipt_lands)

    refused = http.put("/api/stock/rack-layout", json={"racks": 2, "shelves": 2})

    assert refused.status_code == 422
    assert "PPM.26.000009 — 4A1 (ЦАР)" in refused.json()["detail"]
    assert http.get("/api/stock/rack-layout").json()["layout"] == {"racks": 32, "shelves": 26, "perRack": {}}
    from app.modules.warehouse.journal import warehouse_journal

    with SqlAlchemyWarehouseUnitOfWork(sessions) as uow:
        assert not warehouse_journal(uow, "раскладка").rows


def test_the_layout_and_its_journal_line_are_written_together(client):
    http, sessions = client
    http.put("/api/stock/rack-layout", json={"racks": 5, "shelves": 7})
    with sessions() as session:
        row = session.get(WarehouseRackLayoutRow, 1)
        assert (row.racks, row.shelves, row.updated_by, row.updated_at) == (5, 7, "Кладовщик", NOW)


def _receiving_line(sessions, grn, place, *, status="Принято", emitted=False):
    from uuid import uuid4

    from app.modules.receiving.infrastructure import ReceivingLineRow

    with sessions() as session:
        session.add(ReceivingLineRow(
            id=uuid4(), source_event_id=uuid4(), source_idempotency_key=f"test:{grn}", procurement_line_id=uuid4(),
            legacy_id=f"ПР-{grn[-2:]}", status=status, version=1, created_at=NOW, warehouse="ЦАР", article="A-1",
            series="", name="Позиция", item_type="Соединитель", purpose="Склад", goal="", source_link="", supplier="",
            ordered_quantity=Decimal("5"), unit="шт", quality_document_required=False, nonconformities=[],
            backorder_quantity=Decimal("0"), package="", warehouse_event_emitted=emitted, grn=grn,
            storage_location=place,
        ))
        session.commit()


def test_a_receiving_line_placed_on_a_removed_place_refuses_the_layout(client):
    """A «Приёмка» line given a place but not on stock yet (e.g. waiting for the ВК release) would be refused as a
    missing place when handed over: the layout keeps it. Lines on stock already, or without a live place, do not."""
    http, sessions = client
    _receiving_line(sessions, "PPM.26.000020", "4A2")
    _receiving_line(sessions, "PPM.26.000021", "4A3", emitted=True)  # on stock: its lot is checked instead
    _receiving_line(sessions, "PPM.26.000022", "4A4", status="Карантин")  # not going to stock with that place

    refused = http.put("/api/stock/rack-layout", json={"racks": 2, "shelves": 2})

    assert refused.status_code == 422
    assert refused.json()["detail"] == (
        "Строк «Приёмки» с местом там, ещё не переданных на склад: 1 — PPM.26.000020 — 4A2 (ЦАР). "
        "Сначала смените им место в «Приёмке».")
    assert http.get("/api/stock/rack-layout").json()["layout"]["racks"] == 32
    assert http.put("/api/stock/rack-layout", json={"racks": 4, "shelves": 1}).status_code == 200


class _Session:
    """A PostgreSQL-looking session that records what it runs; no layout saved."""

    def __init__(self, dialect="postgresql"):
        self.dialect, self.sql = dialect, []

    def get_bind(self):
        from types import SimpleNamespace

        return SimpleNamespace(dialect=SimpleNamespace(name=self.dialect))

    def execute(self, statement, params=None):
        from types import SimpleNamespace

        self.sql.append((str(statement), params))
        return SimpleNamespace(first=lambda: None)


def test_a_place_writer_takes_the_layout_lock_shared():
    """Place writers hold `pg_advisory_xact_lock_shared` on the key the layout save takes exclusively, then read the
    layout in their own transaction (SQLite: the read only — see the tests below)."""
    from types import SimpleNamespace

    from app.modules.warehouse import rack_layout_save

    session = _Session()
    set_saved_rack_layout_reader(lambda _session: None)  # the warehouse registers it at start; PostgreSQL insists on it
    try:
        with rack_layout_save.rack_layout_held(SimpleNamespace(session=session)), \
                rack_layout_save.rack_layout_held(SimpleNamespace()):  # a test double: nothing to lock or read
            pass
    finally:
        set_saved_rack_layout_reader(None)

    assert session.sql[0] == ("SELECT pg_advisory_xact_lock_shared(:key)", {"key": rack_layout_save.RACK_LAYOUT_LOCK_KEY})



def test_the_place_is_checked_against_the_layout_read_in_the_writers_transaction(client):
    """ST-1c: a stale process cache (another thread without the lock re-filled it with the old layout) does not count:
    under the lock the writer reads the layout with its own session, and that layout decides every place check."""
    http, sessions = client
    _put_lots(sessions, ("FRX.26.0000001", "1A1", "5"))
    assert existing_storage_location("4A2") == "4A2"  # the cache now holds the default 32 × 26 layout
    with sessions() as session:  # a save committed by another process: this process's cache is not told
        session.add(WarehouseRackLayoutRow(id=1, racks=2, shelves=2, per_rack={}, updated_at=NOW, updated_by="Другой"))
        session.commit()
    assert existing_storage_location("4A2") == "4A2"  # still the stale cache
    [lot] = http.get("/api/stock").json()["lots"]

    moved = http.post(f"/api/stock/batches/{lot['id']}/move", json={"version": lot["version"], "storage_location": "4A2"})

    assert moved.status_code == 422
    assert moved.json()["detail"] == "Места 4A2 нет: проверь номер стеллажа и полку."
    assert http.post(f"/api/stock/batches/{lot['id']}/move",
                     json={"version": lot["version"], "storage_location": "2B1"}).status_code == 200


def test_a_handed_over_line_still_in_the_outbox_refuses_the_layout(client):
    """ST-1c: a «Приёмка» line handed over whose `warehouse.received` message is not processed yet has no lot and no
    open line — its place, in the message, is kept too; a dead-lettered message is not."""
    from datetime import datetime as moment
    from uuid import uuid4

    from app.shared.persistence import OutboxMessageRow

    http, sessions = client
    with sessions() as session:
        for grn, place, dead in (("PPM.26.000030", "4A2", None), ("PPM.26.000031", "5A1", moment(2026, 9, 29, 11, 0))):
            session.add(OutboxMessageRow(
                id=uuid4(), topic="warehouse.received", idempotency_key=f"receiving:{grn}", created_at=NOW,
                payload={"grn": grn, "package": "", "warehouse": "ЦАР",
                         "storage_location": place}, attempt_count=0, dead_lettered_at=dead))
        session.commit()

    refused = http.put("/api/stock/rack-layout", json={"racks": 2, "shelves": 2})

    assert refused.status_code == 422
    assert refused.json()["detail"] == (
        "Переданных на склад, но ещё не оприходованных партий с местом там: 1 — PPM.26.000030 — 4A2 (ЦАР). "
        "Сохраните раскладку, когда они появятся на складе.")
    assert http.put("/api/stock/rack-layout", json={"racks": 4, "shelves": 1}).status_code == 200


def test_every_place_writer_takes_the_shared_lock_before_it_checks_a_place(client, monkeypatch):
    """move_lot, correct_lot_location, edit_lot_row (place only), move_location and the quick entry / «Приход на
    склад» (place_manual_lots) lock before the place is read against the layout."""
    http, sessions = client
    from app.modules.warehouse import application

    from contextlib import contextmanager

    calls = []

    @contextmanager
    def held(uow, enabled=True):
        if enabled:
            calls.append(type(uow).__name__)
        yield

    monkeypatch.setattr(application, "rack_layout_held", held)
    _put_lots(sessions, ("FRX.26.0000001", "1A1", "5"), ("FRX.26.0000002", "1B1", "5"))
    lots = {lot["grn"]: lot for lot in http.get("/api/stock").json()["lots"]}
    first, second = lots["FRX.26.0000001"], lots["FRX.26.0000002"]

    assert http.post(f"/api/stock/batches/{first['id']}/move", json={"version": first["version"], "storage_location": "1A2"}).status_code == 200
    assert http.put(f"/api/stock/batches/{second['id']}/location", json={"version": second["version"], "storage_location": "1B2"}).status_code == 200
    second_version = second["version"] + 1
    assert http.put(f"/api/stock/batches/{second['id']}/row", json={"version": second_version, "name": "Другое"}).status_code == 200
    assert len(calls) == 2  # a row edit without a place takes no lock
    assert http.put(f"/api/stock/batches/{second['id']}/row", json={"version": second_version + 1, "storage_location": "1B3"}).status_code == 200
    assert http.post("/api/stock/locations/move", json={"warehouse": "ЦАР", "source_location": "1A2", "target_location": "1A4"}).status_code == 200
    assert len(calls) == 4
    entered = http.post("/api/stock/batches", json={"operation_id": "7d0a5a11-0000-4000-8000-0000000000aa", "items": [{
        "grn_category": "PPM", "warehouse": "ЦАР", "article": "A-1", "name": "Разъём", "item_type": "Соединитель",
        "quantity": "1", "unit": "шт", "storage_location": "1A5"}]})
    assert entered.status_code == 200, entered.text
    assert len(calls) == 6  # add_manual_stock before the rows, place_manual_lots before it writes


def _received_message(sessions, grn, place):
    from uuid import uuid4

    from app.modules.warehouse.application import OutboxMessage

    with SqlAlchemyWarehouseUnitOfWork(sessions) as uow:
        uow.outbox.add(OutboxMessage(id=uuid4(), topic="warehouse.received", idempotency_key=f"receiving:{grn}",
                                     created_at=NOW, payload={
            "warehouse": "ЦАР", "grn": grn, "package": "", "name": "Позиция", "item_type": "Соединитель",
            "purpose": "Склад", "unit": "шт", "quantity": "5", "storage_location": place,
            "receiving_line_id": str(uuid4())}))
        uow.commit()


def test_a_delivery_turned_into_a_lot_between_the_saves_reads_is_still_seen(client, monkeypatch):
    """ST-1c review: the save reads «Приёмка» lines, then the outbox, then the lots. The outbox handler puts the lot on
    stock and publishes its message right before the save reads the outbox: the message is gone, the lot is read after
    it — refused, not lost between the lists."""
    from app.modules.warehouse import rack_layout_save
    from app.modules.warehouse.application import dispatch_next_warehouse_received

    http, sessions = client
    _received_message(sessions, "PPM.26.000040", "5C1")
    real_pending = rack_layout_save.pending_arrivals

    def handler_commits_first(session):
        assert dispatch_next_warehouse_received(NOW, SqlAlchemyWarehouseUnitOfWork(sessions)).storage_location == "5C1"
        return real_pending(session)

    monkeypatch.setattr(rack_layout_save, "pending_arrivals", handler_commits_first)

    refused = http.put("/api/stock/rack-layout", json={"racks": 4, "shelves": 26})

    assert refused.status_code == 422
    assert "PPM.26.000040 — 5C1 (ЦАР)" in refused.json()["detail"]
    assert http.get("/api/stock/rack-layout").json()["layout"]["racks"] == 32


def test_the_outbox_handler_checks_the_place_by_the_layout_read_in_its_own_transaction(client):
    """The handler holds the shared lock and reads the layout with its session: a layout saved elsewhere a moment
    ago (this process still caches 32 × 26) refuses a place it removed instead of creating a lot on it."""
    from app.modules.warehouse.application import PoisonWarehouseMessage, dispatch_next_warehouse_received

    _, sessions = client
    assert existing_storage_location("5C1") == "5C1"  # the cache: the default layout
    with sessions() as session:
        session.add(WarehouseRackLayoutRow(id=1, racks=4, shelves=26, per_rack={}, updated_at=NOW, updated_by="Другой"))
        session.commit()
    _received_message(sessions, "PPM.26.000041", "5C1")

    with pytest.raises(PoisonWarehouseMessage, match="Места 5C1 нет"):
        dispatch_next_warehouse_received(NOW, SqlAlchemyWarehouseUnitOfWork(sessions))


def test_receiving_places_a_line_by_the_layout_read_in_its_own_transaction(client):
    """«Приёмка» (`_place_line`: place_receiving and the delivery acceptance with a place) takes the shared lock from
    app/shared and checks the place against the layout read with its own session, past a stale cache."""
    from types import SimpleNamespace

    from app.modules.receiving.application import _place_line
    from app.shared.rack_layout_lock import rack_layout_held

    _, sessions = client
    assert existing_storage_location("5C1") == "5C1"
    with sessions() as session:
        session.add(WarehouseRackLayoutRow(id=1, racks=4, shelves=26, per_rack={}, updated_at=NOW, updated_by="Другой"))
        session.commit()
    line = SimpleNamespace()
    line.place = lambda location: (existing_storage_location(location), line)[1]  # an unchanged line: nothing written

    with sessions() as session:
        uow = SimpleNamespace(session=session)
        with rack_layout_held(uow), pytest.raises(ValueError, match="Места 5C1 нет"):
            _place_line(line, "5C1", uow, None, NOW)
        with rack_layout_held(uow):
            assert _place_line(line, "4C1", uow, None, NOW) is line


def test_the_shared_lock_reads_the_layout_by_the_reader_the_warehouse_registered(client):
    """ST-1d: app/shared knows no warehouse table — the layout in force comes from the registered reader."""
    from types import SimpleNamespace

    from app.shared.rack_layout_lock import rack_layout_held
    from app.shared.warehouse_location import RackLayout, current_rack_layout

    _, sessions = client
    seen = []

    def reader(session):
        seen.append(session)
        return RackLayout(racks=3, shelves=4)

    set_saved_rack_layout_reader(reader)
    with sessions() as session, rack_layout_held(SimpleNamespace(session=session)):
        assert (current_rack_layout().racks, current_rack_layout().shelves) == (3, 4)
    assert seen == [session]
    set_saved_rack_layout_reader(None)
    with sessions() as session, rack_layout_held(SimpleNamespace(session=session)):
        assert current_rack_layout().racks == 32  # nothing registered: the cached / default layout


def test_a_refused_place_tells_how_to_recover_and_an_empty_queue_takes_no_lock(client, monkeypatch):
    """The dead-lettered delivery says what to do: put the place back in the layout, then «Повторить» (the
    handed-over line is closed for placement). Polling an empty outbox never takes the layout lock."""
    from app.modules.warehouse import application
    from app.modules.warehouse.application import PoisonWarehouseMessage, dispatch_next_warehouse_received
    from app.shared.persistence import OutboxMessageRow

    _, sessions = client
    taken = []
    real_held = application.rack_layout_held

    def held(uow, enabled=True):
        taken.append(True)
        return real_held(uow, enabled)

    monkeypatch.setattr(application, "rack_layout_held", held)
    assert dispatch_next_warehouse_received(NOW, SqlAlchemyWarehouseUnitOfWork(sessions)) is None
    assert taken == []
    with sessions() as session:
        session.add(WarehouseRackLayoutRow(id=1, racks=4, shelves=26, per_rack={}, updated_at=NOW, updated_by="Другой"))
        session.commit()
    _received_message(sessions, "PPM.26.000042", "5C1")

    with pytest.raises(PoisonWarehouseMessage):
        dispatch_next_warehouse_received(NOW, SqlAlchemyWarehouseUnitOfWork(sessions))

    assert taken == [True]
    with sessions() as session:
        [error] = [row.last_error for row in session.query(OutboxMessageRow)]
    assert error == ("Места 5C1 нет: проверь номер стеллажа и полку. Верните место в «Раскладку» склада и нажмите "
                     "«Повторить» в «Операциях».")


def test_receiving_takes_the_layout_lock_before_it_reads_the_line(monkeypatch):
    """One lock order everywhere: place_receiving holds the rack-layout lock before it touches the receiving line."""
    from contextlib import contextmanager
    from types import SimpleNamespace
    from uuid import uuid4

    from app.modules.receiving import application as receiving
    from app.modules.receiving.application import PlaceReceivingCommand, place_receiving

    order = []

    @contextmanager
    def held(uow, enabled=True):
        order.append("lock")
        yield

    class Uow:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        receiving = SimpleNamespace(get=lambda line_id: order.append("line"))

    monkeypatch.setattr(receiving, "rack_layout_held", held)
    with pytest.raises(KeyError):
        place_receiving(PlaceReceivingCommand(line_id=uuid4(), expected_version=1, storage_location="1A1",
                                              actor=None, now=NOW), Uow())
    assert order == ["lock", "line"]


def test_no_registered_reader_is_an_error_on_postgres_and_quiet_on_sqlite():
    from types import SimpleNamespace

    from app.shared.rack_layout_lock import saved_rack_layout

    set_saved_rack_layout_reader(None)
    postgres = SimpleNamespace(get_bind=lambda: SimpleNamespace(dialect=SimpleNamespace(name="postgresql")))
    with pytest.raises(RuntimeError, match="rack layout reader is not registered"):
        saved_rack_layout(postgres)
    sqlite = SimpleNamespace(get_bind=lambda: SimpleNamespace(dialect=SimpleNamespace(name="sqlite")))
    assert saved_rack_layout(sqlite) is None
