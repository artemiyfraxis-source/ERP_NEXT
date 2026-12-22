"""RQ-10 (walk 21.12.2026): the request window — «Сохранить» and «Отозвать» while the request is «Новый»."""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select, update
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.requests.api import Principal, authenticated_principal, moscow_now
from app.modules.requests.domain import RequestEdit, RequestStatus, ValidationError, request_changes
from app.modules.requests.infrastructure import RequestRow, SqlAlchemyUnitOfWork, create_schema
from app.shared.persistence import AuditEventRow
from tests.factories import Actor

OWNER = Actor(id=uuid4(), name="Орлова", department="КБ")
REASON = "Ошиблась проектом"


def principal(actor=OWNER, **permissions) -> Principal:
    return Principal(
        actor=actor, email="user@example.test", roles=frozenset({"employee"}),
        permissions=permissions or {"newrequest": "edit", "myrequests": "edit"},
    )


def request_payload(**changes) -> dict:
    return {
        "purpose": "RND",
        "delivery_point": "г. Москва, ул. 6-я Радиальная, д. 17",
        "name": "Провод МГТФ 0,12",
        "item_type": "Комплектующие",
        "quantity": "1.5",
        "unit": "м",
        "quality_document": "Нет",
        "procurement_deadline": "2026-10-20",
        "planned_date": "2026-10-27",
        **changes,
    }


def window_payload(row: dict, **changes) -> dict:
    keys = ("version", "delivery_point", "name", "item_type", "quantity", "unit", "quality_document",
            "procurement_deadline", "planned_date", "category", "design_article", "link", "price", "price_with_vat",
            "comment")
    return {**{key: row.get(key) for key in keys}, **changes}


@pytest.fixture()
def window_api():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    app.state.uow_factory = lambda: SqlAlchemyUnitOfWork(sessions)
    app.dependency_overrides[authenticated_principal] = lambda: principal()
    app.dependency_overrides[moscow_now] = lambda: datetime(2026, 9, 15, 10, 30)
    yield TestClient(app), sessions
    app.dependency_overrides.pop(authenticated_principal, None)
    app.dependency_overrides.pop(moscow_now, None)
    del app.state.uow_factory
    engine.dispose()


def create(client, key="window:1", **changes) -> dict:
    response = client.post("/api/requests", headers={"Idempotency-Key": key},
                           json={"requests": [request_payload(**changes)]})
    assert response.status_code == 201, response.text
    return response.json()["requests"][0]


def audit_types(sessions, request_id: str) -> list[str]:
    with sessions() as session:
        return list(session.scalars(select(AuditEventRow.event_type).where(
            AuditEventRow.aggregate_id == UUID(request_id)).order_by(AuditEventRow.occurred_at)))


def test_the_initiator_fixes_a_new_request_and_the_journal_says_what_changed(window_api):
    client, sessions = window_api
    row = create(client)
    assert row["version"] == 1 and row["initiator_id"] == str(OWNER.id)

    saved = client.put(f"/api/requests/{row['id']}", json=window_payload(
        row, quantity="15", comment="нужно 15 м, не 1,5", delivery_point="г. Раменское, ул. 100-й Свирской Дивизии, д. 52"))

    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert (body["quantity"], body["version"], body["status"]) == ("15", 2, "Новый")
    assert body["legacy_id"] == row["legacy_id"] and body["designation"] == row["designation"]
    with sessions() as session:
        event = session.scalars(select(AuditEventRow).where(
            AuditEventRow.event_type == "requests.request_updated")).one()
        assert event.details["legacy_id"] == row["legacy_id"]
        assert event.details["fields"]["Кол-во"] == "1,5 → 15"
        assert event.details["fields"]["Склад"].endswith("д. 52")
        assert "Комментарий" in event.details["fields"]
        # the journal shows «изменения» as one line (auditLabels reads a plain string as is)
        assert event.details["changes"].startswith("Кол-во: 1,5 → 15; Склад: ")
    listed = client.get("/api/requests/mine").json()["requests"][0]
    assert listed["quantity"] == "15" and listed["version"] == 2


def test_a_window_opened_on_an_older_version_is_refused_and_changes_nothing(window_api):
    client, sessions = window_api
    row = create(client)
    assert client.put(f"/api/requests/{row['id']}", json=window_payload(row, quantity="15")).status_code == 200

    stale = client.put(f"/api/requests/{row['id']}", json=window_payload(row, quantity="20"))

    assert stale.status_code == 409
    assert "уже изменили" in stale.json()["detail"]
    with sessions() as session:
        assert session.get(RequestRow, UUID(row["id"])).quantity == Decimal("15")
    assert client.post(f"/api/requests/{row['id']}/withdraw", json={"version": 1, "reason": REASON}).status_code == 409


def test_nothing_changed_is_no_new_version_and_no_journal_line(window_api):
    client, sessions = window_api
    row = create(client)

    same = client.put(f"/api/requests/{row['id']}", json=window_payload(row, quantity="1.500"))

    assert same.status_code == 200 and same.json()["version"] == 1
    assert audit_types(sessions, row["id"]) == ["request.created"]


@pytest.mark.parametrize(("changes", "words"), [
    ({"planned_date": "2026-10-01"}, "плановая дата 01.10.2026 раньше срока закупки 20.10.2026"),
    ({"procurement_deadline": "2026-09-01", "planned_date": "2026-09-30"}, "срок закупки 01.09.2026 уже прошёл"),
    ({"quantity": "0"}, "КОЛ-ВО должно быть больше нуля"),
    ({"unit": "бочка"}, "ЕД.ИЗМ"),
    ({"delivery_point": "Луна"}, "ТОЧКА ОТГРУЗКИ"),
    ({"name": "  "}, "НАИМЕНОВАНИЕ"),
])
def test_an_invalid_edit_is_a_russian_refusal_not_a_failed_write(window_api, changes, words):
    client, sessions = window_api
    row = create(client)

    refused = client.put(f"/api/requests/{row['id']}", json=window_payload(row, **changes))

    assert refused.status_code == 422, refused.text
    assert words in refused.json()["detail"]
    with sessions() as session:
        assert session.get(RequestRow, UUID(row["id"])).version == 1


def test_a_negative_price_is_refused_before_the_database(window_api):
    client, _ = window_api
    row = create(client)
    assert client.put(f"/api/requests/{row['id']}", json=window_payload(row, price="-5")).status_code == 422


def test_an_old_request_past_its_deadline_is_still_correctable_and_rejoins_the_checks(window_api):
    # Filed long ago: its deadline passed and (before 0268) its planned date was before it — `legacy_unchecked`.
    client, sessions = window_api
    row = create(client)
    with sessions() as session:
        session.execute(update(RequestRow).where(RequestRow.id == UUID(row["id"])).values(
            legacy_unchecked=True, procurement_deadline=date(2026, 9, 1), planned_date=date(2026, 8, 20)))
        session.commit()
    old = client.get("/api/requests/mine").json()["requests"][0]

    kept_bad = client.put(f"/api/requests/{row['id']}", json=window_payload(old, quantity="15"))
    assert kept_bad.status_code == 422 and "раньше срока закупки" in kept_bad.json()["detail"]
    fixed = client.put(f"/api/requests/{row['id']}", json=window_payload(old, quantity="15", planned_date="2026-09-20"))

    assert fixed.status_code == 200, fixed.text
    with sessions() as session:
        stored = session.get(RequestRow, UUID(row["id"]))
        assert stored.legacy_unchecked is False and stored.procurement_deadline == date(2026, 9, 1)


def test_withdraw_cancels_the_request_journals_it_and_counts_it_under_cancelled(window_api):
    client, sessions = window_api
    row = create(client)
    app.dependency_overrides[authenticated_principal] = lambda: principal(
        newrequest="edit", myrequests="edit", requests="view")

    withdrawn = client.post(f"/api/requests/{row['id']}/withdraw", json={"version": 1, "reason": REASON})

    assert withdrawn.status_code == 200, withdrawn.text
    assert withdrawn.json()["status"] == "Отменено" and withdrawn.json()["version"] == 2
    assert audit_types(sessions, row["id"]) == ["request.created", "requests.request_withdrawn"]
    page = client.get("/api/requests").json()
    assert page["counts"]["cancelled"] == 1 and page["counts"]["new"] == 0
    again = client.post(f"/api/requests/{row['id']}/withdraw", json={"version": 2, "reason": REASON})
    assert again.status_code == 422 and "уже отозвана" in again.json()["detail"]
    assert client.put(f"/api/requests/{row['id']}", json=window_payload(withdrawn.json())).status_code == 422
    assert client.post("/api/requests/handoff", json={"request_ids": [row["id"]]}).status_code == 422


def test_both_are_refused_once_the_request_is_handed_to_procurement(window_api):
    client, sessions = window_api
    row = create(client)
    assert client.post("/api/requests/handoff", json={"request_ids": [row["id"]]}).status_code == 202
    handed = client.get("/api/requests/mine").json()["requests"][0]

    edit = client.put(f"/api/requests/{row['id']}", json=window_payload(handed, quantity="15"))
    withdraw = client.post(f"/api/requests/{row['id']}/withdraw", json={"version": handed["version"], "reason": REASON})

    for response in (edit, withdraw):
        assert response.status_code == 422
        assert "уже передана в закупку" in response.json()["detail"]
    with sessions() as session:
        assert session.get(RequestRow, UUID(row["id"])).status == "В работе"


def test_only_ones_own_request_without_requests_on_edit(window_api):
    client, sessions = window_api
    row = create(client)
    app.dependency_overrides[authenticated_principal] = lambda: principal(
        Actor(id=uuid4(), name="Сидоров", department="РНД"), newrequest="edit", myrequests="view")

    foreign = client.put(f"/api/requests/{row['id']}", json=window_payload(row, quantity="15"))
    assert foreign.status_code == 403
    assert client.post(f"/api/requests/{row['id']}/withdraw", json={"version": 1, "reason": REASON}).status_code == 403

    app.dependency_overrides[authenticated_principal] = lambda: principal(
        Actor(id=uuid4(), name="Козлова", department="Снабжение"), requests="edit")
    assert client.put(f"/api/requests/{row['id']}", json=window_payload(row, quantity="15")).status_code == 200
    app.dependency_overrides[authenticated_principal] = lambda: principal(
        Actor(id=uuid4(), name="Гость", department="—"), production="edit")
    assert client.post(f"/api/requests/{row['id']}/withdraw", json={"version": 2, "reason": REASON}).status_code == 403
    with sessions() as session:
        assert session.scalar(select(func.count()).select_from(AuditEventRow).where(
            AuditEventRow.event_type == "requests.request_updated")) == 1


def test_unknown_request_is_not_found(window_api):
    client, _ = window_api
    row = create(client)
    missing = client.put(f"/api/requests/{uuid4()}", json=window_payload(row))
    assert missing.status_code == 404 and missing.json()["detail"] == "Заявка не найдена"


def test_domain_correct_keeps_purpose_project_and_designation():
    from app.modules.requests.domain import RequestDraft, create_request_batch

    (request,) = create_request_batch(
        [RequestDraft(purpose="RND", delivery_point=None, name="Разъём", item_type=None, quantity=Decimal("2"),
                      unit="шт", quality_document=None, procurement_deadline=date(2026, 10, 20),
                      planned_date=date(2026, 10, 27), project_reference="591К.3")],
        actor=OWNER, now=datetime(2026, 9, 15), existing_legacy_ids=[], existing_designations=[],
    )
    edit = RequestEdit(delivery_point=request.delivery_point, name="Разъём 2", item_type="Комплектующие",
                       quantity=Decimal("4"), unit="шт", quality_document="Нет",
                       procurement_deadline=date(2026, 9, 17), planned_date=date(2026, 10, 27),
                       price_with_vat=Decimal("10"))

    corrected = request.correct(edit, today=date(2026, 9, 15))

    assert (corrected.purpose, corrected.project_reference, corrected.designation) == (
        "RND", "591К.3", request.designation)
    assert corrected.priority == "Очень срочно" and corrected.line_sum == Decimal("40.00")
    assert request_changes(request, corrected) == {
        "Наименование": "Разъём → Разъём 2", "Кол-во": "2 → 4",
        "Срок закупки": "20.10.2026 → 17.09.2026", "Цена с НДС": "— → 10",
    }
    assert corrected.withdraw().status is RequestStatus.CANCELLED
    with pytest.raises(ValidationError, match="уже передана в закупку"):
        corrected.start_procurement(OWNER).correct(edit, today=date(2026, 9, 15))


def test_withdraw_needs_a_reason_and_the_reason_is_journaled_and_listed(window_api):
    client, sessions = window_api
    row = create(client)

    for blank in ("", "   "):
        refused = client.post(f"/api/requests/{row['id']}/withdraw", json={"version": 1, "reason": blank})
        assert refused.status_code == 422 and refused.json()["detail"] == "Укажите причину отзыва"
    assert client.post(f"/api/requests/{row['id']}/withdraw", json={"version": 1}).status_code == 422
    assert client.post(f"/api/requests/{row['id']}/withdraw",
                       json={"version": 1, "reason": "  Ошиблась \n проектом "}).status_code == 200

    with sessions() as session:
        event = session.scalars(select(AuditEventRow).where(
            AuditEventRow.event_type == "requests.request_withdrawn")).one()
        assert event.details == {"legacy_id": row["legacy_id"], "reason": "Ошиблась проектом"}
    assert client.get("/api/requests/mine").json()["requests"][0]["withdraw_reason"] == "Ошиблась проектом"
    app.dependency_overrides[authenticated_principal] = lambda: principal(requests="view")
    assert client.get("/api/requests").json()["requests"][0]["withdraw_reason"] == "Ошиблась проектом"
    assert client.get(f"/api/requests/{row['id']}").json()["withdraw_reason"] == "Ошиблась проектом"


def test_read_one_request_returns_the_current_version_to_its_initiator_only(window_api):
    client, _ = window_api
    row = create(client)
    assert client.put(f"/api/requests/{row['id']}", json=window_payload(row, quantity="15")).status_code == 200

    current = client.get(f"/api/requests/{row['id']}")

    assert current.status_code == 200
    assert (current.json()["version"], current.json()["quantity"]) == (2, "15")
    assert "withdraw_reason" not in current.json()
    app.dependency_overrides[authenticated_principal] = lambda: principal(
        Actor(id=uuid4(), name="Сидоров", department="РНД"), newrequest="edit", myrequests="view")
    assert client.get(f"/api/requests/{row['id']}").status_code == 403
    app.dependency_overrides[authenticated_principal] = lambda: principal(
        Actor(id=uuid4(), name="Козлова", department="Снабжение"), requests="view")
    assert client.get(f"/api/requests/{row['id']}").status_code == 200
    assert client.get(f"/api/requests/{uuid4()}").status_code == 404


def test_a_request_filed_straight_into_purchasing_cannot_be_withdrawn(window_api):
    # «Состав ЗКП» and «Заказать недостающее» file with `to_procurement` («В работе»): the composition line keeps a link
    # to a live request, never to a withdrawn one.
    from app.modules.requests.application import CreateRequestsCommand, create_requests
    from app.modules.requests.domain import RequestDraft

    client, sessions = window_api
    (filed,) = create_requests(CreateRequestsCommand(
        creation_key="composition:x:1", actor=OWNER, now=datetime(2026, 9, 15, 10, 30), to_procurement=True,
        drafts=(RequestDraft(purpose="RND", delivery_point=None, name="Провод", item_type=None, quantity=Decimal("5"),
                             unit="м", quality_document=None, procurement_deadline=date(2026, 10, 20),
                             planned_date=date(2026, 10, 27)),)), SqlAlchemyUnitOfWork(sessions))

    refused = client.post(f"/api/requests/{filed.id}/withdraw", json={"version": filed.version, "reason": REASON})

    assert refused.status_code == 422 and "уже передана в закупку" in refused.json()["detail"]


def test_a_calculation_request_withdrawn_and_filed_again_leaves_one_live_request(window_api):
    client, _ = window_api
    payload = {
        "project": "591К.3", "purpose": "RND", "delivery_point": "г. Москва, ул. 6-я Радиальная, д. 17",
        "procurement_deadline": "2026-10-20",
        "items": [{"item_type": "Кабель", "name": "МГТФ 0,35", "quantity": "1.5", "unit": "м",
                   "quality_document": "Нет", "planned_date": "2026-10-27"}],
    }
    first = client.post("/api/requests/import", json=payload, headers={"Idempotency-Key": "calc-1"})
    assert first.status_code == 201, first.text
    wrong = first.json()["requests"][0]
    assert client.post(f"/api/requests/{wrong['id']}/withdraw",
                       json={"version": wrong["version"], "reason": "1,5 м вместо 15 м"}).status_code == 200

    again = client.post("/api/requests/import", json={**payload, "items": [{**payload["items"][0], "quantity": "15"}]},
                        headers={"Idempotency-Key": "calc-2"})

    assert again.status_code == 201, again.text
    mine = client.get("/api/requests/mine").json()["requests"]
    assert sorted((item["status"], item["quantity"]) for item in mine) == [("Новый", "15"), ("Отменено", "1.5")]


def test_withdrawn_requests_come_last_in_both_lists(window_api):
    client, _ = window_api
    first = create(client, "order:1", name="Первая")
    create(client, "order:2", name="Вторая")
    assert client.post(f"/api/requests/{first['id']}/withdraw", json={"version": 1, "reason": REASON}).status_code == 200
    create(client, "order:3", name="Третья")

    mine = [item["name"] for item in client.get("/api/requests/mine").json()["requests"]]
    app.dependency_overrides[authenticated_principal] = lambda: principal(requests="view")
    listed = [item["name"] for item in client.get("/api/requests").json()["requests"]]

    assert mine[-1] == "Первая" and listed[-1] == "Первая"
    assert set(mine[:2]) == set(listed[:2]) == {"Вторая", "Третья"}


def test_overdue_days_follow_the_moscow_day_not_the_viewers_clock(window_api):
    # 23:30 in Berlin on the day after the deadline is already 00:30 of the next day in Moscow: two days late.
    from zoneinfo import ZoneInfo

    client, _ = window_api
    row = create(client)  # deadline 20.10.2026
    berlin = datetime(2026, 10, 21, 23, 30, tzinfo=ZoneInfo("Europe/Berlin"))
    app.dependency_overrides[moscow_now] = lambda: berlin.astimezone(ZoneInfo("Europe/Moscow"))

    listed = client.get("/api/requests/mine").json()["requests"][0]
    one = client.get(f"/api/requests/{row['id']}").json()

    assert listed["overdue_days"] == one["overdue_days"] == 2
    assert listed["priority"] == "Очень срочно"
    app.dependency_overrides[moscow_now] = lambda: datetime(2026, 10, 20, 12, 0)
    assert client.get("/api/requests/mine").json()["requests"][0]["overdue_days"] == 0
    withdrawn = client.post(f"/api/requests/{row['id']}/withdraw", json={"version": 1, "reason": REASON}).json()
    assert withdrawn["overdue_days"] is None  # nothing moves any more


def test_in_procurement_from_the_window_checks_the_version_it_shows(window_api):
    client, sessions = window_api
    row = create(client)
    assert client.put(f"/api/requests/{row['id']}", json=window_payload(row, quantity="15")).status_code == 200

    stale = client.post("/api/requests/handoff", json={"request_ids": [row["id"]], "versions": {row["id"]: 1}})

    assert stale.status_code == 409 and "уже изменили" in stale.json()["detail"]
    with sessions() as session:
        assert session.get(RequestRow, UUID(row["id"])).status == "Новый"
    fresh = client.post("/api/requests/handoff", json={"request_ids": [row["id"]], "versions": {row["id"]: 2}})
    assert fresh.status_code == 202, fresh.text
    # without versions (the row button, other callers): no check, as before
    other = create(client, "window:2")
    assert client.post("/api/requests/handoff", json={"request_ids": [other["id"]]}).status_code == 202
