"""«Получил» (owner 08.12.2026, migration 0249): every handout — the whole kit, «Выдать выбранные», «Выдать набранное», a
portion «выдать на N шт», a «Довыдача» — is its own record with the receiver, written in the issue's transaction under
the issue's version check; a missing or blank receiver is a 422 and nothing moves."""

from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.orm.exc import StaleDataError
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.fulfillment.application import (
    BindLotCommand,
    CreateFulfillmentCommand,
    IssuePortionCommand,
    bind_lot,
    create_fulfillment,
    issue_portion,
)
from app.modules.fulfillment.domain import (
    FulfillmentLine,
    FulfillmentRequest,
    FulfillmentValidationError,
    HandoutKind,
    LotSnapshot,
    Receiver,
)
from app.modules.fulfillment.infrastructure import FulfillmentHandoutRow, SqlAlchemyFulfillmentUnitOfWork
from app.modules.warehouse.domain import StockLot
from app.modules.warehouse.infrastructure import WriteOffEntryRow
from app.shared.clock import moscow_now
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import create_schema
from tests.factories import Actor

NOW = datetime(2026, 12, 8, 10, 0)
ACTOR = Actor(name="Кладовщик", department="Склад")
PROJECT = "715К.3"
STAFF = "5a0f2b8e-1c3d-4e5f-8a9b-0c1d2e3f4a5b"


def _principal() -> Principal:
    return Principal(
        actor=ACTOR, email="receiver@example.test", roles=frozenset({"receiver"}),
        permissions={"fulfillment": "edit", "handout": "edit"},
    )


@pytest.fixture()
def shop():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    factory = lambda: SqlAlchemyFulfillmentUnitOfWork(sessions)  # noqa: E731
    app.state.fulfillment_uow_factory = factory
    app.dependency_overrides[authenticated_principal] = _principal
    app.dependency_overrides[moscow_now] = lambda: NOW
    lots = {
        name: StockLot.create(
            warehouse="ЦАР", grn=grn, package="", name=name, item_type="Комплектующие", purpose="Склад", unit="шт",
            quantity=Decimal("40"), storage_location="1F4", source_receiving_ids=(f"r-{grn}",),
        )
        for name, grn in (("Разъём", "FRX.26.0000001"), ("Клемма", "FRX.26.0000002"))
    }
    with factory() as uow:
        for lot in lots.values():
            uow.warehouse.add(lot)
        uow.commit()
    yield TestClient(app), lots, factory
    app.dependency_overrides.pop(authenticated_principal, None)
    app.dependency_overrides.pop(moscow_now, None)
    del app.state.fulfillment_uow_factory
    engine.dispose()


def _kit(client, lots, kb: str, picks: dict[str, str], waiting: dict[str, str] | None = None) -> dict:
    """A manual request of the project's КБ: `picks` bound to their lot, `waiting` lines without one."""
    lines = [
        {"article": f"КД-{name}", "name": name, "unit": "шт", "requirement": quantity}
        for name, quantity in {**picks, **(waiting or {})}.items()
    ]
    created = client.post(
        "/api/issues", headers={"Idempotency-Key": str(uuid4())},
        json={"purpose": f"{PROJECT} · {kb} · Жгут", "deadline": "2026-12-20", "lines": lines},
    )
    assert created.status_code == 200, created.text
    request = created.json()["request"]
    for line in list(request["lines"]):
        if line["name"] in picks:
            request = _bind(client, request, line["id"], lots[line["name"]])
    return request


def _bind(client, request: dict, line_id: str, lot) -> dict:
    bound = client.post(
        f"/api/issues/{request['id']}/lines/{line_id}/bind", json={"version": request["version"], "lot_id": str(lot.id)},
    )
    assert bound.status_code == 200, bound.text
    return bound.json()["request"]


def _ready(client, request: dict) -> dict:
    sent = client.post(f"/api/issues/{request['id']}/ready", json={"version": request["version"], "handout_location": "1B3"})
    assert sent.status_code == 200, sent.text
    return sent.json()["request"]


def _portion_kit(factory, lots, kb: int = 4):
    request = create_fulfillment(CreateFulfillmentCommand(
        idempotency_key=str(uuid4()), purpose=f"{PROJECT} · КБ9 · Жгут", deadline=date(2026, 12, 20),
        lines=(FulfillmentLine.create(article="КД-Клемма", name="Клемма", unit="шт", requirement=Decimal("12")),),
        actor=ACTOR, now=NOW, kb_quantity=kb,
    ), factory())
    return bind_lot(BindLotCommand(
        request_id=request.id, expected_version=request.version, line_id=request.lines[0].id,
        lot_id=lots["Клемма"].id, actor=ACTOR, now=NOW,
    ), factory())


def _rows(factory) -> list[tuple]:
    with factory() as uow:
        return [
            (str(row.request_id), row.seq, row.kind, row.pieces, row.receiver_name,
             str(row.receiver_staff_id) if row.receiver_staff_id else None)
            for row in uow.session.scalars(
                select(FulfillmentHandoutRow).order_by(FulfillmentHandoutRow.request_id, FulfillmentHandoutRow.seq)
            )
        ]


def _writeoffs(factory) -> int:
    with factory() as uow:
        return uow.session.scalar(select(func.count()).select_from(WriteOffEntryRow))


def _listed(client, request_id: str) -> dict:
    return next(item for item in client.get("/api/issues").json()["requests"] if item["id"] == request_id)


def test_a_whole_issue_records_the_receiver_and_the_list_returns_it(shop):
    client, lots, factory = shop
    kit = _ready(client, _kit(client, lots, "КБ1", {"Разъём": "2"}))
    assert kit["handouts"] == []

    issued = client.post(f"/api/issues/{kit['id']}/issue", json={
        "version": kit["version"], "received_by": {"staff_id": STAFF, "name": "  Иванов   Иван "},
    })

    assert issued.status_code == 200, issued.text
    handout = {
        "seq": 1, "kind": "whole", "pieces": None, "issued_at": NOW.isoformat(), "issued_by": "Кладовщик",
        "receiver": {"staff_id": STAFF, "name": "Иванов Иван"},
    }
    assert issued.json()["request"]["handouts"] == [handout]
    assert _listed(client, kit["id"])["handouts"] == [handout]


@pytest.mark.parametrize("body", [{}, {"received_by": {"name": "   "}}, {"received_by": {"staff_id": STAFF}}])
def test_a_missing_or_blank_receiver_is_422_and_nothing_moves(shop, body):
    client, lots, factory = shop
    kit = _kit(client, lots, "КБ1", {"Разъём": "2"})
    portion = _portion_kit(factory, lots)

    responses = [
        client.post(f"/api/issues/{kit['id']}/issue", json={"version": kit["version"], **body}),
        client.post("/api/issues/issue-batch", json={"requests": [{"id": kit["id"], "version": kit["version"]}], **body}),
        client.post(f"/api/issues/{portion.id}/issue-portion", json={"version": portion.version, "pieces": 1, **body}),
    ]

    assert [response.status_code for response in responses] == [422, 422, 422]
    if body.get("received_by", {}).get("name"):
        assert all(response.json()["detail"] == "Укажи, кто получил комплект" for response in responses)
    assert _rows(factory) == [] and _writeoffs(factory) == 0
    assert _listed(client, kit["id"])["status"] == "Укомплектован"
    assert _listed(client, str(portion.id))["pieces_issued"] == 0


def test_a_batch_writes_one_handout_per_kit_with_the_same_receiver(shop):
    client, lots, factory = shop
    first = _kit(client, lots, "КБ1", {"Разъём": "2"})
    second = _kit(client, lots, "КБ2", {"Клемма": "3"})

    issued = client.post("/api/issues/issue-batch", json={
        "requests": [{"id": item["id"], "version": item["version"]} for item in (first, second)],
        "received_by": {"name": "Петров"},
    })

    assert issued.status_code == 200, issued.text
    assert sorted(_rows(factory)) == sorted([
        (first["id"], 1, "whole", None, "Петров", None), (second["id"], 1, "whole", None, "Петров", None),
    ])
    assert all(item["handouts"][0]["receiver"] == {"staff_id": None, "name": "Петров"} for item in issued.json()["requests"])


def test_issue_picked_records_picked_on_the_kit_and_the_dovydacha_records_extra_when_handed_out(shop):
    client, lots, factory = shop
    kit = _kit(client, lots, "КБ1", {"Разъём": "2"}, waiting={"Клемма": "3"})

    picked = client.post(f"/api/issues/{kit['id']}/issue-picked", json={
        "version": kit["version"], "received_by": {"staff_id": STAFF, "name": "Иванов"},
    })

    assert picked.status_code == 200, picked.text
    assert [(item["seq"], item["kind"]) for item in picked.json()["request"]["handouts"]] == [(1, "picked")]
    extra = picked.json()["extra"]
    assert extra["handouts"] == []  # the «Довыдача» only took the open lines over: nothing was handed out yet

    extra = _bind(client, extra, extra["lines"][0]["id"], lots["Клемма"])
    handed = client.post("/api/issues/issue-batch", json={
        "requests": [{"id": extra["id"], "version": extra["version"]}], "received_by": {"name": "Сидоров"},
    })

    assert handed.status_code == 200, handed.text
    assert _rows(factory) == sorted([
        (kit["id"], 1, "picked", None, "Иванов", STAFF), (extra["id"], 1, "extra", None, "Сидоров", None),
    ])


def _handout_selects(factory, read) -> int:
    """How many SELECTs on `fulfillment_handouts` one read runs."""
    with factory() as uow:
        engine = uow.session.get_bind()
    statements: list[str] = []
    listener = lambda conn, cursor, statement, *args: statements.append(statement)  # noqa: E731
    event.listen(engine, "before_cursor_execute", listener)
    try:
        read()
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    return sum(1 for statement in statements if "FROM fulfillment_handouts" in statement)


def test_the_list_reads_handouts_in_one_query_whatever_the_number_of_requests(shop):
    client, lots, factory = shop
    first = _ready(client, _kit(client, lots, "КБ1", {"Разъём": "2"}))
    issued = client.post(f"/api/issues/{first['id']}/issue", json={"version": first["version"], "received_by": {"name": "Петров"}})
    assert issued.status_code == 200, issued.text
    _kit(client, lots, "КБ2", {"Клемма": "3"})

    def listed():
        with factory() as uow:
            return uow.fulfillment.list(limit=10_000)

    assert _handout_selects(factory, listed) == 1
    for kb in range(3, 8):
        _kit(client, lots, f"КБ{kb}", {"Клемма": "1"})
    requests: list = []
    assert _handout_selects(factory, lambda: requests.extend(listed())) == 1
    assert len(requests) == 7
    assert [len(request.handouts) for request in requests] == [1, 0, 0, 0, 0, 0, 0]
    assert _handout_selects(factory, lambda: client.get("/api/issues").raise_for_status()) == 1


def test_creating_a_dovydacha_needs_no_receiver_and_writes_no_handout(shop):
    client, lots, factory = shop
    kit = _ready(client, _kit(client, lots, "КБ1", {"Разъём": "2"}))
    issued = client.post(f"/api/issues/{kit['id']}/issue", json={
        "version": kit["version"], "received_by": {"name": "Иванов"},
    }).json()["request"]

    extra = client.post(
        f"/api/issues/{kit['id']}/extra", headers={"Idempotency-Key": str(uuid4())},
        json={"reason": "брак", "lines": [{"article": "КД-Разъём", "name": "Разъём", "unit": "шт", "quantity": "1"}]},
    )

    assert extra.status_code == 200, extra.text
    assert extra.json()["request"]["handouts"] == []
    assert _rows(factory) == [(issued["id"], 1, "whole", None, "Иванов", None)]


def test_portions_are_numbered_add_up_to_the_pieces_issued_and_a_replay_writes_no_second_row(shop):
    client, lots, factory = shop
    request = _portion_kit(factory, lots)

    first = client.post(f"/api/issues/{request.id}/issue-portion", json={
        "version": request.version, "pieces": 1, "received_by": {"staff_id": STAFF, "name": "Иванов"},
    })
    replay = client.post(f"/api/issues/{request.id}/issue-portion", json={
        "version": request.version, "pieces": 1, "received_by": {"staff_id": STAFF, "name": "Иванов"},
    })
    after = first.json()["request"]
    last = client.post(f"/api/issues/{request.id}/issue-portion", json={
        "version": after["version"], "pieces": 3, "received_by": {"name": "Петров"},
    })

    assert first.status_code == 200 and last.status_code == 200, (first.text, last.text)
    assert replay.status_code == 409
    body = last.json()["request"]
    assert [(item["seq"], item["kind"], item["pieces"], item["receiver"]["name"]) for item in body["handouts"]] == [
        (1, "portion", 1, "Иванов"), (2, "portion", 3, "Петров"),
    ]
    assert sum(item["pieces"] for item in body["handouts"]) == body["pieces_issued"] == 4
    assert len(_rows(factory)) == 2


def test_a_request_read_before_another_handout_committed_writes_nothing(shop):
    """Two storekeepers on one kit: the second read it before the first portion committed. Its write fails the version
    check and the transaction rolls back — no second handout row, no second portion."""
    _, lots, factory = shop
    request = _portion_kit(factory, lots)
    with factory() as stale_uow:
        stale = stale_uow.fulfillment.get(request.id)
        issue_portion(IssuePortionCommand(
            request_id=request.id, expected_version=request.version, pieces=1, actor=ACTOR, now=NOW,
            received_by=Receiver.of("Петров"),
        ), factory())
        updated, _ = stale.issue_portion(2)
        with pytest.raises(StaleDataError):
            stale_uow.fulfillment.add(
                updated.handed_out(HandoutKind.PORTION, Receiver.of("Иванов"), NOW, ACTOR.name, pieces=2),
            )

    assert [(row[1], row[3], row[4]) for row in _rows(factory)] == [(1, 1, "Петров")]
    with factory() as uow:
        assert uow.fulfillment.get(request.id).pieces_issued == 1


def test_two_handouts_with_one_number_are_refused_by_the_database(shop):
    _, lots, factory = shop
    request = _portion_kit(factory, lots)
    issue_portion(IssuePortionCommand(
        request_id=request.id, expected_version=request.version, pieces=1, actor=ACTOR, now=NOW,
        received_by=Receiver.of("Петров"),
    ), factory())
    with factory() as uow:
        uow.session.add(FulfillmentHandoutRow(
            id=uuid4(), request_id=request.id, seq=1, kind="whole", pieces=None, issued_at=NOW, issued_by="Кладовщик",
            receiver_name="Иванов",
        ))
        with pytest.raises(IntegrityError):
            uow.session.flush()


def test_portion_handouts_never_add_up_past_the_pieces_issued():
    request = _portion_request()
    issued, _ = request.issue_portion(1)
    receiver = Receiver.of("Иванов")
    with pytest.raises(FulfillmentValidationError, match="Сумма выдач частями больше выданных штук КБ"):
        issued.handed_out(HandoutKind.PORTION, receiver, NOW, ACTOR.name, pieces=2)
    with pytest.raises(FulfillmentValidationError):
        issued.handed_out(HandoutKind.WHOLE, receiver, NOW, ACTOR.name, pieces=1)
    with pytest.raises(FulfillmentValidationError, match="кто получил"):
        Receiver.of(" \t ")
    once = issued.handed_out(HandoutKind.PORTION, receiver, NOW, ACTOR.name, pieces=1)
    assert [(handout.seq, handout.pieces) for handout in once.handouts] == [(1, 1)]


def _portion_request() -> FulfillmentRequest:
    request = FulfillmentRequest.create(
        number="REQ.26.0000001", source_idempotency_key=str(uuid4()), source_fingerprint="f", requester="Мастер",
        purpose=f"{PROJECT} · КБ1 · Жгут", deadline=date(2026, 12, 20),
        lines=(FulfillmentLine.create(article="КД-1", name="Клемма", unit="шт", requirement=Decimal("12")),),
        created_at=NOW, kb_quantity=4,
    )
    lot = LotSnapshot(lot_id=uuid4(), warehouse="ЦАР", grn="FRX.26.0000001", package="", storage_location="1A1")
    return request.bind_line(request.lines[0].id, lot, Decimal("12"))
