"""HTTP contract of «выдать на N шт» (owner 07.12.2026): the request fields, the server-side preview, the portion
behind the handout right with a 409 on a replayed version, and the over-report confirmation."""

from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.fulfillment import api as fulfillment_api
from app.modules.fulfillment.application import BindLotCommand, CreateFulfillmentCommand, bind_lot, create_fulfillment
from app.modules.fulfillment.domain import FulfillmentLine
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentUnitOfWork
from app.modules.warehouse.domain import StockLot
from app.modules.warehouse.infrastructure import WriteOffEntryRow
from app.shared.clock import moscow_now
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import create_schema
from tests.factories import Actor

# «Получил» (migration 0249): every handout names its receiver.
RECEIVED = {"received_by": {"name": "Мастер Иванов"}}

NOW = datetime(2026, 12, 7, 10, 0)
ACTOR = Actor(name="Кладовщик", department="Склад")
HANDOUT = {"fulfillment": "edit", "handout": "edit"}


def _principal(permissions: dict[str, str]) -> Principal:
    return Principal(actor=ACTOR, email="receiver@example.test", roles=frozenset({"receiver"}), permissions=permissions)


@pytest.fixture()
def shop():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    factory = lambda: SqlAlchemyFulfillmentUnitOfWork(sessions)  # noqa: E731
    app.state.fulfillment_uow_factory = factory
    app.dependency_overrides[authenticated_principal] = lambda: _principal(HANDOUT)
    app.dependency_overrides[moscow_now] = lambda: NOW
    lots = []
    with factory() as uow:
        for grn, quantity in (("FRX.26.0000001", "5"), ("FRX.26.0000002", "20")):
            lot = StockLot.create(
                warehouse="ЦАР", grn=grn, package="", name="Клемма", item_type="Комплектующие", purpose="Склад",
                unit="шт", quantity=Decimal(quantity), storage_location="1F4", source_receiving_ids=(f"r-{grn}",),
            )
            uow.warehouse.add(lot)
            lots.append(lot)
        uow.commit()
    request = create_fulfillment(CreateFulfillmentCommand(
        idempotency_key=str(uuid4()), purpose="715К.3 · КБ1 · Жгут", deadline=date(2026, 12, 20),
        lines=(FulfillmentLine.create(article="КД-1", name="Клемма", unit="шт", requirement=Decimal("12")),),
        actor=ACTOR, now=NOW, kb_quantity=4,
    ), factory())
    for lot in lots:
        waiting = next(line for line in request.lines if line.waiting)
        request = bind_lot(BindLotCommand(
            request_id=request.id, expected_version=request.version, line_id=waiting.id, lot_id=lot.id,
            actor=ACTOR, now=NOW,
        ), factory())
    yield TestClient(app), request, factory
    app.dependency_overrides.pop(authenticated_principal, None)
    app.dependency_overrides.pop(moscow_now, None)
    del app.state.fulfillment_uow_factory
    if hasattr(app.state, "kit_delivered_reader"):
        del app.state.kit_delivered_reader
    engine.dispose()


def _listed(client) -> dict:
    return next(item for item in client.get("/api/issues").json()["requests"])


def _writeoffs(factory) -> int:
    with factory() as uow:
        return len(uow.session.scalars(select(WriteOffEntryRow)).all())


def test_the_list_carries_the_kb_quantity_pieces_and_the_per_piece_norm(shop):
    client, _, _ = shop
    listed = _listed(client)
    assert (listed["kb_quantity"], listed["pieces_issued"], listed["pieces_waived"]) == (4, 0, 0)
    assert (listed["pieces_covered"], listed["pieces_left"]) == (4, 4)
    assert {line["norm"] for line in listed["lines"]} == {"3"}


def test_preview_then_portion_then_a_replay_is_409_and_posts_nothing(shop):
    client, request, factory = shop
    preview = client.get(f"/api/issues/{request.id}/portion-preview", params={"pieces": 2})
    assert preview.status_code == 200, preview.text
    assert [(line["grn"], line["quantity"]) for line in preview.json()["lines"]] == [
        ("FRX.26.0000001", "5"), ("FRX.26.0000002", "1"),
    ]
    assert preview.json()["pieces_after"] == 2

    issued = client.post(f"/api/issues/{request.id}/issue-portion", json={"version": request.version, "pieces": 2, **RECEIVED})
    assert issued.status_code == 200, issued.text
    body = issued.json()["request"]
    assert (body["status"], body["pieces_issued"], body["pieces_left"]) == ("Выдана частично", 2, 2)
    assert _writeoffs(factory) == 2

    replay = client.post(f"/api/issues/{request.id}/issue-portion", json={"version": request.version, "pieces": 2, **RECEIVED})
    assert replay.status_code == 409
    assert _writeoffs(factory) == 2


def test_refusals_are_russian_422(shop):
    client, request, _ = shop
    too_many = client.post(f"/api/issues/{request.id}/issue-portion", json={"version": request.version, "pieces": 5, **RECEIVED})
    assert too_many.status_code == 422 and "Осталось выдать 4 шт из 4" in too_many.json()["detail"]
    preview = client.get(f"/api/issues/{request.id}/portion-preview", params={"pieces": 5})
    assert preview.status_code == 422
    manual = client.post("/api/issues", headers={"Idempotency-Key": str(uuid4())}, json={
        "purpose": "Ремонт стенда", "deadline": "2026-12-20",
        "lines": [{"article": "КД-1", "name": "Клемма", "unit": "шт", "requirement": "2"}],
    }).json()["request"]
    assert manual["kb_quantity"] is None and manual["pieces_covered"] is None
    refused = client.post(f"/api/issues/{manual['id']}/issue-portion", json={"version": manual["version"], "pieces": 1, **RECEIVED})
    assert refused.status_code == 422 and "не указано количество КБ" in refused.json()["detail"]


def test_the_portion_takes_the_handout_right(shop):
    client, request, _ = shop
    app.dependency_overrides[authenticated_principal] = lambda: _principal({"fulfillment": "edit"})
    refused = client.post(f"/api/issues/{request.id}/issue-portion", json={"version": request.version, "pieces": 1, **RECEIVED})
    assert refused.status_code == 403


def test_over_report_confirmation_reads_delivered_pieces_and_releases_reserve(shop):
    client, request, _ = shop
    issued = client.post(f"/api/issues/{request.id}/issue-portion", json={"version": request.version, "pieces": 1, **RECEIVED})
    version = issued.json()["request"]["version"]

    unwired = client.post(f"/api/issues/{request.id}/confirm-over-report", json={"version": version, "pieces": 1})
    assert unwired.status_code == 503

    app.state.kit_delivered_reader = lambda kit: 3 if kit.id == request.id else None
    too_many = client.post(f"/api/issues/{request.id}/confirm-over-report", json={"version": version, "pieces": 3})
    assert too_many.status_code == 422 and "Сдано сверх выданного 2 шт" in too_many.json()["detail"]
    confirmed = client.post(f"/api/issues/{request.id}/confirm-over-report", json={"version": version, "pieces": 2})
    assert confirmed.status_code == 200, confirmed.text
    body = confirmed.json()
    assert (body["request"]["kb_quantity"], body["request"]["pieces_waived"]) == (2, 2)
    assert [(item["grn"], item["quantity"]) for item in body["released"]] == [("FRX.26.0000002", "6")]
    assert body["message"] == "Подтверждено 2 шт сверх выданного: КБ теперь 2 шт. Резерв вернулся на склад: 1 позиция."
    stale = client.post(f"/api/issues/{request.id}/confirm-over-report", json={"version": version, "pieces": 1})
    assert stale.status_code == 409


def test_a_second_confirmation_is_refused_and_the_list_shows_nothing_left(shop, monkeypatch):
    client, request, factory = shop
    def delivered(requests, _factory):
        return {item.id: 3 for item in requests}

    monkeypatch.setattr(fulfillment_api, "delivered_pieces_for", delivered)
    app.state.kit_delivered_reader = lambda kit: 3
    issued = client.post(f"/api/issues/{request.id}/issue-portion", json={"version": request.version, "pieces": 1, **RECEIVED})
    version = issued.json()["request"]["version"]
    listed = _listed(client)
    assert (listed["ready_pieces"], listed["over_reported"]) == (3, 2)
    confirmed = client.post(f"/api/issues/{request.id}/confirm-over-report", json={"version": version, "pieces": 2})
    version = confirmed.json()["request"]["version"]
    lot_ids = {line.lot.lot_id for line in request.lines if line.lot is not None}

    def reserved() -> list[Decimal]:
        with factory() as uow:
            return sorted(uow.warehouse.get(lot_id).reserved for lot_id in lot_ids)

    before = reserved()

    again = client.post(f"/api/issues/{request.id}/confirm-over-report", json={"version": version, "pieces": 1})
    assert again.status_code == 422 and "подтверждать нечего" in again.json()["detail"]
    listed = _listed(client)
    assert listed["version"] == version and listed["over_reported"] == 0
    assert reserved() == before


def test_close_remainder_endpoint_releases_reserve_and_hides_the_pieces_columns(shop, monkeypatch):
    client, request, factory = shop
    seen: list[str] = []

    def delivered(requests, _factory):
        requests = list(requests)
        seen.extend(item.status.value for item in requests)
        return {item.id: 1 for item in requests}

    monkeypatch.setattr(fulfillment_api, "delivered_pieces_for", delivered)
    refused = client.post(f"/api/issues/{request.id}/close-remainder", json={"version": request.version})
    assert refused.status_code == 422 and "Закрыть остаток можно только" in refused.json()["detail"]

    issued = client.post(f"/api/issues/{request.id}/issue-portion", json={"version": request.version, "pieces": 1, **RECEIVED})
    version = issued.json()["request"]["version"]
    app.dependency_overrides[authenticated_principal] = lambda: _principal({"fulfillment": "edit"})
    assert client.post(f"/api/issues/{request.id}/close-remainder", json={"version": version, "reason": "Производство остановлено"}).status_code == 403
    app.dependency_overrides[authenticated_principal] = lambda: _principal(HANDOUT)

    closed = client.post(f"/api/issues/{request.id}/close-remainder", json={"version": version, "reason": "Производство остановлено"})
    assert closed.status_code == 200, closed.text
    body = closed.json()
    assert (body["request"]["status"], body["request"]["kb_quantity"], body["request"]["pieces_left"]) == ("Готово", 1, 0)
    assert [(item["grn"], item["quantity"]) for item in body["released"]] == [
        ("FRX.26.0000002", "7"), ("FRX.26.0000001", "2"),
    ]
    assert body["message"] == (
        "Больше не выдаём: выдано 1 из 4 шт, остаток закрыт. Резерв вернулся на склад: 1 позиция, 2 партии."
    )
    assert body["request"]["remainder_closed"]["kb_quantity"] == 4
    assert _writeoffs(factory) == 1
    stale = client.post(f"/api/issues/{request.id}/close-remainder", json={"version": version, "reason": "Производство остановлено"})
    assert stale.status_code == 409

    seen.clear()
    listed = _listed(client)
    assert (listed["ready_pieces"], listed["over_reported"]) == (None, None)  # «Готово» takes no confirmation
    assert seen == []  # production is not read for it
    done = client.post(f"/api/issues/{request.id}/close", json={"version": body["request"]["version"]})
    assert done.status_code == 422  # already closed by «Закрыть остаток»: nothing left to close
