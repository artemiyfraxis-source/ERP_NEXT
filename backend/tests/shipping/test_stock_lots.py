"""Запас ГП без заказа (владелец 02.12.2026, 0232): приход остатка и сделанного на склад со своим ГРН, излишек цеха сверх
заказа КБ — сам отдельной партией; повтор с тем же ключом — тот же ГРН; CHECK не пускают плохие состояния; этикетка
партии — тем же путём, что у актов; сверка целостности — 0."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.db_integrity import take_snapshot
from app.main import app
from app.modules.shipping.application import AcceptGoodCommand, ConcurrentShippingUpdate, accept_good, accept_into_stock
from app.modules.shipping.domain import (
    FinishedGood, GoodsState, LotOrigin, MoveContext, MoveKind, ShippingValidationError, StockLot, balance_moves,
    lot_origin_text,
)
from app.modules.shipping.infrastructure import (
    FinishedGoodRow, FinishedGoodsStockLotRow, SqlAlchemyShippingUnitOfWork,
)
from app.modules.warehouse.grn_registry import GrnRegistryRow
from app.modules.warehouse.infrastructure import SqlAlchemyWarehouseUnitOfWork
from app.modules.warehouse.label_jobs import LabelJobRow
from app.shared.clock import moscow_now
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import create_schema
from app.modules.production.plan import kit_stage_key
from app.workflows.finished_goods import KbProduction, flow_uow_factory, from_production_rows
from app.workflows.finished_goods_label import act_label_data
from app.workflows.finished_stock import ReceiveStockLotCommand, receive_stock_lot, stock_items, stock_lots
from tests.factories import Actor
from tests.view_access import as_viewer

NOW = datetime(2026, 12, 2, 10, 0)
STOREKEEPER = Actor(name="Кладовщик", department="Склад")
COUNTS = ("finished_goods_acts_mismatch", "stock_lots_assigned_mismatch", "finished_goods_transferred_mismatch",
          "lot_transfers_move_mismatch", "lot_transfers_over_taken")


@pytest.fixture()
def shop():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    factory = lambda: SqlAlchemyShippingUnitOfWork(sessions)
    yield engine, sessions, factory
    engine.dispose()


@pytest.fixture()
def client(shop):
    _engine, sessions, factory = shop
    app.state.shipping_uow_factory = factory
    app.state.warehouse_uow_factory = lambda: SqlAlchemyWarehouseUnitOfWork(sessions)
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=STOREKEEPER, email="sklad@example.test", roles=frozenset({"foreman"}),
        permissions={"shipping_goods": "edit", "warehouse": "edit"},
    )
    app.dependency_overrides[moscow_now] = lambda: NOW
    yield TestClient(app)
    app.dependency_overrides.pop(authenticated_principal, None)
    app.dependency_overrides.pop(moscow_now, None)
    del app.state.shipping_uow_factory, app.state.warehouse_uow_factory


def _register(factory, item: str = "КБ2", ordered: int = 10, article: str = "ФРКС.685611.001") -> FinishedGood:
    good = FinishedGood.create(project="394К.8", item_index=item, customer="Заказчик", article=article,
                               name="Жгут питания", ordered=Decimal(ordered), unit="шт")
    with factory() as uow:
        uow.goods.add(good)
        uow.commit()
    return good


def _current(factory, good_id) -> FinishedGood:
    with factory() as uow:
        return uow.goods.get(good_id)


def _accept(factory, good_id, quantity, limit=None, location="") -> FinishedGood:
    good = _current(factory, good_id)
    return accept_good(AcceptGoodCommand(
        good_id=good.id, expected_version=good.version, quantity=Decimal(quantity), received_at=NOW.date(),
        actor=STOREKEEPER, now=NOW, limit=None if limit is None else Decimal(limit), location=location,
    ), factory())


def _counts(engine) -> dict[str, int]:
    counts = take_snapshot(engine)["counts"]
    return {key: counts[key] for key in COUNTS}


def _clean(engine) -> None:
    assert _counts(engine) == dict.fromkeys(COUNTS, 0)


def _lots(factory) -> list[StockLot]:
    with factory() as uow:
        return [lot for lot, *_ in uow.goods.stock_lots()]


def _post(client, **body):
    payload = {"origin": "stock", "quantity": "5", "reason": "Сделали впрок", "idempotency_key": "k-1", **body}
    return client.post("/api/shipping/stock-lots", json=payload)


# ── Приход остатка и «на склад» ─────────────────────────────────────────────────────────────────────────────────


def test_leftover_lot_takes_its_own_grn_and_points_at_its_kb_without_touching_it(shop, client):
    engine, sessions, factory = shop
    good = _register(factory)
    done = _post(client, origin="leftover", good_id=str(good.id), quantity="3", reason="Осталось после отгрузки",
                 location="Стеллаж 4", idempotency_key="left-1")
    assert done.status_code == 200, done.text
    lot = done.json()["lot"]
    assert (lot["origin"], lot["origin_text"], lot["grn"], lot["grn_category"]) == (
        "leftover", "остаток 394К.8 · КБ2", "FRX.26.000001", "FRX")
    assert (lot["article"], lot["name"], lot["unit"], lot["quantity"], lot["free"], lot["location"]) == (
        "ФРКС.685611.001", "Жгут питания", "шт", "3", "3", "Стеллаж 4")
    assert lot["quality_state"] == "RELEASED" and lot["grn_context"]["acceptance_document"] == lot["id"]
    assert done.json()["replayed"] is False
    after = _current(factory, good.id)
    assert (after.accepted, after.version, after.grn) == (Decimal(0), good.version, None)  # КБ заказа не тронута
    _clean(engine)


def test_stock_lot_is_frx_with_the_lot_as_order_and_a_repeat_returns_the_same_grn(shop, client):
    engine, sessions, factory = shop
    body = {"article": "ФРКС.685611.002", "name": "Кабель ВЧ", "unit": "шт", "quantity": "7", "idempotency_key": "s-1",
            "received_at": "2026-12-01"}
    first = _post(client, **body)
    assert first.status_code == 200, first.text
    lot = first.json()["lot"]
    assert (lot["origin_text"], lot["grn"], lot["received_at"]) == ("на склад, без заказа", "FRX.26.000001", "2026-12-01")
    assert lot["grn_context"]["production_order"] == lot["id"] and lot["grn_context"]["purpose"] == "Сделали впрок"
    again = _post(client, **body)
    assert again.status_code == 200 and again.json()["replayed"] is True and again.json()["lot"]["grn"] == lot["grn"]
    other = _post(client, **{**body, "quantity": "8"})
    assert other.status_code == 409
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(GrnRegistryRow)) == 1
        assert session.scalar(select(func.count()).select_from(FinishedGoodsStockLotRow)) == 1
    _clean(engine)


def test_bad_bodies_are_refused_before_anything_is_written(shop, client):
    _engine, sessions, factory = shop
    good = _register(factory)
    assert _post(client, origin="leftover", idempotency_key="a").status_code == 422  # остаток без КБ
    assert _post(client, origin="stock", good_id=str(good.id), article="A", name="Б", unit="шт",
                 idempotency_key="b").status_code == 422  # «на склад» с КБ
    assert _post(client, article="", name="Б", unit="шт", idempotency_key="c").status_code == 422  # без артикула
    assert _post(client, article="A", name="Б", unit="шт", reason=" ", idempotency_key="d").status_code == 422
    assert _post(client, article="A", name="Б", unit="шт", quantity="0", idempotency_key="e").status_code == 422
    assert _post(client, origin="surplus", article="A", name="Б", unit="шт", idempotency_key="f").status_code == 422
    assert _post(client, origin="leftover", good_id=str(uuid4()), idempotency_key="g").status_code == 404
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(FinishedGoodsStockLotRow)) == 0
        assert session.scalar(select(func.count()).select_from(GrnRegistryRow)) == 0


def test_intake_needs_the_warehouse_right_like_acceptance(shop, client):
    _engine, sessions, _factory = shop
    for role, section, mode in (("master", "shipping_goods", "view"), ("manager", "shipping", "edit"),
                                ("master", "warehouse", "edit")):
        as_viewer(role, section, mode)
        assert _post(client, article="A", name="Б", unit="шт", idempotency_key=f"{section}{mode}").status_code == 403
    as_viewer("foreman", "shipping_goods", "edit")
    assert _post(client, article="A", name="Б", unit="шт", idempotency_key="sklad").status_code == 200
    as_viewer("master", "shipping_goods", "view")
    assert client.get("/api/shipping/stock-lots").status_code == 200


def test_lists_match_article_by_comparison_key_and_items_come_from_history(shop, client):
    _engine, _sessions, factory = shop
    good = _register(factory, article="ФРКС.685611.001")
    _register(factory, item="КБ3", article="ФРКС.685611.009")
    _post(client, origin="leftover", good_id=str(good.id), quantity="2", idempotency_key="l")
    _post(client, article="ФРКС.685611.002", name="Кабель ВЧ", unit="шт", idempotency_key="s")
    found = client.get("/api/shipping/stock-lots", params={"article": "фркс 685611-001", "free": 1}).json()["lots"]
    assert [lot["origin_text"] for lot in found] == ["остаток 394К.8 · КБ2"]
    assert len(client.get("/api/shipping/stock-lots").json()["lots"]) == 2

    items = client.get("/api/shipping/stock-items", params={"q": "685611"}).json()["items"]
    by_article = {item["article"]: item for item in items}
    assert set(by_article) == {"ФРКС.685611.001", "ФРКС.685611.002", "ФРКС.685611.009"}
    assert by_article["ФРКС.685611.001"]["last_text"] == "последний раз делали для 394К.8 · КБ2"  # свежее — остаток
    assert by_article["ФРКС.685611.009"]["last_text"] == "последний раз делали для 394К.8 · КБ3 (Заказчик)"
    assert by_article["ФРКС.685611.002"]["last_text"] == "последний раз — на склад, без заказа"
    assert [item["article"] for item in client.get("/api/shipping/stock-items", params={"q": "кабель"}).json()["items"]] \
        == ["ФРКС.685611.002"]


# ── Излишек цеха ────────────────────────────────────────────────────────────────────────────────────────────────


def test_surplus_over_the_order_goes_to_its_own_lot_after_the_kb_act(shop):
    engine, sessions, factory = shop
    good = _register(factory, ordered=10)
    accepted = _accept(factory, good.id, 12, limit=12, location="Стеллаж 1")  # цех сдал 12 при заказе 10
    assert (accepted.accepted, accepted.grn) == (Decimal(10), "FRX.26.000001")
    [lot] = _lots(factory)
    assert (lot.origin, lot.origin_good_id, lot.quantity, lot.grn, lot.location) == (
        LotOrigin.SURPLUS, good.id, Decimal(2), "FRX.26.000002", "Стеллаж 1")
    assert lot.reason.startswith("Излишек цеха сверх заказа 394К.8 КБ2")
    with factory() as uow:
        [(_, project, item_index)] = uow.goods.stock_lots()
        assert [act.quantity for act in uow.goods.acts([good.id])[good.id]] == [Decimal(10)]
        assert uow.goods.surplus_totals([good.id]) == {good.id: Decimal(2)}
    assert lot_origin_text(lot.origin, project, item_index) == "излишек 394К.8 · КБ2"
    # Те же сданные штуки второй раз не принимаются: предел 12 = 10 в КБ + 2 излишком.
    with pytest.raises(ShippingValidationError, match="излишком 2"):
        _accept(factory, good.id, 1, limit=12)
    _clean(engine)


def test_a_full_kb_sends_everything_to_surplus_and_no_limit_means_no_split(shop):
    engine, _sessions, factory = shop
    good = _register(factory, ordered=10)
    _accept(factory, good.id, 10, limit=10)
    full = _current(factory, good.id)
    same = _accept(factory, good.id, 3, limit=13)
    assert (same.accepted, same.version) == (Decimal(10), full.version + 1)  # в КБ ничего, только новая версия
    assert [lot.quantity for lot in _lots(factory)] == [Decimal(3)]
    # Без предела (сдача коробки в ГП) — как раньше, всё в КБ.
    other = _register(factory, item="КБ5", ordered=1)
    assert _accept(factory, other.id, 4).accepted == Decimal(4)
    assert len(_lots(factory)) == 1
    _clean(engine)


def test_a_batch_retry_does_not_take_the_surplus_twice(shop):
    _engine, sessions, factory = shop
    good = _register(factory, ordered=10)
    flow = flow_uow_factory(factory)
    with flow() as uow:
        current = uow.goods.get(good.id)
        accept_into_stock(uow, current, Decimal(12), received_at=NOW.date(), actor=STOREKEEPER, now=NOW,
                          limit=Decimal(12), id_seed=uuid4())
        uow.commit()
    key = kit_stage_key("394К.8", "КБ2")
    kb = KbProduction(key=key, project="394К.8", item_index="КБ2", name="Жгут", run=Decimal(10), delivered=Decimal(12))
    with factory() as uow:
        goods, surplus = uow.goods.list(), uow.goods.surplus_totals([good.id])
    assert [row.remaining for row in from_production_rows({key: kb}, goods)] == [Decimal(2)]  # без учёта излишка
    assert from_production_rows({key: kb}, goods, surplus) == []  # 12 сданных = 10 в КБ + 2 излишком


# ── Ограничения и домен ─────────────────────────────────────────────────────────────────────────────────────────


def test_checks_refuse_bad_lot_and_kb_states(shop, client):
    _engine, sessions, factory = shop
    good = _register(factory)
    lot_id = _post(client, article="A-1", name="Изделие", unit="шт", idempotency_key="x").json()["lot"]["id"]
    from uuid import UUID
    bad = (
        {"assigned": Decimal(6)},                       # передано больше партии
        {"assigned": Decimal(-1)},
        {"origin": "leftover"},                         # остаток без КБ-источника
        {"origin": "surplus"},
        {"origin_good_id": good.id},                    # «на склад» со ссылкой на КБ
        {"origin": "other"},
        {"reason": "  "},
        {"article": ""},
        {"quantity": Decimal(0)},
        {"grn_contract_version": 2},
    )
    for change in bad:
        with sessions() as session:
            row = session.get(FinishedGoodsStockLotRow, UUID(lot_id))
            for name, value in change.items():
                setattr(row, name, value)
            row.version += 1
            with pytest.raises(IntegrityError):
                session.commit()
    with sessions() as session:
        row = session.get(FinishedGoodRow, good.id)
        row.transferred = Decimal(1)  # передано из запаса больше принятого (0)
        row.version += 1
        with pytest.raises(IntegrityError):
            session.commit()


def test_domain_refuses_bad_lots_and_transfer_moves_are_journalled_and_kept_from_unaccept():
    base = dict(id=uuid4(), article="A", name="Б", unit="шт", quantity=Decimal(1), reason="r", received_at=date(2026, 12, 2),
                actor="Кладовщик", actor_id=STOREKEEPER.id, created_at=NOW)
    with pytest.raises(ShippingValidationError):
        StockLot.create(origin=LotOrigin.LEFTOVER, origin_good_id=None, **base)
    with pytest.raises(ShippingValidationError):
        StockLot.create(origin=LotOrigin.STOCK, origin_good_id=uuid4(), **base)
    with pytest.raises(ShippingValidationError):
        StockLot.create(origin=LotOrigin.STOCK, origin_good_id=None, **{**base, "quantity": Decimal("0.0000001")})
    assert StockLot.create(origin=LotOrigin.STOCK, origin_good_id=None, **base).free == Decimal(1)

    good = FinishedGood.create(project="394К.8", item_index="КБ2", customer="", article="A", name="Б", ordered=Decimal(10), unit="шт")
    after = replace(good, accepted=Decimal(5), transferred=Decimal(3), version=2)
    moves = balance_moves(good, after, MoveContext(actor="Кладовщик", occurred_at=NOW), "394К.8")
    assert [(move.kind, move.quantity, move.from_state, move.to_state) for move in moves] == [
        (MoveKind.ACCEPT, Decimal(2), GoodsState.PRODUCTION, GoodsState.ACCEPTED),
        (MoveKind.TRANSFER, Decimal(3), GoodsState.PRODUCTION, GoodsState.ACCEPTED),
    ]
    with pytest.raises(ShippingValidationError):  # передача без прироста принятого
        balance_moves(good, replace(good, transferred=Decimal(1)), MoveContext(actor="К", occurred_at=NOW), "394К.8")
    with pytest.raises(ShippingValidationError):  # откат приёмки не трогает переданное из запаса
        after.unaccept(Decimal(3))
    assert after.unaccept(Decimal(2)).accepted == Decimal(3)


# ── Этикетка и сверка ───────────────────────────────────────────────────────────────────────────────────────────


def test_lot_label_prints_through_the_intake_route_with_article_and_free_pieces(shop, client):
    engine, sessions, factory = shop
    lot = _post(client, article="ФРКС.685611.002", name="Кабель ВЧ", unit="шт", quantity="7", location="Б-2",
                idempotency_key="lab").json()["lot"]
    label = act_label_data(sessions, lot["grn"])
    assert (label.data.grn, label.data.sku, label.data.item_name, label.data.quantity, label.data.place,
            label.data.warehouse, label.data.received_on) == (
        lot["grn"], "ФРКС.685611.002", "Кабель ВЧ", "7", "Б-2", "ГП", NOW.date())
    assert (label.project, label.item_index) == ("ФРКС.685611.002", "")
    assert label.registry_fields["category"] == "FRX" and label.registry_fields["quality_state"] == "RELEASED"
    done = client.post(f"/api/shipping/intake/{lot['grn']}/label", json={"copies": 2})
    assert done.status_code == 200, done.text
    with sessions() as session:
        job = session.scalar(select(LabelJobRow))
        assert (str(job.lot_id), job.copies, job.kind) == (lot["id"], 2, "lot")
    assert client.post("/api/shipping/intake/FRX.26.999999/label").status_code == 404


def test_integrity_counts_a_lot_whose_assigned_has_no_transfers(shop, client):
    engine, sessions, _factory = shop
    lot_id = _post(client, article="A-1", name="Изделие", unit="шт", idempotency_key="i").json()["lot"]["id"]
    _clean(engine)
    from uuid import UUID
    with sessions.begin() as session:
        row = session.get(FinishedGoodsStockLotRow, UUID(lot_id))
        row.assigned, row.version = Decimal(1), row.version + 1
    assert _counts(engine)["stock_lots_assigned_mismatch"] == 1


def test_receive_replays_through_the_workflow_with_a_conflicting_body(shop):
    _engine, _sessions, factory = shop
    flow = flow_uow_factory(factory)
    command = ReceiveStockLotCommand(idempotency_key="w", origin=LotOrigin.STOCK, quantity=Decimal(2), reason="Впрок",
                                     actor=STOREKEEPER, now=NOW, article="A-2", name="Изделие", unit="шт")
    first = receive_stock_lot(command, flow)
    assert receive_stock_lot(command, flow).lot.grn == first.lot.grn
    with pytest.raises(ConcurrentShippingUpdate):
        receive_stock_lot(replace(command, reason="Другое"), flow)
    assert [view.lot.grn for view in stock_lots(flow, article="a-2", free_only=True)] == [first.lot.grn]
    assert [item.article for item in stock_items(flow, "a-2")] == ["A-2"]


# ── Ревью 022dbb06 ──────────────────────────────────────────────────────────────────────────────────────────────


def test_leftover_is_refused_while_the_kb_still_holds_unpacked_pieces_in_erp(shop, client):
    _engine, sessions, factory = shop
    good = _register(factory)
    _accept(factory, good.id, 4)
    refused = _post(client, origin="leftover", good_id=str(good.id), quantity="2", idempotency_key="held")
    assert refused.status_code == 422
    assert refused.json()["detail"] == (
        "По 394К.8 КБ2 на складе уже числится 4 шт — оформите их через упаковку, а не как остаток")
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(FinishedGoodsStockLotRow)) == 0


def test_two_surplus_only_accepts_each_get_a_lot_and_bump_the_kb_version(shop):
    engine, _sessions, factory = shop
    good = _register(factory, ordered=10)
    _accept(factory, good.id, 10, limit=10)
    full = _current(factory, good.id)
    _accept(factory, good.id, 2, limit=15)
    _accept(factory, good.id, 2, limit=15)    # та же штук — новая приёмка, не повтор
    _accept(factory, good.id, 1, limit=15)    # другое число штук
    after = _current(factory, good.id)
    assert (after.accepted, after.version) == (Decimal(10), full.version + 3)
    assert sorted(lot.quantity for lot in _lots(factory)) == [Decimal(1), Decimal(2), Decimal(2)]
    assert len({lot.grn for lot in _lots(factory)}) == 3
    with pytest.raises(ShippingValidationError, match="излишком 5"):
        _accept(factory, good.id, 1, limit=15)
    _clean(engine)


def test_surplus_only_accept_one_and_batch_take_new_lots_and_a_real_replay_does_not(shop, monkeypatch):
    engine, _sessions, factory = shop
    from app.workflows import finished_goods as flow_module
    from app.workflows.finished_goods import AcceptBatchCommand, AcceptLine, AcceptOneCommand, accept_batch, accept_one
    key = kit_stage_key("394К.8", "КБ2")
    shop_kb = KbProduction(key=key, project="394К.8", item_index="КБ2", name="Жгут", run=Decimal(10), delivered=Decimal(20))
    monkeypatch.setattr(flow_module, "read_delivered", lambda uow, tasks: {key: shop_kb})  # цех сдал 20 при заказе 10
    good = _register(factory, ordered=10)
    _accept(factory, good.id, 10, limit=10)
    flow = flow_uow_factory(factory)

    def one(quantity):
        current = _current(factory, good.id)
        return AcceptOneCommand(good.id, current.version, Decimal(quantity), None, STOREKEEPER, NOW,
                                confirm_beyond_tasks=True)
    first = one(2)
    accept_one(first, flow)
    accept_one(first, flow)                    # повтор той же команды — без новой партии
    accept_one(one(2), flow)                   # та же штук от новой версии — новая партия
    accept_one(one(3), flow)
    assert sorted(lot.quantity for lot in _lots(factory)) == [Decimal(2), Decimal(2), Decimal(3)]
    for batch_key in ("b-1", "b-2"):
        accept_batch(AcceptBatchCommand(batch_key, (AcceptLine("394К.8", "КБ2", Decimal(1), confirm_beyond_tasks=True),),
                                        None, STOREKEEPER, NOW), flow)
    assert sorted(lot.quantity for lot in _lots(factory)) == [Decimal(1), Decimal(1), Decimal(2), Decimal(2), Decimal(3)]
    assert _current(factory, good.id).accepted == Decimal(10)
    _clean(engine)


def test_a_stale_kb_version_is_a_conflict_and_writes_nothing(shop):
    engine, _sessions, factory = shop
    good = _register(factory, ordered=10)
    _accept(factory, good.id, 10, limit=10)
    stale = _current(factory, good.id)
    _accept(factory, good.id, 2, limit=15)     # другая приёмка успела раньше
    with factory() as uow:
        with pytest.raises(ConcurrentShippingUpdate):
            accept_into_stock(uow, stale, Decimal(2), received_at=NOW.date(), actor=STOREKEEPER, now=NOW,
                              limit=Decimal(15))
    assert [lot.quantity for lot in _lots(factory)] == [Decimal(2)]
    _clean(engine)


def test_pieces_transferred_from_stock_do_not_eat_the_shop_delivery_limit(shop):
    _engine, sessions, factory = shop
    good = _register(factory, ordered=10)
    _accept(factory, good.id, 5, limit=5)
    with sessions.begin() as session:         # как после передачи 3 шт из запаса (T2)
        row = session.get(FinishedGoodRow, good.id)
        row.accepted, row.transferred, row.version = Decimal(8), Decimal(3), row.version + 1
    # Цех сдал 7: от цеха принято 5, можно ещё 2 — они идут в КБ (заказу нужно 10 − 8 = 2), излишка нет.
    after = _accept(factory, good.id, 2, limit=7)
    assert after.accepted == Decimal(10) and _lots(factory) == []
    with pytest.raises(ShippingValidationError, match="уже принято 7"):
        _accept(factory, good.id, 1, limit=7)
