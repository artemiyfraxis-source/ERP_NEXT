"""Реестр изделий и окно изделия ОТК говорят одно (обход 17–18.12.2026, REG-QC): принятое ОТК — «Принято ОТК», «принято»
считает только решение ОТК или приёмка коробкой, сданное на склад без ОТК — «без ОТК», брак из приёмки коробкой не
«Ждёт ОТК», паспорт «готов к печати» против «выпущен» — по документу."""

from datetime import datetime
from types import SimpleNamespace
from uuid import UUID, uuid4

from sqlalchemy import update

from app.main import app
from app.modules.production.infrastructure import ProductionQcReviewRow, ProductionSerialRow
from app.modules.production.traceability import SerialStatus
from tests.production.test_api import MASTER_ID, production_api  # noqa: F401
from tests.production.test_qc_items import (
    QUALITY, _board, _caliper, _card, _coax_task, _decide, _hand, _items, _pass_manual_checks)
from tests.workflows.test_coax_vswr_api import GOOD, _as, _body, _instrument
from tests.workflows.test_production_registry_api import _goods, _harness


def _registry(client):
    _as(QUALITY)
    body = client.get("/api/production/registry")
    assert body.status_code == 200, body.text
    return body.json()


def _kb(client, project, item="КБ7", **params):
    response = client.get("/api/production/registry/kb", params={"project": project, "item": item, **params})
    assert response.status_code == 200, response.text
    return response.json()


def _set(task, position, **values):
    with app.state.production_uow_factory() as uow:
        uow.session.execute(update(ProductionSerialRow).where(
            ProductionSerialRow.task_id == UUID(task["id"]), ProductionSerialRow.position == position).values(**values))
        uow.commit()


def _accept_first(client, task):
    """Первое изделие принято ОТК по изделию (чек-лист, годный замер, «Годно»); второе ещё ждёт — коробка не решена."""
    _hand(task, 2)
    caliper, analyser = _caliper(client), _instrument(client)
    first = _items(_board(client), "waiting")[0]["serial_id"]
    version = _pass_manual_checks(client, first, caliper)
    assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=1)).status_code == 200
    assert _decide(client, first, version, "accept").json()["state"] == "accepted"
    return first


def test_an_item_accepted_by_otk_reads_accepted_in_the_registry_tabs_and_card(production_api):  # noqa: F811
    client, _ = production_api
    task = _coax_task(client, "reg-qc-accept", quantity=2)
    first = _accept_first(client, task)

    body = _registry(client)
    group = body["groups"][0]
    assert body["counts"]["Принято ОТК"] == 1 and body["counts"]["В работе"] == 1
    assert group["counts"]["Принято ОТК"] == 1 and group["accepted_qc"] == 1 and group["handed_without_qc"] == 0
    tab = client.get("/api/production/registry", params={"status": "Принято ОТК"}).json()
    assert tab["items"] == 1 and tab["groups"][0]["counts"]["Принято ОТК"] == 1
    card = _kb(client, group["project"], status="Принято ОТК")
    assert [row["position"] for row in card["rows"]] == [1] and card["shown"] == 1
    row = card["rows"][0]
    assert row["status"] == "Принято ОТК" and row["stored_status"] == "В работе" and row["derived"] is False
    assert row["accepted_by"] == "review" and row["qc"]["state"] == "accepted"
    waiting = next(entry for entry in _kb(client, group["project"])["rows"] if entry["position"] == 2)
    assert waiting["status"] == "В работе" and waiting["accepted_by"] is None and waiting["passport_state"] is None
    # Паспорт: принято и замер годный, документа ещё нет — «готов к печати»; окно изделия говорит то же и не «выпущен».
    assert row["passport"] is None and row["passport_state"] == "ready"
    window = _card(client, first)["item"]
    assert window["passport_available"] is True and window["passport_issued_at"] is None


def test_only_a_otk_decision_or_a_box_acceptance_counts_as_accepted(production_api):  # noqa: F811
    client, _ = production_api
    task = _coax_task(client, "reg-qc-handed", quantity=3)
    box = _hand(task, 3)
    _set(task, 1, status="Сдано на ГП", current_box_id=box.id)   # приёмка коробкой ОТК, затем сдано на ГП
    _set(task, 2, status="Сдано на ГП")                          # склад принял сам: ни попытки, ни коробки ОТК

    group = _registry(client)["groups"][0]
    assert group["counts"]["Сдано на ГП"] == 2
    assert group["accepted_qc"] == 1 and group["passed"] == 1
    assert group["handed_without_qc"] == 0   # «без ОТК» — только то, что склад вывел сверх записанного (ниже)
    rows = {row["position"]: row for row in _kb(client, group["project"])["rows"]}
    assert rows[1]["accepted_by"] == "box" and rows[2]["accepted_by"] is None and rows[3]["accepted_by"] is None
    project = group["project"]
    _goods(project, "КБ7", accepted=3, packed=0, sent=0)
    group = _registry(client)["groups"][0]
    rows = {row["position"]: row for row in _kb(client, project)["rows"]}
    assert group["accepted_qc"] == 1 and group["handed_without_qc"] == 2
    assert [rows[position]["no_qc"] for position in (1, 2, 3)] == [False, True, True]
    assert group["counts"]["Сдано на ГП"] == 3


def test_a_box_reject_reads_as_such_and_the_warehouse_conflict_replaces_the_unnumbered_piece(production_api):  # noqa: F811
    client, _ = production_api
    task = _coax_task(client, "reg-qc-box-reject", quantity=3)
    box = _hand(task, 3)
    _set(task, 3, status="Брак", current_box_id=box.id)   # забракован приёмкой коробкой: решения по изделию нет
    project = _registry(client)["groups"][0]["project"]
    _goods(project, "КБ7", accepted=3, packed=0, sent=0)   # склад принял коробку целиком: 3 шт, годных 2

    group = _registry(client)["groups"][0]
    assert group["warehouse_conflict"] == {"accepted": 3, "good": 2}
    assert group["unnumbered"] == 0 and group["counts"]["Брак"] == 1 and group["counts"]["Сдано на ГП"] == 2
    assert _kb(client, project)["warehouse_conflict"] == {"accepted": 3, "good": 2}
    serial = next(row for row in _kb(client, project)["rows"] if row["position"] == 3)
    assert serial["status"] == "Брак" and serial["qc"] is None
    item = _card(client, serial["serial_id"])["item"]
    assert item["state"] == "rejected_batch" and item["state_name"] == "Брак — приёмка коробкой"
    assert item["can_check"] is False and item["blocked"] == ""
    task_items = client.get(f"/api/production/qc/tasks/{task['id']}").json()["items"]
    assert next(entry for entry in task_items if entry["position"] == 3)["state"] == "rejected_batch"


def test_surplus_beyond_the_defects_stays_unnumbered_and_a_whole_kb_reports_what_is_unaccounted(production_api):  # noqa: F811
    client, _ = production_api
    task = _coax_task(client, "reg-qc-surplus", quantity=3)
    box = _hand(task, 3)
    _set(task, 3, status="Брак", current_box_id=box.id)
    project = _registry(client)["groups"][0]["project"]
    _goods(project, "КБ7", ordered=3, accepted=4, packed=0, sent=0)

    group = _registry(client)["groups"][0]
    assert group["warehouse_conflict"] == {"accepted": 4, "good": 2} and group["unnumbered"] == 1
    # Склад принял 26 из 60, ничего больше о КБ не известно: 34 шт нигде не учтено; с отбором — не считается.
    _goods("663К.2", "КБ3", ordered=60, accepted=26, packed=10, sent=10)
    body = _registry(client)
    bare = next(entry for entry in body["groups"] if entry["project"] == "663К.2")
    assert bare["no_serials"] is True and bare["unaccounted"] == 34 and body["unaccounted"] == 34
    tab = client.get("/api/production/registry", params={"status": "Сдано на ГП"}).json()
    assert all(entry["unaccounted"] is None for entry in tab["groups"])


def _decide_accepted(task, position):
    """Принятая попытка ОТК («Годен») без замера: как решение, записанное до правила замера КСВН."""
    with app.state.production_uow_factory() as uow:
        serial = uow.session.scalar(__import__("sqlalchemy").select(ProductionSerialRow).where(
            ProductionSerialRow.task_id == UUID(task["id"]), ProductionSerialRow.position == position))
        uow.session.add(ProductionQcReviewRow(
            id=uuid4(), serial_id=serial.id, attempt=1, state="accepted", version=1, opened_at=datetime(2026, 12, 18, 9, 0),
            inspector_id=MASTER_ID, inspector_name="Контролёр", decided_at=datetime(2026, 12, 18, 9, 5)))
        uow.commit()


def test_accepted_without_the_vswr_the_etk_requires_is_not_accepted_but_waits_for_the_measurement(production_api):  # noqa: F811
    client, _ = production_api
    task = _coax_task(client, "reg-qc-held", quantity=3)
    first = _accept_first(client, task)
    _decide_accepted(task, 3)   # «Годен» без замера КСВН, которого требует ЭТК

    group = _registry(client)["groups"][0]
    assert group["counts"]["Принято ОТК"] == 1 and group["accepted_qc"] == 1 and group["awaiting_vswr"] == 1
    rows = {row["position"]: row for row in _kb(client, group["project"])["rows"]}
    assert rows[1]["status"] == "Принято ОТК" and rows[1]["awaiting_vswr"] is False
    assert rows[3]["status"] == "В работе" and rows[3]["awaiting_vswr"] is True
    assert rows[3]["accepted_by"] is None and rows[3]["passport_state"] == "waiting" and rows[3]["vswr_gap"] and rows[3]["qc"]["state"] == "accepted"
    # Окно изделия решает так же: паспорта нет, пока замера нет; у измеренного — «готов к печати» и в окне, и в реестре.
    assert _card(client, str(rows[3]["serial_id"]))["item"]["passport_available"] is False
    assert _card(client, first)["item"]["passport_available"] is True and rows[1]["passport_state"] == "ready"
    tab = client.get("/api/production/registry", params={"status": "Принято ОТК"}).json()
    assert tab["items"] == 1


def test_the_warehouse_piece_goes_to_the_item_with_an_otk_decision_first(production_api):  # noqa: F811
    client, _ = production_api
    task = _harness(client, quantity=3)
    _decide_accepted(task, 2)
    project = _registry(client)["groups"][0]["project"]
    _goods(project, "КБ2", accepted=1)   # склад принял одну штуку

    rows = {row["position"]: row for row in _kb(client, project, item="КБ2")["rows"]}
    assert rows[2]["status"] == "Сдано на ГП" and rows[2]["no_qc"] is False and rows[2]["accepted_by"] == "review"
    assert rows[1]["status"] == "В работе" and rows[3]["status"] == "В работе"
    group = _registry(client)["groups"][0]
    assert group["accepted_qc"] == 1 and group["handed_without_qc"] == 0


def test_only_a_reject_explains_a_warehouse_surplus_not_a_rework_and_nothing_else_counts_as_good(production_api):  # noqa: F811
    client, _ = production_api
    task = _harness(client, quantity=3)
    _set(task, 3, status="На доработке")
    project = _registry(client)["groups"][0]["project"]
    _goods(project, "КБ2", accepted=3)   # склад принял 3, изделий под выдачу — 2: одна штука без номера, не «конфликт»
    group = _registry(client)["groups"][0]
    assert group["unnumbered"] == 1 and group["warehouse_conflict"] is None

    big = _harness(client, index="КБ3", key="reg-qc-ten", quantity=10)
    _set(big, 10, status="Брак")
    _goods(project, "КБ3", accepted=10)
    card = _kb(client, project, item="КБ3")
    assert card["warehouse_conflict"] == {"accepted": 10, "good": 9} and card["unnumbered"] == 0
    assert card["counts"]["Сдано на ГП"] == 9 and card["counts"]["В работе"] == 0


def test_a_stored_handed_status_without_a_box_or_review_gives_no_passport_and_does_not_read_accepted(production_api):  # noqa: F811
    from app.workflows.qc_board_projects import serial_state
    from app.workflows.qc_items_api import item_state

    client, _ = production_api
    task = _harness(client, quantity=2)
    box = _hand(task, 2)
    _set(task, 1, status="Сдано на ГП", current_box_id=box.id)
    _set(task, 2, status="Сдано на ГП")
    ids = {entry["position"]: entry["id"] for entry in client.get(f"/api/production/tasks/{task['id']}/serials").json()["serials"]}
    assert _card(client, ids[1])["item"]["passport_available"] is True
    assert _card(client, ids[2])["item"]["passport_available"] is False
    unit = lambda status, box_id: SimpleNamespace(status=SerialStatus(status), current_box_id=box_id)  # noqa: E731
    assert serial_state(unit("Сдано на ГП", box.id), None, False, item_state) == "accepted"
    assert serial_state(unit("Сдано на ГП", None), None, False, item_state) == "idle"
    assert serial_state(unit("Принято ОТК", None), None, False, item_state) == "accepted"


def test_a_box_reject_is_not_offered_a_defect_decision_on_the_board(production_api):  # noqa: F811
    client, _ = production_api
    task = _coax_task(client, "reg-qc-board", quantity=2)
    box = _hand(task, 2)
    _set(task, 2, status="Брак", current_box_id=box.id)
    ids = {entry["position"]: entry["id"] for entry in client.get(f"/api/production/tasks/{task['id']}/serials").json()["serials"]}
    board = _board(client)
    assert ids[2] not in [item["serial_id"] for group in board["groups"] for item in group["items"]]
    refused = client.post(f"/api/production/qc/items/{ids[2]}/disposition", json={
        "version": 1, "disposition": "Списание", "act_reference": "Акт 18.12-01"})
    assert refused.status_code in (404, 409, 422), refused.text


def _no_card(*_args):
    return {}, {"techcard_id": None, "item_index": "", "product_name": "", "revision": None, "current_revision": None,
                "fallback": None}, None


def _broken(*_args):
    from app.workflows.coax_vswr_api import EtkUnreadable

    raise EtkUnreadable("документ ЭТК — не словарь, а list")


def _no_techcard(task):
    """Задание без карточки ЭТК вовсе (случай (г)): `techcard_id` пуст."""
    from app.modules.production.infrastructure import ProductionTaskRow

    with app.state.production_uow_factory() as uow:
        uow.session.execute(update(ProductionTaskRow).where(ProductionTaskRow.id == UUID(task["id"])).values(techcard_id=None))
        uow.commit()


def test_an_unreadable_etk_holds_every_item_of_the_task_harness_and_boxed_ones_too(production_api, monkeypatch):  # noqa: F811
    """QC-ETK-UNREAD (координатор 21.12.2026): «ЭТК не прочитана» — не «КСВН не требуется». Изделие задания, чью ЭТК не
    прочитать, паспорт не получает: жгут без замеров, принятое коробкой и даже со своим годным замером — «ждёт» с
    причиной `ETK_UNREAD` на экране; следующее удачное чтение снимает всё само."""
    from app.workflows import coax_vswr_api, qc_items_api

    client, _ = production_api
    harness = _harness(client, quantity=3)
    _decide_accepted(harness, 2)
    coax = _coax_task(client, "reg-qc-unread", quantity=3)
    _accept_first(client, coax)
    _decide_accepted(coax, 3)                   # принято без замера
    _set(coax, 2, status="Принято ОТК")         # принято коробкой, своего замера нет
    project = _registry(client)["groups"][0]["project"]

    def rows(item):
        return {row["position"]: row for row in _kb(client, project, item=item)["rows"]}

    assert rows("КБ7")[3]["status"] == "В работе" and rows("КБ2")[2]["status"] == "Принято ОТК"   # ЭТК читается: замера нет
    assert rows("КБ2")[2]["passport_state"] == "ready" and rows("КБ7")[1]["passport_state"] == "ready"
    with monkeypatch.context() as patch:
        patch.setattr(coax_vswr_api, "_task_etk", _broken)
        # Жгут без замеров: раньше «можно выпустить» — теперь ждёт, причина на экране.
        plain = rows("КБ2")[2]
        # Удержан непрочитанной ЭТК — не «ждёт замера КСВН» (у шапки КБ свой счётчик «ЭТК не прочитана»).
        assert plain["status"] == "В работе" and plain["awaiting_vswr"] is False and plain["passport_state"] == "waiting"
        assert plain["vswr_gap"] == qc_items_api.ETK_UNREAD_TEXT and plain["passport_reason"] == "ETK_UNREAD"
        held = rows("КБ7")
        assert held[3]["status"] == "В работе" and held[3]["awaiting_vswr"] is False and held[3]["accepted_by"] is None
        assert held[3]["passport_state"] == "waiting" and held[3]["vswr_gap"] == qc_items_api.ETK_UNREAD_TEXT
        # Свой годный замер не спасает: ЭТК, по которой строится паспорт, не прочитана.
        assert held[1]["passport_state"] == "waiting" and held[1]["passport_reason"] == "ETK_UNREAD"
        boxed = held[2]   # принято коробкой: статус — факт приёмки, паспорт ждёт
        assert boxed["status"] == "Принято ОТК" and boxed["passport_state"] == "waiting" and boxed["vswr_gap"] == qc_items_api.ETK_UNREAD_TEXT
        assert not hasattr(qc_items_api, "ETK_UNCHECKED")
    again = rows("КБ7")   # следующее удачное чтение: причина — уже по ЭТК, а не «не прочитана»
    assert again[3]["status"] == "В работе" and again[3]["vswr_gap"] and again[3]["vswr_gap"] != qc_items_api.ETK_UNREAD_TEXT
    assert again[1]["passport_state"] == "ready" and rows("КБ2")[2]["passport_state"] == "ready"


def test_a_programming_error_while_reading_the_etk_marks_the_task_on_a_page_and_fails_a_single_item(production_api, monkeypatch):  # noqa: F811
    """Ошибка программы при чтении ЭТК — не «документ не разбирается»: на странице многих заданий (карточка КБ) это
    задание «ЭТК не прочитана» с видом «ошибка программы», страница отвечает (ревью #1530, третье, п. 2); окно одного
    изделия — ошибка запроса."""
    import pytest

    from app.workflows import coax_vswr_api
    from app.workflows.otk_sample import PROGRAM_ERROR
    from tests.production.test_qc_items import _card

    client, _ = production_api
    task = _harness(client, quantity=2)
    _decide_accepted(task, 2)
    project = _registry(client)["groups"][0]["project"]
    ids = {entry["position"]: entry["id"] for entry in client.get(f"/api/production/tasks/{task['id']}/serials").json()["serials"]}

    def bug(*_args):
        raise TypeError("ошибка в программе")

    monkeypatch.setattr(coax_vswr_api, "_task_etk", bug)
    card = _kb(client, project, item="КБ2")
    assert card["etk_unread_kinds"] == [PROGRAM_ERROR]
    assert {row["position"]: row["passport_reason"] for row in card["rows"]}[2] == "ETK_UNREAD"
    with pytest.raises(TypeError):
        _card(client, ids[2])


def test_a_bug_in_the_rule_or_an_unreadable_task_is_a_request_error_not_a_quiet_state(production_api, monkeypatch):  # noqa: F811
    import pytest

    from app.workflows import qc_items_api

    client, _ = production_api
    task = _harness(client, quantity=2)
    _decide_accepted(task, 2)
    project = _registry(client)["groups"][0]["project"]

    def bug(*_args, **_kwargs):
        raise AttributeError("ошибка в правиле")

    with monkeypatch.context() as patch:
        patch.setattr(qc_items_api, "vswr_witnesses", bug)
        with pytest.raises(AttributeError):
            _kb(client, project, item="КБ2")
    with monkeypatch.context() as patch:
        patch.setattr(qc_items_api, "ProductionTaskRow", None)   # чтение задания не удалось
        with pytest.raises(AttributeError):
            _registry(client)


def test_an_item_accepted_without_a_measurement_can_be_measured_late_when_the_card_is_missing(production_api, monkeypatch):  # noqa: F811
    from app.workflows import otk_sample

    client, _ = production_api
    task = _coax_task(client, "reg-qc-late", quantity=3)
    _accept_first(client, task)       # у задания есть замер
    _decide_accepted(task, 3)         # принято без замера
    project = _registry(client)["groups"][0]["project"]
    assert {row["position"]: row for row in _kb(client, project)["rows"]}[3]["status"] == "В работе"   # ждёт замера
    original = otk_sample.late_vswr_gap
    monkeypatch.setattr(otk_sample, "late_vswr_gap", lambda document, etk=None, **_: original({}, {"techcard_id": None}))
    # без карточки правило — «каждое изделие мерится само»: поздний замер записывается, а не «после решения не меряют»
    analyser = next(item for item in client.get("/api/production/instruments").json()["instruments"] if item["inventory_number"] == "ВАЦ-01")
    recorded = client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=3))
    assert recorded.status_code == 200, recorded.text
    after = {row["position"]: row for row in _kb(client, project)["rows"]}[3]
    assert after["status"] == "Принято ОТК" and after["vswr"]["verdict"] == "pass"


def test_without_an_etk_card_a_task_with_measurements_is_held_and_one_without_is_not(production_api, monkeypatch):  # noqa: F811
    """Случай (г): у задания карточки ЭТК нет вовсе — правило прежнее (решает владелец), код причины свой."""
    from app.workflows import coax_vswr_api

    client, _ = production_api
    coax = _coax_task(client, "reg-qc-nocard", quantity=3)
    _accept_first(client, coax)        # измерено и принято: свой годный замер у изделия 1
    _decide_accepted(coax, 3)          # принято без замера
    harness = _harness(client, quantity=2)
    _decide_accepted(harness, 2)       # жгут без замеров
    project = _registry(client)["groups"][0]["project"]
    _no_techcard(coax)
    _no_techcard(harness)
    monkeypatch.setattr(coax_vswr_api, "_task_etk", _no_card)

    rows = {row["position"]: row for row in _kb(client, project)["rows"]}
    assert rows[1]["status"] == "Принято ОТК" and rows[1]["passport_state"] == "ready"
    assert rows[3]["status"] == "В работе" and rows[3]["awaiting_vswr"] is True and rows[3]["passport_state"] == "waiting"
    assert rows[3]["vswr_gap"]
    window = _card(client, str(rows[3]["serial_id"]))["item"]
    assert window["passport_available"] is False and window["vswr_gap"]
    assert _card(client, str(rows[1]["serial_id"]))["item"]["passport_available"] is True
    plain = {row["position"]: row for row in _kb(client, project, item="КБ2")["rows"]}[2]
    assert plain["status"] == "Принято ОТК" and plain["awaiting_vswr"] is False and plain["passport_state"] == "ready"


def test_a_box_reject_without_an_attempt_is_refused_a_decision_with_a_clear_text(production_api):  # noqa: F811
    client, _ = production_api
    task = _coax_task(client, "reg-qc-refuse", quantity=2)
    box = _hand(task, 2)
    _set(task, 2, status="Брак", current_box_id=box.id)
    ids = {entry["position"]: entry["id"] for entry in client.get(f"/api/production/tasks/{task['id']}/serials").json()["serials"]}
    disposed = client.post(f"/api/production/qc/items/{ids[2]}/disposition", json={
        "version": 1, "disposition": "Списание", "act_reference": "Акт 18.12-01"})
    assert disposed.status_code == 422 and "приёмкой коробки" in disposed.json()["detail"]
    decided = _decide(client, ids[2], 0, "accept")
    assert decided.status_code == 422 and "приёмкой коробки" in decided.json()["detail"]


def test_a_handed_item_counts_as_accepted_in_the_passport_only_with_a_box_or_an_acceptance():
    from app.workflows.coax_passport_archive import accepted_by_otk
    from app.workflows.passport_sheet import otk_decided

    def passport(status, in_box=False, acceptance=None):
        return {"product": {"status": status, "in_box": in_box}, "acceptance": acceptance}

    for check in (accepted_by_otk, otk_decided):
        assert check(passport("Принято ОТК")) and check(passport("Сдано на ГП", in_box=True))
        assert check(passport("Сдано на ГП", acceptance={"mode": "batch"}))
        assert not check(passport("Сдано на ГП")) and not check(passport("В работе"))
