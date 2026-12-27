"""«База данных», walk 21.12.2026 (lane L05): server checks of the values people type.

REF-01: a crimp height, a pull force, a current (БД.ТЕР / «Наконечники») and a coax connector's impedance, frequency and
contact depth refuse words, negatives and zero, the field named the way the record window shows it — on screen, in the
.xlsx upload and in the table load; only a value the write CHANGES is checked (legacy text in another cell never blocks
a save). REF-15: yes/no cells keep TRUE / FALSE, «да» / «нет» typed are stored so. REF-03: «+ Столбец» refuses a title
the list already shows. REF-16: a repeated map key is named."""

import re
from pathlib import Path

import pytest

from app.modules.references import domain
from app.modules.references.domain import (
    TechOperationTab, checked_values, duplicate_keys, measure_problem, shown_title, yes_no_value, ReferenceEntry,
    ReferenceKind,
)
from tests.references.test_api import references_api  # noqa: F401  (fixture)
from tests.references.test_create_checks import _records, _seed_fields

URL = "/api/references/tech-operations"
TER = {"Product Name": "НВИ", "Series": "НВИ", "Артикул контакта (REEL)": "НВИ 1.5-3"}
HEIGHT = "Высота обжима проводника , мм"
CURRENT = "Максисмальная сила тока, А"


# --- the form of a measured value: lenient (coordinator 21.12.2026) — junk is refused, makers' notes with numbers pass ---

@pytest.mark.parametrize("text", [
    "24 AWG: 0,95–1,05 / 22 AWG: 1,0–1,1", "50 Ω", "75Ω", "18000 МГц", "0,70–0,75 мм2", "1,4 мм ±0,05", "DC–6 ГГц",
    "≈1,5", "~1,5", "1 500", "25 N мин.", "single-wire-seal 964971-1, insulation-Ø 1,2 - 1,6 мм",
    # the mirror's forms
    "1,14", "0.9", "1,14 - 1,24", "1,17 ± 0,05", "2,85 / 3,35", "макс. 3,2", "28 AWG: 0,62 - 0,72\n26 AWG: 0,64 - 0,74",
    "28 AWG: 0,52–0,58; 26 AWG: 0,56–0,62", "18 AWG (0,75 мм²): 1,14 ± 0,05", "7 (18AWG) / 4 (20AWG) / 3 (22AWG)",
    "24 AWG: —", "68,5 Н", "5,33…5,84", "сдвоенный провод 0,5+0,5 мм²: 1,45 ± 0,05", "DC-6 ГГц", "1,2 - 1,6",
])
def test_makers_notes_with_a_number_are_accepted(text):
    assert measure_problem(text) is None


@pytest.mark.parametrize("text, reason", [
    ("abc", "нужно число больше нуля"), ("два", "нужно число больше нуля"), ("-5", "отрицательным"),
    ("24 AWG: 0,70\n22 AWG: -1", "отрицательным"), ("(−2)", "отрицательным"), ("0", "нужно число больше нуля"),
    ("0,0", "нужно число больше нуля"), ("н/д", domain.NO_DATA_REASON), ("N/A", domain.NO_DATA_REASON),
    ("-", domain.NO_DATA_REASON),
])
def test_junk_negatives_zeros_and_no_data_are_refused(text, reason):
    assert reason in (measure_problem(text) or "")


@pytest.mark.parametrize("text, stored", [("да", "TRUE"), ("Нет", "FALSE"), ("true", "TRUE"), ("FALSE", "FALSE")])
def test_yes_no_words_are_stored_the_sheets_way(text, stored):
    assert yes_no_value(text) == stored


def test_a_contact_flush_with_the_face_has_depth_zero():
    depth = next(check for check in domain.VALUE_CHECKS if check.title == "Заглубление контакта")
    assert domain.value_problem(depth, "0,00…0,25") is None and domain.value_problem(depth, "0") is None
    assert measure_problem("0") is not None  # elsewhere 0 is no value
    assert "отрицательным" in domain.value_problem(depth, "-1")


TWINS = {"terInsCrimpHeight": ("terInsCrimpHeight", "Высота обжима изоляции, мм"),
         "terPullForceMin": ("terPullForceMin", "Усилие обрыва контакта, N")}


def test_a_schema_value_filled_from_its_own_column_keeps_the_legacy_text():
    """A load of a row stored before the contact card writes terInsCrimpHeight from its column: no change, no check."""
    before = {"Высота обжима изоляции, мм": "см. чертёж"}
    after = {**before, "terInsCrimpHeight": "см. чертёж"}
    assert checked_values(TechOperationTab.TERMINAL, before, after, TWINS)[1] == []


def test_an_old_value_of_another_field_of_the_check_is_checked():
    """Only the field's own twin is exempt: «до» taking the old text of «от» is a new value of «до» (review 21.12)."""
    before = {"Усилие обрыва контакта, N": "н/д", "terPullForceMin": "н/д", "terPullForceMax": ""}
    after = {**before, "terPullForceMax": "н/д"}
    assert checked_values(TechOperationTab.TERMINAL, before, after, TWINS)[1] == ["Усилие обрыва до, Н: " + domain.NO_DATA_REASON]


def test_only_a_changed_value_is_checked_and_twins_are_named_once():
    before = {HEIGHT: "см. чертёж", "terCrimpHeight": "см. чертёж", "ОТР": "maybe"}
    assert checked_values(TechOperationTab.TERMINAL, before, {**before, "L+": "1"}) == ({**before, "L+": "1"}, [])

    after = {**before, HEIGHT: "abc", "terCrimpHeight": "abc", "ОТР": "да"}
    fields, problems = checked_values(TechOperationTab.TERMINAL, before, after)
    assert problems == ["Высота обжима проводника, мм: нужно число больше нуля (можно диапазон, допуск, по сечениям), а не «abc»"]
    assert fields["ОТР"] == "TRUE"
    assert checked_values(TechOperationTab.EQUIPMENT, {}, {HEIGHT: "abc"}) == ({HEIGHT: "abc"}, [])  # another base


# --- REF-01 / REF-15 through the API: the record window ---

def test_a_new_terminal_refuses_a_word_height_and_a_negative_current(references_api):  # noqa: F811
    bad = references_api.post(URL, json={"tab": "ter", "fields": {**TER, HEIGHT: "abc", CURRENT: "-5"}})

    assert bad.status_code == 422
    detail = bad.json()["detail"]
    assert "Высота обжима проводника, мм: нужно число больше нуля" in detail and "«abc»" in detail
    assert "Макс. ток, А: число не может быть отрицательным" in detail and "«-5»" in detail
    assert _records(references_api, "ter") == []


def test_an_edit_stores_yes_no_and_refuses_junk_only_in_the_changed_cell(references_api):  # noqa: F811
    created = references_api.post(URL, json={"tab": "ter", "fields": {
        **TER, HEIGHT: "", CURRENT: "", "ОТР": "", "С зачисткой": ""}})
    assert created.status_code == 201, created.text
    record = created.json()
    _seed_fields(record["id"], **{CURRENT: "около трёх", "terMaxCurrent": "около трёх"})  # production legacy text

    saved = references_api.patch(f"{URL}/{record['id']}", json={"edits": [
        {"field": "ОТР", "old": "", "value": "да"}, {"field": HEIGHT, "old": "", "value": "24 AWG: 0,70–0,75"}]})
    assert saved.status_code == 200, saved.text
    assert (saved.json()["fields"]["ОТР"], saved.json()["fields"][CURRENT]) == ("TRUE", "около трёх")

    refused = references_api.patch(f"{URL}/{record['id']}", json={"edits": [
        {"field": "С зачисткой", "old": "", "value": "может быть"}, {"field": CURRENT, "old": "около трёх", "value": "0"}]})
    assert refused.status_code == 422
    assert "С зачисткой: да или нет или пусто" in refused.json()["detail"] and "Макс. ток, А: нужно число больше нуля" in refused.json()["detail"]
    [row] = _records(references_api, "ter")
    assert (row["fields"]["С зачисткой"], row["fields"][CURRENT]) == ("", "около трёх")


def test_a_lug_and_a_coax_connector_are_checked_too(references_api):  # noqa: F811
    lug = references_api.post(URL, json={"tab": "lug", "fields": {
        "Product Name": "НКИ", "Series": "НКИ", "Артикул контакта (REEL)": "НКИ 1.5-4", CURRENT: "-1"}})
    coax = references_api.post(URL, json={"tab": "coax", "fields": {
        "Артикул": "SMA-J-1", "Провод": "RG-316", "Волновое сопротивление, Ом": "пятьдесят"}})
    good = references_api.post(URL, json={"tab": "coax", "fields": {
        "Артикул": "SMA-J-2", "Провод": "RG-316", "Волновое сопротивление, Ом": "50", "Частота до, ГГц": "18"}})

    assert lug.status_code == 422 and "Макс. ток, А:" in lug.json()["detail"]
    assert coax.status_code == 422 and "Волновое сопротивление, Ом:" in coax.json()["detail"]
    assert good.status_code == 201, good.text


def test_the_table_load_refuses_what_the_window_refuses(references_api):  # noqa: F811
    from app.main import app
    from app.modules.references.importers import ImportRowIn, import_rows
    from app.shared.identity import Actor
    from datetime import datetime
    from uuid import UUID

    actor = Actor(id=UUID(int=7), name="Загрузка", department="ОГТ")

    def load(rows: list[dict]):
        return import_rows("lug", app.state.references_uow_factory(), [ImportRowIn(fields=row) for row in rows], actor,
                           datetime(2026, 12, 21, 12, 0), dry_run=False)

    report = load([{"terArticle": "НКИ 2.5-4", "terMaxCurrent": "-1"}, {"terArticle": "НКИ 2.5-5", "terMaxCurrent": "27"},
                   {"terArticle": "НКИ 2.5-6", "terLPlus": "abc"}])
    refused = {item.key: item.reason for item in report.refused}
    assert report.created == ["НКИ 2.5-5"]
    assert "Макс. ток, А: число не может быть отрицательным" in refused["НКИ 2.5-4"] and "L+: укажите" in refused["НКИ 2.5-6"]


def test_a_table_load_rewrites_only_the_numbers_it_changes(references_api):  # noqa: F811
    """A stored «1.5» of a row the load touches in another cell stays «1.5» (no mass rewrite, no ETK revisions); a number
    the load writes is stored with a decimal comma; a maker's note with a number loads."""
    from app.main import app
    from app.modules.references.importers import ImportRowIn, import_rows
    from app.shared.identity import Actor
    from datetime import datetime
    from uuid import UUID

    created = references_api.post(URL, json={"tab": "ter", "fields": {**TER, "L+": "", "L-": ""}}).json()
    _seed_fields(created["id"], **{"L+": "1.5", "terLPlus": "1.5"})
    actor = Actor(id=UUID(int=7), name="Загрузка", department="ОГТ")

    def load(fields: dict):
        return import_rows("ter", app.state.references_uow_factory(), [ImportRowIn(fields={"terArticle": "НВИ 1.5-3", **fields})],
                           actor, datetime(2026, 12, 21, 12, 0), dry_run=False)

    report = load({"terManufacturer": "КВТ", "terCrimpHeight": "1,4 мм ±0,05"})
    assert report.refused == [], report.refused
    [row] = _records(references_api, "ter")
    assert (row["fields"]["L+"], row["fields"]["terLPlus"], row["fields"]["terCrimpHeight"]) == ("1.5", "1.5", "1,4 мм ±0,05")

    assert load({"terLMinus": "2.5"}).refused == []
    [row] = _records(references_api, "ter")
    assert (row["fields"]["terLMinus"], row["fields"]["L+"]) == ("2,5", "1.5")
    assert "Нет данных" in load({"terMaxCurrent": "н/д"}).refused[0].reason


# --- REF-03: «+ Столбец» compares with the titles the list shows ---

def test_a_column_named_as_a_shown_title_is_refused(references_api):  # noqa: F811
    created = references_api.post(URL, json={"tab": "ter", "fields": TER})
    assert created.status_code == 201, created.text
    columns = f"{URL}/columns"

    shown = references_api.post(columns, json={"tab": "ter", "name": "Серия"})
    english = references_api.post(columns, json={"tab": "ter", "name": "series"})
    reel = references_api.post(columns, json={"tab": "ter", "name": "Артикул контакта (катушка)"})
    new = references_api.post(columns, json={"tab": "ter", "name": "Полка"})

    assert shown.status_code == 422 and shown.json()["detail"] == "Столбец «Серия» уже есть в таблице"
    assert (english.status_code, reel.status_code, new.status_code) == (422, 422, 201)


@pytest.mark.parametrize("stored", ["Сечение, мм2", "Сечение, мм²"])
def test_either_spelling_of_the_section_unit_is_the_same_column(references_api, stored):  # noqa: F811
    """REF-W21: the list shows «мм²»; «+ Столбец» refuses both spellings, and the stored key stays as it was."""
    created = references_api.post(URL, json={"tab": "ter", "fields": {**TER, stored: "0,5"}})
    assert created.status_code == 201, created.text

    for typed in ("Сечение, мм2", "Сечение, мм²"):
        refused = references_api.post(f"{URL}/columns", json={"tab": "ter", "name": typed})
        assert (refused.status_code, refused.json()["detail"]) == (422, f"Столбец «{typed}» уже есть в таблице")

    [row] = _records(references_api, "ter")
    assert [name for name in row["fields"] if name.startswith("Сечение")] == [stored]


def test_the_covering_group_is_a_cell_edit_with_its_old_value(references_api):  # noqa: F811
    """REF-W15: the record window of a covering saves «Раздел оболочек» as a field edit — a second writer who still sees
    the old choice is refused, not written over."""
    created = references_api.post(URL, json={"tab": "heat_shrink", "fields": {"Наименование": "ТУТ 4/2 черная"}})
    assert created.status_code == 201, created.text
    record = f"{URL}/{created.json()['id']}"

    first = references_api.patch(record, json={"edits": [{"field": "Раздел оболочек", "old": "", "value": "ТТК"}]})
    second = references_api.patch(record, json={"edits": [{"field": "Раздел оболочек", "old": "", "value": "Прочее"}]})

    assert (first.status_code, second.status_code) == (200, 409), second.text
    [row] = _records(references_api, "heat_shrink")
    assert row["fields"]["Раздел оболочек"] == "ТТК"


def test_the_covering_group_takes_only_the_choices_of_the_group_command(references_api):  # noqa: F811
    """REF-W15: the group is a cell edit now — a request that skips the window stores no unknown word."""
    body = {"Наименование": "ТУТ 4/2 черная"}
    junk = references_api.post(URL, json={"tab": "heat_shrink", "fields": {**body, "Раздел оболочек": "мусор"}})
    created = references_api.post(URL, json={"tab": "heat_shrink", "fields": body})
    assert created.status_code == 201, created.text
    record = f"{URL}/{created.json()['id']}"
    patched = references_api.patch(record, json={"edits": [{"field": "Раздел оболочек", "old": "", "value": "мусор"}]})

    refusal = "Раздел оболочек: ТУТ, ТТК, Кембрик, Гофра, Оплётки, Ленты, Прочее"
    assert (junk.status_code, junk.json()["detail"]) == (422, refusal)
    assert (patched.status_code, patched.json()["detail"]) == (422, refusal)
    old = ""
    for value in ("ТТК", "Оплётки", ""):  # empty is «Авто»
        saved = references_api.patch(record, json={"edits": [{"field": "Раздел оболочек", "old": old, "value": value}]})
        assert saved.status_code == 200, saved.text
        old = value


def test_the_titles_are_the_screens_titles():
    """`domain.FIELD_TITLES` / `HEADER_TITLES` / `shown_title` are the copy of `frontend/src/referenceLabels.ts`."""
    source = (Path(__file__).resolve().parents[3] / "frontend" / "src" / "referenceLabels.ts").read_text(encoding="utf-8")

    def block(name: str) -> dict[str, str]:
        body = re.search(rf"{name}[^=]*=\s*\{{(.*?)\n\}};", source, re.DOTALL).group(1)
        body = re.sub(r"//[^\n]*", "", body)
        return {quoted or bare: value for quoted, bare, value in re.findall(r'(?:"([^"]+)"|(\w+))\s*:\s*"([^"]*)"', body)}

    assert block("export const FIELD_TITLES") == domain.FIELD_TITLES
    assert block("const HEADERS") == domain.HEADER_TITLES
    assert [shown_title(name) for name in ("Артикул\n контакта (REEL)", "Усилие обрыва контакта, N", "Series", "Потребление,вват/ч",
                                           "Шаг\nразьема", "terSeries", "Сечение, мм2")] == [
        "Артикул контакта (катушка)", "Усилие обрыва контакта, Н", "Серия", "Потребление, Вт", "Шаг разъёма, мм", "Серия",
        "Сечение, мм²"]


# --- REF-16: a repeated map key is named ---

def test_a_repeated_map_key_is_named(references_api):  # noqa: F811
    response = references_api.put("/api/references/maps", json={
        "suppliers": [{"key": "audit-test.ru", "value": "ООО Аудит"}, {"key": "chipdip.ru", "value": "ООО Первый"},
                      {"key": "https://www.chipdip.ru/catalog", "value": "ООО Другой"}],
        "countries": [], "gost_awg": []})

    assert response.status_code == 422
    assert response.json()["detail"] == ("В справочнике повторяющийся ключ: «chipdip.ru» = «https://www.chipdip.ru/catalog» ×2 — "
                                         "оставьте одну строку с каждым ключом")


def test_duplicate_keys_groups_the_typed_keys():
    entries = [ReferenceEntry.create(ReferenceKind.COUNTRY, key, "Россия", at) for at, key in enumerate(("Fraxis", " fraxis ", "КВТ"))]
    assert duplicate_keys(entries) == [["Fraxis", "fraxis"]]
