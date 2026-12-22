"""RQ-09 (21.12.2026): «Заявки» stays bounded with thousands of requests — the chips are counted in SQL (with the real
procurement read port's aggregate), only the page is read in full, and the SQL chips agree with `stages.presets_of`."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, insert, update
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.procurement.application import dispatch_next_procurement_requested
from app.modules.procurement.infrastructure import ProcurementLineRow, SqlAlchemyProcurementUnitOfWork
from app.modules.requests.api import Principal, authenticated_principal, moscow_now
from app.modules.requests.application import CreateRequestsCommand, HandoffRequestsCommand, create_requests, handoff_requests
from app.modules.requests.domain import RequestDraft
from app.modules.requests.infrastructure import RequestRow, SqlAlchemyRequestRepository, SqlAlchemyUnitOfWork, create_schema
from app.modules.requests.stages import count_presets
from app.workflows.procurement_stage import ProcurementLineStageLookup
from tests.factories import Actor

NOW = datetime(2026, 12, 21, 10, 0)
BUYER = Actor(name="Петров", department="Закупки")
BULK = 5000
STAGES = ["В работе", "Жду счет", "В оплату", "В пути", "Готово", "Отменено", "Готово / Отменено", "Жду счет / В оплату"]


@pytest.fixture()
def stand():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    procurement = lambda: SqlAlchemyProcurementUnitOfWork(sessions)  # noqa: E731
    handed = create_requests(CreateRequestsCommand(creation_key="handed", actor=BUYER, now=NOW, drafts=tuple(
        RequestDraft(purpose="RND", delivery_point=None, name=f"Позиция {index}", item_type=None,
                     quantity=Decimal("10"), unit="м", quality_document=None, procurement_deadline=date(2026, 12, 28),
                     planned_date=date(2027, 1, 10)) for index in range(len(STAGES)))), SqlAlchemyUnitOfWork(sessions))
    handoff_requests(HandoffRequestsCommand(request_ids=tuple(item.id for item in handed), actor=BUYER, now=NOW),
                     SqlAlchemyUnitOfWork(sessions))
    while dispatch_next_procurement_requested(NOW, procurement()) is not None:
        pass
    with sessions() as session:
        for request, stage in zip(handed, STAGES):
            first, *rest = stage.split(" / ")
            session.execute(update(ProcurementLineRow).where(ProcurementLineRow.source_request_id == request.id)
                            .values(status=first))
            for status in rest:  # a second line of the request (as a split leaves)
                row = session.query(ProcurementLineRow).filter_by(source_request_id=request.id).first()
                values = {column.name: getattr(row, column.name) for column in ProcurementLineRow.__table__.columns}
                session.execute(insert(ProcurementLineRow).values(**{
                    **values, "id": uuid4(), "source_event_id": uuid4(), "status": status, "legacy_id": f"X-{uuid4().hex[:8]}",
                    "source_idempotency_key": f"procurement:{row.id}:split-qty:v1"}))
        session.execute(insert(RequestRow), [{
            "id": uuid4(), "legacy_id": f"SM-BULK-{index:05d}", "creation_key": "bulk", "creation_index": index,
            "creation_fingerprint": "f", "designation": f"RND.{index:03d}", "status": "Новый", "version": 1,
            "created_at": NOW - timedelta(minutes=index), "actor_id": BUYER.id, "actor_name": BUYER.name,
            "actor_department": BUYER.department, "task_type": "Закупка", "priority": "Срочно", "purpose": "RND",
            "delivery_point": "Москва", "name": f"Оптом {index}", "item_type": "Комплектующие", "category": "Общепром",
            "quantity": Decimal("1"), "unit": "шт", "quality_document": "Нет", "procurement_deadline": date(2026, 12, 28),
            "planned_date": date(2027, 1, 10),
        } for index in range(BULK)])
        session.commit()
    app.state.uow_factory = lambda: SqlAlchemyUnitOfWork(sessions)
    app.state.procurement_stage_lookup = ProcurementLineStageLookup(procurement)
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=BUYER, email="b@example.test", roles=frozenset({"buyer"}),
        permissions={"requests": "edit", "procurement": "edit", "myrequests": "edit", "newrequest": "edit"})
    app.dependency_overrides[moscow_now] = lambda: NOW
    yield engine, sessions, handed
    app.dependency_overrides.pop(authenticated_principal, None)
    app.dependency_overrides.pop(moscow_now, None)
    del app.state.uow_factory, app.state.procurement_stage_lookup
    engine.dispose()


def test_sql_chips_agree_with_the_stage_rules(stand):
    engine, sessions, handed = stand
    lookup = ProcurementLineStageLookup(lambda: SqlAlchemyProcurementUnitOfWork(sessions))
    stages = lookup.stages_for([item.id for item in handed])
    expected = count_presets([("В работе", stages.get(item.id)) for item in handed])
    expected["new"] = BULK
    with sessions() as session:
        _ids, _total, counts, everything = SqlAlchemyRequestRepository(session).list_page(
            "", "", 10, 0, lookup.stage_aggregate())
    assert counts == expected and everything == BULK + len(STAGES)
    assert counts == {"new": BULK, "in_work": 5, "awaiting_invoice": 2, "to_pay": 2, "done": 2, "cancelled": 1}


@pytest.mark.parametrize("preset", ["", "new", "in_work", "done"])
def test_a_page_of_5000_requests_costs_a_fixed_number_of_statements_and_reads_only_the_page(stand, monkeypatch, preset):
    engine, _sessions, _handed = stand
    statements, widths = [], {}

    def spy(name, original):
        def wrapped(self, ids, *args, **kwargs):
            widths[name] = max(widths.get(name, 0), len(list(ids)))
            return original(self, ids, *args, **kwargs)
        return wrapped

    for owner, name in ((SqlAlchemyRequestRepository, "by_ids"),
                        (SqlAlchemyRequestRepository, "pending_procurement_transfers"),
                        (ProcurementLineStageLookup, "details_for"), (ProcurementLineStageLookup, "covers_for")):
        monkeypatch.setattr(owner, name, spy(name, getattr(owner, name)))
    def count(_connection, _cursor, statement, *_rest):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", count)
    try:
        response = TestClient(app).get("/api/requests", params={"preset": preset, "limit": 100})
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["requests"]) <= 100 and body["all"] == BULK + len(STAGES)
    assert all(width <= 100 for width in widths.values()), widths
    # page ids with the chip totals (one statement, the line aggregate evaluated once) + page rows + stage/purchase
    # columns of the page + lines and queue of «В работе» on the page
    assert len(statements) <= 6, statements
    assert sum("GROUP BY procurement_lines.source_request_id" in sql for sql in statements) == 1
    assert not any("procurement_lines" in sql and "GROUP BY" not in sql and "IN (" not in sql for sql in statements)



def test_a_page_of_withdrawn_requests_adds_one_statement_for_their_reasons(stand, monkeypatch):
    """L21: the reasons of the page's withdrawn requests come in one statement (`withdrawal_reasons`), so the cap is 7:
    the 6 above + 1 — and it does not grow with the number of withdrawn rows."""
    from app.shared.persistence import AuditEventRow

    engine, sessions, _handed = stand
    with sessions() as session:
        ids = [row.id for row in session.query(RequestRow).filter(RequestRow.creation_key == "bulk")
               .order_by(RequestRow.creation_index).limit(150)]
        session.execute(update(RequestRow).where(RequestRow.id.in_(ids)).values(status="Отменено"))
        session.execute(insert(AuditEventRow), [{
            "id": uuid4(), "aggregate_id": item, "event_type": "requests.request_withdrawn", "actor_id": BUYER.id,
            "actor_name": BUYER.name, "actor_department": BUYER.department, "occurred_at": NOW,
            "details": {"legacy_id": "x", "reason": f"Причина {index}"},
        } for index, item in enumerate(ids)])
        session.commit()
    statements = []

    def count(_connection, _cursor, statement, *_rest):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", count)
    try:
        response = TestClient(app).get("/api/requests", params={"preset": "cancelled", "limit": 100})
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["requests"]) == 100 and all(item.get("withdraw_reason", "").startswith("Причина")
                                                for item in body["requests"] if item["status"] == "Отменено")
    assert len(statements) <= 7, statements
    assert sum("audit_events" in sql for sql in statements) == 1
