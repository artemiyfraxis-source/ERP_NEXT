"""Массовое закрытие выданных комплектов (решение владельца 08.12.2026): только статус, склад не трогается."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.modules.fulfillment import close_issued_bulk as bulk
from app.modules.fulfillment.application import VersionedFulfillmentCommand, close_issued
from app.modules.fulfillment.domain import (
    FulfillmentKind, FulfillmentLine, FulfillmentRequest, FulfillmentStatus, LotSnapshot,
)
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentUnitOfWork
from app.modules.warehouse.domain import StockLot
from app.shared.persistence import AuditEventRow, create_schema
from tests.factories import Actor

ACTOR = Actor(name="Кладовщик", department="Склад")
ISSUED_AT = datetime(2026, 10, 14, 11, 30)
NOW = datetime(2026, 12, 8, 15, 0)


@pytest.fixture()
def sessions():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    engine.dispose()


def _uow(sessions):
    return SqlAlchemyFulfillmentUnitOfWork(sessions)


def _factory(sessions):
    return lambda: _uow(sessions)


def _lot(sessions) -> StockLot:
    lot = StockLot.create(
        warehouse="ЦАР", grn="FRX.26.0000001", package="", name="Разъём", item_type="Комплектующие", purpose="Склад",
        unit="шт", quantity=Decimal("100"), storage_location="1F4", source_receiving_ids=("r-1",), article="КД-1",
    )
    lot = replace(lot, written_off=Decimal("40"), reserved=Decimal("5"))
    with _uow(sessions) as uow:
        uow.warehouse.add(lot)
        uow.commit()
    return lot


def _line(lot: StockLot | None, requirement="4", *, reserved="0", issued=None, returned="0", off_book=False):
    line = FulfillmentLine.create(article="КД-1", name="Разъём", unit="шт", requirement=Decimal(requirement))
    snapshot = LotSnapshot(lot.id, lot.warehouse, lot.grn, lot.package, lot.storage_location) if lot else None
    return replace(
        line, lot=None if off_book else snapshot, off_book=off_book, reserved=Decimal(reserved),
        issued=Decimal(requirement if issued is None else issued), returned_good=Decimal(returned),
    )


_counter = iter(range(1, 10_000))


def _request(sessions, *lines, status=FulfillmentStatus.ISSUED, kind=FulfillmentKind.MAIN, at_issued=ISSUED_AT):
    number = f"REQ.26.{next(_counter):07d}"
    request = FulfillmentRequest(
        id=uuid4(), number=number, source_idempotency_key=f"k-{number}", source_fingerprint="f", version=3,
        created_at=datetime(2026, 10, 1, 9, 0), requester="Мастер", purpose=f"708К.4 · КБ{number[-2:]} · Жгут",
        deadline=None, status=status, lines=tuple(lines), at_issued=at_issued, kind=kind,
    )
    with _uow(sessions) as uow:
        uow.fulfillment.add(request)
        uow.commit()
    return request


def _get(sessions, request_id: UUID) -> FulfillmentRequest:
    with _uow(sessions) as uow:
        return uow.fulfillment.get(request_id)


def _events(sessions, request_id: UUID) -> list[AuditEventRow]:
    with sessions() as session:
        return list(session.scalars(
            select(AuditEventRow).where(AuditEventRow.aggregate_id == request_id).order_by(AuditEventRow.occurred_at)
        ))


@pytest.fixture()
def world(sessions):
    lot = _lot(sessions)
    ok = _request(sessions, _line(lot), _line(None, "2", off_book=True))
    extra = _request(sessions, _line(lot, "1"), kind=FulfillmentKind.EXTRA)
    reserved_left = _request(sessions, _line(lot, "3", reserved="3", issued="0"))
    not_issued = _request(sessions, _line(lot), _line(None, "2", issued="0"))
    returned = _request(sessions, _line(lot, returned="1"), status=FulfillmentStatus.RETURNED)
    with_return = _request(sessions, _line(lot, returned="1"))
    done = _request(sessions, _line(lot), status=FulfillmentStatus.DONE)
    return dict(lot=lot, ok=ok, extra=extra, reserved_left=reserved_left, not_issued=not_issued, returned=returned,
                with_return=with_return, done=done)


def test_dry_run_lists_and_writes_nothing(sessions, world):
    result = bulk.run(_factory(sessions), NOW, apply=False)

    assert {request.id for request in result.done} == {world["ok"].id, world["extra"].id}
    reasons = {item.request_id: item.reasons for item in result.excluded}
    assert reasons == {
        world["reserved_left"].id: ("reserved_left", "line_not_issued"),
        world["not_issued"].id: ("line_not_issued",),
        world["returned"].id: ("status", "has_return"),
        world["with_return"].id: ("has_return",),
    }
    assert result.before["КБ Выдана"] == 5 and result.after["КБ Выдана"] == 3 and result.after["Готово"] == 3
    assert result.audit_written == 2
    assert result.dates_ok == 2  # read back from the table: ЗАКРЫТА = ВЫДАНА, «Готово»
    for key in ("ok", "extra", "reserved_left"):
        stored = _get(sessions, world[key].id)
        assert stored.status is FulfillmentStatus.ISSUED and stored.version == 3 and stored.at_closed is None
        assert _events(sessions, world[key].id) == []


def test_apply_closes_status_only(sessions, world):
    with sessions() as session:
        checksum = bulk.stock_checksum(session)
    lines_before = _get(sessions, world["ok"].id).lines

    result = bulk.run(_factory(sessions), NOW, apply=True)

    assert result.checksum_before == result.checksum_after == checksum
    for key in ("ok", "extra"):
        stored = _get(sessions, world[key].id)
        assert stored.status is FulfillmentStatus.DONE
        assert stored.at_closed == ISSUED_AT == stored.at_issued
        assert stored.version == 4
        [event] = _events(sessions, world[key].id)
        assert event.event_type == "fulfillment.closed" and event.actor_name == "система"
        assert event.details["reason"] == "массовое закрытие: выдача 1:1, решение владельца 08.12.2026"
        assert event.details["previous_status"] == "КБ Выдана"
        assert event.occurred_at == NOW
    assert _get(sessions, world["ok"].id).lines == lines_before
    for key in ("reserved_left", "not_issued", "with_return"):
        assert _get(sessions, world[key].id).status is FulfillmentStatus.ISSUED
    assert _get(sessions, world["returned"].id).status is FulfillmentStatus.RETURNED
    with _uow(sessions) as uow:
        lot = uow.warehouse.get(world["lot"].id)
    assert (lot.written_off, lot.reserved) == (Decimal("40"), Decimal("5"))


def test_apply_twice_is_noop(sessions, world):
    bulk.run(_factory(sessions), NOW, apply=True)
    again = bulk.run(_factory(sessions), datetime(2026, 12, 9, 9, 0), apply=True)

    assert again.done == [] and again.audit_written == 0 and again.before == again.after
    assert len(_events(sessions, world["ok"].id)) == 1


def test_request_without_issue_date_is_excluded(sessions):
    request = _request(sessions, _line(None, "2", off_book=True), at_issued=None)

    result = bulk.run(_factory(sessions), NOW, apply=True)

    assert result.done == [] and result.excluded[0].reasons == ("no_at_issued",)
    assert _get(sessions, request.id).status is FulfillmentStatus.ISSUED


def test_ids_file_excludes_changed_rows(sessions, world, tmp_path):
    listed = tmp_path / "ids.txt"
    bulk.write_ids(listed, bulk.run(_factory(sessions), NOW, apply=False).done)
    missing = uuid4()
    listed.write_text(listed.read_text(encoding="utf-8") + f"# лишний\n{missing}\n{world['done'].id}\n", encoding="utf-8")
    # after the list was approved the extra request got closed by hand
    current = _get(sessions, world["extra"].id)
    close_issued(VersionedFulfillmentCommand(current.id, current.version, ACTOR, NOW), _uow(sessions))

    result = bulk.run(_factory(sessions), NOW, apply=True, ids=bulk.read_ids(listed))

    assert [request.id for request in result.done] == [world["ok"].id]
    reasons = {item.request_id: item.reasons for item in result.excluded}
    assert reasons == {
        world["extra"].id: (bulk.CHANGED, "status"),
        world["done"].id: (bulk.CHANGED, "status"),
        missing: ("not_found",),
    }
    assert _get(sessions, world["reserved_left"].id).status is FulfillmentStatus.ISSUED  # not on the list


def test_revert_restores_bulk_closed_and_skips_others(sessions, world, tmp_path):
    closed = bulk.run(_factory(sessions), NOW, apply=True).done
    by_hand = _request(sessions, _line(world["lot"]))
    close_issued(VersionedFulfillmentCommand(by_hand.id, by_hand.version, ACTOR, NOW), _uow(sessions))
    ids = [request.id for request in closed] + [by_hand.id, world["not_issued"].id]

    dry = bulk.run(_factory(sessions), NOW, apply=False, revert=True, ids=ids)
    assert len(dry.done) == 2 and _get(sessions, world["ok"].id).status is FulfillmentStatus.DONE

    later = datetime(2026, 12, 8, 16, 0)
    result = bulk.run(_factory(sessions), later, apply=True, revert=True, ids=ids)

    assert {request.id for request in result.done} == {world["ok"].id, world["extra"].id}
    assert {item.request_id: item.reasons for item in result.excluded} == {
        by_hand.id: ("not_bulk_closed",), world["not_issued"].id: ("status",),
    }
    assert result.checksum_before == result.checksum_after and result.audit_written == 2
    assert result.dates_ok == 2  # reverted rows: «КБ Выдана», ЗАКРЫТА пусто
    for key in ("ok", "extra"):
        stored = _get(sessions, world[key].id)
        assert stored.status is FulfillmentStatus.ISSUED and stored.at_closed is None and stored.version == 5
        event = _events(sessions, world[key].id)[-1]
        assert event.event_type == "fulfillment.reopened" and event.details["reason"] == "откат массового закрытия"
        assert event.details["previous_status"] == "Готово" and event.occurred_at == later
    assert _get(sessions, by_hand.id).status is FulfillmentStatus.DONE
    # a reverted request is no longer «last event = bulk close»: a second revert skips it
    again = bulk.run(_factory(sessions), later, apply=True, revert=True, ids=ids)
    assert again.done == [] and again.audit_written == 0


def test_revert_needs_ids():
    with pytest.raises(ValueError):
        bulk.run(lambda: None, NOW, apply=False, revert=True)


def test_cli_dry_run_writes_ids_then_apply(tmp_path, capsys):
    url = f"sqlite+pysqlite:///{(tmp_path / 'erp.db').as_posix()}"
    engine = create_engine(url)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    request = _request(sessions, _line(_lot(sessions)))
    engine.dispose()
    ids = tmp_path / "ids.txt"

    assert bulk.main(["--database-url", url, "--write-ids", str(ids)]) == 0
    assert "проверка, ничего не записано" in capsys.readouterr().out
    assert bulk.read_ids(ids) == [request.id]
    assert bulk.main(["--database-url", url, "--ids-file", str(ids), "--apply"]) == 0
    out = capsys.readouterr().out
    assert "Закрыто: 1" in out and "не изменилась" in out

    engine = create_engine(url)
    with SqlAlchemyFulfillmentUnitOfWork(sessionmaker(bind=engine, expire_on_commit=False)) as uow:
        assert uow.fulfillment.get(request.id).status is FulfillmentStatus.DONE
    engine.dispose()
