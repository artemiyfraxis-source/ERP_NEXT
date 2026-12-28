"""«База данных», server checks of a written record (walk references-a, package 1).

REFA-04: a cable with its structure / D1–D3 is created in one transaction — a refusal leaves nothing, a retry works.
REFA-05/16: the numbers the ETK generator reads are refused when not a number ≥ 0, the field named; comma or point.
REFA-01: a second record of the same article (mark, name) in a base is refused. REFA-03: «Расходники» need «Группа»."""

from decimal import Decimal

import pytest

from tests.references.test_api import references_api  # noqa: F401  (fixture)

URL = "/api/references/tech-operations"


def _records(client, tab: str) -> list[dict]:
    return client.get(URL, params={"tab": tab}).json()["records"]


# --- REFA-04: one transaction ---

def test_a_wire_refused_for_its_structure_leaves_nothing_and_the_retry_is_created(references_api):  # noqa: F811
    gauge = references_api.post("/api/references/wire-gauges", json={"awg": "20", "section_mm2": "0,5"}).json()
    fields = {"Марка": "ПВАМ 0,50", "Цвет": "красный"}
    bad = references_api.post(URL, json={"tab": "prov", "fields": fields, "hookup": {
        "series": "ПВАМ", "gauge_id": gauge["id"], "voltage_v": "abc"}})

    assert bad.status_code == 422 and "Напряжение" in bad.json()["detail"]
    assert _records(references_api, "prov") == []
    assert references_api.get("/api/references/cables").json()["gauges"][0]["wires"] == 0

    good = references_api.post(URL, json={"tab": "prov", "fields": fields, "hookup": {
        "series": "ПВАМ", "gauge_id": gauge["id"], "outer_d_mm": "1,7", "voltage_v": "380"}})
    assert good.status_code == 201, good.text
    assert good.json()["fields"]["Наружный диаметр, мм"] == "1,7"
    assert [row["id"] for row in _records(references_api, "prov")] == [good.json()["id"]]
    assert references_api.get("/api/references/cables").json()["gauges"][0]["wires"] == 1


def test_a_coax_cable_refused_for_its_diameters_leaves_nothing_and_the_retry_is_created(references_api):  # noqa: F811
    bad = references_api.post(URL, json={"tab": "cab_coax", "fields": {"Марка": "RG-179"},
                                         "diameters": {"value": {"D1": "x", "D2": "1,6"}}})

    assert bad.status_code == 422 and "D1" in bad.json()["detail"]
    assert _records(references_api, "cab_coax") == [] and _records(references_api, "kab_coax") == []

    good = references_api.post(URL, json={"tab": "cab_coax", "fields": {"Марка": "RG-179"},
                                          "diameters": {"value": {"D1": "0,5", "D2": "1.6", "D3": "2,5"}}})
    assert good.status_code == 201, good.text
    [dia] = _records(references_api, "kab_coax")
    assert (dia["fields"]["Кабель"], dia["fields"]["D1"], dia["fields"]["D2"]) == ("RG-179", "0,5", "1,6")  # a comma


def test_parts_of_another_base_are_refused_with_nothing_written(references_api):  # noqa: F811
    gauge = references_api.post("/api/references/wire-gauges", json={"awg": "20", "section_mm2": "0,5"}).json()
    hookup = references_api.post(URL, json={"tab": "cab_multi", "fields": {"Марка": "ШВВП 2×0,5"},
                                            "hookup": {"series": "ШВВП", "gauge_id": gauge["id"]}})
    dia = references_api.post(URL, json={"tab": "prov", "fields": {"Марка": "МГТФ 0,07", "Цвет": "белый"},
                                         "diameters": {"value": {"D1": "0,5"}}})

    assert (hookup.status_code, dia.status_code) == (422, 422)
    assert _records(references_api, "cab_multi") == [] and _records(references_api, "prov") == []


# --- REFA-05 / 16: numbers ---

def test_terminal_numbers_refuse_words_and_negatives_naming_the_field(references_api):  # noqa: F811
    fields = {"Product Name": "НВИ", "Series": "НВИ", "Артикул контакта (REEL)": "НВИ 1.5-3"}
    bad = references_api.post(URL, json={"tab": "ter", "fields": {**fields, "От AWG": "abc", "До мм2": "-5", "L+": "два"}})

    assert bad.status_code == 422
    detail = bad.json()["detail"]
    assert "От AWG" in detail and "«abc»" in detail and "До мм²" in detail and "«-5»" in detail and "L+" in detail
    assert _records(references_api, "ter") == []

    kinds = references_api.post(URL, json={"tab": "ter", "fields": {
        **fields, "От AWG": "20,5", "От мм2": "0", "Длина зачистки, мм": "3,5 - 3,0"}})
    assert kinds.status_code == 422
    assert all(words in kinds.json()["detail"] for words in (
        "От AWG: укажите номер AWG", "От мм²: укажите число больше нуля", "Длина зачистки, мм: укажите число больше нуля или диапазон"))

    good = references_api.post(URL, json={"tab": "ter", "fields": {
        **fields, "От AWG": "20", "До AWG": "16", "От мм2": "0,5", "До мм2": "1.5", "L+": "2,5",
        "Длина зачистки, мм": "3.0-3,50"}})
    assert good.status_code == 201, good.text
    stored = good.json()["fields"]
    # written the sheets' way, the schema value and its sheet column alike: a decimal comma, a range «a - b»
    assert (stored["mm2From"], stored["mm2To"], stored["До мм2"], stored["terLPlus"]) == ("0,5", "1,5", "1,5", "2,5")
    assert (stored["terStrip"], stored["Длина зачистки, мм"]) == ("3,0 - 3,50", "3,0 - 3,50")

    edited = references_api.patch(f"{URL}/{good.json()['id']}", json={"edits": [
        {"field": "До AWG", "old": "16", "value": "шестнадцать"}]})
    assert edited.status_code == 422 and "До AWG" in edited.json()["detail"]


def test_coax_connector_lengths_and_shrink_sizes_are_numbers(references_api):  # noqa: F811
    created = references_api.post(URL, json={"tab": "coax", "fields": {"Артикул": "SMA-1", "Провод": "RG-316", "L1": "2.5"}})
    assert created.status_code == 201 and created.json()["fields"]["L1"] == "2,5", created.text

    word = references_api.patch(f"{URL}/{created.json()['id']}", json={"edits": [{"field": "L1", "old": "2,5", "value": "два"}]})
    minus = references_api.patch(f"{URL}/{created.json()['id']}", json={"edits": [{"field": "L1", "old": "2,5", "value": "-1"}]})
    point = references_api.patch(f"{URL}/{created.json()['id']}", json={"edits": [{"field": "L1", "old": "2,5", "value": "3.5"}]})
    assert word.status_code == 422 and word.json()["detail"].startswith("L1:")
    assert minus.status_code == 422 and minus.json()["detail"].startswith("L1:")
    assert point.status_code == 200 and point.json()["fields"]["L1"] == "3,5"

    shrink = references_api.post(URL, json={"tab": "heat_shrink", "fields": {
        "Наименование": "ТУТ 4/2 чёрная", "Группа": "ТУТ", "Размер до, мм": "4", "Размер после, мм": "abc"}})
    assert shrink.status_code == 422 and "Размер после, мм" in shrink.json()["detail"]


# --- REFB-02: БД.ОП norms ---

def test_operation_norms_refuse_words_and_negatives_and_store_a_decimal_comma(references_api):  # noqa: F811
    fields = {"Номер": "TEST_OP", "Название": "Проверка", "Тип операции": "Статичный"}
    bad = references_api.post(URL, json={"tab": "op", "fields": {
        **fields, "Время Операции": "abc", "Время подготовки, сек": "-5", "Скорость проката, сек/м": "два"}})
    assert bad.status_code == 422
    assert all(word in bad.json()["detail"] for word in ("Время операции", "Время подготовки", "Скорость проката"))
    assert _records(references_api, "op") == []

    created = references_api.post(URL, json={"tab": "op", "fields": {
        **fields, "Время Операции": "3,5", "Время подготовки, сек": "1 000", "Время ручных работ": "2.5"}})
    assert created.status_code == 201, created.text
    stored = created.json()["fields"]
    # БД.ОП keeps its norms with a decimal comma (all 158 rows of the mirror): the schema value and the column alike
    assert (stored["Время Операции"], stored["tOp"], stored["tPrep"], stored["Время ручных работ"]) == (
        "3,5", "3,5", "1000", "2,5")

    record = f"{URL}/{created.json()['id']}"
    for value in ("abc", "-5"):
        refused = references_api.patch(record, json={"edits": [{"field": "Время Операции", "old": "3,5", "value": value}]})
        assert refused.status_code == 422 and refused.json()["detail"].startswith("Время операции:")
    point = references_api.patch(record, json={"edits": [{"field": "Время Операции", "old": "3,5", "value": "4.25"}]})
    assert point.status_code == 200 and (point.json()["fields"]["Время Операции"], point.json()["fields"]["tOp"]) == (
        "4,25", "4,25")
    words = references_api.patch(record, json={"edits": [{"field": "Название", "old": "Проверка", "value": "Резка"}]})
    assert words.status_code == 200  # a text cell of the row is not a norm


@pytest.mark.parametrize(("text", "number"), [
    ("12,5", Decimal("12.5")), ("12.5", Decimal("12.5")), ("1 000", Decimal("1000")), ("1 000,5", Decimal("1000.5")),
    (",5", Decimal("0.5")), ("+3", Decimal("3")), ("-5", Decimal("-5")),
    ("abc", None), ("два", None), ("12 5", None), ("1 0000", None), ("1,2,3", None), ("", None), ("2.5 мм", None),
])
def test_parse_decimal_reads_what_the_screen_helper_reads(text, number):
    from app.modules.references.technology import parse_decimal

    assert parse_decimal(text) == number


def test_a_stored_value_is_checked_only_when_a_write_changes_it():
    from app.modules.references.technology import number_field_problems

    stored = {"terLPlus": "abc", "terStrip": "3"}

    assert number_field_problems("ter", stored, {**stored, "terStrip": "4"}) == []
    assert number_field_problems("ter", stored, {**stored, "terStrip": "-1"}) == [
        "Длина зачистки, мм: укажите число больше нуля или диапазон «3,0 - 3,5», можно с пометкой в скобках (дробь — "
        "через запятую или точку) или оставьте пустым, а не «-1»"]
    assert number_field_problems("ob", {}, {"Длина зачистки, мм": "abc"}) == []  # a base without generator numbers
    assert number_field_problems("op", {"Время Операции": "3,50"}, {"Время Операции": "3,50", "Название": "x"}) == []


OB_COST, OB_POWER, OB_SHARE, OB_SECONDS = "Стоимость", "Потребление,вват/ч", "Коэффициент", "Кол-во сек. работы в мес."


@pytest.mark.parametrize(("field", "value", "refused"), [
    (OB_COST, "abc", "Стоимость"), (OB_COST, "-5", "Стоимость"), ("Стоимость, руб.", "дорого", "Стоимость"), (OB_POWER, "два", "Потребление"), (OB_POWER, "400, abc", "Потребление"),
    (OB_POWER, "~-5", "Потребление"), (OB_SHARE, "1,0x", "Коэффициент"), (OB_SECONDS, "много", "Кол-во сек. работы"),
    (OB_COST, "900\u00a0000,00", None), (OB_COST, "0", None), (OB_COST, "", None), (OB_POWER, "~1000", None), (OB_POWER, "400, 750", None), (OB_SHARE, "1.5", None), (OB_SECONDS, "514 800", None),
    ("Стоимость 1 сек. эксплуатации без НДС", "—", None), ("Описание", "abc", None)])
@pytest.mark.parametrize("tab", ["ob", "ob_measuring", "ob_support", "ob_applicators", "ob_dies", "ob_tools"])
def test_the_economy_of_an_equipment_card_is_numbers(tab, field, value, refused):
    """REF-W19: «abc» was written as the cost of ОБ.001. A number stays as it is typed — the sheet's «900 000,00» keeps its digit groups."""
    from app.modules.references.technology import checked_numbers

    fields, problems = checked_numbers(tab, {}, {field: value})
    assert fields == {field: value}
    assert problems == ([f"{refused}: укажите число не меньше нуля (дробь — через запятую или точку) или оставьте пустым, а не «{value}»"] if refused else [])
    assert checked_numbers(tab, {field: value}, {field: value, "Описание": "другое"})[1] == []  # a stored value is not checked


def test_the_server_refuses_letters_in_the_cost_of_a_unit_and_writes_nothing(references_api):  # noqa: F811
    unit = {"Тип": "Оборудование", "Инв. номер": "ОБ.901", "Наменование": "Пресс", "Артикул": "П-1"}
    bad = references_api.post(URL, json={"tab": "ob", "fields": {**unit, OB_COST: "abc"}})
    assert bad.status_code == 422 and bad.json()["detail"].startswith("Стоимость: укажите число") and _records(references_api, "ob") == []
    made = references_api.post(URL, json={"tab": "ob", "fields": {**unit, OB_COST: "900 000,00", OB_POWER: "~1000"}})
    assert made.status_code == 201, made.text
    patch = lambda value: references_api.patch(f"{URL}/{made.json()['id']}", json={"edits": [{"field": OB_COST, "old": "900 000,00", "value": value}]})  # noqa: E731
    refused = patch("-5")
    assert refused.status_code == 422 and "«-5»" in refused.json()["detail"]
    assert _records(references_api, "ob")[0]["fields"][OB_COST] == "900 000,00"
    assert patch("950 000,00").status_code == 200 and _records(references_api, "ob")[0]["fields"][OB_COST] == "950 000,00"


def test_every_equipment_number_of_the_mirror_reads():
    from app.modules.references.domain import EQUIPMENT_TABS
    from app.modules.references.load_mirror import BUNDLED_MIRROR
    from app.modules.references.technology import _EQUIPMENT_TABS, checked_numbers, parse_mirror_rows

    assert {tab.value for tab in EQUIPMENT_TABS} == _EQUIPMENT_TABS
    [_title, headers, *rows] = parse_mirror_rows((BUNDLED_MIRROR / "БД.ОБ.tsv").read_text(encoding="utf-8-sig"))
    assert {OB_COST, OB_POWER, OB_SHARE, OB_SECONDS} <= set(headers) and len(rows) > 150
    assert [problem for row in rows for problem in checked_numbers("ob", {}, dict(zip(headers, row)))[1]] == []


# --- REFA-01: duplicates ---

def test_a_second_record_of_the_same_article_is_refused(references_api):  # noqa: F811
    first = references_api.post(URL, json={"tab": "ter", "fields": {"Product Name": "НВИ", "Series": "НВИ", "Артикул контакта (REEL)": "НВИ 1.5-3"}})
    again = references_api.post(URL, json={"tab": "ter", "fields": {"Product Name": "НВИ", "Series": "НВИ", "Артикул контакта (REEL)": " нви 1.5-3 "}})
    as_lug = references_api.post(URL, json={"tab": "lug", "fields": {"Артикул контакта (REEL)": "НВИ 1.5-3"}})

    assert first.status_code == 201, first.text
    assert again.status_code == 422 and "уже есть" in again.json()["detail"] and "1.5-3" in again.json()["detail"]
    assert as_lug.status_code == 422
    assert len(_records(references_api, "ter")) == 1 and _records(references_api, "lug") == []

    # БД.КОАКС: one row per cable of a connector — the same article under another cable is a row of its own
    coax = {"Артикул": "SMA-1", "Провод": "RG-316"}
    assert references_api.post(URL, json={"tab": "coax", "fields": coax}).status_code == 201
    assert references_api.post(URL, json={"tab": "coax", "fields": {**coax, "Провод": "RG316"}}).status_code == 422
    assert references_api.post(URL, json={"tab": "coax", "fields": {**coax, "Провод": "RG-174"}}).status_code == 201

    assert references_api.post(URL, json={"tab": "cab_multi", "fields": {"Марка": "ШВВП 2×0,5"}}).status_code == 201
    assert references_api.post(URL, json={"tab": "cab_lan", "fields": {"Марка": "шввп 2×0,5"}}).status_code == 422

    # an edit to another row's article is refused too
    other = references_api.post(URL, json={"tab": "ter", "fields": {"Product Name": "НВИ", "Series": "НВИ", "Артикул контакта (REEL)": "НВИ 1.5-4"}})
    renamed = references_api.patch(f"{URL}/{other.json()['id']}", json={"edits": [
        {"field": "Артикул контакта (REEL)", "old": "НВИ 1.5-4", "value": "НВИ 1.5-3"}]})
    assert renamed.status_code == 422 and "уже есть" in renamed.json()["detail"]


# --- REFA-03: «Расходники» need «Группа» ---

def test_a_consumable_without_a_group_is_refused(references_api):  # noqa: F811
    empty = references_api.post(URL, json={"tab": "mat", "fields": {"Наименование": "Припой чек", "Группа": " "}})
    assert empty.status_code == 422 and empty.json()["detail"].startswith("Группа:")
    assert _records(references_api, "mat") == []

    created = references_api.post(URL, json={"tab": "mat", "fields": {"Наименование": "Припой чек", "Группа": "Припой"}})
    assert created.status_code == 201, created.text
    cleared = references_api.patch(f"{URL}/{created.json()['id']}", json={"edits": [
        {"field": "Группа", "old": "Припой", "value": ""}]})
    assert cleared.status_code == 422 and cleared.json()["detail"].startswith("Группа:")


# --- legacy values: what a write does not change is not checked ---

def _seed_fields(record_id: str, **fields: str) -> None:
    """Writes stored cells as a sheet import left them (production holds such legacy text)."""
    from dataclasses import replace
    from uuid import UUID

    from app.main import app

    uow = app.state.references_uow_factory()
    with uow:
        record = uow.tech_operations.get(UUID(record_id))
        uow.tech_operations.save(replace(record, fields={**record.fields, **fields}))
        uow.commit()


def test_a_row_with_legacy_text_in_another_number_saves_its_other_cells(references_api):  # noqa: F811
    created = references_api.post(URL, json={"tab": "ter", "fields": {
        "Product Name": "НВИ", "Series": "НВИ", "Артикул контакта (REEL)": "НВИ 1.5-3", "До AWG": "16"}}).json()
    _seed_fields(created["id"], terLPlus="см. чертёж", **{"L+": "см. чертёж"})

    edited = references_api.patch(f"{URL}/{created['id']}", json={"edits": [{"field": "До AWG", "old": "16", "value": "14"}]})
    assert edited.status_code == 200, edited.text
    assert (edited.json()["fields"]["awgTo"], edited.json()["fields"]["terLPlus"]) == ("14", "см. чертёж")


def test_coax_diameters_check_only_the_values_the_save_changes(references_api):  # noqa: F811
    created = references_api.post(URL, json={"tab": "cab_coax", "fields": {"Марка": "RG-58"},
                                             "diameters": {"value": {"D1": "0,9"}}})
    assert created.status_code == 201, created.text
    [dia] = _records(references_api, "kab_coax")
    _seed_fields(dia["id"], D3="—")  # the sheet's «нет» of a cable without D3

    saved = references_api.put("/api/references/cables/diameters", json={
        "cable": "RG-58", "dia_id": dia["id"], "old": {"D1": "0,9", "D2": "", "D3": "—"},
        "value": {"D1": "1.0", "D2": "", "D3": "—"}})
    assert saved.status_code == 200, saved.text
    [dia] = _records(references_api, "kab_coax")
    assert (dia["fields"]["D1"], dia["fields"]["D3"]) == ("1,0", "—")


# --- REFA-04: a cable form's save of an existing row — cells, D1–D3, structure, move — is one transaction ---

def test_a_wire_edit_refused_for_its_structure_keeps_the_row_as_it_was(references_api):  # noqa: F811
    gauge = references_api.post("/api/references/wire-gauges", json={"awg": "20", "section_mm2": "0,5"}).json()
    created = references_api.post(URL, json={"tab": "prov", "fields": {"Марка": "ПВАМ 0,50", "Цвет": "красный"},
                                             "hookup": {"series": "ПВАМ", "gauge_id": gauge["id"], "voltage_v": "380"}})
    assert created.status_code == 201, created.text
    record = created.json()
    old = {"series": "ПВАМ", "gauge_id": gauge["id"], "voltage_v": "380"}

    bad = references_api.patch(f"{URL}/{record['id']}", json={
        "edits": [{"field": "Цвет", "old": "красный", "value": "синий"}],
        "hookup": {**old, "voltage_v": "abc", "old": old}})
    assert bad.status_code == 422 and "Напряжение" in bad.json()["detail"]
    assert [row["fields"]["Цвет"] for row in _records(references_api, "prov")] == ["красный"]

    moved_bad = references_api.patch(f"{URL}/{record['id']}", json={
        "edits": [{"field": "Цвет", "old": "красный", "value": "синий"}], "tab": "ter"})
    assert moved_bad.status_code == 422
    assert [row["fields"]["Цвет"] for row in _records(references_api, "prov")] == ["красный"]

    good = references_api.patch(f"{URL}/{record['id']}", json={
        "edits": [{"field": "Цвет", "old": "красный", "value": "синий"}],
        "hookup": {**old, "voltage_v": "500", "old": old}, "tab": "cab_multi"})
    assert good.status_code == 200, good.text
    assert good.json()["tab"] == "cab_multi" and good.json()["fields"]["Цвет"] == "синий"


def test_a_coax_edit_refused_for_its_diameters_keeps_the_row_as_it_was(references_api):  # noqa: F811
    created = references_api.post(URL, json={"tab": "cab_coax", "fields": {"Марка": "RG-174", "Производитель": "А"},
                                             "diameters": {"value": {"D1": "0,5"}}}).json()
    [dia] = _records(references_api, "kab_coax")
    old = {"D1": "0,5", "D2": "", "D3": ""}

    bad = references_api.patch(f"{URL}/{created['id']}", json={
        "edits": [{"field": "Производитель", "old": "А", "value": "Б"}],
        "diameters": {"dia_id": dia["id"], "old": old, "value": {**old, "D2": "-1"}}})
    assert bad.status_code == 422 and bad.json()["detail"].startswith("D2:")
    assert _records(references_api, "cab_coax")[0]["fields"]["Производитель"] == "А"

    good = references_api.patch(f"{URL}/{created['id']}", json={
        "edits": [{"field": "Производитель", "old": "А", "value": "Б"}],
        "diameters": {"dia_id": dia["id"], "old": old, "value": {**old, "D2": "1.5"}}})
    assert good.status_code == 200, good.text
    assert _records(references_api, "cab_coax")[0]["fields"]["Производитель"] == "Б"
    assert _records(references_api, "kab_coax")[0]["fields"]["D2"] == "1,5"


def test_an_add_only_person_gives_a_new_record_its_own_parts_only(references_api):  # noqa: F811
    from tests.references.test_add_rights import _setter

    created = references_api.post(URL, json={"tab": "cab_coax", "fields": {"Марка": "RG-316"},
                                             "diameters": {"value": {"D1": "0,5"}}})
    assert created.status_code == 201, created.text
    [dia] = _records(references_api, "kab_coax")
    _setter()

    own = references_api.post(URL, json={"tab": "cab_coax", "fields": {"Марка": "RG-178"},
                                         "diameters": {"value": {"D1": "0,3"}}})
    shared = references_api.post(URL, json={"tab": "cab_coax", "fields": {"Марка": "RG316 (Б)"},
                                            "diameters": {"dia_id": dia["id"], "old": {"D1": "0,5"}, "value": {"D1": "0,6"}}})
    edit_parts = references_api.patch(f"{URL}/{created.json()['id']}", json={
        "diameters": {"dia_id": dia["id"], "old": {"D1": "0,5"}, "value": {"D1": "0,6"}}})

    assert own.status_code == 201, own.text
    assert (shared.status_code, edit_parts.status_code) == (403, 403)
    assert {row["fields"]["D1"] for row in _records(references_api, "kab_coax")} == {"0,5", "0,3"}


# --- review of #1290 ---

@pytest.mark.parametrize("awg", ["1/0", "2/0", "3/0", "4/0", "12", "0"])
def test_awg_takes_the_sizes_of_the_shops_table(references_api, awg):  # noqa: F811
    created = references_api.post(URL, json={"tab": "lug", "fields": {
        "Артикул контакта (REEL)": f"НКИ {awg}", "От AWG": awg, "До AWG": awg}})
    assert created.status_code == 201, created.text
    assert (created.json()["fields"]["awgFrom"], created.json()["fields"]["awgTo"]) == (awg, awg)


@pytest.mark.parametrize("awg", ["5/0", "1/2", "12,5", "-2", "AWG"])
def test_awg_refuses_what_is_not_a_size(references_api, awg):  # noqa: F811
    refused = references_api.post(URL, json={"tab": "lug", "fields": {"Артикул контакта (REEL)": "НКИ 50", "От AWG": awg}})
    assert refused.status_code == 422 and refused.json()["detail"].startswith("От AWG: укажите номер AWG"), refused.text


def test_a_strip_length_range_keeps_its_note(references_api):  # noqa: F811
    created = references_api.post(URL, json={"tab": "ter", "fields": {
        "Series": "SXH", "Артикул контакта (REEL)": "SXH-001", "Длина зачистки, мм": "6.35-7,62 (справочно)"}})
    assert created.status_code == 201, created.text
    assert created.json()["fields"]["terStrip"] == "6,35 - 7,62 (справочно)"
    bad = references_api.post(URL, json={"tab": "ter", "fields": {
        "Series": "SXH", "Артикул контакта (REEL)": "SXH-002", "Длина зачистки, мм": "abc (справочно)"}})
    assert bad.status_code == 422 and "или оставьте пустым" in bad.json()["detail"]


def test_a_material_is_one_row_per_name_and_maker(references_api):  # noqa: F811
    def tube(maker: str = "", article: str = "", name: str = "ТУТ 4/2 черная"):
        fields = {"Наименование": name, "Группа": "ТУТ", "Производитель": maker, **({"Артикул": article} if article else {})}
        return references_api.post(URL, json={"tab": "heat_shrink", "fields": fields})

    assert tube("КВТ").status_code == 201
    assert tube("Raychem").status_code == 201  # the same tube of another maker is a row of its own
    same = tube(" квт ")
    assert same.status_code == 422 and "производителя «КВТ»" in same.json()["detail"]
    assert tube().status_code == 201
    assert tube().status_code == 422  # no maker equals no maker

    assert tube("КВТ", "ТУТ-4/2-Ч", name="Трубка 4/2 черная").status_code == 201
    renamed = tube("КВТ", "тут-4/2-ч", name="Трубка ТУТ 4 на 2")
    assert renamed.status_code == 422 and "артикулом «ТУТ-4/2-Ч»" in renamed.json()["detail"]  # as that row writes it
    assert tube("Raychem", "ТУТ-4/2-Ч", name="Трубка 4/2 черная (R)").status_code == 201


def test_an_add_only_person_neither_structures_nor_moves_an_existing_cable(references_api):  # noqa: F811
    from tests.references.test_add_rights import _setter

    gauge = references_api.post("/api/references/wire-gauges", json={"awg": "20", "section_mm2": "0,5"}).json()
    structure = {"series": "ПВАМ", "gauge_id": gauge["id"], "voltage_v": "380"}
    wire = references_api.post(URL, json={"tab": "prov", "fields": {"Марка": "ПВАМ 0,50", "Цвет": "красный"},
                                          "hookup": structure}).json()
    _setter()

    hookup = references_api.patch(f"{URL}/{wire['id']}", json={"hookup": {**structure, "voltage_v": "500", "old": structure}})
    moved = references_api.patch(f"{URL}/{wire['id']}", json={"tab": "cab_multi"})
    cell = references_api.patch(f"{URL}/{wire['id']}", json={"edits": [{"field": "Цвет", "old": "красный", "value": "синий"}],
                                                           "tab": "cab_multi"})
    assert (hookup.status_code, moved.status_code, cell.status_code) == (403, 403, 403)
    [row] = _records(references_api, "prov")
    assert (row["tab"], row["fields"]["Цвет"]) == ("prov", "красный")
