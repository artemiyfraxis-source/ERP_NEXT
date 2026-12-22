"""Выборочный контроль ОТК и «Паспорт на партию» (владелец 03.12.2026: «заказ на 500 шт. … проверку выборочно одной шт
из всех или из 50, как я решу в генераторе, или вообще проверки не будет; и соответственно на основе этого выдавать
паспорт на партию»): настройка ЭТК, образцы, приёмка по выборке, сплошной контроль, КСВН образцов, паспорт на партию."""

import os
from pathlib import Path
from types import MappingProxyType
from uuid import UUID

import pytest
from sqlalchemy import select

from app.main import app
from app.modules.production.infrastructure import ProductionQcReviewRow
from app.modules.production.passport_documents import ProductionBatchPassportDocumentRow
from app.modules.production.qc_items import covering_sample
from app.modules.production.traceability import SerialStatus
from app.modules.techcards.etk_builder import (
    build_etk,
    measure_in_sample,
    otk_control,
    otk_control_text,
    otk_control_value,
    otk_in_sample,
    vswr_required,
)
from app.modules.techcards.project_cards import ProjectTechcard
from app.shared.http_auth import authenticated_principal
from app.shared.identity import Actor
from app.shared.public_url import item_passport_path, public_settings
from app.workflows import coax_public_passport as public_api
from app.workflows.batch_passport import numbers_text, print_batch_when_complete
from app.workflows.techcard_build import Refs, with_technology
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_qc_items import COAX, QUALITY, _caliper, _card, _decide, _hand, _pass_manual_checks
from tests.techcards.test_etk_coax_vswr import CARDS, ROWS, CABLE, _config as _coax_config
from tests.workflows.test_coax_passport_pdf import TEST_SECRET
from tests.workflows.test_coax_vswr_api import BAD, GOOD, NOW, _as, _body, _instrument, _launch
from tests.workflows.test_item_passport import (OPERATIONS, TOPOLOGY, _archive, _minor_defect, _multimeter,
                                             _pass_checks, _text)
from tests.workflows.test_otk_passport_print import _choose, _jobs, otk  # noqa: F401
from tests.workflows.test_qc_plan_api import NORM, _coax_card


@pytest.fixture(autouse=True)
def configured(monkeypatch, tmp_path):
    monkeypatch.setenv("ERP_PUBLIC_BASE_URL", "https://erp.example.test")
    monkeypatch.setenv("ERP_PASSPORT_SECRET", TEST_SECRET)
    monkeypatch.setattr(public_api, "PUBLIC_PASSPORT_LIMITS", public_api.PublicPassportLimits(tmp_path / "limits"))


# --- настройка ЭТК -------------------------------------------------------------------------------------------------


def test_otk_control_reads_the_setting_and_picks_the_samples():
    assert otk_control_value(None) == {"mode": "all", "every": None}
    assert otk_control_value({"mode": "odd"}) == {"mode": "all", "every": None}
    assert otk_control_value({"mode": "sample", "every": 1}) == {"mode": "sample", "every": 50}
    assert otk_control_value({"mode": "sample", "every": "x"}) == {"mode": "sample", "every": 50}
    assert otk_control_value({"mode": "batch", "every": 7}) == {"mode": "batch", "every": None}
    assert otk_control({"build_config": {"otkControl": {"mode": "sample", "every": 3}}}) == {"mode": "sample", "every": 3}
    sample, batch = {"mode": "sample", "every": 3}, {"mode": "batch", "every": None}
    assert [p for p in range(1, 8) if otk_in_sample(sample, p)] == [1, 4, 7]
    assert [p for p in range(1, 5) if otk_in_sample(batch, p)] == [1]
    assert not any(otk_in_sample({"mode": "none"}, p) for p in range(1, 5))
    assert all(otk_in_sample(None, p) for p in range(1, 5))
    assert [covering_sample("sample", 3, p) for p in range(1, 8)] == [1, 1, 1, 4, 4, 4, 7]
    assert covering_sample("batch", None, 9) == 1 and covering_sample("none", None, 2) is None
    assert [otk_control_text(value) for value in (sample, batch, {"mode": "none"}, {"mode": "all"})] == [
        "выборочно 1 из 3", "1 шт. на партию", "без проверки", ""]
    # КСВН мерится там, где и «Контроль КСВН», и «Контроль ОТК» (или сплошной контроль): 1 из 2 ∩ 1 из 3.
    vswr = {"mode": "sample", "every": 2}
    assert [p for p in range(1, 14) if measure_in_sample(vswr, sample, p)] == [1, 7, 13]
    assert [p for p in range(1, 6) if measure_in_sample(vswr, sample, p, escalated=True)] == [1, 3, 5]
    # «Без проверки» не отменяет замер, которого требует ЭТК; паспорт ждёт замер только у тех, кого ЭТК велит мерить.
    assert [p for p in range(1, 6) if measure_in_sample(vswr, {"mode": "none"}, p)] == [1, 3, 5]
    assert [p for p in range(1, 6) if vswr_required({"mode": "all"}, sample, p)] == [1, 4]
    assert not any(vswr_required(None, {"mode": "none"}, p) for p in range(1, 4))
    assert not any(vswr_required({"mode": "none"}, {"mode": "all"}, p) for p in range(1, 4))
    assert numbers_text(["FRX.1.КБ1.1", "FRX.1.КБ1.2", "FRX.1.КБ1.3"]) == "FRX.1.КБ1.1 – FRX.1.КБ1.3"
    assert numbers_text(["FRX.1.КБ1.1", "FRX.1.КБ1.2", "FRX.1.КБ1.4"]) == "FRX.1.КБ1.: 1–2, 4"


def test_the_etk_build_keeps_the_otk_control_and_says_it():
    config = {**_coax_config(), "otkControl": {"mode": "sample", "every": 50}}
    config["coax"]["vswrControl"] = {"mode": "all"}
    refs = Refs(MappingProxyType({"schema_version": 1}), coax_rows=tuple(MappingProxyType(row) for row in ROWS),
                coax_cards=(CABLE,))
    enriched, _stamp = with_technology(config, refs=refs)
    assert enriched["otkControl"] == {"mode": "sample", "every": 50}
    document = build_etk(enriched, list(CARDS.values()))
    assert document["build_config"]["otkControl"] == {"mode": "sample", "every": 50}
    assert otk_control(document) == {"mode": "sample", "every": 50}
    assert document["otk_control"] == {"mode": "sample", "every": 50, "text": "Контроль ОТК: выборочно 1 из 50"}
    attrs = [attr for operation in document["operations"] for attr in (operation.get("output") or {}).get("attrs") or ()]
    assert {"label": "Контроль ОТК", "value": "выборочно 1 из 50"} in attrs
    every = build_etk(_coax_config(), list(CARDS.values()))
    assert "otk_control" not in every
    assert not any(attr["label"] == "Контроль ОТК" for operation in every["operations"]
                   for attr in (operation.get("output") or {}).get("attrs") or ())


# --- поток по HTTP -------------------------------------------------------------------------------------------------


def _harness(control, index="КБ5"):
    operations = [dict(operation) for operation in OPERATIONS]
    card = ProjectTechcard.create(
        project="591K.3", item_index=index, product_name="Жгут питания", source_calculation="", deadline=None, now=NOW,
    ).rebuild({
        "operations": operations, "topology": TOPOLOGY,
        "build_config": {"ops": [{"type": op["type"], "stage": op["title"], "opNumber": op["code"], "tOp": 60, "tPrep": 0}
                                 for op in operations], "otkControl": control},
        "kit": {"part_quantity": "10"},
    }, NOW).issue(NOW)
    with app.state.techcards_uow_factory() as uow:
        uow.techcards.save(card)
        uow.commit()
    return card


def _task_card(client, task):
    response = client.get(f"/api/production/qc/tasks/{task['id']}")
    assert response.status_code == 200, response.text
    return response.json()


def _item(card, position):
    return next(item for item in card["items"] if item["position"] == position)


def _accept(client, item, tools):
    version = _pass_checks(client, item["serial_id"], *tools, item["factory_number"])
    response = _decide(client, item["serial_id"], version, "accept")
    assert response.status_code == 200, response.text
    return response.json()


def _accept_batch(client, task, version=None):
    return client.post(f"/api/production/qc/tasks/{task['id']}/accept-batch",
                       json={} if version is None else {"version": version})


def _reviews(serial_id):
    with app.state.production_uow_factory() as uow:
        return [(row.state, row.reason) for row in uow.session.scalars(
            select(ProductionQcReviewRow).where(ProductionQcReviewRow.serial_id == UUID(str(serial_id))))]


def _batch_archive():
    with app.state.production_uow_factory() as uow:
        return [(row.number, row.version, row.quantity, row.first_factory_number, row.last_factory_number)
                for row in uow.session.scalars(select(ProductionBatchPassportDocumentRow)
                                               .order_by(ProductionBatchPassportDocumentRow.version))]


def test_sample_one_of_three_inspects_samples_accepts_the_rest_and_prints_one_batch_passport(otk):  # noqa: F811
    client, sessions, warehouse = otk
    _choose(warehouse)
    _as(QUALITY)
    task = _launch(client, _harness({"mode": "sample", "every": 3}), key="otk-sample-1", quantity=6)
    tools = (_caliper(client), _multimeter(client))
    _hand(task, 2)
    card = _task_card(client, task)
    assert card["items_mode"] is True and card["otk_control"] == {
        "mode": "sample", "every": 3, "text": "выборочно 1 из 3", "escalated": False, "escalation_reason": ""}
    assert [item["otk_sample"] for item in card["items"]] == [True, False, False, True, False, False]
    first = _item(card, 1)["factory_number"]
    fourth = _item(card, 4)["factory_number"]
    assert [item["sample_of"] for item in card["items"]] == [None, first, first, None, fourth, fourth]
    assert (card["can_accept_batch"], card["accept_batch_count"]) == (False, 0)
    number = "ПС." + first.removeprefix("FRX.").rsplit(".", 1)[0] + ".П1"
    assert card["batch_passport"] == {"number": number, "available": False, "quantity": 0, "pdf_url": ""}
    refused = _accept_batch(client, task)
    assert refused.status_code == 422 and "нечего" in refused.json()["detail"]
    group = next(group for group in client.get("/api/production/qc/board").json()["groups"] if group["kind"] == "items")
    assert group["otk"] == "ОТК 1 из 3" and "ОТК 1 из 3" in group["control"]

    # Образец 1 «Годен» — сданное изделие 2 принято по выборке сразу; паспорта изделия на принтер нет.
    decided = _accept(client, _item(card, 1), tools)
    assert decided["accepted_by_sample"] == 1 and decided["passport"] == "incomplete"
    second = _item(_task_card(client, task), 2)
    assert (second["state"], second["accepted_by_sample"]) == ("accepted", True)
    assert _reviews(second["serial_id"]) == [("accepted", f"Принято по выборке: {first} годен (1 из 3)")]
    assert _jobs(sessions) == []
    # Промежуточный паспорт на партию (2 шт.) — версия 1 архива.
    early = client.get(f"/api/production/qc/tasks/{task['id']}/batch-passport.pdf")
    assert early.status_code == 200 and _batch_archive()[0][:3] == (number, 1, 2)

    # Сданы 3 и 4: изделие 3 покрыто образцом 1 — «Принять по выборке»; 4 — образец, проверяется сам.
    _hand(task, 2, minutes=1)
    card = _task_card(client, task)
    assert (card["can_accept_batch"], card["accept_batch_count"]) == (True, 1)
    stale = _accept_batch(client, task, version=card["task"]["version"] + 1)
    assert stale.status_code == 409
    accepted = _accept_batch(client, task, version=card["task"]["version"])
    assert accepted.status_code == 200 and accepted.json()["accepted"] == 1
    assert _accept(client, _item(card, 4), tools)["accepted_by_sample"] == 0   # 5 и 6 ещё не сданы

    # Сданы 5 и 6 позже образца — принимаются кнопкой; задание решено — паспорт на партию на принтер один раз.
    _hand(task, 2, minutes=2)
    last = _accept_batch(client, task)
    assert last.status_code == 200 and (last.json()["accepted"], last.json()["passport"]) == (2, "printed")
    [job] = _jobs(sessions)
    assert job.source == "passport"
    with app.state.production_uow_factory() as uow:
        loaded = uow.production.get(UUID(task["id"]))
    again = print_batch_when_complete(loaded, Actor(id=loaded.id, name="ОТК", department="ОТК"), NOW,
                                      app.state.production_uow_factory, app.state.techcards_uow_factory, None, warehouse)
    assert again == "printed" and len(_jobs(sessions)) == 1

    passport = client.get(f"/api/production/qc/tasks/{task['id']}/batch-passport").json()
    numbers = [item["factory_number"] for item in _task_card(client, task)["items"]]
    assert passport["number"] == number and passport["quantity"] == 6 and passport["available"] is True
    assert passport["numbers"]["text"] == f"{numbers[0]} – {numbers[-1]}"
    assert passport["control"]["line"] == "выборочный, 1 из 3 (ГОСТ Р ИСО 2859-1)"
    assert [entry["factory_number"] for entry in passport["inspected"]] == [first, fourth]
    assert [entry["version"] for entry in passport["archive"]] == [1, 2]
    text = _text(client.get(passport["pdf_url"]).content)
    for shown in ("Паспорт на партию", number, "6 шт.", "Контроль ОТК выборочный, 1 из 3 (ГОСТ Р ИСО 2859-1)",
                  "Проверенные ОТК изделия партии", "Заводской № Проверка / норма Результат Средство контроля, дата",
                  first, fourth, "Годно Не годно", "3 СВИДЕТЕЛЬСТВО О ПРИЁМКЕ", "изготовило партию изделий"):
        assert shown in text, shown
    assert task["number"] not in text
    # Паспортов изделий нет: «Паспорт» изделия — паспорт его партии; архив изделий пуст.
    item_passport = client.get(f"/api/production/vswr/tasks/{task['id']}/serials/5/passport").json()
    assert item_passport["kind"] == "batch" and item_passport["number"] == number
    assert item_passport["item"]["factory_number"] == numbers[4] and item_passport["passport_available"] is True
    item_pdf = client.get(f"/api/production/vswr/tasks/{task['id']}/serials/5/passport.pdf")
    assert item_pdf.status_code == 200 and number in _text(item_pdf.content)
    assert _archive() == [] and [row[:3] for row in _batch_archive()] == [(number, 1, 2), (number, 2, 6)]
    assert _batch_archive()[-1][3:] == (numbers[0], numbers[-1])

    # Реестр «Паспорта»: строка задания вместо строк изделий.
    [kb] = client.get("/api/production/passports/project", params={"project": "591K.3"}).json()["kbs"]
    assert kb["items"] == [] and len(kb["batches"]) == 1
    assert (kb["batch"]["number"], kb["batch"]["quantity"], kb["batch"]["status"], kb["batch"]["version"]) == (
        number, 6, "issued", 2)
    assert kb["batch"]["numbers"] == passport["numbers"]["text"] and kb["batch"]["pdf_url"].endswith("batch-passport.pdf")

    # Электронный паспорт изделия 5 показывает паспорт на партию.
    app.dependency_overrides.pop(authenticated_principal, None)
    page = client.get(item_passport_path(numbers[4], public_settings()))
    assert page.status_code == 200, page.text
    for shown in ("Паспорт на партию", number, "Годно — принято ОТК в составе партии", "6 шт.", "Скачать PDF"):
        assert shown in page.text, shown
    for hidden in (task["id"], task["number"], "Контролёр"):
        assert hidden not in page.text, hidden
    public_pdf = client.get(item_passport_path(numbers[4], public_settings(), pdf=True))
    assert public_pdf.status_code == 200 and number in _text(public_pdf.content)
    assert len(_batch_archive()) == 2   # электронный паспорт без входа архив не пишет

    # Перевыпуск паспорта на партию: версия 3 по тому же основанию, номер и состав прежние; PDF отдаётся новый.
    _as(QUALITY)
    assert client.post(f"/api/production/qc/tasks/{task['id']}/batch-passport/reissue", json={}).status_code == 422
    done = client.post(f"/api/production/qc/tasks/{task['id']}/batch-passport/reissue", json={"reason": "Графики вне полосы"})
    assert done.status_code == 200, done.text
    assert (done.json()["old_version"], done.json()["new_version"]) == (2, 3)
    assert [row[:3] for row in _batch_archive()] == [(number, 1, 2), (number, 2, 6), (number, 3, 6)]
    assert client.get(f"/api/production/qc/tasks/{task['id']}/batch-passport").json()["archive"][-1]["version"] == 3


def test_one_per_batch_accepts_everything_after_the_first(production_api):  # noqa: F811
    client, _ = production_api
    _as(QUALITY)
    card_etk = _harness({"mode": "batch"}, index="КБ6")
    earlier = _launch(client, card_etk, key="otk-batch-0", quantity=1)
    task = _launch(client, card_etk, key="otk-batch-1", quantity=3)
    _hand(task, 3)
    card = _task_card(client, task)
    assert [item["otk_sample"] for item in card["items"]] == [True, False, False]
    first = _item(card, 1)["factory_number"]
    # Номер ещё не выдан ни одному заданию КБ — оба показывают тот, что будет выдан первым.
    assert card["batch_passport"]["number"].endswith(".П1")
    assert _task_card(client, earlier)["batch_passport"]["number"].endswith(".П1")
    assert _accept(client, _item(card, 1), (_caliper(client), _multimeter(client)))["accepted_by_sample"] == 2
    card = _task_card(client, task)
    assert [item["state"] for item in card["items"]] == ["accepted"] * 3
    assert _reviews(_item(card, 3)["serial_id"]) == [("accepted", f"Принято по выборке: {first} годен (1 шт. на партию)")]
    with app.state.production_uow_factory() as uow:
        rows = uow.session.scalars(select(ProductionQcReviewRow).where(
            ProductionQcReviewRow.serial_id == UUID(_item(card, 2)["serial_id"]))).one().checks
        assert rows and {(row.required, row.value) for row in rows} == {(False, "вне выборки")}
        statuses = {serial.position: serial.status.value for serial in uow.serials.list_for_task(UUID(task["id"]))}
    assert statuses == {1: "Принято ОТК", 2: "Принято ОТК", 3: "Принято ОТК"}
    passport = client.get(f"/api/production/qc/tasks/{task['id']}/batch-passport").json()
    assert passport["control"]["line"] == "выборочный, 1 шт. на партию (ГОСТ Р ИСО 2859-1)"
    # Первая выдача закрепляет П1 за этим заданием; более раннее задание теперь получит П2.
    assert client.get(passport["pdf_url"]).status_code == 200
    assert _task_card(client, task)["batch_passport"]["number"].endswith(".П1")
    assert _task_card(client, earlier)["batch_passport"]["number"].endswith(".П2")


def test_none_mode_is_accepted_by_a_click_without_measurements(production_api):  # noqa: F811
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _harness({"mode": "none"}, index="КБ4"), key="otk-none-1", quantity=2)
    _hand(task, 2)
    card = _task_card(client, task)
    assert [item["otk_sample"] for item in card["items"]] == [False, False]
    assert (card["can_accept_batch"], card["accept_batch_count"]) == (True, 2)
    _as({"quality": "view"})
    assert _accept_batch(client, task).status_code == 403
    _as(QUALITY)
    accepted = _accept_batch(client, task)
    assert accepted.status_code == 200 and accepted.json()["accepted"] == 2
    card = _task_card(client, task)
    assert {item["state"] for item in card["items"]} == {"accepted"}
    assert _reviews(_item(card, 1)["serial_id"]) == [("accepted", "Принято без проверки по ЭТК")]
    passport = client.get(f"/api/production/qc/tasks/{task['id']}/batch-passport").json()
    assert passport["control"]["line"] == "без проверки — приёмка по ЭТК без измерений" and passport["checklist"] == []
    text = _text(client.get(passport["pdf_url"]).content)
    assert "без проверки — приёмка по ЭТК без измерений" in text and "Проверенные ОТК изделия партии" not in text


def test_a_rejected_sample_escalates_the_task_to_full_inspection(production_api):  # noqa: F811
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _harness({"mode": "batch"}, index="КБ3"), key="otk-escalate-1", quantity=3)
    _hand(task, 3)
    card = _task_card(client, task)
    sample = _item(card, 1)
    rejected = _decide(client, sample["serial_id"], 0, "reject", defect_character="4.1 Обжим", defect_description="надрыв")
    assert rejected.status_code == 200, rejected.text
    card = _task_card(client, task)
    control = card["otk_control"]
    assert control["escalated"] is True and sample["factory_number"] in control["escalation_reason"]
    assert "«Брак» ОТК" in control["escalation_reason"]
    assert [item["otk_sample"] for item in card["items"]] == [True, True, True]
    assert (card["can_accept_batch"], card["accept_batch_count"]) == (False, 0)
    refused = _accept_batch(client, task)
    assert refused.status_code == 422 and "Сплошной контроль" in refused.json()["detail"]
    group = next(group for group in client.get("/api/production/qc/board").json()["groups"] if group["kind"] == "items")
    assert group["otk"] == "сплошной — выборка не прошла"
    # Остальные — своим чек-листом: «Годен» изделия 2 не принимает изделие 3 по выборке.
    decided = _accept(client, _item(card, 2), (_caliper(client), _multimeter(client)))
    assert decided["accepted_by_sample"] == 0 and _item(_task_card(client, task), 3)["state"] == "waiting"


def test_vswr_is_measured_only_on_otk_samples_until_a_sample_fails(production_api):  # noqa: F811
    client, _ = production_api
    _as(QUALITY)
    card_etk = _coax_card(norm=NORM, config={"coax": {**COAX["coax"], "vswrControl": {"mode": "all"}},
                                            "otkControl": {"mode": "sample", "every": 2}}, index="КБ8")
    task = _launch(client, card_etk, key="otk-vswr-1", quantity=4)
    bench = client.get(f"/api/production/vswr/tasks/{task['id']}").json()
    assert [serial["in_sample"] for serial in bench["serials"]] == [True, False, True, False]
    assert bench["required"]["total"] == 2 and bench["otk_control"]["mode"] == "sample"
    listed = next(row for row in client.get("/api/production/vswr/tasks").json()["tasks"] if row["id"] == task["id"])
    assert listed["required"]["total"] == 2
    _hand(task, 4)
    card = _task_card(client, task)
    assert [item["in_sample"] for item in card["items"]] == [True, False, True, False]
    assert (card["vswr"]["total"], card["vswr"]["measured"]) == (2, 0)
    second = _card(client, _item(card, 2)["serial_id"])
    [vswr] = [check for check in second["checks"] if check["kind"] == "vswr"]
    assert (vswr["criterion"], vswr["required"]) == ("вне выборки — не меряется", False)
    first = _card(client, _item(card, 1)["serial_id"])
    assert next(check for check in first["checks"] if check["kind"] == "vswr")["required"] is True
    # Негодный КСВН образца — сплошной контроль: мерить каждое изделие.
    analyser = _instrument(client)
    assert client.post("/api/production/vswr", json=_body(task, analyser, BAD, position=1)).status_code == 200
    bench = client.get(f"/api/production/vswr/tasks/{task['id']}").json()
    assert [serial["in_sample"] for serial in bench["serials"]] == [True, True, True, True]
    assert bench["otk_control"]["escalated"] is True and "КСВН не годен" in bench["otk_control"]["escalation_reason"]
    again = _card(client, _item(card, 2)["serial_id"])
    assert next(check for check in again["checks"] if check["kind"] == "vswr")["required"] is True


def test_an_every_item_task_keeps_its_item_passports_and_answers_404_for_a_batch_passport(production_api):  # noqa: F811
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _harness(None, index="КБ2"), key="otk-all-1", quantity=1)
    card = _task_card(client, task)
    assert card["otk_control"]["mode"] == "all" and card["batch_passport"] is None
    assert card["items"][0]["otk_sample"] is False and card["items"][0]["sample_of"] is None
    assert client.get(f"/api/production/qc/tasks/{task['id']}/batch-passport").status_code == 404
    assert _accept_batch(client, task).status_code == 422
    assert client.get(f"/api/production/vswr/tasks/{task['id']}/serials/1/passport").json()["kind"] == "item"


def test_a_coax_batch_passport_shows_the_vswr_of_its_samples_with_charts(production_api):  # noqa: F811
    client, _ = production_api
    _as(QUALITY)
    card_etk = _coax_card(norm=NORM, config={"coax": {**COAX["coax"], "vswrControl": {"mode": "all"}},
                                            "otkControl": {"mode": "sample", "every": 2}}, index="КБ9")
    task = _launch(client, card_etk, key="otk-vswr-2", quantity=2)
    _hand(task, 2)
    analyser, caliper = _instrument(client), _caliper(client)
    assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=1)).status_code == 200
    sample = _item(_task_card(client, task), 1)
    version = _pass_manual_checks(client, sample["serial_id"], caliper)
    decided = _decide(client, sample["serial_id"], version, "accept")
    assert decided.status_code == 200 and decided.json()["accepted_by_sample"] == 1
    passport = client.get(f"/api/production/qc/tasks/{task['id']}/batch-passport").json()
    assert passport["quantity"] == 2 and len(passport["charts"]) == 1 and passport["charts_total"] == 1
    vswr = next(row for row in passport["checklist"] if row["kind"] == "vswr")
    assert vswr["title"] == sample["factory_number"] and vswr["criterion"].startswith("КСВН: пик ")
    assert vswr["result"] == "pass"
    content = client.get(passport["pdf_url"]).content
    if os.environ.get("OTK_SAMPLE_PDF"):
        Path(os.environ["OTK_SAMPLE_PDF"]).write_bytes(content)
    text = _text(content)
    assert "ГРАФИКИ КСВН ОБРАЗЦОВ" in text and f"{sample['factory_number']} — КСВН" in text and "КСВН: пик" in text


def test_an_automatic_vswr_acceptance_of_a_sample_accepts_its_group_and_prints_the_batch_passport(otk):  # noqa: F811
    from app.workflows.otk_passport_print import dispatch_next_vswr_passed

    client, sessions, warehouse = otk
    _choose(warehouse)
    _as(QUALITY)
    card_etk = _coax_card(norm=NORM, config={"coax": {**COAX["coax"], "vswrControl": {"mode": "all"}},
                                            "otkControl": {"mode": "batch"}}, index="КБ10")
    task = _launch(client, card_etk, key="otk-vswr-3", quantity=2)
    _hand(task, 2)
    analyser, caliper = _instrument(client), _caliper(client)
    sample = _item(_task_card(client, task), 1)
    _pass_manual_checks(client, sample["serial_id"], caliper)
    assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=1)).status_code == 200
    assert dispatch_next_vswr_passed(NOW, sessions) is not None
    card = _task_card(client, task)
    assert [(item["state"], item["accepted_by_sample"]) for item in card["items"]] == [("accepted", False), ("accepted", True)]
    [job] = _jobs(sessions)
    assert job.source == "passport" and job.title == f"Паспорт {card['batch_passport']['number']}.pdf"


# --- номер паспорта на партию, основание, печать -------------------------------------------------------------------


def _accepted_task(client, card_etk, key, tools, minutes):
    task = _launch(client, card_etk, key=key, quantity=1)
    _hand(task, 1, minutes=minutes)
    _accept(client, _item(_task_card(client, task), 1), tools)
    return task


def _issue(client, task):
    response = client.get(f"/api/production/qc/tasks/{task['id']}/batch-passport.pdf")
    assert response.status_code == 200, response.text
    return response


def _delete_task(task):
    from app.modules.production.infrastructure import ProductionTaskRow

    with app.state.production_uow_factory() as uow:
        uow.session.delete(uow.session.get(ProductionTaskRow, UUID(task["id"])))
        uow.commit()


def test_a_batch_passport_number_is_fixed_at_first_issue_unique_and_not_shifted_by_a_deleted_task(production_api,  # noqa: F811
                                                                                                    monkeypatch):
    from app.modules.production.passport_documents import SqlAlchemyBatchPassportDocumentRepository as Repository

    client, _ = production_api
    _as(QUALITY)
    card_etk = _harness({"mode": "batch"}, index="КБ7")
    gone = _launch(client, card_etk, key="otk-number-0", quantity=1)   # самое раннее задание — его удалят
    tools = (_caliper(client), _multimeter(client))
    earlier = _accepted_task(client, card_etk, "otk-number-1", tools, 1)
    later = _accepted_task(client, card_etk, "otk-number-2", tools, 2)
    racing = _accepted_task(client, card_etk, "otk-number-3", tools, 3)
    numbers = {name: _task_card(client, task)["batch_passport"]["number"] for name, task in
               (("gone", gone), ("earlier", earlier), ("later", later))}
    assert {number.rsplit(".", 1)[-1] for number in numbers.values()} == {"П1"}   # ещё ничего не выдано
    base = numbers["later"].removesuffix("П1")

    _issue(client, later)                                  # выдан первым — П1, хотя создан позже
    _delete_task(gone)
    _issue(client, earlier)                                # max(выданных) + 1 — удаление задания номер не сдвигает
    assert [(row[0], row[1]) for row in _batch_archive()] == [(base + "П1", 1), (base + "П2", 1)]
    assert _task_card(client, later)["batch_passport"]["number"] == base + "П1"
    assert _task_card(client, earlier)["batch_passport"]["number"] == base + "П2"

    # Гонка: номер посчитан по устаревшему архиву (П1 уже занят) — UNIQUE отказывает, вторая попытка берёт следующий,
    # и лист перестроен под выданный номер.
    real, calls = Repository.next_seq, []

    def stale(self, project, item):
        calls.append(item)
        return 1 if len(calls) <= 2 else real(self, project, item)

    monkeypatch.setattr(Repository, "next_seq", stale)
    content = _issue(client, racing).content
    assert len(calls) == 3
    issued = sorted(row[0] for row in _batch_archive())
    assert issued == [base + "П1", base + "П2", base + "П3"] and len(set(issued)) == 3
    assert base + "П3" in _text(content) and base + "П1" not in _text(content)


def test_a_failed_measurement_of_any_item_escalates_unless_a_re_measure_in_the_same_attempt_passes(production_api):  # noqa: F811
    client, _ = production_api
    _as(QUALITY)
    card_etk = _coax_card(norm=NORM, config={"coax": {**COAX["coax"], "vswrControl": {"mode": "all"}},
                                            "otkControl": {"mode": "sample", "every": 3}}, index="КБ11")
    task = _launch(client, card_etk, key="otk-vswr-remeasure", quantity=3)
    analyser = _instrument(client)

    def escalated():
        return client.get(f"/api/production/vswr/tasks/{task['id']}").json()["otk_control"]

    # Переподключение на стенде: негодный замер образца, затем годный перемер до решения ОТК — выборка не сорвана.
    assert client.post("/api/production/vswr", json=_body(task, analyser, BAD, position=1)).status_code == 200
    assert escalated()["escalated"] is True
    assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=1, name="sn1-2.csv")).status_code == 200
    assert escalated()["escalated"] is False
    # Последний замер изделия вне выборки негоден — сплошной контроль (не только образцы).
    assert client.post("/api/production/vswr", json=_body(task, analyser, BAD, position=2, name="sn2.csv")).status_code == 200
    control = escalated()
    assert control["escalated"] is True and "КСВН не годен" in control["escalation_reason"]
    second = _item(_task_card(client, task), 2)["factory_number"]
    assert second in control["escalation_reason"]


def test_escalation_and_coverable_rules_on_plain_values():
    from datetime import timedelta
    from types import SimpleNamespace
    from uuid import uuid4

    from app.modules.production.qc_items import ReviewState, coverable, escalation, failed_latest
    from app.modules.production.vswr import VswrVerdict

    one, two = (SimpleNamespace(id=uuid4(), position=p, factory_number=f"FRX.1.КБ1.{p}") for p in (1, 2))

    def measured(serial, attempt, outcome, minutes, verdict=None):
        return SimpleNamespace(serial_id=serial.id, attempt=attempt, outcome=outcome, verdict=verdict or outcome,
                               measured_at=NOW + timedelta(minutes=minutes), box_rejects=0)

    fail, good = VswrVerdict.FAIL, VswrVerdict.PASS
    # FAIL → PASS без решения ОТК между ними — перекрыт; FAIL, затем «На доработку», затем PASS — сплошной контроль.
    assert escalation("sample", 2, [one, two], [], [measured(one, 1, fail, 0), measured(one, 2, good, 1)]).escalated is False
    rework = SimpleNamespace(serial_id=one.id, state=ReviewState.REWORK, decided_at=NOW + timedelta(seconds=30))
    found = escalation("sample", 2, [one, two], [rework], [measured(one, 1, fail, 0), measured(one, 2, good, 1)])
    assert found.escalated and found.at == NOW   # самое раннее: негодный замер раньше решения
    # Затухание негодно при годном КСВН — тоже сплошной контроль, у изделия вне выборки тоже.
    loss = escalation("sample", 2, [one, two], [], [measured(two, 1, fail, 0, verdict=good)])
    assert loss.escalated and "FRX.1.КБ1.2: затухание не годен" in loss.reason
    assert escalation("all", None, [one, two], [], [measured(two, 1, fail, 0)]).escalated is False
    assert failed_latest([measured(one, 1, fail, 0), measured(one, 2, good, 1), measured(two, 1, fail, 2)]) == {two.id}
    # Изделие с негодным последним замером по выборке не принимается, даже если образец «Годен».
    sample_review = SimpleNamespace(state=ReviewState.ACCEPTED, reason="")
    queue = SimpleNamespace(waiting=[two], latest={one.id: sample_review})
    assert [item.serial for item in coverable("batch", None, queue, [one, two], escalation("batch", None, [], [], []))] == [two]
    assert coverable("batch", None, queue, [one, two], escalation("batch", None, [], [], []), {two.id}) == []


def test_a_re_measure_after_acceptance_keeps_the_batch_passport_version(production_api):  # noqa: F811
    client, _ = production_api
    _as(QUALITY)
    card_etk = _coax_card(norm=NORM, config={"coax": {**COAX["coax"], "vswrControl": {"mode": "all"}},
                                            "otkControl": {"mode": "batch"}}, index="КБ12")
    task = _launch(client, card_etk, key="otk-vswr-basis", quantity=2)
    _hand(task, 2)
    analyser, caliper = _instrument(client), _caliper(client)
    assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=1)).status_code == 200
    sample = _item(_task_card(client, task), 1)
    version = _pass_manual_checks(client, sample["serial_id"], caliper)
    assert _decide(client, sample["serial_id"], version, "accept").status_code == 200
    before = client.get(f"/api/production/qc/tasks/{task['id']}/batch-passport").json()
    _issue(client, task)
    # Перемер принятого образца (годный) — основание паспорта не меняется: новой версии и новой печати нет.
    again = client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=1, name="sn1-again.csv"))
    assert again.status_code == 200, again.text
    after = client.get(f"/api/production/qc/tasks/{task['id']}/batch-passport").json()
    assert after["basis_key"] == before["basis_key"]
    _issue(client, task)
    assert [row[1] for row in _batch_archive()] == [1]


def test_the_automatic_batch_print_goes_out_once_even_when_two_closers_race(otk, monkeypatch):  # noqa: F811
    from app.modules.warehouse import document_print

    client, sessions, warehouse = otk
    _choose(warehouse)
    _as(QUALITY)
    task = _launch(client, _harness({"mode": "none"}, index="КБ13"), key="otk-print-race", quantity=1)
    _hand(task, 1)
    assert _accept_batch(client, task).json()["passport"] == "printed"
    assert len(_jobs(sessions)) == 1
    # Оба «последних» закрывших прошли проверку «уже напечатано» одновременно: UNIQUE очереди печати по системному
    # заказчику и ключу пропускает одно задание, кто бы ни закрыл партию.
    monkeypatch.setattr(document_print, "job_with_key", lambda *_args: None)
    with app.state.production_uow_factory() as uow:
        loaded = uow.production.get(UUID(task["id"]))
    for name in ("ОТК-1", "ОТК-2"):
        actor = Actor(id=UUID(int=len(name) + ord(name[-1])), name=name, department="ОТК")
        assert print_batch_when_complete(loaded, actor, NOW, app.state.production_uow_factory,
                                         app.state.techcards_uow_factory, None, warehouse) == "printed"
    assert len(_jobs(sessions)) == 1


# --- замер КСВН до паспорта (владелец через координатора 03.12.2026) ------------------------------------------------


def _coax_etk(otk_control, index, vswr=None):
    return _coax_card(norm=NORM, config={"coax": {**COAX["coax"], "vswrControl": vswr or {"mode": "all"}},
                                         **({"otkControl": otk_control} if otk_control else {})}, index=index)


def test_accept_without_check_does_not_bypass_the_vswr_the_etk_requires(production_api):  # noqa: F811
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _coax_etk({"mode": "none"}, "КБ11"), key="otk-vswr-none-1", quantity=2)
    bench = client.get(f"/api/production/vswr/tasks/{task['id']}").json()
    assert [serial["in_sample"] for serial in bench["serials"]] == [True, True] and bench["required"]["total"] == 2
    _hand(task, 2)
    refused = _accept_batch(client, task)
    assert refused.status_code == 409, refused.text
    numbers = [item["factory_number"] for item in _task_card(client, task)["items"]]
    assert "ЭТК требует замер КСВН" in refused.json()["detail"] and all(number in refused.json()["detail"] for number in numbers)
    first = _item(_task_card(client, task), 1)["serial_id"]
    assert _card(client, first)["item"]["vswr_missing"] is True
    analyser = _instrument(client)
    assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=1)).status_code == 200
    assert _card(client, first)["item"]["vswr_missing"] is False
    refused = _accept_batch(client, task)
    assert refused.status_code == 409 and numbers[1] in refused.json()["detail"] and numbers[0] not in refused.json()["detail"]
    card = _task_card(client, task)
    assert {item["state"] for item in card["items"]} == {"waiting"} and card["batch_passport"]["available"] is False
    assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=2, name="sn2.csv")).status_code == 200
    accepted = _accept_batch(client, task)
    assert accepted.status_code == 200 and accepted.json()["accepted"] == 2
    card = _task_card(client, task)
    vswr = next(check for check in _card(client, _item(card, 1)["serial_id"])["checks"] if check["kind"] == "vswr")
    assert vswr["result"] == "ok"
    passport = client.get(f"/api/production/qc/tasks/{task['id']}/batch-passport").json()
    assert passport["quantity"] == 2 and passport["control"]["line"] == "без проверки — приёмка по ЭТК; КСВН измерен у каждого изделия"
    assert [row["title"] for row in passport["checklist"] if row["kind"] == "vswr"] == numbers
    assert {row["result"] for row in passport["checklist"]} == {"pass"}


IN_WORK = SerialStatus.IN_PROGRESS.value


def _box_qc(client, box, accepted):
    return client.post(f"/api/production/boxes/{box.id}/qc", json={
        "version": 1, "accepted": accepted, "rejected": 0, "defect_character": "", "defect_description": "",
        "instrument_ids": []})


def _legacy_box_accept(box, accepted):
    """Коробка, принятая ОТК до запрета (данные прода): приёмка мимо проверки замера КСВН."""
    from datetime import datetime

    from app.modules.production.quality import InspectBoxCommand, inspect_box

    actor = Actor(id=UUID(int=7), name="ОТК", department="ОТК")
    inspect_box(InspectBoxCommand(box_id=box.id, expected_version=1, accepted=accepted, rejected=0, defect_character="",
                                  defect_description="", instrument_ids=(), actor=actor, now=datetime(2026, 9, 22, 12)),
                app.state.production_uow_factory())


def test_box_acceptance_refuses_a_coax_assembly_without_its_required_measurement_and_accepts_nothing(production_api):  # noqa: F811
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _coax_etk(None, "КБ17", vswr={"mode": "sample", "every": 2}), key="otk-vswr-box-2", quantity=3)
    box = _hand(task, 3)
    numbers = [item["factory_number"] for item in _task_card(client, task)["items"]]
    refused = _box_qc(client, box, 3)
    assert refused.status_code == 409, refused.text
    # Мерить по ЭТК — №1 и №3 (КСВН 1 из 2); №2 вне выборки КСВН следует образцу №1, который не измерен (ревью #1289).
    detail = refused.json()["detail"]
    assert "ЭТК требует замер КСВН" in detail and numbers[0] in detail and numbers[2] in detail
    assert f"{numbers[1]} — образец выборки {numbers[0]}: не измерен" in detail
    assert {client.get(f"/api/production/vswr/tasks/{task['id']}/serials/{position}/passport").json()["product"]["status"]
            for position in (1, 2, 3)} == {IN_WORK}
    analyser = _instrument(client)
    assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=1)).status_code == 200
    assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=3, name="sn3.csv")).status_code == 200
    accepted = _box_qc(client, box, 3)
    assert accepted.status_code == 200, accepted.text
    assert {serial["status"] for serial in accepted.json()["serials"]} == {"Принято ОТК"}
    # Изделие вне выборки КСВН принято коробкой без своего замера — паспорт по выборке партии.
    assert client.get(f"/api/production/vswr/tasks/{task['id']}/serials/2/passport").json()["passport_available"] is True


def test_box_acceptance_of_an_item_outside_the_otk_sample_is_not_held_by_the_vswr_rule(production_api):  # noqa: F811
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _coax_etk({"mode": "sample", "every": 2}, "КБ18"), key="otk-box-out-1", quantity=2)
    box = _hand(task, 2)
    refused = _box_qc(client, box, 2)
    sample, outside = (_item(_task_card(client, task), position)["factory_number"] for position in (1, 2))
    # Мерить — только образец №1; №2 вне выборки ОТК ждёт его годного замера (свидетель, ревью #1289).
    assert refused.status_code == 409 and f"{outside} — образец выборки {sample}: не измерен" in refused.json()["detail"]
    assert client.post("/api/production/vswr", json=_body(task, _instrument(client), GOOD, position=1)).status_code == 200
    accepted = _box_qc(client, box, 2)
    assert accepted.status_code == 200, accepted.text
    assert {serial["status"] for serial in accepted.json()["serials"]} == {"Принято ОТК"}
    harness = _launch(client, _harness(None, index="КБ19"), key="otk-box-harness-1", quantity=1)
    assert _box_qc(client, _hand(harness, 1, minutes=5), 1).status_code == 200   # не коаксиальная сборка — как раньше


def test_a_box_accepted_coax_assembly_gets_no_passport_until_its_required_measurement_passes(production_api):  # noqa: F811
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _coax_etk(None, "КБ12"), key="otk-vswr-box-1", quantity=1)
    box = _hand(task, 1)
    assert _box_qc(client, box, 1).status_code == 409
    _legacy_box_accept(box, 1)
    passport = client.get(f"/api/production/vswr/tasks/{task['id']}/serials/1/passport").json()
    assert passport["passport_available"] is False and passport.get("acceptance") is None
    pdf = client.get(f"/api/production/vswr/tasks/{task['id']}/serials/1/passport.pdf")
    assert pdf.status_code == 409 and "замера КСВН" in pdf.json()["detail"]
    assert _item(_task_card(client, task), 1)["passport_available"] is False
    [kb] = client.get("/api/production/passports/project", params={"project": "591K.3"}).json()["kbs"]
    assert [item["status"] for item in kb["items"]] == ["unmeasured"]
    assert _archive() == []


def _dispose(client, serial_id, act):
    _as({"production": "edit"}, name="Мастер")
    review_version = _card(client, serial_id)["item"]["review_version"]
    response = client.post(f"/api/production/qc/items/{serial_id}/disposition", json={
        "version": review_version, "disposition": "Использовать как есть", "act_reference": act})
    _as(QUALITY)
    return response


def _serial_status(serial_id) -> str:
    from app.modules.production.infrastructure import ProductionSerialRow

    with app.state.production_uow_factory() as uow:
        return uow.session.get(ProductionSerialRow, UUID(str(serial_id))).status


def test_use_as_is_is_refused_for_a_critical_vswr_defect_and_no_passport_is_served(production_api):  # noqa: F811
    """QUALITY-M02 (СТО ФРАК-001-2026, п. 5.3.7): негодный КСВН — дефект 5.8.1, критический: «как есть» нельзя, изделие
    остаётся «Брак»; паспорта до приёмки нет (QUALITY-22)."""
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _coax_etk(None, "КБ13"), key="otk-vswr-as-is-1", quantity=1)
    _hand(task, 1)
    assert client.post("/api/production/vswr", json=_body(task, _instrument(client), BAD, position=1)).status_code == 200
    serial_id = _item(_task_card(client, task), 1)["serial_id"]
    version = _pass_manual_checks(client, serial_id, _caliper(client))
    rejected = _decide(client, serial_id, version, "reject", defect_character="4.8 КСВН вне нормы",
                       defect_description="КСВН выше нормы на 6 ГГц")
    assert rejected.status_code == 200, rejected.text
    assert client.get(f"/api/production/vswr/tasks/{task['id']}/serials/1/passport").json()["passport_available"] is False
    _minor_defect(serial_id)   # даже записанный «малозначительный» не перекрывает негодный замер
    refused = _dispose(client, serial_id, "Акт 03.12-11")
    assert refused.status_code == 409, refused.text   # отказ по состоянию брака (не неверный ввод)
    assert "5.3.7" in refused.json()["detail"] and "5.8.1" in refused.json()["detail"]
    assert _serial_status(serial_id) == "Брак" and _card(client, serial_id)["item"]["disposition"] is None
    assert client.get(f"/api/production/vswr/tasks/{task['id']}/serials/1/passport.pdf").status_code == 409
    assert _archive() == []


def test_use_as_is_for_a_minor_defect_takes_the_item_out_of_defect_at_once(production_api):  # noqa: F811
    """QUALITY-05: «как есть» по малозначительному дефекту — изделие сразу не «Брак» (коробка ещё открыта: второе
    изделие не решено), паспорт — с номером решения о несоответствии; брак без кода СТО — отказ (M02)."""
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _coax_etk(None, "КБ17"), key="otk-vswr-as-is-2", quantity=2)
    _hand(task, 2)
    assert client.post("/api/production/vswr", json=_body(task, _instrument(client), GOOD, position=1)).status_code == 200
    serial_id = _item(_task_card(client, task), 1)["serial_id"]
    version = _pass_manual_checks(client, serial_id, _caliper(client))
    rejected = _decide(client, serial_id, version, "reject", defect_character="Трубка-маркер",
                       defect_description="вмятины от роликов")
    assert rejected.status_code == 200, rejected.text
    number = rejected.json()["defect_number"]
    unclassified = _dispose(client, serial_id, "Акт 03.12-11")
    assert unclassified.status_code == 409 and "без кода и класса СТО" in unclassified.json()["detail"]
    _minor_defect(serial_id)
    disposed = _dispose(client, serial_id, "Акт 03.12-11")
    assert disposed.status_code == 200, disposed.text
    assert _serial_status(serial_id) == "В работе"
    card = _task_card(client, task)
    assert _item(card, 1)["state"] == "accepted" and _item(card, 1)["passport_available"] is True
    passport = client.get(f"/api/production/vswr/tasks/{task['id']}/serials/1/passport").json()
    assert passport["kind"] == "coax" and passport["passport_available"] is True
    assert passport["acceptance"]["concession"]["defect_number"] == number
    text = " ".join(_text(client.get(f"/api/production/vswr/tasks/{task['id']}/serials/1/passport.pdf").content).split())
    # Строка допуска (QUALITY-05, #1288): кто и когда решил, отклонение, № решения, основание.
    assert f"Решение о несоответствии № {number} — «использовать как есть», основание: Акт 03.12-11" in text
    assert "Допущено с отклонением по решению " in text
    assert "требованиям не соответствует" not in text and "подтверждает соответствие" not in text


def test_an_item_outside_the_otk_sample_gets_its_batch_passport_without_its_own_measurement(production_api):  # noqa: F811
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _coax_etk({"mode": "sample", "every": 2}, "КБ14"), key="otk-vswr-out-1", quantity=2)
    _hand(task, 2)
    assert client.post("/api/production/vswr", json=_body(task, _instrument(client), GOOD, position=1)).status_code == 200
    sample = _item(_task_card(client, task), 1)
    decided = _decide(client, sample["serial_id"], _pass_manual_checks(client, sample["serial_id"], _caliper(client)), "accept")
    assert decided.status_code == 200 and decided.json()["accepted_by_sample"] == 1
    card = _task_card(client, task)
    outside = _item(card, 2)
    assert outside["vswr"] is None and outside["accepted_by_sample"] is True and outside["passport_available"] is True
    passport = client.get(f"/api/production/qc/tasks/{task['id']}/batch-passport").json()
    assert passport["quantity"] == 2 and outside["factory_number"] in passport["numbers"]["list"]
    assert client.get(passport["pdf_url"]).status_code == 200
    [kb] = client.get("/api/production/passports/project", params={"project": "591K.3"}).json()["kbs"]
    assert kb["items"] == [] and (kb["batch"]["status"], kb["batch"]["quantity"]) == ("issued", 2)


def test_a_used_as_is_item_of_a_batch_shows_its_nonconformity_number_in_the_batch_passport(production_api):  # noqa: F811
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _harness({"mode": "batch"}, index="КБ15"), key="otk-as-is-batch-1", quantity=2)
    _hand(task, 2)
    tools = (_caliper(client), _multimeter(client))
    sample = _item(_task_card(client, task), 1)
    version = _pass_checks(client, sample["serial_id"], *tools, sample["factory_number"])
    visual = next(check for check in _card(client, sample["serial_id"])["checks"] if check["kind"] == "visual")
    failed = client.post(f"/api/production/qc/items/{sample['serial_id']}/checks/{visual['position']}",
                         json={"version": version, "result": "fail"})
    rejected = _decide(client, sample["serial_id"], failed.json()["version"], "reject",
                       defect_character="4.1 Внешний вид", defect_description="Царапина изоляции")
    assert rejected.status_code == 200, rejected.text
    number = rejected.json()["defect_number"]
    _minor_defect(sample["serial_id"])   # «как есть» — только малозначительный дефект (СТО-001 п. 5.3.7)
    assert _dispose(client, sample["serial_id"], "Акт 03.12-12").status_code == 200
    _accept(client, _item(_task_card(client, task), 2), tools)   # сплошной контроль после брака образца
    passport = client.get(f"/api/production/qc/tasks/{task['id']}/batch-passport").json()
    assert passport["quantity"] == 2
    [row] = [row for row in passport["checklist"] if row["kind"] == "concession"]
    assert row["title"] == sample["factory_number"] and number in row["criterion"] and "Акт 03.12-12" in row["criterion"]
    assert number in _text(client.get(passport["pdf_url"]).content)


def test_a_box_accepted_unmeasured_assembly_of_a_sampled_task_is_left_out_of_the_batch_passport(production_api):  # noqa: F811
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _coax_etk({"mode": "none"}, "КБ16"), key="otk-vswr-none-box-1", quantity=1)
    box = _hand(task, 1)
    assert _box_qc(client, box, 1).status_code == 409
    _legacy_box_accept(box, 1)
    passport = client.get(f"/api/production/qc/tasks/{task['id']}/batch-passport").json()
    assert passport["quantity"] == 0 and len(passport["withheld"]) == 1
    pdf = client.get(f"/api/production/vswr/tasks/{task['id']}/serials/1/passport.pdf")
    assert pdf.status_code == 409 and "замера КСВН" in pdf.json()["detail"]
    assert _item(_task_card(client, task), 1)["passport_available"] is False
