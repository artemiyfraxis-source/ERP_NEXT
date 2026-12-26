from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

import pytest

from app.modules.fulfillment.domain import (
    FulfillmentLine,
    FulfillmentRequest,
    FulfillmentStatus,
    FulfillmentValidationError,
    LotSnapshot,
)


def line(requirement: str = "10") -> FulfillmentLine:
    return FulfillmentLine.create(
        article="КД-001",
        name="Разъём",
        unit="шт",
        requirement=Decimal(requirement),
    )


def lot(suffix: int = 1) -> LotSnapshot:
    return LotSnapshot(
        lot_id=UUID(f"40000000-0000-0000-0000-{suffix:012d}"),
        warehouse="ЦАР",
        grn=f"FRX.26.{suffix:07d}",
        package="",
        storage_location="1F4",
    )


def request(*lines: FulfillmentLine) -> FulfillmentRequest:
    return FulfillmentRequest.create(
        number="REQ-26-000001",
        source_idempotency_key="kitset:591K.3:KB-1:v1",
        source_fingerprint="fingerprint",
        requester="Технолог",
        purpose="591К.3 / КБ-1",
        deadline=date(2026, 10, 1),
        lines=tuple(lines),
        created_at=datetime(2026, 9, 22, 8, 0),
    )


def test_request_exists_without_stock_but_empty_bom_is_skipped():
    created = request(line())

    assert created.status is FulfillmentStatus.NEW
    assert created.lines[0].lot is None
    assert created.lines[0].reserved == 0
    with pytest.raises(FulfillmentValidationError, match="без состава"):
        request()


def test_new_request_rejects_forged_reservations_and_duplicate_ids():
    fresh = line()
    forged = replace(fresh, reserved=Decimal("1"), lot=lot())
    duplicate = replace(fresh, name="Другая строка")

    with pytest.raises(FulfillmentValidationError, match="незарезервированные"):
        request(forged)
    with pytest.raises(FulfillmentValidationError, match="уникальны"):
        request(fresh, duplicate)


def test_human_binding_partially_reserves_and_splits_uncovered_need():
    original = request(line("10"))
    bound = original.bind_line(original.lines[0].id, lot(), Decimal("6"))

    assert bound.status is FulfillmentStatus.UNDERFILLED
    assert len(bound.lines) == 2
    assert bound.lines[0].reserved == Decimal("6")
    assert bound.lines[0].requirement == Decimal("6")
    assert bound.lines[1].requirement == Decimal("4")
    assert bound.lines[1].lot is None
    assert bound.lines[0].requirement_id == bound.lines[1].requirement_id


def test_unbinding_merges_rows_created_by_partial_lot():
    original = request(line("10"))
    partial = original.bind_line(original.lines[0].id, lot(), Decimal("6"))
    merged = partial.unbind_line(partial.lines[0].id)

    assert len(merged.lines) == 1
    assert merged.lines[0].requirement == Decimal("10")
    assert merged.lines[0].reserved == 0


def test_complete_kit_requires_handout_place_and_is_issued_whole():
    original = request(line("3"), line("2"))
    first = original.bind_line(original.lines[0].id, lot(1), Decimal("3"))
    complete = first.bind_line(first.lines[1].id, lot(2), Decimal("2"))

    assert complete.status is FulfillmentStatus.COMPLETE
    with pytest.raises(FulfillmentValidationError, match="место выдачи"):
        complete.mark_ready("")
    ready = complete.mark_ready("Полка выдачи 2")
    issued = ready.mark_issued()

    # a full issue closes the kit (owner 08.12.2026): «Готово», not «КБ Выдана»
    assert issued.status is FulfillmentStatus.DONE
    assert all(item.reserved == 0 for item in issued.lines)
    assert [item.issued for item in issued.lines] == [Decimal("3"), Decimal("2")]


def test_incomplete_or_issued_request_cannot_bypass_gates():
    original = request(line("3"))
    with pytest.raises(FulfillmentValidationError, match="не укомплектован"):
        original.mark_ready("Полка 1")
    complete = original.bind_line(original.lines[0].id, lot(), Decimal("3")).mark_complete()
    issued = complete.mark_ready("Полка 1").mark_issued()
    with pytest.raises(FulfillmentValidationError, match="возврат"):
        issued.cancel()


def test_return_records_good_defects_and_consumed_without_exceeding_issued():
    original = request(replace(line("5"), unit="м"))  # метры: штуки возвращают только целиком
    # a legacy «КБ Выдана» row (issued before a full issue closed the kit): the old two-step return still works
    issued = replace(
        original.bind_line(original.lines[0].id, lot(), Decimal("5")).mark_complete().mark_ready("Полка 1").mark_issued(),
        status=FulfillmentStatus.ISSUED,
    )
    with pytest.raises(FulfillmentValidationError, match="место возврата"):
        issued.mark_returned("")
    returned = issued.mark_returned("Стеллаж возврата")
    completed = returned.complete_return({
        returned.lines[0].id: (Decimal("2"), Decimal("1"), Decimal("0.5")),
    })

    assert completed.status is FulfillmentStatus.DONE
    assert completed.return_location == "Стеллаж возврата"
    assert completed.lines[0].returned_good == Decimal("2")
    assert completed.lines[0].defective_returned == Decimal("1")
    assert completed.lines[0].consumed == Decimal("1.5")
    with pytest.raises(FulfillmentValidationError, match="превышать"):
        returned.complete_return({
            returned.lines[0].id: (Decimal("4"), Decimal("2"), Decimal("0")),
        })


def test_deadline_is_required():
    with pytest.raises(FulfillmentValidationError, match="Укажите дедлайн"):
        FulfillmentRequest.create(
            number="REQ-26-000002", source_idempotency_key="k", source_fingerprint="f",
            requester="Технолог", purpose="591К.3", deadline=None, lines=(line(),),
            created_at=datetime(2026, 9, 22, 8, 0),
        )


def test_first_bind_closing_the_only_line_completes_the_kit_by_itself():
    original = request(line("3"))
    bound = original.bind_line(original.lines[0].id, lot(), Decimal("3"))

    assert bound.status is FulfillmentStatus.COMPLETE
    assert bound.fully_reserved
    assert bound.version == original.version + 1


def test_partial_pick_stays_underfilled_and_the_last_line_completes_the_kit():
    original = request(line("3"), replace(line("2"), name="Провод"))
    first = original.bind_line(original.lines[0].id, lot(1), Decimal("3"))
    assert first.status is FulfillmentStatus.UNDERFILLED
    # A lot that falls short splits the line: the remainder still waits, so no «Укомплектован».
    short = first.bind_line(first.lines[1].id, lot(2), Decimal("1"))
    assert short.status is FulfillmentStatus.UNDERFILLED
    assert [item.covered for item in short.lines] == [True, True, False]
    with pytest.raises(FulfillmentValidationError, match="не закрыто позиций — 1 \\(Провод\\)"):
        short.mark_complete()
    complete = short.bind_line(short.lines[2].id, lot(3), Decimal("1"))
    assert complete.status is FulfillmentStatus.COMPLETE


def test_off_book_mark_on_the_last_open_line_completes_the_kit():
    original = request(line("3"), replace(line("2"), name="Провод"))
    first = original.bind_line(original.lines[0].id, lot(1), Decimal("3"))
    complete = first.mark_off_book(first.lines[1].id)

    assert complete.status is FulfillmentStatus.COMPLETE
    assert complete.clear_off_book(complete.lines[1].id).status is FulfillmentStatus.UNDERFILLED


def test_unbinding_rolls_an_automatically_complete_kit_back_and_forgets_nothing_else():
    original = request(line("3"), replace(line("2"), name="Провод"))
    first = original.bind_line(original.lines[0].id, lot(1), Decimal("3"))
    complete = first.bind_line(first.lines[1].id, lot(2), Decimal("2"))
    released = complete.unbind_line(complete.lines[0].id)

    assert released.status is FulfillmentStatus.UNDERFILLED
    assert released.handout_location is None
    assert [item.covered for item in released.lines] == [False, True]
    # Binding it again completes it again.
    assert released.bind_line(released.lines[0].id, lot(3), Decimal("3")).status is FulfillmentStatus.COMPLETE


def test_reserve_at_creation_keeps_the_request_new_and_the_manual_button_completes_it():
    original = request(line("3"))
    reserved = original.bind_line(original.lines[0].id, lot(), Decimal("3"), touch=False)

    assert reserved.status is FulfillmentStatus.NEW and reserved.fully_reserved
    complete = reserved.mark_complete()
    assert complete.status is FulfillmentStatus.COMPLETE
    # A late press on a kit already complete changes nothing.
    assert complete.mark_complete() is complete


def test_stage_dates_are_set_once_on_the_first_hit():
    t1, t2, t3, t4 = (datetime(2026, 9, 22, hour, 0) for hour in (9, 10, 11, 12))
    original = request(line("3"))
    assert original.stamped(t1).at_work is None
    bound = original.bind_line(original.lines[0].id, lot(), Decimal("3")).stamped(t1)
    complete = bound.mark_complete().stamped(t2)
    assert complete.at_work == t1  # «Укомплектован» by the bind at t1; the stamp is not moved
    ready = complete.mark_ready("1A1").stamped(t3)
    # the full issue closes the kit: ВЫДАНА and ЗАКРЫТА at the same instant
    closed = ready.mark_issued().stamped(t4)

    assert (closed.at_work, closed.at_picked, closed.at_issued, closed.at_closed) == (t1, t3, t4, t4)
    assert closed.at_returned is None
    assert closed.status is FulfillmentStatus.DONE
    assert closed.lines[0].consumed == Decimal("3")


def test_close_without_return_only_from_issued():
    original = request(line("3"))
    with pytest.raises(FulfillmentValidationError, match="выданный"):
        original.close_issued()


def test_unbinding_merges_free_rows_of_one_article_from_different_positions():
    """FF-6, issueMergeFreePlan_: rows of one article + name + unit fold together whatever position they came from."""
    first, second = line("3"), line("2")
    other = replace(line("4"), name="Провод")
    original = request(first, second, other)
    bound = original.bind_line(first.id, lot(1), Decimal("3"))
    released = bound.unbind_line(bound.lines[0].id)

    assert [(item.name, item.requirement) for item in released.lines] == [
        ("Разъём", Decimal("5")), ("Провод", Decimal("4")),
    ]
    assert released.lines[0].requirement_id == first.requirement_id


# ── Возврат отменённой заявки (владелец 17.11.2026) ─────────────────────


def _cancelled_after_pick():
    """A kit in work: line 1 got a lot (3 of 10 — split), line 2 waits; then cancelled (bindings wiped)."""
    first, second = line("10"), replace(line("4"), name="Провод")
    picked = request(first, second).bind_line(first.id, lot(1), Decimal("3")).stamped(datetime(2026, 11, 13, 9, 0))
    cancelled = picked.cancel().stamped(datetime(2026, 11, 16, 12, 17))
    return picked, cancelled


def test_reopen_rebinds_the_given_lines_and_returns_to_underfilled():
    picked, cancelled = _cancelled_after_pick()
    bound_id = picked.lines[0].id
    assert cancelled.at_closed is not None and cancelled.lines[0].lot is None

    reopened = cancelled.reopen({bound_id: (lot(1), Decimal("3"))})

    assert reopened.status is FulfillmentStatus.UNDERFILLED
    assert reopened.version == cancelled.version + 1
    assert reopened.at_closed is None and reopened.at_work == picked.at_work
    assert [(item.id, item.lot, item.reserved, item.requirement) for item in reopened.lines] == [
        (bound_id, lot(1), Decimal("3"), Decimal("3")),
        (picked.lines[1].id, None, Decimal("0"), Decimal("7")),
        (picked.lines[2].id, None, Decimal("0"), Decimal("4")),
    ]
    assert reopened.shortfall_note is None and "−7" in reopened.shortfall
    # The picker still presses «Укомплектован»: the waiting lines keep it from that.
    with pytest.raises(FulfillmentValidationError, match="не закрыто позиций — 2"):
        reopened.mark_complete()


def test_reopen_without_bindings_waits_and_a_never_worked_kit_is_new():
    _picked, cancelled = _cancelled_after_pick()
    assert cancelled.reopen({}).status is FulfillmentStatus.UNDERFILLED
    fresh = request(line()).cancel()
    reopened = fresh.reopen({})
    assert reopened.status is FulfillmentStatus.NEW and all(item.waiting for item in reopened.lines)


def test_reopen_refusals():
    picked, cancelled = _cancelled_after_pick()
    bound_id = picked.lines[0].id
    with pytest.raises(FulfillmentValidationError, match="только отменённую заявку"):
        picked.reopen({})
    with pytest.raises(FulfillmentValidationError, match="Позиция заявки не найдена"):
        cancelled.reopen({UUID(int=7): (lot(1), Decimal("3"))})
    # Never a part of the line: the reserve is the whole need the bind left on it.
    with pytest.raises(FulfillmentValidationError, match="не равен потребности"):
        cancelled.reopen({bound_id: (lot(1), Decimal("2"))})
    shelf = replace(cancelled, lines=(replace(cancelled.lines[0], off_book=True), *cancelled.lines[1:]))
    with pytest.raises(FulfillmentValidationError, match="уже есть отметка или партия"):
        shelf.reopen({bound_id: (lot(1), Decimal("3"))})