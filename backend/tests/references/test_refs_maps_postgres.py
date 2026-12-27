"""Opt-in real PostgreSQL proof of the writers of `reference_entries` (walk 26.12.2026, lane F03); isolated schema in loopback
erp_stock_test only (CI job migrations-pg). What SQLite cannot show: two transactions open at once — the second one has read
the maps before the first commits, waits for the row the first one changes and then meets what it committed."""

from __future__ import annotations

import threading
import time
from dataclasses import replace
from datetime import datetime
from uuid import uuid4

import pytest
from sqlalchemy.exc import DBAPIError

from app.modules.references.application import (
    CreateRecordCommand, EditRecordCommand, FieldEdit, NewDiameters, ReferencePair, ReplaceMapsCommand, SaveColumnViewCommand,
    SaveGaugeCommand, SetCoaxDiametersCommand, ViewColumn, create_record, edit_record, replace_maps, save_column_view, save_gauge,
    set_coax_diameters, shown_map,
)
from app.modules.references.domain import (
    CableMarkInUseError, ReferenceKind, ReferenceValidationError, StaleMapsError, StaleRecordError, TechOperationTab,
)
from app.modules.references.infrastructure import MapsChangedError, SqlAlchemyReferencesUnitOfWork, lock_busy
from app.modules.references.load_mirror import ACTOR
from app.modules.techcards.infrastructure import ProjectTechcardRow
from app.workflows.instrument_catalog import SqlAlchemyInstrumentReferencesUnitOfWork
from app.workflows.supplier_directory import ReferencesSupplierDirectory
from tests.references.test_record_archive_postgres import WAIT, _comes_to_the_lock, _Paused, _run, sessions  # noqa: F401  (fixture)

NOW = datetime(2026, 12, 27, 10, 0)
SHOWN = (ReferenceKind.SUPPLIER, ReferenceKind.COUNTRY)


def _pairs(rows):
    return tuple(ReferencePair(key, value) for key, value in rows)


def _loaded(sessions):  # noqa: F811
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        entries = uow.references.list()
    return {kind: _pairs(shown_map(kind, entries)) for kind in SHOWN}


def _suppliers(sessions):  # noqa: F811
    return {pair.key: pair.value for pair in _loaded(sessions)[ReferenceKind.SUPPLIER]}


def _command(suppliers, loaded):
    return ReplaceMapsCommand(suppliers=_pairs(suppliers.items()), countries=(), gost_awg=(), actor=ACTOR, now=NOW,
                              kinds=frozenset({ReferenceKind.SUPPLIER}), loaded=loaded)


def _save(sessions, suppliers, loaded=None, uow=None):  # noqa: F811
    return replace_maps(_command(suppliers, loaded), uow or SqlAlchemyReferencesUnitOfWork(sessions))


class _ReadThenWait(SqlAlchemyReferencesUnitOfWork):
    """The real unit of work, held after its first read of the maps — till another writer has committed."""

    def __init__(self, sessions, read, go):  # noqa: F811
        super().__init__(sessions)
        self.read, self.go = read, go

    def __enter__(self):
        super().__enter__()
        own, first = self.references.list, [True]

        def listed():
            entries = own()
            if first:
                first.clear()
                self.read.set()
                assert self.go.wait(2 * WAIT)
            return entries

        self.references.list = listed
        return self


OTHERS = {
    "learn": lambda uows: ReferencesSupplierDirectory(uows).learn("https://c.ru/x", "C", ACTOR, NOW),
    "вид колонок": lambda uows: save_column_view(SaveColumnViewCommand("mat", (ViewColumn("Цвет", True),), ACTOR, NOW), uows()),
    "размер": lambda uows: save_gauge(SaveGaugeCommand(None, "22", "0,35", "", ACTOR, NOW), uows()),
}
LEFT = {"learn": ("supplier", "c.ru", "C"), "вид колонок": ("column_view", "mat|Цвет", "1"), "размер": ("gost_awg", "0,35", "22")}


def _entries(sessions):  # noqa: F811
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        return {(entry.kind.value, entry.key, entry.value) for entry in uow.references.list()}


@pytest.mark.parametrize("other", list(OTHERS))
@pytest.mark.parametrize("maps_first", [True, False])
def test_a_maps_save_and_another_writer_of_the_same_moment_keep_each_others_rows(sessions, other, maps_first):  # noqa: F811
    _save(sessions, {"a.ru": "A"})
    loaded = _loaded(sessions)

    def maps(uows):
        return _save(sessions, {"a.ru": "АА", "b.ru": "B"}, loaded, uows())

    slow, quick = (OTHERS[other], maps) if maps_first else (maps, OTHERS[other])
    read, go, outcome = threading.Event(), threading.Event(), []
    thread = _run(lambda: slow(lambda: _ReadThenWait(sessions, read, go)), outcome)
    assert read.wait(WAIT)
    quick(lambda: SqlAlchemyReferencesUnitOfWork(sessions))  # reads, writes and commits while the slow one stands
    go.set()
    thread.join(2 * WAIT)
    assert not isinstance(outcome[0], BaseException), outcome
    assert _entries(sessions) == {("supplier", "a.ru", "АА"), ("supplier", "b.ru", "B"), LEFT[other]}


def test_two_maps_saves_of_one_row_the_second_waits_and_is_refused(sessions):  # noqa: F811
    _save(sessions, {"a.ru": "A", "b.ru": "B"})
    loaded = _loaded(sessions)
    reached, release, first, second = threading.Event(), threading.Event(), [], []
    one = _run(lambda: _save(sessions, {"a.ru": "первый", "b.ru": "B"}, loaded, _Paused(sessions, reached, release)), first)
    assert reached.wait(WAIT)
    two = _run(lambda: _save(sessions, {"a.ru": "второй", "b.ru": "B"}, loaded), second)
    _comes_to_the_lock(sessions, two, second, release)
    release.set()
    one.join(2 * WAIT), two.join(2 * WAIT)
    assert not isinstance(first[0], BaseException) and isinstance(second[0], MapsChangedError), (first, second)
    assert "«a.ru»: было «A», стало «первый»" in str(second[0])
    assert _suppliers(sessions) == {"a.ru": "первый", "b.ru": "B"}

    with pytest.raises(StaleMapsError, match="«a.ru»: было «A», стало «первый»"):  # after it, not beside it
        _save(sessions, {"a.ru": "второй", "b.ru": "B"}, loaded)


def test_a_row_removed_meanwhile_does_not_come_back(sessions):  # noqa: F811
    _save(sessions, {"a.ru": "A", "b.ru": "B"})
    with SqlAlchemyReferencesUnitOfWork(sessions) as slow:
        read = slow.references.list()
        _save(sessions, {"b.ru": "B"}, _loaded(sessions))
        with pytest.raises(MapsChangedError, match="удалено «a.ru»"):
            slow.references.replace(tuple(replace(entry, value="мой") if entry.key == "a.ru" else entry for entry in read))
    assert _suppliers(sessions) == {"b.ru": "B"}


def _cable(sessions):  # noqa: F811
    return create_record(CreateRecordCommand(tab=TechOperationTab.CAB_COAX, fields={"Марка": "RG-900"}, actor=ACTOR, now=NOW,
                                             diameters=NewDiameters({"D1": "0,5"})), SqlAlchemyInstrumentReferencesUnitOfWork(sessions))


def _dia_row(sessions):  # noqa: F811
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        [row] = uow.tech_operations.list(tab=TechOperationTab.KAB_COAX, query="", limit=10)
    return row


class _PausedAll(_Paused, SqlAlchemyInstrumentReferencesUnitOfWork):
    """`_Paused` of the unit of work the ERP runs on: it asks the cards about the mark."""


@pytest.mark.parametrize("rename_first", [True, False])
def test_a_rename_and_a_save_of_the_diameters_come_one_after_the_other(sessions, rename_first):  # noqa: F811
    """Beside each other the save wrote the row it had read — the old name «Кабель» with it — over the rename."""
    cable, dia = _cable(sessions), _dia_row(sessions)

    def rename(uow):
        return edit_record(EditRecordCommand(cable.id, (FieldEdit("Марка", "RG-900", "RG-901"),), ACTOR, NOW), uow)

    def save(uow):
        return set_coax_diameters(SetCoaxDiametersCommand("RG-900", dia.id, {"D1": "0,5"}, {"D1": "0,6"}, ACTOR, NOW), uow)

    slow, quick = (rename, save) if rename_first else (save, rename)
    reached, release, first, second = threading.Event(), threading.Event(), [], []
    one = _run(lambda: slow(_PausedAll(sessions, reached, release)), first)
    assert reached.wait(WAIT)
    two = _run(lambda: quick(SqlAlchemyInstrumentReferencesUnitOfWork(sessions)), second)
    _comes_to_the_lock(sessions, two, second, release)
    release.set()
    one.join(2 * WAIT), two.join(2 * WAIT)
    assert not isinstance(first[0], BaseException), first
    if rename_first:
        assert isinstance(second[0], StaleRecordError), second  # the row is another cable's now: said, not written
    else:
        assert not isinstance(second[0], BaseException), second
    fields = _dia_row(sessions).fields
    assert (fields["Кабель"], fields["D1"]) == ("RG-901", "0,5" if rename_first else "0,6")


def test_a_save_of_the_diameters_does_not_wait_out_a_long_rename(sessions):  # noqa: F811
    """The rename reads every card under the lock: past `LOCK_WAIT` the save is told «запись занята» and writes nothing."""
    cable, dia = _cable(sessions), _dia_row(sessions)
    reached, release, first, second = threading.Event(), threading.Event(), [], []
    one = _run(lambda: edit_record(EditRecordCommand(cable.id, (FieldEdit("Марка", "RG-900", "RG-901"),), ACTOR, NOW),
                                   _PausedAll(sessions, reached, release)), first)
    assert reached.wait(WAIT)
    started = time.monotonic()
    two = _run(lambda: set_coax_diameters(SetCoaxDiametersCommand("RG-900", dia.id, {"D1": "0,5"}, {"D1": "0,6"}, ACTOR, NOW),
                                          SqlAlchemyInstrumentReferencesUnitOfWork(sessions)), second)
    two.join(WAIT)
    waited, hangs = time.monotonic() - started, two.is_alive()
    release.set()  # whatever came of it, the rename goes on
    one.join(2 * WAIT), two.join(2 * WAIT)
    assert not hangs and isinstance(second[0], DBAPIError) and lock_busy(second[0]), second  # 409 `BUSY_REASON` (api `_run`)
    # the lock timeout of the test's own connection is 10 s: under it the limit is the command's
    assert 4 <= waited < 9.5, waited
    assert not isinstance(first[0], BaseException), first
    fields = _dia_row(sessions).fields
    assert (fields["Кабель"], fields["D1"]) == ("RG-901", "0,5")


def test_two_first_saves_of_the_diameters_give_one_row(sessions):  # noqa: F811
    def save(uow):
        return set_coax_diameters(SetCoaxDiametersCommand("RG-900", None, {}, {"D1": "0,6"}, ACTOR, NOW), uow)

    reached, release, first, second = threading.Event(), threading.Event(), [], []
    one = _run(lambda: save(_PausedAll(sessions, reached, release)), first)
    assert reached.wait(WAIT)
    two = _run(lambda: save(SqlAlchemyInstrumentReferencesUnitOfWork(sessions)), second)
    _comes_to_the_lock(sessions, two, second, release)
    release.set()
    one.join(2 * WAIT), two.join(2 * WAIT)
    assert isinstance(second[0], StaleRecordError) and _dia_row(sessions).fields["D1"] == "0,6", (first, second)


def test_a_card_that_names_the_mark_holds_it(sessions):  # noqa: F811
    cable = _cable(sessions)
    with sessions() as session:
        session.add(ProjectTechcardRow(
            id=uuid4(), version=1, project="713К.4", item_index="КБ1", product_name="Жгут", source_calculation="", status="Выдана",
            revision=1, document={}, inputs={"coax": {"cableArt": "RG\u2011900"}}, manual_operation_keys=[], created_at=NOW, updated_at=NOW))
        session.commit()
    with pytest.raises(CableMarkInUseError, match="ЭТК 713К.4 поз. КБ1, выдана"):
        edit_record(EditRecordCommand(cable.id, (FieldEdit("Марка", "RG-900", "RG-901"),), ACTOR, NOW),
                    SqlAlchemyInstrumentReferencesUnitOfWork(sessions))


@pytest.mark.parametrize("marks", [("ШВВП 2x0,5", "ШВВП 2×0,5")])
def test_two_spellings_of_one_cable_at_once_give_one_row(sessions, marks):  # noqa: F811
    reached, release, first, second = threading.Event(), threading.Event(), [], []

    def create(mark, uow):
        return create_record(CreateRecordCommand(tab=TechOperationTab.CAB_MULTI, fields={"Марка": mark}, actor=ACTOR, now=NOW), uow)

    one = _run(lambda: create(marks[0], _Paused(sessions, reached, release)), first)
    assert reached.wait(WAIT)
    two = _run(lambda: create(marks[1], SqlAlchemyReferencesUnitOfWork(sessions)), second)
    _comes_to_the_lock(sessions, two, second, release)
    release.set()
    one.join(2 * WAIT), two.join(2 * WAIT)
    assert not isinstance(first[0], BaseException) and isinstance(second[0], ReferenceValidationError), (first, second)
