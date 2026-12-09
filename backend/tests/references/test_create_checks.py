"""«База данных», server checks of a written record (walk references-a, package 1).

REFA-04: a cable with its structure / D1–D3 is created in one transaction — a refusal leaves nothing, a retry works.
REFA-05/16: the numbers the ETK generator reads are refused when not a number ≥ 0, the field named; comma or point.
REFA-01: a second record of the same article (mark, name) in a base is refused. REFA-03: «Расходники» need «Группа»."""

from decimal import Decimal

import pytest

from app.modules.references.technology import number_field_problems, parse_decimal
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
    assert (dia["fields"]["Кабель"], dia["fields"]["D1"], dia["fields"]["D2"]) == ("RG-179", "0,5", "1.6")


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
    fields = {"Product Name": "НВИ", "Артикул контакта (REEL)": "НВИ 1.5-3"}
    bad = references_api.post(URL, json={"tab": "ter", "fields": {**fields, "От AWG": "abc", "До мм2": "-5", "L+": "два"}})

    assert bad.status_code == 422
    detail = bad.json()["detail"]
    assert "От AWG" in detail and "«abc»" in detail and "До мм²" in detail and "«-5»" in detail and "L+" in detail
    assert _records(references_api, "ter") == []

    good = references_api.post(URL, json={"tab": "ter", "fields": {
        **fields, "От AWG": "20", "До AWG": "16", "От мм2": "0,5", "До мм2": "1.5", "L+": "2,5"}})
    assert good.status_code == 201, good.text
    stored = good.json()["fields"]
    assert (stored["mm2From"], stored["mm2To"], stored["terLPlus"]) == ("0,5", "1.5", "2,5")  # kept as typed

    edited = references_api.patch(f"{URL}/{good.json()['id']}", json={"edits": [
        {"field": "До AWG", "old": "16", "value": "шестнадцать"}]})
    assert edited.status_code == 422 and "До AWG" in edited.json()["detail"]


def test_coax_connector_lengths_and_shrink_sizes_are_numbers(references_api):  # noqa: F811
    created = references_api.post(URL, json={"tab": "coax", "fields": {"Артикул": "SMA-1", "Провод": "RG-316", "L1": "2.5"}})
    assert created.status_code == 201, created.text

    word = references_api.patch(f"{URL}/{created.json()['id']}", json={"edits": [{"field": "L1", "old": "2.5", "value": "два"}]})
    comma = references_api.patch(f"{URL}/{created.json()['id']}", json={"edits": [{"field": "L1", "old": "2.5", "value": "3,5"}]})
    assert word.status_code == 422 and word.json()["detail"].startswith("L1:")
    assert comma.status_code == 200 and comma.json()["fields"]["L1"] == "3,5"

    shrink = references_api.post(URL, json={"tab": "heat_shrink", "fields": {
        "Наименование": "ТУТ 4/2 чёрная", "Группа": "ТУТ", "Размер до, мм": "4", "Размер после, мм": "abc"}})
    assert shrink.status_code == 422 and "Размер после, мм" in shrink.json()["detail"]


# --- REFB-02: БД.ОП norms ---

def test_operation_norms_refuse_words_and_negatives_and_store_a_decimal_point(references_api):  # noqa: F811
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
    assert (stored["Время Операции"], stored["tOp"], stored["tPrep"], stored["Время ручных работ"]) == (
        "3.5", "3.5", "1000", "2.5")

    record = f"{URL}/{created.json()['id']}"
    for value in ("abc", "-5"):
        refused = references_api.patch(record, json={"edits": [{"field": "Время Операции", "old": "3.5", "value": value}]})
        assert refused.status_code == 422 and refused.json()["detail"].startswith("Время операции:")
    comma = references_api.patch(record, json={"edits": [{"field": "Время Операции", "old": "3.5", "value": "4,25"}]})
    assert comma.status_code == 200 and (comma.json()["fields"]["Время Операции"], comma.json()["fields"]["tOp"]) == (
        "4.25", "4.25")
    words = references_api.patch(record, json={"edits": [{"field": "Название", "old": "Проверка", "value": "Резка"}]})
    assert words.status_code == 200  # a text cell of the row is not a norm


@pytest.mark.parametrize(("text", "number"), [
    ("12,5", Decimal("12.5")), ("12.5", Decimal("12.5")), ("1 000", Decimal("1000")), ("1 000,5", Decimal("1000.5")),
    (",5", Decimal("0.5")), ("+3", Decimal("3")), ("-5", Decimal("-5")),
    ("abc", None), ("два", None), ("12 5", None), ("1 0000", None), ("1,2,3", None), ("", None), ("2.5 мм", None),
])
def test_parse_decimal_reads_what_the_screen_helper_reads(text, number):
    assert parse_decimal(text) == number


def test_a_stored_value_is_checked_only_when_a_write_changes_it():
    stored = {"terLPlus": "abc", "terStrip": "3"}

    assert number_field_problems("ter", stored, {**stored, "terStrip": "4"}) == []
    assert number_field_problems("ter", stored, {**stored, "terStrip": "-1"}) == [
        "Длина зачистки, мм: укажите число не меньше нуля (дробь — через запятую или точку), а не «-1»"]
    assert number_field_problems("ob", {}, {"Длина зачистки, мм": "abc"}) == []  # a base without generator numbers
    assert number_field_problems("op", {"Время Операции": "3,50"}, {"Время Операции": "3,50", "Название": "x"}) == []


# --- REFA-01: duplicates ---

def test_a_second_record_of_the_same_article_is_refused(references_api):  # noqa: F811
    first = references_api.post(URL, json={"tab": "ter", "fields": {"Product Name": "НВИ", "Артикул контакта (REEL)": "НВИ 1.5-3"}})
    again = references_api.post(URL, json={"tab": "ter", "fields": {"Product Name": "НВИ", "Артикул контакта (REEL)": " нви 1.5-3 "}})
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
    other = references_api.post(URL, json={"tab": "ter", "fields": {"Product Name": "НВИ", "Артикул контакта (REEL)": "НВИ 1.5-4"}})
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
