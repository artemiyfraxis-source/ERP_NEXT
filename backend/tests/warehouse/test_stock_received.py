"""«Принято» in the stock list (owner 10.12.2026: «на складе нет даты приёмки»): the list carries the day each lot was
accepted — the very day the label prints as «поступило» — read for the whole list in one statement; a lot carried over
from the old system has no acceptance day (its only event is the transfer), a lot without any arrival event has none."""

from datetime import UTC, date, datetime
from uuid import UUID

from sqlalchemy import event, select

from app.modules.warehouse.labels_application import _day, lot_label_data
from app.modules.warehouse.infrastructure import LOT_ARRIVAL_EVENTS, SqlAlchemyWarehouseUnitOfWork
from app.shared.persistence import AuditEventRow
from tests.warehouse.test_receipts import _accept, _receipt, stand  # noqa: F401  (the `stand` fixture)


def _three_lots(client, sessions):
    """A normal lot, a lot carried over from the old system and a lot without any arrival event."""
    receipt = _receipt(client)["id"]
    ids = [_accept(client, receipt, labels=0, article=f"CON-00{n}").json()["lot"]["id"] for n in (1, 2, 3)]
    with sessions() as session:
        events = {row.aggregate_id: row for row in session.scalars(
            select(AuditEventRow).where(AuditEventRow.event_type.in_(LOT_ARRIVAL_EVENTS)))}
        by_id = {str(key): row for key, row in events.items()}
        by_id[ids[0]].occurred_at = datetime(2026, 9, 14, 1, 30)  # 01:30 Moscow time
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


def test_a_moment_after_the_utc_midnight_is_the_moscow_day():
    assert _day(datetime(2026, 9, 13, 22, 30, tzinfo=UTC)) == date(2026, 9, 14)  # 01:30 Moscow, 14th
    assert _day(datetime(2026, 9, 14, 1, 30)) == date(2026, 9, 14)  # SQLite: already Moscow wall time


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
        row.occurred_at = datetime(2026, 10, 2, 9, 0)
        session.commit()
    ordered = [row["id"] for row in client.get("/api/stock", params={"zero": True, "sort": "received_on"}).json()["lots"]]
    assert ordered[-2:] == [normal, later] and set(ordered[:2]) == {old, unknown}
    descending = [row["id"] for row in client.get(
        "/api/stock", params={"zero": True, "sort": "received_on", "desc": True}).json()["lots"]]
    assert descending[:2] == [later, normal]
