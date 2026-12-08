"""Паспорта говорят только то, что измерено и решено (обход ОТК 08.12.2026, пакет A: QUALITY-02, -05, -06, -10, -22,
-M01, -M03). Каждая проверка читает текст сгенерированного PDF."""

from io import BytesIO
from types import SimpleNamespace
from uuid import UUID, uuid4

from pypdf import PdfReader
import pytest

from app.modules.production.vswr import LossVerdict, VswrVerdict
from app.workflows import coax_public_passport as public_api
from app.workflows.batch_passport import BatchPassportRefused, _vswr_rows, batch_passport_pdf
from app.workflows.coax_passport_pdf import _acceptance_rows, calibration_text, coax_passport_pdf
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_qc_items import QUALITY, _caliper, _card, _decide, _hand, _pass_manual_checks
from tests.workflows.test_coax_passport_pdf import TEST_SECRET
from tests.workflows.test_coax_vswr_api import BAD, _as, _body, _instrument, _launch
from tests.workflows.test_otk_sample import _coax_etk, _item, _task_card


@pytest.fixture(autouse=True)
def configured(monkeypatch, tmp_path):
    monkeypatch.setenv("ERP_PUBLIC_BASE_URL", "https://erp.example.test")
    monkeypatch.setenv("ERP_PASSPORT_SECRET", TEST_SECRET)
    monkeypatch.setattr(public_api, "PUBLIC_PASSPORT_LIMITS", public_api.PublicPassportLimits(tmp_path / "limits"))


def _text(content: bytes) -> str:
    return " ".join("\n".join(page.extract_text() for page in PdfReader(BytesIO(content)).pages).split())


def _check(trace, band, *, verdict="pass", file_meta=None, loss=None):
    measurement = {"id": "m1", "attempt": 1, "max_vswr": 1.25, "max_vswr_mhz": 17000, "band_mhz": band,
                   "decision": {"status": verdict, "uncertainty": 0.03}, "trace": trace, "file_meta": file_meta or {}}
    check = {"kind": "vswr", "title": "КСВН по ВАЦ", "verdict": verdict, "verdict_name": "Годно" if verdict == "pass"
             else "Не годно", "inspected_at": "2026-12-08T12:00:00+03:00", "measurement": measurement,
             "inspector": {"name": "Лебедева Ольга"}}
    if loss is not None:
        check["loss"] = loss
    return check


def _coax(check, *, status="Принято ОТК", norm_band=(1000, 26500)):
    return {"product": {"name": "Кабельная сборка", "factory_number": "FRX.70К.26.КБ1.2", "project": "70К.26",
                        "status": status},
            "etk": {}, "norm": {"status": "ok", "vswr_max": 1.35, "band_mhz": list(norm_band)}, "checks": [check],
            "inspector": {"name": "Лебедева Ольга"}, "inspected_at": "2026-12-08T12:00:00+03:00",
            "certificate": {"made_on": "2026-12-08"}}


# --- QUALITY-02: полоса — измеренная, не полоса нормы ----------------------------------------------------------------


def test_the_sweep_line_prints_the_band_the_file_really_covered():
    """Файл до 18 ГГц при полосе нормы 1–26,5 ГГц: «замер 1 ГГц – 18 ГГц из полосы нормы 1 ГГц – 26,5 ГГц» и точки
    внутри неё — а не «3 точки, 1 ГГц – 26,5 ГГц»."""
    trace = [{"mhz": 1000, "vswr": 1.1}, {"mhz": 9000, "vswr": 1.2}, {"mhz": 18000, "vswr": 1.25}]
    check = _check(trace, [1000, 26500], verdict="fail")
    line = calibration_text(check, [1000, 26500]).replace(" ", " ")
    assert "замер 1 ГГц – 18 ГГц из полосы нормы 1 ГГц – 26,5 ГГц" in line and "3 точки" in line
    assert "3 точки, 1 ГГц – 26,5 ГГц" not in line
    # Замер до предела стенда (#1261): полоса записи уже срезана — «… – 18 ГГц; выше 18 ГГц не проверяется — предел стенда».
    stand = _check(trace, [1000, 18000], file_meta={"stand_note": "Выше 18 ГГц не проверяется — предел стенда"})
    assert calibration_text(stand, [1000, 26500]).replace(" ", " ").endswith(
        "1 ГГц – 18 ГГц; выше 18 ГГц не проверяется — предел стенда.")
    # Файл покрыл полосу — строка прежняя.
    whole = _check(trace, [1000, 18000])
    assert calibration_text(whole, [1000, 18000]).replace(" ", " ").endswith("3 точки, 1 ГГц – 18 ГГц.")
    text = _text(coax_passport_pdf(_coax(check))).replace(" ", " ")
    assert "замер 1 ГГц – 18 ГГц из полосы нормы 1 ГГц – 26,5 ГГц" in text


# --- QUALITY-M03: затухание без нормы — «не оценивается» -------------------------------------------------------------


def test_an_attenuation_without_a_norm_is_not_judged_rather_than_two_empty_boxes():
    measurement = SimpleNamespace(
        instrument_id=uuid4(), measured_at=None, max_vswr=1.22, max_vswr_mhz=1800.0, norm_vswr_max=1.35,
        uncertainty=None, file_meta={}, verdict=VswrVerdict.PASS, loss_peak_db=1.94, loss_norm_db=None,
        loss_verdict=LossVerdict.UNDEFINED)
    rows = _vswr_rows("FRX.591К.3.КБ1.1", measurement, {})
    loss = next(row for row in rows if row["kind"] == "loss")
    assert loss["result"] == "na" and loss["criterion"] == "Затухание (норма не определена): пик 1,94 дБ"
    passport = {"kind": "batch", "number": "ПС.591К.3.КБ1.П1", "quantity": 1,
                "product": {"name": "Сборка", "factory_number": "FRX.591К.3.КБ1.1", "status": "Принято ОТК"},
                "numbers": {"first": "FRX.591К.3.КБ1.1", "last": "FRX.591К.3.КБ1.1", "text": "FRX.591К.3.КБ1.1",
                            "list": ["FRX.591К.3.КБ1.1"]},
                "etk": {}, "certificate": {}, "control": {"line": "сплошной, каждое изделие"}, "checklist": rows,
                "inspected_at": "2026-12-08T12:00:00+03:00"}
    text = _text(batch_passport_pdf(passport))
    assert "Затухание (норма не определена): пик 1,94 дБ не оценивается" in text
    # Паспорт сборки — тоже словами, без флажков.
    check = _check([{"mhz": 1000, "vswr": 1.1}, {"mhz": 3000, "vswr": 1.2}], [1000, 3000],
                   loss={"peak_db": 1.94, "peak_mhz": 2900, "norm_db": None, "verdict": None})
    results, _plain = _acceptance_rows(_coax(check, norm_band=(1000, 3000)))
    assert results[-1][0] == "Затухание" and results[-1][1].endswith("норма не определена — не оценивается")
    assert results[-1][2] == ()


# --- QUALITY-22: до решения ОТК — ни фразы о приёмке, ни фамилии контролёра -------------------------------------------


def test_an_undecided_assembly_sheet_never_says_otk_confirms_or_names_the_controller():
    trace = [{"mhz": 1000, "vswr": 1.1}, {"mhz": 3000, "vswr": 1.2}]
    undecided = _text(coax_passport_pdf(_coax(_check(trace, [1000, 3000]), status="В работе", norm_band=(1000, 3000))))
    assert "подтверждает соответствие" not in undecided and "не соответствует" not in undecided
    assert "приёмка ОТК не проведена — документ паспортом не является" in undecided and "ЧЕРНОВИК" in undecided
    assert "Лебедева" not in undecided and "ПРИНЯТО" not in undecided
    decided = _text(coax_passport_pdf(_coax(_check(trace, [1000, 3000]), norm_band=(1000, 3000))))
    assert "ОТК подтверждает соответствие сборки" in decided and "Лебедева О." in decided


# --- QUALITY-06 / M01: паспорт на партию — только по тому, что требует план контроля ----------------------------------


def _batch_accept(client, task):
    window = client.get(f"/api/production/qc/tasks/{task['id']}/batch-accept").json()
    response = client.post(f"/api/production/qc/tasks/{task['id']}/batch-accept",
                           json={"version": window["task"]["version"], "sifted": []})
    assert response.status_code == 200, response.text
    return response.json()


def test_a_sampled_batch_without_a_measured_sample_gets_no_passport(production_api):  # noqa: F811
    """QUALITY-M01: «1 из 2», ни один образец не измерен, всё принято «партией» — паспорта «выборочный, 1 из 2 (ГОСТ Р
    ИСО 2859-1)» нет: отказ 409 с номерами, документ не строится."""
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _coax_etk({"mode": "sample", "every": 2}, "КБ31"), key="q-passport-m01", quantity=4)
    _hand(task, 4)
    assert _batch_accept(client, task)["accepted"] == 4
    passport = client.get(f"/api/production/qc/tasks/{task['id']}/batch-passport").json()
    assert passport["available"] is False and passport["quantity"] == 0 and passport["control"]["line"]
    text = passport["refused"]["text"]
    assert "нет годного замера КСВН" in text and "нет принятого ОТК образца выборки (выборочно 1 из 2)" in text
    card = _task_card(client, task)
    samples = [_item(card, position)["factory_number"] for position in (1, 3)]
    assert all(number in passport["refused"]["numbers"] for number in samples)
    pdf = client.get(f"/api/production/qc/tasks/{task['id']}/batch-passport.pdf")
    assert pdf.status_code == 409 and "Паспорт на партию не выдаётся" in pdf.json()["detail"]
    with pytest.raises(BatchPassportRefused):
        batch_passport_pdf(passport)
    for position in range(1, 5):
        assert client.get(f"/api/production/vswr/tasks/{task['id']}/serials/{position}/passport.pdf").status_code == 409
    [kb] = client.get("/api/production/passports/project", params={"project": "591K.3"}).json()["kbs"]
    assert [(batch["status"], batch["quantity"], batch["pdf_url"]) for batch in kb["batches"]] == [("refused", 4, "")]


# --- QUALITY-05: «использовать как есть» — строка допуска, и пока коробка не закрыта -----------------------------------


def test_a_used_as_is_assembly_prints_the_concession_while_its_box_is_still_open(production_api):  # noqa: F811
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _coax_etk(None, "КБ32"), key="q-passport-as-is", quantity=2)
    _hand(task, 2)
    assert client.post("/api/production/vswr", json=_body(task, _instrument(client), BAD, position=1)).status_code == 200
    serial_id = _item(_task_card(client, task), 1)["serial_id"]
    version = _pass_manual_checks(client, serial_id, _caliper(client))
    rejected = _decide(client, serial_id, version, "reject", defect_character="5.8.1 КСВН вне нормы",
                       defect_description="1,42 при 1 800 МГц > 1,35")
    assert rejected.status_code == 200, rejected.text
    number = rejected.json()["defect_number"]
    _as({"production": "edit"}, name="Мастер")
    review_version = _card(client, serial_id)["item"]["review_version"]
    assert client.post(f"/api/production/qc/items/{serial_id}/disposition", json={
        "version": review_version, "disposition": "Использовать как есть", "act_reference": "Акт № 7"}).status_code == 200
    _as(QUALITY)
    # Второе изделие коробки не решено — коробка открыта, изделие 1 ещё числится «Брак».
    from app.main import app
    with app.state.production_uow_factory() as uow:
        assert uow.serials.by_position(UUID(task["id"]), 1).status.value == "Брак"
    response = client.get(f"/api/production/vswr/tasks/{task['id']}/serials/1/passport.pdf")
    assert response.status_code == 200, response.text
    text = _text(response.content)
    assert "Допущено с отклонением по решению Мастер от " in text
    assert "отклонение: 5.8.1 КСВН вне нормы; 1,42 при 1 800 МГц > 1,35" in text
    assert f"№ {number} — «использовать как есть», основание: Акт № 7" in text
    assert "не соответствует" not in text and "подтверждает соответствие" not in text


# --- QUALITY-10: этикетка и лист СИ по виду прибора --------------------------------------------------------------------


def test_a_caliper_label_and_an_analyser_sheet_tell_the_instrument_facts(production_api):  # noqa: F811
    from app.workflows import instrument_labels
    from app.modules.production.infrastructure import SqlAlchemyInstrumentRepository
    from app.main import app
    from tests.production.test_instruments_api import EVIDENCE, _as as _instrument_as, create

    client, _ = production_api
    _instrument_as({"quality": "edit", "production": "view"})
    caliper = create(client, "ИНВ-0143", name="Штангенциркуль ШЦ-150", instrument_type="Штангенциркуль",
                     status="Действует", serial_number="1234", **EVIDENCE)
    analyser = create(client, "СИ.002", name="Анализатор цепей векторный Planar S50180", instrument_type="ВАЦ",
                      status="Действует", serial_number="26030095", **EVIDENCE)
    sessions = app.state.production_uow_factory().session_factory
    with sessions() as session:
        content = instrument_labels._content(SqlAlchemyInstrumentRepository(session).get(UUID(caliper["id"])), session)
    assert content.value("verdict_line") == "Поверен" and "Не измерен" not in (
        content.value("verdict_line"), content.value("parameters_line"), content.value("range_line"))
    sheet = client.get(f"/api/production/instruments/{analyser['id']}/passport.pdf")
    assert sheet.status_code == 200, sheet.text
    text = _text(sheet.content)
    assert "Карточка СИ.002" in text and "Анализатор цепей векторный Planar S50180" in text and "26030095" in text
    assert "Поверка действительна до 01.09.2027" in text and "TEST-PV" in text
    for wrong in ("Норма не назначена", "не назначена", "Замер не проведён", "Контроль технических характеристик"):
        assert wrong not in text, wrong
