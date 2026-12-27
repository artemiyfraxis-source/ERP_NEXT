"""The numeric cells of a cable (27.12.2026): one table of cases, `fixtures/cable-number-cases.json`, holds the server and
the record window (`frontend/src/cableNumbers.test.ts`) to one rule; and the server refuses it on every write — a new
record, an edit in a table cell, a row of the load API — only on a cell the write changes."""

import json
from pathlib import Path

import pytest

from app.modules.references.cables import DIAMETERS, clean_diameter
from app.modules.references.domain import CABLE_TABS, ReferenceValidationError, TechOperationRecord, TechOperationTab
from app.modules.references.load_mirror import default_source, read_mirror
from app.modules.references.technology import CABLE_NUMBERS, checked_numbers
from app.shared import bulk_import
from app.shared.bulk_import import ImportRateLimiter
from tests.references.legacy_rows import plant
from tests.references.test_api import references_api  # noqa: F401  (fixture)

CASES = json.loads((Path(__file__).parent / "fixtures" / "cable-number-cases.json").read_text(encoding="utf-8"))
FIELDS = CASES["fields"]
TABS = tuple(tab.value for tab in CABLE_TABS)
URL = "/api/references/tech-operations"


@pytest.fixture(autouse=True)
def fresh_limiter(monkeypatch):
    monkeypatch.setattr(bulk_import, "RATE_LIMITER", ImportRateLimiter())


def test_the_table_names_every_numeric_column_the_server_checks():
    assert set(FIELDS) == set(CABLE_NUMBERS)
    assert tuple(CASES["diameters"]["fields"]) == DIAMETERS
    assert {name: rule["expected"] for name, rule in FIELDS.items()} == {name: rule[1] for name, rule in CABLE_NUMBERS.items()}


@pytest.mark.parametrize("tab", TABS)
@pytest.mark.parametrize("field", FIELDS)
def test_every_legal_value_is_taken_and_stored_as_sent(tab, field):
    stored = FIELDS[field].get("stored", {})  # typed → written, where they differ: the datasheet's minus of a temperature
    assert set(stored) <= set(FIELDS[field]["ok"])
    for value in FIELDS[field]["ok"]:
        assert checked_numbers(tab, {}, {field: value}) == ({field: stored.get(value, value)}, []), value


@pytest.mark.parametrize("tab", TABS)
@pytest.mark.parametrize("field", FIELDS)
def test_every_other_value_is_refused_with_the_field_named(tab, field):
    for value in FIELDS[field]["refused"]:
        fields, problems = checked_numbers(tab, {}, {field: value})
        assert problems == [f"{field}: {FIELDS[field]['expected']}, а не «{value.strip()}»"], value
        assert fields == {field: value}


@pytest.mark.parametrize("tab", TABS)
@pytest.mark.parametrize("field", FIELDS)
def test_a_stored_value_the_write_does_not_change_is_not_checked(tab, field):
    stored = {field: FIELDS[field]["refused"][0], "Марка": "X"}
    assert checked_numbers(tab, stored, {**stored, "Марка": "Y"})[1] == []
    assert checked_numbers(tab, stored, {**stored, field: f" {stored[field]} "})[1] == []  # spaces are no change
    assert checked_numbers(tab, stored, {**stored, field: ""})[1] == []  # emptied
    for typed in FIELDS[field].get("stored", {}):  # an untouched «−55» is never rewritten
        legacy = {field: typed, "Марка": "X"}
        assert checked_numbers(tab, legacy, {**legacy, "Марка": "Y"}) == ({field: typed, "Марка": "Y"}, [])


def test_the_rules_are_of_the_cable_bases_alone():
    junk = {name: "abc" for name in CABLE_NUMBERS}
    others = [tab.value for tab in TechOperationTab if tab not in CABLE_TABS]
    for tab in others:
        assert checked_numbers(tab, {}, junk) == (junk, []), tab


def test_the_d_columns_take_what_the_table_says_and_the_words_of_the_d_table_stay():
    cases = CASES["diameters"]
    for name in DIAMETERS:
        for value in cases["ok"]:
            assert clean_diameter(name, value) == value.replace(".", ",")
        for value in cases["refused"]:
            with pytest.raises(ReferenceValidationError):
                clean_diameter(name, value)
    words = {name: word for name, word in zip(DIAMETERS, CASES["kept_in_d_table"])}
    assert checked_numbers("kab_coax", {}, words) == (words, [])


def test_the_reference_mirror_loads_clean():
    """Every cable cell of the bundled mirror, checked as if typed anew."""
    records = [record for tab, rows in read_mirror(default_source()).tables.items() if tab in TABS for record in rows]
    assert len(records) > 100
    problems = [problem for record in records for problem in checked_numbers(record.tab.value, {}, record.fields)[1]]
    assert problems == []


# --- the writes ---

def _create(client, tab, fields):
    return client.post(URL, json={"tab": tab, "fields": fields})


def _edit(client, record, field, value):
    return client.patch(f"{URL}/{record['id']}", json={
        "edits": [{"field": field, "old": record["fields"].get(field, ""), "value": value}]})


def _records(client, tab):
    return client.get(URL, params={"tab": tab}).json()["records"]


def _load(client, table, rows, dry_run=0):
    response = client.post(f"/api/references/import/{table}", params={"dry_run": dry_run},
                           json={"rows": [{"fields": row} for row in rows]})
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("tab", ["cab_coax", "cab_multi", "cab_lan", "prov"])
def test_a_new_cable_and_a_table_cell_refuse_text_past_the_window(references_api, tab):  # noqa: F811
    refused = _create(references_api, tab, {"Марка": "Кабель А", "Наружный диаметр, мм": "-1"})
    assert refused.status_code == 422
    assert refused.json()["detail"].startswith("Наружный диаметр, мм: укажите число больше нуля")
    assert _records(references_api, tab) == []

    record = _create(references_api, tab, {"Марка": "Кабель А", "Наружный диаметр, мм": "4,8×2,34"}).json()
    cell = _edit(references_api, record, "Наружный диаметр, мм", "abc")
    assert cell.status_code == 422 and "«abc»" in cell.json()["detail"]
    assert _records(references_api, tab)[0]["fields"] == record["fields"]

    kept = _edit(references_api, record, "Наружный диаметр, мм", "2.45")
    assert kept.status_code == 200, kept.text
    assert kept.json()["fields"]["Наружный диаметр, мм"] == "2.45"  # stored as sent, no rewrite


def test_a_stored_value_that_breaks_the_rule_stays_readable_and_its_row_saves(references_api):  # noqa: F811
    from app.main import app
    sessions = app.state.references_uow_factory().session_factory
    fields = {"Марка": "Старый", "AWG": "abc", "Темп. от, °C": "-60", "Стандарт": ""}
    plant(sessions, TechOperationRecord.create(tab=TechOperationTab.CAB_MULTI, display_text="Старый", search_text="",
                                               source_sheet="", sort_key="1", fields=fields, edited_in_erp=True))
    [record] = _records(references_api, "cab_multi")

    saved = _edit(references_api, record, "Стандарт", "ГОСТ")
    assert saved.status_code == 200, saved.text
    assert saved.json()["fields"]["AWG"] == "abc"

    record = saved.json()
    assert _edit(references_api, record, "AWG", "xyz").status_code == 422
    minus = _edit(references_api, record, "Темп. от, °C", "−55")
    assert minus.status_code == 200, minus.text
    assert minus.json()["fields"]["Темп. от, °C"] == "-55"  # written as the window writes it
    fixed = _edit(references_api, minus.json(), "AWG", "22")
    assert fixed.status_code == 200, fixed.text


@pytest.mark.parametrize("table", ["cab_coax", "cab_multi", "cab_lan", "prov"])
def test_a_row_of_the_load_api_with_text_is_refused_and_a_stored_one_is_left(references_api, table):  # noqa: F811
    mark = {"Марка": "Кабель Б"}
    kind = {"Вид кабеля": "multi"} if table == "prov" else {}
    column = "Наружный диаметр, мм"  # a column of every cable list
    report = _load(references_api, table, [{**mark, **kind, column: "2,4 мм"}])
    assert report["created"] == []
    assert report["refused"] == [{"key": "Кабель Б", "reason": f"{column}: {FIELDS[column]['expected']}, а не «2,4 мм»"}]

    assert _load(references_api, table, [{**mark, **kind, column: "2,4"}])["created"] == ["Кабель Б"]
    refused = _load(references_api, table, [{**mark, column: "abc"}])
    assert refused["updated"] == [] and refused["refused"][0]["reason"].startswith(f"{column}:")
    assert _load(references_api, table, [{**mark, column: "2,4"}])["unchanged"] == 1


def test_a_datasheet_minus_typed_past_the_window_reaches_the_structure_of_a_wire(references_api):  # noqa: F811
    gauge = references_api.post("/api/references/wire-gauges", json={"awg": "20", "section_mm2": "0,5"}).json()
    wire = references_api.post(URL, json={"tab": "prov", "fields": {"Марка": "ПВАМ 0,5"}, "hookup": {
        "series": "ПВАМ", "gauge_id": gauge["id"], "temp_min_c": "-40"}})
    assert wire.status_code == 201, wire.text
    saved = _edit(references_api, wire.json(), "Темп. от, °C", "−55")
    assert saved.status_code == 200, saved.text
    assert saved.json()["fields"]["Темп. от, °C"] == "-55"
    from app.main import app
    with app.state.references_uow_factory() as uow:
        [hookup] = uow.cable_structure.hookups()
    assert hookup.temp_min_c == -55


def test_a_load_writes_a_datasheet_minus_plain_and_leaves_a_stored_one(references_api):  # noqa: F811
    from app.main import app
    column = "Темп. от, °C"
    assert _load(references_api, "cab_multi", [{"Марка": "Новый", column: "−55"}])["created"] == ["Новый"]
    assert _records(references_api, "cab_multi")[0]["fields"][column] == "-55"
    sessions = app.state.references_uow_factory().session_factory
    plant(sessions, TechOperationRecord.create(tab=TechOperationTab.CAB_MULTI, display_text="Старый", search_text="",
                                               source_sheet="", sort_key="1", fields={"Марка": "Старый", column: "−40"},
                                               edited_in_erp=False))
    assert _load(references_api, "cab_multi", [{"Марка": "Старый", column: "−40"}])["unchanged"] == 1
    _load(references_api, "cab_multi", [{"Марка": "Новый", column: "−55"}])  # the same text once written plain
    stored = {row["fields"]["Марка"]: row["fields"][column] for row in _records(references_api, "cab_multi")}
    assert stored == {"Новый": "-55", "Старый": "−40"}


# --- duplicates of the load API ---

TWINS = [
    ("cab_multi", "cab_multi", {"Марка": "ШВВП 2x0,5"}, {"Марка": "ШВВП 2×0,5"}, "ШВВП 2x0,5"),
    ("cab_coax", "cab_coax", {"Марка": "РК 50-2x1"}, {"Марка": "РК 50-2х1"}, "РК 50-2x1"),
    ("cab_lan", "cab_lan", {"Марка": "UTP 4x2x0,52"}, {"Марка": "UTP 4×2×0.52"}, "UTP 4x2x0,52"),
    ("coax", "coax", {"coaxArticle": "SMA-female 2x1", "coaxWire": "RG-316"},
     {"coaxArticle": "SMA female 2×1", "coaxWire": "RG 316"}, "SMA-female 2x1"),
    ("prov", "cab_multi", {"Марка": "ПВС 3x1,5"}, {"Марка": "ПВС 3×1,5", "Вид кабеля": "multi"}, "ПВС 3x1,5"),
]


@pytest.mark.parametrize("table, tab, first, respelled, article", TWINS)
def test_the_load_api_refuses_another_spelling_of_a_row_that_is_there(references_api, table, tab, first, respelled, article):  # noqa: F811
    record = _create(references_api, tab, first).json()
    for dry_run in (1, 0):
        report = _load(references_api, table, [respelled], dry_run)
        assert report["created"] == []
        [refused] = report["refused"]
        assert "уже есть в базе" in refused["reason"]
        assert refused["existing"] == {"id": record["id"], "tab": tab, "article": article, "archived": False}
    assert [row["id"] for row in _records(references_api, tab)] == [record["id"]]


@pytest.mark.parametrize("table, tab, first, respelled, article", TWINS)
def test_two_spellings_in_one_load_give_one_row(references_api, table, tab, first, respelled, article):  # noqa: F811
    if table == "prov":
        first = {**first, "Вид кабеля": "multi"}
    preview = _load(references_api, table, [first, respelled], dry_run=1)
    [refused] = preview["refused"]
    assert len(preview["created"]) == 1 and "existing" not in refused  # the preview's row is in no base to open
    report = _load(references_api, table, [first, respelled])
    [record] = _records(references_api, tab)
    assert len(report["created"]) == 1
    assert report["refused"][0]["existing"] == {"id": record["id"], "tab": tab, "article": article, "archived": False}


@pytest.mark.parametrize("written", ["ШВВП 2×0,5", "ШВВП 2x0,5"])  # another spelling and the very same one
def test_the_load_api_names_an_archived_row(references_api, written):  # noqa: F811
    from app.main import app
    sessions = app.state.references_uow_factory().session_factory
    record = plant(sessions, TechOperationRecord.create(
        tab=TechOperationTab.CAB_MULTI, display_text="ШВВП 2x0,5", search_text="", source_sheet="", sort_key="1",
        fields={"Марка": "ШВВП 2x0,5"}, edited_in_erp=True), archived="дубль")
    for dry_run in (1, 0):
        report = _load(references_api, "cab_multi", [{"Марка": written, "Стандарт": "ГОСТ"}], dry_run)
        assert report["created"] == [] and report["updated"] == []
        assert report["refused"][0]["existing"] == {"id": str(record.id), "tab": "cab_multi", "article": "ШВВП 2x0,5", "archived": True}


def test_the_refusal_of_a_load_is_worded_as_the_record_window_s(references_api):  # noqa: F811
    from app.main import app
    sessions = app.state.references_uow_factory().session_factory
    _create(references_api, "prov", {"Марка": "МГТФ 0,12x1", "Цвет": "белый"})  # a cable of another base meets a wire's mark
    _create(references_api, "cab_multi", {"Марка": "ШВВП 2x0,5"})
    plant(sessions, TechOperationRecord.create(tab=TechOperationTab.CAB_LAN, display_text="UTP 4x2", search_text="",
                                               source_sheet="", sort_key="1", fields={"Марка": "UTP 4x2"}, edited_in_erp=True),
          archived="дубль")
    for mark in ("МГТФ 0.12×1", "ШВВП 2×0,5", "UTP 4×2"):
        window = _create(references_api, "cab_multi", {"Марка": mark}).json()
        [refused] = _load(references_api, "cab_multi", [{"Марка": mark}])["refused"]
        assert (refused["reason"], refused["existing"]) == (window["detail"], window["existing"])


@pytest.mark.parametrize("archived", [False, True])
def test_the_refusal_of_a_connector_load_is_worded_as_the_record_window_s(references_api, archived):  # noqa: F811
    from app.main import app
    there = {"coaxArticle": "SMA-female 2x1", "coaxWire": "RG-316"}
    twin = {"coaxArticle": "SMA female 2×1", "coaxWire": "RG 316"}
    record = plant(app.state.references_uow_factory().session_factory, TechOperationRecord.create(
        tab=TechOperationTab.COAX, display_text=there["coaxArticle"], search_text="", source_sheet="", sort_key="1",
        fields=there, edited_in_erp=True), archived="дубль" if archived else None)
    window = _create(references_api, "coax", twin)
    assert window.status_code == 422, window.text
    report = _load(references_api, "coax", [twin])
    assert report["created"] == []
    [refused] = report["refused"]
    assert (refused["reason"], refused["existing"]) == (window.json()["detail"], window.json()["existing"])
    assert (refused["existing"]["id"], refused["existing"]["archived"]) == (str(record.id), archived)


def test_a_row_the_load_renames_is_known_by_its_new_name_and_frees_the_old(references_api):  # noqa: F811
    from app.main import app
    old, new, wire = "SMA-old 2x1", "SMA-new 5x1", "RG-58"
    record = plant(app.state.references_uow_factory().session_factory, TechOperationRecord.create(
        tab=TechOperationTab.COAX, display_text=old, search_text="", source_sheet="", sort_key="1",
        fields={"Артикул": old, "Провод": wire, "coaxArticle": old, "coaxWire": wire}, edited_in_erp=True))
    report = _load(references_api, "coax", [
        {"coaxArticle": "FIRST-1", "coaxWire": wire},  # the first new row: the index of the base is built
        {"coaxArticle": old, "coaxWire": wire, "Артикул": new},  # found by its old name, renamed by the sheet column
        {"coaxArticle": "SMA new 5×1", "coaxWire": wire},  # the new name, spelled another way
        {"coaxArticle": "SMA old 2×1", "coaxWire": wire},  # the old name belongs to nobody
    ])
    assert [item["key"] for item in report["updated"]] == [f"{old} / {wire}"]
    assert report["created"] == [f"FIRST-1 / {wire}", f"SMA old 2×1 / {wire}"]
    [refused] = report["refused"]
    assert refused["key"] == f"SMA new 5×1 / {wire}"
    assert refused["existing"] == {"id": str(record.id), "tab": "coax", "article": new, "archived": False}


@pytest.mark.parametrize("table, tab, key", [("cab_multi", "cab_multi", "Марка"), ("cab_coax", "cab_coax", "Марка"),
                                             ("cab_lan", "cab_lan", "Марка"), ("coax", "coax", "coaxArticle")])
def test_a_load_reads_the_base_no_more_often_for_many_rows_than_for_one(references_api, monkeypatch, table, tab, key):  # noqa: F811
    from app.main import app
    with app.state.references_uow_factory() as uow:
        repository = type(uow.tech_operations)
    reads, read = [], repository.list

    def counted(self, *args, **kwargs):
        reads.append(kwargs.get("tab"))
        return read(self, *args, **kwargs)

    monkeypatch.setattr(repository, "list", counted)
    cable = {"coaxWire": "RG-58"} if table == "coax" else {}  # a connector row is its article × cable
    counts = []
    for first, size in ((0, 1), (100, 25)):
        reads.clear()
        report = _load(references_api, table, [{key: f"Кабель {first + n}x1", **cable} for n in range(size)])
        assert len(report["created"]) == size
        counts.append(len(reads))
    assert counts[0] == counts[1], counts
    # the rows the load added itself are in the index too
    report = _load(references_api, table, [{key: mark, **cable} for mark in ("Свой 2x1", "Свой 3x1", "Свой 2×1", "Кабель 100×1")])
    assert len(report["created"]) == 2 and [item["key"].split(" / ")[0] for item in report["refused"]] == ["Свой 2×1", "Кабель 100×1"]


def test_a_wire_of_another_spelling_names_the_row_that_is_there(references_api):  # noqa: F811
    record = _create(references_api, "prov", {"Марка": "АУД 0,5", "Цвет": "синий"}).json()
    report = _load(references_api, "prov", [{"Марка": "АУД 0.5", "Цвет": "синий", "Вид кабеля": "wire"}])
    assert report["created"] == []
    assert report["refused"][0]["existing"] == {"id": record["id"], "tab": "prov", "article": "АУД 0,5", "archived": False}


def test_other_rows_of_the_load_are_as_before(references_api):  # noqa: F811
    report = _load(references_api, "cab_multi", [{"Марка": "ШВВП 2x0,5"}, {"Марка": "ШВВП 3x0,5"}, {"Марка": "ШВВП 2x0,75"}])
    assert report["created"] == ["ШВВП 2x0,5", "ШВВП 3x0,5", "ШВВП 2x0,75"] and report["refused"] == []
    coax = _load(references_api, "coax", [{"coaxArticle": "1-11", "coaxWire": "RG-58"}, {"coaxArticle": "11-1", "coaxWire": "RG-58"},
                                          {"coaxArticle": "1-11", "coaxWire": "RG-174"}])
    assert len(coax["created"]) == 3 and coax["refused"] == []
