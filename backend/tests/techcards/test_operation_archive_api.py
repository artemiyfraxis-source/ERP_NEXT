"""«В архив» операции (БД.ОП + шаблон карточки): скрыта из списков для выбора, ничего не удалено, всё, что её уже
использует, работает; новая строка с её кодом отказывает и называет, где старая."""

from uuid import UUID

import pytest
from sqlalchemy.exc import IntegrityError

from app.main import app
from app.modules.references.domain import ReferenceEntry, ReferenceKind
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.identity import Actor
from app.shared.persistence import AuditEventRow

from .library import load_library
from .test_new_operation_api import CUT_ROW, _codes, _op_rows, _seed
from .test_operation_card_api import _template, operation_library_api  # noqa: F401

ARCHIVE = "/api/techcards/operations/archive"
RESTORE = "/api/techcards/operations/restore"
USAGE = "/api/techcards/operations/archive-usage"


def _archive(client, code="CUT_WIRE", reason="", path=ARCHIVE):
    return client.post(path, json={"code": code, "reason": reason})


def _templates(client, archived=False):
    return client.get("/api/techcards/templates", params={"include_archived": archived}).json()["items"]


def _rows(client, archived=False):
    return client.get("/api/references/tech-operations", params={"tab": "op", "include_archived": archived}).json()["records"]


def _as(permissions):
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=UUID("30000000-0000-0000-0000-000000000012"), name="Технолог", department="Производство"),
        email="tech@example.test", roles=frozenset({"engineer"}), permissions=permissions)


def test_archived_operation_leaves_both_lists_and_comes_back_with_the_switch(operation_library_api):
    _seed(operation_library_api, [_template("cut-wire", "CUT_WIRE"), _template("pf", "OTHER_OP")], [CUT_ROW])

    response = _archive(operation_library_api, "CUT_WIRE", " Дубль  общей операции ")

    assert response.status_code == 200, response.text
    assert response.json() == {"code": "CUT_WIRE", "archived": True, "reason": "Дубль общей операции"}
    assert _codes(operation_library_api) == ["OTHER_OP"]
    assert _rows(operation_library_api) == []
    [card] = [item for item in _templates(operation_library_api, True) if item["code"] == "CUT_WIRE"]
    assert (card["archived"], card["archive_reason"]) == (True, "Дубль общей операции")
    [row] = _rows(operation_library_api, True)
    assert (row["archived"], row["archive_reason"], row["fields"]["tOp"]) == (True, "Дубль общей операции", "3,50")
    assert all(not item["archived"] for item in _templates(operation_library_api, True) if item["code"] == "OTHER_OP")
    # nothing was deleted: the card still opens, with its norms
    detail = operation_library_api.get(f"/api/techcards/templates/{card['id']}").json()
    assert detail["archived"] is True and detail["norms"]["operation_seconds"] == "3,50"


def test_restore_returns_it_and_each_action_is_journaled(operation_library_api):
    _seed(operation_library_api, [_template("cut-wire", "CUT_WIRE")], [CUT_ROW])
    assert _archive(operation_library_api, "cut_wire", "лишняя").status_code == 200  # the code in another case

    restored = _archive(operation_library_api, "CUT_WIRE", path=RESTORE)

    assert restored.status_code == 200 and restored.json()["archived"] is False
    assert _codes(operation_library_api) == ["CUT_WIRE"] and len(_rows(operation_library_api)) == 1
    with app.state.techcards_uow_factory() as uow:
        events = [(row.event_type, row.details["code"], row.details["reason"], row.actor_name)
                  for row in uow.session.query(AuditEventRow).filter(AuditEventRow.event_type.like("references.operation_%"))
                  .order_by(AuditEventRow.occurred_at, AuditEventRow.event_type)]
    assert sorted(events) == [("references.operation_archived", "cut_wire", "лишняя", "Администратор"),
                              ("references.operation_restored", "CUT_WIRE", "лишняя", "Администратор")]


def test_a_stale_window_is_a_409_and_writes_nothing(operation_library_api):
    _seed(operation_library_api, [_template("cut-wire", "CUT_WIRE")], [CUT_ROW])

    not_archived = _archive(operation_library_api, path=RESTORE)
    assert _archive(operation_library_api, reason="первая").status_code == 200
    again = _archive(operation_library_api, reason="вторая")

    assert not_archived.status_code == 409 and "уже нет в архиве" in not_archived.json()["detail"]
    assert again.status_code == 409 and "уже в архиве" in again.json()["detail"]
    assert operation_library_api.get(USAGE, params={"code": "CUT_WIRE"}).json()["reason"] == "первая"


def test_row_without_template_and_template_without_row_both_archive(operation_library_api):
    _seed(operation_library_api, [_template("tpl-only", "TPL_ONLY")], [{"opNumber": "ROW_ONLY", "opName": "Только строка"}])

    assert _archive(operation_library_api, "ROW_ONLY").status_code == 200
    assert _archive(operation_library_api, "TPL_ONLY").status_code == 200

    assert _codes(operation_library_api) == [] and _rows(operation_library_api) == []
    assert sorted(item["code"] for item in _templates(operation_library_api, True)) == ["TPL_ONLY"]
    assert [row["fields"]["opNumber"] for row in _rows(operation_library_api, True)] == ["ROW_ONLY"]
    assert _archive(operation_library_api, "NO_SUCH").status_code == 422
    assert _archive(operation_library_api, " ").status_code == 422
    assert _archive(operation_library_api, "ROW_ONLY", "я" * 501, path=RESTORE).status_code in (409, 422)


def test_archive_needs_reference_and_template_edit(operation_library_api):
    _seed(operation_library_api, [_template("cut-wire", "CUT_WIRE")], [CUT_ROW])
    for permissions in ({"erptctpl": "edit", "erpref": "view"}, {"erptctpl": "view", "erpref": "edit"}):
        _as(permissions)
        assert _archive(operation_library_api).status_code == 403, permissions
    _as({"erptctpl": "edit", "erpref": "edit"})
    assert _archive(operation_library_api).status_code == 200
    _as({"erptctpl": "view", "erpref": "view"})
    assert _archive(operation_library_api, path=RESTORE).status_code == 403
    assert operation_library_api.get(USAGE, params={"code": "CUT_WIRE"}).status_code == 200  # to look is allowed
    assert _codes(operation_library_api) == []


def test_new_row_or_card_with_an_archived_code_is_refused_with_the_way_back(operation_library_api):
    _seed(operation_library_api, [_template("cut-wire", "CUT_WIRE")], [CUT_ROW])
    _archive(operation_library_api, "CUT_WIRE", "лишняя")

    by_workflow = operation_library_api.post("/api/techcards/operations", json={"code": "cut_wire", "name": "x"})
    by_reference = operation_library_api.post("/api/references/tech-operations", json={
        "tab": "op", "fields": {"opNumber": "CUT_WIRE", "opName": "x"}})
    rename = operation_library_api.post("/api/references/tech-operations", json={
        "tab": "op", "fields": {"opNumber": "FREE_CODE", "opName": "x"}})

    for response in (by_workflow, by_reference):
        assert response.status_code == 422
        detail = response.json()["detail"]
        assert "в архиве" in detail and "причина: лишняя" in detail and "верните её из архива" in detail
    assert rename.status_code == 201
    row_id = rename.json()["id"]
    refused = operation_library_api.patch(f"/api/references/tech-operations/{row_id}", json={
        "edits": [{"field": "opNumber", "old": "FREE_CODE", "value": "CUT_WIRE"}]})
    assert refused.status_code == 422 and "в архиве" in refused.json()["detail"]
    # after the restore the code is taken the ordinary way
    _archive(operation_library_api, path=RESTORE)
    again = operation_library_api.post("/api/techcards/operations", json={"code": "CUT_WIRE", "name": "x"})
    assert again.status_code == 422 and "уже есть" in again.json()["detail"] and "архиве" not in again.json()["detail"]


def test_an_archived_row_cannot_be_renamed_away_from_its_code(operation_library_api):
    _seed(operation_library_api, [], [CUT_ROW])
    _archive(operation_library_api, "CUT_WIRE")
    [row] = _rows(operation_library_api, True)

    response = operation_library_api.patch(f"/api/references/tech-operations/{row['id']}", json={
        "edits": [{"field": "opNumber", "old": "CUT_WIRE", "value": "CUT_WIRE_2"}]})

    assert response.status_code == 422 and "в архиве" in response.json()["detail"]


def _issue_etk(client, card_id, code="CUT_WIRE", project="P-400"):
    created = client.post("/api/techcards/projects", json={"project": project, "item_index": "КБ1", "product_name": "Жгут"}).json()
    built = client.post(f"/api/techcards/projects/{created['id']}/build", json={
        "version": created["version"],
        "config": {"projectNo": project, "assemblyIndex": "КБ1", "assemblyName": "Жгут", "partQty": 10, "ops": [{
            "type": "heatTut", "templateId": card_id, "opNum": code,
            "tPrep": "60", "tOp": "15", "tMachine": "10", "tutCount": 1,
        }]},
    })
    assert built.status_code == 200, built.text
    return created["id"], built.json()


def test_usage_lists_issued_and_draft_etks_before_the_confirmation(operation_library_api):
    _seed(operation_library_api, [_template("cut-wire", "CUT_WIRE")], [CUT_ROW])
    issued_id, built = _issue_etk(operation_library_api, "cut-wire", project="P-401")
    assert operation_library_api.post(f"/api/techcards/projects/{issued_id}/issue", json={"version": built["version"]}).status_code == 200
    draft_id, _ = _issue_etk(operation_library_api, "cut-wire", project="P-402")

    usage = operation_library_api.get(USAGE, params={"code": "CUT_WIRE"}).json()

    assert (usage["has_row"], usage["has_template"], usage["archived"]) == (True, True, False)
    assert (usage["issued"], usage["drafts"]) == (1, 1)
    assert {(card["project"], card["status"]) for card in usage["cards"]} == {("P-401", "Выдана"), ("P-402", "Черновик")}
    free = operation_library_api.get(USAGE, params={"code": "NO_USE"}).json()
    assert (free["has_row"], free["has_template"], free["issued"], free["drafts"]) == (False, False, 0, 0)
    _archive(operation_library_api, "CUT_WIRE")
    assert operation_library_api.get(USAGE, params={"code": "CUT_WIRE"}).json()["archived"] is True
    assert draft_id


def test_issued_etk_and_a_rebuild_keep_an_archived_operation_with_its_time(operation_library_api):
    _seed(operation_library_api, [_template("cut-wire", "CUT_WIRE")], [CUT_ROW])
    card_id, built = _issue_etk(operation_library_api, "cut-wire")
    issued = operation_library_api.post(f"/api/techcards/projects/{card_id}/issue", json={"version": built["version"]})
    assert issued.status_code == 200, issued.text
    before = operation_library_api.get(f"/api/techcards/projects/{card_id}").json()["document"]["operations"]

    assert _archive(operation_library_api, "CUT_WIRE", "лишняя").status_code == 200

    after = operation_library_api.get(f"/api/techcards/projects/{card_id}").json()
    assert after["status"] == "Выдана" and after["document"]["operations"] == before
    assert before[0]["times"] and before[0]["time"]
    # the library the builder reads is the whole table: a new card of the same config still has the operation and its time
    created = operation_library_api.post("/api/techcards/projects", json={"project": "P-403", "item_index": "КБ1", "product_name": "Жгут"}).json()
    rebuilt = operation_library_api.post(f"/api/techcards/projects/{created['id']}/build", json={
        "version": created["version"],
        "config": {"projectNo": "P-403", "assemblyIndex": "КБ1", "assemblyName": "Жгут", "partQty": 10, "ops": [{
            "type": "heatTut", "templateId": "cut-wire", "opNum": "CUT_WIRE",
            "tPrep": "60", "tOp": "15", "tMachine": "10", "tutCount": 1}]}})
    assert rebuilt.status_code == 200, rebuilt.text
    [operation] = rebuilt.json()["document"]["operations"]
    assert operation["code"] == "CUT_WIRE" and operation["card"]["steps"]
    assert (operation["time"], operation["times"]) == (before[0]["time"], before[0]["times"])
    # norms, by the code, still answer from the archived row
    detail = operation_library_api.get("/api/techcards/templates/cut-wire").json()
    assert detail["norms"] == {"operation_seconds": "3,50", "setup_seconds": "180"}


def test_the_archive_state_is_one_entry_per_code_in_the_database(operation_library_api):
    _seed(operation_library_api, [_template("cut-wire", "CUT_WIRE")], [CUT_ROW])
    _archive(operation_library_api, "CUT_WIRE")
    with app.state.references_uow_factory() as uow:
        duplicate = ReferenceEntry.create(ReferenceKind.OPERATION_ARCHIVE, "cut_wire", "x", 5)
        assert duplicate.normalized_key == "cut_wire"
        with pytest.raises(IntegrityError):
            uow.references.add(duplicate)


def _entries(client):
    with app.state.references_uow_factory() as uow:
        return sorted(entry.normalized_key for entry in uow.references.list() if entry.kind == ReferenceKind.OPERATION_ARCHIVE)


def test_saves_of_other_reference_kinds_keep_the_archive_entries(operation_library_api):
    """`replace` rewrites the kinds it is given, never the archive of operations (maps, column views, «+ Столбец»)."""
    _seed(operation_library_api, [_template("cut-wire", "CUT_WIRE")], [CUT_ROW])
    assert _archive(operation_library_api, "CUT_WIRE", "лишняя").status_code == 200

    maps = operation_library_api.put("/api/references/maps", json={
        "suppliers": [{"key": "example.test", "value": "Пример"}], "countries": [], "gost_awg": []})
    views = operation_library_api.put("/api/references/column-views/mat", json={"columns": [{"key": "Наименование", "visible": True}]})
    column = operation_library_api.post("/api/references/tech-operations/columns", json={"tab": "op", "name": "Свой столбец"})
    assert (maps.status_code, views.status_code, column.status_code) == (200, 200, 201), (maps.text, views.text, column.text)
    assert _entries(operation_library_api) == ["cut_wire"]
    assert _rows(operation_library_api) == []

    # a list read before the archive was made and written after it neither erases nor resurrects the entry
    with app.state.references_uow_factory() as uow:
        stale = tuple(entry for entry in uow.references.list() if entry.kind != ReferenceKind.OPERATION_ARCHIVE)
        uow.references.replace(stale)
        uow.commit()
    assert _entries(operation_library_api) == ["cut_wire"]
    assert _archive(operation_library_api, path=RESTORE).status_code == 200
    with app.state.references_uow_factory() as uow:
        resurrect = ReferenceEntry(UUID(int=5), ReferenceKind.OPERATION_ARCHIVE, "CUT_WIRE", "cut_wire", "", 0)
        uow.references.replace((resurrect,))
        uow.commit()
    assert _entries(operation_library_api) == []


def test_a_snapshot_import_keeps_the_archived_code_hidden(operation_library_api):
    _seed(operation_library_api, [_template("cut-wire", "CUT_WIRE")], [CUT_ROW])
    _archive(operation_library_api, "CUT_WIRE")

    _seed(operation_library_api, [], [CUT_ROW, {"opNumber": "NEW_ONE", "opName": "Новая"}])

    assert _entries(operation_library_api) == ["cut_wire"]
    assert [row["fields"]["opNumber"] for row in _rows(operation_library_api)] == ["NEW_ONE"]


def test_an_entry_left_without_row_and_template_can_still_be_restored(operation_library_api):
    _seed(operation_library_api, [_template("tpl-only", "TPL_ONLY")])
    _archive(operation_library_api, "TPL_ONLY")

    refused = operation_library_api.delete("/api/techcards/template-sheets/tpl-only")
    assert refused.status_code == 409 and "в архиве" in refused.json()["detail"]
    assert _templates(operation_library_api, True)[0]["code"] == "TPL_ONLY"

    # the template is gone by another way (a library reload): the entry would hold the code for ever
    from app.modules.techcards.infrastructure import OperationCardTemplateRow
    with app.state.techcards_uow_factory() as uow:
        uow.session.query(OperationCardTemplateRow).delete()
        uow.commit()
    assert _archive(operation_library_api, "TPL_ONLY", path=RESTORE).status_code == 200
    assert _entries(operation_library_api) == []
    assert _archive(operation_library_api, "TPL_ONLY").status_code == 422  # archiving still needs a row or a template


def test_two_simultaneous_archives_answer_409_not_500(operation_library_api, monkeypatch):
    _seed(operation_library_api, [_template("cut-wire", "CUT_WIRE")], [CUT_ROW])
    from app.modules.references.infrastructure import SqlAlchemyReferenceRepository

    def clash(self, entry):
        raise IntegrityError("insert", {}, Exception("unique"))
    monkeypatch.setattr(SqlAlchemyReferenceRepository, "add", clash)

    response = _archive(operation_library_api, "CUT_WIRE")

    assert response.status_code == 409 and "уже в архиве" in response.json()["detail"]


def test_the_list_shows_who_and_when_next_to_the_reason(operation_library_api):
    _seed(operation_library_api, [_template("cut-wire", "CUT_WIRE")], [CUT_ROW])
    _archive(operation_library_api, "CUT_WIRE", "лишняя")

    [row] = _rows(operation_library_api, True)
    [card] = _templates(operation_library_api, True)

    for item in (row, card):
        assert (item["archive_reason"], item["archive_by"]) == ("лишняя", "Администратор") and item["archive_at"].startswith("2026-")


def test_a_sheet_save_cannot_move_or_take_an_archived_code():
    from app.modules.techcards.template_sheet_service import archived_code_problem
    archived = {"old_op": ""}
    assert "в архиве" in archived_code_problem("OLD_OP", "OTHER", archived)
    assert "в архиве" in archived_code_problem("FREE", "OLD_OP", archived)
    assert "в архиве" in archived_code_problem("", "old_op", archived)
    assert archived_code_problem("OLD_OP", "OLD_OP", archived) == ""  # the same code: an ordinary save
    assert archived_code_problem("FREE", "OTHER", archived) == ""


def test_the_batch_generator_reads_everything_and_names_the_archived_ones(operation_library_api):
    """«Создать техкарты»: шаблоны и БД.ОП идут целиком (карточка, где операция уже есть, её сохраняет), архивные названы
    отдельно — генератор не выбирает их для нового (tcGenBatch.ts)."""
    from app.workflows.techcards_all import generator_refs
    _seed(operation_library_api, [_template("cut-wire", "CUT_WIRE"), _template("other", "OTHER_OP")], [CUT_ROW])
    _archive(operation_library_api, "CUT_WIRE")

    refs = generator_refs(app.state.techcards_uow_factory, app.state.references_uow_factory)

    assert sorted(item["id"] for item in refs["templates"]) == ["cut-wire", "other"]
    assert [row["opNumber"] for row in refs["op"]] == ["CUT_WIRE"]
    assert refs["archived"] == {"templateIds": ["cut-wire"], "codes": ["cut_wire"]}
    assert generator_refs(app.state.techcards_uow_factory, None)["archived"] == {"templateIds": [], "codes": []}


def test_the_template_guards_hold_without_the_references_factory(operation_library_api):
    """The delete / save guards read the archive on the template unit of work's own session."""
    _seed(operation_library_api, [_template("tpl-only", "TPL_ONLY")])
    _archive(operation_library_api, "TPL_ONLY")
    saved = app.state.references_uow_factory
    del app.state.references_uow_factory
    try:
        refused = operation_library_api.delete("/api/techcards/template-sheets/tpl-only")
    finally:
        app.state.references_uow_factory = saved
    assert refused.status_code == 409 and "в архиве" in refused.json()["detail"]


def test_a_code_with_a_name_tail_or_a_side_mark_is_not_archived(operation_library_api):
    """«X (А)» and «X» share one key: such a code cannot be matched safely, so it is refused with the reason."""
    _seed(operation_library_api, [_template("sided", "SDR_PIN (А)")], [{"opNumber": "ROW (B)", "opName": "x"}])

    for code in ("SDR_PIN (А)", "ROW (B)", "CODE | name"):
        response = _archive(operation_library_api, code)
        assert response.status_code == 422 and "пометку стороны" in response.json()["detail"], code
    assert _entries(operation_library_api) == []


ARCHIVED = "/api/techcards/operations/archived"


def test_the_sheet_reads_the_archived_codes_with_the_card_view_right_only(operation_library_api):
    """The ETK sheet marks «операция в архиве» by these codes: one key per code, and a card reader without the reference
    or template rights may read them."""
    _seed(operation_library_api, [_template("cut-wire", "CUT_WIRE"), _template("pf", "OTHER_OP")], [CUT_ROW])
    assert operation_library_api.get(ARCHIVED).json() == {"codes": []}
    assert _archive(operation_library_api, "CUT_WIRE", "дубль").status_code == 200

    _as({"techcards": "view"})
    response = operation_library_api.get(ARCHIVED)

    assert response.status_code == 200, response.text
    assert response.json() == {"codes": ["cut_wire"]}
    _as({"erpref": "view"})
    assert operation_library_api.get(ARCHIVED).status_code == 403


def test_a_fitter_reading_his_task_etk_gets_the_archived_codes_too(operation_library_api):
    """A fitter opens the ETK from his task («Задания» only, no «Техкарты проектов»): the mark must reach him as well;
    the machine card readers (ОТК, склад, план) likewise. Anyone else — 403."""
    _seed(operation_library_api, [_template("cut-wire", "CUT_WIRE")], [CUT_ROW])
    assert _archive(operation_library_api, "CUT_WIRE", "дубль").status_code == 200

    for permissions in ({"myops": "view"}, {"myops": "edit"}, {"production": "view"}, {"quality": "view"}, {"warehouse": "view"}):
        _as(permissions)
        response = operation_library_api.get(ARCHIVED)
        assert response.status_code == 200, permissions
        assert response.json() == {"codes": ["cut_wire"]}, permissions
    for permissions in ({}, {"erpref": "edit"}, {"erptctpl": "view"}, {"procurement": "view"}):
        _as(permissions)
        assert operation_library_api.get(ARCHIVED).status_code == 403, permissions
