"""«Создать шаблон» for an operation that already has its БД.ОП row (walkthrough 21.12.2026, TCT-15): POST
/api/techcards/operations/template makes the blank card template under the row's code and name, journaled; the БД.ОП
row is neither created nor changed. A template already there, an unknown code or an archived operation — refused."""

from uuid import UUID

from app.main import app
from app.modules.techcards.application import BLANK_STEP
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.identity import Actor

from .test_new_operation_api import CUT_ROW, _codes, _op_rows, _seed
from .test_operation_card_api import _template, operation_library_api  # noqa: F401

BUY = {"Номер": "BUY_wire", "Название": "Закупка провода", "opNumber": "BUY_wire", "opName": "Закупка провода",
       "tOp": "60", "tPrep": "0"}


def _post(client, code: str):
    return client.post("/api/techcards/operations/template", json={"code": code})


def test_a_template_is_made_for_a_reference_operation_and_its_row_stays_as_it_was(operation_library_api):
    _seed(operation_library_api, [_template("cut-wire", "CUT_WIRE")], [CUT_ROW, BUY])
    rows_before = _op_rows(operation_library_api)

    response = _post(operation_library_api, " buy_wire ")  # the code as typed: found case-insensitively

    assert response.status_code == 201, response.text
    body = response.json()
    assert (body["code"], body["name"]) == ("BUY_wire", "Закупка провода")
    card = body["template"]
    assert (card["code"], card["name"]) == ("BUY_wire", "Закупка провода")
    assert [step["text"] for step in card["document"]["steps"]] == [BLANK_STEP]
    assert card["norms"] == {"operation_seconds": "60", "setup_seconds": "0"}  # the row's own time, untouched
    assert _codes(operation_library_api) == ["BUY_wire", "CUT_WIRE"]
    assert _op_rows(operation_library_api) == rows_before  # no row created, none changed


def test_a_second_template_for_the_same_operation_is_refused(operation_library_api):
    _seed(operation_library_api, [_template("cut-wire", "CUT_WIRE")], [CUT_ROW])

    response = _post(operation_library_api, "CUT_WIRE")

    assert response.status_code == 422
    assert response.json()["detail"] == "У операции «CUT_WIRE» шаблон техкарты уже есть — откройте его в «Шаблонах техкарт»"
    assert _codes(operation_library_api) == ["CUT_WIRE"]


def test_an_unknown_or_empty_code_is_refused_and_nothing_is_written(operation_library_api):
    _seed(operation_library_api, [_template("cut-wire", "CUT_WIRE")], [CUT_ROW])
    rows_before = _op_rows(operation_library_api)

    unknown = _post(operation_library_api, "NO_SUCH_OP")
    empty = _post(operation_library_api, "  ")

    assert unknown.status_code == 422
    assert unknown.json()["detail"] == ("Операции «NO_SUCH_OP» нет в справочнике операций (БД.ОП) — заведите её кнопкой "
                                        "«Новая операция»")
    assert empty.status_code == 422 and empty.json()["detail"] == "Укажите номер операции"
    assert _codes(operation_library_api) == ["CUT_WIRE"]
    assert _op_rows(operation_library_api) == rows_before


def test_an_archived_operation_gets_no_template(operation_library_api):
    _seed(operation_library_api, [_template("cut-wire", "CUT_WIRE")], [CUT_ROW, BUY])
    archived = operation_library_api.post("/api/techcards/operations/archive", json={"code": "BUY_wire", "reason": "не делаем"})
    assert archived.status_code == 200, archived.text

    response = _post(operation_library_api, "BUY_wire")

    assert response.status_code == 422 and "в архиве (причина: не делаем)" in response.json()["detail"]
    assert _codes(operation_library_api) == ["CUT_WIRE"]


def test_a_template_reader_cannot_make_one(operation_library_api):
    _seed(operation_library_api, [_template("cut-wire", "CUT_WIRE")], [CUT_ROW, BUY])
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=UUID("10000000-0000-0000-0000-0000000000bb"), name="Читатель", department="Производство"),
        email="reader@example.test", roles=frozenset({"operator"}), permissions={"erptctpl": "view"})
    try:
        response = _post(operation_library_api, "BUY_wire")
    finally:
        app.dependency_overrides.pop(authenticated_principal, None)

    assert response.status_code == 403


def _issued_with_op(code: str, project: str, card: dict | None) -> None:
    from datetime import datetime
    from uuid import uuid4

    from app.modules.techcards.project_cards import ProjectTechcard, TechcardStatus

    now = datetime(2026, 12, 21, 10, 0)
    techcard = ProjectTechcard(
        id=uuid4(), version=1, project=project, item_index="КБ1", product_name="Жгут", source_calculation="", deadline=None,
        status=TechcardStatus.ISSUED, revision=1, manual_operation_keys=(), created_at=now, updated_at=now, issued_at=now,
        document={"operations": [{"position": 1, "type": "buy", "code": code, "connector": "", "side": "", "card": card}]})
    with app.state.techcards_uow_factory() as uow:
        uow.techcards.save(techcard)
        uow.commit()


def test_the_window_learns_how_many_issued_etks_get_a_revision_before_and_after(operation_library_api):
    _seed(operation_library_api, [_template("cut-wire", "CUT_WIRE")], [CUT_ROW, BUY])
    _issued_with_op("BUY_wire", "999К.1", None)
    _issued_with_op("BUY_wire", "999К.2", {"name": "Закупка", "steps": []})  # has its card: not counted
    _issued_with_op("CUT_WIRE", "999К.3", None)  # another code

    before = operation_library_api.get("/api/techcards/operations/template-impact", params={"code": "buy_wire"})
    assert before.status_code == 200 and before.json() == {"count": 1, "cards": ["999К.1 · КБ1"]}

    created = _post(operation_library_api, "BUY_wire")
    assert created.status_code == 201, created.text
    assert created.json()["etk_revisions"] == {"count": 1, "cards": ["999К.1 · КБ1"]}
