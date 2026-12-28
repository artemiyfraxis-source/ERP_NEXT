"""Opt-in real PostgreSQL proof of «В архив» записи «Базы данных» (L15b); isolated schema in loopback erp_stock_test only (CI
job migrations-pg). What SQLite cannot show: the place label is a PostgreSQL concatenation, the usage search sets a
statement timeout inside its own read-only transaction and takes no advisory lock, an ETK document is plain JSON (a
non-breaking hyphen comes back from the driver as the character, the Python key folds it), the unique entry index refuses a
second «В архив» of the same record."""

from __future__ import annotations

import os
import time
from datetime import datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

from app.modules.references.application import (
    CreateRecordCommand, RecordArchiveCommand, archived_record_reasons, create_record, set_record_archived,
)
from app.modules.references.domain import ReferenceEntry, ReferenceKind, TechOperationTab
from app.modules.references.infrastructure import SqlAlchemyReferencesUnitOfWork
from app.modules.references.load_mirror import ACTOR
from app.modules.techcards.infrastructure import ProjectTechcardRow
from app.modules.warehouse.domain import StockLot
from app.modules.warehouse.infrastructure import SqlAlchemyWarehouseUnitOfWork
from app.shared.persistence import create_schema
from app.workflows.reference_usage import record_usage
from tests.references.test_etk_pass_refdata_1222 import CONTACT, WAIT, n1, outside_a_container, postgres, script, waits_for_lock  # noqa: F401

NOW = datetime(2026, 12, 22, 10, 0)
ADVISORY_HELD = text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND pid = pg_backend_pid()")
# a connection of this test (`sessions` names them all alike) waits for a lock that another one holds
ONE_WAITS_FOR_ANOTHER = text(
    "SELECT count(*) FROM pg_stat_activity AS second JOIN pg_stat_activity AS first USING (application_name)"
    " WHERE application_name = current_setting('application_name') AND first.pid = ANY (pg_blocking_pids(second.pid))")


@pytest.fixture
def sessions():
    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        pytest.skip("ERP_TEST_POSTGRES_URL is not set («В архив» записей базы не проверен на PostgreSQL)")
    url = make_url(raw)
    if url.drivername not in {"postgresql", "postgresql+psycopg"} or url.host not in {"localhost", "127.0.0.1", "::1"} \
            or url.database != "erp_stock_test" or url.query:
        pytest.fail("Record archive tests require PostgreSQL on loopback, database erp_stock_test, no URL options")
    url = url.set(drivername="postgresql+psycopg")
    schema = f"erp_record_archive_{uuid4().hex}"
    options = {"connect_timeout": 5, "hostaddr": "::1" if url.host == "::1" else "127.0.0.1",
               "options": f"-cstatement_timeout=15000 -clock_timeout=10000 -cidle_in_transaction_session_timeout={2 * WAIT}000"}
    admin = create_engine(url, poolclass=NullPool, connect_args=options)
    engine = create_engine(url, poolclass=NullPool, isolation_level="READ COMMITTED",
                           connect_args={**options, "options": options["options"] + f" -csearch_path={schema}", "application_name": schema})
    created = False
    try:
        with admin.begin() as connection:
            connection.execute(CreateSchema(schema))
        created = True
        create_schema(engine)
        yield sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    finally:
        engine.dispose()
        if created:
            with admin.begin() as connection:
                connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


def _terminal(sessions, article: str):
    return create_record(CreateRecordCommand(
        tab=TechOperationTab.TERMINAL, fields={"terArticle": article, "terSeries": "Micro-Fit"}, actor=ACTOR, now=NOW,
    ), SqlAlchemyReferencesUnitOfWork(sessions))


def test_usage_names_places_by_their_postgres_labels_without_a_lock_and_archiving_goes_on(sessions):
    record = _terminal(sessions, "43030-0001")
    lot = StockLot.create(
        warehouse="ЦАР", grn="FRX.26.0000091", package="1", name="Контакт", article="430300001", item_type="Комплектующие",
        purpose="FRX.001", unit="шт", quantity=Decimal("10"), storage_location="1F4",
        source_receiving_ids=("20000000-0000-0000-0000-000000000001",))
    with SqlAlchemyWarehouseUnitOfWork(sessions) as uow:
        uow.warehouse.add(lot)
        uow.commit()
    with sessions() as session:
        session.add(ProjectTechcardRow(
            id=uuid4(), version=1, project="713К.4", item_index="КБ1", product_name="Жгут", source_calculation="",
            status="Выдана", revision=1, document={"operations": [{"inputs": [{"article": "43030\u20110001"}]}]},
            manual_operation_keys=[], created_at=NOW, updated_at=NOW))
        session.commit()

    class Watched(SqlAlchemyReferencesUnitOfWork):
        def __exit__(self, *args):
            self.locks = self.session.scalar(ADVISORY_HELD)
            return super().__exit__(*args)

    seen: list[Watched] = []
    found = record_usage(record.id, lambda: seen.append(Watched(sessions)) or seen[-1])

    assert found == {"places": ["партия FRX.26.0000091", "ЭТК 713К.4 поз. КБ1, выдана"], "total": 2, "complete": True}
    assert seen[0].locks == 0

    set_record_archived(RecordArchiveCommand(record_id=record.id, reason="дубль", actor=ACTOR, now=NOW, archive=True),
                        SqlAlchemyReferencesUnitOfWork(sessions))
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        assert archived_record_reasons(uow) == {record.id: "дубль"}
        key = str(record.id)
        with pytest.raises(IntegrityError):  # the unique index: one archive entry per record
            uow.references.add(ReferenceEntry(uuid4(), ReferenceKind.RECORD_ARCHIVE, key, key, "второй раз", 1))


def test_a_slow_search_stops_at_the_budget_and_says_so(sessions):
    record = _terminal(sessions, "SLOW-1")
    found = record_usage(record.id, lambda: SqlAlchemyReferencesUnitOfWork(sessions), budget=0.0)
    assert found["complete"] is False


# --- two sessions (review r1 of #1558): «В архив» and a writer of the same record serialise on its registry row ---

def _lot_of(sessions):
    lot = StockLot.create(
        warehouse="ЦАР", grn="FRX.26.0000092", package="2", name="Контакт", article="RACE-1", item_type="Комплектующие",
        purpose="FRX.001", unit="шт", quantity=Decimal("10"), storage_location="1F4",
        source_receiving_ids=("20000000-0000-0000-0000-000000000001",))
    with SqlAlchemyWarehouseUnitOfWork(sessions) as uow:
        uow.warehouse.add(lot)
        uow.commit()
    return lot


def _writers(sessions, record_id):
    from app.modules.references.application import (
        EditRecordCommand, FieldEdit, LinkStockCommand, MoveRecordCommand, edit_record, link_stock_article, move_record,
    )
    from app.modules.references.domain import StockArticle
    lot = _lot_of(sessions)
    article = StockArticle(lot_id=lot.id, warehouse="ЦАР", grn=lot.grn, package=lot.package, article="RACE-1", name="Контакт")
    return {
        "правка": lambda: edit_record(EditRecordCommand(record_id=record_id, edits=(FieldEdit("terSeries", "Micro-Fit", "XH"),),
                                                        actor=ACTOR, now=NOW), SqlAlchemyReferencesUnitOfWork(sessions)),
        "перенос": lambda: move_record(MoveRecordCommand(record_id, TechOperationTab.LUG, ACTOR, NOW),
                                       SqlAlchemyReferencesUnitOfWork(sessions)),
        "привязка склада": lambda: link_stock_article(LinkStockCommand(article=article, actor=ACTOR, now=NOW, record_id=record_id),
                                                      SqlAlchemyReferencesUnitOfWork(sessions)),
    }


class _Paused(SqlAlchemyReferencesUnitOfWork):
    """The real unit of work, stopped before its commit (its locks held) until the test lets it go."""

    def __init__(self, sessions, reached, release):
        super().__init__(sessions)
        self.reached, self.release = reached, release

    def commit(self):
        self.reached.set()
        assert self.release.wait(2 * WAIT)
        super().commit()


def _run(target, outcome):
    import threading
    thread = threading.Thread(target=lambda: outcome.append(_attempt(target)))
    thread.start()
    return thread


def _comes_to_the_lock(sessions, second, outcome, release):
    """Until PostgreSQL shows the second writer waiting for a lock the first one holds. A pause instead of it proves nothing: on a busy runner the second one may not have read
    its row yet when the pause is over; it then comes after the first instead of waiting behind it (CI, 26.12.2026)."""
    deadline = time.monotonic() + WAIT
    with sessions.kw["bind"].connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        while second.is_alive() and time.monotonic() < deadline:
            if connection.scalar(ONE_WAITS_FOR_ANOTHER):
                return
            time.sleep(0.02)
    late = second.is_alive()
    release.set()  # the first one goes on: nobody is left holding locks behind a red test
    second.join(WAIT)
    pytest.fail(f"the second writer has not come to a lock of the first in {WAIT} s: {outcome}" if late
                else f"the second writer did not wait for the first: {outcome}")


@pytest.mark.parametrize("writer", ["правка", "перенос", "привязка склада", "строка загрузки"])
def test_a_writer_that_meets_an_archive_in_progress_waits_and_is_refused(sessions, writer):
    import threading
    from app.modules.references.application import ARCHIVED_EDIT_REASON
    from app.modules.references.domain import ReferenceValidationError
    from app.modules.references.importers import ARCHIVED_REASON, import_rows
    from app.shared.bulk_import import ImportRowIn
    article = f"RACE-{writer}"
    record = _terminal(sessions, article)
    writers = _writers(sessions, record.id)
    writers["строка загрузки"] = lambda: import_rows("ter", SqlAlchemyReferencesUnitOfWork(sessions), [
        ImportRowIn(fields={"terArticle": article, "terSeries": "XH"})], ACTOR, NOW, dry_run=False)
    reached, release = threading.Event(), threading.Event()
    archived: list[object] = []
    archiving = _run(lambda: set_record_archived(  # the real «В архив», stopped before its commit
        RecordArchiveCommand(record_id=record.id, reason="дубль", actor=ACTOR, now=NOW, archive=True),
        _Paused(sessions, reached, release)), archived)
    assert reached.wait(15)
    outcome: list[object] = []
    writing = _run(writers[writer], outcome)
    _comes_to_the_lock(sessions, writing, outcome, release)  # of the archive's row — it did not write the record before it
    release.set()
    archiving.join(15)
    writing.join(15)
    assert isinstance(archived[0], dict) and archived[0]["archived"] is True
    [result] = outcome
    if writer == "строка загрузки":
        assert [item.reason for item in result.refused] == [ARCHIVED_REASON] and not result.updated
    else:
        assert isinstance(result, ReferenceValidationError) and str(result) == ARCHIVED_EDIT_REASON
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        stored = uow.tech_operations.get(record.id)
        assert stored.tab == TechOperationTab.TERMINAL and stored.fields["terSeries"] == "Micro-Fit"
        assert not uow.stock_links.list(record_id=record.id, limit=5)


def test_an_archive_that_meets_an_edit_in_progress_comes_after_it(sessions):
    import threading
    from app.modules.references.application import EditRecordCommand, FieldEdit, edit_record
    record = _terminal(sessions, "RACE-AFTER")
    reached, release = threading.Event(), threading.Event()
    edited: list[object] = []
    editing = _run(lambda: edit_record(  # the real edit, stopped before its commit
        EditRecordCommand(record_id=record.id, edits=(FieldEdit("terSeries", "Micro-Fit", "XH"),), actor=ACTOR, now=NOW),
        _Paused(sessions, reached, release)), edited)
    assert reached.wait(15)
    outcome: list[object] = []
    command = RecordArchiveCommand(record_id=record.id, reason="дубль", actor=ACTOR, now=NOW, archive=True)
    archiving = _run(lambda: set_record_archived(command, SqlAlchemyReferencesUnitOfWork(sessions)), outcome)
    _comes_to_the_lock(sessions, archiving, outcome, release)
    release.set()
    editing.join(15)
    archiving.join(15)
    assert not isinstance(edited[0], Exception), edited[0]
    assert isinstance(outcome[0], dict) and outcome[0]["archived"] is True  # edited, then archived: never the other way
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        assert uow.tech_operations.get(record.id).fields["terSeries"] == "XH"
        assert archived_record_reasons(uow) == {record.id: "дубль"}


def test_the_hold_is_no_key_update_a_foreign_key_check_does_not_wait_on_it(sessions):
    """`FOR NO KEY UPDATE`: the lock a foreign-key check of an unrelated insert takes on the record (`FOR KEY SHARE` — a
    stock link, a journal row pointing at it) is granted at once; a second holder is not."""
    from sqlalchemy.exc import OperationalError
    from app.modules.references.infrastructure import ReferenceRecordRow
    from sqlalchemy import select
    record = _terminal(sessions, "RACE-FK")
    holder = SqlAlchemyReferencesUnitOfWork(sessions).__enter__()
    try:
        holder.tech_operations.hold(record.id)
        with sessions() as other:
            assert other.scalar(select(ReferenceRecordRow.id).where(ReferenceRecordRow.id == record.id)
                                .with_for_update(read=True, key_share=True, nowait=True)) == record.id
        with sessions() as other, pytest.raises(OperationalError):
            other.scalar(select(ReferenceRecordRow.id).where(ReferenceRecordRow.id == record.id)
                         .with_for_update(key_share=True, nowait=True))
    finally:
        holder.__exit__(None, None, None)


def _edit(sessions, record_id, field, old, value, uow=None):
    from app.modules.references.application import EditRecordCommand, FieldEdit, edit_record
    return edit_record(EditRecordCommand(record_id=record_id, edits=(FieldEdit(field, old, value),), actor=ACTOR, now=NOW),
                       uow or SqlAlchemyReferencesUnitOfWork(sessions))


def _wires(sessions, *colours):
    return [create_record(CreateRecordCommand(tab=TechOperationTab.WIRE, actor=ACTOR, now=NOW, fields={
        "Марка": "ПВАМ 3,33", "Цвет": colour, "Масса, г/м": "1", "Стандарт": "ТУ 1"}), SqlAlchemyReferencesUnitOfWork(sessions))
        for colour in colours]


@pytest.mark.parametrize("same_row", [True, False], ids=["одна строка", "два цвета марки"])
def test_two_edits_at_once_keep_both_changes_and_never_deadlock(sessions, same_row):
    import threading
    red, blue = _wires(sessions, "красный", "синий")
    for first, second in ((red, red if same_row else blue), (blue, blue if same_row else red)):
        with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
            before = uow.tech_operations.get(first.id).fields
        reached, release = threading.Event(), threading.Event()
        done: list[object] = []
        one = _run(lambda: _edit(sessions, first.id, "Масса, г/м", before["Масса, г/м"], before["Масса, г/м"] + "1",
                                 _Paused(sessions, reached, release)), done)
        assert reached.wait(15)
        two = _run(lambda: _edit(sessions, second.id, "Стандарт", before["Стандарт"], before["Стандарт"] + "1"), done)
        _comes_to_the_lock(sessions, two, done, release)
        release.set()
        one.join(15)
        two.join(15)
        assert len(done) == 2 and not [item for item in done if isinstance(item, Exception)], done
        with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
            for record in (red, blue):  # the second edit read the row as the first one left it
                fields = uow.tech_operations.get(record.id).fields
                assert (fields["Масса, г/м"], fields["Стандарт"]) == (before["Масса, г/м"] + "1", before["Стандарт"] + "1")


def test_a_reload_that_meets_an_edit_in_progress_waits_and_keeps_the_edited_row(sessions):
    import threading
    record = _terminal(sessions, "RACE-RELOAD")
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:  # a row the mirror brought: a reload replaces it unless edited
        from app.modules.references.infrastructure import TerminalRecordRow
        uow.session.get(TerminalRecordRow, record.id).edited_in_erp = False
        uow.commit()

    def reload():
        with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
            uow.tech_operations.replace((), schema_version=14, source_updated_at=None, imported_at=NOW, preserve_erp_edits=True)
            uow.commit()
        return "reloaded"
    reached, release = threading.Event(), threading.Event()
    done: list[object] = []
    editing = _run(lambda: _edit(sessions, record.id, "terSeries", "Micro-Fit", "XH", _Paused(sessions, reached, release)), done)
    assert reached.wait(15)
    reloading = _run(reload, done)
    _comes_to_the_lock(sessions, reloading, done, release)
    release.set()
    editing.join(15)
    reloading.join(15)
    assert len(done) == 2 and not [item for item in done if isinstance(item, Exception)], done
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        assert uow.tech_operations.get(record.id).fields["terSeries"] == "XH"


def test_a_row_read_before_the_hold_is_read_again_after_it(sessions):
    from app.modules.references.infrastructure import TerminalRecordRow
    record = _terminal(sessions, "RACE-FRESH")
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        kept = uow.session.get(TerminalRecordRow, record.id)  # held by the caller, so the session keeps its old cells
        _edit(sessions, record.id, "terSeries", "Micro-Fit", "XH")
        assert uow.tech_operations.get(record.id).fields["terSeries"] == "Micro-Fit"
        uow.tech_operations.hold(record.id)
        assert uow.tech_operations.get(record.id).fields["terSeries"] == "XH" and kept is not None


def _connectors(sessions, article, count=3):
    return sorted((create_record(CreateRecordCommand(tab=TechOperationTab.COAX, actor=ACTOR, now=NOW, fields={
        "coaxArticle": article, "coaxWire": f"RG-{number}", "Заглубление контакта, мм": "0,5"}),
        SqlAlchemyReferencesUnitOfWork(sessions)) for number in range(count)), key=lambda record: str(record.id))


def _load(sessions, records, value, uow=None, dry_run=False):
    from app.modules.references.importers import import_rows
    from app.shared.bulk_import import ImportRowIn
    return import_rows("coax", uow or SqlAlchemyReferencesUnitOfWork(sessions), [ImportRowIn(fields={
        "coaxArticle": record.fields["coaxArticle"], "coaxWire": record.fields["coaxWire"],
        "Заглубление контакта, мм": value}) for record in records], ACTOR, NOW, dry_run=dry_run, limiter=None)


@pytest.mark.parametrize("other", ["правка", "привязка склада"])
def test_a_connector_load_and_a_writer_of_another_row_of_the_article_never_deadlock(sessions, other, monkeypatch):
    """The load names the rows of the article from the last id to the first and stops between two of them; the writer starts
    at the first: with the rows taken one by one each would hold what the other waits for."""
    import threading
    from app.modules.references import importers
    from app.modules.references.application import EditRecordCommand, FieldEdit, LinkStockCommand, edit_record, link_stock_article
    from app.modules.references.domain import StockArticle
    records = _connectors(sessions, f"LOAD-{len(other)}")
    lot = _lot_of(sessions)
    edits = (FieldEdit("Заглубление контакта, мм", "0,7", "0,9"),)
    run = {
        "правка": lambda: edit_record(EditRecordCommand(record_id=records[0].id, edits=edits, actor=ACTOR, now=NOW),
                                      SqlAlchemyReferencesUnitOfWork(sessions)),
        "привязка склада": lambda: link_stock_article(LinkStockCommand(
            article=StockArticle(lot_id=lot.id, warehouse="ЦАР", grn=lot.grn, package=lot.package, article="RACE-1", name="К"),
            actor=ACTOR, now=NOW, record_id=records[0].id, edits=edits), SqlAlchemyReferencesUnitOfWork(sessions)),
    }[other]
    reached, release = threading.Event(), threading.Event()
    loaded: list[object] = []
    written: list[object] = []
    begun: list[object] = []
    original = importers.row_savepoint

    def between_rows(uow):
        begun.append(uow)
        if len(begun) == 3:  # two rows written, the first id — the last of the file — is next
            reached.set()
            assert release.wait(2 * WAIT)
        return original(uow)
    monkeypatch.setattr(importers, "row_savepoint", between_rows)
    loading = _run(lambda: _load(sessions, records[::-1], "0,7"), loaded)
    assert reached.wait(20)
    writing = _run(run, written)
    _comes_to_the_lock(sessions, writing, written, release)
    release.set()
    loading.join(20)
    writing.join(20)
    monkeypatch.setattr(importers, "row_savepoint", original)
    assert not isinstance(loaded[0], Exception) and len(loaded[0].updated) == 3, loaded
    assert not isinstance(written[0], Exception), written  # it read what the load left («0,7») and wrote over it

    # the other way round: the writer first, the load waits for the whole article and does not overwrite what was written
    reached, release = threading.Event(), threading.Event()
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        now = uow.tech_operations.get(records[0].id).fields["Заглубление контакта, мм"]
    written, loaded = [], []
    writing = _run(lambda: edit_record(EditRecordCommand(record_id=records[0].id, actor=ACTOR, now=NOW, edits=(
        FieldEdit("Заглубление контакта, мм", now, "1,1"),)), _Paused(sessions, reached, release)), written)
    assert reached.wait(20)
    loading = _run(lambda: _load(sessions, records[::-1], "1,3"), loaded)
    _comes_to_the_lock(sessions, loading, loaded, release)
    release.set()
    writing.join(20)
    loading.join(20)
    assert not isinstance(written[0], Exception), written
    assert not loaded[0].updated and len(loaded[0].refused) == 3  # every row of the article was written by the edit
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        assert {uow.tech_operations.get(record.id).fields["Заглубление контакта, мм"] for record in records} == {"1,1"}


def test_a_waiting_edit_is_told_the_record_is_busy_and_a_dry_run_holds_nothing(sessions, monkeypatch):
    import threading
    from fastapi import HTTPException
    from app.modules.references import infrastructure
    from app.modules.references.api import _run_edit
    monkeypatch.setattr(infrastructure, "LOCK_WAIT", "700ms")
    records = _connectors(sessions, "BUSY-1")
    reached, release = threading.Event(), threading.Event()
    loaded: list[object] = []
    loading = _run(lambda: _load(sessions, records, "0,7", _Paused(sessions, reached, release)), loaded)
    assert reached.wait(20)
    with pytest.raises(HTTPException) as refused:
        _run_edit(lambda: _edit(sessions, records[0].id, "Заглубление контакта, мм", "0,5", "0,9"))
    assert refused.value.status_code == 409 and refused.value.detail == infrastructure.BUSY_REASON
    release.set()
    loading.join(20)

    statements: list[str] = []
    from sqlalchemy import event
    engine = sessions.kw["bind"]
    listen = lambda *args: statements.append(args[2])  # noqa: E731
    event.listen(engine, "before_cursor_execute", listen)
    try:
        assert len(_load(sessions, records, "0,8", dry_run=True).updated) == 3
        assert not [line for line in statements if "FOR NO KEY UPDATE" in line or "lock_timeout" in line]
        statements.clear()
        assert len(_load(sessions, records, "0,8").updated) == 3
    finally:
        event.remove(engine, "before_cursor_execute", listen)
    assert len([line for line in statements if "FOR NO KEY UPDATE" in line]) == 1  # one statement for the whole load
    whole = [line for line in statements if "FROM coax_connector_records" in line and "WHERE coax_connector_records.id =" not in line]
    assert len(whole) == 2, whole  # the base is read once before the rows are taken and once after, not per row


def test_a_new_colour_takes_the_rows_of_its_mark_before_its_own_identity(sessions):
    from sqlalchemy import event
    from app.modules.references.application import NewHookup, SaveGaugeCommand, save_gauge
    gauge = save_gauge(SaveGaugeCommand(gauge_id=None, awg="20", section_mm2="0,5", conductor_d_mm="", actor=ACTOR, now=NOW),
                       SqlAlchemyReferencesUnitOfWork(sessions))
    _wires(sessions, "красный")
    order: list[str] = []
    engine = sessions.kw["bind"]
    listen = lambda _c, _cur, statement, *_rest: order.append(  # noqa: E731
        "rows" if "FOR NO KEY UPDATE" in statement else "identity" if "pg_advisory_xact_lock" in statement else "")
    event.listen(engine, "before_cursor_execute", listen)
    try:
        create_record(CreateRecordCommand(tab=TechOperationTab.WIRE, actor=ACTOR, now=NOW, fields={"Марка": "ПВАМ 3,33", "Цвет": "синий"},
                      hookup=NewHookup(series="ПВАМ", gauge_id=gauge.id, insulation="", outer_d_mm="1,7", voltage_v="380",
                                       temp_min_c="", temp_max_c="", old=None)), SqlAlchemyReferencesUnitOfWork(sessions))
    finally:
        event.remove(engine, "before_cursor_execute", listen)
    assert [item for item in order if item][:2] == ["rows", "identity"]


# --- review r4 of #1558: the key changed while a load waited, the row deleted while an edit waited, the two file loads ---

def _behind(sessions, first, second):
    """`first` runs up to its commit and stops; `second` starts, waits for it, and goes on when `first` is let go."""
    import threading
    reached, release = threading.Event(), threading.Event()
    one, two = [], []
    ahead = _run(lambda: first(_Paused(sessions, reached, release)), one)
    assert reached.wait(20), one
    behind = _run(second, two)
    _comes_to_the_lock(sessions, behind, two, release)
    release.set()
    ahead.join(20)
    behind.join(20)
    assert not isinstance(one[0], Exception), one[0]
    return two[0]


def _ter_load(sessions, *rows, uow=None):
    from app.modules.references.importers import import_rows
    from app.shared.bulk_import import ImportRowIn
    return import_rows("ter", uow or SqlAlchemyReferencesUnitOfWork(sessions), [ImportRowIn(fields=row) for row in rows],
                       ACTOR, NOW, dry_run=False, limiter=None)


def _named(sessions, article):
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        return [row for row in uow.tech_operations.list(tab=TechOperationTab.TERMINAL, query="", limit=1000)
                if row.fields["terArticle"] == article]


def test_a_load_that_waited_for_a_rename_writes_neither_the_renamed_row_nor_a_second_one(sessions):
    from app.modules.references.application import EditRecordCommand, FieldEdit, edit_record
    from app.modules.references.importers import APPEARED_REASON
    from app.shared.bulk_import import STALE_REASON
    record = _terminal(sessions, "RENAME-X")
    report = _behind(
        sessions,
        lambda uow: edit_record(EditRecordCommand(record_id=record.id, actor=ACTOR, now=NOW, edits=(
            FieldEdit("terArticle", "RENAME-X", "RENAME-Y"),)), uow),
        lambda: _ter_load(sessions, {"terArticle": "RENAME-X", "terSeries": "XH"}, {"terArticle": "RENAME-Y", "terSeries": "PH"}))
    assert not isinstance(report, Exception), report
    assert not report.updated and not report.created
    assert {item.key: item.reason for item in report.refused} == {"RENAME-X": STALE_REASON, "RENAME-Y": APPEARED_REASON}
    [stored] = _named(sessions, "RENAME-Y")
    assert stored.id == record.id and stored.fields["terSeries"] == "Micro-Fit" and not _named(sessions, "RENAME-X")


@pytest.mark.parametrize("writer", ["правка", "архив", "строка загрузки"])
def test_a_writer_that_waited_for_a_reload_does_not_bring_the_deleted_row_back(sessions, writer):
    from app.modules.references.application import GONE_REASON
    from app.modules.references.domain import StaleRecordError
    from app.modules.references.infrastructure import TerminalRecordRow
    from app.shared.bulk_import import STALE_REASON
    record = _terminal(sessions, "GONE-1")
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        uow.session.get(TerminalRecordRow, record.id).edited_in_erp = False
        uow.commit()

    def reload(uow):
        with uow:
            uow.tech_operations.replace((), schema_version=14, source_updated_at=None, imported_at=NOW, preserve_erp_edits=True)
            uow.commit()
        return "reloaded"
    result = _behind(sessions, reload, {
        "правка": lambda: _edit(sessions, record.id, "terSeries", "Micro-Fit", "XH"),
        "архив": lambda: set_record_archived(RecordArchiveCommand(record_id=record.id, reason="дубль", actor=ACTOR, now=NOW, archive=True),
                                             SqlAlchemyReferencesUnitOfWork(sessions)),
        "строка загрузки": lambda: _ter_load(sessions, {"terArticle": "GONE-1", "terSeries": "XH"}),
    }[writer])
    if writer == "строка загрузки":
        assert [item.reason for item in result.refused] == [STALE_REASON]
    else:
        assert isinstance(result, StaleRecordError) and str(result) == GONE_REASON
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        assert uow.tech_operations.get(record.id) is None and not archived_record_reasons(uow)


def test_a_return_that_waited_for_an_edit_of_its_source_row_is_refused_and_shown_again(sessions):
    from dataclasses import replace
    from app.modules.references.application import RecordArchiveConflict, bring_up_to_date_plan
    red, blue = _wires(sessions, "красный", "синий")
    archive = lambda back, brought=None: set_record_archived(RecordArchiveCommand(  # noqa: E731
        record_id=blue.id, reason="проверка", actor=ACTOR, now=NOW, archive=not back, brought=brought), SqlAlchemyReferencesUnitOfWork(sessions))
    archive(False)
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:  # a colour that differed from its mark before the archive
        stored = uow.tech_operations.get(blue.id)
        uow.tech_operations.save(replace(stored, fields={**stored.fields, "Стандарт": "ТУ 9"}))
        uow.commit()

    def plan():
        with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
            return tuple((edit.field, edit.old, edit.value) for edit in bring_up_to_date_plan(uow.tech_operations.get(blue.id), uow, {blue.id}))
    shown = plan()
    assert shown == (("Стандарт", "ТУ 9", "ТУ 1"),)
    result = _behind(sessions, lambda uow: _edit(sessions, red.id, "Стандарт", "ТУ 1", "ТУ 2", uow), lambda: archive(True, shown))
    assert isinstance(result, RecordArchiveConflict)  # the cells the window showed are no longer what would be written
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        assert archived_record_reasons(uow) == {blue.id: "проверка"}
        assert uow.tech_operations.get(blue.id).fields["Стандарт"] == "ТУ 2"  # the edit wrote the archived colour too
    assert archive(True, plan())["archived"] is False


def _excel_file(sessions, value) -> bytes:
    """«Скачать для правки» with «Серия» of every row changed."""
    from app.modules.references.roundtrip import export_file
    from tests.references.test_roundtrip import _edited

    def edit(rows):
        for row in rows[1:]:
            row[rows[0].index("terSeries")] = value
    return _edited(export_file("ter", lambda: SqlAlchemyReferencesUnitOfWork(sessions), {}, NOW).content, edit)


def _excel_load(sessions, content, uow=None):
    from app.modules.references.roundtrip import import_file
    return import_file("ter", lambda: uow or SqlAlchemyReferencesUnitOfWork(sessions), content, ACTOR, NOW, dry_run=False)


def test_an_excel_file_waits_for_an_edit_and_does_not_overwrite_it(sessions):
    record = _terminal(sessions, "EXCEL-1")
    report = _behind(sessions, lambda uow: _edit(sessions, record.id, "terSeries", "Micro-Fit", "XH", uow),
                     lambda content=_excel_file(sessions, "PH"): _excel_load(sessions, content))
    assert not isinstance(report, Exception), report
    assert not report.updated and len(report.errors) == 1
    assert _named(sessions, "EXCEL-1")[0].fields["terSeries"] == "XH"
    # and an edit waits for the file, then is told its row has changed
    from app.modules.references.domain import StaleRecordError
    result = _behind(sessions, lambda uow, content=_excel_file(sessions, "PH"): _excel_load(sessions, content, uow),
                     lambda: _edit(sessions, record.id, "terSeries", "XH", "ZH"))
    assert isinstance(result, StaleRecordError)
    assert _named(sessions, "EXCEL-1")[0].fields["terSeries"] == "PH"


WIRES_FILE = {"version": 1, "gauges": [{"awg": "20", "section_mm2": 0.5, "conductor_dia_mm": None, "source": "т"}], "series": [{
    "key": "МГТФ", "aliases": [], "standard": None, "conductor_material": None, "insulation_material": None,
    "voltage_v": {"value": 250, "source": "т"}, "temp_min_c": None, "temp_max_c": None, "colors": None,
    "sizes": [{"mark": "МГТФ 0,5", "awg": "20", "section_mm2": 0.5, "strands": None, "conductor_dia_mm": None,
               "insulation_thickness_mm": None, "outer_dia_mm": {"value": 1.5, "source": "т"}}]}]}


def test_the_wires_file_takes_the_rows_before_the_sizes_and_waits_for_an_edit(sessions):
    from sqlalchemy import event
    from app.modules.references.importers import import_hookups
    record = create_record(CreateRecordCommand(tab=TechOperationTab.WIRE, actor=ACTOR, now=NOW, fields={
        "Марка": "МГТФ 0,5", "Цвет": "белый", "Сечение, мм2": "0,5", "Масса, г/м": "1"}), SqlAlchemyReferencesUnitOfWork(sessions))
    order: list[str] = []
    engine = sessions.kw["bind"]
    listen = lambda _c, _cur, statement, *_rest: order.append(  # noqa: E731
        "rows" if "FOR NO KEY UPDATE" in statement else "sizes" if statement.startswith("INSERT INTO wire_gauges") else "")
    event.listen(engine, "before_cursor_execute", listen)
    try:
        report = _behind(sessions, lambda uow: _edit(sessions, record.id, "Масса, г/м", "1", "2", uow),
                         lambda: import_hookups(SqlAlchemyReferencesUnitOfWork(sessions), WIRES_FILE, ACTOR, NOW))
    finally:
        event.remove(engine, "before_cursor_execute", listen)
    assert not isinstance(report, Exception) and report.changed, report
    assert [item for item in order if item] == ["rows", "rows", "sizes"]  # the edit's, the file's, then the new size
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        fields = uow.tech_operations.get(record.id).fields
    assert fields["Масса, г/м"] == "2"  # the edit is not lost under the file's cells


def test_a_rename_with_the_structure_takes_both_marks_at_once(sessions):
    from sqlalchemy import event
    from app.modules.references.application import EditRecordCommand, FieldEdit, NewHookup, SaveGaugeCommand, edit_record, save_gauge
    gauge = save_gauge(SaveGaugeCommand(gauge_id=None, awg="20", section_mm2="0,5", conductor_d_mm="", actor=ACTOR, now=NOW),
                       SqlAlchemyReferencesUnitOfWork(sessions))
    red, _blue = _wires(sessions, "красный", "синий")
    other = create_record(CreateRecordCommand(tab=TechOperationTab.WIRE, actor=ACTOR, now=NOW, fields={"Марка": "ПВАМ 5,55", "Цвет": "белый"}),
                          SqlAlchemyReferencesUnitOfWork(sessions))
    held: list[set] = []
    engine = sessions.kw["bind"]
    listen = lambda _c, _cur, statement, parameters, *_rest: "FOR NO KEY UPDATE" in statement and held.append(  # noqa: E731
        {str(value) for value in (parameters.values() if isinstance(parameters, dict) else parameters)})
    event.listen(engine, "before_cursor_execute", listen)
    try:
        edit_record(EditRecordCommand(record_id=red.id, actor=ACTOR, now=NOW, edits=(FieldEdit("Марка", "ПВАМ 3,33", "ПВАМ 5,55"),),
                    hookup=NewHookup(series="ПВАМ", gauge_id=gauge.id, insulation="", outer_d_mm="1,7", voltage_v="380",
                                     temp_min_c="", temp_max_c="", old=None)), SqlAlchemyReferencesUnitOfWork(sessions))
    finally:
        event.remove(engine, "before_cursor_execute", listen)
    assert {str(red.id), str(_blue.id), str(other.id)} <= held[0]
    assert all(later <= held[0] for later in held)  # nothing new is taken once something is held


@pytest.mark.parametrize("route", ["строки", "файл Excel"])
def test_the_import_routes_answer_409_while_the_rows_are_held(sessions, route, monkeypatch):
    import base64
    from fastapi.testclient import TestClient
    from app.main import app
    from app.modules.references import infrastructure
    from app.shared.http_auth import Principal, authenticated_principal
    monkeypatch.setattr(infrastructure, "LOCK_WAIT", "300ms")
    monkeypatch.setattr(app.state, "references_uow_factory", lambda: SqlAlchemyReferencesUnitOfWork(sessions), raising=False)
    monkeypatch.setitem(app.dependency_overrides, authenticated_principal, lambda: Principal(
        actor=ACTOR, email="admin@example.test", roles=frozenset({"admin"}), permissions={"erpref": "edit"}))
    record = _terminal(sessions, "ROUTE-1")
    client = TestClient(app)
    if route == "строки":
        send = lambda: client.post("/api/references/import/ter?dry_run=false", json={  # noqa: E731
            "rows": [{"fields": {"terArticle": "ROUTE-1", "terSeries": "XH"}}]})
    else:
        content = base64.b64encode(_excel_file(sessions, "XH")).decode("ascii")
        send = lambda: client.post("/api/references/import/ter/file?dry_run=false", json={"content_base64": content})  # noqa: E731
    holder = SqlAlchemyReferencesUnitOfWork(sessions).__enter__()
    try:
        holder.tech_operations.hold(record.id)
        answer = send()
    finally:
        holder.__exit__(None, None, None)
    assert answer.status_code == 409 and answer.json()["detail"] == infrastructure.BUSY_REASON, answer.text
    assert _named(sessions, "ROUTE-1")[0].fields["terSeries"] == "Micro-Fit"
    assert send().status_code == 200
    assert _named(sessions, "ROUTE-1")[0].fields["terSeries"] == "XH"


# --- review r5 of #1558: keys a load adds, a new КОАКС row, a production script that locks whole tables ---

def test_two_loads_of_one_new_key_give_one_row(sessions):
    from app.modules.references.importers import APPEARED_REASON
    report = _behind(sessions, lambda uow: _ter_load(sessions, {"terArticle": "NEW-2"}, {"terArticle": "NEW-1"}, uow=uow),
                     lambda: _ter_load(sessions, {"terArticle": "NEW-1", "terSeries": "XH"}, {"terArticle": "NEW-2"}, {"terArticle": "NEW-3"}))
    assert not isinstance(report, Exception), report
    assert report.created == ["NEW-3"]
    assert {item.key: item.reason for item in report.refused} == {"NEW-1": APPEARED_REASON, "NEW-2": APPEARED_REASON}
    assert [len(_named(sessions, f"NEW-{number}")) for number in (1, 2, 3)] == [1, 1, 1]


def test_two_loads_of_one_terminal_by_two_signs_give_one_row(sessions):
    """«…P0.6» and «…P0,6» are one contact: the second load waits for the row of the first and is refused (review of #1673)."""
    report = _behind(sessions, lambda uow: _ter_load(sessions, {"terArticle": "SXH-009T-P0.6"}, uow=uow),
                     lambda: _ter_load(sessions, {"terArticle": "SXH-009T-P0,6"}, {"terArticle": "NEW-5"}))
    assert not isinstance(report, Exception), report
    assert report.created == ["NEW-5"]
    assert {item.key: item.reason for item in report.refused} == {"SXH-009T-P0,6": "в базе есть «SXH-009T-P0.6» — напишите артикул так же"}
    assert (len(_named(sessions, "SXH-009T-P0.6")), len(_named(sessions, "SXH-009T-P0,6"))) == (1, 0)


@pytest.mark.parametrize("load_first", [True, False])
def test_a_load_and_a_new_record_of_one_key_give_one_row(sessions, load_first):
    from app.modules.references.domain import ReferenceValidationError
    from app.modules.references.importers import APPEARED_REASON
    def create(uow=None):
        return create_record(CreateRecordCommand(tab=TechOperationTab.TERMINAL, fields={"terArticle": "NEW-9", "terSeries": "XH"}, actor=ACTOR, now=NOW),
                             uow or SqlAlchemyReferencesUnitOfWork(sessions))
    if load_first:
        result = _behind(sessions, lambda uow: _ter_load(sessions, {"terArticle": "NEW-9"}, uow=uow), create)
        assert isinstance(result, ReferenceValidationError) and "уже есть в базе" in str(result)
    else:
        result = _behind(sessions, create, lambda: _ter_load(sessions, {"terArticle": "NEW-9"}))
        assert [item.reason for item in result.refused] == [APPEARED_REASON]
    assert len(_named(sessions, "NEW-9")) == 1


def test_a_new_connector_row_waits_for_the_article_and_reaches_its_archived_row(sessions):
    depth = "Заглубление контакта, мм"
    one, shelved = _connectors(sessions, "FORM-1", 2)
    set_record_archived(RecordArchiveCommand(record_id=shelved.id, reason="дубль", actor=ACTOR, now=NOW, archive=True),
                        SqlAlchemyReferencesUnitOfWork(sessions))
    created = _behind(
        sessions, lambda uow: _edit(sessions, one.id, depth, "0,5", "0,7", uow),
        lambda: create_record(CreateRecordCommand(tab=TechOperationTab.COAX, actor=ACTOR, now=NOW, fields={
            "coaxArticle": "FORM-1", "coaxWire": "RG-99", "Частота до, ГГц": "6"}), SqlAlchemyReferencesUnitOfWork(sessions)))
    assert not isinstance(created, Exception), created
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        fields = uow.tech_operations.get(shelved.id).fields
    assert fields[depth] == "0,7"  # the edit's; the new row says nothing of it


def _reload(uow):
    with uow:
        uow.tech_operations.replace((), schema_version=14, source_updated_at=None, imported_at=NOW, preserve_erp_edits=True)
        uow.commit()
    return "reloaded"


NEW_LUG = "НШВИ 0.34-8"  # the group «N1» adds it
OLD_LUG = "РПИ-М 2.5 (4.8)"  # and writes its cells


# the script's group → its base, a row it writes, a new row a person adds, a cell the script writes
GROUPS = {"N1": (TechOperationTab.LUG, OLD_LUG, NEW_LUG, ("lug", NEW_LUG, "terStrip", "10")),
          "общая": (TechOperationTab.TERMINAL, CONTACT, "NEW-T", ("ter", CONTACT, "terStrip", "2,5 - 3,0"))}


def _row_of(sessions, tab, article):
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        return next(row for row in uow.tech_operations.list(tab=tab, query="", limit=1000) if row.fields["terArticle"] == article)


def _others(sessions, group):
    """What a person or a job does to the same rows while the script runs."""
    fresh = lambda uow: uow or SqlAlchemyReferencesUnitOfWork(sessions)  # noqa: E731
    tab, article, added, _cell = GROUPS[group]
    row = _row_of(sessions, tab, article)
    return {
        "правка": lambda uow=None: _edit(sessions, row.id, "terMaxCurrent", row.fields.get("terMaxCurrent", ""), "9", fresh(uow)),
        "архив": lambda uow=None: set_record_archived(RecordArchiveCommand(
            record_id=row.id, reason="дубль", actor=ACTOR, now=NOW, archive=True), fresh(uow)),
        "новая запись": lambda uow=None: create_record(CreateRecordCommand(
            tab=tab, fields={"terArticle": added, "terSeries": "XH", "Тип разъема": "Обжимная клемма"}, actor=ACTOR, now=NOW), fresh(uow)),
        "загрузка": lambda uow=None: _two_loaded(fresh(uow), tab, added, article),
        "зеркало": lambda uow=None: _reload(fresh(uow)),
    }


def _two_loaded(uow, tab, *articles):
    from app.modules.references.importers import import_rows
    from app.shared.bulk_import import ImportRowIn
    return import_rows(tab.value, uow, [ImportRowIn(fields={"terArticle": article, "terMaxCurrent": "9"}) for article in articles],
                       ACTOR, NOW, dry_run=False, limiter=None)


OTHERS = ["правка", "архив", "новая запись", "загрузка", "зеркало"]


def _no_lock_error(result):
    from sqlalchemy.exc import DBAPIError
    assert not isinstance(result, DBAPIError), result


@pytest.mark.parametrize("group", list(GROUPS))
@pytest.mark.parametrize("other", OTHERS)
def test_a_script_that_locks_the_tables_first_meets_no_cycle(postgres, n1, monkeypatch, capsys, other, group):  # noqa: F811
    """`docs/data/«БД — проход ЭТК 22.12 запись в прод.py»` (#1593): ACCESS EXCLUSIVE on the tables, then `import_rows` /
    `edit_record`, which take the registry rows and the identities. Whoever comes meanwhile waits holding neither."""
    import threading
    locked, go = threading.Event(), threading.Event()
    real = script.apply_plan

    def paused(*args, **kwargs):  # the tables are locked, nothing is written yet
        locked.set()
        assert go.wait(2 * WAIT)
        return real(*args, **kwargs)
    run = _others(postgres.sessions, group)[other]
    monkeypatch.setattr(script, "apply_plan", paused)
    wrote, done = [], []
    writer = _run(lambda: postgres.write(group), wrote)
    assert locked.wait(20)
    behind = _run(run, done)
    assert waits_for_lock(postgres)
    go.set()
    writer.join(40)
    behind.join(40)
    assert not isinstance(wrote[0], Exception) and wrote[0][0] == 0, (wrote, capsys.readouterr().out)
    _no_lock_error(done[0])
    tab, article, field, value = GROUPS[group][3]
    assert postgres.rows()[(tab, article)][field] == value


@pytest.mark.parametrize("group", list(GROUPS))
@pytest.mark.parametrize("other", OTHERS)
def test_the_same_script_that_comes_second_waits_and_meets_no_cycle(postgres, n1, capsys, other, group):  # noqa: F811
    run = _others(postgres.sessions, group)[other]
    import threading
    reached, release = threading.Event(), threading.Event()
    done, wrote = [], []
    ahead = _run(lambda: run(_Paused(postgres.sessions, reached, release)), done)
    assert reached.wait(20)
    writer = _run(lambda: postgres.write(group), wrote)
    assert waits_for_lock(postgres)
    release.set()
    ahead.join(40)
    writer.join(40)
    assert not isinstance(done[0], Exception), done[0]
    out = capsys.readouterr().out
    assert "справочник сейчас правят" not in out  # neither a deadlock nor a timeout
    changed = {"N1": ("архив", "новая запись", "загрузка"), "общая": ("архив",)}[group]  # what the group expects of its rows
    assert (wrote[0][0] == 0) == (other not in changed), (wrote, out)


def _half_way(sessions):
    """A command stopped after its first read of a record (or after the lock of its new key): one table is open, the list
    of every base is still to be read."""
    fresh = lambda: SqlAlchemyReferencesUnitOfWork(sessions)  # noqa: E731
    row = _row_of(sessions, TechOperationTab.TERMINAL, "SXH-001T-P0.6")
    archive = lambda back: set_record_archived(RecordArchiveCommand(  # noqa: E731
        record_id=row.id, reason="дубль", actor=ACTOR, now=NOW, archive=not back, brought=() if back else None), fresh())

    def preview():
        from app.workflows.etk_refresh import reissue_preview
        return reissue_preview(row.id, fresh, None)
    return {
        "новый контакт": ("lock_identities", None, lambda: create_record(CreateRecordCommand(
            tab=TechOperationTab.TERMINAL, fields={"terArticle": "NEW-T", "terSeries": "XH"}, actor=ACTOR, now=NOW), fresh())),
        "смена артикула": ("get", None, lambda: _edit(sessions, row.id, "terArticle", "SXH-001T-P0.6", "SXH-001T-P0.7")),
        "в архив": ("get", None, lambda: archive(False)),
        "возврат": ("get", lambda: archive(False), lambda: archive(True)),
        "окно архива": ("get", None, preview),
    }


@pytest.mark.parametrize("other", ["новый контакт", "смена артикула", "в архив", "возврат", "окно архива"])
def test_a_script_that_locks_two_tables_meets_no_command_half_way(postgres, monkeypatch, capsys, other):  # noqa: F811
    """The group «общая» locks `coax_dia_records`, then waits for `terminal_records`; a command that has read a contact goes
    on to the list of every base — it must have opened `coax_dia_records` before."""
    import threading
    from app.modules.references.infrastructure import SqlAlchemyTechOperationRepository
    method, before, run = _half_way(postgres.sessions)[other]
    if before is not None:
        before()
    reached, release, ours = threading.Event(), threading.Event(), []
    real = getattr(SqlAlchemyTechOperationRepository, method)

    def stops(self, *args):
        result = real(self, *args)
        if ours and threading.get_ident() == ours[0] and not reached.is_set():
            reached.set()
            assert release.wait(2 * WAIT)
        return result
    monkeypatch.setattr(SqlAlchemyTechOperationRepository, method, stops)
    done, wrote = [], []
    ahead = _run(lambda: (ours.append(threading.get_ident()), run())[1], done)
    assert reached.wait(20), done
    writer = _run(lambda: postgres.write("общая"), wrote)
    assert waits_for_lock(postgres)
    release.set()
    ahead.join(40)
    writer.join(40)
    assert not isinstance(done[0], Exception), done[0]
    assert wrote[0][0] == 0, capsys.readouterr().out


# --- review r6 of #1558: an Excel file and another load meet on the keys they add ---

ARTICLE, SERIES = "Артикул контакта (REEL)", "Series"


def _file(sessions, tab, edit) -> bytes:
    from app.modules.references.roundtrip import export_file
    from tests.references.test_roundtrip import _edited
    return _edited(export_file(tab, lambda: SqlAlchemyReferencesUnitOfWork(sessions), {}, NOW).content, edit)


def _added(*rows):
    return lambda data: data.extend([[row.get(title, "") for title in data[0]] for row in rows])


@pytest.mark.parametrize("case", ["новые контакты", "смена артикула", "операции"])
def test_an_excel_file_and_another_load_of_the_same_keys_never_wait_for_each_other(sessions, case, monkeypatch):
    """The file names the keys as [B, A] by the sheet's own columns and stops between the two rows; the other load names
    [A, B]: with the keys locked row by row each would hold what the other waits for."""
    import threading
    from app.modules.references import roundtrip
    from app.modules.references.roundtrip import import_file
    tab = "op" if case == "операции" else "ter"
    if tab == "ter":
        for article in ("X-1", "X-2"):
            create_record(CreateRecordCommand(tab=TechOperationTab.TERMINAL, fields={ARTICLE: article, SERIES: "XH"}, actor=ACTOR, now=NOW),
                          SqlAlchemyReferencesUnitOfWork(sessions))
    else:
        create_record(CreateRecordCommand(tab=TechOperationTab.OPERATION, fields={"Номер": "X-1", "Название": "Резка"}, actor=ACTOR, now=NOW),
                      SqlAlchemyReferencesUnitOfWork(sessions))
    load = lambda content: import_file(tab, lambda: SqlAlchemyReferencesUnitOfWork(sessions), content, ACTOR, NOW, dry_run=False)  # noqa: E731
    if case == "новые контакты":
        content = _file(sessions, tab, _added({ARTICLE: "KEY-B", SERIES: "XH"}, {ARTICLE: "KEY-A", SERIES: "XH"}))
    elif case == "смена артикула":
        def renamed(data):
            for row, article in zip(data[1:], ("KEY-B", "KEY-A")):
                row[data[0].index(ARTICLE)] = article
        content = _file(sessions, tab, renamed)
    else:
        content = _file(sessions, tab, _added({"Номер": "KEY-B", "Название": "Б"}, {"Номер": "KEY-A", "Название": "А"}))
        back = _file(sessions, tab, _added({"Номер": "KEY-A", "Название": "А"}, {"Номер": "KEY-B", "Название": "Б"}))
    other = (lambda: load(back)) if tab == "op" else lambda: _ter_load(sessions, {"terArticle": "KEY-A"}, {"terArticle": "KEY-B"})
    reached, release, begun = threading.Event(), threading.Event(), []
    original = roundtrip._savepoint

    def between_rows(uow):
        begun.append(uow)
        if len(begun) == 2:
            reached.set()
            assert release.wait(2 * WAIT)
        return original(uow)
    monkeypatch.setattr(roundtrip, "_savepoint", between_rows)
    first, second = [], []
    ahead = _run(lambda: load(content), first)
    assert reached.wait(20), first
    behind = _run(other, second)
    _comes_to_the_lock(sessions, behind, second, release)
    release.set()
    ahead.join(30)
    behind.join(30)
    assert not isinstance(first[0], Exception) and not first[0].errors, first
    assert len(first[0].created) + len(first[0].updated) == 2
    assert not isinstance(second[0], Exception), second  # it saw the rows the file added and made no second ones
    assert not second[0].created


def test_a_structure_saved_while_the_file_waited_is_not_overwritten(sessions):
    from app.modules.references.application import NewHookup, SaveGaugeCommand, SaveHookupCommand, save_gauge, save_hookup
    gauge = save_gauge(SaveGaugeCommand(gauge_id=None, awg="20", section_mm2="0,5", conductor_d_mm="", actor=ACTOR, now=NOW),
                       SqlAlchemyReferencesUnitOfWork(sessions))
    red = create_record(CreateRecordCommand(tab=TechOperationTab.WIRE, actor=ACTOR, now=NOW, fields={"Марка": "ПВАМ 5,51", "Цвет": "красный"},
                        hookup=NewHookup(series="ПВАМ", gauge_id=gauge.id, insulation="", outer_d_mm="1,7", voltage_v="380",
                                         temp_min_c="", temp_max_c="", old=None)), SqlAlchemyReferencesUnitOfWork(sessions))
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        [wire] = uow.cable_structure.hookups()

    def edit(data):
        data[1][data[0].index("Материал жилы (серия)")] = "серебро"
    content = _file(sessions, "prov", edit)
    from app.modules.references.roundtrip import import_file
    report = _behind(
        sessions,
        lambda uow: save_hookup(SaveHookupCommand(
            record_id=red.id, series="ПВАМ", gauge_id=gauge.id, insulation="", outer_d_mm="1,7", voltage_v="380", temp_min_c="",
            temp_max_c="", old=wire, actor=ACTOR, now=NOW, conductor_material="медь"), uow),
        lambda: import_file("prov", lambda: SqlAlchemyReferencesUnitOfWork(sessions), content, ACTOR, NOW, dry_run=False))
    assert not isinstance(report, Exception), report
    assert not report.updated and "запись уже поменяли" in report.errors[0]["reason"]
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        assert uow.cable_structure.hookups()[0].conductor_material == "медь"


# --- after #1558: a preview, «+ Столбец», the wires' file ---

def test_a_preview_of_a_file_never_stands_in_the_way_of_a_real_load(sessions, monkeypatch):
    """The preview goes [B, A] row by row; it is rolled back, so the load of [A, B] neither waits for it nor fails."""
    import threading
    from app.modules.references import roundtrip
    create_record(CreateRecordCommand(tab=TechOperationTab.TERMINAL, fields={ARTICLE: "X-1", SERIES: "XH"}, actor=ACTOR, now=NOW),
                  SqlAlchemyReferencesUnitOfWork(sessions))
    content = _file(sessions, "ter", _added({ARTICLE: "KEY-B", SERIES: "XH"}, {ARTICLE: "KEY-A", SERIES: "XH"}))
    reached, release, begun = threading.Event(), threading.Event(), []
    original = roundtrip._savepoint

    def between_rows(uow):
        begun.append(uow)
        if len(begun) == 2:
            reached.set()
            assert release.wait(2 * WAIT)
        return original(uow)
    monkeypatch.setattr(roundtrip, "_savepoint", between_rows)
    seen = []
    preview = _run(lambda: roundtrip.import_file("ter", lambda: SqlAlchemyReferencesUnitOfWork(sessions), content, ACTOR, NOW, dry_run=True), seen)
    assert reached.wait(20), seen
    try:
        report = _attempt(lambda: _ter_load(sessions, {"terArticle": "KEY-A"}, {"terArticle": "KEY-B"}))
    finally:
        release.set()
    preview.join(20)
    assert not isinstance(report, Exception), report
    assert report.created == ["KEY-A", "KEY-B"]
    assert not isinstance(seen[0], Exception) and not seen[0].applied, seen


@pytest.mark.parametrize("column_first", [True, False])
def test_a_new_column_and_a_move_of_a_cable_wait_for_each_other_in_one_order(sessions, column_first):
    from app.modules.references.application import ColumnCommand, MoveRecordCommand, add_column, move_record
    from app.modules.references.application import custom_columns
    record = create_record(CreateRecordCommand(tab=TechOperationTab.CAB_MULTI, fields={"Марка": "КГ 3х1,5"}, actor=ACTOR, now=NOW),
                           SqlAlchemyReferencesUnitOfWork(sessions))
    create_record(CreateRecordCommand(tab=TechOperationTab.CAB_MULTI, fields={"Марка": "КГ 5х1,5"}, actor=ACTOR, now=NOW),
                  SqlAlchemyReferencesUnitOfWork(sessions))
    column = lambda uow=None: add_column(ColumnCommand(  # noqa: E731
        tab=TechOperationTab.CAB_MULTI, name="Барабан", actor=ACTOR, now=NOW), uow or SqlAlchemyReferencesUnitOfWork(sessions))
    move = lambda uow=None: move_record(MoveRecordCommand(record.id, TechOperationTab.CAB_LAN, ACTOR, NOW),  # noqa: E731
                                        uow or SqlAlchemyReferencesUnitOfWork(sessions))
    result = _behind(sessions, column, move) if column_first else _behind(sessions, move, column)
    assert not isinstance(result, Exception), result
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        assert "Барабан" in custom_columns(TechOperationTab.CAB_MULTI, uow)
        assert any(entry.kind == ReferenceKind.CABLE_KIND for entry in uow.references.list())
        assert uow.tech_operations.get(record.id).tab == TechOperationTab.CAB_LAN
        [other] = uow.tech_operations.list(tab=TechOperationTab.CAB_MULTI, query="", limit=10)
        assert "Барабан" in other.fields


@pytest.mark.parametrize("file_first", [True, False])
def test_the_wires_file_and_a_new_colour_give_one_row(sessions, file_first):
    from copy import deepcopy
    from app.modules.references.domain import ReferenceValidationError
    from app.modules.references.importers import import_hookups
    payload = deepcopy(WIRES_FILE)
    payload["series"][0]["colors"] = {"value": ["белый", "синий"], "source": "т"}
    create = lambda colour, uow=None: create_record(CreateRecordCommand(  # noqa: E731
        tab=TechOperationTab.WIRE, actor=ACTOR, now=NOW, fields={"Марка": "МГТФ 0,5", "Цвет": colour, "Сечение, мм2": "0,5"}),
        uow or SqlAlchemyReferencesUnitOfWork(sessions))
    create("белый")
    load = lambda uow=None: import_hookups(uow or SqlAlchemyReferencesUnitOfWork(sessions), payload, ACTOR, NOW)  # noqa: E731
    if file_first:
        result = _behind(sessions, load, lambda: create("синий"))
        assert isinstance(result, ReferenceValidationError) and "уже есть" in str(result)
    else:
        result = _behind(sessions, lambda uow: create("синий", uow), load)
        assert not isinstance(result, Exception), result
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        colours = [row.fields["Цвет"] for row in uow.tech_operations.list(tab=TechOperationTab.WIRE, query="", limit=100)]
    assert sorted(colours) == ["белый", "синий"]


def _attempt(run):
    try:
        return run()
    except Exception as error:  # noqa: BLE001 — the test reads what the writer got
        return error


# --- 0276: «одна деталь — одна действующая строка», two writers at once ---

FIRST, SECOND = "ГОНКА 2.5-4", "ГОНКА 2,5-4"  # one part by two signs
EXISTING = {FIRST: "ДРУГАЯ-1", SECOND: "ДРУГАЯ-2"}  # the row a writer edits


def _part_row(article: str, bag: str = ""):
    from app.modules.references.domain import TechOperationRecord
    from app.modules.references.technology import sync_schema_fields
    return TechOperationRecord.create(tab=TechOperationTab.TERMINAL, display_text=article, search_text="", source_sheet="", sort_key=article,
                                      fields=sync_schema_fields("ter", {ARTICLE: article, "Артикул контакта (BAG)": bag, SERIES: "XH"}), edited_in_erp=True)


def _part_writer(sessions, how: str, article: str):
    """One way to write the part, ready to run: the row it edits, the archived row it returns and the file it loads are made before the race. A command takes its locks
    first (`_check_unique`, `lock_new_identities`), a data script — `save` alone — none."""
    from dataclasses import replace
    from app.modules.references.application import EditRecordCommand, FieldEdit, edit_record
    from app.modules.references.importers import import_rows
    from app.modules.references.technology import terminal_parts
    from app.shared.bulk_import import ImportRowIn
    from tests.references.legacy_rows import plant
    beside = f"РЯДОМ-{EXISTING[article][-1]}"
    unit = lambda uow: uow or SqlAlchemyReferencesUnitOfWork(sessions)  # noqa: E731
    row = plant(sessions, _part_row(EXISTING[article])) if "правка" in how or "Excel" in how or "BAG" in how else \
        plant(sessions, _part_row(article), archived="дубль") if how == "возврат" else None
    if how.startswith("загрузка"):
        part = {"terArticle": EXISTING[article], "terArticleBag": article} if "BAG" in how else {"terArticle": article}
        rows = [ImportRowIn(fields=fields) for fields in (part, {"terArticle": beside})]
        return lambda uow=None: import_rows("lug" if "наконечник" in how else "ter", unit(uow), rows, ACTOR, NOW, dry_run=False, limiter=None)
    if how.startswith("Excel"):
        def renamed(data):
            next(line for line in data if line[data[0].index(ARTICLE)] == EXISTING[article])[data[0].index(ARTICLE)] = article
        content = _file(sessions, "ter", renamed if "правка" in how else _added({ARTICLE: article, SERIES: "XH"}, {ARTICLE: beside, SERIES: "XH"}))
        return lambda uow=None: _excel_load(sessions, content, uow)
    if how == "запись":
        return lambda uow=None: create_record(CreateRecordCommand(tab=TechOperationTab.LUG, fields={"terArticle": article, "terSeries": "XH"}, actor=ACTOR, now=NOW), unit(uow))
    if how.startswith("правка"):
        field = "terArticle" if "REEL" in how else "terArticleBag"
        return lambda uow=None: edit_record(EditRecordCommand(record_id=row.id, edits=(FieldEdit(field, row.fields[field], article),), actor=ACTOR, now=NOW), unit(uow))
    if how == "возврат":
        return lambda uow=None: set_record_archived(RecordArchiveCommand(record_id=row.id, reason="нужна", actor=ACTOR, now=NOW, archive=False, brought=()), unit(uow))
    written = _part_row(article) if row is None else replace(row, fields=_part_row(EXISTING[article], article).fields)
    assert set(terminal_parts({"terArticle": article})) <= set(terminal_parts(written.fields))

    def script(uow=None):
        with unit(uow) as held:
            held.tech_operations.save(written)
            held.commit()
    return script


SEEN, SO, AT_THE_INDEX = "уже есть в базе — «ГОНКА 2.5-4»", "в базе есть «ГОНКА 2.5-4» — напишите артикул так же", f"Деталь «{SECOND}» только что записали другой строкой"
ARCHIVE = "Вернуть нельзя: «ГОНКА 2,5-4» — та же деталь, что у действующей строки «ГОНКА 2.5-4»"


@pytest.mark.parametrize(("first", "second", "said"), [
    # the locks: the later one waits for the first and sees its row
    ("запись", "запись", SEEN), ("загрузка", "запись", SEEN), ("правка BAG", "запись", "уже есть в базе — «ДРУГАЯ-1» (артикул BAG «ГОНКА 2.5-4»)"), ("запись", "правка REEL", SEEN),
    ("запись", "правка BAG", "Артикул BAG «ГОНКА 2,5-4» уже есть в базе — «ГОНКА 2.5-4» в таблице «Наконечники»"),
    ("загрузка", "загрузка", SO), ("загрузка", "загрузка наконечников", "в базе есть «ГОНКА 2.5-4» в таблице «Терминалы» — вторую строку не создаю"),
    ("загрузка наконечников", "загрузка", SO), ("Excel", "Excel", SEEN), ("Excel", "загрузка", SO), ("загрузка", "Excel", SEEN), ("Excel", "запись", SEEN), ("запись", "Excel", SEEN),
    ("Excel, правка", "запись", SEEN), ("запись", "Excel, правка", SEEN), ("Excel, правка", "Excel, правка", SEEN),
    ("возврат", "возврат", ARCHIVE), ("возврат", "правка BAG", "Артикул BAG «ГОНКА 2,5-4» уже есть в базе — «ГОНКА 2.5-4»"),
    # no locks: the index
    ("скрипт", "запись", AT_THE_INDEX), ("запись", "скрипт", AT_THE_INDEX), ("скрипт", "загрузка", "появилась, пока загрузка ждала"), ("скрипт", "Excel", AT_THE_INDEX),
    ("скрипт, правка BAG", "возврат", AT_THE_INDEX),
    ("загрузка BAG", "загрузка BAG", "артикул BAG «ГОНКА 2,5-4» только что записали другой строкой — повторите загрузку")])
def test_two_writers_of_one_part_by_two_signs_one_wins_and_the_other_is_told(sessions, first, second, said):
    """The later one waits — for the locks, or for the index where one of the two is a script — and is refused in words (422), not with an error of the server. Of a file only
    the row of the part is refused, the one beside it is written."""
    from fastapi import HTTPException
    from app.modules.references.api import _run_edit
    from app.modules.references.infrastructure import terminal_key_drift
    from app.modules.references.technology import terminal_parts
    ahead, behind = _part_writer(sessions, first, FIRST), _part_writer(sessions, second, SECOND)
    result = _behind(sessions, ahead, lambda: _run_edit(behind))
    if second.startswith("загрузка"):
        assert result.created == ["РЯДОМ-2"] and [item.key for item in result.refused] == [EXISTING[SECOND] if "BAG" in second else SECOND], result
        reason = result.refused[0].reason
    elif second.startswith("Excel"):
        added = [cell["value"] for item in result.created for cell in item["fields"] if cell["value"] != "XH"]
        assert added == ([] if "правка" in second else ["РЯДОМ-2"]) and not result.updated and len(result.errors) == 1, result.as_dict()
        reason = result.errors[0]["reason"]
    else:
        assert isinstance(result, HTTPException) and result.status_code == 422, result
        reason = result.detail
    assert said in reason
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        archived = archived_record_reasons(uow)
        rows = [record for record in uow.tech_operations.list(tab=(TechOperationTab.TERMINAL, TechOperationTab.LUG), query="", limit=1000) if record.id not in archived]
        part = set(terminal_parts({"terArticle": FIRST}))
        assert sum(bool(part & set(terminal_parts(record.fields))) for record in rows) == 1 and terminal_key_drift(uow.session) == []


@pytest.mark.parametrize("written", ["GQHZ–2.5", "GQНZ-2.5", "GQНZ−2.5"], ids=["тире", "буквы", "тире и буквы"])
@pytest.mark.parametrize(("first", "second"), [("запись", "запись"), ("запись", "правка BAG"), ("запись", "возврат"), ("загрузка", "загрузка"), ("скрипт", "запись"), ("скрипт", "загрузка")])
def test_two_writers_of_one_part_by_two_dashes_or_letters_leave_one_row(sessions, monkeypatch, first, second, written):
    """0286: the same race over «GQHZ-2.5» written with a dash or with a Cyrillic «Н». A load that waited for a load finds the row and writes into it."""
    from app.modules.references.infrastructure import terminal_key_drift
    from app.modules.references.technology import terminal_parts
    article = "GQHZ-2.5"
    monkeypatch.setitem(globals(), "EXISTING", {article: "ДРУГАЯ-1", written: "ДРУГАЯ-2"})
    result = _behind(sessions, _part_writer(sessions, first, article), lambda: _attempt(_part_writer(sessions, second, written)))
    if (first, second) == ("загрузка", "загрузка"):
        assert result.created == ["РЯДОМ-2"] and result.unchanged == 1 and not result.refused and not result.updated, result
    elif second == "загрузка":
        assert result.created == ["РЯДОМ-2"] and [item.key for item in result.refused] == [written] and "появилась, пока загрузка ждала" in result.refused[0].reason, result
    else:
        assert (f"«{article}»" if first != "скрипт" else f"Деталь «{written}» только что записали другой строкой") in str(result), result
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        archived = archived_record_reasons(uow)
        rows = [record for record in uow.tech_operations.list(tab=(TechOperationTab.TERMINAL, TechOperationTab.LUG), query="", limit=1000) if record.id not in archived]
        part = set(terminal_parts({"terArticle": article}))
        assert [record.fields["terArticle"] for record in rows if part & set(terminal_parts(record.fields))] == [article] and terminal_key_drift(uow.session) == []


def test_a_row_that_has_just_taken_an_archived_part_does_not_go_to_the_archive(sessions):
    """«В архив» waits for the edit of its own row and is asked over the cells the edit has left: with the article of an archived row in them it is refused."""
    from app.modules.references.domain import ReferenceValidationError
    from tests.references.legacy_rows import plant
    plant(sessions, _part_row(SECOND), archived="дубль")
    edit = _part_writer(sessions, "правка BAG", FIRST)
    [live] = _named(sessions, EXISTING[FIRST])
    result = _behind(sessions, edit, lambda: _attempt(lambda: set_record_archived(
        RecordArchiveCommand(record_id=live.id, reason="не нужна", actor=ACTOR, now=NOW, archive=True), SqlAlchemyReferencesUnitOfWork(sessions))))
    assert isinstance(result, ReferenceValidationError) and "В архив нельзя: у строки в архиве «ГОНКА 2,5-4» тот же артикул «ГОНКА 2.5-4»" in str(result), result


# --- «Термоусадка» and «Оболочки» have no registry row: their own row is the lock (REF-W15) ---

def _covering(sessions, tab: str, name: str):
    return create_record(CreateRecordCommand(tab=TechOperationTab(tab), fields={"Наименование": name, "Цвет": "черный"}, actor=ACTOR, now=NOW),
                         SqlAlchemyReferencesUnitOfWork(sessions))


@pytest.mark.parametrize("tab", ["heat_shrink", "cov"])
@pytest.mark.parametrize("writer", ["правка", "раздел оболочек", "удаление", "второй архив"])
def test_a_writer_of_a_covering_waits_for_its_archive_and_is_refused(sessions, tab, writer):
    import threading
    from app.modules.references.application import (
        ARCHIVED_EDIT_REASON, EditRecordCommand, FieldEdit, RecordArchiveConflict, SetCoveringGroupCommand, delete_record, edit_record, set_covering_group,
    )
    from app.modules.references.domain import ReferenceValidationError
    from app.workflows.reference_usage import every_place
    record = _covering(sessions, tab, "ТУТ 4/2 замок" if tab == "heat_shrink" else "Гофра 8 замок")
    command = RecordArchiveCommand(record_id=record.id, reason="дубль", actor=ACTOR, now=NOW, archive=True)
    uow = lambda: SqlAlchemyReferencesUnitOfWork(sessions)  # noqa: E731
    writers = {
        "правка": lambda: edit_record(EditRecordCommand(record_id=record.id, edits=(FieldEdit("Цвет", "черный", "белый"),), actor=ACTOR, now=NOW), uow()),
        "раздел оболочек": lambda: set_covering_group(SetCoveringGroupCommand(record.id, "Прочее", ACTOR, NOW), uow()),
        "удаление": lambda: delete_record(record.id, ACTOR, NOW, uow(), catalog_only=True, places=every_place),
        "второй архив": lambda: set_record_archived(command, uow()),
    }
    reached, release = threading.Event(), threading.Event()
    archived: list[object] = []
    archiving = _run(lambda: set_record_archived(command, _Paused(sessions, reached, release)), archived)
    assert reached.wait(15)
    outcome: list[object] = []
    writing = _run(writers[writer], outcome)
    _comes_to_the_lock(sessions, writing, outcome, release)
    release.set()
    archiving.join(15)
    writing.join(15)
    assert isinstance(archived[0], dict) and archived[0]["archived"] is True
    if writer == "второй архив":
        assert isinstance(outcome[0], RecordArchiveConflict)
    else:
        assert isinstance(outcome[0], ReferenceValidationError) and str(outcome[0]) == ARCHIVED_EDIT_REASON
    with uow() as check:
        stored = check.tech_operations.get(record.id)
        assert stored.tab.value == tab and stored.fields["Цвет"] == "черный" and archived_record_reasons(check) == {record.id: "дубль"}


def test_an_archive_that_waited_for_the_delete_is_told_the_record_is_gone(sessions):
    import threading
    from app.modules.references.application import GONE_REASON, delete_record
    from app.modules.references.domain import StaleRecordError
    from app.workflows.reference_usage import every_place
    record = _covering(sessions, "cov", "Гофра 9 замок")
    reached, release = threading.Event(), threading.Event()
    gone: list[object] = []
    deleting = _run(lambda: delete_record(record.id, ACTOR, NOW, _Paused(sessions, reached, release), catalog_only=True, places=every_place), gone)
    assert reached.wait(15)
    outcome: list[object] = []
    archiving = _run(lambda: set_record_archived(RecordArchiveCommand(record_id=record.id, reason="дубль", actor=ACTOR, now=NOW, archive=True),
                                                 SqlAlchemyReferencesUnitOfWork(sessions)), outcome)
    _comes_to_the_lock(sessions, archiving, outcome, release)
    release.set()
    deleting.join(15)
    archiving.join(15)
    assert isinstance(outcome[0], StaleRecordError) and str(outcome[0]) == GONE_REASON
    with SqlAlchemyReferencesUnitOfWork(sessions) as check:
        assert check.tech_operations.get(record.id) is None and archived_record_reasons(check) == {}  # no entry of a row that is not there


def test_two_returns_of_one_article_leave_one_live_record(sessions):
    import threading
    from dataclasses import replace
    from app.modules.references.domain import ExistingRecordError
    first = _covering(sessions, "heat_shrink", "ТУТ 6/3 замок")
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        second = replace(first, id=uuid4(), mirror_key="")
        uow.tech_operations.save(second)
        uow.commit()
    command = lambda record, archive: RecordArchiveCommand(  # noqa: E731
        record_id=record.id, reason="дубль", actor=ACTOR, now=NOW, archive=archive, brought=None if archive else ())
    for record in (first, second):
        set_record_archived(command(record, True), SqlAlchemyReferencesUnitOfWork(sessions))
    reached, release = threading.Event(), threading.Event()
    came: list[object] = []
    returning = _run(lambda: set_record_archived(command(first, False), _Paused(sessions, reached, release)), came)
    assert reached.wait(15)
    outcome: list[object] = []
    other = _run(lambda: set_record_archived(command(second, False), SqlAlchemyReferencesUnitOfWork(sessions)), outcome)
    _comes_to_the_lock(sessions, other, outcome, release)
    release.set()
    returning.join(15)
    other.join(15)
    assert isinstance(outcome[0], ExistingRecordError) and outcome[0].existing.id == first.id
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        assert set(archived_record_reasons(uow)) == {second.id}


# --- «2x0,5» and «2×0,5» are one article: the load API and the record window (27.12.2026) ---

_TWO_SPELLINGS = {
    "cab_multi": (TechOperationTab.CAB_MULTI, {"Марка": "ШВВП 2x0,5"}, {"Марка": "ШВВП 2×0,5"}),
    "coax": (TechOperationTab.COAX, {"coaxArticle": "SMA-female 2x1", "coaxWire": "RG-316"},
             {"coaxArticle": "SMA female 2×1", "coaxWire": "RG 316"}),
    # a монтажный wire: the load compares it with the index it reads after the wait (`_known_wires`)
    "prov": (TechOperationTab.WIRE, {"Марка": "НВ-4 0,20", "Цвет": "красный", "Тип провода": "монтажный"},
             {"Марка": "НВ-4 0.20", "Цвет": "Красный", "Тип провода": "монтажный"}),
}


@pytest.mark.parametrize("table", _TWO_SPELLINGS)
@pytest.mark.parametrize("load_first", [True, False])
def test_a_load_and_a_new_record_of_two_spellings_give_one_row(sessions, table, load_first):
    """Whoever writes second waits for the first and is refused."""
    from app.modules.references.domain import ReferenceValidationError
    from app.modules.references.importers import import_rows
    from app.shared.bulk_import import ImportRowIn
    tab, written, respelled = _TWO_SPELLINGS[table]

    def load(fields, uow=None):
        return import_rows(table, uow or SqlAlchemyReferencesUnitOfWork(sessions), [ImportRowIn(fields=fields)],
                           ACTOR, NOW, dry_run=False, limiter=None)

    def create(fields, uow=None):
        return create_record(CreateRecordCommand(tab=tab, fields=fields, actor=ACTOR, now=NOW),
                             uow or SqlAlchemyReferencesUnitOfWork(sessions))

    if load_first:
        result = _behind(sessions, lambda uow: load(written, uow), lambda: create(respelled))
        assert isinstance(result, ReferenceValidationError)
        if table == "prov":
            assert str(result) == "Провод «НВ-4 0,20» цвета «Красный» уже есть — у каждого цвета марки одна строка"
        else:
            assert "уже есть в базе" in str(result)
    else:
        result = _behind(sessions, lambda uow: create(written, uow), lambda: load(respelled))
        assert not isinstance(result, Exception), result
        assert result.created == [] and result.refused[0].existing["article"] == next(iter(written.values()))
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        [row] = uow.tech_operations.list(tab=tab, query="", limit=10)
    assert {name: row.fields[name] for name in written} == written


# --- one row per mark × colour of a монтажный wire: the lock of the mark says it in words, the UNIQUE of 0284 holds without it (27.12.2026) ---

_WHITE = {"Марка": "ПВАМ 3.33", "Цвет": "белый", "Вид кабеля": "wire"}  # the mark of `_wires` in another spelling: a new row for a load


def _wire_load(sessions, *rows, uow=None):
    from app.modules.references.importers import import_rows
    from app.shared.bulk_import import ImportRowIn
    return import_rows("prov", uow or SqlAlchemyReferencesUnitOfWork(sessions), [ImportRowIn(fields=row) for row in rows],
                       ACTOR, NOW, dry_run=False, limiter=None)


def _white_wires(sessions):
    """The live монтажные rows of the mark in white, whatever its spelling."""
    from app.modules.references.cables import cable_mark
    from app.modules.references.domain import wire_twin_key
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        return [row for row in uow.tech_operations.list(tab=TechOperationTab.WIRE, query="", limit=100)
                if wire_twin_key(row.fields, cable_mark(row)) == wire_twin_key(_WHITE)]


@pytest.mark.parametrize("load_first", [True, False], ids=["загрузка первая", "экран первый"])
@pytest.mark.parametrize("writer", ["цвет", "марка", "перенос", "перенос окном"])
def test_a_load_and_a_screen_writer_of_one_mark_and_colour_give_one_row(sessions, writer, load_first):
    """Whoever writes second waits for the first, reads its row and is refused: no two rows of one mark × colour."""
    from app.modules.references.application import EditRecordCommand, MoveRecordCommand, edit_record, move_record
    from app.modules.references.domain import ExistingRecordError
    new = lambda tab, fields: create_record(CreateRecordCommand(tab=tab, actor=ACTOR, now=NOW, fields=fields),  # noqa: E731
                                            SqlAlchemyReferencesUnitOfWork(sessions))
    row = {**_WHITE}
    if writer == "цвет":
        _red, blue = _wires(sessions, "красный", "синий")
        write = lambda uow=None: _edit(sessions, blue.id, "Цвет", "синий", "белый", uow)  # noqa: E731
    elif writer == "марка":
        other = new(TechOperationTab.WIRE, {"Марка": "ПВАМ 5,55", "Цвет": "белый"})
        write = lambda uow=None: _edit(sessions, other.id, "Марка", "ПВАМ 5,55", "ПВАМ 3,33", uow)  # noqa: E731
    else:  # a cable of another list becomes a монтажный wire (a multicore row names no colour)
        cable = new(TechOperationTab.CAB_MULTI, {"Марка": "ПВАМ 3,33"})
        row.pop("Цвет")
        if writer == "перенос":
            write = lambda uow=None: move_record(MoveRecordCommand(cable.id, TechOperationTab.WIRE, ACTOR, NOW),  # noqa: E731
                                                 uow or SqlAlchemyReferencesUnitOfWork(sessions))
        else:
            write = lambda uow=None: edit_record(EditRecordCommand(cable.id, (), ACTOR, NOW, move_to=TechOperationTab.WIRE),  # noqa: E731
                                                 uow or SqlAlchemyReferencesUnitOfWork(sessions))
    colour = "цвета «белый»" if "Цвет" in row else "без цвета"
    if load_first:
        result = _behind(sessions, lambda uow: _wire_load(sessions, row, uow=uow), write)
        assert isinstance(result, ExistingRecordError), result
        assert str(result) == (
            f"В «Монтажных проводах» уже есть «ПВАМ 3.33» {colour} — перенести нельзя: у каждого цвета марки одна строка" if "перенос" in writer
            else f"Провод «ПВАМ 3.33» {colour} уже есть — у каждого цвета марки одна строка")
    else:
        result = _behind(sessions, write, lambda: _wire_load(sessions, row))
        assert not isinstance(result, Exception), result
        assert result.created == [] and [item.reason for item in result.refused] == [
            f"Провод «ПВАМ 3,33» {colour} уже есть — у каждого цвета марки одна строка"]
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        wires = [item for item in uow.tech_operations.list(tab=TechOperationTab.WIRE, query="", limit=100)
                 if item.fields["Марка"] in ("ПВАМ 3,33", "ПВАМ 3.33") and item.fields.get("Цвет", "") == row.get("Цвет", "")]
    assert len(wires) == 1
    if "Цвет" in row:
        assert [item.id for item in _white_wires(sessions)] == [wires[0].id]


def test_two_edits_to_one_colour_of_a_mark_leave_one_row(sessions):
    """The mark in two spellings: the rows are held apart (`hold_group` keys them as written), only the mark's lock makes
    the second edit wait."""
    from app.modules.references.domain import ExistingRecordError
    [red] = _wires(sessions, "красный")
    blue = create_record(CreateRecordCommand(tab=TechOperationTab.WIRE, fields={"Марка": "ПВАМ 3.33", "Цвет": "синий"}, actor=ACTOR, now=NOW),
                         SqlAlchemyReferencesUnitOfWork(sessions))
    result = _behind(sessions, lambda uow: _edit(sessions, red.id, "Цвет", "красный", "белый", uow),
                     lambda: _edit(sessions, blue.id, "Цвет", "синий", "белый"))
    assert isinstance(result, ExistingRecordError)
    assert [row.id for row in _white_wires(sessions)] == [red.id]


@pytest.mark.parametrize("second", ["новый", "правка", "загрузка", "перенос"])
def test_without_the_lock_the_base_itself_refuses_the_second_writer(sessions, second, monkeypatch):
    """The lock of the mark is taken away: the second writer reads the base before the first one's commit and finds no twin.
    Its row waits at the UNIQUE and is refused as a lost race — an `IntegrityError`, so 409 at every route — in the usual words."""
    from sqlalchemy.exc import IntegrityError
    from app.modules.references.application import MoveRecordCommand, move_record
    from app.modules.references.infrastructure import SqlAlchemyTechOperationRepository, WireTwinError
    [red] = _wires(sessions, "красный")
    cable = create_record(CreateRecordCommand(tab=TechOperationTab.CAB_MULTI, fields={"Марка": "ПВАМ 7.77"}, actor=ACTOR, now=NOW),
                          SqlAlchemyReferencesUnitOfWork(sessions))
    monkeypatch.setattr(SqlAlchemyTechOperationRepository, "lock_identities", lambda *_args: None)
    new = lambda mark, color: lambda uow=None: create_record(  # noqa: E731
        CreateRecordCommand(tab=TechOperationTab.WIRE, fields={"Марка": mark, "Цвет": color}, actor=ACTOR, now=NOW), uow or SqlAlchemyReferencesUnitOfWork(sessions))
    first, write, said = {
        "новый": (new("ПВАМ 3.33", "белый"), new("ПВАМ 3,33", "Белый"), "«ПВАМ 3,33» цвета «Белый»"),
        "правка": (new("ПВАМ 3.33", "белый"), lambda: _edit(sessions, red.id, "Цвет", "красный", "белый"), "«ПВАМ 3,33» цвета «белый»"),
        "загрузка": (new("ПВАМ 3,33", "белый"), lambda: _wire_load(sessions, {**_WHITE, "Цвет": "синий"}, _WHITE), "«ПВАМ 3.33» цвета «белый»"),
        "перенос": (new("ПВАМ 7,77", ""), lambda: move_record(MoveRecordCommand(cable.id, TechOperationTab.WIRE, ACTOR, NOW), SqlAlchemyReferencesUnitOfWork(sessions)),
                    "«ПВАМ 7.77» без цвета"),
    }[second]
    result = _behind(sessions, first, write)
    assert isinstance(result, WireTwinError) and isinstance(result, IntegrityError), result
    assert str(result) == f"Провод {said} уже есть — у каждого цвета марки одна строка. Ничего не записано — обновите список и повторите"
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:  # nothing of the second one: neither the other row of its load nor the move
        assert len(uow.tech_operations.list(tab=TechOperationTab.WIRE, query="", limit=100)) == 2
        assert uow.tech_operations.get(cable.id).tab == TechOperationTab.CAB_MULTI


def test_a_preview_of_new_wires_never_stands_in_the_way_of_a_real_load(sessions):
    """The preview has written the wire and is not rolled back yet: a UNIQUE would make the real load wait for it."""
    from app.modules.references.application import _create_in
    with SqlAlchemyReferencesUnitOfWork(sessions) as preview:
        preview.tech_operations.locking = False
        _create_in(TechOperationTab.WIRE, {"Марка": "ПВАМ 3,33", "Цвет": "белый"}, preview)
        report = _attempt(lambda: _wire_load(sessions, _WHITE))
        assert not isinstance(report, Exception), report
        assert len(report.created) == 1 and report.refused == []
    assert len(_white_wires(sessions)) == 1


@pytest.mark.parametrize("case", ["новые цвета", "марка другим написанием"])
def test_a_wires_file_and_a_load_of_the_same_marks_never_wait_for_each_other(sessions, case, monkeypatch):
    """The file recolours the wires of the marks [B, A], or only respells the marks («1,5» → «1.5»), and stops between the
    two rows; the load adds [A, B]: with the marks locked row by row each would hold what the other waits for."""
    import threading
    from app.modules.references import roundtrip
    from app.modules.references.roundtrip import import_file
    for mark in ("МАРКА 1,5", "МАРКА 2,5"):
        create_record(CreateRecordCommand(tab=TechOperationTab.WIRE, fields={"Марка": mark, "Цвет": "синий"}, actor=ACTOR, now=NOW),
                      SqlAlchemyReferencesUnitOfWork(sessions))

    def recoloured(data):
        data[1:] = sorted(data[1:], key=lambda row: row[data[0].index("Марка")], reverse=True)
        for row in data[1:]:
            if case == "новые цвета":
                row[data[0].index("Цвет")] = "белый"
            else:
                row[data[0].index("Марка")] = row[data[0].index("Марка")].replace(",", ".")
    from app.modules.references.roundtrip import export_file
    from tests.references.test_roundtrip import _edited
    content = _edited(export_file("prov", lambda: SqlAlchemyReferencesUnitOfWork(sessions), {}, NOW, kind="wire").content, recoloured)
    reached, release, begun = threading.Event(), threading.Event(), []
    original = roundtrip._savepoint

    def between_rows(uow):
        begun.append(uow)
        if len(begun) == 2:
            reached.set()
            assert release.wait(2 * WAIT)
        return original(uow)
    monkeypatch.setattr(roundtrip, "_savepoint", between_rows)
    first, second = [], []
    ahead = _run(lambda: import_file("prov", lambda: SqlAlchemyReferencesUnitOfWork(sessions), content, ACTOR, NOW, dry_run=False, kind="wire"), first)
    assert reached.wait(20), first
    behind = _run(lambda: _wire_load(sessions, *({"Марка": mark, "Цвет": "белый", "Вид кабеля": "wire"} for mark in ("МАРКА 1.5", "МАРКА 2.5"))), second)
    _comes_to_the_lock(sessions, behind, second, release)
    release.set()
    ahead.join(30)
    behind.join(30)
    assert not isinstance(first[0], Exception) and not first[0].errors and len(first[0].updated) == 2, first
    assert not isinstance(second[0], Exception), second
    if case == "новые цвета":
        assert not second[0].created and len(second[0].refused) == 2
    else:  # white is a new colour of the respelled marks
        assert len(second[0].created) == 2 and not second[0].refused
