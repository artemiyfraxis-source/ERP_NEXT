"""«Одна деталь — одна действующая строка» (coordinator 24.12.2026, migration 0276): {who writes} × {the part's row: live / archived / none} × {how the article is
written} — one expected answer per cell, in both tables. The part's row is stored as «… 2.5-4». Whatever the answer, afterwards no two live rows are one part and
the stored keys are the ones the application would compute. An archived row refuses a new row of its part; a row that is there may take the part — and then neither
of the two can be moved by the archive commands: a card would silently go from the norm of one to the norm of the other."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
import re
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError

from app.modules.references.application import (
    CreateRecordCommand, EditRecordCommand, FieldEdit, RecordArchiveCommand, ReplaceSnapshotCommand, TechRecordInput, archived_record_reasons, create_record, edit_record,
    mirror_keys, replace_snapshot_report, resolvable_records, set_record_archived,
)
from app.modules.references.domain import TERMINAL_TABS, ReferenceValidationError, TechOperationRecord, TechOperationTab
from app.modules.references.importers import ARCHIVED_REASON, import_rows
from app.modules.references.infrastructure import LugRecordRow, SqlAlchemyReferencesUnitOfWork, TerminalRecordRow, archived_part_pairs, terminal_key_drift
from app.modules.references.load_mirror import ACTOR
from app.modules.references.roundtrip import export_file, import_file
from app.modules.references.technology import TerminalRecord, find_terminal_records, sync_schema_fields, terminal_parts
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
    if text == ARCHIVED_REASON or "запись в архиве" in text:
        return "отказ: в архиве"
    if text.startswith("Вернуть нельзя"):
        return "отказ: действует другая"
    if text.startswith("В архив нельзя"):
        return "отказ: общая с архивной"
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


def _load_bag(new: bool):
    """A load whose rows bring their BAG article: rows there are, or the ones it adds."""
    def write(sessions):  # noqa: F811
        reels = {cell: f"{stem}-КАТУШКА" for cell, stem in CELLS.items()}
        for reel in () if new else reels.values():
            _save(sessions, _record(TER, reel))
        report = import_rows("ter", SqlAlchemyReferencesUnitOfWork(sessions), [ImportRowIn(fields={"terArticle": reels[cell], "terArticleBag": SPELLINGS[cell[1]].format(stem)})
                                                                              for cell, stem in CELLS.items()], ACTOR, NOW, dry_run=False, limiter=None)
        return _reported(report, reels)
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


def _script_edit(tab):
    """The same script over a row there is."""
    def one(sessions, article, stem):  # noqa: F811
        row = _save(sessions, _record(tab, f"{stem}-{uuid4().hex[:8]}"))
        _save(sessions, replace(row, fields={**row.fields, "terArticleBag": article, BAG: article}))
    return lambda sessions: _each(sessions, one)


def _shelve(tab, bag: bool):
    """«В архив» of the live row of the part; the base has none — of a live one written so, by its REEL or BAG article, that stands beside the archived one."""
    def one(sessions, article, stem):  # noqa: F811
        part = terminal_parts({"terArticle": article}).keys()
        found = [record_id for reel, own, live, _step, record_id in _rows(sessions) if live and part & terminal_parts({"terArticle": reel, "terArticleBag": own}).keys()]
        shelved = found or [plant(sessions, _record(tab, f"{stem}-{uuid4().hex[:8]}", article) if bag else _record(tab, article)).id]
        set_record_archived(RecordArchiveCommand(record_id=shelved[0], reason="не нужна", actor=ACTOR, now=NOW, archive=True), SqlAlchemyReferencesUnitOfWork(sessions))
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


THERE, SHELVED, WRITTEN = "отказ: уже есть", "отказ: в архиве", "дописана имеющаяся"
FOUND = (WRITTEN,) * 2 + (THERE,) * 2  # the key of a load knows the spaces, not the other sign: it never writes into a row by it
WRITERS = {
    "загрузка": (_load("ter"), _answers(FOUND, SHELVED)),
    "загрузка, проба": (_load("ter", dry_run=True), _answers(FOUND, SHELVED)),
    "загрузка, BAG новой строки": (_load_bag(new=True), _answers(THERE, SHELVED)),
    "загрузка, BAG имеющейся строки": (_load_bag(new=False), _answers(THERE, WRITTEN, WRITTEN)),
    "+ Запись": (_create(TER), _answers(THERE, SHELVED)),
    "+ Запись, наконечник": (_create(LUG), _answers(THERE, SHELVED)),
    "правка артикула REEL": (_rename(TER, "terArticle"), _answers(THERE, "записано")),
    "правка артикула BAG": (_rename(TER, "terArticleBag"), _answers(THERE, "записано")),
    "Excel, новая строка": (_excel(rename=False), _answers(THERE, SHELVED)),
    "Excel, правка артикула": (_excel(rename=True), _answers(THERE, "записано")),
    "В архив, общий REEL": (_shelve(TER, bag=False), _answers("записано", "отказ: общая с архивной")),
    "В архив, общий BAG": (_shelve(LUG, bag=True), _answers("записано", "отказ: общая с архивной")),
    "Вернуть из архива": (_return(TER), _answers("отказ: действует другая", "записано")),
    "перечитывание зеркала": (_mirror, _answers("пропущена", "пропущена")),
    "скрипт данных": (_script(TER), _answers(THERE, SHELVED)),
    "скрипт данных, BAG": (_script(TER, bag=True), _answers(THERE, SHELVED)),
    "скрипт данных, правка BAG": (_script_edit(TER), _answers(THERE, "записано")),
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


def _loaded(sessions, table: str, *rows) -> tuple[list[str], list[str], dict[str, str]]:  # noqa: F811
    """(added, written into, refused → why) of one load."""
    report = import_rows(table, SqlAlchemyReferencesUnitOfWork(sessions), [ImportRowIn(fields=row) for row in rows], ACTOR, NOW, dry_run=False, limiter=None)
    return report.created, [item.key for item in report.updated], {item.key: item.reason for item in report.refused}


def _archive(sessions, record, back: bool = False):  # noqa: F811
    return set_record_archived(RecordArchiveCommand(record_id=record.id, reason="дубль", actor=ACTOR, now=NOW, archive=not back, brought=() if back else None),
                               SqlAlchemyReferencesUnitOfWork(sessions))


def _edit(sessions, record, field: str, old: str, value: str):  # noqa: F811
    return edit_record(EditRecordCommand(record_id=record.id, edits=(FieldEdit(field, old, value),), actor=ACTOR, now=NOW), SqlAlchemyReferencesUnitOfWork(sessions))


def test_the_lug_load_says_in_which_table_the_part_is(sessions):  # noqa: F811
    """It reads «Наконечники» alone: main added a second row beside the one of «Терминалы», the same article letter for letter."""
    _save(sessions, _record(TER, "НВИ 2.5-4"))
    _save(sessions, _record(LUG, "НВИ 1.5-4", "НВИ 1.5-4Б"))
    assert _loaded(sessions, "lug", {"terArticle": "НВИ 2.5-4", "terStep": "7"}, {"terArticle": "НВИ 1.5-4", "terArticleBag": "НВИ 2,5-4"},
                   {"terArticle": "НВИ 6-4", "terArticleBag": "НВИ 1,5-4Б"}, {"terArticle": "НВИ 10-4", "terStep": "7"}) == (["НВИ 10-4"], [], {
        "НВИ 2.5-4": "в базе есть «НВИ 2.5-4» в таблице «Терминалы» — вторую строку не создаю",
        "НВИ 1.5-4": "артикул BAG «НВИ 2,5-4» уже есть в базе — «НВИ 2.5-4» в таблице «Терминалы»: у детали одна действующая строка",
        "НВИ 6-4": "артикул BAG «НВИ 1,5-4Б» уже есть в базе — «НВИ 1.5-4» (артикул BAG «НВИ 1.5-4Б»): у детали одна действующая строка"})
    assert {article for article, *_rest in _rows(sessions)} == {"НВИ 2.5-4", "НВИ 1.5-4", "НВИ 10-4"}


def test_a_load_tells_to_write_it_so_only_where_that_would_help(sessions):  # noqa: F811
    """The file finds its row by the REEL article: another sign there — write it as the base does, in whichever of the two tables the row is, for БД.ТЕР reads both. The BAG
    article written letter for letter as the base has it, or the article of a row this very load has added, no spelling helps: the row that has the part is named."""
    _save(sessions, _record(TER, "КОНТ 2.5-4", "КОНТ 2.5-4Б"))
    _save(sessions, _record(TER, "ДРУГОЙ-1"))
    _save(sessions, _record(LUG, "КОНТ 4.5-1"))
    _archive(sessions, _save(sessions, _record(TER, "КОНТ 1.5-4")))
    created, updated, refused = _loaded(
        sessions, "ter", {"terArticle": "КОНТ 2,5-4"}, {"terArticle": "КОНТ 2,5-4Б"}, {"terArticle": "КОНТ 4,5-1"}, {"terArticle": "ДРУГОЙ-1", "terArticleBag": "КОНТ 2.5-4"},
        {"terArticle": "НОВЫЙ-1", "terArticleBag": "КОНТ 2.5-4Б"}, {"terArticle": "НОВЫЙ-2", "terArticleBag": "КОНТ 1.5-4"}, {"terArticle": "КОНТ 1,5-4"},
        {"terArticle": "НОВЫЙ-3", "terArticleBag": "НОВЫЙ-3Б"}, {"terArticle": "НОВЫЙ-3Б"})
    assert (created, updated) == (["НОВЫЙ-3"], [])
    assert refused == {
        "КОНТ 2,5-4": "в базе есть «КОНТ 2.5-4» — напишите артикул так же",
        "КОНТ 2,5-4Б": "в базе есть «КОНТ 2.5-4Б» (артикул BAG строки «КОНТ 2.5-4») — напишите артикул так же",
        "КОНТ 4,5-1": "в базе есть «КОНТ 4.5-1» — напишите артикул так же",
        "ДРУГОЙ-1": "артикул BAG «КОНТ 2.5-4» уже есть в базе — «КОНТ 2.5-4»: у детали одна действующая строка",
        "НОВЫЙ-1": "артикул BAG «КОНТ 2.5-4Б» уже есть в базе — «КОНТ 2.5-4» (артикул BAG «КОНТ 2.5-4Б»): у детали одна действующая строка",
        "НОВЫЙ-2": "артикул BAG «КОНТ 1.5-4» уже есть в базе — «КОНТ 1.5-4»: запись в архиве, верните её из архива в «Базе данных»",
        "КОНТ 1,5-4": ARCHIVED_REASON,
        "НОВЫЙ-3Б": "в базе есть «НОВЫЙ-3» (артикул BAG «НОВЫЙ-3Б») — вторую строку не создаю"}
    for step, article in enumerate(("КОНТ 2.5-4", "КОНТ 2.5-4Б", "КОНТ 4.5-1"), start=1):  # the advice is right: written as the base has it, each finds its row
        assert _loaded(sessions, "ter", {"terArticle": article, "terStep": str(step)})[1:] == ([article], {})


def test_the_screen_names_the_row_that_has_the_part(sessions):  # noqa: F811
    """«+ Запись» and an edit of a cell: which article is taken, by which row, of which table."""
    _save(sessions, _record(LUG, "НВИ 2.5-4", "НВИ 2.5-4Б"))
    row = _save(sessions, _record(TER, "ДРУГОЙ-1"))
    shelved = _save(sessions, _record(TER, "НВИ 1.5-4"))
    _archive(sessions, shelved)

    def said(write) -> str:
        with pytest.raises(ReferenceValidationError) as refused:
            write()
        return str(refused.value)
    new = lambda **cells: said(lambda: _save(sessions, _record(TER, **cells)))  # noqa: E731
    assert new(article="НВИ 2,5-4") == "Эта деталь уже есть в базе — «НВИ 2.5-4» в таблице «Наконечники»: вторую строку не создаю, откройте имеющуюся"
    assert new(article="НВИ 2,5-4Б") == \
        "Эта деталь уже есть в базе — «НВИ 2.5-4» (артикул BAG «НВИ 2.5-4Б») в таблице «Наконечники»: вторую строку не создаю, откройте имеющуюся"
    assert new(article="НВИ 1,5-4") == ("Эта деталь уже есть в базе — «НВИ 1.5-4», но запись в архиве (причина: дубль). Включите «Архив» над таблицей и верните её из архива — "
                                        "вторую такую запись не создаю")
    assert new(article="НОВЫЙ-1", bag="НВИ 1.5-4").startswith("Артикул BAG «НВИ 1.5-4» уже есть в базе — «НВИ 1.5-4», но запись в архиве (причина: дубль). ")
    assert said(lambda: _edit(sessions, row, "terArticleBag", "", "НВИ 2,5-4")) == \
        "Артикул BAG «НВИ 2,5-4» уже есть в базе — «НВИ 2.5-4» в таблице «Наконечники»: у детали одна действующая строка, откройте её"
    # both articles are taken: the live row first, then the one that has the REEL article
    assert new(article="НВИ 1.5-4", bag="НВИ 2.5-4").startswith("Артикул BAG «НВИ 2.5-4» уже есть в базе — «НВИ 2.5-4» в таблице «Наконечники»: ")
    _save(sessions, _record(TER, "НВИ 6-4"))
    assert new(article="НВИ 6-4", bag="НВИ 2.5-4").startswith("Эта деталь уже есть в базе — «НВИ 6-4»: ")
    assert len(_rows(sessions)) == 4


def _norm(sessions, article: str) -> list[str]:  # noqa: F811
    """The REEL articles of the rows a card that writes this article reads, as the build and «найти норму терминала» read the bases — whichever the base lists first."""
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        archived = archived_record_reasons(uow)
        records = [TerminalRecord.from_fields(record.fields, archived=record.id in archived)
                   for record in resolvable_records(uow.tech_operations.list(tab=TERMINAL_TABS, query="", limit=1000), archived)]
    answers = {tuple(sorted(row.article for row in find_terminal_records(order, article))) for order in (records, records[::-1])}
    assert len(answers) == 1, answers
    return list(answers.pop())


@pytest.mark.parametrize(("field", "taken"), [("terArticleBag", "39000039"), ("terArticleBag", "39-00-0039"), ("terArticle", "39000039"), ("terArticle", "39-00-0039")])
def test_a_live_row_takes_the_part_of_an_archived_one_and_the_archive_never_switches_the_norm(sessions, field, taken):  # noqa: F811
    """The duplicate goes to the archive, its article into the row that stays (coordinator 24.12.2026) — by either article, letter for letter too. From then on the live
    row is the part: the archived one does not come back beside it, and it does not go to the archive after the other — the cards would take the norm of the other row
    with nobody told. The way out is always there: the article leaves the live row, an edit that asks for a check of the cards."""
    kept, duplicate = _save(sessions, _record(TER, "39-00-0038")), _save(sessions, _record(LUG, "39000039"))
    _archive(sessions, duplicate)
    assert _norm(sessions, "39000039") == ["39000039"]  # an archived terminal still answers for its own article
    for tab in TERMINAL_TABS:  # a new row — never
        with pytest.raises(ReferenceValidationError, match="«39000039».*, но запись в архиве"):
            _save(sessions, _record(tab, "39 000039"))

    before = "39-00-0038" if field == "terArticle" else ""
    _edit(sessions, kept, field, before, taken)
    named = "39-00-0038" if field == "terArticleBag" else taken
    if taken == "39000039":  # letter for letter: the live row, whichever of the two stands first
        assert _norm(sessions, "39000039") == [named]
    assert _norm(sessions, "39 000039") == [named]
    with sessions() as session:
        assert terminal_key_drift(session) == [] and archived_part_pairs(session) == [("39000039", named, True)]
    place = f"«39-00-0038» (артикул BAG «{taken}»)" if field == "terArticleBag" else f"«{taken}»"
    with pytest.raises(ReferenceValidationError) as refused:
        _archive(sessions, duplicate, back=True)
    assert str(refused.value) == (f"Вернуть нельзя: «39000039» — та же деталь, что действующая строка {place} в таблице «Терминалы», а двух действующих строк у одной детали "
                                  f"не бывает. Сначала уберите «{taken}» из той строки")
    with pytest.raises(ReferenceValidationError) as refused:
        _archive(sessions, kept)
    assert str(refused.value) == (f"В архив нельзя: у строки в архиве «39000039» в таблице «Наконечники» тот же артикул «{taken}» — карты с «{taken}» взяли бы норму из неё. "
                                  f"Сначала уберите «{taken}» из этой строки; если нужна та, после этого верните её из архива")
    assert {(row[0], row[2]) for row in _rows(sessions)} == {(named, True), ("39000039", False)}  # nothing was written

    _edit(sessions, kept, field, taken, before)
    assert _norm(sessions, "39000039") == ["39000039"]
    _archive(sessions, kept)
    _archive(sessions, duplicate, back=True)
    assert {(row[0], row[2]) for row in _rows(sessions)} == {("39-00-0038", False), ("39000039", True)}


def test_the_pair_of_an_older_base_has_no_dead_end(sessions):  # noqa: F811
    """«43030-0001» in the archive beside the live «430300001»: the live one is edited as any other, takes the spelling of the archived one, and gives the part up."""
    duplicate = plant(sessions, _record(TER, "43030-0001"), archived="дубль")
    live = plant(sessions, _record(TER, "430300001"))
    _edit(sessions, live, "terStep", "", "5")
    _edit(sessions, live, "terArticle", "430300001", "43030-0001")
    assert _norm(sessions, "43030-0001") == ["43030-0001"] and _norm(sessions, "430300001") == ["43030-0001"]
    for record, back in ((duplicate, True), (live, False)):
        with pytest.raises(ReferenceValidationError, match="Сначала уберите «43030-0001» из"):
            _archive(sessions, record, back=back)
    _edit(sessions, live, "terArticle", "43030-0001", "")
    _archive(sessions, live)
    _archive(sessions, duplicate, back=True)
    assert {(article, is_live) for article, _bag, is_live, *_rest in _rows(sessions)} == {("43030-0001", True), ("", False)}


def test_no_new_row_of_an_archived_part(sessions):  # noqa: F811
    """«СЦНК.685169.002» in the archive, «СЦНК-685169-002» written by everybody who adds a row: a card «СЦНК 685169 002» would have to choose."""
    dotted = _save(sessions, _record(TER, "СЦНК.685169.002"))
    _archive(sessions, dotted)
    one = {("в архиве", "так же"): "СЦНК"}
    for write in (_create(TER), _create(LUG), _script(LUG), _script(TER, bag=True)):
        assert _with_cells(write, sessions, one, "{}-685169-002") == [SHELVED]
    assert _loaded(sessions, "ter", {"terArticle": "СЦНК-685169-002"}) == ([], [], {"СЦНК-685169-002": ARCHIVED_REASON})
    short = _save(sessions, _record(TER, "X1"))  # two characters: no key — then the article itself decides, as on main
    _archive(sessions, short)
    with pytest.raises(ReferenceValidationError, match="Запись с артикулом «X1» уже есть в базе, но запись в архиве"):
        create_record(CreateRecordCommand(tab=TER, fields={"terArticle": "X1", "terSeries": "XH"}, actor=ACTOR, now=NOW), SqlAlchemyReferencesUnitOfWork(sessions))
    create_record(CreateRecordCommand(tab=TER, fields={"terArticle": "X-1", "terSeries": "XH"}, actor=ACTOR, now=NOW), SqlAlchemyReferencesUnitOfWork(sessions))
    _archive(sessions, dotted, back=True)
    hyphen = plant(sessions, _record(LUG, "СЦНК-685169-002"), archived="дубль")
    with pytest.raises(ReferenceValidationError, match="Вернуть нельзя: «СЦНК-685169-002» — та же деталь, что действующая строка «СЦНК.685169.002» в таблице «Терминалы»"):
        _archive(sessions, hyphen, back=True)
    for tab in TERMINAL_TABS:  # the pair of an older base: a third row is sent to the live one
        with pytest.raises(ReferenceValidationError, match="уже есть в базе — «СЦНК.685169.002».*: вторую строку не создаю"):
            _save(sessions, _record(tab, "СЦНК 685169 002"))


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


@pytest.mark.parametrize("returned_in", TERMINAL_TABS, ids=["терминал", "наконечник"])
@pytest.mark.parametrize("returned_first", [True, False], ids=["меньший id", "больший id"])
def test_one_row_to_the_archive_and_its_twin_back_in_one_flush(sessions, returned_in, returned_first):  # noqa: F811
    """A script that swaps them: what leaves the index goes first, in whichever order the flush meets the two (by the key alone one of the orders was refused)."""
    from sqlalchemy import select
    from app.modules.references.domain import ReferenceKind
    from app.modules.references.infrastructure import ReferenceEntryRow
    low, high = sorted((uuid4(), uuid4()))
    returned = plant(sessions, replace(_record(returned_in, "ПАРА-1А.1"), id=low if returned_first else high), archived="дубль")
    shelved = plant(sessions, replace(_record(LUG if returned_in == TER else TER, "ПАРА 1А 1"), id=high if returned_first else low))
    with sessions() as session:
        session.delete(session.scalars(select(ReferenceEntryRow).where(ReferenceEntryRow.normalized_key == str(returned.id))).one())
        session.add(ReferenceEntryRow(id=uuid4(), kind=ReferenceKind.RECORD_ARCHIVE.value, key=str(shelved.id), normalized_key=str(shelved.id), value="дубль", position=0))
        session.commit()
        assert terminal_key_drift(session) == [] and archived_part_pairs(session) == [("ПАРА 1А 1", "ПАРА-1А.1", True)]
    assert {record_id: is_live for _reel, _bag, is_live, _step, record_id in _rows(sessions)} == {returned.id: True, shelved.id: False}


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


def test_keys_without_a_row_are_named_too(sessions):  # noqa: F811
    """A row deleted by SQL: its keys keep the part from everybody. A record that leaves the two tables through the ERP takes them along."""
    from sqlalchemy import delete
    gone, moved = _save(sessions, _record(TER, "УДАЛЁН-1")), _save(sessions, _record(LUG, "ПЕРЕЕХАЛ-1"))
    with sessions() as session:
        session.execute(delete(TerminalRecordRow.__table__).where(TerminalRecordRow.id == gone.id))
        session.commit()
        assert terminal_key_drift(session) == [(f"строки нет: {gone.id}", dict.fromkeys(terminal_parts(gone.fields), True), {})]
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        uow.tech_operations.save(replace(uow.tech_operations.get(moved.id), tab=TechOperationTab.COAX))
        uow.commit()
    assert _stored(sessions, moved.id) == ({},)
    _save(sessions, _record(TER, "ПЕРЕЕХАЛ-1"))


def _stored(sessions, record_id) -> tuple[dict[str, bool]]:  # noqa: F811
    from sqlalchemy import select
    from app.modules.references.infrastructure import TerminalArticleKeyRow
    with sessions() as session:
        return ({row.key: row.live for row in session.scalars(select(TerminalArticleKeyRow).where(TerminalArticleKeyRow.record_id == record_id))},)


def _mirror_rows(*rows) -> tuple[TechRecordInput, ...]:
    """(REEL, BAG, step[, the place in the sheet]) — a changed place is another mirror key of the same row."""
    return tuple(TechRecordInput(tab=TER, display_text=reel, search_text="", source_sheet="БД.ТЕР", sort_key=place[0] if place else reel,
                                 fields=sync_schema_fields("ter", {SHEET_SERIES: "XH", REEL: reel, BAG: bag, STEP: step})) for reel, bag, step, *place in rows)


def _reload(sessions, *rows, preserve: bool = True) -> int:  # noqa: F811
    """A reload of БД.ТЕР, as `load_mirror` (`preserve`) and `PUT …/snapshot` do it → how many of its rows were skipped."""
    return replace_snapshot_report(ReplaceSnapshotCommand(
        schema_version=14, source_updated_at=NOW, actor=ACTOR, now=NOW, keep_other_tabs=True, preserve_erp_edits=preserve, declared_tabs=(TER,), records=_mirror_rows(*rows)),
        SqlAlchemyReferencesUnitOfWork(sessions)).skipped_edited.get("ter", 0)


def _stored_rows(sessions) -> dict:  # noqa: F811
    """REEL article → every stored cell of its row, the id among them."""
    from sqlalchemy import select
    with sessions() as session:
        return {row["fields"]["terArticle"]: dict(row) for model in (TerminalRecordRow, LugRecordRow) for row in session.execute(select(model.__table__)).mappings()}


def _of_mirror(sessions, reel: str, bag: str = "", step: str = "", *place: str, archived: str | None = None) -> TechOperationRecord:  # noqa: F811
    """A row an earlier reload has left, nobody has edited it since — in the archive (`archived`) or not."""
    [row] = _mirror_rows((reel, bag, step, *place))
    record = TechOperationRecord.create(tab=TER, display_text=reel, search_text="", source_sheet="БД.ТЕР", sort_key=row.sort_key, fields=row.fields, mirror_key=mirror_keys([row])[0])
    return plant(sessions, record, archived=archived)


@pytest.mark.parametrize("preserve", [True, False], ids=["load_mirror", "PUT snapshot"])
def test_a_reload_keeps_the_live_row_of_a_part_that_is_in_the_archive_too(sessions, preserve):  # noqa: F811
    """The pair of an older base, both rows from the mirror: the reload skipped the live one as «a part that stays» and deleted its row — the archived one alone was left
    and the cards took its norm (review of #1677). The part is the ERP's now, as the mirror key of an archived row is: both rows stay as they are."""
    _of_mirror(sessions, "43030-0001", step="1", archived="дубль")
    _of_mirror(sessions, "430300001", step="2")
    before = _stored_rows(sessions)
    assert _norm(sessions, "43030 0001") == ["430300001"]
    for rows in ([("43030-0001", "", "1"), ("430300001", "", "2")],  # the same mirror
                 [("43030-0001", "", "1"), ("430300001", "", "9")],  # its cells changed
                 [("43030-0001", "", "1", "Я"), ("430300001", "", "2", "Б")],  # sorted anew: neither row has its mirror key any more
                 [("430300001", "39000039", "2")]):  # the archived one is gone from it
        assert _reload(sessions, *rows, ("ДРУГОЙ-1", "", str(len(rows))), preserve=preserve) == len(rows)
        assert {article: row for article, row in _stored_rows(sessions).items() if article != "ДРУГОЙ-1"} == before
        assert _stored_rows(sessions)["ДРУГОЙ-1"]["fields"]["terStep"] == str(len(rows))  # the others follow the mirror
        assert _norm(sessions, "43030 0001") == ["430300001"]
        with sessions() as session:
            assert terminal_key_drift(session) == []


@pytest.mark.parametrize("held", ["правлена в ERP", "наконечник, правлен в ERP", "в архиве"])
def test_a_reload_keeps_the_row_whose_new_bag_article_is_another_rows_part(sessions, held):  # noqa: F811
    """The mirror gives «КАТУШКА-1» the BAG article of a row that stays: main wrote it beside, then the whole row «КАТУШКА-1» was skipped and lost with its REEL article."""
    if held == "в архиве":
        plant(sessions, _record(TER, "ПАКЕТ-1"), archived="дубль")
    else:
        _save(sessions, _record(LUG if "наконечник" in held else TER, "ПАКЕТ-1"))
    for reel, bag in (("КАТУШКА-1", ""), ("КАТУШКА-2", "ПАКЕТ-2"), ("КАТУШКА-3", "")):
        _of_mirror(sessions, reel, bag, "1")
    before = _stored_rows(sessions)
    # what a kept row holds is held too: «ПАКЕТ-2» stays the BAG article of «КАТУШКА-2», so neither a new row «ПАКЕТ-2» nor «КАТУШКА-3» with it is written
    assert _reload(sessions, ("КАТУШКА-1", "ПАКЕТ-1", "2"), ("КАТУШКА-2", "ПАКЕТ 1", "2"), ("ПАКЕТ-2", "", "2"), ("КАТУШКА-3", "ПАКЕТ-2", "2"), ("НОВЫЙ-1", "", "2")) == 4
    after = _stored_rows(sessions)
    assert after.pop("НОВЫЙ-1")["fields"]["terStep"] == "2"
    assert after == before
    # the mirror is put right: every row is written again
    assert _reload(sessions, ("КАТУШКА-1", "", "2"), ("КАТУШКА-2", "ПАКЕТ-2", "2"), ("КАТУШКА-3", "", "2")) == 0
    assert {article: row["fields"]["terStep"] for article, row in _stored_rows(sessions).items()} == {"ПАКЕТ-1": "", "КАТУШКА-1": "2", "КАТУШКА-2": "2", "КАТУШКА-3": "2"}


def test_a_reload_does_not_lose_a_part_the_mirror_has_moved_to_a_skipped_row(sessions):  # noqa: F811
    """«ПАКЕТ-3» was a row of its own, the mirror has made it the BAG article of a row the ERP holds under another article: that row is skipped, so the part stays where it is."""
    _save(sessions, _record(TER, "КАТУШКА-3"))
    _of_mirror(sessions, "ПАКЕТ-3", step="1")
    before = _stored_rows(sessions)
    assert _reload(sessions, ("КАТУШКА-3", "ПАКЕТ-3", "2")) == 1
    assert _stored_rows(sessions) == before


def test_a_mirror_with_two_rows_of_one_part_is_not_loaded(sessions):  # noqa: F811
    """Which of them is right nobody can say: nothing is written, both are named — the same article twice as well."""
    kept = _save(sessions, _record(TER, "КЕПТ-1"))
    for pair in (("НВИ 2.5-4", "НВИ 2,5-4"), ("НВИ 2.5-4", "НВИ 2.5-4"), ("43030-0001", "430300001")):
        command = ReplaceSnapshotCommand(schema_version=14, source_updated_at=NOW, actor=ACTOR, now=NOW, keep_other_tabs=True, records=tuple(
            TechRecordInput(tab=TER, display_text=article, search_text="", source_sheet="БД.ТЕР", sort_key=str(place), fields={"terArticle": article}) for place, article in enumerate(pair)))
        with pytest.raises(ReferenceValidationError, match=re.escape(f"две строки одной детали: «{pair[0]}» и «{pair[1]}»")):
            replace_snapshot_report(command, SqlAlchemyReferencesUnitOfWork(sessions))
        assert [article for article, *_rest in _rows(sessions)] == ["КЕПТ-1"], kept
