"""«ВАЦ · Своя сборка»: паспорт в виде паспорта КБ (`coax_passport_pdf`) и печать на принтер паспортов ОТК (владелец
17.12.2026: «а почему так паспорт поменялся?», «так сделаешь — напечатай»). Пишется только сделанное; просмотр до
выдачи помечен; выдача закрепляет номер; печать — одно задание на нажатие; сбой печати выдачу не отменяет."""
import io
from uuid import UUID, uuid4

import pytest
from pypdf import PdfReader
from sqlalchemy import select

from app.main import app
from app.modules.warehouse import document_print
from app.modules.warehouse.devices import PrinterRow
from app.modules.warehouse.document_print import DocumentPrintJobRow
from app.modules.warehouse.infrastructure import SqlAlchemyWarehouseUnitOfWork
from app.modules.warehouse.scan_agents import ScanAgentRow
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.identity import Actor
from app.shared.persistence import AuditEventRow
from app.workflows.coax_passport_pdf import coax_passport_pdf
from tests.identity.test_api_tokens import _csrf, tokens_api  # noqa: F401 — fixtures `env` depends on
from tests.production.test_api import production_api  # noqa: F401
from tests.warehouse.test_vna_jobs import capture  # noqa: F401
from tests.workflows.test_vna_bench_adhoc_number import ASSEMBLY, bench  # noqa: F401
from tests.workflows.test_vna_bench_api import URL, env, measure, post, session_path, state  # noqa: F401

PC = "otk-pc"
PRINTER = "Принтер ОТК"
OWNER = Actor(id=UUID("10000000-0000-0000-0000-000000000001"), name="Мастер", department="Производство")


def text(content: bytes) -> str:
    return "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(content)).pages)


@pytest.fixture
def otk(bench):
    warehouse = lambda: SqlAlchemyWarehouseUnitOfWork(bench["sessions"])  # noqa: E731
    app.state.warehouse_uow_factory = warehouse
    now = bench["clock"].now
    with bench["sessions"]() as session:
        session.add(ScanAgentRow(machine_id=PC, pc_name="ОТК-ПК", version="2.15.1", legacy=False, first_seen=now, last_seen=now))
        session.add(PrinterRow(machine_id=PC, name=PRINTER, driver="Generic", port="USB001", kind="document", present=True,
                               last_seen=now))
        session.commit()
    bench["warehouse"] = warehouse
    yield bench
    del app.state.warehouse_uow_factory


def choose(env):
    document_print.set_passport_printer(env["warehouse"](), machine_id=PC, printer=PRINTER, auto_print=True, actor=OWNER,
                                        now=env["clock"].now)


def measured(env, number="FRX.M.X.SMSF.1", vswr=1.2):
    env["stub"].dut_vswr = vswr
    measure(env, state(env), {**ASSEMBLY, "factory_number": number})
    env["stub"].drive()
    return state(env)["session"]["items"][-1]


def pdf(env, item):
    response = env["admin"].get(URL + session_path(state(env), f"/items/{item['id']}/passport.pdf"))
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/pdf")
    return text(response.content)


def print_(env, item, key="key-00000001", issue=True, expect=200):
    response = env["admin"].post(URL + session_path(state(env), f"/items/{item['id']}/passport/print"),
                                 json={"idempotency_key": key, "issue": issue}, headers=_csrf(env["admin"]))
    assert response.status_code == expect, response.text
    return response.json()


def jobs(env):
    with env["sessions"]() as session:
        return list(session.scalars(select(DocumentPrintJobRow).order_by(DocumentPrintJobRow.created_at)))


def issued_events(env):
    with env["sessions"]() as session:
        return len(session.scalars(select(AuditEventRow).where(
            AuditEventRow.event_type == "production.vna_adhoc_passport_issued")).all())


def test_the_pdf_is_the_kb_form_and_says_only_what_was_done(otk):
    item = measured(otk)
    sheet = pdf(otk, item)
    assert "ПРОСМОТР — паспорт не выдан" in sheet and "1 ОСНОВНЫЕ СВЕДЕНИЯ ОБ ИЗДЕЛИИ" in sheet.upper()
    assert "FRX.M.X.SMSF.1" in sheet and "ПС.M.X.SMSF.1" in sheet and "Начальник ОТК".upper() in sheet.upper()
    assert "При выпуске измерены КСВН и затухание" in sheet
    for absent in ("ЭТК", "Внешний осмотр", "Размеры", "Заказ", "Получатель", "Сборка Сборка", "кабельную сборку Сборка",
                   "без технологической карты", "Подтверждение контролёра"):
        assert absent not in sheet, absent
    assert issued_events(otk) == 0 and state(otk)["session"]["items"][-1]["passport_issued"] is None   # preview only


def test_a_peak_above_the_norm_within_u_prints_the_norm_and_u(otk):
    item = measured(otk, vswr=1.87)   # норма 1,85, U ВАЦ ≈ 0,05: годна по 13.3
    assert item["verdict"]["code"] == "pass"
    sheet = " ".join(pdf(otk, item).split())
    assert "норма ≤ 1,85, U ВАЦ ±0,0" in sheet and "КСВН, не более 1,85" in sheet


def test_no_pdf_and_no_print_for_a_failed_assembly(otk):
    item = measured(otk, vswr=2.2)
    assert item["verdict"]["code"] == "fail"
    assert otk["admin"].get(URL + session_path(state(otk), f"/items/{item['id']}/passport.pdf")).status_code == 409
    choose(otk)
    assert print_(otk, item, expect=409)["detail"]["code"] == "not_passed" and jobs(otk) == []


def test_issue_and_print_queues_one_job_a_reprint_a_new_one_and_the_issued_pdf_is_stable(otk):
    choose(otk)
    item = measured(otk)
    first = print_(otk, item)["job"]
    assert first["printer"] == PRINTER and first["status"] == "pending" and issued_events(otk) == 1
    assert print_(otk, item)["job"]["id"] == first["id"] and len(jobs(otk)) == 1   # the same key — the same job
    again = print_(otk, item, key="key-00000002", issue=False)["job"]
    assert again["id"] != first["id"] and len(jobs(otk)) == 2 and issued_events(otk) == 1
    view = state(otk)["session"]["items"][-1]
    assert view["passport_issued"]["printed"]["job_id"] == again["id"] and view["passport_issued"]["printed"]["printer"] == PRINTER
    shown = otk["admin"].get(URL + session_path(state(otk), f"/items/{item['id']}/passport/print")).json()["job"]
    assert shown["id"] == again["id"] and shown["status"] == "pending"
    sheet = pdf(otk, item)
    assert "ПРОСМОТР" not in sheet and sheet == pdf(otk, item)   # the issued sheet: same number, date, measurement
    refused = otk["admin"].post(URL + session_path(state(otk), f"/items/{item['id']}/factory-number"),
                                json={"version": state(otk)["session"]["version"], "factory_number": "X"}, headers=_csrf(otk["admin"]))
    assert refused.status_code == 409


def test_no_printer_keeps_the_issue_and_answers_the_queue_text(otk):
    item = measured(otk)
    refused = print_(otk, item, expect=422)
    assert refused["detail"] == document_print.NO_PASSPORT_PRINTER
    assert issued_events(otk) == 1 and state(otk)["session"]["items"][-1]["passport_issued"]["printed"] is None
    choose(otk)
    assert print_(otk, item, key="key-00000003", issue=False)["job"]["printer"] == PRINTER   # then «Напечатать»


def test_an_assembly_issued_before_prints_at_once_without_a_second_issue(otk):
    item = measured(otk)
    post(otk, session_path(state(otk), f"/items/{item['id']}/passport"))   # issued the old way (POST …/passport)
    assert issued_events(otk) == 1
    choose(otk)
    assert print_(otk, item, issue=False)["job"]["printer"] == PRINTER and issued_events(otk) == 1


def test_not_issued_without_issue_is_refused(otk):
    choose(otk)
    item = measured(otk)
    assert print_(otk, item, issue=False, expect=409)["detail"]["code"] == "not_issued" and jobs(otk) == []


def test_printing_needs_the_kb_print_right(otk, monkeypatch):
    choose(otk)
    item = measured(otk)
    view = state(otk)
    monkeypatch.setitem(app.dependency_overrides, authenticated_principal, lambda: Principal(
        actor=Actor(id=uuid4(), name="Склад", department="Склад"), email="w@example.test", roles=frozenset({"stock"}),
        permissions={"warehouse": "edit"}))
    response = otk["admin"].post(URL + session_path(view, f"/items/{item['id']}/passport/print"),
                                 json={"idempotency_key": "key-00000009", "issue": True}, headers=_csrf(otk["admin"]))
    assert response.status_code == 403 and jobs(otk) == []


def test_the_builder_names_an_uncorrected_adapter_and_never_the_kb_rows():
    passport = {
        "product": {"name": "Сборка SMA-C174P – SMA-C316F, RG-174, 10 000 мм", "factory_number": "FRX.M.X.SMSF.1", "length_m": 10.0,
                    "ends": [{"side": "A", "article": "SMA-C174P"}, {"side": "B", "article": "SMA-C316F"}], "cable": {"name": "RG-174"}},
        "etk": {}, "norm": {"status": "ok", "vswr_max": 1.4, "band_mhz": [1, 3000], "loss": {"status": "ok", "loss_max_db": 19.8}},
        "checks": [{"kind": "vswr", "verdict": "pass", "verdict_name": "Годно", "vswr_verdict": "pass",
                    "measurement": {"max_vswr": 1.4235, "max_vswr_mhz": 2997.8, "band_mhz": [1, 3000],
                                    "decision": {"uncertainty": 0.0294}}}],
        "inspector": {"name": "Иванов И."}, "inspected_at": "2026-12-17T10:14:00+03:00",
        "certificate": {"issued_on": "2026-12-17", "parameters": []},
        "adhoc": {"number": "17.12.2026-A1B2C3", "note": "без поправки на переход ВО.047", "preview": False},
    }
    sheet = " ".join(text(coax_passport_pdf(passport)).split())
    assert "измерено без поправки на переход ВО.047" in sheet
    assert "кабельную сборку SMA-C174P – SMA-C316F, RG-174 длиной 10000 мм" in sheet
    assert "норма ≤ 1,40, U ВАЦ ±0,029" in sheet and "КСВН, не более 1,40" in sheet
    for absent in ("ЭТК", "Заказ", "Получатель", "ПРОСМОТР"):
        assert absent not in sheet, absent


def loss_norm(monkeypatch, limit):
    from app.workflows import vna_bench_api as bench_api

    original = bench_api.assembly_loss_norm
    monkeypatch.setattr(bench_api, "assembly_loss_norm", lambda norm, top: {
        **original(norm, top), "status": "ok", "reason": "", "lossMaxDb": limit, "topMhz": top})


def test_loss_above_its_norm_means_no_passport_and_the_window_says_why(otk, monkeypatch):
    """Координатор 17.12.2026: итог — худшее из КСВН и затухания, как у КБ: «Затухание — Не годно» никогда не выданный паспорт."""
    item = measured(otk)
    loss_norm(monkeypatch, 0.001)
    item = state(otk)["session"]["items"][-1]
    assert item["verdict"]["code"] == "pass" and item["verdict"]["loss_fail"].startswith("затухание ")
    assert "выше нормы 0 дБ" in item["verdict"]["loss_fail"] or "выше нормы 0,0 дБ" in item["verdict"]["loss_fail"]
    refused = otk["admin"].get(URL + session_path(state(otk), f"/items/{item['id']}/passport.pdf"))
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "not_passed"
    assert "Паспорт не выдаётся: затухание" in refused.json()["detail"]["message"]
    choose(otk)
    assert print_(otk, item, expect=409)["detail"]["code"] == "not_passed" and issued_events(otk) == 0 and jobs(otk) == []


def test_an_assembly_issued_before_the_loss_rule_stays_openable(otk, monkeypatch):
    item = measured(otk)
    post(otk, session_path(state(otk), f"/items/{item['id']}/passport"))   # issued before the rule
    loss_norm(monkeypatch, 0.001)
    sheet = pdf(otk, item)
    assert "FRX.M.X.SMSF.1" in sheet and "ПРОСМОТР" not in sheet


def test_without_a_loss_norm_the_loss_row_is_not_assessed(otk, monkeypatch):
    from app.workflows import vna_bench_api as bench_api

    original = bench_api.assembly_loss_norm
    monkeypatch.setattr(bench_api, "assembly_loss_norm", lambda norm, top: {
        **original(norm, top), "status": "undefined", "reason": "нет данных кабеля", "lossMaxDb": None})
    item = measured(otk)
    assert not item["verdict"].get("loss_fail")
    assert "норма не определена — не оценивается" in " ".join(pdf(otk, item).split())


def test_section_4_of_an_own_assembly_never_mentions_a_drawing_or_a_customer_specification(otk):
    sheet = " ".join(pdf(otk, measured(otk)).split())
    assert "из комплектующих по их справочным данным" in sheet
    for absent in ("по чертежу", "чертежом", "техническими характеристиками заказчика", "пункт чертежа", "документации заказа",
                   "допустимого по чертежу"):
        assert absent not in sheet, absent
