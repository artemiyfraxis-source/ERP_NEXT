"""ОТК по изделиям (владелец 27.11.2026, план ОТК v2): доска, карточка, чек-лист из ЭТК, решение, брак, доработка,
итог коробки по номерам изделий."""

from datetime import timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.main import app
from app.shared.clock import shop_now
from app.modules.production.infrastructure import (
    ProductionBoxRow,
    ProductionQcDecisionRow,
    ProductionQcInspectionRow,
    ProductionQcReviewRow,
    ProductionSerialRow,
    ProductionTaskRow,
)
from app.modules.production.qc_checklist import NO_NORM, ChecklistFacts, build_checklist, checklist_points, is_executor_control, number_text
from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production.traceability import BoxStatus, ProductionBox, format_box_number
from tests.production.test_api import production_api  # noqa: F401
from tests.workflows.test_coax_vswr_api import BAD, GOOD, NORM, NOW, _as, _body, _both, _instrument, _launch
from tests.workflows.test_qc_plan_api import OPERATIONS, _coax_card

QUALITY = {"quality": "edit", "production": "edit"}
COAX = {"coax": {"cableLength": 500, "cableArt": "RG-316", "cableName": "RG-316",
                 "sideA": {"article": "SMA-J-1", "type": "SMA-male"}, "sideB": {"article": "SMA-P-2", "type": "SMA-female"}}}
VISUAL = {"kind": "visual", "title": "Внешний осмотр", "method": "СТО ФРАК-001-2026, разд. 4.1", "tools": ["Лупа 4×"],
          "items": [{"operation": "2. Пайка", "text": "Галтель ровная", "tolerance": ""}]}
DIMENSIONS = {"kind": "dimensions", "title": "Размеры", "method": "СТО ФРАК-001-2026, разд. 4.1", "tools": ["Рулетка"],
              "items": [{"operation": "1. Резка", "text": "Длина отрезка", "tolerance": "500 ± 5 мм"}]}
CONTINUITY = {"kind": "continuity", "title": "Прозвонка", "method": "СТО ФРАК-003-2026, разд. 5.5", "tools": [],
              "items": []}
VSWR = {"mode": "all", "every": None, "norm_vswr_max": 1.99, "band_mhz": [1, 12400], "norm_status": "ok", "norm_reason": "",
        "basis": "по комплектующим: SMA-C58P ≤ 1,398 ×2", "source": "components"}


# --- Чек-лист -----------------------------------------------------------------------------------------------------


def _kinds(rows):
    return [(row.kind, row.required) for row in rows]


def test_coax_with_vswr_and_passport_checks_items_without_continuity():
    rows = build_checklist(ChecklistFacts(
        checks=(VISUAL, DIMENSIONS, CONTINUITY), coax=True, vswr=VSWR, marks=({"operation": "2.", "text": "FRX.831К.КБ1.{№}"},),
        factory_number="FRX.831К.КБ1.3", passport=True, length_mm=500))
    assert _kinds(rows) == [("visual", True), ("dimensions", True), ("marking", True), ("vswr", True), ("passport", False)]
    assert [row.position for row in rows] == [1, 2, 3, 4, 5]
    vswr = rows[3]
    assert vswr.criterion == "≤ 1,99 в полосе 1–12 400 МГц" and vswr.source.startswith("по комплектующим")
    assert rows[1].criterion == "Длина отрезка 500 ± 5 мм" and rows[1].source.startswith("КД; ЭТК оп. 1")
    assert rows[2].criterion == "заводской номер FRX.831К.КБ1.3 на этикетке, читается" and rows[2].tools == "скан QR этикетки"


def test_customer_norm_is_named_and_a_missing_threshold_is_not_invented():
    customer = build_checklist(ChecklistFacts(checks=(), coax=True, vswr={**VSWR, "source": "customer"}))
    assert customer[0].source.startswith("норма заказчика из КД")
    missing = build_checklist(ChecklistFacts(checks=(DIMENSIONS | {"items": []},), coax=True,
                                             vswr={**VSWR, "norm_status": "undefined", "norm_vswr_max": None,
                                                   "norm_reason": "нет паспортной нормы"}))
    assert missing[0].criterion == NO_NORM and missing[1].criterion == f"{NO_NORM} (нет паспортной нормы)"


def test_fakra_without_vswr_checks_continuity_and_out_of_sample_unit_is_not_measured():
    rows = build_checklist(ChecklistFacts(checks=(VISUAL, CONTINUITY), coax=True, vswr={**VSWR, "mode": "none"}))
    assert _kinds(rows) == [("visual", True), ("vswr", False), ("continuity", True)]
    assert rows[2].criterion == "центр и экран без обрыва и замыкания"
    sample = {**VSWR, "mode": "sample", "every": 50}
    assert build_checklist(ChecklistFacts(coax=True, vswr=sample, position=1))[0].required is True
    assert build_checklist(ChecklistFacts(coax=True, vswr=sample, position=2))[0].required is False


def test_harness_checks_circuits_and_insulation_only_when_the_etk_asks():
    insulation = {**CONTINUITY, "items": [
        {"operation": "5. Контроль", "text": "Прозвонить цепи тестером", "tolerance": ""},
        {"operation": "5. Контроль", "text": "Сопротивление изоляции", "tolerance": "≥ 20 МОм"}]}
    rows = build_checklist(ChecklistFacts(checks=(VISUAL, insulation)))
    assert _kinds(rows) == [("visual", True), ("continuity", True), ("insulation", True)]
    assert rows[1].title == "Прозвонка цепей" and rows[2].criterion == "Сопротивление изоляции ≥ 20 МОм"
    assert _kinds(build_checklist(ChecklistFacts(checks=(VISUAL, CONTINUITY)))) == [("visual", True), ("continuity", True)]
    assert number_text(1.0) == "1" and number_text(12400, 0) == "12 400" and number_text(1.398, 3) == "1,398"


# --- Поток по HTTP --------------------------------------------------------------------------------------------------


def _hand(task: dict, quantity: int, minutes: int = 0) -> ProductionBox:
    """Монтажник сдал коробку финальной операции: N изделий — в «Ждут ОТК»."""
    with app.state.production_uow_factory() as uow:
        loaded = uow.production.get(UUID(task["id"]))
        final = loaded.final_operation
        moment = NOW + timedelta(minutes=minutes)
        box = ProductionBox(
            id=uuid4(), number=f"{abs(hash(moment)) % 999999:06d}-1", version=1, task_id=loaded.id, operation_id=final.id,
            item=loaded.item, operation_position=final.position, operator_id=UUID("10000000-0000-0000-0000-000000000002"),
            quantity=Decimal(quantity), consumed=Decimal(0), reserved=Decimal(0), status=BoxStatus.OPERATOR_CLOSED,
            created_at=moment, closed_at=moment, closed_by="Оператор")
        uow.boxes.save(box)
        uow.commit()
    return box


def _caliper(client):
    response = client.post("/api/production/instruments", json={
        "inventory_number": "СИ-020", "name": "Штангенциркуль ШЦ-I-150", "instrument_type": "Штангенциркуль",
        "verification_number": "ПВ-1", "verified_at": "2026-09-01T00:00:00", "verification_due": "2027-09-01T00:00:00"})
    assert response.status_code == 200, response.text
    return response.json()["instrument"]


def _coax_task(client, key, quantity=3):
    _as(QUALITY)
    return _launch(client, _coax_card(norm=NORM, config={"coax": {**COAX["coax"], "vswrControl": {"mode": "all"}}}),
                   key=key, quantity=quantity)


def _board(client):
    response = client.get("/api/production/qc/board")
    assert response.status_code == 200, response.text
    return response.json()


def _items(board, column):
    return [item for group in board["groups"] if group["column"] == column for item in group["items"]]


def _card(client, serial_id):
    response = client.get(f"/api/production/qc/items/{serial_id}")
    assert response.status_code == 200, response.text
    return response.json()


def _pass_manual_checks(client, serial_id, caliper):
    card = _card(client, serial_id)
    version = card["item"]["version"]
    for check in card["checks"]:
        if check["kind"] in ("vswr", "passport"):
            continue
        body = {"version": version, "result": "ok"}
        if check["kind"] == "dimensions":
            body["instrument_id"] = caliper["id"]
        response = client.post(f"/api/production/qc/items/{serial_id}/checks/{check['position']}", json=body)
        assert response.status_code == 200, response.text
        version = response.json()["version"]
    return version


def _decide(client, serial_id, version, decision, **extra):
    return client.post(f"/api/production/qc/items/{serial_id}/decision",
                       json={"version": version, "decision": decision, **extra})


def test_a_handed_box_opens_its_items_and_the_board_keeps_the_rest_out(production_api):  # noqa: F811
    client, _ = production_api
    task = _coax_task(client, "qc-items-1")
    _hand(task, 2)

    board = _board(client)

    waiting = _items(board, "waiting")
    assert [item["position"] for item in waiting] == [1, 2] and {item["state"] for item in waiting} == {"waiting"}
    group = next(group for group in board["groups"] if group["column"] == "waiting")
    assert group["kind"] == "items" and group["control"] == "КСВН каждое" and group["task"]["number"] == task["number"]
    card = _card(client, waiting[0]["serial_id"])
    assert card["item"]["can_check"] is True and card["item"]["attempt"] == 1
    assert [check["kind"] for check in card["checks"]] == ["visual", "dimensions", "vswr"]
    assert card["machine"]["link"].startswith("?section=machines&tab=vna&otk_serial=")
    # Карточка задания: все изделия плиткой — сданные «Ждёт ОТК», третье ещё не сдано; норма, ход замеров, номера.
    task_card = client.get(f"/api/production/qc/tasks/{task['id']}").json()
    assert card["nav"] == {"prev": None, "next": {"serial_id": waiting[1]["serial_id"], "short": waiting[1]["short"]},
                           "index": 1, "total": 3, "next_waiting": {"serial_id": waiting[1]["serial_id"], "short": waiting[1]["short"]}}
    assert card["executor_points"] == [] and all(isinstance(check["points"], list) and check["points"] for check in card["checks"])
    assert [(item["position"], item["state"], item["in_qc"], item["in_sample"]) for item in task_card["items"]] == [
        (1, "waiting", True, True), (2, "waiting", True, True), (3, "idle", False, True)]
    assert task_card["items_mode"] is True and task_card["norm"]["vswr_max"] == 1.35 and task_card["without_numbers"] == 0
    assert (task_card["vswr"]["measured"], task_card["vswr"]["total"]) == (0, 3) and task_card["measurements"] == []
    # Номера внутри задания взаимозаменяемы до решения: третий тоже можно взять, пока есть место в сданной коробке.
    third = client.get(f"/api/production/tasks/{task['id']}/serials").json()["serials"][2]
    assert _card(client, third["id"])["item"]["can_check"] is True
    for item in waiting:
        assert client.post(f"/api/production/qc/items/{item['serial_id']}/checks/1", json={"version": 0, "result": "ok"}).status_code == 200
    blocked = _card(client, third["id"])["item"]
    assert blocked["can_check"] is False and "не сдано" in blocked["blocked"]
    refused = client.post(f"/api/production/qc/items/{third['id']}/checks/1", json={"version": 0, "result": "ok"})
    assert refused.status_code == 422 and "не сдано" in refused.json()["detail"]


def test_accept_needs_every_required_check_and_a_passing_vswr_then_the_box_is_decided_by_items(production_api):  # noqa: F811
    client, _ = production_api
    task = _coax_task(client, "qc-items-2", quantity=2)
    box = _hand(task, 2)
    caliper = _caliper(client)
    analyser = _instrument(client)
    first, second = (item["serial_id"] for item in _items(_board(client), "waiting"))
    defects = _card(client, first)["defects"]
    assert {row["code"]: row["designation"] for row in defects}["5.8.1"] == "СТО ФРАК-003-2026"
    assert any(row["designation"] == "СТО ФРАК-001-2026" and row["code"].startswith("4.") for row in defects)

    # Брак второго изделия: номер брака, на доске — в «Брак и доработка»; партией коробку уже не принять.
    version = _pass_manual_checks(client, second, caliper)
    assert client.post("/api/production/vswr", json=_body(task, analyser, BAD, position=2)).status_code == 200
    rejected = _decide(client, second, version, "reject", defect_character="5.8.1 КСВН вне нормы",
                       defect_description="КСВН 1,42 > 1,35")
    assert rejected.status_code == 200 and rejected.json()["defect_number"].startswith("Б-")
    item_number = rejected.json()["defect_number"]
    board = _board(client)
    assert [item["serial_id"] for item in _items(board, "rejected")] == [second]
    progress = next(group["vswr"] for group in board["groups"] if group["kind"] == "items")
    assert (progress["mode"], progress["measured"], progress["total"], progress["failed"]) == ("all", 1, 2, 1)
    numeric = client.post(f"/api/production/boxes/{box.id}/qc", json={
        "version": 1, "accepted": 2, "rejected": 0, "defect_character": "", "defect_description": "", "instrument_ids": []})
    assert numeric.status_code == 422 and "по номерам" in numeric.json()["detail"]

    # Списание — решение «Ресурсного планирования»; коробка ждёт первое изделие.
    _as({"production": "edit"}, name="Мастер")
    disposed = client.post(f"/api/production/qc/items/{second}/disposition", json={
        "version": _items(board, "rejected")[0]["review_version"], "disposition": "Списание", "act_reference": "Акт 22.09-01"})
    assert disposed.status_code == 200, disposed.text
    with app.state.production_uow_factory() as uow:
        assert uow.session.scalar(select(ProductionQcInspectionRow).where(ProductionQcInspectionRow.box_id == box.id)) is None

    _as(QUALITY)
    card = _card(client, first)
    dimensions = next(check for check in card["checks"] if check["kind"] == "dimensions")
    refused = client.post(f"/api/production/qc/items/{first}/checks/{dimensions['position']}", json={"version": 0, "result": "ok"})
    assert refused.status_code == 422 and "СИ" in refused.json()["detail"]
    version = _pass_manual_checks(client, first, caliper)
    no_vswr = _decide(client, first, version, "accept")
    assert no_vswr.status_code == 422 and "КСВН не померен" in no_vswr.json()["detail"]
    assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=1)).status_code == 200
    stale = _decide(client, first, version - 1, "accept")
    assert stale.status_code == 409
    assert _decide(client, first, version, "accept").json()["state"] == "accepted"

    # Все изделия решены — коробка принята по номерам: брак с номером изделия, «Списание» того, кто списал.
    with app.state.production_uow_factory() as uow:
        inspection = uow.session.scalar(select(ProductionQcInspectionRow).where(ProductionQcInspectionRow.box_id == box.id))
        assert (inspection.accepted, inspection.rejected) == (1, 1)
        assert inspection.defect_number == item_number and "5.8.1" in inspection.defect_character
        decision = uow.session.scalar(select(ProductionQcDecisionRow).where(ProductionQcDecisionRow.inspection_id == inspection.id))
        assert (decision.disposition, decision.decided_by, decision.act_reference) == ("Списание", "Мастер", "Акт 22.09-01")
        statuses = {str(row.id): (row.status, row.current_box_id) for row in uow.session.scalars(select(ProductionSerialRow))}
        assert statuses[first] == ("Принято ОТК", box.id) and statuses[second] == ("Брак", box.id)
        assert uow.boxes.get(box.id).status is BoxStatus.CONFIRMED
    assert [item["serial_id"] for item in _items(_board(client), "accepted")] == [first, second]
    rejections = client.get("/api/production/qc/rejections").json()["rejections"]
    assert [row["status"] for row in rejections] == ["Решение принято"]


def _at(hours):
    app.dependency_overrides[shop_now] = lambda: NOW + timedelta(hours=hours)


def test_rework_goes_to_the_fitter_and_comes_back_as_a_new_attempt_with_a_fresh_measurement(production_api):  # noqa: F811
    client, operator_id = production_api
    task = _coax_task(client, "qc-items-3", quantity=1)
    _hand(task, 1)
    caliper = _caliper(client)
    analyser = _instrument(client)
    [serial_id] = [item["serial_id"] for item in _items(_board(client), "waiting")]
    assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=1)).status_code == 200
    version = _pass_manual_checks(client, serial_id, caliper)
    assert _decide(client, serial_id, version, "rework").status_code == 422
    assert _decide(client, serial_id, version, "rework", reason="усадка ТУТ с пузырём").status_code == 200
    assert [item["state"] for item in _items(_board(client), "rework")] == ["rework"]
    check = client.post(f"/api/production/qc/items/{serial_id}/checks/1", json={"version": 0, "result": "ok"})
    assert check.status_code == 422 and "доработке" in check.json()["detail"]
    # Изделие у монтажника: мерить его нельзя, пока он не сдал его после доработки.
    _at(1)
    between = _both([(1000, 1.11), (2400, 1.29), (3000, 1.19)])
    assert client.post("/api/production/vswr", json=_body(task, analyser, between, position=1, name="sn1b.s2p")).status_code == 422

    final = next(op for op in client.get(f"/api/production/tasks?task={task['id']}").json()["tasks"][0]["operations"] if op["final"])
    _as({"myops": "edit"}, name="Оператор")
    rework = client.get(f"/api/production/qc/rework?task_id={task['id']}&operation_id={final['id']}").json()["items"]
    assert [item["reason"] for item in rework] == ["усадка ТУТ с пузырём"]
    assert client.get(f"/api/production/qc/rework?task_id={task['id']}&operation_id={uuid4()}").json() == {
        "items": [], "box_rework": []}
    # Не участник задания нажать не может; мастер — может.
    refused = client.post(f"/api/production/my/serials/{serial_id}/rework-done")
    assert refused.status_code == 403 and "участник задания" in refused.json()["detail"]
    _at(2)
    _as({"myops": "edit", "production": "edit"}, name="Мастер")
    done = client.post(f"/api/production/my/serials/{serial_id}/rework-done")
    assert done.status_code == 200 and done.json()["attempt"] == 2
    assert client.post(f"/api/production/my/serials/{serial_id}/rework-done").status_code == 422

    _as(QUALITY)
    [waiting] = _items(_board(client), "waiting")
    assert (waiting["state"], waiting["attempt"]) == ("open", 2)
    card = _card(client, serial_id)
    assert card["vswr"] is None and all(check["result"] is None for check in card["checks"])
    # Карточка задания: замер прошлой попытки не показан — изделие снова к замеру.
    [tile] = client.get(f"/api/production/qc/tasks/{task['id']}").json()["items"]
    assert (tile["state"], tile["attempt"], tile["vswr"]) == ("open", 2, None)
    assert client.get(f"/api/production/qc/tasks/{task['id']}/vna-session").json() == {"sessions": []}
    version = _pass_manual_checks(client, serial_id, caliper)
    assert "КСВН не померен" in _decide(client, serial_id, version, "accept").json()["detail"]
    _at(3)
    fresh = _both([(1000, 1.12), (2400, 1.28), (3000, 1.18)])
    assert client.post("/api/production/vswr", json=_body(task, analyser, fresh, position=1, name="sn1c.s2p")).status_code == 200
    [tile] = client.get(f"/api/production/qc/tasks/{task['id']}").json()["items"]
    assert tile["vswr"]["max_vswr"] == 1.28
    assert _decide(client, serial_id, version, "accept").json()["state"] == "accepted"


def test_a_task_member_may_hand_back_a_reworked_item():
    from app.modules.production.qc_items import task_members
    from types import SimpleNamespace
    one, two, three = uuid4(), uuid4(), uuid4()
    task = SimpleNamespace(team=(one,), operations=(SimpleNamespace(operator_ids=(two,)), SimpleNamespace(operator_ids=())))
    assert task_members(task) == {one, two} and three not in task_members(task)


def test_scan_finds_the_item_by_its_factory_number_as_typed_on_a_latin_keyboard(production_api):  # noqa: F811
    client, _ = production_api
    task = _coax_task(client, "qc-items-4", quantity=1)
    with app.state.production_uow_factory() as uow:
        uow.session.execute(update(ProductionSerialRow).where(ProductionSerialRow.task_id == UUID(task["id"])).values(
            item_serial=3, product_designation="КБ1", factory_number="FRX.591K.3.КБ1.3"))
        uow.commit()

    found = client.get("/api/production/qc/scan", params={"q": "frx.591k.3.kb1.003"}).json()["items"]

    assert [item["factory_number"] for item in found] == ["FRX.591K.3.КБ1.3"]
    assert (found[0]["task_id"], found[0]["project"], found[0]["short"]) == (task["id"], "591K.3", ".КБ1.3")
    assert client.get("/api/production/qc/scan", params={"q": "FRX.591K.3.КВ1.3"}).json()["items"] == []
    _as({"myops": "view"}, name="Монтажник")
    assert client.get("/api/production/qc/board").status_code == 403


def test_a_harness_without_item_marks_is_checked_as_a_batch_box(production_api):  # noqa: F811
    client, _ = production_api
    _as(QUALITY)
    packing = [{"position": 1, "code": "BOX", "type": "box", "title": "Упаковка", "card": {
        "name": "Упаковка", "tooling": [], "steps": [{"kind": "Контроль", "text": "Прозвонить цепи тестером", "tolerance": ""}]}}]
    task = _launch(client, _coax_card(operations=packing, config=None, norm=None, index="КБ8"), key="qc-items-5", quantity=10)  # тираж КБ 10
    box = _hand(task, 10)

    [group] = _board(client)["groups"]

    assert group["kind"] == "batch" and group["box"]["id"] == str(box.id) and group["items"] == []


def test_the_database_refuses_a_second_open_attempt_and_a_reject_without_its_number(production_api):  # noqa: F811
    client, _ = production_api
    task = _coax_task(client, "qc-items-6", quantity=1)
    with app.state.production_uow_factory() as uow:
        serial = uow.session.scalar(select(ProductionSerialRow).where(ProductionSerialRow.task_id == UUID(task["id"])))
        serial_id = serial.id

    def insert(**values):
        with app.state.production_uow_factory() as uow:
            uow.session.add(ProductionQcReviewRow(**{
                "id": uuid4(), "serial_id": serial_id, "attempt": 1, "state": "open", "version": 1, "opened_at": NOW,
                **values}))
            uow.session.flush()
            uow.commit()

    insert()
    for values in ({"attempt": 2}, {"attempt": 3, "state": "rejected", "decided_at": NOW, "inspector_id": UUID(int=1)},
                   {"attempt": 4, "state": "closed"}, {"attempt": 0, "state": "accepted"}):
        with pytest.raises(IntegrityError):
            insert(**values)
    with app.state.production_uow_factory() as uow:
        with pytest.raises(IntegrityError):
            uow.session.execute(update(ProductionSerialRow).where(ProductionSerialRow.id == serial_id).values(status="Потерян"))
            uow.session.flush()


def test_a_held_bench_pass_is_not_accepted_by_hand_until_the_controller_confirms_it(production_api):  # noqa: F811
    """СТО ФРАК-002 (#1151, review #1161): a «Годно» through an adapter without confirmed maker data waits for the
    controller — «Годен» on the ОТК card is refused with the reason; after the confirmation it is accepted."""
    from tests.workflows.test_coax_vswr_api import _confirm_held, _hold

    client, _ = production_api
    task = _coax_task(client, "qc-items-held", quantity=1)
    _hand(task, 1)
    caliper = _caliper(client)
    analyser = _instrument(client)
    [serial_id] = (item["serial_id"] for item in _items(_board(client), "waiting"))
    version = _pass_manual_checks(client, serial_id, caliper)
    assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=1)).status_code == 200
    _hold(task)
    refused = _decide(client, serial_id, version, "accept")
    assert refused.status_code == 422 and "нужно подтверждение контролёра" in refused.json()["detail"], refused.text
    _confirm_held(task)
    accepted = _decide(client, serial_id, version, "accept")
    assert accepted.status_code == 200 and accepted.json()["state"] == "accepted", accepted.text


def test_checklist_criterion_lists_a_repeated_operation_step_once():
    # Оба конца сборки (оп. 3 и оп. 7) несут одинаковый контроль — в критерии он один раз, основание называет обе операции.
    step = {"text": "Проверить пайку под лупой", "tolerance": ""}
    visual = {"kind": "visual", "title": "Внешний осмотр", "method": "", "tools": ["Лупа 4×"],
              "items": [{"operation": "3. Пайка", **step}, {"operation": "7. Пайка", **step},
                        {"operation": "7. Пайка", "text": "Флюса нет", "tolerance": ""}]}
    row = next(item for item in build_checklist(ChecklistFacts(checks=(visual,))) if item.kind == "visual")
    assert row.criterion == "Проверить пайку под лупой; Флюса нет"
    assert "3" in row.source and "7" in row.source


def test_executor_controls_leave_the_otk_points_and_are_listed_apart():
    # 831К-подобные шаги ЭТК: контроль исполнителя (пробные образцы, «исполнителем — 100 %», «через каждые 50 шт.», первая
    # сборка партии) ОТК не повторяет; шаг с «;» внутри остаётся одним пунктом.
    executor = ["Проверить с лупой пробные образцы: рез ровный",
                "Проверить каждое паяное соединение (исполнителем — 100 %): галтель вогнутая",
                "Контролировать исполнителем длину через каждые 50 шт., после замены бухты",
                "Измерить штангенциркулем гильзу — на первой сборке партии и далее через каждые 50–100 шт.",
                "Проверить длину L пробных образцов (тестовый рез) линейкой"]
    assert all(is_executor_control(text) for text in executor)
    assert not is_executor_control("Проверить диэлектрик кабеля: оплавления и вспучивания нет.")
    # «Пробник» (прозвонка) — проверка ОТК, не пробный образец исполнителя.
    assert not is_executor_control("Прозвонить цепи пробником: обрыва и КЗ нет")
    assert not is_executor_control("Проверить пробником мультиметра каждую цепь")
    visual = {"kind": "visual", "title": "Внешний осмотр", "method": "", "tools": ["Лупа 4×"], "items": [
        {"operation": "1. Резка", "text": executor[0], "tolerance": ""},
        {"operation": "3. Пайка", "text": "Диэлектрик без порезов; экран без бахромы", "tolerance": ""},
        {"operation": "7. Пайка", "text": "Диэлектрик без порезов; экран без бахромы", "tolerance": ""},
        {"operation": "3. Пайка", "text": executor[1], "tolerance": ""},
        {"operation": "8. Пайка", "text": "Гильза не проворачивается от руки", "tolerance": ""}]}
    dimensions = {"kind": "dimensions", "title": "Размеры", "method": "", "tools": ["Рулетка"], "items": [
        {"operation": "1. Резка", "text": executor[2], "tolerance": "по КД"},
        {"operation": "5. Обжим", "text": executor[3], "tolerance": "HEX 5,41 мм"},
        {"operation": "1. Резка", "text": executor[4], "tolerance": "±5 мм"},
        {"operation": "1. Резка", "text": "Длина отрезка", "tolerance": "500 ± 5 мм"}]}
    facts = ChecklistFacts(checks=(visual, dimensions), length_mm=500)
    rows = build_checklist(facts)
    # Один шаг — один пункт (по «;» не режется), повтор двух концов — один раз; в критерии нет контроля исполнителя.
    assert rows[0].criterion == "Диэлектрик без порезов; экран без бахромы; Гильза не проворачивается от руки"
    assert rows[1].criterion == "Длина отрезка 500 ± 5 мм"
    assert rows[0].source.startswith("ЭТК оп. 3, 7, 8") and "оп. 1" not in rows[0].source
    points = checklist_points(facts)
    assert points.by_kind["visual"] == ["Диэлектрик без порезов; экран без бахромы", "Гильза не проворачивается от руки"]
    assert points.by_kind["dimensions"] == ["Длина отрезка 500 ± 5 мм"]
    assert points.executor == [executor[0], executor[1], f"{executor[2]} по КД", f"{executor[3]} HEX 5,41 мм",
                               f"{executor[4]} ±5 мм"]


def test_a_check_with_only_executor_steps_falls_back_to_the_default_points():
    visual = {"kind": "visual", "title": "Внешний осмотр", "method": "", "tools": [],
              "items": [{"operation": "2. Пайка", "text": "Проверить пробные образцы", "tolerance": ""}]}
    facts = ChecklistFacts(checks=(visual,))
    assert checklist_points(facts).by_kind["visual"] == ["без типовых дефектов операций по СТО"]
    assert checklist_points(facts).executor == ["Проверить пробные образцы"]


def test_use_as_is_is_allowed_only_for_minor_coded_defects():
    """QUALITY-M02, СТО ФРАК-001-2026 п. 5.3.7: значительный (как и критический) дефект — «как есть» нельзя, с пунктом СТО
    в причине; только малозначительные дефекты с кодом раздела 4 — можно."""
    from app.modules.production.qc_items import QcReview, ReviewDefect, ReviewState, use_as_is_refusal

    review = QcReview(id=uuid4(), serial_id=uuid4(), attempt=1, state=ReviewState.REJECTED, version=2, etk_revision=None,
                      opened_at=NOW, checks=(), defect_number="Б-000007-1")
    minor = ReviewDefect(1, "4.6.16", "Трубка-маркер: следы красящей ленты", "Малозначительный", "у конца А")
    significant = ReviewDefect(2, "5.6.7", "Перекос разъёма", "Значительный", "конец Б")
    refusal = use_as_is_refusal(review, (minor, significant), None)
    assert "Б-000007-1" in refusal and "5.6.7 Перекос разъёма — значительный" in refusal and "п. 5.3.7" in refusal
    assert "Доработка" in refusal and "Списание" in refusal
    assert use_as_is_refusal(review, (minor,), None) == ""
    assert "без кода и класса СТО" in use_as_is_refusal(review, (), None)


def _scan(client, text):
    return client.get("/api/production/qc/scan", params={"q": text}).json()


def test_scan_finds_a_box_by_its_code_and_number_and_names_its_state(production_api):  # noqa: F811
    """Обход 26.12 quality-10: коробка сканируется на доске ОТК, а не только в окне своего проекта."""
    client, _ = production_api
    _as(QUALITY)
    task = _coax_task(client, "qc-scan-box", quantity=2)
    box = _hand(task, 2)
    with app.state.production_uow_factory() as uow:
        row = uow.session.get(ProductionBoxRow, box.id)
        row.code = "614К.1·КБ2·26.12·С01·3"
        number = row.number = format_box_number(7)
        uow.commit()

    [found] = _scan(client, "614К.1·КБ2·26.12·С01·3")["boxes"]
    assert (found["box_id"], found["task_id"], found["project"], found["number"], found["state"]) == (
        str(box.id), task["id"], task["project"], number, "waiting")
    # Разделитель «·» на клавиатуре не набрать; номер коробки — тоже её подпись.
    assert [item["box_id"] for item in _scan(client, "614к.1 кб2 26.12 с01 3")["boxes"]] == [str(box.id)]
    assert [item["box_id"] for item in _scan(client, number)["boxes"]] == [str(box.id)]
    assert _scan(client, "614К.1·КБ2·26.12·С01·4") == {"items": [], "boxes": []}
    assert _scan(client, "") == {"items": [], "boxes": []}

    for status, state in (("Открыта", "not_handed"), ("Возвращена", "not_handed"), ("Израсходована", "closed")):
        with app.state.production_uow_factory() as uow:
            uow.session.get(ProductionBoxRow, box.id).status = status
            uow.commit()
        assert _scan(client, number)["boxes"][0]["state"] == state


def test_scan_of_a_box_of_a_closed_project_and_of_an_inspected_box_is_still_found(production_api):  # noqa: F811
    client, _ = production_api
    _as(QUALITY)
    task = _coax_task(client, "qc-scan-closed", quantity=1)
    box = _hand(task, 1)
    with app.state.production_uow_factory() as uow:
        uow.session.get(ProductionTaskRow, UUID(task["id"])).status = "Отменено"
        number = uow.session.get(ProductionBoxRow, box.id).number = format_box_number(8)
        uow.commit()
    assert _board(client)["projects"] == []
    assert [(item["project"], item["state"]) for item in _scan(client, number)["boxes"]] == [(task["project"], "waiting")]

    with app.state.production_uow_factory() as uow:
        inspector = uow.session.scalar(select(IdentityUserRow.id))
        uow.session.add(ProductionQcInspectionRow(
            id=uuid4(), box_id=box.id, inspector_id=inspector, inspected_at=NOW, accepted=1, rejected=0,
            defect_number=None, defect_character="", defect_description=""))
        uow.commit()
    assert _scan(client, number)["boxes"][0]["state"] == "inspected"
