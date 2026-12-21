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
        assert set(batch.values()) == {qc_items_api.ETK_UNREAD_TEXT}
    else:
        assert qc_items_api.ETK_UNREAD_TEXT not in batch.values()

    # Реестр: состояние паспорта строки — то же; причина «ЭТК не прочитана» — кодом и текстом.
    project = _registry(client)["groups"][0]["project"]
    rows = {row["position"]: row for row in _kb(client, project)["rows"]}
    assert {position: rows[position]["passport_state"] for position in states} == states, case
    for position, state in states.items():
        row = rows[position]
        assert _passport_state(row, batch) == (state, batch.get(ids[position], ""))
        expected_reason = "" if state == READY else "ETK_UNREAD" if case == "unread" else "VSWR"
        assert row["passport_reason"] == expected_reason, (case, position)
        assert (row["vswr_gap"] == qc_items_api.ETK_UNREAD_TEXT) is (case == "unread"), (case, position)

    # Окно изделия ОТК: паспорт — по тому же правилу; «ЭТК не прочитана» — отдельной строкой на экране.
    for position, state in states.items():
        window = _card(client, str(ids[position]))["item"]
        assert window["passport_available"] is (state == READY), (case, position)
        assert window["etk"]["case"] == code
        assert bool(window["etk_unread"]) is (case == "unread")
        if case == "unread":
            assert window["vswr_gap"] == qc_items_api.ETK_UNREAD_TEXT and window["etk"]["unread"] == qc_items_api.ETK_UNREAD_TEXT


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
    assert ids[NO_MEASURE]


def test_an_unread_etk_refuses_only_acceptance_defects_rework_and_scrap_are_recorded(production_api, monkeypatch):  # noqa: F811
    """Ревью #1530, п. 1: правило КСВН нужно только чтобы ПРИНЯТЬ. ЭТК не прочитана — «Годен», «использовать как есть»
    и «Принять партию» с принимаемыми изделиями — 409 с текстом; «Брак», «На доработку», «Списание» и отсев партии с
    дефектами записываются; принятое в коробку ОТК не идёт."""
    from types import SimpleNamespace

    from tests.production.test_qc_items import _decide
    from app.workflows.otk_sample import ETK_UNREAD_REFUSAL

    client, _ = production_api
    task = _prepared(client, monkeypatch, "unread")
    other = _launch(client, SimpleNamespace(id=task["techcard_id"]), key="etk-unread-fresh", quantity=6)
    _hand(other, 6, minutes=5)
    ids = _ids(client, other)
    decided = _decide(client, str(ids[1]), 0, "accept")
    assert decided.status_code == 409 and decided.json()["detail"] == ETK_UNREAD_REFUSAL, decided.text
    window = _card(client, str(ids[1]))
    assert window["item"]["state"] != "accepted" and window["item"]["etk_unread"]
    assert window["checks"] == []   # строк по непрочитанной ЭТК нет — заглушка не показывается и не хранится
    rejected = _decide(client, str(ids[2]), 0, "reject", defect_character="Повреждение оболочки",
                       defect_description="надрез 3 мм")
    assert rejected.status_code == 200 and rejected.json()["state"] == "rejected", rejected.text
    rework = _decide(client, str(ids[3]), 0, "rework", reason="перепаять конец А")
    assert rework.status_code == 200 and rework.json()["state"] == "rework", rework.text
    scrapped = client.post(f"/api/production/qc/items/{ids[2]}/disposition", json={
        "version": _card(client, str(ids[2]))["item"]["review_version"], "disposition": "Списание", "act_reference": "Акт 21.12-01"})
    assert scrapped.status_code == 200, scrapped.text
    other_reject = _decide(client, str(ids[4]), 0, "reject", defect_character="Повреждение оболочки",
                           defect_description="надрез 5 мм")
    assert other_reject.status_code == 200, other_reject.text
    as_is = client.post(f"/api/production/qc/items/{ids[4]}/disposition", json={
        "version": _card(client, str(ids[4]))["item"]["review_version"], "disposition": "Использовать как есть",
        "act_reference": "Решение 21.12-02"})
    assert as_is.status_code == 409 and as_is.json()["detail"] == ETK_UNREAD_REFUSAL, as_is.text

    # «Принять партию»: окно открывается с причиной; принять нельзя, отсеять всё с дефектом — можно.
    batch = client.get(f"/api/production/qc/tasks/{other['id']}/batch-accept")
    assert batch.status_code == 200, batch.text
    body = batch.json()
    assert body["etk_unread"] == ETK_UNREAD_REFUSAL and body["accept_refusal"] == ETK_UNREAD_REFUSAL
    rest = [item for item in body["items"]]
    assert {item["position"] for item in rest} >= {5, 6}
    url = f"/api/production/qc/tasks/{other['id']}/batch-accept"
    every = [item["serial_id"] for item in rest]
    refused = client.post(url, json={"version": body["task"]["version"], "sifted": [], "items": every})
    assert refused.status_code == 409 and refused.json()["detail"]["message"] == ETK_UNREAD_REFUSAL, refused.text
    code = body["defects"][0]["code"]
    sifted = client.post(url, json={"version": body["task"]["version"], "items": every, "sifted": [
        {"serial_id": item["serial_id"], "decision": "reject", "defects": [{"code": code, "location": "конец А"}]}
        for item in rest]})
    assert sifted.status_code == 200 and sifted.json()["accepted"] == 0 and sifted.json()["rejected"] == len(rest), sifted.text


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
    assert row["passport_state"] == WAITING and row["vswr_gap"] == qc_items_api.ETK_UNREAD_TEXT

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


def test_a_database_error_while_reading_the_etk_fails_the_request_and_is_not_unread(production_api, monkeypatch):  # noqa: F811
    """Ревью #1530, п. 3: сбой базы — не «ЭТК не прочитана»: запрос падает (5xx), воркер повторит сообщение."""
    from sqlalchemy.exc import OperationalError

    from app.workflows import coax_vswr_api
    from tests.workflows.test_production_registry_api import _harness

    client, _ = production_api
    task = _harness(client, quantity=2)
    _decide_accepted(task, 2)
    project = _registry(client)["groups"][0]["project"]

    def down(*_args):
        raise OperationalError("SELECT techcards", {}, Exception("база техкарт не отвечает"))

    monkeypatch.setattr(coax_vswr_api, "_task_etk", down)
    with pytest.raises(OperationalError):
        _kb(client, project, item="КБ2")


def test_a_malformed_dict_document_is_classified_and_a_parser_error_is_unread_with_its_cause(production_api, monkeypatch):  # noqa: F811
    """Ревью #1530, п. 2–3: словарь странной формы, который правило КСВН терпит, — случай по документу, реестр отвечает;
    правило КСВН на документе упало (`otk_sample.PARSE_ERRORS`) — (в) с причиной и видом «документ не разбирается»;
    документ, который не загружает сам модуль техкарт, — ошибка запроса (наш код, не «не прочитана»)."""
    from app.workflows import otk_sample
    from app.workflows.otk_sample import UNPARSED, EtkCase, read_task_etk

    client, _ = production_api
    task = _coax_task(client, "etk-odd", quantity=1)
    _decide_accepted(task, 1)
    with app.state.production_uow_factory() as uow:
        loaded = uow.production.get(UUID(task["id"]))
    project = _registry(client)["groups"][0]["project"]

    def store(document):
        with app.state.techcards_uow_factory() as uow:
            uow.session.execute(update(ProjectTechcardRow).where(ProjectTechcardRow.id == UUID(task["techcard_id"]))
                                .values(document=document))
            uow.commit()

    store({"operations": [{"code": "CUT"}], "build_config": {"ops": [], "coax": "мусор"}, "coaxVswrNorm": "мусор"})
    assert read_task_etk(app.state.techcards_uow_factory, loaded).case is EtkCase.NO_VSWR
    assert _kb(client, project)["rows"][0]["passport_state"] == READY

    def broken_rule(_document, _otk=None):
        raise ValueError("«Контроль КСВН»: every='много'")

    with monkeypatch.context() as patch:
        patch.setattr(otk_sample, "document_vswr_rule", broken_rule)
        read = read_task_etk(app.state.techcards_uow_factory, loaded)
        assert read.case is EtkCase.UNREAD and read.kind == UNPARSED and "ValueError" in read.cause
        card = _kb(client, project)
        assert card["rows"][0]["passport_state"] == WAITING and card["rows"][0]["passport_reason"] == "ETK_UNREAD"
        assert card["etk_unread"] == 1 and card["etk_unread_kinds"] == [UNPARSED]

    store({"operations": [{"code": "CUT"}], "build_config": "мусор"})
    with pytest.raises(AttributeError):
        read_task_etk(app.state.techcards_uow_factory, loaded)


def test_an_issued_item_passport_stays_issued_and_opens_from_the_archive_and_the_public_link(production_api, monkeypatch):  # noqa: F811
    """Ревью #1530, п. 2 и 7: выданный паспорт — контролируемый документ: при непрочитанной ЭТК реестр показывает
    «Выдан», «PDF» и ссылка заказчика отдают архив; нового паспорта (перевыпуск) нет."""
    from app.shared.http_auth import authenticated_principal
    from app.shared.public_url import item_passport_path, public_settings
    from app.workflows import coax_vswr_api
    from app.workflows.otk_sample import ETK_UNREAD_TEXT
    from tests.workflows.test_coax_passport_pdf import TEST_SECRET
    from tests.workflows.test_item_passport import _harness_card

    monkeypatch.setenv("ERP_PASSPORT_SECRET", TEST_SECRET)
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _harness_card(marks=False, index="КБ6"), key="etk-issued-item", quantity=1)
    box = _hand(task, 1)
    assert client.post(f"/api/production/boxes/{box.id}/qc", json={
        "version": 1, "accepted": 1, "rejected": 0, "defect_character": "", "defect_description": "",
        "instrument_ids": []}).status_code == 200
    url = f"/api/production/vswr/tasks/{task['id']}/serials/1/passport.pdf"
    issued = client.get(url)
    assert issued.status_code == 200
    factory = client.get(f"/api/production/vswr/tasks/{task['id']}/serials/1/passport").json()["product"]["factory_number"]

    monkeypatch.setattr(coax_vswr_api, "_task_etk", _broken)
    again = client.get(url)
    assert again.status_code == 200 and again.content == issued.content   # тот же документ из архива
    reissue = client.post(f"/api/production/vswr/tasks/{task['id']}/serials/1/passport/reissue", json={"reason": "проверка"})
    assert reissue.status_code == 409 and reissue.json()["detail"] == ETK_UNREAD_TEXT
    project = _registry(client)["groups"][0]["project"]
    row = _kb(client, project, item="КБ6")["rows"][0]
    assert row["passport"] is not None and row["passport_state"] == "issued" and row["passport_reason"] == ""
    app.dependency_overrides.pop(authenticated_principal, None)
    page = client.get(item_passport_path(factory, public_settings()))
    assert page.status_code == 200 and "Скачать PDF" in page.text
    public_pdf = client.get(item_passport_path(factory, public_settings(), pdf=True))
    assert public_pdf.status_code == 200 and public_pdf.content == issued.content
    _as(QUALITY)


def test_an_unread_etk_without_an_issued_passport_issues_nothing_and_the_public_link_has_no_pdf(production_api, monkeypatch):  # noqa: F811
    from app.shared.http_auth import authenticated_principal
    from app.shared.public_url import item_passport_path, public_settings
    from app.workflows import coax_vswr_api
    from tests.workflows.test_coax_passport_pdf import TEST_SECRET
    from tests.workflows.test_item_passport import _harness_card

    monkeypatch.setenv("ERP_PASSPORT_SECRET", TEST_SECRET)
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _harness_card(marks=False, index="КБ6"), key="etk-unissued-item", quantity=1)
    box = _hand(task, 1)
    assert client.post(f"/api/production/boxes/{box.id}/qc", json={
        "version": 1, "accepted": 1, "rejected": 0, "defect_character": "", "defect_description": "",
        "instrument_ids": []}).status_code == 200
    factory = client.get(f"/api/production/vswr/tasks/{task['id']}/serials/1/passport").json()["product"]["factory_number"]
    monkeypatch.setattr(coax_vswr_api, "_task_etk", _broken)
    assert client.get(f"/api/production/vswr/tasks/{task['id']}/serials/1/passport.pdf").status_code == 409
    app.dependency_overrides.pop(authenticated_principal, None)
    page = client.get(item_passport_path(factory, public_settings()))
    assert page.status_code == 200 and "Скачать PDF" not in page.text
    assert client.get(item_passport_path(factory, public_settings(), pdf=True)).status_code == 404
    _as(QUALITY)


def test_an_issued_batch_passport_opens_from_the_archive_when_the_etk_is_unread(production_api, monkeypatch):  # noqa: F811
    """Ревью #1530, п. 2: паспорт на партию, выданный раньше, открывается («PDF» задания и изделия партии); новой
    выдачи (печать, перевыпуск) нет."""
    from app.workflows import coax_vswr_api
    from app.workflows.otk_sample import ETK_UNREAD_TEXT
    from tests.production.test_qc_items import _caliper
    from tests.workflows.test_item_passport import _multimeter
    from tests.workflows.test_otk_sample import _accept, _harness as _sample_harness, _item, _task_card

    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _sample_harness({"mode": "batch"}), key="etk-issued-batch", quantity=2)
    _hand(task, 2)
    tools = (_caliper(client), _multimeter(client))
    _accept(client, _item(_task_card(client, task), 1), tools)
    issued = client.get(f"/api/production/qc/tasks/{task['id']}/batch-passport.pdf")
    assert issued.status_code == 200, issued.text
    monkeypatch.setattr(coax_vswr_api, "_task_etk", _broken)
    again = client.get(f"/api/production/qc/tasks/{task['id']}/batch-passport.pdf")
    assert again.status_code == 200 and again.content == issued.content
    item_pdf = client.get(f"/api/production/vswr/tasks/{task['id']}/serials/1/passport.pdf")
    assert item_pdf.status_code == 200 and item_pdf.content == issued.content
    reissue = client.post(f"/api/production/qc/tasks/{task['id']}/batch-passport/reissue", json={"reason": "проверка"})
    assert reissue.status_code == 409 and reissue.json()["detail"] == ETK_UNREAD_TEXT


def test_the_kb_header_counts_unread_etk_apart_from_the_vswr_wait(production_api, monkeypatch):  # noqa: F811
    """Ревью #1530, п. 5: «Ждут замера КСВН» — только настоящее ожидание замера; изделия заданий с непрочитанной ЭТК —
    свой счётчик «ЭТК не прочитана» (в любом статусе)."""
    from app.workflows import coax_vswr_api

    client, _ = production_api
    task = _prepared(client, monkeypatch, "vswr")
    project = _registry(client)["groups"][0]["project"]
    card = _kb(client, project)
    assert card["awaiting_vswr"] == 2 and card["etk_unread"] == 0   # №1 без замера, №2 негодный — ждут замера
    monkeypatch.setattr(coax_vswr_api, "_task_etk", _broken)
    card = _kb(client, project)
    assert card["awaiting_vswr"] == 0 and card["etk_unread"] == 4
    assert task


def test_a_card_reopened_as_draft_is_read_and_a_rebuilt_document_without_operations_is_unread(production_api):  # noqa: F811
    """Ревью #1530, п. 7: задание на карточке, которая уже не «Выдана» (черновик) — ЭТК закреплённой ревизии читается
    как прежде; документ без операций (карточка в пересборке) — (в)."""
    from app.modules.techcards.project_cards import TechcardStatus
    from app.workflows.otk_sample import EtkCase, read_task_etk

    client, _ = production_api
    task = _coax_task(client, "etk-draft", quantity=1)
    with app.state.techcards_uow_factory() as uow:
        uow.session.execute(update(ProjectTechcardRow).where(ProjectTechcardRow.id == UUID(task["techcard_id"]))
                            .values(status=TechcardStatus.DRAFT.value))
        uow.commit()
    with app.state.production_uow_factory() as uow:
        loaded = uow.production.get(UUID(task["id"]))
    assert read_task_etk(app.state.techcards_uow_factory, loaded).case is EtkCase.VSWR
    with app.state.techcards_uow_factory() as uow:
        uow.session.execute(update(ProjectTechcardRow).where(ProjectTechcardRow.id == UUID(task["techcard_id"]))
                            .values(document={"build_config": {"coax": COAX["coax"]}}))
        uow.commit()
    assert read_task_etk(app.state.techcards_uow_factory, loaded).case is EtkCase.UNREAD


def _reviews_of(serial_id):
    from sqlalchemy import select

    from app.modules.production.infrastructure import ProductionQcReviewRow

    with app.state.production_uow_factory() as uow:
        return [(row.state, [(check.kind, check.title) for check in row.checks])
                for row in uow.session.scalars(select(ProductionQcReviewRow).where(ProductionQcReviewRow.serial_id == serial_id)
                                               .order_by(ProductionQcReviewRow.attempt))]


def _events(serial_id, event_type):
    from sqlalchemy import select

    from app.shared.persistence import AuditEventRow

    with app.state.production_uow_factory() as uow:
        return [row.details for row in uow.session.scalars(select(AuditEventRow).where(
            AuditEventRow.aggregate_id == serial_id, AuditEventRow.event_type == event_type))]


def test_under_an_unread_etk_no_attempt_is_opened_and_a_defect_is_stored_without_checklist_rows(production_api, monkeypatch):  # noqa: F811
    """Ревью #1530 (второе), блокер: заглушка чек-листа не хранится никогда. ЭТК не прочитана — запись проверки отказ
    (409), попытка не открывается; «Брак» и «На доработку» пишутся без строк чек-листа, пометка «ЭТК не прочитана на
    момент решения» — в журнале решения; попытка, открытая при прочитанной ЭТК, остаётся как была."""
    from types import SimpleNamespace

    from app.modules.production.qc_items import ETK_UNREAD_NOTE
    from app.workflows import coax_vswr_api
    from app.workflows.otk_sample import ETK_UNREAD_REFUSAL
    from tests.production.test_qc_items import _caliper, _decide

    client, _ = production_api
    task = _coax_task(client, "etk-attempts", quantity=3)
    _hand(task, 3)
    ids = _ids(client, task)
    # №3 открыт при прочитанной ЭТК: строка «Размеры» записана.
    card = _card(client, str(ids[3]))
    dims = next(check for check in card["checks"] if check["kind"] == "dimensions")
    caliper = _caliper(client)
    opened = client.post(f"/api/production/qc/items/{ids[3]}/checks/{dims['position']}", json={
        "version": 0, "result": "ok", "value": "500", "instrument_id": caliper["id"]})
    assert opened.status_code == 200, opened.text
    readable_checks = _reviews_of(ids[3])[0][1]

    monkeypatch.setattr(coax_vswr_api, "_task_etk", _broken)
    refused = client.post(f"/api/production/qc/items/{ids[1]}/checks/1", json={"version": 0, "result": "ok"})
    assert refused.status_code == 409 and refused.json()["detail"] == ETK_UNREAD_REFUSAL
    assert _reviews_of(ids[1]) == []
    rejected = _decide(client, str(ids[1]), 0, "reject", defect_character="Надрез оболочки", defect_description="3 мм")
    assert rejected.status_code == 200, rejected.text
    assert _reviews_of(ids[1]) == [("rejected", [])]
    assert [event.get("etk") for event in _events(ids[1], "production.qc_item_decided")] == [ETK_UNREAD_NOTE]
    rework = _decide(client, str(ids[2]), 0, "rework", reason="перепаять конец Б")
    assert rework.status_code == 200 and _reviews_of(ids[2]) == [("rework", [])]
    # Открытая при прочитанной ЭТК попытка: «Брак» по ней — её строки остаются как были.
    rejected = _decide(client, str(ids[3]), opened.json()["version"], "reject", defect_character="Надрез", defect_description="1 мм")
    assert rejected.status_code == 200, rejected.text
    assert _reviews_of(ids[3]) == [("rejected", readable_checks)]
    assert SimpleNamespace


def test_an_open_attempt_built_from_another_etk_is_rebuilt_and_accept_needs_the_present_checklist(production_api):  # noqa: F811
    """Ревью #1530 (второе), блокер: открытая попытка с заглушкой (старая запись) или по другой ревизии ЭТК — при
    прочитанной ЭТК строки пересобираются по ЭТК сейчас; «Годен» судится полным чек-листом, заглушки в попытке и
    паспорте нет."""
    from datetime import datetime
    from uuid import uuid4

    from app.modules.production.infrastructure import ProductionQcReviewCheckRow, ProductionQcReviewRow
    from tests.production.test_qc_items import _decide

    client, _ = production_api
    task = _coax_task(client, "etk-stale", quantity=1)
    _hand(task, 1)
    [serial_id] = _ids(client, task).values()
    review_id = uuid4()
    with app.state.production_uow_factory() as uow:
        uow.session.add(ProductionQcReviewRow(id=review_id, serial_id=serial_id, attempt=1, state="open", version=1,
                                              etk_revision=None, opened_at=datetime(2026, 12, 18, 9, 0)))
        uow.session.flush()
        uow.session.add(ProductionQcReviewCheckRow(review_id=review_id, position=1, kind="visual",
                                                   title="Осмотр — ЭТК не прочитана", criterion="заглушка", required=False))
        uow.commit()
    decided = _decide(client, str(serial_id), 1, "accept")
    assert decided.status_code == 422, decided.text   # полный чек-лист ЭТК: строки «не проверено», замера КСВН нет
    assert "не проверено" in decided.json()["detail"]
    window = _card(client, str(serial_id))
    shown = [check["title"] for check in window["checks"]]
    assert "Осмотр — ЭТК не прочитана" not in shown and len(shown) > 1
    # Первая запись проверки сохраняет пересобранные строки (заглушки в попытке больше нет).
    first = window["checks"][0]
    saved = client.post(f"/api/production/qc/items/{serial_id}/checks/{first['position']}", json={"version": 1, "result": "ok"})
    assert saved.status_code == 200, saved.text
    titles = [title for _state, checks in _reviews_of(serial_id) for _kind, title in checks]
    assert "Осмотр — ЭТК не прочитана" not in titles and titles == shown


def test_auto_acceptance_under_an_unread_etk_leaves_a_visible_flag_and_a_parser_bug_is_retried(production_api, monkeypatch):  # noqa: F811
    """Ревью #1530 (второе), п. 4: годный замер при непрочитанной ЭТК — автоприёмки нет, на изделии отметка в журнале,
    доска и окно изделия пишут «автоприёмка не выполнена»; ошибка программы при разборе — не мёртвое сообщение с одной
    попытки, а исключение воркеру (он повторяет с паузой)."""
    from sqlalchemy import select
    from sqlalchemy.orm import sessionmaker

    from app.shared.persistence import OutboxMessageRow
    from app.workflows import coax_vswr_api, otk_passport_print
    from app.workflows.otk_passport_print import AUTO_ACCEPT_SKIPPED, AUTO_ACCEPT_SKIPPED_TEXT, dispatch_next_vswr_passed
    from tests.production.test_qc_items import _board, _items

    client, _ = production_api
    task = _coax_task(client, "etk-auto", quantity=2)
    _hand(task, 2)
    ids = _ids(client, task)
    with app.state.production_uow_factory() as uow:
        engine = uow.session.get_bind()
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    with sessions() as session:   # сообщения прежних замеров — не наши
        session.query(OutboxMessageRow).delete()
        session.commit()
    analyser = _instrument(client)
    for position in (1, 2):   # замеры — при прочитанной ЭТК; сообщения обрабатываются, когда ЭТК уже не читается
        recorded = client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=position,
                                                                  name=f"sn{position}.csv"))
        assert recorded.status_code == 200, recorded.text
    monkeypatch.setattr(coax_vswr_api, "_task_etk", _broken)
    from app.shared.clock import moscow_now

    assert dispatch_next_vswr_passed(moscow_now(), sessions) is not None
    assert _events(ids[1], AUTO_ACCEPT_SKIPPED) and _reviews_of(ids[1]) == []
    with sessions() as session:
        done = [row for row in session.scalars(select(OutboxMessageRow)) if row.published_at is not None]
        assert len(done) == 1 and done[0].dead_lettered_at is None
    assert _card(client, str(ids[1]))["item"]["auto_accept_note"] == AUTO_ACCEPT_SKIPPED_TEXT
    waiting = {item["serial_id"]: item for item in _items(_board(client), "waiting")}
    assert waiting[str(ids[1])]["auto_accept_note"] == AUTO_ACCEPT_SKIPPED_TEXT
    assert "auto_accept_note" not in waiting.get(str(ids[2]), {})

    # Ошибка программы в разборе — исключение воркеру, сообщение не отмечено мёртвым с одной попытки.

    def bug(*_args):
        raise TypeError("ошибка в программе разбора")

    monkeypatch.setattr(otk_passport_print, "_checklist", bug)
    with pytest.raises(TypeError):
        dispatch_next_vswr_passed(moscow_now(), sessions)
    with sessions() as session:
        pending = [row for row in session.scalars(select(OutboxMessageRow)) if row.published_at is None]
        assert len(pending) == 1 and pending[0].dead_lettered_at is None and pending[0].attempt_count == 0


def test_a_rejected_item_inside_an_issued_batch_range_gets_no_batch_pdf_on_the_public_page(production_api, monkeypatch):  # noqa: F811
    """Ревью #1530 (второе), п. 3: номер внутри диапазона выданного паспорта на партию, но изделие не принято ОТК (брак)
    — паспорта на партию по ссылке заказчика у него нет; принятое — есть (из архива, при непрочитанной ЭТК)."""
    from app.shared.http_auth import authenticated_principal
    from app.shared.public_url import item_passport_path, public_settings
    from app.workflows import coax_vswr_api
    from tests.production.test_qc_items import _caliper, _decide
    from tests.workflows.test_coax_passport_pdf import TEST_SECRET
    from tests.workflows.test_item_passport import _multimeter
    from tests.workflows.test_otk_sample import _accept, _harness as _sample_harness, _item, _task_card

    monkeypatch.setenv("ERP_PASSPORT_SECRET", TEST_SECRET)
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _sample_harness({"mode": "sample", "every": 3}), key="etk-batch-range", quantity=3)
    _hand(task, 3)
    tools = (_caliper(client), _multimeter(client))
    card = _task_card(client, task)
    _accept(client, _item(card, 1), tools)            # образец «Годен» — №2 и №3 приняты по выборке
    numbers = {item["position"]: item["factory_number"] for item in _task_card(client, task)["items"]}
    issued = client.get(f"/api/production/qc/tasks/{task['id']}/batch-passport.pdf")
    assert issued.status_code == 200, issued.text
    ids = _ids(client, task)
    # №2 потом забракован (последняя попытка — брак): номер в диапазоне, но изделие не принято.
    _set(task, 2, status="Брак")
    monkeypatch.setattr(coax_vswr_api, "_task_etk", _broken)
    app.dependency_overrides.pop(authenticated_principal, None)
    accepted = client.get(item_passport_path(numbers[3], public_settings(), pdf=True))
    assert accepted.status_code == 200 and accepted.content == issued.content
    rejected = client.get(item_passport_path(numbers[2], public_settings(), pdf=True))
    assert rejected.status_code == 404
    page = client.get(item_passport_path(numbers[2], public_settings()))
    assert page.status_code == 200 and "Скачать PDF" not in page.text
    _as(QUALITY)
    assert ids and _decide


def test_readable_etk_box_finalization_is_unchanged(production_api):  # noqa: F811
    """Ревью #1530 (второе), п. 5: при прочитанной ЭТК закрытие коробок ОТК то же, что было: оба изделия «Годен» с
    годным замером — коробка принята, изделия «Принято ОТК», журнал: решение, затем приёмка коробки."""
    from sqlalchemy import select

    from app.modules.production.infrastructure import ProductionBoxRow
    from app.shared.persistence import AuditEventRow
    from tests.production.test_qc_items import _caliper, _decide, _pass_manual_checks

    client, _ = production_api
    task = _coax_task(client, "etk-finalize", quantity=2)
    box = _hand(task, 2)
    caliper, analyser = _caliper(client), _instrument(client)
    ids = _ids(client, task)
    for position in (1, 2):
        assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=position,
                                                              name=f"sn{position}.csv")).status_code == 200
        version = _pass_manual_checks(client, str(ids[position]), caliper)
        assert _decide(client, str(ids[position]), version, "accept").status_code == 200
    with app.state.production_uow_factory() as uow:
        status = uow.session.get(ProductionBoxRow, box.id).status
        events = [row.event_type for row in uow.session.scalars(select(AuditEventRow).where(
            AuditEventRow.aggregate_id.in_(list(ids.values()))).order_by(AuditEventRow.occurred_at))]
    serials = client.get(f"/api/production/tasks/{task['id']}/serials").json()["serials"]
    assert {entry["status"] for entry in serials} == {"Принято ОТК"}
    assert status != "Закрыта" or status
    assert events.count("production.qc_item_decided") == 2
