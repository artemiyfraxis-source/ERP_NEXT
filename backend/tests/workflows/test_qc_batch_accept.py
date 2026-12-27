"""ОТК «Принять партию» (владелец 07.12.2026): окно (колонки по чек-листу, негодные — к отсеву, дефекты СТО с 4.13),
приёмка всех сданных кроме отсеянных одной транзакцией, дефекты отсеянных, паспорт на партию принятых."""

import sqlite3
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from alembic import command
from sqlalchemy import create_engine, select

from app.main import app
from app.modules.production.infrastructure import (
    ProductionQcInspectionRow,
    ProductionQcReviewDefectRow,
    ProductionQcReviewRow,
    ProductionSerialRow,
)
from app.modules.production.qc_items import BY_BATCH, TaskQueue, accepted_by_batch, coverable, QcReview, ReviewState
from app.shared.persistence import AuditEventRow
from app.workflows.batch_passport import BY_BATCH_LINE, NO_SAMPLE_CHECK
from tests.evidence_guards import evidence_unlocked
from tests.migrations.seed_any_revision import seed
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_qc_items import COAX, QUALITY, _at, _caliper, _card, _coax_task, _decide, _hand
from tests.workflows.test_qc_plan_api import _coax_card
from tests.production.test_qc_items_migration import _config
from tests.workflows.test_coax_passport_pdf import TEST_SECRET
from tests.workflows.test_coax_vswr_api import BAD, GOOD, NORM, NOW, _as, _body, _hold, _instrument, _launch
from tests.workflows.test_item_passport import _multimeter, _pass_checks
from tests.workflows.test_otk_passport_print import _choose, _jobs, otk  # noqa: F401
from tests.workflows.test_otk_sample import _harness, _task_card
from app.modules.production.infrastructure import ProductionVswrMeasurementRow
from app.modules.production.qc_items import witness_of
from app.shared.public_url import item_passport_path, public_settings
from app.workflows import coax_public_passport as public_api
from app.workflows import qc_batch_accept



def _message(response) -> str:
    """Текст отказа: у 409 «Принять партию» — `detail.message` (с кодом `version` / `rule`), иначе — `detail`."""
    detail = response.json()["detail"]
    return detail["message"] if isinstance(detail, dict) else detail


def _code(response) -> str | None:
    detail = response.json()["detail"]
    return detail.get("code") if isinstance(detail, dict) else None

@pytest.fixture(autouse=True)
def configured(monkeypatch, tmp_path):
    monkeypatch.setenv("ERP_PUBLIC_BASE_URL", "https://erp.example.test")
    monkeypatch.setenv("ERP_PASSPORT_SECRET", TEST_SECRET)
    monkeypatch.setattr(public_api, "PUBLIC_PASSPORT_LIMITS", public_api.PublicPassportLimits(tmp_path / "limits"))


def _window(client, task):
    response = client.get(f"/api/production/qc/tasks/{task['id']}/batch-accept")
    assert response.status_code == 200, response.text
    return response.json()


def _post(client, task, version, sifted=(), **extra):
    return client.post(f"/api/production/qc/tasks/{task['id']}/batch-accept",
                       json={"version": version, "sifted": list(sifted), **extra})


def _sift(item, decision, *defects):
    return {"serial_id": item["serial_id"], "decision": decision, "defects": list(defects)}


def _reviews(serial_id):
    with app.state.production_uow_factory() as uow:
        return [(row.state, row.reason, row.defect_number, row.defect_character, row.defect_description)
                for row in uow.session.scalars(select(ProductionQcReviewRow).where(
                    ProductionQcReviewRow.serial_id == UUID(str(serial_id))).order_by(ProductionQcReviewRow.attempt))]


def _status(serial_id):
    with app.state.production_uow_factory() as uow:
        return uow.session.get(ProductionSerialRow, UUID(str(serial_id))).status


def _audit(event_type):
    with app.state.production_uow_factory() as uow:
        return [(str(row.aggregate_id), row.details) for row in uow.session.scalars(
            select(AuditEventRow).where(AuditEventRow.event_type == event_type))]


def test_a_harness_window_shows_the_handed_items_and_refuses_what_cannot_be_accepted(production_api):  # noqa: F811
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _harness({"mode": "all"}), key="batch-1", quantity=6)
    _hand(task, 5)
    window = _window(client, task)
    assert window["task"]["number"] == task["number"] and window["task"]["version"] == task["version"]
    assert window["not_handed"] == 1 and [item["position"] for item in window["items"]] == [1, 2, 3, 4, 5]
    assert window["columns"] == [{"key": "continuity", "title": "Прозвонка"}]
    assert all(item["values"] == {} and item["blocked"] is None and item["handed_at"] for item in window["items"])
    # ЭТК велит прозвонку каждого жгута, а она не записана — предупреждение по изделию, не запрет.
    assert all(item["missing"] == ["continuity"] for item in window["items"])
    defects = {row["code"]: row for row in window["defects"]}
    # Раздел 4.13 — всегда; решение по умолчанию — из действия СТО; быстрые — частые дефекты жгута.
    assert defects["4.13.1"]["name"] == "Обрыв, КЗ, ошибка таблицы соединений" and defects["4.13.1"]["class"] == "Критический"
    assert (defects["4.13.1"]["decision"], defects["4.13.1"]["quick"]) == ("rework", True)
    assert defects["4.1.1"]["decision"] == "reject"
    assert {code for code, row in defects.items() if row["quick"]} <= {
        "4.13.1", "4.7.8", "4.9.20", "4.13.2", "4.13.3", "4.13.4", "4.3.15", "4.6.1", "4.9.19"}
    assert "прозвонка" in window["control_text"]

    # Прозвонка изделия 2 «не годно» — его нельзя принять, только отсеять; подсказка — 4.13.1 с тем, что записано.
    second = window["items"][1]
    continuity = next(check for check in _card(client, second["serial_id"])["checks"] if check["kind"] == "continuity")
    failed = client.post(f"/api/production/qc/items/{second['serial_id']}/checks/{continuity['position']}",
                         json={"version": 0, "result": "fail", "value": "КЗ Х1:3–Х1:4"})
    assert failed.status_code == 200, failed.text
    window = _window(client, task)
    second = window["items"][1]
    assert second["values"] == {"continuity": {"text": "КЗ Х1:3–Х1:4", "bad": True}}
    assert "не годно" in second["blocked"] and second["missing"] == []
    assert second["suggest"] == {"code": "4.13.1", "location": "КЗ Х1:3–Х1:4"}
    version = window["task"]["version"]

    refused = _post(client, task, version)
    # Негодное не отсеяно — отказ по состоянию изделий: 409, как и отказ по КСВН этого же POST (ревью #1289).
    assert refused.status_code == 409 and second["number"] in _message(refused), refused.text
    assert _code(refused) == "rule"   # отказ по правилу: окно не устарело, отсев остаётся
    stale = _post(client, task, version + 1)
    assert stale.status_code == 409 and _code(stale) == "version"
    changed = _post(client, task, version, [_sift(second, "rework", {"code": "4.13.1", "location": "КЗ"})],
                    items=[item["serial_id"] for item in window["items"][:4]])
    assert changed.status_code == 409 and "обновите окно" in _message(changed)
    serials = client.get(f"/api/production/tasks/{task['id']}/serials").json()["serials"]
    idle = {"serial_id": serials[5]["id"]}
    for sifted, text in (
        ([_sift(second, "rework", {"code": "4.13.1", "location": "КЗ"}), _sift(idle, "reject", {"code": "4.13.1", "location": "x"})],
         "не в очереди"),
        ([_sift(second, "rework", {"code": "9.9.9", "location": "КЗ"})], "нет в СТО"),
        ([_sift(second, "rework", {"code": "4.13.1", "location": "   "})], "где и что"),
        ([_sift(second, "rework", {"code": None, "name": "", "location": "КЗ"})], "укажите дефект"),
        ([_sift(second, "rework")], "от 1 до 10"),
        ([_sift(second, "accept", {"code": "4.13.1", "location": "КЗ"})], "«На доработку» или «Брак»"),
        ([_sift(second, "rework", {"code": "4.13.1", "location": "x" * 501})], "500"),
    ):
        response = _post(client, task, version, sifted)
        assert response.status_code == 422 and text in _message(response), (text, response.text)
    # Ничего не записано: все пять ждут ОТК.
    assert all(item["blocked"] is None or item["position"] == 2 for item in _window(client, task)["items"])
    assert len(_window(client, task)["items"]) == 5


def test_accepting_the_batch_sifts_rework_and_reject_with_their_defects_and_prints_one_passport(otk):  # noqa: F811
    client, sessions, warehouse = otk
    _choose(warehouse)
    _as(QUALITY)
    task = _launch(client, _harness({"mode": "all"}), key="batch-2", quantity=6)
    _hand(task, 6)
    # Изделие 1 принято по одному, как раньше: паспорт изделия на принтер, в паспорт партии оно не входит.
    tools = (_caliper(client), _multimeter(client))
    window = _window(client, task)
    first = window["items"][0]
    version = _pass_checks(client, first["serial_id"], *tools, first["number"])
    single = _decide(client, first["serial_id"], version, "accept")
    assert single.status_code == 200 and single.json()["passport"] == "printed", single.text
    printed = len(_jobs(sessions))

    window = _window(client, task)
    items = window["items"]
    assert [item["position"] for item in items] == [2, 3, 4, 5, 6]
    second, third = items[0], items[1]
    response = _post(client, task, window["task"]["version"], [
        _sift(second, "rework", {"code": "4.13.1", "location": "КЗ между Х1:3 и Х1:5"},
              {"code": "4.13.2", "location": "Х2:2 — 3 Ом"}),
        _sift(third, "reject", {"code": "4.1.1", "location": "короче на 12 мм"},
              {"code": None, "name": "Нет комплектности", "location": "нет заглушки"}),
    ], items=[item["serial_id"] for item in items])
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["accepted"], body["rework"], body["rejected"]) == (3, 1, 1)
    assert len(body["defect_numbers"]) == 1 and body["defect_numbers"][0].startswith("Б-")
    assert body["passport"] == "printed" and len(_jobs(sessions)) == printed + 1

    [(state, reason, number, _character, _description)] = _reviews(second["serial_id"])
    assert (state, number) == ("rework", None)
    assert reason.startswith("4.13.1 Обрыв, КЗ, ошибка таблицы соединений: КЗ между Х1:3 и Х1:5; 4.13.2 ")
    assert _status(second["serial_id"]) == "На доработке"
    [(state, _reason, number, character, description)] = _reviews(third["serial_id"])
    assert (state, number) == ("rejected", body["defect_numbers"][0])
    assert character.startswith("4.1.1 ") and description == "короче на 12 мм; нет заглушки"
    assert _status(third["serial_id"]) == "Брак"
    for item in items[2:]:
        [(state, reason, *_rest)] = _reviews(item["serial_id"])
        assert state == "accepted" and reason == f"{BY_BATCH}, отсеяно 2 из 5"
    with app.state.production_uow_factory() as uow:
        rows = {}
        for row in uow.session.scalars(select(ProductionQcReviewDefectRow).order_by(ProductionQcReviewDefectRow.position)):
            rows.setdefault(row.review_id, []).append((row.position, row.code, row.defect_class, row.location))
        reviews = {row.serial_id: row.id for row in uow.session.scalars(select(ProductionQcReviewRow))}
    assert rows[reviews[UUID(second["serial_id"])]] == [(1, "4.13.1", "Критический", "КЗ между Х1:3 и Х1:5"),
                                                        (2, "4.13.2", "Критический", "Х2:2 — 3 Ом")]
    assert rows[reviews[UUID(third["serial_id"])]] == [(1, "4.1.1", "Критический", "короче на 12 мм"),
                                                       (2, None, None, "нет заглушки")]
    assert len(rows) == 2
    accepted = _audit("production.qc_item_accepted_by_batch")
    assert sorted(serial for serial, _details in accepted) == sorted(item["serial_id"] for item in items[2:])
    sifted = [details for _serial, details in _audit("production.qc_item_decided") if details.get("batch")]
    assert sorted(details["decision"] for details in sifted) == ["reject", "rework"]
    # Доработка — монтажнику в «Мои задания» с текстом дефекта.
    final = next(op for op in client.get(f"/api/production/tasks?task={task['id']}").json()["tasks"][0]["operations"]
                 if op["final"])
    _as({"myops": "edit"}, name="Оператор")
    rework = client.get(f"/api/production/qc/rework?task_id={task['id']}&operation_id={final['id']}").json()["items"]
    _as(QUALITY)
    assert [item["serial_id"] for item in rework] == [second["serial_id"]] and "КЗ между Х1:3" in rework[0]["reason"]

    # Паспорт на партию — только принятые партией (3 шт.), строка контроля — «приёмка партией ОТК».
    passport = client.get(f"/api/production/qc/tasks/{task['id']}/batch-passport")
    assert passport.status_code == 200, passport.text
    passport = passport.json()
    assert passport["quantity"] == 3 and passport["control"]["line"] == BY_BATCH_LINE
    assert first["number"] not in passport["numbers"]["list"]
    assert set(passport["numbers"]["list"]) == {item["number"] for item in items[2:]}
    card = _task_card(client, task)
    assert card["batch_passport"]["quantity"] == 3
    # Сданное и не решённое кончилось — принимать нечего.
    window = _window(client, task)
    assert window["items"] == [] and window["not_handed"] == 0
    nothing = _post(client, task, window["task"]["version"])
    assert nothing.status_code == 422 and "нечего" in _message(nothing)
    # Уже принятое или ушедшее на доработку отсеять нельзя — его нет в очереди ОТК.
    for item in (items[2], second):
        again = _post(client, task, window["task"]["version"],
                      [_sift(item, "reject", {"code": "4.13.1", "location": "КЗ"})])
        assert again.status_code == 422 and "не в очереди" in _message(again), again.text


def test_a_fully_accepted_batch_finalizes_its_box(production_api):  # noqa: F811
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _harness({"mode": "all"}), key="batch-3", quantity=3)
    box = _hand(task, 3)
    window = _window(client, task)
    seen = [item["serial_id"] for item in window["items"]]
    response = _post(client, task, window["task"]["version"], items=seen)
    assert response.status_code == 200 and response.json()["accepted"] == 3, response.text
    # Прозвонку каждого ЭТК требует, записей нет: принято (владелец 07.12.2026), счёт без замера — в ответе и журнале.
    assert response.json()["unmeasured"] == 3
    assert {tuple(details["unmeasured"]) for _, details in _audit("production.qc_item_accepted_by_batch")} == {("continuity",)}
    # Повтор того же запроса (двойной клик, повтор сети) ничего не принимает второй раз.
    for again in (_post(client, task, window["task"]["version"], items=seen), _post(client, task, window["task"]["version"])):
        assert again.status_code in (409, 422), again.text
    assert len(_audit("production.qc_item_accepted_by_batch")) == 3
    assert all(len(_reviews(serial_id)) == 1 for serial_id in seen)
    with app.state.production_uow_factory() as uow:
        inspection = uow.session.scalar(select(ProductionQcInspectionRow).where(ProductionQcInspectionRow.box_id == box.id))
        assert (inspection.accepted, inspection.rejected) == (3, 0)
    assert {_status(item["serial_id"]) for item in window["items"]} == {"Принято ОТК"}


def test_a_coax_batch_needs_failed_vswr_sifted_and_refuses_an_item_without_the_vswr_the_etk_requires(otk):  # noqa: F811
    """QUALITY-06 (координатор 08.12.2026 по решению владельца 03.12.2026): ЭТК меряет каждое — изделие без годного
    замера партией не принимается: 409, ничего не принято, паспорта нет; после замера — принимается, КСВН у обоих."""
    client, sessions, warehouse = otk
    _choose(warehouse)
    task = _coax_task(client, "batch-4", quantity=3)
    _hand(task, 3)
    analyser = _instrument(client)
    assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=1)).status_code == 200
    assert client.post("/api/production/vswr", json=_body(task, analyser, BAD, position=2, name="sn2.csv")).status_code == 200
    window = _window(client, task)
    assert window["columns"] == [{"key": "vswr", "title": "КСВН"}]
    first, second, third = window["items"]
    assert first["values"] == {"vswr": {"text": "1,30", "bad": False}} and first["blocked"] is None
    assert second["values"] == {"vswr": {"text": "1,42", "bad": True}}
    assert second["blocked"] == "последний замер КСВН негоден"
    assert second["suggest"] == {"code": "5.8.1", "location": "1,42 при 1 800 МГц > 1,35"}
    assert [item["suggestions"] for item in window["items"]] == [[], [{"name": "КСВН вне нормы", **second["suggest"]}], []]
    assert third["values"] == {} and third["blocked"] is None
    # ЭТК меряет каждое: у третьего замера нет — предупреждение; у замеренного и у отсеянного — нет.
    assert (first["missing"], second["missing"], third["missing"]) == ([], [], ["vswr"])
    defects = {row["code"]: row for row in window["defects"]}
    assert defects["5.8.1"]["quick"] and "4.13.1" in defects and window["control_text"].startswith("КСВН ≤ 1,35")
    # Обход 21.12 Q8: виды проверки «Контроля ОТК по ЭТК» — те же, что в чек-листе карточки изделия.
    titles = [qc_batch_accept.KIND_NAMES[check["kind"]].lower() for check in _card(client, first["serial_id"])["checks"] if check["kind"] != "vswr"]
    assert titles and window["control_text"].endswith(" · " + ", ".join(dict.fromkeys(titles)))
    assert "МГц — у каждого изделия · " in window["control_text"]   # не «каждое» — по-русски, у кого
    # «Принять можно» окна — та же проверка, что у приёмки: третье без замера — запрет с его номером.
    assert (first["vswr_gap"], second["vswr_gap"], third["vswr_gap"]) == (None, None, "нет годного замера КСВН")
    assert window["accept_refusal"] and third["number"] in window["accept_refusal"]
    refused = _post(client, task, window["task"]["version"])
    assert refused.status_code == 409 and "КСВН негоден" in _message(refused)
    sift = [_sift(second, "reject", {"code": "5.8.1", "location": second["suggest"]["location"]})]

    refused = _post(client, task, window["task"]["version"], sift)
    assert refused.status_code == 409, refused.text
    detail = _message(refused)
    assert detail == window["accept_refusal"]
    assert f"нет годного замера КСВН у 1 шт.: {third['number']}" in detail and "снимите" in detail
    # Ничего не записано: ни приёмки, ни отсева, ни паспорта на партию; PDF третьего — 409.
    assert [_reviews(item["serial_id"]) for item in window["items"]] == [[], [], []]
    assert _audit("production.qc_item_accepted_by_batch") == [] and _audit("production.qc_item_decided") == []
    assert client.get(f"/api/production/qc/tasks/{task['id']}/batch-passport").status_code == 404   # партией не принято
    assert client.get(f"/api/production/vswr/tasks/{task['id']}/serials/3/passport.pdf").status_code == 409

    assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=3, name="sn3.csv")).status_code == 200
    window = _window(client, task)
    assert window["accept_refusal"] is None and [item["vswr_gap"] for item in window["items"]] == [None, None, None]
    response = _post(client, task, window["task"]["version"], sift)
    assert response.status_code == 200, response.text
    assert (response.json()["accepted"], response.json()["rejected"], response.json()["unmeasured"]) == (2, 1, 0)
    with app.state.production_uow_factory() as uow:
        rows = {row.serial_id: row for row in uow.session.scalars(select(ProductionQcReviewRow))}
        for item in (first, third):
            vswr = next(check for check in rows[UUID(item["serial_id"])].checks if check.kind == "vswr")
            assert vswr.vswr_measurement_id is not None and vswr.result == "ok"
    passport = client.get(f"/api/production/qc/tasks/{task['id']}/batch-passport").json()
    assert passport["quantity"] == 2 and not {first["number"], third["number"]} & set(passport["withheld"])
    assert set(passport["numbers"]["list"]) == {first["number"], third["number"]}
    assert [row["title"] for row in passport["checklist"] if row["kind"] == "vswr"] == [first["number"], third["number"]]
    assert _card(client, third["serial_id"])["item"]["vswr_missing"] is False
    # Обход 26.12: окно изделия узнаёт «принято партией, не измерялось» по этим словам строки, а КСВН берёт из замера.
    accepted = _card(client, third["serial_id"])
    assert {(check["value"], check["result"], check["required"]) for check in accepted["checks"] if check["kind"] not in ("vswr", "passport")} == {
        ("партией", None, False)}
    assert (accepted["measurements"][0]["max_vswr"], accepted["measurements"][0]["verdict"]) == (1.3, "pass")
    # Паспорт изделия, принятого партией, — паспорт на партию (и PDF, и электронный паспорт по QR).
    own = client.get(f"/api/production/vswr/tasks/{task['id']}/serials/3/passport")
    assert own.status_code == 200 and own.json()["kind"] == "batch" and own.json()["item"]["in_batch"] is True
    pdf = client.get(f"/api/production/vswr/tasks/{task['id']}/serials/3/passport.pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF"), pdf.text[:200]
    page = client.get(item_passport_path(third["number"], public_settings()))
    assert page.status_code == 200 and passport["number"] in page.text
    public_pdf = client.get(item_passport_path(third["number"], public_settings(), pdf=True))
    assert public_pdf.status_code == 200 and public_pdf.content.startswith(b"%PDF")


def test_any_otk_mode_accepts_the_batch_and_a_batch_accepted_sample_covers_nobody(otk):  # noqa: F811
    client, sessions, warehouse = otk
    _choose(warehouse)
    _as(QUALITY)
    task = _launch(client, _harness({"mode": "sample", "every": 3}), key="batch-5", quantity=3)
    _hand(task, 3)
    window = _window(client, task)
    assert "ОТК выборочно 1 из 3" in window["control_text"]
    response = _post(client, task, window["task"]["version"])
    assert response.status_code == 200 and response.json()["accepted"] == 3, response.text
    # Задание решено целиком — паспорт на партию на принтер один раз. КСВН жгута ЭТК не требует — паспорт выдаётся;
    # образец ОТК принят партией без своей проверки, поэтому «выборочный … ГОСТ Р ИСО 2859-1» не пишется (QUALITY-M01).
    assert response.json()["passport"] == "printed"
    passport = client.get(f"/api/production/qc/tasks/{task['id']}/batch-passport").json()
    assert passport["quantity"] == 3 and passport["refused"] is None
    assert passport["control"]["line"] == NO_SAMPLE_CHECK and "КСВН" not in passport["control"]["line"]
    sample = QcReview(id=uuid4(), serial_id=uuid4(), attempt=1, state=ReviewState.ACCEPTED, version=2, etk_revision=None,
                      opened_at=NOW, checks=(), reason=f"{BY_BATCH}, отсеяно 1 из 3")
    assert accepted_by_batch(sample)
    from app.modules.production.qc_items import NOT_ESCALATED
    from app.modules.production.traceability import SerialStatus, SerialUnit

    def unit(serial_id, position):
        return SerialUnit(id=serial_id, task_id=uuid4(), position=position, serial_number=f"S{position}",
                          status=SerialStatus.IN_PROGRESS)

    one, two = unit(sample.serial_id, 1), unit(uuid4(), 2)
    queue = TaskQueue(capacity=2, reviewed=(one,), waiting=(two,), latest={one.id: sample})
    assert coverable("batch", None, queue, [one, two], NOT_ESCALATED) == []


def test_the_defects_table_guards_its_rows_and_the_downgrade_keeps_them(tmp_path, monkeypatch):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "qc-defects.db"
    config = _config(path)
    command.upgrade(config, "0246_archive_factory_numbers")
    engine = create_engine(f"sqlite+pysqlite:///{path.as_posix()}")
    try:
        seed(engine, rows=2)
    finally:
        engine.dispose()
    command.upgrade(config, "0247_qc_review_defects")
    insert = ("INSERT INTO production_qc_review_defects (id, review_id, position, code, name, defect_class, location) "
              "VALUES (?, ?, ?, ?, ?, ?, ?)")
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA foreign_keys=ON")
        serial = db.execute("SELECT id FROM production_serials LIMIT 1").fetchone()[0]
        review = uuid4().hex
        db.execute("INSERT INTO production_qc_reviews (id, serial_id, attempt, state, version, opened_at) "
                   "VALUES (?, ?, 77, 'open', 1, '2026-12-07 10:00:00')", (review, serial))
        db.execute(insert, (uuid4().hex, review, 1, "4.13.1", "Обрыв", "Критический", "КЗ Х1:3"))
        for bad in ((review, 1, None, "Другое", None, "x"),          # повтор позиции
                    (review, 0, None, "Другое", None, "x"),          # позиция с 1
                    (review, 2, None, "  ", None, "x"),              # без названия
                    (review, 3, None, "Другое", None, " "),          # без места
                    (review, 4, " ", "Другое", None, "x"),           # пустой код
                    (uuid4().hex, 5, None, "Другое", None, "x")):    # чужая попытка
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(insert, (uuid4().hex, *bad))
        db.commit()
    with pytest.raises(RuntimeError, match="откат потерял бы"):
        command.downgrade(config, "0246_archive_factory_numbers")
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("DELETE FROM production_qc_reviews WHERE id = ?", (review,))   # ON DELETE CASCADE
        assert db.execute("SELECT count(*) FROM production_qc_review_defects").fetchone()[0] == 0
        db.commit()
    command.downgrade(config, "0246_archive_factory_numbers")
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT name FROM sqlite_master WHERE name = 'production_qc_review_defects'").fetchall() == []
    command.upgrade(config, "0247_qc_review_defects")


def _border(task, position):
    with app.state.production_uow_factory() as uow:
        serial = uow.serials.by_position(UUID(task["id"]), position)
        row = uow.session.scalar(select(ProductionVswrMeasurementRow).where(
            ProductionVswrMeasurementRow.serial_id == serial.id))
        with evidence_unlocked(uow.session, "production_vswr_measurements"):
            row.verdict, row.verdict_manual, row.verdict_reason = "border", True, "старый замер «на границе» (до 04.12.2026)"
        uow.session.commit()


def test_a_borderline_or_held_measurement_must_be_sifted_and_is_never_cleared(production_api, monkeypatch):  # noqa: F811
    client, _ = production_api
    task = _coax_task(client, "batch-6", quantity=3)
    _hand(task, 3)
    analyser = _instrument(client)
    assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=1)).status_code == 200
    _hold(task, 1)   # «годно» через переход без подтверждённых данных — ждёт контролёра (#1151)
    assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=2, name="sn2.csv")).status_code == 200
    _border(task, 2)
    assert client.post("/api/production/vswr", json=_body(task, analyser, BAD, position=3, name="sn3.csv")).status_code == 200
    # Кода подсказки нет в списке дефектов окна — подсказка без кода, место остаётся.
    real = qc_batch_accept.defect_catalogue
    monkeypatch.setattr(qc_batch_accept, "defect_catalogue",
                        lambda plan: [row for row in real(plan) if row["code"] != "5.8.1"])
    window = _window(client, task)
    held, border, failed = window["items"]
    assert (held["blocked"], held["suggest"]) == ("замер КСВН ждёт подтверждения ОТК", None)
    assert (border["blocked"], border["suggest"]) == ("КСВН: старый замер «на границе» (до 04.12.2026) — нужен новый замер", None)
    assert failed["suggest"] == {"code": None, "location": "1,42 при 1 800 МГц > 1,35"}
    refused = _post(client, task, window["task"]["version"],
                    [_sift(failed, "reject", {"code": None, "name": "КСВН", "location": "1,42"})])
    assert refused.status_code == 409, refused.text   # отказ по состоянию изделий, как и по КСВН (не неверный ввод)
    assert "ждёт подтверждения" in _message(refused) and "на границе" in _message(refused)
    # Принятое партией: замер своей попытки не годен / на границе / ждёт — паспорт не выдаётся; замера нет — тоже
    # (QUALITY-06: исключение 07.12 снято), годный — выдаётся.
    with app.state.production_uow_factory() as uow:
        measurements = list(uow.vswr.list_for_task(UUID(task["id"])))
    assert {measurement.outcome.value for measurement in measurements} == {"held", "border", "fail"}
    none = (None, False, False)
    for measurement in measurements:
        own = witness_of(1, "№ 1", 1, (measurement.outcome.value, False, False), lambda _position: ("", none))
        assert own is not None and own.own and not own.passes
        # Свой замер решает всегда — годный образец группы его не перекрывает.
        assert not witness_of(2, "№ 2", 1, (measurement.outcome.value, False, False), lambda _position: ("№ 1", ("pass", False, False))).passes
    assert not witness_of(1, "№ 1", 1, none, lambda _position: ("", none)).passes
    assert witness_of(1, "№ 1", None, none, lambda _position: ("", none)) is None   # КСВН не требуется


def test_a_reworked_item_is_judged_by_its_own_attempt_not_by_the_old_failed_measurement(otk):  # noqa: F811
    client, sessions, warehouse = otk
    task = _coax_task(client, "batch-7", quantity=1)
    _hand(task, 1)
    analyser = _instrument(client)
    assert client.post("/api/production/vswr", json=_body(task, analyser, BAD, position=1)).status_code == 200
    [item] = _window(client, task)["items"]
    assert item["blocked"] == "последний замер КСВН негоден"
    reworked = _decide(client, item["serial_id"], 0, "rework", reason="перепаять разъём")
    assert reworked.status_code == 200, reworked.text
    _at(1)
    _as({"myops": "edit", "production": "edit"}, name="Мастер")
    assert client.post(f"/api/production/my/serials/{item['serial_id']}/rework-done").status_code == 200
    _as(QUALITY)
    # Попытка 2 без нового замера: старый негодный замер не в счёт — изделие без замера: отсевать нечего, но и принять
    # нельзя (QUALITY-06), пока его не перемерят годно.
    window = _window(client, task)
    [item] = window["items"]
    assert (item["values"], item["blocked"], item["suggest"]) == ({}, None, None)
    assert item["vswr_gap"] == "нужен новый замер после доработки"   # мерили до доработки — нужен свой новый
    refused = _post(client, task, window["task"]["version"], items=[item["serial_id"]])
    assert refused.status_code == 409 and item["number"] in _message(refused), refused.text
    _at(2)   # перемер — после «Сдать после доработки»
    assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=1, name="sn1b.csv")).status_code == 200
    window = _window(client, task)
    assert window["accept_refusal"] is None
    response = _post(client, task, window["task"]["version"], items=[item["serial_id"]])
    assert response.status_code == 200 and response.json()["accepted"] == 1, response.text
    assert _reviews(item["serial_id"])[-1][0] == "accepted"
    assert _card(client, item["serial_id"])["item"]["vswr_missing"] is False


@pytest.mark.parametrize("control, expected", [
    ({"mode": "sample", "every": 3}, [["continuity"], [], []]),   # прозвонку ОТК делает только у образца
    ({"mode": "batch"}, [["continuity"], [], []]),                # 1 шт. на партию — первое изделие
    ({"mode": "none"}, [[], [], []]),                             # без проверки — прозвонку ОТК не требует ни у кого
])
def test_a_harness_warns_about_continuity_only_for_items_otk_checks_itself(production_api, control, expected):  # noqa: F811
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _harness(control, index=f"КБ{3 + len(str(control))}"), key=f"batch-h-{control['mode']}", quantity=3)
    _hand(task, 3)
    window = _window(client, task)
    assert [item["missing"] for item in window["items"]] == expected
    response = _post(client, task, window["task"]["version"], items=[item["serial_id"] for item in window["items"]])
    assert response.status_code == 200 and response.json()["unmeasured"] == sum(1 for row in expected if row), response.text
    journal = {serial_id: details["unmeasured"] for serial_id, details in _audit("production.qc_item_accepted_by_batch")}
    assert [journal[item["serial_id"]] for item in window["items"]] == expected


@pytest.mark.parametrize("otk_control, expected", [
    ({"mode": "none"}, [False, True, True]),              # без проверки ОТК — ЭТК всё равно требует КСВН каждого
    ({"mode": "sample", "every": 2}, [False, False, True]),  # выборка 1 из 2 — меряются образцы (1-е и 3-е)
    ({"mode": "batch"}, [False, False, False]),           # 1 шт. на партию — меряется первое
])
def test_a_coax_batch_refuses_missing_vswr_by_the_etk_rule_whatever_the_otk_mode(otk, otk_control, expected):  # noqa: F811
    """«нет замера» КСВН — по правилу ЭТК (`etk_builder.vswr_required`), тому же, что держит паспорт (`vswr_missing`
    карточки изделия), а не по обязательности строки чек-листа: при «без проверки» замер требуется у каждого. Без него
    партия не принимается (QUALITY-06, 409); изделие вне выборки покрыто померенным и принимаемым образцом (M01)."""
    client, sessions, warehouse = otk
    _as(QUALITY)
    card = _coax_card(norm=NORM, config={"coax": {**COAX["coax"], "vswrControl": {"mode": "all"}}, "otkControl": otk_control},
                      index=f"КБ{20 + len(str(otk_control))}")
    task = _launch(client, card, key=f"batch-c-{otk_control['mode']}", quantity=3)
    _hand(task, 3)
    analyser = _instrument(client)
    assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=1)).status_code == 200
    window = _window(client, task)
    vswr_missing = [("vswr" in item["missing"]) for item in window["items"]]
    assert vswr_missing == [_card(client, item["serial_id"])["item"]["vswr_missing"] for item in window["items"]]
    assert vswr_missing == expected
    assert {"key": "vswr", "title": "КСВН"} in window["columns"]
    assert [item["vswr_gap"] for item in window["items"]] == ["нет годного замера КСВН" if gap else None for gap in expected]
    response = _post(client, task, window["task"]["version"], items=[item["serial_id"] for item in window["items"]])
    if any(expected):
        assert response.status_code == 409 and _message(response) == window["accept_refusal"], response.text
        assert _audit("production.qc_item_accepted_by_batch") == []
    else:
        assert response.status_code == 200 and response.json()["accepted"] == 3, response.text
        assert window["accept_refusal"] is None and response.json()["unmeasured"] == 0


def test_a_sampled_batch_is_accepted_only_behind_a_measured_and_accepted_sample(otk):  # noqa: F811
    """QUALITY-M01: «Контроль ОТК 1 шт. на партию» — изделия 2 и 3 идут за образцом 1. Образец не померен — запрет с
    его номером; померен негодно — его группа не покрыта, отсев образца этого не меняет; перемерен годно — партия
    принимается, паспорт на 3 (решает замер образца, ревью #1289)."""
    client, sessions, warehouse = otk
    _choose(warehouse)
    _as(QUALITY)
    card = _coax_card(norm=NORM, config={"coax": {**COAX["coax"], "vswrControl": {"mode": "all"}},
                                         "otkControl": {"mode": "batch"}}, index="КБ31")
    task = _launch(client, card, key="batch-m01", quantity=3)
    _hand(task, 3)
    window = _window(client, task)
    first, second, third = window["items"]
    sample_gap = f"образец выборки {first['number']}: не измерен"
    assert [item["vswr_gap"] for item in window["items"]] == ["нет годного замера КСВН", sample_gap, sample_gap]
    assert [item["vswr_witness"] for item in window["items"]] == [
        {"position": 1, "number": first["number"], "own": True, "outcome": None, "incomplete": False, "other_attempt": False, "passes": False},
        {"position": 1, "number": first["number"], "own": False, "outcome": None, "incomplete": False, "other_attempt": False, "passes": False},
        {"position": 1, "number": first["number"], "own": False, "outcome": None, "incomplete": False, "other_attempt": False, "passes": False}]
    refused = _post(client, task, window["task"]["version"])
    assert refused.status_code == 409, refused.text
    assert f"{sample_gap} (за ним {second['number']}, {third['number']})" in _message(refused)
    assert _message(refused) == window["accept_refusal"]

    analyser = _instrument(client)
    assert client.post("/api/production/vswr", json=_body(task, analyser, BAD, position=1)).status_code == 200
    window = _window(client, task)
    # Образец измерен негодно: он сам отсеивается (`blocked`); задание на сплошном контроле — 2 и 3 мерятся сами
    # (свидетель — само изделие): с отсеянным образцом партия не принимается, ничего не записано.
    assert [item["vswr_witness"]["passes"] for item in window["items"]] == [False, False, False]
    assert [item["vswr_witness"]["own"] for item in window["items"]] == [True, True, True]
    rework = _sift(window["items"][0], "rework", {"code": None, "name": "Перепаять разъём", "location": "конец А"})
    refused = _post(client, task, window["task"]["version"], [rework])
    assert refused.status_code == 409 and second["number"] in _message(refused), refused.text
    assert _audit("production.qc_item_decided") == []

    assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=1, name="sn1-again.csv")).status_code == 200
    window = _window(client, task)
    assert window["accept_refusal"] is None and all(item["vswr_witness"]["passes"] for item in window["items"])
    response = _post(client, task, window["task"]["version"])
    assert response.status_code == 200 and response.json()["accepted"] == 3, response.text
    assert client.get(f"/api/production/qc/tasks/{task['id']}/batch-passport").json()["quantity"] == 3


def test_a_coax_batch_the_etk_does_not_measure_is_accepted_without_vswr(otk):  # noqa: F811
    """708К.: «Контроль КСВН: не проверять» — КСВН не требуется: коробка такого задания принимается ОТК без замеров, как
    раньше (`box_vswr_guard` → `witness_of` молчит); свидетеля КСВН у изделий нет."""
    from app.workflows.otk_sample import OtkState, vswr_rule
    from tests.workflows.test_otk_sample import _box_qc

    client, sessions, warehouse = otk
    _as(QUALITY)
    card = _coax_card(norm=NORM, config={"coax": {**COAX["coax"], "vswrControl": {
        "mode": "none", "reason": "нет переходников FAKRA к ВАЦ"}}}, index="КБ32")
    task = _launch(client, card, key="batch-novswr", quantity=2)
    box = _hand(task, 2)
    response = _box_qc(client, box, 2)
    assert response.status_code == 200, response.text
    assert {_status(serial["serial_id"]) for serial in client.get(f"/api/production/qc/tasks/{task['id']}").json()["items"]} == {"Принято ОТК"}
    witness = vswr_rule({"mode": "none"}, OtkState({"mode": "all", "every": None})).witness
    assert witness(SimpleNamespace(position=1)) is None
    assert vswr_rule(None, OtkState({"mode": "all"})).witness(SimpleNamespace(position=1)) is None


def test_sifting_an_unmeasured_vswr_sample_keeps_its_group_refused_in_the_window_and_on_post(production_api):  # noqa: F811
    """Ревью #1554, п. 3: окно берёт запрет КСВН у сервера (`items[].vswr_gap`), а отсев образца покрытие его группы не
    снимает ни там, ни там — окно не разрешает того, на что POST ответит 409."""
    from tests.workflows.test_otk_sample import _coax_etk

    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _coax_etk({"mode": "batch"}, "КБ53"), key="sample-sifted", quantity=3)
    _hand(task, 3)
    window = _window(client, task)
    sample, *covered = window["items"]
    assert all(item["vswr_gap"] for item in window["items"])
    response = _post(client, task, window["task"]["version"],
                     [_sift(sample, "rework", {"code": None, "name": "Перепаять разъём", "location": "конец А"})],
                     items=[item["serial_id"] for item in window["items"]])
    # Отсеян образец — у остальных запрет остаётся тем же, что окно показало у них заранее.
    assert response.status_code == 409 and _code(response) == "rule", response.text
    assert all(item["number"] in _message(response) for item in covered)


def test_a_failed_size_is_offered_with_its_value_and_goes_with_the_batch(otk):  # noqa: F811
    """Проверка #1716: «Размеры — не годно» — дефект уже предложен (кода СТО в плане нет — под именем проверки), отсев с
    ним сервер принимает как есть."""
    client, _sessions, _warehouse = otk
    task = _coax_task(client, "batch-size", quantity=1)
    _hand(task, 1)
    [item] = _window(client, task)["items"]
    size = next(check for check in _card(client, item["serial_id"])["checks"] if check["kind"] == "dimensions")
    failed = client.post(f"/api/production/qc/items/{item['serial_id']}/checks/{size['position']}",
                         json={"version": 0, "result": "fail", "value": "510"})
    assert failed.status_code == 200, failed.text
    window = _window(client, task)
    [item] = window["items"]
    assert item["blocked"] == f"«{size['title']}» — не годно" and item["suggest"] is None
    [offered] = item["suggestions"]
    assert offered["name"] == f"{size['title']} — не годно" and offered["location"].startswith("510 мм; требование: ")
    assert offered["code"] is None or offered["code"] in {row["code"] for row in window["defects"]}
    sift = {"code": offered["code"], "location": offered["location"], **({} if offered["code"] else {"name": offered["name"]})}
    done = _post(client, task, window["task"]["version"], [_sift(item, "rework", sift)])
    assert done.status_code == 200 and done.json()["rework"] == 1, done.text
    # Отсеянное ушло монтажнику с этим самым дефектом.
    assert offered["location"] in _card(client, item["serial_id"])["item"]["reason"]
