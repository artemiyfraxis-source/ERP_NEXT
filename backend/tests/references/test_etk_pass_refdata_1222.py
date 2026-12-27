"""Справочники прохода ЭТК 22.12 (docs/data/«БД — проход ЭТК 22.12 запись в прод.py»): пробный прогон ничего не пишет,
запись трогает только ячейки списка, повтор — «уже так», изменённое прежнее значение и похожая строка — отказ всей
группы, наконечники РПИ-М пишутся отдельно и только с кодом дорожки N1, откат возвращает базу как была. Правка технолога
одновременно с записью не теряется (PostgreSQL, `ERP_TEST_POSTGRES_URL`); пробный прогон считает ревизии ЭТК группы."""

import csv
from copy import deepcopy
from dataclasses import replace
import importlib.util
import json
import os
from pathlib import Path
import threading
import time
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

from app.modules.references import technology
from app.modules.references.application import EditRecordCommand, FieldEdit, coax_dia_rows, edit_record
from app.modules.references.domain import StaleRecordError, TechOperationRecord, TechOperationTab
from app.modules.references.infrastructure import SqlAlchemyReferencesUnitOfWork
from app.modules.techcards import infrastructure as _techcards  # noqa: F401  (таблица запросов обновления ЭТК)
from app.shared.identity import Actor
from app.shared.persistence import create_schema
from tests.references.legacy_rows import plant
from tests.references.test_load_mirror import sessions  # noqa: F401  (fixture)
from tests.workflows.test_etk_refresh import CONFIG, T0, _derive, _revisions, _settle, _store, base as etk_base  # noqa: F401

DATA = Path(__file__).resolve().parents[3] / "docs" / "data"
SCRIPT = DATA / "БД — проход ЭТК 22.12 запись в прод.py"
ROWS = list(csv.DictReader((DATA / "БД — проход ЭТК 22.12.csv").open(encoding="utf-8", newline="")))
WRITES = [row for row in ROWS if row["группа"] in ("общая", "N1")]
CABLE = "RG-58 A/U Cu ГОСТ многожильный"
SOURCE = "Источник высоты обжима"

spec = importlib.util.spec_from_file_location("etk_pass_refdata_1222", SCRIPT)
script = importlib.util.module_from_spec(spec)
spec.loader.exec_module(script)

# sheet column ↔ the generator's key, both stored in a terminal row
TWINS = {"terManufacturer": "Производитель", "terSeries": "Series", "terComponent": "Product Name",
         "terArticle": "Артикул контакта (REEL)", "terApplicator": "Аппликатор", "terStrip": "Длина зачистки, мм",
         "terInsCrimpHeight": "Высота обжима изоляции, мм", "terPullForceMin": "Усилие обрыва контакта, N", "awgFrom": "От AWG", "awgTo": "До AWG", "mm2From": "От мм2",
         "mm2To": "До мм2", "terInsOdTo": "Диаметр изоляции до, мм", "terMaterial": "Материал контакта",
         "terMaxCurrent": "Максисмальная сила тока, А", "terDatasheet": "Ссылка на DATASHEET на сайте производителя"}


def terminal(tab, article, **values):
    fields = {"Тип разъема": "Обжимная клемма", SOURCE: "прежний источник"}
    for key, column in TWINS.items():
        fields[key] = fields[column] = {"terArticle": article, "terApplicator": "M32", **values}.get(key, "")
    return TechOperationRecord.create(tab=tab, display_text=article, search_text="", source_sheet="БД.ТЕР", sort_key=article,
                                      fields=fields, edited_in_erp=True)


def seeds():
    """The rows the list edits, each with the values the list expects («было»), plus rows nobody may touch."""
    old: dict[tuple[str, str], dict[str, str]] = {}
    for row in WRITES:
        if row["действие"] == "изменить":
            old.setdefault((row["таблица"], row["ключ"]), {})[row["поле"]] = row["было"]
    tabs = {"ter": TechOperationTab.TERMINAL, "lug": TechOperationTab.LUG}
    return [*(terminal(tabs[tab], key, **values) for (tab, key), values in old.items()),
            terminal(TechOperationTab.LUG, "РПИ-М 6.0 (6.3)", awgFrom="12", awgTo="10"),
            terminal(TechOperationTab.TERMINAL, "SXH-001T-P0.6", awgFrom="28", awgTo="22"),
            TechOperationRecord.create(tab=TechOperationTab.KAB_COAX, display_text="RG-58", search_text="", source_sheet="",
                                       sort_key="00001", fields={"Кабель": "RG-58", "D1": "0,82", "D2": "2,95", "D3": "3,5"})]


def seeded(engine):
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        for record in seeds():
            uow.tech_operations.save(record)
        uow.commit()
    return sessions


@pytest.fixture()
def base(tmp_path, monkeypatch):
    url = f"sqlite+pysqlite:///{(tmp_path / 'refs.db').as_posix()}"
    monkeypatch.setenv("ERP_DATABASE_URL", url)
    engine = create_engine(url)
    yield Base(seeded(engine), tmp_path)
    engine.dispose()


@pytest.fixture()
def postgres(tmp_path, monkeypatch):
    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        pytest.skip("ERP_TEST_POSTGRES_URL is not set (the two writers are not verified)")
    url = make_url(raw).set(drivername="postgresql+psycopg")
    if url.host not in {"localhost", "127.0.0.1", "::1"} or url.database != "erp_stock_test" or url.query:
        pytest.fail("The test requires PostgreSQL on loopback, database erp_stock_test, no URL options")
    schema = f"erp_refdata_{uuid4().hex}"
    admin = create_engine(url, poolclass=NullPool)
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))
    url = url.set(query={"options": f"-csearch_path={schema} -cstatement_timeout=30000 -capplication_name={schema}"})
    monkeypatch.setenv("ERP_DATABASE_URL", url.render_as_string(hide_password=False))
    engine = create_engine(url, poolclass=NullPool)
    try:
        yield Base(seeded(engine), tmp_path)
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


class Base:
    def __init__(self, sessions, folder):
        self.sessions, self.folder = sessions, folder

    def rows(self):
        with SqlAlchemyReferencesUnitOfWork(self.sessions) as uow:
            return {(tab.value, record.display_text if tab == TechOperationTab.KAB_COAX else record.fields["terArticle"]):
                    dict(record.fields)
                    for tab in (TechOperationTab.TERMINAL, TechOperationTab.LUG, TechOperationTab.KAB_COAX)
                    for record in uow.tech_operations.list(tab=tab, query="", limit=1000)}

    def edit(self, tab, key, **values):
        with SqlAlchemyReferencesUnitOfWork(self.sessions) as uow:
            record = next(r for r in uow.tech_operations.list(tab=tab, query="", limit=1000) if r.fields["terArticle"] == key)
            record.fields.update({name: value for field, value in values.items() for name in (field, TWINS.get(field, field))})
            uow.tech_operations.save(record)
            uow.commit()

    def add(self, record):
        with SqlAlchemyReferencesUnitOfWork(self.sessions) as uow:
            uow.tech_operations.save(record)
            uow.commit()

    def count(self, sql):
        with self.sessions() as session:
            return session.execute(text(sql)).scalar()

    def write(self, group, name="rb.json", *more):
        path = self.folder / name
        return script.main(["--group", group, "--apply", "--rollback-out", str(path), *more]), path


def expected(before, group):
    """The base after the group is written: the listed cells and their sheet twins, nothing else."""
    after = {key: dict(fields) for key, fields in before.items()}
    for row in (row for row in WRITES if row["группа"] == group and row["действие"] != "создать"):
        fields = after[(row["таблица"], row["ключ"])]
        new = f"{fields[row['поле']]}; {row['стало']}" if row["действие"] == "дописать" else row["стало"]
        for name in (row["поле"], TWINS.get(row["поле"], row["поле"])):
            fields[name] = new
    return after


@pytest.fixture(autouse=True)
def outside_a_container(monkeypatch):
    """A CI job may itself run in a container with its temporary folder in /tmp; the refusal has its own test."""
    monkeypatch.setattr(script, "kept_outside", lambda _path: True)


@pytest.fixture()
def n1(monkeypatch):
    """The group's own writes; whether N1 is live is checked by the tests of `n1_problem` below, on the real enrichment."""
    monkeypatch.setattr(script, "n1_problem", lambda: "")


def test_every_written_cell_names_its_document_and_page():
    assert WRITES
    for row in WRITES:
        assert row["документ"] and row["страница"] and row["ссылка"].startswith(("https://", "зеркало: ")), row
        assert row["стало"] and row["поле"] not in ("Аппликатор", "terApplicator"), row  # the owner's codes
    # every lug may take two wires: none is written before lane N1; the bore of a barrel is no insulation Ø
    assert {row["группа"] for row in WRITES if row["таблица"] == "lug"} == {"N1"}
    assert not [row for row in WRITES if row["поле"] == "terInsOdTo"]


def test_the_rows_without_a_document_say_why_and_are_never_read_as_writes():
    waiting = [row for row in ROWS if row["группа"] not in ("общая", "N1")]
    assert waiting and all(row["примечание"] for row in waiting)
    keys = {(item["tab"], item["key"]) for group in script.GROUPS for item in script.read_plan(group)}
    assert keys == {(row["таблица"], row["ключ"]) for row in WRITES}


@pytest.mark.parametrize("group", ["общая", "N1"])
def test_dry_run_writes_nothing(base, group, capsys):
    before, queued = base.rows(), base.count("select count(*) from techcard_refresh_requests")
    assert script.main(["--group", group]) == 0
    assert "dry run — rolled back" in capsys.readouterr().out
    assert base.rows() == before
    assert base.count("select count(*) from audit_events") == 0
    assert base.count("select count(*) from techcard_refresh_requests") == queued


@pytest.mark.parametrize("group", ["общая", "N1"])
def test_apply_touches_only_the_listed_cells_and_the_second_run_writes_nothing(base, group, n1, capsys):
    before = base.rows()
    code, saved = base.write(group)
    assert code == 0, capsys.readouterr().out
    after = base.rows()
    created = {(row["таблица"], row["ключ"]) for row in WRITES if row["группа"] == group and row["действие"] == "создать"}
    assert set(after) - set(before) == created
    assert {key: fields for key, fields in after.items() if key in before} == expected(before, group)
    for row in (row for row in WRITES if row["группа"] == group and row["действие"] == "создать"):
        assert after[(row["таблица"], row["ключ"])][row["поле"]] == row["стало"]
        if row["поле"] in TWINS:
            assert after[(row["таблица"], row["ключ"])][TWINS[row["поле"]]] == row["стало"]
    assert all(not after[key].get("terApplicator") for key in created)
    corrected = base.count("select count(*) from audit_events where event_type = 'references.tech_record_value_corrected'")
    assert corrected == sum(1 for row in WRITES if row["группа"] == group)  # one per cell, with its document and page
    with base.sessions() as session:
        details = [json.loads(item) if isinstance(item, str) else item for item in session.execute(text(
            "select details from audit_events where event_type = 'references.tech_record_value_corrected'")).scalars()]
        assert set(session.execute(text("select actor_department from audit_events")).scalars()) == {"System"}
    assert all(", с. " in item["reason"] for item in details)
    events = base.count("select count(*) from audit_events")
    capsys.readouterr()

    assert base.write(group, "second.json")[0] == 0
    out = capsys.readouterr().out
    assert "created: 0" in out and "changed: 0" in out
    assert base.rows() == after and base.count("select count(*) from audit_events") == events
    assert saved.exists() and not (base.folder / "second.json").exists()


@pytest.mark.parametrize("group", ["общая", "N1"])
def test_rollback_restores_the_base(base, group, n1, capsys):
    before = base.rows()
    _, saved = base.write(group)
    after = base.rows()
    assert script.main(["--rollback", str(saved)]) == 0 and base.rows() == after  # a dry rollback writes nothing
    assert script.main(["--rollback", str(saved), "--apply"]) == 0
    assert base.rows() == before
    assert script.main(["--rollback", str(saved), "--apply"]) == 0 and base.rows() == before
    assert base.write(group, "again.json")[0] == 0 and base.rows() == after


def test_a_changed_old_value_refuses_the_whole_group_unless_skipped(base, n1, capsys):
    base.edit(TechOperationTab.LUG, "РПИ-М 2.5 (4.8)", terPullForceMin="14 AWG: 210; 12 AWG: 275")
    before = base.rows()
    assert base.write("N1")[0] == 2
    assert "«14 AWG: 210; 12 AWG: 275», а ждали «14 AWG: 200; 12 AWG: 275»" in capsys.readouterr().out
    assert base.rows() == before and base.count("select count(*) from audit_events") == 0

    assert base.write("N1", "rb.json", "--skip", "РПИ-М 2.5 (4.8)")[0] == 0
    after = base.rows()
    assert after[("lug", "РПИ-М 2.5 (4.8)")] == before[("lug", "РПИ-М 2.5 (4.8)")]
    assert after[("lug", "РПИ-М 2.5 (6.3)")]["awgFrom"] == "16"
    assert base.write("N1", "typo.json", "--skip", "РПИ-М 2.5")[0] == 2


@pytest.mark.parametrize("tab, article", [
    (TechOperationTab.LUG, "НШВИ 0.34-8"), (TechOperationTab.LUG, "НШВИ 0.34 - 8"),
    (TechOperationTab.TERMINAL, "НШВИ 0.34-8"), (TechOperationTab.TERMINAL, "ВРПИ-М 1.5 (6.3)"),
    (TechOperationTab.LUG, "НШВИ 0,34-8"), (TechOperationTab.TERMINAL, "НШВИ 0,34 - 8")])  # by the other sign of the fraction too
def test_a_row_added_meanwhile_in_either_base_is_not_overwritten_nor_doubled(base, n1, tab, article, capsys):
    """The ETK looks a lug up in «Терминалы» and «Наконечники» together: a twin in the other base is a twin."""
    base.add(terminal(tab, article, terStrip="9"))
    before = base.rows()
    assert base.write("N1")[0] == 2
    assert article in capsys.readouterr().out
    assert base.rows() == before


def test_two_rows_of_the_article_in_other_spellings_are_a_refusal_not_an_empty_place(base, n1, capsys):
    """The lookup gives none of two articles under one key: that is no «нет строки», a third row must not be created. Since 0276 only an older base has two — one
    of them in the archive."""
    base.add(terminal(TechOperationTab.LUG, "НШВИ 0.34 - 8", terStrip="9"))
    plant(base.sessions, terminal(TechOperationTab.TERMINAL, "НШВИ 0.34/8", terStrip="10"), archived="дубль")
    before = base.rows()
    assert base.write("N1")[0] == 2
    out = capsys.readouterr().out
    assert "НШВИ 0.34-8: в базе несколько строк той же детали под другим написанием — «НШВИ 0.34 - 8», «НШВИ 0.34/8»" in out and base.rows() == before


def test_a_key_that_differs_from_its_sheet_column_is_refused(base, capsys):
    base.edit(TechOperationTab.TERMINAL, "SHF-001T-0.8BS", **{TWINS["terStrip"]: "3"})
    before = base.rows()
    assert base.write("общая")[0] == 2
    assert "ключ и столбец расходятся" in capsys.readouterr().out and base.rows() == before


LIVE = not script.n1_problem()  # lane N1 is in this code


def test_the_lug_group_follows_the_real_enrichment(base, capsys):
    before = base.rows()
    code, _ = base.write("N1")
    out = capsys.readouterr().out
    assert (code == 0) == LIVE and ("код дорожки N1 не выложен" in out) != LIVE and (base.rows() == before) != LIVE
    assert base.write("общая", "main.json")[0] == 0  # the other group does not wait


def enrichment(monkeypatch, *, comma: bool, total: bool):
    """The real enrichment without what #1622 brought (the comma of the article ignored), or given what lane N1 still has to change
    (the wires of a joint summed)."""
    real = script.enrich_terminal_norms
    if not comma:
        monkeypatch.setattr(technology, "_decimal_article", technology._normalized_article)

    def patched(config, records):
        [op] = deepcopy(config)["ops"]
        if total and op["ep"]["double"]:
            op["wires"] = [{"art": "НВ4 3,0 красный", "qty": 1}]
        return real({"ops": [op]}, records)

    monkeypatch.setattr(script, "enrich_terminal_norms", patched)


@pytest.mark.skipif(LIVE, reason="lane N1 is in the code: nothing to imitate")
@pytest.mark.parametrize("comma, total, problem", [
    (True, False, "норму одного"), (False, True, "не находит"), (True, True, "")])
def test_the_comma_alone_does_not_open_the_group(monkeypatch, comma, total, problem):
    enrichment(monkeypatch, comma=comma, total=total)
    assert problem in script.n1_problem() and bool(script.n1_problem()) == bool(problem)


def test_rollback_refuses_a_row_edited_after_the_write(base, capsys):
    _, saved = base.write("общая")
    base.edit(TechOperationTab.TERMINAL, "SHF-001T-0.8BS", terStrip="2,8")
    before = base.rows()
    assert script.main(["--rollback", str(saved), "--apply"]) == 2
    assert "правили после записи" in capsys.readouterr().out and base.rows() == before


def test_apply_needs_a_new_rollback_file(base):
    before = base.rows()
    assert script.main(["--group", "общая", "--apply"]) == 2
    (base.folder / "rb.json").write_text("{}", encoding="utf-8")
    assert base.write("общая")[0] == 2
    assert base.rows() == before and json.loads((base.folder / "rb.json").read_text(encoding="utf-8")) == {}


def test_the_rollback_file_must_outlive_the_container(base, monkeypatch, capsys):
    monkeypatch.setattr(script, "kept_outside", lambda _path: False)
    before = base.rows()
    assert base.write("общая")[0] == 2
    assert "/app/data/import" in capsys.readouterr().out and base.rows() == before
    monkeypatch.setattr(script, "kept_outside", lambda _path: True)
    assert base.write("общая")[0] == 0
    assert "docker cp " in capsys.readouterr().out


def test_the_cable_diameters_are_read_by_the_generator_under_its_own_name(base):
    assert base.write("общая")[0] == 0
    with SqlAlchemyReferencesUnitOfWork(base.sessions) as uow:
        rows = {row["Кабель"]: row for row in coax_dia_rows(uow)}
    assert (rows[CABLE]["D1"], rows[CABLE]["D2"], rows[CABLE]["D3"]) == ("1,02", "2,95", "")
    assert rows["RG-58"]["D1"] == "0,82"


# ── The re-issue count of the dry run ──

def seen_by_script(etk_base, monkeypatch):  # noqa: F811
    monkeypatch.setenv("ERP_DATABASE_URL", "sqlite://")
    monkeypatch.setattr("app.database.build_engine", lambda _url: etk_base.kw["bind"])  # the fixture's in-memory base


def test_the_dry_run_counts_the_issued_cards_the_group_would_revise(etk_base, monkeypatch, capsys):  # noqa: F811
    seen_by_script(etk_base, monkeypatch)
    config = deepcopy(CONFIG)
    config["coax"].update(cableArt=CABLE, cableName=CABLE)
    card = _store(etk_base, _derive(etk_base, config=config), inputs=config)
    _settle(etk_base)
    # the mirror's contact has other old values: left out, only the cable is written
    assert script.main(["--group", "общая", "--skip", "SHF-001T-0.8BS"]) == 0
    out = capsys.readouterr().out
    assert "получат ревизию из-за этой группы — 1 (ждут ревизии и без неё — 0)" in out
    assert f"    {card.project} {card.item_index}\n        " in out
    assert f"изменилось 1\n    {CABLE}: — / — / — → 1,02 / 2,95 / —" in out
    assert len(_revisions(etk_base)) == 1  # counted, not issued


def test_the_dry_run_lists_the_joints_and_borrowed_forces_of_the_lug_group(capsys):
    plan = script.read_plan("N1")
    joint = {"type": "prsTerm", "ep": {"termArt": "РПИ-М 2,5-(4.8)", "double": True},
             "wires": [{"art": "НВ4 1,5 красный"}, {"art": "НВ4 1,5 черный"}]}
    thick = {"type": "cutWireCrimp", "ep": {"termArt": "XX-1"}, "epB": {"termArt": "РПИ-М 2.5 (6.3)"}, "wires": [{"art": "ПуГВ 4,0 красный"}]}
    card = SimpleNamespace(project="100К.", item_index="КБ1", inputs={"ops": [joint, thick]})
    script.print_joints([(card, ())], plan, {})
    out = capsys.readouterr().out
    assert "два провода и больше в одном — 1\n    100К. КБ1, операция 1: РПИ-М 2,5-(4.8) — НВ4 1,5 красный, НВ4 1,5 черный" in out
    assert "4 мм² / AWG 12) — 1\n    100К. КБ1, операция 2: РПИ-М 2.5 (6.3) — ПуГВ 4,0 красный" in out

    lug = lambda pull: script.TerminalRecord(article="РПИ-М 2.5 (4.8)", maker="КВТ", kind=script.LUG_KIND, pull_force_min=pull)  # noqa: E731
    script.print_borrowed([lug("14 AWG: 200; 12 AWG: 275")], [lug("16 AWG: 135; 14 AWG: 200")], plan)
    assert "изменится — 2\n    КВТ, AWG 12: 275 Н → нет\n    КВТ, AWG 16: нет → 135 Н" in capsys.readouterr().out


# ── A technologist's edit at the same moment (PostgreSQL) ──

PERSON = Actor(id=UUID(int=7), name="технолог", department="Технолог")
CONTACT = "SHF-001T-0.8BS"


def contact(uow):
    return next(r for r in uow.tech_operations.list(tab=TechOperationTab.TERMINAL, query="", limit=1000)
                if r.fields["terArticle"] == CONTACT)


WAIT = 30  # s for the second session to come to the lock of the first: on a busy runner it may begin late. The first holds it twice as long


def waits_for_lock(base):
    """A connection of this test waits for a table of its schema that another one of them holds; fails after `WAIT`. Anybody
    else's wait — autovacuum queued behind the script's ACCESS EXCLUSIVE, say — is not the two sessions meeting."""
    deadline = time.monotonic() + WAIT
    while time.monotonic() < deadline:
        if base.count("select count(*) from pg_locks l join pg_class c on c.oid = l.relation"
                      " join pg_stat_activity second on second.pid = l.pid"
                      " join pg_stat_activity first on first.pid = any (pg_blocking_pids(second.pid))"
                      " where not l.granted and c.relnamespace = current_schema()::regnamespace"
                      " and second.application_name = current_setting('application_name')"
                      " and first.application_name = second.application_name"):
            return True
        time.sleep(0.05)
    pytest.fail(f"no connection of this test came to a table held by another one in {WAIT} s")


def in_thread(work):
    result = {}

    def run():
        try:
            result["value"] = work()
        except Exception as error:  # noqa: BLE001 — checked by the test
            result["error"] = error

    thread = threading.Thread(target=run)
    thread.start()
    return thread, result


def test_an_edit_begun_before_the_write_is_kept_and_refuses_it(postgres, capsys):
    before = postgres.rows()
    with SqlAlchemyReferencesUnitOfWork(postgres.sessions) as uow:  # the edit has read the row and not saved yet
        record = contact(uow)
        thread, result = in_thread(lambda: postgres.write("общая"))
        assert waits_for_lock(postgres)
        fields = {**record.fields, "terStrip": "2,8", TWINS["terStrip"]: "2,8"}
        uow.tech_operations.save(replace(record, fields=fields))
        uow.commit()
    thread.join(30)
    assert result["value"][0] == 2 and "сейчас «2,8», а ждали «»" in capsys.readouterr().out
    before[("ter", CONTACT)] = fields
    assert postgres.rows() == before


def test_an_edit_begun_during_the_write_waits_and_sees_the_new_value(postgres, monkeypatch):
    written, go = threading.Event(), threading.Event()
    real = script.apply_plan

    def paused(*args, **kwargs):
        result = real(*args, **kwargs)
        written.set()
        assert go.wait(2 * WAIT)
        return result

    monkeypatch.setattr(script, "apply_plan", paused)
    with SqlAlchemyReferencesUnitOfWork(postgres.sessions) as uow:
        record_id = contact(uow).id
    writer, wrote = in_thread(lambda: postgres.write("общая"))
    assert written.wait(20)
    editor, edited = in_thread(lambda: edit_record(
        EditRecordCommand(record_id, (FieldEdit("terStrip", "", "2,8"),), PERSON, T0), SqlAlchemyReferencesUnitOfWork(postgres.sessions)))
    assert waits_for_lock(postgres)
    go.set()
    writer.join(30), editor.join(30)
    assert wrote["value"][0] == 0
    assert isinstance(edited.get("error"), StaleRecordError)  # the screen: «запись уже поменяли — откройте её заново»
    assert postgres.rows()[("ter", CONTACT)]["terStrip"] == "2,5 - 3,0"


def test_a_table_held_too_long_is_a_refusal_not_a_hang(postgres, monkeypatch, capsys):
    monkeypatch.setattr(script, "LOCK_WAIT", "200ms")
    with SqlAlchemyReferencesUnitOfWork(postgres.sessions) as uow:
        contact(uow)
        assert postgres.write("общая")[0] == 2
    assert "справочник сейчас правят" in capsys.readouterr().out


@pytest.mark.parametrize("group", ["общая", "N1"])
def test_the_write_and_its_rollback_on_postgresql(postgres, group, n1):
    before = postgres.rows()
    code, saved = postgres.write(group)
    assert code == 0 and postgres.rows() != before
    assert script.main(["--rollback", str(saved), "--apply"]) == 0
    assert postgres.rows() == before
