"""Portal «Справочник» (SUPPLYMAP c61ce9d): per-row edit of technology bases, view-only СПР.КАБ/ТК."""

from datetime import datetime
from pathlib import Path
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.references.domain import VALUE_CHECKS
from app.modules.references.technology import (
    parse_mirror_rows, sheet_column_name, sync_schema_fields, terminal_card, terminal_field_twins,
)
from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
from app.shared.clock import shop_now
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import create_schema
from app.workflows.new_operation import SqlAlchemyReferencesOperationsUnitOfWork
from tests.factories import Actor
from tests.references.test_api import references_api  # noqa: F401  (fixture)


def _seed_record(client, tab="prov", fields=None):
    fields = fields or {"Марка": "МГТФ", "Сечение": "0,35"}
    assert client.put("/api/references/tech-operations/snapshot", json={
        "schema_version": 14,
        "records": [{"tab": tab, "display_text": "МГТФ", "source_sheet": "БД.ПРОВ", "fields": fields}],
    }).status_code == 200
    return client.get("/api/references/tech-operations", params={"tab": tab, "family": tab == "ob"}).json()["records"][0]


def test_portal_bases_list_marks_view_only(references_api):
    bases = {item["id"]: item["editable"] for item in references_api.get("/api/references/bases").json()["bases"]}

    assert bases["prov"] and bases["mat"] and bases["op"] and bases["ob"] and bases["ter"] and bases["coax"]
    assert bases["spr_kab"] is False and bases["tk_templates"] is False


def test_edits_row_and_search_finds_new_value(references_api):
    record = _seed_record(references_api)
    response = references_api.patch(f"/api/references/tech-operations/{record['id']}", json={
        "edits": [{"field": "Марка", "old": "МГТФ", "value": "МГШВ"}, {"field": "Сечение", "old": "0,35", "value": "0,5"}],
    })
    found = references_api.get("/api/references/tech-operations", params={"tab": "prov", "q": "мгшв"}).json()["records"]
    stale = references_api.get("/api/references/tech-operations", params={"tab": "prov", "q": "мгтф"}).json()["records"]

    assert response.status_code == 200
    assert response.json()["display_text"] == "МГШВ" and response.json()["fields"]["Сечение"] == "0,5"
    assert [item["id"] for item in found] == [record["id"]]
    assert stale == []


def test_edit_is_atomic_and_rejects_stale_and_formulas(references_api):
    record = _seed_record(references_api)
    url = f"/api/references/tech-operations/{record['id']}"

    stale = references_api.patch(url, json={"edits": [
        {"field": "Сечение", "old": "0,35", "value": "0,75"},
        {"field": "Марка", "old": "не то", "value": "X"},
    ]})
    formula = references_api.patch(url, json={"edits": [{"field": "Марка", "old": "МГТФ", "value": "=A1"}]})
    unknown = references_api.patch(url, json={"edits": [{"field": "Нет", "old": "", "value": "1"}]})
    missing = references_api.patch(
        "/api/references/tech-operations/00000000-0000-0000-0000-0000000000ff",
        json={"edits": [{"field": "Марка", "old": "", "value": "1"}]},
    )
    current = references_api.get("/api/references/tech-operations", params={"tab": "prov"}).json()["records"][0]

    assert stale.status_code == 409 and "уже поменяли" in stale.json()["detail"]
    assert formula.status_code == 409 and "Формулы" in formula.json()["detail"]
    assert unknown.status_code == 409
    assert missing.status_code == 404
    assert current["fields"] == {"Марка": "МГТФ", "Сечение": "0,35"}


@pytest.mark.parametrize("tab", ["ter", "lug"])
@pytest.mark.parametrize("key,column,card_key,old,new", [
    ("mm2From", "От мм2", "mm2_from", "0,35", "0,5"),
    ("mm2To", "До мм²", "mm2_to", "1", "1,5"),
    ("awgFrom", "От AWG", "awg_from", "28", "26"),
    ("awgTo", "До AWG", "awg_to", "20", "18"),
    ("terStrip", "Длина зачистки, мм", "strip", "3", "4"),
    ("terArticleBag", "Артикул контакта (BAG)", "article_bag", "BAG-1", "BAG-2"),
    ("terInsOdFrom", "Диаметр изоляции от, мм", "ins_od_from", "1", "1,5"),
    ("terMaterial", "Материал контакта", "material", "Brass / Tin", "Copper / Tin"),
])
def test_terminal_key_and_column_edits_keep_twins_and_card_equal(references_api, tab, key, column, card_key, old, new):
    record = _seed_record(references_api, tab=tab, fields={key: old, column: old})
    url = f"/api/references/tech-operations/{record['id']}"
    for name, before, after in ((key, old, new), (column, new, old), (key, old, "")):
        response = references_api.patch(url, json={"edits": [{"field": name, "old": before, "value": after}]})
        assert response.status_code == 200, response.text
        updated = response.json()
        assert updated["fields"][key] == updated["fields"][column] == after
        assert terminal_card(updated["fields"])[card_key] == after
    persisted = references_api.get("/api/references/tech-operations", params={"tab": tab}).json()["records"][0]
    assert persisted["fields"][key] == persisted["fields"][column] == ""


@pytest.mark.parametrize("tab", ["ter", "lug"])
@pytest.mark.parametrize("stale", ["mm2From", "От мм2"])
def test_terminal_stale_twin_refuses_the_whole_edit(references_api, tab, stale):
    fields = {"mm2From": "0,35", "От мм2": "0,35", "Примечание": "до"}
    record = _seed_record(references_api, tab=tab, fields=fields)
    edits = [{"field": name, "old": "устарело" if name == stale else "0,35", "value": "0,5"}
             for name in ("mm2From", "От мм2")]
    edits.append({"field": "Примечание", "old": "до", "value": "после"})
    response = references_api.patch(f"/api/references/tech-operations/{record['id']}", json={"edits": edits})
    assert response.status_code == 409 and "уже поменяли" in response.json()["detail"]
    current = references_api.get("/api/references/tech-operations", params={"tab": tab}).json()["records"][0]
    assert current["fields"] == record["fields"]


@pytest.mark.parametrize("tab", ["ter", "lug"])
def test_terminal_edits_update_all_aliases_and_refuse_conflicting_values(references_api, tab):
    record = _seed_record(references_api, tab=tab, fields={
        "mm2From": "0,35", "От мм2": "0,35", "От мм²": "0,35",
    })
    url = f"/api/references/tech-operations/{record['id']}"
    conflict = references_api.patch(url, json={"edits": [
        {"field": "mm2From", "old": "0,35", "value": "0,5"},
        {"field": "От мм²", "old": "0,35", "value": "0,75"},
    ]})
    assert conflict.status_code == 409
    for name, before, after in (("mm2From", "0,35", "0,5"), ("От мм²", "0,5", "0,75")):
        response = references_api.patch(url, json={"edits": [{"field": name, "old": before, "value": after}]})
        assert response.status_code == 200, response.text
        assert all(response.json()["fields"][field] == after for field in ("mm2From", "От мм2", "От мм²"))


@pytest.mark.parametrize("tab", ["ter", "lug"])
def test_terminal_legacy_row_accepts_a_missing_range_key(references_api, tab):
    record = _seed_record(references_api, tab=tab, fields={"От мм2": "0,35"})
    response = references_api.patch(f"/api/references/tech-operations/{record['id']}", json={
        "edits": [{"field": "mm2From", "old": "", "value": "0,5"}],
    })
    assert response.status_code == 200, response.text
    assert response.json()["fields"]["mm2From"] == response.json()["fields"]["От мм2"] == "0,5"


def _mirror_terminal_fields(tab):
    path = Path(__file__).resolve().parents[2] / "data" / "reference-mirror" / "БД.ТЕР.tsv"
    header, *rows = parse_mirror_rows(path.read_text(encoding="utf-8"))
    kind = "Обжимная клемма" if tab == "lug" else "Обжимной контакт"
    row = next(row for row in rows if row and row[0] == kind)
    fields = {sheet_column_name(name): row[index] if index < len(row) else "" for index, name in enumerate(header)}
    return sync_schema_fields(tab, fields)


@pytest.mark.parametrize("tab", ["ter", "lug"])
def test_terminal_complete_mirror_header_has_only_equal_value_twins(references_api, tab):
    # The entire real header includes independent technologist flags next to strip length.
    record = _seed_record(references_api, tab=tab, fields=_mirror_terminal_fields(tab))
    columns = {
        "terManufacturer": "Производитель", "terComponent": "Product Name", "terSeries": "Series",
        "terStep": "Шаг разьема", "terType": "Тип контакта", "terArticle": "Артикул контакта (REEL)",
        "terArticleBag": "Артикул контакта (BAG)", "terApplicator": "Аппликатор",
        "terStrip": "Длина зачистки, мм", "terLPlus": "L+", "terLMinus": "L-",
        "terCrimpHeight": "Высота обжима проводника , мм", "terInsCrimpHeight": "Высота обжима изоляции, мм",
        "terPullForceMin": "Усилие обрыва контакта, N", "awgFrom": "От AWG", "awgTo": "До AWG",
        "mm2From": "От мм2", "mm2To": "До мм2", "terInsOdFrom": "Диаметр изоляции от, мм",
        "terInsOdTo": "Диаметр изоляции до, мм", "terMaterial": "Материал контакта",
        "terMaxCurrent": "Максисмальная сила тока, А",
        "terDatasheet": "Ссылка на DATASHEET на сайте производителя",
    }
    groups = {key: (key, column) for key, column in columns.items()}
    assert terminal_field_twins(record["fields"]) == groups
    by_column = {name: twins for twins in groups.values() for name in twins}
    current = record["fields"]
    url = f"/api/references/tech-operations/{record['id']}"
    for name in (name for name in current if name != "terGender"):
        old = current[name]
        key = by_column.get(name, (name,))[0]
        value = {
            "terInsOdFrom": "0,2" if old == "0,1" else "0,1",
            "terInsOdTo": "100" if old == "99" else "99",
            "terDatasheet": old + "/changed" if old else "https://example.test/changed",
            # the numbers the ETK generator reads take a number only (REFA-05)
            **dict.fromkeys(("terStrip", "terLPlus", "terLMinus", "awgFrom", "awgTo"), "8" if old == "7" else "7"),
            "mm2From": "0,02" if old == "0,01" else "0,01",  # «от» is never above «до»
            "mm2To": "98" if old == "97" else "97",
        }.get(key, (old + " changed").strip())
        if key == "terType":
            value = old + " changed" if old else "Обжимной контакт"
        # measured values and yes/no cells take their form (REF-01 / REF-15, walk 21.12.2026)
        check = next((item for item in VALUE_CHECKS if item.fields([name])), None)
        if check is not None:
            value = ("FALSE" if old == "TRUE" else "TRUE") if check.kind == "yes_no" else ("1,6" if old == "1,5" else "1,5")
        response = references_api.patch(url, json={"edits": [{"field": name, "old": old, "value": value}]})
        assert response.status_code == 200, (name, response.text)
        expected = {**current, **dict.fromkeys(by_column.get(name, (name,)), value)}
        assert response.json()["fields"] == expected, name
        current = expected
    persisted = references_api.get("/api/references/tech-operations", params={"tab": tab}).json()["records"][0]
    assert persisted["fields"] == current


@pytest.mark.parametrize("tab", ["ter", "lug"])
@pytest.mark.parametrize("strip", [None, "3"])
def test_terminal_strip_flag_is_independent_even_without_a_length_column(references_api, tab, strip):
    fields = {"С зачисткой": "FALSE"}
    if strip is not None:
        fields["terStrip"] = strip
    record = _seed_record(references_api, tab=tab, fields=fields)
    response = references_api.patch(f"/api/references/tech-operations/{record['id']}", json={
        "edits": [{"field": "С зачисткой", "old": "FALSE", "value": "TRUE"}],
    })
    assert response.status_code == 200, response.text
    assert response.json()["fields"] == {**record["fields"], "С зачисткой": "TRUE"}


@pytest.mark.parametrize("tab", ["ter", "lug"])
@pytest.mark.parametrize("key,column", [
    ("connType", "Тип разъема"),
    ("artISL", "Артикул (контакта ISL)"),
    ("artSAG", "Артикул (контакт SAG)"),
])
def test_terminal_nonstored_keys_cannot_be_created_by_edits_or_twins(references_api, tab, key, column):
    record = _seed_record(references_api, tab=tab, fields={column: "before"})
    assert key not in record["fields"]
    url = f"/api/references/tech-operations/{record['id']}"
    refused = references_api.patch(url, json={"edits": [{"field": key, "old": "", "value": "after"}]})
    assert refused.status_code == 409
    edited = references_api.patch(url, json={"edits": [{"field": column, "old": "before", "value": "after"}]})
    assert edited.status_code == 200, edited.text
    assert key not in edited.json()["fields"]
    persisted = references_api.get("/api/references/tech-operations", params={"tab": tab}).json()["records"][0]
    assert key not in persisted["fields"]
    assert persisted["fields"][column] == "after"


@pytest.mark.parametrize("tab", ["ter", "lug"])
@pytest.mark.parametrize("key,value", [
    ("awgFrom", "28"), ("awgTo", "20"), ("mm2From", "0,35"), ("mm2To", "1,5"),
    ("terGender", "Male"), ("terArticleBag", "BAG-1"), ("terInsCrimpHeight", "1,2"),
    ("terInsOdFrom", "1"), ("terInsOdTo", "2"), ("terMaterial", "Copper / Tin"),
    ("terMaxCurrent", "5"), ("terDatasheet", "https://example.test/datasheet"),
])
def test_terminal_missing_derived_keys_remain_editable(references_api, tab, key, value):
    record = _seed_record(references_api, tab=tab, fields={"terArticle": "REEL-1"})
    assert key not in record["fields"]
    response = references_api.patch(f"/api/references/tech-operations/{record['id']}", json={
        "edits": [{"field": key, "old": "", "value": value}],
    })
    assert response.status_code == 200, response.text
    assert response.json()["fields"][key] == value


def test_creates_row_needs_a_filled_field_and_rejects_view_only_bases(references_api):
    created = references_api.post("/api/references/tech-operations", json={"tab": "mat", "fields": {"Наименование": " Трубка ", "Группа": " Трубки "}})
    empty = references_api.post("/api/references/tech-operations", json={"tab": "mat", "fields": {"Наименование": "  "}})
    formula = references_api.post("/api/references/tech-operations", json={"tab": "mat", "fields": {"Наименование": "=1+1"}})
    kab = references_api.post("/api/references/tech-operations", json={"tab": "spr_kab", "fields": {"a": "1"}})
    tk = references_api.post("/api/references/tech-operations", json={"tab": "tk_templates", "fields": {"a": "1"}})
    unknown = references_api.post("/api/references/tech-operations", json={"tab": "zzz", "fields": {"a": "1"}})

    assert created.status_code == 201 and created.json()["display_text"] == "Трубка"
    assert empty.status_code == 422 and formula.status_code == 422
    assert kab.status_code == 422 and tk.status_code == 422 and unknown.status_code == 422
    assert len(references_api.get("/api/references/tech-operations", params={"tab": "mat"}).json()["records"]) == 1


def test_erpref_edit_opens_editing_to_any_role(references_api):
    """SUPPLYMAP PortalRef.gs portalSectionEditGuard_(token, 'erpref'): the section decides, not the role (ID-3)."""
    record = _seed_record(references_api)
    actor = Actor(id=UUID("10000000-0000-0000-0000-000000000003"), name="Технолог", department="КБ")
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=actor, email="tech@example.test", roles=frozenset({"engineer"}), permissions={"erpref": "edit"},
    )

    patch = references_api.patch(f"/api/references/tech-operations/{record['id']}", json={"edits": [{"field": "Марка", "old": "МГТФ", "value": "X"}]})
    snapshot = references_api.put("/api/references/tech-operations/snapshot", json={"schema_version": 14, "records": []})

    assert patch.status_code == 200
    assert snapshot.status_code == 403  # whole-base loads stay the administrator's tool


def test_bases_tiles_carry_record_counts(references_api):
    _seed_record(references_api)
    tiles = {item["id"]: item for item in references_api.get("/api/references/bases").json()["bases"]}

    assert tiles["prov"]["count"] == 1 and tiles["op"]["count"] == 0
    assert tiles["prov"]["icon"] and tiles["prov"]["sub"]
    assert tiles["tk_templates"]["count"] is None


def test_editing_needs_erpref_edit(references_api):
    record = _seed_record(references_api)
    actor = Actor(id=UUID("10000000-0000-0000-0000-000000000002"), name="Кладовщик", department="ERP")
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=actor, email="viewer@example.test", roles=frozenset({"receiver"}), permissions={"erpref": "view"},
    )

    patch = references_api.patch(f"/api/references/tech-operations/{record['id']}", json={"edits": [{"field": "Марка", "old": "МГТФ", "value": "X"}]})
    post = references_api.post("/api/references/tech-operations", json={"tab": "mat", "fields": {"a": "1"}})
    read = references_api.get("/api/references/tech-operations", params={"tab": "prov"})

    assert patch.status_code == 403 and post.status_code == 403
    assert read.status_code == 200


def test_sheet_columns_edit_moves_the_schema_value_and_columns_hide_schema_keys(references_api):
    # БД.ОП keeps every sheet column (owner 29.09.2026); editing «Название» also moves opName the generator reads.
    record = _seed_record(references_api, tab="op", fields={
        "opNumber": "CUT", "opName": "Резка", "Номер": "CUT", "Название": "Резка", "Машина": "EW-05F",
    })
    columns = references_api.get("/api/references/tech-operations", params={"tab": "op"}).json()["columns"]
    response = references_api.patch(f"/api/references/tech-operations/{record['id']}", json={
        "edits": [{"field": "Название", "old": "Резка", "value": "Резка провода"}],
    })

    assert columns == ["Номер", "Название", "Машина"]
    assert response.status_code == 200
    assert response.json()["fields"]["opName"] == "Резка провода"
    assert response.json()["display_text"] == "Резка провода | CUT"


def test_created_row_gets_schema_values_from_sheet_columns(references_api):
    _seed_record(references_api, tab="ob", fields={"obType": "Инструмент", "Тип": "Инструмент", "Для базы": "A/Б"})
    response = references_api.post("/api/references/tech-operations", json={
        "tab": "ob", "fields": {"Тип": "Оборудование", "Наменование": "Автомат", "Для базы": "EW-05F/Автомат"},
    })

    assert response.status_code in (200, 201)
    assert response.json()["fields"]["obType"] == "Оборудование"
    assert response.json()["display_text"] == "EW-05F/Автомат"


def test_generator_edit_of_a_terminal_schema_value_is_kept_and_reaches_its_sheet_column(references_api):
    # «Записать в БД» of the generator writes terLPlus / terLMinus (owner 13.10.2026: «после записывания введённое число
    # удаляется»): the record keeps the sheet columns L+ / L-, and the sync from them must not take the new value back.
    record = _seed_record(references_api, tab="ter", fields={
        "Артикул контакта (REEL)": "500798000", "Аппликатор": "S19", "L+": "", "L-": "", "Шаг разьема": "1,25",
        "terArticle": "500798000", "terApplicator": "S19", "terLPlus": "", "terLMinus": "", "terStep": "1,25",
    })
    url = f"/api/references/tech-operations/{record['id']}"

    response = references_api.patch(url, json={"edits": [
        {"field": "terLPlus", "old": "", "value": "5"}, {"field": "terLMinus", "old": "", "value": "3,5"},
    ]})
    again = references_api.get("/api/references/tech-operations", params={"tab": "ter"}).json()["records"][0]["fields"]
    # the next edit of another field (the sheet columns sync again) keeps them too
    later = references_api.patch(url, json={"edits": [{"field": "terApplicator", "old": "S19", "value": "S19/A2"}]})

    assert response.status_code == 200, response.text
    fields = response.json()["fields"]
    assert (fields["terLPlus"], fields["L+"], fields["terLMinus"], fields["L-"]) == ("5", "5", "3,5", "3,5")
    assert (again["terLPlus"], again["terLMinus"]) == ("5", "3,5")
    assert later.status_code == 200
    assert (later.json()["fields"]["terLMinus"], later.json()["fields"]["Аппликатор"]) == ("3,5", "S19/A2")


def test_generator_can_write_a_terminal_schema_value_the_record_never_had(references_api):
    # A БД.ТЕР row added by hand before L− was asked for has no terLMinus at all: «Записать в БД» still writes it.
    record = _seed_record(references_api, tab="ter", fields={"terArticle": "SSHL-002T-P0.2", "terLPlus": "5"})

    response = references_api.patch(f"/api/references/tech-operations/{record['id']}", json={
        "edits": [{"field": "terLMinus", "old": "", "value": "10"}],
    })
    unknown = references_api.patch(f"/api/references/tech-operations/{record['id']}", json={
        "edits": [{"field": "нет такого", "old": "", "value": "1"}],
    })

    assert response.status_code == 200, response.text
    assert response.json()["fields"]["terLMinus"] == "10"
    assert unknown.status_code == 409


# --- БД.ОП «Номер» is the operation code — the key that joins the row to its card template (owner 14.10.2026) ---

def _op(client, number, name="Резка"):
    return client.post("/api/references/tech-operations", json={
        "tab": "op", "fields": {"Номер": number, "Название": name, "Время операции": "3,5"},
    })


def test_operation_profession_and_grade_are_kept_checked_and_exported(references_api):
    # Комплект ТД: «Профессия» / «Разряд» — ключи схемы без колонки листа; правятся, разряд — только 1–6.
    row = _op(references_api, "PRS_TERMINAL_auto", "Опрессовка").json()
    assert "opGrade" not in row["fields"]

    saved = references_api.patch(f"/api/references/tech-operations/{row['id']}", json={"edits": [
        {"field": "opProfession", "old": "", "value": "Монтажник РЭА"}, {"field": "opGrade", "old": "", "value": "4"},
    ]})
    wrong = references_api.patch(f"/api/references/tech-operations/{row['id']}", json={
        "edits": [{"field": "opGrade", "old": "4", "value": "7"}],
    })
    fields = references_api.get("/api/references/import/op/file/fields").json()["fields"]

    assert saved.status_code == 200, saved.text
    assert (saved.json()["fields"]["opProfession"], saved.json()["fields"]["opGrade"]) == ("Монтажник РЭА", "4")
    assert wrong.status_code == 422 and wrong.json()["detail"] == "Разряд — целое число от 1 до 6, а не «7»"
    assert {"opProfession", "opGrade", "Номер"} <= set(fields)
    created = references_api.post("/api/references/tech-operations", json={
        "tab": "op", "fields": {"Номер": "SDR_tin", "Название": "Лужение", "opGrade": "0"},
    })
    assert created.status_code == 422


def test_operation_number_is_unique_on_create_and_rename(references_api):
    first = _op(references_api, "CUT").json()
    second = _op(references_api, "STRIP", "Зачистка").json()

    duplicate = _op(references_api, "CUT", "Ещё резка")
    other_case = _op(references_api, "cut", "Ещё резка")
    rename = references_api.patch(f"/api/references/tech-operations/{second['id']}", json={
        "edits": [{"field": "Номер", "old": "STRIP", "value": "CUT"}],
    })
    rename_key = references_api.patch(f"/api/references/tech-operations/{second['id']}", json={
        "edits": [{"field": "opNumber", "old": "STRIP", "value": "Cut"}],
    })
    own = references_api.patch(f"/api/references/tech-operations/{first['id']}", json={
        "edits": [{"field": "Номер", "old": "CUT", "value": "CUT_WIRE"}],
    })
    name_only = references_api.patch(f"/api/references/tech-operations/{second['id']}", json={
        "edits": [{"field": "Название", "old": "Зачистка", "value": "Зачистка провода"}],
    })

    assert duplicate.status_code == 422
    assert duplicate.json()["detail"] == "Операция с номером «CUT» уже есть — номер операции должен быть уникальным"
    assert other_case.status_code == 422
    assert rename.status_code == 422 and rename.json()["detail"] == duplicate.json()["detail"]
    assert rename_key.status_code == 422
    # no card template for CUT: the number may change; a name edit does not touch the number check
    assert own.status_code == 200 and own.json()["fields"]["opNumber"] == "CUT_WIRE"
    assert name_only.status_code == 200
    numbers = sorted(item["fields"]["opNumber"] for item in references_api.get(
        "/api/references/tech-operations", params={"tab": "op"}).json()["records"])
    assert numbers == ["CUT_WIRE", "STRIP"]


@pytest.fixture()
def references_with_templates_api():
    """«Справочник» on the unit of work that also sees the card template codes (app/workflows/new_operation.py)."""
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    app.state.references_uow_factory = lambda: SqlAlchemyReferencesOperationsUnitOfWork(sessions)
    app.state.techcards_uow_factory = lambda: SqlAlchemyTechcardsUnitOfWork(sessions)
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=UUID("10000000-0000-0000-0000-000000000001"), name="Администратор", department="ERP"),
        email="admin@example.test", roles=frozenset({"admin"}), permissions={"erpref": "edit", "erptctpl": "edit"},
    )
    app.dependency_overrides[shop_now] = lambda: datetime(2026, 10, 14, 10, 0)
    yield TestClient(app)
    app.dependency_overrides.pop(authenticated_principal, None)
    app.dependency_overrides.pop(shop_now, None)
    del app.state.references_uow_factory
    del app.state.techcards_uow_factory
    engine.dispose()


def test_renaming_the_number_of_an_operation_with_a_card_is_refused(references_with_templates_api):
    client = references_with_templates_api
    created = client.post("/api/techcards/operations", json={"code": "NEW_OP", "name": "Новая"})
    assert created.status_code == 201, created.text
    record = created.json()["record"]
    plain = _op(client, "PLAIN").json()
    url = f"/api/references/tech-operations/{record['id']}"

    orphan = client.patch(url, json={"edits": [{"field": "opNumber", "old": "NEW_OP", "value": "NEW_OP_2"}]})
    cleared = client.patch(url, json={"edits": [{"field": "opNumber", "old": "NEW_OP", "value": ""}]})
    taken = client.patch(f"/api/references/tech-operations/{plain['id']}", json={
        "edits": [{"field": "Номер", "old": "PLAIN", "value": "NEW_OP"}],
    })
    free = client.patch(f"/api/references/tech-operations/{plain['id']}", json={
        "edits": [{"field": "Номер", "old": "PLAIN", "value": "PLAIN_2"}],
    })
    renamed = client.patch(url, json={"edits": [{"field": "opName", "old": "Новая", "value": "Новая операция"}]})

    assert orphan.status_code == 422
    assert orphan.json()["detail"] == (
        "Номер «NEW_OP» не меняется: по нему к строке привязана карточка операции, она осталась бы без строки. "
        "Нужна другая операция — добавьте новую"
    )
    assert cleared.status_code == 422
    assert taken.status_code == 422 and "уже есть" in taken.json()["detail"]
    assert free.status_code == 200
    assert renamed.status_code == 200 and renamed.json()["fields"]["opNumber"] == "NEW_OP"
