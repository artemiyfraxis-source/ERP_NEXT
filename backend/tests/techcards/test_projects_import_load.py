"""scripts/projects_import.py load: один проект из Google по запросу (владелец 30.09.2026) — только названные номера."""

import importlib.util
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from app.database import configure_database
from app.shared.clock import SHOP_TZ, shop_moment
from app.shared.persistence import create_schema
from app.shared.warehouse_location import set_rack_layout_loader
from tests.techcards.calc_sheets import FakeSheets
from tests.techcards.test_kitset_api import CALC

_spec = importlib.util.spec_from_file_location("projects_import", Path(__file__).parents[3] / "scripts" / "projects_import.py")
projects_import = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(projects_import)

NOW = datetime(2026, 9, 30, 12, 0)
SHEETS = ZoneInfo("Asia/Istanbul")   # пояс таблиц Google, UTC+3
PROD = {
    "Проекты": [
        ["№ ПРОЕКТА", "ЗАКАЗЧИК", "ДАТА", "ДЕДЛАЙН", "СТАТУС"],
        ["708К.4", "ООО Заказчик", "01.09.2026", "20.10.2026", "В работе"],
        ["591К.3", "ООО Другой", "02.09.2026", "", ""],
    ],
    "Журнал проектов": [
        ["ДАТА", "№ ПРОЕКТА", "КТО", "ВИД", "БЛОКЕР", "ТЕКСТ", "КБ", "ЗНАЧЕНИЕ"],
        ["10.09.2026 11:30", "708К.4", "Технолог", "Комментарий", "", "Ждём КД от заказчика", "", ""],
        ["11.09.2026 09:00", "591К.3", "Технолог", "Комментарий", "", "Чужой проект", "", ""],
    ],
    "Наборы": [
        ["№ ПРОЕКТА", "РАСЧЁТ"],
        ["708К.4", CALC],
        ["591К.3", "https://docs.google.com/spreadsheets/d/1Other-calc/edit"],
    ],
    "Техкарты": [],
}
SHOP = [
    ["", "", "", "", "", ""],
    ["Комментарий", "Статус", "% Готовн", "В плане", "№ Проекта", "Наименование организции"],
    ["ОТГРУЗКА", "ОТГРУЖЕН", "100%", "TRUE", "714К. 1", "ООО"],
    ["Делаем", "В РАБОТЕ", "50%", "TRUE", "708К.4", "ООО Заказчик"],
    ["", "В РАБОТЕ", "10%", "TRUE", "591К.3", "ООО Другой"],
]


@pytest.fixture()
def state(tmp_path):
    holder = SimpleNamespace(state=SimpleNamespace())
    engine = configure_database(holder, f"sqlite+pysqlite:///{tmp_path / 'real.db'}")
    create_schema(engine)
    yield holder.state
    set_rack_layout_loader(None)  # configure_database ставит глобальный загрузчик раскладки склада
    engine.dispose()


def test_only_named_numbers_come_in_with_registry_journal_and_shop_sheet(state):
    report = projects_import.load_projects(["708К.4", "714К.1", "555К.1"], PROD, SHOP, FakeSheets(), state, now=NOW, source_zone=SHEETS)

    assert report["loaded"] == ["708К.4: КБ 2, строк 3"]
    assert report["skipped"] == ["714К.1: отгружен по листу цеха «ЗАГРУЗ» — не загружаю"]
    assert report["failed"] == ["555К.1: номера нет ни в «Наборы», ни в «Проекты», ни в листе цеха"]
    assert any("ТК генератором не собраны" in note for note in report["notes"])
    with state.techcards_uow_factory() as uow:
        assert [kitset.project for kitset in uow.kitsets.list()] == ["708К.4"]
    with state.production_uow_factory() as uow:
        registry = {item.project: item for item in uow.plan_projects.list()}
        events = list(uow.plan_events.list())
    assert list(registry) == ["708К.4"]
    assert (registry["708К.4"].customer, registry["708К.4"].deadline) == ("ООО Заказчик", date(2026, 10, 20))
    assert {event.project for event in events} == {"708К.4"}
    assert "Ждём КД от заказчика" in {event.text for event in events}
    assert any(event.who.startswith("план цеха") for event in events)
    [note] = [event for event in events if event.text == "Ждём КД от заказчика"]
    assert shop_moment(note.occurred_at) == datetime(2026, 9, 10, 10, 30, tzinfo=SHOP_TZ)   # 11:30 таблицы, UTC+3


def test_the_journal_time_is_read_in_the_zone_of_the_sheets_and_a_date_stays_the_date():
    moment = projects_import._moment
    assert moment("10.12.2026 11:30", SHEETS) == datetime(2026, 12, 10, 9, 30, tzinfo=SHOP_TZ)     # зимой разница 2 часа
    assert moment("10.12.2026 11:30:15", SHOP_TZ) == datetime(2026, 12, 10, 11, 30, 15, tzinfo=SHOP_TZ)
    assert moment("10.12.2026", SHEETS) == datetime(2026, 12, 10, tzinfo=SHOP_TZ)                  # не 22:00 девятого
    assert moment("", SHEETS) is None
    # Повтор журнала узнаёт запись и из SQLite (без пояса), и из PostgreSQL (момент с поясом).
    stored = moment("10.12.2026 11:30", SHEETS)
    assert projects_import._wall(stored) == projects_import._wall(stored.replace(tzinfo=None)) == datetime(2026, 12, 10, 9, 30)


def test_the_source_zone_must_be_named(monkeypatch, capsys):
    for argv in (["load", "708К.4"], ["load", "708К.4", "--source-zone", "Нет/Такого"]):
        monkeypatch.setattr("sys.argv", ["projects_import.py", *argv])
        with pytest.raises(SystemExit):
            projects_import.main()
        assert "--source-zone" in capsys.readouterr().err


def test_a_project_already_in_erp_is_left_alone(state):
    projects_import.load_projects(["708К.4"], PROD, SHOP, FakeSheets(), state, now=NOW, source_zone=SHEETS)
    with state.production_uow_factory() as uow:
        before = len(list(uow.plan_events.list()))

    again = projects_import.load_projects(["708 к.4"], PROD, SHOP, FakeSheets(), state, now=NOW, source_zone=SHEETS)

    assert again["loaded"] == [] and again["skipped"] == ["708 к.4: уже есть в ERP — не трогаю"]
    with state.production_uow_factory() as uow:
        assert len(list(uow.plan_events.list())) == before


def test_cli_needs_numbers_and_a_key(monkeypatch, capsys, state):
    monkeypatch.setenv("ERP_DATABASE_URL", str(state.database_engine.url))
    monkeypatch.delenv("ERP_GOOGLE_SERVICE_ACCOUNT_JSON", raising=False)
    args = SimpleNamespace(numbers=["708К.4"], key=None, source_zone=SHEETS, prod="", shop="")

    assert projects_import.load(args) == 2
    assert "Ключ Google не задан" in capsys.readouterr().err
    with state.techcards_uow_factory() as uow:
        assert list(uow.kitsets.list()) == []


def test_old_stage_and_blocker_words_come_in_as_markers_and_stop(state):
    """Владелец 29.10: «К ЗАПУСК» листа — отметка «КБ набрана» проекта, старый этап «ТК готова» журнала — отметка
    «ТК готова», ХОЛД / ПАУЗА — блокер «СТОП», «РАСПЛАН» ничего не ставит."""
    prod = {**PROD, "Журнал проектов": [
        *PROD["Журнал проектов"],
        ["12.09.2026 09:00", "708К.4", "Мастер", "Этап КБ", "", "ТК сдана", "КБ1", "ТК готова"],
        ["13.09.2026 09:00", "708К.4", "Мастер", "Блокер", "ПАУЗА", "ждём оплату", "", ""],
    ]}
    shop = [*SHOP[:3], ["Ждём", "ХОЛД, К ЗАПУСК, РАСПЛАН", "0%", "TRUE", "708К.4", "ООО Заказчик"]]

    projects_import.load_projects(["708К.4"], prod, shop, FakeSheets(), state, now=NOW, source_zone=SHEETS)

    with state.production_uow_factory() as uow:
        events = list(uow.plan_events.list())
    rows = [(event.kind, event.field, event.value, event.blocker, event.item_index) for event in events]
    assert ("Отметка плана", "tc_ready", "да", "", "") in rows
    assert ("Блокер", "", "", "СТОП", "") in rows
    assert ("Отметка плана", "kit_picked", "да", "", "") in rows
    assert not [row for row in rows if row[0] == "Этап КБ" and row[2] in ("ТК готова", "КБ набрана", "Распланировано")]
    [row] = projects_import.plan_rows(state, NOW.date())
    assert (row["stage"], row["kit_picked"], row["blocker"]["type"]) == ("Новый", True, "СТОП")

    # Повтор: отметка уже стоит — новой записи нет.
    again = projects_import.shop_sync(
        projects_import.shop_rows(shop),
        [{**row, "no": row["project"], "kbs": [], "texts": [event.text for event in events]}],
    )
    assert not [entry for entry in again["entries"] if entry["kind"] == "mark"]


def test_journal_words_translate_only_the_removed_words():
    words = projects_import.journal_words
    assert words("Этап КБ", "", "КБ набрана", "КБ2") == ("Отметка плана", "", "да", "", "kit_picked")
    assert words("Этап КБ", "", "Распланировано", "КБ2") == ("Отметка плана", "", "да", "", "kit_picked")
    assert words("Этап КБ", "", "ТК готова", "КБ1") == ("Отметка плана", "", "да", "", "tc_ready")
    assert words("Этап КБ", "", "В работе", "КБ1") == ("Этап КБ", "", "В работе", "КБ1", "")
    assert words("Блокер", "ХОЛД", "", "") == ("Блокер", "СТОП", "", "", "")
    assert words("Блокер", "ОЖИД ИНФ", "", "") == ("Блокер", "ОЖИД ИНФ", "", "", "")


def test_a_crm_lead_title_skips_its_project_by_name_and_the_others_come_in(state):
    """Название обращения вместо заказчика: строка названа в отчёте и пропущена целиком, остальные номера заводятся."""
    from tests.techcards.calc_sheets import calc_sheets

    lead = FakeSheets(calc_sheets(project_cell="591К.3", customer="Новый контакт по звонку с +7 000 000-00-00 из CoMagic"),
                      title="591К.3 Расчет")
    good = FakeSheets()

    class Both:
        def read_sheets(self, spreadsheet_id, names):
            return (lead if spreadsheet_id == "1Other-calc" else good).read_sheets(spreadsheet_id, names)

    report = projects_import.load_projects(["591К.3", "708К.4"], PROD, SHOP, Both(), state, now=NOW, source_zone=SHEETS)

    assert report["loaded"] == ["708К.4: КБ 2, строк 3"] and report["failed"] == []
    [skipped] = report["skipped"]
    assert skipped.startswith("591К.3: не заведён — Вместо заказчика в расчёте (ЗКЗ!B3) — название обращения из CRM")
    assert "+7" not in skipped
    with state.production_uow_factory() as uow:  # no half project: neither the registry row nor the journal
        assert [item.project for item in uow.plan_projects.list()] == ["708К.4"]
        assert {event.project for event in uow.plan_events.list()} == {"708К.4"}
