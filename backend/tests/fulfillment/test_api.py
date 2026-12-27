from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentUnitOfWork
from app.modules.warehouse.domain import StockLot
from app.shared.clock import shop_now
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import create_schema
from tests.factories import Actor

# «Получил» (migration 0249): every handout names its receiver.
RECEIVED = {"received_by": {"name": "Мастер Иванов"}}


def test_list_enriches_existing_requests_by_page_for_view_only_without_changing_commands(fulfillment_api, monkeypatch):
    from contextlib import contextmanager
    from types import SimpleNamespace
    from unittest.mock import Mock
    from app.modules.techcards.kitsets import KitAssembly, KitComponent, Kitset

    client, _, _ = fulfillment_api
    created = []
    for project in ("728К.2", "900К.1"):
        response = client.post("/api/issues", headers={"Idempotency-Key": f"links-{len(created)}"}, json={
            "purpose": f"{project} · КБ1", "deadline": "2026-11-03",
            "lines": [{"article": "КД-1", "name": "Разъём", "unit": "шт", "requirement": "4"}],
        })
        assert response.status_code == 200, response.text
        created.append(response.json()["request"])
        assert "links" not in created[-1]["lines"][0]

    now = datetime(2026, 11, 2)
    cards = {project: Kitset(project, "", "", (KitAssembly("КБ1", "", Decimal("1"), (
        KitComponent("КД-1", name="Разъём", link=f"https://supplier.test/{project}"),
    )),), now, "Технолог", now) for project in ("728К.2", "900К.1")}
    read = Mock(side_effect=lambda projects: {key: cards[key] for key in projects})
    @contextmanager
    def techcards():
        yield SimpleNamespace(kitsets=SimpleNamespace(for_projects=read))
    monkeypatch.setattr(app.state, "techcards_uow_factory", techcards, raising=False)
    _as({"foreman"}, {"fulfillment": "view"})

    first = client.get("/api/issues", params={"limit": 1})
    assert first.status_code == 200, first.text
    page = first.json()
    row = page["requests"][0]
    assert row["lines"][0]["links"] == [f"https://supplier.test/{row['project']}"]
    assert row["lines"][0]["requirement"] == "4"
    read.assert_called_once_with([row["project"]])
    read.reset_mock()
    second = client.get("/api/issues", params={"limit": 1, "after": page["next_cursor"]}).json()
    assert second["next_cursor"] is None
    assert second["requests"][0]["id"] != row["id"]
    read.assert_called_once_with([second["requests"][0]["project"]])

    read.reset_mock()
    _as({"foreman"}, {})
    assert client.get("/api/issues").status_code == 403
    read.assert_not_called()


@pytest.fixture()
def fulfillment_api():
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    factory = lambda: SqlAlchemyFulfillmentUnitOfWork(sessions)
    app.state.fulfillment_uow_factory = factory
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(name="Кладовщик", department="Склад"),
        email="receiver@example.test",
        roles=frozenset({"receiver"}),
        permissions={"fulfillment": "edit", "handout": "edit"},
    )
    app.dependency_overrides[shop_now] = lambda: datetime(2026, 9, 22, 12, 0)
    lot = StockLot.create(
        warehouse="ЦАР",
        grn="FRX.26.0000001",
        package="",
        name="Разъём",
        item_type="Комплектующие",
        purpose="Склад",
        unit="шт",
        quantity=Decimal("6"),
        storage_location="1F4",
        source_receiving_ids=("receiving-one",),
    )
    with factory() as uow:
        uow.warehouse.add(lot)
        uow.commit()
    yield TestClient(app), lot, factory
    app.dependency_overrides.pop(authenticated_principal, None)
    app.dependency_overrides.pop(shop_now, None)
    del app.state.fulfillment_uow_factory
    engine.dispose()


def test_receiver_binds_a_human_selected_lot_and_issues_only_the_complete_kit(fulfillment_api):
    client, lot, factory = fulfillment_api
    with factory() as uow:  # метры: в конце возвращают полметра, а штуки возвращают только целиком
        uow.warehouse.add(replace(uow.warehouse.get(lot.id), unit="м", version=lot.version + 1))
        uow.commit()
    created = client.post(
        "/api/issues",
        headers={"Idempotency-Key": "kitset-35k-s-13-kb-1"},
        json={
            "purpose": "35К.С.13 / КБ-1",
            "deadline": "2026-10-01",
            "lines": [{"article": "КД-1", "name": "Разъём", "unit": "м", "requirement": "6"}],
        },
    )
    body = created.json()["request"]
    bound = client.post(
        f"/api/issues/{body['id']}/lines/{body['lines'][0]['id']}/bind",
        json={"version": body["version"], "lot_id": str(lot.id)},
    )
    bound_body = bound.json()["request"]
    listed_complete = client.get("/api/issues").json()["requests"]
    completed_kit = client.post(
        f"/api/issues/{body['id']}/complete",
        json={"version": bound_body["version"]},
    )
    ready = client.post(
        f"/api/issues/{body['id']}/ready",
        json={"version": completed_kit.json()["request"]["version"], "handout_location": "Полка выдачи 2"},
    )
    ready_body = ready.json()["request"]
    issued = client.post(
        f"/api/issues/{body['id']}/issue",
        json={"version": ready_body["version"], **RECEIVED},
    )
    issued_body = issued.json()["request"]
    # a full issue closes the kit (owner 08.12.2026); a return is the one-step «Вернуть на склад»
    completed = client.post(
        f"/api/issues/{body['id']}/return-to-stock",
        json={
            "version": issued_body["version"],
            "lines": [{
                "line_id": issued_body["lines"][0]["id"],
                "returned_good": "2",
                "defective_returned": "1",
                "defective_missing": "0.5",
                "storage_location": "2A1",
            }],
        },
    )

    assert created.status_code == 200, created.text
    assert bound.status_code == 200, bound.text
    # G1-T3: the lot on the only line completes the kit by itself; a late «Укомплектован» press changes nothing.
    assert bound_body["status"] == "Укомплектован"
    assert bound_body["at_work"] == "2026-09-22T12:00:00"
    assert completed_kit.json()["request"]["status"] == "Укомплектован"
    assert completed_kit.json()["request"]["version"] == bound_body["version"]
    # «Отправить на выдачу» in one click: a complete kit carries the offered place (no place used yet at ЦАР).
    assert [item.get("handout_place") for item in listed_complete] == ["Зона выдачи"]
    assert "handout_place" not in client.get("/api/issues").json()["requests"][0]
    assert ready.status_code == 200, ready.text
    assert issued.status_code == 200, issued.text
    assert issued_body["status"] == "Готово"
    assert issued_body["at_issued"] == issued_body["at_closed"] is not None
    assert completed.status_code == 200, completed.text
    assert completed.json()["request"]["status"] == "Готово"
    assert completed.json()["request"]["lines"][0]["consumed"] == "2.5"
    with factory() as uow:
        assert uow.warehouse.get(lot.id).balance == Decimal("2")
        assert uow.warehouse.get(lot.id).reserved == Decimal("0")
        assert uow.warehouse.get(lot.id).storage_location == "2A1"


def test_print_and_return_sheet_endpoints(fulfillment_api):
    client, lot, _ = fulfillment_api
    created = client.post(
        "/api/issues",
        headers={"Idempotency-Key": "kitset-print-endpoint"},
        json={
            "purpose": "316К.14 / КБ-1",
            "deadline": "2026-10-01",
            "lines": [{"article": "КД-1", "name": "Разъём", "unit": "шт", "requirement": "6"}],
        },
    )
    body = created.json()["request"]

    not_issued_yet = client.get(f"/api/issues/{body['id']}/return-sheet")
    assert not_issued_yet.status_code == 409

    printed = client.get(f"/api/issues/{body['id']}/print")
    assert printed.status_code == 200, printed.text
    sheet = printed.json()["sheet"]
    assert sheet["title"] == f"ЗАЯВКА НА ВЫДАЧУ {body['number']}"
    assert sheet["columns"][:4] == ["№", "Артикул КД", "Набрано", "Наименование"]
    assert sheet["rows"][0][2] == ""  # ничего не взято — «Набрано» пусто
    # Партия лежит на складе: лист называет её место и ГРН (обход 26.12), недобора нет.
    assert sheet["rows"][0][4] == lot.grn
    assert sheet["rows"][0][8] == "6" and "НЕДОБОР" not in sheet["note"]

    bound = client.post(
        f"/api/issues/{body['id']}/lines/{body['lines'][0]['id']}/bind",
        json={"version": body["version"], "lot_id": str(lot.id)},
    )
    bound_body = bound.json()["request"]
    completed_kit = client.post(
        f"/api/issues/{body['id']}/complete",
        json={"version": bound_body["version"]},
    )
    ready = client.post(
        f"/api/issues/{body['id']}/ready",
        json={"version": completed_kit.json()["request"]["version"], "handout_location": "Полка выдачи 2"},
    )
    ready_body = ready.json()["request"]
    issued = client.post(
        f"/api/issues/{body['id']}/issue",
        json={"version": ready_body["version"], **RECEIVED},
    )
    issued_body = issued.json()["request"]

    printed_after_issue = client.get(f"/api/issues/{body['id']}/print")
    assert printed_after_issue.json()["sheet"]["rows"][0][7:9] == ["6", "—"]  # «Выдано» 6, набирать больше нечего
    # «Набрано» — артикул партии из базы (у партии без своего артикула это её наименование); кода у неё нет — сравнить
    # с КД-1 нельзя, и «замена» не ставится (17.12 после выпуска).
    assert printed_after_issue.json()["sheet"]["rows"][0][2] == "Разъём"
    assert printed_after_issue.json()["sheet"]["note"] == ""

    return_sheet = client.get(f"/api/issues/{body['id']}/return-sheet")
    assert return_sheet.status_code == 200, return_sheet.text
    return_body = return_sheet.json()["sheet"]
    assert return_body["title"] == f"ЛИСТ ВОЗВРАТА ПО ЗАЯВКЕ {body['number']}"
    assert return_body["rows"][0][4] == "6"
    assert issued_body["status"] == "Готово"

    missing = client.get("/api/issues/10000000-0000-0000-0000-000000000001/print")
    assert missing.status_code == 404


def test_handout_requires_handout_edit(fulfillment_api):
    # The matrix decides (access levels): picking on edit with handout only on view does not write off.
    client, _, _ = fulfillment_api
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(name="Технолог", department="КБ"),
        email="engineer@example.test",
        roles=frozenset({"tech_lead"}),
        permissions={"fulfillment": "edit", "handout": "view"},
    )

    response = client.post(
        "/api/issues/10000000-0000-0000-0000-000000000001/issue",
        json={"version": 1, **RECEIVED},
    )

    assert response.status_code == 403


def _create(client, key: str, purpose: str = "728К.2 · КБ1 · Кабельная сборка") -> dict:
    response = client.post(
        "/api/issues",
        headers={"Idempotency-Key": key},
        json={
            "purpose": purpose,
            "deadline": "2026-10-01",
            "lines": [{"article": "КД-1", "name": "Разъём", "unit": "шт", "requirement": "6"}],
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["request"]


def _as(roles: set[str], permissions: dict[str, str]) -> None:
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(name="Кто-то", department="Склад"),
        email="someone@example.test",
        roles=frozenset(roles),
        permissions=permissions,
    )


def test_deadline_is_required_by_the_api(fulfillment_api):
    client, _, _ = fulfillment_api
    response = client.post(
        "/api/issues",
        headers={"Idempotency-Key": "no-deadline"},
        json={"purpose": "Ручная", "lines": [{"name": "Разъём", "unit": "шт", "requirement": "1"}]},
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "Укажите дедлайн."


def test_list_carries_project_and_rack_layout(fulfillment_api):
    client, _, _ = fulfillment_api
    _create(client, "project-card")

    listed = client.get("/api/issues").json()

    assert listed["requests"][0]["project"] == "728К.2"
    assert listed["places"]["racks"] >= 1 and listed["places"]["slots"].startswith("ABC")


def test_complete_is_refused_while_a_line_waits_for_a_lot(fulfillment_api):
    client, _, _ = fulfillment_api
    body = _create(client, "complete-gate")

    refused = client.post(f"/api/issues/{body['id']}/complete", json={"version": body["version"]})

    assert refused.status_code == 422
    assert "не закрыто позиций — 1 (Разъём)" in refused.json()["detail"]


def test_picker_sends_to_handout_with_a_rack_address(fulfillment_api):
    client, lot, _ = fulfillment_api
    body = _create(client, "ready-by-picker")
    bound = client.post(
        f"/api/issues/{body['id']}/lines/{body['lines'][0]['id']}/bind",
        json={"version": body["version"], "lot_id": str(lot.id)},
    ).json()["request"]
    complete = client.post(f"/api/issues/{body['id']}/complete", json={"version": bound["version"]}).json()["request"]
    _as({"engineer"}, {"fulfillment": "edit"})

    partial = client.post(f"/api/issues/{body['id']}/ready", json={
        "version": complete["version"], "place": {"rack": "12", "shelf": "с", "num": "", "slot": ""},
    })
    ready = client.post(f"/api/issues/{body['id']}/ready", json={
        "version": complete["version"], "place": {"rack": "12", "shelf": "с", "num": "7", "slot": "b"},
    })

    assert partial.status_code == 422
    assert partial.json()["detail"] == "Адрес неполный: нужны стеллаж, полка и № на полке."
    assert ready.status_code == 200, ready.text
    assert ready.json()["request"]["status"] == "Готов к выдаче"
    assert ready.json()["request"]["handout_location"] == "12C7B"
    assert ready.json()["request"]["at_picked"] == "2026-09-22T12:00:00"


def test_a_full_issue_closes_the_request_by_itself(fulfillment_api):
    """Owner 08.12.2026 («мы выдали и всё»): the issue itself is «Готово» with ВЫДАНА = ЗАКРЫТА; «Закрыть» has nothing
    left to close (it stays for legacy «КБ Выдана» rows)."""
    client, lot, _ = fulfillment_api
    body = _create(client, "close-issued")
    request = client.post(
        f"/api/issues/{body['id']}/lines/{body['lines'][0]['id']}/bind",
        json={"version": body["version"], "lot_id": str(lot.id)},
    ).json()["request"]
    for path, extra in (("complete", {}), ("ready", {"handout_location": "1A1"}), ("issue", RECEIVED)):
        request = client.post(f"/api/issues/{body['id']}/{path}", json={"version": request["version"], **extra}).json()["request"]

    closed = client.post(f"/api/issues/{body['id']}/close", json={"version": request["version"]})

    assert request["status"] == "Готово"
    assert request["at_issued"] == request["at_closed"] == "2026-09-22T12:00:00"
    assert closed.status_code == 422


def test_only_admin_deletes_and_the_reserve_goes_back(fulfillment_api):
    client, lot, factory = fulfillment_api
    body = _create(client, "delete-me")
    client.post(
        f"/api/issues/{body['id']}/lines/{body['lines'][0]['id']}/bind",
        json={"version": body["version"], "lot_id": str(lot.id)},
    )
    with factory() as uow:
        assert uow.warehouse.get(lot.id).reserved == Decimal("6")

    refused = client.delete(f"/api/issues/{body['id']}")
    _as({"admin"}, {"fulfillment": "edit"})
    deleted = client.delete(f"/api/issues/{body['id']}")

    assert refused.status_code == 403
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["message"] == "Заявка удалена: 1 позиция, резерв снят с 1 партии."
    with factory() as uow:
        assert uow.fulfillment.get(UUID(body["id"])) is None
        assert uow.warehouse.get(lot.id).reserved == Decimal("0")
    assert client.delete(f"/api/issues/{body['id']}").status_code == 404


def test_issued_request_cannot_be_deleted(fulfillment_api):
    client, lot, _ = fulfillment_api
    body = _create(client, "delete-issued")
    request = client.post(
        f"/api/issues/{body['id']}/lines/{body['lines'][0]['id']}/bind",
        json={"version": body["version"], "lot_id": str(lot.id)},
    ).json()["request"]
    for path, extra in (("complete", {}), ("ready", {"handout_location": "1A1"}), ("issue", RECEIVED)):
        request = client.post(f"/api/issues/{body['id']}/{path}", json={"version": request["version"], **extra}).json()["request"]
    _as({"admin"}, {"fulfillment": "edit"})

    refused = client.delete(f"/api/issues/{body['id']}")

    assert refused.status_code == 422
    assert refused.json()["detail"] == (
        f"Заявка {body['number']} уже выдавалась (позиций с выдачей: 1). "
        "Удалять её нельзя — это документ проведённого списания. Оформите возврат."
    )


def test_manual_request_reserves_picked_lots_at_creation_and_keeps_it_new(fulfillment_api):
    client, lot, factory = fulfillment_api  # lot: Разъём, 6 шт available

    def create():
        return client.post(
            "/api/issues",
            headers={"Idempotency-Key": "issue-form-fifo"},
            json={
                "purpose": "48К.13",
                "deadline": "2026-10-01",
                "lines": [
                    {"article": "", "name": "Разъём", "unit": "шт", "requirement": "4", "lot_id": str(lot.id)},
                    {"article": "", "name": "Разъём", "unit": "шт", "requirement": "5", "lot_id": str(lot.id)},
                ],
            },
        )

    created = create()
    retry = create()

    assert created.status_code == 200, created.text
    body = created.json()["request"]
    assert retry.json()["request"]["id"] == body["id"]
    # issueCreateTasks_: 4 from the lot, then the 2 left on it; the missing 3 wait as a row without a lot.
    assert body["status"] == "Новая"
    assert [(line["requirement"], line["reserved"], line["lot"] is not None) for line in body["lines"]] == [
        ("4", "4", True), ("2", "2", True), ("3", "0", False),
    ]
    assert body["shortfall"] == "Разъём (FRX.26.0000001): −3"  # issueCreateTasks_ wording at creation
    assert body["at_work"] is None
    with factory() as uow:
        assert uow.warehouse.get(lot.id).reserved == Decimal("6")


def test_list_pages_in_creation_order_without_losing_requests(fulfillment_api):
    # Real projects give hundreds of requests: every page must follow creation order and the cursor must not skip
    # (ids are random uuid4, so ordering by id shuffled the screen and a page boundary fell anywhere).
    client, _lot, _factory = fulfillment_api
    created = []
    for index in range(7):
        app.dependency_overrides[shop_now] = lambda index=index: datetime(2026, 9, 22, 12, index // 2)
        response = client.post(
            "/api/issues", headers={"Idempotency-Key": f"page-{index}"},
            json={"purpose": f"77К.{index} · КБ1", "deadline": "2026-10-01",
                  "lines": [{"article": "", "name": "Разъём", "unit": "шт", "requirement": "1"}]},
        )
        assert response.status_code == 200, response.text
        created.append(response.json()["request"]["number"])

    seen, cursor = [], None
    while True:
        page = client.get("/api/issues", params={"limit": 3, **({"after": cursor} if cursor else {})}).json()
        seen.extend(request["number"] for request in page["requests"])
        cursor = page["next_cursor"]
        if cursor is None:
            break

    assert seen == created
