"""Label reprints are visible as reprints whichever screen printed them (owner 10.12.2026): the ordinal is counted from the
lot's print JOBS, every print is journaled with who and from where, and the lot's history shows prints that were made
before they were journaled."""

import threading
from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.main import app
from app.modules.procurement.infrastructure import SqlAlchemyProcurementUnitOfWork
from app.modules.purchasing.infrastructure import SqlAlchemyPurchasingUnitOfWork
from app.modules.receiving.infrastructure import SqlAlchemyReceivingUnitOfWork
from app.modules.warehouse.infrastructure import SqlAlchemyWarehouseUnitOfWork
from app.modules.warehouse.label_jobs import LabelJobRow
from app.shared.clock import shop_now
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import AuditEventRow, create_schema
from tests.evidence_guards import evidence_unlocked
from tests.factories import Actor
from tests.warehouse.test_receipts import NOW, _STATE, _accept, _receipt, stand  # noqa: F401  (the `stand` fixture)


def _lot(client) -> str:
    return _accept(client, _receipt(client)["id"], labels=0).json()["lot"]["id"]


def _print(client, lot_id, *, key=True, **fields):
    body = {"copies": 8, **({"idempotency_key": str(uuid4())} if key else {}), **fields}
    return client.post(f"/api/stock/batches/{lot_id}/label", json=body)


def _events(sessions):
    with sessions() as session:
        events = session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == "warehouse.lot_label_requested")
                               ).all()
    return sorted(events, key=lambda event: event.details["ordinal"])


def _history(client, grn):
    return [row["event"] for row in client.get("/api/stock/journal", params={"q": grn}).json()["rows"]
            if row["kind"] == "Этикетки"]


def test_the_ordinal_counts_jobs_made_anywhere_and_every_print_is_journaled(stand):
    client, sessions = stand
    lot_id = _lot(client)
    assert client.get(f"/api/stock/batches/{lot_id}/label/prints").json() == {"prints": 0}
    first = _print(client, lot_id, source="delivery")  # a keyed print from «Поставка»
    second = _print(client, lot_id, key=False, source="lot_card")  # no key at all: still a print, still a repeat
    third = _print(client, lot_id, source="printer", repeat=True)
    assert [answer.status_code for answer in (first, second, third)] == [200, 200, 200]
    assert client.get(f"/api/stock/batches/{lot_id}/label/prints").json() == {"prints": 3}
    events = _events(sessions)
    assert [(event.details["repeat"], event.details["ordinal"], event.details["source"]) for event in events] == [
        (False, 1, "delivery"), (True, 2, "lot_card"), (True, 3, "printer")]
    assert {event.details["by"] for event in events} == {"Кладовщик"}
    with sessions() as session:
        assert len(session.scalars(select(LabelJobRow)).all()) == 3


def test_a_job_queued_by_the_accept_is_journaled_and_counts_as_the_first_print(stand):
    client, sessions = stand
    lot_id = _accept(client, _receipt(client)["id"], labels=3).json()["lot"]["id"]
    with sessions() as session:
        assert len(session.scalars(select(LabelJobRow)).all()) == 1
    assert [(event.details["ordinal"], event.details["source"]) for event in _events(sessions)] == [(1, "delivery")]
    assert client.get(f"/api/stock/batches/{lot_id}/label/prints").json() == {"prints": 1}
    _print(client, lot_id, source="lot_card")
    assert [(event.details["repeat"], event.details["ordinal"]) for event in _events(sessions)] == [(False, 1), (True, 2)]


def test_a_finished_goods_act_label_never_makes_a_stock_lot_a_repeat(stand):
    client, sessions = stand
    lot_id = _lot(client)
    _print(client, lot_id, source="delivery")
    with sessions() as session:  # an act label: a `kind="lot"` job whose `lot_id` is the act's id, not a stock lot
        job = session.scalars(select(LabelJobRow)).one()
        act = {column.name: getattr(job, column.name) for column in LabelJobRow.__table__.columns}
        session.add(LabelJobRow(**{**act, "id": uuid4(), "lot_id": uuid4()}))
        session.commit()
    assert client.get(f"/api/stock/batches/{lot_id}/label/prints").json() == {"prints": 1}
    _print(client, lot_id, source="lot_card")
    assert [(event.details["repeat"], event.details["ordinal"]) for event in _events(sessions)] == [(False, 1), (True, 2)]


def test_a_retry_with_the_same_key_is_the_same_job_on_every_path(stand):
    client, sessions = stand
    lot_id = _lot(client)
    for source in ("delivery", "lot_card", "printer", "receipt"):
        key = str(uuid4())
        one = client.post(f"/api/stock/batches/{lot_id}/label", json={"copies": 2, "idempotency_key": key, "source": source})
        two = client.post(f"/api/stock/batches/{lot_id}/label", json={"copies": 2, "idempotency_key": key, "source": source})
        assert one.status_code == two.status_code == 200
        assert one.json()["job_id"] == two.json()["job_id"]
    with sessions() as session:
        assert len(session.scalars(select(LabelJobRow)).all()) == 4
    assert len(_events(sessions)) == 4


def test_the_history_line_says_how_many_who_and_from_where(stand):
    client, sessions = stand
    lot_id = _lot(client)
    _print(client, lot_id, source="delivery")
    _print(client, lot_id, source="printer", repeat=True)
    grn = client.get("/api/stock/journal").json()["rows"][0]["lot"].split(" / ")[0]
    assert sorted(_history(client, grn)) == [
        "Этикетки напечатаны повторно: 8 шт · 2-й раз · Кладовщик · принтер",
        "Этикетки напечатаны: 8 шт · Кладовщик · Поставка"]


def test_old_jobs_without_a_journal_record_show_in_the_lot_history_read_only(stand):
    client, sessions = stand
    lot_id = _accept(client, _receipt(client)["id"], labels=3).json()["lot"]["id"]
    with sessions() as session:  # a job of before every print was journaled: its record is gone, and it is older
        with evidence_unlocked(session, "audit_events"):
            session.execute(AuditEventRow.__table__.delete().where(AuditEventRow.event_type == "warehouse.lot_label_requested"))
        job = session.scalars(select(LabelJobRow)).one()
        job.created_at = NOW - timedelta(days=1)
        session.commit()
    _print(client, lot_id, source="lot_card")
    rows = client.get(f"/api/stock/batches/{lot_id}/label/history").json()["rows"]
    assert [row["event"] for row in rows] == ["Этикетки напечатаны: 3 шт · Кладовщик"]
    assert rows[0]["kind"] == "Этикетки" and rows[0]["who"] == "Кладовщик"
    assert len(_events(sessions)) == 1  # nothing was written back for the old job


def test_the_general_journal_never_reads_the_print_queue_and_a_lot_history_reads_one_lot(stand):
    from sqlalchemy import event

    client, sessions = stand
    lot_id = _lot(client)
    _print(client, lot_id, source="delivery")
    statements: list[str] = []
    engine = sessions.kw["bind"]

    def record(_connection, _cursor, statement, *_args):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        assert client.get("/api/stock/journal").status_code == 200
        assert client.get("/api/stock/journal", params={"q": "PPM"}).status_code == 200
        assert not [text for text in statements if "warehouse_label_jobs" in text]
        statements.clear()
        assert client.get(f"/api/stock/batches/{lot_id}/label/history").status_code == 200
        assert len(statements) <= 6 and all("warehouse_label_jobs" in text or "warehouse_lots" in text
                                            or "audit_events" in text for text in statements)
    finally:
        event.remove(engine, "before_cursor_execute", record)


def test_two_parallel_prints_get_different_ordinals(tmp_path):
    engine = create_engine(f"sqlite+pysqlite:///{(tmp_path / 'stand.db').as_posix()}",
                           connect_args={"check_same_thread": False, "timeout": 20})
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    saved = {name: getattr(app.state, name) for name in _STATE if hasattr(app.state, name)}
    app.state.warehouse_uow_factory = lambda: SqlAlchemyWarehouseUnitOfWork(sessions)
    app.state.receiving_uow_factory = lambda: SqlAlchemyReceivingUnitOfWork(sessions)
    app.state.procurement_uow_factory = lambda: SqlAlchemyProcurementUnitOfWork(sessions)
    app.state.purchasing_uow_factory = lambda: SqlAlchemyPurchasingUnitOfWork(sessions)
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(name="Кладовщик", department="Склад"), email="warehouse@example.test",
        roles=frozenset({"receiver"}), permissions={"warehouse": "edit", "scan": "edit"})
    app.dependency_overrides[shop_now] = lambda: NOW
    try:
        client = TestClient(app)
        lot_id = _lot(client)
        start, answers = threading.Barrier(2), []

        def press(source):
            start.wait()
            # a busy database may refuse one of the two at the same instant; the press is simply made again
            for _ in range(6):
                answer = client.post(f"/api/stock/batches/{lot_id}/label",
                                     json={"copies": 4, "idempotency_key": str(uuid4()), "source": source})
                if answer.status_code == 200:
                    answers.append(answer)
                    return

        threads = [threading.Thread(target=press, args=(source,)) for source in ("delivery", "lot_card")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert len(answers) == 2
        with sessions() as session:
            events = session.scalars(select(AuditEventRow).where(
                AuditEventRow.event_type == "warehouse.lot_label_requested")).all()
        assert sorted(event.details["ordinal"] for event in events) == [1, 2]
        assert sorted(event.details["repeat"] for event in events) == [False, True]
    finally:
        app.dependency_overrides.pop(authenticated_principal, None)
        app.dependency_overrides.pop(shop_now, None)
        for name in _STATE:
            if name in saved:
                setattr(app.state, name, saved[name])
            elif hasattr(app.state, name):
                delattr(app.state, name)
        engine.dispose()


@pytest.mark.parametrize(("permissions", "status"), [
    ({"warehouse": "edit"}, 200), ({"fulfillment": "edit"}, 200),
    ({"warehouse": "view", "fulfillment": "view"}, 403), ({"handout": "edit", "receiving": "edit"}, 403)])
def test_the_lot_label_is_printed_by_the_storekeeper_and_by_the_kit_picker_only(stand, permissions, status):
    client, sessions = stand
    lot_id = _lot(client)
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(name="Комплектовщик", department="Склад"), email="picker@example.test",
        roles=frozenset(), permissions=permissions)
    assert _print(client, lot_id).status_code == status
    with sessions() as session:
        assert len(session.scalars(select(LabelJobRow)).all()) == (1 if status == 200 else 0)
    assert [event.details["by"] for event in _events(sessions)] == (["Комплектовщик"] if status == 200 else [])


def test_the_lot_label_route_refuses_an_unknown_caller_and_a_non_integer_count(stand):
    client, sessions = stand
    lot_id = _lot(client)
    for copies in ("abc", 1.5, None):
        assert _print(client, lot_id, copies=copies).status_code == 422
    app.dependency_overrides.pop(authenticated_principal)
    assert _print(client, lot_id).status_code == 401
    with sessions() as session:
        assert session.scalars(select(LabelJobRow)).all() == []


def test_a_lot_with_nothing_left_still_gets_its_label(stand):
    from app.modules.warehouse.infrastructure import StockLotRow

    client, sessions = stand
    lot_id = _lot(client)
    with sessions() as session:
        lot = session.scalars(select(StockLotRow)).one()
        lot.written_off, lot.reserved = lot.inbound, 0  # остаток 0
        session.commit()
    answer = _print(client, lot_id)
    assert answer.status_code == 200 and answer.json()["status"] == "queued"
