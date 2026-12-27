from dataclasses import replace
import base64
from datetime import datetime
from decimal import Decimal
from uuid import UUID
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, update
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentUnitOfWork
from app.modules.procurement.infrastructure import SqlAlchemyProcurementUnitOfWork
from app.modules.production.infrastructure import SqlAlchemyProductionUnitOfWork
from app.modules.requests.infrastructure import SqlAlchemyUnitOfWork
from app.modules.shipping.infrastructure import FinishedGoodRow, SqlAlchemyShippingUnitOfWork
from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards import kitsets
from app.modules.warehouse.domain import StockLot
from app.shared.clock import shop_now, shop_today
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import Base, create_schema
from app.workflows import project_kitset as flow
from app.modules.techcards import kitset_api as api
from tests.factories import Actor
from tests.production.test_api import launch_from_card
from tests.production.test_qc_items import _hand as hand_box
from tests.techcards.calc_sheets import FakeSheets, calc_sheets


STATE = (
    "production_uow_factory", "techcards_uow_factory", "fulfillment_uow_factory",
    "shipping_uow_factory", "uow_factory", "procurement_uow_factory",
)


def _principal(permissions):
    return lambda: Principal(
        actor=Actor(id=UUID("40000000-0000-0000-0000-000000000001"), name="Технолог", department="Производство"),
        email="engineer@example.test", roles=frozenset({"engineer"}), permissions=permissions,
    )


@pytest.fixture()
def kitset_api():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    app.state.production_uow_factory = lambda: SqlAlchemyProductionUnitOfWork(sessions)
    app.state.techcards_uow_factory = lambda: SqlAlchemyTechcardsUnitOfWork(sessions)
    app.state.fulfillment_uow_factory = lambda: SqlAlchemyFulfillmentUnitOfWork(sessions)
    app.state.shipping_uow_factory = lambda: SqlAlchemyShippingUnitOfWork(sessions)
    app.state.uow_factory = lambda: SqlAlchemyUnitOfWork(sessions)
    app.state.procurement_uow_factory = lambda: SqlAlchemyProcurementUnitOfWork(sessions)
    app.dependency_overrides[authenticated_principal] = _principal({"projects": "edit"})
    app.dependency_overrides[shop_now] = lambda: datetime(2026, 9, 29, 10, 0)
    app.dependency_overrides[shop_today] = lambda: datetime(2026, 9, 29).date()
    lot = StockLot.create(
        warehouse="ЦАР", grn="FRX.26.0000001", package="", name="Корпус Molex 43025-0400",
        item_type="Комплектующие", purpose="Склад", unit="шт", quantity=Decimal("15"),
        storage_location="1F4", source_receiving_ids=("receiving-one",), article="43025-0400",
    )
    with app.state.fulfillment_uow_factory() as uow:
        uow.warehouse.add(lot)
        uow.commit()
    app.state.kitset_sheets_reader = FakeSheets()
    yield TestClient(app), lot
    del app.state.kitset_sheets_reader
    app.dependency_overrides.pop(authenticated_principal, None)
    app.dependency_overrides.pop(shop_now, None)
    app.dependency_overrides.pop(shop_today, None)
    for name in STATE:
        delattr(app.state, name)
    engine.dispose()


CALC = "https://docs.google.com/spreadsheets/d/1AbC-calc_id/edit#gid=0"


@pytest.fixture()
def scrap_allowance_on(monkeypatch):
    """Tests written with the «% брака» allowance on (switched off for now — «выдаём вровень», owner 10.10.2026)."""
    monkeypatch.setattr(kitsets, "SCRAP_APPLIED", True)


def test_the_kit_goes_out_exactly_to_the_need_without_the_scrap_allowance(kitset_api):
    """«Выдаём вровень» (owner 10.10.2026): «% брака» 5 of the wire stays on the card, «На партию» and the issued need
    are расход × тираж; a shortage goes out later as «Довыдача»."""
    client, _lot = kitset_api
    _load(client)
    wire = client.get("/api/techcards/kitsets/708К.4").json()["assemblies"][0]["components"][0]
    assert (wire["unit"], wire["scrap"], wire["batch"]) == ("м", "5", "15")

    issued = client.post("/api/techcards/kitsets/708К.4/issue", json={"deadline": "2026-10-10", "indexes": ["КБ1", "КБ2"]})
    assert issued.status_code == 200, issued.text
    with app.state.fulfillment_uow_factory() as uow:
        kb1 = next(request for request in uow.fulfillment.list(limit=10) if "КБ1" in request.purpose)
    assert sum(line.requirement for line in kb1.lines if line.name == "UL1007 22AWG") == Decimal("15")


def test_only_the_ticked_kb_gets_a_request_and_a_bad_pick_is_refused_by_name(kitset_api):
    """663К.3 (09.12.2026): the send added a КБ nobody chose. Now only the chosen index is sent; no list = 422."""
    client, _lot = kitset_api
    _load(client)
    url = "/api/techcards/kitsets/708К.4/issue"
    deadline = {"deadline": "2026-10-10"}

    assert client.post(url, json=deadline).status_code == 422  # indexes omitted
    assert client.post(url, json={**deadline, "indexes": []}).status_code == 422  # empty list
    unknown = client.post(url, json={**deadline, "indexes": ["КБ9"]})
    assert unknown.status_code == 422 and "КБ9" in unknown.json()["detail"]

    first = client.post(url, json={**deadline, "indexes": ["КБ1"]})
    assert first.status_code == 200, first.text
    assert [item["index"] for item in first.json()["created"]] == ["КБ1"]
    with app.state.fulfillment_uow_factory() as uow:
        assert [request.purpose for request in uow.fulfillment.list(limit=10)] == ["708К.4 · КБ1 · Жгут питания"]

    again = client.post(url, json={**deadline, "indexes": ["КБ1", "КБ2"]})
    assert again.status_code == 422 and "КБ1: уже отправлена" in again.json()["detail"]
    with app.state.fulfillment_uow_factory() as uow:
        assert len(uow.fulfillment.list(limit=10)) == 1  # the refusal is all-or-nothing

    second = client.post(url, json={**deadline, "indexes": ["КБ2"]})
    assert second.status_code == 200, second.text
    assert [item["index"] for item in second.json()["created"]] == ["КБ2"]


def test_a_second_send_creates_nothing_and_the_state_lists_the_sent_kb(kitset_api):
    client, _lot = kitset_api
    _load(client)
    assert client.post("/api/techcards/kitsets/708К.4/issue", json={"deadline": "2026-10-10", "indexes": ["КБ1", "КБ2"]}).status_code == 200

    again = client.post("/api/techcards/kitsets/708К.4/issue", json={"deadline": "2026-10-10", "indexes": ["КБ1", "КБ2"]})

    assert again.status_code == 422
    assert again.json()["detail"] == (
        "Не отправлено — КБ1: уже отправлена, заявка REQ.26.0000001 (Новая); "
        "КБ2: уже отправлена, заявка REQ.26.0000002 (Новая)."
    )
    state = client.get("/api/techcards/kitsets/708К.4/issue").json()
    assert [(row["index"], row["request"]["no"], row["request"]["status"]) for row in state["assemblies"]] == [
        ("КБ1", "REQ.26.0000001", "Новая"), ("КБ2", "REQ.26.0000002", "Новая"),
    ]
    with app.state.fulfillment_uow_factory() as uow:
        assert len(uow.fulfillment.list(limit=10)) == 2


def _load(client, **extra):
    return client.post("/api/techcards/kitsets/load", json={"url": CALC, **extra})


@pytest.mark.parametrize("number", ["", "   "])
def test_implicit_project_number_refuses_another_calculation_without_side_effects(kitset_api, monkeypatch, number):
    client, _lot = kitset_api
    assert _load(client, deadline="2026-10-20").status_code == 200
    before_card = client.get("/api/techcards/kitsets/708К.4").json()

    def snapshot():
        with app.state.techcards_uow_factory() as uow:
            return {
                table.name: uow.session.execute(select(table).order_by(*table.primary_key.columns)).all()
                for table in Base.metadata.sorted_tables
            }

    before = snapshot()
    effects = []
    for module, name in (
        (flow, "register_project"), (flow, "queue_project"), (flow, "set_project_addressee"),
        (flow, "add_plan_event"), (api.reserve_flow, "resync_project"),
        (api, "_project_requests"),
    ):
        effect = Mock()
        monkeypatch.setattr(module, name, effect)
        effects.append(effect)
    enqueue = Mock()
    monkeypatch.setattr(api, "_name_queue", lambda request: enqueue)
    effects.append(enqueue)
    app.state.kitset_sheets_reader = FakeSheets(calc_sheets(customer="Другой заказчик"))

    refused = _load(
        client, url="https://docs.google.com/spreadsheets/d/copied-calc_id/edit", number=number,
        deadline="2026-11-20", ship={"contact": "Другой получатель"},
        requests={"purpose": "Проект 708К.4", "delivery_point": "ЦАР", "procurement_deadline": "2026-11-10"},
    )

    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == (
        "В расчёте указан № 708К.4, но проект 708К.4 уже заведён из другого расчёта. "
        "Впишите № нового проекта в поле «№ проекта» или откройте 708К.4 и обновите его из расчёта."
    )
    assert snapshot() == before
    assert client.get("/api/techcards/kitsets/708К.4").json() == before_card
    for effect in effects:
        effect.assert_not_called()


@pytest.mark.parametrize(("source", "number"), [
    (CALC, ""),
    ("https://docs.google.com/spreadsheets/d/1AbC-calc_id/edit?usp=sharing#gid=123", ""),
    ("https://drive.google.com/open?id=1AbC-calc_id", ""),
    ("", ""),
    ("https://docs.google.com/spreadsheets/d/old-calc_id/edit", "708К.4"),
])
def test_same_calculation_or_explicit_number_refreshes_the_project(kitset_api, source, number):
    client, _lot = kitset_api
    assert _load(client).status_code == 200
    with app.state.techcards_uow_factory() as uow:
        card = uow.kitsets.get("708К.4")
        uow.kitsets.save(replace(card, calc_source=source, version=card.version + 1))
        uow.commit()
    app.state.kitset_sheets_reader = FakeSheets(calc_sheets(customer="Новый заказчик"))

    refreshed = _load(client, number=number)

    assert refreshed.status_code == 200, refreshed.text
    with app.state.techcards_uow_factory() as uow:
        updated = uow.kitsets.get("708К.4")
    assert (updated.customer, updated.calc_source, updated.version) == ("Новый заказчик", CALC, card.version + 2)


@pytest.mark.parametrize(("source", "incoming", "allowed"), [
    (" legacy-calc ", "legacy-calc", True),
    ("legacy-calc", "another-calc", False),
    ("legacy-calc", CALC, False),
    (CALC, "legacy-calc", False),
])
def test_calculation_comparison_falls_back_to_stripped_urls(kitset_api, source, incoming, allowed):
    client, _lot = kitset_api
    assert _load(client).status_code == 200
    with app.state.techcards_uow_factory() as uow:
        card = uow.kitsets.get("708К.4")
        uow.kitsets.save(replace(card, calc_source=source, version=card.version + 1))
        uow.commit()
    data = replace(flow.read_calc_by_link(CALC, FakeSheets), calc_source=incoming)
    command = flow.LoadKitsetCommand(
        data=data, number="", deadline=None, ship={}, actor=_principal({})().actor, now=datetime(2026, 9, 29, 10),
    )
    if allowed:
        assert flow.load_kitset(command, app.state.techcards_uow_factory, None, None).project == card.project
    else:
        with pytest.raises(kitsets.KitsetValidationError, match="уже заведён из другого расчёта"):
            flow.load_kitset(command, app.state.techcards_uow_factory, None, None)


@pytest.mark.parametrize("step", ["register_project", "add_plan_event"])
def test_busy_production_fails_the_load_whole_and_a_retry_completes_it(kitset_api, monkeypatch, step):
    """No half result («заведён, но не в реестре / без ДЛ»): a busy production lock is a 503, the retry finishes it."""
    from app.modules.production.resource_claims import ResourcesBusy

    client, _lot = kitset_api
    def busy(*_args, **_kwargs):
        raise ResourcesBusy("Производство занято другим запросом — повторите позже")
    with monkeypatch.context() as patch:
        patch.setattr(flow, step, busy)
        refused = _load(client, deadline="2026-10-20")
    assert refused.status_code == 503 and refused.json()["detail"].startswith("Производство занято")
    retried = _load(client, deadline="2026-10-20")
    assert retried.status_code == 200, retried.text
    res = retried.json()["res"]
    assert res["erp"] is not None and not (res["erp_error"] or res["deadline_error"])


def test_project_from_calculation_registers_plan_queue_and_addressee(kitset_api):
    client, _lot = kitset_api
    created = _load(client, deadline="2026-10-20", ship={"shipping_point": "Москва, склад 3", "contact": "Иван"})
    assert created.status_code == 200, created.text
    res = created.json()["res"]
    assert (res["project"], res["assemblies"], res["lines"]) == ("708К.4", 2, 3)
    assert res["erp"] == {"project": True, "positions": 2}
    assert res["ship"]["added"] == 2
    assert not (res["erp_error"] or res["ship_error"] or res["ship_to_error"] or res["deadline_error"])

    listing = client.get("/api/techcards/kitsets").json()
    assert listing["statuses"][:2] == ["Новый", "В работе"]
    assert listing["stages"] == [
        "Новый", "В работе", "Готово", "ОТК", "ОТК пройден", "Принято складом", "Упаковано", "Отгружено",
    ]
    assert listing["blockers"] == ["СТОП", "ОЖИД ИНФ", "ОЖИД КОМПЛ"]
    tile = listing["items"][0]
    assert (tile["project"], tile["status"], tile["kbs"]) == ("708К.4", "Новый", ["КБ1", "КБ2"])
    # Две отметки рядом с этапом (29.10): по факту ни ТК, ни комплекта ещё нет, ручного переключателя нет.
    assert {key: tile[key] for key in ("tc_ready", "kit_picked", "tc_manual", "kit_manual")} == {
        "tc_ready": False, "kit_picked": False, "tc_manual": None, "kit_manual": None,
    }

    with app.state.shipping_uow_factory() as uow:
        queued = list(uow.goods.by_project("708К.4"))
        addressee = uow.addressees.get("708К.4")
    assert sorted(good.article for good in queued) == ["708К.4КБ1", "708К.4КБ2"]
    assert addressee.shipping_point == "Москва, склад 3"
    with app.state.production_uow_factory() as uow:
        assert [item.project for item in uow.plan_projects.list()] == ["708К.4"]
        assert [event.kind for event in uow.plan_events.list()] == ["Дедлайн"]


def test_spec_edits_survive_refresh_and_issue_reserves_picked_lot(kitset_api):
    client, lot = kitset_api
    _load(client)
    lots = client.get("/api/techcards/kitsets/lots", params={"q": "43025"}).json()["lots"]
    assert [item["grn"] for item in lots] == ["FRX.26.0000001"]
    saved = client.put("/api/techcards/kitsets/708К.4/lines", json={"edits": [{
        "index": "КБ1", "art": "43025-0400", "per": "2", "scrap": "0", "name": "Корпус Molex",
        "lot": {"lot_id": lots[0]["lot_id"], "warehouse": "ЦАР", "grn": "FRX.26.0000001", "package": ""},
    }]})
    assert saved.json()["res"]["updated"] == 1
    refreshed = _load(client, number="708К.4")
    assert refreshed.status_code == 200
    card = client.get("/api/techcards/kitsets/708К.4").json()
    housing = card["assemblies"][0]["components"][1]
    assert (housing["per"], housing["scrap"], housing["batch"], housing["lot"]["grn"]) == ("2", "0", "20", "FRX.26.0000001")

    missing = client.post("/api/techcards/kitsets/708К.4/issue", json={})
    assert missing.status_code == 422
    issued = client.post("/api/techcards/kitsets/708К.4/issue", json={"deadline": "2026-10-10", "indexes": ["КБ1", "КБ2"]})
    assert issued.status_code == 200, issued.text
    body = issued.json()
    assert body["message"].startswith("Заявок создано: 2, из них ждут поставки: 2")
    with app.state.fulfillment_uow_factory() as uow:
        requests = {request.purpose: request for request in uow.fulfillment.list(limit=10)}
        stock = uow.warehouse.get(lot.id)
    kb1 = requests["708К.4 · КБ1 · Жгут питания"]
    bound = [line for line in kb1.lines if line.lot is not None]
    assert [(line.name, line.reserved) for line in bound] == [("Корпус Molex", Decimal("15"))]
    assert stock.available == 0
    # The lot held 15 of 20: the rest waits as its own line, as SUPPLYMAP splits the need.
    assert sum(line.requirement for line in kb1.lines if line.name == "Корпус Molex") == Decimal("20")


def test_piece_lines_default_to_no_scrap_and_batch_in_whole_pieces_up_to_the_issue(kitset_api, scrap_allowance_on):
    """Василий, 04.10: «округлять шт, половинки быть не может. Пока даём без брака»."""
    client, _lot = kitset_api
    _load(client)
    card = client.get("/api/techcards/kitsets/708К.4").json()
    wire, housing = card["assemblies"][0]["components"]
    assert (wire["unit"], wire["scrap"], wire["batch"]) == ("м", "5", "15.75")
    assert (housing["unit"], housing["scrap"], housing["batch"]) == ("шт", "0", "20")

    client.put("/api/techcards/kitsets/708К.4/lines", json={"edits": [
        {"index": "КБ1", "art": "43025-0400", "per": "1.5", "scrap": "5"},
    ]})
    housing = client.get("/api/techcards/kitsets/708К.4").json()["assemblies"][0]["components"][1]
    assert housing["batch"] == "16"  # 1,5 × 10 × 1,05 = 15,75 → 16 шт

    issued = client.post("/api/techcards/kitsets/708К.4/issue", json={"deadline": "2026-10-10", "indexes": ["КБ1", "КБ2"]})
    assert issued.status_code == 200, issued.text
    with app.state.fulfillment_uow_factory() as uow:
        kb1 = next(request for request in uow.fulfillment.list(limit=10) if "КБ1" in request.purpose)
    need = {}
    for line in kb1.lines:
        need[line.name] = need.get(line.name, Decimal("0")) + line.requirement
    assert need == {"UL1007 22AWG": Decimal("15.75"), "Корпус Molex": Decimal("16")}


def test_supply_marks_documents_bom_techcard_and_cascade_delete(kitset_api):
    client, _lot = kitset_api
    _load(client)
    supply = client.get("/api/techcards/kitsets/708К.4/supply").json()
    assert {line["art"]: line["stage"] for line in supply["lines"]} == {
        "UL1007 22AWG": "не заведено", "43025-0400": "не заведено", "43030-0007": "не заведено",
    }
    # Unit by the spec line's type, as the calc import (unitForType_): wire in metres, the rest in pieces.
    assert {line["art"]: line["unit"] for line in supply["lines"]} == {
        "UL1007 22AWG": "м", "43025-0400": "шт", "43030-0007": "шт",
    }
    card = client.get("/api/techcards/kitsets/708К.4").json()
    assert card["assemblies"][0]["components"][0]["unit"] == "м"

    marked = client.post("/api/techcards/kitsets/708К.4/marks", json={"kb": "КБ1", "kind": "stage", "value": "В работе"})
    assert marked.status_code == 200, marked.text
    card = client.get("/api/techcards/kitsets/708К.4").json()
    assert card["assemblies"][0]["stage"]["status"] == "В работе"
    assert card["assemblies"][0]["stage"]["manual"] is True

    attached = client.post("/api/techcards/kitsets/708К.4/documents", json={
        "index": "кб1", "file_name": "Чертёж.pdf", "content_type": "application/pdf",
        "content_b64": base64.b64encode(b"%PDF-1.4 test").decode(),
    })
    assert attached.status_code == 201, attached.text
    document = attached.json()["res"]
    assert document["name"] == "708К.4КБ1 — Чертёж.pdf"
    card = client.get("/api/techcards/kitsets/708К.4").json()
    assert card["assemblies"][0]["kd"] == [{
        "id": document["id"], "index": "КБ1", "name": "708К.4КБ1 — Чертёж.pdf", "size": 13, "stored": True,
        "url": None, "uploaded_at": "2026-09-29T10:00:00", "who": "Технолог", "kind": "file",
    }]
    # Файл — в базе ERP: карточка ведёт на выдачу байтов, открывается во вкладке под своим именем.
    downloaded = client.get(f"/api/techcards/kitsets/708К.4/documents/{document['id']}")
    assert downloaded.status_code == 200, downloaded.text
    assert downloaded.content == b"%PDF-1.4 test"
    assert downloaded.headers["content-type"] == "application/pdf"
    assert downloaded.headers["content-disposition"] == (
        "inline; filename*=UTF-8''708%D0%9A.4%D0%9A%D0%911%20%E2%80%94%20%D0%A7%D0%B5%D1%80%D1%82%D1%91%D0%B6.pdf"
    )

    bom = client.get("/api/techcards/kitsets/708К.4/bom/КБ1").json()
    assert [(c["art"], c["qty"], c["scrap"]) for c in bom["components"]] == [
        ("UL1007 22AWG", "1.5", "0.05"), ("43025-0400", "2", "0"),
    ]
    opened = client.post("/api/techcards/kitsets/708К.4/techcards/КБ1", json={})
    again = client.post("/api/techcards/kitsets/708К.4/techcards/КБ1", json={})
    assert opened.json()["card_id"] == again.json()["card_id"]
    card = client.get("/api/techcards/kitsets/708К.4").json()
    assert card["assemblies"][0]["techcard"]["status"] == "Черновик"

    deleted = client.delete("/api/techcards/kitsets/708К.4")
    assert deleted.status_code == 200, deleted.text
    res = deleted.json()["res"]
    assert (res["deleted"], res["cards"]["cards"], res["gp"]["deleted"], res["erp"]) == (3, 1, 2, {"Проекты": 1})
    assert res["journal"] == {"deleted": 1}  # the manual stage mark «В работе» goes with the project
    gone = client.get("/api/techcards/kitsets/708К.4")
    assert gone.status_code == 404
    assert gone.json()["detail"]["gone"] is True
    # tcKitsetDelete не трогает лист «КД»: вложение возвращается с проектом.
    _load(client)
    back = client.get("/api/techcards/kitsets/708К.4").json()
    assert [item["id"] for item in back["assemblies"][0]["kd"]] == [document["id"]]
    # …а журнал начинается с чистого листа: старая отметка этапа не возвращается.
    assert back["journal"] == [] and back["assemblies"][0]["stage"]["manual"] is False
    assert client.get(f"/api/techcards/kitsets/708К.4/documents/{document['id']}").content == b"%PDF-1.4 test"


def _attach(client, name, content=b"x", index="КБ2"):
    return client.post("/api/techcards/kitsets/708К.4/documents", json={
        "index": index, "file_name": name, "content_b64": base64.b64encode(content).decode(),
    })


def test_kd_detach_removes_row_and_bytes(kitset_api):
    """`tcKdDelete`: строка реестра и файл уходят из ERP; повтор — ничего не удаляет."""
    client, _lot = kitset_api
    _load(client)
    first, second = _attach(client, "Схема.png").json()["res"], _attach(client, "ТЗ.docx").json()["res"]
    downloaded = client.get(f"/api/techcards/kitsets/708К.4/documents/{first['id']}")
    assert downloaded.headers["content-type"] == "application/octet-stream"
    removed = client.delete(f"/api/techcards/kitsets/708К.4/documents/{first['id']}")
    assert removed.json()["res"] == {"deleted": 1}
    assert client.get(f"/api/techcards/kitsets/708К.4/documents/{first['id']}").status_code == 404
    card = client.get("/api/techcards/kitsets/708К.4").json()
    assert [item["id"] for item in card["assemblies"][1]["kd"]] == [second["id"]]
    again = client.delete(f"/api/techcards/kitsets/708К.4/documents/{first['id']}")
    assert again.json()["res"] == {"deleted": 0}
    # Чужой проект не отдаёт и не удаляет файл по одному id.
    assert client.get(f"/api/techcards/kitsets/708К.5/documents/{second['id']}").status_code == 404


def test_kd_limits_and_checks_come_before_storing(kitset_api):
    """20 МБ на файл, известная сборка, непустой файл — без Google, без 503."""
    client, _lot = kitset_api
    _load(client)
    too_big = _attach(client, "big.pdf", b"x" * (20 * 1024 * 1024 + 1))
    assert too_big.status_code == 422
    assert "20 МБ" in too_big.json()["detail"]
    assert _attach(client, "x.pdf", index="КБ9").status_code == 422
    assert _attach(client, "max.pdf", b"x" * (20 * 1024 * 1024)).status_code == 201
    card = client.get("/api/techcards/kitsets/708К.4").json()
    assert [item["name"] for item in card["assemblies"][1]["kd"]] == ["708К.4КБ2 — max.pdf"]


def _drive_only_row(project="708К.4", index="КБ1"):
    """A register row attached while КД lived on Drive (migration 0068): only a file id and a link, no bytes."""
    from app.modules.techcards.kitset_infrastructure import KitDocumentRow

    row_id = UUID("70000000-0000-0000-0000-000000000001")
    with app.state.techcards_uow_factory() as uow:
        uow.session.add(KitDocumentRow(
            id=row_id, project=project, item_index=index, file_name=f"{project}{index} — Старый.pdf",
            file_id="drive-old", url="https://drive.google.com/file/d/drive-old/view?usp=drivesdk",
            uploaded_at=datetime(2026, 9, 29, 9, 0), uploaded_by="Технолог",
        ))
        uow.commit()
    return row_id


def test_kd_historical_drive_row_is_a_read_only_link(kitset_api):
    """Строка из времён Диска: байтов в ERP нет — выдача 404, карточка показывает архивную ссылку; отвязать можно."""
    client, _lot = kitset_api
    _load(client)
    row_id = _drive_only_row()
    card = client.get("/api/techcards/kitsets/708К.4").json()
    assert card["assemblies"][0]["kd"] == [{
        "id": str(row_id), "index": "КБ1", "name": "708К.4КБ1 — Старый.pdf", "size": None, "stored": False,
        "url": "https://drive.google.com/file/d/drive-old/view?usp=drivesdk",
        "uploaded_at": "2026-09-29T09:00:00", "who": "Технолог", "kind": "file",
    }]
    assert client.get(f"/api/techcards/kitsets/708К.4/documents/{row_id}").status_code == 404
    removed = client.delete(f"/api/techcards/kitsets/708К.4/documents/{row_id}")
    assert removed.json()["res"] == {"deleted": 1}
    assert client.get("/api/techcards/kitsets/708К.4").json()["assemblies"][0]["kd"] == []


def test_view_only_reads_but_cannot_write(kitset_api):
    client, _lot = kitset_api
    _load(client)
    app.dependency_overrides[authenticated_principal] = _principal({"projects": "view"})
    assert client.get("/api/techcards/kitsets").status_code == 200
    assert client.get("/api/techcards/kitsets/708К.4").status_code == 200
    assert _load(client).status_code == 403
    assert client.delete("/api/techcards/kitsets/708К.4").status_code == 403
    app.dependency_overrides[authenticated_principal] = _principal({"techcards": "edit"})
    assert client.get("/api/techcards/kitsets").status_code == 403
    # Экран мастера показывает плитки проектов: «Ресурсное планирование» читает список, но не карточку.
    app.dependency_overrides[authenticated_principal] = _principal({"production": "edit"})
    assert client.get("/api/techcards/kitsets").status_code == 200
    assert client.get("/api/techcards/kitsets/708К.4").status_code == 403


LINK = "https://docs.google.com/spreadsheets/d/1AbC-calc_id/edit#gid=0"
SHEETS = {
    "ЗКЗ": [
        ["Название проекта", ""], ["Номер", "708К.4"], ["Заказчик", "ООО Заказчик"], [],
        ["№", "Индекс сборки", "Наименование сборки по чертежу", "Кол-во 1", "Вкл. в расчет?"],
        ["1", "кб1", "Жгут питания", "10", "1"],
    ],
    "СПЯ": [
        ["Сборка", "Артикул КД", "Тип", "Наименование", "Кол-во на комплект", "Ссылка"],
        ["КБ1", "UL1007 22AWG", "Провод", "", "1,5", ""],
    ],
    "КБ1": [[], [], [], [], ["", "1", "UL1007", "2", "0,15", "", "", "лудить"]],
}


def test_project_from_calculation_link_reads_google_sheet(kitset_api):
    """`tcReadCalcKitset_(calcUrl)`: ЗКЗ + СПЯ by link; the file title refines the number; link kept as РАСЧЁТ."""
    client, _lot = kitset_api
    reader = FakeSheets(SHEETS, title="708К.4.1 Расчет")
    app.state.kitset_sheets_reader = reader
    response = client.post("/api/techcards/kitsets/load", json={"url": LINK})
    assert response.status_code == 200, response.text
    assert response.json()["res"]["project"] == "708К.4.1"
    # Листы КБn (длины резки для генератора) читаются тем же заведением и хранятся в карточке.
    assert reader.calls == [("1AbC-calc_id", ("ЗКЗ", "СПЯ")), ("1AbC-calc_id", ("КБ1",))]
    card = client.get("/api/techcards/kitsets/708К.4.1").json()
    assert card["calc_source"] == LINK
    assert [item["art"] for item in card["assemblies"][0]["components"]] == ["UL1007 22AWG"]
    bom = client.get("/api/techcards/kitsets/708К.4.1/bom/КБ1").json()
    assert bom["calc_ops"] == [{"code": "1", "comp": "UL1007", "n": "2", "l": "0,15", "req": "лудить"}]
    assert len(reader.calls) == 2  # генератор открывается из базы, Google не ждёт


def test_old_card_reads_the_kb_sheet_once_and_keeps_it(kitset_api):
    client, _lot = kitset_api
    reader = FakeSheets({name: rows for name, rows in SHEETS.items() if name != "КБ1"}, title="708К.4.1 Расчет")
    app.state.kitset_sheets_reader = reader
    assert client.post("/api/techcards/kitsets/load", json={"url": LINK}).status_code == 200
    with app.state.techcards_uow_factory() as uow:  # карточка из времени, когда листы КБn не хранились
        kitset = uow.kitsets.get("708К.4.1")
        uow.kitsets.save(replace(kitset, version=kitset.version + 1, assemblies=tuple(
            replace(item, calc_ops=None) for item in kitset.assemblies)))
        uow.commit()
    reader.sheets = SHEETS
    first = client.get("/api/techcards/kitsets/708К.4.1/bom/КБ1").json()
    assert first["calc_ops"][0]["l"] == "0,15"
    calls = len(reader.calls)
    assert client.get("/api/techcards/kitsets/708К.4.1/bom/КБ1").json()["calc_ops"] == first["calc_ops"]
    assert len(reader.calls) == calls


def test_calculation_link_refusals(kitset_api):
    from app.modules.requests.application import CalcSheetError

    client, _lot = kitset_api
    assert client.post("/api/techcards/kitsets/load", json={"url": "https://example.test/x"}).status_code == 422
    assert client.post("/api/techcards/kitsets/load", json={}).status_code == 422
    app.state.kitset_sheets_reader = FakeSheets({}, error=CalcSheetError("Нет доступа к таблице расчёта", "access"))
    refused = client.post("/api/techcards/kitsets/load", json={"url": LINK})
    assert refused.status_code == 422
    assert "Нет доступа" in refused.json()["detail"]


def test_generator_bom_reads_kb_sheet_of_the_linked_calculation(kitset_api):
    """`tcLoadBomFromKit.calcOps` = `tcCalcOps_(card.calcUrl, index)`: the КБn sheet from row 5, B/C/D/E/H;
    a read failure gives an empty list, never an error."""
    from app.modules.requests.application import CalcSheetError

    client, _lot = kitset_api
    kb = [
        ["Операции КБ1"], [], [], ["№", "Код", "Комплектующее", "n", "L", "", "", "Требования к задаче"],
        ["1", "CUT_WIRE", "UL1007  22AWG", "4", "0,16", "", "", "L=150мм +\nSHF-001T"],
        ["2", "", "итого", "", "", "", "", ""],
        ["3", "SDR_tin"],
    ]
    reader = FakeSheets({**SHEETS, "КБ1": kb}, title="708К.4.1 Расчет")
    app.state.kitset_sheets_reader = reader
    assert client.post("/api/techcards/kitsets/load", json={"url": LINK}).status_code == 200
    bom = client.get("/api/techcards/kitsets/708К.4.1/bom/КБ1").json()
    assert reader.calls[-1] == ("1AbC-calc_id", ("КБ1",))
    with app.state.techcards_uow_factory() as uow:  # листы КБn ещё не читались — генератор прочитает сам
        kitset = uow.kitsets.get("708К.4.1")
        uow.kitsets.save(replace(kitset, version=kitset.version + 1, assemblies=tuple(
            replace(item, calc_ops=None) for item in kitset.assemblies)))
        uow.commit()
    app.state.kitset_sheets_reader = FakeSheets({}, error=CalcSheetError("Нет доступа к таблице расчёта", "access"))
    failed = client.get("/api/techcards/kitsets/708К.4.1/bom/КБ1").json()
    assert bom["calc_ops"] == [
        {"code": "CUT_WIRE", "comp": "UL1007 22AWG", "n": "4", "l": "0,16", "req": "L=150мм + SHF-001T"},
        {"code": "SDR_tin", "comp": "", "n": "", "l": "", "req": ""},
    ]
    assert failed["calc_ops"] == []
    assert bom["run"] == "10"


def test_project_status_in_one_click(kitset_api):
    client, _lot = kitset_api
    _load(client)
    kbs = [item["index"] for item in client.get("/api/techcards/kitsets/708К.4").json()["assemblies"]]
    assert len(kbs) >= 2

    staged = client.post("/api/techcards/kitsets/708К.4/status", json={"action": "status", "value": "В работе"})
    assert staged.status_code == 200, staged.text
    card = staged.json()["card"]
    assert card["status"] == "В работе"
    assert {item["stage"]["status"] for item in card["assemblies"]} == {"В работе"}
    assert card["terminals"] == ["Отменён"] and card["blockers"] == ["СТОП", "ОЖИД ИНФ", "ОЖИД КОМПЛ"]

    no_reason = client.post("/api/techcards/kitsets/708К.4/status", json={"action": "block", "value": "СТОП"})
    assert no_reason.status_code == 422
    # 29.10: ХОЛД и ПАУЗА — это «СТОП»; новое старое слово — 422 с заменой.
    for word in ("ХОЛД", "ПАУЗА"):
        old = client.post("/api/techcards/kitsets/708К.4/status", json={"action": "block", "value": word, "text": "x"})
        assert (old.status_code, old.json()["detail"]) == (422, f"Блокера «{word}» больше нет — теперь «СТОП».")
    held = client.post("/api/techcards/kitsets/708К.4/status", json={"action": "block", "value": "СТОП", "text": "ждём оплату"})
    card = held.json()["card"]
    assert card["blocker"] == "СТОП" and card["blocker_info"]["text"] == "ждём оплату"
    tile = next(item for item in client.get("/api/techcards/kitsets").json()["items"] if item["project"] == "708К.4")
    assert (tile["status"], tile["blocker"]) == ("В работе", "СТОП")
    card = client.post("/api/techcards/kitsets/708К.4/status", json={"action": "unblock"}).json()["card"]
    assert card["blocker"] == "" and card["blocker_info"] is None

    # Отмена проекта — только с причиной (окно подтверждения); причина — в журнале проекта.
    silent = client.post("/api/techcards/kitsets/708К.4/status", json={"action": "status", "value": "Отменён"})
    assert (silent.status_code, silent.json()["detail"]) == (422, "Напишите причину отмены проекта.")
    # «Производство: правка» без «Проектов» отменить проект из карточки не может.
    app.dependency_overrides[authenticated_principal] = _principal({"production": "edit"})
    foreman = client.post("/api/techcards/kitsets/708К.4/status", json={"action": "status", "value": "Отменён", "text": "x"})
    assert foreman.status_code == 403
    app.dependency_overrides[authenticated_principal] = _principal({"projects": "edit"})
    closed = client.post("/api/techcards/kitsets/708К.4/status", json={"action": "status", "value": "Отменён", "text": "заказчик отказался"}).json()["card"]
    assert closed["status"] == "Отменён"
    # Вторая отмена — 409, второй строки журнала нет.
    again = client.post("/api/techcards/kitsets/708К.4/status", json={"action": "status", "value": "Отменён", "text": "ещё раз"})
    assert again.status_code == 409 and "уже закрыт" in again.json()["detail"]
    # Этап у закрытого проекта сначала возвращает его в работу.
    reopened = client.post("/api/techcards/kitsets/708К.4/status", json={"action": "status", "value": "авто"}).json()["card"]
    assert reopened["status"] == "Новый"
    assert all(item["stage"]["manual"] is False for item in reopened["assemblies"])

    # «Готово» (производство закончено) и «ОТК пройден» ставятся руками (владелец 29.10).
    for word in ("Готово", "ОТК пройден"):
        manual = client.post("/api/techcards/kitsets/708К.4/status", json={"action": "status", "value": word})
        assert manual.status_code == 200, manual.text
        assert manual.json()["card"]["status"] == word
    back = client.post("/api/techcards/kitsets/708К.4/status",
                       json={"action": "status", "value": "Готово", "reason": "ОТК вернул"})
    assert back.status_code == 200 and back.json()["card"]["status"] == "Готово"
    bad = client.post("/api/techcards/kitsets/708К.4/status", json={"action": "status", "value": "Готов"})
    assert bad.status_code == 422

    noted = client.post("/api/techcards/kitsets/708К.4/journal", json={"kind": "deadline", "deadline": "2026-10-20"})
    assert noted.status_code == 200, noted.text
    card = noted.json()["card"]
    assert card["deadline"] == "2026-10-20"
    assert [event["kind"] for event in card["journal"][:2]] == ["Дедлайн", "Этап КБ"]


def test_project_folder_link_is_set_changed_cleared_and_journaled(kitset_api):
    client, _lot = kitset_api
    _load(client)
    url = "/api/techcards/kitsets/708К.4/folder"
    assert client.get("/api/techcards/kitsets/708К.4").json()["folder_url"] is None

    set_ = client.put(url, json={"url": " https://drive.google.com/drive/folders/abc "})
    assert set_.status_code == 200, set_.text
    card = set_.json()["card"]
    assert card["folder_url"] == "https://drive.google.com/drive/folders/abc"
    assert card["journal"][0]["kind"] == "Комментарий" and "не задана → https://drive.google.com" in card["journal"][0]["text"]
    assert client.get("/api/techcards/kitsets/708К.4").json()["folder_url"] == card["folder_url"]

    # Та же ссылка второй раз — не правка, журнал не растёт.
    again = client.put(url, json={"url": "https://drive.google.com/drive/folders/abc"}).json()["card"]
    assert len(again["journal"]) == len(card["journal"])

    changed = client.put(url, json={"url": "http://server/projects/708"}).json()["card"]
    assert changed["folder_url"] == "http://server/projects/708"

    # Обновление из расчёта ссылку не стирает.
    assert _load(client).status_code == 200
    assert client.get("/api/techcards/kitsets/708К.4").json()["folder_url"] == "http://server/projects/708"

    cleared = client.put(url, json={"url": ""}).json()["card"]
    assert cleared["folder_url"] is None and "ссылка убрана" in cleared["journal"][0]["text"]


@pytest.mark.parametrize("bad", ["drive.google.com/x", "ftp://host/x", "javascript:alert(1)", "https://", "https://a b", "https://x/" + "a" * 1100])
def test_project_folder_link_refuses_non_http_urls(kitset_api, bad):
    client, _lot = kitset_api
    _load(client)
    res = client.put("/api/techcards/kitsets/708К.4/folder", json={"url": bad})
    assert res.status_code == 422, res.text
    assert client.get("/api/techcards/kitsets/708К.4").json()["folder_url"] is None


def test_project_folder_link_needs_edit_right_and_a_known_project(kitset_api):
    client, _lot = kitset_api
    _load(client)
    assert client.put("/api/techcards/kitsets/нет/folder", json={"url": "https://x.test/a"}).status_code == 404
    app.dependency_overrides[authenticated_principal] = _principal({"projects": "view"})
    assert client.put("/api/techcards/kitsets/708К.4/folder", json={"url": "https://x.test/a"}).status_code == 403


def _side_effects(lot):
    """What a stage change must never touch: kit requests, the lot's stock and reserve, shop tasks, goods."""
    with app.state.fulfillment_uow_factory() as uow:
        requests = sorted((str(item.id), item.status.value, item.version) for item in uow.fulfillment.list(limit=100))
        stock = uow.warehouse.get(lot.id)
    with app.state.production_uow_factory() as uow:
        tasks = len(uow.production.list(limit=100))
    with app.state.shipping_uow_factory() as uow:
        goods = len(uow.goods.list(limit=100))
    return requests, (stock.balance, stock.reserved, stock.version), tasks, goods


def test_manual_stage_change_previews_skips_needs_a_reason_back_and_closes_the_skipped_kits(kitset_api):
    client, lot = kitset_api
    _load(client)
    assert client.post("/api/techcards/kitsets/708К.4/issue", json={"deadline": "2026-10-10", "indexes": ["КБ1", "КБ2"]}).status_code == 200
    before = _side_effects(lot)

    preview = client.get("/api/techcards/kitsets/708К.4/status/preview", params={"value": "Отгружено"})
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert (body["direction"], body["reason_required"], body["error"]) == ("forward", False, "")
    assert [(kb["kb"], kb["from"], kb["to"], kb["skipped"]) for kb in body["kbs"]] == [
        ("КБ1", "Новый", "Отгружено", ["В работе", "Готово", "ОТК", "ОТК пройден", "Принято складом", "Упаковано"]),
        ("КБ2", "Новый", "Отгружено", ["В работе", "Готово", "ОТК", "ОТК пройден", "Принято складом", "Упаковано"]),
    ]
    assert body["kbs"][0]["warnings"] == [
        "Закроется (пропущено вручную: Новый → Отгружено): заявок на комплектацию — 1.",
    ]
    assert [item["kind"] for item in body["kbs"][0]["close"]] == ["kit_request"]
    assert body["totals"]["kit_requests"] == 2 and body["preview_token"]
    # Предпросмотр ничего не пишет.
    assert client.get("/api/techcards/kitsets/708К.4").json()["status"] == "Новый"

    # КБ2 руками вперёд, затем проект на «Принято складом»: КБ1 поднимается, КБ2 (уже выше) не понижается.
    kb2 = client.post("/api/techcards/kitsets/708К.4/marks", json={"kb": "КБ2", "kind": "stage", "value": "Отгружено"})
    assert kb2.status_code == 200, kb2.text
    staged = client.post("/api/techcards/kitsets/708К.4/status", json={"action": "status", "value": "Принято складом"})
    assert staged.status_code == 200, staged.text
    assert staged.json()["change"]["kbs"][1]["note"] == "Выше выбранного этапа — не понижаем."
    card = staged.json()["card"]
    stages = {item["index"]: item["stage"] for item in card["assemblies"]}
    assert (stages["КБ1"]["status"], stages["КБ2"]["status"]) == ("Принято складом", "Отгружено")
    assert stages["КБ1"]["skipped"] == ["В работе", "Готово", "ОТК", "ОТК пройден"]
    assert card["journal"][0]["from_value"] == "Новый" and card["journal"][0]["value"] == "Принято складом"

    # Назад — только с причиной (и для проекта, и для КБ).
    refused = client.post("/api/techcards/kitsets/708К.4/status", json={"action": "status", "value": "В работе"})
    assert refused.status_code == 422 and refused.json()["detail"] == "Этап назад — напишите причину."
    refused = client.post("/api/techcards/kitsets/708К.4/marks", json={"kb": "КБ2", "kind": "stage", "value": "Новый"})
    assert refused.status_code == 422 and refused.json()["detail"] == "Этап назад — напишите причину."
    back = client.post("/api/techcards/kitsets/708К.4/status", json={
        "action": "status", "value": "В работе", "reason": "вернули на доработку",
    })
    assert back.status_code == 200, back.text
    assert back.json()["change"]["direction"] == "back" and back.json()["events"] == 2
    assert back.json()["card"]["journal"][0]["reason"] == "вернули на доработку"

    # Вперёд пропущенное закрыто (владелец 12.10): заявки «Новая» отменены, РЕЗЕРВ партии вернулся, остаток тот же;
    # назад ничего не открылось.
    requests, (balance, reserved, _version), tasks, goods = _side_effects(lot)
    assert {status for _id, status, _v in requests} == {"Отменена"}
    assert (balance, reserved, tasks, goods) == (before[1][0], 0, before[2], before[3])


def test_stage_apply_with_a_stale_preview_token_is_409_and_writes_nothing(kitset_api):
    client, lot = kitset_api
    _load(client)
    assert client.post("/api/techcards/kitsets/708К.4/issue", json={"deadline": "2026-10-10", "indexes": ["КБ1", "КБ2"]}).status_code == 200
    preview = client.get("/api/techcards/kitsets/708К.4/status/preview", params={"value": "В работе"}).json()
    before = _side_effects(lot)

    stale = client.post("/api/techcards/kitsets/708К.4/status", json={
        "action": "status", "value": "В работе", "preview_token": "0" * 32,
    })
    assert stale.status_code == 409
    assert stale.json()["detail"] == "Этапы проекта или связанные задания изменились — обновите и повторите"
    assert _side_effects(lot) == before

    applied = client.post("/api/techcards/kitsets/708К.4/marks", json={
        "kb": "", "kind": "stage", "value": "В работе", "preview_token": preview["preview_token"],
    })
    assert applied.status_code == 200, applied.text
    # «В работе» комплекты не отменяет (владелец 17.11): заявки и резерв партии — как были.
    assert applied.json()["change"]["totals"]["kit_requests"] == 0
    assert _side_effects(lot)[:2] == before[:2]
    # «Производственный план» — тот же ответ.
    app.dependency_overrides[authenticated_principal] = _principal({"projects": "edit", "production": "edit"})
    plan_preview = client.get("/api/production/plan/stage-preview", params={"project": "708К.4", "value": "ОТК"})
    assert plan_preview.status_code == 200, plan_preview.text
    # С «Готово» и выше незанятая заявка (ничего не набрано) закрывается.
    assert plan_preview.json()["preview_token"]
    assert [item["kind"] for item in plan_preview.json()["kbs"][0]["close"]] == ["kit_request"]


def _worked_task(number: str, kb: str = "КБ1"):
    """A running shop task of 708К.4 with a box of 4 pcs handed in — work done."""
    from uuid import uuid4

    from app.modules.production.domain import ProductionOperation, ProductionTask
    from app.modules.production.infrastructure import ProductionBoxRow

    task = ProductionTask.create(
        number=number, source_idempotency_key=f"task-{number}", source_fingerprint="fp", project="708К.4", item=kb,
        name="Жгут", quantity=10, fulfillment_request_id=None, deadline=None, launched_by="Мастер",
        created_at=datetime(2026, 9, 29, 9, 0), operations=(ProductionOperation.create(
            position=1, code="OP-01", stage="Разделка", description="Кабель", seconds_per_unit=Decimal("60"),
            setup_seconds=Decimal("0"), quantity=10,
        ),),
    )
    with app.state.production_uow_factory() as uow:
        uow.production.add(task)
        uow.session.add(ProductionBoxRow(
            id=uuid4(), version=1, task_id=task.id, operation_id=task.operations[0].id, item=kb, operation_position=1,
            operator_id=uuid4(), quantity=Decimal(4), consumed=Decimal(0), reserved=Decimal(0),
            status="Закрыта оператором", created_at=datetime(2026, 9, 29, 9, 30), return_reason="", rejected=Decimal(0),
        ))
        uow.commit()
    return task


def _task_status(task) -> str:
    with app.state.production_uow_factory() as uow:
        return uow.production.get(task.id).status.value


def test_a_stage_that_cancels_a_worked_task_is_409_with_the_list_until_confirmed(kitset_api):
    """Владелец 02.12.2026: смена этапа не отменяет молча задание, по которому уже работали — 409 со списком на всех
    трёх путях записи, отмена — только с `confirm_cancel`."""
    client, _lot = kitset_api
    _load(client)
    app.dependency_overrides[authenticated_principal] = _principal({"projects": "edit", "production": "edit"})
    task = _worked_task("ПЗ-0083")
    work = "коробки: 1"

    preview = client.get("/api/techcards/kitsets/708К.4/status/preview", params={"value": "Принято складом", "kb": "КБ1"})
    assert preview.status_code == 200, preview.text
    [flagged] = [item for item in preview.json()["close"] if item["kind"] == "task"]
    assert (flagged["worked"], flagged["work"]) == (True, work)
    token = preview.json()["preview_token"]

    refusals = [
        client.post("/api/techcards/kitsets/708К.4/marks", json={
            "kb": "КБ1", "kind": "stage", "value": "Принято складом", "preview_token": token,
        }),
        client.post("/api/production/plan/events", json={
            "project": "708К.4", "kind": "stage", "item_index": "КБ1", "value": "Принято складом", "preview_token": token,
        }),
        client.post("/api/techcards/kitsets/708К.4/status", json={"action": "status", "value": "Принято складом"}),
    ]
    for refused in refusals:
        assert refused.status_code == 409, refused.text
        detail = refused.json()["detail"]
        assert detail["code"] == "worked_tasks" and detail["preview_token"]
        assert detail["tasks"] == [{"id": str(task.id), "number": "ПЗ-0083", "name": "Жгут", "work": work}]
        assert detail["message"] == (
            f"Будут отменены задания с выполненной работой: ПЗ-0083 ({work}). Подтвердите отмену или выберите «ОТК»."
        )
    assert _task_status(task) == "Запущено"
    assert client.get("/api/techcards/kitsets/708К.4").json()["journal"] == []

    # «ОТК» — задание остаётся без подтверждения: изделия идут в ОТК по коробкам.
    # Сделано 0 из 10, в коробках 4 — «не готово»: на всех путях записи 409 `not_ready`, подтверждение — `confirm_not_ready`.
    not_ready = [
        client.post("/api/techcards/kitsets/708К.4/marks", json={"kb": "КБ1", "kind": "stage", "value": "ОТК"}),
        client.post("/api/production/plan/events", json={
            "project": "708К.4", "kind": "stage", "item_index": "КБ1", "value": "ОТК",
        }),
        client.post("/api/techcards/kitsets/708К.4/status", json={"action": "status", "value": "ОТК"}),
    ]
    for refused in not_ready:
        assert refused.status_code == 409, refused.text
        detail = refused.json()["detail"]
        assert detail["code"] == "not_ready" and detail["preview_token"]
        # Весь проект (без КБ) перечисляет и КБ без заданий: тираж 4, ничего не сделано и не в коробках.
        rows = [item["text"] for item in detail["not_ready"]]
        assert rows[0] == "сделано 0 из 10, в коробках 4" and set(rows[1:]) <= {"сделано 0 из 4, в коробках 0"}
        assert detail["message"].startswith("Не всё сделано: КБ1 — сделано 0 из 10, в коробках 4")
    assert _task_status(task) == "Запущено"
    # Подтверждение без токена предпросмотра не принимается; с токеном из предпросмотра «ОТК» проходит.
    no_token = client.post("/api/techcards/kitsets/708К.4/marks", json={
        "kb": "КБ1", "kind": "stage", "value": "ОТК", "confirm_not_ready": True,
    })
    assert no_token.status_code == 409 and "обновите предпросмотр" in no_token.json()["detail"], no_token.text
    qc_preview = client.get("/api/techcards/kitsets/708К.4/status/preview", params={"value": "ОТК", "kb": "КБ1"}).json()
    assert [item["text"] for item in qc_preview["not_ready"]] == ["сделано 0 из 10, в коробках 4"]
    to_qc = client.post("/api/techcards/kitsets/708К.4/marks", json={
        "kb": "КБ1", "kind": "stage", "value": "ОТК", "confirm_not_ready": True,
        "preview_token": qc_preview["preview_token"],
    })
    assert to_qc.status_code == 200, to_qc.text
    assert [item["label"] for item in to_qc.json()["change"]["keep"] if item["kind"] == "task"] == ["Задание ПЗ-0083 · Жгут"]
    assert _task_status(task) == "Запущено"

    confirmed = client.post("/api/production/plan/events", json={
        "project": "708К.4", "kind": "stage", "item_index": "КБ1", "value": "Принято складом", "confirm_cancel": True,
    })
    assert confirmed.status_code == 201, confirmed.text
    assert _task_status(task) == "Отменено"


def test_the_old_stage_word_is_refused_on_every_write_route(kitset_api):
    """«КБ на складе» — слово прежней лестницы (до 12.10): новая запись с ним — 422 с подсказкой нового этапа."""
    client, _lot = kitset_api
    _load(client)
    app.dependency_overrides[authenticated_principal] = _principal({"projects": "edit", "production": "edit"})
    hint = "Этапа «КБ на складе» больше нет — теперь «Принято складом»."

    responses = [
        client.post("/api/techcards/kitsets/708К.4/status", json={"action": "status", "value": "КБ на складе"}),
        client.post("/api/techcards/kitsets/708К.4/marks", json={"kb": "КБ1", "kind": "stage", "value": "КБ на складе"}),
        client.get("/api/techcards/kitsets/708К.4/status/preview", params={"value": "КБ на складе"}),
        client.get("/api/production/plan/stage-preview", params={"project": "708К.4", "value": "КБ на складе"}),
        client.post("/api/production/plan/events", json={
            "project": "708К.4", "kind": "stage", "item_index": "КБ1", "value": "КБ на складе",
        }),
    ]

    assert [(item.status_code, item.json()["detail"]) for item in responses] == [(422, hint)] * len(responses)
    assert client.get("/api/techcards/kitsets/708К.4").json()["journal"] == []
    # Лестница в ответе — 6 этапов по порядку (29.10).
    assert client.get("/api/techcards/kitsets").json()["stages"] == [
        "Новый", "В работе", "Готово", "ОТК", "ОТК пройден", "Принято складом", "Упаковано", "Отгружено",
    ]


@pytest.mark.parametrize(("word", "hint"), [
    ("ТК готова", "Этапа «ТК готова» больше нет — это отметка «ТК готова» рядом с этапом."),
    ("КБ набрана", "Этапа «КБ набрана» больше нет — это отметка «КБ набрана» рядом с этапом."),
    ("Распланировано", "Этапа «Распланировано» больше нет — до начала работы этап «Новый», затем «В работе»."),
])
def test_a_former_stage_is_refused_on_every_write_route_with_its_replacement(kitset_api, word, hint):
    """Владелец 29.10: «ТК готова» / «КБ набрана» — отметки, «Распланировано» убрано: этапом — 422 с заменой."""
    client, _lot = kitset_api
    _load(client)
    app.dependency_overrides[authenticated_principal] = _principal({"projects": "edit", "production": "edit"})
    responses = [
        client.post("/api/techcards/kitsets/708К.4/status", json={"action": "status", "value": word}),
        client.post("/api/techcards/kitsets/708К.4/marks", json={"kb": "КБ1", "kind": "stage", "value": word}),
        client.get("/api/techcards/kitsets/708К.4/status/preview", params={"value": word}),
        client.get("/api/production/plan/stage-preview", params={"project": "708К.4", "value": word}),
        client.post("/api/production/plan/events", json={
            "project": "708К.4", "kind": "stage", "item_index": "КБ1", "value": word,
        }),
    ]
    assert [(item.status_code, item.json()["detail"]) for item in responses] == [(422, hint)] * len(responses)
    plan_block = client.post("/api/production/plan/events", json={
        "project": "708К.4", "kind": "block", "blocker": "ПАУЗА", "text": "x",
    })
    assert (plan_block.status_code, plan_block.json()["detail"]) == (422, "Блокера «ПАУЗА» больше нет — теперь «СТОП».")
    assert client.get("/api/techcards/kitsets/708К.4").json()["journal"] == []


def test_markers_are_computed_and_the_manual_toggle_overrides_them(kitset_api):
    """Две независимые отметки «ТК готова» / «КБ набрана»: по факту, ручной переключатель да / нет / авто."""
    client, _lot = kitset_api
    _load(client)
    app.dependency_overrides[authenticated_principal] = _principal({"projects": "edit", "production": "edit"})
    url = "/api/techcards/kitsets/708К.4/status"

    def markers(body):
        return {key: body[key] for key in ("tc_ready", "kit_picked", "tc_manual", "kit_manual")}

    card = client.get("/api/techcards/kitsets/708К.4").json()
    assert markers(card) == {"tc_ready": False, "kit_picked": False, "tc_manual": None, "kit_manual": None}
    assert {(item["stage"]["tc"], item["stage"]["kit"]) for item in card["assemblies"]} == {(False, False)}

    picked = client.post(url, json={"action": "marker", "field": "kit_picked", "value": "да"})
    assert picked.status_code == 200, picked.text
    assert picked.json()["events"] == 1
    card = picked.json()["card"]
    assert (card["status"], markers(card)) == (
        "Новый", {"tc_ready": False, "kit_picked": True, "tc_manual": None, "kit_manual": "да"},
    )
    tc_no = client.post(url, json={"action": "marker", "field": "tc_ready", "value": "нет"}).json()["card"]
    assert markers(tc_no) == {"tc_ready": False, "kit_picked": True, "tc_manual": "нет", "kit_manual": "да"}
    tile = next(item for item in client.get("/api/techcards/kitsets").json()["items"] if item["project"] == "708К.4")
    assert markers(tile) == markers(tc_no)
    plan_row = next(row for row in client.get("/api/production/plan").json()["rows"] if row["project"] == "708К.4")
    assert markers(plan_row) == markers(tc_no)
    assert (plan_row["sheet"]["kit_picked"]["value"], plan_row["sheet"]["kit_picked"]["manual"]) == ("да", True)

    # Этап «В работе» комплект не набирает (PRJ-08); «авто» снимает ручное значение.
    client.post(url, json={"action": "status", "value": "В работе"})
    auto = client.post(url, json={"action": "marker", "field": "kit_picked", "value": "авто"}).json()["card"]
    assert (auto["status"], auto["kit_picked"], auto["kit_manual"]) == ("В работе", False, None)
    assert {item["stage"]["kit"] for item in auto["assemblies"]} == {False}
    # Ручное «нет» сильнее факта.
    off = client.post(url, json={"action": "marker", "field": "kit_picked", "value": "нет"}).json()["card"]
    assert (off["kit_picked"], off["kit_manual"]) == (False, "нет")

    for bad in ({"field": "stage", "value": "да"}, {"field": "tc_ready", "value": "может"}):
        refused = client.post(url, json={"action": "marker", **bad})
        assert refused.status_code == 422, refused.text


def test_plan_page_stage_goes_through_the_same_service(kitset_api):
    client, _lot = kitset_api
    _load(client)
    app.dependency_overrides[authenticated_principal] = _principal({"projects": "edit", "production": "edit"})

    preview = client.get("/api/production/plan/stage-preview", params={"project": "708К.4", "value": "В работе", "kb": "КБ1"})
    assert preview.status_code == 200, preview.text
    assert preview.json()["kbs"][0]["skipped"] == []

    saved = client.post("/api/production/plan/events", json={
        "project": "708К.4", "kind": "stage", "item_index": "КБ1", "value": "В работе",
    })
    assert saved.status_code == 201, saved.text
    assert (saved.json()["event"]["from_value"], saved.json()["event"]["value"]) == ("Новый", "В работе")
    back = client.post("/api/production/plan/events", json={
        "project": "708К.4", "kind": "stage", "item_index": "КБ1", "value": "Новый",
    })
    assert back.status_code == 422 and back.json()["detail"] == "Этап назад — напишите причину."
    unknown = client.get("/api/production/plan/stage-preview", params={"project": "999К", "value": "В работе"})
    assert unknown.status_code == 422 and unknown.json()["detail"] == "Проект не найден в реестре."


class FakeZpk:
    """«Из расчёта» reader fake: the ЗКП sheet of the same calculation."""

    def __init__(self, grid):
        self.grid, self.calls = grid, 0

    def read_calc(self, spreadsheet_id):
        from app.modules.requests.application import CalcSpreadsheet

        self.calls += 1
        return CalcSpreadsheet(title="708К.4 Расчет", zpk_grid=self.grid, project_cell="708К.4")


ZPK = [
    ["№", "Тип", "Обозначение", "На проект", "Цена  без НДС", "Цена с НДС", "Ссылка", "Место поставки"],
    ["1", "Провод", "UL1007 22AWG", "15", "10", "12", "https://snab.example/ul1007", ""],
    ["2", "Разъём", "43025-0400", "20", "", "", "", ""],
    ["3", "Разъём", "БЕЗ КОЛ-ВА", "", "", "", "", ""],
]
REQUESTS = {"purpose": "Обеспечение производства", "delivery_point": "г. Москва, ул. 6-я Радиальная, д. 17",
            "procurement_deadline": "2026-10-06"}


def test_project_with_requests_files_them_once(kitset_api):
    client, _lot = kitset_api
    app.dependency_overrides[authenticated_principal] = _principal({"projects": "edit", "newrequest": "edit"})
    app.state.calc_spreadsheet_reader = reader = FakeZpk(ZPK)
    try:
        plain = _load(client).json()["res"]
        assert (plain["requests"], plain["requests_error"]) == (None, "")
        assert reader.calls == 0

        res = _load(client, requests=REQUESTS).json()["res"]
        assert res["requests_error"] == ""
        assert res["requests"] == {"created": 2, "existing": 0, "skipped": ["БЕЗ КОЛ-ВА"]}
        with app.state.uow_factory() as uow:
            rows = sorted(uow.requests.recent(100), key=lambda row: row.name)
        assert [(row.name, row.quantity, row.unit, row.project_reference, row.quality_document,
                 str(row.planned_date), row.delivery_point) for row in rows] == [
            ("43025-0400", Decimal("20"), "шт", "708К.4", "Нет", "2026-10-06", REQUESTS["delivery_point"]),
            ("UL1007 22AWG", Decimal("15"), "м", "708К.4", "Нет", "2026-10-06", REQUESTS["delivery_point"]),
        ]

        again = _load(client, requests=REQUESTS).json()["res"]
        assert again["requests"] == {"created": 0, "existing": 2, "skipped": []}
        with app.state.uow_factory() as uow:
            assert len(uow.requests.recent(100)) == 2
    finally:
        del app.state.calc_spreadsheet_reader


def test_project_requests_need_newrequest_right_and_never_fail_the_project(kitset_api):
    client, _lot = kitset_api
    app.state.calc_spreadsheet_reader = FakeZpk(ZPK)
    try:
        refused = _load(client, requests=REQUESTS)
        assert refused.status_code == 200
        res = refused.json()["res"]
        assert (res["project"], res["requests"]) == ("708К.4", None)
        assert "Оформить заявку" in res["requests_error"]

        app.dependency_overrides[authenticated_principal] = _principal({"projects": "edit", "newrequest": "edit"})
        app.state.calc_spreadsheet_reader = FakeZpk([ZPK[0]])
        empty = _load(client, requests=REQUESTS).json()["res"]
        assert empty["requests"] is None and empty["requests_error"]
    finally:
        del app.state.calc_spreadsheet_reader


# ── Заказать недостающее ─────────────────────────────────────────────


RAMENSKOE = "г. Раменское, ул. 100-й Свирской Дивизии, д. 52"


def _file_request(name, quantity, *, article=None, point=RAMENSKOE, key="manual"):
    from app.modules.requests.application import CreateRequestsCommand, create_requests
    from app.modules.requests.domain import RequestDraft

    draft = RequestDraft(
        purpose="Обеспечение производства", delivery_point=point, name=name, item_type="Комплектующие",
        quantity=Decimal(quantity), unit="шт", quality_document="Нет", procurement_deadline=datetime(2026, 10, 9).date(),
        planned_date=datetime(2026, 10, 9).date(), project_reference="708К.4", design_article=article,
    )
    actor = Actor(id=UUID("40000000-0000-0000-0000-000000000009"), name="Снабженец", department="Снабжение")
    return create_requests(CreateRequestsCommand(
        creation_key=key, drafts=(draft,), actor=actor, now=datetime(2026, 9, 28, 9, 0),
    ), app.state.uow_factory())[0]


def _hand_over(request, quantity):
    """The request is in procurement: a live line «В работе» of the project."""
    from app.modules.procurement.domain import ProcurementStatus, create_line_from_requested
    from app.shared.events import OutboxMessage

    line = create_line_from_requested(OutboxMessage(
        id=UUID("50000000-0000-0000-0000-000000000001"), topic="procurement.requested",
        idempotency_key=f"request:{request.id}:procurement:v2", created_at=datetime(2026, 9, 28, 10, 0),
        payload={
            "source_request_id": str(request.id), "legacy_id": request.legacy_id, "request_date": "2026-09-28",
            "initiator": "Снабженец", "department": "Снабжение", "task_type": "Закупка",
            "designation": request.designation, "project_reference": "708К.4", "priority": "Срочно",
            "delivery_point": request.delivery_point, "planned_date": "2026-10-09", "item_type": "Комплектующие",
            "design_article": request.design_article, "category": "Общепром", "calculated_name": request.name,
            "calculated_quantity": quantity, "calculated_unit": "шт",
        },
    ))
    with app.state.procurement_uow_factory() as uow:
        uow.procurement.add(replace(line, status=ProcurementStatus.IN_WORK))
        uow.commit()


def _supply(client):
    lines = client.get("/api/techcards/kitsets/708К.4/supply").json()["lines"]
    return {line["art"]: line for line in lines}


def test_order_missing_orders_only_what_stock_and_existing_purchases_do_not_cover(kitset_api, scrap_allowance_on):
    client, _lot = kitset_api  # 15 шт of 43025-0400 lie free on the shelf
    app.dependency_overrides[authenticated_principal] = _principal({"projects": "edit", "newrequest": "edit"})
    assert _load(client, deadline="2026-10-20").status_code == 200
    _file_request("Корпус Molex", "3")  # manual, no АРТИКУЛ КД: found by the spec name
    _hand_over(_file_request("Контакт", "30", article="43030-0007", key="contact"), "30")

    supply = _supply(client)
    picked = {art: (line["need"], line["free"], line["ordered"], line["short"], line["stage"]) for art, line in supply.items()}
    assert picked == {
        "UL1007 22AWG": ("15.75", "0", "0", "15.75", "не заведено"),
        "43025-0400": ("20", "15", "3", "2", "Запрос · Новый"),
        "43030-0007": ("32", "0", "30", "2", "Закупка · В работе"),
    }
    assert {art: (line["state"], line["state_label"], line["state_tone"]) for art, line in supply.items()} == {
        "UL1007 22AWG": ("short", "Не хватает 15,75", "danger"),
        "43025-0400": ("short", "Не хватает 2", "danger"),
        "43030-0007": ("short", "Не хватает 2", "danger"),
    }
    assert supply["43025-0400"]["name_source"] == "ref"
    assert supply["UL1007 22AWG"]["name_source"] == ""  # no БД.ПРОВ here, nothing on the shelf, no link
    assert "Артикул неизвестен" in supply["UL1007 22AWG"]["name_hint"]

    ordered = client.post("/api/techcards/kitsets/708К.4/order-missing", json={})
    assert ordered.status_code == 200, ordered.text
    body = ordered.json()
    assert body["message"] == "Заявки созданы: 3."
    assert sorted((item["art"], item["quantity"], item["unit"]) for item in body["created"]) == [
        ("43025-0400", "2", "шт"), ("43030-0007", "2", "шт"), ("UL1007 22AWG", "15.75", "м"),
    ]
    with app.state.uow_factory() as uow:
        filed = [row for row in uow.requests.recent(100) if row.creation_key.startswith("kitset-missing:")]
    assert {(row.design_article, row.name, row.project_reference, row.purpose, row.delivery_point,
             row.quality_document, str(row.planned_date), str(row.procurement_deadline), row.item_type)
            for row in filed} == {
        ("UL1007 22AWG", "UL1007 22AWG", "708К.4", "Обеспечение производства", RAMENSKOE, "Нет",
         "2026-10-20", "2026-10-20", "Провод"),
        # The name the supply list shows: ERP's housing family before the spec's «Корпус Molex».
        ("43025-0400", "Корпус Molex Micro-Fit 3.0 4 конт., двухрядный", "708К.4", "Обеспечение производства",
         RAMENSKOE, "Нет", "2026-10-20", "2026-10-20", "Разъём"),
        ("43030-0007", "43030-0007", "708К.4", "Обеспечение производства", RAMENSKOE, "Нет",
         "2026-10-20", "2026-10-20", "Контакт"),
    }
    assert {row.designation for row in filed} == {"708К.4.001"}
    assert {row.comment for row in filed} == {"708К.4 · КБ1", "708К.4 · КБ2"}

    again = client.post("/api/techcards/kitsets/708К.4/order-missing", json={}).json()
    assert again["created"] == []
    assert again["message"] == "Заявки созданы: 0, пропущено 3 (уже в закупке)."
    with app.state.uow_factory() as uow:
        assert len(uow.requests.recent(100)) == 5
    assert {art: line["short"] for art, line in _supply(client).items()} == {
        "UL1007 22AWG": "0", "43025-0400": "0", "43030-0007": "0",
    }


def test_order_missing_picked_lines_deadline_and_rights(kitset_api, scrap_allowance_on):
    client, _lot = kitset_api
    assert _load(client).status_code == 200  # no deadline on the project
    refused = client.post("/api/techcards/kitsets/708К.4/order-missing", json={})
    assert refused.status_code == 403
    assert "Оформить заявку" in refused.json()["detail"]

    app.dependency_overrides[authenticated_principal] = _principal({"projects": "edit", "newrequest": "edit"})
    no_deadline = client.post("/api/techcards/kitsets/708К.4/order-missing", json={"articles": ["UL1007 22AWG"]})
    assert no_deadline.status_code == 422
    assert "дедлайна" in no_deadline.json()["detail"]

    client.put("/api/techcards/kitsets/708К.4/lines", json={"edits": [
        {"index": "КБ1", "art": "43025-0400", "per": "1", "scrap": "0"},
    ]})  # 10 needed, 15 free on the shelf
    covered = client.post("/api/techcards/kitsets/708К.4/order-missing", json={
        "articles": ["43025-0400"], "deadline": "2026-10-15",
    }).json()
    assert covered["created"] == []
    assert covered["skipped"] == [{"art": "43025-0400", "kind": "хватает на складе", "reason": "свободно на складе: 15"}]
    assert covered["message"] == "Заявки созданы: 0, пропущено 1 (хватает на складе)."

    picked = client.post("/api/techcards/kitsets/708К.4/order-missing", json={
        "articles": ["ul1007  22awg", "НЕТ-ТАКОГО"], "deadline": "2026-10-15",
    }).json()
    assert [(item["art"], item["quantity"]) for item in picked["created"]] == [("UL1007 22AWG", "15.75")]
    assert [item["kind"] for item in picked["skipped"]] == ["нет в спецификации"]
    with app.state.uow_factory() as uow:
        (filed,) = uow.requests.recent(100)
    # No earlier request of the project: the first point of the directory, the deadline given.
    assert (filed.delivery_point, str(filed.planned_date)) == ("г. Москва, ул. 6-я Радиальная, д. 17", "2026-10-15")
    assert _supply(client)["43030-0007"]["short"] == "32"  # not picked — not ordered


def test_a_kit_line_marked_absent_makes_the_position_short_and_is_ordered_once(kitset_api):
    """«нет на складе» (owner 12.10.2026): the storekeeper found nothing on the shelf, so the book stock does not cover
    the КБ — «Свободно» drops by the marked line, «Заказать недостающее» buys it, a second press buys nothing."""
    client, _lot = kitset_api  # 15 шт of 43025-0400 lie free on the shelf (by the books)
    app.dependency_overrides[authenticated_principal] = _principal(
        {"projects": "edit", "newrequest": "edit", "fulfillment": "edit"},
    )
    assert _load(client, deadline="2026-10-20").status_code == 200
    client.put("/api/techcards/kitsets/708К.4/lines", json={"edits": [
        {"index": "КБ1", "art": "43025-0400", "per": "1", "scrap": "0"},
    ]})
    assert client.post("/api/techcards/kitsets/708К.4/issue", json={"deadline": "2026-10-10", "indexes": ["КБ1", "КБ2"]}).status_code == 200
    with app.state.fulfillment_uow_factory() as uow:
        kb1 = next(request for request in uow.fulfillment.list(limit=10) if "КБ1" in request.purpose)
    line = next(item for item in kb1.lines if item.article == "43025-0400")
    assert line.lot is None  # the kit waits for its lot: nothing is reserved yet
    before = _supply(client)["43025-0400"]
    assert (before["free"], before["short"]) == ("15", "0")

    marked = client.post(f"/api/issues/{kb1.id}/lines/{line.id}/absent", json={"version": kb1.version})
    assert marked.status_code == 200, marked.text

    after = _supply(client)["43025-0400"]
    assert (after["need"], after["free"], after["short"]) == ("10", "5", "5")
    first = client.post("/api/techcards/kitsets/708К.4/order-missing", json={"articles": ["43025-0400"]}).json()
    assert [(item["art"], item["quantity"]) for item in first["created"]] == [("43025-0400", "5")]
    second = client.post("/api/techcards/kitsets/708К.4/order-missing", json={"articles": ["43025-0400"]}).json()
    assert second["created"] == []
    assert second["skipped"][0]["kind"] == "уже в закупке"


def test_technologist_adds_a_component_that_goes_into_the_kit_and_survives_refresh(kitset_api):
    """Владелец 21.10.2026: технолог добавляет комплектующее в генераторе — оно само встаёт в комплектацию."""
    client, _lot = kitset_api
    _load(client)
    url = "/api/techcards/kitsets/708К.4/bom/КБ1/components"
    added = client.post(url, json={"type": "ТТК", "art": "ТТК 4,8/1,6мм", "name": "Трубка ТТК 4,8/1,6", "per": "0,04"})
    assert added.status_code == 200, added.text
    assert added.json()["note"] == ""
    row = added.json()["bom"]["components"][-1]
    assert (row["art"], row["type"], row["qty"], row["manual"]) == ("ТТК 4,8/1,6мм", "ТТК", "0.04", True)
    assert not any(item.get("manual") for item in added.json()["bom"]["components"][:-1])

    assert client.post(url, json={"art": "ТТК 4,8/1,6мм", "per": "1"}).status_code == 422
    assert client.post(url, json={"art": "Лента", "per": "0"}).status_code == 422
    assert client.post("/api/techcards/kitsets/708К.4/bom/КБ9/components", json={"art": "Лента", "per": "1"}).status_code == 422

    assert _load(client, number="708К.4").status_code == 200
    card = client.get("/api/techcards/kitsets/708К.4").json()
    assert "ТТК 4,8/1,6мм" in [item["art"] for item in card["assemblies"][0]["components"]]

    assert client.post("/api/techcards/kitsets/708К.4/issue", json={"deadline": "2026-10-10", "indexes": ["КБ1", "КБ2"]}).status_code == 200
    with app.state.fulfillment_uow_factory() as uow:
        kb1 = next(request for request in uow.fulfillment.list(limit=10) if "КБ1" in request.purpose)
    assert "Трубка ТТК 4,8/1,6" in [line.name for line in kb1.lines]

    late = client.post(url, json={"art": "Лента тканевая 19мм", "per": "0,9"})
    assert late.status_code == 200, late.text
    assert late.json()["note"].startswith("КБ1 уже отправлена на комплектацию")

    remove = f"{url}/remove"
    assert client.post(remove, json={"art": "UL1007 22AWG"}).status_code == 422  # строка расчёта
    removed = client.post(remove, json={"art": "Лента тканевая 19мм"})
    assert removed.status_code == 200, removed.text
    assert "Лента тканевая 19мм" not in [item["art"] for item in removed.json()["bom"]["components"]]

    app.dependency_overrides[authenticated_principal] = _principal({"projects": "view", "tcgen": "view"})
    assert client.post(url, json={"art": "Лента", "per": "1"}).status_code == 403


@pytest.mark.parametrize("customer", ['ООО "', "АО «»", "ИП"])
def test_load_refuses_placeholder_customer(kitset_api, customer):
    client, _lot = kitset_api
    app.state.kitset_sheets_reader = FakeSheets(calc_sheets(customer=customer))
    response = _load(client)
    assert response.status_code == 422, response.text
    assert "Не заполнен заказчик (ЗКЗ!B3)" in response.text
    assert client.get("/api/techcards/kitsets/708К.4").status_code == 404


def test_load_accepts_real_customer(kitset_api):
    client, _lot = kitset_api
    app.state.kitset_sheets_reader = FakeSheets(calc_sheets(customer='ООО "Вионет"'))
    assert _load(client).status_code == 200


def test_load_refuses_unfilled_project_number(kitset_api):
    client, _lot = kitset_api
    app.state.kitset_sheets_reader = FakeSheets(calc_sheets(project_cell="К."), title="Расчет")
    response = _load(client)
    assert response.status_code == 422, response.text
    assert "В расчёте не заполнен № проекта (ЗКЗ!B2)" in response.text


def test_load_takes_number_from_file_name_for_unfilled_cell(kitset_api):
    client, _lot = kitset_api
    app.state.kitset_sheets_reader = FakeSheets(calc_sheets(project_cell="К."), title="853К. Расчет")
    assert _load(client).status_code == 200
    assert client.get("/api/techcards/kitsets/853К.").status_code == 200


def test_refresh_never_writes_placeholder_customer(kitset_api):
    client, _lot = kitset_api
    assert _load(client).status_code == 200
    app.state.kitset_sheets_reader = FakeSheets(calc_sheets(customer='ООО "'))
    assert _load(client, number="708К.4").status_code == 200
    assert client.get("/api/techcards/kitsets/708К.4").json()["customer"] == "ООО Заказчик"


@pytest.mark.parametrize("cell", ["720", "2000-К"])
def test_load_refuses_invalid_nonempty_number_with_its_own_text(kitset_api, cell):
    client, _lot = kitset_api
    app.state.kitset_sheets_reader = FakeSheets(calc_sheets(project_cell=cell), title="Расчет")
    response = _load(client)
    assert response.status_code == 422, response.text
    assert f"«{cell}» не подходит" in response.text
    assert "не заполнен" not in response.text


def _run(client, run, version, index="КБ1", reason="заказчик изменил тираж", **extra):
    return client.put("/api/techcards/kitsets/708К.4/run", json={
        "index": index, "run": run, "version": version, "reason": reason, **extra,
    })


def test_a_run_typed_in_erp_reaches_finished_goods_the_kit_request_and_survives_the_refresh(kitset_api):
    """115К.5 (owner 02.12.2026): «поправить кол-во заказанного на 90 и дать мне возможность делать такие правки» +
    «заявка на комплектацию там же тоже не бьётся»."""
    from app.shared.persistence import AuditEventRow

    client, _lot = kitset_api
    _load(client)
    assert client.post("/api/techcards/kitsets/708К.4/issue", json={"deadline": "2026-10-10", "indexes": ["КБ1", "КБ2"]}).status_code == 200
    card = client.get("/api/techcards/kitsets/708К.4").json()
    assert (card["assemblies"][0]["run"], card["assemblies"][0]["run_manual"]) == ("10", False)

    changed = _run(client, 90, card["version"])

    assert changed.status_code == 200, changed.text
    res = changed.json()["res"]
    assert (res["run_from"], res["run"], res["version"]) == ("10", "90", card["version"] + 1)
    assert res["kit"]["no"] == "REQ.26.0000001" and res["kit"]["changed"] and res["kit"]["status"] == "Новая"
    assert not (res["ship_error"] or res["kit_error"] or res["reserve_error"])
    with app.state.shipping_uow_factory() as uow:
        ordered = {good.item_index: good.ordered for good in uow.goods.by_project("708К.4")}
    assert ordered["КБ1"] == Decimal("90")
    with app.state.fulfillment_uow_factory() as uow:
        kb1 = next(request for request in uow.fulfillment.list(limit=10) if "КБ1" in request.purpose)
    assert sum(line.requirement for line in kb1.lines if line.name == "UL1007 22AWG") == Decimal("135")
    with app.state.techcards_uow_factory() as uow:
        events = {row.event_type: row.details for row in uow.session.scalars(select(AuditEventRow))}
    assert {key: events["techcards.kitset_run_changed"][key] for key in ("index", "from", "to")} == {
        "index": "КБ1", "from": "10", "to": "90",
    }
    assert events["fulfillment.resized_to_run"]["run"] == "10 → 90"
    assert events["fulfillment.resized_to_run"]["items"]["UL1007 22AWG"] == "15 → 135"

    card = client.get("/api/techcards/kitsets/708К.4").json()
    assert (card["assemblies"][0]["run"], card["assemblies"][0]["run_manual"]) == ("90", True)
    assert _load(client, number="708К.4").status_code == 200  # «Обновить из расчёта»: the calc still says 10
    card = client.get("/api/techcards/kitsets/708К.4").json()
    assert (card["assemblies"][0]["run"], card["assemblies"][0]["run_manual"]) == ("90", True)
    with app.state.shipping_uow_factory() as uow:
        assert {good.item_index: good.ordered for good in uow.goods.by_project("708К.4")}["КБ1"] == Decimal("90")


def test_a_run_from_a_stale_card_is_409_and_a_bad_run_is_422(kitset_api):
    client, _lot = kitset_api
    _load(client)
    version = client.get("/api/techcards/kitsets/708К.4").json()["version"]
    assert _run(client, "20", version).status_code == 200

    stale = _run(client, "30", version)
    assert stale.status_code == 409
    assert client.get("/api/techcards/kitsets/708К.4").json()["assemblies"][0]["run"] == "20"
    bad = _run(client, "2,5", version + 1)
    assert bad.status_code == 422 and "целое число от 1" in bad.json()["detail"]
    app.dependency_overrides[authenticated_principal] = _principal({"projects": "view"})
    assert _run(client, "40", version + 1).status_code == 403


def test_a_kit_already_issued_keeps_the_new_run_and_says_why_its_request_did_not_follow(kitset_api):
    from app.modules.fulfillment.domain import FulfillmentStatus

    client, _lot = kitset_api
    _load(client)
    assert client.post("/api/techcards/kitsets/708К.4/issue", json={"deadline": "2026-10-10", "indexes": ["КБ1", "КБ2"]}).status_code == 200
    with app.state.fulfillment_uow_factory() as uow:
        kb1 = next(request for request in uow.fulfillment.list(limit=10) if "КБ1" in request.purpose)
        uow.fulfillment.add(replace(kb1, status=FulfillmentStatus.ISSUED))
        uow.commit()

    version = client.get("/api/techcards/kitsets/708К.4").json()["version"]
    # Выданный комплект — предупреждение (N1): без подтверждения его кода тираж не меняется, с ним — меняется.
    refused = _run(client, "90", version)
    assert refused.status_code == 409 and refused.json()["detail"]["confirm"] is True
    assert refused.json()["detail"]["warnings"][0]["code"] == "kit"
    assert "уже выдан" in refused.json()["detail"]["warnings"][0]["text"]
    assert client.get("/api/techcards/kitsets/708К.4").json()["assemblies"][0]["run"] == "10"
    changed = _run(client, "90", version, confirmed=["kit"])

    assert changed.status_code == 200, changed.text
    res = changed.json()["res"]
    assert res["run"] == "90" and res["kit"] is None and "Довыдачей" in res["kit_error"]
    with app.state.fulfillment_uow_factory() as uow:
        assert sum(line.requirement for line in uow.fulfillment.get(kb1.id).lines if line.name == "UL1007 22AWG") == Decimal("15")


def test_a_kit_request_changed_meanwhile_is_read_again_once(kitset_api, monkeypatch):
    """A lot bound between reading the kit request and resizing it: the step retries with a fresh read."""
    from app.modules.fulfillment.application import ConcurrentFulfillmentUpdate

    client, _lot = kitset_api
    _load(client)
    assert client.post("/api/techcards/kitsets/708К.4/issue", json={"deadline": "2026-10-10", "indexes": ["КБ1", "КБ2"]}).status_code == 200
    real, calls = flow.resize_to_run, []

    def racing(command, uow):
        calls.append(command.expected_version)
        if len(calls) == 1:
            raise ConcurrentFulfillmentUpdate("Заявка изменилась после загрузки формы")
        return real(command, uow)

    monkeypatch.setattr(flow, "resize_to_run", racing)
    changed = _run(client, "90", client.get("/api/techcards/kitsets/708К.4").json()["version"])

    res = changed.json()["res"]
    assert len(calls) == 2 and not res["kit_error"] and res["kit"]["changed"]


def test_a_references_failure_after_the_save_is_reported_not_a_500(kitset_api, monkeypatch):
    client, _lot = kitset_api
    _load(client)
    assert client.post("/api/techcards/kitsets/708К.4/issue", json={"deadline": "2026-10-10", "indexes": ["КБ1", "КБ2"]}).status_code == 200

    version = client.get("/api/techcards/kitsets/708К.4").json()["version"]

    def broken(_records):
        raise RuntimeError("справочник недоступен")

    monkeypatch.setattr(flow, "material_units", broken)
    changed = _run(client, "90", version)

    assert changed.status_code == 200, changed.text
    res = changed.json()["res"]
    assert res["run"] == "90" and res["kit_error"] == "справочник недоступен" and res["reserve_error"] == "справочник недоступен"


def test_a_calc_refresh_of_a_project_led_from_the_partner_is_refused_and_an_unlinked_one_still_loads(kitset_api):
    from app.modules.techcards.partner_link_infrastructure import PartnerProjectLink

    client, _lot = kitset_api
    assert _load(client).status_code == 200
    now = datetime(2026, 9, 29, 10, 0)
    link = PartnerProjectLink(
        project_key="555К.1", partner_number="555К.1", version="v1", stage="", invoiced_at=None, paid_at=None,
        last_seen_at=now, created_at=now, updated_at=now, our_project_key="708К.4")
    with app.state.techcards_uow_factory() as uow:
        uow.partner_projects.put(link)  # linked, not adopted yet: the calc path still works
        uow.commit()
    assert _load(client).status_code == 200
    with app.state.techcards_uow_factory() as uow:
        uow.partner_projects.put(replace(link, adopted_at=now))
        uow.commit()
    before = client.get("/api/techcards/kitsets/708К.4").json()
    for extra in ({}, {"number": "708К.4"}):
        refused = _load(client, **extra)
        assert refused.status_code == 409, refused.text
        assert refused.json()["detail"] == "проект ведётся из ERP партнёра"
    assert client.get("/api/techcards/kitsets/708К.4").json() == before


def test_the_projects_table_gets_deadline_work_days_and_quantities(kitset_api):
    """Таблица «Проекты» (UX 09.12.2026): срок журнала, рабочие дни до него по графику цеха, тираж / изготовлено /
    отгружено и блокер с причиной — в той же строке списка, без похода в план."""
    client, _lot = kitset_api
    _load(client)
    tile = client.get("/api/techcards/kitsets").json()["items"][0]
    assert (tile["deadline"], tile["work_days_left"], tile["made"], tile["shipped"], tile["kit_eta"], tile["terminal"]) == (
        None, None, "0", "0", None, False,
    )
    runs = [assembly["run"] for assembly in client.get("/api/techcards/kitsets/708К.4").json()["assemblies"]]
    assert tile["ordered"] == str(sum(Decimal(run) for run in runs).normalize())

    client.post("/api/techcards/kitsets/708К.4/journal", json={"kind": "deadline", "text": "", "deadline": "2026-10-09"})
    client.post("/api/techcards/kitsets/708К.4/status", json={"action": "block", "value": "СТОП", "text": "ждём оплату"})
    tile = client.get("/api/techcards/kitsets").json()["items"][0]
    # Сегодня вт 29.09: ср–пт и пн–пт следующей недели — 8 рабочих дней.
    assert (tile["deadline"], tile["work_days_left"], tile["blocker"], tile["blocker_text"]) == ("2026-10-09", 8, "СТОП", "ждём оплату")


def _list_tile(client, project="708К.4"):
    return next(item for item in client.get("/api/techcards/kitsets").json()["items"] if item["project"] == project)


def test_a_project_cancelled_in_the_journal_is_closed_in_the_table(kitset_api):
    """Ревью #1330, реальными строками: «Отменён» записью журнала — проект закрыт, «Дальше» пусто, срок не горит."""
    client, _lot = kitset_api
    _load(client)
    client.post("/api/techcards/kitsets/708К.4/journal", json={"kind": "deadline", "text": "", "deadline": "2026-09-30"})
    assert _list_tile(client)["burning"] is True
    cancelled = client.post("/api/techcards/kitsets/708К.4/status", json={"action": "status", "value": "Отменён", "text": "заказчик отказался"})
    assert cancelled.status_code == 200, cancelled.text
    tile = _list_tile(client)
    assert (tile["status"], tile["terminal"], tile["next_step"], tile["burning"], tile["work_days_left"]) == ("Отменён", True, "", False, None)


def test_a_kb_shipped_before_erp_counts_as_made_and_shipped(kitset_api):
    """КБ, отгруженная ещё в Google (`before_erp`): изготовлено и отгружено, «Дальше» не зовёт её делать."""
    from app.modules.shipping.domain import MoveContext

    client, _lot = kitset_api
    _load(client)
    runs = {assembly["index"]: Decimal(assembly["run"]) for assembly in client.get("/api/techcards/kitsets/708К.4").json()["assemblies"]}
    with app.state.shipping_uow_factory() as uow:
        good = next(item for item in uow.goods.by_project("708К.4") if item.item_index == "КБ1")
        run = runs["КБ1"]
        uow.goods.add(replace(good, accepted=run, shipped=run, sent=run, before_erp=run, version=good.version + 1),
                      MoveContext(actor="Перенос из Google", occurred_at=datetime(2026, 9, 29, 9, 0)))
        uow.commit()
    tile = _list_tile(client)
    assert (Decimal(tile["made"]), Decimal(tile["shipped"])) == (run, run)
    assert Decimal(tile["ordered"]) == sum(runs.values())


def test_a_kit_with_a_closed_remainder_reads_without_a_crash_and_is_not_picked(kitset_api):
    """Тот самый случай прод-500 (#1297 → #1333): набранная заявка с «Закрыть остаток». Список читает полные заявки, не
    урезанный факт; КБ с закрытым остатком «КБ набрана» не считается."""
    from app.modules.fulfillment.domain import FulfillmentStatus, RemainderClosed

    client, _lot = kitset_api
    _load(client)
    assert client.post("/api/techcards/kitsets/708К.4/issue", json={"deadline": "2026-10-10", "indexes": ["КБ1", "КБ2"]}).status_code == 200
    with app.state.fulfillment_uow_factory() as uow:
        request = next(item for item in uow.fulfillment.list(limit=10) if "КБ1" in item.purpose)
        uow.fulfillment.add(replace(
            request, status=FulfillmentStatus.DONE, kb_quantity=5, version=request.version + 1,
            remainder_closed=RemainderClosed(kb_quantity=10, by="Склад", at=datetime(2026, 9, 29, 9, 0), reason="цех остановил КБ"),
        ))
        uow.commit()
    response = client.get("/api/techcards/kitsets")
    assert response.status_code == 200, response.text
    kb1 = next(stage for stage in response.json()["items"][0]["kb_stages"] if stage["index"] == "КБ1")
    assert kb1["kit"] is False


def test_the_projects_table_reads_a_fixed_number_of_statements_and_no_purchasing(kitset_api):
    """Ревью #1330: список не читает заявки и закупки на каждое открытие, и число запросов не растёт с проектами."""
    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    client, _lot = kitset_api
    _load(client)
    statements: list[str] = []

    def count(_conn, _cursor, statement, *_args):
        statements.append(statement)

    event.listen(Engine, "before_cursor_execute", count)
    try:
        assert client.get("/api/techcards/kitsets").status_code == 200
        one = len(statements)
        assert one == 13, statements
        assert not [item for item in statements if "FROM requests" in item or "FROM procurement" in item]
        _load(client, number="709К.1")
        statements.clear()
        assert len(client.get("/api/techcards/kitsets").json()["items"]) == 2
        assert len(statements) == one

        # Проекты, которые ждут ОТК: сданное и брак читаются один раз на все их задания, а не на каждый проект.
        def reads_with_boxes_at_qc(project):
            app.dependency_overrides[authenticated_principal] = _principal({"projects": "edit", "production": "edit"})
            for number, (kb, run) in enumerate((("КБ1", 10), ("КБ2", 4))):
                launched = launch_from_card(client, f"qc-{len(boxes)}-{number}", project, kb, run, [("OP-1", "Сборка", 60, 0)])
                assert launched.status_code == 200, launched.text
                hand_box(launched.json()["task"], run, minutes=len(boxes) * 2 + number)
            boxes.append(project)
            statements.clear()
            items = {item["project"]: item for item in client.get("/api/techcards/kitsets").json()["items"]}
            assert [items[name]["status"] for name in boxes] == ["ОТК"] * len(boxes)
            assert [items[name]["next_step"] for name in boxes] == ["Проверить в ОТК"] * len(boxes)
            return len(statements)
        boxes: list[str] = []
        assert reads_with_boxes_at_qc("708К.4") == reads_with_boxes_at_qc("709К.1"), statements
    finally:
        event.remove(Engine, "before_cursor_execute", count)


def test_where_now_shows_only_numbers_of_sections_the_reader_can_open(kitset_api):
    """«Где сейчас» (UX 09.12.2026): строка на каждую КБ; число раздела, который читателю не открыт, не считается."""
    client, _lot = kitset_api
    _load(client)
    only_projects = client.get("/api/techcards/kitsets/708К.4/now").json()
    assert only_projects["rights"] == {"work": False, "quality": False, "shipping": False, "kitting": False}
    assert [kb["index"] for kb in only_projects["kbs"]] == ["КБ1", "КБ2"]
    kb = only_projects["kbs"][0]
    assert (kb["in_work"], kb["defects"], kb["accepted"], kb["sent"], kb["kit"]) == (None, None, None, None, "")

    app.dependency_overrides[authenticated_principal] = _principal({
        "projects": "view", "production": "view", "quality": "view", "shipping": "view", "fulfillment": "view",
    })
    assert client.post("/api/techcards/kitsets/708К.4/issue", json={"deadline": "2026-10-10", "indexes": ["КБ1", "КБ2"]}).status_code == 403
    full = client.get("/api/techcards/kitsets/708К.4/now").json()
    assert full["rights"] == {"work": True, "quality": True, "shipping": True, "kitting": True}
    kb = full["kbs"][0]
    assert (kb["in_work"], kb["defects"], kb["accepted"], kb["waiting_pack"], kb["packed"], kb["sent"], kb["kit"]) == (
        "0", 0, "0", "0", "0", "0", "не отправлена",
    )
    app.dependency_overrides[authenticated_principal] = _principal({"projects": "edit"})
    assert client.post("/api/techcards/kitsets/708К.4/issue", json={"deadline": "2026-10-10", "indexes": ["КБ1", "КБ2"]}).status_code == 200
    app.dependency_overrides[authenticated_principal] = _principal({"projects": "view", "fulfillment": "view"})
    sent = client.get("/api/techcards/kitsets/708К.4/now").json()["kbs"][0]
    assert (sent["kit"], sent["kit_request"]) == ("отправлена", "REQ.26.0000001")
    assert client.get("/api/techcards/kitsets/708К.4/now").status_code == 200
    app.dependency_overrides[authenticated_principal] = _principal({"production": "edit"})
    assert client.get("/api/techcards/kitsets/708К.4/now").status_code == 403


def _next_everywhere(client, project="708К.4"):
    """«Дальше» списка и карточки — одни шаги в одних местах; вернуть их."""
    now = client.get(f"/api/techcards/kitsets/{project}/now").json()
    tile = _list_tile(client, project)
    fields = ("next_step", "next_place", "next_steps")
    assert [tile[name] for name in fields] == [now[name] for name in fields]
    assert now["next_step"] == " · ".join(step["step"] for step in now["next_steps"])
    return now["next_step"]


def _deadline_row(client, project="708К.4"):
    return next(item for item in client.get("/api/production/deadlines").json()["rows"] if item["project"] == project)


def test_kitting_never_takes_the_techcard_step_away(kitset_api):
    """Отправка на комплектацию (менеджер) и выпуск ТК (технолог) идут параллельно: пока открыты оба, названы оба, отправка
    первой, — кто бы ни смотрел. Счёт «Выпустить ТК» от комплектации не меняется ни в списке, ни в «Сроках проектов»."""
    client, _lot = kitset_api
    for number in ("708К.4", "709К.1", "710К.1"):
        assert _load(client, number=number).status_code == 200
    everything = _principal({name: "edit" for name in ("projects", "production", "fulfillment", "techcards")})
    app.dependency_overrides[authenticated_principal] = everything
    issue = "/api/techcards/kitsets/708К.4/issue"

    def sendable():  # правило экрана `canSendKb` над тем же ответом, что читает окно отправки
        return [row["index"] for row in client.get(issue).json()["assemblies"]
                if not row["request"] and row["has_items"] and not row["nothing_to_pick"]]

    def techcards():
        items = client.get("/api/techcards/kitsets").json()["items"]
        rows = client.get("/api/production/deadlines").json()["rows"]
        return (sum("Выпустить ТК" in item["next_step"] for item in items),
                sum(any(step["step"] == "Выпустить ТК" and step["owner"] == "технолог" for step in row["steps"]) for row in rows))

    both = "Отправить на комплектацию · Выпустить ТК"
    kitting = app.state.fulfillment_uow_factory
    app.state.fulfillment_uow_factory = None
    alone = techcards()
    app.state.fulfillment_uow_factory = kitting
    assert alone[0] == 3 and techcards() == alone
    assert sendable() == ["КБ1", "КБ2"] and _next_everywhere(client) == both
    row = _deadline_row(client)
    assert (row["step"], row["owner"], row["place"]) == (both, "менеджер, технолог", "project")
    # Чей шаг — один ответ каждому, кто смотрит; своё — только «может ли он его сделать».
    for permissions in ({"projects": "view", "production": "view"}, {"projects": "view", "production": "edit", "techcards": "edit"}):
        app.dependency_overrides[authenticated_principal] = _principal(permissions)
        assert _next_everywhere(client) == both
        assert [(step["step"], step["owner"]) for step in _deadline_row(client)["steps"]] == [(step["step"], step["owner"]) for step in row["steps"]]
    assert [step["can"] for step in _deadline_row(client)["steps"]] == [False, True]
    app.dependency_overrides[authenticated_principal] = everything
    assert client.post(issue, json={"deadline": "2026-10-10", "indexes": ["КБ1"]}).status_code == 200
    assert sendable() == ["КБ2"] and _next_everywhere(client) == both
    assert client.post(issue, json={"deadline": "2026-10-10", "indexes": ["КБ2"]}).status_code == 200
    assert sendable() == [] and _next_everywhere(client) == "Выпустить ТК"
    assert techcards() == alone


def test_a_shipped_project_marked_done_by_hand_asks_to_close_it_on_every_screen(kitset_api):
    """PRJ-15: тираж уехал (строка ГП ждала больше тиража, поэтому этап «Отгружено» сам не встал), «Готово» поставлено
    руками. Список, карточка, «Сроки проектов» и главная: закрыть, не горит; сам этап никто не меняет."""
    from app.modules.shipping.domain import MoveContext

    client, _lot = kitset_api
    _load(client)
    everything = {name: "edit" for name in ("projects", "production", "shipping", "fulfillment", "techcards")}
    app.dependency_overrides[authenticated_principal] = _principal(everything)
    client.post("/api/techcards/kitsets/708К.4/journal", json={"kind": "deadline", "text": "", "deadline": "2026-09-30"})
    runs = {assembly["index"]: Decimal(assembly["run"]) for assembly in client.get("/api/techcards/kitsets/708К.4").json()["assemblies"]}

    def home():
        return {row["key"]: row["count"] for row in client.get("/api/today/projects").json()["rows"]}

    def hot():
        return home()["deadlines_hot"]

    assert _list_tile(client)["burning"] is True and hot() == 1

    def ship(index, sent, accepted=None):
        accepted = accepted or sent
        with app.state.shipping_uow_factory() as uow:
            good = next(item for item in uow.goods.by_project("708К.4") if item.item_index == index)
            uow.goods.add(replace(good, ordered=runs[index] * 20, accepted=accepted, shipped=sent, sent=sent, before_erp=sent,
                                  version=good.version + 1),
                          MoveContext(actor="Перенос", occurred_at=datetime(2026, 9, 29, 9, 0)))
            uow.commit()

    def done_by_hand():
        for index in runs:
            marked = client.post("/api/techcards/kitsets/708К.4/marks", json={"kb": index, "kind": "stage", "value": "Готово"})
            assert marked.status_code == 200, marked.text

    done_by_hand()
    ship("КБ1", runs["КБ1"])
    # КБ2 «Готово» руками и на склад не сдавалась ни разу: её шаг — ОТК, а не «Остаток».
    assert _next_everywhere(client) == "Сдать в ОТК"
    ship("КБ2", Decimal("2"))
    rest = runs["КБ2"] - 2
    assert _next_everywhere(client) == f"Остаток {rest.normalize():f}: доделать или закрыть"
    assert _list_tile(client)["burning"] is True and _list_tile(client)["work_over"] is False and hot() == 1  # остаток ещё должны
    # Внесли, что проверено больше, чем принято: остаток уже сделан — его сдают, а не закрывают.
    progress = "/api/techcards/kitsets/708К.4/progress/КБ2"
    seen = client.get(progress).json()
    saved = client.post(progress, json={"counts": {"done": int(runs["КБ2"])}, "expected_sequence": seen["sequence"], "expected_run": seen["run"]})
    assert saved.status_code == 200, saved.text
    assert _next_everywhere(client) == "Сдать в ОТК"

    # Весь тираж на складе ГП: делать нечего, и отсутствие ЭТК шаг не заменяет — список и «Сроки проектов» говорят одно.
    ship("КБ2", Decimal("2"), accepted=runs["КБ2"])
    words = f"Отгрузить {rest.normalize():f} шт"
    assert _list_tile(client)["next_step"] == words and (_deadline_row(client)["step"], _deadline_row(client)["owner"]) == (words, "менеджер")

    ship("КБ2", runs["КБ2"] + 7)
    assert _next_everywhere(client) == "Закрыть проект"
    tile, now = _list_tile(client), client.get("/api/techcards/kitsets/708К.4/now").json()
    assert (tile["status"], tile["burning"], tile["work_days_left"], tile["over_shipped"]) == ("Готово", False, None, "7")
    assert (now["shipped"], now["ordered"], now["over_shipped"]) == (tile["ordered"], tile["ordered"], "7")
    assert now["kbs"][1]["sent"] == str((runs["КБ2"] + 7).normalize())
    # Работы больше нет: на главной проекта нет ни в «Сроки горят», ни в «Задать дедлайн», ни в «Собрать ЭТК проекта».
    assert tile["work_over"] is True and home() == {"deadlines_hot": 0, "no_deadline": 0, "etk_draft": 0, "no_techcard": 0}
    row = _deadline_row(client)
    assert (row["step"], row["owner"], row["burning"]) == ("Закрыть проект", "менеджер", False)
    assert (row["work_days_left"], row["state"], row["slack_days"], row["ready"]) == (None, "нет прогноза", None, None)
    # «Закрыть проект» — этап «Отгружено» всему проекту: шаг дальше не нужен нигде.
    closed = client.post("/api/techcards/kitsets/708К.4/status", json={"action": "status", "value": "Отгружено"})
    assert closed.status_code == 200, closed.text
    assert _list_tile(client)["status"] == "Отгружено" and _next_everywhere(client) == ""


def test_where_now_and_the_card_read_one_project_with_a_fixed_number_of_statements(kitset_api):
    """Карточка проекта читает ОДИН проект (было: факты всей базы на каждое открытие, ≈1,2 с на проде): число запросов
    «Где сейчас» и карточки ограничено и не растёт, когда в базе прибавляются проекты, их заявки и задания."""
    import re

    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    client, _lot = kitset_api
    _load(client)
    assert client.post("/api/techcards/kitsets/708К.4/issue", json={"deadline": "2026-10-10", "indexes": ["КБ1", "КБ2"]}).status_code == 200
    app.dependency_overrides[authenticated_principal] = _principal({
        "projects": "edit", "production": "view", "quality": "view", "shipping": "view", "fulfillment": "view",
    })
    statements: list[str] = []

    def count(_conn, _cursor, statement, *_args):
        statements.append(statement)

    whole_base = ("production_tasks", "fulfillment_requests", "finished_goods", "techcard_projects", "production_boxes")

    def one_project(reads):
        # Ни одного чтения этих таблиц целиком: только по ключу проекта / по его заданиям.
        unfiltered = [item for item in reads for table in whole_base
                      if re.search(rf"FROM {table}\b", item) and not re.search(r"\sWHERE\s", item)]
        assert not unfiltered, unfiltered

    def measure():
        statements.clear()
        now = client.get("/api/techcards/kitsets/708К.4/now")
        assert now.status_code == 200, now.text
        reads = len(statements)
        one_project(statements)
        statements.clear()
        assert client.get("/api/techcards/kitsets/708К.4").status_code == 200
        one_project(statements)
        return reads, len(statements), now.json()

    event.listen(Engine, "before_cursor_execute", count)
    try:
        now_reads, card_reads, now = measure()
        assert now["kbs"][0]["kit"] == "отправлена"
        assert now_reads <= 14, statements
        # 12 — факты карточки; ещё один — что держит проект от удаления: тем же SQL, которым решает сам DELETE.
        assert card_reads <= 13, statements
        _load(client, number="709К.1")
        assert client.post("/api/techcards/kitsets/709К.1/issue", json={"deadline": "2026-10-10", "indexes": ["КБ1", "КБ2"]}).status_code == 200
        assert measure()[:2] == (now_reads, card_reads)
    finally:
        event.remove(Engine, "before_cursor_execute", count)


def _rows(table_names=None):
    """Every row of every table (or of the named ones) — «nothing left behind» after a preview."""
    with app.state.techcards_uow_factory() as uow:
        return {
            table.name: uow.session.execute(select(table).order_by(*table.primary_key.columns)).all()
            for table in Base.metadata.sorted_tables if table_names is None or table.name in table_names
        }


def test_a_run_change_needs_a_reason_and_writes_it_to_the_journal_in_the_same_transaction(kitset_api, monkeypatch):
    """Ревью #1343 B2: причина обязательна на сервере; запись «Тираж КБ1: 10 → 12 · причина: …» пишет сам
    `change_kitset_run` в одной транзакции с тиражом: сбой записи журнала — тираж не меняется."""
    client, _lot = kitset_api
    _load(client)
    version = client.get("/api/techcards/kitsets/708К.4").json()["version"]
    missing = _run(client, 12, version, reason="  ")
    assert missing.status_code == 422 and missing.json()["detail"]["field"] == "reason"

    changed = _run(client, 12, version, reason="заказчик  добавил 2 шт")
    assert changed.status_code == 200, changed.text
    assert changed.json()["res"]["journal"] == "Тираж КБ1: 10 → 12 · причина: заказчик добавил 2 шт"
    card = client.get("/api/techcards/kitsets/708К.4").json()
    runs = [event for event in card["journal"] if event["text"].startswith("Тираж")]
    assert [(event["text"], event["item_index"], event["value"], event["reason"], event["field"]) for event in runs] == [
        ("Тираж КБ1: 10 → 12 · причина: заказчик добавил 2 шт", "КБ1", "12", "заказчик добавил 2 шт", "run"),
    ]

    from app.modules.production.infrastructure import SqlAlchemyPlanEventRepository

    def broken(self, event):
        raise RuntimeError("журнал недоступен")

    monkeypatch.setattr(SqlAlchemyPlanEventRepository, "add", broken)
    with pytest.raises(RuntimeError):
        _run(client, 15, card["version"])
    assert client.get("/api/techcards/kitsets/708К.4").json()["assemblies"][0]["run"] == "12"


def test_a_calc_refresh_that_changes_a_run_writes_the_journal_record_itself(kitset_api):
    """«Обновить из расчёта» меняет тираж (не введённый вручную) — тоже записью с причиной «из расчёта»."""
    client, _lot = kitset_api
    _load(client)
    sheets = calc_sheets()
    sheets["ЗКЗ"] = [["14" if row[:2] == ["1", "кб1"] and index == 3 else cell for index, cell in enumerate(row)]
                    for row in sheets["ЗКЗ"]]
    app.state.kitset_sheets_reader = FakeSheets(sheets)
    assert _load(client, number="708К.4").status_code == 200
    card = client.get("/api/techcards/kitsets/708К.4").json()
    assert card["assemblies"][0]["run"] == "14"
    assert [event["text"] for event in card["journal"] if event["text"].startswith("Тираж")] == [
        "Тираж КБ1: 10 → 14 · причина: из расчёта",
    ]


def test_the_run_preview_shows_what_the_save_will_do_and_leaves_nothing_behind(kitset_api):
    """Ревью #1343 B1: предпросмотр — тот же `change_kitset_run`, откатанный: строки, «Заказано», заявка, запись
    «Истории» — и после него в базе ни одной изменённой строки, ни записи журнала, аудита или исходящего события."""
    client, _lot = kitset_api
    _load(client)
    assert client.post("/api/techcards/kitsets/708К.4/issue", json={"deadline": "2026-10-10", "indexes": ["КБ1", "КБ2"]}).status_code == 200
    version = client.get("/api/techcards/kitsets/708К.4").json()["version"]
    before = _rows()

    preview = client.post("/api/techcards/kitsets/708К.4/run/preview", json={
        "index": "КБ1", "run": 90, "version": version, "reason": "по письму",
    })

    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert (body["run_from"], body["run_to"], body["refusals"], body["warnings"]) == ("10", "90", [], [])
    wire = next(line for line in body["lines"] if line["art"] == "UL1007 22AWG")
    assert (wire["before"], wire["after"], wire["unit"]) == ("15", "135", "м")
    assert body["ordered"] == {"from": "10", "to": "90"} and body["ship_error"] == ""
    assert body["kit"]["no"] == "REQ.26.0000001" and body["kit"]["items"]["UL1007 22AWG"] == "15 → 135"
    # Причина в предпросмотр не входит: запись «Истории» — шаблон, окно подставляет причину на место «…».
    assert (body["journal"], body["reason_placeholder"]) == ("Тираж КБ1: 10 → 90 · причина: …", "…")
    assert _rows() == before
    # Сохранение делает ровно то, что показал предпросмотр.
    res = _run(client, 90, version, reason="по письму").json()["res"]
    assert (res["kit"]["items"], res["journal"]) == (body["kit"]["items"], body["journal"].replace("…", "по письму"))


def test_the_preview_tells_a_shipped_kb_keeps_its_ordered_and_refuses_below_accepted(kitset_api):
    """Расхождение из ревью: КБ уже отгружалась — окно говорило «Ожидаемая отгрузка 20 → 25», а сервер оставлял
    «Заказано». Предпросмотр говорит то же, что сделает сохранение; тираж меньше принятого на ГП — отказ (N1)."""
    client, _lot = kitset_api
    _load(client)
    with app.state.shipping_uow_factory() as uow:
        good = next(item for item in uow.goods.by_project("708К.4") if item.item_index == "КБ1")
        uow.session.execute(update(FinishedGoodRow).where(FinishedGoodRow.id == good.id).values(
            accepted=Decimal("8"), shipped=Decimal("5"), sent=Decimal("5")))
        uow.commit()
    version = client.get("/api/techcards/kitsets/708К.4").json()["version"]
    body = client.post("/api/techcards/kitsets/708К.4/run/preview", json={"index": "КБ1", "run": 25, "version": version}).json()
    assert body["ordered"] == {"from": "10", "to": "10"}
    assert body["ship_error"] == "КБ1 уже отгружалась — «Заказано» в готовой продукции осталось 10."

    low = client.post("/api/techcards/kitsets/708К.4/run/preview", json={"index": "КБ1", "run": 6, "version": version}).json()
    assert low["refusals"] == ["Тираж КБ1 не может быть меньше 8: столько уже принято на склад ГП (8 шт, отгружено 5 шт)."]
    refused = _run(client, 6, version)
    assert refused.status_code == 422 and "не может быть меньше 8" in refused.json()["detail"]
    assert _run(client, 8, version).status_code == 200


def test_a_lost_answer_is_explained_and_the_follow_ups_can_be_sent_again(kitset_api, monkeypatch):
    """Ревью #1343 B3 / N2: ответ на сохранение потерялся — повтор с той же версией объясняет «тираж уже изменён»
    (а не голый 409); тот же тираж с новой версией пересчитывает «Заказано» и заявку снова, без второй записи журнала."""
    client, _lot = kitset_api
    _load(client)
    assert client.post("/api/techcards/kitsets/708К.4/issue", json={"deadline": "2026-10-10", "indexes": ["КБ1", "КБ2"]}).status_code == 200
    version = client.get("/api/techcards/kitsets/708К.4").json()["version"]
    real, calls = flow.resize_to_run, []

    def failing_once(command, uow):
        calls.append(command.run_to)
        if len(calls) == 1:
            raise RuntimeError("склад занят")
        return real(command, uow)

    monkeypatch.setattr(flow, "resize_to_run", failing_once)
    first = _run(client, 30, version).json()["res"]
    assert first["run"] == "30" and first["kit_error"] == "склад занят"

    again = _run(client, 30, version)  # the window repeats the save it never saw the answer to
    assert again.status_code == 409
    detail = again.json()["detail"]
    assert detail["already"] is True and detail["run"] == "30" and "уже изменён на 30" in detail["message"]

    retry = _run(client, 30, detail["version"], reason="")
    assert retry.status_code == 200, retry.text
    res = retry.json()["res"]
    assert not res["kit_error"] and res["kit"]["status"] == "Новая" and res["journal"] == ""
    with app.state.fulfillment_uow_factory() as uow:
        kb1 = next(request for request in uow.fulfillment.list(limit=10) if "КБ1" in request.purpose)
    assert sum(line.requirement for line in kb1.lines if line.name == "UL1007 22AWG") == Decimal("45")
    journal = client.get("/api/techcards/kitsets/708К.4").json()["journal"]
    assert len([event for event in journal if event["text"].startswith("Тираж")]) == 1


def test_run_preview_and_change_need_the_projects_edit_right(kitset_api):
    client, _lot = kitset_api
    _load(client)
    version = client.get("/api/techcards/kitsets/708К.4").json()["version"]
    app.dependency_overrides[authenticated_principal] = _principal({"projects": "view"})
    payload = {"index": "КБ1", "run": 12, "version": version, "reason": "x"}
    assert client.post("/api/techcards/kitsets/708К.4/run/preview", json=payload).status_code == 403
    assert client.put("/api/techcards/kitsets/708К.4/run", json=payload).status_code == 403


def test_a_warning_that_appeared_after_the_preview_refuses_the_save_until_seen(kitset_api):
    """Ревью #1343: подтверждение — список кодов показанных предупреждений, а не голый флаг. Комплект выдали после
    предпросмотра — сохранение отвечает 409 «Предупреждения изменились — посмотрите ещё раз», тираж не меняется;
    новый предпросмотр показывает предупреждение, с его кодом сохранение проходит."""
    from app.modules.fulfillment.domain import FulfillmentStatus

    client, _lot = kitset_api
    _load(client)
    assert client.post("/api/techcards/kitsets/708К.4/issue", json={"deadline": "2026-10-10", "indexes": ["КБ1", "КБ2"]}).status_code == 200
    version = client.get("/api/techcards/kitsets/708К.4").json()["version"]
    payload = {"index": "КБ1", "run": 90, "version": version}
    assert client.post("/api/techcards/kitsets/708К.4/run/preview", json=payload).json()["warnings"] == []
    with app.state.fulfillment_uow_factory() as uow:
        kb1 = next(request for request in uow.fulfillment.list(limit=10) if "КБ1" in request.purpose)
        uow.fulfillment.add(replace(kb1, status=FulfillmentStatus.ISSUED))
        uow.commit()

    stale = _run(client, 90, version, confirmed=[])
    assert stale.status_code == 409
    assert stale.json()["detail"]["changed"] is True
    assert stale.json()["detail"]["message"].startswith("Предупреждения изменились — посмотрите ещё раз")
    assert client.get("/api/techcards/kitsets/708К.4").json()["assemblies"][0]["run"] == "10"
    warnings = client.post("/api/techcards/kitsets/708К.4/run/preview", json=payload).json()["warnings"]
    assert [warning["code"] for warning in warnings] == ["kit"]
    assert _run(client, 90, version, confirmed=["kit"]).status_code == 200


def test_finished_goods_accepted_while_saving_keep_the_run_from_falling_below_them(kitset_api, monkeypatch):
    """Ревью #1343: граница «не меньше принятого на склад ГП» перепроверяется в транзакции записи тиража под блокировкой
    строки ГП (той же, что берёт приёмка): принятое между проверкой и записью — отказ, тираж и журнал не меняются."""
    client, _lot = kitset_api
    _load(client)
    version = client.get("/api/techcards/kitsets/708К.4").json()["version"]
    assert client.post("/api/techcards/kitsets/708К.4/run/preview",
                       json={"index": "КБ1", "run": 25, "version": version}).json()["refusals"] == []
    real = flow._run_facts

    def accepted_meanwhile(*args, **kwargs):
        facts = real(*args, **kwargs)
        with app.state.shipping_uow_factory() as uow:  # the warehouse accepts 30 right after the check
            good = next(item for item in uow.goods.by_project("708К.4") if item.item_index == "КБ1")
            uow.session.execute(update(FinishedGoodRow).where(FinishedGoodRow.id == good.id).values(
                ordered=Decimal("30"), accepted=Decimal("30")))
            uow.commit()
        return facts

    monkeypatch.setattr(flow, "_run_facts", accepted_meanwhile)
    refused = _run(client, 25, version)
    assert refused.status_code == 422, refused.text
    assert "не может быть меньше 30" in refused.json()["detail"]
    card = client.get("/api/techcards/kitsets/708К.4").json()
    assert card["assemblies"][0]["run"] == "10"
    assert not [event for event in card["journal"] if event["text"].startswith("Тираж")]


def _kb4_project(*, exclude: bool):
    """663К.3 shape: КБ1..КБ4; КБ4 «снята с заказа» when asked."""
    now = datetime(2026, 12, 10, 12, 0)
    card = kitsets.Kitset(
        project="663К.3", customer="Заказчик", calc_source="", updated_at=now, updated_by="Тест", created_at=now,
        assemblies=tuple(kitsets.KitAssembly(index=f"КБ{n}", name=f"Жгут {n}", run=Decimal(2)) for n in range(1, 5)),
    )
    if exclude:
        card = card.excluded("КБ4", reason="Заказчик отказался", who="Технолог", now=now)
    with app.state.techcards_uow_factory() as uow:
        uow.kitsets.save(card)
        uow.commit()


def test_card_marks_the_excluded_kb_and_keeps_its_assemblies(kitset_api):
    client, _lot = kitset_api
    _kb4_project(exclude=True)
    card = client.get("/api/techcards/kitsets/663К.3").json()
    assert [item["index"] for item in card["assemblies"]] == ["КБ1", "КБ2", "КБ3", "КБ4"]  # struck out, not dropped
    assert {item["index"]: item["excluded"] for item in card["assemblies"]} == {
        "КБ1": None, "КБ2": None, "КБ3": None,
        "КБ4": {"who": "Технолог", "at": "2026-12-10T12:00:00+01:00", "reason": "Заказчик отказался"},  # время цеха, зима
    }


def test_card_without_exclusion_has_null_everywhere_and_the_list_counts_all(kitset_api):
    client, _lot = kitset_api
    _kb4_project(exclude=False)
    card = client.get("/api/techcards/kitsets/663К.3").json()
    assert [item["excluded"] for item in card["assemblies"]] == [None] * 4
    tile = next(item for item in client.get("/api/techcards/kitsets").json()["items"] if item["project"] == "663К.3")
    assert (tile["assemblies"], tile["kbs"], tile["excluded_kbs"]) == (4, ["КБ1", "КБ2", "КБ3", "КБ4"], [])


def test_list_counts_and_lines_skip_the_excluded_kb(kitset_api):
    client, _lot = kitset_api
    _kb4_project(exclude=True)
    tile = next(item for item in client.get("/api/techcards/kitsets").json()["items"] if item["project"] == "663К.3")
    assert (tile["assemblies"], tile["kbs"], tile["excluded_kbs"], tile["lines"]) == (3, ["КБ1", "КБ2", "КБ3"], ["КБ4"], 3)


def test_issue_state_carries_the_exclusion_when_the_reader_returns_the_kb(kitset_api):
    client, _lot = kitset_api
    _kb4_project(exclude=True)
    rows = client.get("/api/techcards/kitsets/663К.3/issue").json()["assemblies"]
    # The reader may omit the excluded КБ (it does once the readers lane lands) - then no row carries the mark.
    assert {row["index"] for row in rows} >= {"КБ1", "КБ2", "КБ3"}
    assert all((row["excluded"] is not None) == (row["index"] == "КБ4") for row in rows)
    assert all(row["excluded"]["reason"] == "Заказчик отказался" for row in rows if row["excluded"])


def test_a_run_change_of_an_excluded_kb_is_not_journaled():
    from app.workflows.run_journal import run_changes
    now = datetime(2026, 12, 10, 12, 0)
    before = kitsets.Kitset(
        project="663К.3", customer="З", calc_source="", updated_at=now, updated_by="Т", created_at=now,
        assemblies=tuple(kitsets.KitAssembly(index=f"КБ{n}", name="Ж", run=Decimal(2)) for n in (1, 2)),
    )
    after = kitsets.Kitset(**{**before.__dict__, "assemblies": tuple(
        kitsets.KitAssembly(index=item.index, name="Ж", run=Decimal(5)) for item in before.assemblies)})
    assert [change[0] for change in run_changes(before, after)] == ["КБ1", "КБ2"]
    after = after.excluded("КБ2", reason="Снята", who="Т", now=now)
    assert [change[0] for change in run_changes(before, after)] == ["КБ1"]
