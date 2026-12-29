"""Строки коаксиального заказа 29.12 (docs/data/«БД — строки коаксиального заказа 29.12 запись в прод.py»): пробный прогон ничего не пишет, запись создаёт ровно
три строки по естественному ключу, повтор — «уже так», чужое значение, архив и та же деталь под другим названием — отказ целиком; у каждого значения есть
документ и ссылка, а чего изготовитель не дал — L+, L1–L3, полярность, программа, поставщик — остаётся пустым; откат удаляет только нетронутые строки."""

from __future__ import annotations

import csv
from datetime import datetime
import importlib.util
import json
from pathlib import Path
import re

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.modules.references.application import EditRecordCommand, FieldEdit, RecordArchiveCommand, edit_record, set_record_archived
from app.modules.references.coax_vswr import insertion_loss_spec, vswr_bands
from app.modules.references.coverings import CORRUGATED, classify, parse
from app.modules.references.domain import TechOperationRecord, TechOperationTab
from app.modules.references.infrastructure import SqlAlchemyReferencesUnitOfWork
from app.modules.references.load_mirror import ACTOR
from app.modules.techcards import infrastructure as _techcards  # noqa: F401  (таблица запросов обновления ЭТК)
from app.shared.persistence import AuditEventRow, create_schema
from tests.references.test_record_archive import _lot
from tests.references.test_load_mirror import sessions  # noqa: F401  (fixture)
from tests.workflows.test_etk_refresh import _derive, _revisions, _set_depth, _settle, _store, base as etk_base  # noqa: F401

SCRIPT = Path(__file__).resolve().parents[3] / "docs" / "data" / "БД — строки коаксиального заказа 29.12 запись в прод.py"
SPEC = importlib.util.spec_from_file_location("coax_order_rows_1229", SCRIPT)
script = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(script)

NOW = datetime(2026, 12, 29, 10, 0)
COAX, TUBE, GLAND = "AMK12D-1M4Z5-Z × RTK 031", "Трубка гофрированная разрезная 12,7мм (4P913B)", "Ввод кабельный латунный PGM 21 13-18 мм (60885)"
ALL = (TechOperationTab.COAX, TechOperationTab.COVERING, TechOperationTab.MATERIAL)


@pytest.fixture()
def base(tmp_path, monkeypatch):
    """A file base with one coax row that has the columns the production table has (the loader takes no column the table does not know)."""
    url = f"sqlite+pysqlite:///{(tmp_path / 'erp.db').as_posix()}"
    monkeypatch.setenv("ERP_DATABASE_URL", url)
    engine = create_engine(url)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    _plant(sessions, TechOperationTab.COAX, "QHFM-1", {
        "coaxArticle": "QHFM-1", "coaxWire": "RTK 031", "Артикул": "QHFM-1", "Провод": "RTK 031", "Тип/Серия": "HFM-female", "Производитель": "", "Программа": "", "L1": "", "L2": "", "L3": "",
        "L+": "25", "L-": "", "HEX обжима, мм": "", "Заглубление контакта, мм": "", "Заглубление контакта, источник": ""})
    yield sessions
    engine.dispose()


def _plant(sessions, tab, title: str, fields: dict) -> TechOperationRecord:
    record = TechOperationRecord.create(tab=tab, display_text=title, search_text="", source_sheet="", sort_key=title, fields=fields, edited_in_erp=True)
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        uow.tech_operations.save(record)
        uow.commit()
    return record


def _rows(sessions) -> dict[str, TechOperationRecord]:
    with SqlAlchemyReferencesUnitOfWork(sessions) as uow:
        return {record.display_text: record for record in uow.tech_operations.list(tab=ALL, query="", limit=1000)}


def _state(sessions) -> tuple:
    with sessions() as session:
        return {title: (record.id, dict(record.fields)) for title, record in _rows(sessions).items()}, session.scalar(select(func.count()).select_from(AuditEventRow))


def _apply(tmp_path, name: str = "rb.json") -> int:
    return script.main(["--apply", "--rollback-out", str(tmp_path / name)])


def _written(sessions) -> dict[str, TechOperationRecord]:
    return {key: next(record for record in _rows(sessions).values() if record.fields.get("coaxArticle" if tab == "coax" else "Наименование") == name)
            for key, tab, name in ((COAX, "coax", "AMK12D-1M4Z5-Z"), (TUBE, "cov", TUBE), (GLAND, "mat", GLAND))}


def test_every_value_names_its_document_and_the_unknown_stays_empty():
    rows, left = script.read_rows()
    assert [(row["tab"], row["key"]) for row in rows] == [("coax", COAX), ("cov", TUBE), ("mat", GLAND)]
    for row in rows:
        assert {name for name, source in row["sources"].items() if not re.search(r", с\. .+; https://", source)} == ({"Группа"} if row["tab"] != "coax" else set()), row["key"]
        assert row["sources"].get("Группа", script.DECISION) == script.DECISION  # the agent's choice, said so
        assert not re.search(r"анало|прибли|оценк|расчётно|≈", " ".join(row["fields"].values()).casefold()), row["key"]  # nothing estimated
    coax = rows[0]["fields"]
    assert not {"L+", "L-", "L1", "L2", "L3", "HEX обжима, мм", "Полярность", "Программа", "Поставщик"} & set(coax)
    said = " ".join(coax.values())
    assert "AMK11D" not in said  # the maker's papers of AMK12D itself, no number of the other connector
    assert "AMZ005-000-Z" not in said and "AMZ005-000-Y" in coax["Примечание"] and "без CPA" not in said and "CPA не указан" in coax["Примечание"]  # as the paper has it
    assert {(line["ключ"], line["поле"]) for line in left} >= {(COAX, "L+"), (GLAND, "Момент затяжки"), (COAX, "Полярность")}
    assert not {"Поставщик"} & set(rows[1]["fields"]) and not {"Поставщик", "Момент затяжки"} & set(rows[2]["fields"])


def test_a_value_without_a_document_is_not_read(tmp_path):
    lines = list(csv.DictReader(script.CSV.open(encoding="utf-8", newline="")))
    for change in ({"документ": ""}, {"ссылка": " "}, {"ссылка": "—"}, {"значение": ""}, {"действие": "изменить"}):
        path = tmp_path / "rows.csv"
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, lines[0].keys())
            writer.writeheader()
            writer.writerows([{**lines[0], **change}, *lines[1:]])
        with pytest.raises(script.Refused):
            script.read_rows(path)


def test_a_dry_run_shows_three_new_rows_and_writes_nothing(base, capsys):
    before = _state(base)
    assert script.main([]) == 0
    said = capsys.readouterr().out
    assert f"новых: 3 — {COAX}; {TUBE}; {GLAND}\nизменено: 0\nуже так: 0\n" in said and "ничего не записано" in said
    assert f"пусто, технологу: {COAX} · L+" in said and f"пусто, технологу: {GLAND} · Момент затяжки" in said
    assert _state(base) == before


def test_the_rows_are_written_as_the_readers_need_them_and_a_repeat_writes_nothing(base, tmp_path, capsys):
    other = _rows(base)["QHFM-1"]
    assert _apply(tmp_path) == 0 and len(_rows(base)) == 4
    rows, written = {row["key"]: row for row in script.read_rows()[0]}, _written(base)
    for key, record in written.items():
        assert {name: record.fields.get(name) for name in rows[key]["fields"]} == rows[key]["fields"]
    assert {key: record.tab for key, record in written.items()} == {COAX: TechOperationTab.COAX, TUBE: TechOperationTab.COVERING, GLAND: TechOperationTab.MATERIAL}
    coax = written[COAX].fields
    assert not any(str(coax.get(name) or "").strip() for name in ("L+", "L-", "L1", "L2", "L3", "HEX обжима, мм", "Программа"))
    # the readers: the norm by bands, the loss, the channels as the generator reads them (`coaxFromFields`), the tube's two diameters
    assert tuple(vswr_bands(coax["КСВН по полосам"])) == ((3.0, 1.12), (6.0, 1.22), (12.0, 1.43), (15.0, 1.67))
    for top, loss in zip((1.12, 1.22, 1.43, 1.67), (25, 20, 15, 12)):
        assert top == round((1 + 10 ** (-loss / 20)) / (1 - 10 ** (-loss / 20)), 2)
    assert insertion_loss_spec(coax["Вносимые потери"]) == {"sqrt_k": 0.1, "to_ghz": 15.0}
    assert re.search(r"(?:^|\s)(\d+)\s*(?:канал(?:а|ов)?|контакт(?:а|ов)?)(?![а-яёa-z])", coax["Наименование"])[1] == "4"
    tube = written[TUBE].fields
    assert classify(tube)[0] == CORRUGATED
    parsed = parse(tube, CORRUGATED)
    assert (parsed.inner_mm, parsed.outer_mm, parsed.split, parsed.temp_min_c, parsed.temp_max_c) == (12.7, 16.0, True, -40.0, 105.0)
    capsys.readouterr()

    same = _state(base)
    assert _rows(base)[other.display_text] == other  # nobody else's row is touched
    assert script.main([]) == 0
    assert "новых: 0\nизменено: 0\nуже так: 3 — " in capsys.readouterr().out
    assert _apply(tmp_path, "again.json") == 0 and "писать нечего" in capsys.readouterr().out
    assert _state(base) == same and not (tmp_path / "again.json").exists()

    # what the technologist fills in afterwards is no other data: the repeat still has nothing to write
    edit_record(EditRecordCommand(written[COAX].id, (FieldEdit("L+", "", "20"),), ACTOR, NOW), SqlAlchemyReferencesUnitOfWork(base))
    assert script.main([]) == 0 and "уже так: 3" in capsys.readouterr().out


@pytest.mark.parametrize(("tab", "title", "fields", "why"), [
    (TechOperationTab.COAX, "amk", {"coaxArticle": "amk12d-1m4z5-z", "coaxWire": "RTK031", "Артикул": "amk12d-1m4z5-z", "Провод": "RTK031", "Производитель": ""}, "строка уже есть с другими данными"),
    (TechOperationTab.COVERING, "гофра", {"Наименование": TUBE, "Группа": "гофра", "Размер до, мм": "13"}, "строка уже есть с другими данными"),
    (TechOperationTab.COVERING, "гофра", {"Наименование": "Гофра разрезная 4P913В", "Группа": "гофра"}, "деталь уже есть под другим названием или написанием — «гофра»"),
    (TechOperationTab.COVERING, "гофра", {"Наименование": "Гофра (4Р913В), 12,7", "Группа": "гофра"}, "деталь уже есть под другим названием или написанием — «гофра»"),
    (TechOperationTab.MATERIAL, "сальник", {"Наименование": "Сальник PG 21", "Серия": "Fortisflex 60885"}, "деталь уже есть под другим названием или написанием — «сальник»"),
    *((TechOperationTab.COAX, "двойник", {"coaxArticle": article, "coaxWire": wire, "Артикул": article, "Провод": wire, "Производитель": ""},
       "AMK12D-1M4Z5-Z × RTK 031: деталь уже есть под другим названием или написанием — «двойник»")
      for article, wire in (("AMK12D-1M4Z5", "RTK 031"), ("AMK12D-1M4Z5-Y", "RTK 031"), ("AMK12D–1M4Z5–Z", "RTK 032"), ("АМК12D-1М4Z5-Z", ""), ("amk12d 1m4z5 b", "RTK 031"))),
    (TechOperationTab.COAX, "по названию", {"coaxArticle": "HFM-4", "coaxWire": "", "Артикул": "HFM-4", "Провод": "", "Производитель": "", "Наименование": "Разъём AMK12D-1M4Z5-Y, гнездо"},
     "деталь уже есть под другим названием или написанием — «по названию»"),
])
def test_a_row_of_the_same_key_or_part_stops_all_three(base, tmp_path, capsys, tab, title, fields, why):
    _plant(base, tab, title, fields)
    before = _state(base)
    assert script.main([]) == 2 and _apply(tmp_path) == 2
    assert why in capsys.readouterr().out
    assert _state(base) == before and not (tmp_path / "rb.json").exists()


def test_another_part_of_the_family_is_no_twin(base, tmp_path):
    _plant(base, TechOperationTab.COVERING, "тип E", {"Наименование": "Трубка гофрированная 4P913", "Группа": "гофра"})
    _plant(base, TechOperationTab.COVERING, "жёсткая", {"Наименование": "Трубка гофрированная 40913BT", "Группа": "гофра"})
    _plant(base, TechOperationTab.MATERIAL, "другой", {"Наименование": "Ввод 160885"})
    for article in ("AMK11D-1M4Z5-Z", "AMK12D-102Z5-Z", "AMK12A-1M4Z5", "AMK12D-1M4Z50"):
        _plant(base, TechOperationTab.COAX, article, {"coaxArticle": article, "coaxWire": "RTK 031", "Артикул": article, "Провод": "RTK 031", "Производитель": ""})
    assert _apply(tmp_path) == 0 and len(_rows(base)) == 11


def test_an_archived_row_is_not_doubled(base, tmp_path, capsys):
    assert _apply(tmp_path) == 0
    set_record_archived(RecordArchiveCommand(record_id=_written(base)[COAX].id, reason="проверка", actor=ACTOR, now=NOW, archive=True), SqlAlchemyReferencesUnitOfWork(base))
    before = _state(base)
    assert _apply(tmp_path, "again.json") == 2 and "строка в архиве" in capsys.readouterr().out
    assert _state(base) == before


def test_the_way_back_deletes_the_three_rows_unless_somebody_has_edited_one(base, tmp_path, capsys):
    rollback = tmp_path / "rb.json"
    before = _rows(base)
    assert _apply(tmp_path) == 0 and len(json.loads(rollback.read_text(encoding="utf-8"))["rows"]) == 3
    written = _state(base)
    assert script.main(["--rollback", str(rollback)]) == 0 and _state(base) == written  # a dry run
    tube = _written(base)[TUBE]
    edit_record(EditRecordCommand(tube.id, (FieldEdit("Поставщик", "", "Поставщик-1"),), ACTOR, NOW), SqlAlchemyReferencesUnitOfWork(base))
    assert script.main(["--rollback", str(rollback), "--apply"]) == 2 and "правили после записи" in capsys.readouterr().out and len(_rows(base)) == 4
    edit_record(EditRecordCommand(tube.id, (FieldEdit("Поставщик", "Поставщик-1", ""),), ACTOR, NOW), SqlAlchemyReferencesUnitOfWork(base))
    assert script.main(["--rollback", str(rollback), "--apply"]) == 0 and _rows(base) == before
    assert _apply(tmp_path) == 2 and script.main(["--apply"]) == 2  # never over a rollback file, never without one


@pytest.mark.parametrize(("article", "name"), [
    ("AMK12D-1M4Z5-Z", "Разъём"), ("4P913B", "Гофра"), ("4P913В", "Гофра"), ("", "Гофротруба 4P913B чёрная"), ("60885", "Сальник"), ("", GLAND), ("", "Ввод кабельный латунный PGM 21 (13-18 мм)")])
def test_the_way_back_refuses_a_row_somebody_already_names(base, tmp_path, capsys, article, name):
    """A lot in stock names the part — by its article, though a material has no cell for it, or by its name: nothing is deleted, the place is said."""
    assert _apply(tmp_path) == 0
    _lot(base, article, name)
    before = _state(base)
    for more in ([], ["--apply"]):
        assert script.main(["--rollback", str(tmp_path / "rb.json"), *more]) == 2
        assert "ОТКАЗ: Удалить нельзя: запись или её название уже есть здесь — партия FRX.26.0000077" in capsys.readouterr().out
    assert _state(base) == before


def test_a_lot_of_another_part_does_not_hold_the_way_back(base, tmp_path):
    assert _apply(tmp_path) == 0
    _lot(base, "AMK11D-1M4Z5-Z", "Гофра 4P910B")
    assert script.main(["--rollback", str(tmp_path / "rb.json"), "--apply"]) == 0 and len(_rows(base)) == 1


def test_the_check_of_the_rows_of_the_order_names_what_is_empty(base, capsys):
    tape = {"Группа": "лента", "Производитель": "3M", "Серия": "Temflex 1300", "Темп. от, °C": "0", "Темп. до, °C": "60"}
    for title in ("Изолента Temflex 1300 15х10м", "Изолента Temflex 1300 (размер не подтверждён)"):
        _plant(base, TechOperationTab.COVERING, title, {**tape, "Наименование": title})
    before = _state(base)
    assert script.main([]) == 0
    said = capsys.readouterr().out
    assert "лента Temflex 1300: строк 2" in said and "ПУСТО: Размер до, мм, Поставщик" in said and "кабель RTK 031: строк 0" in said
    assert _state(base) == before


def test_the_dry_run_counts_the_issued_cards_the_rows_would_revise(etk_base, monkeypatch, capsys):  # noqa: F811
    """An issued card on the references as they are and with the three rows: none changes. The count does see a change: another row's cell the card prints."""
    monkeypatch.setenv("ERP_DATABASE_URL", "sqlite://")
    monkeypatch.setattr("app.database.build_engine", lambda _url: etk_base.kw["bind"])  # the fixture's in-memory base
    card = _store(etk_base, _derive(etk_base))
    _settle(etk_base)
    assert script.main([]) == 0
    said = capsys.readouterr().out
    assert "новых: 3 — " in said and "ЭТК: сами новые строки меняют выданных карт — 0 из 1\n    не считано: накопленное раньше и черновики" in said and len(_revisions(etk_base)) == 1
    _set_depth(etk_base, "0,9")
    changed = script.load_refs(lambda: SqlAlchemyReferencesUnitOfWork(etk_base))
    _set_depth(etk_base, "0,5")
    script.print_revisions(etk_base, changed, NOW)
    assert f"меняют выданных карт — 1 из 1: {card.project} {card.item_index}" in capsys.readouterr().out
