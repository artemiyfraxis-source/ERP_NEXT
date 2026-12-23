from datetime import datetime
import base64
import json
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
from app.modules.references.application import SaveGaugeCommand, save_gauge
from app.modules.references.infrastructure import SqlAlchemyReferencesUnitOfWork
from app.shared.clock import moscow_now
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.identity import Actor
from app.shared.persistence import create_schema
from tests.techcards.library import load_library


NOW = datetime(2026, 9, 23, 12, 0)


def _template(source_id: str, code: str) -> dict:
    rows = [[f"{code} | Операция"]] + [[] for _ in range(11)]
    rows[8] = ["Инструмент", "1", "Инструмент", "", "", "", "ОБ.001"]
    rows[10] = ["Операция", "1", "Выполнить операцию", "", "", "", "КД"]
    return {"id": source_id, "title": rows[0][0], "category": "Сборка", "rows": rows}


@pytest.fixture()
def operation_library_api():
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    app.state.techcards_uow_factory = lambda: SqlAlchemyTechcardsUnitOfWork(sessions)
    app.state.references_uow_factory = lambda: SqlAlchemyReferencesUnitOfWork(sessions)
    actor = Actor(
        id=UUID("30000000-0000-0000-0000-000000000009"),
        name="Администратор",
        department="ERP",
    )
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=actor,
        email="admin@example.test",
        roles=frozenset({"admin"}),
        permissions={"techcards": "edit", "erptctpl": "edit", "tcgen": "edit", "erpref": "edit"},
    )
    app.dependency_overrides[moscow_now] = lambda: NOW
    yield TestClient(app)
    app.dependency_overrides.pop(authenticated_principal, None)
    app.dependency_overrides.pop(moscow_now, None)
    del app.state.techcards_uow_factory
    del app.state.references_uow_factory
    engine.dispose()


def put_card(client, path: str, body: dict):
    """PUT of the card edit form: it sends the version of the card it was opened on (read just before)."""
    current = client.get(path)
    version = current.json().get("version", "-") if current.status_code == 200 else "-"
    return client.put(path, json={**body, "base_version": version})


def test_lists_and_reads_lossless_operation_cards(operation_library_api):
    load_library(app.state.techcards_uow_factory, [_template("cut-wire", "CUT_WIRE")])
    listed = operation_library_api.get("/api/techcards/templates")
    detail = operation_library_api.get("/api/techcards/templates/cut-wire")

    assert list(listed.json()) == ["items"]
    assert listed.json()["items"][0]["code"] == "CUT_WIRE"
    assert detail.json()["document"]["steps"][0]["text"] == "Выполнить операцию"
    assert detail.json()["raw_rows"][8][2] == "Инструмент"


def test_template_images_round_trip_to_the_detail(operation_library_api):
    template = _template("cut-wire", "CUT_WIRE")
    template["images"] = [{"row": 0, "col": 1, "driveFileId": "1AbCdEf", "width": 100, "height": 50}]
    load_library(app.state.techcards_uow_factory, [template])
    detail = operation_library_api.get("/api/techcards/templates/cut-wire")

    assert detail.json()["document"]["images"] == [
        {"row": 0, "col": 1, "drive_file_id": "1AbCdEf", "width": 100, "height": 50},
    ]


def test_engineer_imports_grapher_snapshot_without_mutating_card(operation_library_api):
    snapshot = {
        "project": {"designation": "708К.2", "name": "Контроллер"},
        "harnesses": [{
            "designation": "КБ1", "quantity": 2,
            "design": {"schemaVersion": 1, "content": {
                "connectors": [], "cables": [], "diffPairs": [],
                "wires": [{
                    "id": "w1", "lengthMm": 125,
                    "materialBinding": {"displayName": "ПВАМ 0,35"},
                }],
            }},
        }],
    }
    encoded = base64.b64encode(json.dumps(snapshot).encode()).decode()
    response = operation_library_api.post("/api/techcards/grapher/import", json={
        "filename": "snapshot.json", "content_base64": encoded, "components": [],
    })
    assert response.status_code == 200, response.text
    assert response.json()["harnesses"][0]["groups"][0]["material"] == "ПВАМ 0,35"


def test_grapher_import_checks_the_drawing_against_sheet_rows(operation_library_api):
    from . import grapher_fixture as fx

    encoded = base64.b64encode(json.dumps(fx.snapshot(), ensure_ascii=False).encode()).decode()
    response = operation_library_api.post("/api/techcards/grapher/import", json={
        "filename": "snapshot.json", "content_base64": encoded, "components": [], "sheet": fx.SHEET,
    })
    assert response.status_code == 200, response.text
    harness = response.json()["harnesses"][0]
    assert "Терминал SHF-001T-0.8BS: в чертеже 6 шт, в листе 4" in harness["sheet_warnings"]
    by_sheet = {item["sheet_id"]: item for item in harness["sheet_match"] if item["sheet_id"]}
    assert by_sheet["s-x2"]["matched_by"] == "kd" and by_sheet["s-tut"]["quantity"] == 0.08
    assert harness["wires"][0]["cut_mm"] == 312


def test_auto_builds_a_persistent_project_etk_from_the_library(operation_library_api):
    load_library(app.state.techcards_uow_factory, [_template("one", "OP_ONE")])
    created = operation_library_api.post(
        "/api/techcards/projects",
        json={"project": "P-200", "item_index": "КБ1", "product_name": "Жгут"},
    ).json()

    built = operation_library_api.post(
        f"/api/techcards/projects/{created['id']}/build",
        json={
            "version": created["version"],
            "config": {
                "projectNo": "P-200",
                "assemblyIndex": "КБ1",
                "assemblyName": "Жгут",
                "partQty": 10,
                "ops": [{
                    "type": "heatTut", "templateId": "one", "opNum": "OP_ONE",
                    "tPrep": "60", "tOp": "15", "tMachine": "10", "tutCount": 1,
                }],
            },
        },
    )

    assert built.status_code == 200
    document = built.json()["document"]
    assert document["operations"][0]["code"] == "OP_ONE"
    assert document["operations"][0]["card"]["steps"][0]["text"] == "Выполнить операцию"
    assert document["operations"][0]["time"][0]["norm"] == "2,5"
    assert "operation_library_commit" not in document["source"]


def test_auto_build_enriches_crimp_from_current_reference_snapshot(operation_library_api):
    load_library(app.state.techcards_uow_factory, [_template("prs", "PRS_TERMINAL_auto")])
    snapshot = operation_library_api.put("/api/references/tech-operations/snapshot", json={
        "schema_version": 14,
        "source_updated_at": "2026-09-23T08:00:00+03:00",
        "records": [{
            "tab": "ter", "display_text": "Molex 39000079", "source_sheet": "БД.ТЕР",
            "fields": {
                "terArticle": "39000079", "terApplicator": "S10/M10/M19",
                "terCrimpHeight": "1,14 - 1,24", "terPullForceMin": "156",
                "terPullForceMax": "156", "awgFrom": "16", "awgTo": "16",
                "mm2From": "1,5", "mm2To": "1,5",
            },
        }],
    })
    created = operation_library_api.post(
        "/api/techcards/projects",
        json={"project": "P-201", "item_index": "КБ1", "product_name": "Жгут"},
    ).json()
    built = operation_library_api.post(
        f"/api/techcards/projects/{created['id']}/build",
        json={"version": created["version"], "config": {
            "assemblyName": "Жгут", "partQty": 1,
            "ops": [{
                "type": "prsTerm", "templateId": "prs", "opNum": "PRS_TERMINAL_auto",
                "side": "A", "ep": {"termArt": "Molex 39000079"},
                "wires": [{"name": "ПВАМ 1,5", "art": "ПВАМ 1,5", "qty": 1}],
            }],
        }},
    )

    assert snapshot.status_code == 200
    assert built.status_code == 200
    document = built.json()["document"]
    assert document["operations"][0]["fields"]["applicator"] == "S10/M10/M19"
    assert document["operations"][0]["fields"]["crimpHeight"] == "1,14 - 1,24"
    assert document["source"]["technology_snapshot"]["schema_version"] == 14
    assert document["source"]["technology_snapshot"]["source_updated_at"].startswith("2026-09-23")


def test_auto_build_uses_workshop_gost_awg_map_from_references(operation_library_api):
    load_library(app.state.techcards_uow_factory, [_template("prs", "PRS_TERMINAL_auto")])
    operation_library_api.put("/api/references/tech-operations/snapshot", json={
        "schema_version": 14,
        "records": [{
            "tab": "ter", "display_text": "TEST-22", "source_sheet": "БД.ТЕР",
            "fields": {
                "terArticle": "TEST-22", "terCrimpHeight": "0,84 - 0,89",
                "awgFrom": "22", "awgTo": "22",
            },
        }],
    })
    # «Сечения AWG ↔ мм²» of the workshop: 0,5 мм² is 22 AWG here (the nearest size is 20 — outside the terminal's row).
    save_gauge(SaveGaugeCommand(gauge_id=None, awg="22", section_mm2="0,5", conductor_d_mm="",
                                actor=Actor(id=uuid4(), name="ОГТ", department=""), now=datetime(2026, 12, 23)),
               app.state.references_uow_factory())
    created = operation_library_api.post(
        "/api/techcards/projects",
        json={"project": "P-202", "item_index": "КБ1", "product_name": "Жгут"},
    ).json()
    built = operation_library_api.post(
        f"/api/techcards/projects/{created['id']}/build",
        json={"version": created["version"], "config": {
            "assemblyName": "Жгут", "partQty": 1,
            "ops": [{
                "type": "prsTerm", "templateId": "prs", "opNum": "PRS_TERMINAL_auto",
                "side": "A", "ep": {"termArt": "TEST-22"},
                "wires": [{"name": "ПВАМ 0,5", "art": "ПВАМ 0,5", "qty": 1}],
            }],
        }},
    )

    assert built.status_code == 200
    assert built.json()["document"]["operations"][0]["fields"]["crimpHeight"] == "0,84 - 0,89"


def test_manual_assembly_builds_through_the_same_endpoint_and_refuses_an_empty_list(operation_library_api):
    load_library(app.state.techcards_uow_factory, [_template("one", "OP_ONE")])
    created = operation_library_api.post(
        "/api/techcards/projects",
        json={"project": "P-203", "item_index": "КБ2", "product_name": "Провод нетиповой"},
    ).json()
    config = {
        "mode": "manual", "assemblyIndex": "КБ2", "assemblyName": "Провод нетиповой", "partQty": 4,
        "ops": [
            {"type": "libraryOp", "templateId": "one", "opNum": "OP_ONE", "label": "Операция", "tOp": "30"},
            {"type": "customOp", "label": "Своя операция", "tPrep": "60",
             "steps": [{"kind": "Контроль", "text": "Проверить", "tolerance": "по КД"}]},
        ],
        "route": {"blocks": [{"key": "b1", "ops": [1, 2], "final": True}], "edges": []},
    }

    empty = operation_library_api.post(
        f"/api/techcards/projects/{created['id']}/build",
        json={"version": created["version"], "config": {**config, "ops": []}},
    )
    built = operation_library_api.post(
        f"/api/techcards/projects/{created['id']}/build",
        json={"version": created["version"], "config": config},
    )

    assert empty.status_code == 422
    assert empty.json()["detail"] == "Ручная сборка: добавьте хотя бы одну операцию — из библиотеки или свою"
    assert built.status_code == 200, built.json()
    document = built.json()["document"]
    assert document["kit"]["mode"] == "manual"
    assert [item["card"]["name"] for item in document["operations"]] == ["Операция", "Своя операция"]
    assert document["operations"][1]["card"]["steps"][0]["kind"] == "Контроль"
    assert document["route"]["source"] == "manual"
    assert document["build_config"]["mode"] == "manual"


EDIT = {
    "name": "Операция поправленная",
    "safety": "Работать в очках",
    "defects": "ТИПОВЫЕ ДЕФЕКТЫ: заусенец",
    "revision": "‹рев.›",
    "steps": [
        {"kind": "Операция", "text": "Новый шаг", "tolerance": ""},
        {"kind": "Контроль", "text": "  ", "tolerance": "±1"},
        {"kind": "Контроль", "text": "Проверить", "tolerance": "±1 мм"},
    ],
    "tooling": [
        {"section": "Инструмент", "name": "Клещи", "inventory_number": "ОБ.010"},
        {"section": "Оборудование", "name": "Автомат", "program": "5"},
        {"section": "Инструмент", "name": "Нож"},
        {"section": "Расходники", "name": ""},
    ],
}


def test_engineer_edits_operation_record_as_supplymap_normalizes_it(operation_library_api):
    """SUPPLYMAP tcRecordNormalize_ + tcRecordSave_: empty rows dropped, steps numbered through, tooling inside its
    section, empty tolerance «-», safety with the form heading, revision placeholder dropped, who/when stamped;
    one record per code — one template."""
    load_library(app.state.techcards_uow_factory, [_template("sdr", "SDR_X"), _template("other", "OP_OTHER")])
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=UUID("30000000-0000-0000-0000-000000000010"), name="Инженер", department="Производство"),
        email="engineer@example.test", roles=frozenset({"engineer"}), permissions={"techcards": "edit", "erptctpl": "edit"},
    )

    saved = put_card(operation_library_api, "/api/techcards/templates/sdr", EDIT)
    reread = operation_library_api.get("/api/techcards/templates/sdr").json()
    untouched = operation_library_api.get("/api/techcards/templates/other").json()

    assert saved.status_code == 200, saved.text
    document = saved.json()["document"]
    assert saved.json()["name"] == "Операция поправленная"
    assert saved.json()["changed_by"] == "Инженер"
    assert saved.json()["changed_at"].startswith("2026-09-23T12:00")
    assert document["safety"] == "ВАЖНО! ТРЕБОВАНИЕ БЕЗОПАСНОСТИ:\nРаботать в очках"
    assert document["revision"] == ""
    assert [(s["number"], s["kind"], s["text"], s["tolerance"]) for s in document["steps"]] == [
        ("1", "Операция", "Новый шаг", "-"), ("2", "Контроль", "Проверить", "±1 мм"),
    ]
    assert [(t["section"], t["number"], t["name"]) for t in document["tooling"]] == [
        ("Инструмент", "1", "Клещи"), ("Оборудование", "1", "Автомат"), ("Инструмент", "2", "Нож"),
    ]
    assert reread["document"]["steps"] == document["steps"]
    assert reread["changed_by"] == "Инженер"
    assert "side" not in reread and "side" not in document
    assert untouched["changed_at"] is None
    assert untouched["document"]["steps"][0]["text"] == "Выполнить операцию"


def test_operation_record_edit_rejects_empty_record_and_unknown_card(operation_library_api):
    load_library(app.state.techcards_uow_factory, [_template("one", "OP_ONE")])

    no_steps = put_card(operation_library_api, "/api/techcards/templates/one", {**EDIT, "steps": []})
    bad_kind = put_card(operation_library_api, "/api/techcards/templates/one", {
        **EDIT, "steps": [{"kind": "Проверка", "text": "x"}],
    })
    missing = put_card(operation_library_api, "/api/techcards/templates/nope", EDIT)

    assert no_steps.status_code == 422
    assert no_steps.json()["detail"] == "В операции должен остаться хотя бы один шаг"
    assert bad_kind.status_code == 422
    assert missing.status_code == 404


def test_operation_record_edit_needs_templates_edit(operation_library_api):
    load_library(app.state.techcards_uow_factory, [_template("one", "OP_ONE")])
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=UUID("30000000-0000-0000-0000-000000000011"), name="Мастер", department="Производство"),
        email="master@example.test", roles=frozenset({"engineer"}), permissions={"techcards": "edit", "erptctpl": "view"},
    )

    assert put_card(operation_library_api, "/api/techcards/templates/one", EDIT).status_code == 403


def test_template_list_carries_supplymap_catalog_meta_and_norms(operation_library_api):
    """SUPPLYMAP openTcRecords/renderCard: first step, control count, step text for search, БД.ОП time norms
    (or «нет норм»), and the edit stamp."""
    load_library(app.state.techcards_uow_factory, [_template("one", "OP_ONE"), _template("two", "OP_TWO")])
    before = operation_library_api.get("/api/techcards/templates").json()["items"]
    operation_library_api.put("/api/references/tech-operations/snapshot", json={
        "schema_version": 14,
        "records": [{
            "tab": "op", "display_text": "Операция | OP_ONE", "source_sheet": "БД.ОП",
            "fields": {"opNumber": "OP_ONE", "tOp": "3,50", "tPrep": "180"},
        }],
    })
    listed = {item["code"]: item for item in operation_library_api.get("/api/techcards/templates").json()["items"]}
    detail = operation_library_api.get("/api/techcards/templates/one").json()

    assert before[0]["norms_known"] is False
    assert listed["OP_ONE"]["first_step"] == "Выполнить операцию"
    assert listed["OP_ONE"]["step_text"] == "Выполнить операцию"
    assert listed["OP_ONE"]["controls"] == 0
    assert listed["OP_ONE"]["norms"] == {"operation_seconds": "3,50", "setup_seconds": "180"}
    assert listed["OP_TWO"]["norms"] is None and listed["OP_TWO"]["norms_known"] is True
    assert detail["norms"] == {"operation_seconds": "3,50", "setup_seconds": "180"}
