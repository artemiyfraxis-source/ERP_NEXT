"""Замер КСВН и брак коробки ОТК (ревью #1573, круги 4 и 5): образец, забракованный вместе с коробкой, после доработки —
свидетель только себе (то же правило, что у доработки по изделию, `tests/workflows/test_qc_vswr_witness.py`); замер до
выдачи в доработку не в счёт ни в карточке изделия, ни в окне КБ, ни в очереди ВАЦ, ни при приёмке; карточка и окно
говорят, где штука брака коробки, словами журнала."""

from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID

import pytest
from sqlalchemy import select

from app.main import app
from app.modules.production.infrastructure import ProductionQcRejectedPieceRow
from app.modules.production.qc_items import escalation
from app.modules.production.qc_pieces import BOX_REJECT_REFUSALS
from app.modules.production.vswr import AFTER_REWORK_GAP, VswrOutcome, VswrVerdict
from tests.evidence_guards import evidence_unlocked
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_qc_board_projects import _kb, _project, _task, file_api, projects_module  # noqa: F401
from tests.production.test_qc_items import _board, _caliper, _hand
from tests.production.test_qc_rework_return import (
    LENGTH, MASTER, MINOR, QUALITY, _at, _cancel, _decide, _hand_in, _open_item_review, _pieces, _qc, _rejected_positions,
    _serials,
)
from tests.workflows.test_coax_vswr_api import BAD, GOOD, NOW, _as, _body, _both, _instrument, _launch
from tests.workflows.test_otk_sample import _coax_etk
from tests.workflows.test_item_passport import _archive, _text
from tests.workflows.test_qc_vswr_witness import _accept, _passport, _pdf, _public, _tab, configured  # noqa: F401

FIRST_ATTEMPT = "замер КСВН негоден в первой попытке ОТК"
FRESH = _both([(900, 2.5), (1000, 1.12), (2400, 1.28), (3000, 1.21)])   # другой годный замер, не повтор файла
THIRD = _both([(900, 2.5), (1000, 1.14), (2400, 1.22), (3000, 1.19)])   # и ещё один


def _coax(client, key, quantity, every=10):
    """КБ с КСВН «1 из `every`»; None — каждое изделие."""
    _as(QUALITY)
    control = {"mode": "sample", "every": every} if every else {"mode": "all"}
    return _launch(client, _coax_etk(None, key, vswr=control), key=f"rework-{key[2:]}", quantity=quantity)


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
    assert command_refusal(first) == BOX_REJECT_REFUSALS["pending"]
    assert _decide(client, inspection, "Доработка").status_code == 200
    assert seen(first) == ("rework", "На доработке — сдать коробкой", False, BOX_REJECT_REFUSALS["rework"])
    assert command_refusal(first) == BOX_REJECT_REFUSALS["rework"]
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
    """КБ отгружен мимо ОТК, а штука лежит в R: решения по ней ещё нет — у обоих режимов она «ждёт», а не «принято», КБ
    не готов и проект остаётся в «Проектах в ОТК»; остальное принято. Сама коробка R на доске видна и принимается."""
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
    shipped = lambda uow, tasks, *_: {item.id for item in tasks if item.id == UUID(task["id"])}  # noqa: E731
    monkeypatch.setattr("app.workflows.qc_items_api.shipped_task_ids", shipped)
    monkeypatch.setattr(projects_module, "shipped_task_ids", shipped)
    _as(QUALITY)
    board = _board(client)
    kb = _kb(_project(board, "781К.1"), "КБ1")
    assert kb["batch"] is not by_items
    assert kb["counts"]["waiting"] == (2 if by_items else 1)                # у КБ по изделиям — ещё начатая попытка ОТК
    assert kb["counts"]["accepted"] == (0 if by_items else 1) and kb["done"] is False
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


# --- круг 5: старый замер не проходит ни отменой сдачи, ни решением контролёра ----------------------------------------


def _measurements(serial_id) -> int:
    with app.state.production_uow_factory() as uow:
        return len(uow.vswr.outcomes(serial_ids=[serial_id]))


def test_a_measurement_made_in_box_r_is_void_after_the_hand_in_is_cancelled(file_api):  # noqa: F811
    """Померено годно в R → сдачу отменили → изделие снова у монтажника и сдано ещё раз: приёмка по тому замеру — 409,
    нужен новый."""
    client, _ = file_api
    task = _coax(client, "КБ71", 1)
    analyser = _instrument(client)
    _measure(client, task, analyser, GOOD, 1, "sn1.csv")
    inspection, box_r = _sent_to_rework(client, task, 5)
    _at(30)
    _measure(client, task, analyser, FRESH, 1, "in-r.csv")
    assert _card(client, _serials(task)[1].id)["vswr_missing"] is False
    _at(40)
    cancelled = _cancel(client, box_r)
    assert cancelled.status_code == 200, cancelled.text
    assert _card(client, _serials(task)[1].id)["vswr_gap"] == AFTER_REWORK_GAP
    _at(50)
    again = _hand_in(client, inspection, [_serials(task)[1].number]).json()["box"]
    refused = _qc(client, again["id"], again["version"], 1, 0)
    assert refused.status_code == 409 and AFTER_REWORK_GAP in refused.json()["detail"], refused.text
    assert _passport(client, task, 1)["passport_available"] is False
    _at(60)
    _measure(client, task, analyser, THIRD, 1, "again.csv")
    assert _qc(client, again["id"], again["version"], 1, 0).status_code == 200


def _rework_by_item(client, serial_id, minutes):
    """«На доработку» по изделию и «Сдать после доработки» монтажником."""
    _at(minutes)
    version = _open_item_review(client, serial_id)
    sent = client.post(f"/api/production/qc/items/{serial_id}/decision",
                       json={"version": version, "decision": "rework", "reason": "Перепаять"})
    assert sent.status_code == 200, sent.text


def _back_by_item(client, serial_id, minutes):
    _at(minutes)
    _as(MASTER, name="Мастер")
    assert client.post(f"/api/production/my/serials/{serial_id}/rework-done").status_code == 200


@pytest.mark.parametrize("by_box", [True, False])
def test_the_controller_cannot_confirm_a_held_measurement_made_before_the_rework(file_api, by_box):  # noqa: F811
    """«Годно» через переход без данных ждало подтверждения; изделие переделали (по браку коробки или по изделию).
    Подтверждение записало бы старый замер этой минутой — отказ, записи нет, приёмка по нему — отказ."""
    from uuid import uuid4

    from app.modules.production.domain import ProductionValidationError
    from app.modules.production.vswr import confirm_pass
    from tests.factories import Actor
    from tests.workflows.test_coax_vswr_api import _hold

    client, _ = file_api
    task = _coax(client, "КБ72", 1)
    analyser = _instrument(client)
    _measure(client, task, analyser, GOOD, 1, "sn1.csv")
    _hold(task, 1)
    if by_box:
        _inspection, box_r = _sent_to_rework(client, task, 5)
    else:
        _hand(task, 1, minutes=5)
        _rework_by_item(client, _serials(task)[1].id, 10)
        _back_by_item(client, _serials(task)[1].id, 20)
    serial = _serials(task)[1]

    def confirm(minutes):
        with app.state.production_uow_factory() as uow:
            confirm_pass(UUID(task["id"]), 1, "Переход проверен", Actor(id=uuid4(), name="Контролёр", department="ОТК"),
                         NOW + timedelta(minutes=minutes), uow)
            uow.commit()

    with pytest.raises(ProductionValidationError, match="сделан до доработки изделия"):
        confirm(30)
    assert _measurements(serial.id) == 1
    _at(40)
    _measure(client, task, analyser, FRESH, 1, "new.csv")
    _hold(task, 1)
    confirm(50)                                                            # новый замер подтверждают как обычно
    if by_box:
        assert _qc(client, box_r["id"], box_r["version"], 1, 0).status_code == 200


def test_an_old_border_series_made_before_the_rework_neither_decides_nor_blocks(file_api):  # noqa: F811
    """Старая серия «на границе» (до 04.12.2026) ждала решения контролёра. После доработки решить по ней нельзя, но и
    новому замеру она не мешает: иначе изделие не принять никогда."""
    from uuid import uuid4

    from app.modules.production.domain import ProductionValidationError
    from app.modules.production.infrastructure import ProductionVswrMeasurementRow
    from app.modules.production.vswr import border_decision
    from tests.factories import Actor

    client, _ = file_api
    task = _coax(client, "КБ73", 1)
    analyser = _instrument(client)
    _measure(client, task, analyser, GOOD, 1, "sn1.csv")
    _at(1)
    _measure(client, task, analyser, THIRD, 1, "sn1-2.csv")
    with app.state.production_uow_factory() as uow:
        first, second = uow.session.scalars(select(ProductionVswrMeasurementRow).order_by(
            ProductionVswrMeasurementRow.attempt))
        with evidence_unlocked(uow.session, "production_vswr_measurements"):   # как их писало правило до 04.12.2026
            for row in (first, second):
                row.verdict, row.verdict_reason, row.uncertainty = "border", "На границе допуска", Decimal("0.2")
            second.repeat_of = first.id
        uow.commit()
    inspection, box_r = _sent_to_rework(client, task, 5)
    with app.state.production_uow_factory() as uow, pytest.raises(ProductionValidationError, match="до доработки изделия"):
        border_decision(UUID(task["id"]), 1, True, Actor(id=uuid4(), name="Контролёр", department="ОТК"),
                        NOW + timedelta(minutes=30), uow)
    _at(40)
    _measure(client, task, analyser, FRESH, 1, "new.csv")
    with app.state.production_uow_factory() as uow:
        assert uow.vswr.latest_for_serial(_serials(task)[1].id).repeat_of is None      # не перемер старой серии
    assert _qc(client, box_r["id"], box_r["version"], 1, 0).status_code == 200


# --- круг 5: паспорта ------------------------------------------------------------------------------------------------


def test_a_piece_of_a_good_group_gets_its_passport_though_another_sample_failed(file_api):  # noqa: F811
    """«КСВН 1 из 3», 6 шт: образец №1 негоден и доработан, образец №4 годен. №5 судят по №4: лист подтверждает
    соответствие, лежит в архиве, страница изделия — «Годно»; негодный №1 виден в таблице выборки и ему не свидетель."""
    client, _ = file_api
    task = _coax(client, "КБ74", 6, every=3)
    analyser = _instrument(client)
    _measure(client, task, analyser, BAD, 1, "sn1.csv")
    _inspection, box_r = _sent_to_rework(client, task, 5)
    _at(40)
    _measure(client, task, analyser, GOOD, 1, "sn1-after.csv")
    assert _qc(client, box_r["id"], box_r["version"], 1, 0).status_code == 200
    for position in (2, 3, 4):                                             # №2, 3 — своими замерами, №4 — образец
        _measure(client, task, analyser, GOOD, position, f"sn{position}.csv")
    box = _hand(task, 5, minutes=60)
    accepted = _qc(client, box.id, 1, 5, 0)
    assert accepted.status_code == 200, accepted.text
    fifth, fourth = _serials(task)[5], _serials(task)[4]
    _as(QUALITY)
    passport = _passport(client, task, 5)
    assert [(unit["position"], unit["verdict"]) for unit in passport["vswr_sample"]["units"]] == [(1, "fail"), (4, "pass")]
    assert (passport["passport_available"], passport["vswr_witness"]["position"]) == (True, 4)
    sheet = _pdf(client, task, 5)
    assert sheet.status_code == 200
    body = _text(sheet.content)
    assert "подтверждает соответствие сборки требованиям" in body and "требованиям не соответствует" not in body
    assert f"образец группы изделия — {fourth.number}" in body
    assert fifth.number in {number for _basis, _measurement, number in _archive()}
    page, _public_pdf = _public(client, fifth.number)
    assert page.status_code == 200 and "Годно по выборке партии" in page.text and "не принята" not in page.text


def test_a_scrapped_sample_still_speaks_for_its_group_by_its_first_attempt(file_api):  # noqa: F811
    """Образец забракован коробкой и списан: негодный замер первой попытки группу не покрывает, годный (брак по другому
    дефекту) — покрывает."""
    client, _ = file_api
    _as(QUALITY)
    analyser = _instrument(client)
    for minutes, key, content, status in ((5, "КБ75", BAD, 409), (15, "КБ76", GOOD, 200)):
        task = _coax(client, key, 3)
        _measure(client, task, analyser, content, 1, "sn1.csv")
        box = _hand(task, 1, minutes=minutes)
        inspection = _qc(client, box.id, 1, 0, 1, character=MINOR).json()["inspection_id"]
        assert _decide(client, inspection, "Списание").status_code == 200
        rest = _hand(task, 2, minutes=minutes + 4)
        answer = _qc(client, rest.id, 1, 2, 0)
        assert answer.status_code == status, (key, answer.text)


CONCESSION = ("Допущено с отклонением по решению Мастер от 22.09.2026", "«использовать как есть»", "Акт 22.12-1",
              "4.6.16 Маркировка", "Соответствие требованиям чертежа в части отклонения не подтверждается")


@pytest.mark.parametrize("coax", [True, False])
def test_a_box_concession_prints_the_deviation_in_the_passport(file_api, coax):  # noqa: F811
    """Допущенное «как есть» по браку коробки (коробка C) — как допуск изделия: в паспорте решение, акт и отклонение, а
    не «подтверждает соответствие»; обычному изделию той же коробки B — полное соответствие."""
    client, _ = file_api
    if coax:
        task = _coax(client, "КБ77", 2, every=2)
        analyser = _instrument(client)
        for position in (1, 2):
            _measure(client, task, analyser, GOOD, position, f"sn{position}.csv")
    else:
        task = _task(client, "784К.1", "КБ1", quantity=2, vswr="none")
    box = _hand(task, 2, minutes=5)
    inspection = _qc(client, box.id, 1, 1, 1, character=MINOR).json()["inspection_id"]
    number = _pieces(client, inspection)["defect_number"]
    assert _decide(client, inspection, "Использовать как есть").status_code == 200
    (position,) = _rejected_positions(task, inspection)
    _as(QUALITY)
    body = _text(_pdf(client, task, position).content)
    assert all(part in body for part in (*CONCESSION, number)), body
    assert "ОТК подтверждает соответствие" not in body
    other = _text(_pdf(client, task, 3 - position).content)
    assert "ОТК подтверждает соответствие" in other and "Допущено с отклонением" not in other


def test_a_box_concession_is_named_in_the_batch_passport(file_api):  # noqa: F811
    """Паспорт на партию («Контроль ОТК» — без проверки): допущенное по браку коробки — строкой допуска и в перечне."""
    from tests.workflows.test_otk_sample import _harness

    client, _ = file_api
    _as(QUALITY)
    task = _launch(client, _harness({"mode": "none"}, index="КБ78"), key="rework-batch-78", quantity=3)
    box = _hand(task, 3)
    inspection = _qc(client, box.id, 1, 2, 1, character=MINOR).json()["inspection_id"]
    assert _decide(client, inspection, "Использовать как есть").status_code == 200
    (position,) = _rejected_positions(task, inspection)
    passport = _passport(client, task, position)
    number = _serials(task)[position].number
    assert (passport["kind"], passport["quantity"], passport["conceded"]) == ("batch", 3, [number])
    (row,) = [row for row in passport["checklist"] if row["kind"] == "concession"]
    assert row["title"] == number and all(part in row["criterion"] for part in CONCESSION)


# --- круг 5: карточка, окно, стенд, реестр, очередь ВАЦ --------------------------------------------------------------


def test_a_piece_accepted_by_its_box_reads_accepted_with_who_and_when(file_api):  # noqa: F811
    """Принятое обычной коробкой, после доработки и «как есть» — «Годен» / словами журнала, когда и кем (из приёмки
    коробки), с паспортом; раньше — «Не сдано в ОТК» и без кнопки «Паспорт»."""
    client, _ = file_api
    task = _task(client, "785К.1", "КБ1", quantity=4, vswr="none")
    box = _hand(task, 3, minutes=1)
    _at(2)
    inspection = _qc(client, box.id, 1, 1, 2, character=MINOR).json()["inspection_id"]
    first, second = _rejected_positions(task, inspection)
    (plain,) = {1, 2, 3} - {first, second}
    _at(5)
    assert _decide(client, inspection, "Доработка").status_code == 200
    _at(6)
    box_r = _hand_in(client, inspection, [_serials(task)[first].number, _serials(task)[second].number]).json()["box"]
    _at(9)
    second_reject = _qc(client, box_r["id"], box_r["version"], 1, 1, character=MINOR).json()["inspection_id"]
    (again,) = _rejected_positions(task, second_reject)
    (back,) = {first, second} - {again}
    _at(12)
    assert _decide(client, second_reject, "Использовать как есть").status_code == 200
    for position, name, minutes in ((plain, "Годен", 2), (back, "Принято из доработки", 9), (again, "Допущено «как есть»", 12)):
        tile, card = _tile(client, task, position), _card(client, _serials(task)[position].id)
        for shown in (tile, card):
            assert (shown["state"], shown["state_name"], shown["passport_available"]) == ("accepted", name, True)
            assert shown["decided_at"][:16] == (NOW + timedelta(minutes=minutes)).replace(tzinfo=None).isoformat()[:16]
            assert shown["inspector"] == "Мастер"
        assert (card["can_check"], card["can_measure"], card["blocked"]) == (False, False, "")
    assert _tile(client, task, 4)["state"] == "idle"                       # действительно не сдано


@pytest.mark.parametrize("done", [False, True])
def test_the_vna_queue_takes_back_a_piece_reworked_by_item_and_of_a_finished_task(file_api, done):  # noqa: F811
    """Доработка ПО ИЗДЕЛИЮ с прежним годным замером: пока у монтажника — не в очереди (замер сервер не запишет), сдано —
    в очереди «нужен новый замер…», померено — ушло. В задании «Выполнено» — так же, и только вернувшиеся."""
    client, _ = file_api
    task = _coax(client, "КБ79", 2, every=None)
    analyser = _instrument(client)
    _measure(client, task, analyser, GOOD, 1, "sn1.csv")
    _hand(task, 1, minutes=2)
    serial = _serials(task)[1]
    if done:
        _finish(task)

    def waiting():
        _as(QUALITY)
        row = next((row for row in client.get("/api/production/vna-bench/queue").json()["tasks"]
                    if row["task_id"] == task["id"]), None)
        return [] if row is None else [(unit["position"], unit["verdict_name"]) for unit in row["units"]]

    others = [] if done else [(2, "нет замера")]
    assert waiting() == others
    _rework_by_item(client, serial.id, 10)
    assert waiting() == others
    _back_by_item(client, serial.id, 20)
    assert waiting() == [(1, AFTER_REWORK_GAP), *others]
    tile = _tile(client, task, 1)
    assert (tile["vswr"], tile["vswr_gap"], tile["can_measure"]) == (None, AFTER_REWORK_GAP, True)
    _at(30)
    _measure(client, task, analyser, FRESH, 1, "new.csv")
    assert waiting() == others


def _finish(task) -> None:
    from app.modules.production.infrastructure import ProductionTaskRow

    with app.state.production_uow_factory() as uow:
        row = uow.session.get(ProductionTaskRow, UUID(task["id"]))
        row.status, row.finished_at, row.finished_by, row.finish_basis = "Выполнено", NOW, "Мастер", "stages"
        uow.commit()


def test_the_bench_and_the_acceptance_window_count_only_measurements_that_stand(file_api):  # noqa: F811
    """«Померено N из M» стенда, списка заданий и окна приёмки коробки R — то же, что решит приёмка: замер до доработки не
    в счёт, изделие вне выборки, которое мерили, — в требуемых; у штуки на стенде `latest` пуст, причина названа."""
    client, _ = file_api
    task = _coax(client, "КБ80", 3, every=3)
    analyser = _instrument(client)
    for position in (1, 2):
        _measure(client, task, analyser, GOOD, position, f"sn{position}.csv")

    def progress():
        _as(QUALITY)
        bench = client.get(f"/api/production/vswr/tasks/{task['id']}").json()
        listed = next(row for row in client.get("/api/production/vswr/tasks").json()["tasks"] if row["id"] == task["id"])
        plan = client.get(f"/api/production/qc/plan/{task['id']}").json()["vswr"]
        window = client.get(f"/api/production/qc/tasks/{task['id']}").json()["vswr"]
        found = {(value["measured"], value["total"]) for value in (bench["required"], listed["required"], plan, window)}
        assert len(found) == 1, (bench["required"], listed["required"], plan, window)
        return found.pop(), {row["position"]: row for row in bench["serials"]}

    assert progress()[0] == (1, 1)
    box = _hand(task, 2, minutes=5)
    inspection = _qc(client, box.id, 1, 0, 2, character=MINOR).json()["inspection_id"]
    _at(10)
    assert _decide(client, inspection, "Доработка").status_code == 200
    counted, rows = progress()                                             # у монтажника: мерить нельзя, замер — как был
    assert counted == (0, 1) and rows[1]["latest"] is not None and rows[1]["vswr_gap"] == AFTER_REWORK_GAP
    _at(20)
    box_r = _hand_in(client, inspection, [_serials(task)[position].number for position in (1, 2)]).json()["box"]
    counted, rows = progress()
    assert counted == (0, 2)
    for position in (1, 2):
        row = rows[position]
        assert (row["latest"], row["attempts"], row["in_sample"], row["vswr_gap"]) == (None, 1, True, AFTER_REWORK_GAP)
    assert (rows[3]["in_sample"], rows[3]["vswr_gap"]) == (False, "")
    assert _qc(client, box_r["id"], box_r["version"], 2, 0).status_code == 409
    _at(30)
    for position in (1, 2):
        _measure(client, task, analyser, FRESH, position, f"new{position}.csv")
    counted, rows = progress()
    assert counted == (1, 1) and rows[1]["latest"]["verdict"] == "pass" and rows[2]["vswr_gap"] == ""
    assert _qc(client, box_r["id"], box_r["version"], 2, 0).status_code == 200


def test_the_registry_row_does_not_show_the_old_pass(file_api):  # noqa: F811
    client, _ = file_api
    task = _coax(client, "КБ81", 1)
    analyser = _instrument(client)
    _measure(client, task, analyser, GOOD, 1, "sn1.csv")

    def verdict():
        _as(QUALITY)
        card = client.get("/api/production/registry/kb", params={"project": task["project"], "item": task["item"]}).json()
        return next(row for row in card["rows"] if row["position"] == 1)["vswr"]["verdict_name"]

    assert verdict() == "Годно"
    _sent_to_rework(client, task, 5)
    assert verdict() == AFTER_REWORK_GAP
    _at(40)
    _measure(client, task, analyser, FRESH, 1, "new.csv")
    assert verdict() == "Годно"


def test_the_auto_accept_note_never_asks_to_accept_a_piece_of_box_r(file_api):  # noqa: F811
    """Отметка «автоприёмка не выполнялась — примите» — про изделие, которое принимают по изделию. Штуку коробки R
    принимает коробка, и отметка прежнего замера о переделанном изделии не говорит."""
    from uuid import uuid4

    from app.shared.events import AuditEvent
    from app.workflows.otk_passport_print import AUTO_ACCEPT_SKIPPED, auto_accept_notes
    from tests.factories import Actor

    client, _ = file_api
    task = _coax(client, "КБ82", 1)
    analyser = _instrument(client)

    def mark():
        with app.state.production_uow_factory() as uow:
            latest = uow.vswr.latest_for_serial(serial_id)
            uow.audit.add(AuditEvent(id=uuid4(), aggregate_id=serial_id, event_type=AUTO_ACCEPT_SKIPPED, occurred_at=NOW,
                                     actor=Actor(id=uuid4(), name="Стенд", department="ОТК"),
                                     details={"measurement_id": str(latest.id)}))
            uow.commit()

    def note():
        with app.state.production_uow_factory() as uow:
            return auto_accept_notes(uow, [serial_id], lambda _serial: False).get(serial_id, "")

    _measure(client, task, analyser, GOOD, 1, "sn1.csv")
    serial_id = _serials(task)[1].id
    mark()
    assert note() != ""
    _sent_to_rework(client, task, 5)
    assert note() == ""                                                    # замер до доработки
    _at(40)
    _measure(client, task, analyser, FRESH, 1, "new.csv")
    mark()
    assert note() != "" and _card(client, serial_id)["auto_accept_note"] == ""
    assert _tile(client, task, 1)["auto_accept_note"] == ""


# --- круг 5: сплошной контроль и «Готово» ----------------------------------------------------------------------------


def test_a_box_reject_puts_a_sampled_kb_on_full_control(file_api):  # noqa: F811
    """«Контроль ОТК 1 из 5»: брак, принятый коробкой числом, переводит КБ на сплошной контроль так же, как «Брак»
    изделия, — и «Доработка» его не снимает."""
    from tests.workflows.test_otk_sample import _harness

    client, _ = file_api
    _as(QUALITY)
    task = _launch(client, _harness({"mode": "sample", "every": 5}, index="КБ83"), key="rework-full-83", quantity=6)

    def control():
        _as(QUALITY)
        return client.get(f"/api/production/qc/tasks/{task['id']}").json()["otk_control"]

    assert control()["escalated"] is False
    box = _hand(task, 2)
    inspection = _qc(client, box.id, 1, 1, 1, character=LENGTH).json()["inspection_id"]
    found = control()
    number = _serials(task)[_rejected_positions(task, inspection)[0]].number
    assert found["escalated"] is True
    assert f"{number}: брак коробки {_pieces(client, inspection)['defect_number']} ОТК" in found["escalation_reason"]
    assert _decide(client, inspection, "Доработка").status_code == 200
    assert control()["escalated"] is True


def test_a_finished_task_with_owed_pieces_is_not_made(file_api):  # noqa: F811
    """Задание «Выполнено», а штука брака коробки ещё должна КБ: «Готово» нет, пока её не примут — статус задания
    доработка не меняет, а КБ с ней не готов."""
    from tests.production.test_qc_rework_return import _ladder

    client, _ = file_api
    task = _task(client, "786К.1", "КБ1", quantity=2, vswr="none")
    box = _hand(task, 2)
    _finish(task)
    assert _ladder(task)["made"] is True
    inspection = _qc(client, box.id, 1, 1, 1, character=MINOR).json()["inspection_id"]
    assert _ladder(task)["made"] is False
    assert _decide(client, inspection, "Доработка").status_code == 200
    (position,) = _rejected_positions(task, inspection)
    box_r = _hand_in(client, inspection, [_serials(task)[position].number]).json()["box"]   # сдать можно и в «Выполнено»
    assert _ladder(task)["made"] is False
    assert _qc(client, box_r["id"], box_r["version"], 1, 0).status_code == 200
    assert _ladder(task)["made"] is True


# --- круг 6: отказ называет путь, который есть; одно поле «паспорт выдаётся» --------------------------------------------


def test_the_refusal_of_a_concession_names_a_path_the_server_accepts(file_api):  # noqa: F811
    """«Как есть» штуке, которую не мерили: в браке коробки и на доработке замер не записать, поэтому совет — не «сначала
    замер на стенде», а «Доработка» → сдать → замер → приёмка; и этот путь проходит до конца. Приёмке коробки совет
    прежний: её изделия мерить можно."""
    from app.workflows.otk_sample import MEASURE_AFTER_REWORK, MEASURE_THEN_ACCEPT
    from tests.production.test_qc_rework_return import _replace

    client, _ = file_api
    task = _coax(client, "КБ84", 1, every=None)
    analyser = _instrument(client)
    box = _hand(task, 1, minutes=1)
    unmeasured = _qc(client, box.id, 1, 1, 0)
    assert unmeasured.status_code == 409 and unmeasured.json()["detail"].endswith(MEASURE_THEN_ACCEPT)
    inspection = _qc(client, box.id, 1, 0, 1, character=MINOR).json()["inspection_id"]

    def measured(minutes):
        _at(minutes)
        _as(QUALITY)
        return client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=1, name="sn1.csv")).status_code

    refused = _decide(client, inspection, "Использовать как есть")
    assert refused.status_code == 409 and refused.json()["detail"].endswith(MEASURE_AFTER_REWORK), refused.text
    assert measured(2) == 422                                              # в браке коробки — действительно не записать
    _at(5)
    assert _decide(client, inspection, "Доработка").status_code == 200
    refused = _replace(client, inspection, "Использовать как есть")
    assert refused.status_code == 409 and refused.json()["detail"].endswith(MEASURE_AFTER_REWORK), refused.text
    assert measured(6) == 422                                              # и на доработке
    _at(10)
    box_r = _hand_in(client, inspection, [_serials(task)[1].number]).json()["box"]
    assert measured(15) == 200
    _at(20)
    assert _qc(client, box_r["id"], box_r["version"], 1, 0).status_code == 200


def test_every_unit_payload_says_whether_its_passport_is_issued(file_api):  # noqa: F811
    """`passport_available` у изделия — одно и то же в окне КБ, у стенда ВАЦ, в окне приёмки коробки и в карточке, и ровно
    то, что ответит сам паспорт: непринятому, с годным замером, — нет; переделанному с прежним замером — нет; принятому с
    замером в силе — да. `vswr_gap` есть у каждого."""
    client, _ = file_api
    task = _coax(client, "КБ85", 3, every=3)
    analyser = _instrument(client)
    for position in (1, 2):
        _measure(client, task, analyser, GOOD, position, f"sn{position}.csv")

    def answers() -> dict[int, bool]:
        _as(QUALITY)
        window = {row["position"]: row for row in client.get(f"/api/production/qc/tasks/{task['id']}").json()["items"]}
        bench = {row["position"]: row for row in client.get(f"/api/production/vswr/tasks/{task['id']}").json()["serials"]}
        plan = {row["position"]: row for row in client.get(f"/api/production/qc/plan/{task['id']}").json()["vswr"]["units"]}
        found = {}
        for position, serial in _serials(task).items():
            rows = [window[position], bench[position], _card(client, serial.id), *([plan[position]] if position in plan else [])]
            assert all("vswr_gap" in row for row in rows), position
            said = {row["passport_available"] for row in rows}
            assert said == {_passport(client, task, position)["passport_available"]}, (position, rows)
            assert len({row["vswr_gap"] for row in rows[:2] + rows[3:]}) == 1, position
            (found[position],) = said
        assert set(plan) == {1, 2}                                         # в плане — изделия с замером
        return found

    assert answers() == {1: False, 2: False, 3: False}                     # померены годно, но ОТК их ещё не приняло
    box = _hand(task, 2, minutes=5)
    inspection = _qc(client, box.id, 1, 1, 1, character=MINOR).json()["inspection_id"]
    (sent,) = _rejected_positions(task, inspection)
    kept = 3 - sent
    assert answers() == {sent: False, kept: True, 3: False}
    _at(10)
    assert _decide(client, inspection, "Доработка").status_code == 200
    assert answers()[sent] is False
    _at(20)
    box_r = _hand_in(client, inspection, [_serials(task)[sent].number]).json()["box"]
    assert answers()[sent] is False                                        # прежний «годен» паспорта не даёт
    _at(30)
    _measure(client, task, analyser, FRESH, sent, "new.csv")
    assert answers()[sent] is False
    assert _qc(client, box_r["id"], box_r["version"], 1, 0).status_code == 200
    assert answers() == {sent: True, kept: True, 3: False}
