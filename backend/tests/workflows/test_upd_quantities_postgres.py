"""Opt-in real PostgreSQL proof that a quantity the storekeeper confirmed is not lost when two write the same УПД at once
(CI job migrations-pg): SQLite has one writer and shows nothing of it."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from threading import Event, Thread

from sqlalchemy import select, text

from app.modules.purchasing import upd_doubts, upd_scans
from app.modules.purchasing.infrastructure import SqlAlchemyPurchasingUnitOfWork, UpdLineRow
from app.shared.persistence import AuditEventRow
from tests.factories import Actor
from tests.references.test_record_archive_postgres import sessions  # noqa: F401 — fixture

NOW = datetime(2026, 12, 23, 10, 0)
FIRST, SECOND = Actor(name="Кладовщик Первый", department="Склад"), Actor(name="Кладовщик Второй", department="Склад")
NAME = "Разъём XH-2P"
KEY = upd_scans.document_id("20000000-0000-0000-0000-000000000771")
DOCUMENT = upd_scans.ScanDocument(
    file_key="20000000-0000-0000-0000-000000000771", file_name="УПД.pdf", folder="Склад", number="771", day=NOW.date(),
    seller_name="ООО «Элитан»", seller_inn="7801234567", basis="", pages=({
        "docKind": "UPD", "number": "771", "date": "20.10.2026", "sellerName": "ООО «Элитан»", "sellerInn": "7801234567",
        "lines": [{"seq": 1, "name": NAME, "unit": "шт", "qty": 20, "price": 5, "net": 50, "gross": 60}]},))


def write(sessions, document=DOCUMENT) -> None:  # noqa: F811
    with SqlAlchemyPurchasingUnitOfWork(sessions) as uow:
        assert upd_scans.import_scan(uow, document, lambda: b"%PDF-1.4", FIRST, NOW)["status"] in {"created", "updated"}
        uow.commit()


def confirm(sessions, quantity: str, actor: Actor) -> int:  # noqa: F811
    with SqlAlchemyPurchasingUnitOfWork(sessions) as uow:
        written = upd_scans.confirm_rows(uow, KEY, [upd_scans.Decision(NAME, 0, Decimal(quantity))], actor, NOW)
        uow.commit()
        return written


def at_once(sessions, first, second) -> None:  # noqa: F811
    """`second` runs while the transaction of `first` is open, and is seen waiting for its lock before it commits."""
    done, failed = Event(), []

    def run() -> None:
        try:
            second()
        except Exception as error:  # noqa: BLE001 — told to the test
            failed.append(error)
        finally:
            done.set()

    other = Thread(target=run, daemon=True)
    with SqlAlchemyPurchasingUnitOfWork(sessions) as uow:
        first(uow)
        uow.session.flush()
        other.start()
        waiting = text("SELECT count(*) FROM pg_locks WHERE NOT granted AND pg_backend_pid() = ANY(pg_blocking_pids(pid))")
        while not uow.session.scalar(waiting):
            assert not done.wait(0.05), f"the second writer did not wait: {failed}"
        uow.commit()
    other.join(20)
    assert done.is_set() and not failed, failed


def row(sessions) -> UpdLineRow:  # noqa: F811
    with sessions() as session:
        [found] = session.scalars(select(UpdLineRow).where(UpdLineRow.document_id == KEY))
        return found


def test_of_two_storekeepers_the_first_word_stays_and_is_written_once(sessions):  # noqa: F811
    write(sessions)
    answers = []
    at_once(sessions, lambda uow: upd_scans.confirm_rows(uow, KEY, [upd_scans.Decision(NAME, 0, Decimal(10))], FIRST, NOW),
            lambda: answers.append(confirm(sessions, "12", SECOND)))
    assert answers == [0]
    kept = row(sessions)
    assert kept.quantity == Decimal(10) and kept.fixes.count(upd_doubts.CONFIRMED) == 1 and FIRST.name in kept.fixes
    with sessions() as session:
        events = session.scalars(select(AuditEventRow.event_type).where(AuditEventRow.event_type.contains("scan_quantities")))
        assert len(list(events)) == 1


def test_a_new_writing_of_the_rows_waits_for_the_word_and_keeps_it(sessions):  # noqa: F811
    write(sessions)
    again = replace(DOCUMENT, basis="Счёт № 1")
    at_once(sessions, lambda uow: upd_scans.confirm_rows(uow, KEY, [upd_scans.Decision(NAME, 0, Decimal(10))], FIRST, NOW),
            lambda: write(sessions, again))
    assert row(sessions).quantity == Decimal(10) and upd_doubts.CONFIRMED in row(sessions).fixes


def test_the_word_waits_for_a_new_writing_and_goes_to_its_rows(sessions):  # noqa: F811
    write(sessions)
    again = replace(DOCUMENT, basis="Счёт № 1")
    answers = []
    at_once(sessions, lambda uow: upd_scans.import_scan(uow, again, lambda: b"%PDF-1.4", FIRST, NOW),
            lambda: answers.append(confirm(sessions, "10", SECOND)))
    assert answers == [1] and row(sessions).quantity == Decimal(10)
