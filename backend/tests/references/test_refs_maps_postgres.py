"""Opt-in real PostgreSQL proof of the writers of `reference_entries` (walk 26.12.2026, lane F03); isolated schema in loopback
erp_stock_test only (CI job migrations-pg). What SQLite cannot show: two transactions open at once — the second one has read
the maps before the first commits, waits for the row the first one changes and then meets what it committed."""

from __future__ import annotations

import threading
from dataclasses import replace
from datetime import datetime

import pytest

from app.modules.references.application import (
    CreateRecordCommand, RecordArchiveCommand, ReferencePair, ReplaceMapsCommand, SaveColumnViewCommand, SaveGaugeCommand, ViewColumn,
    create_record, delete_record, edit_record, EditRecordCommand, FieldEdit, replace_maps, save_column_view, save_gauge, set_record_archived,
    shown_map,
)
from app.modules.references.domain import ReferenceKind, ReferenceValidationError, StaleMapsError, TechOperationTab
from app.modules.references.infrastructure import MapsChangedError, SqlAlchemyReferencesUnitOfWork
from app.modules.references.load_mirror import ACTOR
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


@pytest.mark.parametrize("writer", ["правка", "удаление"])
def test_a_writer_of_a_tube_waits_for_its_archive_and_is_refused(sessions, writer):  # noqa: F811
    """«Термоусадка» has no registry row: the lock of the record's id holds instead (`application.hold_catalog`)."""
    tube = create_record(CreateRecordCommand(tab=TechOperationTab.HEAT_SHRINK, fields={"Наименование": "ТУТ 4/2 черная", "Цвет": "чёрный"},
                                             actor=ACTOR, now=NOW), SqlAlchemyReferencesUnitOfWork(sessions))
    reached, release, first, second = threading.Event(), threading.Event(), [], []
    one = _run(lambda: set_record_archived(RecordArchiveCommand(record_id=tube.id, reason="ошибка", actor=ACTOR, now=NOW, archive=True),
                                           _Paused(sessions, reached, release)), first)
    assert reached.wait(WAIT)
    writes = {"правка": lambda: edit_record(EditRecordCommand(tube.id, (FieldEdit("Цвет", "чёрный", "синий"),), ACTOR, NOW),
                                            SqlAlchemyReferencesUnitOfWork(sessions)),
              "удаление": lambda: delete_record(tube.id, ACTOR, NOW, SqlAlchemyReferencesUnitOfWork(sessions), catalog_only=True)}
    two = _run(writes[writer], second)
    _comes_to_the_lock(sessions, two, second, release)
    release.set()
    one.join(2 * WAIT), two.join(2 * WAIT)
    assert not isinstance(first[0], BaseException) and isinstance(second[0], ReferenceValidationError), (first, second)
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        assert uow.tech_operations.get(tube.id).fields["Цвет"] == "чёрный"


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
