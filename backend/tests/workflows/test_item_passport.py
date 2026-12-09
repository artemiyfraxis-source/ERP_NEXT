"""Паспорт любого изделия, принятого ОТК (владелец 03.12.2026: «всё, что сделали, должно получить номер и типа паспорт»):
жгут, принятый по изделиям и партией, — паспорт «ПС.…» с разделами 1–5 и таблицей чек-листа ОТК, архив по основанию
«review:» / «box:», печать на принтер ОТК, реестр «Паспорта» и электронный паспорт по QR."""

from io import BytesIO
from uuid import uuid4

import pytest
from pypdf import PdfReader
from sqlalchemy import select

from app.main import app
from app.modules.production.passport_documents import ProductionPassportDocumentRow
from app.modules.production.quality import QC_BOX_ACCEPTED_TOPIC
from app.modules.techcards.project_cards import ProjectTechcard
from app.shared.http_auth import authenticated_principal
from app.shared.persistence import OutboxMessageRow
from app.shared.public_url import item_passport_path, public_settings
from app.workflows import coax_public_passport as public_api
from app.workflows.otk_passport_print import dispatch_next_box_accepted
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_qc_items import QUALITY, _board, _card, _caliper, _decide, _hand, _items
from tests.workflows.test_coax_passport_pdf import TEST_SECRET
from tests.workflows.test_coax_vswr_api import NOW, _as, _launch
from tests.workflows.test_otk_passport_print import CANON, _choose, _jobs, otk  # noqa: F401

OPERATIONS = [
    {"position": 1, "code": "CUT_WIRE", "type": "cutWire", "title": "Резка провода", "card": {
        "name": "Резка провода", "tooling": [],
        "steps": [{"kind": "Контроль", "text": "Длина провода", "tolerance": "250 ± 5 мм"}]}},
    {"position": 2, "code": "CRIMP", "type": "prs", "title": "Опрессовка", "connector_article": "Molex 43025-0400",
     "fields": {"marks": [{"text": "FRX.591K.3.КБ9.{№}"}, {"text": "X1 / X2"}]},
     "card": {"name": "Опрессовка", "tooling": [],
              "steps": [{"kind": "Контроль", "text": "Обжим без надрыва изоляции", "tolerance": ""}]}},
    {"position": 3, "code": "TEST", "type": "test", "title": "Прозвонка", "card": {
        "name": "Прозвонка", "tooling": [],
        "steps": [{"kind": "Контроль", "text": "Прозвонить цепи тестером", "tolerance": ""}]}},
]
TOPOLOGY = {"nodes": [{"id": "X1", "conn": "Molex 43025-0400", "side": "A", "depth": 0},
                      {"id": "X2", "conn": "Molex 43025-0400", "side": "B", "depth": 1}],
            "edges": [{"from": "X1", "to": "X2", "wires": ["МГТФ 0,2 белый"], "count": 4, "length": 250}]}


@pytest.fixture(autouse=True)
def configured(monkeypatch, tmp_path):
    monkeypatch.setenv("ERP_PUBLIC_BASE_URL", "https://erp.example.test")
    monkeypatch.setenv("ERP_PASSPORT_SECRET", TEST_SECRET)
    monkeypatch.setattr(public_api, "PUBLIC_PASSPORT_LIMITS", public_api.PublicPassportLimits(tmp_path / "limits"))


def _harness_card(*, marks=True, index="КБ9"):
    operations = [dict(operation) for operation in OPERATIONS]
    if not marks:
        operations[1] = {key: value for key, value in operations[1].items() if key != "fields"}
    card = ProjectTechcard.create(
        project="591K.3", item_index=index, product_name="Жгут питания", source_calculation="", deadline=None, now=NOW,
    ).rebuild({
        "operations": operations, "topology": TOPOLOGY,
        "build_config": {"ops": [{"type": op["type"], "stage": op["title"], "opNumber": op["code"], "tOp": 60, "tPrep": 0}
                                 for op in operations]},
        "kit": {"part_quantity": "10"},
    }, NOW).issue(NOW)
    with app.state.techcards_uow_factory() as uow:
        uow.techcards.save(card)
        uow.commit()
    return card


def _multimeter(client):
    response = client.post("/api/production/instruments", json={
        "inventory_number": "СИ-031", "name": "Мультиметр APPA 107N", "instrument_type": "Мультиметр",
        "serial_number": "M-77", "verification_number": "ПВ-7", "verified_at": "2026-09-01T00:00:00",
        "verification_due": "2027-09-01T00:00:00"})
    assert response.status_code == 200, response.text
    return response.json()["instrument"]


def _pass_checks(client, serial_id, caliper, multimeter, factory_number):
    card = _card(client, serial_id)
    version = card["item"]["version"]
    for check in card["checks"]:
        if check["kind"] in ("vswr", "passport"):
            continue
        body = {"version": version, "result": "ok"}
        if check["kind"] == "dimensions":
            body["instrument_id"] = caliper["id"]
        if check["kind"] == "continuity":
            body["instrument_id"] = multimeter["id"]
        if check["kind"] == "marking":
            body = {"version": version, "value": factory_number}
        response = client.post(f"/api/production/qc/items/{serial_id}/checks/{check['position']}", json=body)
        assert response.status_code == 200, response.text
        version = response.json()["version"]
    return version


def _text(content: bytes) -> str:
    return " ".join("\n".join(page.extract_text() for page in PdfReader(BytesIO(content)).pages).split())


def _archive():
    with app.state.production_uow_factory() as uow:
        return [(row.basis_key, row.measurement_id, row.factory_number) for row in uow.session.scalars(
            select(ProductionPassportDocumentRow).order_by(ProductionPassportDocumentRow.version))]


def _passport(client, task, position=1):
    response = client.get(f"/api/production/vswr/tasks/{task['id']}/serials/{position}/passport")
    assert response.status_code == 200, response.text
    return response.json()


def test_a_harness_accepted_per_item_gets_a_passport_with_the_otk_checklist_and_prints_on_accept(otk):  # noqa: F811
    client, sessions, warehouse = otk
    _choose(warehouse)
    _as(QUALITY)
    task = _launch(client, _harness_card(), key="item-passport-1", quantity=1)
    _hand(task, 1)
    caliper, multimeter = _caliper(client), _multimeter(client)
    [serial_id] = [item["serial_id"] for item in _items(_board(client), "waiting")]
    before = _passport(client, task)
    factory = before["product"]["factory_number"]
    assert factory.startswith("FRX.") and before["kind"] == "item" and before["acceptance"] is None
    assert before["passport_available"] is False and _card(client, serial_id)["item"]["passport_available"] is False
    # До приёмки ОТК паспорта нет — 409 с понятной причиной (замер КСВН жгуту не нужен).
    early = client.get(f"/api/production/vswr/tasks/{task['id']}/serials/1/passport.pdf")
    assert early.status_code == 409 and early.json()["detail"] == "Паспорт выдаётся после приёмки ОТК"

    version = _pass_checks(client, serial_id, caliper, multimeter, factory)
    accepted = _decide(client, serial_id, version, "accept")
    assert accepted.status_code == 200, accepted.text
    # «Годен» печатает паспорт любого изделия — не только сборки с замером КСВН.
    assert accepted.json()["passport"] == "printed" and [job.source for job in _jobs(sessions)] == ["passport"]

    passport = _passport(client, task)
    assert passport["kind"] == "item" and passport["passport_available"] is True and passport["checks"] == []
    assert passport["acceptance"]["mode"] == "items" and passport["product"]["status"] == "Принято ОТК"
    assert [row["kind"] for row in passport["checklist"]] == ["visual", "dimensions", "marking", "continuity"]
    assert {row["result"] for row in passport["checklist"]} == {"pass"}
    continuity = next(row for row in passport["checklist"] if row["kind"] == "continuity")
    assert continuity["tool"] == "Мультиметр APPA 107N, зав. № M-77"
    groups = {group["title"]: group["rows"] for group in passport["technical"]}
    assert {"label": "Сторона A", "value": "Molex 43025-0400"} in groups["Соединители"]
    assert groups["Провода и кабели"] == [{"label": "Провод", "value": "МГТФ 0,2 белый — 4 × 250 мм"}]
    assert {"label": "Метка", "value": "X1 / X2"} in groups["Маркировка"]
    assert not any("{№" in row["value"] for row in groups["Маркировка"])

    pdf = client.get(f"/api/production/vswr/tasks/{task['id']}/serials/1/passport.pdf")
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
    text = _text(pdf.content)
    assert "ПС." + factory.removeprefix("FRX.") in text and factory in text
    for section in ("1 ОСНОВНЫЕ СВЕДЕНИЯ ОБ ИЗДЕЛИИ", "2 ОСНОВНЫЕ ТЕХНИЧЕСКИЕ ДАННЫЕ", "3 СВИДЕТЕЛЬСТВО О ПРИЁМКЕ",
                    "4 РЕСУРСЫ, СРОКИ СЛУЖБЫ И ХРАНЕНИЯ, ГАРАНТИИ ИЗГОТОВИТЕЛЯ", "5 СВЕДЕНИЯ ОБ УТИЛИЗАЦИИ"):
        assert section in text, section
    assert "Проверка Норма / критерий Результат Средство контроля" in text and "Прозвонка цепей" in text
    assert "Годно Не годно" in text and "Мультиметр APPA 107N, зав. № M-77" in text
    assert "изготовило изделие «Жгут питания»" in text and "кабельную сборку" not in text
    assert "КСВН" not in text and task["number"] not in text
    # Архив: основание — принятая попытка ОТК изделия; перепечатка — те же байты.
    [(basis, measurement, number)] = _archive()
    assert basis.startswith("review:") and measurement is None and number == factory
    again = client.get(f"/api/production/vswr/tasks/{task['id']}/serials/1/passport.pdf")
    assert again.content == pdf.content and len(_archive()) == 1
    assert _card(client, serial_id)["item"]["passport_available"] is True
    assert client.get(f"/api/production/qc/tasks/{task['id']}").json()["items"][0]["passport_available"] is True


def test_a_harness_accepted_as_a_batch_box_gets_passports_printed_in_one_job(otk):  # noqa: F811
    client, sessions, warehouse = otk
    _choose(warehouse)
    _as(QUALITY)
    task = _launch(client, _harness_card(marks=False, index="КБ8"), key="item-passport-2", quantity=3)
    box = _hand(task, 3)
    [group] = _board(client)["groups"]
    assert group["kind"] == "batch"
    inspected = client.post(f"/api/production/boxes/{box.id}/qc", json={
        "version": 1, "accepted": 3, "rejected": 0, "defect_character": "", "defect_description": "", "instrument_ids": []})
    assert inspected.status_code == 200, inspected.text
    with sessions() as session:
        [message] = session.scalars(select(OutboxMessageRow).where(OutboxMessageRow.topic == QC_BOX_ACCEPTED_TOPIC))
        assert message.payload["box_id"] == str(box.id)
    assert dispatch_next_box_accepted(NOW, sessions) is not None
    assert dispatch_next_box_accepted(NOW, sessions) is None
    [job] = _jobs(sessions)
    assert (job.source, job.target_printer) == ("passport", CANON) and job.pages == 6
    # Паспорт — из архива: основание — коробка ОТК; у каждого изделия своё.
    archived = _archive()
    assert len(archived) == 3 and {basis for basis, _measurement, _number in archived} == {f"box:{box.id}"}

    passport = _passport(client, task, 2)
    assert passport["kind"] == "item" and passport["acceptance"]["mode"] == "batch"
    assert passport["acceptance"]["box"]["id"] == str(box.id)
    assert passport["checklist"] and {row["result"] for row in passport["checklist"]} == {"pass"}
    assert "marking" not in {row["kind"] for row in passport["checklist"]}   # номера на изделии ЭТК не ставит
    text = _text(client.get(f"/api/production/vswr/tasks/{task['id']}/serials/2/passport.pdf").content)
    assert f"Приёмка партией коробка ОТК {box.number}" in text and "Годно Не годно" in text
    # Повтор сообщения — второго задания нет (ключ коробки), архив тот же.
    with sessions() as session:
        session.query(OutboxMessageRow).filter(OutboxMessageRow.topic == QC_BOX_ACCEPTED_TOPIC).update({"published_at": None})
        session.commit()
    dispatch_next_box_accepted(NOW, sessions)
    assert len(_jobs(sessions)) == 1 and len(_archive()) == 3


def test_the_passports_register_lists_an_accepted_harness_and_tells_the_rest(production_api):  # noqa: F811
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _harness_card(marks=False, index="КБ7"), key="item-passport-3", quantity=3)
    box = _hand(task, 2)
    assert client.post(f"/api/production/boxes/{box.id}/qc", json={
        "version": 1, "accepted": 2, "rejected": 0, "defect_character": "", "defect_description": "",
        "instrument_ids": []}).status_code == 200
    _as({"quality": "view"})
    listed = client.get("/api/production/passports").json()["projects"]
    assert [(row["project"], row["items"], row["passports"], row["issued"]) for row in listed] == [("591K.3", 3, 2, 0)]
    assert len(listed[0]["numbers"]) == 3 and all(number.startswith("FRX.") for number in listed[0]["numbers"])
    [kb] = client.get("/api/production/passports/project", params={"project": "591K.3"}).json()["kbs"]
    assert kb["item"] == "КБ7"
    statuses = [(item["status"], item["reason"], bool(item["pdf_url"])) for item in kb["items"]]
    assert statuses == [("ready", "", True), ("ready", "", True), ("not_accepted", "не принято ОТК", False)]
    printed = client.get(kb["items"][0]["pdf_url"])
    assert printed.status_code == 200 and "ПС." in _text(printed.content)
    [first] = client.get("/api/production/passports/project", params={"project": "591K.3"}).json()["kbs"][0]["items"][:1]
    assert first["status"] == "issued" and first["version"] == 1


def test_the_public_page_of_an_accepted_harness_shows_its_passport_without_internal_data(production_api):  # noqa: F811
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _harness_card(marks=False, index="КБ6"), key="item-passport-4", quantity=1)
    box = _hand(task, 1)
    factory = _passport(client, task)["product"]["factory_number"]
    app.dependency_overrides.pop(authenticated_principal, None)
    pending = client.get(item_passport_path(factory, public_settings()))
    assert pending.status_code == 200 and "Скачать PDF" not in pending.text and "после приёмки" in pending.text
    assert client.get(item_passport_path(factory, public_settings(), pdf=True)).status_code == 404
    _as(QUALITY)
    assert client.post(f"/api/production/boxes/{box.id}/qc", json={
        "version": 1, "accepted": 1, "rejected": 0, "defect_character": "", "defect_description": "",
        "instrument_ids": []}).status_code == 200
    app.dependency_overrides.pop(authenticated_principal, None)
    page = client.get(item_passport_path(factory, public_settings()))
    assert page.status_code == 200, page.text
    html = page.text
    for shown in (factory, "Жгут питания", "591K.3", "Годно — принято ОТК партией", "22.09.2026", "Molex 43025-0400",
                  "МГТФ 0,2 белый — 4 × 250 мм", "Проверки ОТК", "Прозвонка цепей", "Скачать PDF"):
        assert shown in html, shown
    for hidden in (task["id"], task["number"], str(box.id), box.number, "Контролёр", "КСВН"):
        assert hidden not in html, hidden
    pdf = client.get(item_passport_path(factory, public_settings(), pdf=True))
    assert pdf.status_code == 200 and factory in _text(pdf.content)
    assert _archive() == []   # электронный паспорт без входа архив не пишет


def test_a_measured_coax_passport_keeps_two_pages_with_the_checklist_table_and_no_vswr_row_in_it():
    """Сборка с замером: таблица чек-листа ОТК — под итогом КСВН и средством измерений; лист — ровно два."""
    from app.workflows.coax_passport_pdf import coax_passport_pdf
    from tests.workflows.test_coax_passport_pdf import _v3_passport

    passport = _v3_passport()
    passport["checklist"] = [
        {"title": "Внешний осмотр", "criterion": "Галтель ровная, без наплывов", "result": "pass", "tool": "Лупа 4×"},
        {"title": "Размеры", "criterion": "Длина отрезка 1000 ± 10 мм", "result": "pass", "tool": "Рулетка Р5, зав. № 12"},
        {"title": "Маркировка", "criterion": "заводской номер на этикетке, читается", "result": "fail", "tool": "скан QR"}]
    pages = [" ".join(page.extract_text().split()) for page in PdfReader(BytesIO(coax_passport_pdf(passport))).pages]
    assert len(pages) == 2 and "КСВН, порт 1 (S11)" in pages[0]
    first = pages[0]
    assert first.index("Средство измерений") < first.index("Проверка Норма / критерий Результат Средство контроля")
    assert "Рулетка Р5, зав. № 12" in first and first.count("Годно Не годно") == 5   # КСВН, затухание и три строки


def test_technical_data_take_only_what_the_etk_has():
    from app.workflows.item_passport import technical_groups

    assert technical_groups({}, "") == []
    groups = technical_groups({"topology": {
        "nodes": [{"id": "X1", "conn": "DB-9F", "side": "A"}, {"id": "Сростки", "conn": "Сростки ×2", "kind": "splice"},
                  {"id": "free:1", "conn": "Свободный конец", "kind": "free"}],
        "edges": [{"from": "X1", "to": "Сростки", "wires": ["ПВ-3 0,5", "ПВ-3 0,75"], "count": 2, "length": 0},
                  {"from": "X1", "to": "X2", "wires": ["ПВ-3 0,5"], "count": 3, "length": 120},
                  {"from": "X2", "to": "X3", "wires": ["ПВ-3 0,5"], "count": 1, "length": 120}]},
        "operations": [{"fields": {"marks": [{"text": "FRX.1.КБ1.{№}"}, {"text": "ВНИМАНИЕ"}, {"text": "ВНИМАНИЕ"}]}}]},
        "Жгут", serial_on_item=True)
    rows = {group["title"]: group["rows"] for group in groups}
    assert rows["Соединители"] == [{"label": "Сторона A", "value": "DB-9F"}]
    assert rows["Провода и кабели"] == [{"label": "Провод", "value": "ПВ-3 0,5"}, {"label": "Провод", "value": "ПВ-3 0,75"},
                                        {"label": "Провод", "value": "ПВ-3 0,5 — 4 × 120 мм"}]
    assert rows["Маркировка"] == [{"label": "Заводской номер", "value": "на этикетке изделия"},
                                  {"label": "Метка", "value": "ВНИМАНИЕ"}]


def _minor_defect(serial_id) -> None:
    """Брак изделия — малозначительный дефект раздела 4 СТО-001 (единственный такой — 4.6.16): строка дефекта к попытке."""
    from uuid import UUID

    from app.modules.production.infrastructure import ProductionQcReviewDefectRow, ProductionQcReviewRow

    with app.state.production_uow_factory() as uow:
        review = uow.session.scalars(select(ProductionQcReviewRow).where(
            ProductionQcReviewRow.serial_id == UUID(str(serial_id))).order_by(ProductionQcReviewRow.attempt.desc())).first()
        uow.session.add(ProductionQcReviewDefectRow(
            id=uuid4(), review_id=review.id, position=1, code="4.6.16",
            name="Трубка-маркер: следы красящей ленты, вмятины от роликов", defect_class="Малозначительный",
            location="трубка у конца А"))
        uow.session.commit()


def test_a_concession_item_prints_the_decision_not_the_conformity_and_the_public_page_says_so(production_api):  # noqa: F811
    client, _ = production_api
    _as(QUALITY)
    task = _launch(client, _harness_card(index="КБ5"), key="item-passport-5", quantity=1)
    _hand(task, 1)
    caliper, multimeter = _caliper(client), _multimeter(client)
    [serial_id] = [item["serial_id"] for item in _items(_board(client), "waiting")]
    factory = _passport(client, task)["product"]["factory_number"]
    version = _pass_checks(client, serial_id, caliper, multimeter, factory)
    visual = next(check for check in _card(client, serial_id)["checks"] if check["kind"] == "visual")
    failed = client.post(f"/api/production/qc/items/{serial_id}/checks/{visual['position']}",
                         json={"version": version, "result": "fail"})
    assert failed.status_code == 200, failed.text
    rejected = _decide(client, serial_id, failed.json()["version"], "reject", defect_character="4.1 Внешний вид",
                       defect_description="Царапина изоляции")
    assert rejected.status_code == 200, rejected.text
    number = rejected.json()["defect_number"]
    _minor_defect(serial_id)   # «как есть» — только малозначительный дефект раздела 4 (СТО-001 п. 5.3.7, QUALITY-M02)
    _as({"production": "edit"}, name="Мастер")
    review_version = _items(_board(client), "rejected")[0]["review_version"]
    disposed = client.post(f"/api/production/qc/items/{serial_id}/disposition", json={
        "version": review_version, "disposition": "Использовать как есть", "act_reference": "Акт 03.12-07"})
    assert disposed.status_code == 200, disposed.text

    passport = _passport(client, task)
    assert passport["acceptance"]["concession"]["defect_number"] == number
    assert passport["acceptance"]["concession"]["act_reference"] == "Акт 03.12-07"
    assert "fail" in {row["result"] for row in passport["checklist"]}
    text = " ".join(_text(client.get(f"/api/production/vswr/tasks/{task['id']}/serials/1/passport.pdf").content).split())
    # QUALITY-05: кто и когда решил, отклонение, № решения и основание; соответствие в части отклонения не подтверждено.
    assert "Допущено с отклонением по решению Мастер от " in text
    assert "отклонение: 4.1 Внешний вид; Царапина изоляции" in text
    assert f"Решение о несоответствии № {number} — «использовать как есть», основание: Акт 03.12-07" in text
    assert "Соответствие требованиям чертежа в части отклонения не подтверждается" in text
    assert "подтверждает соответствие изделия" not in text and "не соответствует" not in text and "Не годно" in text
    app.dependency_overrides.pop(authenticated_principal, None)
    html = client.get(item_passport_path(factory, public_settings())).text
    assert "Принято по решению о несоответствии" in html and "Годно — принято ОТК" not in html and number not in html


def test_one_bad_serial_does_not_drop_the_whole_box_and_a_poison_message_is_marked_failed(otk, monkeypatch):  # noqa: F811
    from app.workflows import otk_passport_print as printing

    client, sessions, warehouse = otk
    _choose(warehouse)
    _as(QUALITY)
    task = _launch(client, _harness_card(marks=False, index="КБ4"), key="item-passport-6", quantity=3)
    box = _hand(task, 3)
    assert client.post(f"/api/production/boxes/{box.id}/qc", json={
        "version": 1, "accepted": 3, "rejected": 0, "defect_character": "", "defect_description": "",
        "instrument_ids": []}).status_code == 200
    real = printing.passport_pdf_of

    def flaky(factory, techcards, refs, task, position, **kwargs):
        if position == 2:
            raise RuntimeError("сбой сборки листа")
        return real(factory, techcards, refs, task, position, **kwargs)

    monkeypatch.setattr(printing, "passport_pdf_of", flaky)
    assert dispatch_next_box_accepted(NOW, sessions) is not None
    [job] = _jobs(sessions)
    assert job.pages == 4   # паспорта 1 и 3 по два листа; изделие 2 пропущено
    with sessions() as session:
        [message] = session.scalars(select(OutboxMessageRow).where(OutboxMessageRow.topic == QC_BOX_ACCEPTED_TOPIC))
        assert message.published_at is not None
        session.add(OutboxMessageRow(id=uuid4(), topic=QC_BOX_ACCEPTED_TOPIC, idempotency_key="poison-1",
                                     payload={"task_id": "bad"}, created_at=NOW))
        session.commit()
    assert dispatch_next_box_accepted(NOW, sessions) is not None and len(_jobs(sessions)) == 1
    with sessions() as session:
        poison = session.scalar(select(OutboxMessageRow).where(OutboxMessageRow.idempotency_key == "poison-1"))
        assert poison.published_at is None and poison.last_error and "Некорректное" in poison.last_error


def test_an_item_accepted_per_item_with_an_open_box_is_listed_as_accepted_with_the_box_open(otk):  # noqa: F811
    client, sessions, warehouse = otk
    _choose(warehouse)
    _as(QUALITY)
    task = _launch(client, _harness_card(index="КБ3"), key="item-passport-7", quantity=2)
    _hand(task, 2)
    caliper, multimeter = _caliper(client), _multimeter(client)
    first = _items(_board(client), "waiting")[0]["serial_id"]
    factory = _card(client, first)["item"].get("factory_number") or _passport(client, task)["product"]["factory_number"]
    version = _pass_checks(client, first, caliper, multimeter, factory)
    assert _decide(client, first, version, "accept").status_code == 200
    _as({"quality": "view"})
    [kb] = client.get("/api/production/passports/project", params={"project": "591K.3"}).json()["kbs"]
    assert [(item["status"], item["reason"], bool(item["pdf_url"])) for item in kb["items"]] == [
        ("accepted_open_box", "Принято, коробка не закрыта", True), ("not_accepted", "не принято ОТК", False)]
