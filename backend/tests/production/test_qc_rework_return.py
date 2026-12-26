"""Возврат доработки брака коробки ОТК (план «ОТК: возврат доработки по коробке», шаг T2, `qc_pieces.py`): «Доработка»
выдаёт штуки монтажнику, «Сдать после доработки» по номерам — коробка R без сдач, ОТК принимает её как любую коробку,
«Использовать как есть» — новая коробка C, «Исправить решение» — только для штук в созданном решением состоянии.
Каждый счёт доски, карточки проекта и карточки задания до выдачи в доработку и после повторной приёмки — тот же,
кроме деления брак / принято."""

from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, update

from app.main import app
from app.modules.production.domain import ProductionValidationError
from app.modules.production.execution import _made
from app.modules.production.infrastructure import (
    ProductionBoxRow,
    ProductionOutputRow,
    ProductionQcDecisionRow,
    ProductionQcInspectionRow,
    ProductionQcRejectedPieceRow,
    ProductionSerialRow,
    ProductionTaskRow,
)
from app.modules.production.qc_pieces import (
    CLOSED_REFUSALS,
    SCRAPPED_BY_BOX,
    PieceOutcome,
    RejectedPiece,
    box_reject_refusal,
)
from app.shared.clock import shop_now
from app.shared.persistence import AuditEventRow, OutboxMessageRow
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_qc_board_projects import _kb, _project, _task, file_api  # noqa: F401
from tests.production.test_qc_items import _board, _hand
from tests.workflows.test_coax_vswr_api import GOOD, NOW, _as, _body, _both, _instrument

MASTER = {"production": "edit", "myops": "edit", "quality": "edit"}
QUALITY = {"quality": "edit", "production": "edit"}
LENGTH = "4.1.1 Длина провода"      # критический по СТО — «как есть» нельзя
MINOR = "4.6.16 Маркировка"           # малозначительный по СТО — «как есть» можно


def _at(minutes: int) -> None:
    app.dependency_overrides[shop_now] = lambda: NOW + timedelta(minutes=minutes)


def _final(task) -> UUID:
    with app.state.production_uow_factory() as uow:
        return uow.production.get(UUID(task["id"])).final_operation.id


def _made_box(client, task, quantity) -> dict:
    """Коробка B со сдачей (строки `production_outputs`): ввод готовых мастером на финальной операции."""
    _as(MASTER, name="Мастер")
    response = client.post(f"/api/production/tasks/{task['id']}/operations/{_final(task)}/manual-output",
                           json={"good_quantity": quantity, "fill_inputs": True})
    assert response.status_code == 200, response.text
    return response.json()["box"]


def _qc(client, box_id, version, accepted, rejected, character=LENGTH):
    _as(QUALITY)
    return client.post(f"/api/production/boxes/{box_id}/qc", json={
        "version": version, "accepted": accepted, "rejected": rejected,
        "defect_character": character if rejected else "", "defect_description": "короче на 5 мм" if rejected else "",
        "instrument_ids": []})


def _reject(client, task, accepted, rejected, character=LENGTH, minutes=0) -> str:
    box = _hand(task, accepted + rejected, minutes=minutes)
    response = _qc(client, box.id, 1, accepted, rejected, character)
    assert response.status_code == 200, response.text
    return response.json()["inspection_id"]


def _pieces(client, inspection) -> dict:
    _as(MASTER, name="Мастер")
    response = client.get(f"/api/production/qc/rejections/{inspection}/pieces")
    assert response.status_code == 200, response.text
    return response.json()


def _decide(client, inspection, disposition, act="Акт 22.12-1", version=None):
    _as(MASTER, name="Мастер")
    body = {"disposition": disposition, "act_reference": act}
    if version is not None:
        body["version"] = version
    return client.post(f"/api/production/qc/rejections/{inspection}/decide", json=body)


def _hand_in(client, inspection, numbers, version=None, permissions=None):
    _as(permissions or MASTER, name="Мастер")
    version = version or _pieces(client, inspection)["version"]
    _as(permissions or MASTER, name="Мастер")
    return client.post(f"/api/production/qc/rejections/{inspection}/rework-hand-in",
                       json={"numbers": numbers, "version": version})


def _replace(client, inspection, disposition, act="Акт 22.12-9 (исправление)", version=None):
    version = version or _pieces(client, inspection)["version"]
    _as(MASTER, name="Мастер")
    return client.post(f"/api/production/qc/rejections/{inspection}/replace-decision",
                       json={"disposition": disposition, "act_reference": act, "version": version})


def _serials(task) -> dict[int, SimpleNamespace]:
    with app.state.production_uow_factory() as uow:
        return {row.position: SimpleNamespace(id=row.id, number=row.factory_number or row.serial_number,
                                              status=row.status, box=row.current_box_id)
                for row in uow.session.scalars(select(ProductionSerialRow).where(
                    ProductionSerialRow.task_id == UUID(task["id"])))}


def _rows(inspection) -> dict[UUID, SimpleNamespace]:
    with app.state.production_uow_factory() as uow:
        return {row.serial_id: SimpleNamespace(outcome=row.outcome, released=row.released_at is not None,
                                               box=row.rework_box_id, closed_by=row.closed_by)
                for row in uow.session.scalars(select(ProductionQcRejectedPieceRow).where(
                    ProductionQcRejectedPieceRow.inspection_id == UUID(inspection)))}


def _rejected_positions(task, inspection) -> list[int]:
    rows = _rows(inspection)
    return sorted(position for position, serial in _serials(task).items() if serial.id in rows)


def _card_defects(task) -> int:
    from app.workflows.project_now import read_defects

    with app.state.production_uow_factory() as uow:
        tasks = [uow.production.get(UUID(task["id"]))]
    return sum(read_defects(app.state.production_uow_factory, tasks).values())


def _events(event_type) -> list[SimpleNamespace]:
    with app.state.production_uow_factory() as uow:
        return [SimpleNamespace(aggregate_id=row.aggregate_id, details=dict(row.details or {}))
                for row in uow.session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == event_type)
                                               .order_by(AuditEventRow.occurred_at))]


def _printing() -> list[str]:
    with app.state.production_uow_factory() as uow:
        return sorted(row.payload["box_id"] for row in uow.session.scalars(select(OutboxMessageRow).where(
            OutboxMessageRow.topic == "production.qc_box_accepted")))


def _snapshot(client, task, project) -> dict:
    """Всё, что показывают доска ОТК (строка КБ), карточка проекта («Брак» КБ) и карточка задания (факт и остатки
    операций, «Сдано»); плюс сдачи и «сделано» (`execution._made`)."""
    _as(QUALITY)
    kb = _kb(_project(_board(client), project), "КБ1")
    _as(MASTER, name="Мастер")
    card = client.get("/api/production/tasks", params={"task": task["id"]}).json()["tasks"][0]
    with app.state.production_uow_factory() as uow:
        outputs = list(uow.outputs.active_for_tasks((UUID(task["id"]),)))
        rows = uow.session.scalar(select(func.count()).select_from(ProductionOutputRow).where(
            ProductionOutputRow.task_id == UUID(task["id"])))
    return {
        "board": {**kb["counts"], "done": kb["done"]},
        "card_defects": _card_defects(task),
        "task": {"status": card["status"], "delivered": card["delivered"], "operations": [
            {key: operation[key] for key in ("final", "fact", "state", "reachable_quantity", "lost", "waiting_rework",
                                             "wip")}
            for operation in card["operations"]]},
        "outputs": rows, "made": sum((_made(item) for item in outputs), Decimal(0)),
    }


# --- полный путь и неизменность счёта --------------------------------------------------------------------------------


def test_a_reworked_piece_comes_back_and_every_count_is_the_same_but_the_reject_accepted_split(production_api):  # noqa: F811
    client, _ = production_api
    task = _task(client, "730К.1", "КБ1", quantity=4, vswr="none")
    box = _made_box(client, task, 4)
    response = _qc(client, box["id"], box["version"], 3, 1)
    assert response.status_code == 200, response.text
    inspection = response.json()["inspection_id"]
    (position,) = _rejected_positions(task, inspection)
    before = _snapshot(client, task, "730К.1")
    assert (before["board"]["rejected"], before["board"]["accepted"], before["card_defects"]) == (1, 3, 1)

    # «Доработка»: изделие у монтажника — «На доработке», без коробки; строка открыта с моментом выдачи.
    _at(60)
    decided = _decide(client, inspection, "Доработка", version=_pieces(client, inspection)["version"])
    assert decided.status_code == 200, decided.text
    serial = _serials(task)[position]
    assert (serial.status, serial.box) == ("На доработке", None)
    assert _rows(inspection)[serial.id].released and _rows(inspection)[serial.id].outcome is None
    mid = _snapshot(client, task, "730К.1")
    assert (mid["board"]["rework"], mid["board"]["rejected"], mid["board"]["done"], mid["card_defects"]) == (1, 0, False, 0)
    assert mid["outputs"] == before["outputs"] and mid["made"] == before["made"]

    # «Мои задания»: штука брака коробки — отдельным списком; сдать её по одному нельзя.
    _as(MASTER, name="Мастер")
    rework = client.get("/api/production/qc/rework", params={"task_id": task["id"], "operation_id": str(_final(task))})
    assert rework.json()["items"] == []
    (listed,) = rework.json()["box_rework"]
    assert listed["inspection_id"] == inspection and [item["serial_id"] for item in listed["items"]] == [str(serial.id)]
    one = client.post(f"/api/production/my/serials/{serial.id}/rework-done")
    assert one.status_code == 422 and "по браку коробки" in one.json()["detail"]

    # «Сдать после доработки» по номеру: коробка R финальной операции, без сдач.
    _at(120)
    handed = _hand_in(client, inspection, [serial.number], version=listed["version"])
    assert handed.status_code == 200, handed.text
    box_r = handed.json()["box"]
    assert (handed.json()["handed"], handed.json()["rest"], box_r["quantity"], box_r["status"]) == (
        1, 0, "1", "Закрыта оператором")
    assert (_serials(task)[position].status, str(_serials(task)[position].box)) == ("В работе", box_r["id"])
    assert _rows(inspection)[serial.id].box == UUID(box_r["id"])
    waiting = _snapshot(client, task, "730К.1")
    assert (waiting["board"]["waiting"], waiting["board"]["rework"]) == (1, 0)
    assert waiting["outputs"] == before["outputs"] and waiting["made"] == before["made"]
    _as(QUALITY)
    (group,) = [item for item in _board(client)["groups"] if item["key"] == f"box:{box_r['id']}"]
    assert group["box"]["rework_of"] == [_pieces(client, inspection)["defect_number"]]

    # ОТК принимает коробку R, как любую коробку партией: штука принята, строка журнала — `accepted`.
    _at(180)
    accepted = _qc(client, box_r["id"], box_r["version"], 1, 0)
    assert accepted.status_code == 200, accepted.text
    assert (_serials(task)[position].status, _rows(inspection)[serial.id].outcome) == ("Принято ОТК", "accepted")
    after = _snapshot(client, task, "730К.1")

    # Неизменность: всё то же, кроме деления брак / принято (и штук, принятых ОТК и ждущих склада ГП, — wip.ok).
    split = {("board", "accepted"): (3, 4), ("board", "rejected"): (1, 0), ("board", "done"): (False, True),
             ("card_defects",): (1, 0)}
    for path, (old, new) in split.items():
        assert _get(before, path) == old and _get(after, path) == new, path
        _put(before, path, None)
        _put(after, path, None)
    final = next(index for index, item in enumerate(before["task"]["operations"]) if item["final"])
    assert (before["task"]["operations"][final]["wip"]["ok"], after["task"]["operations"][final]["wip"]["ok"]) == (
        "3", "4")
    before["task"]["operations"][final]["wip"] = after["task"]["operations"][final]["wip"] = None
    assert after == before
    # Печать паспортов — обычным событием приёмки коробки (B и R), больше ничего.
    assert _printing() == sorted([box["id"], box_r["id"]])


def _get(data, path):
    for key in path:
        data = data[key]
    return data


def _put(data, path, value):
    for key in path[:-1]:
        data = data[key]
    data[path[-1]] = value


def test_a_partial_hand_in_leaves_the_rest_owed_until_it_is_scrapped(production_api):  # noqa: F811
    client, _ = production_api
    task = _task(client, "730К.2", "КБ1", quantity=3, vswr="none")
    inspection = _reject(client, task, 1, 2)
    first, second = _rejected_positions(task, inspection)
    assert _decide(client, inspection, "Доработка").status_code == 200
    serials = _serials(task)
    handed = _hand_in(client, inspection, [serials[first].number])
    assert handed.status_code == 200, handed.text
    assert handed.json()["rest"] == 1
    view = _pieces(client, inspection)
    assert view["counts"]["rework"] == 1 and view["counts"]["rechecking"] == 1
    assert {item["position"]: item["state"] for item in view["pieces"]} == {first: "rechecking", second: "rework"}
    kb = _kb(_project(_board(client), "730К.2"), "КБ1")
    assert (kb["counts"]["waiting"], kb["counts"]["rework"], kb["done"]) == (1, 1, False)
    # «Списать остаток доработки»: штука с доработки — снова «Брак» в коробке B; сданная — ждёт ОТК в коробке R.
    _as(MASTER, name="Мастер")
    scrapped = client.post(f"/api/production/qc/rejections/{inspection}/scrap-rework-rest",
                           json={"pieces": 1, "reason": "Не восстанавливается"})
    assert scrapped.status_code == 200, scrapped.text
    with app.state.production_uow_factory() as uow:
        box_b = uow.session.scalar(select(ProductionQcInspectionRow.box_id).where(
            ProductionQcInspectionRow.id == UUID(inspection)))
    serials = _serials(task)
    assert (serials[second].status, serials[second].box) == ("Брак", box_b)
    assert (serials[first].status, str(serials[first].box)) == ("В работе", handed.json()["box"]["id"])
    accepted = _qc(client, handed.json()["box"]["id"], handed.json()["box"]["version"], 1, 0)
    assert accepted.status_code == 200, accepted.text
    kb = _kb(_project(_board(client), "730К.2"), "КБ1")
    assert (kb["counts"]["accepted"], kb["counts"]["scrapped"], kb["counts"]["waiting"], kb["done"]) == (2, 1, 0, True)


# --- отказы «Сдать после доработки» ----------------------------------------------------------------------------------


def test_hand_in_refuses_with_a_sentence_naming_the_number(production_api):  # noqa: F811
    client, _ = production_api
    task = _task(client, "730К.3", "КБ1", quantity=4, vswr="none")
    inspection = _reject(client, task, 2, 2)
    stranger = _task(client, "730К.4", "КБ1", quantity=1, vswr="none")
    first, second = _rejected_positions(task, inspection)
    good = next(position for position in _serials(task) if position not in (first, second))
    serials = _serials(task)
    early = _hand_in(client, inspection, [serials[first].number])
    assert early.status_code == 422 and "решением «Доработка»" in early.json()["detail"]
    assert _decide(client, inspection, "Доработка").status_code == 200

    cases = [
        ([serials[first].number, serials[second].number, serials[good].number], "на доработке 2 шт, а номеров 3"),
        ([serials[good].number], f"Изделие {serials[good].number} не забраковано"),
        ([_serials(stranger)[1].number], f"Изделие {_serials(stranger)[1].number} — из задания {stranger['number']}"),
        (["FRX.999К.КБ9.77"], "Изделия FRX.999К.КБ9.77 нет в задании"),
        ([serials[first].number, serials[first].number.lower()], "указано дважды"),
        (["  "], "Укажите номера"),
    ]
    for numbers, text in cases:
        refused = _hand_in(client, inspection, numbers)
        assert refused.status_code == 422 and text in refused.json()["detail"], (numbers, refused.text)
    stale = _hand_in(client, inspection, [serials[first].number], version="0" * 16)
    assert stale.status_code == 409 and "изменился" in stale.json()["detail"]
    alien = _hand_in(client, inspection, [serials[first].number], permissions={"myops": "edit"})
    assert alien.status_code == 403
    assert all(row.box is None for row in _rows(inspection).values())   # ни одна попытка ничего не записала
    with app.state.production_uow_factory() as uow:
        assert uow.session.scalar(select(func.count()).select_from(ProductionBoxRow).where(
            ProductionBoxRow.task_id == UUID(task["id"]))) == 1

    handed = _hand_in(client, inspection, [serials[first].number])
    assert handed.status_code == 200, handed.text
    again = _hand_in(client, inspection, [serials[first].number])
    assert again.status_code == 422 and "уже сдано после доработки" in again.json()["detail"]


def test_an_item_level_rework_done_cannot_take_a_box_reject_piece_even_past_the_route(production_api):  # noqa: F811
    """Ограничение, а не проверка экрана: `set_serial_status` не меняет изделие с открытой строкой журнала брака."""
    from app.modules.production.application import ConcurrentProductionUpdate
    from app.modules.production.qc_items import rework_done
    from tests.factories import Actor
    from tests.production.test_api import MASTER_ID

    client, _ = production_api
    task = _task(client, "730К.5", "КБ1", quantity=2, vswr="none")
    inspection = _reject(client, task, 1, 1)
    assert _decide(client, inspection, "Доработка").status_code == 200
    (position,) = _rejected_positions(task, inspection)
    with pytest.raises(ConcurrentProductionUpdate):
        rework_done(_serials(task)[position].id, Actor(id=MASTER_ID, name="Мастер", department="Производство"), NOW,
                    app.state.production_uow_factory(), checklist=(), etk_revision=None, privileged=True)
    assert _serials(task)[position].status == "На доработке"


def test_a_kb_by_items_only_by_its_etk_hands_in_and_is_accepted_by_box(production_api):  # noqa: F811
    """Ревью #1573, круг 3, п. 2: КБ «по изделиям» только по ЭТК (КСВН каждого изделия, попыток ОТК ещё нет). Раз
    «Доработка» принята, дорога есть: сдача после доработки (штука на доработке не меряется), на доске ОТК коробка R —
    своей группой, мест изделиям она не даёт; замер в R, приёмка коробкой — КБ готов."""
    client, _ = production_api
    task = _task(client, "730К.6", "КБ1", quantity=3, vswr="all")
    inspection = _reject(client, task, 0, 2)
    assert _decide(client, inspection, "Доработка").status_code == 200
    handed = _hand_in(client, inspection, [_serials(task)[position].number for position in (1, 2)])
    assert handed.status_code == 200, handed.text
    box_r = handed.json()["box"]
    _as(QUALITY)
    board = _board(client)
    (group,) = [item for item in board["groups"] if item["column"] == "waiting"]   # изделие № 3 не сдано — не «ждёт»
    assert (group["kind"], group["box"]["id"], group["box"]["rework_of"]) == (
        "batch", box_r["id"], [_pieces(client, inspection)["defect_number"]])
    counts = _kb(_project(board, "730К.6"), "КБ1")["counts"]
    assert (counts["waiting"], counts["idle"], counts["rework"]) == (2, 1, 0)

    assert _qc(client, box_r["id"], box_r["version"], 2, 0).status_code == 409   # замера после доработки нет
    _at(60)
    analyser = _instrument(client)
    for position in (1, 2):
        measured = client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=position,
                                                                  name=f"r{position}.csv"))
        assert measured.status_code == 200, measured.text
    accepted = _qc(client, box_r["id"], box_r["version"], 2, 0)
    assert accepted.status_code == 200, accepted.text
    assert {_serials(task)[position].status for position in (1, 2)} == {"Принято ОТК"}
    counts = _kb(_project(_board(client), "730К.6"), "КБ1")["counts"]
    assert (counts["accepted"], counts["waiting"], counts["idle"]) == (2, 0, 1)


# --- коробка R: снова брак ---------------------------------------------------------------------------------------------


def test_box_r_rejected_again_opens_a_new_reject_with_its_own_number(file_api):  # noqa: F811
    """`file_api`: у StaticPool второй брак получил бы тот же Б-номер (откат чтения ЭТК в проверке приёмки)."""
    client, _ = file_api
    task = _task(client, "731К.1", "КБ1", quantity=2, vswr="none")
    inspection = _reject(client, task, 1, 1)
    (position,) = _rejected_positions(task, inspection)
    assert _decide(client, inspection, "Доработка").status_code == 200
    handed = _hand_in(client, inspection, [_serials(task)[position].number])
    box_r = handed.json()["box"]
    again = _qc(client, box_r["id"], box_r["version"], 0, 1)
    assert again.status_code == 200, again.text
    second = again.json()["inspection_id"]
    serial = _serials(task)[position]
    assert (serial.status, str(serial.box)) == ("Брак", box_r["id"])
    assert _rows(inspection)[serial.id].outcome == "rejected_again"
    assert _rows(second)[serial.id].outcome is None
    assert again.json()["defect_number"] != _pieces(client, inspection)["defect_number"]
    kb = _kb(_project(_board(client), "731К.1"), "КБ1")
    assert (kb["counts"]["rejected"], kb["counts"]["accepted"], kb["done"]) == (1, 1, False)
    assert _card_defects(task) == 1
    # Снова брак — опять «Доработка» уже по браку коробки R.
    assert _decide(client, second, "Доработка").status_code == 200
    assert _serials(task)[position].status == "На доработке"


# --- «Использовать как есть» -----------------------------------------------------------------------------------------


def _box_b(inspection) -> tuple:
    with app.state.production_uow_factory() as uow:
        box_id = uow.session.scalar(select(ProductionQcInspectionRow.box_id).where(
            ProductionQcInspectionRow.id == UUID(inspection)))
        row = uow.session.get(ProductionBoxRow, box_id)
        return tuple(getattr(row, name) for name in ("id", "version", "quantity", "rejected", "consumed", "status"))


def test_use_as_is_accepts_the_pieces_in_a_new_box_c_and_leaves_box_b_untouched(file_api):  # noqa: F811
    client, _ = file_api
    task = _task(client, "732К.1", "КБ1", quantity=3, vswr="none")
    inspection = _reject(client, task, 1, 2, character=MINOR)
    box_b = _box_b(inspection)
    decided = _decide(client, inspection, "Использовать как есть", act="Акт допуска 22.12-3")
    assert decided.status_code == 200, decided.text
    assert _box_b(inspection) == box_b
    rows = _rows(inspection)
    assert {row.outcome for row in rows.values()} == {"conceded"}
    with app.state.production_uow_factory() as uow:
        statuses = {row.status for row in uow.session.scalars(select(ProductionSerialRow).where(
            ProductionSerialRow.id.in_(list(rows))))}
        (box_c,) = uow.session.scalars(select(ProductionSerialRow.current_box_id).where(
            ProductionSerialRow.id.in_(list(rows))).distinct())
        concession = uow.session.scalar(select(ProductionQcInspectionRow).where(ProductionQcInspectionRow.box_id == box_c))
        box_row = uow.session.get(ProductionBoxRow, box_c)
        outputs = uow.session.scalar(select(func.count()).select_from(ProductionOutputRow).where(
            ProductionOutputRow.output_box_id == box_c))
        found = (concession.accepted, concession.rejected, box_row.status, box_row.quantity, outputs)
        text = concession.defect_description
    assert statuses == {"Принято ОТК"} and box_c != box_b[0]
    assert found == (2, 0, "Подтверждена", Decimal(2), 0)
    number = _pieces(client, inspection)["defect_number"]
    assert text == f"Допуск по браку {number}: Акт допуска 22.12-3"
    (event,) = _events("production.qc_rejection_decided")
    assert event.details["concession_box"] and event.details["pieces"] == 2
    assert str(box_c) in _printing()   # паспорта — обычным событием приёмки коробки
    kb = _kb(_project(_board(client), "732К.1"), "КБ1")
    assert (kb["counts"]["accepted"], kb["counts"]["scrapped"], kb["counts"]["rejected"], kb["done"]) == (3, 0, 0, True)
    assert _card_defects(task) == 0


def test_use_as_is_refused_by_its_guard_writes_nothing(file_api):  # noqa: F811
    client, _ = file_api
    task = _task(client, "732К.2", "КБ1", quantity=2, vswr="none")
    inspection = _reject(client, task, 1, 1, character=LENGTH)
    refused = _decide(client, inspection, "Использовать как есть")
    assert refused.status_code == 409 and "нельзя" in refused.json()["detail"]
    assert {row.outcome for row in _rows(inspection).values()} == {None}
    with app.state.production_uow_factory() as uow:
        assert uow.session.scalar(select(func.count()).select_from(ProductionQcDecisionRow)) == 0
        assert uow.session.scalar(select(func.count()).select_from(ProductionBoxRow).where(
            ProductionBoxRow.task_id == UUID(task["id"]))) == 1


# --- «Исправить решение» ---------------------------------------------------------------------------------------------


def test_rework_to_scrap_moves_only_the_pieces_still_on_rework(production_api):  # noqa: F811
    client, _ = production_api
    task = _task(client, "733К.1", "КБ1", quantity=3, vswr="none")
    inspection = _reject(client, task, 1, 2)
    first, second = _rejected_positions(task, inspection)
    assert _decide(client, inspection, "Доработка").status_code == 200
    handed = _hand_in(client, inspection, [_serials(task)[first].number])
    box_r = handed.json()["box"]
    seen = _pieces(client, inspection)["version"]
    assert _replace(client, inspection, "Доработка", version=seen).status_code == 422
    replaced = _replace(client, inspection, "Списание", version=seen)
    assert replaced.status_code == 200, replaced.text
    assert (replaced.json()["decision"]["disposition"], replaced.json()["pieces"]) == ("Списание", 1)
    serials, rows = _serials(task), _rows(inspection)
    assert (serials[second].status, rows[serials[second].id].outcome) == ("Брак", "scrapped")
    assert (serials[first].status, rows[serials[first].id].outcome) == ("В работе", None)   # сданная ждёт ОТК в R
    stale = _replace(client, inspection, "Доработка", version=seen)
    assert stale.status_code == 409
    (event,) = _events("production.qc_rejection_replaced")
    assert {key: event.details[key] for key in ("before_disposition", "before_act_reference", "disposition",
                                                "act_reference", "pieces")} == {
        "before_disposition": "Доработка", "before_act_reference": "Акт 22.12-1", "disposition": "Списание",
        "act_reference": "Акт 22.12-9 (исправление)", "pieces": 1}
    assert event.details["before_decided_by"] == "Мастер" and event.details["before_decided_at"]
    assert not any(isinstance(value, dict) for value in event.details.values())   # плоские ключи
    # Форма приёмки коробки R, открытая до исправления, устарела; свежая — принимает.
    old = _qc(client, box_r["id"], box_r["version"], 1, 0)
    assert old.status_code == 422 and "изменилась" in old.json()["detail"]
    accepted = _qc(client, box_r["id"], box_r["version"] + 1, 1, 0)
    assert accepted.status_code == 200, accepted.text
    kb = _kb(_project(_board(client), "733К.1"), "КБ1")
    assert (kb["counts"]["accepted"], kb["counts"]["scrapped"], kb["done"]) == (2, 1, True)


def test_scrap_to_rework_reopens_and_releases_the_pieces(production_api):  # noqa: F811
    client, _ = production_api
    task = _task(client, "733К.2", "КБ1", quantity=2, vswr="none")
    inspection = _reject(client, task, 1, 1)
    (position,) = _rejected_positions(task, inspection)
    assert _decide(client, inspection, "Списание").status_code == 200
    assert _card_defects(task) == 1
    _at(30)
    replaced = _replace(client, inspection, "Доработка")
    assert replaced.status_code == 200, replaced.text
    serial = _serials(task)[position]
    row = _rows(inspection)[serial.id]
    assert (serial.status, serial.box, row.outcome, row.released, row.closed_by) == ("На доработке", None, None, True,
                                                                                    None)
    assert _card_defects(task) == 0
    assert _hand_in(client, inspection, [serial.number]).status_code == 200


def test_rework_to_use_as_is_only_while_every_piece_is_on_rework(file_api):  # noqa: F811
    client, _ = file_api
    task = _task(client, "733К.3", "КБ1", quantity=3, vswr="none")
    inspection = _reject(client, task, 1, 2, character=MINOR)
    first, second = _rejected_positions(task, inspection)
    assert _decide(client, inspection, "Доработка").status_code == 200
    assert _hand_in(client, inspection, [_serials(task)[first].number]).status_code == 200
    refused = _replace(client, inspection, "Использовать как есть")
    assert refused.status_code == 422 and "1 шт уже сданы после доработки" in refused.json()["detail"]

    other = _task(client, "733К.4", "КБ1", quantity=2, vswr="none")
    whole = _reject(client, other, 0, 2, character=MINOR, minutes=5)
    assert _decide(client, whole, "Доработка").status_code == 200
    conceded = _replace(client, whole, "Использовать как есть")
    assert conceded.status_code == 200, conceded.text
    assert conceded.json()["box"]["status"] == "Подтверждена" and conceded.json()["pieces"] == 2
    assert {serial.status for serial in _serials(other).values()} == {"Принято ОТК"}
    # Допуск шага T2 принят коробкой C и ушёл в паспорта — его не исправить.
    final = _replace(client, whole, "Доработка")
    assert final.status_code == 422 and "уже принят ОТК новой коробкой" in final.json()["detail"]
    assert conceded.json()["box"]["code"] in final.json()["detail"]


def test_replace_needs_a_decision_and_the_right(production_api):  # noqa: F811
    client, _ = production_api
    task = _task(client, "733К.5", "КБ1", quantity=2, vswr="none")
    inspection = _reject(client, task, 1, 1)
    refused = _replace(client, inspection, "Списание")
    assert refused.status_code == 422 and "решения ещё нет" in refused.json()["detail"]
    assert _decide(client, inspection, "Доработка").status_code == 200
    version = _pieces(client, inspection)["version"]
    _as({"myops": "edit", "quality": "edit"})
    assert client.post(f"/api/production/qc/rejections/{inspection}/replace-decision", json={
        "disposition": "Списание", "act_reference": "А", "version": version}).status_code == 403


# --- замер КСВН после доработки --------------------------------------------------------------------------------------


def test_box_r_needs_a_passing_measurement_made_after_the_release(production_api):  # noqa: F811
    """Паспорт без годного замера не выдаётся: замер до выдачи в доработку — того изделия, каким оно было до неё."""
    from app.modules.production.qc_pieces import HandInBoxReworkCommand, hand_in_box_rework
    from tests.factories import Actor
    from tests.production.test_api import MASTER_ID
    from tests.workflows.test_coax_vswr_api import _launch
    from tests.workflows.test_otk_sample import _coax_etk

    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _coax_etk(None, "КБ21", vswr={"mode": "sample", "every": 2}), key="rework-vswr-1", quantity=2)
    analyser = _instrument(client)
    for position in (1, 2):
        assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=position,
                                                              name=f"sn{position}.csv")).status_code == 200
    box = _hand(task, 2)
    response = _qc(client, box.id, 1, 1, 1)
    assert response.status_code == 200, response.text
    inspection = response.json()["inspection_id"]
    (position,) = _rejected_positions(task, inspection)
    _at(60)
    assert _decide(client, inspection, "Доработка").status_code == 200
    _at(90)
    result = hand_in_box_rework(HandInBoxReworkCommand(
        inspection_id=UUID(inspection), numbers=(_serials(task)[position].number,),
        version=_pieces(client, inspection)["version"], actor=Actor(id=MASTER_ID, name="Мастер", department="ОТК"),
        now=NOW + timedelta(minutes=90), privileged=True), app.state.production_uow_factory())
    _at(120)
    refused = _qc(client, result.box.id, result.box.version, 1, 0)
    assert refused.status_code == 409 and "нужен новый замер после доработки" in refused.json()["detail"]
    _as(QUALITY)
    again = _both([(900, 2.5), (1000, 1.12), (2400, 1.28), (3000, 1.21)])   # новый замер, не повтор файла
    measured = client.post("/api/production/vswr", json=_body(task, analyser, again, position=position, name="again.csv"))
    assert measured.status_code == 200, measured.text
    _at(150)
    accepted = _qc(client, result.box.id, result.box.version, 1, 0)
    assert accepted.status_code == 200, accepted.text
    assert _serials(task)[position].status == "Принято ОТК"


# --- отказ по изделию: правда о закрытой строке (повторное ревью #1564) ---------------------------------------------


@pytest.mark.parametrize("outcome", list(PieceOutcome))
def test_a_closed_row_refuses_with_its_own_outcome(outcome):
    serial = SimpleNamespace(id=uuid4(), task_id=uuid4())
    piece = RejectedPiece(inspection_id=uuid4(), serial_id=serial.id, task_id=serial.task_id, disposition=None,
                          outcome=outcome, released_at=NOW, rework_box_id=uuid4(), closed_at=NOW, closed_by="ОТК")
    uow = SimpleNamespace(qc=SimpleNamespace(rejected_pieces=lambda task_ids: [piece]))
    assert box_reject_refusal(uow, serial) == CLOSED_REFUSALS[outcome]
    assert len(set(CLOSED_REFUSALS.values())) == len(PieceOutcome)
    assert ("списано" in CLOSED_REFUSALS[outcome]) is (outcome is PieceOutcome.SCRAPPED)


def test_the_latest_closed_row_speaks_and_no_row_is_scrapped_by_box():
    serial = SimpleNamespace(id=uuid4(), task_id=uuid4())

    def piece(outcome, minutes):
        return RejectedPiece(inspection_id=uuid4(), serial_id=serial.id, task_id=serial.task_id, disposition=None,
                             outcome=outcome, released_at=NOW, rework_box_id=uuid4(),
                             closed_at=NOW + timedelta(minutes=minutes), closed_by="ОТК")

    uow = SimpleNamespace(qc=SimpleNamespace(rejected_pieces=lambda task_ids: [
        piece(PieceOutcome.REJECTED_AGAIN, 10), piece(PieceOutcome.ACCEPTED, 10)]))
    assert box_reject_refusal(uow, serial) == CLOSED_REFUSALS[PieceOutcome.ACCEPTED]
    empty = SimpleNamespace(qc=SimpleNamespace(rejected_pieces=lambda task_ids: []))
    assert box_reject_refusal(empty, serial) == SCRAPPED_BY_BOX


# --- штуки по коробкам: коробки R / C не добавляют, должное по браку не «Готово» (`production_plan.final_pieces`) ---


def _ladder(task) -> dict:
    """«В коробках» (готовность КБ, `stage_cascade.readiness` — `final_pieces` без `settled`) и этапы лестницы
    «Готово» / «ОТК» / «ОТК пройден» (`kit_stage_facts`) — через настоящий читатель карточки набора
    (`project_kitset._qc_facts`: коробки, проверенные, журнал брака коробки одним запросом)."""
    from app.modules.production.plan import kit_stage_key
    from app.modules.production.traceability import TAKEABLE_BOX
    from app.workflows.production_plan import final_pieces, kit_stage_facts
    from app.workflows.project_kitset import _qc_facts

    with app.state.production_uow_factory() as uow:
        loaded = uow.production.get(UUID(task["id"]))
        boxes, inspected, worked, journal = _qc_facts(uow, (loaded,))
    key = kit_stage_key(loaded.project, loaded.item)
    boxed = final_pieces({loaded.id: loaded}, boxes, lambda box: box.status in TAKEABLE_BOX or box.id in inspected,
                         box_journal=journal)
    facts, _marks = kit_stage_facts(cards=(), tasks=(loaded,), fulfillment=(), goods=(), marks={}, boxes=boxes,
                                    inspected=inspected, worked=worked, runs={key: loaded.quantity}, box_journal=journal)
    return {"boxed": boxed.get(loaded.id), "made": key in facts["made"], "qc": key in facts["qc"],
            "passed": key in facts["passed"]}


@pytest.mark.parametrize("ending", ["accepted", "scrapped", "conceded"])
def test_box_r_and_c_add_no_pieces_and_owed_pieces_are_not_made(file_api, ending):  # noqa: F811
    """B = 50 шт, 2 в браке: «в коробках» 50 на каждом шаге; «Готово» и «ОТК пройден» — только когда принятое,
    допущенное и списанное покрывают тираж (до того — 48)."""
    from app.modules.techcards.project_cards import ProjectTechcard
    from tests.production.test_qc_items import COAX
    from tests.workflows.test_coax_vswr_api import _launch
    from tests.workflows.test_qc_plan_api import NORM, OPERATIONS

    client, _ = file_api
    _as(QUALITY)
    card = ProjectTechcard.create(   # как `test_qc_board_projects._etk`, тираж КБ 50
        project=f"734К.{ending}", item_index="КБ1", product_name="Кабель ВЧ", source_calculation="", deadline=None,
        now=NOW).rebuild({
            "operations": OPERATIONS,
            "build_config": {"ops": [{"type": op["type"], "stage": op["title"] or "Пайка", "opNumber": op["code"],
                                      "tOp": 60, "tPrep": 0} for op in OPERATIONS],
                             "coax": {**COAX["coax"], "vswrControl": {"mode": "none"}}},
            "kit": {"part_quantity": "50"}, "coaxVswrNorm": NORM}, NOW).issue(NOW)
    with app.state.techcards_uow_factory() as uow:
        uow.techcards.save(card)
        uow.commit()
    task = _launch(client, card, key=f"ladder-{ending}", quantity=50)
    box = _hand(task, 50)
    handed_in = _ladder(task)
    inspection = _qc(client, box.id, 1, 48, 2, character=MINOR if ending == "conceded" else LENGTH).json()["inspection_id"]
    owed = {"boxed": Decimal(50), "made": False, "qc": False, "passed": False}
    assert handed_in == {"boxed": Decimal(50), "made": True, "qc": True, "passed": False}
    assert _ladder(task) == owed                                     # брак ждёт решения — не сделан
    if ending == "conceded":
        assert _decide(client, inspection, "Использовать как есть").status_code == 200
    else:
        assert _decide(client, inspection, "Доработка").status_code == 200
        assert _ladder(task) == owed                                 # на доработке
        if ending == "scrapped":
            assert _replace(client, inspection, "Списание").status_code == 200
        else:
            handed = _hand_in(client, inspection, [_serials(task)[position].number
                                                   for position in _rejected_positions(task, inspection)])
            assert _ladder(task) == owed                             # сдано в R, ждёт ОТК: R штук не добавляет
            assert _qc(client, handed.json()["box"]["id"], handed.json()["box"]["version"], 2, 0).status_code == 200
    assert _ladder(task) == {"boxed": Decimal(50), "made": True, "qc": True, "passed": True}


def test_finished_goods_take_box_b_and_box_r_or_c_each_once():
    """Склад ГП (`accept_into_stock`): коробка B сдаёт свои годные, коробки C («как есть») и R (после доработки) —
    допущенные и принятые; B второй раз — отказ; итог ГП = тираж, без двойного счёта."""
    from app.modules.production.execution import HandoffBoxCommand, handoff_box
    from app.modules.production.qc_pieces import HandInBoxReworkCommand, hand_in_box_rework
    from app.modules.production.quality import DecideQcRejectionCommand, decide_qc_rejection, inspect_box
    from app.modules.production.quality import InspectBoxCommand
    from app.modules.production.traceability import DefectDisposition, ProductionBox, format_box_number
    from app.modules.shipping.domain import FinishedGood
    from tests.production.test_materials_finished_goods import stage_three_setup

    engine, _sessions, factory, master, operator, task, _line_id, now = stage_three_setup(fulfillment=False)
    good = FinishedGood.create(project="591K.3", item_index="КБ1", customer="Заказчик", article="", name="Жгут",
                               ordered=Decimal("10"), unit="шт")
    with factory() as uow:
        uow.goods.add(good)
        uow.commit()

    def box_b(_number):
        box = ProductionBox.create(task_id=task.id, operation_id=task.operations[0].id, item=task.item,
                                   operation_position=1, operator_id=operator.id, created_at=now).add_output(Decimal(5))
        with factory() as uow:
            box = box.close(uow.boxes.reserve_number(), operator.name, now)   # номера — из той же серии, что у R / C
            uow.boxes.save(box)
            uow.commit()
        _box, inspection, _serials = inspect_box(InspectBoxCommand(
            box_id=box.id, expected_version=box.version, accepted=3, rejected=2, defect_character=MINOR,
            defect_description="мелко", instrument_ids=(), actor=operator, now=now), factory())
        return box.id, inspection.id

    def hand(box_id):
        with factory() as uow:
            box = uow.boxes.get(box_id)
        return handoff_box(HandoffBoxCommand(box_id=box_id, expected_version=box.version, actor=master, now=now,
                                             finished_good_id=good.id), factory())

    conceded_b, conceded = box_b(1)
    decide_qc_rejection(DecideQcRejectionCommand(inspection_id=conceded, disposition=DefectDisposition.USE_AS_IS,
                                                 act_reference="Акт допуска 1", actor=operator, now=now), factory())
    reworked_b, reworked = box_b(2)
    decide_qc_rejection(DecideQcRejectionCommand(inspection_id=reworked, disposition=DefectDisposition.REWORK,
                                                 act_reference="Акт 2", actor=operator, now=now), factory())
    with factory() as uow:
        numbers = tuple(serial.serial_number for serial in uow.serials.list_for_task(task.id)
                        if serial.status.value == "На доработке")
        version = _version_of(uow, reworked)
        box_c = next(piece.rework_box_id for piece in uow.qc.rejected_pieces_of(conceded))
    handed = hand_in_box_rework(HandInBoxReworkCommand(inspection_id=reworked, numbers=numbers, version=version,
                                                       actor=operator, now=now, privileged=True), factory())
    inspect_box(InspectBoxCommand(box_id=handed.box.id, expected_version=handed.box.version, accepted=2, rejected=0,
                                  defect_character="", defect_description="", instrument_ids=(), actor=operator,
                                  now=now), factory())
    totals = [hand(box_id)[1].accepted for box_id in (conceded_b, box_c, reworked_b, handed.box.id)]
    assert totals == [Decimal(3), Decimal(5), Decimal(8), Decimal(10)]
    with pytest.raises(ProductionValidationError, match="уже сдана на склад"):
        hand(conceded_b)
    with factory() as uow:
        assert uow.goods.get(good.id).accepted == Decimal(10)
        assert {serial.status.value for serial in uow.serials.list_for_task(task.id)} == {"Сдано на ГП"}   # все 10
    engine.dispose()


def _version_of(uow, inspection_id):
    from app.modules.production.qc_pieces import pieces_version

    return pieces_version(uow.qc.decision_for(inspection_id), uow.qc.rejected_pieces_of(inspection_id))


# --- «Вернуть…» коробку R нельзя; «Отменить сдачу после доработки» ---------------------------------------------------


def test_box_r_cannot_be_returned_to_the_fitter(production_api):  # noqa: F811
    from app.modules.production.execution import ReturnBoxCommand, return_box
    from tests.factories import Actor
    from tests.production.test_api import MASTER_ID

    client, _ = production_api
    task = _task(client, "735К.1", "КБ1", quantity=2, vswr="none")
    inspection = _reject(client, task, 1, 1)
    assert _decide(client, inspection, "Доработка").status_code == 200
    handed = _hand_in(client, inspection, [_serials(task)[_rejected_positions(task, inspection)[0]].number])
    box_r = handed.json()["box"]
    with pytest.raises(ProductionValidationError) as refused:
        return_box(ReturnBoxCommand(box_id=UUID(box_r["id"]), expected_version=box_r["version"],
                                    actor=Actor(id=MASTER_ID, name="ОТК", department="ОТК"), now=NOW,
                                    reason="не та"), app.state.production_uow_factory())
    assert "вернуть её монтажнику нельзя" in str(refused.value) and "«Отменить сдачу после доработки»" in str(refused.value)
    assert _box_status(box_r["id"]) == "Закрыта оператором"


def _box_status(box_id):
    with app.state.production_uow_factory() as uow:
        row = uow.session.get(ProductionBoxRow, UUID(box_id))
        return row.status if row is not None else None


def _cancel(client, box, reason="Сдал не те штуки", version=None, permissions=None):
    _as(permissions or MASTER, name="Мастер")
    return client.post(f"/api/production/qc/rework-boxes/{box['id']}/cancel",
                       json={"version": box["version"] if version is None else version, "reason": reason})


def test_cancelling_a_mistaken_hand_in_puts_the_pieces_back_on_rework(production_api):  # noqa: F811
    client, _ = production_api
    task = _task(client, "735К.2", "КБ1", quantity=3, vswr="none")
    inspection = _reject(client, task, 1, 2)
    assert _decide(client, inspection, "Доработка").status_code == 200
    serials = _serials(task)
    numbers = [serials[position].number for position in _rejected_positions(task, inspection)]
    before = _pieces(client, inspection)["version"]
    handed = _hand_in(client, inspection, numbers)
    box_r = handed.json()["box"]
    outbox = _printing()
    assert _cancel(client, box_r, reason="  ").status_code == 422
    assert _cancel(client, box_r, version=box_r["version"] + 1).status_code == 409
    assert _cancel(client, box_r, permissions={"myops": "edit"}).status_code == 403   # сдавал не он
    cancelled = _cancel(client, box_r)
    assert cancelled.status_code == 200, cancelled.text
    assert (cancelled.json()["pieces"], cancelled.json()["version"]) == (2, before)   # тот же брак, что до сдачи
    assert _box_status(box_r["id"]) is None
    assert {(serial.status, serial.box) for position, serial in _serials(task).items()
            if serial.id in _rows(inspection)} == {("На доработке", None)}
    assert {(row.outcome, row.box) for row in _rows(inspection).values()} == {(None, None)}
    (event,) = _events("production.qc_rework_hand_in_cancelled")
    assert (event.details["box"], event.details["pieces"], event.details["reason"]) == (box_r["code"], 2,
                                                                                       "Сдал не те штуки")
    assert sorted(event.details["numbers"]) == sorted(numbers) and event.details["handed_in_at"]
    assert not any(isinstance(value, dict) for value in event.details.values())
    assert _printing() == outbox                                  # outbox не пишется
    again = _hand_in(client, inspection, numbers)                 # штуки снова можно сдать
    assert again.status_code == 200, again.text
    accepted = _qc(client, again.json()["box"]["id"], again.json()["box"]["version"], 2, 0)
    assert accepted.status_code == 200
    late = _cancel(client, again.json()["box"])
    assert late.status_code == 422 and "ОТК уже принял" in late.json()["detail"]


# --- отказ решать по изделию называет его состояние (T1, восстановлено) ---------------------------------------------


def test_an_item_decision_on_a_box_reject_piece_names_its_state(file_api):  # noqa: F811
    from app.modules.production.qc_pieces import BOX_REJECT_REFUSALS

    client, _ = file_api
    task = _task(client, "736К.1", "КБ1", quantity=3, vswr="none")
    inspection = _reject(client, task, 1, 2, character=MINOR)
    first, second = _rejected_positions(task, inspection)

    def refusal(position) -> str:
        _as(MASTER, name="Мастер")
        response = client.post(f"/api/production/qc/items/{_serials(task)[position].id}/disposition",
                               json={"version": 1, "disposition": "Списание", "act_reference": "Акт 1"})
        assert response.status_code == 422, response.text
        return response.json()["detail"]

    assert refusal(first) == BOX_REJECT_REFUSALS["pending"]
    assert _decide(client, inspection, "Доработка").status_code == 200
    assert refusal(first) == BOX_REJECT_REFUSALS["rework"]
    handed = _hand_in(client, inspection, [_serials(task)[first].number])
    assert refusal(first) == BOX_REJECT_REFUSALS["rechecking"]
    assert _qc(client, handed.json()["box"]["id"], handed.json()["box"]["version"], 1, 0).status_code == 200
    assert refusal(first) == CLOSED_REFUSALS[PieceOutcome.ACCEPTED]
    assert _replace(client, inspection, "Списание").status_code == 200
    assert refusal(second) == SCRAPPED_BY_BOX
    other = _task(client, "736К.2", "КБ1", quantity=2, vswr="none")
    conceded = _reject(client, other, 1, 1, character=MINOR, minutes=7)
    assert _decide(client, conceded, "Использовать как есть").status_code == 200
    (position,) = _rejected_positions(other, conceded)
    _as(MASTER, name="Мастер")
    response = client.post(f"/api/production/qc/items/{_serials(other)[position].id}/disposition",
                           json={"version": 1, "disposition": "Списание", "act_reference": "Акт 1"})
    assert response.status_code == 422 and response.json()["detail"] == CLOSED_REFUSALS[PieceOutcome.CONCEDED]


# --- список браков коробок: всё для строки одним запросом журнала -----------------------------------------------------


def _statements_of(client, path, params=None) -> list[str]:
    """Все запросы к базе одного GET (не только к журналу)."""
    from sqlalchemy import event

    statements: list[str] = []

    def count(_conn, _cursor, statement, *_args):
        statements.append(statement)

    engine = app.state.production_uow_factory().session_factory.kw["bind"]
    event.listen(engine, "before_cursor_execute", count)
    try:
        _as(MASTER, name="Мастер")
        response = client.get(path, params=params)
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert response.status_code == 200, response.text
    return statements


def _list_statements(client) -> tuple[int, dict]:
    return (len(_statements_of(client, "/api/production/qc/rejections")),
            client.get("/api/production/qc/rejections").json())


def test_the_rejection_list_carries_task_version_states_and_rework_boxes_in_a_fixed_number_of_statements(file_api):  # noqa: F811
    client, _ = file_api
    task = _task(client, "737К.1", "КБ1", quantity=8, vswr="none")
    first = _reject(client, task, 1, 2)
    second = _reject(client, task, 0, 3, minutes=4)
    few, _body_ = _list_statements(client)
    assert _decide(client, first, "Доработка").status_code == 200
    handed = _hand_in(client, first, [_serials(task)[_rejected_positions(task, first)[0]].number])
    assert _decide(client, second, "Списание").status_code == 200
    _reject(client, task, 0, 1, minutes=6)
    _reject(client, task, 0, 1, minutes=8)
    many, body = _list_statements(client)
    assert many == few, (few, many)        # все запросы списка — постоянное число, не по запросу на строку
    # Не порциями по списку id: два запроса к бракам и журналу при любом их числе.
    assert len([item for item in _statements_of(client, "/api/production/qc/rejections")
                if "production_qc_inspections" in item]) == 2
    rows = {row["id"]: row for row in body["rejections"]}
    assert len(rows) == 4
    one, two = rows[first], rows[second]
    assert (one["task_id"], one["project"], one["item_index"], one["by_items"]) == (task["id"], "737К.1", "КБ1", False)
    assert one["version"] == _pieces(client, first)["version"] and two["version"] == _pieces(client, second)["version"]
    assert one["pieces"] == {"pending": 0, "rework": 1, "rechecking": 1, "accepted": 0, "conceded": 0, "scrapped": 0,
                             "rejected_again": 0, "use_as_is": 0}
    assert two["pieces"]["scrapped"] == 3 and sum(two["pieces"].values()) == 3
    assert one["rework_boxes"] == [{"id": handed.json()["box"]["id"], "number": handed.json()["box"]["number"],
                                    "code": handed.json()["box"]["code"], "version": handed.json()["box"]["version"],
                                    "inspected": False}]
    assert two["rework_boxes"] == []
    for key in ("id", "box_id", "box_number", "box_code", "item", "inspected_at", "rejected", "defect_number",
                "defect_character", "defect_description", "status", "decision"):
        assert key in one                                          # прежние ключи — те же


# --- ревью #1573: машина состояний без тупиков (обход всех состояний — `test_qc_rework_walk.py`) ----------------------


def test_the_projects_list_reads_the_reject_journal_with_one_query_whatever_the_size(file_api):  # noqa: F811
    """Список проектов (`/api/techcards/kitsets`, лестница «Готово» / «ОТК») читает журнал брака коробки, когда приёмки ОТК
    есть, — ОДНИМ запросом на весь список, а не на проект, коробку или штуку; приёмок нет — не читает вовсе."""
    client, _ = file_api

    def statements() -> tuple[int, int]:
        _as({"projects": "view"}, name="Менеджер")
        seen = _statements_of(client, "/api/techcards/kitsets")
        return len(seen), sum("production_qc_rejected_pieces" in item for item in seen)

    task = _task(client, "744К.1", "КБ1", quantity=4, vswr="none")
    empty = statements()
    assert empty[1] == 0
    _reject(client, task, 1, 1)
    one = statements()
    assert one == (empty[0] + 1, 1)
    _reject(client, task, 0, 2, minutes=3)
    for number in (2, 3):
        _reject(client, _task(client, f"744К.{number}", "КБ1", quantity=3, vswr="none"), 1, 2, minutes=number * 10)
    assert statements() == one


def test_cancel_is_refused_once_the_decision_is_no_longer_rework(production_api):  # noqa: F811
    """Ревью #1573 п. 1: «Доработка» → сдать 1 шт → «Исправить» на «Списание» → отмена R — отказ (иначе штука на
    доработке под «Списанием» — тупик)."""
    client, _ = production_api
    task = _task(client, "761К.1", "КБ1", quantity=2, vswr="none")
    inspection = _reject(client, task, 0, 2)
    assert _decide(client, inspection, "Доработка").status_code == 200
    first, _second = _rejected_positions(task, inspection)
    box_r = _hand_in(client, inspection, [_serials(task)[first].number]).json()["box"]
    assert _replace(client, inspection, "Списание").status_code == 200
    refused = _cancel(client, {"id": box_r["id"], "version": box_r["version"] + 1})
    assert refused.status_code == 422 and "уже «Списание»" in refused.json()["detail"]
    assert _box_status(box_r["id"]) == "Закрыта оператором"


# --- ревью #1573: замер КСВН после доработки — по всем строкам изделия -----------------------------------------------


def _coax_reject(client, key, idempotency, analyser=None, minutes=0):
    """КБ с КСВН «1 из 2» (коробкой партией): оба изделия годно измерены, коробка 1 / 1 с малозначительным дефектом."""
    from tests.workflows.test_coax_vswr_api import _launch
    from tests.workflows.test_otk_sample import _coax_etk

    _at(minutes)
    _as(QUALITY)
    task = _launch(client, _coax_etk(None, key, vswr={"mode": "sample", "every": 2}), key=idempotency, quantity=2)
    analyser = analyser or _instrument(client)
    for position in (1, 2):
        assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=position,
                                                              name=f"sn{position}.csv")).status_code == 200
    box = _hand(task, 2, minutes=minutes)
    response = _qc(client, box.id, 1, 1, 1, character=MINOR)
    assert response.status_code == 200, response.text
    return task, response.json()["inspection_id"], analyser


def _rework_again(client, key, idempotency, *, measure_in_r: bool, analyser=None, minutes=0):
    """Годный замер T0 → брак B (малозначительный) → «Доработка» (T+60) → сдано в R (T+90; `measure_in_r` — там же
    новый годный замер T+100: мерить можно только сданное, «В работе») → R снова брак. → (задание, брак R, позиция)."""
    from app.modules.production.qc_pieces import HandInBoxReworkCommand, hand_in_box_rework
    from tests.factories import Actor
    from tests.production.test_api import MASTER_ID

    task, inspection, analyser = _coax_reject(client, key, idempotency, analyser, minutes)
    (position,) = _rejected_positions(task, inspection)
    _at(minutes + 60)
    assert _decide(client, inspection, "Доработка").status_code == 200
    _at(minutes + 90)
    result = hand_in_box_rework(HandInBoxReworkCommand(
        inspection_id=UUID(inspection), numbers=(_serials(task)[position].number,),
        version=_pieces(client, inspection)["version"], actor=Actor(id=MASTER_ID, name="Мастер", department="ОТК"),
        now=NOW + timedelta(minutes=minutes + 90), privileged=True), app.state.production_uow_factory())
    if measure_in_r:
        _at(minutes + 100)
        _as(QUALITY)
        fresh = _both([(900, 2.5), (1000, 1.12), (2400, 1.28), (3000, 1.21)])
        measured = client.post("/api/production/vswr", json=_body(task, analyser, fresh, position=position,
                                                                  name="after.csv"))
        assert measured.status_code == 200, measured.text
    _at(minutes + 110)
    again = _qc(client, result.box.id, result.box.version, 0, 1, character=MINOR)
    assert again.status_code == 200, again.text
    return task, again.json()["inspection_id"], position, analyser


def test_a_piece_rejected_again_by_box_r_is_not_conceded_on_its_measurement_before_rework(file_api):  # noqa: F811
    """Ревью #1573 п. 2: строка брака R без `released_at`, но изделие выдавалось в доработку по строке B — отсечка замера
    по всем строкам изделия. Без замера после доработки «как есть» по браку R — отказ «нужен новый замер после
    доработки» (и через «Списание» → «Исправить» на «как есть»), ничего не записано; с замером после выдачи — допуск."""
    client, _ = file_api
    task, second, position, analyser = _rework_again(client, "КБ31", "rework-again-31", measure_in_r=False)
    outbox = _printing()
    refused = _decide(client, second, "Использовать как есть")
    assert refused.status_code == 409 and "нужен новый замер после доработки" in refused.json()["detail"]
    assert _decide(client, second, "Списание").status_code == 200
    refused = _replace(client, second, "Использовать как есть")
    assert refused.status_code == 409 and "нужен новый замер после доработки" in refused.json()["detail"]
    assert _printing() == outbox and _serials(task)[position].status == "Брак"

    task, second, position, _analyser = _rework_again(client, "КБ33", "rework-again-33", measure_in_r=True,
                                                      analyser=analyser, minutes=200)
    conceded = _decide(client, second, "Использовать как есть")
    assert conceded.status_code == 200, conceded.text
    assert _serials(task)[position].status == "Принято ОТК"


def test_use_as_is_refused_by_the_vswr_guard_writes_nothing(file_api):  # noqa: F811
    """Ревью #1573 п. 5: «как есть» без годного замера КСВН, которого требует ЭТК, — отказ `box_vswr_guard` (409) и
    при первом решении, и исправлением после «Доработки»: ни коробки C, ни допуска, outbox прежний."""
    client, _ = file_api
    _as(QUALITY)
    from tests.workflows.test_coax_vswr_api import _launch
    from tests.workflows.test_otk_sample import _coax_etk

    task = _launch(client, _coax_etk(None, "КБ32", vswr={"mode": "all"}), key="rework-vswr-guard", quantity=2)
    box = _hand(task, 2)
    response = _qc(client, box.id, 1, 0, 2, character=MINOR)
    assert response.status_code == 200, response.text
    inspection = response.json()["inspection_id"]
    outbox = _printing()
    refused = _decide(client, inspection, "Использовать как есть")
    assert refused.status_code == 409 and "КСВН" in refused.json()["detail"], refused.text
    assert _pieces(client, inspection)["decision"] is None
    assert _decide(client, inspection, "Доработка").status_code == 200
    refused = _replace(client, inspection, "Использовать как есть")
    assert refused.status_code == 409 and "КСВН" in refused.json()["detail"], refused.text
    view = _pieces(client, inspection)
    assert view["decision"]["disposition"] == "Доработка" and {item["state"] for item in view["pieces"]} == {"rework"}
    with app.state.production_uow_factory() as uow:
        assert uow.session.scalar(select(func.count()).select_from(ProductionBoxRow).where(
            ProductionBoxRow.task_id == UUID(task["id"]))) == 1
    assert _printing() == outbox


# --- ревью #1573: КБ, которую ОТК принимает по изделиям, — не командами брака коробки ---------------------------------


def test_a_reject_of_a_kb_accepted_by_items_refuses_every_box_command(production_api):  # noqa: F811
    """Ревью #1573 п. 3: коробку закрыл `finalize_task_boxes` (изделие «Брак» → «Списание» по изделию): решение,
    исправление («как есть», «Доработка»), сдача после доработки, «Списать остаток» — отказ со ссылкой на решение по
    изделию; в списке браков строка `by_items`."""
    from app.modules.production.qc_pieces import (HandInBoxReworkCommand, ITEMS_REFUSAL, ScrapBoxReworkRestCommand,
                                                  hand_in_box_rework, scrap_box_rework_rest)
    from tests.factories import Actor
    from tests.production.test_api import MASTER_ID
    from tests.production.test_qc_items import _caliper, _coax_task, _decide as _decide_item, _items, _pass_manual_checks
    from tests.workflows.test_coax_vswr_api import BAD

    client, _ = production_api
    task = _coax_task(client, "rework-by-items", quantity=1)
    _hand(task, 1)
    caliper, analyser = _caliper(client), _instrument(client)
    (serial_id,) = (item["serial_id"] for item in _items(_board(client), "waiting"))
    version = _pass_manual_checks(client, serial_id, caliper)
    assert client.post("/api/production/vswr", json=_body(task, analyser, BAD, position=1)).status_code == 200
    assert _decide_item(client, serial_id, version, "reject", defect_character="5.8.1 КСВН вне нормы",
                        defect_description="КСВН 1,42 > 1,35").status_code == 200
    _as(MASTER, name="Мастер")
    review_version = _items(_board(client), "rejected")[0]["review_version"]
    assert client.post(f"/api/production/qc/items/{serial_id}/disposition", json={
        "version": review_version, "disposition": "Списание", "act_reference": "Акт 22.12-01"}).status_code == 200
    with app.state.production_uow_factory() as uow:
        inspection = str(uow.session.scalar(select(ProductionQcRejectedPieceRow.inspection_id)))
    text = ITEMS_REFUSAL.format(number=_pieces(client, inspection)["defect_number"])
    for disposition in ("Использовать как есть", "Доработка"):
        refused = _replace(client, inspection, disposition)
        assert (refused.status_code, refused.json()["detail"]) == (422, text), disposition
    refused = _decide(client, inspection, "Доработка")
    assert (refused.status_code, refused.json()["detail"]) == (422, text)
    actor = Actor(id=MASTER_ID, name="Мастер", department="Производство")
    with pytest.raises(ProductionValidationError, match="решал по изделиям"):
        scrap_box_rework_rest(ScrapBoxReworkRestCommand(inspection_id=UUID(inspection), pieces=1, reason="r",
                                                        actor=actor, now=NOW), app.state.production_uow_factory())
    with pytest.raises(ProductionValidationError, match="решал по изделиям"):
        hand_in_box_rework(HandInBoxReworkCommand(inspection_id=UUID(inspection), numbers=("x",),
                                                  version=_pieces(client, inspection)["version"], actor=actor, now=NOW,
                                                  privileged=True), app.state.production_uow_factory())
    _count, body = _list_statements(client)
    (row,) = [item for item in body["rejections"] if item["id"] == inspection]
    assert row["by_items"] is True
    assert {item["state"] for item in _pieces(client, inspection)["pieces"]} == {"scrapped"}   # ничего не изменилось


# --- ревью #1573: мелочи -----------------------------------------------------------------------------------------------


def test_old_use_as_is_rows_are_written_off_not_owed():
    from app.modules.production.qc_pieces import box_journal

    box_b, rework_box, serials = uuid4(), uuid4(), [uuid4() for _ in range(3)]
    journal = box_journal([
        (serials[0], box_b, None, None, "Использовать как есть"),   # «как есть» до шага T2 — выбыло
        (serials[1], box_b, None, None, "Доработка"),               # на доработке — должно
        (serials[2], box_b, rework_box, None, "Доработка"),         # сдано в R — должно
    ])
    assert journal.owed == {box_b: 2} and journal.returned == frozenset({rework_box})


def test_hand_in_on_a_cancelled_task_is_refused(production_api):  # noqa: F811
    client, _ = production_api
    task = _task(client, "762К.1", "КБ1", quantity=2, vswr="none")
    inspection = _reject(client, task, 1, 1)
    assert _decide(client, inspection, "Доработка").status_code == 200
    with app.state.production_uow_factory() as uow:
        uow.session.execute(update(ProductionTaskRow).where(ProductionTaskRow.id == UUID(task["id"]))
                            .values(status="Отменено"))
        uow.commit()
    refused = _hand_in(client, inspection, [_serials(task)[_rejected_positions(task, inspection)[0]].number])
    assert refused.status_code == 422 and "отменено" in refused.json()["detail"]


# --- ревью #1573, круг 3: попытка ОТК ДРУГОГО изделия того же КБ брак, принятый числом, не закрывает ------------------


def _open_item_review(client, serial_id) -> int:
    """Контролёр отметил одну строку чек-листа другого изделия (отсканировал номер) → версия попытки ОТК."""
    _as(QUALITY)
    card = client.get(f"/api/production/qc/items/{serial_id}").json()
    check = next(item for item in card["checks"] if item["kind"] == "visual")
    saved = client.post(f"/api/production/qc/items/{serial_id}/checks/{check['position']}",
                        json={"version": card["item"]["version"], "result": "ok"})
    assert saved.status_code == 200, saved.text
    return saved.json()["version"]


def _mixed(client, project):
    """КБ на 4 шт: коробка 1 принята числом (2 в браке), коробка 2 (2 шт) сдана, одно её изделие ОТК начал проверять."""
    task = _task(client, project, "КБ1", quantity=4, vswr="none")
    inspection = _reject(client, task, 0, 2, character=MINOR)
    _hand(task, 2, minutes=3)
    other = next(serial for serial in _serials(task).values() if serial.status == "В работе")
    _open_item_review(client, other.id)
    return task, inspection, other


def test_an_item_review_of_another_piece_leaves_every_command_of_the_reject_open(file_api):  # noqa: F811
    """Круг 3, п. 1: попытки ОТК не удаляются, и карточка изделия брака коробки отсылает к коробке — раньше после
    первой же попытки другого изделия брак не решался ничем и КБ не мог стать готовым."""
    client, _ = file_api
    task, inspection, other = _mixed(client, "770К.1")
    _count, body = _list_statements(client)
    assert [row["by_items"] for row in body["rejections"]] == [False]
    first, second = _rejected_positions(task, inspection)
    numbers = {position: _serials(task)[position].number for position in (first, second)}

    assert _decide(client, inspection, "Списание").status_code == 200                       # решение
    assert _replace(client, inspection, "Доработка").status_code == 200                     # исправление
    handed = _hand_in(client, inspection, [numbers[first]])                                  # сдача
    assert handed.status_code == 200, handed.text
    assert _cancel(client, handed.json()["box"]).status_code == 200                          # отмена сдачи
    box_r = _hand_in(client, inspection, [numbers[first]]).json()["box"]
    _as(MASTER, name="Мастер")
    assert client.post(f"/api/production/qc/rejections/{inspection}/scrap-rework-rest",     # остаток
                       json={"pieces": 1, "reason": "Не восстанавливается"}).status_code == 200

    # Штука в R: решает коробка, а не карточка изделия — и карточка так и говорит.
    _as(QUALITY)
    held = _serials(task)[first]
    card = client.get(f"/api/production/qc/items/{held.id}").json()
    refused = client.post(f"/api/production/qc/items/{held.id}/checks/{card['checks'][0]['position']}",
                          json={"version": 0, "result": "ok"})
    assert refused.status_code == 422 and "сдано после доработки по браку коробки" in refused.json()["detail"]
    # Доска: коробка R — своей группой рядом с изделиями коробки 2; мест изделиям R не даёт.
    groups = [item for item in _board(client)["groups"] if item["column"] == "waiting"]
    assert {item["kind"]: len(item["items"]) for item in groups} == {"batch": 0, "items": 2}
    # Приёмка R числом, хотя другое изделие на проверке.
    accepted = _qc(client, box_r["id"], box_r["version"], 1, 0)
    assert accepted.status_code == 200, accepted.text
    assert _serials(task)[first].status == "Принято ОТК"
    counts = _kb(_project(_board(client), "770К.1"), "КБ1")["counts"]
    assert (counts["accepted"], counts["scrapped"], counts["waiting"], counts["rejected"], counts["rework"]) == (1, 1, 2, 0, 0)


def test_an_item_is_accepted_while_box_r_waits_and_never_takes_its_place(file_api):  # noqa: F811
    """Круг 3, п. 1: «Годен» изделиям коробки 2, пока R ждёт ОТК: решённые изделия закрывают СВОЮ коробку, в R не
    попадают (раньше «Годен» отказывал: «коробку после доработки ОТК принимает числом»)."""
    from tests.production.test_qc_items import _caliper

    client, _ = file_api
    task, inspection, _other = _mixed(client, "770К.2")
    assert _decide(client, inspection, "Доработка").status_code == 200
    first, second = _rejected_positions(task, inspection)
    box_r = _hand_in(client, inspection, [_serials(task)[position].number for position in (first, second)]).json()["box"]
    items = [serial for position, serial in _serials(task).items() if position not in (first, second)]
    _as(QUALITY)
    caliper = _caliper(client)
    for serial in items:
        card = client.get(f"/api/production/qc/items/{serial.id}").json()
        version = card["item"]["version"]
        for check in card["checks"]:
            if check["kind"] not in ("vswr", "passport"):
                saved = client.post(f"/api/production/qc/items/{serial.id}/checks/{check['position']}", json={
                    "version": version, "result": "ok",
                    **({} if check["kind"] in ("visual", "marking") else {"instrument_id": caliper["id"]})})
                assert saved.status_code == 200, saved.text
                version = saved.json()["version"]
        good = client.post(f"/api/production/qc/items/{serial.id}/decision", json={"version": version, "decision": "accept"})
        assert good.status_code == 200, good.text
    after = _serials(task)
    assert {after[position].status for position in after if position not in (first, second)} == {"Принято ОТК"}
    assert {(after[position].status, str(after[position].box)) for position in (first, second)} == {("В работе", box_r["id"])}
    assert _qc(client, box_r["id"], box_r["version"], 2, 0).status_code == 200
    kb = _kb(_project(_board(client), "770К.2"), "КБ1")
    assert (kb["counts"]["accepted"], kb["done"]) == (4, True)


# --- ревью #1573, круг 3: права «Сдать после доработки» и «Отменить сдачу» --------------------------------------------


@pytest.mark.parametrize(("permissions", "member", "allowed"), [
    ({"myops": "edit"}, True, True),                         # участник задания — свою
    ({"myops": "edit", "production": "edit"}, False, True),  # правка производства вместо участия
    ({"production": "edit"}, False, False),                  # без «Заданий» — нет, хоть и с правкой производства
    ({"production": "edit"}, True, False),
    ({"myops": "edit"}, False, False),                       # «Задания» есть, но не участник и не мастер
    ({"myops": "view", "production": "edit"}, False, False),
])
def test_who_may_hand_in_and_cancel(production_api, permissions, member, allowed):  # noqa: F811
    from app.modules.production.infrastructure import ProductionTaskTeamRow
    from app.modules.production.qc_pieces import HandInBoxReworkCommand, hand_in_box_rework
    from tests.factories import Actor
    from tests.production.test_api import MASTER_ID

    client, operator_id = production_api
    task = _task(client, "771К.1", "КБ1", quantity=2, vswr="none")
    inspection = _reject(client, task, 0, 2)
    assert _decide(client, inspection, "Доработка").status_code == 200
    with app.state.production_uow_factory() as uow:
        uow.session.add(ProductionTaskTeamRow(task_id=UUID(task["id"]), operator_id=MASTER_ID if member else operator_id,
                                              position=0))
        uow.commit()
    version = _pieces(client, inspection)["version"]
    first, second = (_serials(task)[position].number for position in _rejected_positions(task, inspection))

    def post(path, body):
        _as(permissions, name="Проверяемый")   # во всех случаях — один пользователь (MASTER_ID)
        return client.post(path, json=body)

    handed = post(f"/api/production/qc/rejections/{inspection}/rework-hand-in", {"numbers": [first], "version": version})
    assert handed.status_code == (200 if allowed else 403), handed.text
    if allowed:   # свою сдачу отменяет тот, кто сдал
        box = handed.json()["box"]
        assert post(f"/api/production/qc/rework-boxes/{box['id']}/cancel",
                    {"version": box["version"], "reason": "не те"}).status_code == 200
    # Чужая сдача (сдал оператор): отменяет только правка производства (с правкой «Заданий»).
    others = hand_in_box_rework(HandInBoxReworkCommand(
        inspection_id=UUID(inspection), numbers=(second,), version=_pieces(client, inspection)["version"],
        actor=Actor(id=operator_id, name="Оператор", department="Производство"), now=NOW, privileged=True),
        app.state.production_uow_factory())
    foreign = post(f"/api/production/qc/rework-boxes/{others.box.id}/cancel",
                   {"version": others.box.version, "reason": "не те"})
    assert foreign.status_code == (200 if allowed and "production" in permissions else 403), foreign.text


def test_an_inspector_with_the_otk_right_only_accepts_box_r_but_decides_nothing(production_api):  # noqa: F811
    """Только «ОТК»: коробку R принимает, а решить брак, исправить, сдать, отменить сдачу и списать остаток — 403."""
    client, _ = production_api
    only = {"quality": "edit"}
    task = _task(client, "771К.2", "КБ1", quantity=2, vswr="none")
    inspection = _reject(client, task, 0, 2)
    first, second = (_serials(task)[position].number for position in _rejected_positions(task, inspection))
    root = f"/api/production/qc/rejections/{inspection}"

    def refused(path, body):
        _as(only, name="Контролёр")
        assert client.post(path, json=body).status_code == 403, path

    version = _pieces(client, inspection)["version"]
    refused(f"{root}/decide", {"disposition": "Доработка", "act_reference": "Акт", "version": version})
    assert _decide(client, inspection, "Доработка").status_code == 200
    version = _pieces(client, inspection)["version"]
    refused(f"{root}/rework-hand-in", {"numbers": [first], "version": version})
    refused(f"{root}/replace-decision", {"disposition": "Списание", "act_reference": "Акт", "version": version})
    refused(f"{root}/scrap-rework-rest", {"pieces": 2, "reason": "брак"})
    box = _hand_in(client, inspection, [first, second]).json()["box"]
    refused(f"/api/production/qc/rework-boxes/{box['id']}/cancel", {"version": box["version"], "reason": "не те"})
    assert client.get("/api/production/qc/rework").status_code == 403            # «Мои задания» не открыты
    accepted = client.post(f"/api/production/boxes/{box['id']}/qc", json={
        "version": box["version"], "accepted": 2, "rejected": 0, "defect_character": "", "defect_description": "",
        "instrument_ids": []})
    assert accepted.status_code == 200, accepted.text


def test_a_fitter_who_left_the_task_neither_sees_nor_cancels_his_hand_in(production_api):  # noqa: F811
    """Сдал участником, потом его сняли с задания: в общем списке задания нет, отменить свою сдачу он не может —
    отменяет мастер."""
    from app.modules.production.infrastructure import ProductionTaskTeamRow
    from tests.production.test_api import MASTER_ID

    client, _ = production_api
    task = _task(client, "771К.3", "КБ1", quantity=1, vswr="none")
    inspection = _reject(client, task, 0, 1)
    assert _decide(client, inspection, "Доработка").status_code == 200
    _join(task, MASTER_ID)
    fitter = {"myops": "edit"}
    (position,) = _rejected_positions(task, inspection)
    box = _hand_in(client, inspection, [_serials(task)[position].number], permissions=fitter).json()["box"]
    listed = client.get("/api/production/qc/rework").json()["box_rework"]
    assert [row["inspection_id"] for row in listed] == [inspection]
    with app.state.production_uow_factory() as uow:
        for row in uow.session.scalars(select(ProductionTaskTeamRow).where(
                ProductionTaskTeamRow.task_id == UUID(task["id"]))):
            uow.session.delete(row)
        uow.commit()
    assert client.get("/api/production/qc/rework").json() == {"items": [], "box_rework": []}
    assert _cancel(client, box, permissions=fitter).status_code == 403
    assert _cancel(client, box).status_code == 200


@pytest.mark.parametrize("missing", ["task_id", "operation_id"])
def test_the_rework_list_of_one_task_needs_both_parameters(production_api, missing):  # noqa: F811
    """Один параметр из двух — 422, а не тихий ответ «все мои задания»."""
    client, _ = production_api
    task = _task(client, "771К.4", "КБ1", quantity=1, vswr="none")
    params = {"task_id": task["id"], "operation_id": str(_final(task))}
    _as({"myops": "view"}, name="Монтажник")
    assert client.get("/api/production/qc/rework", params=params).status_code == 200
    params.pop(missing)
    assert client.get("/api/production/qc/rework", params=params).status_code == 422


# --- ревью #1573, круг 3: «Мои задания» монтажника — брак виден, пока по нему есть что делать -------------------------


def _join(task, person) -> None:
    from app.modules.production.infrastructure import ProductionTaskTeamRow

    with app.state.production_uow_factory() as uow:
        uow.session.add(ProductionTaskTeamRow(task_id=UUID(task["id"]), operator_id=person, position=0))
        uow.commit()


def _fitter_list(client, task) -> dict:
    _as({"myops": "edit"}, name="Оператор")
    response = client.get("/api/production/qc/rework", params={"task_id": task["id"], "operation_id": str(_final(task))})
    assert response.status_code == 200, response.text
    return response.json()


def test_the_fitter_sees_the_reject_until_otk_accepts_box_r(file_api):  # noqa: F811
    """Сдал всё — брак остаётся в списке («ждёт ОТК», коробка R для «Отменить сдачу»); ОТК принял — ушёл; ОТК снова
    забраковал — появляется НОВЫЙ брак, когда по нему решено «Доработка». Число запросов — постоянное."""
    client, _ = file_api
    task = _task(client, "772К.1", "КБ1", quantity=4, vswr="none")
    inspection = _reject(client, task, 0, 2)
    assert _fitter_list(client, task) == {"items": [], "box_rework": []}      # решения ещё нет — монтажнику нечего
    assert _decide(client, inspection, "Доработка").status_code == 200
    numbers = [_serials(task)[position].number for position in _rejected_positions(task, inspection)]
    (row,) = _fitter_list(client, task)["box_rework"]
    assert [item["number"] for item in row["items"]] == numbers and row["rework_boxes"] == []

    params = {"task_id": task["id"], "operation_id": str(_final(task))}
    few = len(_statements_of(client, "/api/production/qc/rework", params))
    box_r = _hand_in(client, inspection, numbers).json()["box"]
    answer = _fitter_list(client, task)
    view = _pieces(client, inspection)
    assert answer == {"items": [], "box_rework": [{
        "task_id": task["id"], "project": "772К.1", "item_index": "КБ1", "by_items": False,
        "inspection_id": inspection, "defect_number": view["defect_number"], "reason": "короче на 5 мм",
        "decision": view["decision"], "version": view["version"],
        "pieces": {"pending": 0, "rework": 0, "rechecking": 2, "accepted": 0, "conceded": 0, "scrapped": 0,
                   "rejected_again": 0, "use_as_is": 0},
        "rework_boxes": [{"id": box_r["id"], "number": box_r["number"], "code": box_r["code"],
                          "version": box_r["version"], "inspected": False}],
        "items": []}]}
    second = _reject(client, task, 0, 2, minutes=5)
    assert _decide(client, second, "Доработка").status_code == 200
    assert len(_fitter_list(client, task)["box_rework"]) == 2
    assert len(_statements_of(client, "/api/production/qc/rework", params)) == few

    again = _qc(client, box_r["id"], box_r["version"], 1, 1)                    # одна принята, одна — снова брак
    assert again.status_code == 200, again.text
    assert [row["inspection_id"] for row in _fitter_list(client, task)["box_rework"]] == [second]
    new = again.json()["inspection_id"]
    assert _decide(client, new, "Доработка").status_code == 200
    listed = {row["inspection_id"]: row for row in _fitter_list(client, task)["box_rework"]}
    assert set(listed) == {second, new} and len(listed[new]["items"]) == 1
    last = _hand_in(client, new, [listed[new]["items"][0]["number"]]).json()["box"]
    assert _qc(client, last["id"], last["version"], 1, 0).status_code == 200
    assert [row["inspection_id"] for row in _fitter_list(client, task)["box_rework"]] == [second]


def test_the_member_wide_list_shows_what_the_caller_owes_on_his_tasks_only(file_api):  # noqa: F811
    """`GET /qc/rework` без задания — блок «На доработке» вверху «Моих заданий»: доработка изделий и браки коробок (на
    доработке и ждущие ОТК в R) всех заданий, где вызывающий участник. Чужие и отменённые — нет, и с правкой производства
    тоже; запросов столько же для пяти заданий, что для одного."""
    from tests.production.test_api import MASTER_ID

    client, operator_id = file_api

    def owing(number):
        """КБ с доработкой изделия, браком коробки на доработке и сданным в R (по штуке)."""
        task = _task(client, f"773К.{number}", "КБ1", quantity=3, vswr="none")
        inspection = _reject(client, task, 0, 2, minutes=number * 10)
        assert _decide(client, inspection, "Доработка").status_code == 200
        first, second = _rejected_positions(task, inspection)
        assert _hand_in(client, inspection, [_serials(task)[first].number]).status_code == 200
        _hand(task, 1, minutes=number * 10 + 5)
        (item,) = [serial for serial in _serials(task).values() if serial.status == "В работе" and serial.box is None]
        version = _open_item_review(client, item.id)
        sent = client.post(f"/api/production/qc/items/{item.id}/decision",
                           json={"version": version, "decision": "rework", "reason": "Перепаять"})
        assert sent.status_code == 200, sent.text
        return task, inspection, item, second

    def mine(permissions) -> dict:
        _as(permissions, name="Монтажник")   # MASTER_ID
        response = client.get("/api/production/qc/rework")
        assert response.status_code == 200, response.text
        return response.json()

    assert mine({"myops": "view"}) == {"items": [], "box_rework": []}
    task, inspection, item, second = owing(1)
    foreign, *_rest = owing(2)
    _join(foreign, operator_id)
    assert mine({"myops": "view", "production": "edit"}) == {"items": [], "box_rework": []}   # не участник — ничего
    _join(task, MASTER_ID)
    found = mine({"myops": "view"})
    where = {"task_id": task["id"], "project": "773К.1", "item_index": "КБ1"}
    assert found["items"] == [{**where, "serial_id": str(item.id), "number": item.number, "short": ".КБ1.3",
                               "reason": "Перепаять", "attempt": 1}]
    (row,) = found["box_rework"]
    assert {key: row[key] for key in where} == where and row["inspection_id"] == inspection
    assert [piece["number"] for piece in row["items"]] == [_serials(task)[second].number]
    assert (row["pieces"]["rework"], row["pieces"]["rechecking"], [box["inspected"] for box in row["rework_boxes"]]) == (
        1, 1, [False])
    # Та же строка, что в карточке одного задания.
    assert _fitter_list(client, task) == found

    one = len(_statements_of(client, "/api/production/qc/rework"))
    others = [owing(number)[0] for number in range(3, 7)]
    for other in others:
        _join(other, MASTER_ID)
    everything = mine({"myops": "view"})
    assert {row["project"] for row in everything["box_rework"]} == {f"773К.{number}" for number in (1, 3, 4, 5, 6)}
    assert len(everything["items"]) == 5
    assert len(_statements_of(client, "/api/production/qc/rework")) == one
    with app.state.production_uow_factory() as uow:
        uow.session.execute(update(ProductionTaskRow).where(ProductionTaskRow.id == UUID(others[0]["id"]))
                            .values(status="Отменено"))
        uow.commit()
    assert {row["project"] for row in mine({"myops": "view"})["box_rework"]} == {f"773К.{number}" for number in (1, 4, 5, 6)}
    _as({"production": "edit"}, name="Мастер")
    assert client.get("/api/production/qc/rework").status_code == 403      # «Задания» не открыты


def test_the_rejection_list_and_the_board_carry_the_use_as_is_refusal_the_server_will_give(production_api):  # noqa: F811
    """Обход 26.12 quality-12: отказ «как есть» по классу дефекта известен заранее — он в ответе, и команда отвечает им же."""
    client, _ = production_api
    _as(QUALITY)
    task = _task(client, "760К.7", "КБ1", quantity=3, vswr="none")
    plain = _reject(client, task, 0, 1, character="Царапина")
    minor = _reject(client, task, 0, 1, character="4.6.16 Трубка-маркер", minutes=5)

    listed = {row["id"]: row["use_as_is_refusal"] for row in client.get("/api/production/qc/rejections").json()["rejections"]}
    board = {group["rejection"]["id"]: group["rejection"]["use_as_is_refusal"]
             for group in _board(client)["groups"] if group["kind"] == "box_reject"}

    assert listed == board and listed[minor] == ""
    assert "дефект записан без кода и класса СТО" in listed[plain]
    refused = _decide(client, plain, "Использовать как есть")
    assert (refused.status_code, refused.json()["detail"]) == (409, listed[plain])
    assert _decide(client, plain, "Доработка").status_code == 200
    replaced = _replace(client, plain, "Использовать как есть")
    assert (replaced.status_code, replaced.json()["detail"]) == (409, listed[plain])


def test_box_r_on_the_board_says_what_was_wrong_with_its_pieces(production_api):  # noqa: F811
    """Обход 26.12 quality-11: форма коробки после доработки называет брак — номер, характер, описание."""
    client, _ = production_api
    _as(QUALITY)
    task = _task(client, "760К.8", "КБ1", quantity=2, vswr="none")
    inspection = _reject(client, task, 1, 1)
    assert _decide(client, inspection, "Доработка").status_code == 200
    number = _pieces(client, inspection)["pieces"][0]["number"]
    assert _hand_in(client, inspection, [number]).status_code in (200, 201)

    [box] = [group["box"] for group in _board(client)["groups"] if group["kind"] == "batch"]
    [row] = client.get("/api/production/qc/rejections").json()["rejections"]
    assert box["rework_of"] == [row["defect_number"]]
    assert box["rework_defects"] == [{"number": row["defect_number"], "character": row["defect_character"],
                                      "description": row["defect_description"]}]


def test_scan_of_a_box_back_from_rework_waits_even_when_its_kb_is_shipped(production_api, monkeypatch):  # noqa: F811
    """На доске коробка R отгруженного КБ ждёт приёмки — скан говорит то же, а не «КБ уже отгружен»."""
    client, _ = production_api
    _as(QUALITY)
    task = _task(client, "760К.9", "КБ1", quantity=2, vswr="none")
    inspection = _reject(client, task, 1, 1)
    assert _decide(client, inspection, "Доработка").status_code == 200
    handed = _hand_in(client, inspection, [_pieces(client, inspection)["pieces"][0]["number"]])
    assert handed.status_code in (200, 201), handed.text
    box = handed.json()["box"]
    monkeypatch.setattr("app.workflows.qc_items_api.shipped_task_ids", lambda uow, tasks, *_: {item.id for item in tasks})

    assert [group["box"]["id"] for group in _board(client)["groups"] if group["kind"] == "batch"] == [box["id"]]
    for text in (box["number"], box["code"]):
        [found] = client.get("/api/production/qc/scan", params={"q": text}).json()["boxes"]
        assert (found["box_id"], found["state"]) == (box["id"], "waiting")
