"""Запас ГП без заказа в «Заявке на отгрузку» (владелец 02.12.2026, T2): штуки партии передаются в КБ заявки в той же
транзакции (ход «transfer», без акта и нового ГРН), набор берёт их первыми под ГРН партии; отказ — ничего не записано;
повтор с тем же ключом не передаёт второй раз; отмена оставляет штуки на КБ; сверка целостности — 0."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.orm.exc import StaleDataError
from sqlalchemy.pool import StaticPool

from app.db_integrity import take_snapshot
from app.main import app
from app.modules.shipping.application import (
    AcceptGoodCommand, CreateShipmentCommand, RequestedGood, RollbackAcceptanceCommand, ShipmentCommand,
    StockLotRequest, accept_good, cancel_shipment, create_shipment, rollback_acceptance,
)
from app.modules.shipping.domain import FinishedGood, LotOrigin, MoveKind, ShippingValidationError
from app.modules.shipping.infrastructure import (
    FinishedGoodMoveRow, FinishedGoodsLotTransferRow, ShipmentLineLotRow, ShipmentRow, SqlAlchemyShippingUnitOfWork,
)
from app.modules.production.plan import kit_stage_key
from app.shared.clock import moscow_now
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import AuditEventRow, create_schema
from app.workflows.finished_goods import KbProduction, from_production_rows
from app.workflows.finished_stock import ReceiveStockLotCommand, receive_stock_lot
from tests.factories import Actor

NOW = datetime(2026, 12, 3, 10, 0)
MANAGER = Actor(name="Менеджер", department="Отгрузка")
PROJECT = "394К.8"
ARTICLE = "ФРКС.685611.001"
COUNTS = ("finished_goods_acts_mismatch", "stock_lots_assigned_mismatch", "finished_goods_transferred_mismatch",
          "lot_transfers_move_mismatch", "lot_transfers_over_taken", "shipment_line_lots_mismatch")
HEAD = {"receiver": "Получатель", "shipping_point": "Москва", "phone": "+7 900 000-00-00", "terms": "САМОВЫВОЗ",
        "upd_type": "ЭДО", "upd_number": "УПД-1"}


@pytest.fixture()
def shop():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    factory = lambda: SqlAlchemyShippingUnitOfWork(sessions)  # noqa: E731
    yield engine, sessions, factory
    engine.dispose()


@pytest.fixture()
def client(shop):
    _engine, _sessions, factory = shop
    app.state.shipping_uow_factory = factory
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=MANAGER, email="pm@example.test", roles=frozenset({"pm"}),
        permissions={"shipping": "edit", "shipping_goods": "edit"},
    )
    app.dependency_overrides[moscow_now] = lambda: NOW
    yield TestClient(app)
    app.dependency_overrides.pop(authenticated_principal, None)
    app.dependency_overrides.pop(moscow_now, None)
    del app.state.shipping_uow_factory


def _register(factory, item: str = "КБ2", ordered: int = 10, article: str = ARTICLE, project: str = PROJECT) -> FinishedGood:
    good = FinishedGood.create(project=project, item_index=item, customer="Заказчик", article=article,
                               name="Жгут питания", ordered=Decimal(ordered), unit="шт")
    with factory() as uow:
        uow.goods.add(good)
        uow.commit()
    return good


def _current(factory, good_id) -> FinishedGood:
    with factory() as uow:
        return uow.goods.get(good_id)


def _lot(factory, quantity: int = 5, article: str = ARTICLE, key: str | None = None):
    return receive_stock_lot(ReceiveStockLotCommand(
        idempotency_key=key or str(uuid4()), origin=LotOrigin.STOCK, quantity=Decimal(quantity), reason="Сделали впрок",
        actor=MANAGER, now=NOW, article=article, name="Жгут питания", unit="шт",
    ), factory).lot


def _stored_lot(factory, lot_id):
    with factory() as uow:
        return uow.goods.stock_lot(lot_id)


def _accept(factory, good_id, quantity) -> FinishedGood:
    good = _current(factory, good_id)
    return accept_good(AcceptGoodCommand(
        good_id=good.id, expected_version=good.version, quantity=Decimal(quantity), received_at=NOW.date(),
        actor=MANAGER, now=NOW,
    ), factory())


def _request(client, lines, stock_lots, key: str | None = "req-1", **extra):
    headers = {"Idempotency-Key": key} if key else {}
    return client.post("/api/shipping/shipments", headers=headers, json={**HEAD, "lines": lines, "stock_lots": stock_lots, **extra})


def _command(lines, stock_lots, key="cmd-1") -> CreateShipmentCommand:
    return CreateShipmentCommand(
        customer="Заказчик", receiver="Получатель", shipping_point="Москва", contact="", phone="", terms=None,
        carrier="", deadline=None, upd_type=None, upd_number="", upd_date=None, upd_url="", note="",
        lines=tuple(lines), actor=MANAGER, now=NOW, no_docs=True, grant_pack=True, stock_lots=tuple(stock_lots),
        idempotency_key=key,
    )


def _counts(engine) -> dict[str, int]:
    counts = take_snapshot(engine)["counts"]
    return {key: counts[key] for key in COUNTS}


def _clean(engine) -> None:
    assert _counts(engine) == dict.fromkeys(COUNTS, 0)


def _nothing_written(sessions) -> None:
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(ShipmentRow)) == 0
        assert session.scalar(select(func.count()).select_from(FinishedGoodsLotTransferRow)) == 0
        assert session.scalar(select(func.count()).select_from(FinishedGoodMoveRow).where(
            FinishedGoodMoveRow.kind == MoveKind.TRANSFER.value)) == 0


# ── Передача и набор ────────────────────────────────────────────────────────────────────────────────────────────


def test_request_transfers_stock_into_its_kb_and_picks_it_under_the_lot_grn(shop, client):
    engine, sessions, factory = shop
    good = _register(factory)
    lot = _lot(factory, 5)
    made = _request(client, [{"good_id": str(good.id), "quantity": "3"}],
                    [{"lot_id": str(lot.id), "good_id": str(good.id), "quantity": "3"}])
    assert made.status_code == 200, made.text
    line = made.json()["shipment"]["lines"][0]
    assert (line["picked"], line["grns"]) == ("3", [lot.grn])
    [taken] = line["lots"]
    assert taken["act_id"] is None and taken["transfer_id"] and taken["quantity"] == "3"
    after = _current(factory, good.id)
    assert (after.accepted, after.transferred, after.shipped) == (Decimal(3), Decimal(3), Decimal(3))
    stored = _stored_lot(factory, lot.id)
    assert (stored.assigned, stored.free, stored.version) == (Decimal(3), Decimal(2), lot.version + 1)
    with sessions() as session:
        transfer = session.scalars(select(FinishedGoodsLotTransferRow)).one()
        move = session.get(FinishedGoodMoveRow, transfer.move_id)
        assert (move.kind, move.quantity, move.finished_good_id) == ("transfer", Decimal(3), good.id)
        assert str(transfer.shipment_id) == made.json()["shipment"]["id"]
        event = session.scalars(select(AuditEventRow).where(
            AuditEventRow.event_type == "shipping.stock_lot_transferred")).one()
        assert event.aggregate_id == lot.id and event.details["grn"] == lot.grn and event.details["quantity"] == "3"
    # Свободно в списке запаса — уже за вычетом переданного.
    [listed] = client.get("/api/shipping/stock-lots", params={"article": ARTICLE, "free": 1}).json()["lots"]
    assert (listed["id"], listed["free"], listed["grn"], listed["origin_text"]) == (
        str(lot.id), "2", lot.grn, "на склад, без заказа")
    assert {"received_at", "location", "article", "name"} <= listed.keys()
    _clean(engine)


def test_transferred_pieces_go_first_then_the_kb_acts(shop, client):
    engine, _sessions, factory = shop
    good = _register(factory)
    _accept(factory, good.id, 4)
    act_grn = _current(factory, good.id).grn
    lot = _lot(factory, 2)
    made = _request(client, [{"good_id": str(good.id), "quantity": "5"}],
                    [{"lot_id": str(lot.id), "good_id": str(good.id), "quantity": "2"}])
    assert made.status_code == 200, made.text
    lots = [(item["grn"], item["quantity"]) for item in made.json()["shipment"]["lines"][0]["lots"]]
    assert lots == [(lot.grn, "2"), (act_grn, "3")]
    _clean(engine)


# ── Отказы: ничего не записано ──────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("ordered", "accepted", "lot_qty", "take", "line_qty", "match"), [
    (10, 0, 2, 3, 3, "свободно 2"),                       # больше свободного в партии
    (5, 4, 5, 2, 2, "не больше 1"),                       # КБ сверх заказа не заполняется
    (10, 0, 5, 4, 3, "больше, чем в заявке"),             # из запаса больше, чем в строке заявки
])
def test_over_free_over_order_or_over_line_is_refused_and_writes_nothing(
        shop, client, ordered, accepted, lot_qty, take, line_qty, match):
    engine, sessions, factory = shop
    good = _register(factory, ordered=ordered)
    if accepted:
        _accept(factory, good.id, accepted)
    lot = _lot(factory, lot_qty)
    before = _current(factory, good.id)
    refused = _request(client, [{"good_id": str(good.id), "quantity": str(line_qty)}],
                       [{"lot_id": str(lot.id), "good_id": str(good.id), "quantity": str(take)}])
    assert refused.status_code == 422 and match in refused.json()["detail"], refused.text
    _nothing_written(sessions)
    assert _current(factory, good.id) == before and _stored_lot(factory, lot.id).assigned == 0
    _clean(engine)


def test_article_mismatch_is_refused_but_a_spelling_of_the_same_key_passes(shop, client):
    engine, sessions, factory = shop
    good = _register(factory)
    other = _lot(factory, 5, article="ФРКС.685611.999")
    refused = _request(client, [{"good_id": str(good.id), "quantity": "1"}],
                       [{"lot_id": str(other.id), "good_id": str(good.id), "quantity": "1"}])
    assert refused.status_code == 422 and "не совпадает" in refused.json()["detail"]
    _nothing_written(sessions)
    same = _lot(factory, 5, article="фркс 685611-001")
    done = _request(client, [{"good_id": str(good.id), "quantity": "1"}],
                    [{"lot_id": str(same.id), "good_id": str(good.id), "quantity": "1"}], key="req-2")
    assert done.status_code == 200, done.text
    _clean(engine)


def test_stock_lots_need_a_key_one_project_and_a_kb_of_the_request(shop, client):
    engine, sessions, factory = shop
    good = _register(factory)
    stranger = _register(factory, item="КБ1", project="720К.1")
    lot = _lot(factory, 5)
    take = [{"lot_id": str(lot.id), "good_id": str(good.id), "quantity": "1"}]
    no_key = _request(client, [{"good_id": str(good.id), "quantity": "1"}], take, key=None)
    assert no_key.status_code == 422 and "Idempotency-Key" in no_key.json()["detail"]
    two_projects = _request(client, [{"good_id": str(good.id), "quantity": "1"},
                                     {"good_id": str(stranger.id), "quantity": "1"}], take)
    assert two_projects.status_code == 422 and "одному проекту" in two_projects.json()["detail"]
    foreign = _request(client, [{"good_id": str(stranger.id), "quantity": "1"}], take)
    assert foreign.status_code == 422 and "КБ этой заявки" in foreign.json()["detail"]
    _nothing_written(sessions)
    # Без запаса заявка по двум проектам заводится, как раньше (их адрес один — из заявки).
    plain = _request(client, [{"good_id": str(good.id), "quantity": "1"}, {"good_id": str(stranger.id), "quantity": "1"}],
                     [], key=None, no_docs=True)
    assert plain.status_code == 200, plain.text
    _clean(engine)


def test_two_requests_for_one_lot_the_second_is_refused_and_writes_nothing(shop, client):
    engine, sessions, factory = shop
    first_kb, second_kb = _register(factory, item="КБ1"), _register(factory, item="КБ2")
    lot = _lot(factory, 3)
    first = _request(client, [{"good_id": str(first_kb.id), "quantity": "3"}],
                     [{"lot_id": str(lot.id), "good_id": str(first_kb.id), "quantity": "3"}], key="a")
    assert first.status_code == 200, first.text
    before = _current(factory, second_kb.id)
    second = _request(client, [{"good_id": str(second_kb.id), "quantity": "2"}],
                      [{"lot_id": str(lot.id), "good_id": str(second_kb.id), "quantity": "2"}], key="b")
    assert second.status_code == 422 and "свободно 0" in second.json()["detail"]
    assert _current(factory, second_kb.id) == before
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(ShipmentRow)) == 1
        assert session.scalar(select(func.count()).select_from(FinishedGoodsLotTransferRow)) == 1
    assert _stored_lot(factory, lot.id).assigned == 3
    _clean(engine)


def test_a_stale_lot_snapshot_cannot_be_written(shop):
    engine, _sessions, factory = shop
    lot = _lot(factory, 3)
    with factory() as uow:
        uow.lock_projects([PROJECT])
        stale = uow.goods.lock_stock_lot(lot.id)
        uow.goods.assign_stock_lot(stale.assign(Decimal(1)))
        uow.commit()
    with factory() as uow:
        uow.lock_projects([PROJECT])
        uow.goods.lock_stock_lot(lot.id)
        with pytest.raises(StaleDataError):
            uow.goods.assign_stock_lot(stale.assign(Decimal(1)))  # версия партии старше записанной
    assert _stored_lot(factory, lot.id).assigned == 1


# ── Повтор ──────────────────────────────────────────────────────────────────────────────────────────────────────


def test_replay_returns_the_same_request_without_a_second_transfer_and_another_body_is_409(shop, client):
    engine, sessions, factory = shop
    good = _register(factory)
    lot = _lot(factory, 5)
    body = ([{"good_id": str(good.id), "quantity": "2"}], [{"lot_id": str(lot.id), "good_id": str(good.id), "quantity": "2"}])
    first = _request(client, *body, key="same")
    again = _request(client, *body, key="same")
    assert first.status_code == again.status_code == 200
    assert first.json()["shipment"]["id"] == again.json()["shipment"]["id"]
    assert _stored_lot(factory, lot.id).assigned == 2 and _current(factory, good.id).transferred == 2
    other = _request(client, body[0], [{"lot_id": str(lot.id), "good_id": str(good.id), "quantity": "1"}], key="same")
    assert other.status_code == 409
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(FinishedGoodsLotTransferRow)) == 1
    _clean(engine)


def test_a_key_without_stock_lots_also_replays(shop, client):
    _engine, sessions, factory = shop
    good = _register(factory)
    _accept(factory, good.id, 3)
    first = _request(client, [{"good_id": str(good.id), "quantity": "1"}], [], key="plain")
    again = _request(client, [{"good_id": str(good.id), "quantity": "1"}], [], key="plain")
    assert first.json()["shipment"]["id"] == again.json()["shipment"]["id"]
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(ShipmentRow)) == 1


# ── Отмена, откат приёмки ───────────────────────────────────────────────────────────────────────────────────────


def test_cancel_leaves_transferred_pieces_on_the_kb_and_the_next_request_picks_them(shop):
    engine, sessions, factory = shop
    good = _register(factory)
    lot = _lot(factory, 4)
    made = create_shipment(_command([RequestedGood(good.id, Decimal(4))], [StockLotRequest(lot.id, good.id, Decimal(4))]),
                           factory())
    assert made.lines[0].picked == 4
    cancel_shipment(ShipmentCommand(shipment_id=made.id, expected_version=made.version, actor=MANAGER, now=NOW), factory())
    after = _current(factory, good.id)
    assert (after.accepted, after.transferred, after.shipped) == (Decimal(4), Decimal(4), Decimal(0))  # без «отпередачи»
    assert _stored_lot(factory, lot.id).assigned == 4
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(ShipmentLineLotRow)) == 0
    _clean(engine)
    # Штуки на КБ под ГРН партии — следующая заявка набирает их как обычные принятые.
    again = create_shipment(_command([RequestedGood(good.id, Decimal(3))], [], key=""), factory())
    assert [(item.grn, item.quantity, item.transfer_id is not None) for item in again.lines[0].lots] == [
        (lot.grn, Decimal(3), True)]
    _clean(engine)


def test_acceptance_rollback_never_takes_transferred_pieces(shop):
    engine, _sessions, factory = shop
    good = _register(factory)
    _accept(factory, good.id, 2)
    act_grn = _current(factory, good.id).grn
    lot = _lot(factory, 3)
    made = create_shipment(_command([RequestedGood(good.id, Decimal(3))], [StockLotRequest(lot.id, good.id, Decimal(3))]),
                           factory())
    cancel_shipment(ShipmentCommand(shipment_id=made.id, expected_version=made.version, actor=MANAGER, now=NOW), factory())
    current = _current(factory, good.id)
    with pytest.raises(ShippingValidationError):
        current.unaccept(Decimal(3))  # 5 принято, из них 3 из запаса: откатить можно только 2 от цеха
    done = rollback_acceptance(RollbackAcceptanceCommand(
        grn=act_grn, reason="Ошибка приёмки", allowed=True, idempotency_key="rb-1", actor=MANAGER, now=NOW,
    ), factory())
    after = _current(factory, good.id)
    assert done.quantity == 2 and (after.accepted, after.transferred) == (Decimal(3), Decimal(3))
    _clean(engine)


def test_transfer_domain_refuses_over_order_and_over_free():
    good = FinishedGood.create(project=PROJECT, item_index="КБ1", customer="", article=ARTICLE, name="Жгут",
                               ordered=Decimal(5), unit="шт")
    moved = good.transfer_in(Decimal(5))
    assert (moved.accepted, moved.transferred, moved.version) == (Decimal(5), Decimal(5), good.version + 1)
    with pytest.raises(ShippingValidationError, match="не больше 0"):
        moved.transfer_in(Decimal(1))


# ── Экраны приёмки: переданное из запаса — не от цеха ─────────────────────────────────────────────────────────


def test_from_production_counts_only_shop_pieces():
    good = FinishedGood.create(project=PROJECT, item_index="КБ2", customer="", article=ARTICLE, name="Жгут",
                               ordered=Decimal(10), unit="шт")
    good = replace(good, accepted=Decimal(7), transferred=Decimal(3))  # 4 от цеха + 3 из запаса
    key = kit_stage_key(PROJECT, "КБ2")
    kb = KbProduction(key=key, project=PROJECT, item_index="КБ2", name="Жгут", run=Decimal(10), delivered=Decimal(6))
    [row] = from_production_rows({key: kb}, [good])
    # сдано 6, от цеха принято 4 → ждут приёмки 2; КБ нужно 10, принято 7 (3 из запаса) → в производстве ещё 3
    assert (row.remaining, row.in_production) == (Decimal(2), Decimal(3))


def test_one_lot_feeds_two_kbs_of_one_request(shop, client):
    engine, _sessions, factory = shop
    first_kb, second_kb = _register(factory, item="КБ1"), _register(factory, item="КБ2")
    lot = _lot(factory, 5)
    made = _request(client, [{"good_id": str(first_kb.id), "quantity": "2"}, {"good_id": str(second_kb.id), "quantity": "3"}],
                    [{"lot_id": str(lot.id), "good_id": str(first_kb.id), "quantity": "2"},
                     {"lot_id": str(lot.id), "good_id": str(second_kb.id), "quantity": "3"}])
    assert made.status_code == 200, made.text
    assert [line["picked"] for line in made.json()["shipment"]["lines"]] == ["2", "3"]
    stored = _stored_lot(factory, lot.id)
    assert (stored.assigned, stored.version) == (Decimal(5), lot.version + 2)
    _clean(engine)


def test_a_line_never_merges_two_transfers_of_the_same_lot_and_leaves_the_rest_short():
    from app.modules.shipping.domain import ActStock, GoodLots, LineLot
    first, second = uuid4(), uuid4()
    held = (LineLot("FRX.26.000009", Decimal(1), None, first),)
    stock = GoodLots(acts=(ActStock(None, "FRX.26.000009", Decimal(2), second),),
                     fallback=ActStock(None, "", Decimal(0)), available=Decimal(2))
    lots, rest = stock.take(Decimal(1), held)
    assert lots == () and rest.available == 2  # не взято ничего — недобор, а не отказ
    same = GoodLots(acts=(ActStock(None, "FRX.26.000009", Decimal(2), first),),
                    fallback=ActStock(None, "", Decimal(0)), available=Decimal(2))
    lots, _ = same.take(Decimal(2), held)
    assert lots == (LineLot("FRX.26.000009", Decimal(2), None, first),)


def test_legacy_kb_rest_under_its_own_grn_merges_into_the_act_as_before():
    from app.modules.shipping.domain import ActStock, GoodLots, LineLot, merge_lots
    act = uuid4()
    stock = GoodLots(acts=(ActStock(act, "G", Decimal(2)),), fallback=ActStock(None, "G", Decimal(0)), available=Decimal(5))
    lots, rest = stock.take(Decimal(4))
    assert lots == (LineLot("G", Decimal(4), act),) and rest.available == 1
    # Добор строки, где уже стоит (G, акт): остаток без акта под тем же ГРН ложится в ту же партию.
    topped, _ = GoodLots(acts=(), fallback=ActStock(None, "G", Decimal(0))).take(Decimal(1), lots)
    assert merge_lots(lots, topped) == (LineLot("G", Decimal(5), act),)


def test_a_second_transfer_of_the_same_lot_is_picked_and_the_first_stays_as_shortage(shop):
    engine, _sessions, factory = shop
    good = _register(factory)
    lot = _lot(factory, 10)
    first = create_shipment(_command([RequestedGood(good.id, Decimal(5))], [StockLotRequest(lot.id, good.id, Decimal(5))],
                                     key="s1"), factory())
    cancel_shipment(ShipmentCommand(shipment_id=first.id, expected_version=first.version, actor=MANAGER, now=NOW), factory())
    second = create_shipment(_command([RequestedGood(good.id, Decimal(8))], [StockLotRequest(lot.id, good.id, Decimal(3))],
                                      key="s2"), factory())
    [line] = second.lines
    assert (line.picked, line.shortage) == (Decimal(3), Decimal(5))  # своя передача 3 шт; первая (5) — той же партии
    assert [(item.grn, item.quantity) for item in line.lots] == [(lot.grn, Decimal(3))]
    after = _current(factory, good.id)
    assert (after.accepted, after.transferred, after.shipped) == (Decimal(8), Decimal(8), Decimal(3))
    _clean(engine)


def test_unit_mismatch_is_refused(shop, client):
    _engine, sessions, factory = shop
    good = _register(factory)
    lot = receive_stock_lot(ReceiveStockLotCommand(
        idempotency_key="unit-1", origin=LotOrigin.STOCK, quantity=Decimal(5), reason="Сделали впрок",
        actor=MANAGER, now=NOW, article=ARTICLE, name="Жгут питания", unit="компл",
    ), factory).lot
    refused = _request(client, [{"good_id": str(good.id), "quantity": "1"}],
                       [{"lot_id": str(lot.id), "good_id": str(good.id), "quantity": "1"}])
    assert refused.status_code == 422 and "единица" in refused.json()["detail"]
    _nothing_written(sessions)


def _second_transfer_case(factory, permission: int):
    """S1 передала 5 шт партии в КБ и отменена; лимит упаковки КБ — `permission`; S2 передаёт ещё 3 и просит 8."""
    from app.modules.shipping.domain import PackPermission
    good = _register(factory)
    lot = _lot(factory, 10)
    with factory() as uow:
        uow.pack_permissions.add(PackPermission(PROJECT, "КБ2").change(Decimal(permission), Decimal(0), "Менеджер", NOW))
        uow.commit()
    first = create_shipment(replace(_command([RequestedGood(good.id, Decimal(5))],
                                             [StockLotRequest(lot.id, good.id, Decimal(5))], key="s1"), grant_pack=False),
                            factory())
    cancel_shipment(ShipmentCommand(shipment_id=first.id, expected_version=first.version, actor=MANAGER, now=NOW), factory())
    second = create_shipment(replace(_command([RequestedGood(good.id, Decimal(8))],
                                              [StockLotRequest(lot.id, good.id, Decimal(3))], key="s2"), grant_pack=False),
                             factory())
    return good, lot, second


def test_packing_limit_is_checked_on_what_the_pick_can_really_take(shop):
    engine, _sessions, factory = shop
    # Лимит 5 < 8 свободных по КБ, но в строку идут только 3 своей передачи — набор не отказывает.
    _good, _lot_row, second = _second_transfer_case(factory, permission=5)
    assert (second.lines[0].picked, second.lines[0].shortage) == (Decimal(3), Decimal(5))
    _clean(engine)


def test_chosen_grn_of_another_transfer_of_the_same_lot_is_refused(shop):
    from app.modules.shipping.application import PickCommand, pick_shipment
    engine, _sessions, factory = shop
    _good, lot, second = _second_transfer_case(factory, permission=10)
    with pytest.raises(ShippingValidationError, match="из другой передачи"):
        pick_shipment(PickCommand(shipment_id=second.id, expected_version=second.version, actor=MANAGER, now=NOW,
                                  grns={second.lines[0].id: lot.grn}), factory())
    _clean(engine)
