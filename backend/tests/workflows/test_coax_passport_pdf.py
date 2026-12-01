"""«Паспорт качества» PDF в виде Fraxis (владелец 01.12.2026: «печатный документ в нашем дизайне», «дизайн как на PL / DN»)
и электронный паспорт изделия по QR `/p/<заводской №>?k=<подпись>`."""

from io import BytesIO
from urllib.parse import quote

import pytest
from pypdf import PdfReader

from app.main import app
from app.shared.http_auth import authenticated_principal
from app.shared.public_url import item_passport_path, item_passport_url, public_settings
from app.workflows import coax_public_passport as public_api
from tests.production.test_api import production_api  # noqa: F401
from tests.workflows.test_coax_passport_form_api import _CardRefs, _config
from tests.workflows.test_coax_vswr_api import BAD, _as, _body, _both, _card, _drop_refs, _instrument, _launch

PASS = _both([(1, 1.05), (1000, 1.10), (2400, 1.30), (3000, 1.20)])
PASS_AGAIN = _both([(1, 1.05), (1000, 1.10), (2400, 1.25), (3000, 1.20)])

TEST_SECRET = "test-only-item-passport-key-do-not-deploy-12345"


@pytest.fixture(autouse=True)
def configured(monkeypatch, tmp_path):
    monkeypatch.setenv("ERP_PUBLIC_BASE_URL", "https://erp.example.test")
    monkeypatch.setenv("ERP_PASSPORT_SECRET", TEST_SECRET)
    monkeypatch.setattr(public_api, "PUBLIC_PASSPORT_LIMITS", public_api.PublicPassportLimits(tmp_path / "limits"))


def _text(content: bytes) -> str:
    return "\n".join(page.extract_text() for page in PdfReader(BytesIO(content)).pages)


def _measured(client, *, measure=True, content=None):
    """Задание сборки RG-316 с нормой КСВН 1,3 из ЭТК; первое изделие измерено (годно), заказчик — из плана."""
    from datetime import datetime

    from app.modules.production.plan import PlanProjectSnapshot

    _as({"quality": "edit", "production": "edit"})
    app.state.references_uow_factory = lambda: _CardRefs()
    try:
        card = _card(None, config=_config())
        task, instrument = _launch(client, card, key=f"passport-pdf-{measure}-{content is None}"), _instrument(client)
        with app.state.production_uow_factory() as uow:
            uow.plan_projects.replace((PlanProjectSnapshot(project="591К.3", customer="ООО «Ромашка»",
                                                           imported_at=datetime(2026, 9, 1)),))
            uow.commit()
        if measure:
            recorded = client.post("/api/production/vswr", json=_body(task, instrument, content or PASS,
                                                                       band_from_mhz=1000, band_to_mhz=3000))
            assert recorded.status_code == 200, recorded.text
        passport = client.get(f"/api/production/vswr/tasks/{task['id']}/serials/1/passport")
        assert passport.status_code == 200, passport.text
        pdf = client.get(f"/api/production/vswr/tasks/{task['id']}/serials/1/passport.pdf")
    finally:
        _drop_refs()
    return task, passport.json(), pdf, instrument


def _anonymous():
    app.dependency_overrides.pop(authenticated_principal, None)


def test_pdf_carries_the_factory_number_norm_measured_vswr_and_the_qr_link(production_api):  # noqa: F811
    client, _ = production_api
    _task, passport, response, _instrument_ = _measured(client)
    factory = passport["product"]["factory_number"]
    assert factory and factory.startswith("FRX.")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/pdf"
    text = _text(response.content)
    # ГОСТ Р 2.610-2019, разд. 8: «Паспорт», обозначение «<изделие> ПС», разделы 1–7, свидетельство о приёмке.
    designation = factory.rsplit(".", 1)[0]
    assert "Паспорт" in text and f"{designation} ПС" in text and factory in text
    for section in ("1 ОСНОВНЫЕ СВЕДЕНИЯ ОБ ИЗДЕЛИИ", "2 ОСНОВНЫЕ ТЕХНИЧЕСКИЕ ДАННЫЕ", "3 СВИДЕТЕЛЬСТВО О ПРИЁМКЕ",
                    "4 РЕСУРСЫ, СРОКИ СЛУЖБЫ И ХРАНЕНИЯ, ГАРАНТИИ ИЗГОТОВИТЕЛЯ", "5 СВИДЕТЕЛЬСТВО ОБ УПАКОВЫВАНИИ",
                    "6 СВЕДЕНИЯ ОБ УТИЛИЗАЦИИ", "7 ОСОБЫЕ ОТМЕТКИ"):
        assert section in text, section
    assert "признано годным для эксплуатации" in text
    # Норма — «просто максимум без лишнего» (владелец 01.12): две строки, вверх до 0,05 (норма ЭТК 1,51 → «1,55»);
    # основание нормы — только в свойствах PDF.
    flat = " ".join(text.split())
    assert "КСВН, не более 1,55" in flat and "Диапазон частот" in flat and "по комплектующим" not in flat
    assert "по комплектующим, СТО ФРАК-002-2026 п. 13.2" in PdfReader(BytesIO(response.content)).metadata.subject
    assert "1,300 (наибольший, на 2,4 ГГц), норма ≤ 1,55, запас 0,250 — Годно" in flat
    assert "Диапазон рабочих частот" not in flat
    # Комплект поставки, гарантии с исключениями, транспортирование и хранение — как в паспортах кабельных сборок Планара.
    assert "Комплект поставки" in flat and "Гарантия не распространяется" in flat and "Транспортирование" in flat
    assert "1 22.09.2026 Первая выдача" in flat
    assert "ООО «Ромашка»" in text and "ИНН 5040191181" in text
    # QR и подпись под ним ведут на электронный паспорт; номер задания «ПЗ-…» в паспорте не печатается.
    assert passport["public_url"] == item_passport_url(factory)
    assert passport["public_url"].startswith("https://erp.example.test/p/FRX.") and "?k=" in passport["public_url"]
    assert passport["product"]["task_number"] not in text


def _archive(factory):
    from sqlalchemy import select

    from app.modules.production.passport_documents import ProductionPassportDocumentRow
    with factory() as uow:
        return [(row.version, row.basis_key, row.factory_number, row.pdf) for row in uow.session.scalars(
            select(ProductionPassportDocumentRow).order_by(ProductionPassportDocumentRow.version))]


def test_a_reprint_returns_the_archived_pdf_and_a_new_measurement_adds_a_version(production_api):  # noqa: F811
    client, _ = production_api
    task, passport, first, instrument = _measured(client)
    factory = app.state.production_uow_factory
    archived = _archive(factory)
    assert [(version, key) for version, key, *_ in archived] == [(1, passport["checks"][0]["measurement"]["id"])]
    assert archived[0][2] == passport["product"]["factory_number"] and archived[0][3] == first.content
    # Перепечатка — те же байты из архива, даже когда данные для листа уже другие (заказчик сменился).
    from app.modules.production.plan import PlanProjectSnapshot
    from datetime import datetime
    with factory() as uow:
        uow.plan_projects.replace((PlanProjectSnapshot(project="591К.3", customer="ООО «Другой»",
                                                       imported_at=datetime(2026, 9, 2)),))
        uow.commit()
    url = f"/api/production/vswr/tasks/{task['id']}/serials/1/passport.pdf"
    again = client.get(url)
    assert again.status_code == 200 and again.content == first.content and len(_archive(factory)) == 1
    assert "ООО «Ромашка»" in _text(again.content)
    # Новый замер — новая версия паспорта; первая остаётся в архиве.
    app.state.references_uow_factory = lambda: _CardRefs()
    try:
        recorded = client.post("/api/production/vswr", json=_body(task, instrument, PASS_AGAIN, name="sn1-again.csv",
                                                                   band_from_mhz=1000, band_to_mhz=3000))
        assert recorded.status_code == 200, recorded.text
        third = client.get(url)
    finally:
        _drop_refs()
    assert third.status_code == 200 and third.content != first.content
    archived = _archive(factory)
    assert [version for version, *_ in archived] == [1, 2] and archived[0][3] == first.content
    assert "ООО «Другой»" in _text(third.content)
    third_text = " ".join(_text(third.content).split())
    assert "Первая выдача" in third_text and "2 22.09.2026 Повторная выдача: новый замер КСВН" in third_text


def test_a_rejected_item_is_not_archived(production_api):  # noqa: F811
    client, _ = production_api
    _task, passport, response, _instrument_ = _measured(client, content=BAD)
    assert passport["checks"][0]["verdict"] == "fail"
    assert response.status_code == 200 and _archive(app.state.production_uow_factory) == []


def test_no_pdf_before_a_measurement(production_api):  # noqa: F811
    client, _ = production_api
    _task, _passport, response, _instrument_ = _measured(client, measure=False)
    assert response.status_code == 409 and "после замера" in response.json()["detail"]


def test_public_page_shows_only_the_allowed_fields(production_api):  # noqa: F811
    client, _ = production_api
    task, passport, _pdf, _instrument_ = _measured(client)
    factory = passport["product"]["factory_number"]
    _anonymous()
    page = client.get(item_passport_path(factory, public_settings()))
    assert page.status_code == 200, page.text
    html = page.text
    for shown in (factory, "Кабель ВЧ", "591K.3", "ООО «Ромашка»", "не более 1,55", "1,30", "Годно", "22.09.2026",
                  "Arinst VNA-DL", "ПВ-2026-17", "01.09.2027", "Скачать PDF"):
        assert shown in html, shown
    for hidden in (task["id"], task["number"], passport["product"]["serial_number"], "ВАЦ-01", "Контролёр",
                   passport["etk"]["techcard_id"], "цена", "price"):
        assert hidden not in html, hidden
    assert page.headers["x-robots-tag"] == "noindex, nofollow" and page.headers["cache-control"] == "no-store"
    pdf = client.get(item_passport_path(factory, public_settings(), pdf=True))
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
    assert factory in _text(pdf.content)


def test_unknown_number_wrong_signature_or_no_number_is_a_russian_404(production_api):  # noqa: F811
    client, _ = production_api
    _task, passport, _pdf, _instrument_ = _measured(client)
    factory = passport["product"]["factory_number"]
    _anonymous()
    unknown = client.get(item_passport_path("FRX.999К.1.КБ1.1", public_settings()))
    assert unknown.status_code == 404 and "Паспорт изделия не найден" in unknown.text
    forged = client.get(f"/p/{quote(factory, safe='.')}?k=" + "A" * 32)
    assert forged.status_code == 404 and "не найден" in forged.text
    unsigned = client.get(f"/p/{quote(factory, safe='.')}")
    assert unsigned.status_code == 404
    # СИ-паспорта /p/<uuid>.<подпись> обслуживает прежний маршрут.
    assert client.get("/p/" + "0" * 32 + "." + "A" * 32).status_code == 404


def test_passports_tab_lists_projects_and_items_without_task_numbers(production_api):  # noqa: F811
    client, _ = production_api
    task, passport, _pdf, _instrument_ = _measured(client)
    _as({"quality": "view"})   # ОТК на просмотр: видит и печатает, права правки не нужно
    listed = client.get("/api/production/passports")
    assert listed.status_code == 200, listed.text
    assert listed.json()["projects"] == [{"project": "591K.3", "customer": "ООО «Ромашка»", "items": 3, "passports": 1,
                                          "issued": 1, "last_date": "2026-09-22"}]
    card = client.get("/api/production/passports/project", params={"project": "591K.3"})
    assert card.status_code == 200, card.text
    body = card.json()
    assert [kb["item"] for kb in body["kbs"]] == ["КБ1"]
    items = body["kbs"][0]["items"]
    first, second = items[0], items[1]
    assert first["factory_number"] == passport["product"]["factory_number"] and first["status"] == "issued"
    assert first["version"] == 1 and first["public_url"] == passport["public_url"]
    assert second["status"] == "unmeasured" and second["reason"] == "не измерено" and second["pdf_url"] == ""
    text = card.text
    assert task["number"] not in text and "ПЗ-" not in text
    printed = client.get(first["pdf_url"])
    assert printed.status_code == 200 and printed.content == _pdf.content
    _as({"warehouse": "view"})
    assert client.get("/api/production/passports").status_code == 403
    assert client.get(first["pdf_url"]).status_code == 403


def test_passports_tab_tells_a_rejected_item(production_api):  # noqa: F811
    client, _ = production_api
    _measured(client, content=BAD)
    items = client.get("/api/production/passports/project", params={"project": "591K.3"}).json()["kbs"][0]["items"]
    assert items[0]["status"] == "rejected" and items[0]["reason"] == "не принято ОТК" and items[0]["pdf_url"] == ""
    assert client.get("/api/production/passports/project", params={"project": "000"}).status_code == 404


def test_an_item_on_the_border_gets_only_a_draft_and_is_never_archived():
    """Три зоны, как у стенда ВАЦ (СТО ФРАК-002-2026 п. 13.3): «на границе» — черновик «требуется перемер», без
    «признано годным» и без записи в архив."""
    from app.workflows.coax_passport_archive import passport_basis, passport_status
    from app.workflows.coax_passport_pdf import coax_passport_pdf

    check = {"kind": "vswr", "title": "КСВН по ВАЦ", "verdict": "border", "verdict_name": "На границе допуска",
             "inspected_at": "2026-12-01T12:00:00+03:00",
             "measurement": {"id": "m1", "attempt": 1, "max_vswr": 1.452, "max_vswr_mhz": 3641.7,
                             "band_mhz": [10, 6000], "decision": {"status": "border", "uncertainty": 0.0264},
                             "trace": [{"mhz": 10, "vswr": 1.01}, {"mhz": 3641.7, "vswr": 1.452}, {"mhz": 6000, "vswr": 1.2}]}}
    passport = {"product": {"name": "Кабельная сборка", "factory_number": "FRX.831К.КБ2.3", "project": "831К.1"},
                "etk": {}, "norm": {"status": "ok", "vswr_max": 1.44, "band_mhz": [10, 6000]}, "checks": [check],
                "inspected_at": "2026-12-01T12:00:00+03:00", "certificate": {"made_on": "2026-12-01"}}
    text = " ".join(_text(coax_passport_pdf(passport)).split())
    assert "ЧЕРНОВИК" in text and "требуется перемер" in text and "решение о приёмке не принято" in text
    assert "признано годным" not in text and "Первая выдача" not in text
    assert "1,452 (наибольший, на 3,642 ГГц) — На границе допуска (норма ± U ВАЦ, U ±0,026)" in text
    assert passport_basis(passport) is None and passport_status("FRX.831К.КБ2.3", passport) == "на границе — требуется перемер"


def test_the_written_norm_is_rounded_up_to_005():
    """Владелец 01.12.2026: норма КСВН в паспорте — вверх до 0,05 («≤ 1,45», не 1,44); годное изделие никогда не
    оказывается выше написанной нормы."""
    from app.workflows.coax_passport_pdf import norm_line, written_norm

    assert [written_norm(value) for value in (1.44, 1.45, 1.3, 1.51, 1.2, 1.4001)] == [1.45, 1.45, 1.3, 1.55, 1.2, 1.45]
    assert written_norm(None) is None
    assert norm_line({"status": "ok", "vswr_max": 1.44, "band_mhz": [10, 6000]}).startswith(
        "не более 1,45 в полосе 10 МГц – 6 ГГц")
