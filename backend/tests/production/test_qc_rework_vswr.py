"""Замер КСВН и брак коробки ОТК (ревью #1573, круг 4): образец, забракованный вместе с коробкой, после доработки —
свидетель только себе (то же правило, что у доработки по изделию, `tests/workflows/test_qc_vswr_witness.py`); замер до
выдачи в доработку не в счёт ни в карточке изделия, ни в окне КБ, ни в очереди ВАЦ, ни при приёмке; карточка и окно
говорят, где штука брака коробки, словами журнала."""

from types import SimpleNamespace
from uuid import UUID

import pytest
from sqlalchemy import select

from app.main import app
from app.modules.production.infrastructure import ProductionQcRejectedPieceRow
from app.modules.production.qc_items import escalation
from app.modules.production.qc_pieces import BOX_REJECT_REFUSALS
from app.modules.production.vswr import AFTER_REWORK_GAP, VswrOutcome, VswrVerdict
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_qc_board_projects import _kb, _project, _task, file_api, projects_module  # noqa: F401
from tests.production.test_qc_items import _board, _caliper, _hand
from tests.production.test_qc_rework_return import (
    MINOR, QUALITY, _at, _decide, _hand_in, _open_item_review, _pieces, _qc, _rejected_positions, _serials,
)
from tests.workflows.test_coax_vswr_api import BAD, GOOD, NOW, _as, _body, _both, _instrument, _launch
from tests.workflows.test_otk_sample import _coax_etk
from tests.workflows.test_qc_vswr_witness import _accept, _passport, _tab

FIRST_ATTEMPT = "замер КСВН негоден в первой попытке ОТК"
FRESH = _both([(900, 2.5), (1000, 1.12), (2400, 1.28), (3000, 1.21)])   # другой годный замер, не повтор файла


def _coax(client, key, quantity, every=10):
    _as(QUALITY)
    return _launch(client, _coax_etk(None, key, vswr={"mode": "sample", "every": every}), key=f"rework-{key[2:]}",
                   quantity=quantity)


def _measure(client, task, analyser, content, position, name):
    _as(QUALITY)
    response = client.post("/api/production/vswr", json=_body(task, analyser, content, position=position, name=name))
    assert response.status_code == 200, response.text


def _card(client, serial_id) -> dict:
    _as(QUALITY)
    response = client.get(f"/api/production/qc/items/{serial_id}")
    assert response.status_code == 200, response.text
    return response.json()["item"]


def _tile(client, task, position) -> dict:
    _as(QUALITY)
    response = client.get(f"/api/production/qc/tasks/{task['id']}")
    assert response.status_code == 200, response.text
    return next(item for item in response.json()["items"] if item["position"] == position)


def _queue(client, task) -> dict:
    _as(QUALITY)
    rows = client.get("/api/production/vna-bench/queue").json()["tasks"]
    return next(row for row in rows if row["task_id"] == task["id"])


def _sent_to_rework(client, task, minutes):
    """Коробка из одной штуки забракована целиком, «Доработка», сдано в R. → (брак, коробка R)."""
    box = _hand(task, 1, minutes=minutes)
    _at(minutes)
    response = _qc(client, box.id, 1, 0, 1, character=MINOR)
    assert response.status_code == 200, response.text
    inspection = response.json()["inspection_id"]
    assert _rejected_positions(task, inspection) == [1]
    _at(minutes + 10)
    assert _decide(client, inspection, "Доработка").status_code == 200
    _at(minutes + 20)
    handed = _hand_in(client, inspection, [_serials(task)[1].number])
    assert handed.status_code == 200, handed.text
    return inspection, handed.json()["box"]


# --- образец, забракованный с коробкой -------------------------------------------------------------------------------


def test_a_sample_rejected_with_its_box_covers_only_itself_after_rework(file_api):  # noqa: F811
    """КБ «КСВН 1 из 10»: №1 негоден → брак коробки → «Доработка» → R → перемерен годно и принят. Группа собрана такой,
    каким был №1 до доработки: коробка с №2–4, которых никто не мерил, не принимается, паспорта нет ни у кого из них."""
    client, _ = file_api
    task = _coax(client, "КБ61", 10)
    analyser = _instrument(client)
    _measure(client, task, analyser, BAD, 1, "sn1.csv")
    _inspection, box_r = _sent_to_rework(client, task, 5)
    _at(40)
    _measure(client, task, analyser, GOOD, 1, "sn1-after.csv")
    _at(50)
    accepted = _qc(client, box_r["id"], box_r["version"], 1, 0)          # №1 — своим замером после доработки
    assert accepted.status_code == 200, accepted.text
    first = _serials(task)[1]
    assert first.status == "Принято ОТК" and _passport(client, task, 1)["passport_available"] is True

    box = _hand(task, 3, minutes=60)
    refused = _qc(client, box.id, 1, 3, 0)
    assert refused.status_code == 409, refused.text
    assert f"образец выборки {first.number}: {FIRST_ATTEMPT}" in refused.json()["detail"]
    assert {_serials(task)[position].status for position in (2, 3, 4)} == {"В работе"}

    for position in (2, 3, 4):
        _measure(client, task, analyser, GOOD, position, f"sn{position}.csv")
    assert _qc(client, box.id, 1, 3, 0).status_code == 200                # своими замерами — принимаются
    # Паспорт изделия вне выборки и вкладка «Паспорта»: образец №1 — по первой попытке, а не по замеру после доработки.
    _as(QUALITY)
    outside = client.get(f"/api/production/vswr/tasks/{task['id']}/serials/5/passport").json()
    assert outside["passport_available"] is False
    assert [unit["verdict"] for unit in outside["vswr_sample"]["units"]] == ["fail"]
    with app.state.production_uow_factory() as uow:
        from app.modules.production.passport_documents import passport_register

        register = {item.position: item for item in passport_register(uow.session)}
    assert register[1].standing[0] == "pass" and register[1].as_sample[0] == "fail"


def test_an_item_is_not_good_on_a_sample_reworked_with_its_box(file_api):  # noqa: F811
    """Смешанный КБ: №1 перемерен годно и ждёт ОТК в R — «Годен» №2 без своего замера всё равно 409; то же после приёмки
    R; со своим годным замером — «Годен»."""
    client, _ = file_api
    task = _coax(client, "КБ62", 3)
    analyser, caliper = _instrument(client), _caliper(client)
    _measure(client, task, analyser, BAD, 1, "sn1.csv")
    _inspection, box_r = _sent_to_rework(client, task, 5)
    _at(40)
    _measure(client, task, analyser, GOOD, 1, "sn1-after.csv")
    _hand(task, 2, minutes=45)
    first, second = _serials(task)[1], _serials(task)[2]
    refused = _accept(client, str(second.id), caliper)
    assert refused.status_code == 409, refused.text
    assert f"образец выборки {first.number}: {FIRST_ATTEMPT}" in refused.json()["detail"]
    _at(50)
    assert _qc(client, box_r["id"], box_r["version"], 1, 0).status_code == 200
    _as(QUALITY)
    version = _card(client, str(second.id))["version"]
    refused = client.post(f"/api/production/qc/items/{second.id}/decision", json={"version": version, "decision": "accept"})
    assert refused.status_code == 409 and FIRST_ATTEMPT in refused.json()["detail"], refused.text
    assert _tab(client, second.number)["status"] != "ready"
    _measure(client, task, analyser, GOOD, 2, "sn2.csv")
    version = _card(client, str(second.id))["version"]
    good = client.post(f"/api/production/qc/items/{second.id}/decision", json={"version": version, "decision": "accept"})
    assert good.status_code == 200, good.text


def test_a_sample_with_a_passing_first_measurement_still_covers_after_its_box_is_rejected(file_api):  # noqa: F811
    """Образец забракован коробкой по другому дефекту, замер первой попытки годен — группу он покрывает и дальше (как
    `test_a_sample_rejected_for_another_defect…`), а сам после доработки ждёт нового замера."""
    client, _ = file_api
    task = _coax(client, "КБ63", 3)
    analyser = _instrument(client)
    _measure(client, task, analyser, GOOD, 1, "sn1.csv")
    _inspection, box_r = _sent_to_rework(client, task, 5)
    box = _hand(task, 2, minutes=45)
    assert _qc(client, box.id, 1, 2, 0).status_code == 200
    refused = _qc(client, box_r["id"], box_r["version"], 1, 0)
    assert refused.status_code == 409 and AFTER_REWORK_GAP in refused.json()["detail"]


def test_a_box_reject_between_two_measurements_keeps_the_full_control():
    """Негодный замер, после которого изделие забраковали коробкой и переделали, годным перемером не перекрыт: сплошной
    контроль остаётся, как при «На доработку» по изделию. Переподключение в той же попытке — перекрывает."""
    serial = SimpleNamespace(id=UUID(int=1), position=1, factory_number="FRX.1")

    def measured(attempt, outcome, rejects):
        return SimpleNamespace(**vars(VswrOutcome(serial.id, attempt, NOW, outcome, box_rejects=rejects)),
                               verdict=outcome)

    fail = measured(1, VswrVerdict.FAIL, 0)
    assert escalation("sample", 10, [serial], [], [fail, measured(2, VswrVerdict.PASS, 0)]).escalated is False
    assert escalation("sample", 10, [serial], [], [fail, measured(2, VswrVerdict.PASS, 1)]).escalated is True


# --- карточка изделия, окно КБ, очередь ВАЦ --------------------------------------------------------------------------


def test_the_card_and_the_window_say_where_a_box_reject_piece_is(file_api):  # noqa: F811
    """Ни в одном состоянии карточка не предлагает проверять штуку брака коробки по изделию — и причина та же, что у
    отказа команды, хотя в другой коробке есть места; «Не сдано в ОТК» о ней больше не говорит никто."""
    client, _ = file_api
    task = _task(client, "780К.1", "КБ1", quantity=4, vswr="none")
    box = _hand(task, 2)
    inspection = _qc(client, box.id, 1, 0, 2, character=MINOR).json()["inspection_id"]
    _hand(task, 2, minutes=3)                                              # места в другой коробке есть
    first, second = (_serials(task)[position] for position in _rejected_positions(task, inspection))
    positions = {serial.id: position for position, serial in _serials(task).items()}

    def seen(serial):
        card, tile = _card(client, serial.id), _tile(client, task, positions[serial.id])
        assert (card["state"], card["state_name"]) == (tile["state"], tile["state_name"])
        return card["state"], card["state_name"], card["can_check"], card["blocked"]

    def command_refusal(serial):
        _as(QUALITY)
        refused = client.post(f"/api/production/qc/items/{serial.id}/checks/1", json={"version": 0, "result": "ok"})
        assert refused.status_code == 422, refused.text
        return refused.json()["detail"]

    assert seen(first) == ("rejected_batch", "Брак — приёмка коробкой", False, BOX_REJECT_REFUSALS["pending"])
    assert _decide(client, inspection, "Доработка").status_code == 200
    assert seen(first) == ("rework", "На доработке — сдать коробкой", False, BOX_REJECT_REFUSALS["rework"])
    box_r = _hand_in(client, inspection, [first.number]).json()["box"]
    waiting = ("waiting", f"Ждёт ОТК в коробке {box_r['code'] or box_r['number']}", False,
               BOX_REJECT_REFUSALS["rechecking"])
    assert seen(first) == waiting and command_refusal(first) == waiting[3]
    assert seen(second)[0] == "rework"
    assert _qc(client, box_r["id"], box_r["version"], 1, 0).status_code == 200
    assert seen(first) == ("accepted", "Принято из доработки", False, "")

    # Свободное изделие другой коробки проверяют по-прежнему, и о браке коробки ему ничего не сказано.
    other = next(serial for serial in _serials(task).values() if serial.status == "В работе")
    assert seen(other) == ("waiting", "Ждёт ОТК", True, "")


def test_a_conceded_piece_reads_accepted_and_keeps_its_measurement_and_passport(file_api):  # noqa: F811
    """«Как есть» прямо из брака: изделие не переделывали — журнал пишет момент допуска, а не выдачу в доработку, и
    годный замер до брака остаётся в силе (паспорт есть, новый замер не просят)."""
    client, _ = file_api
    task = _coax(client, "КБ64", 1)
    _measure(client, task, _instrument(client), GOOD, 1, "sn1.csv")
    box = _hand(task, 1, minutes=5)
    _at(5)
    inspection = _qc(client, box.id, 1, 0, 1, character=MINOR).json()["inspection_id"]
    _at(10)
    conceded = _decide(client, inspection, "Использовать как есть")
    assert conceded.status_code == 200, conceded.text
    with app.state.production_uow_factory() as uow:
        row = uow.session.scalar(select(ProductionQcRejectedPieceRow))
        assert row.released_at == row.closed_at is not None
        (outcome,) = uow.vswr.outcomes(serial_ids=[row.serial_id])
    assert (outcome.box_rejects, outcome.before_rework) == (0, False)
    card = _card(client, _serials(task)[1].id)
    assert (card["state"], card["state_name"], card["vswr_missing"]) == ("accepted", "Допущено «как есть»", False)
    assert _passport(client, task, 1)["passport_available"] is True


def test_a_measurement_before_the_rework_is_not_valid_anywhere_until_a_new_one(file_api):  # noqa: F811
    """Одно правило (`vswr.valid_now`): прежний годный замер штуки в доработке не в счёт в карточке, в окне КБ, в очереди
    ВАЦ (в неё штука возвращается, даже если она вне выборки) и при приёмке R; после нового годного — в счёт везде."""
    client, _ = file_api
    task = _coax(client, "КБ65", 3, every=3)
    analyser = _instrument(client)
    for position in (1, 2):
        _measure(client, task, analyser, GOOD, position, f"sn{position}.csv")
    before = _queue(client, task)
    assert (before["waiting"], before["total"], before["units"]) == (0, 1, [])
    box = _hand(task, 2, minutes=5)
    _at(5)
    inspection = _qc(client, box.id, 1, 0, 2, character=MINOR).json()["inspection_id"]
    first, second = (_serials(task)[position] for position in (1, 2))
    assert _card(client, first.id)["vswr_missing"] is False                # брак ещё не переделывали — замер в силе
    _at(10)
    assert _decide(client, inspection, "Доработка").status_code == 200
    stale = _card(client, first.id)
    assert (stale["vswr_missing"], stale["vswr_gap"]) == (True, AFTER_REWORK_GAP)
    _at(20)
    box_r = _hand_in(client, inspection, [first.number, second.number]).json()["box"]
    for position, serial in ((1, first), (2, second)):
        card, tile = _card(client, serial.id), _tile(client, task, position)
        assert (card["vswr_missing"], card["vswr_gap"]) == (True, AFTER_REWORK_GAP)
        assert (tile["vswr"], tile["vswr_gap"]) == (None, AFTER_REWORK_GAP)
    waiting = _queue(client, task)
    assert (waiting["waiting"], waiting["total"]) == (2, 2)                # №2 вне выборки, но мерили — нужен свой новый
    assert [(unit["position"], unit["verdict"], unit["verdict_name"]) for unit in waiting["units"]] == [
        (1, "none", AFTER_REWORK_GAP), (2, "none", AFTER_REWORK_GAP)]
    assert _qc(client, box_r["id"], box_r["version"], 2, 0).status_code == 409

    _at(30)
    for position in (1, 2):
        _measure(client, task, analyser, FRESH, position, f"new{position}.csv")
    for position, serial in ((1, first), (2, second)):
        card, tile = _card(client, serial.id), _tile(client, task, position)
        assert (card["vswr_missing"], card["vswr_gap"], tile["vswr"]["verdict"], tile["vswr_gap"]) == (False, "", "pass", "")
    assert _queue(client, task)["waiting"] == 0
    _at(40)
    assert _qc(client, box_r["id"], box_r["version"], 2, 0).status_code == 200


# --- доска: КБ по изделиям с коробкой R -----------------------------------------------------------------------------


def _waiting_r(client, project):
    """КБ, который ОТК проверяет по изделиям (есть попытка ОТК другой штуки), и одна штука брака коробки в R."""
    task = _task(client, project, "КБ1", quantity=2, vswr="none")
    box = _hand(task, 1)
    inspection = _qc(client, box.id, 1, 0, 1, character=MINOR).json()["inspection_id"]
    _hand(task, 1, minutes=3)
    other = next(serial for serial in _serials(task).values() if serial.status == "В работе")
    _open_item_review(client, other.id)
    assert _decide(client, inspection, "Доработка").status_code == 200
    (position,) = _rejected_positions(task, inspection)
    return task, _hand_in(client, inspection, [_serials(task)[position].number]).json()["box"]


@pytest.mark.parametrize("by_items", [True, False])
def test_a_shipped_kb_reads_the_same_and_still_shows_box_r(file_api, monkeypatch, by_items):  # noqa: F811
    """КБ отгружен мимо ОТК, а штука лежит в R: строка КБ у обоих режимов — «принято», ничего не «ждёт»; сама коробка R
    на доске видна и принимается — иначе её брак не закрыть."""
    client, _ = file_api
    if by_items:
        task, box_r = _waiting_r(client, "781К.1")
    else:
        task = _task(client, "781К.1", "КБ1", quantity=2, vswr="none")
        box = _hand(task, 2)
        inspection = _qc(client, box.id, 1, 1, 1, character=MINOR).json()["inspection_id"]
        assert _decide(client, inspection, "Доработка").status_code == 200
        (position,) = _rejected_positions(task, inspection)
        box_r = _hand_in(client, inspection, [_serials(task)[position].number]).json()["box"]
    sister = _task(client, "781К.1", "КБ2", quantity=1, vswr="none")       # активная сестра держит проект на доске
    _hand(sister, 1, minutes=7)
    shipped = lambda uow, tasks: {item.id for item in tasks if item.id == UUID(task["id"])}  # noqa: E731
    monkeypatch.setattr("app.workflows.qc_items_api.shipped_task_ids", shipped)
    monkeypatch.setattr(projects_module, "shipped_task_ids", shipped)
    _as(QUALITY)
    board = _board(client)
    kb = _kb(_project(board, "781К.1"), "КБ1")
    assert kb["batch"] is not by_items
    assert kb["counts"]["waiting"] == (1 if by_items else 0)                # у КБ по изделиям — начатая попытка ОТК
    assert kb["counts"]["accepted"] == (1 if by_items else 2)
    groups = [group for group in board["groups"] if group["task"] and group["task"]["id"] == task["id"]]
    assert [group["box"]["id"] for group in groups if group["kind"] == "batch"] == [box_r["id"]]
    assert _qc(client, box_r["id"], box_r["version"], 1, 0).status_code == 200


def test_a_kb_by_items_with_only_box_r_waiting_has_its_hand_in_date(file_api):  # noqa: F811
    """КБ по изделиям только по ЭТК (попыток ОТК нет), ждёт одна коробка R: «сдано» — её дата, а не пусто."""
    client, _ = file_api
    task = _task(client, "783К.1", "КБ1", quantity=1, vswr="all")
    _inspection, box_r = _sent_to_rework(client, task, 5)
    _as(QUALITY)
    kb = _kb(_project(_board(client), "783К.1"), "КБ1")
    assert (kb["batch"], kb["counts"]["waiting"]) == (False, 1)
    with app.state.production_uow_factory() as uow:
        closed = uow.boxes.get(UUID(box_r["id"])).closed_at
    assert kb["handed_at"] == closed.isoformat()


# --- один КБ с обоими видами брака -----------------------------------------------------------------------------------


def test_one_kb_with_a_reject_by_items_and_a_reject_by_count(file_api):  # noqa: F811
    """В одном КБ брак, решённый по изделию, и брак, принятый числом: команды коробки решают только второй, список и доска
    различают их, и КБ становится готовым."""
    client, _ = file_api
    task = _task(client, "782К.1", "КБ1", quantity=2, vswr="none")
    counted = _hand(task, 1)
    by_count = _qc(client, counted.id, 1, 0, 1, character=MINOR).json()["inspection_id"]
    _hand(task, 1, minutes=3)
    item = next(serial for serial in _serials(task).values() if serial.status == "В работе")
    version = _open_item_review(client, item.id)
    rejected = client.post(f"/api/production/qc/items/{item.id}/decision", json={
        "version": version, "decision": "reject", "defect_character": MINOR, "defect_description": "смазана"})
    assert rejected.status_code == 200, rejected.text
    disposed = client.post(f"/api/production/qc/items/{item.id}/disposition", json={
        "version": _card(client, item.id)["review_version"], "disposition": "Списание", "act_reference": "Акт 1"})
    assert disposed.status_code == 200, disposed.text
    listed = {row["id"]: row["by_items"] for row in client.get("/api/production/qc/rejections").json()["rejections"]}
    assert listed.pop(by_count) is False and list(listed.values()) == [True]
    (by_items,) = listed
    refused = _decide(client, by_items, "Доработка")
    assert refused.status_code == 422 and "решал по изделиям" in refused.json()["detail"]

    assert _decide(client, by_count, "Доработка").status_code == 200
    (position,) = _rejected_positions(task, by_count)
    box_r = _hand_in(client, by_count, [_serials(task)[position].number]).json()["box"]
    assert _card(client, item.id)["state"] == "scrapped"                   # своё решение ОТК — словами попытки, не журнала
    assert _qc(client, box_r["id"], box_r["version"], 1, 0).status_code == 200
    kb = _kb(_project(_board(client), "782К.1"), "КБ1")
    assert (kb["counts"]["accepted"], kb["counts"]["scrapped"], kb["done"]) == (1, 1, True)
    assert {piece["state"] for piece in _pieces(client, by_items)["pieces"]} == {"scrapped"}
