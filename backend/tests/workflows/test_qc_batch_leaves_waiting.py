"""«Принять партию»: измеренные принимаются, неизмеренные остаются ждать (владелец 28.12.2026: «Можно ли принять измеренные
изделия, а неизмеренные оставить ждать?» — «ок»). Правило 07.12 «всё, что не отсеяли, принимается» — теперь из измеренных.
Кого принять, решает сервер: ни одно нажатие не принимает изделие без годного замера, которого требует ЭТК."""

from dataclasses import replace
from itertools import product
from uuid import UUID

import pytest
from sqlalchemy import select

from app.main import app
from app.modules.production.domain import ProductionValidationError
from app.modules.production.infrastructure import ProductionQcInspectionRow, ProductionQcReviewCheckRow, ProductionQcReviewRow
from app.modules.production.qc_items import AcceptBatchCommand, ReviewDefect, SiftedItem, accept_batch
from app.modules.production.application import ConcurrentProductionUpdate, ResourceConflict
from app.workflows import qc_batch_accept
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_qc_items import COAX, QUALITY, _board, _caliper, _card, _coax_task, _hand
from tests.production.test_qc_dimensions import _dim_rows, _operations, _record
from tests.workflows.test_coax_vswr_api import BAD, GOOD, NORM, _as, _body, _both, _hold, _instrument, _launch
from tests.workflows.test_otk_passport_print import _choose, _jobs, otk  # noqa: F401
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
    # Пока окно открыто, изделие замерили — годно или негодно: «ждёт» уже неправда, 409 и ничего не записано.
    for curve in (BAD, GOOD):
        _measure(client, task, analyser, 2, curve)
        moved = _post(client, task, version, items=[first["serial_id"], second["serial_id"]], waiting=[second["serial_id"]])
        assert moved.status_code == 409 and _code(moved) == "version" and f"уже не ждут {second['number']}" in _message(moved)
        assert [_reviews(item["serial_id"]) for item in (first, second)] == [[], []]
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
    assert (done.json()["accepted"], done.json()["rework"], done.json()["waiting"], done.json()["passport"]) == (0, 1, 1, "waiting")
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


def _press_every_way(command_of, uow_factory, covered, waits, states):
    """Всё, что окно может назвать про два изделия (принять, оставить ждать, отсеять), старым и новым окном. Записано — только
    когда каждое «принять» принимаемо, а каждое «ждать» и правда ждёт; иначе — отказ целиком. → (нажатий, с принятыми)."""
    presses = accepted_some = 0
    base, ids = command_of
    for claims in product(("принять", "ждать", "отсеять"), repeat=2):
        for modern in (True, False):
            if not modern and "ждать" in claims:
                continue
            command = replace(base, sifted=tuple(SiftedItem(ids[at], "rework", (ReviewDefect(1, None, "КСВН", None, "конец А"),))
                                                 for at in range(2) if claims[at] == "отсеять"),
                              waiting=frozenset(ids[at] for at in range(2) if claims[at] == "ждать") if modern else None)
            wanted = {ids[at] for at in range(2) if claims[at] == "принять"}
            allowed = claims != ("ждать", "ждать") and all(
                covered[at] if claims[at] == "принять" else waits[at] if claims[at] == "ждать" else True for at in range(2))
            presses += 1
            try:
                result = accept_batch(command, _Dry(uow_factory()))
            except (ConcurrentProductionUpdate, ResourceConflict, ProductionValidationError):
                assert not allowed, (states, claims, modern)
                continue
            assert allowed and set(result.accepted) == wanted, (states, claims, modern)
            assert set(result.waiting) == {ids[at] for at in range(2) if claims[at] == "ждать"}
            accepted_some += bool(result.accepted)
    return presses, accepted_some


def _command(client, task, monkeypatch):
    return _presses(client, task, monkeypatch), [UUID(item["serial_id"]) for item in _window(client, task)["items"]]


@pytest.mark.parametrize("sampled", [False, True])
def test_no_press_ever_accepts_an_item_without_a_passing_measurement(production_api, monkeypatch, sampled):  # noqa: F811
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
        good = [state == "годен" for state in states]
        # Своё решает всегда; не мерянное изделие вне выборки — за годным образцом.
        covered = [good[0], good[1] or (sampled and states[1] == "не мерили" and good[0])]
        # Ждёт замера — не покрытое и не негодное: негодное идёт в отсев с дефектом, как раньше.
        waits = [not covered[at] and states[at] != "негоден" for at in range(2)]
        assert [bool(item["waits"]) for item in _window(client, task)["items"]] == waits, states
        found = _press_every_way(_command(client, task, monkeypatch), app.state.production_uow_factory, covered, waits, states)
        presses, accepted_some = presses + found[0], accepted_some + found[1]
    assert presses == 36 * (9 + 4) and accepted_some > 30


# Строка с допуском и строка, чей допуск программа не разбирает («+0,2 -0,5» — см. `tolerance_range`).
SIZE_POINTS = [("Длина отрезка", "500 ± 5 мм"), ("Вылет жилы", "10 +0,2 -0,5 мм")]


def _size(client, serial_id, row, value, result=None):
    card = _card(client, serial_id)
    response = _record(client, serial_id, _dim_rows(card)[row], card["item"]["version"], result=result, value=value)
    assert response.status_code == 200, response.text


def _old_good_beyond(client, serial_id):
    """«Годно» с числом вне допуска — так записывали с прибором до 28.12.2026."""
    _size(client, serial_id, 0, "507")
    with app.state.production_uow_factory() as uow:
        row = uow.session.scalar(select(ProductionQcReviewCheckRow).join(ProductionQcReviewRow).where(
            ProductionQcReviewRow.serial_id == UUID(serial_id), ProductionQcReviewCheckRow.value == "507"))
        row.result, row.checked_by, row.checked_at = "ok", "Контролёр", uow.session.scalar(select(ProductionQcReviewRow.opened_at))
        uow.session.commit()


SIZES = {"нет": lambda *a: None, "в допуске": lambda client, serial: _size(client, serial, 0, "500"),
         "вне допуска": lambda client, serial: _size(client, serial, 0, "507"),
         "без отметки": lambda client, serial: _size(client, serial, 1, "10"),
         "отмечен": lambda client, serial: _size(client, serial, 1, "10", "ok"), "старое «годно» вне допуска": _old_good_beyond}


def test_no_press_ever_accepts_an_item_whose_recorded_size_is_beyond_or_unmarked(production_api, monkeypatch):  # noqa: F811
    """Замер КСВН × записанный размер: принимается только «годен» с размером в допуске, отмеченным или не записанным."""
    client, _ = production_api
    analyser, accepted_some = None, 0
    for index, (state, size) in enumerate(product(STATES, SIZES)):
        card = _coax_card(operations=_operations(SIZE_POINTS), norm=NORM, index=f"КБ{300 + index}",
                          config={"coax": {**COAX["coax"], "vswrControl": {"mode": "all"}}})
        task, _box, analyser = _batch(client, f"size-{index}", [state, "годен"], analyser, card=card, minutes=index * 5)
        serial_id = _window(client, task)["items"][0]["serial_id"]
        SIZES[size](client, serial_id)
        item = _window(client, task)["items"][0]
        beyond = size in ("вне допуска", "старое «годно» вне допуска")
        covered = state == "годен" and size in ("нет", "в допуске", "отмечен")
        word = "" if beyond else WAITS[state] or ("Ждёт отметки размера" if state == "годен" and size == "без отметки" else "")
        assert item["waits"] == word, (state, size)
        assert bool(item["blocked"]) >= (beyond or state == "негоден"), (state, size)
        if beyond:
            assert {"code": None, "name": "Размер: Длина отрезка — не годно", "location": "507 мм; требование: Длина отрезка 500 ± 5 мм"} in [
                {**row, "code": None} for row in item["suggestions"]], item["suggestions"]
        assert _card(client, serial_id)["item"]["state_name"] == (word or ("Ждёт ОТК" if size == "нет" else "Проверяется"))
        accepted_some += _press_every_way(_command(client, task, monkeypatch), app.state.production_uow_factory,
                                          [covered, True], [bool(word), False], (state, size))[1]
    assert accepted_some > 36


def test_the_number_the_inspector_typed_stays_in_the_accepted_check(production_api):  # noqa: F811
    client, _ = production_api
    card = _coax_card(operations=_operations(SIZE_POINTS), norm=NORM, index="КБ78", config={"coax": {**COAX["coax"], "vswrControl": {"mode": "all"}}})
    task, _box, _analyser = _batch(client, "size-kept", ["годен", "годен"], card=card)
    window = _window(client, task)
    first, second = window["items"]
    _size(client, first["serial_id"], 0, "507")
    _size(client, second["serial_id"], 0, "498,5")
    window = _window(client, task)
    # «Годно» против числа не ставится ни кнопкой, ни «Годен» изделия, ни партией — с прибором тоже.
    refused = _post(client, task, window["task"]["version"], waiting=[])
    assert refused.status_code == 409 and "507 мм вне допуска" in _message(refused)
    left = _post(client, task, window["task"]["version"], waiting=[first["serial_id"]])
    assert left.status_code == 409 and "уже не ждут" in _message(left)
    old = _post(client, task, window["task"]["version"])
    assert old.status_code == 409 and _code(old) == "rule"
    sift = _sift(first, "rework", {"code": None, "name": "Размеры — не годно", "location": "507 мм; требование: 500 ± 5 мм"})
    assert _post(client, task, window["task"]["version"], [sift], waiting=[]).json()["accepted"] == 1
    kept = _dim_rows(_card(client, second["serial_id"]))[0]
    assert (kept["result"], kept["value"]) == ("ok", "498,5")


def _boxes_state(boxes):
    return [_inspected(box) for box in boxes]


def test_no_box_of_the_hand_in_closes_while_anything_waits(production_api):  # noqa: F811
    """Две коробки по 3: приняты 1, 3, 4 — неизмеренное 2 может лежать в первой, поэтому ни одна не закрыта; закрывает
    решение, после которого ждущих нет — нажатие партии или решение по изделию."""
    client, _ = production_api
    for ending in ("партия", "годен", "доработка"):
        card = _coax_card(norm=NORM, index=f"КБ{ {'партия': 81, 'годен': 82, 'доработка': 83}[ending]}", config={"coax": {**COAX["coax"], "vswrControl": {"mode": "all"}}})
        minutes = {"партия": 0, "годен": 10, "доработка": 20}[ending]
        _as(QUALITY)
        task = _launch(client, card, key=f"two-{minutes}", quantity=6)
        boxes = [_hand(task, 3, minutes), _hand(task, 3, minutes + 1)]
        analyser = _instrument(client) if ending == "партия" else analyser   # noqa: F821
        for position in (1, 3, 4):
            _measure(client, task, analyser, position, GOOD)
        window = _window(client, task)
        ids = [item["serial_id"] for item in window["items"]]
        done = _post(client, task, window["task"]["version"], waiting=[ids[1], ids[4], ids[5]])
        assert (done.json()["accepted"], done.json()["waiting"]) == (3, 3), done.text
        assert _boxes_state(boxes) == [None, None] and {_status(serial_id) for serial_id in ids} == {"В работе"}
        assert _kb(client, task)["counts"]["accepted"] == 3
        # Второе частичное нажатие: пять из шести — коробки всё ещё открыты.
        for position in (5, 6):
            _measure(client, task, analyser, position, GOOD)
        window = _window(client, task)
        assert _post(client, task, window["task"]["version"], waiting=[ids[1]]).json()["accepted"] == 2
        assert _boxes_state(boxes) == [None, None]
        if ending == "доработка":
            version = _card(client, ids[1])["item"]["version"]
            sent = client.post(f"/api/production/qc/items/{ids[1]}/decision", json={"version": version, "decision": "rework", "reason": "Перепаять"})
            assert sent.status_code == 200, sent.text
            assert _boxes_state(boxes) == [(3, 0), None]   # место шестого — за изделием на доработке
            continue
        _measure(client, task, analyser, 2, GOOD)
        if ending == "партия":
            window = _window(client, task)
            assert _post(client, task, window["task"]["version"], waiting=[]).json()["accepted"] == 1
        else:
            card_ = _card(client, ids[1])
            version = card_["item"]["version"]
            for check in card_["checks"]:
                if check["required"] and check["kind"] not in ("vswr", "passport"):
                    tool = {"instrument_id": _caliper(client)["id"]} if check["kind"] in ("dimensions", "continuity", "insulation") else {}
                    marked = client.post(f"/api/production/qc/items/{ids[1]}/checks/{check['position']}", json={"version": version, "result": "ok", "value": "", **tool})
                    assert marked.status_code == 200, marked.text
                    version = marked.json()["version"]
            assert _boxes_state(boxes) == [None, None]
            assert client.post(f"/api/production/qc/items/{ids[1]}/decision", json={"version": version, "decision": "accept"}).status_code == 200
        assert _boxes_state(boxes) == [(3, 0), (3, 0)]


def test_the_batch_passport_prints_itself_once_when_nothing_waits(otk):  # noqa: F811
    client, sessions, warehouse = otk
    _choose(warehouse)
    batch_jobs = lambda: [job for job in _jobs(sessions) if (job.idempotency_key or "").startswith("batch:")]  # noqa: E731
    task, _box, analyser = _batch(client, "print-1", ["годен", "не мерили", "годен"])
    window = _window(client, task)
    ids = [item["serial_id"] for item in window["items"]]
    assert _post(client, task, window["task"]["version"], waiting=[ids[1]]).json()["passport"] == "waiting"
    assert batch_jobs() == []
    # Кнопкой — можно и сейчас: паспорт с принятыми.
    assert client.post(f"/api/production/qc/tasks/{task['id']}/batch-passport/print", json={"idempotency_key": "by-hand-1"}).status_code == 200
    assert batch_jobs() == []
    _measure(client, task, analyser, 2, GOOD)
    window = _window(client, task)
    assert _post(client, task, window["task"]["version"], waiting=[]).json()["passport"] == "printed"
    assert len(batch_jobs()) == 1

    # Последнее ждавшее отсеяли: принимать нечего, а паспорт принятых раньше печатается — один раз.
    task, _box, _analyser = _batch(client, "print-2", ["годен", "не мерили"], analyser, card=_coax_card(norm=NORM, index="КБ91", config={
        "coax": {**COAX["coax"], "vswrControl": {"mode": "all"}}}), minutes=5)
    window = _window(client, task)
    last = window["items"][1]
    assert _post(client, task, window["task"]["version"], waiting=[last["serial_id"]]).json()["passport"] == "waiting"
    version = _window(client, task)["task"]["version"]
    done = _post(client, task, version, [_sift(last, "rework", DEFECT)], waiting=[]).json()
    assert (done["accepted"], done["rework"], done["passport"]) == (0, 1, "printed")
    assert len(batch_jobs()) == 2

    # То же — решением по изделию из его карточки.
    task, _box, _analyser = _batch(client, "print-3", ["годен", "не мерили"], analyser, card=_coax_card(norm=NORM, index="КБ92", config={
        "coax": {**COAX["coax"], "vswrControl": {"mode": "all"}}}), minutes=10)
    window = _window(client, task)
    last = window["items"][1]["serial_id"]
    assert _post(client, task, window["task"]["version"], waiting=[last]).json()["passport"] == "waiting"
    assert client.post(f"/api/production/qc/items/{last}/decision", json={"version": 0, "decision": "rework", "reason": "Перепаять"}).status_code == 200
    assert len(batch_jobs()) == 3


@pytest.mark.parametrize("words", ["Принято партией ОТК", "Принято партией ОТК: остальные позже", "Принято партией ОТК, ждут замера 2"])
def test_the_words_of_the_reason_decide_neither_the_boxes_nor_the_passport(otk, words):  # noqa: F811
    """Причина приёмки — для людей: какими словами её ни напиши, коробки и паспорт партии ждут остальных по журналу."""
    client, sessions, warehouse = otk
    _choose(warehouse)
    batch_jobs = lambda: [job for job in _jobs(sessions) if (job.idempotency_key or "").startswith("batch:")]  # noqa: E731
    _as(QUALITY)
    task = _coax_task(client, "reason-1", quantity=4)
    boxes = [_hand(task, 2), _hand(task, 2, 1)]
    analyser = _instrument(client)
    for position in (1, 3):
        _measure(client, task, analyser, position, GOOD)
    window = _window(client, task)
    ids = [item["serial_id"] for item in window["items"]]
    assert _post(client, task, window["task"]["version"], waiting=[ids[1], ids[3]]).json()["accepted"] == 2
    with app.state.production_uow_factory() as uow:
        for row in uow.session.scalars(select(ProductionQcReviewRow)):
            row.reason = words
        uow.session.commit()

    def rework(serial_id):
        sent = client.post(f"/api/production/qc/items/{serial_id}/decision", json={"version": 0, "decision": "rework", "reason": "Перепаять"})
        assert sent.status_code == 200, sent.text

    rework(ids[1])
    assert _boxes_state(boxes) == [None, None] and batch_jobs() == []   # четвёртое ещё ждёт
    rework(ids[3])
    assert _boxes_state(boxes) == [(2, 0), None] and len(batch_jobs()) == 1


def test_a_press_that_leaves_nobody_closes_the_boxes_and_writes_no_waiting(production_api):  # noqa: F811
    client, _ = production_api
    _as(QUALITY)
    task = _coax_task(client, "reason-2", quantity=4)
    boxes = [_hand(task, 2), _hand(task, 2, 1)]
    analyser = _instrument(client)
    for position in range(1, 5):
        _measure(client, task, analyser, position, GOOD)
    # Полная партия (никто не ждёт) — журнал без `waiting`, коробки закрыты сразу.
    assert _post(client, task, _window(client, task)["task"]["version"], waiting=[]).json()["accepted"] == 4
    assert _boxes_state(boxes) == [(2, 0), (2, 0)]
    assert all("waiting" not in details for _id, details in _audit("production.qc_item_accepted_by_batch"))


def test_the_items_registry_names_a_started_check_with_the_same_words(production_api):  # noqa: F811
    client, _ = production_api
    task, _box, _analyser = _batch(client, "words-1", ["не мерили", "годен", "не мерили"])
    items = _window(client, task)["items"]
    for item in items[:2]:
        visual = next(check for check in _card(client, item["serial_id"])["checks"] if check["kind"] == "visual")
        assert client.post(f"/api/production/qc/items/{item['serial_id']}/checks/{visual['position']}",
                           json={"version": 0, "result": "ok", "value": ""}).status_code == 200
    _as({"production": "edit", "quality": "edit"})
    rows = {row["serial_id"]: row for row in client.get("/api/production/registry/items").json()["rows"]}
    shown = [(rows[item["serial_id"]]["qc"] or {}).get("state_name") for item in items]
    assert shown == ["Ждёт замера", "Проверяется", None]
    assert shown[:2] == [_card(client, item["serial_id"])["item"]["state_name"] for item in items[:2]]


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
