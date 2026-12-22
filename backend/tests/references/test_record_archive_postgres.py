"""Opt-in real PostgreSQL proof of «В архив» записи «Базы данных» (L15b); isolated schema in loopback erp_stock_test only (CI
job migrations-pg). What SQLite cannot show: the place label is a PostgreSQL concatenation, the usage search sets a
statement timeout inside its own read-only transaction and takes no advisory lock, an ETK document is plain JSON (a
non-breaking hyphen comes back from the driver as the character, the Python key folds it), the unique entry index refuses a
second «В архив» of the same record."""

from __future__ import annotations

import os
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

NOW = datetime(2026, 12, 22, 10, 0)
ADVISORY_HELD = text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND pid = pg_backend_pid()")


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
               "options": "-cstatement_timeout=15000 -clock_timeout=10000 -cidle_in_transaction_session_timeout=30000"}
    admin = create_engine(url, poolclass=NullPool, connect_args=options)
    engine = create_engine(url, poolclass=NullPool, isolation_level="READ COMMITTED",
                           connect_args={**options, "options": options["options"] + f" -csearch_path={schema}"})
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
        assert self.release.wait(30)
        super().commit()


def _run(target, outcome):
    import threading
    thread = threading.Thread(target=lambda: outcome.append(_attempt(target)))
    thread.start()
    return thread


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
    writing.join(1.5)
    assert writing.is_alive()  # the writer waits for the archive's row — it did not write the record before it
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
    archiving.join(1.5)
    assert archiving.is_alive()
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
        two.join(1.0)
        assert two.is_alive()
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
    reloading.join(1.5)
    assert reloading.is_alive()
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


def _attempt(run):
    try:
        return run()
    except Exception as error:  # noqa: BLE001 — the test reads what the writer got
        return error
