"""Паспорта ОТК на принтер ПК ОТК через ERP (владелец 02.12.2026, 0229): годный замер → приёмка по замеру и одно
задание печати; на границе / не годен — ничего; перепечатка — новое задание; строка «Затухание» чек-листа."""

import io
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from pypdf import PdfReader
from sqlalchemy import select

from app.main import app
from app.modules.production.qc_items import AUTOMATIC_ACCEPTANCE, AUTOMATIC_INSPECTOR
from app.modules.production.vswr import VSWR_PASSED_TOPIC, LossVerdict, VswrVerdict, publish_passed
from app.modules.warehouse import document_print
from app.modules.warehouse.devices import PrinterRow
from app.modules.warehouse.document_print import DocumentPrintJobRow
from app.modules.warehouse.infrastructure import SqlAlchemyWarehouseUnitOfWork
from app.modules.warehouse.scan_agents import ScanAgentRow
from app.shared.identity import Actor
from app.shared.persistence import AuditEventRow, OutboxMessageRow
from app.workflows.otk_passport_print import dispatch_next_vswr_passed, merge_passports
from app.workflows.qc_items_api import _loss_result
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_qc_items import QUALITY, _card, _caliper, _coax_task, _decide, _hand, _items, _board, _pass_manual_checks
from tests.warehouse.test_print_scan_api import _pdf
from tests.workflows.test_coax_vswr_api import BAD, GOOD, NOW, _as, _body, _instrument

PC = "otk-pc"
CANON = "Canon iR C3326"
OWNER = Actor(id=UUID("10000000-0000-0000-0000-000000000001"), name="Мастер", department="Производство")


@pytest.fixture()
def otk(production_api):  # noqa: F811
    client, _ = production_api
    sessions = app.state.production_uow_factory().session_factory
    warehouse = lambda: SqlAlchemyWarehouseUnitOfWork(sessions)  # noqa: E731
    app.state.warehouse_uow_factory = warehouse
    with sessions() as session:
        session.add(ScanAgentRow(machine_id=PC, pc_name="DESKTOP-PTA57QF", version="2.13.7", legacy=False,
                                 first_seen=NOW, last_seen=NOW))
        session.add(PrinterRow(machine_id=PC, name=CANON, driver="Canon Generic Plus UFR II", port="USB001",
                               kind="document", present=True, last_seen=NOW))
        session.commit()
    yield client, sessions, warehouse
    del app.state.warehouse_uow_factory


def _choose(warehouse, auto_print=True):
    document_print.set_passport_printer(warehouse(), machine_id=PC, printer=CANON, auto_print=auto_print, actor=OWNER,
                                        now=NOW)


def _jobs(sessions):
    with sessions() as session:
        return list(session.scalars(select(DocumentPrintJobRow).order_by(DocumentPrintJobRow.created_at)))


def _messages(sessions):
    with sessions() as session:
        return list(session.scalars(select(OutboxMessageRow).where(OutboxMessageRow.topic == VSWR_PASSED_TOPIC)))


def _serial_status(sessions, serial_id):
    with app.state.production_uow_factory() as uow:
        return uow.qc_reviews.serial(UUID(serial_id)).status.value


def _ready(client, key, quantity=1):
    task = _coax_task(client, key, quantity=quantity)
    _hand(task, quantity)
    caliper = _caliper(client)
    analyser = _instrument(client)
    serials = [item["serial_id"] for item in _items(_board(client), "waiting")]
    return task, caliper, analyser, serials


def test_a_passing_measurement_accepts_the_item_and_queues_one_duplex_passport(otk):
    client, sessions, warehouse = otk
    _choose(warehouse)
    task, caliper, analyser, [serial_id] = _ready(client, "otk-print-1")
    _pass_manual_checks(client, serial_id, caliper)

    assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=1)).status_code == 200
    assert len(_messages(sessions)) == 1
    assert dispatch_next_vswr_passed(NOW, sessions) is not None
    assert dispatch_next_vswr_passed(NOW, sessions) is None  # обработано один раз

    assert _serial_status(sessions, serial_id) == "Принято ОТК"
    card = _card(client, serial_id)
    assert card["item"]["state"] == "accepted" and card["attempts"][0]["reason"] == AUTOMATIC_ACCEPTANCE
    [job] = _jobs(sessions)
    assert (job.source, job.target_machine_id, job.target_printer, job.status) == ("passport", PC, CANON, "pending")
    assert job.title.startswith("Паспорт") and job.pages == 2
    claimed = document_print.claim(warehouse(), machine_id=PC, token_id=OWNER.id, printers=[CANON], now=NOW)
    assert claimed["duplex"] is True and claimed["color"] is True

    # Тот же замер ещё раз (повтор сообщения) — второго задания нет.
    with sessions() as session:
        session.query(OutboxMessageRow).update({"published_at": None})
        session.commit()
    dispatch_next_vswr_passed(NOW, sessions)
    assert len(_jobs(sessions)) == 1


def test_border_or_failed_measurement_neither_accepts_nor_prints(otk):
    client, sessions, warehouse = otk
    _choose(warehouse)
    task, caliper, analyser, [serial_id] = _ready(client, "otk-print-2")
    _pass_manual_checks(client, serial_id, caliper)
    assert client.post("/api/production/vswr", json=_body(task, analyser, BAD, position=1)).status_code == 200
    assert _messages(sessions) == [] and dispatch_next_vswr_passed(NOW, sessions) is None
    assert _serial_status(sessions, serial_id) == "В работе" and _jobs(sessions) == []


def test_an_open_checklist_waits_for_the_controller_and_his_accept_prints(otk):
    client, sessions, warehouse = otk
    _choose(warehouse)
    task, caliper, analyser, [serial_id] = _ready(client, "otk-print-3")
    assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=1)).status_code == 200
    dispatch_next_vswr_passed(NOW, sessions)
    assert _serial_status(sessions, serial_id) == "В работе" and _jobs(sessions) == []

    version = _pass_manual_checks(client, serial_id, caliper)
    accepted = _decide(client, serial_id, version, "accept")
    assert accepted.status_code == 200 and accepted.json()["passport"] == "printed"
    assert [job.source for job in _jobs(sessions)] == ["passport"]
    assert _card(client, serial_id)["attempts"][0]["reason"] == ""


def test_print_off_skips_the_automatic_print_but_a_reprint_makes_a_new_job(otk):
    client, sessions, warehouse = otk
    _choose(warehouse, auto_print=False)
    task, caliper, analyser, [serial_id] = _ready(client, "otk-print-4")
    _pass_manual_checks(client, serial_id, caliper)
    assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=1)).status_code == 200
    dispatch_next_vswr_passed(NOW, sessions)
    assert _serial_status(sessions, serial_id) == "Принято ОТК" and _jobs(sessions) == []

    url = f"/api/production/vswr/tasks/{task['id']}/serials/1/passport/print"
    first = client.post(url, json={"idempotency_key": "reprint-0001"})
    assert first.status_code == 200, first.text
    again = client.post(url, json={"idempotency_key": "reprint-0001"})
    assert again.json()["job"]["id"] == first.json()["job"]["id"]  # повтор запроса — то же задание
    other = client.post(url, json={"idempotency_key": "reprint-0002"})
    assert other.json()["job"]["id"] != first.json()["job"]["id"]
    whole = client.post(f"/api/production/vswr/tasks/{task['id']}/passports/print", json={"idempotency_key": "task-0001"})
    assert whole.status_code == 200, whole.text
    assert len(whole.json()["jobs"]) == 1 and len(whole.json()["items"]) == 1
    assert len(_jobs(sessions)) == 3


def test_printing_needs_an_accepted_item_and_a_chosen_printer(otk):
    client, sessions, warehouse = otk
    task, caliper, analyser, [serial_id] = _ready(client, "otk-print-5")
    url = f"/api/production/vswr/tasks/{task['id']}/serials/1/passport/print"
    early = client.post(url, json={"idempotency_key": "early-0001"})
    assert early.status_code == 409 and "Годен" in early.json()["detail"]
    _pass_manual_checks(client, serial_id, caliper)
    assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=1)).status_code == 200
    assert dispatch_next_vswr_passed(NOW, sessions) is not None  # принят, принтера нет — без печати
    assert _serial_status(sessions, serial_id) == "Принято ОТК"
    missing = client.post(url, json={"idempotency_key": "nowhere-0001"})
    assert missing.status_code == 422 and missing.json()["detail"] == document_print.NO_PASSPORT_PRINTER


def test_the_checklist_shows_the_loss_norm_next_to_vswr(otk):
    client, sessions, warehouse = otk
    task, caliper, analyser, [serial_id] = _ready(client, "otk-print-6")
    before = _card(client, serial_id)["loss"]
    vswr = next(check for check in _card(client, serial_id)["checks"] if check["kind"] == "vswr")
    assert before["after"] == vswr["position"] and before["verdict"] is None
    assert before["norm_db"] is not None and "0,1·√f" in before["source"]
    assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=1)).status_code == 200
    after = _card(client, serial_id)["loss"]
    assert after["verdict"] in ("pass", "undefined") and after["verdict_name"]


def test_task_passports_pad_odd_pages_so_each_starts_a_new_sheet():
    merged = merge_passports([_pdf(2), _pdf(1), _pdf(2)])
    assert len(merged) == 1 and len(PdfReader(io.BytesIO(merged[0])).pages) == 6
    many = merge_passports([_pdf(2)] * 51)
    assert [len(PdfReader(io.BytesIO(chunk)).pages) for chunk in many] == [100, 2]


def test_passport_printer_must_be_a_reported_document_queue(otk):
    _client, _sessions, warehouse = otk
    with pytest.raises(document_print.WarehouseValidationError):
        document_print.set_passport_printer(warehouse(), machine_id=PC, printer="Microsoft Print to PDF", auto_print=True,
                                            actor=OWNER, now=NOW)
    _choose(warehouse)
    assert document_print.passport_printer(warehouse(), NOW)["online"] is True
    document_print.set_passport_printer(warehouse(), machine_id=PC, printer=None, auto_print=True, actor=OWNER, now=NOW)
    assert document_print.passport_printer(warehouse(), NOW) is None


def test_an_item_accepted_before_its_box_is_decided_prints_too(otk):
    client, sessions, warehouse = otk
    _choose(warehouse, auto_print=False)
    task, caliper, analyser, serials = _ready(client, "otk-print-7", quantity=2)
    _pass_manual_checks(client, serials[0], caliper)
    assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=1)).status_code == 200
    dispatch_next_vswr_passed(NOW, sessions)
    assert _card(client, serials[0])["item"]["state"] == "accepted"
    assert _serial_status(sessions, serials[0]) == "В работе"  # коробка ждёт второе изделие
    printed = client.post(f"/api/production/vswr/tasks/{task['id']}/serials/1/passport/print", json={"idempotency_key": "early-box-1"})
    assert printed.status_code == 200, printed.text
    whole = client.post(f"/api/production/vswr/tasks/{task['id']}/passports/print", json={"idempotency_key": "early-box-2"})
    assert whole.status_code == 200 and len(whole.json()["items"]) == 1


def test_the_automatic_acceptance_names_the_bench_and_keeps_the_operator_in_the_journal(otk):
    client, sessions, warehouse = otk
    _choose(warehouse)
    task, caliper, analyser, [serial_id] = _ready(client, "otk-print-8")
    _pass_manual_checks(client, serial_id, caliper)
    assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=1)).status_code == 200
    dispatch_next_vswr_passed(NOW, sessions)
    attempt = _card(client, serial_id)["attempts"][0]
    assert attempt["inspector"] == AUTOMATIC_INSPECTOR
    with sessions() as session:
        event = session.scalar(select(AuditEventRow).where(AuditEventRow.event_type == "production.qc_item_decided"))
        assert event.details["automatic"] == AUTOMATIC_ACCEPTANCE and event.details["operator"] == "Контролёр"


def test_a_controller_accept_before_the_worker_prints_once_and_a_remeasure_after_acceptance_prints_nothing(otk):
    client, sessions, warehouse = otk
    _choose(warehouse)
    task, caliper, analyser, serials = _ready(client, "otk-print-9", quantity=2)
    assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=1)).status_code == 200
    version = _pass_manual_checks(client, serials[0], caliper)
    assert _decide(client, serials[0], version, "accept").json()["passport"] == "printed"  # «Годен» — первый паспорт
    dispatch_next_vswr_passed(NOW, sessions)  # сообщение замера пришло после «Годен»
    assert len(_jobs(sessions)) == 1
    # Перемер принятого изделия (коробка ждёт второе) — без второго паспорта.
    assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=1, name="sn1-2.csv")).status_code == 200
    while dispatch_next_vswr_passed(NOW, sessions):
        pass
    assert len(_jobs(sessions)) == 1


def test_a_pass_with_loss_not_judged_is_left_to_the_controller():
    class Outbox:
        def __init__(self):
            self.messages = []

        def add(self, message):
            self.messages.append(message)

    uow = SimpleNamespace(outbox=Outbox())
    measured = SimpleNamespace(id=uuid4(), serial_id=uuid4(), outcome=VswrVerdict.PASS, complete=True,
                               loss_verdict=LossVerdict.UNDEFINED)
    publish_passed(uow, measured, uuid4(), 1, OWNER, NOW)
    assert uow.outbox.messages == []
    publish_passed(uow, SimpleNamespace(**{**vars(measured), "loss_verdict": LossVerdict.PASS}), uuid4(), 1, OWNER, NOW)
    assert len(uow.outbox.messages) == 1


def test_the_loss_row_after_a_measurement_reads_only_the_measurement():
    check = SimpleNamespace(position=4, required=True)
    measured = SimpleNamespace(norm={"status": "ok", "vswrMax": 1.35, "bandMhz": [1000, 3000]}, band_to_mhz=3000,
                               loss_norm_db=None, loss_peak_db=None, loss_peak_mhz=None, loss_verdict=LossVerdict.UNDEFINED)
    current = {"status": "ok", "loss_max_db": 2.0, "source": "components"}
    row = _loss_result(check, measured, current)
    assert row["norm_db"] is None and row["verdict"] == "undefined"
    assert _loss_result(check, None, current)["norm_db"] == 2.0


def test_printing_to_the_otk_printer_needs_the_edit_right(otk):
    client, sessions, warehouse = otk
    _choose(warehouse)
    task, caliper, analyser, [serial_id] = _ready(client, "otk-print-10")
    _as({"quality": "view", "production": "view"})
    refused = client.post(f"/api/production/vswr/tasks/{task['id']}/serials/1/passport/print", json={"idempotency_key": "view-0001"})
    assert refused.status_code == 403
    assert client.post(f"/api/production/vswr/tasks/{task['id']}/passports/print", json={"idempotency_key": "view-0002"}).status_code == 403


def test_an_offline_printer_still_queues_the_passport_and_prints_when_it_returns(otk):
    client, sessions, warehouse = otk
    _choose(warehouse)
    task, caliper, analyser, [serial_id] = _ready(client, "otk-print-offline")
    _pass_manual_checks(client, serial_id, caliper)
    with sessions() as session:  # принтер ПК ОТК в этот момент не отчитался (prod 02.12)
        session.get(PrinterRow, (PC, CANON)).present = False
        session.commit()
    assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=1)).status_code == 200
    assert dispatch_next_vswr_passed(NOW, sessions) is not None

    assert _serial_status(sessions, serial_id) == "Принято ОТК"
    [job] = _jobs(sessions)
    assert (job.source, job.status) == ("passport", "pending")
    assert document_print.passport_waiting(warehouse(), NOW) == {"waiting": 1, "printer": CANON, "pc": "DESKTOP-PTA57QF",
                                                                 "online": False}
    assert client.get("/api/production/vswr/passports/queue").json()["waiting"] == 1
    # Пока принтера нет, агент задание не получает; задание остаётся в очереди.
    assert document_print.claim(warehouse(), machine_id=PC, token_id=OWNER.id, printers=[], now=NOW) is None
    assert _jobs(sessions)[0].status == "pending"

    with sessions() as session:  # принтер вернулся
        session.get(PrinterRow, (PC, CANON)).present = True
        session.commit()
    claimed = document_print.claim(warehouse(), machine_id=PC, token_id=OWNER.id, printers=[CANON], now=NOW)
    assert claimed["duplex"] is True and claimed["id"] == str(job.id)
    document_print.report(warehouse(), job.id, machine_id=PC, token_id=OWNER.id, attempt=claimed["attempt"],
                          outcome="spooled", message="", now=NOW)
    assert _jobs(sessions)[0].status == "spooled"
    assert document_print.passport_waiting(warehouse(), NOW)["waiting"] == 0


def test_without_a_chosen_printer_no_job_is_made_and_the_message_is_clear(otk):
    client, sessions, warehouse = otk
    task, caliper, analyser, [serial_id] = _ready(client, "otk-print-none")
    _pass_manual_checks(client, serial_id, caliper)
    assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=1)).status_code == 200
    assert dispatch_next_vswr_passed(NOW, sessions) is not None
    assert _jobs(sessions) == []
    assert document_print.passport_waiting(warehouse(), NOW)["printer"] is None
    with pytest.raises(Exception, match="не выбран"):
        document_print.enqueue_passport(warehouse, pdf=_pdf(2), title="x.pdf", actor=OWNER, now=NOW, key="k-none-1")
