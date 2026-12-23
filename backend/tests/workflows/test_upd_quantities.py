"""Количество, в котором разбор сомневается, принимается только словом кладовщика — это решает сервер, и слово остаётся
в журнале и в «Реестре УПД»: тот же УПД, отсканированный снова, уже ни о чём не спрашивает."""

from __future__ import annotations

import json
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.modules.purchasing import upd_scans
from app.modules.purchasing.infrastructure import (
    SqlAlchemyPurchasingUnitOfWork,
    UpdDocumentRow,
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


# --- «Провести поставку» -------------------------------------------------------------------------------------------


def test_the_server_takes_a_doubtful_quantity_only_as_the_storekeepers_word(shop):
    client, sessions, first, second = shop
    link, answer = scanned(sessions, page(MISREAD, RIGHT))
    body = proposed(client, answer)
    assert [(found["document_quantity"], found["read_quantity"]) for found in body["lines"]] == [("", "20"), ("6", "")]
    plain = {"id": second, "document_quantity": "6"}

    silent = accept(client, link, answer, {"id": first, "document_quantity": "20"}, plain)  # past the screen
    assert silent.status_code == 422 and "SM-01" in silent.json()["detail"] and "подтвердите" in silent.json()["detail"]
    hidden = accept(client, link, answer, {"id": first, "document_quantity": "20", "upd_rows": []}, plain)
    assert hidden.status_code == 422, "leaving the row out of the request changes nothing"
    empty = accept(client, link, answer, {"id": first}, plain)
    assert empty.status_code == 422 and "укажите количество" in empty.json()["detail"], "the ordered 10 is never booked"
    stale = accept(client, link, answer, {"id": first, "document_quantity": "20", "read_quantity": "25", "confirmed": True}, plain)
    assert stale.status_code == 422 and "прочитано 20" in stale.json()["detail"]
    assert {row.status for row in _lines(sessions).values()} == {"В пути"}

    done = accept(client, link, answer, {"id": first, "document_quantity": "20", "read_quantity": "20", "confirmed": True,
                                         "upd_rows": [{"index": 0, "quantity": "20"}]}, plain)
    assert done.status_code == 200, done.text
    doubtful, ordinary = delivery_event(sessions)["lines"]
    assert doubtful["reading"] == {"doubt": "кол-во × цена ≠ сумма", "read": "20", "accepted": "20", "confirmed": True,
                                   "by": doubtful["reading"]["by"]} and doubtful["reading"]["by"]
    assert "reading" not in ordinary, "nothing is added to the journal of an ordinary line"


def test_a_typed_number_goes_to_the_registry_as_his_and_the_same_upd_asks_nothing_again(shop):
    client, sessions, first, second = shop
    link, answer = scanned(sessions, page(MISREAD, RIGHT))
    assert accept(client, link, answer, {"id": first, "document_quantity": "10"}, {"id": second, "document_quantity": "6"}).status_code == 200
    assert delivery_event(sessions)["lines"][0]["reading"]["confirmed"] is False
    typed, ordinary = registry_rows(sessions, link)
    assert typed.quantity == Decimal(10) and upd_scans.confirmed(typed) and "в разборе — 20" in typed.fixes
    assert ordinary.quantity == Decimal(6) and not upd_scans.confirmed(ordinary)

    _, again = scanned(sessions, page(MISREAD, RIGHT))
    assert [(row["quantity"], row.get("check", "")) for row in again["lines"]] == [("10", ""), ("6", "")]
    assert again["registry_document"] == f"wh-{link.rsplit('/', 1)[1]}" and "Проверьте количество" not in again["note"]


def test_registry_rows_nobody_confirmed_are_asked_about_and_a_missing_row_is_named(shop):
    client, sessions, first, second = shop
    link, answer = scanned(sessions, page(MISREAD, RIGHT))
    accept(client, link, answer, {"id": second, "document_quantity": "6"})  # only the ordinary line came
    row_a, _ = registry_rows(sessions, link)
    assert row_a.quantity == Decimal(20) and not upd_scans.confirmed(row_a)

    with sessions() as session:
        session.get(UpdDocumentRow, row_a.document_id).total_gross = 999_900
        session.commit()
    second_link, again = scanned(sessions, page(MISREAD, RIGHT))
    assert [row.get("check", "") for row in again["lines"]] == [CHECK_QUANTITY, ""]
    assert "строки № 1" in again["note"] and again["missing"].startswith("В документе 9 999,00 ₽, прочитано 2 строки")
    refused = accept(client, second_link, again, {"id": first, "document_quantity": "20"})
    assert refused.status_code == 422, "the registry's number is a model's reading too"
    done = accept(client, second_link, again, {"id": first, "document_quantity": "10"})
    assert done.status_code == 200, done.text
    assert registry_rows(sessions, link)[0].quantity == Decimal(10), "his word is written where the next scan looks"


def test_what_the_buyer_typed_and_what_edo_sent_is_not_doubted(shop):
    client, sessions, _first, second = shop
    link, answer = scanned(sessions, page(MISREAD, RIGHT))
    accept(client, link, answer, {"id": second, "document_quantity": "6"})
    key = f"wh-{link.rsplit('/', 1)[1]}"
    with sessions() as session:
        session.get(UpdDocumentRow, key).origin = "edo"
        session.commit()
    assert not any(row.get("check") for row in scanned(sessions, page(MISREAD, RIGHT))[1]["lines"])
    with sessions() as session:
        session.get(UpdDocumentRow, key).origin = "scan"
        session.add(UpdLineRow(id=uuid4(), document_id=key, source="manual", seq=1, name="Разъём XH-2P", quantity=Decimal(20)))
        session.commit()
    assert [(row["quantity"], row.get("check")) for row in scanned(sessions, page(MISREAD, RIGHT))[1]["lines"]] == [("20", None)]


def test_an_empty_fact_is_the_documents_number_for_an_ordinary_row(shop):
    client, sessions, _first, second = shop
    link, answer = scanned(sessions, page(RIGHT))
    assert accept(client, link, answer, {"id": second, "document_quantity": "6"}).status_code == 200
    row = _lines(sessions)["SM-02"]
    assert (row.status, row.fact_quantity, row.document_quantity) == ("Принято", Decimal(6), Decimal(6))


def test_confirmed_quantities_survive_a_new_writing_of_the_rows(shop):
    client, sessions, first, second = shop
    link, answer = scanned(sessions, page(MISREAD, RIGHT))
    accept(client, link, answer, {"id": first, "document_quantity": "10"}, {"id": second, "document_quantity": "6"})
    key = f"wh-{link.rsplit('/', 1)[1]}"
    reading = model_view([page(MISREAD, RIGHT)])
    with SqlAlchemyPurchasingUnitOfWork(sessions) as uow:
        document = upd_scans.ScanDocument(file_key=key[3:], file_name="УПД.pdf", folder="Склад", number="771", day=NOW.date(),
                                          seller_name="ООО «Элитан»", seller_inn="7801234567", basis="Счёт № 1", pages=reading.pages)
        assert upd_scans.import_scan(uow, document, lambda: PDF, Actor(name="Закупщик", department="Закупки"), NOW)["status"] == "updated"
        uow.commit()
    typed, _ = registry_rows(sessions, link)
    assert typed.quantity == Decimal(10) and typed.fixes.count(upd_scans.CONFIRMED) == 1


# --- «Внести позиции» ----------------------------------------------------------------------------------------------


def intake(client, receipt_id: str, row: dict, quantity: str, **said):
    return client.post(f"/api/stock/receipts/{receipt_id}/accept", json={
        **LINE, "article": row["article"], "name": row["name"], "quantity": quantity, "unit": "шт", "acceptance_id": str(uuid4()),
        "upd_name": row["upd_name"], **said})


@pytest.fixture
def delivery(stand):  # noqa: F811
    client, sessions = stand
    _supplier(sessions, "ООО «Элитан»", "7801234567")
    link, answer = scanned(sessions, page(item("CON-001", 20, net=50), item("CON-002", 6)))
    created = client.post("/api/stock/receipts", json={**RECEIPT, "supplier": "ООО «Элитан»", "upd_number": "771",
                                                       "upd_date": "2026-10-20", "scan_file": link})
    assert created.status_code == 200, created.text
    return client, sessions, link, answer["lines"], created.json()["id"]


def test_the_intake_window_is_held_to_the_same_word(delivery):
    client, sessions, link, rows, receipt_id = delivery
    key = {"file_id": link.rsplit("/", 1)[1], "source_line_key": rows[0]["source_line_key"]}
    for said in ({}, {"upd_row": {**key, "read_quantity": "20"}}):
        refused = intake(client, receipt_id, rows[0], "20", **said)
        assert refused.status_code == 422 and "подтвердите" in refused.json()["detail"], refused.text
    assert intake(client, receipt_id, rows[1], "6").status_code == 200, "an ordinary row asks nothing"
    done = intake(client, receipt_id, rows[0], "10", upd_row={**key, "read_quantity": "20", "confirmed": True})
    assert done.status_code == 200, done.text
    typed, _ = registry_rows(sessions, link)
    assert typed.quantity == Decimal(10) and upd_scans.confirmed(typed), "10 × 5 gives the row's sum"
    with sessions() as session:
        readings = [details.get("reading") for details in session.scalars(select(AuditEventRow.details).where(
            AuditEventRow.event_type == "grn.receipt_accepted"))]
    assert sorted((reading or {}).get("accepted", "") for reading in readings) == ["", "10"]


def test_a_lot_that_is_a_part_of_the_row_does_not_become_the_documents_number(delivery):
    client, sessions, link, rows, receipt_id = delivery
    assert intake(client, receipt_id, rows[0], "4").status_code == 200
    typed, _ = registry_rows(sessions, link)
    assert typed.quantity == Decimal(20) and not upd_scans.confirmed(typed)


# --- the readers without a model ---------------------------------------------------------------------------------------


def test_the_fallback_reader_checks_its_rows_by_the_same_arithmetic():
    from app.modules.warehouse.upd_lines import parse_upd_lines

    text = ("1 Разъём XH-2P 796 шт 20,000 5,00 50,00 без акциза 20% 10,00 60,00\n"
            "2 Разъём PH-3 796 шт 6,000 1 250,00 7 500,00 без акциза 20% 1 500,00 9 000,00\n"
            "3 Клемма KK-7 796 шт 4,000\n")
    assert [line.check for line in parse_upd_lines(text)] == [CHECK_QUANTITY, "", ""]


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
    delivery = {"name": "Доставка груза", "qty": None, "price": None, "net": 300, "gross": 360}
    assert [line.check for line in model_view([page(RIGHT, delivery, {**RIGHT, "qty": None})]).lines] == ["", "", CHECK_UNREAD]
