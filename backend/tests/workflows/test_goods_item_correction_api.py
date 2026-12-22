"""«Исправить позицию…» по HTTP: права (полный доступ), окно, проверка → запись по отпечатку, отмена — и что после неё
отдают экраны «Приёмка с производства», окно отправки, «Данные отправок», PL / DN / этикетки коробов и статус проекта."""

from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.orm.exc import StaleDataError
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.production.infrastructure import SqlAlchemyPlanProjectRepository
from app.modules.shipping import api as shipping_api
from app.modules.production.plan import PlanProjectSnapshot
from app.shared.clock import moscow_now
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import create_schema
from app.workflows import goods_item_correction_api
from tests.workflows.item_correction_case import HEAD, PROJECT, REASON, STOREKEEPER, real_case

URL = "/api/shipping/item-corrections"


@pytest.fixture()
def shown():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    case = real_case(engine, sessionmaker(bind=engine, expire_on_commit=False, class_=Session))
    with case.shop.sessions.begin() as session:
        SqlAlchemyPlanProjectRepository(session).replace((
            PlanProjectSnapshot(imported_at=case.shop.clock, project=PROJECT, customer="ООО «Пример»"),))
    app.state.shipping_uow_factory = case.shop.factory
    app.dependency_overrides[moscow_now] = lambda: case.shop.tick()
    _as(HEAD, "admin")
    yield TestClient(app), case
    app.dependency_overrides.pop(authenticated_principal, None)
    app.dependency_overrides.pop(moscow_now, None)
    del app.state.shipping_uow_factory
    engine.dispose()


def _as(actor, level: str, permissions=None, **values) -> None:
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=actor, email="x@example.test", roles=frozenset({level}), permissions=permissions or {}, **values)


def _good_id(client, item: str) -> str:
    return next(good["id"] for good in client.get("/api/shipping/goods").json()["goods"] if good["item_index"] == item)


def _body(client, case, quantity="58", **values) -> dict:
    return {"grn": case.wrong, "to_good_id": _good_id(client, "КБ5"), "quantity": quantity, **values}


def _sent(places: list[dict]) -> list[dict]:
    """Места проверки в том виде, в каком их шлёт окно: без «станет»."""
    return [{key: place[key] for key in ("shipment_id", "place", "quantity")} for place in places]


def _apply(client, case, key="k1", **values):
    preview = client.post(f"{URL}/preview", json=_body(client, case, **values)).json()
    return client.post(URL, headers={"Idempotency-Key": key}, json={
        **_body(client, case, **values), "reason": REASON, "token": preview["token"], "places": _sent(preview["places"])})


def _shipment(client, case) -> dict:
    return client.get("/api/shipping/shipments", params={"shipment": str(case.shipment.id)}).json()["shipments"][0]


def test_only_full_access_corrects_and_a_token_never(shown):
    client, case = shown
    body = _body(client, case)
    write = {**body, "reason": REASON, "token": "t"}
    undo = {"version": 1, "reason": "r"}

    def answers() -> list[int]:
        return [client.get(URL, params={"grn": case.wrong}).status_code, client.post(f"{URL}/preview", json=body).status_code,
                client.post(URL, headers={"Idempotency-Key": "k"}, json=write).status_code,
                client.post(f"{URL}/{uuid4()}/undo/preview", json=undo).status_code, client.post(f"{URL}/{uuid4()}/undo", json=undo).status_code]

    # Правка обоих разделов отгрузки не даёт того, что даёт руководитель: как «Откатить приёмку» и историю закрытой.
    _as(STOREKEEPER, "foreman", {"shipping": "edit", "shipping_goods": "edit", "warehouse": "edit"})
    assert answers() == [403] * 5
    assert "руководитель" in client.get(URL, params={"grn": case.wrong}).json()["detail"]
    _as(HEAD, "admin", service=True, scopes=frozenset({"refs:write"}))
    assert answers() == [403] * 5
    _as(HEAD, "admin")
    assert answers() == [200, 200, 409, 404, 404]
    assert case.shop.counters("КБ5") == (2, 2, 2)


def test_window_preview_and_write_of_the_case(shown):
    client, case = shown
    seen = client.get(URL, params={"grn": f" {case.wrong} "}).json()
    assert (seen["act"]["grn"], seen["act"]["quantity"], seen["source"]["item_index"], seen["blocked"]) == (case.wrong, "58", "КБ7", "")
    assert (seen["act"]["available"], seen["available_note"]) == ("58", "")
    assert {item["item_index"] for item in seen["targets"]} == {f"КБ{number}" for number in range(1, 17)} - {"КБ7"}
    assert [(place["title"], place["place"], place["quantity"], place["of_act"], place["status"]) for place in seen["places"]] == [
        ("PL900К.2-1", 1, "2", "58", "Закрыта"), ("PL900К.2-1", 5, "15", "58", "Закрыта"), ("PL900К.2-1", 6, "15", "58", "Закрыта"),
        ("PL900К.2-1", 7, "14", "58", "Закрыта"), ("PL900К.2-1", 8, "14", "58", "Закрыта")]

    preview = client.post(f"{URL}/preview", json=_body(client, case)).json()
    assert (preview["id"], preview["applied"], preview["target_act"]["grn"]) == (None, False, None)
    assert preview["source"]["before"] == {"accepted": "60", "packed": "60", "sent": "60"}
    assert preview["source"]["after"] == {"accepted": "2", "packed": "2", "sent": "2"}
    assert preview["target"]["after"] == {"accepted": "60", "packed": "60", "sent": "60"}
    [change] = preview["shipments"]
    assert (change["title"], change["status"], change["places"]) == ("PL900К.2-1", "Закрыта", 16)
    first = case.shop.acts("КБ7")[0].grn
    assert change["lines"][0] == {"item_index": "КБ7", "before": {"requested": "60", "picked": "60", "grns": [first, case.wrong]},
                                  "after": {"requested": "2", "picked": "2", "grns": [first]}}
    assert [box["place"] for box in change["boxes"]] == [5, 6, 7, 8]
    assert change["boxes"][0] == {"place": 5, "before": [{"item_index": "КБ9", "quantity": "5"}, {"item_index": "КБ7", "quantity": "15"}],
                                  "after": [{"item_index": "КБ9", "quantity": "5"}, {"item_index": "КБ5", "quantity": "15"}]}
    assert preview["limits"] == [{"item_index": "КБ7", "before": "60", "after": "2"}, {"item_index": "КБ5", "before": "2", "after": "60"}]
    assert "УПД — вложенный файл, не меняется: проверьте его" in preview["warnings"]
    assert case.shop.counters("КБ5") == (2, 2, 2)

    done = _apply(client, case)
    assert done.status_code == 200, done.text
    assert (done.json()["applied"], done.json()["replayed"], done.json()["target_act"]["quantity"]) == (True, False, "58")
    again = client.post(URL, headers={"Idempotency-Key": "k1"}, json={
        **_body(client, case), "reason": REASON, "token": preview["token"], "places": _sent(preview["places"])})
    assert again.status_code == 200 and again.json()["replayed"] is True and again.json()["id"] == done.json()["id"]
    assert case.shop.counters("КБ5") == (60, 60, 60)


def test_every_screen_shows_the_corrected_shipment(shown):
    client, case = shown
    before = _shipment(client, case)
    assert "corrections" not in before  # не исправляли — ответ тот же, что до 0272
    first_act = case.shop.acts("КБ7")[0].grn
    done = _apply(client, case).json()

    # Окно отправки и «Данные отправок» (список отправок): статус и документы те же, строки, ГРН и короба — верные.
    after = _shipment(client, case)
    same = {key: value for key, value in after.items() if key not in {"lines", "boxes", "version", "corrections"}}
    assert same == {key: before[key] for key in same} and after["status"] == "Закрыта"
    lines = {line["item_index"]: line for line in after["lines"]}
    assert [(item, lines[item]["requested"], lines[item]["picked"], lines[item]["shortage"]) for item in ("КБ5", "КБ7")] == [
        ("КБ5", "60", "60", "0"), ("КБ7", "2", "2", "0")]
    assert lines["КБ5"]["grns"][1] == done["target_act"]["grn"] and case.wrong not in lines["КБ7"]["grns"]
    assert [[(item["item_index"], item["quantity"]) for item in box["items"]] for box in after["boxes"][4:8]] == [
        [("КБ9", "5"), ("КБ5", "15")], [("КБ5", "15"), ("КБ9", "5")], [("КБ10", "4"), ("КБ5", "14")], [("КБ5", "14"), ("КБ10", "6")]]
    [note] = after["corrections"]
    assert {key: note[key] for key in ("from", "to", "quantity", "total", "unit", "reason", "actor", "from_grn", "to_grn", "undone_at")} == {
        "from": "КБ7", "to": "КБ5", "quantity": "58", "total": "58", "unit": "шт", "reason": REASON, "actor": HEAD.name,
        "from_grn": case.wrong, "to_grn": done["target_act"]["grn"], "undone_at": None}
    listed = next(item for item in client.get("/api/shipping/shipments").json()["shipments"] if item["id"] == after["id"])
    assert listed == after

    # PL, DN и этикетки коробов строятся из отправки.
    pages = client.get(f"/api/shipping/shipments/{case.shipment.id}/print", params={"document": "pl"}).json()["forms"]
    assert [(row["item_index"], row["quantity"]) for row in pages[4]["rows"]] == [("КБ9", "5"), ("КБ5", "15")]
    assert done["target_act"]["grn"] in pages[4]["rows"][1]["batch"]
    [note_form] = client.get(f"/api/shipping/shipments/{case.shipment.id}/print", params={"document": "dn"}).json()["forms"]
    rows = {row["item_index"]: (row["quantity"], row["boxes"]) for row in note_form["rows"]}
    assert (rows["КБ5"], rows["КБ7"]) == (("60", "BXN 1, 5, 6, 7, 8"), ("2", "BXN 1"))
    labels = client.get(f"/api/shipping/shipments/{case.shipment.id}/labels").json()["labels"]
    assert [item["item_index"] for item in labels[4]["items"]] == ["КБ9", "КБ5"]

    # Статус проекта, акты и «Приёмка с производства»: КБ5 уехала целиком, КБ7 снова ждёт 58.
    status = {kb["item_index"]: kb for kb in client.get("/api/shipping/finished-goods/project", params={"project": PROJECT}).json()["kbs"]}
    assert [(status[item]["totals"], status[item]["journal_ok"], status[item]["shipments"][0]["picked"]) for item in ("КБ5", "КБ7")] == [
        ({"accepted": "60", "packed": "60", "shipped": "60"}, True, "60"), ({"accepted": "2", "packed": "2", "shipped": "2"}, True, "2")]
    old = client.get(f"/api/shipping/finished-goods/{_good_id(client, 'КБ7')}/acts").json()["acts"]
    new = client.get(f"/api/shipping/finished-goods/{_good_id(client, 'КБ5')}/acts").json()["acts"]
    assert [(act["quantity"], [note["to_grn"] for note in act.get("corrections", [])]) for act in old] == [
        ("2", []), ("0", [done["target_act"]["grn"]])]
    assert [(act["quantity"], [note["from_grn"] for note in act.get("corrections", [])]) for act in new] == [("2", []), ("58", [case.wrong])]
    intake = {row["item_index"]: row for row in client.get("/api/shipping/intake").json()["rows"]}
    assert "КБ5" not in intake
    assert (intake["КБ7"]["accepted"], intake["КБ7"]["packed"], intake["КБ7"]["sent"], intake["КБ7"]["needed"]) == ("2", "2", "2", "60")
    [left] = intake["КБ7"]["acts"]  # исправленного целиком акта в приёмке нет, у оставшегося — всё как до 0272
    assert left["grn"] == first_act and "corrections" not in left
    moves = client.get("/api/shipping/finished-goods/project", params={"project": PROJECT}).json()["moves"]
    assert {move["kind_label"] for move in moves if move["kind"] == "reassign"} == {"Исправление позиции"}


def test_the_intake_shows_a_correction_on_the_shelf_at_both_receipts(shown):
    """Штуки ещё на складе — отправки с записью нет: исправление видно у актов приёмки обеих КБ, а после отмены — у
    прежнего."""
    client, case = shown
    case.shop.accept(("КБ1", 10))
    act = case.shop.acts("КБ1")[-1].grn
    body = {"grn": act, "to_good_id": _good_id(client, "КБ2"), "quantity": "4"}
    preview = client.post(f"{URL}/preview", json=body).json()
    done = client.post(URL, headers={"Idempotency-Key": "k"}, json={
        **body, "reason": "на полке другая", "token": preview["token"], "places": _sent(preview["places"])}).json()
    # «Станет» на складе — со штуками, которые там уже лежали: у КБ1 из 10 осталось 6, у КБ2 своих на складе не было.
    assert preview["places"] == [{"shipment_id": None, "place": None, "quantity": "4", "after": [
        {"item_index": "КБ1", "quantity": "6"}, {"item_index": "КБ2", "quantity": "4"}]}]
    assert (preview["on_stock"], preview["shipments"]) == ("4", [])

    def notes() -> dict[str, tuple[str, list]]:
        return {row["grn"]: (row["quantity"], [(note["from"], note["to"], note["quantity"], note["undone_at"] is None)
                                               for note in row.get("corrections", [])])
                for item in client.get("/api/shipping/intake").json()["rows"] if item["item_index"] in ("КБ1", "КБ2")
                for row in item["acts"]}

    shown_now = notes()
    assert shown_now[act] == ("6", [("КБ1", "КБ2", "4", True)])
    assert shown_now[done["target_act"]["grn"]] == ("4", [("КБ1", "КБ2", "4", True)])
    assert client.post(f"{URL}/{done['id']}/undo", json={"version": 1, "reason": "та и была"}).status_code == 200
    after = notes()
    assert after[act] == ("10", [("КБ1", "КБ2", "4", False)]) and done["target_act"]["grn"] not in after


def test_what_a_place_will_hold_comes_from_the_server_with_the_pieces_already_there(shown):
    """Отправка без раскладки и склад: «станет» — вместе со штуками верной КБ, которые там уже лежат. `shipment_id` — откуда
    открыли окно: предлагаются её штуки."""
    client, case = shown
    shop = case.shop
    shop.register("КБ21", 40), shop.register("КБ22", 40)
    shop.accept(("КБ21", 30), ("КБ22", 5))
    shipment = shop.pack(("КБ21", 20), ("КБ22", 2))
    body = {"grn": shop.acts("КБ21")[0].grn, "to_good_id": _good_id(client, "КБ22"), "quantity": "15"}
    usual = client.post(f"{URL}/preview", json=body).json()["places"]
    assert [(place["shipment_id"] is None, place["quantity"], [(item["item_index"], item["quantity"]) for item in place["after"]]) for place in usual] == [
        (True, "10", [("КБ22", "13")]), (False, "5", [("КБ21", "15"), ("КБ22", "7")])]
    [own] = client.post(f"{URL}/preview", json={**body, "shipment_id": str(shipment.id)}).json()["places"]
    assert (own["shipment_id"], own["quantity"], [item["quantity"] for item in own["after"]]) == (str(shipment.id), "15", ["5", "17"])


def test_a_command_response_without_corrections_does_not_carry_an_empty_list(shown):
    """Ответы команд отправки `corrections` не несут: экран, который сливает их со списком, не потеряет исправление."""
    client, case = shown
    _apply(client, case)
    current = _shipment(client, case)
    answer = client.post(f"/api/shipping/shipments/{case.shipment.id}/history-correction", json={
        "version": current["version"], "contact": "Петров", "reason": "уточнили", "source": "письмо"})
    assert answer.status_code == 200 and "corrections" not in answer.json()["shipment"]
    assert len(_shipment(client, case)["corrections"]) == 1


def test_undo_over_http_and_the_answers_in_words(shown):
    client, case = shown
    before = _shipment(client, case)
    done = _apply(client, case).json()
    url = f"{URL}/{done['id']}/undo"
    preview = client.post(f"{url}/preview", json={"version": 1, "reason": "проверка"})
    assert preview.status_code == 200 and preview.json()["applied"] is False and preview.json()["undo"] is True
    assert preview.json()["source"]["after"] == {"accepted": "60", "packed": "60", "sent": "60"}
    stale = client.post(url, json={"version": 7, "reason": "не то"})
    assert stale.status_code == 409 and stale.json()["code"] == "stale"
    undone = client.post(url, json={"version": 1, "reason": "не то"})
    assert undone.status_code == 200 and undone.json()["undone"] is True
    after = _shipment(client, case)
    assert {key: value for key, value in after.items() if key not in {"version", "corrections"}} == {
        key: value for key, value in before.items() if key not in {"version", "corrections"}}
    assert (after["corrections"][0]["undone_by"], after["corrections"][0]["undo_reason"]) == (HEAD.name, "не то")
    twice = client.post(url, json={"version": 2, "reason": "ещё раз"})
    assert twice.status_code == 409 and twice.json() == {"detail": "Исправление уже отменено"}  # без кода: обновление не поможет


def test_refusals_carry_words_and_the_right_status(shown):
    client, case = shown
    assert client.get(URL, params={"grn": "FRX.26.999999"}).status_code == 404
    over = client.post(f"{URL}/preview", json=_body(client, case, quantity="59"))
    assert over.status_code == 422 and "58 шт, а исправить просят 59" in over.json()["detail"]
    same = client.post(f"{URL}/preview", json={**_body(client, case), "to_good_id": _good_id(client, "КБ7")})
    assert same.status_code == 422 and "другую КБ" in same.json()["detail"]
    missing = client.post(f"{URL}/preview", json={**_body(client, case), "to_good_id": str(uuid4())})
    assert missing.status_code == 404
    places = [{"shipment_id": str(case.shipment.id), "place": 5, "quantity": "15"}]
    short = client.post(f"{URL}/preview", json=_body(client, case, places=places))
    assert short.status_code == 422 and "выбрано 15 шт, а исправляется 58" in short.json()["detail"]
    for bad in ({"quantity": "0"}, {"quantity": "-1"}, {"extra": 1}, {"places": [{"place": 0, "quantity": "1"}]}):
        assert client.post(f"{URL}/preview", json={**_body(client, case), **bad}).status_code == 422
    blank = client.post(URL, headers={"Idempotency-Key": "k"}, json={**_body(client, case), "reason": "   ", "token": "t"})
    assert blank.status_code == 422 and "причину" in blank.json()["detail"]
    old = client.post(URL, headers={"Idempotency-Key": "k"}, json={**_body(client, case), "reason": REASON, "token": "старый"})
    assert old.status_code == 409 and old.json()["code"] == "stale"
    assert client.post(URL, json={**_body(client, case), "reason": REASON, "token": "t"}).status_code == 422  # без ключа повтора
    assert case.shop.counters("КБ5") == (2, 2, 2)


class _Refused(Exception):
    """Отказ драйвера PostgreSQL с кодом."""

    def __init__(self, sqlstate: str):
        super().__init__(sqlstate)
        self.sqlstate = sqlstate


STALE = "Данные изменились: обновите окно"


@pytest.mark.parametrize(("failure", "words"), [
    (IntegrityError("INSERT", {}, Exception("unique")), STALE), (StaleDataError("0 строк вместо одной"), STALE),
    (OperationalError("UPDATE", {}, _Refused("40P01")), goods_item_correction_api.RETRY_LATER),
    (OperationalError("UPDATE", {}, _Refused("40001")), goods_item_correction_api.RETRY_LATER),
], ids=["unique", "version", "deadlock", "serialization"])
def test_a_lost_race_asks_to_look_again_and_repeat(shown, monkeypatch, failure, words):
    """Вторую из двух операций сразу база остановила сама: 409 с `code: "stale"` — окно перечитает данные и повторит."""
    client, case = shown

    def lost(*_args, **_options):
        raise failure

    body = {**_body(client, case), "reason": REASON, "token": "t"}
    monkeypatch.setattr(goods_item_correction_api, "correct", lost)
    monkeypatch.setattr(goods_item_correction_api, "undo", lost)
    for answer in (client.post(f"{URL}/preview", json=_body(client, case)), client.post(URL, headers={"Idempotency-Key": "k"}, json=body),
                   client.post(f"{URL}/{uuid4()}/undo", json={"version": 1, "reason": "r"})):
        assert (answer.status_code, answer.json()) == (409, {"detail": words, "code": "stale"})


def test_another_database_failure_is_not_called_a_race(shown, monkeypatch):
    client, case = shown

    def broken(*_args, **_options):
        raise OperationalError("SELECT", {}, _Refused("57P01"))

    monkeypatch.setattr(goods_item_correction_api, "correct", broken)
    with pytest.raises(OperationalError):
        client.post(f"{URL}/preview", json=_body(client, case))


@pytest.mark.parametrize("sqlstate", ["40P01", "40001"])
def test_a_shipping_rollback_that_lost_the_race_is_told_to_repeat(shown, monkeypatch, sqlstate):
    """Откат отгрузки и исправление ждали друг друга, PostgreSQL снял откат: человеку — «повторите», а не сбой сервера."""
    client, case = shown

    def killed(*_args, **_options):
        raise OperationalError("UPDATE", {}, _Refused(sqlstate))

    url, body = f"/api/shipping/shipments/{case.shipment.id}/unship", {"version": case.shipment.version, "reason": "не уехала"}
    monkeypatch.setattr(shipping_api, "rollback_shipped", killed)
    answer = client.post(url, json=body)
    assert (answer.status_code, answer.json()["detail"]) == (409, "Эти данные сейчас меняет другая операция — повторите действие")
    sqlstate = "57P01"  # сервер базы остановлен — это не гонка, прятать нельзя
    with pytest.raises(OperationalError):
        client.post(url, json=body)


def test_correction_time_does_not_move_the_shipping_date(shown):
    client, case = shown
    case.shop.clock += timedelta(days=9)
    _apply(client, case)
    assert _shipment(client, case)["shipped_at"] == case.shipment.shipped_at.isoformat()
