"""Справочники прохода ЭТК 22.12 (docs/data/«БД — проход ЭТК 22.12 запись в прод.py»): пробный прогон ничего не пишет,
запись трогает только ячейки списка, повтор — «уже так», изменённое прежнее значение и похожая строка — отказ всей
группы, наконечники РПИ-М пишутся отдельно и только с кодом дорожки N1, откат возвращает базу как была."""

import csv
import importlib.util
import json
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.modules.references.application import coax_dia_rows
from app.modules.references.domain import TechOperationRecord, TechOperationTab
from app.modules.references.infrastructure import SqlAlchemyReferencesUnitOfWork
from app.modules.techcards import infrastructure as _techcards  # noqa: F401  (таблица запросов обновления ЭТК)
from app.shared.persistence import create_schema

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
         "terPullForceMin": "Усилие обрыва контакта, N", "awgFrom": "От AWG", "awgTo": "До AWG", "mm2From": "От мм2",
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


@pytest.fixture()
def base(tmp_path, monkeypatch):
    url = f"sqlite+pysqlite:///{(tmp_path / 'refs.db').as_posix()}"
    monkeypatch.setenv("ERP_DATABASE_URL", url)
    engine = create_engine(url)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        for record in seeds():
            uow.tech_operations.save(record)
        uow.commit()
    yield Base(sessions, tmp_path)
    engine.dispose()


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


@pytest.fixture()
def n1(monkeypatch):
    monkeypatch.setattr(script, "comma_is_ignored", lambda: True)


def test_every_written_cell_names_its_document_and_page():
    assert WRITES
    for row in WRITES:
        assert row["документ"] and row["страница"] and row["ссылка"].startswith("https://"), row
        assert row["стало"] and row["поле"] not in ("Аппликатор", "terApplicator"), row  # the owner's codes
    lugs = {row["ключ"] for row in WRITES if "РПИ-М" in row["ключ"]}
    assert lugs == {row["ключ"] for row in WRITES if row["группа"] == "N1"}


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
    assert corrected == sum(1 for row in WRITES if row["группа"] == group and row["действие"] != "создать")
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


@pytest.mark.parametrize("article", ["НШВИ 0.34-8", "НШВИ 0.34 - 8"])
def test_a_row_the_technologist_added_meanwhile_is_not_overwritten_nor_doubled(base, article, capsys):
    base.add(terminal(TechOperationTab.LUG, article, terStrip="9"))
    before = base.rows()
    assert base.write("общая")[0] == 2
    assert "НШВИ 0.34" in capsys.readouterr().out
    assert base.rows() == before


def test_the_lug_group_waits_for_the_comma_lookup(base, monkeypatch, capsys):
    monkeypatch.setattr(script, "comma_is_ignored", lambda: False)
    before = base.rows()
    assert base.write("N1")[0] == 2
    assert "N1 не выложен" in capsys.readouterr().out and base.rows() == before
    assert base.write("общая", "main.json")[0] == 0  # the other group does not wait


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


def test_the_cable_diameters_are_read_by_the_generator_under_its_own_name(base):
    assert base.write("общая")[0] == 0
    with SqlAlchemyReferencesUnitOfWork(base.sessions) as uow:
        rows = {row["Кабель"]: row for row in coax_dia_rows(uow)}
    assert (rows[CABLE]["D1"], rows[CABLE]["D2"], rows[CABLE]["D3"]) == ("1,02", "2,95", "")
    assert rows["RG-58"]["D1"] == "0,82"
