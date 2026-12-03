"""«Справочник: добавление (без переименования и удаления)» (`erprefadd`, owner 20.11.2026, Слава): the setter adds rows
and edits their cells except the name / article / key, and never moves a row to another base; deleting, moving /
reclassifying, the special tables, columns, shared column sets and imports stay with «Справочник» on edit; a viewer still
writes nothing."""

from uuid import UUID

import pytest
from fastapi.routing import APIRoute

from app.main import app
from app.modules.references.add_rights import IDENTITY_FIELDS, MOVE_REFUSED, RENAME_REFUSED, references_add_principal
from app.shared.http_auth import Principal, authenticated_principal, references_edit_principal
from tests.factories import Actor
from tests.references.test_api import references_api  # noqa: F401  (fixture)

SETTER = Actor(id=UUID("10000000-0000-0000-0000-0000000000aa"), name="Слава", department="Производство")
REFS = "/api/references"


def _as(permissions: dict[str, str]) -> None:
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=SETTER, email="slava@example.test", roles=frozenset({"operator"}), permissions=permissions)


def _setter() -> None:
    _as({"erpref": "view", "erprefadd": "edit"})


def _material(client, name="Трубка ТУТ 4/2", group="Термоусадка") -> dict:
    created = client.post(f"{REFS}/tech-operations", json={"tab": "mat", "fields": {"Наименование": name, "Группа": group}})
    assert created.status_code == 201, created.text
    return created.json()


def _patch(client, record, field, value):
    return client.patch(f"{REFS}/tech-operations/{record['id']}", json={"edits": [
        {"field": field, "old": record["fields"].get(field, ""), "value": value}]})


def test_the_setter_adds_a_row_and_edits_its_cells_but_not_its_name(references_api):
    _setter()
    record = _material(references_api)

    group = _patch(references_api, record, "Группа", "Трубки")
    assert group.status_code == 200, group.text
    assert group.json()["fields"]["Группа"] == "Трубки"

    renamed = _patch(references_api, group.json(), "Наименование", "Трубка ТУТ 6/3")
    assert renamed.status_code == 403
    assert renamed.json()["detail"] == f"{RENAME_REFUSED}: Наименование"
    # The same name sent again together with another cell is no rename.
    current = group.json()
    same = references_api.patch(f"{REFS}/tech-operations/{current['id']}", json={"edits": [
        {"field": "Наименование", "old": current["fields"]["Наименование"], "value": current["fields"]["Наименование"]},
        {"field": "Группа", "old": "Трубки", "value": "Трубки ТУТ"}]})
    assert same.status_code == 200, same.text


def test_a_cable_mark_is_identity_its_other_cells_are_not(references_api):
    record = references_api.post(f"{REFS}/tech-operations", json={"tab": "prov", "fields": {
        "Марка": "МГТФ 0,35", "Сечение, мм2": "0,35"}}).json()
    _setter()
    assert _patch(references_api, record, "Сечение, мм2", "0,5").status_code == 200
    refused = _patch(references_api, record, "Марка", "МГТФ 0,5")
    assert refused.status_code == 403 and "Марка" in refused.json()["detail"]


@pytest.mark.parametrize("method,path,body", [
    ("delete", "/tech-operations/{id}", None),
    ("post", "/tech-operations/columns", {"tab": "mat", "name": "Свой столбец"}),
    ("post", "/tech-operations/columns/remove", {"tab": "mat", "name": "Свой столбец"}),
    ("put", "/column-views/mat", {"columns": [{"key": "Наименование", "visible": True}]}),
    ("post", "/import/mat?dry_run=0", {"rows": [{"fields": {"Наименование": "Из файла"}}]}),
    ("post", "/import/mat/file?dry_run=1", {"file_name": "mat.xlsx", "content_base64": "AAAA"}),
    ("delete", "/wire-gauges/00000000-0000-0000-0000-000000000001", None),
    ("delete", "/equipment/{id}", None),
    ("delete", "/tech-operations/{id}/crimps/terminals/00000000-0000-0000-0000-000000000001", None),
    ("post", "/tech-operations/{id}/crimps/targets/remove", {"kind": "series", "key": "X"}),
])
def test_the_setter_neither_deletes_nor_changes_columns_nor_imports(references_api, method, path, body):
    record = _material(references_api)
    _setter()
    url = REFS + path.replace("{id}", record["id"])
    response = getattr(references_api, method)(url, **({} if body is None else {"json": body}))
    assert response.status_code == 403, (path, response.status_code, response.text)
    assert "только на просмотр" in response.json()["detail"]
    listed = references_api.get(f"{REFS}/tech-operations", params={"tab": record["tab"]}).json()["records"]
    assert [item["id"] for item in listed] == [record["id"]], "nothing removed"


def test_the_special_tables_and_every_move_stay_with_the_editor(references_api):
    record = _material(references_api)
    _setter()
    for method, path, body in (
        ("post", "/wire-gauges", {"awg": "22", "section_mm2": "0,35"}),
        ("put", f"/tech-operations/{record['id']}/tab", {"tab": "cov"}),
        ("put", "/cables/diameters", {"rows": []}),
    ):
        response = getattr(references_api, method)(REFS + path, json=body)
        assert response.status_code == 403 and "только на просмотр" in response.json()["detail"], (path, response.text)


def test_a_type_change_that_moves_an_equipment_row_to_another_base_is_refused(references_api):
    created = references_api.post(f"{REFS}/tech-operations", json={"tab": "ob", "fields": {
        "Тип": "Оборудование", "Наменование": "Компрессор", "Производитель": "Fubag"}})
    assert created.status_code == 201, created.text
    record = created.json()
    _setter()
    moved = _patch(references_api, record, "Тип", "Обеспечивающее оборудование")
    assert moved.status_code == 403 and moved.json()["detail"] == MOVE_REFUSED
    assert "может только редактор справочника" in MOVE_REFUSED
    kept = _patch(references_api, record, "Производитель", "Fubag Germany")
    assert kept.status_code == 200, kept.text
    assert kept.json()["tab"] == "ob"
    _as({"erpref": "edit"})
    assert _patch(references_api, kept.json(), "Тип", "Обеспечивающее оборудование").json()["tab"] == "ob_support"


def test_the_editor_still_renames_and_deletes(references_api):
    record = _material(references_api)
    renamed = _patch(references_api, record, "Наименование", "Трубка ТУТ 6/3")
    assert renamed.status_code == 200, renamed.text
    assert references_api.delete(f"{REFS}/tech-operations/{record['id']}").status_code in (200, 204)


def test_a_viewer_adds_nothing(references_api):
    _as({"erpref": "view"})
    response = references_api.post(f"{REFS}/tech-operations", json={"tab": "mat", "fields": {"Наименование": "X"}})
    assert response.status_code == 403
    _as({"erprefadd": "view"})
    assert references_api.post(f"{REFS}/tech-operations", json={"tab": "mat", "fields": {"Наименование": "X"}}).status_code == 403


# Which «Справочник» write takes which gate — the contract of the setter's right in one place.
ADD_ROUTES = {
    ("PATCH", "/api/references/tech-operations/{record_id}"), ("POST", "/api/references/tech-operations"),
    ("POST", "/api/references/stock-links"), ("POST", "/api/references/tech-operations/{record_id}/duplicate"),
    ("POST", "/api/references/tech-operations/{record_id}/crimps/terminals/{terminal_id}"),
    ("POST", "/api/references/tech-operations/{record_id}/crimps/targets"),
}
EDIT_ROUTES = {
    ("DELETE", "/api/references/wire-gauges/{gauge_id}"), ("DELETE", "/api/references/equipment/{record_id}"),
    ("DELETE", "/api/references/tech-operations/{record_id}"),
    ("DELETE", "/api/references/tech-operations/{record_id}/crimps/terminals/{terminal_id}"),
    ("POST", "/api/references/tech-operations/{record_id}/crimps/targets/remove"),
    ("POST", "/api/references/tech-operations/columns"), ("POST", "/api/references/tech-operations/columns/remove"),
    ("PUT", "/api/references/column-views/{view}"),
    ("POST", "/api/references/import/{table}"), ("POST", "/api/references/import/{table}/file"),
    # the special tables and every move / reclassification (owner: «добавлять, но не переименовывать и не удалять»)
    ("POST", "/api/references/wire-gauges"), ("PUT", "/api/references/wire-gauges/{gauge_id}"),
    ("PUT", "/api/references/cables/{record_id}/hookup"), ("PUT", "/api/references/cables/{record_id}/kind"),
    ("PUT", "/api/references/cables/diameters"), ("PUT", "/api/references/coverings/{record_id}/group"),
    ("PUT", "/api/references/tech-operations/{record_id}/tab"), ("PUT", "/api/references/tech-operations/{record_id}/ter-kind"),
    ("PUT", "/api/references/equipment-models/{model_id}/role"),
    ("PUT", "/api/references/equipment-models/{model_id}/screen-group"),
    ("PUT", "/api/references/tech-operations/{record_id}/serves"),
    ("PUT", "/api/references/tech-operations/{record_id}/equipment-model"),
    ("PUT", "/api/references/equipment/{record_id}/shown"), ("PUT", "/api/references/equipment/{record_id}/setup-by"),
}


def _routes(routes):
    for route in routes:
        inner = getattr(route, "original_router", None)  # FastAPI keeps included routers apart
        if inner is not None:
            yield from _routes(inner.routes)
        elif isinstance(route, APIRoute):
            yield route


def _gates() -> dict[tuple[str, str], set]:
    found: dict[tuple[str, str], set] = {}
    for route in _routes(app.routes):
        if route.path.startswith("/api/references"):
            calls = {dependency.call for dependency in route.dependant.dependencies}
            for method in route.methods:
                found[(method, route.path)] = calls
    return found


def test_every_references_write_takes_the_gate_of_the_setters_contract():
    gates = _gates()
    for key in ADD_ROUTES:
        assert references_add_principal in gates[key] and references_edit_principal not in gates[key], key
    for key in EDIT_ROUTES:
        assert references_edit_principal in gates[key] and references_add_principal not in gates[key], key
    assert {key for key, calls in gates.items() if references_add_principal in calls} == ADD_ROUTES


def test_the_identity_list_names_the_cells_of_a_name_article_and_key():
    assert {"Наименование", "Наменование", "Марка", "Артикул", "Артикул поставщика", "terArticle", "coaxArticle",
            "opName", "opNumber", "Инв. номер", "Код в базе терминалов"} <= IDENTITY_FIELDS
