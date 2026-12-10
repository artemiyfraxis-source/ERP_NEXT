"""Набор «на весь заказ» одной строкой на позицию (владелец 10.12.2026): позиция, нужная в нескольких КБ, — одна строка с
суммами, одно «Взять» резервирует всем КБ по порядку номеров, каждой своей строкой — ровно как по КБ; нехватка, вторая
партия, всё или ничего, повтор, скан коробки, выбор партии и единицы."""

from collections import Counter
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.fulfillment import pick_items
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentUnitOfWork
from app.modules.warehouse.domain import StockLot
from app.shared.persistence import AuditEventRow, create_schema
from tests.fulfillment.test_pick_api import PROJECT, env, lot, reserved_on  # noqa: F401 — фикстура env

NVI = ("НВИ 1,5-4", "НВИ 1,5-4")
WIRE = ("НВ4 0,2 красный", "НВ4 0,2 красный")


def kb_kit(client, kb: str, *lines: tuple[str, str, str, str]) -> dict:
    """`lines`: (артикул, наименование, нужно, единица)."""
    response = client.post("/api/issues", headers={"Idempotency-Key": f"t-{uuid4()}"}, json={
        "purpose": f"{PROJECT} · {kb} · Жгут", "deadline": "2026-12-20",
        "lines": [{"article": article, "name": name, "unit": unit, "requirement": need} for article, name, need, unit in lines],
    })
    assert response.status_code == 200, response.text
    return response.json()["request"]


def found(client) -> dict:
    response = client.get(f"/api/issues/projects/{PROJECT}/found")
    assert response.status_code == 200, response.text
    return response.json()


def items_of(client) -> dict[str, dict]:
    return {item["name"]: item for item in found(client)["items"]}


def versions(client) -> dict[str, int]:
    return {request["id"]: request["version"] for request in client.get("/api/issues").json()["requests"]}


def take(client, *items: dict, versions_: dict | None = None):
    return client.post(f"/api/issues/projects/{PROJECT}/take-items", json={
        "items": list(items), "versions": versions_ if versions_ is not None else versions(client),
    })


def item(article_name: tuple[str, str], unit: str = "шт", **extra) -> dict:
    return {"article": article_name[0], "name": article_name[1], "unit": unit, **extra}


def reserves(factory) -> dict:
    """Что лежит в резерве по КБ: (КБ, ГРН) → количество, и строки КБ: (КБ, позиция, нужно, резерв, ГРН)."""
    with factory() as uow:
        requests = [request for request in uow.fulfillment.open_requests()]
    lines = sorted(
        (request.purpose.split(" · ")[1], line.name, line.requirement, line.reserved, line.lot.grn if line.lot else "",
         line.off_book) for request in requests for line in request.lines
    )
    return {"lines": lines, "statuses": sorted((request.purpose, str(request.status)) for request in requests)}


def journal(sessions) -> Counter:
    """Привязки журнала: (КБ, ГРН, количество) — сколько раз."""
    with sessions() as session:
        rows = session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == "fulfillment.lot_bound")).all()
    with SqlAlchemyFulfillmentUnitOfWork(sessions) as uow:
        kb_of = {request.id: request.purpose.split(" · ")[1] for request in uow.fulfillment.open_requests()}
        grn_of = {lot.id: lot.grn for lot in uow.warehouse.filtered(include_zero=True)}
    return Counter((kb_of.get(row.aggregate_id, "?"), grn_of[UUID(row.details["lot_id"])], Decimal(row.details["quantity"]))
                   for row in rows)


# ── Одна строка на позицию ──


def test_one_item_row_per_position_with_sums_and_kb_list_in_kb_order(env):
    client, factory, _sessions = env
    lot(factory, "PPM.26.000272", "2000", article=NVI[0], name=NVI[1])
    for kb, need in (("КБ3", "600"), ("КБ1", "400"), ("КБ10", "50"), ("КБ2", "300")):
        kb_kit(client, kb, (*NVI, need, "шт"))
    [row] = found(client)["items"]
    assert [kb["kb"] for kb in row["kbs"]] == ["КБ1", "КБ2", "КБ3", "КБ10"]
    assert (row["need"], row["taken"], row["waiting"], row["take"], row["group"]) == ("1350", "0", "1350", "1350", "found")
    assert [(lot_["grn"], lot_["take"]) for lot_ in row["lots"]] == [("PPM.26.000272", "1350")]
    assert len(row["line_ids"]) == 4
    # Строки по КБ остаются как были (вкладки КБ и доска читают их).
    assert len(found(client)["positions"]) == 4


def test_same_position_in_another_unit_is_another_row(env):
    client, factory, _sessions = env
    kb_kit(client, "КБ1", (*WIRE, "210", "м"))
    kb_kit(client, "КБ2", (*WIRE, "4", "шт"))
    rows = found(client)["items"]
    assert sorted((row["unit"], row["need"]) for row in rows) == [("м", "210"), ("шт", "4")]


# ── Раскладка ──


def test_take_fills_kb_in_number_order_and_each_kb_gets_its_own_line(env):
    client, factory, _sessions = env
    nvi = lot(factory, "PPM.26.000272", "800", article=NVI[0], name=NVI[1])
    kb3 = kb_kit(client, "КБ3", (*NVI, "600", "шт"))
    kb1 = kb_kit(client, "КБ1", (*NVI, "400", "шт"))
    kb2 = kb_kit(client, "КБ2", (*NVI, "300", "шт"))
    row = items_of(client)[NVI[1]]
    assert (row["group"], row["take"]) == ("short", "800")
    assert row["note"] == "не хватает: КБ3 — 500 шт"
    assert [(kb["kb"], kb["take"]) for kb in row["kbs"]] == [("КБ1", "400"), ("КБ2", "300"), ("КБ3", "100")]

    response = take(client, item(NVI))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["message"] == "«НВИ 1,5-4»: взято 800 шт — КБ1 400, КБ2 300, КБ3 100; не хватает: КБ3 — 500 шт."
    assert body["items"][0]["short"] == [{"kb": "КБ3", "quantity": "500"}]
    assert reserved_on(factory, nvi.id) == Decimal("800")
    with factory() as uow:
        by_kb = {request.id: request for request in uow.fulfillment.open_requests()}
    assert [(line.reserved, line.waiting) for line in by_kb[UUID(kb1["id"])].lines] == [(Decimal("400"), False)]
    assert [(line.reserved, line.waiting) for line in by_kb[UUID(kb2["id"])].lines] == [(Decimal("300"), False)]
    # КБ3: взятая часть и ждущий остаток — та же строка, расщеплённая, как при выборе партии в КБ.
    assert sorted((line.requirement, line.reserved, line.waiting) for line in by_kb[UUID(kb3["id"])].lines) == [
        (Decimal("100"), Decimal("100"), False), (Decimal("500"), Decimal("0"), True)]
    # Версия каждой заявки — на один шаг.
    assert {request["number"]: request["version"] for request in body["requests"]} == {
        kb1["number"]: kb1["version"] + 1, kb2["number"]: kb2["version"] + 1, kb3["number"]: kb3["version"] + 1}

    after = items_of(client)[NVI[1]]
    assert (after["need"], after["taken"], after["waiting"], after["take"], after["group"]) == ("1300", "800", "500", "0", "similar")
    # Партию держат КБ этого же заказа — строка говорит, кому и сколько не хватает, а не «занята».
    assert after["note"] == "не хватает: КБ3 — 500 шт"


def test_a_second_lot_continues_where_the_first_ran_out(env):
    client, factory, _sessions = env
    first = lot(factory, "PPM.26.000272", "500", article=NVI[0], name=NVI[1])
    kb_kit(client, "КБ1", (*NVI, "400", "шт"))
    kb_kit(client, "КБ2", (*NVI, "300", "шт"))
    kb_kit(client, "КБ3", (*NVI, "600", "шт"))
    assert take(client, item(NVI)).status_code == 200
    second = lot(factory, "PPM.26.000300", "1000", article=NVI[0], name=NVI[1])
    row = items_of(client)[NVI[1]]
    assert (row["group"], row["waiting"], row["take"]) == ("found", "800", "800")
    assert [(kb["kb"], kb["taken"], kb["waiting"], kb["take"]) for kb in row["kbs"]] == [
        ("КБ1", "400", "0", "0"), ("КБ2", "100", "200", "200"), ("КБ3", "0", "600", "600")]
    body = take(client, item(NVI)).json()
    assert body["message"] == "«НВИ 1,5-4»: взято 800 шт — КБ2 200, КБ3 600."
    assert (reserved_on(factory, first.id), reserved_on(factory, second.id)) == (Decimal("500"), Decimal("800"))
    done = items_of(client)[NVI[1]]
    assert (done["group"], done["taken"], done["waiting"]) == ("picked", "1300", "0")
    assert sorted(lot_["grn"] for lot_ in done["lots"]) == ["PPM.26.000272", "PPM.26.000300"]


def test_chosen_lot_only_and_a_lot_in_another_unit_is_refused(env):
    client, factory, _sessions = env
    lookalike = lot(factory, "PPM.26.000154", "500", article="НВ4 0,2 крас", name="Провод НВ4 0,2 красный", unit="м")
    metres = lot(factory, "PPM.26.000155", "500", article="НВ4 0,2 крас", name="Провод НВ4", unit="шт")
    kb_kit(client, "КБ4", (*WIRE, "210", "м"))
    kb_kit(client, "КБ5", (*WIRE, "120", "м"))
    row = items_of(client)[WIRE[1]]
    assert row["group"] in ("similar", "absent") and row["take"] == "0"
    # Нечёткая партия без выбора человека не берётся.
    refused = take(client, item(WIRE, "м"))
    assert refused.status_code == 422 and "выберите партию" in refused.json()["detail"]
    wrong = take(client, item(WIRE, "м", lot_id=str(metres.id), only_lot=True))
    assert wrong.status_code == 422 and "PPM.26.000155" in wrong.json()["detail"]
    assert reserved_on(factory, metres.id) == 0
    body = take(client, item(WIRE, "м", lot_id=str(lookalike.id), only_lot=True)).json()
    assert body["message"] == "«НВ4 0,2 красный»: взято 330 м — КБ4 210, КБ5 120."
    assert reserved_on(factory, lookalike.id) == Decimal("330")


def test_scanned_box_goes_first_then_the_other_exact_lots(env):
    client, factory, _sessions = env
    first = lot(factory, "PPM.26.000272", "300", article=NVI[0], name=NVI[1])
    second = lot(factory, "PPM.26.000300", "300", article=NVI[0], name=NVI[1])
    kb_kit(client, "КБ1", (*NVI, "200", "шт"))
    kb_kit(client, "КБ2", (*NVI, "200", "шт"))
    body = take(client, item(NVI, lot_id=str(second.id))).json()
    assert body["message"] == "«НВИ 1,5-4»: взято 400 шт — КБ1 200, КБ2 200."
    assert (reserved_on(factory, second.id), reserved_on(factory, first.id)) == (Decimal("300"), Decimal("100"))


# ── Всё или ничего, повтор ──


def test_stale_version_writes_nothing_and_a_retry_after_success_writes_nothing(env):
    client, factory, sessions = env
    nvi = lot(factory, "PPM.26.000272", "2000", article=NVI[0], name=NVI[1])
    kb1 = kb_kit(client, "КБ1", (*NVI, "400", "шт"))
    kb_kit(client, "КБ2", (*NVI, "300", "шт"))
    seen = versions(client)
    stale = take(client, item(NVI), versions_={**seen, kb1["id"]: kb1["version"] + 5})
    assert stale.status_code == 409 and reserved_on(factory, nvi.id) == 0
    unseen = take(client, item(NVI), versions_={kb1["id"]: kb1["version"]})  # КБ2 экран не показывал
    assert unseen.status_code == 409 and reserved_on(factory, nvi.id) == 0
    assert take(client, item(NVI), versions_=seen).status_code == 200
    bound = journal(sessions)
    again = take(client, item(NVI), versions_=seen)
    assert again.status_code == 409
    assert reserved_on(factory, nvi.id) == Decimal("700") and journal(sessions) == bound


def test_a_failure_on_the_third_kb_writes_nothing(env, monkeypatch):
    client, factory, sessions = env
    nvi = lot(factory, "PPM.26.000272", "2000", article=NVI[0], name=NVI[1])
    for kb in ("КБ1", "КБ2", "КБ3"):
        kb_kit(client, kb, (*NVI, "100", "шт"))
    before = reserves(factory)
    real = pick_items._fill_line_fifo
    calls = {"n": 0}

    def failing(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 3:
            raise RuntimeError("сбой на третьей КБ")
        return real(*args, **kwargs)

    monkeypatch.setattr(pick_items, "_fill_line_fifo", failing)
    with pytest.raises(RuntimeError):
        TestClient(app, raise_server_exceptions=True).post(
            f"/api/issues/projects/{PROJECT}/take-items", json={"items": [item(NVI)], "versions": versions(client)})
    assert calls["n"] == 3
    assert reserved_on(factory, nvi.id) == 0 and reserves(factory) == before and journal(sessions) == Counter()


def test_two_items_in_one_call_are_all_or_nothing(env):
    client, factory, _sessions = env
    nvi = lot(factory, "PPM.26.000272", "2000", article=NVI[0], name=NVI[1])
    kb_kit(client, "КБ1", (*NVI, "400", "шт"), ("DB9", "Разъём DB-9", "5", "шт"))
    response = take(client, item(NVI), item(("DB9", "Разъём DB-9")))
    assert response.status_code == 422 and "Разъём DB-9" in response.json()["detail"]
    assert reserved_on(factory, nvi.id) == 0


# ── Золотое сравнение: позиция на весь заказ ≡ по КБ ──


def _db():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    return engine, sessions, (lambda: SqlAlchemyFulfillmentUnitOfWork(sessions))


def _seed(client, factory):
    lot(factory, "PPM.26.000105", "500", article=NVI[0], name=NVI[1])
    lot(factory, "PPM.26.000272", "350", article=NVI[0], name=NVI[1])
    lot(factory, "OLD.26.0000996", "1000", article="SPH-002T-P0.5S", name="SPH-002T-P0.5S")
    kb_kit(client, "КБ2", (*NVI, "300", "шт"), ("SPH-002T-P0.5S", "SPH-002T-P0.5S", "600", "шт"))
    kb_kit(client, "КБ1", (*NVI, "400", "шт"))
    kb_kit(client, "КБ3", (*NVI, "600", "шт"), ("SPH-002T-P0.5S", "SPH-002T-P0.5S", "600", "шт"))


def _by_kb(client, factory):
    """Путь «по КБ»: кладовщик идёт по КБ по порядку и каждой ждущей строке выбирает партию по ГРН, пока хватает."""
    with factory() as uow:
        requests = sorted(uow.fulfillment.open_requests(), key=lambda request: request.purpose)
        lots = sorted(uow.warehouse.filtered(include_zero=False), key=lambda stock: stock.grn)
    for request in requests:
        for _ in range(10):
            with factory() as uow:
                current = uow.fulfillment.get(request.id)
                stock = {lot_.id: lot_ for lot_ in uow.warehouse.filtered(include_zero=False)}
            pick = next(((line, lot_) for line in current.lines if line.waiting for lot_ in lots
                         if lot_.article == line.article and stock[lot_.id].available > 0), None)
            if pick is None:
                break
            line, chosen = pick
            response = client.post(f"/api/issues/{current.id}/lines/{line.id}/bind",
                                   json={"version": current.version, "lot_id": str(chosen.id)})
            assert response.status_code == 200, response.text


def test_golden_one_take_per_item_equals_kb_by_kb(env):
    client, _factory, _sessions = env
    results = []
    for way in ("items", "kb"):
        engine, sessions, factory = _db()
        app.state.fulfillment_uow_factory = factory
        _seed(client, factory)
        if way == "items":
            response = take(client, item(NVI), item(("SPH-002T-P0.5S", "SPH-002T-P0.5S")))
            assert response.status_code == 200, response.text
        else:
            _by_kb(client, factory)
        with factory() as uow:
            stock = sorted((lot_.grn, lot_.reserved, lot_.available) for lot_ in uow.warehouse.filtered(include_zero=True))
        results.append((reserves(factory), stock, journal(sessions)))
        engine.dispose()
    (lines_a, stock_a, journal_a), (lines_b, stock_b, journal_b) = results
    assert lines_a == lines_b
    assert stock_a == stock_b
    assert journal_a == journal_b
    lines = results[0][0]["lines"]
    assert ("КБ3", NVI[1], Decimal("150"), Decimal("150"), "PPM.26.000272", False) in lines
    assert ("КБ3", NVI[1], Decimal("450"), Decimal("0"), "", False) in lines


def test_golden_scan_of_a_box_spreads_like_choosing_that_lot_for_the_item(env):
    """Скан ГРН в окне проекта (`scan-grn` → `bind_project_lots`) и «Выбрать…» той же партии на строке позиции дают
    одни и те же резервы, строки и журнал: КБ по порядку, короткая партия расщепляет строку последней КБ."""
    client, _factory, _sessions = env
    results = []
    for way in ("scan", "choose"):
        engine, sessions, factory = _db()
        app.state.fulfillment_uow_factory = factory
        _seed(client, factory)
        with factory() as uow:
            box = next(lot_ for lot_ in uow.warehouse.filtered(include_zero=False) if lot_.grn == "PPM.26.000105")
        if way == "scan":
            response = client.post(f"/api/issues/projects/{PROJECT}/scan-grn",
                                   json={"code": "PPM.26.000105", "versions": versions(client)})
        else:
            response = take(client, item(NVI, lot_id=str(box.id), only_lot=True))
        assert response.status_code == 200, response.text
        with factory() as uow:
            stock = sorted((lot_.grn, lot_.reserved, lot_.available) for lot_ in uow.warehouse.filtered(include_zero=True))
        results.append((reserves(factory), stock, journal(sessions)))
        engine.dispose()
    assert results[0] == results[1]
    assert ("КБ2", NVI[1], Decimal("100"), Decimal("100"), "PPM.26.000105", False) in results[0][0]["lines"]
