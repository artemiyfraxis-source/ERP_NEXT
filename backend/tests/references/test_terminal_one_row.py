"""«Одна деталь — одна действующая строка» (coordinator 24.12.2026, migration 0276): {who writes} × {the part's row: live / archived / none} × {how the article is
written} — one expected answer per cell, in both tables. The part's row is stored as «… 2.5-4». Whatever the answer, afterwards no two live rows are one part and
the stored keys are the ones the application would compute. An archived row refuses a new row of its part; a row that is there may take the part — and then neither
of the two can be moved by the archive commands: a card would silently go from the norm of one to the norm of the other."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
import re
from uuid import UUID, uuid4

import pytest
from sqlalchemy.exc import IntegrityError

from app.modules.references.application import (
    CreateRecordCommand, EditRecordCommand, FieldEdit, RecordArchiveCommand, ReplaceSnapshotCommand, TechRecordInput, archived_record_reasons, create_record, edit_record,
    mirror_keys, replace_snapshot_report, resolvable_records, set_record_archived,
)
from app.modules.references.domain import TERMINAL_TABS, ReferenceKind, ReferenceValidationError, TechOperationRecord, TechOperationTab
from app.modules.references.importers import ARCHIVED_REASON, import_rows
from app.modules.references.infrastructure import (
    RECORD_ROWS, LugRecordRow, ReferenceEntryRow, SqlAlchemyReferencesUnitOfWork, TerminalRecordRow, _write_row, archived_part_pairs, terminal_key_drift,
)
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
# 0286: the same cells written with another dash or a Cyrillic look-alike (С, Е of «SCE»), alone and with the other sign
FOLDED_STORED = "{} SCE-2.5-4"
FOLDED = {"так же": "{} SCE–2.5−4", "с пробелами": "{} SСЕ-2.5-4", "другой знак": "{} SCE—2,5-4", "другой знак с пробелами": "{} sсе‑2 , 5–4"}
ROWS = ("действует", "в архиве", "нет")
CELLS = {(row, spelling): f"Ч{place}" for place, (row, spelling) in enumerate((row, spelling) for row in ROWS for spelling in SPELLINGS)}
TER, LUG = TERMINAL_TABS
REEL, BAG, STEP, SHEET_SERIES = "Артикул контакта (REEL)", "Артикул контакта (BAG)", "Шаг", "Series"


def _record(tab, article: str, bag: str = "") -> TechOperationRecord:
    """A row as the bases hold it: the columns of the sheet and the schema keys they fill."""
    return TechOperationRecord.create(tab=tab, display_text=article or bag, search_text="", source_sheet="", sort_key=str(uuid4()), edited_in_erp=True,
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
    assert (result.skipped_edited, result.unrefreshed, result.not_added) == ({"ter": len(spelled) - len(there)}, (), {})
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


@pytest.mark.parametrize("folded", [False, True], ids=["знак и пробелы", "тире и русские буквы"])
@pytest.mark.parametrize("stored_in", TERMINAL_TABS, ids=["терминал", "наконечник"])
@pytest.mark.parametrize("writer", WRITERS)
def test_one_part_never_has_two_live_rows_whoever_writes_and_however(sessions, writer, stored_in, folded, monkeypatch):  # noqa: F811
    write, expected = WRITERS[writer]
    if folded:
        monkeypatch.setitem(globals(), "STORED", FOLDED_STORED)
        for spelling, written in FOLDED.items():
            monkeypatch.setitem(SPELLINGS, spelling, written)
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
    """It reads «Наконечники» alone: main added a second row beside the one of «Терминалы», the same article letter for letter. No spelling finds that row there."""
    _save(sessions, _record(TER, "НВИ 2.5-4"))
    _save(sessions, _record(LUG, "НВИ 1.5-4", "НВИ 1.5-4Б"))
    assert _loaded(sessions, "lug", {"terArticle": "НВИ 2.5-4", "terStep": "7"}, {"terArticle": "НВИ 2,5-4"}, {"terArticle": "НВИ 1.5-4", "terArticleBag": "НВИ 2,5-4"},
                   {"terArticle": "НВИ 6-4", "terArticleBag": "НВИ 1,5-4Б"}, {"terArticle": "НВИ 10-4", "terStep": "7"}) == (["НВИ 10-4"], [], {
        "НВИ 2.5-4": "в базе есть «НВИ 2.5-4» в таблице «Терминалы» — вторую строку не создаю",
        "НВИ 2,5-4": "в базе есть «НВИ 2.5-4» в таблице «Терминалы» — вторую строку не создаю",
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
    cell = "Артикул контакта (пакет)" if field == "terArticleBag" else "Артикул контакта (катушка)"
    with pytest.raises(ReferenceValidationError) as refused:
        _archive(sessions, duplicate, back=True)
    assert str(refused.value) == (f"Вернуть нельзя: «39000039» — та же деталь, что у действующей строки «{named}» в таблице «Терминалы», а двух действующих строк у одной детали "
                                  f"не бывает.\nСначала очистите в той строке ячейку «{cell}»: карты с «{taken}» возьмут норму из этой записи, проверка выданных ЭТК запросится.")
    with pytest.raises(ReferenceValidationError) as refused:
        _archive(sessions, kept)
    assert str(refused.value) == (f"В архив нельзя: у строки в архиве «39000039» в таблице «Наконечники» тот же артикул «{taken}» — карты с ним молча взяли бы норму из неё.\n"
                                  f"Сначала очистите ячейку «{cell}» этой строки: карты с «{taken}» возьмут норму строки из архива, проверка выданных ЭТК запросится. "
                                  "Нужна та строка — после этого верните её из архива.")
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
        with pytest.raises(ReferenceValidationError, match=r"\nСначала очистите .*ячейку «Артикул контакта \(катушка\)».* «43030-0001»"):
            _archive(sessions, record, back=back)
    _edit(sessions, live, "terArticle", "43030-0001", "")
    _archive(sessions, live)
    _archive(sessions, duplicate, back=True)
    assert {(article, is_live) for article, _bag, is_live, *_rest in _rows(sessions)} == {("43030-0001", True), ("", False)}


def test_the_archive_names_the_cell_as_the_window_of_that_row_shows_it(sessions):  # noqa: F811
    """The rows of the sheet have the column «Артикул контакта (REEL)» and no BAG one; a row of the generator's form has the card's own cells alone."""
    duplicate = plant(sessions, _record(TER, "ДУБЛЬ-1"), archived="дубль")
    for fields, cell in (({SHEET_SERIES: "XH", REEL: "ЛИСТ-1", "terArticleBag": "ДУБЛЬ-1"}, "Артикул BAG (россыпь)"), ({"terSeries": "XH", "terArticle": "ДУБЛЬ 1"}, "Артикул контакта")):
        row = plant(sessions, replace(_record(TER, "x"), fields=sync_schema_fields("ter", fields)))
        with pytest.raises(ReferenceValidationError, match=re.escape(f"Сначала очистите ячейку «{cell}» этой строки")):
            _archive(sessions, row)
        with pytest.raises(ReferenceValidationError, match=re.escape(f"Сначала очистите в той строке ячейку «{cell}»")):
            _archive(sessions, duplicate, back=True)
        with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
            uow.tech_operations.delete(row.id)
            uow.commit()


CELLS_OF_A_ROW = {"катушка": ("terArticle",), "пакет": ("terArticleBag",), "обе ячейки": ("terArticle", "terArticleBag")}
SHOWN = {"строка листа": {"terArticle": "Артикул контакта (катушка)", "terArticleBag": "Артикул контакта (пакет)"},
         "строка формы": {"terArticle": "Артикул контакта", "terArticleBag": "Артикул BAG (россыпь)"}}


@pytest.mark.parametrize("archive", [True, False], ids=["В архив", "Вернуть"])
@pytest.mark.parametrize("stands", CELLS_OF_A_ROW.values(), ids=CELLS_OF_A_ROW)
def test_the_refusal_names_exactly_the_cells_that_hold_the_article(sessions, stands, archive):  # noqa: F811
    """{the cells of the LIVE row the shared article stands in} × {«В архив», «Вернуть»}: the refusal names these cells and no other, both at once, by the names the window of that
    row gives them; cleared, they let the command pass, and nothing less does. Whatever else the two rows are: the other cell of the live one empty or of another article, the
    archived one with the article in either cell or in both, by another sign, in the other table."""
    from itertools import product
    for number, (shown, shelved_in, other, tab) in enumerate(product(SHOWN, CELLS_OF_A_ROW.values(), ("",) if len(stands) == 2 else ("", "ДРУГОЙ"), TERMINAL_TABS)):
        article = f"ОБЩИЙ-{number}.5"
        cells = {cell: article if cell in stands else other and f"{other}-{number}.5" for cell in SHOWN[shown]}
        row = _record(tab, *cells.values())
        live = plant(sessions, row if shown == "строка листа" else replace(row, fields={"terSeries": "XH", **cells}))
        shelved = plant(sessions, _record(TER, *(f"ОБЩИЙ {number},5" if cell in shelved_in else "" for cell in SHOWN[shown])), archived="дубль")
        switch = lambda: _archive(sessions, live) if archive else _archive(sessions, shelved, back=True)  # noqa: E731, B023
        for place, cell in enumerate(stands):
            with pytest.raises(ReferenceValidationError) as refused:
                switch()
            assert re.findall("«(Артикул [^»]*)»", str(refused.value)) == [SHOWN[shown][left] for left in stands[place:]], (shown, shelved_in, other, tab, str(refused.value))
            assert f"«{article}»" in str(refused.value) and "артикул BAG" not in str(refused.value)
            _edit(sessions, live, cell, article, "")
        switch()


def test_a_row_without_a_reel_article_is_called_by_its_bag_one(sessions):  # noqa: F811
    """73 of the 528 rows of the sheet have that one alone: in the refusal of a second row and in the check of the base."""
    from sqlalchemy import delete
    from app.modules.references.infrastructure import TerminalArticleKeyRow
    live = _save(sessions, _record(TER, "", "39-00-0040"))
    with pytest.raises(ReferenceValidationError, match="^Эта деталь уже есть в базе — «39-00-0040»: вторую строку не создаю"):
        _save(sessions, _record(TER, "39000040"))
    plant(sessions, _record(TER, "", "39000040"), archived="дубль")
    with sessions() as session:
        assert archived_part_pairs(session) == [("39000040", "39-00-0040", True)]
        session.execute(delete(TerminalArticleKeyRow).where(TerminalArticleKeyRow.record_id == live.id))
        assert [article for article, _stored, _wanted in terminal_key_drift(session)] == ["39-00-0040"]


def test_a_duplicate_that_shares_both_articles_is_told_both_cells_at_once(sessions):  # noqa: F811
    """A true duplicate has the REEL and the BAG article of the row that stays: one refusal, not two in turn. The other article may be in a third row, live or archived."""
    as_id = lambda record, number: replace(record, id=UUID(int=number))  # noqa: E731  (the row of the REEL article is named first, whatever the ids)
    duplicate = plant(sessions, as_id(_record(TER, "39-00-0039", "39-00-0046"), 3), archived="дубль")
    live = plant(sessions, as_id(_record(TER, "39000039", "39000046"), 4))
    with pytest.raises(ReferenceValidationError) as refused:
        _archive(sessions, live)
    assert str(refused.value) == (
        "В архив нельзя: у строки в архиве «39-00-0039» те же артикулы «39000039» и «39000046» — карты с ними молча взяли бы норму из неё.\n"
        "Сначала очистите ячейки «Артикул контакта (катушка)» и «Артикул контакта (пакет)» этой строки: карты с «39000039» и «39000046» возьмут норму строки из архива, проверка "
        "выданных ЭТК запросится. Нужна та строка — после этого верните её из архива.")
    _edit(sessions, live, "terArticleBag", "39000046", "")
    third = _save(sessions, as_id(_record(LUG, "КАТУШКА-1"), 1))
    _edit(sessions, third, "terArticleBag", "", "39000046")
    with pytest.raises(ReferenceValidationError) as refused:
        _archive(sessions, duplicate, back=True)
    assert str(refused.value) == (
        "Вернуть нельзя: «39-00-0039» и «39-00-0046» — те же детали, что у действующих строк «39000039» и «КАТУШКА-1» в таблице «Наконечники», а двух действующих строк у одной "
        "детали не бывает.\nСначала очистите в строке «39000039» ячейку «Артикул контакта (катушка)» и в строке «КАТУШКА-1» ячейку «Артикул контакта (пакет)»: карты с «39000039» "
        "и «39000046» возьмут норму из этой записи, проверка выданных ЭТК запросится.")
    plant(sessions, as_id(_record(LUG, "39000046"), 2), archived="дубль")
    _edit(sessions, live, "terArticleBag", "", "39000053")
    _edit(sessions, third, "terArticleBag", "39000046", "")
    _edit(sessions, live, "terArticleBag", "39000053", "39000046")
    with pytest.raises(ReferenceValidationError) as refused:
        _archive(sessions, live)
    assert str(refused.value).startswith(
        "В архив нельзя: у строк в архиве «39-00-0039» и «39000046» в таблице «Наконечники» те же артикулы «39000039» и «39000046» — карты с ними молча взяли бы норму из них.\n")
    assert str(refused.value).endswith("возьмут норму строк из архива, проверка выданных ЭТК запросится. Нужна одна из тех строк — после этого верните её из архива.")
    _edit(sessions, live, "terArticleBag", "39000046", "")
    _edit(sessions, live, "terArticle", "39000039", "")
    _archive(sessions, duplicate, back=True)
    _archive(sessions, live)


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
    with pytest.raises(ReferenceValidationError, match="Вернуть нельзя: «СЦНК-685169-002» — та же деталь, что у действующей строки «СЦНК.685169.002» в таблице «Терминалы»"):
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
    from app.modules.references.infrastructure import ReferenceRecordRow, TerminalArticleKeyRow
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
    row = _save(sessions, _record(TER, "НВИ 2.5-4"))
    with sessions() as session:
        session.execute(update(TerminalRecordRow.__table__).where(TerminalRecordRow.id == row.id).values(fields={**row.fields, "terArticle": "ДРУГОЙ-1", REEL: "ДРУГОЙ-1"}))
        session.commit()
        assert [article for article, _stored, _wanted in terminal_key_drift(session)] == ["ДРУГОЙ-1"]
    shelved = plant(sessions, _record(TER, "НВИ 2.5-4"), archived="дубль")  # no cell of the live row to clear is named: none holds the part, only the index knows it
    with pytest.raises(ReferenceValidationError, match="Эта деталь уже есть в базе — «ДРУГОЙ-1»: "):
        _archive(sessions, shelved, back=True)
    edit_record(EditRecordCommand(record_id=row.id, edits=(FieldEdit("terArticle", "ДРУГОЙ-1", "НВИ 2,5-4"),), actor=ACTOR, now=NOW), SqlAlchemyReferencesUnitOfWork(sessions))
    with sessions() as session:
        assert terminal_key_drift(session) == [] and {(article, live) for article, _bag, live, *_rest in _rows(sessions)} == {("НВИ 2,5-4", True), ("НВИ 2.5-4", False)}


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
    """(REEL, BAG, step) of the lines of one series, as `read_mirror` gives them: the article is no part of the mirror key — the key is the maker, the series, the product
    and the number of the line among the equal ones (411 of the 528 rows of the mirror share theirs), so a line above moves the keys of those below."""
    return tuple(TechRecordInput(tab=TER, display_text="JST | XH | контакт", search_text="", source_sheet="БД.ТЕР", sort_key="",
                                 fields=sync_schema_fields("ter", {SHEET_SERIES: "XH", REEL: reel, BAG: bag, STEP: step})) for reel, bag, step in rows)


def _left_by_reload(sessions, *rows, archived: tuple[str, ...] = ()) -> None:  # noqa: F811
    """The base as an earlier reload of these lines left it, nobody has edited them since; some went to the archive."""
    lines = _mirror_rows(*rows)
    for line, key in sorted(zip(lines, mirror_keys(lines)), key=lambda pair: pair[0].fields["terArticle"] not in archived):  # an older base: the archived one first
        plant(sessions, TechOperationRecord.create(tab=TER, display_text=line.display_text, search_text="", source_sheet="БД.ТЕР", sort_key=line.sort_key, fields=line.fields, mirror_key=key),
              archived="дубль" if line.fields["terArticle"] in archived else None)


def _reload(sessions, *rows, preserve: bool = True) -> tuple[int, tuple[str, ...], tuple[str, ...]]:  # noqa: F811
    """A reload of БД.ТЕР, as `load_mirror` (`preserve`) and `PUT …/snapshot` do it → (lines whose record is the ERP's own, articles left as they were, articles not added)."""
    result = replace_snapshot_report(ReplaceSnapshotCommand(
        schema_version=14, source_updated_at=NOW, actor=ACTOR, now=NOW, keep_other_tabs=True, preserve_erp_edits=preserve, declared_tabs=(TER,), records=_mirror_rows(*rows)),
        SqlAlchemyReferencesUnitOfWork(sessions))
    return result.skipped_edited.get("ter", 0), result.unrefreshed, tuple(result.not_added)


def _stored_rows(sessions) -> dict:  # noqa: F811
    """REEL article → every stored cell of its row, the id among them."""
    from sqlalchemy import select
    with sessions() as session:
        found = [dict(row) for model in (TerminalRecordRow, LugRecordRow) for row in session.execute(select(model.__table__)).mappings()]
    assert len({row["fields"]["terArticle"] for row in found}) == len(found)
    return {row["fields"]["terArticle"]: row for row in found}


def _steps(sessions) -> dict[str, str]:  # noqa: F811
    return {article: row["fields"]["terStep"] for article, row in _stored_rows(sessions).items()}


PAIR = (("43030-0001", "", "1"), ("430300001", "", "1"))


@pytest.mark.parametrize("preserve", [True, False], ids=["load_mirror", "PUT snapshot"])
@pytest.mark.parametrize(("mirror", "told"), [
    ((*PAIR, ("ДРУГОЙ-1", "", "2"), ("ДРУГОЙ-2", "", "2")), (1, ("430300001",), ())),
    ((("43030-0001", "", "9"), ("430300001", "39000039", "9"), ("ДРУГОЙ-1", "", "2"), ("ДРУГОЙ-2", "", "2")), (1, ("430300001",), ())),
    # a line above: every key below it is another row's — the new line has the key of the archived row and is passed over, as on main; main said nothing of it
    ((("НОВЫЙ-1", "", "2"), *PAIR, ("ДРУГОЙ-1", "", "2"), ("ДРУГОЙ-2", "", "2")), (1, ("430300001",), ("НОВЫЙ-1",))),
    # the archived one is no more in the sheet: the live one has its key now, main passed it over and deleted its row
    ((PAIR[1], ("ДРУГОЙ-1", "", "2"), ("ДРУГОЙ-2", "", "2")), (0, ("430300001",), ())),
    ((PAIR[1], PAIR[0], ("ДРУГОЙ-2", "", "2"), ("ДРУГОЙ-1", "", "2")), (1, ("430300001",), ()))],
    ids=["тот же лист", "ячейки другие", "строка выше", "архивной в листе нет", "порядок другой"])
def test_a_reload_keeps_the_live_row_of_a_part_that_is_in_the_archive_too(sessions, mirror, told, preserve):  # noqa: F811
    """The pair of an older base, both rows from the mirror: the reload skipped the live one as «a part that stays» and deleted its row — the archived one alone was left
    and the cards took its norm (review of #1677). The part is the ERP's now, as the mirror key of an archived row is: both rows stay as they are, the others follow. Of the
    lines the one of the archived row is counted as the ERP's, whichever key it has; the live row is named, and so is the line whose article the base has nowhere."""
    _left_by_reload(sessions, *PAIR, ("ДРУГОЙ-1", "", "1"), ("ДРУГОЙ-2", "", "1"), archived=("43030-0001",))
    before = _stored_rows(sessions)
    assert _norm(sessions, "43030 0001") == ["430300001"]
    for _again in range(2):
        assert _reload(sessions, *mirror, preserve=preserve) == told
        after = _stored_rows(sessions)
        assert {article: after.pop(article)["fields"]["terStep"] for article in ("ДРУГОЙ-1", "ДРУГОЙ-2")} == {"ДРУГОЙ-1": "2", "ДРУГОЙ-2": "2"}
        assert after == {article: before[article] for article in ("43030-0001", "430300001")}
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
    _left_by_reload(sessions, ("КАТУШКА-1", "", "1"), ("КАТУШКА-2", "ПАКЕТ-2", "1"), ("КАТУШКА-3", "", "1"), ("КАТУШКА-4", "", "1"))
    before = _stored_rows(sessions)
    # what a kept row holds is held too: «ПАКЕТ-2» stays the BAG article of «КАТУШКА-2», so neither a new row «ПАКЕТ-2» nor «КАТУШКА-3» with it is written
    assert _reload(sessions, ("КАТУШКА-1", "ПАКЕТ-1", "2"), ("КАТУШКА-2", "ПАКЕТ 1", "2"), ("ПАКЕТ-2", "", "2"), ("КАТУШКА-3", "ПАКЕТ-2", "2"), ("КАТУШКА-4", "", "2"),
                   ("НОВЫЙ-1", "", "2")) == (0, ("КАТУШКА-1", "КАТУШКА-2", "КАТУШКА-3"), ())
    after = _stored_rows(sessions)
    assert {article: after.pop(article)["fields"]["terStep"] for article in ("КАТУШКА-4", "НОВЫЙ-1")} == {"КАТУШКА-4": "2", "НОВЫЙ-1": "2"}
    assert after == {article: row for article, row in before.items() if article != "КАТУШКА-4"}
    # the mirror is put right: every row is written again
    assert _reload(sessions, ("КАТУШКА-1", "", "3"), ("КАТУШКА-2", "ПАКЕТ-2", "3"), ("КАТУШКА-3", "", "3"), ("КАТУШКА-4", "", "3")) == (0, (), ())
    assert _steps(sessions) == {"ПАКЕТ-1": "", "КАТУШКА-1": "3", "КАТУШКА-2": "3", "КАТУШКА-3": "3", "КАТУШКА-4": "3"}


def test_a_reload_does_not_lose_a_part_the_mirror_has_moved_to_a_skipped_row(sessions):  # noqa: F811
    """«ПАКЕТ-3» was a row of its own, the mirror has made it the BAG article of a row the ERP holds under another article: that row is skipped, so the part stays where it is."""
    _save(sessions, _record(TER, "КАТУШКА-3"))
    _left_by_reload(sessions, ("ДРУГОЙ-1", "", "1"), ("ПАКЕТ-3", "", "1"))
    before = _stored_rows(sessions)
    assert _reload(sessions, ("ДРУГОЙ-1", "", "2"), ("КАТУШКА-3", "ПАКЕТ-3", "2")) == (1, ("ПАКЕТ-3",), ())
    after = _stored_rows(sessions)
    assert after.pop("ДРУГОЙ-1")["fields"]["terStep"] == "2" and after == {article: before[article] for article in ("КАТУШКА-3", "ПАКЕТ-3")}


def test_a_reload_that_renames_a_row_to_a_part_of_the_erp_leaves_the_row_it_was(sessions):  # noqa: F811
    """The line «СТАРЫЙ-1» says «ПРАВЛЕНА-1» now, which is an ERP row: the line is skipped, and the row of its mirror key — nowhere else in the mirror — stays. A key that a
    new line above has only moved to another article holds nothing: those rows follow the mirror."""
    _save(sessions, _record(TER, "ПРАВЛЕНА-1"))
    _left_by_reload(sessions, ("СТАРЫЙ-1", "", "1"), ("ДРУГОЙ-1", "", "1"))
    before = _stored_rows(sessions)
    assert _reload(sessions, ("ПРАВЛЕНА-1", "", "2"), ("ДРУГОЙ-1", "", "2")) == (1, ("СТАРЫЙ-1",), ())
    after = _stored_rows(sessions)
    assert after.pop("ДРУГОЙ-1")["fields"]["terStep"] == "2" and after == {article: before[article] for article in ("ПРАВЛЕНА-1", "СТАРЫЙ-1")}
    assert _reload(sessions, ("ПРАВЛЕНА-1", "", "3"), ("СТАРЫЙ-1", "", "3"), ("ДРУГОЙ-1", "", "3")) == (1, (), ())
    assert _steps(sessions) == {"ПРАВЛЕНА-1": "", "СТАРЫЙ-1": "3", "ДРУГОЙ-1": "3"}


def test_a_row_the_mirror_has_no_more_goes_as_before(sessions):  # noqa: F811
    """A line passed over because its mirror key is an edited row's says nothing of another row with that key: what left the sheet leaves the base, as on main. The line
    itself has a new article, which the base has nowhere now: main counted it as «правлено в ERP» and named it nowhere (third review of #1677)."""
    _left_by_reload(sessions, ("ОСТАЛСЯ-1", "", "1"), ("УШЁЛ-1", "", "1"))
    plant(sessions, replace(_record(TER, "ПРАВЛЕНА-1"), mirror_key=mirror_keys(_mirror_rows(("ОСТАЛСЯ-1", "", ""), ("НОВЫЙ-1", "", "")))[1]))
    assert _reload(sessions, ("ОСТАЛСЯ-1", "", "2"), ("НОВЫЙ-1", "", "2")) == (0, (), ("НОВЫЙ-1",))
    assert _steps(sessions) == {"ОСТАЛСЯ-1": "2", "ПРАВЛЕНА-1": ""}


def _with_key(record, place: int, *rows):
    """The record under the mirror key of that line of the sheet."""
    return replace(record, mirror_key=mirror_keys(_mirror_rows(*rows))[place])


def test_a_reload_refreshes_a_row_whose_part_another_line_still_brings(sessions):  # noqa: F811
    """The sheet has «ПАРА-А» with the BAG article «ПАРА-Б» and a line of «ПАРА-Б» of its own; the ERP has taken the BAG article off «ПАРА-А». The line of «ПАРА-А» is passed
    over as an edited one — it froze the untouched row «ПАРА-Б» for good, its own line was left out with it (second review of #1677)."""
    sheet = lambda step, *more: (("ПАРА-А", "ПАРА-Б", step), ("ПАРА-Б", *(more or ("",)), step))  # noqa: E731
    plant(sessions, _with_key(_record(TER, "ПАРА-А"), 0, *sheet("1")))
    plant(sessions, replace(_with_key(_record(TER, "ПАРА-Б"), 1, *sheet("1")), edited_in_erp=False))
    before = _stored_rows(sessions)["ПАРА-Б"]
    assert _reload(sessions, *sheet("2")) == (1, (), ())
    assert _steps(sessions) == {"ПАРА-А": "", "ПАРА-Б": "2"}
    # the line of «ПАРА-Б» is no more in the sheet, or cannot be written itself: the row stays, for «ПАРА-А» is passed over all the same
    _save(sessions, _record(LUG, "ЗАНЯТ-1"))
    for lines in (sheet("3")[:1], sheet("3", "ЗАНЯТ-1")):
        stays = _stored_rows(sessions)["ПАРА-Б"]
        assert _reload(sessions, *lines) == (1, ("ПАРА-Б",), ())
        assert _stored_rows(sessions)["ПАРА-Б"] == stays != before


def test_a_row_deleted_in_the_erp_takes_nobody_along_when_its_line_leaves_the_sheet(sessions):  # noqa: F811
    """The line below gets the mirror key of the deleted row and is thrown away as deleted — main deleted its row too."""
    from app.modules.references.application import delete_record
    lines = (("УДАЛЁН-1", "", "2"), ("ОСТАЛСЯ-1", "", "2"), ("ДРУГОЙ-1", "", "2"))
    _left_by_reload(sessions, *((reel, bag, "1") for reel, bag, _step in lines))
    before = _stored_rows(sessions)
    delete_record(before["УДАЛЁН-1"]["id"], ACTOR, NOW, SqlAlchemyReferencesUnitOfWork(sessions))
    assert _reload(sessions, *lines) == (0, (), ("УДАЛЁН-1",))
    assert _steps(sessions) == {"ОСТАЛСЯ-1": "2", "ДРУГОЙ-1": "2"}
    stays = _stored_rows(sessions)["ОСТАЛСЯ-1"]
    for step in ("3", "4"):
        assert _reload(sessions, *((reel, bag, step) for reel, bag, _step in lines[1:])) == (0, ("ОСТАЛСЯ-1",), ())
        assert _stored_rows(sessions)["ОСТАЛСЯ-1"] == stays and _steps(sessions)["ДРУГОЙ-1"] == step


def _parts(row) -> set[str]:
    return set(terminal_parts(row.fields))


def _articles(row) -> list[str]:
    return [article for article in (row.fields["terArticle"], row.fields.get("terArticleBag")) if article]


def _random_reloads(sessions, seed):  # noqa: F811
    """Random bases — rows as the mirror left them, edited and renamed, archived, deleted, a live one beside an archived one of its part, with a BAG article alone or one too short
    for a key — and random sheets: lines dropped, added, renamed, in another order, with another BAG article. Each load that is not refused as a whole: the lines of the sheet, those
    `left_out` and `deleted` (by the mirror key of a row deleted in the ERP) among them, the rows after it by id, the ids of the rows `before` it, of the ERP's own among them
    (`of_erp`: the archived, `shelf`, and the edited ones where edits are kept) and of the `frozen` ones, which stay and are not, the parts live rows had, and what it said."""
    import random
    from types import SimpleNamespace
    rnd, loaded = random.Random(seed), 0
    spell = lambda article: rnd.choice([article, article, article.replace("-", " "), article.replace(".", ","), article.replace("-", "")])  # noqa: E731
    cells = lambda row: (row.fields, row.mirror_key, row.edited_in_erp, row.tab)  # noqa: E731

    def keyed(lines) -> list[TechOperationRecord]:
        rows = _mirror_rows(*lines)
        return [TechOperationRecord.create(tab=TER, display_text=row.display_text, search_text="", source_sheet="", sort_key="", fields=row.fields, mirror_key=key)
                for row, key in zip(rows, mirror_keys(rows))]
    for case in range(25):
        names = [f"ДЕТ-{number}.5" for number in range(10)]
        rnd.shuffle(names)
        old = [(names.pop(), names.pop() if rnd.random() < .3 else "", "1") for _line in range(rnd.randint(2, 5))]
        if rnd.random() < .3:
            old[0] = ("", old[0][0], "1") if rnd.random() < .5 else ("Ж1", old[0][1], "1")  # the BAG article alone, two characters
        live, archived, dead = [], [], set()
        for number, row in enumerate(keyed(old)):
            fate = rnd.random()
            if fate < .25:
                archived.append(row)
                if fate < .15:  # an older base: the live one beside it is the mirror's too, or the ERP's
                    live.append(replace(_record(rnd.choice(TERMINAL_TABS), spell(_articles(row)[0])), mirror_key=rnd.choice(["", row.mirror_key]), edited_in_erp=rnd.random() < .4))
            elif fate < .5:
                live.append(replace(row, fields={**row.fields, "terStep": "erp", "terArticle": rnd.choice([row.fields["terArticle"], f"ПРАВКА-{number}.7"])}, edited_in_erp=True))
            elif fate < .85:
                live.append(row)
            elif fate < .95:
                dead.add(row.mirror_key)  # deleted in the ERP: the journal remembers its mirror key
        sheet = [(spell(rnd.choice([reel] * 6 + ["НОВЫЙ-7.1"])), rnd.choice([bag] * 4 + ["ПРАВКА-0.7", old[0][0], old[-1][0]]), "2") for reel, bag, _step in old if rnd.random() < .85]
        sheet.insert(rnd.randint(0, len(sheet)), (f"НОВЫЙ-{rnd.randint(0, 4)}.1", "", "2"))
        if rnd.random() < .3:
            rnd.shuffle(sheet)
        lines, preserve = keyed(sheet), rnd.random() < .7
        deleted = tuple(line for line in lines if preserve and line.mirror_key in dead)  # as `replace_snapshot_report` tells them
        with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
            stored = lambda: {row.id: row for model in (TerminalRecordRow, LugRecordRow) for row in uow.session.query(model)}  # noqa: E731, B023
            for row in (*archived, *live):
                if row in archived:
                    uow.session.add(ReferenceEntryRow(id=uuid4(), kind="record_archive", key=str(row.id), normalized_key=str(row.id), value="дубль", position=0))
                _write_row(planted := RECORD_ROWS[row.tab.value](id=row.id), row, row.edited_in_erp)
                uow.session.add(planted)
            uow.session.flush()
            before = {record_id: cells(row) for record_id, row in stored().items()}
            shelf = {row.id for row in archived}
            of_erp = shelf | {row.id for row in live if preserve and row.edited_in_erp}
            held = {key for row in live for key in _parts(row)}
            try:
                skips = uow.tech_operations.replace([line for line in lines if line not in deleted], schema_version=14, source_updated_at=NOW, imported_at=NOW, preserve_erp_edits=preserve,
                                                    keep_tabs=tuple(tab for tab in TechOperationTab if tab not in TERMINAL_TABS), deleted=deleted,
                                                    keep_mirror_keys=frozenset((TER, line.mirror_key) for line in deleted))
            except ReferenceValidationError as refused:
                assert "две строки одной детали" in str(refused)
                continue
            after = stored()
            stay = {record_id for record_id in before if record_id in after}
            assert of_erp <= stay and all(cells(after[record_id]) == before[record_id] for record_id in stay)
            assert terminal_key_drift(uow.session) == []
            new = [cells(row) for record_id, row in after.items() if record_id not in before]
            yield SimpleNamespace(case=case, lines=lines, left_out=[line for line in lines if (line.fields, line.mirror_key, False, "ter") not in new], deleted=deleted, after=after,
                                  keys_of_erp={before[record_id][1] for record_id in of_erp}, of_erp=of_erp, shelf=shelf, frozen=stay - of_erp, held=held, skips=skips)
            loaded += 1
            uow.session.rollback()
    assert loaded > 12


def test_a_line_dropped_by_a_path_no_reason_knows_is_named_all_the_same(sessions):  # noqa: F811
    """The repository is given lines of a table it leaves alone — no command does that: a line is in the base or it is told, the reason is not made up."""
    _save(sessions, _record(TER, "ЕСТЬ-1"))
    lines = [TechOperationRecord.create(tab=TER, display_text="x", search_text="", source_sheet="", sort_key="", fields=line.fields, mirror_key=str(place))
             for place, line in enumerate(_mirror_rows(("ЕСТЬ 1", "", "2"), ("НОВЫЙ-1", "", "2")))]
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        skips = uow.tech_operations.replace(lines, schema_version=14, source_updated_at=NOW, imported_at=NOW, keep_tabs=tuple(TechOperationTab))
        assert (skips.edited, skips.unrefreshed, skips.not_added) == ({"ter": 1}, (), {"НОВЫЙ-1": ""})
    assert [article for article, *_rest in _rows(sessions)] == ["ЕСТЬ-1"]


@pytest.mark.parametrize(("lines", "more"), [(50, []), (53, ["… и ещё 3"])])
def test_a_list_the_journal_cuts_says_so(sessions, lines, more):  # noqa: F811
    """The answer of the command names them all, the journal the first fifty — and how many more there are."""
    from sqlalchemy import select
    from app.shared.persistence import AuditEventRow
    plant(sessions, _record(TER, "ПАКЕТ-1"), archived="дубль")
    articles = [f"НОВЫЙ-{number:02}" for number in range(lines)]
    assert _reload(sessions, *((article, "ПАКЕТ-1", "1") for article in articles)) == (0, (), tuple(articles))
    with sessions() as session:
        [event] = session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == "references.tech_snapshot_replaced"))
        assert event.details["terminals_not_added"] == [*articles[:50], *more]


@pytest.mark.parametrize("seed", range(4))
def test_no_sheet_takes_a_part_away_from_the_base(sessions, seed):  # noqa: F811
    """Whatever the reload does (`_random_reloads`): a row of the ERP is as it was; a part the sheet has and a live row had has a live row; and nothing is frozen that need not
    be — a line is left out only for its mirror key, for a part of an ERP row, or because writing it over the rows in its way would take away a part of theirs that no other
    line brings. The rows that stayed are named."""
    for load in _random_reloads(sessions, seed):
        in_sheet = {key for line in load.lines for key in _parts(line)}
        assert load.held & in_sheet <= {key for record_id, row in load.after.items() if record_id not in load.shelf for key in _parts(row)}, (load.case, "a part is lost")
        frozen = [load.after[record_id] for record_id in load.frozen]
        of_erp_parts = {key for record_id in load.of_erp for key in _parts(load.after[record_id])}
        for line in load.left_out:
            if line not in load.deleted and line.mirror_key not in load.keys_of_erp and not _parts(line) & of_erp_parts:
                in_the_way = {key for row in frozen for key in _parts(row) if _parts(row) & _parts(line)}
                assert in_the_way & in_sheet - _parts(line), (load.case, "a line is left out for nothing", line.fields)
        assert load.skips.unrefreshed == tuple(sorted({_articles(row)[0] for row in frozen})), load.case


@pytest.mark.parametrize("seed", range(4))
def test_every_article_of_the_sheet_is_in_the_base_or_named(sessions, seed):  # noqa: F811
    """After any reload (`_random_reloads`) the articles of the sheet no row of the base has are the articles it names as not added — not a rule of the paths a line is dropped by
    but a question to the base (coordinator 25.12.2026). A line is called by its REEL article, by the BAG one where it has none. And every line that is not written is told
    once: named itself, or by the row of its article that stayed as it was, or counted as the ERP's own — one without any article too, for only its mirror key can drop it —
    or known as deleted there."""
    names = lambda article: set(terminal_parts({"terArticle": article})) or {article}  # noqa: E731
    for load in _random_reloads(sessions, seed):
        rows = {record_id: _articles(row) for record_id, row in load.after.items()}
        there = {name for articles in rows.values() for article in articles for name in names(article)}
        missing = {article for line in load.lines for article in _articles(line)[:1] if not names(article) & there}
        assert set(load.skips.not_added) == missing, load.case
        counted = 0
        for article in ("".join(_articles(line)[:1]) for line in load.left_out if line not in load.deleted):
            its = {record_id for record_id, articles in rows.items() if article in articles} or {
                record_id for record_id, articles in rows.items() if any(names(article) & names(other) for other in articles)}
            counted += article not in missing and not its & load.frozen
        assert load.skips.edited == ({"ter": counted} if counted else {}), load.case


def test_a_mirror_with_two_rows_of_one_part_is_not_loaded(sessions):  # noqa: F811
    """Which of them is right nobody can say: nothing is written, both are named — the same article twice as well."""
    kept = _save(sessions, _record(TER, "КЕПТ-1"))
    for pair in (("НВИ 2.5-4", "НВИ 2,5-4"), ("НВИ 2.5-4", "НВИ 2.5-4"), ("43030-0001", "430300001")):
        command = ReplaceSnapshotCommand(schema_version=14, source_updated_at=NOW, actor=ACTOR, now=NOW, keep_other_tabs=True, records=tuple(
            TechRecordInput(tab=TER, display_text=article, search_text="", source_sheet="БД.ТЕР", sort_key=str(place), fields={"terArticle": article}) for place, article in enumerate(pair)))
        with pytest.raises(ReferenceValidationError, match=re.escape(f"две строки одной детали: «{pair[0]}» и «{pair[1]}»")):
            replace_snapshot_report(command, SqlAlchemyReferencesUnitOfWork(sessions))
        assert [article for article, *_rest in _rows(sessions)] == ["КЕПТ-1"], kept


# --- 0286 (REF-W06, 28.12.2026): one key for every dash and every look-alike letter; the articles are invented ---

LOOK = dict(zip("АВЕКМНОРСТХУавекмнорстху", "ABEKMHOPCTXYabekmhopctxy"))  # as `latinArt` of `frontend/src/terminalPick.ts`


def test_every_dash_and_every_look_alike_letter_is_one_key():
    from app.modules.references.technology import _article_key, _decimal_article, part_keys
    for key in (_article_key, _decimal_article, part_keys):
        for dash in "\u2010\u2011\u2012\u2013\u2014\u2015\u2212":
            assert key(f"SCZQ{dash}003T {dash} P0.5") == key("SCZQ-003T - P0.5") == key("sczq 003t p0.5"), dash
        assert len(LOOK) == 24
        for cyrillic, latin in LOOK.items():
            assert key(f"Q{cyrillic}Z-1.5") == key(f"Q{latin}Z-1.5"), cyrillic
            assert key(f"Ж{cyrillic}З-1.5") != key(f"Ж{latin}З-1.5"), cyrillic  # not a Latin letter beside it: «НВИ», «ТМ» are Russian words
        # what is no look-alike, and what is another article
        assert key("QИZ-1") != key("QNZ-1") and key("Q-12") != key("Q-13") and key("НВИ 2.5-4") != key("НВИ 25-4") and key("Q–2.5–4") != key("Q–25–4")
    assert _article_key("НВИ 2,5-4") == "нви2щжжщ5жщж4" and _article_key("ТМ") == "тм" and _article_key("ТМ") != _article_key("TM")
    assert part_keys("НВИ 2,5-4") == {"нви2щжжщ5жщж4", "нви2щжщ5жщж4"} and part_keys("ТМ–55") == {"тм55"}
    assert part_keys("Q–9") == part_keys("———") == part_keys(None) == set()


ONE = "SCZQ-003T-P0.5"
OTHERS = {"тире": "SCZQ–003T−P0.5", "буквы": "SСZQ-003Т-Р0.5", "тире и буквы": "SСZQ—003Т‑Р0.5"}


@pytest.mark.parametrize("asked", OTHERS.values(), ids=OTHERS)
def test_a_card_finds_the_row_whichever_way_either_is_written(asked):
    """`find_terminal_records`, `matching_terminal_records`, `resolve_terminal`: the base has the hyphen and the card the dash, or the other way round; with the maker's
    name before the article and the «(N)» of a JST reel after it."""
    from app.modules.references.technology import lookup_keys, matching_terminal_records, resolve_terminal, wire_section
    for stored, article in ((ONE, asked), (asked, ONE)):
        row = TerminalRecord.from_fields({"terArticle": stored, "terApplicator": "S1/M1/A1", "terCrimpHeight": "0,80", "awgFrom": "24", "awgTo": "20"})
        other = TerminalRecord.from_fields({"terArticle": "SCZQ-004T-P0.5"})
        for written in (article, f"JST {article}", f"{article}(N)"):
            assert find_terminal_records([other, row], written) == matching_terminal_records([other, row], written) == (row,), written
            found = resolve_terminal([other, row], written, [wire_section("AWG 22")])
            assert (found.applicator, found.rivals) == ("S1/M1/A1", ()) and found.crimp_height.endswith("0,80"), written
        assert find_terminal_records([other, row], article.replace(".", ",")) == () and find_terminal_records([other, row], article.replace(".", ","), any_sign=True) == (row,)
        in_bag = TerminalRecord.from_fields({"terArticle": "КАТУШКА-1", "terArticleBag": stored})
        assert find_terminal_records([in_bag], article) == (in_bag,)
        assert lookup_keys(row) == lookup_keys(TerminalRecord.from_fields({"terArticle": article}))


@pytest.mark.parametrize("written", OTHERS.values(), ids=OTHERS)
def test_a_card_takes_the_live_row_before_the_archived_twin(sessions, written):  # noqa: F811
    """`techcard_build._archived_rivals`: the build is told of an archived row that a live one of another spelling stands beside."""
    from app.workflows.techcard_build import _archived_rivals
    shelved, alone = _record(TER, written), _record(TER, "ОДНА-1")
    live = _record(LUG, ONE)
    assert _archived_rivals([shelved, live, alone], {shelved.id, alone.id}) == (0,)
    plant(sessions, shelved, archived="дубль")
    assert _norm(sessions, ONE.replace("-", " ")) == [written]
    plant(sessions, live)
    assert _norm(sessions, ONE.replace("-", " ")) == [ONE] and _norm(sessions, ONE) == [ONE]


@pytest.mark.parametrize("written", OTHERS.values(), ids=OTHERS)
def test_the_twin_is_refused_by_the_name_of_the_row_that_is_there(sessions, written):  # noqa: F811
    """«+ Запись», an edit of either cell, «Вернуть», «В архив»: the row is named as it is stored, and so is its table."""
    _save(sessions, _record(TER, ONE))
    other = _save(sessions, _record(LUG, "ДРУГОЙ-1"))

    def said(write) -> str:
        with pytest.raises(ReferenceValidationError) as refused:
            write()
        return str(refused.value)
    create = lambda tab: create_record(CreateRecordCommand(tab=tab, fields={"terArticle": written, "terSeries": "XH"}, actor=ACTOR, now=NOW), SqlAlchemyReferencesUnitOfWork(sessions))  # noqa: E731
    assert said(lambda: create(TER)) == f"Эта деталь уже есть в базе — «{ONE}»: вторую строку не создаю, откройте имеющуюся"
    assert said(lambda: create(LUG)) == f"Эта деталь уже есть в базе — «{ONE}» в таблице «Терминалы»: вторую строку не создаю, откройте имеющуюся"
    assert f"«{ONE}» в таблице «Терминалы»" in said(lambda: _edit(sessions, other, "terArticle", "ДРУГОЙ-1", written))
    assert said(lambda: _edit(sessions, other, "terArticleBag", "", written)) == \
        f"Артикул BAG «{written}» уже есть в базе — «{ONE}» в таблице «Терминалы»: у детали одна действующая строка, откройте её"
    shelved = plant(sessions, _record(LUG, written), archived="дубль")
    assert said(lambda: _archive(sessions, shelved, back=True)).startswith(
        f"Вернуть нельзя: «{written}» — та же деталь, что у действующей строки «{ONE}» в таблице «Терминалы», а двух действующих строк у одной детали не бывает.\n"
        "Сначала очистите в той строке ячейку «Артикул контакта (катушка)»")
    live = next(record_id for article, _bag, _live, _step, record_id in _rows(sessions) if article == ONE)
    with pytest.raises(ReferenceValidationError, match=re.escape(f"В архив нельзя: у строки в архиве «{written}» в таблице «Наконечники» тот же артикул «{ONE}»")):
        set_record_archived(RecordArchiveCommand(record_id=live, reason="дубль", actor=ACTOR, now=NOW, archive=True), SqlAlchemyReferencesUnitOfWork(sessions))
    assert {(article, is_live) for article, _bag, is_live, *_rest in _rows(sessions)} == {(ONE, True), ("ДРУГОЙ-1", True), (written, False)}
    with sessions() as session:
        assert terminal_key_drift(session) == [] and archived_part_pairs(session) == [(written, ONE, True)]


@pytest.mark.parametrize("written", OTHERS.values(), ids=OTHERS)
def test_a_load_writes_into_the_row_and_leaves_its_article_as_it_is(sessions, written):  # noqa: F811
    """The stored spelling stays (owner 12.10.2026), the row of the other table too; two spellings of one part in one file are one row of it."""
    _save(sessions, _record(TER, ONE, "SCZQ-003T-B"))
    _save(sessions, _record(LUG, written.replace("003", "004")))
    before = _stored_rows(sessions)
    created, updated, refused = _loaded(sessions, "ter", {"terArticle": written, "terStep": "7"}, {"terArticle": ONE.replace("003", "004"), "terStep": "8"})
    assert (created, refused) == ([], {}) and len(updated) == 2
    after = _stored_rows(sessions)
    for article, step in ((ONE, "7"), (written.replace("003", "004"), "8")):
        changed = {name for name, value in after[article]["fields"].items() if value != before[article]["fields"].get(name)}
        assert after[article]["fields"]["terStep"] == step and changed <= {"terStep", STEP}, changed
        assert _stored(sessions, after[article]["id"]) == (dict.fromkeys(terminal_parts(after[article]["fields"]), True),)
    # by the BAG article of the row; a table that does not hold the row names it; another decimal sign still writes nothing
    assert _loaded(sessions, "ter", {"terArticle": "SСZQ–003T–B", "terStep": "9"})[2] == {} and _steps(sessions)[ONE] == "9"
    assert _loaded(sessions, "lug", {"terArticle": written})[2] == {written: f"в базе есть «{ONE}» в таблице «Терминалы» — вторую строку не создаю"}
    signed = written.replace(".", ",")
    assert _loaded(sessions, "ter", {"terArticle": signed, "terStep": "1"}) == ([], [], {signed: f"в базе есть «{ONE}» — напишите артикул так же"})
    assert set(_steps(sessions)) == {ONE, written.replace("003", "004")}


@pytest.mark.parametrize("written", OTHERS.values(), ids=OTHERS)
def test_a_reload_of_the_mirror_knows_the_part_by_another_spelling(sessions, written):  # noqa: F811
    """A line of the part of an ERP row is left out and counted; an untouched row whose line is spelled anew follows it; two spellings in the sheet stop the reload."""
    _save(sessions, _record(TER, ONE))
    _left_by_reload(sessions, ("ЛИСТ-1", "", "1"), ("QZZ-2", "", "1"))
    before = _stored_rows(sessions)[ONE]
    assert _reload(sessions, ("ЛИСТ-1", "", "2"), ("QZZ–2", "", "2"), (written, "", "2")) == (1, (), ())
    assert _steps(sessions) == {ONE: "", "ЛИСТ-1": "2", "QZZ–2": "2"} and _stored_rows(sessions)[ONE] == before
    same = _stored_rows(sessions)
    pair = (written.replace("003", "005"), ONE.replace("003", "005"))
    with pytest.raises(ReferenceValidationError, match=re.escape(f"две строки одной детали: «{pair[0]}» и «{pair[1]}»")):
        _reload(sessions, *((article, "", "3") for article in pair))
    assert _stored_rows(sessions) == same
    with sessions() as session:
        assert terminal_key_drift(session) == []


def test_the_drift_names_a_row_with_the_keys_of_before_0286(sessions):  # noqa: F811
    """A base whose keys were not filled anew: the integrity snapshot counts it (`terminal_keys_mismatch`)."""
    from sqlalchemy import update
    from app.modules.references.infrastructure import TerminalArticleKeyRow
    row = _save(sessions, _record(TER, "QTX–1"))
    _save(sessions, _record(TER, "НВИ 2,5-4"))
    assert _stored(sessions, row.id) == ({"qtx1": True},)
    with sessions() as session:
        session.execute(update(TerminalArticleKeyRow).where(TerminalArticleKeyRow.record_id == row.id).values(key="qtx–1"))
        assert terminal_key_drift(session) == [("QTX–1", {"qtx–1": True}, {"qtx1": True})]


def test_the_edit_window_of_a_row_may_change_the_dash_of_its_own_article(sessions):  # noqa: F811
    """No twin of itself; the keys stay."""
    row = _save(sessions, _record(TER, OTHERS["тире и буквы"]))
    keys = _stored(sessions, row.id)
    _edit(sessions, row, "terArticle", OTHERS["тире и буквы"], ONE)
    assert _stored(sessions, row.id) == keys and [article for article, *_rest in _rows(sessions)] == [ONE]
