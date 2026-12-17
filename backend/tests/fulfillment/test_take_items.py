"""Набор «на весь заказ» одной строкой на позицию (владелец 10.12.2026): позиция, нужная в нескольких КБ, — одна строка с
суммами, одно «Взять» резервирует всем КБ по порядку номеров, каждой своей строкой — ровно как по КБ; нехватка, вторая
партия, всё или ничего, повтор, скан коробки, выбор партии и единицы. После ревью #1372: золотое сравнение с настоящим
«Взять» по КБ (`take-lines`), «Со склада» проекта и резерв техкарты КБ, давальческое, метры с дробями, не выдаваемая
партия, право, чужой проект, закрытые заявки, отказ с именем КБ, ключ повтора, порядок записи и снятие PostgreSQL,
«Нет на складе» одной командой, `unit` у «ГРН на все КБ»."""

import re
from collections import Counter
from dataclasses import replace
from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.fulfillment import api as fulfillment_api
from app.modules.fulfillment import pick_items
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentUnitOfWork
from app.modules.warehouse.domain import StockLot
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import AuditEventRow, OutboxMessageRow, create_schema
# shop / stand — склад с ГРН (давальческое), env — окно набора.
from tests.fulfillment.test_grn_quality_owner import kit as csm_kit, shop, stand, stock as csm_stock  # noqa: F401
from tests.fulfillment.test_pick_api import ARTICLE, KEEPER, NOW, PROJECT, env, lot, reserved_on  # noqa: F401
from tests.fulfillment.test_pick_regressions import _cover, _cover_state, _hold, _kit_reserves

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


def test_picked_articles_come_from_the_lots_and_a_different_article_is_a_substitute(env):
    """«Набрано» (владелец 17.12.2026): артикулы взятых партий из базы, без повторов; не артикул КД — «замена»."""
    client, factory, _sessions = env
    exact = lot(factory, "PPM.26.000272", "300", article=NVI[0], name=NVI[1])
    second = lot(factory, "PPM.26.000300", "1000", article=NVI[0], name=NVI[1])
    lookalike = lot(factory, "PPM.26.000154", "500", article="НВ4 0,2 крас", name="Провод НВ4 0,2 красный", unit="м")
    kb_kit(client, "КБ1", (*NVI, "400", "шт"), (*WIRE, "210", "м"))
    kb_kit(client, "КБ2", (*NVI, "300", "шт"))
    rows = items_of(client)
    # Ничего не взято — пусто, без пометки.
    assert (rows[NVI[1]]["picked_articles"], rows[NVI[1]]["substitute"]) == ([], False)
    assert (rows[WIRE[1]]["picked_articles"], rows[WIRE[1]]["substitute"]) == ([], False)
    assert take(client, item(NVI), item(WIRE, "м", lot_id=str(lookalike.id), only_lot=True)).status_code == 200
    rows = items_of(client)
    # Две партии артикула КД — один артикул, без «замены».
    assert (rows[NVI[1]]["picked_articles"], rows[NVI[1]]["substitute"]) == ([NVI[0]], False)
    assert (reserved_on(factory, exact.id), reserved_on(factory, second.id)) == (Decimal("300"), Decimal("400"))
    # Партия написана иначе («НВ4 0,2 крас» — тот же провод, что «НВ4 0,2 красный»): её артикул, без «замены»
    # (17.12 после выпуска: значок только у настоящей замены, правила — test_pick_relation).
    assert (rows[WIRE[1]]["picked_articles"], rows[WIRE[1]]["substitute"], rows[WIRE[1]]["picked_relation"]) == (
        ["НВ4 0,2 крас"], False, "same")
    assert rows[NVI[1]]["picked_relation"] == "same"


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


def _kb_number(request) -> int:
    """КБ по номеру (КБ9 до КБ10), как кладовщик идёт по вкладкам КБ."""
    return int(re.sub(r"\D", "", request.purpose.split(" · ")[1]))


def _by_kb(client, factory):
    """Путь «по КБ»: кладовщик идёт по КБ по порядку и каждой ждущей строке выбирает партию по ГРН, пока хватает."""
    with factory() as uow:
        requests = sorted(uow.fulfillment.open_requests(), key=_kb_number)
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


SPH = ("SPH-002T-P0.5S", "SPH-002T-P0.5S")


def _stock_rows(factory) -> list:
    with factory() as uow:
        return sorted((lot_.grn, lot_.reserved, lot_.available) for lot_ in uow.warehouse.filtered(include_zero=True))


# ── Золотое сравнение с настоящим «Взять» по КБ (take-lines): КБ9 до КБ10 ──


def _seed_full(client, factory):
    """Всё находится целиком (иначе «Взять» по КБ строку не берёт). Граница первой партии NVI проходит внутри КБ9:
    шла бы КБ10 раньше КБ9 (строкой «КБ10» < «КБ9»), части легли бы иначе."""
    lot(factory, "PPM.26.000105", "750", article=NVI[0], name=NVI[1])
    lot(factory, "PPM.26.000272", "700", article=NVI[0], name=NVI[1])
    lot(factory, "OLD.26.0000996", "1000", article=SPH[0], name=SPH[1])
    kb_kit(client, "КБ10", (*NVI, "550", "шт"), (*SPH, "400", "шт"))
    kb_kit(client, "КБ2", (*NVI, "300", "шт"), (*SPH, "600", "шт"))
    kb_kit(client, "КБ9", (*NVI, "100", "шт"))
    kb_kit(client, "КБ1", (*NVI, "400", "шт"))


def _take_lines_by_kb(client, factory):
    """Путь «по КБ», как на вкладке КБ: «Взять» всех ждущих строк КБ (`take-lines` с его ограничением партий — то, что
    расчёт «найдено» показал строке после КБ выше), КБ по номеру."""
    with factory() as uow:
        order = sorted(uow.fulfillment.open_requests(), key=_kb_number)
    for request in order:
        with factory() as uow:
            current = uow.fulfillment.get(request.id)
        lines = [{"request_id": str(current.id), "line_id": str(line.id)} for line in current.lines if line.waiting]
        response = client.post("/api/issues/take-lines", json={
            "lines": lines, "versions": {str(current.id): current.version}})
        assert response.status_code == 200, response.text
        assert response.json()["taken"] == len(lines), response.text


def test_golden_one_take_per_item_equals_take_lines_kb_by_kb_and_bind(env):
    client, _factory, _sessions = env
    results = {}
    for way in ("items", "take-lines", "bind"):
        engine, sessions, factory = _db()
        app.state.fulfillment_uow_factory = factory
        _seed_full(client, factory)
        if way == "items":
            response = take(client, item(SPH), item(NVI))
            assert response.status_code == 200, response.text
        elif way == "take-lines":
            _take_lines_by_kb(client, factory)
        else:
            _by_kb(client, factory)
        results[way] = (reserves(factory), _stock_rows(factory), journal(sessions))
        engine.dispose()
    assert results["items"] == results["take-lines"]
    assert results["items"] == results["bind"]
    lines = results["items"][0]["lines"]
    assert ("КБ9", NVI[1], Decimal("50"), Decimal("50"), "PPM.26.000105", False) in lines
    assert ("КБ9", NVI[1], Decimal("50"), Decimal("50"), "PPM.26.000272", False) in lines
    assert ("КБ10", NVI[1], Decimal("550"), Decimal("550"), "PPM.26.000272", False) in lines
    assert all(line[3] == line[2] for line in lines)  # всё взято целиком


# ── Резервы, которые позиция забирает первой ──


def test_the_projects_own_stock_cover_is_taken_first(env):
    client, factory, sessions = env
    stock = lot(factory, "FRX.26.0000600", "20")
    cover_id = _cover(sessions, factory, stock, "5")
    kb_kit(client, "КБ2", (ARTICLE, "Контакт", "7", "шт"))
    kb_kit(client, "КБ1", (ARTICLE, "Контакт", "8", "шт"))
    response = take(client, item((ARTICLE, "Контакт")))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["message"] == "«Контакт»: взято 15 шт — КБ1 8, КБ2 7."
    first = body["items"][0]["bound"][0]
    assert (first["kb"], first["taken"]) == ("КБ1", [{"source": "cover", "reserve_id": str(cover_id), "quantity": "5"}])
    # «Со склада» проекта ушло в КБ1, а не держится второй раз: в резерве партии 15, не 20.
    assert reserved_on(factory, stock.id) == Decimal("15")
    assert _cover_state(sessions, cover_id) == (Decimal("0"), Decimal("5"))


def test_a_kbs_techcard_reserve_goes_to_that_kb_only(env):
    client, factory, _sessions = env
    stock = lot(factory, "FRX.26.0000601", "20")
    _hold(factory, stock.id, "КБ2", "10")
    kb_kit(client, "КБ1", (ARTICLE, "Контакт", "15", "шт"))
    kb_kit(client, "КБ2", (ARTICLE, "Контакт", "10", "шт"))
    row = items_of(client)["Контакт"]
    assert [(kb["kb"], kb["take"]) for kb in row["kbs"]] == [("КБ1", "10"), ("КБ2", "10")]
    body = take(client, item((ARTICLE, "Контакт"))).json()
    # Резерв техкарты КБ2 не отдаётся КБ1, хоть она и раньше по номеру: КБ1 — только свободное.
    assert body["message"] == "«Контакт»: взято 20 шт — КБ1 10, КБ2 10; не хватает: КБ1 — 5 шт."
    reserve_id = str(_kit_reserves(factory)["КБ2"].id)
    assert body["items"][0]["bound"][1]["taken"] == [{"source": "kit_reserve", "reserve_id": reserve_id, "quantity": "10"}]
    assert reserved_on(factory, stock.id) == Decimal("20")
    assert _kit_reserves(factory)["КБ2"].quantity == 0


# ── Давальческое: своему проекту можно, чужому — нет ──


def test_customer_supplied_stock_goes_to_its_own_project_only(shop):
    client, sessions, factory, _actor = shop
    own = csm_stock(client, sessions, category="CSM")
    foreign = csm_stock(client, sessions, category="CSM", project="592К.1")
    csm_kit(client)  # 591К.3 · КБ1: CON-001 «Контакт» 2 шт
    seen = {request["id"]: request["version"] for request in client.get("/api/issues").json()["requests"]}
    url = "/api/issues/projects/591К.3/take-items"
    position = {"article": "CON-001", "name": "Контакт", "unit": "шт"}
    refused = client.post(url, json={"items": [{**position, "lot_id": foreign["id"], "only_lot": True}], "versions": seen})
    assert refused.status_code == 422, refused.text
    assert "другого проекта" in refused.json()["detail"] and foreign["grn"] in refused.json()["detail"]
    # Без выбора чужое давальческое не «найдено» и не берётся; своё берётся.
    taken = client.post(url, json={"items": [position], "versions": seen})
    assert taken.status_code == 200, taken.text
    with factory() as uow:
        assert uow.warehouse.get(UUID(own["id"])).reserved == 2
        assert uow.warehouse.get(UUID(foreign["id"])).reserved == 0


# ── Метры с дробями: сумма долей = взятое ──


def test_fractional_metres_share_exactly_what_was_taken(env):
    client, factory, sessions = env
    wire = lot(factory, "PPM.26.000700", "100.5", article=WIRE[0], name=WIRE[1], unit="м")
    for kb, need in (("КБ1", "33.33"), ("КБ2", "33.33"), ("КБ3", "33.84")):
        kb_kit(client, kb, (*WIRE, need, "м"))
    body = take(client, item(WIRE, "м")).json()
    assert body["message"] == "«НВ4 0,2 красный»: взято 100,5 м — КБ1 33,33, КБ2 33,33, КБ3 33,84."
    bound = [Decimal(binding["quantity"]) for binding in body["items"][0]["bound"]]
    assert bound == [Decimal("33.33"), Decimal("33.33"), Decimal("33.84")]
    assert sum(bound) == Decimal(body["items"][0]["taken"]) == Decimal("100.5") == reserved_on(factory, wire.id)
    assert sum((quantity * count for (_kb, _grn, quantity), count in journal(sessions).items()), Decimal(0)) == Decimal("100.5")
    with factory() as uow:
        assert uow.warehouse.get(wire.id).available == 0
        assert all(not line.waiting for request in uow.fulfillment.open_requests() for line in request.lines)


def test_fractional_metres_short_lot_leaves_the_exact_remainder_waiting(env):
    client, factory, _sessions = env
    wire = lot(factory, "PPM.26.000701", "100", article=WIRE[0], name=WIRE[1], unit="м")
    for kb, need in (("КБ1", "33.33"), ("КБ2", "33.33"), ("КБ3", "33.84")):
        kb_kit(client, kb, (*WIRE, need, "м"))
    body = take(client, item(WIRE, "м")).json()
    assert body["items"][0]["short"] == [{"kb": "КБ3", "quantity": "0.5"}]
    assert reserved_on(factory, wire.id) == Decimal("100")
    kb3 = [line for line in reserves(factory)["lines"] if line[0] == "КБ3"]
    # Ничего не потеряно и не придумано: взятая часть + ждущая = потребность КБ3.
    assert sorted((line[2], line[3]) for line in kb3) == [(Decimal("0.5"), Decimal("0")), (Decimal("33.34"), Decimal("33.34"))]


# ── Выбранная партия, которая не выдаётся ──


@pytest.mark.parametrize(("state", "expiry", "why"), [
    ("IQH", None, "требуется решение ОТК"),
    ("QTN", None, "требуется решение ОТК"),
    ("RELEASED", date(2026, 12, 1), "Срок годности партии истёк"),
], ids=["hold", "quarantine", "expired"])
def test_a_chosen_lot_on_hold_quarantine_or_expired_is_refused_naming_it(env, state, expiry, why):
    client, factory, sessions = env
    blocked = replace(StockLot.create(
        warehouse="ЦАР", grn="PPM.26.000777", package="", name="Контакт", item_type="Комплектующие", purpose="Склад",
        unit="шт", quantity=Decimal("50"), storage_location="1A1", source_receiving_ids=("r-777",), article=ARTICLE,
    ), grn_contract_version=1, grn_id=uuid4(), grn_category="PPM", grn_context={}, quality_state=state,
        quality_version=1, expiry_required=False, expiry_date=expiry, quality_basis="Акт ВК №1",
        quality_decided_by=uuid4(), quality_decided_at=NOW)
    with factory() as uow:
        uow.warehouse.add(blocked)
        uow.commit()
    kb_kit(client, "КБ1", (ARTICLE, "Контакт", "10", "шт"))
    response = take(client, item((ARTICLE, "Контакт"), lot_id=str(blocked.id), only_lot=True))
    assert response.status_code == 422, response.text
    assert "PPM.26.000777" in response.json()["detail"] and why in response.json()["detail"]
    assert reserved_on(factory, blocked.id) == 0 and journal(sessions) == Counter()


# ── Право, чужой проект, закрытые заявки ──


def test_without_the_right_to_pick_403_and_nothing_written(env):
    client, factory, sessions = env
    nvi = lot(factory, "PPM.26.000272", "500", article=NVI[0], name=NVI[1])
    kb_kit(client, "КБ1", (*NVI, "100", "шт"))
    seen = versions(client)
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=KEEPER, email="viewer@example.test", roles=frozenset(), permissions={"fulfillment": "view"})
    assert take(client, item(NVI), versions_=seen).status_code == 403
    assert client.post(f"/api/issues/projects/{PROJECT}/absent-items",
                       json={"items": [item(NVI)], "versions": seen}).status_code == 403
    assert reserved_on(factory, nvi.id) == 0 and journal(sessions) == Counter()


def test_a_request_of_another_project_is_never_touched(env):
    client, factory, _sessions = env
    nvi = lot(factory, "PPM.26.000272", "150", article=NVI[0], name=NVI[1])
    other = client.post("/api/issues", headers={"Idempotency-Key": f"t-{uuid4()}"}, json={
        "purpose": "999К.1 · КБ1 · Жгут", "deadline": "2026-12-20",
        "lines": [{"article": NVI[0], "name": NVI[1], "unit": "шт", "requirement": "100"}]}).json()["request"]
    # Позицию ждёт только чужой проект: «Взять» этого проекта не берёт ничего.
    nothing = take(client, item(NVI))
    assert nothing.status_code == 409 and reserved_on(factory, nvi.id) == 0
    kb_kit(client, "КБ1", (*NVI, "100", "шт"))
    body = take(client, item(NVI)).json()  # версии — всех заявок, чужая среди них тоже
    assert body["message"] == "«НВИ 1,5-4»: взято 100 шт — КБ1."
    assert [request["purpose"] for request in body["requests"]] == [f"{PROJECT} · КБ1 · Жгут"]
    with app.state.fulfillment_uow_factory() as uow:
        untouched = uow.fulfillment.get(UUID(other["id"]))
    assert untouched.version == other["version"] and [line.waiting for line in untouched.lines] == [True]
    assert reserved_on(factory, nvi.id) == Decimal("100")


@pytest.mark.parametrize("how", ["cancelled", "issued"])
def test_closed_issued_or_cancelled_requests_are_refused(env, how):
    client, factory, sessions = env
    lot(factory, "PPM.26.000272", "500", article=NVI[0], name=NVI[1])
    request = kb_kit(client, "КБ1", (*NVI, "100", "шт"))
    if how == "cancelled":
        done = client.post(f"/api/issues/{request['id']}/cancel", json={"version": request["version"]})
    else:
        assert take(client, item(NVI)).status_code == 200
        current = client.get("/api/issues").json()["requests"][0]
        done = client.post("/api/issues/issue-batch", json={
            "requests": [{"id": current["id"], "version": current["version"]}], "received_by": {"name": "Мастер Иванов"}})
    assert done.status_code == 200, done.text
    lot(factory, "PPM.26.000300", "500", article=NVI[0], name=NVI[1])
    before = (journal(sessions), _stock_rows(factory))
    refused = take(client, item(NVI))
    assert refused.status_code == 409 and "обновите экран" in refused.json()["detail"]
    assert (journal(sessions), _stock_rows(factory)) == before


# ── Отказ «заявки изменились» называет КБ ──


def test_the_stale_refusal_names_the_kb(env):
    client, factory, _sessions = env
    lot(factory, "PPM.26.000272", "2000", article=NVI[0], name=NVI[1])
    kb_kit(client, "КБ1", (*NVI, "400", "шт"))
    kb2 = kb_kit(client, "КБ2", (*NVI, "300", "шт"))
    seen = versions(client)
    stale = take(client, item(NVI), versions_={**seen, kb2["id"]: kb2["version"] + 1})
    assert stale.status_code == 409
    assert stale.json()["detail"] == "Изменилась заявка КБ2 — обновлено, проверьте и повторите"
    unseen = take(client, item(NVI), versions_={key: value for key, value in seen.items() if key != kb2["id"]})
    assert unseen.json()["detail"] == "Появилась заявка КБ2 — обновлено, проверьте и повторите"


# ── Ключ повтора ──


def take_keyed(client, key: str, *items: dict, versions_: dict):
    return client.post(f"/api/issues/projects/{PROJECT}/take-items", headers={"Idempotency-Key": key},
                       json={"items": list(items), "versions": versions_})


def test_a_retry_with_the_same_key_returns_the_first_result_and_writes_nothing(env):
    """Партия 400, КБ1 — 400, КБ2 — 300: после успеха КБ1 выпадает из сверки, версия КБ2 та же — без ключа повтор взял бы
    КБ2 пришедшую партию. С тем же ключом — первый ответ, ничего не записано."""
    client, factory, sessions = env
    first = lot(factory, "PPM.26.000272", "400", article=NVI[0], name=NVI[1])
    kb_kit(client, "КБ1", (*NVI, "400", "шт"))
    kb_kit(client, "КБ2", (*NVI, "300", "шт"))
    seen = versions(client)
    key = str(uuid4())
    done = take_keyed(client, key, item(NVI), versions_=seen)
    assert done.status_code == 200, done.text
    assert done.json()["replayed"] is False
    arrived = lot(factory, "PPM.26.000300", "1000", article=NVI[0], name=NVI[1])
    state = (journal(sessions), reserves(factory), _stock_rows(factory))
    again = take_keyed(client, key, item(NVI), versions_=seen)
    assert again.status_code == 200, again.text
    assert again.json()["replayed"] is True
    assert again.json()["message"] == done.json()["message"] == "«НВИ 1,5-4»: взято 400 шт — КБ1; не хватает: КБ2 — 300 шт."
    assert again.json()["items"] == done.json()["items"]
    assert [row["id"] for row in again.json()["requests"]] == [row["id"] for row in done.json()["requests"]]
    assert (journal(sessions), reserves(factory), _stock_rows(factory)) == state
    assert (reserved_on(factory, first.id), reserved_on(factory, arrived.id)) == (Decimal("400"), Decimal("0"))
    # Тот же ключ с другим телом — отказ, а не чужой результат.
    other = take_keyed(client, key, item(NVI, lot_id=str(arrived.id)), versions_=seen)
    assert other.status_code == 409 and "Ключ повтора" in other.json()["detail"]
    assert (journal(sessions), reserves(factory), _stock_rows(factory)) == state
    # Без ключа повтор не защищён: КБ2 получает пришедшую партию (двойного резерва нет — строку ограничивает потребность).
    unkeyed = take(client, item(NVI), versions_=seen)
    assert unkeyed.status_code == 200 and reserved_on(factory, arrived.id) == Decimal("300")


def test_a_refused_take_leaves_the_key_free(env):
    client, factory, _sessions = env
    nvi = lot(factory, "PPM.26.000272", "400", article=NVI[0], name=NVI[1])
    kb1 = kb_kit(client, "КБ1", (*NVI, "400", "шт"))
    key = str(uuid4())
    stale = {kb1["id"]: kb1["version"] + 1}
    assert take_keyed(client, key, item(NVI), versions_=stale).status_code == 409
    # Ничего не записано — повтор с тем же ключом снова сверяется, а не «отдаёт» несуществующий результат.
    assert take_keyed(client, key, item(NVI), versions_=stale).status_code == 409
    assert reserved_on(factory, nvi.id) == 0
    # Ключ не «сгорел»: то же нажатие с верными версиями (экран перечитан) проходит.
    assert take_keyed(client, key, item(NVI), versions_=versions(client)).status_code == 200
    assert reserved_on(factory, nvi.id) == Decimal("400")


# ── Блокировки: порядок записи и снятие PostgreSQL ──


def test_positions_are_written_in_key_order_whatever_order_the_screen_sends(env, monkeypatch):
    client, factory, _sessions = env
    lot(factory, "PPM.26.000272", "500", article=NVI[0], name=NVI[1])
    lot(factory, "OLD.26.0000996", "500", article=SPH[0], name=SPH[1])
    kb_kit(client, "КБ1", (*NVI, "100", "шт"), (*SPH, "100", "шт"))
    real = pick_items._fill_line_fifo
    written: list[str] = []

    def spy(request, line_id, *args, **kwargs):
        written.append(next(line.name for line in request.lines if line.id == line_id))
        return real(request, line_id, *args, **kwargs)

    monkeypatch.setattr(pick_items, "_fill_line_fifo", spy)
    expected = sorted([NVI, SPH], key=lambda pair: pick_items.item_key(*pair, "шт"))
    screen = [item(pair) for pair in reversed(expected)]  # экран прислал в обратном порядке
    assert take(client, *screen).status_code == 200
    assert written == [name for _article, name in expected]


@pytest.mark.parametrize("sqlstate", ["40P01", "40001"])
def test_a_deadlock_or_serialization_failure_is_409_repeat_not_500(env, monkeypatch, sqlstate):
    client, factory, sessions = env
    nvi = lot(factory, "PPM.26.000272", "500", article=NVI[0], name=NVI[1])
    kb_kit(client, "КБ1", (*NVI, "100", "шт"))

    class _PgError(Exception):
        pass

    orig = _PgError("deadlock detected")
    orig.sqlstate = sqlstate

    def aborted(*_args, **_kwargs):
        raise OperationalError("UPDATE warehouse_lots …", {}, orig)

    # Ошибка из глубины записи (после первых изменений в транзакции): 409, откат, не записано ничего.
    monkeypatch.setattr(pick_items, "_fill_line_fifo", aborted)
    response = take(client, item(NVI))
    assert response.status_code == 409 and response.json()["detail"] == "Склад изменился — повторите"
    assert reserved_on(factory, nvi.id) == 0 and journal(sessions) == Counter()


def test_other_database_errors_are_not_hidden(env, monkeypatch):
    def broken(*_args, **_kwargs):
        raise OperationalError("SELECT 1", {}, Exception("disk I/O error"))

    monkeypatch.setattr(fulfillment_api, "take_items", broken)
    with pytest.raises(OperationalError):
        TestClient(app, raise_server_exceptions=True).post(
            f"/api/issues/projects/{PROJECT}/take-items", json={"items": [item(NVI)], "versions": {}})


# ── «Нет на складе» на весь заказ одной командой ──


def absent(client, on: bool = True, versions_: dict | None = None):
    return client.post(f"/api/issues/projects/{PROJECT}/absent-items", json={
        "items": [item(NVI)], "absent": on, "versions": versions_ if versions_ is not None else versions(client)})


def _marks(factory) -> list[tuple[str, str, bool]]:
    with factory() as uow:
        return sorted((request.purpose.split(" · ")[1], line.name, line.absent)
                      for request in uow.fulfillment.open_requests() for line in request.lines)


def _events(sessions, event_type: str) -> list:
    with sessions() as session:
        return session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == event_type)).all()


def test_absent_marks_every_waiting_line_of_the_item_at_once_and_unmarks(env):
    client, factory, sessions = env
    kb1 = kb_kit(client, "КБ1", (*NVI, "400", "шт"))
    kb2 = kb_kit(client, "КБ2", (*NVI, "300", "шт"), ("DB9", "Разъём DB-9", "5", "шт"))
    response = absent(client)
    assert response.status_code == 200, response.text
    assert response.json()["message"] == "Отмечено «нет на складе»: НВИ 1,5-4, строк 2"
    assert _marks(factory) == [("КБ1", NVI[1], True), ("КБ2", NVI[1], True), ("КБ2", "Разъём DB-9", False)]
    assert {row["id"]: row["version"] for row in response.json()["requests"]} == {
        kb1["id"]: kb1["version"] + 1, kb2["id"]: kb2["version"] + 1}
    with sessions() as session:
        notices = session.scalars(
            select(OutboxMessageRow).where(OutboxMessageRow.topic == "notification.requested")).all()
    assert len(notices) == 2 and len(_events(sessions, "fulfillment.absent_marked")) == 2
    # Второе нажатие — менять нечего: ничего не пишется.
    again = absent(client)
    assert again.status_code == 200 and again.json()["changed"] == 0 and again.json()["requests"] == []
    assert len(_events(sessions, "fulfillment.absent_marked")) == 2
    cleared = absent(client, on=False)
    assert cleared.status_code == 200 and cleared.json()["changed"] == 2
    assert cleared.json()["message"] == "Снята отметка «нет на складе»: НВИ 1,5-4, строк 2"
    assert _marks(factory) == [("КБ1", NVI[1], False), ("КБ2", NVI[1], False), ("КБ2", "Разъём DB-9", False)]


def test_absent_is_all_or_nothing_and_checks_versions(env, monkeypatch):
    client, factory, sessions = env
    kb_kit(client, "КБ1", (*NVI, "400", "шт"))
    kb2 = kb_kit(client, "КБ2", (*NVI, "300", "шт"))
    seen = versions(client)
    stale = absent(client, versions_={**seen, kb2["id"]: kb2["version"] + 1})
    assert stale.status_code == 409
    assert stale.json()["detail"] == "Изменилась заявка КБ2 — обновлено, проверьте и повторите"
    real = pick_items.apply_absent
    calls = {"n": 0}

    def failing(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("сбой на второй КБ")
        return real(*args, **kwargs)

    monkeypatch.setattr(pick_items, "apply_absent", failing)
    with pytest.raises(RuntimeError):
        TestClient(app, raise_server_exceptions=True).post(
            f"/api/issues/projects/{PROJECT}/absent-items", json={"items": [item(NVI)], "versions": seen})
    assert calls["n"] == 2
    assert _marks(factory) == [("КБ1", NVI[1], False), ("КБ2", NVI[1], False)]
    assert _events(sessions, "fulfillment.absent_marked") == []


# ── `unit` у «ГРН на все КБ» ──


def test_bind_lots_with_a_unit_leaves_the_other_unit_waiting(env):
    client, factory, _sessions = env
    wire = lot(factory, "PPM.26.000154", "500", article=WIRE[0], name=WIRE[1], unit="м")
    kb_kit(client, "КБ1", (*WIRE, "210", "м"))
    kb_kit(client, "КБ2", (*WIRE, "4", "шт"))
    body = {"article": WIRE[0], "name": WIRE[1], "lot_ids": [str(wire.id)], "off_book": False}
    url = f"/api/issues/projects/{PROJECT}/bind-lots"
    # Без единицы позиции партия в метрах встречает строку в штуках — отказ.
    assert client.post(url, json={**body, "versions": versions(client)}).status_code == 422
    response = client.post(url, json={**body, "unit": "м", "versions": versions(client)})
    assert response.status_code == 200, response.text
    assert reserved_on(factory, wire.id) == Decimal("210")
    lines = reserves(factory)["lines"]
    assert ("КБ2", WIRE[1], Decimal("4"), Decimal("0"), "", False) in lines
    assert ("КБ1", WIRE[1], Decimal("210"), Decimal("210"), "PPM.26.000154", False) in lines
