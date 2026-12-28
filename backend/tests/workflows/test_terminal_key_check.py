"""The count before migration 0286 (`app.workflows.terminal_key_check`): what changes under one key for every dash and look-alike letter, by cause and by table;
counts only on the screen, the articles in a file outside the repository; nothing is written to the base. The articles are invented."""

from __future__ import annotations

from datetime import UTC, datetime
import os
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, insert
from sqlalchemy.orm import Session

import app.main  # noqa: F401 — вся схема моделей
from app.modules.references.domain import TERMINAL_TABS, TechOperationRecord
from app.modules.references.infrastructure import LugRecordRow, ReferenceEntryRow, ReferenceRecordRow, TerminalArticleKeyRow, TerminalRecordRow
from app.modules.references.technology import matching_terminal_records, part_keys, TerminalRecord
from app.modules.techcards.infrastructure import ProjectTechcardRow
from app.shared.persistence import create_schema
from app.workflows import terminal_key_check as check

TER, LUG = TERMINAL_TABS
NOW = datetime(2026, 12, 28, 9, 0, tzinfo=UTC)


def _row(tab, article: str, bag: str = "") -> TechOperationRecord:
    return TechOperationRecord.create(tab=tab, display_text=article or bag or "без артикула", search_text="", source_sheet="", sort_key=article or bag, edited_in_erp=True,
                                      fields={"terArticle": article, "terArticleBag": bag})


def _card(*articles: str, side: str = "ep", kind: str = "prsTerm") -> dict:
    return {"build_config": {"ops": [{"type": "cutWire", "ep": {"termArt": "QTX–1"}, "wires": []},
                                     *({"type": kind, side: {"termArt": article}, "wires": [{"art": "ПРОВОД-1", "qty": 1}]} for article in articles)]}}


ROWS = [
    _row(TER, "QTX-001T-P0.5"), _row(TER, "QTX–001T–P0.5"),  # 0, 1: another dash
    _row(TER, "QCH-7"), _row(LUG, "QСН-7"),  # 2, 3: Cyrillic С and Н, the other table
    _row(LUG, "QAB-10"), _row(LUG, "QАВ−10"),  # 4, 5: both
    _row(TER, "QMM-3", "QMM—3"),  # 6: REEL and BAG become one key
    _row(TER, "Q–9"),  # 7: a key shorter than three characters
    _row(TER, "QRS-20"), _row(TER, "QRS‑20"),  # 8 live, 9 archived
    _row(TER, "30-10"), _row(TER, "3010"),  # 10 live, 11 archived: one key already
    _row(LUG, "НВИ 2,5-4"), _row(TER, "ТМ-55"), _row(TER, ""),  # 12–14: nothing changes; no article at all
    _row(TER, "QKK–40"),  # 15: a card has it with a hyphen
]
SHELVED = [ROWS[9].id, ROWS[11].id]


def _keys_before(record) -> set[str]:
    return {key for article in (record.fields["terArticle"], record.fields["terArticleBag"]) for key in check._keys(article)}


STORED = sum(len(_keys_before(record)) for record in ROWS)


def test_the_counts_name_the_cause_the_tables_and_the_fall_of_the_total():
    cards = [("П1 · 1", _card("QKK-40", "QKK-40", "ТМ-55")), ("П1 · 2", _card("QTX-001T-P0,5", side="epB", kind="cutWireCrimp")), ("П2 · 1", _card("НВИ 2.5-4", "QRS- 20", "QZZ-1")),
             ("П2 · 2", None), ("П2 · 3", {"build_config": {"ops": None}})]
    report = check.count(ROWS, SHELVED, STORED, cards)
    assert sorted((cause, tables) for cause, tables, _pair in report.collisions) == sorted([
        (check.DASH, "Терминалы"), (check.LETTERS, check.BOTH_TABLES), (check.BOTH, "Наконечники")])
    assert (check.LETTERS, check.BOTH_TABLES, "«QCH-7» (Терминалы) и «QСН-7» (Наконечники)") in report.collisions
    assert report.rows == {("Терминалы", True): 10, ("Терминалы", False): 2, ("Наконечники", True): 4}
    assert {place: number for place, number in report.changed.items() if number} == {("Терминалы", True): 4, ("Терминалы", False): 1, ("Наконечники", True): 2}
    assert dict(report.without) == {"Терминалы": 1, "Наконечники": 0}
    assert (report.stored, report.before, report.after, report.lost, report.stops) == (STORED, STORED, STORED - 2, 2, True)
    assert report.merged == ["«QMM-3» (Терминалы): «QMM-3» / «QMM—3»"] and report.shortened == ["«Q–9» (Терминалы): «Q–9»"]
    assert sorted(report.beside_live) == sorted([(check.DASH, "«QRS-20» (Терминалы) и «QRS‑20» (Терминалы, архив)"), (check.ALREADY, "«30-10» (Терминалы) и «3010» (Терминалы, архив)")])
    # «QKK-40» starts to find its row in two ends of one card; «QTX-001T-P0,5» is asked by any sign and falls between two live rows; the rest is as it was
    assert report.lookups == [(check.STARTS, "П1 · 1", "«QKK-40»: нет → «QKK–40» (Терминалы)")] * 2 + [
        (check.STOPS, "П1 · 2", "«QTX-001T-P0,5»: «QTX-001T-P0.5» (Терминалы) → нет")]
    assert (report.cards, report.terminals) == (5, 7)
    said = "\n".join(check.lines(report))
    assert "СТРОК КЛЮЧЕЙ СТАНЕТ МЕНЬШЕ НА 2" in said and "Пары действующих строк одной детали: 3" in said and "терминал ищется иначе в 2 ЭТК" in said
    assert "начнёт находить строку: ЭТК 1, концов 2, артикулов 1" in said and "Архивных строк встанет рядом с действующей (пар): 1; уже стоят: 1" in said
    assert not any(record.fields["terArticle"] and f"«{record.fields['terArticle']}»" in said for record in ROWS) and "П1" not in said


def test_an_archived_row_gives_way_to_the_live_one_a_card_now_sees():
    live, shelved = _row(TER, "QRS-20"), _row(TER, "QRS–20")
    report = check.count([live, shelved], [shelved.id], 2, [("П · 1", _card("QRS – 20"))])
    assert report.lookups == [(check.OTHER, "П · 1", "«QRS – 20»: «QRS–20» (Терминалы, архив) → «QRS-20» (Терминалы)")]
    assert not report.stops and report.lost == 0


def test_a_clean_base_passes_and_keeps_its_count():
    clean = [ROWS[0], ROWS[2], ROWS[12], ROWS[13], ROWS[15]]
    report = check.count(clean, [], sum(len(_keys_before(record)) for record in clean), [])
    assert (report.collisions, report.beside_live, report.lost, report.stops) == ([], [], 0, False)
    assert "!!!" not in "\n".join(check.lines(report))


def test_after_is_the_key_of_the_application_and_before_the_lookup_of_0276():
    for record in ROWS:
        for article in filter(None, record.fields.values()):
            assert check._keys(article, lambda text: check._letters(check._dashes(text))) == part_keys(article)
    terminals = tuple(TerminalRecord.from_fields({"terArticle": article}) for article in ("QTX-1.5", "НВИ 2.5-4", "45.7373.8006"))
    for article in ("QTX-1.5", "qtx 1.5", "НВИ 2,5-4", "45-7373-8006", "МАРКА НВИ 2.5-4", "нет такого"):
        for any_sign in (False, True):
            assert check._found_before(terminals, article, any_sign) == matching_terminal_records(terminals, article, any_sign=any_sign)
    # of archived rows alone the second look guesses nothing, before as after
    shelved = tuple(TerminalRecord.from_fields({"terArticle": article}, archived=True) for article in ("QTX 1.5/4", "QTX-1.5-4"))
    assert check._found_before(shelved, "QTX 1,5-4", True) == matching_terminal_records(shelved, "QTX 1,5-4", any_sign=True) == ()


def _fill(engine) -> None:
    """The base as revision 0285 holds it: the rows and their keys by the rule of 0276, written past the application."""
    with engine.begin() as connection:
        for record in ROWS:
            model = LugRecordRow if record.tab == LUG else TerminalRecordRow
            connection.execute(insert(ReferenceRecordRow).values(id=record.id, tab=record.tab.value))
            connection.execute(insert(model.__table__).values(
                tab=record.tab.value, mirror_key="", edited_in_erp=False,
                **{name: getattr(record, name) for name in ("id", "display_text", "normalized_search", "source_sheet", "sort_key", "fields")}))
            keys = [{"record_id": record.id, "key": key, "live": record.id not in SHELVED} for key in _keys_before(record)]
            if keys:
                connection.execute(insert(TerminalArticleKeyRow.__table__), keys)
        for record_id in SHELVED:
            connection.execute(insert(ReferenceEntryRow.__table__).values(
                id=uuid4(), kind="record_archive", key=str(record_id), normalized_key=str(record_id), value="дубль", position=0))
    with Session(engine) as session:
        for number, status in enumerate(("Выдана", "Черновик")):
            session.add(ProjectTechcardRow(id=UUID(int=number + 1), version=1, project="П1", item_index=str(number), product_name="Жгут", source_calculation="", status=status,
                                           revision=1, document=_card("QKK-40"), manual_operation_keys=[], created_at=NOW, updated_at=NOW))
        session.commit()


def _through_main(url: str, tmp_path: Path, capsys) -> None:
    names = tmp_path / "names.txt"
    assert check.main(["--database-url", url, "--names", str(names)]) == 1
    said, written = capsys.readouterr().out, names.read_text(encoding="utf-8")
    assert "Выданных ЭТК 1, концов с терминалом 1; терминал ищется иначе в 1 ЭТК" in said and f"в таблице {STORED}, по правилу 0276 {STORED}, по новому {STORED - 2}" in said
    assert "QKK" not in said and "QTX" not in said and "П1" not in said
    assert "начнёт находить строку: П1 · 0: «QKK-40»: нет → «QKK–40» (Терминалы)" in written and "«QCH-7» (Терминалы) и «QСН-7» (Наконечники)" in written
    assert check.main(["--database-url", url, "--names", str(names)]) == 2  # never over a file
    assert check.main(["--database-url", url, "--names", str(Path(__file__).with_name("names.txt"))]) == 2 and not Path(__file__).with_name("names.txt").exists()
    capsys.readouterr()


def test_the_command_prints_counts_and_writes_nothing_to_the_base(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    assert check.main([]) == 2
    path = tmp_path / "copy.db"
    engine = create_engine(f"sqlite+pysqlite:///{path.as_posix()}")
    create_schema(engine)
    _fill(engine)
    engine.dispose()
    same = path.read_bytes()
    _through_main(f"sqlite+pysqlite:///{path.as_posix()}", tmp_path, capsys)
    assert path.read_bytes() == same


@pytest.mark.skipif(not os.environ.get("ERP_TEST_POSTGRES_URL"), reason="нужен PostgreSQL (ERP_TEST_POSTGRES_URL)")
def test_the_command_reads_postgresql_in_a_read_only_transaction(tmp_path, capsys):
    from sqlalchemy import text
    from sqlalchemy.engine import make_url
    from sqlalchemy.exc import DBAPIError
    from app.modules.references.infrastructure import SqlAlchemyReferencesUnitOfWork
    root, name = make_url(os.environ["ERP_TEST_POSTGRES_URL"]), f"terminal_keys_{uuid4().hex[:10]}"
    admin = create_engine(root.set(database="postgres"), isolation_level="AUTOCOMMIT")
    url = root.set(database=name).render_as_string(hide_password=False)
    with admin.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{name}"'))
    engine = create_engine(url)
    try:
        create_schema(engine)
        _fill(engine)
        _through_main(url, tmp_path, capsys)
        with pytest.MonkeyPatch.context() as patch:  # whoever would write inside the count is refused by the database

            def writes(uow):
                uow.session.execute(text("DELETE FROM terminal_article_keys"))
            patch.setattr(check, "archived_record_reasons", writes)
            with pytest.raises(DBAPIError, match="read-only transaction"):
                check.read(engine)
        with SqlAlchemyReferencesUnitOfWork(lambda: Session(engine)) as uow:
            assert uow.session.scalar(text("SELECT count(*) FROM terminal_article_keys")) == STORED
    finally:
        engine.dispose()
        with admin.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()
