"""The read-only probe of the end-letters rehearsal (`app.workflows.etk_letters_probe`, plan T6 22.12.2026): counts on
constructed documents (old letters, new letters with the key, text that must NOT count), read-only for real (SQLite and,
in CI job migrations-pg `ERP_TEST_POSTGRES_URL`, PostgreSQL), the dump for the frontend run, the single-file shape."""

from __future__ import annotations

import ast
from datetime import UTC, datetime
import hashlib
import json
import os
from pathlib import Path
import re
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

from app.modules.techcards.infrastructure import OperationCardTemplateRow, ProjectTechcardRow
from app.shared.persistence import Base
from app.workflows import etk_letters_probe as probe

NOW = datetime(2026, 12, 22, 9, 0, tzinfo=UTC)
TABLES = [ProjectTechcardRow.__table__, OperationCardTemplateRow.__table__]
DOCS = probe.constructed_documents()


# ── The patterns: anchored, never a bare letter ──

@pytest.mark.parametrize("value, expected", [
    ("Зачистить конец В", ["ru:В"]),
    ("Ввести длину зачистки стороны В", ["ru:В"]),
    ("концы А и В разделаны", ["ru:А", "ru:В"]),
    ("Монтаж терминалов (В)", ["ru:В"]),
    ("Монтаж терминалов (Б)", ["ru:Б"]),
    ("Зачистка А/Б", ["ru:А", "ru:Б"]),
    ("Сторона А/В", ["ru:А", "ru:В"]),
    ("у разъёма В", ["ru:В"]),
    ("длину зачистки А 2,5 мм, В 5 мм", ["ru:А", "ru:В"]),
    ("концы разделаны: А — под SMA, В — под TNC", ["ru:А", "ru:В"]),
    ("надеть на сторону B", ["lat:B"]),
    ("Коаксиал (B)", ["lat:B"]),
    ("Концы A/B", ["lat:A", "lat:B"]),
    ("обжим А и В SYM-001T-P0.6 (А) / T-DS1071-SC600 (В)", ["ru:А", "ru:В", "ru:А", "ru:В"]),
])
def test_an_end_letter_is_found_by_its_anchor(value, expected):
    assert sorted(probe.end_letters_in(value)) == sorted(expected)


@pytest.mark.parametrize("value", [
    "Подать 12 В на контакт", "напряжение 24 В", "см. прил. В", "кабель КВВГ В", "Контакт В1 и А1", "В начале смены",
    "Класс В", "конец смены", "концентратор В", "сторонний В", "Артикул 12-В", "12В", "А1", "В2", "", "A", "(В)",
    "контакт (В1)", "Таблица А",
])
def test_a_bare_letter_is_never_an_end_letter(value):
    assert probe.end_letters_in(value) == []


# ── Counts on constructed documents ──

def _seed(engine, documents=None, *, drafts=True):
    """The REAL tables (ORM schema), so the probe's raw SQL is proven against the stored columns."""
    Base.metadata.create_all(engine, tables=TABLES)
    with Session(engine) as session:
        for item, document in (documents or DOCS).items():
            session.add(ProjectTechcardRow(
                id=uuid4(), version=1, project="100К.1", item_index=item, product_name="Изделие", source_calculation="",
                status="Выдана", revision=2, document=document, manual_operation_keys=[], created_at=NOW, updated_at=NOW,
                inputs={"endLetters": "АБ"} if item == "КБ-new" else {}))
        if drafts:
            session.add(ProjectTechcardRow(
                id=uuid4(), version=1, project="100К.1", item_index="КБ-draft", product_name="Изделие", source_calculation="",
                status="Черновик", revision=0, document=DOCS["КБ-old"], manual_operation_keys=[], created_at=NOW, updated_at=NOW))
        for code, document, edited in (
                ("tpl-a", {"card": {"steps": [{"text": "Ввести длину стороны В"}, {"text": "12 В"}]}}, None),
                ("tpl-b", {"card": {"steps": [{"text": "Прочее"}]}}, {"card": {"steps": [{"text": "У конца В"}]}}),
                ("tpl-c", {"card": {"steps": [{"text": "кабель марки В, 12 В, В1"}]}}, None)):
            session.add(OperationCardTemplateRow(
                id=code, code=code.upper(), title=code, name=code, category="x", document=document, raw_rows=[],
                source_commit="0" * 40, imported_at=NOW, edited=edited))
        session.commit()


@pytest.fixture()
def sqlite_url(tmp_path):
    url = f"sqlite+pysqlite:///{(tmp_path / 'probe.db').as_posix()}"
    engine = create_engine(url, poolclass=NullPool)
    _seed(engine)
    engine.dispose()
    return url


def _postgres_url():
    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        pytest.skip("ERP_TEST_POSTGRES_URL is not set (PostgreSQL read not verified)")
    url = make_url(raw)
    if url.drivername not in {"postgresql", "postgresql+psycopg"} or url.host not in {"localhost", "127.0.0.1", "::1"} or url.database != "erp_stock_test" or url.query:
        pytest.fail("The test requires PostgreSQL on loopback, database erp_stock_test, no URL options")
    return url.set(drivername="postgresql+psycopg")


@pytest.fixture(params=["sqlite", "postgresql"])
def database(request, sqlite_url, tmp_path):
    """(url, writer engine): the same constructed rows on SQLite and PostgreSQL (a throwaway schema)."""
    if request.param == "sqlite":
        yield sqlite_url, create_engine(sqlite_url, poolclass=NullPool)
        return
    base = _postgres_url()
    schema = f"erp_probe_{uuid4().hex}"
    admin = create_engine(base, poolclass=NullPool)
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))
    url = base.set(query={"options": f"-csearch_path={schema}"})
    writer = create_engine(url, poolclass=NullPool)
    _seed(writer)
    try:
        yield url.render_as_string(hide_password=False), writer
    finally:
        writer.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


def test_counts_on_constructed_documents(database):
    url, _writer = database
    engine = probe.open_engine(url)
    try:
        report = probe.probe(engine)
    finally:
        engine.dispose()
    assert report.cards == 5 and report.no_document == 0
    assert report.statuses == {"Выдана": 5, "Черновик": 1}  # the draft is counted apart and never scanned
    assert dict(report.key_state) == {"нет": 4, "АБ": 1}
    assert report.inputs_key == 1 and report.ops == 5 and report.ops_with_key == 1
    assert dict(report.gen_rules) == {"6": 4, "7": 1}
    assert dict(report.card_class) == probe.EXPECTED["class"]
    # old letters: «В» in the title, step, stored side field, mark place and the result name; A/B identifiers are apart
    assert report.places["названия операций"]["ru:В"] == 2  # old + mixed
    assert report.places["поля side"] == {"ru:В": 1, "ru:Б": 1}
    assert report.places["место метки"] == {"ru:В": 1, "ru:Б": 1}
    assert report.places["названия операций"]["lat:B"] == 1
    assert report.places["операции · result"] == {"ru:А": 1, "ru:В": 1}  # «T1 (А) / T2 (В)» in a result name
    assert report.identifiers["side=B"] == 5 and report.identifiers["side=A"] == 1
    # the noise lines («12 В», «прил. В», «КВВГ В», «В1») add nothing: «В» in steps comes from 2 anchored lines only
    assert report.places["тексты шагов"]["ru:В"] == 2
    assert report.examples["карта: кириллица Б"] == ["100К.1 / КБ-new"]
    # templates: tpl-a (document) and tpl-b (edited) have a phrase, tpl-c only noise; cards on each template
    rows = {row["id"]: row for row in report.template_rows}
    assert set(rows) == {"tpl-a", "tpl-b"} and report.templates_total == 3
    assert rows["tpl-a"]["found"] == {"document:ru:В": 1} and rows["tpl-a"]["cards"] == 3
    assert rows["tpl-b"]["found"] == {"edited:ru:В": 1} and rows["tpl-b"]["cards"] == 1


def test_the_report_gives_counts_first_then_examples_without_names(sqlite_url):
    engine = probe.open_engine(sqlite_url)
    try:
        output = probe.render(probe.probe(engine), None)
    finally:
        engine.dispose()
    assert output.index("== Итого ==") < output.index("== Буквы концов по местам") < output.index("== Шаблоны") < output.index("== Примеры")
    assert "выданных карт: 5" in output and "build_config.endLetters: АБ — 1, нет — 4" in output
    assert "100К.1 / КБ-old" in output


def test_examples_are_capped_at_twenty(tmp_path):
    documents = {f"КБ{number:02d}": DOCS["КБ-old"] for number in range(30)}
    url = f"sqlite+pysqlite:///{(tmp_path / 'many.db').as_posix()}"
    writer = create_engine(url, poolclass=NullPool)
    _seed(writer, documents, drafts=False)
    writer.dispose()
    engine = probe.open_engine(url)
    try:
        report = probe.probe(engine)
        limited = probe.probe(engine, limit=3)
    finally:
        engine.dispose()
    assert report.cards == 30 and limited.cards == 3
    assert all(len(items) <= probe.EXAMPLES for items in report.examples.values())
    assert len(report.examples["карта: кириллица В"]) == 20


def test_old_shapes_do_not_break_the_probe(tmp_path):
    """A card with no document, a document without operations or build_config, a template with no `edited`/odd values."""
    documents = {"КБ-1": None, "КБ-2": {}, "КБ-3": {"operations": "нет", "build_config": []}, "КБ-4": {"operations": [None, 5, {"title": 7}]}}
    url = f"sqlite+pysqlite:///{(tmp_path / 'odd.db').as_posix()}"
    writer = create_engine(url, poolclass=NullPool)
    _seed(writer, documents, drafts=False)
    writer.dispose()
    engine = probe.open_engine(url)
    try:
        report = probe.probe(engine)
        output = probe.render(report, None)
    finally:
        engine.dispose()
    assert report.cards == 4 and report.no_document == 1 and "без документа: 1" in output
    assert dict(report.card_class) == {"без буквы второго конца": 3}


def test_the_self_check_mode_passes_on_its_own_documents(capsys):
    assert probe.self_check() == []
    assert probe.main(["--self-check"]) == 0
    assert "самопроверка: OK" in capsys.readouterr().out


# ── Read-only for real ──

def test_the_probe_cannot_write_and_leaves_the_database_alone(sqlite_url):
    path = Path(sqlite_url.split("///", 1)[1])
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    engine = probe.open_engine(sqlite_url)
    try:
        probe.probe(engine)
        with engine.connect() as connection, pytest.raises(OperationalError, match="readonly"):
            connection.execute(text("UPDATE techcard_projects SET revision = 99"))
    finally:
        engine.dispose()
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before


def test_postgresql_connections_are_read_only(database):
    url, writer = database
    if writer.dialect.name != "postgresql":
        pytest.skip("PostgreSQL only")
    engine = probe.open_engine(url)
    try:
        with engine.connect() as connection:
            assert connection.execute(text("SHOW transaction_read_only")).scalar() == "on"
            with pytest.raises(DBAPIError, match="read-only"):
                connection.execute(text("UPDATE techcard_projects SET revision = 99"))
    finally:
        engine.dispose()
    with writer.connect() as connection:
        assert connection.execute(text("SELECT MAX(revision) FROM techcard_projects")).scalar() == 2


def test_a_connection_that_does_not_confirm_read_only_stops_the_run(monkeypatch, sqlite_url):
    monkeypatch.setattr(probe, "_read_only", lambda engine: engine)
    with pytest.raises(RuntimeError, match="только чтение"):
        probe.open_engine(sqlite_url)


# ── The dump for the frontend run ──

def test_the_dump_holds_every_issued_document_and_nothing_else(sqlite_url, tmp_path):
    engine = probe.open_engine(sqlite_url)
    target = tmp_path / "docs.jsonl"
    try:
        assert probe.write_dump(target, engine, None) == 5
        assert probe.write_dump(tmp_path / "two.jsonl", engine, 2) == 2
    finally:
        engine.dispose()
    lines = [json.loads(line) for line in target.read_text(encoding="utf-8").splitlines()]
    assert [line["item"] for line in lines] == sorted(DOCS)
    assert all(set(line) == {"id", "project", "item", "document"} for line in lines)
    assert {line["item"]: line["document"] for line in lines} == DOCS
    assert b"\r\n" not in target.read_bytes()


def test_the_dump_refuses_a_path_inside_the_repository(sqlite_url):
    engine = probe.open_engine(sqlite_url)
    try:
        with pytest.raises(SystemExit, match="внутри репозитория"):
            probe.write_dump(Path(__file__).resolve().parent / "docs.jsonl", engine, None)
    finally:
        engine.dispose()
    assert not (Path(__file__).resolve().parent / "docs.jsonl").exists()


def test_the_command_line_prints_the_report_and_the_dump(sqlite_url, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ERP_DATABASE_URL", sqlite_url)
    assert probe.main(["--limit", "2", "--dump-docs", str(tmp_path / "d.jsonl")]) == 0
    out = capsys.readouterr().out
    assert "выданных карт: 2 (ограничение --limit 2)" in out and "выгружено документов: 2" in out
    monkeypatch.delenv("ERP_DATABASE_URL")
    assert probe.main([]) == 2


# ── The builder's phrase list (#1568), when the image has it ──

def test_the_builder_phrase_list_is_a_cross_check_only_when_present(sqlite_url, monkeypatch):
    from app.modules.techcards import etk_wording

    monkeypatch.delattr(etk_wording, "END_PHRASE", raising=False)
    engine = probe.open_engine(sqlite_url)
    try:
        absent = probe.probe(engine)
        monkeypatch.setattr(etk_wording, "END_PHRASE", re.compile(r"(?:конца|стороны) В"), raising=False)
        present = probe.probe(engine)
    finally:
        engine.dispose()
    assert "нет в этом образе" in absent.builder_phrase and all(row["builder"] == 0 for row in absent.template_rows)
    assert "есть в образе" in present.builder_phrase and {row["id"]: row["builder"] for row in present.template_rows} == {"tpl-a": 1, "tpl-b": 1}


# ── One file, nothing from app.* at import time (runs from /work/<script> with PYTHONPATH=/app/backend) ──

def test_the_probe_is_one_file_without_app_imports_at_module_level():
    source = Path(probe.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in tree.body:
        if isinstance(node, ast.ImportFrom):
            assert node.level == 0 and not (node.module or "").startswith("app"), ast.dump(node)
        if isinstance(node, ast.Import):
            assert not any(alias.name.startswith("app") for alias in node.names)
    assert "\r" not in source
