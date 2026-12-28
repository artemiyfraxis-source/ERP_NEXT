"""«Принять партию»: измеренные принимаются, неизмеренные остаются ждать (владелец 28.12.2026: «Можно ли принять измеренные
изделия, а неизмеренные оставить ждать?» — «ок»). Правило 07.12 «всё, что не отсеяли, принимается» — теперь из измеренных.
Кого принять, решает сервер: ни одно нажатие не принимает изделие без годного замера, которого требует ЭТК."""

from itertools import product
from uuid import UUID

import pytest
from sqlalchemy import select

from app.main import app
from app.modules.production.domain import ProductionValidationError
from app.modules.production.infrastructure import ProductionQcInspectionRow
from app.modules.production.qc_items import AcceptBatchCommand, ReviewDefect, SiftedItem, accept_batch
from app.modules.production.application import ConcurrentProductionUpdate, ResourceConflict
from app.workflows import qc_batch_accept
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_qc_items import COAX, QUALITY, _board, _card, _coax_task, _hand
from tests.workflows.test_coax_vswr_api import BAD, GOOD, NORM, _as, _body, _both, _hold, _instrument, _launch
from tests.workflows.test_otk_passport_print import _choose, otk  # noqa: F401
from tests.workflows.test_otk_sample import _task_card
from tests.workflows.test_qc_batch_accept import _audit, _border, _code, _message, _post, _reviews, _sift, _status, _window, configured  # noqa: F401
from tests.workflows.test_qc_plan_api import _coax_card

DEFECT = {"code": "5.8.1", "location": "1,42 > 1,35"}


def _measure(client, task, analyser, position, curve, name=None):
    response = client.post("/api/production/vswr", json=_body(task, analyser, curve, position=position, name=name or f"sn{position}.csv"))
    assert response.status_code == 200, response.text


# Файл кончается раньше полосы нормы: КСВН в норме, а замер неполный — нужен новый (QUALITY-04).
SHORT = _both([(900, 1.10), (1400, 1.20), (2400, 1.30)])


STATES = {"годен": lambda *a: _measure(*a, GOOD), "не мерили": lambda *a: None, "негоден": lambda *a: _measure(*a, BAD),
          "ждёт подтверждения": lambda client, task, analyser, position: (_measure(client, task, analyser, position, GOOD), _hold(task, position)),
          "на границе": lambda client, task, analyser, position: (_measure(client, task, analyser, position, GOOD), _border(task, position)),
          "неполный": lambda *a: _measure(*a, SHORT)}
WAITS = {"годен": "", "негоден": "", "не мерили": "Ждёт замера", "ждёт подтверждения": "Ждёт подтверждения замера", "на границе": "Ждёт замера", "неполный": "Ждёт замера"}


def _batch(client, key, states, analyser=None, **launch):
    _as(QUALITY)
    task = _coax_task(client, key, quantity=len(states)) if not launch else _launch(client, launch["card"], key=key, quantity=len(states))
    box = _hand(task, len(states), minutes=launch.get("minutes", 0))
    analyser = analyser or _instrument(client)
    for position, state in enumerate(states, 1):
        STATES[state](client, task, analyser, position)
    return task, box, analyser


def _kb(client, task):
    return next(kb for project in _board(client)["projects"] for kb in project["kbs"] if kb["task_id"] == task["id"])


def _inspected(box):
    with app.state.production_uow_factory() as uow:
        row = uow.session.scalar(select(ProductionQcInspectionRow).where(ProductionQcInspectionRow.box_id == box.id))
        return (row.accepted, row.rejected) if row is not None else None


def test_the_measured_are_accepted_the_unmeasured_stay_and_the_failing_go_to_the_reject(otk):  # noqa: F811
    client, _sessions, warehouse = otk
    _choose(warehouse)
    task, box, analyser = _batch(client, "wait-1", ["годен", "не мерили", "негоден", "годен", "не мерили"])
    window = _window(client, task)
    assert window["leaves_waiting"] is True
    assert [item["waits"] for item in window["items"]] == ["", "Ждёт замера", "", "", "Ждёт замера"]
    waiting = [item["serial_id"] for item in window["items"] if item["waits"]]
    failed = window["items"][2]
    seen = [item["serial_id"] for item in window["items"]]
    kb = _kb(client, task)
    assert (kb["counts"]["waiting"], kb["to_measure"]) == (5, 2)

    done = _post(client, task, window["task"]["version"], [_sift(failed, "reject", DEFECT)], items=seen, waiting=waiting)
    assert done.status_code == 200, done.text
    body = done.json()
    assert (body["accepted"], body["waiting"], body["rejected"], body["rework"], body["unmeasured"]) == (2, 2, 1, 0, 0)
    # Решения по ждущим нет: ни попытки ОТК, ни строки журнала; измеренным — по строке, как раньше.
    assert [bool(_reviews(serial_id)) for serial_id in seen] == [True, False, True, True, False]
    journal = _audit("production.qc_item_accepted_by_batch")
    assert {serial_id for serial_id, _details in journal} == {seen[0], seen[3]}
    assert {(details["accepted"], details["sifted"], details["waiting"]) for _id, details in journal} == {(2, 1, 2)}
    assert all(details["vswr_measurement_id"] and details["reason"].endswith("отсеяно 1 из 5, ждут замера 2") for _id, details in journal)
    # Партия не закрыта: коробка ОТК не принята, пока в ней ждут, — и «ждёт замера» видно на доске, в окне КБ и в карточке.
    assert _inspected(box) is None and _status(seen[1]) == "В работе"
    kb = _kb(client, task)
    assert (kb["counts"]["waiting"], kb["counts"]["accepted"], kb["counts"]["rejected"], kb["to_measure"], kb["done"]) == (2, 2, 1, 2, False)
    board = {item["serial_id"]: item["state_name"] for group in _board(client)["groups"] for item in group["items"]}
    tiles = {item["serial_id"]: item["state_name"] for item in _task_card(client, task)["items"]}
    for serial_id in waiting:
        card = _card(client, serial_id)["item"]
        assert (board[serial_id], tiles[serial_id], card["state_name"], card["state"]) == ("Ждёт замера", "Ждёт замера", "Ждёт замера", "waiting")
        assert card["passport_available"] is False
    # Паспорт — только принятым; ждущему — отказ.
    passport = client.get(f"/api/production/qc/tasks/{task['id']}/batch-passport").json()
    assert set(passport["numbers"]["list"]) == {window["items"][0]["number"], window["items"][3]["number"]}
    assert client.get(f"/api/production/vswr/tasks/{task['id']}/serials/2/passport.pdf").status_code == 409

    # Одни ждущие: принимать нечего, ничего не записано.
    left = _window(client, task)
    assert [item["serial_id"] for item in left["items"]] == waiting
    empty = _post(client, task, left["task"]["version"], items=waiting, waiting=waiting)
    assert empty.status_code == 422 and "ждут замера" in _message(empty)
    # Замерили — принимаются тем же окном; брак решён — коробка закрывается, когда в ней больше никто не ждёт.
    _measure(client, task, analyser, 2, GOOD)
    left = _window(client, task)
    assert [item["waits"] for item in left["items"]] == ["", "Ждёт замера"]
    assert _post(client, task, left["task"]["version"], items=waiting, waiting=waiting[1:]).json()["accepted"] == 1
    _measure(client, task, analyser, 5, GOOD)
    left = _window(client, task)
    assert _post(client, task, left["task"]["version"], items=waiting[1:], waiting=[]).json()["accepted"] == 1
    assert _inspected(box) is None   # брак ещё без решения
    _as({"production": "edit"}, name="Мастер")
    version = next(item["review_version"] for item in _task_card(client, task)["items"] if item["serial_id"] == failed["serial_id"])
    assert client.post(f"/api/production/qc/items/{failed['serial_id']}/disposition", json={
        "version": version, "disposition": "Списание", "act_reference": "Акт 1"}).status_code == 200
    _as(QUALITY)
    assert _inspected(box) == (4, 1)
    assert client.get(f"/api/production/qc/tasks/{task['id']}/batch-passport").json()["quantity"] == 4


def test_the_screen_cannot_accept_an_unmeasured_item_by_leaving_it_out_of_the_waiting(production_api):  # noqa: F811
    client, _ = production_api
    task, _box, analyser = _batch(client, "wait-2", ["годен", "не мерили"])
    window = _window(client, task)
    first, second = window["items"]
    version = window["task"]["version"]
    # Старое окно (ключа `waiting` нет) — отказ, как раньше; новое, назвавшее не всех ждущих, — «партия изменилась».
    old = _post(client, task, version)
    assert old.status_code == 409 and _code(old) == "rule" and _message(old) == window["accept_refusal"]
    lied = _post(client, task, version, waiting=[])
    assert lied.status_code == 409 and _code(lied) == "version" and second["number"] in _message(lied)
    foreign = _post(client, task, version, waiting=[task["id"]])
    assert foreign.status_code == 409 and _code(foreign) == "version"
    both = _post(client, task, version, [_sift(second, "rework", DEFECT)], waiting=[second["serial_id"]])
    assert both.status_code == 422 and "и отсеяно, и оставлено" in _message(both)
    assert [_reviews(item["serial_id"]) for item in (first, second)] == [[], []]
    # Пока окно открыто, изделие замерили: оно остаётся ждать, как окно и обещало, — принять его поможет следующее нажатие.
    _measure(client, task, analyser, 2, GOOD)
    done = _post(client, task, version, items=[first["serial_id"], second["serial_id"]], waiting=[second["serial_id"]])
    assert done.status_code == 200 and (done.json()["accepted"], done.json()["waiting"]) == (1, 1)
    assert _reviews(second["serial_id"]) == []
    # Замер ждёт подтверждения, а окно его не назвало: 409 без совета отсеять — после обновления он просто ждёт.
    _hold(task, 2)
    held = _post(client, task, _window(client, task)["task"]["version"], waiting=[])
    assert held.status_code == 409 and _code(held) == "version"
    assert _message(held).startswith("Партия изменилась — обновите окно.") and "ждёт подтверждения" in _message(held) and "Отсейте" not in _message(held)


def test_an_item_waiting_for_a_measurement_can_still_be_sifted_and_a_batch_of_sifted_only_is_recorded(production_api):  # noqa: F811
    client, _ = production_api
    task, _box, _analyser = _batch(client, "wait-3", ["не мерили", "не мерили"])
    window = _window(client, task)
    first, second = window["items"]
    done = _post(client, task, window["task"]["version"], [_sift(first, "rework", DEFECT)], waiting=[second["serial_id"]])
    assert done.status_code == 200, done.text
    assert (done.json()["accepted"], done.json()["rework"], done.json()["waiting"], done.json()["passport"]) == (0, 1, 1, "")
    assert client.get(f"/api/production/qc/tasks/{task['id']}/batch-passport").status_code == 404


def test_a_failed_check_is_a_reject_not_a_wait_even_without_a_measurement(production_api):  # noqa: F811
    client, _ = production_api
    task, _box, _analyser = _batch(client, "wait-4", ["не мерили", "годен"])
    first = _window(client, task)["items"][0]
    visual = next(check for check in _card(client, first["serial_id"])["checks"] if check["kind"] == "visual")
    assert client.post(f"/api/production/qc/items/{first['serial_id']}/checks/{visual['position']}",
                       json={"version": 0, "result": "fail", "value": ""}).status_code == 200
    item = _window(client, task)["items"][0]
    assert item["waits"] == "" and "не годно" in item["blocked"]
    assert _card(client, first["serial_id"])["item"]["state_name"] == "Проверяется"


def test_every_kind_of_a_measurement_that_does_not_count_waits_in_its_own_word_on_every_screen(production_api):  # noqa: F811
    client, _ = production_api
    task, _box, _analyser = _batch(client, "wait-5", list(WAITS))
    words = [item["waits"] for item in _window(client, task)["items"]]
    assert words == list(WAITS.values())
    shown = [word or "Ждёт ОТК" for word in words]
    tiles = sorted(_task_card(client, task)["items"], key=lambda item: item["position"])
    assert [item["state_name"] for item in tiles] == shown
    assert [_card(client, item["serial_id"])["item"]["state_name"] for item in tiles] == shown
    board = {item["position"]: item["state_name"] for group in _board(client)["groups"] for item in group["items"]}
    assert [board[position] for position in range(1, 7)] == shown
    assert _kb(client, task)["to_measure"] == 4   # и ждущее подтверждения: то же число, что в «Принять партию»


class _Dry:
    """Единица работы без записи: `accept_batch` решает по-настоящему, а база остаётся прежней."""
    def __init__(self, uow):
        self._uow = uow

    def __enter__(self):
        self._uow.__enter__()
        return self

    def __exit__(self, *error):
        return self._uow.__exit__(*error)

    def commit(self):
        self._uow.session.flush()

    def __getattr__(self, name):
        return getattr(self._uow, name)


def _presses(client, task, monkeypatch):
    """Команда «Принять партию», собранная маршрутом, — чтобы нажимать её всеми способами без записи."""
    commands = []

    def keep(command, _uow):
        commands.append(command)
        raise ConcurrentProductionUpdate("перехвачено")

    with monkeypatch.context() as patch:
        patch.setattr(qc_batch_accept, "accept_batch", keep)
        assert _post(client, task, task["version"]).status_code == 409
    return commands[0]


@pytest.mark.parametrize("sampled", [False, True])
def test_no_press_ever_accepts_an_item_without_a_passing_measurement(production_api, monkeypatch, sampled):  # noqa: F811
    """Перебор: состояние замера каждого из двух изделий × что с ним сделали (принять, оставить ждать, отсеять) × старое и новое
    окно. Принято ⊆ покрытых годным замером; кого окно оставило ждать — без решения; иначе — отказ целиком."""
    from dataclasses import replace

    client, _ = production_api
    analyser, presses, accepted_some = None, 0, 0
    for index, states in enumerate(product(STATES, repeat=2)):
        launch = {"minutes": index * 5}
        if sampled:   # «Контроль ОТК 1 из 2»: второе изделие идёт за образцом — первым
            launch["card"] = _coax_card(norm=NORM, index=f"КБ{100 + index}", config={
                "coax": {**COAX["coax"], "vswrControl": {"mode": "all"}}, "otkControl": {"mode": "sample", "every": 2}})
        else:
            launch["card"] = _coax_card(norm=NORM, index=f"КБ{200 + index}", config={"coax": {**COAX["coax"], "vswrControl": {"mode": "all"}}})
        task, _box, analyser = _batch(client, f"all-{sampled}-{index}", states, analyser, **launch)
        base = _presses(client, task, monkeypatch)
        window = _window(client, task)
        ids = [UUID(item["serial_id"]) for item in window["items"]]
        good = [state == "годен" for state in states]
        # Своё решает всегда; не мерянное изделие вне выборки — за годным образцом.
        covered = [good[0], good[1] or (sampled and states[1] == "не мерили" and good[0])]
        # Ждёт замера — не покрытое и не негодное: негодное идёт в отсев с дефектом, как раньше.
        assert [bool(item["waits"]) for item in window["items"]] == [not covered[at] and states[at] != "негоден" for at in range(2)], states
        for claims in product(("принять", "ждать", "отсеять"), repeat=2):
            for modern in (True, False):
                if not modern and "ждать" in claims:
                    continue
                command = replace(base, sifted=tuple(SiftedItem(ids[at], "rework", (ReviewDefect(1, None, "КСВН", None, "конец А"),))
                                                     for at in range(2) if claims[at] == "отсеять"),
                                  waiting=frozenset(ids[at] for at in range(2) if claims[at] == "ждать") if modern else None)
                wanted = {ids[at] for at in range(2) if claims[at] == "принять"}
                presses += 1
                try:
                    result = accept_batch(command, _Dry(app.state.production_uow_factory()))
                except (ConcurrentProductionUpdate, ResourceConflict, ProductionValidationError):
                    assert not wanted or any(not covered[at] for at in range(2) if claims[at] == "принять"), (states, claims)
                    continue
                assert set(result.accepted) == wanted and all(covered[at] for at in range(2) if ids[at] in result.accepted), (states, claims)
                assert set(result.waiting) == {ids[at] for at in range(2) if claims[at] == "ждать"}
                accepted_some += bool(result.accepted)
    assert presses == 36 * (9 + 4) and accepted_some > 30


@pytest.mark.parametrize("sample,accepted", [("годен", True), ("не мерили", False), ("негоден", False), ("неполный", False)])
def test_the_press_by_the_sample_needs_the_same_passing_measurement(production_api, sample, accepted):  # noqa: F811
    client, _ = production_api
    card = _coax_card(norm=NORM, index="КБ77", config={"coax": {**COAX["coax"], "vswrControl": {"mode": "all"}},
                                                       "otkControl": {"mode": "none"}})
    task, _box, _analyser = _batch(client, "sample-press", [sample], card=card)
    response = client.post(f"/api/production/qc/tasks/{task['id']}/accept-batch", json={"version": task["version"]})
    assert (response.status_code == 200) is accepted, response.text
    assert bool(_reviews(_window_ids(client, task)[0])) is accepted


def _window_ids(client, task):
    return [item["serial_id"] for item in _task_card(client, task)["items"]]
