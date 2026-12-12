"""Набор по скану ГРН на доске комплектов: партия → ждущая позиция проекта с тем же артикулом, КБ по порядку, резерв
через `bind_project_lots`; нехватка, отказ, кириллица/латиница, поиск по хвосту и отмена одной транзакцией."""

from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.fulfillment.application import ConcurrentFulfillmentUpdate
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentUnitOfWork
from app.modules.fulfillment.pick_scan import PickScanRefused, UndoPickCommand, undo_pick
from app.modules.warehouse.domain import StockLot
from app.shared.clock import moscow_now
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import create_schema
from app.workflows.kit_pick_scan import pick_scan
from tests.factories import Actor

NOW = datetime(2026, 12, 8, 10, 0)
KEEPER = Actor(name="Кладовщик", department="Склад")
PROJECT = "728К.2"
ARTICLE = "SHF-001T-0.8BS"


@pytest.fixture()
def env():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    factory = lambda: SqlAlchemyFulfillmentUnitOfWork(sessions)
    app.state.fulfillment_uow_factory = factory
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=KEEPER, email="receiver@example.test", roles=frozenset({"receiver"}),
        permissions={"fulfillment": "edit", "handout": "edit"},
    )
    app.dependency_overrides[moscow_now] = lambda: NOW
    yield TestClient(app), factory
    app.dependency_overrides.pop(authenticated_principal, None)
    app.dependency_overrides.pop(moscow_now, None)
    del app.state.fulfillment_uow_factory
    engine.dispose()


def lot(factory, grn: str, quantity: str, *, article: str = ARTICLE, package: str = "") -> StockLot:
    item = StockLot.create(
        warehouse="ЦАР", grn=grn, package=package, name="Контакт", item_type="Комплектующие", purpose="Склад",
        unit="шт", quantity=Decimal(quantity), storage_location="1F4", source_receiving_ids=(f"r-{grn}-{package}",),
        article=article,
    )
    with factory() as uow:
        uow.warehouse.add(item)
        uow.commit()
    return item


def kit(client, kb: str, need: str, *, article: str = ARTICLE) -> dict:
    response = client.post("/api/issues", headers={"Idempotency-Key": f"t-{uuid4()}"}, json={
        "purpose": f"{PROJECT} · {kb} · Жгут", "deadline": "2026-12-20",
        "lines": [{"article": article, "name": "Контакт", "unit": "шт", "requirement": need}],
    })
    assert response.status_code == 200, response.text
    return response.json()["request"]


def lines_of(factory, request_id):
    with factory() as uow:
        return uow.fulfillment.get(UUID(str(request_id))).lines


def reserved_on(factory, lot_id) -> Decimal:
    with factory() as uow:
        return uow.warehouse.get(lot_id).reserved


def test_scan_reserves_the_waiting_position_kb_in_order(env):
    client, factory = env
    second, first = kit(client, "КБ2", "20"), kit(client, "КБ1", "30")
    item = lot(factory, "FRX.26.0000001", "100")

    result = pick_scan(PROJECT, "FRX.26.0000001", KEEPER, NOW, factory)

    assert result.lot_id == item.id and result.article == ARTICLE
    assert (result.kb, str(result.request_id)) == ("КБ1", first["id"])
    assert [binding.kb for binding in result.bindings] == ["КБ1", "КБ2"]
    assert (result.reserved, result.remaining, result.waiting_kb) == (Decimal("50"), Decimal("0"), "")
    assert result.message == "FRX.26.0000001 → 728К.2 КБ1, КБ2: 50 шт"
    assert reserved_on(factory, item.id) == Decimal("50")
    assert [line.reserved for line in lines_of(factory, second["id"])] == [Decimal("20")]


def test_short_lot_reserves_what_it_has_and_says_what_still_waits(env):
    client, factory = env
    kit(client, "КБ5", "22")
    kit(client, "КБ1", "30")
    item = lot(factory, "FRX.26.0000002", "40")

    result = pick_scan(PROJECT, "FRX.26.0000002", KEEPER, NOW, factory)

    assert (result.reserved, result.remaining) == (Decimal("40"), Decimal("12"))
    assert (result.waiting_kb, result.waiting_kb_need, result.unit) == ("КБ5", Decimal("12"), "шт")
    assert result.message == "FRX.26.0000002 → 728К.2 КБ1, КБ5: 40 шт; КБ5 ждёт ещё 12"
    assert reserved_on(factory, item.id) == Decimal("40")


def test_short_lot_names_the_project_total_when_several_kb_wait(env):
    client, factory = env
    for kb in ("КБ1", "КБ2", "КБ3"):
        kit(client, kb, "10")
    lot(factory, "FRX.26.0000009", "5")

    result = pick_scan(PROJECT, "FRX.26.0000009", KEEPER, NOW, factory)

    assert (result.waiting_kb, result.waiting_kb_need, result.remaining) == ("КБ1", Decimal("5"), Decimal("25"))
    assert result.message == "FRX.26.0000009 → 728К.2 КБ1: 5 шт; КБ1 ждёт ещё 5, всего не хватает 25"


def test_scan_without_a_waiting_position_is_refused_with_manual_pick(env):
    client, factory = env
    request = kit(client, "КБ1", "10")
    item = lot(factory, "FRX.26.0000003", "10", article="OTHER-77")

    with pytest.raises(PickScanRefused, match="нет ждущей позиции с этим артикулом — подберите позицию вручную"):
        pick_scan(PROJECT, "FRX.26.0000003", KEEPER, NOW, factory)

    assert reserved_on(factory, item.id) == Decimal("0")
    assert [line.reserved for line in lines_of(factory, request["id"])] == [Decimal("0")]


def test_second_scan_of_a_picked_position_says_it_is_picked(env):
    client, factory = env
    kit(client, "КБ1", "10")
    lot(factory, "FRX.26.0000004", "50")
    pick_scan(PROJECT, "FRX.26.0000004", KEEPER, NOW, factory)

    with pytest.raises(PickScanRefused, match="уже набрана"):
        pick_scan(PROJECT, "FRX.26.0000004", KEEPER, NOW, factory)


@pytest.mark.parametrize("code", [
    "FRX.26.0000005",  # as printed
    "frх.26.0000005",  # lower case, Cyrillic «х»
    "АКЧю26ю0000005",  # the scanner typed on the Russian layout
])
def test_latin_cyrillic_and_russian_layout_scans_find_the_lot(env, code):
    client, factory = env
    kit(client, "КБ1", "10")
    item = lot(factory, "FRX.26.0000005", "10")

    assert pick_scan(PROJECT, code, KEEPER, NOW, factory).lot_id == item.id


def test_tail_match_finds_a_lot_stored_with_a_cyrillic_prefix(env):
    client, factory = env
    kit(client, "КБ1", "10")
    item = lot(factory, "FRХ.26.0000006", "10")  # stored with a Cyrillic «Х»

    result = pick_scan(PROJECT, "FRX.26.0000006", KEEPER, NOW, factory)

    assert result.lot_id == item.id and result.reserved == Decimal("10")


def test_grn_with_several_packages_needs_the_package_label(env):
    client, factory = env
    kit(client, "КБ1", "10")
    lot(factory, "FRX.26.0000007", "5", package="1")
    second = lot(factory, "FRX.26.0000007", "5", package="2")

    with pytest.raises(PickScanRefused, match="несколько пакетов"):
        pick_scan(PROJECT, "FRX.26.0000007", KEEPER, NOW, factory)
    result = pick_scan(PROJECT, "FRX.26.0000007 2", KEEPER, NOW, factory)

    assert result.lot_id == second.id and result.remaining == Decimal("5")
    assert result.message.startswith("FRX.26.0000007 2 → 728К.2 КБ1")


@pytest.mark.parametrize(("code", "text"), [
    ("12C7B", "не этикетка ГРН"),
    ("FRX.26.0009999", "не найден на складе — подберите позицию вручную"),
])
def test_not_a_known_grn_is_refused(env, code, text):
    client, factory = env
    kit(client, "КБ1", "10")
    with pytest.raises(PickScanRefused, match=text):
        pick_scan(PROJECT, code, KEEPER, NOW, factory)


def test_undo_releases_every_binding_of_the_scan(env):
    client, factory = env
    first, second = kit(client, "КБ1", "30"), kit(client, "КБ2", "20")
    item = lot(factory, "FRX.26.0000008", "40")
    result = pick_scan(PROJECT, "FRX.26.0000008", KEEPER, NOW, factory)

    undone = undo_pick(UndoPickCommand(PROJECT, result.scan_id, result.versions, KEEPER, NOW), factory)

    assert {str(request.id) for request in undone} == {first["id"], second["id"]}
    assert reserved_on(factory, item.id) == Decimal("0")
    for request in (first, second):
        assert all(line.lot is None and line.reserved == 0 for line in lines_of(factory, request["id"]))


def test_undo_refuses_after_the_request_changed(env):
    client, factory = env
    kit(client, "КБ1", "10")
    lot(factory, "FRX.26.0000010", "10")
    result = pick_scan(PROJECT, "FRX.26.0000010", KEEPER, NOW, factory)
    stale = {request_id: version - 1 for request_id, version in result.versions.items()}

    with pytest.raises(ConcurrentFulfillmentUpdate):
        undo_pick(UndoPickCommand(PROJECT, result.scan_id, stale, KEEPER, NOW), factory)
