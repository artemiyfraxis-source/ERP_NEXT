"""ОТК «Брак» / «На доработку» одного изделия — те же дефекты СТО, что в «Принять партию» (владелец 08.12.2026)."""

from types import SimpleNamespace
from uuid import UUID

import pytest
from sqlalchemy import select

from app.main import app
from app.modules.production.infrastructure import ProductionQcReviewDefectRow, ProductionQcReviewRow
from app.shared.persistence import AuditEventRow
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_qc_items import QUALITY, _as, _board, _card, _coax_task, _decide, _hand, _items


def _setup(client, key, quantity=3):
    _as(QUALITY)
    task = _coax_task(client, key, quantity=quantity)
    _hand(task, quantity)
    return [item["serial_id"] for item in _items(_board(client), "waiting")]


def _rows(serial_id):
    with app.state.production_uow_factory() as uow:
        reviews = list(uow.session.scalars(select(ProductionQcReviewRow).where(
            ProductionQcReviewRow.serial_id == UUID(serial_id)).order_by(ProductionQcReviewRow.attempt)))
        rows = [(row.position, row.code, row.name, row.defect_class, row.location) for row in uow.session.scalars(
            select(ProductionQcReviewDefectRow).where(ProductionQcReviewDefectRow.review_id == reviews[-1].id)
            .order_by(ProductionQcReviewDefectRow.position))]
        last = reviews[-1]
        return SimpleNamespace(state=last.state, defect_number=last.defect_number, reason=last.reason,
                               defect_character=last.defect_character, defect_description=last.defect_description), rows


def test_a_rejected_item_stores_its_sto_and_own_defects_and_the_card_lists_them(production_api):  # noqa: F811
    client, _ = production_api
    first, *_rest = _setup(client, "qc-reject-1")
    response = _decide(client, first, 0, "reject", defects=[
        {"code": "5.8.1", "location": "КСВН 1,42 > 1,35"},
        {"code": None, "name": "Нет заглушки", "location": "разъём Х2"}])
    assert response.status_code == 200 and response.json()["defect_number"].startswith("Б-"), response.text
    review, rows = _rows(first)
    assert review.state == "rejected" and review.defect_number == response.json()["defect_number"]
    assert review.defect_character.startswith("5.8.1 ") and review.defect_description == "КСВН 1,42 > 1,35; разъём Х2"
    assert [(row[0], row[1], row[2] if row[1] is None else None, row[4]) for row in rows] == [
        (1, "5.8.1", None, "КСВН 1,42 > 1,35"), (2, None, "Нет заглушки", "разъём Х2")]
    assert rows[0][3] and rows[1][3] is None   # класс — у кода СТО, у своего текста нет
    card = _card(client, first)["item"]
    assert [(d["code"], d["location"]) for d in card["defects"]] == [("5.8.1", "КСВН 1,42 > 1,35"), (None, "разъём Х2")]
    assert card["defects"][0]["class"] and card["defects"][0]["name"]
    board_item = _items(_board(client), "rejected")[0]
    assert [d["code"] for d in board_item["defects"]] == ["5.8.1", None]
    with app.state.production_uow_factory() as uow:
        details = [row.details for row in uow.session.scalars(
            select(AuditEventRow).where(AuditEventRow.event_type == "production.qc_item_decided"))]
    assert any(len(entry.get("defects", ())) == 2 for entry in details)


def test_a_reject_needs_a_catalogue_code_a_location_and_defects_or_the_legacy_pair(production_api):  # noqa: F811
    client, _ = production_api
    first, second, third = _setup(client, "qc-reject-2")
    unknown = _decide(client, first, 0, "reject", defects=[{"code": "9.9.9", "location": "где-то"}])
    assert unknown.status_code == 422 and "9.9.9" in unknown.json()["detail"]
    no_place = _decide(client, first, 0, "reject", defects=[{"code": "5.8.1", "location": " "}])
    assert no_place.status_code == 422 and "где и что" in no_place.json()["detail"]
    too_many = _decide(client, first, 0, "reject", defects=[{"code": "4.13.1", "location": "x"}] * 11)
    assert too_many.status_code == 422
    nothing = _decide(client, first, 0, "reject")
    assert nothing.status_code == 422
    assert _rows_count(first) == 0
    # Старый клиент: пара «характер + описание» без дефектов — как раньше, строк нет.
    legacy = _decide(client, second, 0, "reject", defect_character="5.8.1 КСВН вне нормы", defect_description="1,42")
    assert legacy.status_code == 200 and legacy.json()["defect_number"].startswith("Б-")
    assert _rows(second)[1] == []
    # 4.13 доступен у любого изделия.
    assert _decide(client, third, 0, "reject", defects=[{"code": "4.13.1", "location": "КЗ"}]).status_code == 200


def _rows_count(serial_id):
    with app.state.production_uow_factory() as uow:
        return len(list(uow.session.scalars(select(ProductionQcReviewDefectRow))))


def test_rework_with_defects_builds_the_reason_and_keeps_the_free_text_working(production_api):  # noqa: F811
    client, _ = production_api
    first, second, _third = _setup(client, "qc-reject-3")
    response = _decide(client, first, 0, "rework", defects=[
        {"code": "4.13.1", "location": "Х1:3-Х1:5"}, {"code": None, "name": "Грязь", "location": "корпус"}])
    assert response.status_code == 200 and response.json()["state"] == "rework", response.text
    review, rows = _rows(first)
    assert review.reason.startswith("4.13.1 ") and review.reason.endswith("Х1:3-Х1:5; Грязь: корпус")
    assert [row[1] for row in rows] == ["4.13.1", None]
    plain = _decide(client, second, 0, "rework", reason="допаять")
    assert plain.status_code == 200 and _rows(second)[0].reason == "допаять" and _rows(second)[1] == []


def test_an_item_back_from_rework_still_says_what_to_check_again(production_api):  # noqa: F811
    client, _ = production_api
    first, second, *_rest = _setup(client, "qc-back-1")
    assert _decide(client, first, 0, "rework", defects=[{"code": "5.8.1", "location": "разъём А"}]).status_code == 200
    # Пока изделие у монтажника, его решение — своё, отдельного ключа нет; у нетронутого изделия — тоже.
    assert "before_rework" not in _items(_board(client), "rework")[0] and "before_rework" not in _card(client, first)["item"]
    _as({"myops": "edit", "production": "edit"}, name="Мастер")
    assert client.post(f"/api/production/my/serials/{first}/rework-done").status_code == 200
    _as(QUALITY)
    waiting = {item["serial_id"]: item for item in _items(_board(client), "waiting")}
    assert waiting[first]["state"] == "open" and waiting[first]["attempt"] == 2 and waiting[first]["defects"] == []
    for item in (waiting[first], _card(client, first)["item"]):
        before = item["before_rework"]
        assert [(d["code"], d["location"]) for d in before["defects"]] == [("5.8.1", "разъём А")]
        assert before["inspector"] and before["decided_at"] and before["defect_number"] is None
    assert "before_rework" not in waiting[second]
    # Снова на доработку: изделие говорит о последней попытке, после возврата — о ней же, а не о первой.
    version = _card(client, first)["item"]["version"]
    assert _decide(client, first, version, "rework", defects=[{"code": None, "name": "Царапина", "location": "гайка"}]).status_code == 200
    _as({"myops": "edit", "production": "edit"}, name="Мастер")
    assert client.post(f"/api/production/my/serials/{first}/rework-done").status_code == 200
    _as(QUALITY)
    assert [d["name"] for d in _card(client, first)["item"]["before_rework"]["defects"]] == ["Царапина"]


def test_the_item_catalogue_is_the_batch_catalogue_with_quick_buttons_and_4_13(production_api):  # noqa: F811
    client, _ = production_api
    first, *_rest = _setup(client, "qc-reject-4")
    body = client.get(f"/api/production/qc/items/{first}/defect-catalogue").json()
    codes = {row["code"]: row for row in body["defects"]}
    assert "4.13.1" in codes and "5.8.1" in codes
    assert codes["5.8.1"]["quick"] is True and codes["5.8.1"]["class"] and codes["5.8.1"]["decision"] in ("rework", "reject")
