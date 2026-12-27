from dataclasses import replace
from datetime import date, datetime, timedelta
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select, update
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.shipping.infrastructure import ProjectAddresseeRow, SqlAlchemyShippingUnitOfWork
from app.shared.clock import shop_now
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import AuditEventRow, OutboxMessageRow, create_schema
from tests.factories import Actor


@pytest.fixture()
def shipping_api():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    app.state.shipping_uow_factory = lambda: SqlAlchemyShippingUnitOfWork(sessions)
    actor = Actor(id=UUID("10000000-0000-0000-0000-000000000001"), name="Администратор", department="ERP")
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=actor, email="admin@example.test", roles=frozenset({"admin"}), permissions={"shipping": "edit"},
    )
    app.dependency_overrides[shop_now] = lambda: datetime(2026, 9, 22, 9, 0)
    yield TestClient(app)
    app.dependency_overrides.pop(authenticated_principal, None)
    app.dependency_overrides.pop(shop_now, None)
    del app.state.shipping_uow_factory
    engine.dispose()


def decide_pack(client, project: str = "591К.3") -> dict:
    """Grant explicit ordered ceilings for the known fixture KBs, without changing stock."""
    goods = [good for good in client.get("/api/shipping/goods").json()["goods"] if good["project"] == project]
    assert goods, f"No fixture KBs for {project}"
    current = client.get("/api/shipping/project-pack-permissions", params={"project": project}).json()["permissions"]
    versions = {item["item_index"]: item["version"] for item in current}
    response = client.post("/api/shipping/project-pack-permissions", json={
        "project": project, "lines": [{"item_index": good["item_index"], "quantity": good["ordered"],
                                       "version": versions.get(good["item_index"], 0)} for good in goods],
    })
    assert response.status_code == 200, response.text
    return client.get("/api/shipping/project-addressee", params={"project": project}).json()["addressee"]


def permit_fixture_goods(client):
    for project in {good["project"] for good in client.get("/api/shipping/goods").json()["goods"]}:
        decide_pack(client, project)


def comment_notifications():
    with app.state.shipping_uow_factory() as uow:
        return [row.payload for row in uow.session.query(OutboxMessageRow) if "warehouse-comment" in row.idempotency_key]


def test_bulk_project_card_readiness_includes_virtual_defaults_without_writes(shipping_api):
    client = shipping_api
    client.put("/api/shipping/project-addressee", json={"project": "PART", "receiver": "Получатель"})
    client.put("/api/shipping/project-addressee", json={
        "project": "PICKUP", "receiver": "Получатель", "phone": "+7 900 000-00-01", "terms": "САМОВЫВОЗ", "upd_type": "ЭДО",
        "upd_number": "УПД-1",
    })
    params = [("project", project) for project in ["EMPTY", "PART", "PICKUP", "EMPTY"]]
    response = client.get("/api/shipping/project-addressees", params=params)
    assert response.status_code == 200, response.text
    cards = {card["project"]: card for card in response.json()["addressees"]}
    assert len(response.json()["addressees"]) == 3
    assert cards["EMPTY"]["version"] == 0
    assert cards["EMPTY"]["dispatch_gaps"] == ["условия доставки", "организация", "телефон получателя", "адрес доставки", "тип УПД"]
    assert cards["EMPTY"]["dispatch_gap_codes"] == ["terms", "receiver", "phone", "shipping_point", "upd_type"]
    assert cards["PART"]["dispatch_gaps"] == ["условия доставки", "телефон получателя", "адрес доставки", "тип УПД"]
    assert cards["PICKUP"]["dispatch_gaps"] == [] and cards["PICKUP"]["dispatch_gap_codes"] == []
    assert "ready_to_ship" not in cards["PICKUP"]
    assert {card["project"] for card in client.get("/api/shipping/project-addressees").json()["addressees"]} == {"PART", "PICKUP"}
    assert client.get("/api/shipping/project-addressee", params={"project": "EMPTY"}).json()["addressee"]["dispatch_gaps"] == cards["EMPTY"]["dispatch_gaps"]


def _stored_carrier(client, project: str, carrier: str) -> dict:
    """Карточка со старым перевозчиком: «Самовывоз» перевозчиком сервер больше не принимает, но такие записи лежат."""
    with app.state.shipping_uow_factory() as uow:
        uow.session.execute(update(ProjectAddresseeRow).where(ProjectAddresseeRow.project == project).values(carrier=carrier))
        uow.commit()
    return client.get("/api/shipping/project-addressee", params={"project": project}).json()["addressee"]


def test_project_card_readiness_is_not_shipment_readiness_or_pack_permission(shipping_api):
    client = shipping_api
    for carrier in ["Свой курьер", "Свой курьер до клиента", "Самовывоз"]:
        project = carrier
        client.put("/api/shipping/project-addressee", json={
            "project": project, "receiver": "Получатель", "phone": "+7 900 000-00-01", "upd_type": "БУМАГА"})
        card = _stored_carrier(client, project, carrier)
        assert card["dispatch_gaps"] == (["условия доставки", "№ УПД", "файл УПД"] if carrier == "Самовывоз"
                                         else ["условия доставки", "адрес доставки", "№ УПД", "файл УПД"])
        assert not card["pack_decided"]
    # Старый флаг «упаковывать» (0162) снят вместе с маршрутом: упаковку разрешают лимиты по КБ (0169).
    refused = client.post("/api/shipping/project-pack-decision", json={"project": "EMPTY", "version": 0, "decided": True})
    assert refused.status_code in {404, 405}
    untouched = client.get("/api/shipping/project-addressee", params={"project": "EMPTY"}).json()["addressee"]
    assert not untouched["pack_decided"] and untouched["dispatch_gaps"]


def test_bulk_project_cards_filter_in_sql_instead_of_reading_unrelated_cards(shipping_api):
    from app.modules.shipping.domain import ProjectAddressee
    with app.state.shipping_uow_factory() as uow:
        for index in range(12):
            uow.addressees.add(ProjectAddressee(project=f"P{index:02}", version=1))
        uow.commit()
        engine = uow.session.get_bind()
    statements = []
    def sql(_connection, _cursor, statement, parameters, _context, _executemany):
        if statement.lstrip().upper().startswith("SELECT") and "shipping_project_addressees" in statement:
            statements.append((statement, parameters))
    event.listen(engine, "before_cursor_execute", sql)
    try:
        response = shipping_api.get("/api/shipping/project-addressees", params=[("project", "P03"), ("project", "MISSING")])
        assert response.status_code == 200
        assert [card["project"] for card in response.json()["addressees"]] == ["P03", "MISSING"]
        assert len(statements) == 2
        assert set(statements[1][1]) == {"P03"}
    finally:
        event.remove(engine, "before_cursor_execute", sql)


def test_project_warehouse_comment_notifies_storekeepers_once_per_change(shipping_api):
    client = shipping_api
    card = client.put("/api/shipping/project-addressee", json={"project": "591К.3", "version": 0, "note": "В понедельник сами приедут"}).json()["addressee"]
    messages = comment_notifications()
    assert len(messages) == 1
    assert messages[0]["recipient_audiences"] == "storekeeper"
    assert messages[0]["recipient_user_ids"] == ""
    assert "В понедельник сами приедут" in messages[0]["body"]
    assert "портал" not in messages[0]["body"] and "591К.3" in messages[0]["body"]
    assert messages[0]["link"] == "section=intake&q=591%D0%9A.3"  # SHELL-10: leads to the project on the screen
    client.put("/api/shipping/project-addressee", json={"project": "591К.3", "version": card["version"], "note": "В понедельник сами приедут"})
    other = client.put("/api/shipping/project-addressee", json={"project": "591К.3", "version": card["version"], "phone": "+7 900 000-00-01"}).json()["addressee"]
    assert len(comment_notifications()) == 1
    cleared = client.put("/api/shipping/project-addressee", json={"project": "591К.3", "version": other["version"], "note": ""})
    assert cleared.status_code == 200
    assert len(comment_notifications()) == 2
    assert "очищен" in comment_notifications()[-1]["body"]
    stale = client.put("/api/shipping/project-addressee", json={"project": "591К.3", "version": other["version"], "note": "stale"})
    assert stale.status_code == 409 and len(comment_notifications()) == 2


def test_project_warehouse_comment_rolls_back_with_notification(shipping_api, monkeypatch):
    from app.modules.shipping import application
    def fail(*args, **kwargs):
        raise RuntimeError("outbox failed")
    monkeypatch.setattr(application, "publish_notification", fail)
    with pytest.raises(RuntimeError, match="outbox failed"):
        shipping_api.put("/api/shipping/project-addressee", json={"project": "591К.3", "version": 0, "note": "Не сохранять"})
    card = shipping_api.get("/api/shipping/project-addressee", params={"project": "591К.3"}).json()["addressee"]
    assert card["version"] == 0 and card["note"] == ""
    assert comment_notifications() == []


def test_project_warehouse_comment_max_length(shipping_api):
    assert shipping_api.put("/api/shipping/project-addressee", json={"project": "591К.3", "version": 0, "note": "x" * 5001}).status_code == 422
    assert comment_notifications() == []


def _shipment_for_comment(client):
    good = client.post("/api/shipping/goods", json={
        "project": "591К.3", "item_index": "КБ1", "name": "Жгут", "ordered": "2", "unit": "шт",
    }).json()["good"]
    permit_fixture_goods(client)
    response = client.post("/api/shipping/shipments", json={
        "receiver": "Получатель", "lines": [{"good_id": good["id"], "quantity": "2"}],
    })
    assert response.status_code == 200, response.text
    return response.json()["shipment"]


def test_shipment_warehouse_comment_notifies_storekeepers_once_per_change(shipping_api):
    client = shipping_api
    shipment = _shipment_for_comment(client)
    endpoint = f"/api/shipping/shipments/{shipment['id']}/head"
    stale = client.put(endpoint, json={"version": shipment["version"] + 1, "note": "Старая версия"})
    assert stale.status_code == 409 and comment_notifications() == []
    changed = client.put(endpoint, json={"version": shipment["version"], "note": "В понедельник сами приедут"}).json()["shipment"]
    messages = comment_notifications()
    assert len(messages) == 1
    assert messages[0]["recipient_audiences"] == "storekeeper"
    assert messages[0]["recipient_user_ids"] == ""
    assert "ОТГ" not in messages[0]["reference"] and messages[0]["reference"] == messages[0]["title"].split(": ", 1)[1]
    assert "В понедельник сами приедут" in messages[0]["body"]
    assert "ОТГ" not in messages[0]["body"] and "591К.3" in messages[0]["body"]
    assert "портал" not in messages[0]["body"]
    assert messages[0]["link"].startswith("section=intake&tab=journal&q=") and "&shipment=" in messages[0]["link"]
    same = client.put(endpoint, json={"version": changed["version"], "note": " В понедельник сами приедут "}).json()["shipment"]
    assert same["version"] == changed["version"]
    other = client.put(endpoint, json={"version": same["version"], "phone": "+7 900 000-00-01"}).json()["shipment"]
    assert len(comment_notifications()) == 1
    cleared = client.put(endpoint, json={"version": other["version"], "note": ""})
    assert cleared.status_code == 200 and cleared.json()["shipment"]["note"] == ""
    assert len(comment_notifications()) == 2 and "очищен" in comment_notifications()[-1]["body"]
    duplicate = client.put(endpoint, json={"version": other["version"], "note": ""})
    assert duplicate.status_code == 409 and len(comment_notifications()) == 2


def test_shipment_warehouse_comment_and_outbox_roll_back_together(shipping_api, monkeypatch):
    from app.modules.shipping import application
    shipment = _shipment_for_comment(shipping_api)
    publish = application.publish_notification
    def publish_then_fail(*args, **kwargs):
        publish(*args, **kwargs)
        raise RuntimeError("outbox transaction failed")
    monkeypatch.setattr(application, "publish_notification", publish_then_fail)
    with pytest.raises(RuntimeError, match="outbox transaction failed"):
        shipping_api.put(f"/api/shipping/shipments/{shipment['id']}/head", json={"version": shipment["version"], "note": "Не сохранять"})
    stored = shipping_api.get("/api/shipping/shipments").json()["shipments"][0]
    assert stored["id"] == shipment["id"] and stored["version"] == shipment["version"] and stored["note"] == ""
    assert comment_notifications() == []


def test_shipment_warehouse_comment_max_length(shipping_api):
    shipment = _shipment_for_comment(shipping_api)
    response = shipping_api.put(f"/api/shipping/shipments/{shipment['id']}/head", json={"version": shipment["version"], "note": "x" * 5001})
    assert response.status_code == 422 and comment_notifications() == []


@pytest.mark.parametrize("carrier, terms, required", [
    ("Курьер (наш)", "ДОСТАВКА ТК", False), ("СДЭК", "ДОСТАВКА ТК", True), ("Яндекс Доставка", "ДОСТАВКА ТК", False),
    ("Курьер внешний", "ДОСТАВКА ТК", True), ("Самовывоз", "САМОВЫВОЗ", False),
])
def test_shipping_api_track_required_and_dispatch_without_track(shipping_api, carrier, terms, required):
    client = shipping_api
    good = client.post("/api/shipping/goods", json={
        "project": "591К.3", "item_index": "КБ1", "name": "Жгут", "ordered": "2", "unit": "шт",
    }).json()["good"]
    good = client.post(f"/api/shipping/goods/{good['id']}/accept", json={"confirm_beyond_tasks": True, "version": good["version"], "quantity": "2"}).json()["good"]
    permit_fixture_goods(client)
    made = client.post("/api/shipping/shipments", json={
        "receiver": "Получатель", "shipping_point": "Москва", "phone": "+7 900 000-00-00", "terms": terms, "carrier": carrier,
        "upd_type": "ЭДО", "upd_number": "123", "upd_url": "https://files.example/upd.pdf", "lines": [{"good_id": good["id"], "quantity": "2"}],
    })
    assert made.status_code == 200, made.text
    shipment = made.json()["shipment"]
    assert shipment["track_required"] is required
    assert shipment["ready_to_ship"] is not required
    response = client.post(f"/api/shipping/shipments/{shipment['id']}/ship", json={"version": shipment["version"]})
    if required:
        assert response.status_code == 422 and "трек-номер" in response.json()["detail"]
    else:
        assert response.status_code == 200 and response.json()["shipment"]["status"] == "Закрыта"


def test_finished_good_partial_shipment_and_close_gates(shipping_api):
    client = shipping_api
    created = client.post("/api/shipping/goods", json={
        "project": "591К.3", "item_index": "КБ1", "customer": "Заказчик",
        "name": "Жгут", "ordered": "40", "unit": "шт",
    })
    good = created.json()["good"]
    accepted = client.post(f"/api/shipping/goods/{good['id']}/accept", json={"confirm_beyond_tasks": True, "version": good["version"], "quantity": "6"})
    good = accepted.json()["good"]
    permit_fixture_goods(client)
    made = client.post("/api/shipping/shipments", json={
        "receiver": "Получатель", "shipping_point": "Москва", "phone": "+7 900 000-00-00", "terms": "ДОСТАВКА ТК", "carrier": "СДЭК",
        "upd_type": "ЭДО", "lines": [{"good_id": good["id"], "quantity": "10"}],
    })
    shipment = made.json()["shipment"]
    assert shipment["status"] == "Упакована"
    # Владелец 28.10.2026: без № УПД и трека ТК отправка не уезжает.
    rejected = client.post(f"/api/shipping/shipments/{shipment['id']}/ship", json={"version": shipment["version"]})
    documented = client.put(f"/api/shipping/shipments/{shipment['id']}/documents", json={
        "version": shipment["version"], "upd_type": "ЭДО", "upd_number": "123",
        "upd_url": "https://files.example/upd.pdf", "track_number": "TRACK-1",
    })
    shipment = documented.json()["shipment"]
    closed = client.post(f"/api/shipping/shipments/{shipment['id']}/ship", json={"version": shipment["version"]})

    assert created.status_code == 200
    assert good["grn"] == "FRX.26.000001"
    assert shipment["lines"][0]["requested"] == "10"
    assert shipment["lines"][0]["picked"] == "6"
    assert shipment["lines"][0]["shortage"] == "4"
    assert rejected.status_code == 422
    assert "№ УПД, трек-номер" in rejected.json()["detail"]
    assert closed.status_code == 200
    assert closed.json()["shipment"]["status"] == "Закрыта"


def test_manager_cannot_execute_warehouse_step(shipping_api):
    client = shipping_api
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=UUID("10000000-0000-0000-0000-000000000002"), name="Менеджер", department="Продажи"),
        email="pm@example.test", roles=frozenset({"pm"}), permissions={"shipping": "edit"},
    )
    response = client.post("/api/shipping/shipments/10000000-0000-0000-0000-000000000099/pick", json={"version": 1})
    assert response.status_code == 403


def _stocked_good(client, item_index: str, quantity: str) -> dict:
    good = client.post("/api/shipping/goods", json={
        "project": "591К.3", "item_index": item_index, "customer": "Заказчик",
        "name": "Жгут " + item_index, "ordered": "40", "unit": "шт",
    }).json()["good"]
    return client.post(f"/api/shipping/goods/{good['id']}/accept", json={"confirm_beyond_tasks": True, "version": good["version"], "quantity": quantity}).json()["good"]


def _picked_shipment(client, lines: list[tuple[dict, str]]) -> dict:
    # SH-1: creation picks at once; no_docs stops at «Собрана», the state these tests start from.
    permit_fixture_goods(client)
    shipment = client.post("/api/shipping/shipments", json={
        "receiver": "Получатель", "shipping_point": "Москва", "phone": "+7 900 000-00-00", "terms": "САМОВЫВОЗ", "upd_type": "ЭДО",
        "upd_number": "УПД-1", "no_docs": True, "lines": [{"good_id": good["id"], "quantity": quantity} for good, quantity in lines],
    }).json()["shipment"]
    assert shipment["status"] == "Собрана"
    return shipment


def _goods(client) -> dict[str, dict]:
    return {good["id"]: good for good in client.get("/api/shipping/goods").json()["goods"]}


def test_unpick_returns_picked_quantity_to_finished_goods_register(shipping_api):
    client = shipping_api
    first, second = _stocked_good(client, "КБ1", "6"), _stocked_good(client, "КБ2", "3")
    shipment = _picked_shipment(client, [(first, "10"), (second, "3")])
    assert _goods(client)[first["id"]]["shipped"] == "6"

    line = next(line for line in shipment["lines"] if line["good_id"] == first["id"])
    unpicked = client.post(f"/api/shipping/shipments/{shipment['id']}/unpick", json={"version": shipment["version"], "line_id": line["id"]})
    goods = _goods(client)

    assert unpicked.status_code == 200
    assert unpicked.json()["shipment"]["status"] == "Собрана"
    assert goods[first["id"]]["shipped"] == "0"
    assert goods[first["id"]]["remaining"] == "6"
    assert goods[second["id"]]["shipped"] == "3"

    stale = client.post(f"/api/shipping/shipments/{shipment['id']}/unpick", json={"version": shipment["version"], "line_id": line["id"]})
    assert stale.status_code == 409
    assert _goods(client)[first["id"]]["shipped"] == "0"


def test_cancel_returns_every_picked_line_and_repeated_cancel_changes_nothing(shipping_api):
    client = shipping_api
    first, second = _stocked_good(client, "КБ1", "6"), _stocked_good(client, "КБ2", "3")
    shipment = _picked_shipment(client, [(first, "4"), (second, "3")])
    packed = client.post(f"/api/shipping/shipments/{shipment['id']}/pack", json={"version": shipment["version"]}).json()["shipment"]

    cancelled = client.post(f"/api/shipping/shipments/{shipment['id']}/cancel", json={"version": packed["version"]})
    goods = _goods(client)

    assert cancelled.status_code == 200
    assert cancelled.json()["shipment"]["status"] == "Отменена"
    assert all(line["picked"] == "0" for line in cancelled.json()["shipment"]["lines"])
    assert (goods[first["id"]]["shipped"], goods[first["id"]]["remaining"]) == ("0", "6")
    assert (goods[second["id"]]["shipped"], goods[second["id"]]["remaining"]) == ("0", "3")

    again = client.post(f"/api/shipping/shipments/{shipment['id']}/cancel", json={"version": cancelled.json()["shipment"]["version"]})
    assert again.status_code == 422
    assert _goods(client)[first["id"]]["shipped"] == "0"


def test_shipped_goods_stay_shipped_when_cancel_is_refused(shipping_api):
    client = shipping_api
    good = _stocked_good(client, "КБ1", "5")
    shipment = _picked_shipment(client, [(good, "5")])
    packed = client.post(f"/api/shipping/shipments/{shipment['id']}/pack", json={"version": shipment["version"]}).json()["shipment"]
    shipped = client.post(f"/api/shipping/shipments/{shipment['id']}/ship", json={"version": packed["version"]}).json()["shipment"]

    refused = client.post(f"/api/shipping/shipments/{shipment['id']}/cancel", json={"version": shipped["version"]})
    unpick = client.post(f"/api/shipping/shipments/{shipment['id']}/unpick", json={"version": shipped["version"], "line_id": shipped["lines"][0]["id"]})

    assert refused.status_code == 422
    assert unpick.status_code == 422
    assert _goods(client)[good["id"]]["shipped"] == "5"
    assert _goods(client)[good["id"]]["sent"] == "5"


def test_packed_goods_are_not_sent_until_the_shipment_leaves(shipping_api):
    client = shipping_api
    good = _stocked_good(client, "КБ1", "5")
    shipment = _picked_shipment(client, [(good, "3")])
    packed = client.post(f"/api/shipping/shipments/{shipment['id']}/pack", json={"version": shipment["version"]}).json()["shipment"]
    before = _goods(client)[good["id"]]
    client.post(f"/api/shipping/shipments/{shipment['id']}/ship", json={"version": packed["version"]})
    after = _goods(client)[good["id"]]

    assert (before["shipped"], before["sent"]) == ("3", "0")
    assert (after["shipped"], after["sent"], after["remaining"]) == ("3", "3", "2")


def _good_with_stock(client, *, project="591К.3", item_index="КБ1", accepted="6"):
    good = client.post("/api/shipping/goods", json={
        "project": project, "item_index": item_index, "name": "Жгут", "ordered": "40", "unit": "шт",
    }).json()["good"]
    if accepted:
        good = client.post(f"/api/shipping/goods/{good['id']}/accept", json={"confirm_beyond_tasks": True, "version": good["version"], "quantity": accepted}).json()["good"]
    return good


@pytest.mark.parametrize("terms, carrier, address_required", [
    ("САМОВЫВОЗ", "", False),
    (None, "Самовывоз", False),
    ("ДОСТАВКА ТК", "СДЭК", True),
    ("ДОСТАВКА ТК", "Курьер (наш)", True),
])
def test_acceptance_notifies_about_missing_address_only_for_delivery(shipping_api, terms, carrier, address_required):
    client = shipping_api
    card = client.put("/api/shipping/project-addressee", json={
        "project": "591К.3", "receiver": "Получатель", "phone": "+7 900 000-00-02", "terms": terms,
        "carrier": carrier if terms else "", "upd_type": "ЭДО", "upd_number": "УПД-1",
    })
    assert card.status_code == 200, card.text
    _stored_carrier(client, "591К.3", carrier)
    good = _good_with_stock(client, accepted="")

    accepted = client.post(f"/api/shipping/goods/{good['id']}/accept", json={"confirm_beyond_tasks": True, "version": good["version"], "quantity": "1"})

    assert accepted.status_code == 200, accepted.text
    with app.state.shipping_uow_factory() as uow:
        notices = [row.payload for row in uow.session.scalars(select(OutboxMessageRow))
                   if "Нет данных отправки" in str(row.payload.get("title"))]
    assert any("адрес доставки" in notice["body"] for notice in notices) is address_required
    if terms is not None:
        assert len(notices) == int(address_required)
    if address_required:
        assert "данных отправки нет: адрес доставки." in notices[0]["body"]


def _create(client, lines, **extra):
    permit_fixture_goods(client)
    return client.post("/api/shipping/shipments", json={
        "receiver": "Получатель", "shipping_point": "Москва", "phone": "+7 900 000-00-00", "terms": "САМОВЫВОЗ",
        "upd_type": "ЭДО", "upd_number": "УПД-1", "lines": lines, **extra,
    })


def test_creating_shipment_picks_available_stock_and_packs_documents_at_once(shipping_api):
    client = shipping_api
    good = _good_with_stock(client)

    made = _create(client, [{"good_id": good["id"], "quantity": "4"}])
    shipment = made.json()["shipment"]
    stock = client.get("/api/shipping/goods").json()["goods"][0]

    assert made.status_code == 200
    assert shipment["status"] == "Упакована"
    assert shipment["lines"][0]["picked"] == "4"
    assert shipment["lines"][0]["grn"] == "FRX.26.000001"
    assert shipment["pl_number"] == "PL591К.3-1"
    assert shipment["dn_number"] == "DN591К.3-1"
    assert shipment["packed_at"] == "2026-09-22"
    assert stock["shipped"] == "4"
    assert stock["remaining"] == "2"


def test_no_docs_shipment_stops_assembled_and_warehouse_packs_later(shipping_api):
    client = shipping_api
    good = _good_with_stock(client)

    shipment = _create(client, [{"good_id": good["id"], "quantity": "10"}], no_docs=True).json()["shipment"]
    packed = client.post(f"/api/shipping/shipments/{shipment['id']}/pack", json={"version": shipment["version"]})

    assert shipment["status"] == "Собрана"
    assert shipment["pl_number"] == ""
    assert shipment["lines"][0]["picked"] == "6"
    assert shipment["lines"][0]["shortage"] == "4"
    assert packed.status_code == 200
    assert packed.json()["shipment"]["status"] == "Упакована"


def test_shipment_without_finished_stock_stays_new_and_is_picked_after_intake(shipping_api):
    client = shipping_api
    good = _good_with_stock(client, accepted="")

    shipment = _create(client, [{"good_id": good["id"], "quantity": "3"}]).json()["shipment"]
    assert shipment["status"] == "Новая"
    assert shipment["lines"][0]["picked"] == "0"
    assert shipment["pl_number"] == ""

    good = client.get("/api/shipping/goods").json()["goods"][0]
    client.post(f"/api/shipping/goods/{good['id']}/accept", json={"confirm_beyond_tasks": True, "version": good["version"], "quantity": "5"})
    picked = client.post(f"/api/shipping/shipments/{shipment['id']}/pick", json={"version": shipment["version"]})

    assert picked.status_code == 200
    assert picked.json()["shipment"]["status"] == "Собрана"
    assert picked.json()["shipment"]["lines"][0]["picked"] == "3"


def test_auto_pick_on_creation_is_one_transaction_with_audit(shipping_api):
    client = shipping_api
    first = _good_with_stock(client, item_index="КБ1")
    second = _good_with_stock(client, project="592К.1", item_index="КБ2", accepted="")

    shipment = _create(client, [
        {"good_id": first["id"], "quantity": "2"}, {"good_id": second["id"], "quantity": "1"},
    ]).json()["shipment"]
    uow = app.state.shipping_uow_factory()
    with uow:
        events = [row.event_type for row in uow.session.scalars(select(AuditEventRow).where(AuditEventRow.aggregate_id == UUID(shipment["id"])))]

    assert shipment["status"] == "Упакована"
    assert shipment["pl_number"] == "PL591К.3-1"
    assert [line["picked"] for line in shipment["lines"]] == ["2", "0"]
    assert sorted(events) == ["shipping.created", "shipping.packed", "shipping.picked"]


def test_project_queue_is_idempotent_and_drop_keeps_goods_with_movement(shipping_api):
    client = shipping_api
    card = {"project": "735К.1", "customer": "Заказчик", "assemblies": [
        {"item_index": "КБ1", "name": "Жгут", "run": "10", "article": "A-1"},
        {"item_index": "КБ2", "name": "", "run": "4", "article": "A-2"},
        {"item_index": "КБ3", "name": "Кабель", "run": "2"},
        {"item_index": "КБ4", "name": "Без тиража", "run": "0"},
    ]}
    first = client.post("/api/shipping/project-queue", json=card)
    assert first.status_code == 200, first.text
    assert first.json() == {"added": 3, "updated": 0, "skipped": ["КБ4"]}
    assert client.post("/api/shipping/project-queue", json=card).json() == {"added": 0, "updated": 0, "skipped": ["КБ4"]}

    goods = {item["item_index"]: item for item in client.get("/api/shipping/goods").json()["goods"]}
    assert set(goods) == {"КБ1", "КБ2", "КБ3"}
    assert goods["КБ1"]["ordered"] == "10" and goods["КБ1"]["customer"] == "Заказчик" and goods["КБ1"]["accepted"] == "0"
    assert goods["КБ2"]["name"] == "A-2"

    card["assemblies"][0]["run"] = "12"
    assert client.post("/api/shipping/project-queue", json=card).json()["updated"] == 1
    good = client.get("/api/shipping/goods").json()["goods"][0]
    assert good["ordered"] == "12"

    kb2 = goods["КБ2"]
    accepted = client.post(f"/api/shipping/goods/{kb2['id']}/accept", json={"confirm_beyond_tasks": True, "version": kb2["version"], "quantity": "1"})
    assert accepted.status_code == 200, accepted.text
    permit_fixture_goods(client)
    made = client.post("/api/shipping/shipments", json={
        "receiver": "Получатель", "shipping_point": "Москва", "terms": "САМОВЫВОЗ",
        "upd_type": "ЭДО", "lines": [{"good_id": goods["КБ3"]["id"], "quantity": "1"}],
    })
    assert made.status_code == 200, made.text

    dropped = client.post("/api/shipping/project-queue/drop", json={"project": "735К.1"})
    assert dropped.json() == {"deleted": 1, "kept": 2}
    assert {item["item_index"] for item in client.get("/api/shipping/goods").json()["goods"]} == {"КБ2", "КБ3"}


def _queued_good(client, project="591К.3", item_index="КБ1"):
    good = client.post("/api/shipping/goods", json={
        "project": project, "item_index": item_index, "customer": "Заказчик",
        "name": "Жгут", "ordered": "40", "unit": "шт",
    }).json()["good"]
    return good


def test_shipment_snapshots_project_card_without_remembering_typed_contact(shipping_api):
    client = shipping_api
    good = _queued_good(client)
    card = client.put("/api/shipping/project-addressee", json={
        "project": "591К.3", "receiver": "АО Получатель", "shipping_point": "Москва, склад 1",
        "contact": "Иванов", "phone": "+7 900 000-00-00", "terms": "ДОСТАВКА ТК", "carrier": "ПЭК",
        "upd_type": "БУМАГА",
    })
    permit_fixture_goods(client)
    made = client.post("/api/shipping/shipments", json={
        "contact": "Петров", "upd_type": "ЭДО", "lines": [{"good_id": good["id"], "quantity": "5"}],
    })
    stored = client.get("/api/shipping/project-addressee", params={"project": "591К.3"}).json()["addressee"]

    assert card.status_code == 200
    assert card.json()["addressee"]["version"] == 1
    assert made.status_code == 200
    shipment = made.json()["shipment"]
    assert shipment["receiver"] == "АО Получатель"
    assert shipment["shipping_point"] == "Москва, склад 1"
    assert shipment["contact"] == "Петров"
    assert shipment["phone"] == "+7 900 000-00-00"
    assert shipment["terms"] == "ДОСТАВКА ТК"
    assert shipment["carrier"] == "ПЭК"
    assert shipment["upd_type"] == "ЭДО"
    # Shipment-only details never overwrite the project defaults.
    assert stored["contact"] == "Иванов"
    assert stored["shipping_point"] == "Москва, склад 1"
    assert stored["upd_type"] == "БУМАГА"
    assert stored["version"] == 1 and stored["pack_decided"] is False and stored["pack_decided_by"] == ""



def test_head_edit_sets_delivery_terms_and_carrier(shipping_api):
    """«Данные отправки» → «Тип доставки» падал с HTTP 500: перечисление теряло тип при обрезке пробелов (29.10)."""
    client = shipping_api
    good = _queued_good(client)
    permit_fixture_goods(client)
    shipment = client.post("/api/shipping/shipments", json={"lines": [{"good_id": good["id"], "quantity": "5"}]}).json()["shipment"]

    edited = client.put(f"/api/shipping/shipments/{shipment['id']}/head", json={
        "version": shipment["version"], "terms": "ДОСТАВКА ТК", "carrier": "СДЭК", "phone": " 8 925 111 22 33 ",
    })

    assert edited.status_code == 200, edited.text
    body = edited.json()["shipment"]
    assert (body["terms"], body["carrier"], body["phone"]) == ("ДОСТАВКА ТК", "СДЭК", "+7 925 111-22-33")
    assert _shipment(client, shipment["id"])["terms"] == "ДОСТАВКА ТК"

def test_tk_note_endpoint_saves_without_boxes_with_version_journal_and_notification(shipping_api):
    """PUT /tk-note: «Для перевозчика» без раскладки по коробам — отправка не упаковывается, PL/DN не выдаются."""
    client = shipping_api
    good = _queued_good(client)
    permit_fixture_goods(client)
    shipment = client.post("/api/shipping/shipments", json={"lines": [{"good_id": good["id"], "quantity": "5"}]}).json()["shipment"]

    saved = client.put(f"/api/shipping/shipments/{shipment['id']}/tk-note", json={"version": shipment["version"], "tk_note": " Звонить за час "})

    assert saved.status_code == 200, saved.text
    body = saved.json()["shipment"]
    assert (body["tk_note"], body["version"], body["status"], body["pl_number"], body["boxes"]) == (
        "Звонить за час", shipment["version"] + 1, shipment["status"], shipment["pl_number"], shipment["boxes"])
    with app.state.shipping_uow_factory() as uow:
        events = [(row.event_type, row.details) for row in uow.session.scalars(select(AuditEventRow).where(AuditEventRow.aggregate_id == UUID(shipment["id"])))]
        notes = [row.payload for row in uow.session.query(OutboxMessageRow) if "carrier-comment" in row.idempotency_key]
    assert ("shipping.head_edited", {"fields": ["tk_note"], "refresh_delivery": False}) in events
    assert len(notes) == 1 and "Звонить за час" in notes[0]["body"]
    same = client.put(f"/api/shipping/shipments/{shipment['id']}/tk-note", json={"version": body["version"], "tk_note": "Звонить за час"})
    assert same.status_code == 200 and same.json()["shipment"]["version"] == body["version"]
    stale = client.put(f"/api/shipping/shipments/{shipment['id']}/tk-note", json={"version": shipment["version"], "tk_note": "другое"})
    assert stale.status_code == 409
    assert client.put(f"/api/shipping/shipments/{shipment['id']}/tk-note", json={"version": body["version"], "tk_note": "x" * 5001}).status_code == 422
    assert _shipment(client, shipment["id"])["tk_note"] == "Звонить за час"


def test_tk_note_endpoint_needs_shipping_edit_right(shipping_api):
    client = shipping_api
    good = _queued_good(client)
    permit_fixture_goods(client)
    shipment = client.post("/api/shipping/shipments", json={"lines": [{"good_id": good["id"], "quantity": "5"}]}).json()["shipment"]
    viewer = Actor(id=UUID("10000000-0000-0000-0000-000000000002"), name="Наблюдатель", department="ERP")
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=viewer, email="viewer@example.test", roles=frozenset(), permissions={"shipping": "view"},
    )
    refused = client.put(f"/api/shipping/shipments/{shipment['id']}/tk-note", json={"version": shipment["version"], "tk_note": "нет"})
    assert refused.status_code == 403


def test_legacy_open_shipment_follows_project_card_until_closed_and_head_edit_overrides(shipping_api):
    client = shipping_api
    good = _queued_good(client)
    card = client.put("/api/shipping/project-addressee", json={
        "project": "591К.3", "shipping_point": "Москва", "contact": "Иванов", "terms": "ДОСТАВКА ТК", "carrier": "СДЭК", "upd_type": "БУМАГА",
    }).json()["addressee"]
    permit_fixture_goods(client)
    shipment = client.post("/api/shipping/shipments", json={
        "contact": "Петров", "lines": [{"good_id": good["id"], "quantity": "5"}],
    }).json()["shipment"]
    # Simulate a historical row, which the additive migration leaves untouched.
    from app.modules.shipping.infrastructure import ShipmentRow
    with app.state.shipping_uow_factory() as uow:
        row = uow.session.get(ShipmentRow, UUID(shipment["id"]))
        row.delivery_snapshot_at = None
        row.inherited_fields = "carrier,phone,receiver,shipping_point,terms,upd_type"
        uow.commit()
    shipment = _shipment(client, shipment["id"])
    assert shipment["inherited"] == ["carrier", "phone", "receiver", "shipping_point", "terms", "upd_type"]
    card = client.put("/api/shipping/project-addressee", json={
        "project": "591К.3", "version": card["version"], "shipping_point": "Тула", "contact": "Сидоров",
        "terms": "ДОСТАВКА ТК", "carrier": "ПЭК", "upd_type": "ЭДО", "receiver": "АО Получатель",
    }).json()["addressee"]
    followed = _shipment(client, shipment["id"])

    assert (followed["shipping_point"], followed["terms"], followed["carrier"], followed["upd_type"], followed["receiver"]) == (
        "Тула", "ДОСТАВКА ТК", "ПЭК", "ЭДО", "АО Получатель")
    assert followed["contact"] == "Петров"

    edited = client.put(f"/api/shipping/shipments/{shipment['id']}/head", json={
        "version": followed["version"], "shipping_point": "Тула, ворота 3", "contact": "", "deadline": "2026-10-05",
    })
    assert edited.status_code == 200, edited.text
    edited = edited.json()["shipment"]
    assert (edited["shipping_point"], edited["contact"], edited["deadline"]) == ("Тула, ворота 3", "Сидоров", "2026-10-05")
    assert "shipping_point" not in edited["inherited"] and "contact" in edited["inherited"]
    documents = client.put(f"/api/shipping/shipments/{shipment['id']}/documents", json={
        "version": edited["version"], "upd_type": "БУМАГА", "upd_number": "12",
    }).json()["shipment"]
    assert documents["upd_type"] == "БУМАГА" and "upd_type" not in documents["inherited"]
    back = client.put(f"/api/shipping/shipments/{shipment['id']}/documents", json={
        "version": documents["version"], "upd_type": None, "upd_number": "12",
    }).json()["shipment"]
    assert back["upd_type"] == "ЭДО"

    client.put("/api/shipping/project-addressee", json={"project": "591К.3", "version": card["version"], "shipping_point": "Калуга", "contact": "Орлов"})
    later = _shipment(client, shipment["id"])
    assert (later["shipping_point"], later["contact"]) == ("Тула, ворота 3", "Орлов")


def test_closed_shipment_keeps_its_address_when_project_card_changes(shipping_api):
    client = shipping_api
    good = _stocked_good(client, "КБ1", "5")
    card = client.put("/api/shipping/project-addressee", json={"project": "591К.3", "shipping_point": "Москва", "upd_type": "ЭДО", "phone": "+7 900 000-00-00", "terms": "ДОСТАВКА ТК", "carrier": "Курьер (наш)"}).json()["addressee"]
    permit_fixture_goods(client)
    shipment = client.post("/api/shipping/shipments", json={"lines": [{"good_id": good["id"], "quantity": "5"}]}).json()["shipment"]
    shipment = client.put(f"/api/shipping/shipments/{shipment['id']}/documents", json={
        "version": shipment["version"], "upd_number": "1", "upd_url": "https://files.example/upd.pdf",
    }).json()["shipment"]
    closed = client.post(f"/api/shipping/shipments/{shipment['id']}/ship", json={"version": shipment["version"]}).json()
    assert closed["closed"] is True, closed
    client.put("/api/shipping/project-addressee", json={"project": "591К.3", "version": card["version"], "shipping_point": "Тула"})
    refused = client.put(f"/api/shipping/shipments/{shipment['id']}/head", json={"version": closed["shipment"]["version"], "contact": "Иванов"})

    assert _shipment(client, shipment["id"])["shipping_point"] == "Москва"
    assert refused.status_code == 422


def _shipment(client, shipment_id):
    return next(item for item in client.get("/api/shipping/shipments").json()["shipments"] if item["id"] == shipment_id)


def test_first_shipment_without_card_does_not_seed_project_defaults(shipping_api):
    client = shipping_api
    good = _queued_good(client)
    lines = [{"good_id": good["id"], "quantity": "1"}]
    permit_fixture_goods(client)
    no_point = client.post("/api/shipping/shipments", json={"terms": "САМОВЫВОЗ", "upd_type": "ЭДО", "lines": lines})
    permit_fixture_goods(client)
    no_terms = client.post("/api/shipping/shipments", json={"shipping_point": "Москва", "upd_type": "ЭДО", "lines": lines})
    permit_fixture_goods(client)
    made = client.post("/api/shipping/shipments", json={
        "shipping_point": "Москва", "phone": "+7 900 000-00-00", "terms": "САМОВЫВОЗ", "upd_type": "ЭДО", "lines": lines,
    })
    card = client.get("/api/shipping/project-addressee", params={"project": "591К.3"}).json()["addressee"]

    # Владелец 28.10.2026: упаковывает кладовщик, адрес вносит менеджер позже — заявка без адреса заводится.
    assert no_point.status_code == 200
    assert no_point.json()["shipment"]["shipping_point"] == ""  # самовывоз: адреса доставки нет
    # shipRequestCreate_: условия доставки и тип УПД могут остаться пустыми.
    assert no_terms.status_code == 200
    assert (no_terms.json()["shipment"]["terms"], no_terms.json()["shipment"]["upd_type"]) == (None, "ЭДО")
    assert made.status_code == 200
    assert made.json()["shipment"]["receiver"] == "Заказчик"
    assert (card["shipping_point"], card["phone"], card["contact"], card["version"]) == ("", "", "", 0)
    assert card["terms"] is None


def test_card_edit_erases_sent_empty_field_keeps_unsent_and_checks_version(shipping_api):
    client = shipping_api
    first = client.put("/api/shipping/project-addressee", json={
        "project": "591К.3", "shipping_point": "Москва", "contact": "Иванов", "terms": "ДОСТАВКА ТК",
    }).json()["addressee"]
    erased = client.put("/api/shipping/project-addressee", json={
        "project": "591К.3", "version": first["version"], "contact": "", "terms": None,
    })
    stale = client.put("/api/shipping/project-addressee", json={
        "project": "591К.3", "version": first["version"], "contact": "Сидоров",
    })
    unchanged = client.put("/api/shipping/project-addressee", json={"project": "591К.3", "shipping_point": "Москва"})

    assert erased.status_code == 200
    body = erased.json()["addressee"]
    assert (body["shipping_point"], body["contact"], body["terms"], body["version"]) == ("Москва", "", None, 2)
    assert stale.status_code == 409
    assert unchanged.json()["addressee"]["version"] == 2


def test_other_project_card_is_not_used_and_bad_terms_are_rejected(shipping_api):
    client = shipping_api
    good = _queued_good(client, project="600")
    client.put("/api/shipping/project-addressee", json={"project": "591К.3", "shipping_point": "Москва", "terms": "САМОВЫВОЗ", "upd_type": "ЭДО"})
    permit_fixture_goods(client)
    made = client.post("/api/shipping/shipments", json={"lines": [{"good_id": good["id"], "quantity": "1"}]})
    bad = client.put("/api/shipping/project-addressee", json={"project": "600", "terms": "ПОЧТОЙ"})

    assert made.status_code == 200
    assert made.json()["shipment"]["shipping_point"] == ""  # адрес чужого проекта не подставляется
    assert bad.status_code == 422


def test_shipment_search_target_bypasses_list_limit_and_keeps_read_permission(shipping_api):
    client = shipping_api
    shipment = _shipment_for_comment(client)
    response = client.get("/api/shipping/shipments", params={"shipment": shipment["id"], "limit": 1})
    assert response.status_code == 200, response.text
    assert [row["id"] for row in response.json()["shipments"]] == [shipment["id"]]
    assert client.get("/api/shipping/shipments?shipment=99999999-0000-0000-0000-000000000099").status_code == 404
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(name="Монтажник", department="Цех"), email="other@example.test", roles=frozenset({"operator"}), permissions={})
    assert client.get("/api/shipping/shipments", params={"shipment": shipment["id"]}).status_code == 403


def _journal_shipments(client, specs):
    """Create journal history without moving any more fixture stock."""
    original = _shipment_for_comment(client)
    ids = []
    with app.state.shipping_uow_factory() as uow:
        template = uow.shipments.get(UUID(original["id"]))
        for index, fields in enumerate(specs, 1):
            shipment_id = UUID(int=index)
            uow.shipments.add(replace(template, id=shipment_id, number=f"JOURNAL-{index}", lines=(), boxes=(), **fields))
            ids.append(str(shipment_id))
        uow.commit()
    return ids


def test_shipment_journal_orders_effective_day_instead_of_creation_or_status(shipping_api):
    from app.modules.shipping.domain import ShipmentStatus

    ids = _journal_shipments(shipping_api, [
        # A newly entered, backdated shipment must follow older actual shipments.
        {"created_at": datetime(2026, 11, 15, 12), "shipped_at": date(2026, 11, 1),
         "deadline": date(2026, 12, 1), "status": ShipmentStatus.CLOSED},
        {"created_at": datetime(2026, 10, 1, 12), "shipped_at": date(2026, 11, 10),
         "deadline": date(2026, 10, 15), "status": ShipmentStatus.SHIPPED},
        # Planned date precedes creation fallback, independent of operational status.
        {"created_at": datetime(2026, 9, 1, 12), "shipped_at": None,
         "deadline": date(2026, 11, 20), "status": ShipmentStatus.NEW},
        {"created_at": datetime(2026, 11, 12, 12), "shipped_at": None,
         "deadline": None, "status": ShipmentStatus.ASSEMBLED},
    ])
    response = shipping_api.get("/api/shipping/shipments")
    assert response.status_code == 200, response.text
    assert [row["id"] for row in response.json()["shipments"][:4]] == [ids[2], ids[3], ids[1], ids[0]]


def test_shipment_journal_breaks_day_ties_by_creation_then_id_descending(shipping_api):
    from app.modules.shipping.domain import ShipmentStatus

    ids = _journal_shipments(shipping_api, [{"created_at": datetime(2026, 11, 1, hour), "shipped_at": date(2026, 11, 15),
                                             "status": ShipmentStatus.CLOSED} for hour in (9, 10, 10)])
    response = shipping_api.get("/api/shipping/shipments", params={"limit": 2})
    assert response.status_code == 200, response.text
    assert [row["id"] for row in response.json()["shipments"] if row["id"] in ids] == [ids[2], ids[1]]


def test_shipment_journal_uses_creation_calendar_day_before_time_tiebreak(shipping_api):
    ids = _journal_shipments(shipping_api, [
        {"created_at": datetime(2026, 11, 15, 0, 15), "shipped_at": None, "deadline": None},
        {"created_at": datetime(2026, 11, 14, 23, 59), "shipped_at": None, "deadline": None},
        {"created_at": datetime(2026, 11, 1, 12), "shipped_at": None, "deadline": date(2026, 11, 15)},
    ])
    response = shipping_api.get("/api/shipping/shipments", params={"limit": 3})
    assert response.status_code == 200, response.text
    assert [row["id"] for row in response.json()["shipments"] if row["id"] in ids] == [ids[0], ids[2], ids[1]]


def test_shipment_journal_orders_before_default_200_limit_and_keeps_direct_lookup(shipping_api):
    from app.modules.shipping.domain import ShipmentStatus

    ids = _journal_shipments(shipping_api, [
        # Created long ago, but the newest effective date must remain in the bounded result.
        {"created_at": datetime(2026, 1, 1), "shipped_at": date(2026, 12, 31), "status": ShipmentStatus.CLOSED},
        *[{"created_at": datetime(2026, 11, 1) + timedelta(minutes=index),
           "shipped_at": date(2026, 11, 1), "deadline": None, "status": ShipmentStatus.CLOSED} for index in range(205)],
    ])
    response = shipping_api.get("/api/shipping/shipments")
    assert response.status_code == 200, response.text
    rows = [row for row in response.json()["shipments"] if row["id"] in ids]
    assert len(rows) == 200
    assert [row["id"] for row in rows] == [ids[0], *reversed(ids[7:])]
    assert ids[1] not in {row["id"] for row in rows}
    direct = shipping_api.get("/api/shipping/shipments", params={"shipment": ids[1], "limit": 1})
    assert direct.status_code == 200, direct.text
    assert [row["id"] for row in direct.json()["shipments"]] == [ids[1]]
