"""«Принято» in the stock list (owner 10.12.2026: «на складе нет даты приёмки»): the list carries the day each lot was
accepted — the very day the label prints as «поступило» — read for the whole list in one statement; a lot carried over
from the old system has no acceptance day (its only event is the transfer), a lot without any arrival event has none."""

from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import event, select

from app.modules.warehouse.labels_application import _day, lot_label_data
from app.modules.warehouse.infrastructure import LOT_ARRIVAL_EVENTS, SqlAlchemyWarehouseUnitOfWork
from app.shared.persistence import AuditEventRow
from tests.evidence_guards import evidence_unlocked
from tests.warehouse.test_receipts import _accept, _receipt, stand  # noqa: F401  (the `stand` fixture)


def _three_lots(client, sessions):
    """A normal lot, a lot carried over from the old system and a lot without any arrival event."""
    receipt = _receipt(client)["id"]
    ids = [_accept(client, receipt, labels=0, article=f"CON-00{n}").json()["lot"]["id"] for n in (1, 2, 3)]
    with sessions() as session:
        events = {row.aggregate_id: row for row in session.scalars(
            select(AuditEventRow).where(AuditEventRow.event_type.in_(LOT_ARRIVAL_EVENTS)))}
        by_id = {str(key): row for key, row in events.items()}
        with evidence_unlocked(session, "audit_events"):
            by_id[ids[0]].occurred_at = datetime(2026, 9, 14, 1, 30)  # 01:30 shop time
            by_id[ids[1]].event_type = "warehouse.legacy_imported"
            session.delete(by_id[ids[2]])
        session.commit()
    return ids


def _listed(client, **params):
    answer = client.get("/api/stock", params={"zero": True, **params})
    assert answer.status_code == 200, answer.text
    return {row["id"]: row for row in answer.json()["lots"]}


def test_the_list_gives_the_day_the_label_prints_and_nothing_for_old_or_unknown_lots(stand):
    client, sessions = stand
    normal, old, unknown = _three_lots(client, sessions)
    rows = _listed(client)
    assert (rows[normal]["received_on"], rows[normal]["received_legacy"]) == ("2026-09-14", False)
    assert (rows[old]["received_on"], rows[old]["received_legacy"]) == (None, True)  # «принято до переноса в ERP»
    assert (rows[unknown]["received_on"], rows[unknown]["received_legacy"]) == (None, False)
    # The label of the lot says the same day (one rule, the same function behind both).
    label = lot_label_data(SqlAlchemyWarehouseUnitOfWork(sessions), UUID(normal))
    assert label.received_on == date.fromisoformat(rows[normal]["received_on"])


def test_a_moment_after_the_shop_midnight_is_the_shop_day():
    assert _day(datetime(2026, 9, 13, 22, 30, tzinfo=UTC)) == date(2026, 9, 14)  # 00:30 shop time (Berlin, summer UTC+2), 14th
    assert _day(datetime(2026, 9, 14, 1, 30)) == date(2026, 9, 14)  # SQLite: already shop wall time


def test_the_whole_list_reads_the_arrivals_in_one_statement(stand):
    client, sessions = stand
    _three_lots(client, sessions)
    receipt = _receipt(client)["id"]
    for n in range(4, 10):
        assert _accept(client, receipt, labels=0, article=f"CON-00{n}").status_code == 200
    statements: list[str] = []
    engine = sessions.kw["bind"]

    def record(_connection, _cursor, statement, *_args):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        assert len(_listed(client)) == 9
    finally:
        event.remove(engine, "before_cursor_execute", record)
    arrivals = [text for text in statements if "audit_events" in text and "event_type" in text]
    assert len(arrivals) == 1, arrivals


def test_the_list_sorts_by_the_day_of_acceptance_empty_first(stand):
    client, sessions = stand
    normal, old, unknown = _three_lots(client, sessions)
    later = _accept(client, _receipt(client)["id"], labels=0, article="CON-009").json()["lot"]["id"]
    with sessions() as session:
        row = session.scalars(select(AuditEventRow).where(AuditEventRow.aggregate_id == UUID(later),
                                                          AuditEventRow.event_type.in_(LOT_ARRIVAL_EVENTS))).one()
        with evidence_unlocked(session, "audit_events"):
            row.occurred_at = datetime(2026, 10, 2, 9, 0)
        session.commit()
    ordered = [row["id"] for row in client.get("/api/stock", params={"zero": True, "sort": "received_on"}).json()["lots"]]
    assert ordered[-2:] == [normal, later] and set(ordered[:2]) == {old, unknown}
    descending = [row["id"] for row in client.get(
        "/api/stock", params={"zero": True, "sort": "received_on", "desc": True}).json()["lots"]]
    assert descending[:2] == [later, normal]


# --- fix round of #1373 -------------------------------------------------------------------------------------------


def _arrival_statements(statements):
    return [text for text in statements if "audit_events" in text and "event_type" in text and "aggregate_id" in text]


def _recorded(sessions):
    statements: list[str] = []
    engine = sessions.kw["bind"]

    def record(_connection, _cursor, statement, *_args):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    return statements, lambda: event.remove(engine, "before_cursor_execute", record)


def test_a_sorted_list_reads_the_arrivals_once_with_a_cursor_and_with_grouping_too(stand):
    client, sessions = stand
    _three_lots(client, sessions)
    for params in (
        {"sort": "received_on"}, {"sort": "received_on", "desc": True},
        {"sort": "received_on", "limit": 2}, {"sort": "received_on", "group": "place"},
        {"sort": "received_on", "limit": 1, "group": "type", "desc": True},
    ):
        statements, stop = _recorded(sessions)
        try:
            answer = client.get("/api/stock", params={"zero": True, **params})
            assert answer.status_code == 200, answer.text
        finally:
            stop()
        assert len(_arrival_statements(statements)) == 1, (params, _arrival_statements(statements))
    # and the page still carries the days
    rows = client.get("/api/stock", params={"zero": True, "sort": "received_on", "limit": 3}).json()["lots"]
    assert {row["received_on"] for row in rows} <= {None, "2026-09-14"}


def test_the_repository_reads_a_list_longer_than_500_lots_in_one_statement(stand):
    client, sessions = stand
    from app.modules.warehouse.infrastructure import SqlAlchemyWarehouseRepository
    ids = [uuid4() for _ in range(620)]
    with sessions() as session:
        for index, lot_id in enumerate(ids):
            session.add(AuditEventRow(
                id=uuid4(), aggregate_id=lot_id,
                event_type="warehouse.legacy_imported" if index % 5 == 0 else "warehouse.received",
                actor_id=uuid4(), actor_name="t", actor_department="t",
                occurred_at=datetime(2026, 9, 14, 10, 0) + timedelta(minutes=index), details={},
            ))
        session.commit()
    statements, stop = _recorded(sessions)
    try:
        with sessions() as session:
            found = SqlAlchemyWarehouseRepository(session).arrivals(ids)
    finally:
        stop()
    assert len(_arrival_statements(statements)) == 1
    assert len(found) == 620
    assert found[ids[0]][1] == "warehouse.legacy_imported" and found[ids[1]][1] == "warehouse.received"
    # a short list names its lots: one statement as well, and only theirs come back
    with sessions() as session:
        assert set(SqlAlchemyWarehouseRepository(session).arrivals(ids[:3])) == set(ids[:3])


def _walk(client, desc, limit):
    seen, after = [], None
    for _ in range(40):
        params = {"zero": True, "sort": "received_on", "desc": desc, "limit": limit}
        if after:
            params["after"] = after
        page = client.get("/api/stock", params=params).json()
        seen += [row["id"] for row in page["lots"]]
        after = page["next_cursor"]
        if not after:
            return seen
    raise AssertionError("the cursor never ends")


def test_a_cursor_walk_in_both_directions_gives_every_lot_exactly_once(stand):
    client, sessions = stand
    receipt = _receipt(client)["id"]
    ids = [_accept(client, receipt, labels=0, article=f"CON-1{n:02d}").json()["lot"]["id"] for n in range(8)]
    days = [datetime(2026, 9, 14, 8), datetime(2026, 9, 14, 17), datetime(2026, 9, 14, 23), datetime(2026, 10, 1, 9),
            datetime(2026, 8, 30, 9)]  # three lots on one day, two others; the rest: old / without an event
    with sessions() as session:
        rows = {str(row.aggregate_id): row for row in session.scalars(
            select(AuditEventRow).where(AuditEventRow.event_type.in_(LOT_ARRIVAL_EVENTS)))}
        with evidence_unlocked(session, "audit_events"):
            for lot_id, when in zip(ids[:5], days):
                rows[lot_id].occurred_at = when
            rows[ids[5]].event_type = "warehouse.legacy_imported"
            session.delete(rows[ids[6]])
            session.delete(rows[ids[7]])
        session.commit()
    for desc in (False, True):
        for limit in (1, 2, 3, 8):
            seen = _walk(client, desc, limit)
            assert sorted(seen) == sorted(ids) and len(seen) == len(set(seen)) == 8, (desc, limit, seen)
        whole = [row["id"] for row in client.get(
            "/api/stock", params={"zero": True, "sort": "received_on", "desc": desc}).json()["lots"]]
        assert _walk(client, desc, 3) == whole  # the pages continue the whole order


def test_the_acceptance_answer_carries_the_day_like_the_list(stand):
    client, _sessions = stand
    receipt = _receipt(client)["id"]
    acceptance = str(uuid4())
    accepted = _accept(client, receipt, labels=0, article="CON-201", acceptance_id=acceptance).json()["lot"]
    assert (accepted["received_on"], accepted["received_legacy"]) == ("2026-10-23", False)
    assert _listed(client)[accepted["id"]]["received_on"] == accepted["received_on"]
    again = client.get(f"/api/stock/receipts/{receipt}/acceptances/{acceptance}")
    assert again.status_code == 200 and again.json()["lot"]["received_on"] == "2026-10-23"


def test_the_label_day_is_the_same_for_normal_old_moved_and_returned_lots(stand):
    client, sessions = stand
    receipt = _receipt(client)["id"]
    normal, old, moved, returned = [_accept(client, receipt, labels=0, article=f"CON-3{n:02d}").json()["lot"]
                                    for n in range(4)]
    with sessions() as session:
        rows = {str(row.aggregate_id): row for row in session.scalars(
            select(AuditEventRow).where(AuditEventRow.event_type.in_(LOT_ARRIVAL_EVENTS)))}
        with evidence_unlocked(session, "audit_events"):
            for lot in (normal, moved, returned):
                rows[lot["id"]].occurred_at = datetime(2026, 9, 14, 1, 30)
            rows[old["id"]].event_type = "warehouse.legacy_imported"
            rows[old["id"]].occurred_at = datetime(2026, 10, 5, 12, 0)
        session.commit()
    assert client.post(f"/api/stock/batches/{moved['id']}/move",
                       json={"version": moved["version"], "storage_location": "9Z9"}).status_code == 200
    written = client.post(f"/api/stock/batches/{returned['id']}/writeoff", json={
        "version": returned["version"], "quantity": "2", "purpose": "591К.3", "reason": "Выдача"})
    assert written.status_code == 200, written.text
    back = client.post(f"/api/stock/batches/{returned['id']}/return", json={
        "version": written.json()["lot"]["version"], "quantity": "1", "source": "591К.3", "reason": "Возврат"})
    assert back.status_code == 200, back.text

    def label(lot_id):
        return lot_label_data(SqlAlchemyWarehouseUnitOfWork(sessions), UUID(lot_id)).received_on

    # What the label printed before this change: the first arrival event, the transfer day for an old lot.
    assert label(normal["id"]) == label(moved["id"]) == label(returned["id"]) == date(2026, 9, 14)
    assert label(old["id"]) == date(2026, 10, 5)
    rows = _listed(client)
    assert [rows[lot["id"]]["received_on"] for lot in (normal, moved, returned)] == ["2026-09-14"] * 3
    assert (rows[old["id"]]["received_on"], rows[old["id"]]["received_legacy"]) == (None, True)
