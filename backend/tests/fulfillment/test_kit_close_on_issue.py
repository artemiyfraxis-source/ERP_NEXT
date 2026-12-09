"""A full issue closes the kit request; «Вернуть на склад» is one additive step (owner 08.12.2026: «мы выдали и всё»)."""

from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.fulfillment.application import (
    BindLotCommand,
    OffBookCommand,
    ConfirmOverReportCommand,
    CreateFulfillmentCommand,
    IssueCommand,
    IssuePortionCommand,
    MarkReadyCommand,
    ReturnDisposition,
    ReturnToStockCommand,
    VersionedFulfillmentCommand,
    CloseRemainderCommand,
    bind_lot,
    close_remainder,
    complete_kit,
    confirm_over_report,
    create_fulfillment,
    issue_fulfillment,
    issue_portion,
    mark_ready,
    return_to_stock,
    set_off_book,
)
from app.modules.fulfillment.domain import (
    FulfillmentRequest,
    FulfillmentLine,
    FulfillmentStatus,
    FulfillmentValidationError,
    Receiver,
)
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentUnitOfWork
from app.modules.warehouse.application import lot_destinations
from app.modules.warehouse.domain import StockLot
from app.modules.warehouse.infrastructure import SqlAlchemyWarehouseUnitOfWork
from app.modules.warehouse.infrastructure import WriteOffEntryRow
from app.shared.clock import moscow_now
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import AuditEventRow, create_schema
from tests.factories import Actor

NOW = datetime(2026, 12, 8, 10, 0)
LATER = datetime(2026, 12, 8, 11, 0)
ACTOR = Actor(name="Кладовщик", department="Склад")
RECEIVER = Receiver.of("Мастер Иванов")
HANDOUT = {"fulfillment": "edit", "handout": "edit"}


def _principal(permissions: dict[str, str]) -> Principal:
    return Principal(actor=ACTOR, email="store@example.test", roles=frozenset({"receiver"}), permissions=permissions)


@pytest.fixture()
def shop():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    factory = lambda: SqlAlchemyFulfillmentUnitOfWork(sessions)  # noqa: E731
    lots = {}
    with factory() as uow:
        for grn, quantity in (("FRX.26.0000001", "5"), ("FRX.26.0000002", "20")):
            lot = StockLot.create(
                warehouse="ЦАР", grn=grn, package="", name="Клемма", item_type="Комплектующие", purpose="Склад",
                unit="шт", quantity=Decimal(quantity), storage_location="1F4", source_receiving_ids=(f"r-{grn}",),
            )
            uow.warehouse.add(lot)
            lots[grn] = lot
        uow.commit()
    app.state.fulfillment_uow_factory = factory
    app.dependency_overrides[authenticated_principal] = lambda: _principal(HANDOUT)
    app.dependency_overrides[moscow_now] = lambda: LATER
    yield TestClient(app), factory, lots
    app.dependency_overrides.pop(authenticated_principal, None)
    app.dependency_overrides.pop(moscow_now, None)
    del app.state.fulfillment_uow_factory
    engine.dispose()


def _kit(factory, lots, need: str = "12", kb: int = 4, kb_index: str = "КБ1") -> FulfillmentRequest:
    """12 Клемма for a КБ of 4: 5 reserved on …01, 7 on …02 (two lot lines)."""
    request = create_fulfillment(CreateFulfillmentCommand(
        idempotency_key=str(uuid4()), purpose=f"715К.3 · {kb_index} · Жгут", deadline=date(2026, 12, 20),
        lines=(FulfillmentLine.create(article="КД-1", name="Клемма", unit="шт", requirement=Decimal(need)),),
        actor=ACTOR, now=NOW, kb_quantity=kb,
    ), factory())
    for grn in ("FRX.26.0000001", "FRX.26.0000002"):
        waiting = next((line for line in request.lines if line.waiting), None)
        if waiting is None:
            break
        request = bind_lot(BindLotCommand(
            request_id=request.id, expected_version=request.version, line_id=waiting.id, lot_id=lots[grn].id,
            actor=ACTOR, now=NOW,
        ), factory())
    return request


def _portion(factory, request: FulfillmentRequest, pieces: int) -> FulfillmentRequest:
    return issue_portion(IssuePortionCommand(
        request_id=request.id, expected_version=request.version, pieces=pieces, actor=ACTOR, now=NOW,
        received_by=RECEIVER,
    ), factory())


def _whole(factory, request: FulfillmentRequest) -> FulfillmentRequest:
    request = complete_kit(VersionedFulfillmentCommand(request.id, request.version, ACTOR, NOW), factory())
    request = mark_ready(MarkReadyCommand(
        request_id=request.id, expected_version=request.version, handout_location="1B3", actor=ACTOR, now=NOW,
    ), factory())
    return issue_fulfillment(IssueCommand(
        request_id=request.id, expected_version=request.version, actor=ACTOR, now=NOW, received_by=RECEIVER,
    ), factory())


def _over_report(factory, request: FulfillmentRequest) -> FulfillmentRequest:
    request = _portion(factory, request, 1)
    return confirm_over_report(ConfirmOverReportCommand(
        request_id=request.id, expected_version=request.version, pieces=3, delivered=4, actor=ACTOR, now=NOW,
    ), factory()).request


def _remainder(factory, request: FulfillmentRequest) -> FulfillmentRequest:
    request = _portion(factory, request, 1)
    return close_remainder(CloseRemainderCommand(request.id, request.version, ACTOR, NOW, "Производство остановлено"), factory()).request


def _lot_state(factory, lots) -> dict[str, tuple[Decimal, Decimal, str]]:
    """GRN → (reserved, written off, storage place)."""
    with factory() as uow:
        return {
            grn: (current.reserved, current.written_off, current.storage_location)
            for grn, current in ((grn, uow.warehouse.get(lot.id)) for grn, lot in lots.items())
        }


def _journal(factory) -> list[tuple[str, str, Decimal, str]]:
    with factory() as uow:
        rows = uow.session.scalars(select(WriteOffEntryRow).order_by(WriteOffEntryRow.occurred_at)).all()
        return [(row.kind, row.grn, row.quantity, row.reason) for row in rows]


def _events(factory, request_id: UUID) -> list[str]:
    with factory() as uow:
        return list(uow.session.scalars(
            select(AuditEventRow.event_type).where(AuditEventRow.aggregate_id == request_id)
            .order_by(AuditEventRow.occurred_at)
        ))


def _stored(factory, request_id: UUID) -> FulfillmentRequest:
    with factory() as uow:
        return uow.fulfillment.get(request_id)


def _set_status(factory, request_id: UUID, status: FulfillmentStatus) -> FulfillmentRequest:
    """A legacy row: the status the request had before a full issue closed the kit."""
    with factory() as uow:
        request = replace(uow.fulfillment.get(request_id), status=status, at_closed=None)
        uow.fulfillment.add(request)
        uow.commit()
    return _stored(factory, request_id)


# ── every path that ends a full issue closes the kit ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("finish", [_whole, lambda f, r: _portion(f, r, 4), _over_report, _remainder],
                         ids=["whole", "last-portion", "over-report", "close-remainder"])
def test_every_path_ending_a_full_issue_goes_straight_to_done(shop, finish):
    _, factory, lots = shop
    request = _kit(factory, lots)

    done = finish(factory, request)

    assert done.status is FulfillmentStatus.DONE
    assert done.at_issued == done.at_closed == NOW
    assert done.version > request.version
    assert all(line.issued > 0 and line.reserved == 0 for line in done.lines)
    # one СПИСАНИЕ row per issued line, and the lots hold no reserve of the kit any more
    journal = _journal(factory)
    assert len(journal) == len(done.lines) and {row[0] for row in journal} == {"issue"}
    assert sum(row[2] for row in journal) == sum(line.issued for line in done.lines)
    assert all(reserved == 0 for reserved, _, _ in _lot_state(factory, lots).values())
    events = _events(factory, done.id)
    assert events.count("fulfillment.closed") == 1
    assert _stored(factory, done.id).status is FulfillmentStatus.DONE


def test_a_partial_portion_does_not_close_the_kit(shop):
    _, factory, lots = shop
    request = _portion(factory, _kit(factory, lots), 1)
    assert request.status is FulfillmentStatus.PARTLY_ISSUED
    assert request.at_issued == NOW and request.at_closed is None
    assert "fulfillment.closed" not in _events(factory, request.id)


# ── «Вернуть на склад» ────────────────────────────────────────────────────────────────────────────────────────────


def _return(factory, request: FulfillmentRequest, *lines: ReturnDisposition, now: datetime = LATER) -> FulfillmentRequest:
    return return_to_stock(ReturnToStockCommand(
        request_id=request.id, expected_version=request.version, actor=ACTOR, now=now, lines=lines,
    ), factory())


def _line(line_id: UUID, good: str = "0", back: str = "0", missing: str = "0", place: str | None = None):
    return ReturnDisposition(line_id, Decimal(good), Decimal(back), Decimal(missing), place)


def test_two_returns_from_done_add_up_and_good_goes_back_into_its_own_lot(shop):
    _, factory, lots = shop
    done = _whole(factory, _kit(factory, lots))
    first_line, second_line = sorted(done.lines, key=lambda line: line.lot.grn)  # 5 on …01, 7 on …02
    before = _lot_state(factory, lots)

    once = _return(factory, done, _line(first_line.id, good="2", back="1"))
    twice = _return(factory, once, _line(first_line.id, good="1", missing="1"), _line(second_line.id, good="3"))

    assert once.status is twice.status is FulfillmentStatus.DONE
    assert twice.at_closed == NOW and twice.at_returned is None  # a return is not a stage
    by_id = {line.id: line for line in twice.lines}
    assert (by_id[first_line.id].returned_good, by_id[first_line.id].defective_returned,
            by_id[first_line.id].defective_missing) == (Decimal("3"), Decimal("1"), Decimal("1"))
    assert by_id[first_line.id].consumed == Decimal("0")
    assert by_id[second_line.id].returned_good == Decimal("3") and by_id[second_line.id].consumed == Decimal("4")
    after = _lot_state(factory, lots)
    assert after["FRX.26.0000001"][1] == before["FRX.26.0000001"][1] - 3  # written off goes down by the good back
    assert after["FRX.26.0000002"][1] == before["FRX.26.0000002"][1] - 3
    returns = [row for row in _journal(factory) if row[0] == "return"]
    assert returns == [
        ("return", "FRX.26.0000001", Decimal("2"), f"Возврат {done.number}"),
        ("return", "FRX.26.0000001", Decimal("1"), f"Возврат {done.number}"),
        ("return", "FRX.26.0000002", Decimal("3"), f"Возврат {done.number}"),
    ]
    assert _events(factory, done.id).count("fulfillment.returned_to_stock") == 2


def test_a_return_above_the_issued_quantity_is_refused_and_writes_nothing(shop):
    _, factory, lots = shop
    done = _whole(factory, _kit(factory, lots))
    line = next(item for item in done.lines if item.lot.grn == "FRX.26.0000001")  # 5 issued
    once = _return(factory, done, _line(line.id, good="3"))
    state, journal = _lot_state(factory, lots), _journal(factory)

    with pytest.raises(FulfillmentValidationError, match="вернуть ещё 3 нельзя"):
        _return(factory, once, _line(line.id, good="1", back="1", missing="1"))
    with pytest.raises(FulfillmentValidationError, match="хотя бы по одной"):
        _return(factory, once, _line(line.id))

    assert _lot_state(factory, lots) == state and _journal(factory) == journal
    assert _stored(factory, done.id).version == once.version


def test_storage_location_moves_the_lot_only_when_given(shop):
    _, factory, lots = shop
    done = _whole(factory, _kit(factory, lots))
    first, second = sorted(done.lines, key=lambda line: line.lot.grn)
    _return(factory, done, _line(first.id, good="1", place="2A1"), _line(second.id, good="1"))
    state = _lot_state(factory, lots)
    assert state["FRX.26.0000001"][2] == "2A1" and state["FRX.26.0000002"][2] == "1F4"


def test_a_return_on_a_partly_issued_kit_keeps_the_remainders_reserve_and_the_status(shop):
    _, factory, lots = shop
    request = _portion(factory, _kit(factory, lots), 1)  # 3 from …01; reserve left: …01 2, …02 7
    issued = next(line for line in request.lines if line.issued > 0)
    reserved_before = {line.id: line.reserved for line in request.lines if line.issued == 0}

    after = _return(factory, request, _line(issued.id, good="1", back="1"))

    assert after.status is FulfillmentStatus.PARTLY_ISSUED and after.pieces_issued == 1
    assert {line.id: line.reserved for line in after.lines if line.issued == 0} == reserved_before
    assert _lot_state(factory, lots)["FRX.26.0000001"][:2] == (Decimal("2"), Decimal("2"))
    assert _lot_state(factory, lots)["FRX.26.0000002"][:2] == (Decimal("7"), Decimal("0"))
    with pytest.raises(FulfillmentValidationError, match="не выдавалась"):  # a reserved line is not returnable
        _return(factory, after, _line(next(iter(reserved_before)), good="1"))


@pytest.mark.parametrize("status", [
    FulfillmentStatus.NEW, FulfillmentStatus.COMPLETE, FulfillmentStatus.READY, FulfillmentStatus.RETURNED,
    FulfillmentStatus.CANCELLED,
    # a legacy «КБ Выдана» keeps its old «Принять возврат» → «Завершить возврат»: both paths would return twice
    FulfillmentStatus.ISSUED,
])
def test_return_to_stock_is_refused_outside_issued_statuses(shop, status):
    _, factory, lots = shop
    request = _set_status(factory, _whole(factory, _kit(factory, lots)).id, status)
    with pytest.raises(FulfillmentValidationError, match="Вернуть на склад можно только выданное"):
        _return(factory, request, _line(request.lines[0].id, good="1"))


# ── API ───────────────────────────────────────────────────────────────────────────────────────────────────────────


def test_api_return_to_stock_contract(shop):
    client, factory, lots = shop
    done = _whole(factory, _kit(factory, lots))
    url = f"/api/issues/{done.id}/return-to-stock"
    line_id = str(next(line.id for line in done.lines if line.lot.grn == "FRX.26.0000001"))

    app.dependency_overrides[authenticated_principal] = lambda: _principal({"fulfillment": "edit"})
    assert client.post(url, json={"version": done.version, "lines": [
        {"line_id": line_id, "returned_good": "1"}]}).status_code == 403
    app.dependency_overrides[authenticated_principal] = lambda: _principal(HANDOUT)

    ok = client.post(url, json={"version": done.version, "lines": [
        {"line_id": line_id, "returned_good": "2", "defective_returned": "1"}]})
    assert ok.status_code == 200, ok.text
    body = ok.json()["request"]
    assert body["status"] == "Готово" and body["version"] == done.version + 1
    stale = client.post(url, json={"version": done.version, "lines": [{"line_id": line_id, "returned_good": "1"}]})
    assert stale.status_code == 409
    over = client.post(url, json={"version": body["version"], "lines": [{"line_id": line_id, "returned_good": "3"}]})
    assert over.status_code == 422 and "нельзя" in over.json()["detail"]
    assert _stored(factory, done.id).version == body["version"]

    # «Довыдача» is still offered after «Готово»
    extra = client.post(f"/api/issues/{done.id}/extra", headers={"Idempotency-Key": str(uuid4())}, json={
        "reason": "брак", "lines": [{"article": "КД-1", "name": "Клемма", "unit": "шт", "quantity": "1"}],
    })
    assert extra.status_code == 200, extra.text
    assert extra.json()["request"]["kind"] == "extra"


def test_api_legacy_return_and_close_still_work_on_old_issued_rows(shop):
    client, factory, lots = shop
    legacy = _set_status(factory, _whole(factory, _kit(factory, lots, need="4", kb=2)).id, FulfillmentStatus.ISSUED)
    returned = client.post(f"/api/issues/{legacy.id}/returned", json={
        "version": legacy.version, "return_location": "Стеллаж возврата"})
    assert returned.status_code == 200, returned.text
    request = returned.json()["request"]
    assert request["status"] == "КБ Возвращена"
    settled = client.post(f"/api/issues/{legacy.id}/complete-return", json={"version": request["version"], "lines": [
        {"line_id": line["id"], "returned_good": "1"} for line in request["lines"]]})
    assert settled.status_code == 200, settled.text
    assert settled.json()["request"]["status"] == "Готово"

    other = _set_status(factory, _whole(factory, _kit(factory, lots, need="4", kb=2, kb_index="КБ2")).id, FulfillmentStatus.ISSUED)
    closed = client.post(f"/api/issues/{other.id}/close", json={"version": other.version})
    assert closed.status_code == 200, closed.text
    assert closed.json()["request"]["status"] == "Готово"


# ── review fixes 08.12: legacy double return, production use, journal purpose, off-book place ───────────────────────


def test_legacy_return_is_refused_once_a_line_was_returned_to_stock(shop):
    client, factory, lots = shop
    done = _whole(factory, _kit(factory, lots))
    _return(factory, done, _line(done.lines[0].id, good="1"))
    journal = _journal(factory)

    legacy = _set_status(factory, done.id, FulfillmentStatus.ISSUED)
    marked = client.post(f"/api/issues/{done.id}/returned", json={
        "version": legacy.version, "return_location": "Стеллаж возврата"})
    assert marked.status_code == 422 and "уже оформлен возврат" in marked.json()["detail"]

    returned = _set_status(factory, done.id, FulfillmentStatus.RETURNED)
    settled = client.post(f"/api/issues/{done.id}/complete-return", json={"version": returned.version, "lines": [
        {"line_id": str(line.id), "returned_good": "1"} for line in returned.lines]})
    assert settled.status_code == 422 and "уже оформлен возврат" in settled.json()["detail"]
    assert _journal(factory) == journal  # nothing went back twice


class _Use:
    """A `LineUseReader` standing in for production: line id → consumed + held."""

    def __init__(self, used: dict):
        self.used_by_line, self.asked = used, []

    def used(self, line_ids):
        self.asked.append(tuple(line_ids))
        return {line_id: quantity for line_id, quantity in self.used_by_line.items() if line_id in line_ids}


def _with_use(factory, use: _Use):
    sessions = factory().session_factory
    return lambda: SqlAlchemyFulfillmentUnitOfWork(sessions, line_use_factory=lambda session: use)  # noqa: E731


def test_what_production_used_cannot_be_returned(shop):
    _, factory, lots = shop
    done = _whole(factory, _kit(factory, lots, need="20", kb=4))  # 5 on …01, 15 on …02
    line = next(item for item in done.lines if item.lot.grn == "FRX.26.0000002")
    other = next(item for item in done.lines if item.lot.grn == "FRX.26.0000001")
    use = _Use({line.id: Decimal("8")})  # 15 issued, the shop took 8
    wired = _with_use(factory, use)
    state, journal = _lot_state(factory, lots), _journal(factory)

    with pytest.raises(FulfillmentValidationError, match="не больше 7 шт: остальное цех уже израсходовал"):
        _return(wired, done, _line(line.id, good="5", back="3"))
    assert _lot_state(factory, lots) == state and _journal(factory) == journal

    after = _return(wired, done, _line(line.id, good="5", back="1", missing="1"), _line(other.id, good="2"))
    assert {item.id: item.returned_good for item in after.lines} == {line.id: Decimal("5"), other.id: Decimal("2")}
    # the reader is asked for the lines returned now, in the return's transaction
    assert set(use.asked[-1]) == {line.id, other.id}
    with pytest.raises(FulfillmentValidationError, match="не больше 0 шт"):
        _return(wired, after, _line(line.id, back="1"))


def test_lot_destinations_net_a_return_to_stock_against_the_issue(shop):
    _, factory, lots = shop
    done = _whole(factory, _kit(factory, lots))
    line = next(item for item in done.lines if item.lot.grn == "FRX.26.0000002")  # 7 issued
    _return(factory, done, _line(line.id, good="3"))

    sessions = factory().session_factory
    [destination] = lot_destinations(lots["FRX.26.0000002"].id, SqlAlchemyWarehouseUnitOfWork(sessions))
    assert destination.name == done.number
    assert (destination.written_off, destination.returned, destination.outstanding) == (
        Decimal("7"), Decimal("3"), Decimal("4"))
    returns = [row for row in _journal(factory) if row[0] == "return"]
    assert len(returns) == 1
    with factory() as uow:
        purposes = set(uow.session.scalars(select(WriteOffEntryRow.purpose).where(WriteOffEntryRow.kind == "return")))
    assert purposes == {done.number}


def test_a_storage_place_on_an_off_book_line_is_refused(shop):
    _, factory, lots = shop
    request = _kit(factory, lots, need="27")  # 5 + 20 on lots, 2 waiting
    waiting = next(line for line in request.lines if line.waiting)
    request = set_off_book(OffBookCommand(
        request_id=request.id, expected_version=request.version, line_id=waiting.id, actor=ACTOR, now=NOW,
    ), factory())
    done = _whole(factory, request)
    off_book = next(line for line in done.lines if line.off_book)
    state = _lot_state(factory, lots)

    with pytest.raises(FulfillmentValidationError, match="место хранения не задать"):
        _return(factory, done, _line(off_book.id, back="1", place="2A1"))
    assert _stored(factory, done.id).version == done.version and _lot_state(factory, lots) == state

    after = _return(factory, done, _line(off_book.id, back="1"))  # a defect of an off-book line is still recorded
    assert next(line for line in after.lines if line.id == off_book.id).defective_returned == Decimal("1")


def test_return_to_stock_after_a_legacy_settled_return_adds_on_top_and_stays_capped(shop):
    """A legacy «КБ Выдана» row settled the old way ends «Готово»; «Вернуть на склад» then adds to that return and the
    cap is issued − everything settled before (review 08.12)."""
    client, factory, lots = shop
    legacy = _set_status(factory, _whole(factory, _kit(factory, lots)).id, FulfillmentStatus.ISSUED)
    returned = client.post(f"/api/issues/{legacy.id}/returned", json={
        "version": legacy.version, "return_location": "Стеллаж возврата"}).json()["request"]
    settled = client.post(f"/api/issues/{legacy.id}/complete-return", json={"version": returned["version"], "lines": [
        {"line_id": line["id"], "returned_good": "1"} for line in returned["lines"]]})
    assert settled.status_code == 200, settled.text
    done = _stored(factory, legacy.id)
    assert done.status is FulfillmentStatus.DONE
    line = next(item for item in done.lines if item.lot.grn == "FRX.26.0000001")  # 5 issued, 1 back already
    before = _lot_state(factory, lots)

    after = _return(factory, done, _line(line.id, good="4"))
    assert next(item for item in after.lines if item.id == line.id).returned_good == Decimal("5")
    assert _lot_state(factory, lots)["FRX.26.0000001"][1] == before["FRX.26.0000001"][1] - 4
    with pytest.raises(FulfillmentValidationError, match="вернуть ещё"):
        _return(factory, after, _line(line.id, good="1"))


@pytest.mark.parametrize("sqlstate", ["40P01", "40001"])
def test_a_deadlock_or_serialization_abort_reads_as_409_repeat(sqlstate):
    """PostgreSQL aborts one of two concurrent writers (a return against a portion issue on one lot): 409, not 500."""
    from fastapi import HTTPException
    from sqlalchemy.exc import OperationalError

    from app.modules.fulfillment.api import _run

    class _PgError(Exception):
        pass

    orig = _PgError("deadlock detected")
    orig.sqlstate = sqlstate

    def aborted():
        raise OperationalError("UPDATE warehouse_lots …", {}, orig)

    with pytest.raises(HTTPException) as caught:
        _run(aborted)
    assert caught.value.status_code == 409 and "повторите" in caught.value.detail


def test_other_operational_errors_still_surface():
    from sqlalchemy.exc import OperationalError

    from app.modules.fulfillment.api import _run

    def broken():
        raise OperationalError("SELECT 1", {}, Exception("server closed the connection"))

    with pytest.raises(OperationalError):
        _run(broken)
