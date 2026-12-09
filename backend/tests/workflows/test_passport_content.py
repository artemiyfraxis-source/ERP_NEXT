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
from tests.workflows.test_coax_vswr_api import _as, _body, _instrument, _launch
from tests.workflows.test_coax_vswr_api import GOOD
from tests.workflows.test_otk_sample import _coax_etk, _item, _legacy_box_accept, _task_card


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
    # «Брак» ОТК без решения по несоответствию — не «приёмка не проведена»: приёмка была, решения нет.
    rejected = _text(coax_passport_pdf(_coax(_check(trace, [1000, 3000], verdict="fail"), status="Брак",
                                             norm_band=(1000, 3000))))
    assert "признал изделие несоответствующим («Брак»), решения по несоответствию нет" in rejected
    assert "приёмка ОТК не проведена" not in rejected and "Лебедева" not in rejected


def test_a_fail_with_the_peak_within_the_norm_says_why_and_the_public_page_shows_the_measured_band():
    """«Не годно» при пике 1,25 ≤ 1,35 — причина рядом (файл не покрыл полосу нормы); электронный паспорт — полоса,
    которую файл покрыл, а не полоса нормы (QUALITY-02)."""
    from app.workflows.coax_public_passport import public_item_passport

    trace = [{"mhz": 1000, "vswr": 1.1}, {"mhz": 9000, "vswr": 1.2}, {"mhz": 18000, "vswr": 1.25}]
    check = _check(trace, [1000, 26500], verdict="fail")
    check["measurement"]["verdict_reason"] = "Конец 1: файл не покрывает полосу нормы целиком"
    results, _plain = _acceptance_rows(_coax(check))
    assert results[0][1].endswith("— не годно: Конец 1: файл не покрывает полосу нормы целиком")
    assert results[0][2] == (("Годно", False), ("Не годно", True))
    view = public_item_passport(_coax(check))
    assert view["measured_band"] == "1 – 18 ГГц" and view["band"] == "1 – 26,5 ГГц"


def test_an_issued_batch_passport_refused_today_is_history_only(production_api, monkeypatch):  # noqa: F811
    """Правило архива #1289: выданный раньше паспорт, который сегодня не выдаётся, — только история: просмотр «PDF»
    изделия отдаёт его из архива, а печать паспорта на партию и перевыпуск — 409 с причиной отказа. Отказ здесь подменён:
    перемер принятого изделия сервер не даёт, а правило КСВН #1289 непокрытых в партию не пускает."""
    from app.workflows import batch_passport

    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _coax_etk(None, "КБ34"), key="q-passport-archive", quantity=2)
    _hand(task, 2)
    analyser = _instrument(client)
    for position in (1, 2):
        assert client.post("/api/production/vswr", json=_body(task, analyser, GOOD, position=position,
                                                              name=f"sn{position}.csv")).status_code == 200
    assert _batch_accept(client, task)["accepted"] == 2
    issued = client.get(f"/api/production/qc/tasks/{task['id']}/batch-passport.pdf")
    assert issued.status_code == 200, issued.text
    assert "КСВН измерен у каждого изделия" in _text(issued.content)
    monkeypatch.setattr(batch_passport, "refusal_of", lambda *args: {
        "text": "Паспорт на партию не выдаётся: проверка правила архива.", "numbers": []})
    passport = client.get(f"/api/production/qc/tasks/{task['id']}/batch-passport").json()
    assert passport["refused"] is not None and passport["available"] is False
    printed = client.get(f"/api/production/qc/tasks/{task['id']}/batch-passport.pdf")
    assert printed.status_code == 409 and "проверка правила архива" in printed.json()["detail"]
    viewed = client.get(f"/api/production/vswr/tasks/{task['id']}/serials/2/passport.pdf")
    assert viewed.status_code == 200 and viewed.content == issued.content
    reissue = client.post(f"/api/production/qc/tasks/{task['id']}/batch-passport/reissue", json={"reason": "проверка"})
    assert reissue.status_code == 409 and "проверка правила архива" in reissue.json()["detail"]


def _batch_accept(client, task):
    window = client.get(f"/api/production/qc/tasks/{task['id']}/batch-accept").json()
    response = client.post(f"/api/production/qc/tasks/{task['id']}/batch-accept",
                           json={"version": window["task"]["version"], "sifted": []})
    assert response.status_code == 200, response.text
    return response.json()


def test_the_builder_refuses_a_batch_with_an_uncovered_item_and_the_control_line_tells_facts():
    """QUALITY-06/M01, последний рубеж построителя: изделие партии без годного свидетеля КСВН (правило #1289) — документа
    нет, причины с номерами; «выборочный … ГОСТ Р ИСО 2859-1» — только если образцы ОТК проверило по чек-листу; о КСВН —
    по свидетелям."""
    from app.modules.production.qc_items import VswrWitness
    from app.workflows.batch_passport import NO_SAMPLE_CHECK, control_line, refusal_of, vswr_fact
    from app.workflows.otk_sample import OtkState

    units = [SimpleNamespace(id=uuid4(), position=position, factory_number=f"FRX.55К.1.КБ1.{position}")
             for position in (1, 2, 3, 4)]
    accepted = [(unit, None) for unit in units]
    sample = VswrWitness(1, units[0].factory_number, True, None)
    witnesses = {units[0].id: sample, units[1].id: VswrWitness(1, units[0].factory_number, False, None),
                 units[2].id: VswrWitness(3, units[2].factory_number, True, "pass"),
                 units[3].id: VswrWitness(3, units[2].factory_number, False, "pass")}
    refused = refusal_of(accepted, witnesses)
    assert refused["numbers"] == ["FRX.55К.1.КБ1.1", "FRX.55К.1.КБ1.2"]
    assert refused["text"].startswith("Паспорт на партию не выдаётся: FRX.55К.1.КБ1.1 — нет годного замера КСВН")
    assert "образец выборки FRX.55К.1.КБ1.1: не измерен" in refused["text"]
    with pytest.raises(BatchPassportRefused):
        batch_passport_pdf({"kind": "batch", "refused": refused})
    state = OtkState({"mode": "sample", "every": 2})
    passing = {**witnesses, units[0].id: VswrWitness(1, units[0].factory_number, True, "pass"),
               units[1].id: VswrWitness(1, units[0].factory_number, False, "pass")}
    assert refusal_of(accepted, passing) is None
    fact = vswr_fact(accepted, passing, {"mode": "all"}, state)
    assert fact == "КСВН: выборочно, образцы FRX.55К.1.КБ1.: 1, 3, 1 из 2"
    assert control_line(state, samples_checked=False, vswr=fact) == f"{NO_SAMPLE_CHECK}; {fact}"
    assert control_line(state, vswr=fact).startswith("выборочный, 1 из 2 (ГОСТ Р ИСО 2859-1); КСВН: выборочно")
    assert control_line(OtkState({"mode": "all"}), by_batch=True, vswr="") == (
        "приёмка партией ОТК — приняты сданные изделия, кроме отсеянных")
    assert vswr_fact(accepted, {unit.id: None for unit in units}, None, state) == ""


def test_an_item_accepted_by_the_box_under_the_old_order_with_a_passing_measurement_keeps_its_passport(production_api):  # noqa: F811
    """Ревью #1288, п. 2: коробка ОТК по старому порядку (попытки ОТК нет, статус «Принято ОТК»), образец №1 выборки
    «1 из 2» измерен годно — паспорт на партию выдаётся, его замер в паспорте учтён."""
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _coax_etk({"mode": "sample", "every": 2}, "КБ33"), key="q-passport-old-box", quantity=2)
    box = _hand(task, 2)
    assert client.post("/api/production/vswr", json=_body(task, _instrument(client), GOOD, position=1)).status_code == 200
    _legacy_box_accept(box, 2)
    passport = client.get(f"/api/production/qc/tasks/{task['id']}/batch-passport").json()
    assert passport["refused"] is None and passport["available"] is True and passport["quantity"] == 2
    response = client.get(passport["pdf_url"])
    assert response.status_code == 200, response.text
    assert "КСВН: выборочно, образец" in passport["control"]["line"]


# --- QUALITY-05: «использовать как есть» — строка допуска, и пока коробка не закрыта -----------------------------------


def test_a_used_as_is_assembly_prints_the_concession_line(production_api):  # noqa: F811
    """QUALITY-05: «Использовать как есть» по малозначительному дефекту (замер КСВН годен, СТО-001 п. 5.3.7) — строка
    допуска: кто и когда решил, отклонение, № решения, основание; ни «не соответствует», ни простой фразы о
    соответствии. Второе изделие коробки не решено — коробка открыта, изделие ещё числится «Брак»."""
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _coax_etk(None, "КБ32"), key="q-passport-as-is", quantity=2)
    _hand(task, 2)
    assert client.post("/api/production/vswr", json=_body(task, _instrument(client), GOOD, position=1)).status_code == 200
    serial_id = _item(_task_card(client, task), 1)["serial_id"]
    version = _pass_manual_checks(client, serial_id, _caliper(client))
    rejected = _decide(client, serial_id, version, "reject", defect_character="4.6.16 Маркировка смещена",
                       defect_description="конец А, у втулки")
    assert rejected.status_code == 200, rejected.text
    number = rejected.json()["defect_number"]
    # Решение «как есть» по малозначительному дефекту — записью, как в тестах #1289 (`_legacy_as_is`): у ЭТК этой
    # сборки в каталоге СТО только критические 5.8 / 4.13, через API малозначительный дефект не записать.
    from datetime import datetime
    from sqlalchemy import select
    from app.main import app
    from app.modules.production.infrastructure import ProductionQcReviewRow
    with app.state.production_uow_factory() as uow:
        review = uow.session.scalars(select(ProductionQcReviewRow).where(
            ProductionQcReviewRow.serial_id == UUID(serial_id))).one()
        review.disposition, review.disposed_by, review.act_reference = "Использовать как есть", "Мастер", "Акт № 7"
        review.disposed_at = datetime(2026, 9, 22, 12)
        uow.commit()
    _as(QUALITY)
    response = client.get(f"/api/production/vswr/tasks/{task['id']}/serials/1/passport.pdf")
    assert response.status_code == 200, response.text
    text = _text(response.content)
    assert "Допущено с отклонением по решению Мастер от 22.09.2026" in text
    assert "отклонение: 4.6.16 Маркировка смещена; конец А, у втулки" in text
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
