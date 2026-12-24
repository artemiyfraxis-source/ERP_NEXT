"""«Одна деталь — одна действующая строка» (coordinator 24.12.2026, migration 0276): {who writes} × {the part's row: live / archived / none} × {how the article is
written} — one expected answer per cell, in both tables. The part's row is stored as «… 2.5-4». Whatever the answer, afterwards no two live rows are one part and
the stored keys are the ones the application would compute."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
import re
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError

from app.modules.references.application import (
    CreateRecordCommand, EditRecordCommand, FieldEdit, RecordArchiveCommand, ReplaceSnapshotCommand, TechRecordInput, archived_record_reasons, create_record, edit_record,
    replace_snapshot_report, set_record_archived,
)
from app.modules.references.domain import TERMINAL_TABS, ReferenceValidationError, TechOperationRecord, TechOperationTab
from app.modules.references.importers import ARCHIVED_REASON, import_rows
from app.modules.references.infrastructure import SqlAlchemyReferencesUnitOfWork, terminal_key_drift
from app.modules.references.load_mirror import ACTOR
from app.modules.references.roundtrip import export_file, import_file
from app.modules.references.technology import sync_schema_fields, terminal_parts
from app.shared.bulk_import import ImportRowIn
from tests.references.legacy_rows import plant
from tests.references.test_load_mirror import sessions  # noqa: F401  (fixture)
from tests.references.test_roundtrip import _edited

NOW = datetime(2026, 12, 24, 12, 0)
STORED = "{} 2.5-4"
SPELLINGS = {"так же": "{} 2.5-4", "с пробелами": "{} 2 . 5 / 4", "другой знак": "{} 2,5-4", "другой знак с пробелами": "{} 2 , 5-4"}
ROWS = ("действует", "в архиве", "нет")
CELLS = {(row, spelling): f"Ч{place}" for place, (row, spelling) in enumerate((row, spelling) for row in ROWS for spelling in SPELLINGS)}
TER, LUG = TERMINAL_TABS
REEL, BAG, STEP, SHEET_SERIES = "Артикул контакта (REEL)", "Артикул контакта (BAG)", "Шаг", "Series"


def _record(tab, article: str, bag: str = "") -> TechOperationRecord:
    """A row as the bases hold it: the columns of the sheet and the schema keys they fill."""
    return TechOperationRecord.create(tab=tab, display_text=article, search_text="", source_sheet="", sort_key=str(uuid4()), edited_in_erp=True,
                                      fields=sync_schema_fields(tab.value, {SHEET_SERIES: "XH", REEL: article, BAG: bag, STEP: ""}))


def _save(sessions, record):  # noqa: F811
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        uow.tech_operations.save(record)
        uow.commit()
    return record


def _rows(sessions):  # noqa: F811
    """article → (is it live, its step) of every row."""
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        archived = archived_record_reasons(uow)
        return [(record.fields["terArticle"], record.fields.get("terArticleBag") or "", record.id not in archived, record.fields.get("terStep") or "", record.id)
                for record in uow.tech_operations.list(tab=TERMINAL_TABS, query="", limit=10_000)]


def _said(text: str) -> str:
    if text == ARCHIVED_REASON or "но запись в архиве" in text:
        return "отказ: в архиве"
    if text.startswith("Вернуть нельзя"):
        return "отказ: действует другая"
    return "отказ: уже есть" if re.search(r"в базе есть «|уже есть в базе|вторую строку не создаю", text) else text


def _each(sessions, write) -> dict:  # noqa: F811
    """A command per cell."""
    answers = {}
    for cell, stem in CELLS.items():
        try:
            answers[cell] = write(sessions, SPELLINGS[cell[1]].format(stem), stem) or "записано"
        except ReferenceValidationError as refused:
            answers[cell] = _said(str(refused))
    return answers


def _reported(report, spelled) -> dict:
    """One load of a row per cell: what its report says of each."""
    refused = {item.key: item.reason for item in report.refused}
    updated = {item.key for item in report.updated}
    return {cell: _said(refused[article]) if article in refused else "дописана имеющаяся" if article in updated else "записано" if article in report.created else "?"
            for cell, article in spelled.items()}


def _load(tab: str, dry_run: bool = False):
    def write(sessions):  # noqa: F811
        spelled = {cell: SPELLINGS[cell[1]].format(stem) for cell, stem in CELLS.items()}
        report = import_rows(tab, SqlAlchemyReferencesUnitOfWork(sessions), [ImportRowIn(fields={"terArticle": article, "terStep": "7"}) for article in spelled.values()],
                             ACTOR, NOW, dry_run=dry_run, limiter=None)
        return _reported(report, spelled)
    return write


def _create(tab):
    def one(sessions, article, _stem):  # noqa: F811
        create_record(CreateRecordCommand(tab=tab, fields={"terArticle": article, "terSeries": "XH"}, actor=ACTOR, now=NOW), SqlAlchemyReferencesUnitOfWork(sessions))
    return lambda sessions: _each(sessions, one)


def _rename(tab, field: str):
    """The article of a row there is, REEL or BAG."""
    def one(sessions, article, stem):  # noqa: F811
        row = _save(sessions, _record(tab, f"{stem}-{uuid4().hex[:8]}"))
        edit_record(EditRecordCommand(record_id=row.id, edits=(FieldEdit(field, row.fields[field], article),), actor=ACTOR, now=NOW), SqlAlchemyReferencesUnitOfWork(sessions))
    return lambda sessions: _each(sessions, one)


def _script(tab, **bag):
    """A data script: `uow.tech_operations.save`, no command around it."""
    def one(sessions, article, stem):  # noqa: F811
        _save(sessions, _record(tab, f"{stem}-{uuid4().hex[:8]}", article) if bag else _record(tab, article))
    return lambda sessions: _each(sessions, one)


def _return(tab):
    """«Вернуть из архива» of the row written so; an older base has it beside a live one."""
    def one(sessions, article, _stem):  # noqa: F811
        row = plant(sessions, _record(tab, article), archived="дубль")
        set_record_archived(RecordArchiveCommand(record_id=row.id, reason="нужна", actor=ACTOR, now=NOW, archive=False, brought=()), SqlAlchemyReferencesUnitOfWork(sessions))
    return lambda sessions: _each(sessions, one)


def _past(tab):
    """A script writing past the repository: only the index and its listener stand in its way — an archived part does not."""
    def one(sessions, article, _stem):  # noqa: F811
        plant(sessions, _record(tab, article))
    return lambda sessions: _each(sessions, one)


def _excel(rename: bool):
    """The file of the table: a new row per cell, or the article of a row there is."""
    def write(sessions):  # noqa: F811
        for stem in CELLS.values() if rename else ["ФАЙЛ-1"]:  # an empty table has no columns to fill
            _save(sessions, _record(TER, f"{stem}-ИМЯ"))
        spelled = {cell: SPELLINGS[cell[1]].format(stem) for cell, stem in CELLS.items()}

        def edit(rows):
            at, series = rows[0].index(REEL), rows[0].index(SHEET_SERIES)
            for cell, article in spelled.items():
                if rename:
                    next(row for row in rows if row[at] == f"{CELLS[cell]}-ИМЯ")[at] = article
                else:
                    rows.append([article if place == at else "XH" if place == series else "" for place in range(len(rows[0]))])
        file = _edited(export_file("ter", lambda: SqlAlchemyReferencesUnitOfWork(sessions), {}, NOW).content, edit)
        report = import_file("ter", lambda: SqlAlchemyReferencesUnitOfWork(sessions), file, ACTOR, NOW, dry_run=False)
        first = len(CELLS) - len(report.created) - len(report.updated)
        assert len(report.errors) == first and not report.conflicts, report.as_dict()
        reasons = {cell: next((_said(item["reason"]) for item in report.errors if f"«{stem} " in item["reason"]), "записано") for cell, stem in CELLS.items()}
        assert sum(answer != "записано" for answer in reasons.values()) == first
        return reasons
    return write


def _mirror(sessions) -> dict:  # noqa: F811
    """A reload of the mirror: the ERP's rows stay, a mirror row of their part is skipped and counted."""
    spelled = {cell: SPELLINGS[cell[1]].format(stem) for cell, stem in CELLS.items()}
    result = replace_snapshot_report(ReplaceSnapshotCommand(
        schema_version=14, source_updated_at=NOW, actor=ACTOR, now=NOW, keep_other_tabs=True, preserve_erp_edits=True, declared_tabs=(TER,),
        records=tuple(TechRecordInput(tab=TER, display_text=article, search_text="", source_sheet="БД.ТЕР", sort_key=article, fields={"terArticle": article, "terStep": "7"})
                      for article in spelled.values())), SqlAlchemyReferencesUnitOfWork(sessions))
    there = {article for article, _bag, _live, step, _id in _rows(sessions) if step == "7"}
    assert result.skipped_edited == {"ter": sum(article not in there for article in spelled.values())}
    return {cell: "записано" if article in there else "пропущена" for cell, article in spelled.items()}


def _answers(live, archived, none="записано") -> dict:
    """The expected answers: per state of the part's row, one for all spellings or (written so, with spaces, by the other sign, by the other sign with spaces)."""
    spread = lambda answer: answer if isinstance(answer, tuple) else (answer,) * len(SPELLINGS)  # noqa: E731
    return dict(zip(CELLS, (*spread(live), *spread(archived), *spread(none))))


THERE, SHELVED = "отказ: уже есть", "отказ: в архиве"
FOUND = ("дописана имеющаяся",) * 2 + (THERE,) * 2  # the key of a load knows the spaces, not the other sign: it never writes into a row by it
WRITERS = {
    "загрузка": (_load("ter"), _answers(FOUND, SHELVED)),
    "загрузка, проба": (_load("ter", dry_run=True), _answers(FOUND, SHELVED)),
    "+ Запись": (_create(TER), _answers(THERE, SHELVED)),
    "+ Запись, наконечник": (_create(LUG), _answers(THERE, SHELVED)),
    "правка артикула REEL": (_rename(TER, "terArticle"), _answers(THERE, SHELVED)),
    "правка артикула BAG": (_rename(TER, "terArticleBag"), _answers(THERE, SHELVED)),
    "Excel, новая строка": (_excel(rename=False), _answers(THERE, SHELVED)),
    "Excel, правка артикула": (_excel(rename=True), _answers(THERE, SHELVED)),
    "Вернуть из архива": (_return(TER), _answers("отказ: действует другая", "записано")),
    "перечитывание зеркала": (_mirror, _answers("пропущена", "пропущена")),
    "скрипт данных": (_script(TER), _answers(THERE, SHELVED)),
    "скрипт данных, BAG": (_script(TER, bag=True), _answers(THERE, SHELVED)),
    "скрипт мимо репозитория": (_past(TER), _answers(THERE, "записано")),
}


@pytest.mark.parametrize("stored_in", TERMINAL_TABS, ids=["терминал", "наконечник"])
@pytest.mark.parametrize("writer", WRITERS)
def test_one_part_never_has_two_live_rows_whoever_writes_and_however(sessions, writer, stored_in):  # noqa: F811
    write, expected = WRITERS[writer]
    for (row, _spelling), stem in CELLS.items():
        if row == "действует":
            _save(sessions, _record(stored_in, STORED.format(stem)))
        elif row == "в архиве":
            plant(sessions, _record(stored_in, STORED.format(stem)), archived="дубль")
    before = _rows(sessions)

    assert write(sessions) == expected

    after = _rows(sessions)
    if "проба" in writer:
        assert sorted(after) == sorted(before)
    owners: dict[str, set] = {}
    for article, bag, live, _step, record_id in after:
        for key in terminal_parts({"terArticle": article, "terArticleBag": bag}) if live else ():
            owners.setdefault(key, set()).add(record_id)
    assert [key for key, ids in owners.items() if len(ids) > 1] == []
    with sessions() as session:
        assert terminal_key_drift(session) == []
    assert {row[-1] for row in before} <= {row[-1] for row in after}  # nobody's row is gone


def test_the_lug_load_says_in_which_table_the_part_is(sessions):  # noqa: F811
    """It reads «Наконечники» alone: main added a second row beside the one of «Терминалы», the same article letter for letter."""
    _save(sessions, _record(TER, "НВИ 2.5-4"))
    _save(sessions, _record(LUG, "НВИ 1.5-4", "НВИ 1.5-4Б"))
    load = lambda *rows: import_rows("lug", SqlAlchemyReferencesUnitOfWork(sessions), [ImportRowIn(fields=row) for row in rows], ACTOR, NOW, dry_run=False, limiter=None)  # noqa: E731
    report = load({"terArticle": "НВИ 2.5-4", "terStep": "7"}, {"terArticle": "НВИ 1.5-4", "terArticleBag": "НВИ 2,5-4"}, {"terArticle": "НВИ 6-4", "terArticleBag": "НВИ 1,5-4Б"},
                  {"terArticle": "НВИ 10-4", "terStep": "7"})
    assert (report.created, [item.key for item in report.updated]) == (["НВИ 10-4"], [])
    assert [(item.key, item.reason) for item in report.refused] == [
        ("НВИ 2.5-4", "в базе есть «НВИ 2.5-4» в таблице «Терминалы» — вторую строку не создаю"), ("НВИ 1.5-4", "в базе есть «НВИ 2.5-4» в таблице «Терминалы» — вторую строку не создаю"),
        ("НВИ 6-4", "в базе есть «НВИ 1.5-4Б» — напишите артикул так же")]
    assert {article for article, *_rest in _rows(sessions)} == {"НВИ 2.5-4", "НВИ 1.5-4", "НВИ 10-4"}


def test_no_command_puts_an_archived_part_beside_a_live_one(sessions):  # noqa: F811
    """«СЦНК.685169.002» in the archive and «СЦНК-685169-002» live: a card «СЦНК 685169 002» would have to choose. Nobody can write the second one, whichever of them
    is archived first; only an older base may have both."""
    dotted = _save(sessions, _record(TER, "СЦНК.685169.002"))
    archive = lambda record, back=False: set_record_archived(RecordArchiveCommand(  # noqa: E731
        record_id=record.id, reason="дубль", actor=ACTOR, now=NOW, archive=not back, brought=() if back else None), SqlAlchemyReferencesUnitOfWork(sessions))
    archive(dotted)
    for write in (_create(TER), _create(LUG), _rename(TER, "terArticle"), _rename(TER, "terArticleBag"), _script(LUG)):
        one = {("в архиве", "так же"): "СЦНК"}
        assert _with_cells(write, sessions, one, "{}-685169-002") == [SHELVED]
    assert _reported(import_rows("ter", SqlAlchemyReferencesUnitOfWork(sessions), [ImportRowIn(fields={"terArticle": "СЦНК-685169-002"})], ACTOR, NOW, dry_run=False, limiter=None),
                     {"cell": "СЦНК-685169-002"}) == {"cell": SHELVED}
    archive(dotted, back=True)
    hyphen = plant(sessions, _record(LUG, "СЦНК-685169-002"), archived="дубль")
    with pytest.raises(ReferenceValidationError, match="Вернуть нельзя: действует «СЦНК.685169.002» — это та же деталь"):
        archive(hyphen, back=True)
    # The pair of an older base: a third row is sent to the live one, and the live one is edited as any other.
    for tab in TERMINAL_TABS:
        with pytest.raises(ReferenceValidationError, match="уже есть в базе.* — «СЦНК.685169.002»: вторую строку не создаю"):
            _save(sessions, _record(tab, "СЦНК 685169 002"))
    edit = lambda field, old, value: edit_record(EditRecordCommand(record_id=dotted.id, edits=(FieldEdit(field, old, value),), actor=ACTOR, now=NOW), SqlAlchemyReferencesUnitOfWork(sessions))  # noqa: E731
    edit("terStep", "", "5")
    edit("terArticleBag", "", "СЦНК.685169.003")
    assert ("СЦНК.685169.002", "СЦНК.685169.003", True, "5", dotted.id) in _rows(sessions)


def _with_cells(write, sessions, cells: dict, spelling: str) -> list[str]:  # noqa: F811
    """The same writer over other cells."""
    was, spellings = dict(CELLS), dict(SPELLINGS)
    try:
        CELLS.clear(), CELLS.update(cells), SPELLINGS.update(dict.fromkeys(SPELLINGS, spelling))
        return list(write(sessions).values())
    finally:
        CELLS.clear(), CELLS.update(was), SPELLINGS.update(spellings)


def test_the_index_refuses_what_the_listener_did_not_see(sessions):  # noqa: F811
    """Rows and keys written by SQL: the database itself. A row written by SQL without its keys is not seen by the index — the drift check names it."""
    from sqlalchemy import insert
    from app.modules.references.infrastructure import ReferenceRecordRow, TerminalArticleKeyRow, TerminalRecordRow
    _save(sessions, _record(LUG, "НВИ 2.5-4"))
    row = _record(TER, "НВИ 2,5-4")
    values = {name: getattr(row, name) for name in ("id", "display_text", "normalized_search", "source_sheet", "sort_key", "fields")}
    with sessions() as session:
        session.execute(insert(ReferenceRecordRow).values(id=row.id, tab="ter"))
        session.execute(insert(TerminalRecordRow.__table__).values(tab="ter", mirror_key="", edited_in_erp=False, **values))
        assert [article for article, _stored, _wanted in terminal_key_drift(session)] == ["НВИ 2,5-4"]
        with pytest.raises(IntegrityError):
            session.execute(insert(TerminalArticleKeyRow.__table__), [{"record_id": row.id, "key": key, "live": True} for key in terminal_parts(row.fields)])
        session.rollback()


def test_a_script_that_adds_two_rows_of_one_part_at_once_is_told_both(sessions):  # noqa: F811
    from app.modules.references.infrastructure import RECORD_ROWS, _write_row
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        for record in (_record(TER, "НВИ 2.5-4"), _record(LUG, "НВИ 2,5-4")):
            row = RECORD_ROWS[record.tab.value](id=record.id)
            _write_row(row, record, True)
            uow.session.add(row)
        with pytest.raises(ReferenceValidationError, match="Эта деталь уже есть в базе — «НВИ 2[.,]5-4»"):
            uow.commit()
    assert _rows(sessions) == []


def test_a_row_changed_by_sql_is_put_right_on_the_screen(sessions):  # noqa: F811
    """Its stored keys are of the article it had: typed back, it is no twin of itself, and the keys are right again."""
    from sqlalchemy import update
    from app.modules.references.infrastructure import TerminalRecordRow
    row = _save(sessions, _record(TER, "НВИ 2.5-4"))
    with sessions() as session:
        session.execute(update(TerminalRecordRow.__table__).where(TerminalRecordRow.id == row.id).values(fields={**row.fields, "terArticle": "ДРУГОЙ-1", REEL: "ДРУГОЙ-1"}))
        session.commit()
        assert [article for article, _stored, _wanted in terminal_key_drift(session)] == ["ДРУГОЙ-1"]
    edit_record(EditRecordCommand(record_id=row.id, edits=(FieldEdit("terArticle", "ДРУГОЙ-1", "НВИ 2,5-4"),), actor=ACTOR, now=NOW), SqlAlchemyReferencesUnitOfWork(sessions))
    with sessions() as session:
        assert terminal_key_drift(session) == [] and [article for article, *_rest in _rows(sessions)] == ["НВИ 2,5-4"]


def test_a_row_keeps_its_part_through_every_edit_of_its_own(sessions):  # noqa: F811
    """No twin of itself: another sign, a BAG article, the other table, the archive and back, the deletion — and an edit of another cell writes no key."""
    row = _save(sessions, _record(TER, "НВИ 2.5-4"))
    keys = lambda: {key: live for _article, stored, _wanted in [("", *_stored(sessions, row.id), None)] for key, live in stored.items()}  # noqa: E731
    first = _stored(sessions, row.id)[0]
    assert first and all(first.values())
    edit = lambda field, old, value: edit_record(EditRecordCommand(record_id=row.id, edits=(FieldEdit(field, old, value),), actor=ACTOR, now=NOW), SqlAlchemyReferencesUnitOfWork(sessions))  # noqa: E731
    edit("terStep", "", "5")
    assert keys() == first
    edit("terArticle", "НВИ 2.5-4", "НВИ 2,5-4")
    edit("terArticleBag", "", "НВИ 2.5-4Б")
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        uow.tech_operations.save(replace(uow.tech_operations.get(row.id), tab=LUG))
        uow.commit()
    assert set(keys()) == set(terminal_parts({"terArticle": "НВИ 2,5-4", "terArticleBag": "НВИ 2.5-4Б"})) and all(keys().values())
    for archive in (True, False):
        set_record_archived(RecordArchiveCommand(record_id=row.id, reason="проверка", actor=ACTOR, now=NOW, archive=archive, brought=None if archive else ()), SqlAlchemyReferencesUnitOfWork(sessions))
        assert set(keys().values()) == {not archive}
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        uow.tech_operations.delete(row.id)
        uow.commit()
    assert keys() == {}
    _save(sessions, _record(TER, "НВИ 2.5-4"))  # the part is free again


def _stored(sessions, record_id) -> tuple[dict[str, bool]]:  # noqa: F811
    from sqlalchemy import select
    from app.modules.references.infrastructure import TerminalArticleKeyRow
    with sessions() as session:
        return ({row.key: row.live for row in session.scalars(select(TerminalArticleKeyRow).where(TerminalArticleKeyRow.record_id == record_id))},)


def test_a_mirror_with_two_rows_of_one_part_is_not_loaded(sessions):  # noqa: F811
    """Which of them is right nobody can say: nothing is written, both are named — the same article twice as well."""
    kept = _save(sessions, _record(TER, "КЕПТ-1"))
    for pair in (("НВИ 2.5-4", "НВИ 2,5-4"), ("НВИ 2.5-4", "НВИ 2.5-4"), ("43030-0001", "430300001")):
        command = ReplaceSnapshotCommand(schema_version=14, source_updated_at=NOW, actor=ACTOR, now=NOW, keep_other_tabs=True, records=tuple(
            TechRecordInput(tab=TER, display_text=article, search_text="", source_sheet="БД.ТЕР", sort_key=str(place), fields={"terArticle": article}) for place, article in enumerate(pair)))
        with pytest.raises(ReferenceValidationError, match=re.escape(f"две строки одной детали: «{pair[0]}» и «{pair[1]}»")):
            replace_snapshot_report(command, SqlAlchemyReferencesUnitOfWork(sessions))
        assert [article for article, *_rest in _rows(sessions)] == ["КЕПТ-1"], kept
