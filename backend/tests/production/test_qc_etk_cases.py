"""Что ЭТК задания говорит о замере КСВН — одно место для всех (QC-ETK-UNREAD, координатор 21.12.2026,
`otk_sample.read_task_etk`): (а) ЭТК требует замер, (б) не требует («не проверять», жгут), (в) ЭТК не прочитана, (г)
карточки ЭТК нет вовсе. Для каждого случая — изделия без замера, с негодным замером, с годным и принятое коробкой:
`withheld_serials` пакетом и задание за заданием, состояние паспорта реестра (`_passport_state`), окно изделия ОТК,
отказ печати и приёмки сервером для (в)."""

from uuid import UUID

import pytest
from sqlalchemy import update

from app.main import app
from app.modules.techcards.infrastructure import ProjectTechcardRow
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_qc_items import COAX, QUALITY, _card, _coax_task, _hand
from tests.production.test_registry_qc_truth import (
    _broken, _decide_accepted, _kb, _no_card, _no_techcard, _registry, _set)
from tests.workflows.test_coax_vswr_api import BAD, GOOD, NORM, _as, _body, _instrument, _launch
from tests.workflows.test_qc_plan_api import _coax_card

NO_MEASURE, FAILED, PASSED, BOXED = 1, 2, 3, 4
WAITING, READY = "waiting", "ready"
# Паспорт по позициям: без замера, негодный замер, годный замер (все три — «Годен» попыткой ОТК), принято коробкой.
EXPECTED = {
    "vswr": ("ETK_VSWR", {NO_MEASURE: WAITING, FAILED: WAITING, PASSED: READY, BOXED: WAITING}),
    # «Контроль КСВН: не проверять» (708К.): замер не нужен; свой негодный замер решает всё равно (`witness_of`).
    "no_vswr": ("ETK_NO_VSWR", {NO_MEASURE: READY, FAILED: WAITING, PASSED: READY, BOXED: READY}),
    # ЭТК не прочитана: ждёт каждое изделие, с годным замером и принятое коробкой тоже.
    "unread": ("ETK_UNREAD", {NO_MEASURE: WAITING, FAILED: WAITING, PASSED: WAITING, BOXED: WAITING}),
    # Карточки нет, замеры у задания есть: прежнее правило — каждое изделие мерится само.
    "no_card": ("ETK_NO_CARD", {NO_MEASURE: WAITING, FAILED: WAITING, PASSED: READY, BOXED: WAITING}),
}


def _task_for(client, case):
    if case == "no_vswr":
        _as(QUALITY)
        none = {**NORM, "control": {"mode": "none"}} if isinstance(NORM, dict) else NORM
        return _launch(client, _coax_card(norm=none, config={"coax": {**COAX["coax"], "vswrControl": {"mode": "none"}}}),
                       key="etk-case-none", quantity=4)
    return _coax_task(client, f"etk-case-{case}", quantity=4)


def _prepared(client, monkeypatch, case):
    """Задание на 4 изделия: замеры (негодный №2, годный №3), «Годен» попыткой №1–3, №4 принято коробкой; затем ЭТК
    задания — по случаю."""
    from app.workflows import coax_vswr_api

    task = _task_for(client, case)
    box = _hand(task, 4)
    analyser = _instrument(client)
    for position, content in ((FAILED, BAD), (PASSED, GOOD)):
        recorded = client.post("/api/production/vswr", json=_body(task, analyser, content, position=position,
                                                                  name=f"sn{position}.csv"))
        assert recorded.status_code == 200, recorded.text
    for position in (NO_MEASURE, FAILED, PASSED):
        _decide_accepted(task, position)
    _set(task, BOXED, status="Принято ОТК", current_box_id=box.id)
    if case == "unread":
        monkeypatch.setattr(coax_vswr_api, "_task_etk", _broken)
    if case == "no_card":
        _no_techcard(task)
        monkeypatch.setattr(coax_vswr_api, "_task_etk", _no_card)
    return task


def _ids(client, task) -> dict[int, UUID]:
    serials = client.get(f"/api/production/tasks/{task['id']}/serials").json()["serials"]
    return {entry["position"]: UUID(entry["id"]) for entry in serials}


@pytest.mark.parametrize("case", list(EXPECTED))
def test_each_etk_case_answers_the_same_in_the_rule_the_batch_the_registry_and_the_item_window(production_api, monkeypatch, case):  # noqa: F811
    from app.workflows import qc_items_api
    from app.workflows.otk_sample import read_task_etk
    from app.workflows.production_registry_api import _passport_state

    client, _ = production_api
    task = _prepared(client, monkeypatch, case)
    code, states = EXPECTED[case]
    ids = _ids(client, task)
    with app.state.production_uow_factory() as uow:
        loaded = uow.production.get(UUID(task["id"]))
    read = read_task_etk(app.state.techcards_uow_factory, loaded)
    assert read.code == code

    factory, techcards = app.state.production_uow_factory, app.state.techcards_uow_factory
    every = set(ids.values())
    batch = qc_items_api.withheld_serials(factory, techcards, {loaded.id}, every)
    each = qc_items_api._withheld_by_task(factory, techcards, {loaded.id}, every)
    whole = qc_items_api._withheld_by_task(factory, techcards, {loaded.id})
    assert batch == each == whole, case
    assert {position: WAITING if ids[position] in batch else READY for position in states} == states
    if case == "unread":
        assert set(batch.values()) == {qc_items_api.ETK_UNREAD}
    else:
        assert qc_items_api.ETK_UNREAD not in batch.values()

    # Реестр: состояние паспорта строки — то же; причина «ЭТК не прочитана» — кодом и текстом.
    project = _registry(client)["groups"][0]["project"]
    rows = {row["position"]: row for row in _kb(client, project)["rows"]}
    assert {position: rows[position]["passport_state"] for position in states} == states, case
    for position, state in states.items():
        row = rows[position]
        assert _passport_state(row, batch) == (state, batch.get(ids[position], ""))
        expected_reason = "" if state == READY else "ETK_UNREAD" if case == "unread" else "VSWR"
        assert row["passport_reason"] == expected_reason, (case, position)
        assert (row["vswr_gap"] == qc_items_api.ETK_UNREAD) is (case == "unread"), (case, position)

    # Окно изделия ОТК: паспорт — по тому же правилу; «ЭТК не прочитана» — отдельной строкой на экране.
    for position, state in states.items():
        window = _card(client, str(ids[position]))["item"]
        assert window["passport_available"] is (state == READY), (case, position)
        assert window["etk"]["case"] == code
        assert bool(window["etk_unread"]) is (case == "unread")
        if case == "unread":
            assert window["vswr_gap"] == qc_items_api.ETK_UNREAD and window["etk"]["unread"] == qc_items_api.ETK_UNREAD


def test_an_unread_etk_refuses_printing_acceptance_and_the_box_on_the_server(production_api, monkeypatch):  # noqa: F811
    """(в): печать паспорта (PDF, на принтер, всего задания, перевыпуск) и решения ОТК — отказ сервера 409 с понятным
    текстом, а не только спрятанная кнопка. Паспорт, выданный раньше, не трогается (история)."""
    from app.workflows.otk_sample import ETK_UNREAD_REFUSAL, ETK_UNREAD_TEXT

    client, _ = production_api
    task = _prepared(client, monkeypatch, "unread")
    ids = _ids(client, task)
    pdf = client.get(f"/api/production/vswr/tasks/{task['id']}/serials/{PASSED}/passport.pdf")
    assert pdf.status_code == 409 and pdf.json()["detail"] == ETK_UNREAD_TEXT
    passport = client.get(f"/api/production/vswr/tasks/{task['id']}/serials/{PASSED}/passport").json()
    assert passport["passport_available"] is False and passport["etk_unread"] == ETK_UNREAD_TEXT
    # «Печать паспортов задания»: отказ раньше, чем ERP спросит принтер (в тестовом приложении склада нет — зовём прямо).
    from fastapi import HTTPException

    from app.workflows.otk_passport_print import PrintInput, print_task_passports

    with pytest.raises(HTTPException) as whole:
        print_task_passports(UUID(task["id"]), PrintInput(idempotency_key="etk-unread-all"), None, None,
                             app.state.production_uow_factory, app.state.techcards_uow_factory, None, None)
    assert whole.value.status_code == 409 and whole.value.detail == ETK_UNREAD_TEXT
    reissue = client.post(f"/api/production/vswr/tasks/{task['id']}/serials/{PASSED}/passport/reissue", json={"reason": "проверка"})
    assert reissue.status_code == 409 and reissue.json()["detail"] == ETK_UNREAD_TEXT
    # Решение ОТК по изделию и «Принять партию»: правила нет — отказ, ничего не записано.
    from types import SimpleNamespace

    other = _launch(client, SimpleNamespace(id=task["techcard_id"]), key="etk-unread-fresh", quantity=1)
    _hand(other, 1, minutes=5)
    [serial_id] = _ids(client, other).values()
    decided = client.post(f"/api/production/qc/items/{serial_id}/decision", json={"version": 0, "decision": "accept"})
    assert decided.status_code == 409 and decided.json()["detail"] == ETK_UNREAD_REFUSAL
    assert _card(client, str(serial_id))["item"]["state"] != "accepted"
    assert ids[NO_MEASURE]
    window = client.get(f"/api/production/qc/tasks/{task['id']}/batch-accept")
    assert window.status_code in (404, 409, 422), window.text
    if window.status_code == 409:
        assert window.json()["detail"] == ETK_UNREAD_REFUSAL


def test_a_box_of_a_task_with_an_unread_etk_is_not_accepted(production_api, monkeypatch):  # noqa: F811
    """Проверка коробки ОТК (`box_vswr_guard`): ЭТК не прочитана — `EtkUnread` (409), коробка не принимается."""
    from types import SimpleNamespace

    from app.workflows import coax_vswr_api
    from app.workflows.otk_sample import ETK_UNREAD_REFUSAL, EtkUnread, box_vswr_guard

    client, _ = production_api
    task = _coax_task(client, "etk-box", quantity=1)
    monkeypatch.setattr(coax_vswr_api, "_task_etk", _broken)
    with app.state.production_uow_factory() as uow:
        loaded = uow.production.get(UUID(task["id"]))
        with pytest.raises(EtkUnread, match=ETK_UNREAD_REFUSAL[:20]):
            box_vswr_guard(app.state.techcards_uow_factory)(uow, loaded, [SimpleNamespace(id=None, position=1)])


def test_an_etk_without_operations_is_unread_and_a_harness_without_a_card_stays_as_before(production_api):  # noqa: F811
    """(в) без подмены: документ ЭТК без операций — «не прочитана». (г) жгут без карточки и без замеров — как раньше,
    «можно выпустить», код причины свой (`ETK_NO_CARD`), чтобы решение владельца было одной строкой."""
    from app.workflows import qc_items_api
    from app.workflows.otk_sample import EtkCase, read_task_etk
    from tests.workflows.test_production_registry_api import _harness

    client, _ = production_api
    coax = _coax_task(client, "etk-no-ops", quantity=2)
    _decide_accepted(coax, 1)
    with app.state.techcards_uow_factory() as uow:
        uow.session.execute(update(ProjectTechcardRow).where(ProjectTechcardRow.id == UUID(coax["techcard_id"]))
                            .values(document={"build_config": {"coax": COAX["coax"]}}))
        uow.commit()
    with app.state.production_uow_factory() as uow:
        loaded = uow.production.get(UUID(coax["id"]))
    read = read_task_etk(app.state.techcards_uow_factory, loaded)
    assert read.case is EtkCase.UNREAD and "нет операций" in read.cause
    project = _registry(client)["groups"][0]["project"]
    row = {row["position"]: row for row in _kb(client, project)["rows"]}[1]
    assert row["passport_state"] == WAITING and row["vswr_gap"] == qc_items_api.ETK_UNREAD

    harness = _harness(client, quantity=2)
    _decide_accepted(harness, 2)
    _no_techcard(harness)
    with app.state.production_uow_factory() as uow:
        loaded = uow.production.get(UUID(harness["id"]))
    # КБ2 без выданной карточки по проекту/КБ — та же, что у задания, выдана: «нет карточки» требует, чтобы её не нашли.
    with app.state.techcards_uow_factory() as uow:
        uow.session.execute(update(ProjectTechcardRow).where(ProjectTechcardRow.id == UUID(harness["techcard_id"]))
                            .values(item_index="КБ2-снята"))
        uow.commit()
    assert read_task_etk(app.state.techcards_uow_factory, loaded).case is EtkCase.NO_CARD
    plain = {row["position"]: row for row in _kb(client, project, item="КБ2")["rows"]}[2]
    assert plain["passport_state"] == READY and plain["passport_reason"] == ""
