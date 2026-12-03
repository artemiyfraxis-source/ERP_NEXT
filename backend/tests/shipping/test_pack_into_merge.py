"""Упаковка в существующую отправку и объединение двух открытых отправок (владелец 03.12.2026: «странно, почему оно
разделилось, если мы это одним лотом отправляем — так не должно быть»)."""

from decimal import Decimal

from sqlalchemy import select

from app.db_integrity import take_snapshot
from app.modules.shipping.infrastructure import FinishedGoodRow, ShipmentLineLotRow
from app.shared.persistence import AuditEventRow
from tests.shipping.test_project_ship import (  # noqa: F401 — env — фикстура
    ADMIN, MANAGER, PROJECT, STOREKEEPER, _as, _body, _card, _decide, _ship, _snapshot, _stock, env,
)
from tests.shipping.test_stock_lot_transfer import client, shop  # noqa: F401 — фикстуры запаса без заказа


def _goods(client) -> dict:
    return {good["item_index"]: good for good in client.get("/api/shipping/goods").json()["goods"]
            if good["project"] == PROJECT}


def _shipment(client, shipment_id: str) -> dict:
    found = [item for item in client.get("/api/shipping/shipments").json()["shipments"] if item["id"] == shipment_id]
    assert found, shipment_id
    return found[0]


def _into(target: dict) -> dict:
    return {"shipment_id": target["id"], "shipment_version": target["version"]}


def _integrity_zero(sessions) -> None:
    counts = take_snapshot(sessions.kw["bind"])["counts"]
    assert {key: value for key, value in counts.items() if value} == {}


def _packed_totals(sessions) -> dict:
    with sessions() as session:
        return {row.item_index: Decimal(row.shipped) for row in session.scalars(select(FinishedGoodRow))}


def _first_pack(client):
    """КБ2 упакована вчера (PL-1), сегодня принята КБ1 — тот же получатель, СДЭК, ЭДО."""
    _stock(client, "КБ1", "6"), _stock(client, "КБ2", "4")
    _card(client, shipping_point="Москва, ул. Складская 1", terms="ДОСТАВКА ТК", carrier="СДЭК", upd_type="ЭДО")
    _decide(client)
    _as(STOREKEEPER)
    first = _ship(client, _body([(_goods(client)["КБ2"], "4")], addressee_version=1), key="kb2")
    assert first.status_code == 200, first.text
    return first.json()["shipment"]


def test_pack_into_existing_adds_line_keeps_pl_dn_appends_place_and_replays(env):
    client, sessions = env
    target = _first_pack(client)
    assert (target["status"], target["pl_number"], target["dn_number"]) == ("Упакована", "PL591К.3-1", "DN591К.3-1")
    body = _body([(_goods(client)["КБ1"], "6")], addressee_version=1, **_into(target))
    made = _ship(client, body, key="kb1")
    assert made.status_code == 200, made.text
    result = made.json()
    shipment = result["shipment"]

    assert (result["added"], result["reissued"], result["replayed"]) == (True, True, False)
    assert shipment["id"] == target["id"]
    assert (shipment["status"], shipment["pl_number"], shipment["dn_number"]) == ("Упакована", "PL591К.3-1", "DN591К.3-1")
    assert sorted((line["item_index"], line["picked"]) for line in shipment["lines"]) == [("КБ1", "6"), ("КБ2", "4")]
    # Прежнее — первым местом (раскладки не было), добавленное — новым местом в конец.
    assert [[(item["item_index"], item["quantity"]) for item in box["items"]] for box in shipment["boxes"]] == [
        [("КБ2", "4")], [("КБ1", "6")]]
    assert len([item for item in client.get("/api/shipping/shipments").json()["shipments"]]) == 1
    assert _packed_totals(sessions) == {"КБ1": Decimal("6"), "КБ2": Decimal("4")}
    printed = client.get(f"/api/shipping/shipments/{target['id']}/print", params={"document": "pl"})
    assert printed.status_code == 200, printed.text
    assert "КБ1" in printed.text and "КБ2" in printed.text
    _integrity_zero(sessions)

    before = _snapshot(sessions)
    again = _ship(client, body, key="kb1")
    assert again.status_code == 200, again.text
    assert (again.json()["replayed"], again.json()["added"], again.json()["shipment"]["id"]) == (True, True, target["id"])
    assert _snapshot(sessions) == before
    other = _ship(client, {**body, "shipment_version": shipment["version"]}, key="kb1")
    assert other.status_code == 409 and "ключ повтора" in other.json()["detail"]
    with sessions() as session:
        events = list(session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == "shipping.pieces_added")))
    assert len(events) == 1 and events[0].details["reissue"] is True


def test_pack_into_line_of_same_kb_grows_requested_only_beyond_outstanding(env):
    client, sessions = env
    _stock(client, "КБ1", "10")
    _card(client, shipping_point="Москва", upd_type="ЭДО")
    _decide(client)
    _as(STOREKEEPER)
    target = _ship(client, _body([(_goods(client)["КБ1"], "3")], addressee_version=1), key="a").json()["shipment"]
    made = _ship(client, _body([(_goods(client)["КБ1"], "5")], addressee_version=1, **_into(target)), key="b")
    assert made.status_code == 200, made.text
    lines = made.json()["shipment"]["lines"]
    assert [(line["requested"], line["picked"], line["shortage"]) for line in lines] == [("8", "8", "0")]
    assert sum(Decimal(lot["quantity"]) for lot in lines[0]["lots"]) == Decimal("8")
    assert _packed_totals(sessions) == {"КБ1": Decimal("8")}
    _integrity_zero(sessions)


def test_pack_into_is_refused_for_other_delivery_shipped_target_or_other_project(env):
    client, sessions = env
    target = _first_pack(client)
    _as(MANAGER)
    # КБ1 едет на другой адрес — в PL-1 её не положить.
    saved = client.put("/api/shipping/item-addressee", json={
        "project": PROJECT, "item_index": "КБ1", "version": 0, "fields": {"shipping_point": "Казань"}, "inherit": [],
    })
    assert saved.status_code == 200, saved.text
    _as(ADMIN)
    foreign = client.post("/api/shipping/goods", json={
        "project": "777К.1", "item_index": "КБ1", "customer": "Другой", "name": "Жгут", "ordered": "5", "unit": "шт",
    }).json()["good"]
    foreign = client.post(f"/api/shipping/goods/{foreign['id']}/accept", json={
        "confirm_beyond_tasks": True, "version": foreign["version"], "quantity": "5"}).json()["good"]
    _as(STOREKEEPER)
    before = _snapshot(sessions)
    other = _ship(client, _body([(_goods(client)["КБ1"], "2")], addressee_version=1, **_into(target)), key="x1")
    assert other.status_code == 422 and "адрес" in other.json()["detail"], other.text
    assert _snapshot(sessions) == before

    # Отправка другого проекта.
    wrong = _ship(client, {"project": "777К.1", "addressee_version": 0, "lines": [
        {"good_id": foreign["id"], "version": foreign["version"], "quantity": "1"}], **_into(target)}, key="x2")
    assert wrong.status_code == 422 and "другого проекта" in wrong.json()["detail"], wrong.text
    # Срок, УПД и «Отгрузить» в чужую отправку не передаются.
    assert _ship(client, _body([(_goods(client)["КБ2"], "1")], addressee_version=1, ship=True, **_into(target)),
                 key="x3").status_code == 422
    assert _snapshot(sessions) == before


def test_pack_into_shipped_or_stale_target_is_refused(env):
    client, sessions = env
    target = _first_pack(client)
    stale = _ship(client, _body([(_goods(client)["КБ1"], "1")], addressee_version=1,
                                shipment_id=target["id"], shipment_version=target["version"] - 1), key="y1")
    assert stale.status_code == 409, stale.text
    _as(ADMIN)
    shipped = client.post(f"/api/shipping/shipments/{target['id']}/ship", json={
        "version": target["version"], "missing_reason": "тест", "ship_date": "2026-09-22"})
    assert shipped.status_code == 200, shipped.text
    current = _shipment(client, target["id"])
    assert current["status"] in {"Отгружена", "Закрыта"}
    _as(STOREKEEPER)
    refused = _ship(client, _body([(_goods(client)["КБ1"], "1")], addressee_version=1, **_into(current)), key="y2")
    assert refused.status_code == 422 and "упакуйте новой отправкой" in refused.json()["detail"], refused.text


def test_merge_moves_lines_lots_boxes_and_cancels_source(env):
    client, sessions = env
    first = _first_pack(client)
    second = _ship(client, _body([(_goods(client)["КБ1"], "6")], addressee_version=1), key="kb1-new").json()["shipment"]
    assert second["pl_number"] == "PL591К.3-2"
    totals = _packed_totals(sessions)
    with sessions() as session:
        lots_before = sorted((row.grn, str(Decimal(row.quantity))) for row in session.scalars(select(ShipmentLineLotRow)))

    merged = client.post(f"/api/shipping/shipments/{second['id']}/merge", json={
        "version": second["version"], "into_id": first["id"], "into_version": first["version"]})
    assert merged.status_code == 200, merged.text
    shipment = merged.json()["shipment"]
    assert shipment["id"] == first["id"] and shipment["pl_number"] == "PL591К.3-1"
    assert sorted((line["item_index"], line["picked"]) for line in shipment["lines"]) == [("КБ1", "6"), ("КБ2", "4")]
    # Каждая бывшая отправка — своим местом (раскладки не было — всё её набранное одним местом).
    assert [[item["item_index"] for item in box["items"]] for box in shipment["boxes"]] == [["КБ2"], ["КБ1"]]
    source = _shipment(client, second["id"])
    assert source["status"] == "Отменена" and "Объединена с PL591К.3-1" in source["note"]
    assert all(line["picked"] == "0" and not line["lots"] for line in source["lines"])
    assert _packed_totals(sessions) == totals
    with sessions() as session:
        lots_after = sorted((row.grn, str(Decimal(row.quantity))) for row in session.scalars(select(ShipmentLineLotRow)))
    assert lots_after == lots_before
    _integrity_zero(sessions)

    # Отменённую второй раз не объединить; устаревшая версия — 409.
    again = client.post(f"/api/shipping/shipments/{second['id']}/merge", json={
        "version": source["version"], "into_id": first["id"], "into_version": shipment["version"]})
    assert again.status_code == 422
    stale = client.post(f"/api/shipping/shipments/{first['id']}/merge", json={
        "version": first["version"], "into_id": second["id"], "into_version": source["version"]})
    assert stale.status_code == 409


def test_merge_same_kb_sums_into_one_line_and_cancel_returns_both_raises(env):
    client, sessions = env
    _stock(client, "КБ1", "10")
    _card(client, shipping_point="Москва", upd_type="ЭДО")
    _as(STOREKEEPER)
    one = _ship(client, _body([(_goods(client)["КБ1"], "3")], addressee_version=1), key="a").json()["shipment"]
    two = _ship(client, _body([(_goods(client)["КБ1"], "4")], addressee_version=1), key="b").json()["shipment"]
    permission = client.get("/api/shipping/project-pack-permissions", params={"project": PROJECT}).json()["permissions"][0]
    assert Decimal(permission["quantity"]) == Decimal("7")
    merged = client.post(f"/api/shipping/shipments/{two['id']}/merge", json={
        "version": two["version"], "into_id": one["id"], "into_version": one["version"]}).json()["shipment"]
    assert [(line["requested"], line["picked"]) for line in merged["lines"]] == [("7", "7")]
    assert [lot["quantity"] for lot in merged["lines"][0]["lots"]] == ["7"]
    _integrity_zero(sessions)

    _as(MANAGER)
    cancelled = client.post(f"/api/shipping/shipments/{one['id']}/cancel", json={"version": merged["version"]})
    assert cancelled.status_code == 200, cancelled.text
    assert _packed_totals(sessions) == {"КБ1": Decimal("0")}
    permission = client.get("/api/shipping/project-pack-permissions", params={"project": PROJECT}).json()["permissions"][0]
    # Отмена итоговой отдаёт и свой подъём лимита, и пришедший с объединённой.
    assert Decimal(permission["quantity"]) == Decimal("0")
    _integrity_zero(sessions)


def test_merge_refused_for_other_delivery(env):
    client, sessions = env
    first = _first_pack(client)
    second = _ship(client, _body([(_goods(client)["КБ1"], "2")], addressee_version=1), key="b").json()["shipment"]
    changed = client.put(f"/api/shipping/shipments/{second['id']}/head", json={
        "version": second["version"], "shipping_point": "Казань"})
    assert changed.status_code == 200, changed.text
    second = changed.json()["shipment"]
    before = _snapshot(sessions)
    refused = client.post(f"/api/shipping/shipments/{second['id']}/merge", json={
        "version": second["version"], "into_id": first["id"], "into_version": first["version"]})
    assert refused.status_code == 422 and "адрес" in refused.json()["detail"], refused.text
    assert _snapshot(sessions) == before


def _upd(client, shipment: dict, number: str) -> dict:
    saved = client.put(f"/api/shipping/shipments/{shipment['id']}/documents", json={
        "version": shipment["version"], "upd_type": "ЭДО", "upd_number": number, "upd_date": "2026-09-22",
        "upd_url": "", "track_number": ""})
    assert saved.status_code == 200, saved.text
    return saved.json()["shipment"]


def test_pack_into_a_shipment_with_upd_warns_to_check_the_upd(env):
    client, sessions = env
    target = _upd(client, _first_pack(client), "599")
    body = _body([(_goods(client)["КБ1"], "6")], addressee_version=1, **_into(target))
    made = _ship(client, body, key="kb1")
    assert made.status_code == 200, made.text
    assert made.json()["warning"] == "Проверьте УПД № 599 — в нём должны быть и новые КБ (КБ1)"
    assert made.json()["shipment"]["upd_number"] == "599"
    again = _ship(client, body, key="kb1")
    assert again.json()["replayed"] is True and again.json()["warning"] == made.json()["warning"]


def test_pack_into_reissues_only_existing_documents_no_new_dn(env):
    client, sessions = env
    _stock(client, "КБ1", "6"), _stock(client, "КБ2", "4")
    _card(client, shipping_point="Москва", upd_type="ЭДО")
    _decide(client)
    _as(STOREKEEPER)
    packed = client.post("/api/shipping/project-pack", json={"project": PROJECT, "lines": [
        {"good_id": _goods(client)["КБ2"]["id"], "quantity": "4"}]})
    assert packed.status_code == 200, packed.text
    target = packed.json()["shipment"]
    pl = client.post(f"/api/shipping/shipments/{target['id']}/issue-document", json={"version": target["version"], "document": "pl"})
    assert pl.status_code == 200, pl.text
    target = pl.json()["shipment"]
    assert target["pl_number"] and not target["dn_number"]
    made = _ship(client, _body([(_goods(client)["КБ1"], "2")], addressee_version=1, **_into(target)), key="no-dn")
    assert made.status_code == 200, made.text
    shipment = made.json()["shipment"]
    assert (shipment["status"], shipment["pl_number"], shipment["dn_number"]) == ("Упакована", target["pl_number"], "")
    _integrity_zero(sessions)


def test_merge_refuses_when_only_one_side_has_upd_and_carries_the_note(env):
    client, sessions = env
    first = _first_pack(client)
    second = _ship(client, _body([(_goods(client)["КБ1"], "2")], addressee_version=1), key="b").json()["shipment"]
    first = _upd(client, first, "599")
    before = _snapshot(sessions)
    refused = client.post(f"/api/shipping/shipments/{second['id']}/merge", json={
        "version": second["version"], "into_id": first["id"], "into_version": first["version"]})
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == ("У PL591К.3-1 есть УПД № 599, у PL591К.3-2 нет — объединение изменит состав УПД; "
                                        "сначала приведите УПД к одному")
    assert _snapshot(sessions) == before

    second = _upd(client, second, "599")
    noted = client.put(f"/api/shipping/shipments/{second['id']}/head", json={"version": second["version"], "note": "хрупкое"})
    assert noted.status_code == 200, noted.text
    second = noted.json()["shipment"]
    merged = client.post(f"/api/shipping/shipments/{second['id']}/merge", json={
        "version": second["version"], "into_id": first["id"], "into_version": first["version"]})
    assert merged.status_code == 200, merged.text
    assert merged.json()["shipment"]["note"].endswith("из PL591К.3-2: хрупкое")
    assert merged.json()["shipment"]["upd_number"] == "599"
    _integrity_zero(sessions)


def test_merge_keeps_stock_transfer_lots_with_their_source(shop, client):
    from tests.shipping.test_stock_lot_transfer import _accept, _clean, _lot, _register, _request
    engine, _sessions, factory = shop
    good = _register(factory)
    lot = _lot(factory, 5)
    _accept(factory, good.id, 2)
    one = _request(client, [{"good_id": str(good.id), "quantity": "3"}],
                   [{"lot_id": str(lot.id), "good_id": str(good.id), "quantity": "3"}], key="r1")
    assert one.status_code == 200, one.text
    two = _request(client, [{"good_id": str(good.id), "quantity": "2"}], [], key="r2")
    assert two.status_code == 200, two.text
    one, two = one.json()["shipment"], two.json()["shipment"]
    assert [lot_["transfer_id"] is not None for lot_ in one["lines"][0]["lots"]] == [True]
    merged = client.post(f"/api/shipping/shipments/{two['id']}/merge", json={
        "version": two["version"], "into_id": one["id"], "into_version": one["version"]})
    assert merged.status_code == 200, merged.text
    [line] = merged.json()["shipment"]["lines"]
    assert line["picked"] == "5"
    assert sorted((lot_["quantity"], lot_["transfer_id"] is not None) for lot_ in line["lots"]) == [("2", False), ("3", True)]
    _clean(engine)


def test_merge_allows_the_same_upd_uploaded_twice_as_two_files(env):
    """503К.7 (03.12.2026): УПД № 599 от одной даты загружен в обе отправки отдельными файлами — это один УПД,
    объединение разрешено, у итоговой остаётся её файл; другой № или другая дата — отказ."""
    client, sessions = env
    first = _upd(client, _first_pack(client), "599")
    second = _upd(client, _ship(client, _body([(_goods(client)["КБ1"], "2")], addressee_version=1), key="b").json()["shipment"], "599")
    with sessions() as session:
        from app.modules.shipping.infrastructure import ShipmentRow
        for shipment_id, url in ((first["id"], "/api/shipping/files/a"), (second["id"], "/api/shipping/files/b")):
            from uuid import UUID
            session.get(ShipmentRow, UUID(shipment_id)).upd_url = url
        session.commit()
    listed = {item["id"]: item for item in client.get("/api/shipping/shipments").json()["shipments"]}
    target, source = listed[first["id"]], listed[second["id"]]
    assert target["upd_url"] != source["upd_url"]
    merged = client.post(f"/api/shipping/shipments/{source['id']}/merge", json={
        "version": source["version"], "into_id": target["id"], "into_version": target["version"]})
    assert merged.status_code == 200, merged.text
    assert merged.json()["shipment"]["upd_url"] == target["upd_url"]
    _integrity_zero(sessions)
