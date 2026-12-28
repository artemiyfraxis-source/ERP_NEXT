"""«Сегодня проверено · брак» доски ОТК (28.12.2026): изделие — один раз, по дате своего решения; закрытие коробки с такими изделиями —
не решение: счётчика и даты приёмки КБ не двигает, хоть закрыла её сдача, поздний замер или проверка воркера через два дня."""

from datetime import timedelta

import pytest

from app.main import app
from app.shared.clock import shop_now
from app.workflows import otk_sample, qc_box_sweep
from tests.production import test_hand_in_holds as holds
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_qc_items import QUALITY, _as
from tests.workflows.test_coax_vswr_api import NOW
from tests.workflows.test_full_box_closing import OPERATOR, UUID, _accepted_without_place, _etk_task, _hand_in, _saved, _state, _task
from tests.workflows.test_qc_box_sweep import _sweep, _unread


@pytest.fixture(autouse=True)
def _decided_an_hour_ago(monkeypatch):
    monkeypatch.setattr(holds, "NOW", NOW - timedelta(hours=1))
    monkeypatch.setattr(qc_box_sweep, "_told", {})


def _board(client):
    _as(QUALITY)
    board = client.get("/api/production/qc/board")
    assert board.status_code == 200, board.text
    board = board.json()
    return board["today"], {kb["task_id"]: kb["last_accepted_at"] for project in board["projects"] for kb in project["kbs"]}, board["batch_history"]


def _kb(client, task):
    _as(QUALITY)
    return next(kb for project in client.get("/api/production/qc/board").json()["projects"] for kb in project["kbs"] if kb["task_id"] == task["id"])


def test_a_good_item_that_closes_its_box_counts_once_and_a_reject_once(production_api):  # noqa: F811
    client, _ = production_api
    task = _task(client, OPERATOR, "today-1", (1, 1), launched=_etk_task(client, OPERATOR, "today-1", 2, False))
    first, second = [item.id for item in _state(UUID(task["id"])).serials]
    _saved(lambda uow: holds._good(uow, first))
    assert len(_state(UUID(task["id"])).boxes) == 1                      # «Годен» закрыл свою коробку
    today, last, history = _board(client)
    assert today == {"checked": 1, "rejected": 0}
    assert last[task["id"]] == (NOW - timedelta(hours=1)).isoformat() == history[0]["inspected_at"]
    _saved(lambda uow: holds._reject(uow, second))
    assert _board(client)[0] == {"checked": 2, "rejected": 1}
    _saved(lambda uow: holds._dispose(uow, second, holds.DefectDisposition.SCRAP))   # списали — закрылась вторая коробка
    assert _state(UUID(task["id"])).boxes == [] and _board(client)[0] == {"checked": 2, "rejected": 1}


def test_two_decisions_on_one_item_in_a_day_are_one_checked_item_and_the_found_reject_stays(production_api):  # noqa: F811
    """Утром «Брак», мастер — «Доработка», днём «Годен»: проверено одно изделие, брак дня — одно. «На доработку» — не брак."""
    client, _ = production_api
    task = _task(client, OPERATOR, "today-5", (2, 1), launched=_etk_task(client, OPERATOR, "today-5", 3, False))
    first, second = [item.id for item in _state(UUID(task["id"])).serials][:2]
    _saved(lambda uow: holds._reject(uow, first))
    assert _board(client)[0] == {"checked": 1, "rejected": 1}
    _saved(lambda uow: (holds._dispose(uow, first, holds.DefectDisposition.REWORK), holds._back(uow, first), holds._good(uow, first)))
    assert _board(client)[0] == {"checked": 1, "rejected": 1}
    _saved(lambda uow: (holds._decide_item(uow, second, "rework", holds.ACTOR, holds.NOW), holds._back(uow, second), holds._good(uow, second)))
    assert _board(client)[0] == {"checked": 2, "rejected": 1}


def test_an_item_taken_as_is_dates_the_kb_and_its_box_by_the_masters_decision_and_is_not_checked_that_day(production_api, monkeypatch):  # noqa: F811
    """Брак — вчера, «Использовать как есть» — сегодня: контролёр сегодня ничего не проверял, а приняты КБ и коробка — сегодня, одной датой."""
    client, _ = production_api
    task = _task(client, OPERATOR, "today-6", (1, 1), launched=_etk_task(client, OPERATOR, "today-6", 2, False))
    first = _state(UUID(task["id"])).serials[0].id
    with monkeypatch.context() as patch:
        patch.setattr(holds, "NOW", NOW - timedelta(days=1))
        _saved(lambda uow: holds._reject(uow, first))
    before = _kb(client, task)
    _saved(lambda uow: holds._dispose(uow, first, holds.DefectDisposition.USE_AS_IS))
    today, last, [box] = _board(client)
    assert today == {"checked": 0, "rejected": 0}
    assert last[task["id"]] == box["inspected_at"] == (NOW - timedelta(hours=1)).isoformat()
    assert (before["boxes_closed"], _kb(client, task)["boxes_closed"]) == (0, 1)


def test_a_box_closed_by_the_check_two_days_later_moves_neither_the_counter_nor_the_date(production_api, monkeypatch):  # noqa: F811
    client, _ = production_api
    with monkeypatch.context() as patch:
        patch.setattr(otk_sample, "read_task_etk", _unread)
        task, task_id, _ids = _accepted_without_place(client, "today-2", False)
        _hand_in(client, task)
    app.dependency_overrides[shop_now] = lambda: NOW + timedelta(days=2)
    before, closed = _board(client), _kb(client, task)["boxes_closed"]
    assert before[0] == {"checked": 0, "rejected": 0}
    assert _sweep(NOW + timedelta(days=2)).closed == 1 and _state(task_id).boxes == []
    assert _kb(client, task)["boxes_closed"] == closed + 1   # открытое окно КБ узнаёт о закрытии по этому числу, а не по дате
    today, last, history = _board(client)
    assert (today, last) == before[:2] and last[task["id"]] == (NOW - timedelta(hours=1)).isoformat()
    assert {entry["inspected_at"] for entry in history} == {(NOW - timedelta(hours=1)).isoformat()} and len(history) == 2


@pytest.mark.parametrize("days", [9, 31])
def test_a_late_closing_does_not_bring_an_old_acceptance_back(production_api, monkeypatch, days):  # noqa: F811
    """Решено давно — закрытие коробки не возвращает КБ ни в «Принято за 7 дней» (экран берёт дату приёмки), ни на доску через месяц."""
    client, _ = production_api
    with monkeypatch.context() as patch:
        patch.setattr(otk_sample, "read_task_etk", _unread)
        task, task_id, _ids = _accepted_without_place(client, "today-3", False)
        _hand_in(client, task)
    later = NOW + timedelta(days=days)
    app.dependency_overrides[shop_now] = lambda: later
    assert _sweep(later).closed == 1
    today, last, history = _board(client)
    assert today == {"checked": 0, "rejected": 0}
    if days == 9:
        assert last[task["id"]] == (NOW - timedelta(hours=1)).isoformat()
    else:
        assert task["id"] not in last and history == []


def test_a_box_accepted_by_count_still_counts_its_pieces(production_api):  # noqa: F811
    client, _ = production_api
    task = holds._task(client, OPERATOR, "today-4", (5, 1))
    box = next(item for item in _state(UUID(task["id"])).boxes if int(item.available) == 5)
    _as(QUALITY)
    accepted = client.post(f"/api/production/boxes/{box.id}/qc", json={"version": box.version, "accepted": 4, "rejected": 1,
        "defect_character": "4.1 Обжим", "defect_description": "надрыв", "instrument_ids": []})
    assert accepted.status_code == 200, accepted.text
    today, last, history = _board(client)
    assert today == {"checked": 5, "rejected": 1}
    assert last[task["id"]] == history[0]["inspected_at"] == NOW.isoformat()
