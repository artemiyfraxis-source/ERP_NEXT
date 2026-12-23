"""Количество, в котором разбор сомневается: отметка живёт в ответе скана, спрашивает о ней окно. Сервер принимает
поставку как раньше — ответ кладовщика попадает только в журнал."""

from __future__ import annotations

import json
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.modules.purchasing.infrastructure import (
    SqlAlchemyPurchasingUnitOfWork,
    UpdLineRow,
)
from app.modules.warehouse.infrastructure import SqlAlchemyWarehouseUnitOfWork, WarehouseReceiptFileRow
from app.modules.warehouse.scan_jobs import ScanJobRow
from app.modules.warehouse.scan_reading import model_view, reading_json
from app.modules.warehouse.scan_recognition import ScanSources, scan_answer
from app.shared.doc_reader.quantities import CHECK_QUANTITY, CHECK_UNREAD
from app.shared.persistence import AuditEventRow
from app.workflows.receiving_by_upd import proposal_view, propose, rows_from
from tests.factories import Actor
from tests.warehouse.test_receipts import HEADER as RECEIPT
from tests.warehouse.test_receipts import LINE, NOW, stand  # noqa: F401 — fixture
from tests.workflows.test_receiving_by_upd import BOOK, HEADER, PDF, _as, _lines, _supplier, _waiting, line, waiting

URL = "/api/receiving/upd/accept"


def page(*rows: dict, number="771", **header) -> dict:
    return {"docKind": "UPD", "number": number, "date": "20.10.2026", "sellerName": "ООО «Элитан»",
            "sellerInn": "7801234567", "lines": [{"seq": index, "unit": "шт", "vatRate": "20%", **item}
                                                 for index, item in enumerate(rows, 1)], **header}


def item(article: str, qty, price=5, net=None, gross=None) -> dict:
    net = net if net is not None else (qty or 0) * price
    return {"name": f"Разъём {article}", "makerArticle": article, "qty": qty, "price": price, "net": net,
            "gross": gross if gross is not None else round(net * 1.2, 2)}


MISREAD = item("XH-2P", 20, net=50)  # the document says 10: 10 × 5 = 50
RIGHT = item("PH-3", 6)
VAT = "НДС = с НДС − без НДС"  # what `closing.repair_line` always works out of these rows


def sources(sessions) -> ScanSources:
    return ScanSources(purchasing=lambda: SqlAlchemyPurchasingUnitOfWork(sessions),
                       warehouse=lambda: SqlAlchemyWarehouseUnitOfWork(sessions))


def scanned(sessions, content: dict) -> tuple[str, dict]:
    """A stored scan with its reading and the answer the screen was given for it."""
    file_id = uuid4()
    link = f"/api/stock/receipts/files/{file_id}"
    reading = model_view([content], engine="m")
    with sessions() as session:
        session.add(WarehouseReceiptFileRow(id=file_id, file_name="УПД.pdf", content_type="application/pdf", size=len(PDF),
                                            content=PDF, uploaded_by="Кладовщик", uploaded_at=NOW, recognition=reading_json(reading)))
        session.commit()
    answer = scan_answer(sources(sessions), link, reading)
    with sessions() as session:
        session.add(ScanJobRow(id=uuid4(), status="done", requested_by="Кладовщик", created_at=NOW, claimed_at=NOW,
                               finished_at=NOW, file_id=file_id, result=json.dumps(answer, ensure_ascii=False)))
        session.commit()
    return link, answer


def proposed(client, answer: dict) -> dict:
    response = client.post("/api/receiving/upd/proposal", json={"recognised": answer["recognised"], "lines": answer["lines"]})
    assert response.status_code == 200, response.text
    return response.json()


def accept(client, link: str, answer: dict, *lines: dict):
    return client.post(URL, json={
        "lines": [{"grn_category": "PPM", "version": 1, **fields} for fields in lines], "document_number": "771",
        "document_date": "2026-10-20", "warehouse": "ЦАР", "scan_file": link, "recognised": answer["recognised"]})


@pytest.fixture
def shop(stand):  # noqa: F811
    client, sessions = stand
    _as("edit")
    _supplier(sessions, "ООО «Элитан»", "7801234567", aliases=["Элитан СПб"])
    return client, sessions, str(_waiting(sessions, 1)), str(_waiting(sessions, 2, article="PH-3", ordered="6"))


def delivery_event(sessions) -> dict:
    with sessions() as session:
        [details] = session.scalars(select(AuditEventRow.details).where(
            AuditEventRow.event_type == "receiving.delivery_accepted"))
    return details


def registry_rows(sessions, link: str) -> list[UpdLineRow]:
    with sessions() as session:
        return list(session.scalars(select(UpdLineRow).where(
            UpdLineRow.document_id == f"wh-{link.rsplit('/', 1)[1]}").order_by(UpdLineRow.seq)))


# --- the proposal ------------------------------------------------------------------------------------------------


def test_an_unread_quantity_is_asked_for_and_never_shown_as_the_ordered_one():
    rows = rows_from([{"article": "XH-2P", "name": "Разъём XH-2P", "quantity": "", "unit": "шт"}])  # an answer kept before
    view = proposal_view(propose(HEADER, rows, waiting(line(1)), BOOK), lambda found: {"id": found.legacy_id})
    [found] = view["lines"]
    assert (found["check"], found["document_quantity"], found["read_quantity"], found["ticked"]) == (True, "", "", False)
    assert view["rows"][0]["check"] is True


@pytest.mark.parametrize(("ordered", "check"), [("1000", True), ("1040", False), ("2000", False)])
def test_a_cheap_row_is_asked_about_when_the_ordered_number_fits_its_sum_too(ordered, check):
    # 0,12 ₽ × 1000 = 120,00: the half-kopeck of the price lets 1040 pass as well.
    [read] = model_view([page(item("XH-2P", 1040, 0.12, net=120))]).lines
    assert read.check == "" and read.fits
    rows = rows_from([{"article": "XH-2P", "name": "Разъём XH-2P", "quantity": "1040", "unit": "шт", "fits": list(read.fits)}])
    view = proposal_view(propose(HEADER, rows, waiting(line(1, ordered=ordered)), BOOK), lambda found: {})
    [found] = view["lines"]
    assert found["check"] is check and (found["read_quantity"] == "1040") is check
    assert any("в заказе 1000 шт" in text for text in found["warnings"]) is check


# --- the server holds nothing: the window asks, the API accepts as before the marks -------------------------------------------


def test_an_accept_without_any_answer_is_taken_exactly_as_before_the_marks(shop):
    """The mark is advice of the window. Nobody may rely on the server refusing: it knows no doubt."""
    client, sessions, first, second = shop
    link, answer = scanned(sessions, page(MISREAD, RIGHT))
    assert answer["lines"][0]["check"] == CHECK_QUANTITY
    done = accept(client, link, answer, {"id": first, "document_quantity": "20"}, {"id": second, "document_quantity": "6"})
    assert done.status_code == 200, done.text
    row = _lines(sessions)["SM-01"]
    assert (row.status, row.document_quantity) == ("Принято", Decimal(20))
    assert all("reading" not in line for line in delivery_event(sessions)["lines"]), "the journal's event is as it always was"
    assert [(row.quantity, row.issues, row.fixes) for row in registry_rows(sessions, link)] == [
        (Decimal(20), "кол-во × цена ≠ без НДС", VAT), (Decimal(6), "", VAT)], "the registry says what it always said"


def test_what_the_window_was_answered_is_in_the_journal_and_nowhere_else(shop):
    client, sessions, first, second = shop
    link, answer = scanned(sessions, page(MISREAD, RIGHT))
    done = accept(client, link, answer, {"id": first, "document_quantity": "10", "read_quantity": "20"}, {"id": second, "document_quantity": "6"})
    assert done.status_code == 200, done.text
    answered, ordinary = delivery_event(sessions)["lines"]
    assert answered["reading"] == {"read": "20", "answer": "введено 10", "accepted": "10"} and "reading" not in ordinary
    row = registry_rows(sessions, link)[0]
    assert (row.quantity, row.issues, row.fixes) == (Decimal(20), "кол-во × цена ≠ без НДС", VAT), "nothing is written into the document"


def test_the_journal_says_what_went_to_stock_not_what_the_document_says(shop):
    client, sessions, first, _second = shop
    link, answer = scanned(sessions, page(MISREAD, RIGHT))
    done = accept(client, link, answer, {"id": first, "document_quantity": "10", "fact_quantity": "8", "read_quantity": "10.000"})
    assert done.status_code == 200, done.text
    [line] = delivery_event(sessions)["lines"]
    assert line["reading"] == {"read": "10", "answer": "подтверждено", "accepted": "8"}


BAD_NOTES = ("9" * 65, "двадцать", "2\u00000", "\ud800", {"a": 1}, [1, 2], True)


@pytest.mark.parametrize("note", BAD_NOTES, ids=range(len(BAD_NOTES)))
def test_a_bad_note_for_the_journal_never_refuses_an_accept(shop, note):
    client, sessions, first, _second = shop
    link, answer = scanned(sessions, page(MISREAD, RIGHT))
    done = accept(client, link, answer, {"id": first, "document_quantity": "10", "read_quantity": note})
    assert done.status_code == 200, done.text
    assert "reading" not in delivery_event(sessions)["lines"][0]


def test_a_rescan_the_registry_answers_knows_no_mark(shop):
    client, sessions, _first, second = shop
    link, answer = scanned(sessions, page(MISREAD, RIGHT))
    assert "1 строка — кол-во" in answer["note"]
    accept(client, link, answer, {"id": second, "document_quantity": "6"})
    _, again = scanned(sessions, page(MISREAD, RIGHT))
    assert [(row["quantity"], row.get("check")) for row in again["lines"]] == [("20", None), ("6", None)]
    assert again["note"] == "Найден УПД в документах закупки — шапка и строки взяты из него" and "missing" not in again


def intake(client, receipt_id: str, row: dict, quantity: str, **said):
    return client.post(f"/api/stock/receipts/{receipt_id}/accept", json={
        **LINE, "article": row["article"], "name": row["name"], "quantity": quantity, "unit": "шт", "acceptance_id": str(uuid4()),
        "upd_name": row["upd_name"], **said})


def test_the_intake_route_takes_the_row_as_before_and_notes_the_answer(stand):  # noqa: F811
    client, sessions = stand
    _supplier(sessions, "ООО «Элитан»", "7801234567")
    link, answer = scanned(sessions, page(item("CON-001", 20, net=50), item("CON-002", None)))
    created = client.post("/api/stock/receipts", json={**RECEIPT, "supplier": "ООО «Элитан»", "upd_number": "771",
                                                       "upd_date": "2026-10-20", "scan_file": link})
    assert created.status_code == 200, created.text
    receipt_id, (first, second) = created.json()["id"], answer["lines"]
    assert intake(client, receipt_id, first, "20").status_code == 200
    body = {"acceptance_id": str(uuid4()), "read_quantity": ""}
    done = intake(client, receipt_id, second, "3", **body)
    assert done.status_code == 200, done.text
    again = intake(client, receipt_id, second, "3", **{**body, "read_quantity": None})
    assert again.status_code == 200 and again.json()["lot"]["id"] == done.json()["lot"]["id"], "a repeat is the same operation"
    with sessions() as session:
        events = [details.get("reading") for details in session.scalars(select(AuditEventRow.details).where(
            AuditEventRow.event_type == "grn.receipt_accepted"))]
    assert sorted(events, key=bool) == [None, {"read": "не прочитано", "answer": "введено 3", "accepted": "3"}]
    for note in BAD_NOTES:
        assert intake(client, receipt_id, second, "3", read_quantity=note).status_code == 200, note


# --- the readers without a model ---------------------------------------------------------------------------------------


def test_the_fallback_reader_checks_its_rows_by_the_same_arithmetic():
    from app.modules.warehouse.upd_lines import parse_upd_lines

    text = ("1 Разъём XH-2P 796 шт 20,000 5,00 50,00 без акциза 20% 10,00 60,00\n"
            "2 Разъём PH-3 796 шт 6,000 1 250,00 7 500,00 без акциза 20% 1 500,00 9 000,00\n"
            "3 Клемма KK-7 796 шт 4,000\n")
    assert [line.check for line in parse_upd_lines(text)] == [CHECK_QUANTITY, "", ""]


def test_the_fallback_reader_says_that_no_price_was_read_and_marks_no_row(monkeypatch):
    from app.modules.warehouse import scan_reading

    head = "Счет-фактура № 771 от 20.10.2026\nПродавец: ООО «Элитан»\nИНН/КПП продавца 7801234567/780101001\n"
    bare = head + "1 Разъём XH-2P 796 шт 20,000\n2 Разъём PH-3 796 шт 6,000\n"
    monkeypatch.setattr(scan_reading, "pdf_text", lambda content: bare)
    reading = scan_reading.read_scan(b"%PDF-1.4", "application/pdf", None)
    assert reading.missing == scan_reading.NO_MONEY and [line.check for line in reading.lines] == ["", ""]
    assert scan_reading.reading_from_json(reading_json(reading)) == reading
    monkeypatch.setattr(scan_reading, "pdf_text", lambda content: bare.replace("6,000", "6,000 5,00 30,00"))
    assert scan_reading.read_scan(b"%PDF-1.4", "application/pdf", None).missing == ""


def test_a_row_the_model_read_without_its_money_is_asked_about():
    lines = model_view([page(RIGHT, {**item("KK-7", 4), "price": None}, {**item("ZZ-9", 4), "net": None, "gross": None})]).lines
    assert [line.check for line in lines] == ["", CHECK_UNREAD, CHECK_UNREAD]
    for kind, fields in (("M15", {}), ("TORG12", {"net": 50, "gross": 60})):  # printed without prices, as many are
        bare = {"docKind": kind, "lines": [{"seq": seq, "name": f"Провод {seq}", "qty": 5, "unit": "м", **fields}
                                             for seq in (1, 2)]}
        assert [line.check for line in model_view([bare]).lines] == ["", ""] and model_view([bare]).missing == ""
    unread = model_view([page({**item("A-1", 5), "price": None, "net": None, "gross": None},
                              {**item("B-2", 7), "price": None, "net": None, "gross": None})])
    assert [line.check for line in unread.lines] == ["", ""], "every row is as good as the others: one line says it"
    assert unread.missing == "Цены или суммы не прочитаны ни в одной строке — сверьте количество каждой с документом"
    delivery = {"name": "Доставка груза", "qty": None, "price": 300, "net": 300, "gross": 360}
    assert [line.check for line in model_view([page(RIGHT, delivery, {**RIGHT, "qty": None})]).lines] == ["", "", CHECK_UNREAD]
