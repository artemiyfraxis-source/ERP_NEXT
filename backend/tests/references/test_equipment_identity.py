"""Equipment linked by id (owner 05.11.2026: «связка должна быть не через название, а через идентификатор»): unit and
operation ids survive mirror loads, snapshots, imports and the xlsx round trip; БД.ОП cells link to the model, a
rename rewrites their text; a linked unit is never deleted; ambiguous text is not guessed and is in the report;
supporting equipment (compressor, chiller) is no machine of an operation."""

from datetime import datetime
from uuid import UUID

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.references.application import delete_record
from app.modules.references.equipment_identity import LinkedEquipmentError
from app.modules.references.equipment_links_report import format_report
from app.modules.references.infrastructure import (
    EquipmentModelRow, EquipmentOperationLinkRow, EquipmentUnitLinkRow, SqlAlchemyReferencesUnitOfWork,
    TechOperationRecordRow, EquipmentRecordRow,
)
from app.modules.references.load_mirror import ACTOR, default_source, load_mirror
from app.shared import bulk_import
from app.shared.bulk_import import ImportRateLimiter
from app.shared.persistence import create_schema
from tests.references.test_api import references_api  # noqa: F401  (fixture)
from tests.references.test_roundtrip import _download, _edited, _upload

BASE = "/api/references/tech-operations"
NOW = datetime(2026, 11, 5, 12, 0)


@pytest.fixture(autouse=True)
def fresh_limiter(monkeypatch):
    monkeypatch.setattr(bulk_import, "RATE_LIMITER", ImportRateLimiter())


def _unit(inv, name, article, *, kind="Оборудование", maker="", tool=""):
    fields = {"Тип": kind, "Инв. номер": inv, "Наменование": name, "Артикул": article, "Производитель": maker,
              "Для базы": f"{article}/{name}", "Для инструмента": tool, "Расположение": ""}
    return {"tab": "ob", "display_text": f"{article}/{name}", "source_sheet": "БД.ОБ", "sort_key": inv, "fields": fields}


def _operation(code, machine="", tool=""):
    fields = {"Номер": code, "Название": f"Операция {code}", "opNumber": code, "opName": f"Операция {code}",
              "Машина": machine, "Инструмент": tool}
    return {"tab": "op", "display_text": f"Операция {code} | {code}", "source_sheet": "БД.ОП", "sort_key": code,
            "fields": fields}


UNITS = [
    _unit("ОБ.070.1", "Станция паяльная", "8620DX"),
    _unit("ОБ.070.2", "Станция паяльная", "8620DX"),
    _unit("ОБ.044", "Блок питания", "APS"),
    _unit("ОБ.050", "Сушилка", "", maker="Creality"),
    _unit("ОБ.051", "Сушилка", "", maker="Элбэт"),
    _unit("ОБ.060", "Компрессор поршневой", "K1"),
    _unit("ОСН.001", "Матрица", "M-1", kind="Матрицы", tool="ОБ.044"),
]
OPERATIONS = [
    _operation("SOLDER", "8620DX/Станция паяльная"),
    _operation("POWER", "APS / блок питания; ОБ.070.2"),
    _operation("DRY", "/Сушилка"),  # two models (two makers): ambiguous
    _operation("AIR", "Пневмостанок"),  # nothing
]


def _snapshot(client, units=UNITS, operations=OPERATIONS):
    response = client.put(f"{BASE}/snapshot", json={"schema_version": 14, "records": [*units, *operations]})
    assert response.status_code == 200, response.text


def _rows(client, tab):
    return {item["fields"].get("Инв. номер") or item["fields"]["opNumber"]: item
            for item in client.get(BASE, params={"tab": tab, "limit": 5000, "family": tab == "ob"}).json()["records"]}


def _links(client):
    ops = _rows(client, "op")
    return {code: [(link["column"], link["position"], link["model_id"]) for link in item["equipment_links"]]
            for code, item in ops.items()}


def _sessions():
    return app.state.references_uow_factory().session_factory


def test_snapshot_twice_keeps_ids_models_and_links(references_api):
    _snapshot(references_api)
    units, ops, links = _rows(references_api, "ob"), _rows(references_api, "op"), _links(references_api)
    _snapshot(references_api)

    assert {key: item["id"] for key, item in _rows(references_api, "ob").items()} == {key: item["id"] for key, item in units.items()}
    assert {key: item["id"] for key, item in _rows(references_api, "op").items()} == {key: item["id"] for key, item in ops.items()}
    assert _links(references_api) == links
    station = units["ОБ.070.1"]["equipment_model_id"]
    assert units["ОБ.070.2"]["equipment_model_id"] == station != units["ОБ.044"]["equipment_model_id"]
    assert units["ОБ.050"]["equipment_model_id"] != units["ОБ.051"]["equipment_model_id"]  # makers differ
    assert links["SOLDER"] == [("Машина", 0, station)]
    # «APS / блок питания» — the text of the model (case, spaces around «/»); «ОБ.070.2» — a unit's inventory number
    assert links["POWER"] == [("Машина", 0, units["ОБ.044"]["equipment_model_id"]), ("Машина", 1, station)]
    assert links["DRY"] == [] and links["AIR"] == []
    assert units["ОСН.001"]["tool_unit_id"] == units["ОБ.044"]["id"]
    assert units["ОБ.060"]["equipment_role"] == "supporting" and units["ОБ.044"]["equipment_role"] == "operational"


def test_saving_legacy_applicator_uses_code_without_changing_unit_model_or_links(references_api):
    applicator = _unit("ОБ.106", "Аппликатор", "A", kind="Аппликаторы")
    applicator["fields"]["Код в базе терминалов"] = "M10"
    matrix = _unit("ОСН.001", "Матрица", "M", kind="Матрицы", tool="ОБ.106")
    _snapshot(references_api, [applicator, matrix], [_operation("PRESS", "ОБ.106")])
    before = _rows(references_api, "ob")
    links = _links(references_api)
    edited = references_api.patch(f"{BASE}/{before['ОБ.106']['id']}", json={"edits": [
        {"field": "Код в базе терминалов", "old": "M10", "value": "M11"}]})
    assert edited.status_code == 200, edited.text
    after = _rows(references_api, "ob")
    assert after["M11"]["id"] == before["ОБ.106"]["id"]
    assert after["M11"]["equipment_model_id"] == before["ОБ.106"]["equipment_model_id"]
    assert after["ОСН.001"]["tool_unit_id"] == after["M11"]["id"]
    assert after["ОСН.001"]["fields"]["Для инструмента"] == "M11"
    assert _links(references_api) == links


def test_ambiguous_and_unmatched_cells_are_not_guessed_and_are_in_the_report(references_api):
    _snapshot(references_api)
    report = references_api.get("/api/references/equipment-links/report").json()

    unresolved = {(item["number"], item["text"]): item for item in report["operations"]}
    assert set(unresolved) == {("DRY", "/Сушилка"), ("AIR", "Пневмостанок")}
    assert unresolved[("DRY", "/Сушилка")]["reason"] == "ambiguous"
    assert len(unresolved[("DRY", "/Сушилка")]["candidates"]) == 2
    assert unresolved[("AIR", "Пневмостанок")]["reason"] == "unmatched"
    assert report["counts"]["operation_links"] == 3 and report["counts"]["tools_unresolved"] == 0
    text = format_report(report)
    assert "DRY · Машина: «/Сушилка» — несколько моделей" in text and "AIR · Машина" in text


def test_a_renamed_unit_keeps_its_links_and_the_operation_text_follows_once_every_unit_is_renamed(references_api):
    _snapshot(references_api)
    units = _rows(references_api, "ob")
    station = units["ОБ.070.1"]["equipment_model_id"]

    def rename(inv):
        unit = _rows(references_api, "ob")[inv]
        response = references_api.patch(f"{BASE}/{unit['id']}", json={"edits": [
            {"field": "Наменование", "old": "Станция паяльная", "value": "Паяльная станция"}]})
        assert response.status_code == 200, response.text

    rename("ОБ.070.1")  # the screen renames a model unit by unit: the old text still names the other unit
    assert _rows(references_api, "op")["SOLDER"]["fields"]["Машина"] == "8620DX/Станция паяльная"
    rename("ОБ.070.2")

    after = _rows(references_api, "ob")
    assert after["ОБ.070.1"]["id"] == units["ОБ.070.1"]["id"] and after["ОБ.070.1"]["equipment_model_id"] == station
    operation = _rows(references_api, "op")["SOLDER"]
    assert operation["fields"]["Машина"] == "8620DX/Паяльная станция"
    assert _links(references_api)["SOLDER"] == [("Машина", 0, station)]
    model = next(item for item in references_api.get("/api/references/equipment-models").json()["models"]
                 if item["id"] == station)
    assert model["name"] == "Паяльная станция" and model["operations"] == 2  # SOLDER, POWER
    # the inventory-number piece of POWER still names the unit: it stays as written
    assert _rows(references_api, "op")["POWER"]["fields"]["Машина"] == "APS / блок питания; ОБ.070.2"


def test_an_edited_cell_relinks_or_loses_its_link(references_api):
    _snapshot(references_api)
    units, operation = _rows(references_api, "ob"), _rows(references_api, "op")["SOLDER"]

    def edit(old, value):
        return references_api.patch(f"{BASE}/{operation['id']}", json={"edits": [
            {"field": "Машина", "old": old, "value": value}]})

    assert edit("8620DX/Станция паяльная", "APS/Блок питания").status_code == 200
    assert _links(references_api)["SOLDER"] == [("Машина", 0, units["ОБ.044"]["equipment_model_id"])]
    assert edit("APS/Блок питания", "Неизвестный станок").status_code == 200
    assert _links(references_api)["SOLDER"] == []
    refused = edit("Неизвестный станок", "K1/Компрессор поршневой")
    assert refused.status_code == 422 and "обеспечивающее" in refused.json()["detail"]


def test_a_linked_unit_is_never_deleted_and_a_reload_that_would_delete_it_is_refused(references_api):
    _snapshot(references_api)
    units = _rows(references_api, "ob")
    sessions = _sessions()

    with pytest.raises(LinkedEquipmentError, match="ОБ.044.*Для инструмента"):  # the matrix's tool
        delete_record(UUID(units["ОБ.044"]["id"]), ACTOR, NOW, SqlAlchemyReferencesUnitOfWork(sessions))
    with pytest.raises(LinkedEquipmentError, match="последняя единица модели"):  # SOLDER links to its model
        uow = SqlAlchemyReferencesUnitOfWork(sessions)
        with uow:
            uow.tech_operations.delete(UUID(units["ОБ.070.1"]["id"]))
            uow.tech_operations.delete(UUID(units["ОБ.070.2"]["id"]))
    delete_record(UUID(units["ОБ.070.1"]["id"]), ACTOR, NOW, SqlAlchemyReferencesUnitOfWork(sessions))  # one of two

    without_tool = [item for item in UNITS if item["fields"]["Инв. номер"] != "ОБ.044"]
    response = references_api.put(f"{BASE}/snapshot", json={"schema_version": 14, "records": [*without_tool, *OPERATIONS]})
    assert response.status_code == 422 and "ОБ.044" in response.json()["detail"]
    assert _rows(references_api, "ob")["ОБ.044"]["id"] == units["ОБ.044"]["id"]


def test_import_rows_and_the_xlsx_round_trip_keep_ids_and_links(references_api):
    _snapshot(references_api)
    units, links = _rows(references_api, "ob"), _links(references_api)

    imported = references_api.post("/api/references/import/ob?dry_run=0", json={"rows": [
        {"fields": {"unitId": units["ОБ.044"]["id"], "Расположение": "ЦАР"}},
        {"fields": {"baseValue": "N9/Новый станок", "Тип": "Оборудование", "Наменование": "Новый станок",
                    "Артикул": "N9", "Инв. номер": "ОБ.099"}},
    ]})
    assert imported.status_code == 200, imported.text
    after = _rows(references_api, "ob")
    assert after["ОБ.044"]["id"] == units["ОБ.044"]["id"] and after["ОБ.044"]["fields"]["Расположение"] == "ЦАР"
    assert after["ОБ.099"]["equipment_model_id"] not in {item["equipment_model_id"] for item in units.values()}

    content = _download(references_api, "ob")

    def edit(rows):
        header = rows[0]
        place = header.index(next(title for title in header if title == "Расположение"))
        for row in rows[1:]:
            row[place] = "ЖУК"
    assert _upload(references_api, _edited(content, edit), dry_run=0, table="ob").status_code == 200
    final = _rows(references_api, "ob")
    assert {key: item["id"] for key, item in final.items()} == {key: item["id"] for key, item in after.items()}
    assert {item["fields"]["Расположение"] for item in final.values() if item["tab"] == "ob"} == {"ЖУК"}
    assert final["ОСН.001"]["fields"]["Расположение"] == ""  # separate catalog export
    assert _links(references_api) == links


def test_bulk_import_numbering_dry_run_apply_and_refusals(references_api):
    ordinary = _unit("ОБ.009", "Станок", "P")
    ordinary["fields"]["Код в базе терминалов"] = ""  # the existing БД.ОБ import column
    _snapshot(references_api, [ordinary,
        _unit("СИ.004", "Микрометр", "MIC", kind="Средства измерений")], [])
    before = _rows(references_api, "ob")
    rows = [
        {"baseValue": "APP/Аппликатор", "Тип": "Аппликаторы", "Код в базе терминалов": "M10"},
        {"baseValue": "SI/Измеритель", "Тип": "Средства измерений", "Инв. номер": "ОБ.107"},
        {"baseValue": "SI2/Измеритель", "obType": "Средства измерений", "Инв. номер": "СИ.005"},
        {"baseValue": "NEW/Станок", "Тип": "Оборудование", "Инв. номер": "ОБ.108"},
        {"baseValue": "EMPTY/Аппликатор", "Тип": "Аппликаторы", "Инв. номер": "ОБ.110"},
        {"baseValue": "BAD/Аппликатор", "Тип": "Аппликаторы", "Код в базе терминалов": "X1"},
        {"baseValue": "NO-ID/Инструмент", "Тип": "Инструмент"},
        {"unitId": "00000000-0000-0000-0000-000000000001", "Тип": "Инструмент"},
        {"baseValue": "LAST/Станок", "Тип": "Оборудование", "Инв. номер": "ОБ.109"},
    ]
    reports = []
    for dry_run in (1, 0):
        response = references_api.post(f"/api/references/import/ob?dry_run={dry_run}", json={"rows": [{"fields": row} for row in rows]})
        assert response.status_code == 200, response.text
        reports.append(response.json())
        assert len(reports[-1]["created"]) == 3 and len(reports[-1]["refused"]) == 6
        assert "Укажите код аппликатора" in str(reports[-1]["refused"])
        if dry_run:
            assert _rows(references_api, "ob") == before
    assert reports[0]["created"] == reports[1]["created"] and reports[0]["refused"] == reports[1]["refused"]
    after = _rows(references_api, "ob")
    assert set(after) == {"ОБ.009", "M10", "ОБ.108", "ОБ.109"}
    assert after["M10"]["fields"]["Код в базе терминалов"] == "M10"
    found = references_api.get(BASE, params={"tab": "ob", "family": True, "query": "M10"}).json()["records"]
    assert any(item["id"] == after["M10"]["id"] for item in found)
    repeated = references_api.post("/api/references/import/ob?dry_run=0", json={"rows": [{"fields": row} for row in rows]})
    assert repeated.status_code == 200, repeated.text
    assert _rows(references_api, "ob") == after


def test_bulk_applicator_edit_preserves_links_and_refuses_invalid_updates(references_api):
    applicator = _unit("M10", "Аппликатор", "APP", kind="Аппликаторы")
    applicator["fields"]["Код в базе терминалов"] = "M10"
    _snapshot(references_api, [applicator, _unit("ОСН.001", "Матрица", "MAT", kind="Матрицы", tool="M10")],
        [_operation("PRESS", "M10")])
    before, links = _rows(references_api, "ob"), _links(references_api)
    response = references_api.post("/api/references/import/ob?dry_run=0", json={"rows": [{"fields": {
        "unitId": before["M10"]["id"], "Код в базе терминалов": "S3"}}]})
    assert response.status_code == 200, response.text
    assert not response.json()["refused"] and len(response.json()["updated"]) == 1, response.text
    after = _rows(references_api, "ob")
    assert after["S3"]["id"] == before["M10"]["id"]
    assert after["S3"]["equipment_model_id"] == before["M10"]["equipment_model_id"]
    assert after["ОСН.001"]["tool_unit_id"] == after["S3"]["id"]
    assert after["ОСН.001"]["fields"]["Для инструмента"] == "S3"
    assert _links(references_api) == links
    for code in ("", "X1"):
        refused = references_api.post("/api/references/import/ob?dry_run=0", json={"rows": [{"fields": {
            "unitId": before["M10"]["id"], "Код в базе терминалов": code}}]})
        assert refused.status_code == 200, refused.text
        assert len(refused.json()["refused"]) == 1
        assert _rows(references_api, "ob") == after


def test_another_unit_joins_the_model_and_supporting_equipment_serves_units(references_api):
    _snapshot(references_api)
    units = _rows(references_api, "ob")
    copy = references_api.post(f"{BASE}/{units['ОБ.044']['id']}/duplicate").json()
    assert copy["equipment_model_id"] == units["ОБ.044"]["equipment_model_id"]

    compressor, station = units["ОБ.060"], units["ОБ.070.1"]
    served = references_api.put(f"{BASE}/{compressor['id']}/serves", json={"unit_ids": [station["id"]]})
    assert served.status_code == 200 and served.json()["serves_unit_ids"] == [station["id"]]
    assert _rows(references_api, "ob")["ОБ.060"]["serves_unit_ids"] == [station["id"]]
    not_supporting = references_api.put(f"{BASE}/{station['id']}/serves", json={"unit_ids": [compressor["id"]]})
    assert not_supporting.status_code == 422
    sessions = _sessions()
    with pytest.raises(LinkedEquipmentError, match="Обслуживает"):
        delete_record(UUID(station["id"]), ACTOR, NOW, SqlAlchemyReferencesUnitOfWork(sessions))

    role = references_api.put(f"/api/references/equipment-models/{station['equipment_model_id']}/role",
                              json={"role": "supporting"})
    assert role.status_code == 422  # SOLDER runs on it
    confirmed = references_api.put(f"/api/references/equipment-models/{units['ОБ.044']['equipment_model_id']}/role",
                                   json={"role": "operational"}).json()
    assert confirmed["role_confirmed"] is True
    moved = references_api.put(f"{BASE}/{units['ОБ.070.2']['id']}/equipment-model", json={"model_id": None})
    assert moved.status_code == 200 and moved.json()["equipment_model_id"] != station["equipment_model_id"]


def _mirror_state(sessions):
    with sessions() as session:
        ids = {(row.tab, row.mirror_key): row.id for row in session.scalars(
            select(TechOperationRecordRow).where(TechOperationRecordRow.tab == "op"))}
        ids.update({("ob", row.mirror_key): row.id for row in session.scalars(select(EquipmentRecordRow))})
        links = {(link.operation_id, link.op_column, link.position, link.model_id)
                 for link in session.scalars(select(EquipmentOperationLinkRow))}
        models = {row.id for row in session.scalars(select(EquipmentModelRow))}
        tools = {(link.unit_id, link.target_id) for link in session.scalars(select(EquipmentUnitLinkRow))}
    return ids, links, models, tools


def test_two_mirror_loads_in_a_row_keep_every_id_and_link():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    try:
        load_mirror(default_source(), SqlAlchemyReferencesUnitOfWork(sessions), dry_run=False, now=NOW)
        first = _mirror_state(sessions)
        load_mirror(default_source(), SqlAlchemyReferencesUnitOfWork(sessions), dry_run=False, now=NOW)
        second = _mirror_state(sessions)
    finally:
        engine.dispose()
    ids, links, models, _tools = first
    assert len([key for key in ids if key[0] == "ob"]) == 184 and len(models) == 140
    # every «Машина» of the mirror names exactly one model; 78th — SDR_2RM on T21(R), soldering like SDR_GX16 (17.12.2026);
    # 79th and 80th — CUT_CABLE+1strip / +2strip on BZW-50X, cutting like CUT_COAX (22.12.2026)
    assert len(links) == 80
    assert second == first


def test_explicit_supporting_type_makes_a_new_model_supporting():
    from app.modules.references.equipment_identity import OPERATIONAL, SUPPORTING, role_of

    assert role_of("Насос вакуумный", "Обеспечивающее оборудование") == SUPPORTING
    assert role_of("Насос вакуумный", "Оборудование") == OPERATIONAL
    assert role_of("Компрессор воздушный", "Оборудование") == SUPPORTING


def test_setup_by_is_the_operator_by_default_changes_by_edit_right_and_is_journaled(references_api):
    """«Кто налаживает» (owner 20.11.2026, migration 0213): «Сам оператор» for every machine until set; a change is
    journaled with the Russian label, a repeat writes nothing, a СИ / a die has no such setting, a viewer cannot change it."""
    from app.shared.http_auth import Principal, authenticated_principal
    from app.shared.persistence import AuditEventRow
    from tests.factories import Actor

    _snapshot(references_api)
    units = _rows(references_api, "ob")
    station, die = units["ОБ.070.1"]["id"], units["ОСН.001"]["id"]
    assert references_api.get("/api/references/equipment-setup-by").json() == {"technician_ids": []}

    changed = references_api.put(f"/api/references/equipment/{station}/setup-by", json={"setup_by": "technician"})
    assert changed.status_code == 200 and changed.json() == {"id": station, "setup_by": "technician"}
    assert references_api.put(f"/api/references/equipment/{station}/setup-by", json={"setup_by": "technician"}).status_code == 200
    assert references_api.get("/api/references/equipment-setup-by").json() == {"technician_ids": [station]}
    _snapshot(references_api)  # a reload of БД.ОБ keeps the setting with the unit id
    assert references_api.get("/api/references/equipment-setup-by").json() == {"technician_ids": [station]}
    assert references_api.put(f"/api/references/equipment/{station}/setup-by", json={"setup_by": "operator"}).status_code == 200
    assert references_api.get("/api/references/equipment-setup-by").json() == {"technician_ids": []}
    with _sessions()() as session:
        events = session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == "references.equipment_setup_by")
                                 .order_by(AuditEventRow.details["setup_by"].as_string())).all()
        assert [(event.details["inventory"], event.details["setup_by"]) for event in events] == [
            ("ОБ.070.1", "Наладчик"), ("ОБ.070.1", "Сам оператор")]

    assert references_api.put(f"/api/references/equipment/{station}/setup-by", json={"setup_by": "Наладчик"}).status_code == 422
    assert references_api.put(f"/api/references/equipment/{die}/setup-by", json={"setup_by": "technician"}).status_code == 404
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=UUID("10000000-0000-0000-0000-000000000002"), name="Сотрудник", department="Производство"),
        email="staff@example.test", roles=frozenset({"staff"}), permissions={"erpref": "view"})
    assert references_api.get("/api/references/equipment-setup-by").status_code == 200
    assert references_api.put(f"/api/references/equipment/{station}/setup-by", json={"setup_by": "technician"}).status_code == 403


def test_screen_group_is_set_per_model_listed_carried_by_the_rows_and_journaled(references_api):
    """«Группа на экране» (owner 21.11.2026, migration 0216): a code of the nine groups or null (keyword rule) per model;
    every unit row of the model carries it, a unit moved to a model of its own keeps it; a change is journaled, a repeat
    writes nothing, an unknown code is 422, a viewer cannot change it."""
    from app.modules.references.domain import SCREEN_GROUPS
    from app.shared.http_auth import Principal, authenticated_principal
    from app.shared.persistence import AuditEventRow
    from tests.factories import Actor

    _snapshot(references_api)
    units = _rows(references_api, "ob")
    station = units["ОБ.070.1"]["equipment_model_id"]
    assert units["ОБ.070.1"]["equipment_screen_group"] is None
    listed = references_api.get("/api/references/equipment-models").json()
    assert listed["screen_groups"] == [{"code": code, "label": label} for code, label in SCREEN_GROUPS.items()]
    assert [item["label"] for item in listed["screen_groups"]] == [
        "Резка", "Резка и опрессовка", "Зачистка", "Опрессовка", "Пайка и усадка", "Маркировка", "Анализаторы цепей",
        "Принтеры и МФУ", "Прочее"]
    assert {item["id"]: item["screen_group"] for item in listed["models"]}[station] is None

    url = f"/api/references/equipment-models/{station}/screen-group"
    changed = references_api.put(url, json={"group": "solder"})
    assert changed.status_code == 200, changed.text
    assert (changed.json()["id"], changed.json()["screen_group"]) == (station, "solder")
    assert references_api.put(url, json={"group": "solder"}).status_code == 200  # a repeat writes nothing
    units = _rows(references_api, "ob")
    assert units["ОБ.070.1"]["equipment_screen_group"] == units["ОБ.070.2"]["equipment_screen_group"] == "solder"
    assert {item["id"]: item["screen_group"] for item in references_api.get(
        "/api/references/equipment-models").json()["models"]}[station] == "solder"
    _snapshot(references_api)  # a reload of БД.ОБ keeps the model and its group
    assert _rows(references_api, "ob")["ОБ.070.1"]["equipment_screen_group"] == "solder"
    moved = references_api.put(f"{BASE}/{units['ОБ.070.2']['id']}/equipment-model", json={"model_id": None})
    assert moved.status_code == 200
    assert _rows(references_api, "ob")["ОБ.070.2"]["equipment_screen_group"] == "solder"
    assert references_api.put(url, json={"group": None}).json()["screen_group"] is None
    with _sessions()() as session:
        events = session.scalars(select(AuditEventRow).where(
            AuditEventRow.event_type == "references.equipment_screen_group_set")).all()
        assert sorted((event.details["screen_group"] or "", event.details["label"]) for event in events) == [
            ("", "авто"), ("solder", "Пайка и усадка")]
        assert all(event.details["model_id"] == station for event in events)

    for bad in ("xxx", "Резка", ""):
        refused = references_api.put(url, json={"group": bad})
        assert refused.status_code == 422 and "«Группа на экране»: одна из Резка" in str(refused.json()["detail"])
    assert references_api.put("/api/references/equipment-models/00000000-0000-0000-0000-0000000000ff/screen-group",
                              json={"group": "cut"}).status_code == 404
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=UUID("10000000-0000-0000-0000-000000000002"), name="Сотрудник", department="Производство"),
        email="staff@example.test", roles=frozenset({"staff"}), permissions={"erpref": "view"})
    assert references_api.put(url, json={"group": "cut"}).status_code == 403


def test_a_previous_instrument_number_resolves_while_no_live_number_is_spelled_the_same():
    """0241: ячейка операции, которая называет «СИ.035» только номером, находит запись, ставшую «ВО.001»; живой номер
    важнее прежнего."""
    from types import SimpleNamespace
    from uuid import uuid4
    from app.modules.references.equipment_identity import _State

    model, other = uuid4(), uuid4()
    renamed = SimpleNamespace(id=uuid4(), tab="ob_measuring", equipment_model_id=model, display_text="Переход",
                              fields={"Инв. номер": "ВО.001"})
    live = SimpleNamespace(id=uuid4(), tab="ob_measuring", equipment_model_id=other, display_text="Нагрузка",
                           fields={"Инв. номер": "СИ.036"})
    state = _State([renamed, live], {}, aliases={renamed.id: ["СИ.035", "СИ.036"]})
    state.index()
    assert state.candidates("ВО.001") == {model} and state.candidates(" си.035 ") == {model}
    assert state.candidates("СИ.036") == {other}  # прежний номер не перекрывает живой
    without_history = _State([renamed], {})
    without_history.index()
    assert without_history.candidates("СИ.035") == set()
