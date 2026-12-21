"""Правило свидетеля КСВН (`qc_items.witness_of`) на каждом пути приёмки и паспорта — ревью PR #1289 (координатор
08.12.2026, решение владельца 03.12.2026): паспорта — ни изделия, ни партии — и приёмки, которая к нему ведёт, нет без
годного замера КСВН, которого требует ЭТК («каждое» — свой замер; «1 из N» и изделие вне выборки ОТК — замер образца
группы, измеренный и годный); КБ без проверки КСВН — без замера."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import UUID

import pytest
from sqlalchemy import select

from app.main import app
from app.modules.production.infrastructure import ProductionVswrMeasurementRow
from app.modules.production.rf_infrastructure import RfDetailsRow
from app.modules.production.traceability import InstrumentKind
from app.modules.production.vswr import is_vna
from app.shared.http_auth import authenticated_principal
from app.shared.public_url import item_passport_path, public_settings
from app.workflows import coax_public_passport as public_api
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_qc_items import QUALITY, _at, _caliper, _card, _decide, _hand, _pass_manual_checks
from tests.workflows.test_coax_passport_pdf import TEST_SECRET
from tests.workflows.test_coax_vswr_api import BAD, GOOD, _as, _body, _hold, _instrument, _launch
from tests.workflows.test_item_passport import _archive, _minor_defect, _multimeter, _pass_checks
from tests.workflows.test_otk_passport_print import otk  # noqa: F401
from tests.workflows.test_otk_sample import (_coax_etk, _dispose, _harness, _item, _legacy_box_accept, _serial_status,
                                             _task_card)


@pytest.fixture(autouse=True)
def configured(monkeypatch, tmp_path):
    monkeypatch.setenv("ERP_PUBLIC_BASE_URL", "https://erp.example.test")
    monkeypatch.setenv("ERP_PASSPORT_SECRET", TEST_SECRET)
    monkeypatch.setattr(public_api, "PUBLIC_PASSPORT_LIMITS", public_api.PublicPassportLimits(tmp_path / "limits"))


def _passport(client, task, position):
    return client.get(f"/api/production/vswr/tasks/{task['id']}/serials/{position}/passport").json()


def _pdf(client, task, position):
    return client.get(f"/api/production/vswr/tasks/{task['id']}/serials/{position}/passport.pdf")


def _upload(client, task, analyser, content, position, name):
    return client.post("/api/production/vswr", json=_body(task, analyser, content, position=position, name=name))


def _checked(client, serial_id, caliper):
    """Все ручные строки чек-листа «годно» (размеры — штангенциркулем, прозвонка — мультиметром, маркировка — скан)."""
    card = _card(client, serial_id)
    if not any(check["kind"] in ("continuity", "marking") for check in card["checks"]):
        return _pass_manual_checks(client, serial_id, caliper)
    multimeter = next((entry for entry in card["instruments"] if entry["inventory_number"] == "СИ-031"), None)
    return _pass_checks(client, serial_id, caliper, multimeter or _multimeter(client), card["item"]["factory_number"])


def _accept(client, serial_id, caliper):
    return _decide(client, serial_id, _checked(client, serial_id, caliper), "accept")


def _tab(client, number):
    [kb] = client.get("/api/production/passports/project", params={"project": "591K.3"}).json()["kbs"]
    return next(item for item in kb["items"] if item["factory_number"] == number)


def _public(client, number):
    app.dependency_overrides.pop(authenticated_principal, None)
    try:
        return client.get(item_passport_path(number, public_settings())), client.get(
            item_passport_path(number, public_settings(), pdf=True))
    finally:
        _as(QUALITY)


# --- блокер 1: изделия вне выборки и сценарии ревью (a)(b)(c) ------------------------------------------------------


def test_a_item_outside_the_vswr_sample_is_not_accepted_while_its_sample_is_unmeasured(production_api):  # noqa: F811
    """(a) ЭТК «КСВН 1 из 50», ОТК «каждое»: №1 не измерен, «Годен» №2 — 409, паспорта нет; №1 измерен годно —
    №2 принимается, паспорт по выборке партии выдаётся."""
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _coax_etk(None, "КБ41", vswr={"mode": "sample", "every": 50}), key="witness-a", quantity=3)
    _hand(task, 3)
    caliper, analyser = _caliper(client), _instrument(client)
    first, second = (_item(_task_card(client, task), position) for position in (1, 2))
    refused = _accept(client, second["serial_id"], caliper)
    assert refused.status_code == 409, refused.text
    assert f"образец выборки {first['factory_number']}: не измерен" in refused.json()["detail"]
    card = _card(client, second["serial_id"])["item"]
    assert card["vswr_missing"] is True and card["vswr_witness"] == {
        "position": 1, "number": first["factory_number"], "own": False, "outcome": None, "incomplete": False,
        "other_attempt": False, "passes": False}
    assert _passport(client, task, 2)["passport_available"] is False and _pdf(client, task, 2).status_code == 409
    assert _upload(client, task, analyser, GOOD, 1, "sn1.csv").status_code == 200
    accepted = _accept(client, second["serial_id"], caliper)
    assert accepted.status_code == 200, accepted.text
    assert _passport(client, task, 2)["passport_available"] is True and _pdf(client, task, 2).status_code == 200


def test_b_a_failing_sample_withholds_the_passport_of_its_group_everywhere(production_api):  # noqa: F811
    """(b) образец №1 перемерен негодно после «Годен» №2: паспорта №2 нет — ни JSON, ни PDF, ни электронного паспорта;
    вкладка «Паспорта» говорит то же («брак»)."""
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _coax_etk(None, "КБ42", vswr={"mode": "sample", "every": 3}), key="witness-b", quantity=3)
    _hand(task, 3)
    caliper, analyser = _caliper(client), _instrument(client)
    second = _item(_task_card(client, task), 2)
    assert _upload(client, task, analyser, GOOD, 1, "sn1.csv").status_code == 200
    assert _accept(client, second["serial_id"], caliper).status_code == 200
    assert _passport(client, task, 2)["passport_available"] is True
    assert _upload(client, task, analyser, BAD, 1, "sn1-again.csv").status_code == 200   # №1 ещё не решён ОТК
    passport = _passport(client, task, 2)
    assert passport["passport_available"] is False and "замер КСВН негоден" in passport["withheld"]
    pdf = _pdf(client, task, 2)
    assert pdf.status_code == 409 and "образец выборки" in pdf.json()["detail"]
    assert _tab(client, second["factory_number"])["status"] == "rejected"
    assert _item(_task_card(client, task), 2)["passport_available"] is False
    page, public_pdf = _public(client, second["factory_number"])
    assert page.status_code == 200 and "Скачать PDF" not in page.text and "Годно" not in page.text
    assert public_pdf.status_code == 404
    assert _archive() == []


def test_c_a_batch_passport_never_stands_on_an_unmeasured_vswr_sample(production_api):  # noqa: F811
    """(c) ОТК «1 из 5», КСВН «1 из 10»: «Годен» №6 (образец ОТК, вне выборки КСВН) — 409, пока не измерен №1;
    по выборке ничего не принимается, паспорта на партию нет. №1 измерен — №6 принят, №7–10 по выборке, паспорт на 5;
    №1 перемерен негодно — паспорт на партию их больше не держит."""
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _coax_etk({"mode": "sample", "every": 5}, "КБ43", vswr={"mode": "sample", "every": 10}),
                   key="witness-c", quantity=10)
    _hand(task, 10)
    caliper, analyser = _caliper(client), _instrument(client)
    sixth = _item(_task_card(client, task), 6)
    refused = _accept(client, sixth["serial_id"], caliper)
    assert refused.status_code == 409 and "образец выборки" in refused.json()["detail"], refused.text
    assert client.post(f"/api/production/qc/tasks/{task['id']}/accept-batch", json={}).status_code == 422   # нечего
    assert client.get(f"/api/production/qc/tasks/{task['id']}/batch-passport").json()["quantity"] == 0
    assert _upload(client, task, analyser, GOOD, 1, "sn1.csv").status_code == 200
    decided = _accept(client, sixth["serial_id"], caliper)
    assert decided.status_code == 200 and decided.json()["accepted_by_sample"] == 4, decided.text
    passport = client.get(f"/api/production/qc/tasks/{task['id']}/batch-passport").json()
    assert passport["quantity"] == 5 and passport["withheld"] == []
    assert _upload(client, task, analyser, BAD, 1, "sn1-again.csv").status_code == 200
    passport = client.get(f"/api/production/qc/tasks/{task['id']}/batch-passport").json()
    assert passport["quantity"] == 0 and len(passport["withheld"]) == 5
    assert _pdf(client, task, 7).status_code == 409


def test_an_item_accepted_by_the_box_in_the_old_order_counts_with_its_passing_measurement(production_api):  # noqa: F811
    """Коробка принята по-старому (без попытки ОТК): годный замер изделия его покрывает (#1288 ждёт этого случая)."""
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _coax_etk(None, "КБ47"), key="witness-old-box", quantity=1)
    box = _hand(task, 1)
    assert _upload(client, task, _instrument(client), GOOD, 1, "sn1.csv").status_code == 200
    _legacy_box_accept(box, 1)
    assert _passport(client, task, 1)["passport_available"] is True and _pdf(client, task, 1).status_code == 200


# --- блокер 2 и п. 3: «Использовать как есть» не заменяет замер; замер после решения --------------------------------


def test_use_as_is_is_refused_without_the_measurement_and_the_item_can_be_measured_in_defect(production_api):  # noqa: F811
    """КБ «КСВН каждое», №1 — «Брак» по малозначительному дефекту до стенда: «как есть» — 409 «Сначала измерьте КСВН»,
    изделие остаётся «Брак» (коробка не принята); его можно измерить до решения; после годного замера — «как есть»,
    коробка принята, паспорт с решением о несоответствии в архиве (основание `review:`), во вкладке — «выдан». Замер
    после решения (даже негодный) не записывается."""
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _coax_etk(None, "КБ44"), key="witness-as-is", quantity=1)
    _hand(task, 1)
    caliper, analyser = _caliper(client), _instrument(client)
    item = _item(_task_card(client, task), 1)
    serial_id = item["serial_id"]
    rejected = _decide(client, serial_id, _checked(client, serial_id, caliper), "reject",
                       defect_character="Трубка-маркер", defect_description="вмятины от роликов")
    assert rejected.status_code == 200, rejected.text
    _minor_defect(serial_id)
    refused = _dispose(client, serial_id, "Акт 09.12-1")
    assert refused.status_code == 409, refused.text
    assert "Сначала измерьте КСВН" in refused.json()["detail"] and "нет годного замера КСВН" in refused.json()["detail"]
    assert _serial_status(serial_id) == "Брак" and _card(client, serial_id)["item"]["disposition"] is None
    assert _upload(client, task, analyser, GOOD, 1, "sn1.csv").status_code == 200   # брак без решения — мерить можно
    disposed = _dispose(client, serial_id, "Акт 09.12-1")
    assert disposed.status_code == 200, disposed.text
    assert _serial_status(serial_id) == "Принято ОТК"
    assert _pdf(client, task, 1).status_code == 200   # первая выдача PDF кладёт паспорт в архив
    [(basis, _measurement, number)] = _archive()
    assert basis.startswith("review:") and number == item["factory_number"]
    assert _tab(client, item["factory_number"])["status"] == "issued"
    after = _upload(client, task, analyser, BAD, 1, "sn1-after.csv")
    assert after.status_code == 422 and "уже решено ОТК" in after.json()["detail"], after.text


def test_use_as_is_needs_a_passing_measurement_not_one_waiting_for_the_controller(production_api):  # noqa: F811
    """П. 3: «как есть» требует годный замер безусловно — замер «ждёт подтверждения ОТК» не годится; после «Годен»
    (коробка ещё открыта) новый замер не записывается."""
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _coax_etk(None, "КБ45"), key="witness-held", quantity=2)
    _hand(task, 2)
    caliper, analyser = _caliper(client), _instrument(client)
    first, second = (_item(_task_card(client, task), position)["serial_id"] for position in (1, 2))
    assert _upload(client, task, analyser, GOOD, 1, "sn1.csv").status_code == 200
    _hold(task, 1)
    rejected = _decide(client, first, _checked(client, first, caliper), "reject",
                       defect_character="Трубка-маркер", defect_description="вмятины от роликов")
    assert rejected.status_code == 200, rejected.text
    _minor_defect(first)
    refused = _dispose(client, first, "Акт 09.12-2")
    assert refused.status_code == 409 and "ждёт подтверждения ОТК" in refused.json()["detail"], refused.text
    assert _upload(client, task, analyser, GOOD, 2, "sn2.csv").status_code == 200
    assert _accept(client, second, caliper).status_code == 200
    again = _upload(client, task, analyser, BAD, 2, "sn2-after.csv")
    assert again.status_code == 422 and "уже решено ОТК" in again.json()["detail"], again.text


# --- п. 5, 6: выданный паспорт читается; поздний замер принятого без замера -----------------------------------------


def test_an_issued_passport_stays_readable_from_the_archive_whatever_today_s_rule_says(production_api):  # noqa: F811
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _coax_etk(None, "КБ46"), key="witness-archive", quantity=1)
    _hand(task, 1)
    assert _upload(client, task, _instrument(client), GOOD, 1, "sn1.csv").status_code == 200
    assert _accept(client, _item(_task_card(client, task), 1)["serial_id"], _caliper(client)).status_code == 200
    issued = _pdf(client, task, 1)
    assert issued.status_code == 200 and len(_archive()) == 1
    _hold(task, 1)   # правило сегодня отказало бы: замер «ждёт подтверждения ОТК» — не годный
    assert _passport(client, task, 1)["passport_available"] is False
    again = _pdf(client, task, 1)
    assert again.status_code == 200 and again.content == issued.content


def test_an_item_accepted_earlier_without_the_measurement_is_repaired_by_a_late_measurement(production_api):  # noqa: F811
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _coax_etk(None, "КБ48"), key="witness-late", quantity=1)
    _legacy_box_accept(_hand(task, 1), 1)   # приняли до правила — без замера
    assert _pdf(client, task, 1).status_code == 409
    analyser = _instrument(client)
    late = _upload(client, task, analyser, GOOD, 1, "sn1.csv")
    assert late.status_code == 200, late.text
    with app.state.production_uow_factory() as uow:
        row = uow.session.scalars(select(ProductionVswrMeasurementRow)).one()
        assert row.file_meta["late_after_decision"] == "нет годного замера КСВН"
    assert _passport(client, task, 1)["passport_available"] is True and _pdf(client, task, 1).status_code == 200
    assert _serial_status(_item(_task_card(client, task), 1)["serial_id"]) == "Принято ОТК"   # больше ничего не меняется
    closed = _upload(client, task, analyser, BAD, 1, "sn1-again.csv")
    assert closed.status_code == 422 and "уже решено ОТК" in closed.json()["detail"], closed.text


# --- п. 7: «как есть» брака коробки -----------------------------------------------------------------------------------


@pytest.mark.parametrize("case, character, allowed", [
    ("minor", "4.6.16 Трубка-маркер: вмятины от роликов", True),    # малозначительный — допускается (СТО-001 п. 5.3.7)
    ("critical", "4.4.2.3 Избыток припоя, перемычки", False),        # критический
    ("significant", "4.4.2.2 Недолив припоя", False),                # значительный
    ("no-code", "Царапина изоляции", False),                         # без кода — класс не определён
])
def test_use_as_is_of_a_box_rejection_follows_the_defect_class(production_api, case, character, allowed):  # noqa: F811
    client, _ = production_api
    _as({"quality": "edit", "production": "edit"})
    task = _launch(client, _harness(None, index="КБ49"), key=f"witness-box-{case}", quantity=1)
    box = _hand(task, 1)
    inspected = client.post(f"/api/production/boxes/{box.id}/qc", json={
        "version": 1, "accepted": 0, "rejected": 1, "defect_character": character, "defect_description": "конец А",
        "instrument_ids": []})
    assert inspected.status_code == 200, inspected.text
    decided = client.post(f"/api/production/qc/rejections/{inspected.json()['inspection_id']}/decide",
                          json={"disposition": "Использовать как есть", "act_reference": "Акт 09.12-7"})
    if allowed:
        assert decided.status_code == 200, decided.text
    else:
        assert decided.status_code == 409 and "5.3.7" in decided.json()["detail"], decided.text
        scrap = client.post(f"/api/production/qc/rejections/{inspected.json()['inspection_id']}/decide",
                            json={"disposition": "Списание", "act_reference": "Акт 09.12-7"})
        assert scrap.status_code == 200, scrap.text


# --- п. 4: ВАЦ — по роли ВЧ-карточки ------------------------------------------------------------------------------


def _si(name, vna_app=""):
    return SimpleNamespace(kind=InstrumentKind.MEASURING, name=name, doc_designation="", vna_app=vna_app,
                           instrument_type="ВАЦ")


def test_is_vna_never_decides_by_words_in_the_name():
    """Без роли ВЧ-карточки ВАЦ — по программе ВАЦ или модели из справочника; «ВАЦ» / «анализатор цепей» в названии и
    вид «ВАЦ» не решают (роль — через API, тест ниже)."""
    assert is_vna(_si("Набор мер для ВАЦ")) is False
    assert is_vna(_si("Анализатор цепей векторный (без модели)")) is False
    assert is_vna(_si("Штангенциркуль ШЦ-150")) is False
    assert is_vna(_si("Arinst VNA-DL", vna_app="Arinst VL")) is True
    assert is_vna(_si("Анализатор цепей Planar S50180")) is True   # модель из справочника ВАЦ


def _rf(instrument_id, role):
    with app.state.production_uow_factory() as uow:
        uow.session.add(RfDetailsRow(instrument_id=UUID(instrument_id), version=1, role=role, confirmed=False,
                                     source="паспорт прибора", f_min_ghz=None, max_points=None, kit_definition="",
                                     mating_resource=None))
        uow.commit()


def test_a_measurement_is_recorded_only_with_an_instrument_whose_rf_card_says_vna(production_api):  # noqa: F811
    client, _ = production_api
    _as({"quality": "edit", "production": "edit"})
    task = _launch(client, _coax_etk(None, "КБ50"), key="witness-vna", quantity=1)

    def instrument(number, name):
        response = client.post("/api/production/instruments", json={
            "inventory_number": number, "name": name, "instrument_type": "Прибор", "verification_number": "ПВ-1",
            "verified_at": "2026-09-01T00:00:00", "verification_due": "2027-09-01T00:00:00"})
        assert response.status_code == 200, response.text
        return response.json()["instrument"]

    analyser, kit, caliper = instrument("СИ-71", "Прибор П-1"), instrument("СИ-72", "Набор мер для ВАЦ"), _caliper(client)
    for refused in (analyser, kit, caliper):
        response = _upload(client, task, refused, GOOD, 1, "sn1.csv")
        assert response.status_code == 422 and "только векторным анализатором цепей" in response.json()["detail"]
    _rf(kit["id"], "solt_kit")
    assert _upload(client, task, kit, GOOD, 1, "sn1.csv").status_code == 422
    _rf(analyser["id"], "vna")
    assert _upload(client, task, analyser, GOOD, 1, "sn1.csv").status_code == 200


# --- п. 8 и поля для экранов (#1291) -------------------------------------------------------------------------------


def test_the_batch_window_gives_each_item_its_witness_and_sifting_a_measured_sample_keeps_its_group(production_api):  # noqa: F811
    """`items[].vswr_witness` — экран пересчитывает «можно» сам: отсев годно измеренного образца его группу не снимает,
    POST принимает остальных (а не 409 после «можно» окна)."""
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _coax_etk({"mode": "batch"}, "КБ51"), key="witness-window", quantity=3)
    _hand(task, 3)
    assert _upload(client, task, _instrument(client), GOOD, 1, "sn1.csv").status_code == 200
    window = client.get(f"/api/production/qc/tasks/{task['id']}/batch-accept").json()
    first = window["items"][0]
    assert window["accept_refusal"] is None
    assert [(item["vswr_witness"]["position"], item["vswr_witness"]["own"], item["vswr_witness"]["passes"])
            for item in window["items"]] == [(1, True, True), (1, False, True), (1, False, True)]
    response = client.post(f"/api/production/qc/tasks/{task['id']}/batch-accept", json={
        "version": window["task"]["version"], "items": [item["serial_id"] for item in window["items"]],
        "sifted": [{"serial_id": first["serial_id"], "decision": "rework",
                    "defects": [{"code": None, "name": "Перепаять разъём", "location": "конец А"}]}]})
    assert response.status_code == 200 and (response.json()["accepted"], response.json()["rework"]) == (2, 1), response.text


def test_the_item_card_names_the_measurement_reason_and_which_instruments_are_vna(production_api):  # noqa: F811
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _coax_etk(None, "КБ52"), key="witness-card", quantity=1)
    _hand(task, 1)
    analyser, caliper = _instrument(client), _caliper(client)
    assert _upload(client, task, analyser, BAD, 1, "sn1.csv").status_code == 200
    card = _card(client, _item(_task_card(client, task), 1)["serial_id"])
    [measurement] = card["measurements"]
    assert "verdict_reason" in measurement and isinstance(measurement["verdict_reason"], str)
    flags = {entry["id"]: entry["is_vna"] for entry in card["instruments"]}
    assert flags[analyser["id"]] is True and flags[caliper["id"]] is False


# --- раунд 2 ревью: образец — только замер первой попытки; поздний замер не отмывает старое «как есть» ---------------


def _rework_and_back(client, serial_id, hours):
    reworked = _decide(client, serial_id, _card(client, serial_id)["item"]["version"], "rework", reason="перепаять разъём")
    assert reworked.status_code == 200, reworked.text
    _at(hours)
    _as({"myops": "edit", "production": "edit"}, name="Мастер")
    assert client.post(f"/api/production/my/serials/{serial_id}/rework-done").status_code == 200
    _as(QUALITY)


def test_a_sample_failed_in_its_first_attempt_does_not_cover_its_group_after_rework_and_re_measure(production_api):  # noqa: F811
    """ЭТК «КСВН 1 из 50», ОТК «каждое»: №1 негоден → «На доработку» → перемерен годно. Группа собрана такой, каким был
    №1 до доработки: «Годен» №2 без своего замера — 409; со своим годным замером — принят. Сам №1 — по своему замеру."""
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _coax_etk(None, "КБ53", vswr={"mode": "sample", "every": 50}), key="witness-rework", quantity=3)
    _hand(task, 3)
    caliper, analyser = _caliper(client), _instrument(client)
    first, second = (_item(_task_card(client, task), position) for position in (1, 2))
    assert _upload(client, task, analyser, BAD, 1, "sn1.csv").status_code == 200
    _rework_and_back(client, first["serial_id"], 1)
    _at(2)
    assert _upload(client, task, analyser, GOOD, 1, "sn1-after-rework.csv").status_code == 200
    refused = _accept(client, second["serial_id"], caliper)
    assert refused.status_code == 409, refused.text
    assert f"образец выборки {first['factory_number']}: замер КСВН негоден в первой попытке ОТК" in refused.json()["detail"]
    assert _accept(client, first["serial_id"], caliper).status_code == 200   # №1 — своим годным замером попытки 2
    assert _tab(client, second["factory_number"])["status"] == "rejected"
    assert _upload(client, task, analyser, GOOD, 2, "sn2.csv").status_code == 200
    assert _accept(client, second["serial_id"], caliper).status_code == 200


def test_a_sample_rejected_for_another_defect_with_a_passing_first_measurement_still_covers(production_api):  # noqa: F811
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _coax_etk(None, "КБ54", vswr={"mode": "sample", "every": 50}), key="witness-other", quantity=2)
    _hand(task, 2)
    caliper, analyser = _caliper(client), _instrument(client)
    first, second = (_item(_task_card(client, task), position)["serial_id"] for position in (1, 2))
    assert _upload(client, task, analyser, GOOD, 1, "sn1.csv").status_code == 200
    _at(1)
    rejected = _decide(client, first, _checked(client, first, caliper), "reject",
                       defect_character="Трубка-маркер", defect_description="вмятины от роликов")
    assert rejected.status_code == 200, rejected.text
    assert _accept(client, second, caliper).status_code == 200
    assert _passport(client, task, 2)["passport_available"] is True


def _legacy_as_is(client, task, defect_class):
    """«Использовать как есть» до этого PR (данные прода): брак без замера, решение записано мимо нынешних проверок,
    коробка принята — «Принято ОТК» без паспорта."""
    from app.modules.production.infrastructure import (ProductionQcReviewDefectRow, ProductionQcReviewRow,
                                                       ProductionSerialRow)
    from uuid import uuid4

    _hand(task, 1)
    serial_id = _item(_task_card(client, task), 1)["serial_id"]
    rejected = _decide(client, serial_id, _checked(client, serial_id, _caliper(client)), "reject",
                       defect_character="4.4.2.3 Избыток припоя", defect_description="перемычка у конца А")
    assert rejected.status_code == 200, rejected.text
    with app.state.production_uow_factory() as uow:
        review = uow.session.scalars(select(ProductionQcReviewRow).where(
            ProductionQcReviewRow.serial_id == UUID(serial_id))).one()
        review.disposition, review.disposed_by, review.act_reference = "Использовать как есть", "Мастер", "Акт 01.12-1"
        review.disposed_at = review.decided_at
        uow.session.add(ProductionQcReviewDefectRow(
            id=uuid4(), review_id=review.id, position=1, code="4.4.2.3" if defect_class != "Малозначительный" else "4.6.16",
            name="дефект", defect_class=defect_class, location="конец А"))
        uow.session.get(ProductionSerialRow, UUID(serial_id)).status = "Принято ОТК"
        uow.commit()
    return serial_id


@pytest.mark.parametrize("defect_class, allowed", [("Критический", False), ("Малозначительный", True)])
def test_a_late_measurement_does_not_launder_an_old_use_as_is_of_a_heavy_defect(production_api, defect_class, allowed):  # noqa: F811
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _coax_etk(None, f"КБ5{5 + allowed}"), key=f"witness-launder-{allowed}", quantity=1)
    _legacy_as_is(client, task, defect_class)
    assert _pdf(client, task, 1).status_code == 409
    late = _upload(client, task, _instrument(client), GOOD, 1, "sn1.csv")
    if allowed:
        assert late.status_code == 200, late.text
        assert _passport(client, task, 1)["passport_available"] is True
    else:
        assert late.status_code == 422 and "Поздний замер не записывается" in late.json()["detail"], late.text
        assert "5.3.7" in late.json()["detail"] and _pdf(client, task, 1).status_code == 409


def test_a_late_measurement_never_replaces_the_item_s_own_failed_measurement(production_api):  # noqa: F811
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _coax_etk(None, "КБ57"), key="witness-own-failed", quantity=1)
    _legacy_box_accept(_hand(task, 1), 1)   # принято до правила без замера
    analyser = _instrument(client)
    assert _upload(client, task, analyser, BAD, 1, "sn1.csv").status_code == 200   # поздний замер — негоден
    late = _upload(client, task, analyser, GOOD, 1, "sn1-again.csv")   # «перемерять, пока не пройдёт» — нельзя
    assert late.status_code == 422 and "свой замер" in late.json()["detail"], late.text
    assert _pdf(client, task, 1).status_code == 409


def test_a_withheld_item_s_archived_passport_is_history_only_never_printed_or_reissued(otk):  # noqa: F811
    client, _sessions, _warehouse = otk
    _as(QUALITY)
    task = _launch(client, _coax_etk(None, "КБ58"), key="witness-history", quantity=1)
    _hand(task, 1)
    assert _upload(client, task, _instrument(client), GOOD, 1, "sn1.csv").status_code == 200
    assert _accept(client, _item(_task_card(client, task), 1)["serial_id"], _caliper(client)).status_code == 200
    issued = _pdf(client, task, 1)
    assert issued.status_code == 200
    _hold(task, 1)
    passport = _passport(client, task, 1)
    assert passport["passport_available"] is False
    assert passport["archived"]["version"] == 1 and passport["archived"]["current"] is False
    assert "ждёт подтверждения ОТК" in passport["archived"]["reason"]
    assert _pdf(client, task, 1).content == issued.content   # история читается
    printed = client.post(f"/api/production/vswr/tasks/{task['id']}/serials/1/passport/print",
                          json={"idempotency_key": "history-print-1"})
    assert printed.status_code == 409 and "ждёт подтверждения ОТК" in printed.json()["detail"], printed.text
    reissued = client.post(f"/api/production/vswr/tasks/{task['id']}/serials/1/passport/reissue", json={"reason": "проверка"})
    assert reissued.status_code == 409 and "ждёт подтверждения ОТК" in reissued.json()["detail"], reissued.text
    number = _item(_task_card(client, task), 1)["factory_number"]
    _page, public_pdf = _public(client, number)
    assert public_pdf.status_code == 404


# --- финальное ревью: свой замер прежней попытки не уступает место образцу ----------------------------------------


def test_an_item_measured_before_rework_needs_its_own_new_measurement_not_the_sample(production_api):  # noqa: F811
    """ЭТК «КСВН 1 из 50», ОТК «каждое»: №7 вне выборки, но мерен — негоден → «На доработку» → сдан после доработки.
    Образец №1 годен, но №7 мерили: «Годен» без нового замера — 409 «нужен новый замер после доработки», во вкладке —
    «не измерено»; после годного перемера — принят, паспорт показывает новый замер, не старый негодный."""
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _coax_etk(None, "КБ59", vswr={"mode": "sample", "every": 50}), key="witness-own-rework", quantity=8)
    _hand(task, 8)
    caliper, analyser = _caliper(client), _instrument(client)
    seventh = _item(_task_card(client, task), 7)
    assert _upload(client, task, analyser, GOOD, 1, "sn1.csv").status_code == 200
    assert _upload(client, task, analyser, BAD, 7, "sn7.csv").status_code == 200
    _rework_and_back(client, seventh["serial_id"], 1)
    refused = _accept(client, seventh["serial_id"], caliper)
    assert refused.status_code == 409 and "нужен новый замер после доработки" in refused.json()["detail"], refused.text
    assert _card(client, seventh["serial_id"])["item"]["vswr_witness"] == {
        "position": 7, "number": seventh["factory_number"], "own": True, "outcome": None, "incomplete": False,
        "other_attempt": True, "passes": False}
    assert _tab(client, seventh["factory_number"])["status"] == "unmeasured"
    assert _passport(client, task, 7)["checks"] == []   # старый негодный замер в лист не идёт
    _at(2)
    measured = _upload(client, task, analyser, GOOD, 7, "sn7-after-rework.csv")
    assert measured.status_code == 200, measured.text
    assert _accept(client, seventh["serial_id"], caliper).status_code == 200
    passport = _passport(client, task, 7)
    [check] = passport["checks"]
    assert passport["passport_available"] is True and check["verdict"] == "pass"
    assert check["measurement"]["id"] == measured.json()["measurement"]["id"]
    # Принято по изделию, коробка ещё открыта — «Принято, коробка не закрыта» (вкладка «Паспорта», #1288).
    assert _tab(client, seventh["factory_number"])["status"] == "accepted_open_box"


def test_a_sample_measured_only_after_its_rework_asks_to_measure_the_item(production_api):  # noqa: F811
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _coax_etk(None, "КБ60", vswr={"mode": "sample", "every": 50}), key="witness-sample-late", quantity=2)
    _hand(task, 2)
    caliper, analyser = _caliper(client), _instrument(client)
    first, second = (_item(_task_card(client, task), position) for position in (1, 2))
    _rework_and_back(client, first["serial_id"], 1)   # образец ушёл на доработку, не измерен
    _at(2)
    assert _upload(client, task, analyser, GOOD, 1, "sn1.csv").status_code == 200
    refused = _accept(client, second["serial_id"], caliper)
    assert refused.status_code == 409, refused.text
    assert (f"образец выборки {first['factory_number']}: замер первой попытки отсутствует, измерьте изделие"
            in refused.json()["detail"])


# --- вкладка «Паспорта»: решение ОТК по изделию (Q9), по настоящему реестру `passport_register` ------------------------


def _set_serial_status(serial_id, status):
    from app.modules.production.infrastructure import ProductionSerialRow

    with app.state.production_uow_factory() as uow:
        uow.session.get(ProductionSerialRow, UUID(serial_id)).status = status
        uow.commit()


def test_the_passports_tab_follows_reject_rework_and_acceptance_again(production_api):  # noqa: F811
    """«На доработку» — «На доработке» (не «не измерено»); после доработки, нового годного замера и «Годен» — паспорт
    готов; «Допускается» («как есть») с годным замером — паспорт, не «брак»; выданный паспорт «Брак» не отнимает (второй тест)."""
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _coax_etk(None, "КБ61"), key="tab-rework", quantity=2)
    _hand(task, 2)
    caliper, analyser = _caliper(client), _instrument(client)
    first, second = (_item(_task_card(client, task), position) for position in (1, 2))
    assert _upload(client, task, analyser, BAD, 1, "sn1.csv").status_code == 200
    reworked = _decide(client, first["serial_id"], _card(client, first["serial_id"])["item"]["version"], "rework", reason="перепаять разъём")
    assert reworked.status_code == 200, reworked.text
    shown = _tab(client, first["factory_number"])   # изделие у монтажника до «Сдать после доработки»
    assert shown["status"] == "rework" and shown["pdf_url"] == "" and shown["reason"] != "не измерено"
    _at(1)
    _as({"myops": "edit", "production": "edit"}, name="Мастер")
    assert client.post(f"/api/production/my/serials/{first['serial_id']}/rework-done").status_code == 200
    _as(QUALITY)
    _at(2)
    assert _upload(client, task, analyser, GOOD, 1, "sn1-after.csv").status_code == 200
    done = _accept(client, first["serial_id"], caliper)
    assert done.status_code == 200, done.text
    accepted = _tab(client, first["factory_number"])
    assert accepted["status"] in ("ready", "accepted_open_box") and accepted["pdf_url"]
    # Второе изделие: брак без выданного паспорта — «Не принято ОТК», не «не измерено».
    _set_serial_status(second["serial_id"], "Брак")
    refused = _tab(client, second["factory_number"])
    assert refused["status"] == "rejected" and refused["pdf_url"] == ""


def test_a_conceded_item_keeps_its_passport_on_the_tab(production_api):  # noqa: F811
    """«Допускается» («Использовать как есть») после годного замера — паспорт (не «брак»); выдача — «Выдан»."""
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _coax_etk(None, "КБ62"), key="tab-conceded", quantity=1)
    _hand(task, 1)
    caliper, analyser = _caliper(client), _instrument(client)
    item = _item(_task_card(client, task), 1)
    serial_id = item["serial_id"]
    rejected = _decide(client, serial_id, _checked(client, serial_id, caliper), "reject",
                       defect_character="Трубка-маркер", defect_description="вмятины от роликов")
    assert rejected.status_code == 200, rejected.text
    _minor_defect(serial_id)
    assert _upload(client, task, analyser, GOOD, 1, "sn1.csv").status_code == 200
    assert _tab(client, item["factory_number"])["status"] == "rejected"   # брак, замер есть — «Не принято ОТК»
    assert _dispose(client, serial_id, "Акт 09.12-2").status_code == 200
    conceded = _tab(client, item["factory_number"])
    assert conceded["status"] in ("ready", "accepted_open_box", "issued") and conceded["pdf_url"]
    assert _pdf(client, task, 1).status_code == 200   # первая выдача PDF кладёт паспорт в архив
    assert _tab(client, item["factory_number"])["status"] == "issued"
    # Выданный паспорт остаётся «Выдан», даже если изделие потом помечено браком (архив не теряется).
    _set_serial_status(serial_id, "Брак")
    assert _tab(client, item["factory_number"])["status"] == "issued"
