"""«Выдать на N шт» (owner 07.12.2026): a КБ kit handed out in portions 1:1 by the norm, cumulative round-up, the last
portion the exact remainder; «набрано на»; over-report confirmation shrinks the КБ; «Выдана частично» survives picking."""

from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.modules.fulfillment.application import (
    AbsentCommand,
    BindArrivedLotCommand,
    BindLotCommand,
    ConcurrentFulfillmentUpdate,
    ConfirmOverReportCommand,
    CreateFulfillmentCommand,
    DeleteFulfillmentCommand,
    IssuePortionCommand,
    ReturnDisposition,
    ReturnToStockCommand,
    OffBookCommand,
    UnbindLotCommand,
    VersionedFulfillmentCommand,
    CloseRemainderCommand,
    bind_arrived_lot,
    bind_lot,
    cancel_fulfillment,
    close_issued,
    close_remainder,
    confirm_over_report,
    create_fulfillment,
    delete_fulfillment,
    issue_portion,
    return_to_stock,
    portion_preview,
    set_absent,
    set_off_book,
    unbind_lot,
)
from app.modules.fulfillment.domain import (
    FulfillmentKind,
    FulfillmentLine,
    FulfillmentRequest,
    FulfillmentStatus,
    FulfillmentValidationError,
    ItemNeed,
    LotSnapshot,
    Receiver,
)
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentUnitOfWork
from app.modules.warehouse.domain import StockLot
from app.modules.warehouse.infrastructure import WriteOffEntryRow
from app.shared.persistence import create_schema
from tests.factories import Actor

NOW = datetime(2026, 12, 7, 10, 0)
ACTOR = Actor(name="Кладовщик", department="Склад")
PROJECT = "715К.3"


def _lot(grn: str, package: str = "") -> LotSnapshot:
    return LotSnapshot(lot_id=uuid4(), warehouse="ЦАР", grn=grn, package=package, storage_location="1A1")


def _request(*lines: FulfillmentLine, kb: int | None = 3, kind=FulfillmentKind.MAIN) -> FulfillmentRequest:
    return FulfillmentRequest.create(
        number="REQ.26.0000001", source_idempotency_key=str(uuid4()), source_fingerprint="f", requester="Мастер",
        purpose=f"{PROJECT} · КБ1 · Жгут", deadline=date(2026, 12, 20), lines=lines, created_at=NOW,
        kind=kind, kb_quantity=kb,
    )


def _line(name: str, need: str, unit: str = "шт", article: str = "") -> FulfillmentLine:
    return FulfillmentLine.create(article=article or f"КД-{name}", name=name, unit=unit, requirement=Decimal(need))


def _bind_all(request: FulfillmentRequest, grn: str = "FRX.26.0000001") -> FulfillmentRequest:
    for line in [line for line in request.lines if line.waiting]:
        request = request.bind_line(line.id, _lot(grn), line.requirement)
    return request


def _issued_by_name(request: FulfillmentRequest) -> dict[str, Decimal]:
    totals: dict[str, Decimal] = {}
    for line in request.lines:
        totals[line.name] = totals.get(line.name, Decimal("0")) + line.issued
    return totals


# ── rounding ──────────────────────────────────────────────────────────────────────────────────────────────────────


def test_pieces_round_up_cumulatively_and_the_last_portion_is_the_exact_remainder():
    request = _bind_all(_request(_line("Клемма", "7"), _line("Провод", "10", "м"), _line("Лента", "1.255", "м")))
    seen = []
    for _ in range(3):
        request, _ = request.issue_portion(1)
        seen.append(_issued_by_name(request))
    # шт 7/3 → ceil 3, 5, 7; м 10/3 → 3.34, 6.67, 10; a finer total keeps its precision: 1.255/3 → 0.419, 0.837, 1.255
    assert [item["Клемма"] for item in seen] == [Decimal("3"), Decimal("5"), Decimal("7")]
    assert [item["Провод"] for item in seen] == [Decimal("3.34"), Decimal("6.67"), Decimal("10")]
    assert [item["Лента"] for item in seen] == [Decimal("0.419"), Decimal("0.837"), Decimal("1.255")]
    assert request.status is FulfillmentStatus.DONE
    assert request.pieces_issued == 3 and request.pieces_left == 0
    assert all(line.issued == line.requirement and line.reserved == 0 for line in request.lines)


def test_a_multi_piece_portion_and_the_remainder_sum_to_the_requirement():
    request = _bind_all(_request(_line("Клемма", "11"), kb=5))
    request, takes = request.issue_portion(2)
    assert [take.quantity for take in takes] == [Decimal("5")]  # 11 × 2 / 5 = 4.4 → 5
    assert request.status is FulfillmentStatus.PARTLY_ISSUED and request.pieces_issued == 2
    request, takes = request.issue_portion(3)
    assert [take.quantity for take in takes] == [Decimal("6")]
    assert sum(line.issued for line in request.lines) == Decimal("11")
    assert request.status is FulfillmentStatus.DONE


def test_issued_and_reserved_never_share_a_line_and_the_rest_keeps_the_line_id():
    request = _bind_all(_request(_line("Клемма", "6")))
    original = request.lines[0]
    request, takes = request.issue_portion(1)
    rest = next(line for line in request.lines if line.id == original.id)
    issued = next(line for line in request.lines if line.id == takes[0].issued_line_id)
    assert (rest.requirement, rest.reserved, rest.issued) == (Decimal("4"), Decimal("4"), Decimal("0"))
    assert (issued.requirement, issued.reserved, issued.issued) == (Decimal("2"), Decimal("0"), Decimal("2"))
    assert issued.lot == original.lot and issued.requirement_id == original.requirement_id


# ── FIFO and «набрано на» ─────────────────────────────────────────────────────────────────────────────────────────


def test_lots_are_taken_fifo_by_grn_across_split_lines_and_off_book_last():
    request = _request(_line("Разъём", "10"), kb=5)
    line = request.lines[0]
    request = request.bind_line(line.id, _lot("FRX.26.0000010"), Decimal("4"))
    rest = next(item for item in request.lines if item.waiting)
    request = request.bind_line(rest.id, _lot("FRX.26.0000009"), Decimal("4"))
    rest = next(item for item in request.lines if item.waiting)
    request = request.mark_off_book(rest.id)
    assert request.pieces_covered == 5

    preview = request.portion_plan(3)  # 6 шт: the older ГРН …09 first
    assert [(take.line.lot.grn if take.line.lot else "off", take.quantity) for take in preview] == [
        ("FRX.26.0000009", Decimal("4")), ("FRX.26.0000010", Decimal("2")),
    ]
    request, _ = request.issue_portion(3)
    request, takes = request.issue_portion(2)
    assert [(take.line.lot.grn if take.line.lot else "off", take.quantity) for take in takes] == [
        ("FRX.26.0000010", Decimal("2")), ("off", Decimal("2")),
    ]
    assert request.status is FulfillmentStatus.DONE


def test_covered_pieces_follow_the_shortest_position_and_limit_the_portion():
    request = _request(_line("Клемма", "6"), _line("Провод", "9", "м"))  # norms 2 шт, 3 м per piece
    clamp, wire = request.lines
    request = request.bind_line(clamp.id, _lot("FRX.26.0000001"), Decimal("6"))
    request = request.bind_line(wire.id, _lot("FRX.26.0000002"), Decimal("5"))  # 5 м: one piece and a bit
    assert request.pieces_covered == 1
    assert request.fully_reserved is False
    with pytest.raises(FulfillmentValidationError, match="Набрано на 1 шт — на 2 шт"):
        request.issue_portion(2)
    request, _ = request.issue_portion(1)
    assert request.status is FulfillmentStatus.PARTLY_ISSUED
    assert request.pieces_covered == 1  # the 2 м left of the lot don't make a second piece
    with pytest.raises(FulfillmentValidationError, match="Набрано на 0 шт"):
        request.issue_portion(1)
    with pytest.raises(FulfillmentValidationError, match="Осталось выдать 2 шт из 3"):
        request.issue_portion(3)


@pytest.mark.parametrize(("kb", "kind", "message"), [
    (None, FulfillmentKind.MAIN, "не указано количество КБ"),
])
def test_a_kit_without_kb_quantity_is_not_portioned(kb, kind, message):
    request = _bind_all(_request(_line("Клемма", "6"), kb=kb, kind=kind))
    assert request.pieces_covered is None and request.line_norms() == {}
    with pytest.raises(FulfillmentValidationError, match=message):
        request.issue_portion(1)


def test_an_extra_request_carries_no_kb_quantity_and_is_never_portioned():
    with pytest.raises(FulfillmentValidationError, match="только у основной заявки"):
        _request(_line("Клемма", "6"), kind=FulfillmentKind.EXTRA)
    extra = replace(_bind_all(_request(_line("Клемма", "6"), kb=None)), kind=FulfillmentKind.EXTRA, kb_quantity=2)
    with pytest.raises(FulfillmentValidationError, match="только для основной заявки"):
        extra.issue_portion(1)


def test_zero_pieces_and_closed_statuses_are_refused():
    request = _bind_all(_request(_line("Клемма", "6")))
    with pytest.raises(FulfillmentValidationError, match="целое число от 1"):
        request.portion_plan(0)
    with pytest.raises(FulfillmentValidationError, match="по штукам не выдают"):
        replace(request, status=FulfillmentStatus.CANCELLED).portion_plan(1)


# ── PARTLY through picking; resize, cancel ────────────────────────────────────────────────────────────────────────


def test_partly_issued_survives_unbind_off_book_and_absent_marks():
    request = _request(_line("Клемма", "6"), _line("Провод", "9", "м"))
    clamp, wire = request.lines
    request = request.bind_line(clamp.id, _lot("FRX.26.0000001"), Decimal("6"))
    request = request.bind_line(wire.id, _lot("FRX.26.0000002"), Decimal("3"))
    request, _ = request.issue_portion(1)
    waiting = next(line for line in request.lines if line.waiting)
    request = request.mark_off_book(waiting.id)
    assert request.status is FulfillmentStatus.PARTLY_ISSUED
    request = request.clear_off_book(waiting.id)
    assert request.status is FulfillmentStatus.PARTLY_ISSUED
    request = request.mark_absent(waiting.id, "Кладовщик", NOW)
    assert request.status is FulfillmentStatus.PARTLY_ISSUED
    request = request.clear_absent(waiting.id)
    reserved = next(line for line in request.lines if line.reserved > 0)
    request = request.unbind_line(reserved.id)
    assert request.status is FulfillmentStatus.PARTLY_ISSUED
    with pytest.raises(FulfillmentValidationError, match="Выданную позицию нельзя"):
        request.unbind_line(next(line for line in request.lines if line.issued > 0).id)
    with pytest.raises(FulfillmentValidationError, match="выдан частично"):
        request.resized((ItemNeed(article="КД-Клемма", name="Клемма", unit="шт", need=Decimal("8")),), kb_quantity=4)
    with pytest.raises(FulfillmentValidationError, match="нельзя отменить"):
        request.cancel()


def test_a_whole_kit_issue_counts_every_piece():
    request = _bind_all(_request(_line("Клемма", "6")))
    request = request.mark_complete().mark_ready("1B3").mark_issued()
    assert request.pieces_issued == 3 and request.status is FulfillmentStatus.DONE


def test_a_run_change_sets_the_kb_quantity_with_the_new_needs():
    request = _request(_line("Клемма", "6"))
    resized = request.resized((ItemNeed(article="КД-Клемма", name="Клемма", unit="шт", need=Decimal("8")),), kb_quantity=4)
    assert resized.kb_quantity == 4 and resized.lines[0].requirement == Decimal("8")
    same = request.resized((ItemNeed(article="КД-Клемма", name="Клемма", unit="шт", need=Decimal("6")),))
    assert same is request
    dropped = request.resized((ItemNeed(article="КД-Клемма", name="Клемма", unit="шт", need=Decimal("6")),), kb_quantity=None)
    assert dropped.kb_quantity is None and dropped.version == request.version + 1


# ── over-report confirmation (domain) ─────────────────────────────────────────────────────────────────────────────


def test_over_report_cuts_waiting_first_then_the_newest_grn_and_shrinks_the_kb():
    request = _request(_line("Клемма", "10"), kb=5)  # 2 шт per piece
    line = request.lines[0]
    request = request.bind_line(line.id, _lot("FRX.26.0000001"), Decimal("4"))
    rest = next(item for item in request.lines if item.waiting)
    request = request.bind_line(rest.id, _lot("FRX.26.0000002"), Decimal("4"))
    request, _ = request.issue_portion(1)  # 2 from …01; left: …01 2, …02 4, waiting 2
    with pytest.raises(FulfillmentValidationError, match="Сдано сверх выданного 1 шт — подтвердить 2 шт нельзя"):
        request.confirm_over_report(2, delivered=2)

    request, cut = request.confirm_over_report(3, delivered=4)  # КБ 5 → 2: need 4, cut 6

    assert cut.waiting == Decimal("2")
    assert [(item.line.lot.grn, item.quantity) for item in cut.released] == [("FRX.26.0000002", Decimal("4"))]
    assert request.kb_quantity == 2 and request.pieces_waived == 3 and request.pieces_issued == 1
    assert sum(item.requirement for item in request.lines) == Decimal("4")
    assert request.status is FulfillmentStatus.PARTLY_ISSUED
    request, _ = request.issue_portion(1)
    assert request.status is FulfillmentStatus.DONE
    assert all(item.issued == item.requirement for item in request.lines)


def test_over_report_down_to_the_issued_pieces_closes_the_handout_and_never_to_zero():
    request = _bind_all(_request(_line("Клемма", "6")))
    with pytest.raises(FulfillmentValidationError, match="ничего не выдано"):
        request.confirm_over_report(3, delivered=5)
    request, _ = request.issue_portion(1)
    request, cut = request.confirm_over_report(2, delivered=3)
    assert request.status is FulfillmentStatus.DONE and request.kb_quantity == 1
    assert [item.quantity for item in cut.released] == [Decimal("4")]
    assert [(line.requirement, line.issued) for line in request.lines] == [(Decimal("2"), Decimal("2"))]


def test_a_second_confirmation_counts_the_pieces_already_confirmed():
    """Review of #1217: КБ 10, 4 issued, 6 handed in → 2 confirmed; the same 6 again must not shrink the КБ twice."""
    request = _bind_all(_request(_line("Клемма", "20"), kb=10))
    request, _ = request.issue_portion(4)
    assert request.over_reported(6) == 2
    request, _ = request.confirm_over_report(2, delivered=6)
    assert (request.kb_quantity, request.pieces_waived, request.pieces_issued) == (8, 2, 4)
    assert request.over_reported(6) == 0
    with pytest.raises(FulfillmentValidationError, match="подтверждать нечего"):
        request.confirm_over_report(1, delivered=6)
    assert request.over_reported(7) == 1


def test_over_report_that_cuts_the_last_waiting_need_completes_a_kit_being_picked():
    request = _request(_line("Клемма", "10"), kb=5)  # 2 per piece
    line = request.lines[0]
    request = request.bind_line(line.id, _lot("FRX.26.0000001"), Decimal("6"))
    assert request.status is FulfillmentStatus.UNDERFILLED
    request, cut = request.confirm_over_report(2, delivered=2)  # КБ 5 → 3: need 6, the waiting 4 goes
    assert cut.waiting == Decimal("4") and not cut.released
    assert request.status is FulfillmentStatus.COMPLETE and request.fully_reserved


def test_over_report_that_leaves_a_waiting_line_keeps_the_picking_status():
    request = _request(_line("Клемма", "10"), kb=5)
    request = request.bind_line(request.lines[0].id, _lot("FRX.26.0000001"), Decimal("2"))
    request, _ = request.confirm_over_report(1, delivered=1)  # КБ 5 → 4: need 8, 6 still wait
    assert request.status is FulfillmentStatus.UNDERFILLED


def test_a_portion_from_the_handout_keeps_the_place_while_pieces_are_left():
    request = _bind_all(_request(_line("Клемма", "6"))).mark_complete().mark_ready("1B3")
    request, _ = request.issue_portion(1)
    assert request.status is FulfillmentStatus.PARTLY_ISSUED and request.handout_location == "1B3"
    request, _ = request.issue_portion(2)
    assert request.status is FulfillmentStatus.DONE and request.handout_location is None


# ── «Закрыть остаток» (domain) ────────────────────────────────────────────────────────────────────────────────────


def test_close_remainder_drops_every_line_not_issued_and_makes_the_kb_the_issued_pieces():
    request = _request(_line("Клемма", "10"), _line("Провод", "5", "м"), kb=5)
    clamp, wire = request.lines
    request = request.bind_line(clamp.id, _lot("FRX.26.0000001"), Decimal("4"))
    rest = next(item for item in request.lines if item.waiting and item.name == "Клемма")
    request = request.bind_line(rest.id, _lot("FRX.26.0000002"), Decimal("4"))
    request = request.mark_off_book(wire.id, Decimal("2"))
    request, _ = request.issue_portion(2)  # Клемма 4 from …01, Провод 2 off-book
    waiting = next(item for item in request.lines if item.waiting)
    request = request.mark_absent(waiting.id, "Кладовщик", NOW)
    issued_before = [line for line in request.lines if line.issued > 0]

    closed, cut = request.close_remainder("Производство остановлено", "Кладовщик", NOW)

    assert closed.status is FulfillmentStatus.DONE and closed.version == request.version + 1
    assert (closed.kb_quantity, closed.pieces_issued, closed.pieces_waived, closed.pieces_left) == (2, 2, 0, 0)
    assert closed.lines == tuple(issued_before)
    assert [(item.line.lot.grn, item.quantity) for item in cut.released] == [("FRX.26.0000002", Decimal("4"))]
    assert (cut.waiting, cut.off_book) == (Decimal("5"), Decimal("0"))  # Клемма 2 + Провод 3 waiting / absent


def test_close_remainder_releases_newest_grn_first_and_keeps_pieces_waived():
    request = _request(_line("Клемма", "12"), kb=4)
    line = request.lines[0]
    request = request.bind_line(line.id, _lot("FRX.26.0000001"), Decimal("6"))
    rest = next(item for item in request.lines if item.waiting)
    request = request.bind_line(rest.id, _lot("FRX.26.0000002"), Decimal("6"))
    request, _ = request.issue_portion(1)  # 3 from …01
    request, _ = request.confirm_over_report(1, delivered=2)  # КБ 4 → 3, cut 3 from …02
    closed, cut = request.close_remainder("Производство остановлено", "Кладовщик", NOW)
    assert [(item.line.lot.grn, item.quantity) for item in cut.released] == [
        ("FRX.26.0000002", Decimal("3")), ("FRX.26.0000001", Decimal("3")),
    ]
    assert (closed.kb_quantity, closed.pieces_waived) == (1, 1)


@pytest.mark.parametrize("status", [
    FulfillmentStatus.NEW, FulfillmentStatus.COMPLETE, FulfillmentStatus.READY, FulfillmentStatus.ISSUED,
    FulfillmentStatus.DONE,
])
def test_close_remainder_is_refused_outside_partly_issued(status):
    request = replace(_bind_all(_request(_line("Клемма", "6"))), status=status)
    with pytest.raises(FulfillmentValidationError, match="Закрыть остаток можно только"):
        request.close_remainder("Производство остановлено", "Кладовщик", NOW)


# ── application over the database: stock, СПИСАНИЕ, replay, arrival ───────────────────────────────────────────────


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
    yield factory, lots
    engine.dispose()


def _kit(factory, lots, need: str = "12", kb: int = 4, extra_line: bool = False) -> FulfillmentRequest:
    lines = (FulfillmentLine.create(article="КД-1", name="Клемма", unit="шт", requirement=Decimal(need)),)
    if extra_line:
        lines += (FulfillmentLine.create(article="КД-2", name="Провод", unit="м", requirement=Decimal("8")),)
    request = create_fulfillment(CreateFulfillmentCommand(
        idempotency_key=str(uuid4()), purpose=f"{PROJECT} · КБ1 · Жгут", deadline=date(2026, 12, 20), lines=lines,
        actor=ACTOR, now=NOW, kb_quantity=kb,
    ), factory())
    for grn in ("FRX.26.0000001", "FRX.26.0000002"):
        waiting = next((line for line in request.lines if line.waiting and line.name == "Клемма"), None)
        if waiting is None:
            break
        request = bind_lot(BindLotCommand(
            request_id=request.id, expected_version=request.version, line_id=waiting.id, lot_id=lots[grn].id,
            actor=ACTOR, now=NOW,
        ), factory())
    return request


def _stock(factory, lots) -> dict[str, tuple[Decimal, Decimal]]:
    with factory() as uow:
        return {grn: (uow.warehouse.get(lot.id).reserved, uow.warehouse.get(lot.id).written_off) for grn, lot in lots.items()}


def _writeoffs(factory) -> list[tuple[str, Decimal]]:
    with factory() as uow:
        rows = uow.session.scalars(select(WriteOffEntryRow).order_by(WriteOffEntryRow.occurred_at)).all()
        return [(row.source_key, row.quantity) for row in rows]


def _portion(factory, request: FulfillmentRequest, pieces: int, version: int | None = None) -> FulfillmentRequest:
    return issue_portion(IssuePortionCommand(
        request_id=request.id, expected_version=request.version if version is None else version, pieces=pieces,
        actor=ACTOR, now=NOW, received_by=Receiver.of("Мастер Иванов"),
    ), factory())


def test_portions_post_stock_and_one_writeoff_per_issued_line_that_reconcile(shop):
    factory, lots = shop
    request = _kit(factory, lots)  # 12 шт: 5 on …01, 7 on …02; 3 per piece
    assert _stock(factory, lots) == {"FRX.26.0000001": (Decimal("5"), Decimal("0")), "FRX.26.0000002": (Decimal("7"), Decimal("0"))}
    stored, takes = portion_preview(request.id, 2, factory())
    assert stored.version == request.version and [take.quantity for take in takes] == [Decimal("5"), Decimal("1")]

    request = _portion(factory, request, 2)  # 6: 5 from …01, 1 from …02
    request = _portion(factory, request, 1)  # 3 from …02
    assert request.status is FulfillmentStatus.PARTLY_ISSUED and request.at_issued == NOW
    request = _portion(factory, request, 1)  # the last 3 from …02

    assert request.status is FulfillmentStatus.DONE
    assert _stock(factory, lots) == {"FRX.26.0000001": (Decimal("0"), Decimal("5")), "FRX.26.0000002": (Decimal("0"), Decimal("7"))}
    journal = _writeoffs(factory)
    issued_lines = [line for line in request.lines if line.issued > 0]
    assert sorted(key for key, _ in journal) == sorted(f"fulfillment-issue:{line.id}" for line in issued_lines)
    assert sum(quantity for _, quantity in journal) == Decimal("12")
    with factory() as uow:
        stored = uow.fulfillment.get(request.id)
    assert stored.pieces_issued == 4 and stored.kb_quantity == 4
    assert sum(line.issued for line in stored.lines) == Decimal("12")


def test_a_double_submit_is_refused_and_posts_nothing_twice(shop):
    factory, lots = shop
    request = _kit(factory, lots)
    first = _portion(factory, request, 1)
    with pytest.raises(ConcurrentFulfillmentUpdate):
        _portion(factory, request, 1, version=request.version)
    assert first.pieces_issued == 1
    assert len(_writeoffs(factory)) == 1
    assert _stock(factory, lots)["FRX.26.0000001"] == (Decimal("2"), Decimal("3"))


def test_partly_issued_kit_keeps_picking_and_an_arrival_binds_its_waiting_line(shop):
    factory, lots = shop
    request = _kit(factory, lots, extra_line=True)  # «Провод» 8 м waits
    assert request.pieces_covered == 0
    with pytest.raises(FulfillmentValidationError, match="Набрано на 0 шт"):
        _portion(factory, request, 1)
    wire = next(line for line in request.lines if line.name == "Провод")
    request = set_off_book(OffBookCommand(
        request_id=request.id, expected_version=request.version, line_id=wire.id, quantity=Decimal("2"),
        actor=ACTOR, now=NOW,
    ), factory())
    assert request.pieces_covered == 1
    request = _portion(factory, request, 1)
    assert request.status is FulfillmentStatus.PARTLY_ISSUED
    waiting = next(line for line in request.lines if line.waiting)
    request = set_absent(AbsentCommand(
        request_id=request.id, expected_version=request.version, line_id=waiting.id, actor=ACTOR, now=NOW,
    ), factory())
    assert request.status is FulfillmentStatus.PARTLY_ISSUED

    with factory() as uow:
        arrived = StockLot.create(
            warehouse="ЦАР", grn="FRX.26.0000003", package="", name="Провод", item_type="Провод", purpose=PROJECT,
            unit="м", quantity=Decimal("6"), storage_location="2B1", source_receiving_ids=("r-3",),
        )
        uow.warehouse.add(arrived)
        uow.commit()
    with factory() as uow:
        result = bind_arrived_lot(BindArrivedLotCommand(
            project=PROJECT, lot_id=arrived.id, quantity=Decimal("6"), articles=("КД-2",), names=("Провод",),
            actor=ACTOR, now=NOW,
        ), uow)
        uow.commit()
    assert [kit.request.status for kit in result.kits] == [FulfillmentStatus.PARTLY_ISSUED]
    with factory() as uow:
        stored = uow.fulfillment.get(request.id)
    assert stored.status is FulfillmentStatus.PARTLY_ISSUED and stored.pieces_covered == 4
    reserved = next(line for line in stored.lines if line.lot is not None and line.lot.grn == "FRX.26.0000001" and line.reserved > 0)
    stored = unbind_lot(UnbindLotCommand(
        request_id=stored.id, expected_version=stored.version, line_id=reserved.id, actor=ACTOR, now=NOW,
    ), factory())
    assert stored.status is FulfillmentStatus.PARTLY_ISSUED


def test_cancel_and_delete_are_refused_once_a_portion_went_out(shop):
    factory, lots = shop
    request = _portion(factory, _kit(factory, lots), 1)
    with pytest.raises(FulfillmentValidationError, match="нельзя отменить"):
        cancel_fulfillment(VersionedFulfillmentCommand(request.id, request.version, ACTOR, NOW), factory())
    with pytest.raises(FulfillmentValidationError, match="уже выдавалась"):
        delete_fulfillment(DeleteFulfillmentCommand(request.id, ACTOR, NOW), factory())


def test_over_report_confirmation_releases_the_newest_grn_reserve(shop):
    factory, lots = shop
    request = _portion(factory, _kit(factory, lots), 1)  # 3 from …01; reserve left: …01 2, …02 7
    result = confirm_over_report(ConfirmOverReportCommand(
        request_id=request.id, expected_version=request.version, pieces=2, delivered=3, actor=ACTOR, now=NOW,
    ), factory())  # КБ 4 → 2: need 6, cut 6 — all of it from …02 (newest)

    assert [(item.line.lot.grn, item.quantity) for item in result.cut.released] == [("FRX.26.0000002", Decimal("6"))]
    assert result.request.kb_quantity == 2 and result.request.pieces_waived == 2
    assert _stock(factory, lots) == {"FRX.26.0000001": (Decimal("2"), Decimal("3")), "FRX.26.0000002": (Decimal("1"), Decimal("0"))}
    assert len(_writeoffs(factory)) == 1  # issued lines and their write-off untouched
    finished = _portion(factory, result.request, 1)
    assert finished.status is FulfillmentStatus.DONE
    assert _stock(factory, lots) == {"FRX.26.0000001": (Decimal("0"), Decimal("5")), "FRX.26.0000002": (Decimal("0"), Decimal("1"))}


def test_a_second_confirmation_with_the_same_delivered_changes_no_reserve(shop):
    factory, lots = shop
    request = _portion(factory, _kit(factory, lots), 1)  # reserve left: …01 2, …02 7
    first = confirm_over_report(ConfirmOverReportCommand(
        request_id=request.id, expected_version=request.version, pieces=2, delivered=3, actor=ACTOR, now=NOW,
    ), factory()).request
    stock = _stock(factory, lots)
    with pytest.raises(FulfillmentValidationError, match="подтверждать нечего"):
        confirm_over_report(ConfirmOverReportCommand(
            request_id=first.id, expected_version=first.version, pieces=1, delivered=3, actor=ACTOR, now=NOW,
        ), factory())
    assert _stock(factory, lots) == stock
    with factory() as uow:
        stored = uow.fulfillment.get(first.id)
    assert (stored.kb_quantity, stored.pieces_waived, stored.version) == (2, 2, first.version)


def test_close_remainder_releases_every_reserve_and_the_kit_is_done_and_returnable(shop):
    factory, lots = shop
    request = _portion(factory, _kit(factory, lots), 1)  # 3 from …01; reserve left: …01 2, …02 7
    assert _stock(factory, lots) == {"FRX.26.0000001": (Decimal("2"), Decimal("3")), "FRX.26.0000002": (Decimal("7"), Decimal("0"))}

    result = close_remainder(CloseRemainderCommand(request.id, request.version, ACTOR, NOW, "Производство остановлено"), factory())

    assert result.request.status is FulfillmentStatus.DONE
    assert (result.request.kb_quantity, result.request.pieces_issued) == (1, 1)
    assert _stock(factory, lots) == {"FRX.26.0000001": (Decimal("0"), Decimal("3")), "FRX.26.0000002": (Decimal("0"), Decimal("0"))}
    assert len(_writeoffs(factory)) == 1  # the issued line's write-off stays, nothing new is posted
    with factory() as uow:
        stored = uow.fulfillment.get(request.id)
        lot_reserved = sum((uow.warehouse.get(lot.id).reserved for lot in lots.values()), Decimal("0"))
    pending = sum((line.reserved for line in stored.lines), Decimal("0"))
    assert lot_reserved == pending == Decimal("0")
    assert [(line.requirement, line.issued) for line in stored.lines] == [(Decimal("3"), Decimal("3"))]

    with pytest.raises(ConcurrentFulfillmentUpdate):  # a double submit of the same version
        close_remainder(CloseRemainderCommand(request.id, request.version, ACTOR, NOW, "Производство остановлено"), factory())
    assert _stock(factory, lots)["FRX.26.0000002"] == (Decimal("0"), Decimal("0"))

    returned = return_to_stock(ReturnToStockCommand(
        request_id=stored.id, expected_version=stored.version, actor=ACTOR, now=NOW,
        lines=(ReturnDisposition(stored.lines[0].id, Decimal("1"), Decimal("0"), Decimal("0")),),
    ), factory())
    assert returned.status is FulfillmentStatus.DONE and returned.lines[0].returned_good == Decimal("1")
    assert _stock(factory, lots)["FRX.26.0000001"] == (Decimal("0"), Decimal("2"))


def test_a_closed_remainder_is_done_with_no_extra_close(shop):
    factory, lots = shop
    request = _portion(factory, _kit(factory, lots), 2)
    closed = close_remainder(CloseRemainderCommand(request.id, request.version, ACTOR, NOW, "Производство остановлено"), factory()).request
    assert closed.status is FulfillmentStatus.DONE and closed.pieces_issued == closed.kb_quantity == 2
    assert closed.at_issued == closed.at_closed == NOW
    with pytest.raises(FulfillmentValidationError, match="выданный"):  # «Закрыть» is for legacy «КБ Выдана» only
        close_issued(VersionedFulfillmentCommand(closed.id, closed.version, ACTOR, NOW), factory())
