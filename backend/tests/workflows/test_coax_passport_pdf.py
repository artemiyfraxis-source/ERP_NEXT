"""«Паспорт качества» PDF в виде Fraxis (владелец 01.12.2026: «печатный документ в нашем дизайне», «дизайн как на PL / DN»)
и электронный паспорт изделия по QR `/p/<заводской №>?k=<подпись>`."""

from io import BytesIO
from uuid import UUID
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


def _accept(task, position=1, status="Принято ОТК"):
    """Решение ОТК по изделию: статус серийного номера (как после приёмки ОТК, 0224)."""
    from sqlalchemy import update

    from app.modules.production.infrastructure import ProductionSerialRow
    with app.state.production_uow_factory() as uow:
        uow.session.execute(update(ProductionSerialRow).where(
            ProductionSerialRow.task_id == UUID(task["id"]), ProductionSerialRow.position == position).values(status=status))
        uow.commit()


def _measured(client, *, measure=True, content=None, accept=True):
    """Задание сборки RG-316 с нормой КСВН 1,3 из ЭТК; первое изделие измерено (годно) и принято ОТК, заказчик — из
    плана."""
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
            if accept and content is None:
                _accept(task)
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
    # Номер паспорта — свой у изделия (владелец 01.12.2026): «ПС.» + заводской номер без «FRX.».
    designation = "ПС." + factory.removeprefix("FRX.")
    assert "Паспорт" in text and designation in text and factory in text
    assert f"паспорт {designation} — 1 экз." in " ".join(text.split())
    # Внизу листа — только «Стр. N из M» (владелец 01.12.2026).
    assert "Fraxis ERP" not in text and "Стр. 1 из 2" in text
    # Владелец 01.12.2026: «5 и 7 пункт убрать» — без упаковывания и «Особых отметок», нумерация подряд.
    for section in ("1 ОСНОВНЫЕ СВЕДЕНИЯ ОБ ИЗДЕЛИИ", "2 ОСНОВНЫЕ ТЕХНИЧЕСКИЕ ДАННЫЕ", "3 СВИДЕТЕЛЬСТВО О ПРИЁМКЕ",
                    "4 РЕСУРСЫ, СРОКИ СЛУЖБЫ И ХРАНЕНИЯ, ГАРАНТИИ ИЗГОТОВИТЕЛЯ", "5 СВЕДЕНИЯ ОБ УТИЛИЗАЦИИ"):
        assert section in text, section
    assert "УПАКОВЫВАНИИ" not in text and "ОСОБЫЕ ОТМЕТКИ" not in text
    # Раздел 3 — редакция владельца 02.12.2026.
    joined = " ".join(text.split())
    assert ("ООО «ЗЭП «ФРАКСИС» изготовило кабельную сборку" in joined and "по чертежу и техническим характеристикам заказчика" in joined
            and "ОТК подтверждает соответствие сборки требованиям чертежа" in joined and "IPC/WHMA-A-620E, класс 3" in joined)
    # Норма — «просто максимум без лишнего» (владелец 01.12): до ближайших 0,05 (норма ЭТК 1,51 → «1,50»); основание
    # нормы — только в свойствах PDF. Итог — «пик, норма, решение» без «запаса».
    flat = " ".join(text.split())
    assert "КСВН, не более 1,50" in flat and "Диапазон частот" in flat and "по комплектующим" not in flat
    assert "по комплектующим, СТО ФРАК-002-2026 п. 13.2" in PdfReader(BytesIO(response.content)).metadata.subject
    assert "КСВН пик 1,30 (на 2,40 ГГц), норма ≤ 1,50 Годно Не годно" in flat and "запас" not in flat
    # Средство измерений простым текстом, без инвентарного номера.
    assert "Векторный анализатор цепей Arinst VNA-DL, поверка до 01.09.2027 (свидетельство № ПВ-2026-17)." in flat
    assert "ВАЦ-01" not in flat
    # Начальник ОТК не задан — место «М.П.» пустое, строки начальника пустые; подписи с двух сторон одинаковые.
    assert "М.П. (штамп ОТК)" in flat and "ПРИНЯТО" not in flat and "Расшифровка" not in flat
    assert "Диапазон рабочих частот" not in flat
    # Комплект поставки, гарантии с исключениями, транспортирование и хранение — как в паспортах кабельных сборок Планара.
    assert "Комплект поставки" in flat and "4.4 Повреждения и нарушения условий обращения." in flat
    assert "4.1 Гарантии изготовителя. ООО «ЗЭП «ФРАКСИС» изготавливает кабельную сборку " in flat
    assert "4.6 Рекламации." in flat and "п. 8.5.4 ГОСТ Р ИСО 9001-2015" in flat
    assert "Лист регистрации изменений" not in flat and "Первая выдача" not in flat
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
    # Новый замер (изделие вернули в работу) и новое решение ОТК — новая версия паспорта; первая остаётся в архиве.
    _accept(task, status="В работе")
    app.state.references_uow_factory = lambda: _CardRefs()
    try:
        recorded = client.post("/api/production/vswr", json=_body(task, instrument, PASS_AGAIN, name="sn1-again.csv",
                                                                   band_from_mhz=1000, band_to_mhz=3000))
        assert recorded.status_code == 200, recorded.text
        _accept(task)
        third = client.get(url)
    finally:
        _drop_refs()
    assert third.status_code == 200 and third.content != first.content
    archived = _archive(factory)
    assert [version for version, *_ in archived] == [1, 2] and archived[0][3] == first.content
    assert "ООО «Другой»" in _text(third.content)


def test_reissue_adds_a_version_for_the_same_measurement_and_the_download_serves_it(production_api):  # noqa: F811
    from sqlalchemy import select

    from app.shared.persistence import AuditEventRow

    client, _ = production_api
    task, passport, first, _instrument_ = _measured(client)
    factory = app.state.production_uow_factory
    base = f"/api/production/vswr/tasks/{task['id']}/serials/1/passport"
    measurement = passport["checks"][0]["measurement"]["id"]
    # Причина обязательна.
    assert client.post(base + "/reissue", json={}).status_code == 422
    assert client.post(base + "/reissue", json={"reason": "   "}).status_code == 422
    assert len(_archive(factory)) == 1
    # Построитель «починили» — другой PDF; перевыпуск кладёт его версией 2 по тому же замеру.
    from app.workflows import coax_passport_archive as archive
    real = archive.passport_pdf
    archive.passport_pdf = lambda data, **kwargs: real(data, **kwargs) + b" %fixed-renderer"
    try:
        done = client.post(base + "/reissue", json={"reason": "Графики вне полосы"})
    finally:
        archive.passport_pdf = real
    assert done.status_code == 200, done.text
    assert done.json()["old_version"] == 1 and done.json()["new_version"] == 2
    archived = _archive(factory)
    assert [(version, key) for version, key, *_ in archived] == [(1, measurement), (2, measurement + "#r2")]
    assert archived[0][3] == first.content and archived[1][3] != first.content
    served = client.get(base + ".pdf")
    assert served.status_code == 200 and served.content == archived[1][3]
    with factory() as uow:
        from app.modules.production.passport_documents import ProductionPassportDocumentRow

        row = uow.session.scalar(select(ProductionPassportDocumentRow).where(ProductionPassportDocumentRow.version == 2))
        assert row.measurement_id is not None and str(row.measurement_id) == measurement
        [event] = [(row.actor_name, row.details) for row in uow.session.scalars(select(AuditEventRow).where(
            AuditEventRow.event_type == "production.passport_reissued"))]
    assert event[0] == "Контролёр" and event[1]["reason"] == "Графики вне полосы"
    assert (event[1]["old_version"], event[1]["new_version"]) == ("1", "2")
    # Ещё раз — версия 3, ключ «#r3», старые остаются.
    again = client.post(base + "/reissue", json={"reason": "Ещё раз"})
    assert again.status_code == 200 and again.json()["new_version"] == 3
    assert [key for _version, key, *_ in _archive(factory)] == [measurement, measurement + "#r2", measurement + "#r3"]
    # Реестр «Паспорта» показывает последнюю версию.
    [kb] = client.get("/api/production/passports/project", params={"project": "591K.3"}).json()["kbs"]
    assert kb["items"][0]["version"] == 3 and kb["items"][0]["reissuable"] is True
    _as({"quality": "view", "production": "edit"})   # права на правку ОТК нет — кнопки нет
    [kb] = client.get("/api/production/passports/project", params={"project": "591K.3"}).json()["kbs"]
    assert kb["items"][0]["reissuable"] is False


def test_reissue_is_refused_without_an_archived_passport_and_for_a_wrong_role(production_api):  # noqa: F811
    client, _ = production_api
    task, _passport, _first, _instrument_ = _measured(client, accept=False)
    base = f"/api/production/vswr/tasks/{task['id']}/serials/1/passport/reissue"
    refused = client.post(base, json={"reason": "Графики"})
    assert refused.status_code == 409 and "не принято ОТК" in refused.json()["detail"]
    assert _archive(app.state.production_uow_factory) == []
    _accept(task)
    assert client.get(base.removesuffix("/reissue") + ".pdf").status_code == 200
    _as({"quality": "view", "production": "edit"})
    denied = client.post(base, json={"reason": "Графики"})
    assert denied.status_code == 403 and len(_archive(app.state.production_uow_factory)) == 1


def test_reissue_gates_conflicts_and_versions(production_api):  # noqa: F811
    from datetime import datetime, timezone

    from sqlalchemy.exc import IntegrityError

    from app.modules.production import passport_documents as module
    from app.workflows.coax_passport_archive import CONFLICT

    client, _ = production_api
    task, passport, _first, _instrument_ = _measured(client)
    factory = app.state.production_uow_factory
    base = f"/api/production/vswr/tasks/{task['id']}/serials/1/passport/reissue"
    # Нет такого изделия — 404, а не 500.
    assert client.post(base.replace("/serials/1/", "/serials/99/"), json={"reason": "x"}).status_code == 404
    # Изделие больше не принято ОТК — условия первой выдачи не выполнены, перевыпуска нет.
    _accept(task, status="В работе")
    refused = client.post(base, json={"reason": "x"})
    assert refused.status_code == 409 and "не принято ОТК" in refused.json()["detail"] and len(_archive(factory)) == 1
    _accept(task)
    # Гонка (двойной щелчок): UNIQUE на флаше — 409 «уже перевыпускается», не 500; в архиве по-прежнему одна версия.
    real = module.SqlAlchemyPassportDocumentRepository.reissue

    def racing(self, **kwargs):
        raise IntegrityError("insert", {}, Exception("uq_production_passport_version"))

    module.SqlAlchemyPassportDocumentRepository.reissue = racing
    try:
        raced = client.post(base, json={"reason": "x"})
    finally:
        module.SqlAlchemyPassportDocumentRepository.reissue = real
    assert raced.status_code == 409 and raced.json()["detail"] == CONFLICT and len(_archive(factory)) == 1
    # Версия — max по изделию, даже когда перевыпускаемое основание не самое новое.
    serial_id = None
    with factory() as uow:
        serial_id = uow.serials.by_position(UUID(task["id"]), 1).id
    with factory() as uow:
        measurement = uow.passport_documents.versions(serial_id)[0].basis_key
        uow.passport_documents.issue(serial_id=serial_id, measurement_id=None, basis_key="sample:other",
                                     factory_number=passport["product"]["factory_number"], file_name="x.pdf",
                                     pdf=b"%PDF-other", issued_at=datetime(2026, 12, 3, tzinfo=timezone.utc), issued_by="t")
        old, new = uow.passport_documents.reissue(serial_id=serial_id, basis_key=measurement, pdf=b"%PDF-new",
                                                  issued_at=datetime(2026, 12, 4, tzinfo=timezone.utc), issued_by="t")
        assert (old.version, new.version) == (1, 3) and new.basis_key == measurement + "#r2"


def test_a_rejected_item_is_not_archived(production_api):  # noqa: F811
    client, _ = production_api
    _task, passport, response, _instrument_ = _measured(client, content=BAD)
    assert passport["checks"][0]["verdict"] == "fail"
    # QUALITY-22: не принятому ОТК (тем более негодному) паспорта нет — 409, в архиве пусто.
    assert response.status_code == 409 and _archive(app.state.production_uow_factory) == []


def test_no_pdf_before_a_measurement(production_api):  # noqa: F811
    client, _ = production_api
    _task, _passport, response, _instrument_ = _measured(client, measure=False)
    assert response.status_code == 409 and "после приёмки ОТК" in response.json()["detail"]


def test_public_page_shows_only_the_allowed_fields(production_api):  # noqa: F811
    client, _ = production_api
    task, passport, _pdf, _instrument_ = _measured(client)
    factory = passport["product"]["factory_number"]
    _anonymous()
    page = client.get(item_passport_path(factory, public_settings()))
    assert page.status_code == 200, page.text
    html = page.text
    for shown in (factory, "Кабель ВЧ", "591K.3", "ООО «Ромашка»", "не более 1,50", "1,30", "Годно", "22.09.2026",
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
    [row] = listed.json()["projects"]
    assert row.pop("numbers")   # заводские номера — для поиска во вкладке, не для показа
    assert [row] == [{"project": "591K.3", "customer": "ООО «Ромашка»", "items": 3, "passports": 1,
                      "issued": 1, "last_issued": "2026-09-22"}]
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
                "etk": {}, "norm": {"status": "ok", "vswr_max": 1.45, "band_mhz": [10, 6000]}, "checks": [check],
                "inspected_at": "2026-12-01T12:00:00+03:00", "certificate": {"made_on": "2026-12-01"}}
    text = " ".join(_text(coax_passport_pdf(passport)).split())
    assert "ЧЕРНОВИК" in text and "требуется перемер" in text and "решение о приёмке не принято" in text
    assert "признано годным" not in text and "Первая выдача" not in text
    assert "пик 1,452 (на 3,64 ГГц), норма ≤ 1,45 — На границе допуска (норма ± U ВАЦ, U ±0,026)" in text
    assert passport_basis(passport) is None and passport_status("FRX.831К.КБ2.3", passport) == "на границе — требуется перемер"


def test_a_band_above_the_stand_top_is_stated_on_the_passport():
    """Owner 03.12.2026 (70К.26.20): measured up to the stand's 18 ГГц — the passport line says the rest is not checked."""
    from app.workflows.coax_passport_pdf import coax_passport_pdf

    check = {"kind": "vswr", "title": "КСВН по ВАЦ", "verdict": "pass", "verdict_name": "Годно",
             "inspected_at": "2026-12-08T12:00:00+03:00",
             "measurement": {"id": "m1", "attempt": 1, "max_vswr": 1.31, "max_vswr_mhz": 17200,
                             "band_mhz": [10, 18000], "decision": {"status": "pass", "uncertainty": 0.03},
                             "file_meta": {"stand_top_mhz": 18000, "norm_band_to_mhz": 26500,
                                           "stand_note": "Выше 18 ГГц не проверяется — предел стенда"},
                             "trace": [{"mhz": 10, "vswr": 1.01}, {"mhz": 17200, "vswr": 1.31}, {"mhz": 18000, "vswr": 1.2}]}}
    passport = {"product": {"name": "Кабельная сборка", "factory_number": "FRX.70К.26.20.1", "project": "70К.26"},
                "etk": {}, "norm": {"status": "ok", "vswr_max": 1.45, "band_mhz": [10, 26500]}, "checks": [check],
                "inspected_at": "2026-12-08T12:00:00+03:00", "certificate": {"made_on": "2026-12-08"}}
    text = " ".join(_text(coax_passport_pdf(passport)).split())
    assert "выше 18 ГГц не проверяется — предел стенда" in text


def test_the_passport_prints_the_norm_as_the_calculator_gave_it():
    """Норму до ближайших 0,05 округляет расчёт нормы (`coax_vswr.norm_step`); норма заказчика — как написана; паспорт
    сам не округляет."""
    from app.workflows.coax_passport_pdf import norm_line, written_norm

    assert [written_norm(value) for value in (1.45, 1.4, 1.37)] == [1.45, 1.4, 1.37]
    assert written_norm(None) is None
    assert norm_line({"status": "ok", "vswr_max": 1.45, "band_mhz": [10, 6000]}).startswith(
        "не более 1,45 в полосе 10 МГц – 6 ГГц")


def _v3_passport(*, approval=True, loss_db=2.14):
    """Паспорт v3 831К.КБ2.1 (владелец 01.12.2026): S11/S22 КСВН и S21/S12 |S| — пик затухания `loss_db` на 5,99 ГГц."""
    import math

    def trace(name, quantity, points):
        return {"name": name, "quantity": quantity, "trace": [{"mhz": mhz, "value": value} for mhz, value in points]}

    magnitude = 10 ** (-loss_db / 20)
    s21 = [(10, 0.993), (3000, 10 ** (-1.33 / 20)), (5991.7, magnitude), (6000, magnitude * 1.001)]
    passport = {
        "product": {"name": "Кабельная сборка", "factory_number": "FRX.831К.КБ2.1", "project": "831К.1", "length_m": 1.0,
                    "status": "Принято ОТК"},   # решение ОТК есть — лист с фразой о приёмке и подписями (QUALITY-22)
        "etk": {}, "inspected_at": "2026-12-01T12:00:00+03:00", "certificate": {"made_on": "2026-12-01"},
        "norm": {"status": "ok", "vswr_max": 1.45, "band_mhz": [10, 6000],
                 "loss": {"status": "ok", "loss_max_db": 2.3, "cable_db": 1.934, "connector_db": 0.294, "top_mhz": 6000}},
        "inspector": {"name": "Васильев А."},
        "checks": [{
            "kind": "vswr", "verdict": "pass", "verdict_name": "Годно", "inspected_at": "2026-12-01T12:00:00+03:00",
            "instrument": {"name": "Planar S50180", "instrument_type": "ВАЦ", "serial_number": "26030095",
                           "inventory_number": "СИ.002", "verification_due": "2027-08-20"},
            "calibration": {"kit": "АКМ ACM2520", "serial_number": "26140008", "date": "2026-12-01"}, "power_dbm": -5,
            "conditions": "поправка на переходы СИ.034 и СИ.035",
            "measurement": {"max_vswr": 1.384, "max_vswr_mhz": 3664.2, "band_mhz": [10, 6000], "points": 533,
                            "traces": [trace("S11", "vswr", [(10, 1.02), (3652.9, 1.36), (6000, 1.2)]),
                                       trace("S12", "magnitude", [(f, v * 0.9999) for f, v in s21]),
                                       trace("S21", "magnitude", s21),
                                       trace("S22", "vswr", [(10, 1.03), (3664.2, 1.384), (6000, 1.25)])]},
        }],
    }
    assert math.isclose(-20 * math.log10(magnitude), loss_db)
    if approval:
        passport["approval"] = {"head": "Касаточкин В.", "date": "2026-12-01"}
    return passport


def test_v3_result_block_norms_instrument_text_charts_and_the_otk_stamp():
    """Владелец 01.12.2026: итог «пик, норма» с флажком «Годно / Не годно» по КСВН и затуханию; норма затухания в
    разделе 2; средство — простым текстом без поправки на переходы; четыре крупных графика на второй странице; штамп ОТК
    «Принято» и одинаковые «ФИО / Подпись / Дата»."""
    from app.workflows.coax_passport_pdf import _acceptance_rows, chart_panels, coax_passport_pdf

    passport = _v3_passport()
    text = " ".join(_text(coax_passport_pdf(passport)).split())
    assert "КСВН, не более 1,45" in text and "Затухание, не более, дБ 2,3" in text
    assert "КСВН пик 1,38 (на 3,66 ГГц), норма ≤ 1,45 Годно Не годно" in text
    assert "Затухание пик 2,14 дБ (на 5,99 ГГц), норма ≤ 2,3 дБ Годно Не годно" in text
    # Решение — флажком в своём столбце (владелец 01.12.2026): ☑ Годно ☐ Не годно.
    results, _plain = _acceptance_rows(passport)
    assert [(label, options) for label, _value, options in results] == [
        ("КСВН", (("Годно", True), ("Не годно", False))), ("Затухание", (("Годно", True), ("Не годно", False)))]
    assert ("Векторный анализатор цепей Planar S50180, зав. № 26030095, поверка до 20.08.2027. Калибровка: АКМ ACM2520, "
            "зав. № 26140008, 01.12.2026. Мощность −5 дБм, 533 точки, 10 МГц – 6 ГГц.") in text
    for hidden in ("СИ.034", "СИ.035", "поправк", "СИ.002", "запас", "Расшифровка", "М.П. (штамп ОТК)"):
        assert hidden not in text, hidden
    assert "ОТК ПРИНЯТО ООО «ЗЭП «ФРАКСИС» 01.12.2026" in text and "Касаточкин В." in text
    assert text.count("ФИО") == 2 and text.count("Подпись") >= 2
    pages = [" ".join(page.extract_text().split()) for page in PdfReader(BytesIO(coax_passport_pdf(passport))).pages]
    # Владелец 01.12.2026: графики на всю ширину подряд — на первой странице КСВН обоих портов, на второй затухание,
    # разделы 4, 5 и подписи; ровно два листа.
    assert len(pages) == 2 and "КСВН, порт 1 (S11)" in pages[0] and "КСВН, порт 2 (S22)" in pages[0]
    assert "Затухание S21, дБ" in pages[1] and "Затухание S12, дБ" in pages[1]
    assert "НАЧАЛЬНИК ОТК" not in pages[0] and "4 РЕСУРСЫ" not in pages[0]
    assert pages[1].index("5 СВЕДЕНИЯ ОБ УТИЛИЗАЦИИ") < pages[1].index("КОНТРОЛЁР ОТК")
    assert "Лист регистрации изменений" not in " ".join(pages)
    panels = chart_panels(passport)
    assert [panel.title for panel in panels] == ["КСВН, порт 1 (S11)", "КСВН, порт 2 (S22)", "Затухание S21, дБ",
                                                 "Затухание S12, дБ"]
    assert [panel.norm for panel in panels] == [1.45, 1.45, 2.3, 2.3]
    assert panels[0].scale.ticks == [1.0, 1.1, 1.2, 1.3, 1.4, 1.5, 1.6]
    assert panels[2].scale.ticks == [0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0]
    # Затухание выше нормы — строка «Не годно»; начальника ОТК нет — пустое «М.П.».
    bad = _v3_passport(approval=False, loss_db=2.4)
    worse = " ".join(_text(coax_passport_pdf(bad)).split())
    assert "Затухание пик 2,40 дБ (на 5,99 ГГц), норма ≤ 2,3 дБ Годно Не годно" in worse
    assert _acceptance_rows(bad)[0][1][2] == (("Годно", False), ("Не годно", True))
    assert "М.П. (штамп ОТК)" in worse and "ПРИНЯТО" not in worse and "Касаточкин" not in worse


def test_cable_attenuation_row_is_the_makers_table_only():
    """«Затухание кабеля, дБ/м»: верхние точки таблицы изготовителя в полосе, на круглых ГГц; выше таблицы — ничего."""
    from app.modules.references.cable_structure import card_from_seed
    from app.workflows.coax_passport_form import electrical_rows, maker_attenuation_text

    points = [(150, 19.3), (900, 53.5), (1800, 77.2), (2000, 81.0), (2700, 105.2), (3000, 114.0)]
    card = card_from_seed({"name": "RG-58 C/U", "attenuation": [{"freq_mhz": f, "value": v, "unit": "dB/100m"}
                                                                for f, v in points]}, 0)
    assert maker_attenuation_text(card, 6000) == "0,81 (2 ГГц); 1,14 (3 ГГц)"
    assert maker_attenuation_text(card, 1000) == "0,19 (150 МГц); 0,54 (900 МГц)"
    assert maker_attenuation_text(None, 6000) == ""
    assert {"label": "Затухание кабеля, дБ/м", "value": "0,81 (2 ГГц); 1,14 (3 ГГц)"} in electrical_rows(card, {}, 6000)


def test_section_2_is_an_even_grid_in_the_owners_order():
    """Владелец 01.12.2026: «чтобы ровно было и отсортировать правильно» — электрические, конструкция, эксплуатация,
    по две пары в строке, без пустой половины; значения коротко."""
    from app.workflows.coax_passport_pdf import technical_grid

    def rows(*pairs):
        return [{"label": label, "value": value} for label, value in pairs]

    passport = _v3_passport()
    passport["certificate"].update(
        parameters=rows(("Разъём (сторона 1)", "SMA-male (SMA-C58P)"), ("Разъём (сторона 2)", "SMA-male (SMA-C58P)"),
                        ("Длина, м", "1,0"), ("Марка кабеля", "RG-58 C/U, Baltic Signal BS1889"),
                        ("Центральный проводник (материал)", "медь лужёная, 19×0,18"),
                        ("Центральный проводник (диаметр), мм", "0,92"), ("Изоляция (материал)", "ПЭ"),
                        ("Изоляция (диаметр), мм", "2,95"), ("Экран", "оплётка, лужёный омеднённый алюминий"),
                        ("Диаметр экрана, мм", "3,50"), ("Внешняя оболочка (материал)", "ПВХ, чёрный"),
                        ("Внешняя оболочка (диаметр), мм", "5,00")),
        mechanical=rows(("Мин. радиус изгиба кабеля, мм", "20 (однократный изгиб); 50 (многократный изгиб)")),
        climatic=rows(("Диапазон рабочей температуры кабеля, °C", "−60 … +70")),
        electrical=rows(("Волновое сопротивление, Ом", "50"), ("Затухание кабеля, дБ/м", "0,81 (2 ГГц); 1,14 (3 ГГц)"),
                        ("Погонная ёмкость, пФ/м", "101")))
    from app.shared.fraxis_document import FraxisPdf

    fits = FraxisPdf(form="test").grid_fits
    grid = technical_grid(passport, fits=fits)
    # Ревью 02.12.2026: группы «Сборка», «Соединители», «Кабель» — серым заголовком; единицы — только в подписи.
    assert [row if isinstance(row, str) else [label for label, _value, _bold in row] for row in grid] == [
        "Сборка", ["КСВН, не более", "Затухание, не более, дБ"], ["Диапазон частот, МГц", "Длина, мм"],
        ["Температура, °C"],
        "Соединители", ["Разъём (сторона 1)", "Разъём (сторона 2)"],
        "Кабель", ["Марка кабеля"], ["Импеданс, Ом", "Ёмкость, пФ/м"], ["Радиус однокр., мм", "Радиус многокр., мм"],
        ["Центр. проводник", "Ø жилы, мм"], ["Изоляция", "Ø изоляции, мм"], ["Экран (оплётка)", "Ø экрана, мм"],
        ["Оболочка", "Ø оболочки, мм"]]
    values = {label: value for row in grid if not isinstance(row, str) for label, value, _bold in row}
    assert values["Длина, мм"] == "1000" and values["Диапазон частот, МГц"] == "10 – 6000"
    assert values["Затухание, не более, дБ"] == "2,3" and values["Ø жилы, мм"] == "0,92"
    assert values["Центр. проводник"] == "медь луж. 19×0,18" and values["Оболочка"] == "ПВХ, чёрный"
    assert values["Экран (оплётка)"] == "луж. омедн. алюминий"
    assert (values["Радиус однокр., мм"], values["Радиус многокр., мм"]) == ("20", "50")
    assert not any(unit in value for value in values.values() for unit in (" мм", " дБ", " Ом", "Ø"))
    assert all(fits(value) for value in values.values())
    assert [label for row in grid if not isinstance(row, str) for label, _value, bold in row if bold] == [
        "КСВН, не более", "Затухание, не более, дБ", "Диапазон частот, МГц"]
    # Экран — от полного названия к короткому, первое помещающееся; без проверки места — полное.
    unchecked = {label: value for row in technical_grid(passport) if not isinstance(row, str) for label, value, _bold in row}
    assert unchecked["Экран (оплётка)"] == "лужёный омеднённый алюминий"


def test_a_loss_above_the_norm_makes_the_item_not_accepted():
    """0226 (владелец 01.12.2026): записанное стендом затухание «Не годно» — изделие не годно, как по КСВН: строка КСВН —
    «Годно» (решение по КСВН), строка затухания — «Не годно», приёмки, штампа и архива нет. Замер до 0226 (решения по
    затуханию нет) затуханием не бракуется: пик и норма печатаются без флажка."""
    from app.workflows.coax_passport_archive import passport_basis
    from app.workflows.coax_passport_pdf import _acceptance_rows
    from app.workflows.coax_vswr_api import _with_loss

    passport = _v3_passport(loss_db=2.4)
    check = passport["checks"][0]
    check["measurement"]["id"] = "6f1b6c1e-0000-4000-8000-000000000001"
    check.update(verdict="fail", verdict_name="Не годно", vswr_verdict="pass",
                 loss={"peak_db": 2.4, "peak_mhz": 5991.7, "norm_db": 2.3, "verdict": "fail"})
    assert passport_basis(passport) is None
    results, _plain = _acceptance_rows(passport)
    assert [options for _label, _value, options in results] == [
        (("Годно", True), ("Не годно", False)), (("Годно", False), ("Не годно", True))]
    text = " ".join(_text(coax_passport_pdf_of(passport)).split())
    assert "По результатам приёмки ОТК сборка требованиям не соответствует." in text and "ПРИНЯТО" not in text
    old = _v3_passport(loss_db=2.4)
    _with_loss(old["checks"][0], old["norm"]["loss"])
    assert old["checks"][0]["verdict"] == "pass" and old["checks"][0]["loss"]["verdict"] is None
    assert old["checks"][0]["loss"]["norm_db"] == 2.3 and round(old["checks"][0]["loss"]["peak_db"], 2) == 2.4


def coax_passport_pdf_of(passport):
    from app.workflows.coax_passport_pdf import coax_passport_pdf
    return coax_passport_pdf(passport)


def test_calibration_power_and_points_come_from_the_vna_session():
    """«Средство измерений» паспорта — из сеанса стенда ВАЦ, которым снят замер: АКМ и её заводской №, дата
    калибровки сеанса, мощность и точки профиля."""
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from uuid import uuid4

    from app.workflows.coax_vswr_api import _calibration

    session_id, acm_id = uuid4(), uuid4()
    session = SimpleNamespace(snapshot={"acm": {"id": str(acm_id), "serial": "26140008"}},
                              calibrated_at=datetime(2026, 12, 1, 7, 30, tzinfo=timezone.utc))
    uow = SimpleNamespace(session=SimpleNamespace(get=lambda _model, key: session if key == session_id else None),
                          instruments=SimpleNamespace(get=lambda key: SimpleNamespace(name="АКМ ACM2520", serial_number="")
                                                      if key == acm_id else None))
    meta = {"capture_settings": {"session_id": str(session_id), "power_dbm": -5, "points": 533}}
    assert _calibration(uow, meta) == (
        {"kit": "АКМ ACM2520", "serial_number": "26140008", "date": "2026-12-01"}, -5.0, 533)
    assert _calibration(uow, {}) == (None, None, None)


def test_the_head_of_otk_is_the_staff_member_with_that_job_title(production_api):  # noqa: F811
    """Начальник ОТК — сотрудник с должностью «Начальник ОТК»; подписывает принятое изделие датой контролёра,
    штамп ОТК «Принято» печатается; ФИО на листе — «Фамилия И.»."""
    from uuid import uuid4

    from app.modules.identity.infrastructure import IdentityUserRow
    from app.workflows.coax_passport_pdf import coax_passport_pdf

    client, _ = production_api
    task, passport, _pdf, _instrument_ = _measured(client)
    assert passport["approval"] is None
    with app.state.production_uow_factory() as uow:
        uow.session.add(IdentityUserRow(id=uuid4(), login="kasatochkin", email="kasatochkin@example.test",
                                        name="Касаточкин Василий", department="ОТК", role="staff",
                                        job_title=" Начальник  ОТК "))
        uow.commit()
    app.state.references_uow_factory = lambda: _CardRefs()
    try:
        again = client.get(f"/api/production/vswr/tasks/{task['id']}/serials/1/passport").json()
    finally:
        _drop_refs()
    assert again["approval"] == {"head": "Касаточкин Василий", "date": "2026-09-22"}
    text = " ".join(_text(coax_passport_pdf(again)).split())
    assert "ОТК ПРИНЯТО" in text and "Касаточкин В." in text and text.count("22.09.2026") >= 2



def test_the_passport_number_is_the_factory_number_with_the_ps_prefix():
    """Владелец 01.12.2026: «ПС.831К.КБ2.1» — «ПС.» + заводской номер без «FRX.»; файл архива — по нему."""
    from app.workflows.coax_passport_archive import passport_file_name
    from app.workflows.coax_passport_pdf import document_designation

    assert document_designation("FRX.831К.КБ2.1") == "ПС.831К.КБ2.1"
    assert document_designation(" frx.591К.3.КБ1.12 ") == "ПС.591К.3.КБ1.12"
    assert document_designation("") == "ПС"
    assert passport_file_name("FRX.831К.КБ2.1") == "Паспорт ПС.831К.КБ2.1.pdf"
    assert passport_file_name("ПЗ-0083-0001") == "Паспорт ПЗ-0083-0001.pdf"


def test_charts_go_one_per_row_two_on_the_first_page():
    """Все графики одной высоты; на первой странице — сколько помещается без потери высоты больше 10 %."""
    from app.workflows.coax_passport_pdf import PANEL_EXTRA, chart_split

    first, height = chart_split(4, 109.3, 168.4)
    assert first == 2 and height == pytest.approx(109.3 / 2 - PANEL_EXTRA)
    assert chart_split(4, 300, 300) == (3, 80.0)   # высота не больше 80 мм — на первой больше графиков
    assert chart_split(2, 10, 200)[0] == 0



def test_the_archive_takes_a_passport_only_after_the_otk_decision_and_never_from_an_anonymous_request(production_api):  # noqa: F811
    """Ревью #1081: в архив — только после решения ОТК по изделию; электронный паспорт без входа архив не пишет и PDF
    отдаёт только принятому изделию; штамп ОТК — тоже только после приёмки."""
    client, _ = production_api
    task, passport, first, _instrument_ = _measured(client, accept=False)
    factory = passport["product"]["factory_number"]
    # QUALITY-22: до решения ОТК PDF не выдаётся (409), а не печатается лист с «ОТК подтверждает».
    assert first.status_code == 409 and _archive(app.state.production_uow_factory) == []
    assert passport["approval"] is None and passport["passport_available"] is False
    _anonymous()
    page = client.get(item_passport_path(factory, public_settings()))
    assert page.status_code == 200 and "Скачать PDF" not in page.text
    assert client.get(item_passport_path(factory, public_settings(), pdf=True)).status_code == 404
    _accept(task)
    page = client.get(item_passport_path(factory, public_settings()))
    assert "Скачать PDF" in page.text
    public = client.get(item_passport_path(factory, public_settings(), pdf=True))
    assert public.status_code == 200 and _archive(app.state.production_uow_factory) == []
    _as({"quality": "view"})
    printed = client.get(f"/api/production/vswr/tasks/{task['id']}/serials/1/passport.pdf")
    assert printed.status_code == 200 and len(_archive(app.state.production_uow_factory)) == 1


def test_a_concurrent_issue_of_another_basis_takes_the_next_version(production_api):  # noqa: F811
    """Ревью #1081: выдача упёрлась в UNIQUE версии (параллельно выдали другое основание) — повтор, а не ошибка 500."""
    from app.modules.production import passport_documents as module
    from app.workflows.coax_passport_archive import issued_pdf
    from datetime import datetime, timezone

    client, _ = production_api
    task, passport, _pdf, _instrument_ = _measured(client)
    with app.state.production_uow_factory() as uow:
        serial = uow.serials.by_position(UUID(task["id"]), 1)
    real_issue = module.SqlAlchemyPassportDocumentRepository.issue
    calls = []

    def racing(self, **kwargs):
        calls.append(kwargs["basis_key"])
        if len(calls) == 1:   # другой запрос успел выдать своё основание той же версией
            real_issue(self, **{**kwargs, "basis_key": "sample:other"})
            self.session.flush()
            from sqlalchemy.exc import IntegrityError
            raise IntegrityError("insert", {}, Exception("uq_production_passport_version"))
        return real_issue(self, **kwargs)

    module.SqlAlchemyPassportDocumentRepository.issue = racing
    try:
        # Новое основание — выборка партии (без замера изделия).
        passport = {**passport, "checks": [], "vswr_sample": {"every": 3, "units": [
            {"position": 2, "verdict": "pass", "max_vswr": 1.2}]}}
        content, archived = issued_pdf(app.state.production_uow_factory, serial.id, passport, issued_by="test",
                                       now=datetime(2026, 12, 1, tzinfo=timezone.utc))
    finally:
        module.SqlAlchemyPassportDocumentRepository.issue = real_issue
    assert archived and content.startswith(b"%PDF") and len(calls) == 2


def test_the_otk_department_is_found_by_its_name_with_or_without_the_explanation():
    """На проде отдел называется «Отдел технического контроля (ОТК)» — это тоже отдел ОТК."""
    from app.workflows.coax_vswr_api import is_otk_department

    for name in ("ОТК", " отдел  ОТК ", "Отдел технического контроля", "Отдел технического контроля (ОТК)"):
        assert is_otk_department(name), name
    for name in ("Производственный отдел", "Отдел снабжения", "Склад", ""):
        assert not is_otk_department(name), name



def test_section_3_names_the_assembly_without_its_length_and_gives_the_length_in_mm():
    """Владелец 02.12.2026: «… изготовило кабельную сборку SMA-Male to SMA-Male RG58C/U длиной 1000 мм, обозначение
    FRX.831К.КБ2, заводской номер FRX.831К.КБ2.1, …»; у негодной — «сборка требованиям не соответствует»."""
    from app.workflows.coax_passport_pdf import acceptance_text, assembly_name

    assert assembly_name("Кабельная сборка SMA-Male to SMA-Male RG58C/U 1000mm") == "SMA-Male to SMA-Male RG58C/U"
    assert assembly_name("Кабель ВЧ") == "Кабель ВЧ"
    passport = {"product": {"name": "Кабельная сборка SMA-Male to SMA-Male RG58C/U 1000mm", "length_m": 1.0}}
    text = acceptance_text(passport, "FRX.831К.КБ2.1", True)
    assert text.startswith("ООО «ЗЭП «ФРАКСИС» изготовило кабельную сборку SMA-Male to SMA-Male RG58C/U длиной 1000 мм, "
                           "обозначение FRX.831К.КБ2, заводской номер FRX.831К.КБ2.1, по чертежу")
    assert "ОТК подтверждает соответствие" in text
    assert "сборка требованиям не соответствует" in acceptance_text(passport, "FRX.831К.КБ2.1", False)


def test_charts_and_peaks_stay_inside_the_measured_band():
    """Стенд качает 23–18000 МГц, замер заявлен на 1–6000: графики, шкалы и пики — только из полосы замера."""
    from app.workflows.coax_passport_pdf import chart_panels, coax_passport_pdf, loss_series, peak, vswr_series

    passport = _v3_passport()
    measurement = passport["checks"][0]["measurement"]
    measurement["band_mhz"] = [1, 6000]

    def stretch(name, extra):
        trace = next(item for item in measurement["traces"] if item["name"] == name)
        trace["trace"] = [{"mhz": 23, "value": trace["trace"][0]["value"]}, *trace["trace"],
                          *({"mhz": mhz, "value": value} for mhz, value in extra)]

    stretch("S11", [(10800, 2.02), (18000, 1.9)])
    stretch("S21", [(10800, 10 ** (-14 / 20)), (18000, 10 ** (-12 / 20))])
    stretch("S12", [(10800, 10 ** (-14 / 20))])
    check = passport["checks"][0]
    assert max(mhz for _label, points in vswr_series(check) for mhz, _value in points) <= 6000
    assert max(mhz for _label, points in loss_series(check) for mhz, _value in points) <= 6000
    assert peak(loss_series(check))[0] <= 6000
    panels = chart_panels(passport)
    assert all(mhz <= 6000 for panel in panels for mhz, _value in panel.points)
    assert panels[2].scale.maximum <= 3.0           # шкала затухания — по значениям в полосе, не до 14 дБ
    assert max(value for _mhz, value in panels[0].points) < 1.5
    assert "10,80 ГГц" not in " ".join(_text(coax_passport_pdf(passport)).split())
    # Без полосы — как раньше, все точки.
    del measurement["band_mhz"]
    assert max(mhz for _label, points in vswr_series(check) for mhz, _value in points) == 18000


_LONG_CRITERION = ("Проверить разделку кабеля под лупой; Проверить каждое паяное соединение: ГОСТ 23592-96, п. 4.5.19; "
                   "ГОСТ Р МЭК 61191-4-2019, п. 5.4.11.2; ГОСТ 3.1129-93, п. 6.3; по КД; IPC/WHMA-A-620E; "
                   "ГОСТ 23592-96, п. 4.5.19; ") + "Повторить осмотр каждого соединения и оболочки. " * 60


def _long_checklist_passport():
    passport = _v3_passport()
    passport["checklist"] = [
        {"title": "Внешний осмотр", "criterion": _LONG_CRITERION, "result": "pass", "tool": "Лупа; Лупа; Штангенциркуль"},
        {"title": "Маркировка", "criterion": "Маркировка читаема.", "result": "pass", "tool": "Визуально"}]
    return passport


def test_short_norm_keeps_unique_references_in_order_or_trims_the_first_sentence():
    from app.workflows.passport_sheet import short_norm, short_tools

    assert short_norm(_LONG_CRITERION) == ("ГОСТ 23592-96, п. 4.5.19; ГОСТ Р МЭК 61191-4-2019, п. 5.4.11.2; "
                                           "ГОСТ 3.1129-93, п. 6.3; по КД; IPC/WHMA-A-620E")
    assert short_norm("Маркировка читаема.") == "Маркировка читаема."
    assert short_norm("Слово " * 100).endswith("…") and len(short_norm("Слово " * 100)) <= 120
    assert short_tools("Лупа; лупа;\nШтангенциркуль") == "Лупа; Штангенциркуль"


def test_a_huge_checklist_criterion_does_not_blow_the_passport_up():
    passport = _long_checklist_passport()
    base = len(PdfReader(BytesIO(coax_passport_pdf_of(_v3_passport()))).pages)
    content = coax_passport_pdf_of(passport)
    assert len(PdfReader(BytesIO(content)).pages) <= max(base + 1, 3)
    text = " ".join(_text(content).split())
    assert "ГОСТ Р МЭК 61191-4-2019, п. 5.4.11.2" in text and "Повторить осмотр" not in text


def test_the_electronic_passport_shows_the_short_norm():
    passport = _long_checklist_passport() | {"kind": "item", "acceptance": {"mode": "items"}}
    view = public_api.public_item_passport(passport)
    html = public_api.public_item_passport_html(view, pdf_path="/x.pdf")
    assert "ГОСТ 3.1129-93, п. 6.3" in html and "Повторить осмотр" not in html


def test_a_pass_above_the_norm_shows_the_vna_uncertainty_and_a_held_pass_is_a_draft():
    """Review #1191: wherever a pass shows a peak above the norm, the U it was decided with follows («, U ВАЦ ±…»), as in
    the acceptance row; a pass held for the ОТК confirmation is a draft with its own reason, not «на границе»."""
    from app.workflows.coax_passport_archive import passport_status
    from app.workflows.coax_passport_pdf import allowance_text, draft_reason, is_draft, measured_text

    assert allowance_text(1.36, 1.35, 0.0273) == ", U ВАЦ ±0,027"
    assert allowance_text(1.34, 1.35, 0.0273) == "" and allowance_text(1.36, 1.35, None) == ""
    passport = {"norm": {"status": "ok", "vswr_max": 1.35}, "checks": [{"kind": "vswr", "verdict": "pass", "measurement": {
        "max_vswr": 1.36, "max_vswr_mhz": 3000, "decision": {"uncertainty": 0.0273}}}]}
    assert ", U ВАЦ ±0,027" in measured_text(passport)
    held = {"checks": [{"verdict": "held"}]}
    assert is_draft(held) and draft_reason(held)[0] == "ждёт подтверждения ОТК"
    assert draft_reason({"checks": [{"verdict": "border"}]})[0] == "на границе — требуется перемер"
    assert not is_draft(passport)
    assert passport_status("1", {"checks": [{"verdict": "held"}]}) == "ждёт подтверждения ОТК"


def test_a_band_above_the_stand_top_is_stated_on_the_public_e_passport():
    """Ревью #1261: электронный паспорт — заметка при вердикте и в строке «Диапазон частот»."""
    from app.workflows.coax_public_passport import public_item_passport, public_item_passport_html

    check = {"kind": "vswr", "title": "КСВН по ВАЦ", "verdict": "pass", "verdict_name": "Годно",
             "inspected_at": "2026-12-08T12:00:00+03:00",
             "measurement": {"id": "m1", "attempt": 1, "max_vswr": 1.31, "max_vswr_mhz": 17200, "band_mhz": [10, 18000],
                             "file_meta": {"stand_top_mhz": 18000, "stand_note": "Выше 18 ГГц не проверяется — предел стенда"},
                             "trace": [{"mhz": 10, "vswr": 1.01}, {"mhz": 17200, "vswr": 1.31}]}}
    passport = {"product": {"name": "Кабельная сборка", "factory_number": "FRX.70К.26.20.1", "project": "70К.26"},
                "etk": {}, "norm": {"status": "ok", "vswr_max": 1.45, "band_mhz": [10, 26500]}, "checks": [check],
                "inspected_at": "2026-12-08T12:00:00+03:00", "certificate": {"made_on": "2026-12-08"}}
    view = public_item_passport(passport)
    assert view["stand_note"] == "выше 18 ГГц не проверяется — предел стенда"
    html = public_item_passport_html(view, pdf_path="/p/x.pdf")
    assert html.count("выше 18 ГГц не проверяется — предел стенда") == 2   # at the verdict and in the band row


def test_an_item_outside_the_sample_states_the_stand_limit_of_its_sample():
    """Ревью #1261, «1 из N»: у изделия вне выборки своего замера нет — оговорку о пределе стенда несут образцы выборки,
    и её печатают паспорт PDF (раздел 5) и электронный паспорт."""
    from app.workflows.coax_passport_pdf import coax_passport_pdf, sample_stand_note
    from app.workflows.coax_public_passport import public_item_passport, public_item_passport_html

    note = "выше 18 ГГц не проверяется — предел стенда"
    sample = {"every": 3, "units": [
        {"position": 1, "factory_number": "FRX.70К.26.20.1", "verdict": "pass", "verdict_name": "Годно", "max_vswr": 1.31, "stand_note": note},
        {"position": 4, "factory_number": "FRX.70К.26.20.4", "verdict": "pass", "verdict_name": "Годно", "max_vswr": 1.29, "stand_note": note}]}
    assert sample_stand_note(sample) == note and sample_stand_note({"every": 3, "units": [{"stand_note": ""}]}) == ""
    passport = {"product": {"name": "Кабельная сборка", "factory_number": "FRX.70К.26.20.2", "project": "70К.26"},
                "etk": {}, "norm": {"status": "ok", "vswr_max": 1.45, "band_mhz": [10, 26500]}, "checks": [],
                "vswr_sample": sample, "inspected_at": "2026-12-08T12:00:00+03:00", "certificate": {"made_on": "2026-12-08"}}
    assert note in " ".join(_text(coax_passport_pdf(passport)).split())
    view = public_item_passport(passport)
    assert view["stand_note"] == note and view["decision"].startswith("Годно по выборке партии")
    assert note in public_item_passport_html(view, pdf_path="/p/x.pdf")


def _register_item(**fields):
    from datetime import datetime
    from uuid import uuid4

    from app.modules.production.passport_documents import RegisterItem

    base = dict(task_id=uuid4(), project="716К.1", item="КБ1", name="", techcard_id=None, techcard_revision=None, position=1,
                factory_number="FRX.716К.1.КБ1.2", verdict=None, measured_at=None, document=None)
    return RegisterItem(**{**base, **fields})


def test_a_rejected_or_reworked_item_shows_the_otk_decision_not_unmeasured():
    """Q9: брак и «На доработке» — решение ОТК, а не «не измерено»; выданный паспорт остаётся «Выдан»."""
    from types import SimpleNamespace

    from app.modules.production.qc_items import VswrWitness
    from app.workflows import coax_passports_api as api

    unmeasured = VswrWitness(1, "FRX.716К.1.КБ1.2", True, None, False, False)
    assert api._status(_register_item(status="Брак"), unmeasured) == "rejected"
    assert api._status(_register_item(status="Брак"), None) == "rejected"
    assert api._status(_register_item(status="На доработке"), unmeasured) == "rework"
    assert api._status(_register_item(status="На доработке"), None) == "rework"
    assert api.REASONS["rework"] != "не измерено" and api.REASONS["rejected"] == "не принято ОТК"
    assert api._status(_register_item(status="В работе"), unmeasured) == "unmeasured"
    document = SimpleNamespace(issued_at=None)
    assert api._status(_register_item(status="Брак", document=document), unmeasured) == "issued"
    assert api._status(_register_item(status="Принято ОТК", item_accepted=True), None) == "ready"
    assert api._status(_register_item(status="Принято ОТК", factory_number=None), None) == "no_number"


def test_the_last_date_of_a_project_is_the_last_issue_only():
    """Q9: «Последняя выдача» — `issued_at` архива; замер без выдачи даты не даёт."""
    from datetime import datetime
    from types import SimpleNamespace

    from app.workflows import coax_passports_api as api

    measured = _register_item(measured_at=datetime(2026, 12, 21, 10, 0), position=1)
    issued = _register_item(document=SimpleNamespace(issued_at=datetime(2026, 12, 3, 9, 0)), position=2)
    assert api._last([(measured, "unmeasured", None)]) is None
    assert api._last([(measured, "unmeasured", None), (issued, "issued", None)]) == "2026-12-03"


def test_a_reprint_still_serves_the_issued_passport_when_the_reference_records_are_gone(production_api):  # noqa: F811
    """«База данных»: a record named only by an issued item is deletable (history); the reprint comes from the archive and
    the public page from the issued document — an empty reference base changes neither (L15)."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.modules.references.infrastructure import SqlAlchemyReferencesUnitOfWork
    from app.shared.persistence import create_schema
    client, _ = production_api
    task, _passport, first, _instrument_row = _measured(client)
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    app.state.references_uow_factory = lambda: SqlAlchemyReferencesUnitOfWork(sessions)  # no record of any base
    try:
        again = client.get(f"/api/production/vswr/tasks/{task['id']}/serials/1/passport.pdf")
    finally:
        _drop_refs()
        engine.dispose()
    assert again.status_code == 200 and again.content == first.content
