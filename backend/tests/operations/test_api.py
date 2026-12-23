from datetime import datetime
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.operations.domain import Notification
from app.modules.operations.infrastructure import SqlAlchemyOperationsUnitOfWork
from app.shared.clock import shop_now
from app.shared.events import AuditEvent
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.identity import Actor
from app.shared.persistence import SqlAlchemyAuditRepository, create_schema


@pytest.fixture()
def operations_api():
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    factory = lambda: SqlAlchemyOperationsUnitOfWork(sessions)
    app.state.operations_uow_factory = factory
    actor = Actor(UUID("10000000-0000-0000-0000-000000000001"), "Сотрудник", "КБ")
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=actor,
        email="staff@example.test",
        roles=frozenset({"staff"}),
        permissions={},
    )
    app.dependency_overrides[shop_now] = lambda: datetime(2026, 9, 22, 12, 0)
    with factory() as uow:
        uow.notifications.add(Notification.create(
            recipient_email="staff@example.test",
            created_at=datetime(2026, 9, 22, 11, 0),
            kind="status",
            reference="SM-1",
            title="Ваш статус изменился",
            body="Заявка передана в закупку",
            dedupe_key="one:staff",
        ))
        uow.notifications.add(Notification.create(
            recipient_email="other@example.test",
            created_at=datetime(2026, 9, 22, 11, 0),
            kind="status",
            reference="SM-2",
            title="Чужое уведомление",
            body="Скрыто",
            dedupe_key="one:other",
        ))
        uow.commit()
    with sessions() as session:
        SqlAlchemyAuditRepository(session).add(AuditEvent(
            id=UUID("30000000-0000-0000-0000-000000000001"),
            aggregate_id=UUID("40000000-0000-0000-0000-000000000001"),
            event_type="request.created",
            actor=actor,
            occurred_at=datetime(2026, 9, 22, 10, 0),
            details={"legacy_id": "SM-1"},
        ))
        session.commit()
    yield TestClient(app), actor
    app.dependency_overrides.pop(authenticated_principal, None)
    app.dependency_overrides.pop(shop_now, None)
    del app.state.operations_uow_factory
    engine.dispose()


def test_inbox_is_scoped_to_session_and_can_mark_all_read(operations_api):
    client, _actor = operations_api
    listed = client.get("/api/notifications")
    read = client.post("/api/notifications/read", json={"ids": []})

    assert listed.status_code == 200
    assert [item["title"] for item in listed.json()["notifications"]] == ["Ваш статус изменился"]
    assert listed.json()["unread"] == 1
    assert read.json() == {"unread": 0}


def test_bell_counts_only_the_session_users_unread(operations_api):
    client, _actor = operations_api
    assert client.get("/api/notifications/unread").json() == {"unread": 1}
    client.post("/api/notifications/read", json={"ids": []})
    assert client.get("/api/notifications/unread").json() == {"unread": 0}


def _inbox(email: str):
    with app.state.operations_uow_factory() as uow:
        return uow.notifications.list_for(email, 100)


def _add_notification(email: str, key: str, *, read: bool) -> None:
    item = Notification.create(
        recipient_email=email, created_at=datetime(2026, 9, 22, 11, 30), kind="digest",
        reference="", title=f"Сводка {key}", body="…", dedupe_key=key,
    )
    with app.state.operations_uow_factory() as uow:
        uow.notifications.add(item.mark_read(datetime(2026, 9, 22, 12, 0)) if read else item)
        uow.commit()


def test_user_deletes_own_notification_and_the_bell_count_follows(operations_api):
    client, _actor = operations_api
    _add_notification("staff@example.test", "two:staff", read=True)
    own = next(item for item in _inbox("staff@example.test") if item.title == "Ваш статус изменился")

    refused = client.delete(f"/api/notifications/{own.id}")  # unread: only with the ERP window's confirmation
    assert refused.status_code == 409 and "непрочитанных: 1" in refused.json()["detail"]
    deleted = client.delete(f"/api/notifications/{own.id}", params={"confirm": "true"})

    assert deleted.status_code == 200
    assert deleted.json() == {"unread": 0}
    assert [item.title for item in _inbox("staff@example.test")] == ["Сводка two:staff"]
    assert client.get("/api/notifications/unread").json() == {"unread": 0}
    assert client.delete(f"/api/notifications/{own.id}", params={"confirm": "true"}).status_code == 404


def test_user_cannot_delete_someone_elses_notification(operations_api):
    client, _actor = operations_api
    foreign = _inbox("other@example.test")[0]

    response = client.delete(f"/api/notifications/{foreign.id}")

    assert response.status_code == 404
    assert [item.id for item in _inbox("other@example.test")] == [foreign.id]
    assert client.delete("/api/notifications/00000000-0000-0000-0000-00000000dead").status_code == 404
    assert client.delete("/api/notifications/not-a-uuid").status_code == 422


def test_delete_read_keeps_unread_and_never_touches_other_users(operations_api):
    client, _actor = operations_api
    _add_notification("staff@example.test", "two:staff", read=True)
    _add_notification("other@example.test", "two:other", read=True)

    response = client.delete("/api/notifications", params={"scope": "read"})

    assert response.json() == {"deleted": 1, "unread": 1}
    assert [item.title for item in _inbox("staff@example.test")] == ["Ваш статус изменился"]
    assert len(_inbox("other@example.test")) == 2


def test_there_is_no_delete_all(operations_api):
    """SHELL-11: «Удалить все» took the unread silently; the server has no such operation any more."""
    client, _actor = operations_api
    _add_notification("staff@example.test", "two:staff", read=True)

    assert client.delete("/api/notifications", params={"scope": "all"}).status_code == 422
    assert len(_inbox("staff@example.test")) == 2


def test_the_list_counts_the_whole_inbox_not_the_page(operations_api):
    """«Удалить прочитанные (N)» says what the server deletes: N is every read one, not those on the page of 40."""
    client, _actor = operations_api
    for n in range(45):
        _add_notification("staff@example.test", f"read-{n}:staff", read=True)
    body = client.get("/api/notifications", params={"limit": 40}).json()
    assert len(body["notifications"]) == 40
    assert (body["read"], body["unread"]) == (45, 1)


def test_delete_selected_skips_foreign_ids(operations_api):
    client, _actor = operations_api
    _add_notification("staff@example.test", "two:staff", read=True)
    _add_notification("staff@example.test", "three:staff", read=False)
    own = [item for item in _inbox("staff@example.test") if item.title != "Ваш статус изменился"]
    foreign = _inbox("other@example.test")[0]

    marked = {"id": [str(own[0].id), str(own[1].id), str(foreign.id)]}
    assert client.delete("/api/notifications", params=marked).status_code == 409  # one of them is unread
    assert len(_inbox("staff@example.test")) == 3
    response = client.delete("/api/notifications", params={**marked, "confirm": "true"})

    assert response.json() == {"deleted": 2, "unread": 1}
    assert [item.title for item in _inbox("staff@example.test")] == ["Ваш статус изменился"]
    assert [item.id for item in _inbox("other@example.test")] == [foreign.id]


def test_delete_many_needs_exactly_one_selector(operations_api):
    client, _actor = operations_api
    own = _inbox("staff@example.test")[0]
    assert client.delete("/api/notifications", params={"scope": "read", "id": str(own.id)}).status_code == 422
    assert client.delete("/api/notifications").status_code == 422
    assert client.delete("/api/notifications", params={"scope": "everything"}).status_code == 422
    assert client.delete("/api/notifications", params={"scope": "all", "id": str(own.id)}).status_code == 422
    assert client.delete("/api/notifications", params={"id": "not-a-uuid"}).status_code == 422
    assert len(_inbox("staff@example.test")) == 1


def test_audit_is_restricted_to_management_and_admin(operations_api):
    client, actor = operations_api
    forbidden = client.get("/api/operations/audit")
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=actor,
        email="admin@example.test",
        roles=frozenset({"admin"}),
        permissions={"operations": "edit"},
    )
    allowed = client.get("/api/operations/audit", params={"event_type": "request"})
    health = client.get("/api/operations/outbox")

    assert forbidden.status_code == 403
    assert allowed.status_code == 200
    assert allowed.json()["events"][0]["event_type"] == "request.created"
    assert health.json()["dead"] == 0


def _admin_sees_journal(actor):
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=actor, email="admin@example.test", roles=frozenset({"admin"}), permissions={"operations": "edit"},
    )


def _fill_journal(count: int = 7):
    """`count` events one minute apart on 9 Sep 2026 (+ the fixture's 22 Sep one); two share the same instant."""
    factory = app.state.operations_uow_factory
    people = [Actor(UUID(int=n), name, "Склад") for n, name in ((1, "Иванов"), (2, "Петров"))]
    with factory() as uow:
        repo = SqlAlchemyAuditRepository(uow.session)
        for index in range(count):
            moment = datetime(2026, 9, 9, 10, min(index, count - 2))  # the last two events share a minute
            repo.add(AuditEvent(
                id=UUID(int=1000 + index), aggregate_id=UUID(int=2000 + index),
                event_type="warehouse.moved" if index % 2 else "identity.login_succeeded",
                actor=people[index % 2], occurred_at=moment, details={"note": f"memo {index}"},
            ))
        uow.session.commit()


def test_audit_pages_never_skip_or_repeat_and_count_the_whole_filter(operations_api):
    client, actor = operations_api
    _admin_sees_journal(actor)
    _fill_journal(7)

    seen, cursor, totals = [], "", set()
    for _ in range(10):
        body = client.get("/api/operations/audit", params={"limit": 3, **({"before": cursor} if cursor else {})}).json()
        seen += [event["id"] for event in body["events"]]
        totals.add(body["total"])
        cursor = body["next_before"]
        if not cursor:
            break
    assert totals == {8}
    assert len(seen) == 8 and len(set(seen)) == 8
    first = client.get("/api/operations/audit", params={"limit": 500}).json()
    assert [event["id"] for event in first["events"]] == seen  # one total order: newest first, ties by id
    assert first["next_before"] is None
    assert {"name": "Иванов", "department": "Склад"} in first["actors"]


def test_audit_filters_period_actor_text_and_type(operations_api):
    client, actor = operations_api
    _admin_sees_journal(actor)
    _fill_journal(7)
    get = lambda **params: client.get("/api/operations/audit", params=params).json()

    assert get(date_from="2026-09-22")["total"] == 1
    assert get(date_to="2026-09-21")["total"] == 7
    assert get(date_from="2026-09-09", date_to="2026-09-09")["total"] == 7
    assert get(actor="Петров")["total"] == 3
    assert get(q="memo 4")["total"] == 1
    assert get(q="WAREHOUSE")["total"] == 3
    assert get(q="нет такого", q_event="request.created")["total"] == 1
    assert get(event_type=["warehouse.", "request"])["total"] == 4
    assert get(date_from="2026-09-09", actor="Иванов", event_type="identity.")["total"] == 4
    # an actor filter does not narrow the list of people offered by the period
    assert {item["name"] for item in get(actor="Петров")["actors"]} >= {"Иванов", "Петров"}


def test_audit_refuses_what_it_does_not_understand(operations_api):
    client, actor = operations_api
    _admin_sees_journal(actor)
    unknown = client.get("/api/operations/audit", params={"offset": 100, "search": "x"})
    assert unknown.status_code == 422 and "offset" in unknown.json()["detail"]
    assert client.get("/api/operations/audit", params={"before": "garbage"}).status_code == 422
    assert client.get("/api/operations/audit", params={"date_from": "2026-09-10", "date_to": "2026-09-01"}).status_code == 422
    assert client.get("/api/operations/audit", params={"limit": 501}).status_code == 422


def test_outbox_failures_carry_time_and_object(operations_api):
    client, actor = operations_api
    _admin_sees_journal(actor)
    from app.shared.persistence import OutboxMessageRow

    with app.state.operations_uow_factory() as uow:
        uow.session.add(OutboxMessageRow(
            id=UUID(int=77), topic="notification.requested", idempotency_key="k-77",
            created_at=datetime(2026, 9, 22, 9, 0), payload={"recipient": "a@b.c", "number": "СМ-9"},
            attempt_count=5, last_error="KeyError: 'recipient'", dead_lettered_at=datetime(2026, 9, 22, 9, 5),
        ))
        uow.session.commit()
    failure = client.get("/api/operations/outbox").json()["failures"][0]
    assert failure["reference"] == "СМ-9"  # an object reference, never the recipient's address
    assert failure["failed_at"].startswith("2026-09-22T09:05")


def test_outbox_failure_never_shows_an_address_as_the_object(operations_api):
    client, actor = operations_api
    _admin_sees_journal(actor)
    from app.shared.persistence import OutboxMessageRow

    with app.state.operations_uow_factory() as uow:
        uow.session.add(OutboxMessageRow(
            id=UUID(int=78), topic="notification.requested", idempotency_key="k-78",
            created_at=datetime(2026, 9, 22, 9, 0), payload={"recipient": "a@b.c", "email": "x@y.z", "title": "Тема"},
            attempt_count=5, last_error="boom", dead_lettered_at=datetime(2026, 9, 22, 9, 5),
        ))
        uow.session.commit()
    assert client.get("/api/operations/outbox").json()["failures"][0]["reference"] == ""


def test_audit_event_type_items_are_length_bounded(operations_api):
    client, actor = operations_api
    _admin_sees_journal(actor)
    assert client.get("/api/operations/audit", params={"event_type": "x" * 129}).status_code == 422
    assert client.get("/api/operations/audit", params={"q_event": "x" * 129}).status_code == 422


def _reader(permissions, *, role="staff"):
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(UUID("10000000-0000-0000-0000-000000000001"), "Сотрудник", "КБ"),
        email="staff@example.test", roles=frozenset({role}), permissions=permissions,
    )


def test_every_notification_leads_where_its_reader_may_go(operations_api):
    """SHELL-10 + review of #1316: the producer's place first, else the places the kind means, the first the reader may
    open; a plain message, or one whose places are all closed to him, leads nowhere (never to «Нет доступа»)."""
    from app.shared.notifications import encode_place, place
    client, _actor = operations_api
    with app.state.operations_uow_factory() as uow:
        for key, kind, reference, link in (
            ("ship-link", "ship", "PL591К.3-1", encode_place(place("intake", tab="journal", q="PL591К.3-1", shipment="s-1"))),
            ("ship-old", "ship", "591К.3 · КБ3 · PL591К.3-1", None),
            ("ship-project", "ship", "591К.3", None),
            ("ship-bare", "ship", "", None),
            ("portal", "ship", "PL1", None),
            ("ready", "ready", "REQ.26.0000001", None),
            ("leave", "leave", "Отпуск 01.10–05.10", None),
            ("security", "security", "", None),
            ("info", "info", "", None),
            ("bad", "ready", "REQ.26.0000002", "javascript:alert(1)"),
        ):
            uow.notifications.add(Notification.create(
                recipient_email="staff@example.test", created_at=datetime(2026, 9, 22, 11, 0), kind=kind,
                reference=reference, title=key, dedupe_key=key, link=link,
                body="PL1 ушла.\n\nОткрыть: портал → Отгрузка → карточка проекта." if key == "portal" else "",
            ))
        uow.commit()

    def listed():
        return {item["title"]: item for item in client.get("/api/notifications").json()["notifications"]}

    # A storekeeper: shipping warehouse and kitting.
    _reader({"shipping_goods": "edit", "fulfillment": "edit", "myrequests": "edit"})
    links = {title: item["link"] for title, item in listed().items()}
    assert links["ship-link"] == {"section": "intake", "params": {"tab": "journal", "q": "PL591К.3-1", "shipment": "s-1"},
                                  "label": "Открыть PL591К.3-1 в «Приёмке с производства»"}
    assert links["ship-old"] == {"section": "intake", "params": {"tab": "journal", "q": "PL591К.3-1"},
                                 "label": "Открыть PL591К.3-1 в «Приёмке с производства»"}
    # Without a PL the work is on the board: the screen otherwise opens the view the reader left it on.
    assert links["ship-project"] == {"section": "intake", "params": {"view": "board", "q": "591К.3"},
                                     "label": "Открыть 591К.3 в «Приёмке с производства»"}
    assert (links["ship-bare"]["section"], links["ship-bare"]["params"]) == ("intake", {"view": "board"})
    assert links["ready"] == {"section": "kitting", "params": {"q": "REQ.26.0000001"},
                              "label": "Открыть REQ.26.0000001 в «Комплектации и выдаче»"}
    assert links["leave"] == {"section": "card", "params": {"tab": "leave"}, "label": "Открыть в «Моей карточке»"}
    assert links["Ваш статус изменился"]["section"] == "myrequests"
    assert links["info"] is None and links["security"] is None  # «Сотрудники» is for the full levels only
    # A link that is not a screen address is dropped on the way in; the kind still leads.
    assert links["bad"]["section"] == "kitting"
    assert listed()["portal"]["body"] == "PL1 ушла."  # no way to a missing screen

    # An operator who filed the kit request: no kitting, no shipping — «Мои заявки», and nothing for the shipments.
    _reader({"myops": "edit", "myrequests": "edit"})
    links = {title: item["link"] for title, item in listed().items()}
    assert links["ready"] == {"section": "myrequests", "params": {}, "label": "Открыть в «Моих заявках»"}
    assert links["ship-link"] is None and links["ship-old"] is None


def test_a_section_the_link_table_does_not_know_is_not_offered():
    """A stored link to a screen outside `SECTION_NEEDS` leads nowhere — not «open to everyone» (review of #1316)."""
    from app.modules.operations.links import notification_place
    from app.shared.notifications import encode_place, place
    assert notification_place("info", "", encode_place(place("nosuchscreen", q="1"))) is None
    # …and the kind's own place still applies when there is one.
    assert notification_place("leave", "", encode_place(place("nosuchscreen")))["section"] == "card"
