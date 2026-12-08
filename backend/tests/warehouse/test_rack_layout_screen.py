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
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(name="Кладовщик", department="Склад"), email="keeper@example.test",
        roles=frozenset({"receiver"}), permissions={"warehouse": "edit"},
    )
    app.dependency_overrides[moscow_now] = lambda: NOW
    yield TestClient(app), sessions
    set_rack_layout_loader(None)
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
