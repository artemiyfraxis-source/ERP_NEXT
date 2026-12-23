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
from tests.evidence_guards import evidence_unlocked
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


# ---- ревью #1485: выданный не «плывёт», нечитаемый замер — отказ, замок до чтения, текст как решали, обозначение ------

from datetime import datetime, timedelta  # noqa: E402

from app.modules.production.infrastructure import ProductionInstrumentRow  # noqa: E402
from app.modules.production.vna_session_infrastructure import (VnaArtifactRow, VnaBenchItemRow,  # noqa: E402
                                                               VnaSessionRepository, VnaSessionRow)


def stored(env):
    with env["sessions"]() as session:
        return next((r.result["passport"] for r in session.scalars(select(VnaBenchItemRow)) if r.result.get("passport")), None)


def viewer(monkeypatch):
    monkeypatch.setitem(app.dependency_overrides, authenticated_principal, lambda: Principal(
        actor=Actor(id=uuid4(), name="Контролёр", department="ОТК"), email="qc@example.test", roles=frozenset({"qc"}),
        permissions={"quality": "edit"}))   # видит и печатает, но сеанс не его и он не администратор


def test_an_issued_passport_does_not_drift_with_todays_cards_calibration_or_files(otk):
    choose(otk)
    item = measured(otk)
    print_(otk, item)
    keep = stored(otk)
    assert keep["body"]["checks"][0]["measurement"]["traces"] and keep["body"]["norm"]["loss"]
    before = pdf(otk, item)
    with otk["sessions"]() as session:   # сегодняшние карточки и сеанс меняются, файл замера пропал
        row = session.scalar(select(VnaSessionRow))
        row.calibrated_at = row.calibrated_at + timedelta(days=3)
        for card in session.scalars(select(ProductionInstrumentRow)):
            card.name = card.name + " (переименован)"
        with evidence_unlocked(session, "production_vna_artifacts"):
            for artifact in session.scalars(select(VnaArtifactRow)):
                artifact.content = b"garbage"
        session.commit()
    assert pdf(otk, item) == before and "переименован" not in before
    assert print_(otk, item, key="key-00000077", issue=False)["job"]["printer"] == PRINTER
    assert stored(otk)["body"] == keep["body"]


def test_the_calibration_day_is_the_measurements_not_the_sessions_later_one(otk):
    item = measured(otk)
    with otk["sessions"]() as session:
        day = session.scalar(select(VnaSessionRow)).calibrated_at
        row = session.scalar(select(VnaSessionRow))
        row.calibrated_at = day + timedelta(days=5)
        session.commit()
    sheet = pdf(otk, item)
    assert f"{day:%d.%m.%Y}" in sheet and f"{day + timedelta(days=5):%d.%m.%Y}" not in sheet


def test_a_passport_issued_before_the_body_is_stored_on_the_first_print_never_by_a_get(otk, monkeypatch):
    item = measured(otk)
    post(otk, session_path(state(otk), f"/items/{item['id']}/passport"))
    with otk["sessions"]() as session:   # выдан прежней версией: тела нет
        for r in session.scalars(select(VnaBenchItemRow)):
            if r.result.get("passport"):
                r.result = {**r.result, "passport": {k: v for k, v in r.result["passport"].items() if k != "body"}}
        session.commit()
    with monkeypatch.context() as patch:
        viewer(patch)
        response = otk["admin"].get(URL + f"/sessions/{state(otk)['session']['id']}/items/{item['id']}/passport.pdf")
        assert response.status_code == 200, response.text
    assert "body" not in stored(otk)   # просмотр не сохраняет
    pdf(otk, item)
    assert "body" not in stored(otk)   # GET ничего не пишет — даже у того, кто вправе выдавать (контракт чтения)
    choose(otk)
    print_(otk, item, issue=False)   # первая печать сохраняет тело
    assert stored(otk)["body"]["product"]["factory_number"] == "FRX.M.X.SMSF.1"


def test_a_passport_issued_without_a_body_keeps_its_issued_number_and_date_after_the_zone_switch(otk):
    """Замер около полуночи: выдан с датой прежнего пояса (следующий день), по времени цеха — предыдущий. Тела нет, лист
    строится заново — номер и дата остаются выданными, не пересчитываются."""
    item = measured(otk)
    post(otk, session_path(state(otk), f"/items/{item['id']}/passport"))
    number = stored(otk)["number"]
    day, suffix = number.rsplit("-", 1)
    moved = f"{datetime.strptime(day, '%d.%m.%Y') + timedelta(days=1):%d.%m.%Y}"
    with otk["sessions"]() as session:
        for r in session.scalars(select(VnaBenchItemRow)):
            if r.result.get("passport"):
                kept = {k: v for k, v in r.result["passport"].items() if k != "body"}
                r.result = {**r.result, "passport": {**kept, "number": f"{moved}-{suffix}"}}
        session.commit()
    path = URL + f"/sessions/{state(otk)['session']['id']}/items/{item['id']}/passport"
    body = otk["admin"].get(path).json()
    iso = datetime.strptime(moved, "%d.%m.%Y").date().isoformat()
    assert body["adhoc"]["number"] == f"{moved}-{suffix}"
    assert body["inspected_at"] == body["certificate"]["issued_on"] == body["checks"][0]["inspected_at"] == iso
    sheet = pdf(otk, item)
    assert moved in sheet and f"№ {day}" not in sheet


def test_an_unreadable_measurement_is_a_refusal_before_issue(otk):
    choose(otk)
    item = measured(otk)
    with otk["sessions"]() as session:
        with evidence_unlocked(session, "production_vna_artifacts"):
            for artifact in session.scalars(select(VnaArtifactRow)):
                artifact.content = b"garbage"
        session.commit()
    refused = otk["admin"].get(URL + session_path(state(otk), f"/items/{item['id']}/passport.pdf"))
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "unreadable"
    assert print_(otk, item, expect=409)["detail"]["code"] == "unreadable" and issued_events(otk) == 0 and jobs(otk) == []


def test_the_print_takes_the_session_lock_before_reading_and_two_tabs_issue_once(otk, monkeypatch):
    choose(otk)
    item = measured(otk)
    order = []
    lock, items = VnaSessionRepository.lock, VnaSessionRepository.items
    monkeypatch.setattr(VnaSessionRepository, "lock", lambda self, row: order.append("lock") or lock(self, row))
    monkeypatch.setattr(VnaSessionRepository, "items", lambda self, *a, **k: order.append("items") or items(self, *a, **k))
    path = URL + session_path(state(otk), f"/items/{item['id']}/passport/print")
    order.clear()
    response = otk["admin"].post(path, json={"idempotency_key": "tab-one-0001", "issue": True}, headers=_csrf(otk["admin"]))
    assert response.status_code == 200, response.text
    assert order[0] == "lock", order
    first = stored(otk)
    print_(otk, item, key="tab-two-0002")   # вторая вкладка, тоже «Выдать и напечатать»
    assert issued_events(otk) == 1 and stored(otk)["at"] == first["at"] and stored(otk)["body"] == first["body"]
    assert len(jobs(otk)) == 2


def test_window_and_sheet_take_the_loss_norm_at_the_same_point(otk, monkeypatch):
    from app.workflows import vna_bench_api as bench_api

    tops = []
    original = bench_api.assembly_loss_norm
    monkeypatch.setattr(bench_api, "assembly_loss_norm", lambda norm, top: tops.append(top) or original(norm, top))
    item = measured(otk)
    tops.clear()
    state(otk)
    pdf(otk, item)
    assert tops and len(set(tops)) == 1 and tops[0] == item["plan"]["band_mhz"][1]


def _sheet(**changes):
    passport = {
        "product": {"name": "Сборка SMA-C174P – SMA-C316F, RG-174, 10 000 мм", "factory_number": "FRX.M.X.SMSF.1", "length_m": 10.0,
                    "ends": [{"side": "A", "article": "SMA-C174P"}, {"side": "B", "article": "SMA-C316F"}]},
        "etk": {}, "norm": {"status": "ok", "vswr_max": 1.4, "band_mhz": [1, 3000], "loss": {"status": "ok", "loss_max_db": 19.8}},
        "checks": [{"kind": "vswr", "verdict": "pass", "verdict_name": "Годно", "vswr_verdict": "pass",
                    "measurement": {"max_vswr": 1.31, "max_vswr_mhz": 2900, "band_mhz": [1, 3000],
                                    "traces": [{"name": "S21", "quantity": "magnitude",
                                                "trace": [{"mhz": 1, "value": 0.99}, {"mhz": 3000, "value": 0.2}]}]}}],
        "inspector": {"name": "Иванов И."}, "inspected_at": "2026-12-17T10:14:00+03:00",
        "certificate": {"issued_on": "2026-12-17", "parameters": []},
        "adhoc": {"number": "17.12.2026-A1B2C3", "preview": False},
    }
    for path, value in changes.items():
        target = passport
        *keys, last = path.split("__")
        for key in keys:
            target = target[key] if not isinstance(target, list) else target[int(key)]
        target[last] = value
    return " ".join(text(coax_passport_pdf(passport)).split())


def test_the_acceptance_text_follows_how_it_was_decided():
    by_norm = _sheet()
    assert "решение — по пику КСВН не выше нормы с учётом неопределённости ВАЦ" in by_norm
    assert "соответствует нормам" in by_norm and "измерены КСВН и затухание" in by_norm
    no_norm = _sheet(norm={"status": "undefined", "reason": "нет КСВ разъёма", "band_mhz": [1, 3000]})
    assert "Норма КСВН не определена, принято решением контролёра ОТК." in no_norm and "соответствует нормам" not in no_norm
    border = _sheet(checks__0__measurement__verdict_manual=True)
    assert "принято решением контролёра ОТК после повторного измерения" in border and "соответствует нормам" not in border
    vswr_only = _sheet(checks__0__measurement__traces=[], norm={"status": "ok", "vswr_max": 1.4, "band_mhz": [1, 3000]})
    assert "измерен КСВН на векторном" in vswr_only and "КСВН и затухание" not in vswr_only


def test_a_free_number_is_never_cut_and_gives_no_designation():
    free = _sheet(product__factory_number="A.1")
    assert "Обозначение" not in free and "заводской номер A.1" in free and "кабельную сборку A.1 из" in free
    none = _sheet(product__factory_number=None)
    assert "Обозначение" not in none and "кабельную сборку из комплектующих" in none
    assert "кабельную сборку 17.12.2026" not in none
    frx = _sheet()
    assert "Обозначение FRX.M.X.SMSF " in frx and "кабельную сборку FRX.M.X.SMSF из" in frx
