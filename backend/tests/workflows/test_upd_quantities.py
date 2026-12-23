"""Количество, в котором разбор сомневается, принимается только словом кладовщика — это решает сервер, и слово остаётся
в журнале и в «Реестре УПД»: тот же УПД, отсканированный снова, уже ни о чём не спрашивает."""

from __future__ import annotations

import json
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.modules.purchasing import upd_doubts, upd_registry, upd_scans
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
from app.workflows.upd_quantities import QuantityRefused, check_intake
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


def text_of(refused) -> str:
    """A quantity is refused with the number to confirm beside the text."""
    detail = refused.json()["detail"]
    return detail if isinstance(detail, str) else detail["message"]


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
    assert silent.status_code == 422 and "SM-01" in text_of(silent) and "подтвердите" in text_of(silent)
    hidden = accept(client, link, answer, {"id": first, "document_quantity": "20", "upd_rows": []}, plain)
    assert hidden.status_code == 422, "leaving the row out of the request changes nothing"
    empty = accept(client, link, answer, {"id": first}, plain)
    assert empty.status_code == 422 and "укажите количество" in text_of(empty), "the ordered 10 is never booked"
    stale = accept(client, link, answer, {"id": first, "document_quantity": "20", "read_quantity": "25", "confirmed": True}, plain)
    assert stale.status_code == 422 and "прочитано 20" in text_of(stale)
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
    assert typed.quantity == Decimal(10) and upd_doubts.confirmed(typed) and "в разборе — 20" in typed.fixes
    assert ordinary.quantity == Decimal(6) and not upd_doubts.confirmed(ordinary)

    _, again = scanned(sessions, page(MISREAD, RIGHT))
    assert [(row["quantity"], row.get("check", "")) for row in again["lines"]] == [("10", ""), ("6", "")]
    assert again["registry_document"] == f"wh-{link.rsplit('/', 1)[1]}" and "Проверьте количество" not in again["note"]


def test_registry_rows_nobody_confirmed_are_asked_about_and_a_missing_row_is_named(shop):
    client, sessions, first, second = shop
    link, answer = scanned(sessions, page(MISREAD, RIGHT))
    accept(client, link, answer, {"id": second, "document_quantity": "6"})  # only the ordinary line came
    row_a, _ = registry_rows(sessions, link)
    assert row_a.quantity == Decimal(20) and not upd_doubts.confirmed(row_a)

    with sessions() as session:
        session.get(UpdDocumentRow, row_a.document_id).total_gross = 999_900
        session.commit()
    second_link, again = scanned(sessions, page(MISREAD, RIGHT))
    assert [row.get("check", "") for row in again["lines"]] == [CHECK_QUANTITY, ""]
    assert "1 строка — кол-во" in again["note"] and again["missing"].startswith("В документе 9 999,00 ₽, прочитано 2 строки")
    refused = accept(client, second_link, again, {"id": first, "document_quantity": "20"})
    assert refused.status_code == 422, "the registry's number is a model's reading too"
    done = accept(client, second_link, again, {"id": first, "document_quantity": "10"})
    assert done.status_code == 200, done.text
    assert registry_rows(sessions, link)[0].quantity == Decimal(10), "his word is written where the next scan looks"


def test_what_edo_sent_is_not_doubted_and_a_buyers_row_is_only_when_he_left_the_number_as_read(shop):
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
    asked = [(row["quantity"], row.get("check")) for row in scanned(sessions, page(MISREAD, RIGHT))[1]["lines"]]
    assert asked == [("20", CHECK_QUANTITY)], "saving the card does not make the model's number his"
    with sessions() as session:
        session.scalar(select(UpdLineRow).where(UpdLineRow.source == "manual")).quantity = Decimal(12)
        session.commit()
    assert [(row["quantity"], row.get("check")) for row in scanned(sessions, page(MISREAD, RIGHT))[1]["lines"]] == [("12", None)]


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
    assert typed.quantity == Decimal(10) and typed.fixes.count(upd_doubts.CONFIRMED) == 1


def test_a_share_named_by_the_request_is_not_a_number_of_its_own(shop):
    """«20, of the row's 10» would pass as a typed number: how much of a row is the line's is the server's proposal."""
    client, sessions, first, _second = shop
    link, answer = scanned(sessions, page(MISREAD, RIGHT))
    for quantity in ("10", "19", "0", "junk"):
        refused = accept(client, link, answer, {"id": first, "document_quantity": "20", "upd_rows": [{"index": 0, "quantity": quantity}]})
        assert refused.status_code == 422 and refused.json()["detail"]["read_quantity"] == "20", refused.text


def test_the_word_is_the_number_that_was_shown_in_every_copy_of_the_document(shop):
    client, sessions, first, second = shop
    link, answer = scanned(sessions, page(MISREAD, RIGHT))
    accept(client, link, answer, {"id": second, "document_quantity": "6"})  # the registry has 20, in doubt
    again_link, again = scanned(sessions, page(item("XH-2P", 25, net=50), RIGHT))  # the second scan was read as 25
    assert [row["quantity"] for row in again["lines"]] == ["20", "6"], "the registry's number is shown"
    stale = accept(client, again_link, again, {"id": first, "document_quantity": "25", "read_quantity": "25", "confirmed": True})
    assert stale.status_code == 422, "nobody saw 25"
    done = accept(client, again_link, again, {"id": first, "document_quantity": "20", "read_quantity": "20", "confirmed": True})
    assert done.status_code == 200, done.text
    for of in (link, again_link):
        [word] = upd_doubts.words_of(registry_rows(sessions, of)[0])
        assert ": 20, в разборе — " in word and registry_rows(sessions, of)[0].quantity == Decimal(20)


def test_a_number_typed_for_a_line_taken_off_the_row_is_not_the_documents(shop):
    client, sessions, first, second = shop
    link, answer = scanned(sessions, page(item("XH-2P", 10, net=100), RIGHT))  # 10 × 5 is not 100; 10 are ordered
    done = client.post(URL, json={
        "lines": [{"grn_category": "PPM", "version": 1, "id": first, "document_quantity": "10", "upd_rows": []},
                  {"grn_category": "PPM", "version": 1, "id": second, "document_quantity": "6"}],
        "unlinked_rows": [0], "document_number": "771", "document_date": "2026-10-20", "warehouse": "ЦАР",
        "scan_file": link, "recognised": answer["recognised"]})
    assert done.status_code == 200, done.text
    [reading] = [line["reading"] for line in delivery_event(sessions)["lines"] if "reading" in line]
    assert reading["unlinked"] is True and reading["confirmed"] is False
    row = registry_rows(sessions, link)[0]
    assert not upd_doubts.confirmed(row) and upd_doubts.stored(row).text == CHECK_QUANTITY


def test_two_rows_of_one_name_keep_their_own_doubts(shop):
    client, sessions, _first, second = shop
    twice = [item("XH-2P", 20, net=50), item("XH-2P", 7), RIGHT]
    link, answer = scanned(sessions, page(*twice))
    accept(client, link, answer, {"id": second, "document_quantity": "6"})
    key = f"wh-{link.rsplit('/', 1)[1]}"
    with SqlAlchemyPurchasingUnitOfWork(sessions) as uow:
        assert upd_scans.confirm_rows(uow, key, [upd_scans.Decision("Разъём XH-2P", 0, Decimal(10))],
                                      Actor(name="Кладовщик", department="Склад"), NOW) == 1
        uow.commit()
    again = scanned(sessions, page(*twice))[1]
    assert [(row["quantity"], row.get("check")) for row in again["lines"]] == [("10", None), ("7", None), ("6", None)]


def test_a_card_opened_before_the_storekeepers_word_does_not_write_over_it(shop):
    client, sessions, first, second = shop
    link, answer = scanned(sessions, page(MISREAD, RIGHT))
    accept(client, link, answer, {"id": second, "document_quantity": "6"})
    key = f"wh-{link.rsplit('/', 1)[1]}"

    def save(card):
        with SqlAlchemyPurchasingUnitOfWork(sessions) as uow:
            upd_registry.save_manual(uow, key, card["header"], card["lines"], card["parser_updated"], card["manual_saved_at"],
                                     Actor(name="Закупщик", department="Закупки"), NOW, card.get("confirmed_version"))
            uow.commit()

    def card():
        with SqlAlchemyPurchasingUnitOfWork(sessions) as uow:
            return upd_registry.document_detail(uow.session, key)

    save(card())
    opened = card()
    assert CHECK_QUANTITY in opened["lines"][0]["issues"]
    again_link, again = scanned(sessions, page(MISREAD, RIGHT))
    assert accept(client, again_link, again, {"id": first, "document_quantity": "10"}).status_code == 200
    with pytest.raises(upd_registry.UpdError, match="Кладовщик подтвердил"):
        save(opened)
    now = card()
    assert now["lines"][0]["quantity"] == "10" and upd_doubts.CONFIRMED in now["lines"][0]["fixes"][0]
    assert CHECK_QUANTITY not in now["lines"][0]["issues"]
    save(now)
    assert upd_doubts.CONFIRMED in card()["lines"][0]["fixes"][0]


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
        assert refused.status_code == 422 and "подтвердите" in text_of(refused), refused.text
    assert intake(client, receipt_id, rows[1], "6").status_code == 200, "an ordinary row asks nothing"
    done = intake(client, receipt_id, rows[0], "10", upd_row={**key, "read_quantity": "20", "confirmed": True})
    assert done.status_code == 200, done.text
    typed, _ = registry_rows(sessions, link)
    assert typed.quantity == Decimal(10) and upd_doubts.confirmed(typed), "10 × 5 gives the row's sum"
    with sessions() as session:
        readings = [details.get("reading") for details in session.scalars(select(AuditEventRow.details).where(
            AuditEventRow.event_type == "grn.receipt_accepted"))]
    assert sorted((reading or {}).get("accepted", "") for reading in readings) == ["", "10"]


def test_a_lot_that_is_a_part_of_the_row_does_not_become_the_documents_number(delivery):
    client, sessions, link, rows, receipt_id = delivery
    assert intake(client, receipt_id, rows[0], "4").status_code == 200
    typed, _ = registry_rows(sessions, link)
    assert typed.quantity == Decimal(20) and not upd_doubts.confirmed(typed)


def test_a_name_changed_or_two_of_one_name_do_not_take_the_number_past_the_word(delivery):
    client, sessions, link, rows, receipt_id = delivery
    key = {"file_id": link.rsplit("/", 1)[1], "source_line_key": rows[0]["source_line_key"]}
    clean = {**key, "source_line_key": rows[1]["source_line_key"]}
    for name, said in (("Совсем другое", {}), ("", {}), ("Разъём CON-001", {"upd_row": clean}), ("Совсем другое", {"upd_row": key}),
                       ("Разъём CON-001", {"upd_row": {"file_id": str(uuid4()), "source_line_key": "line:9"}})):
        refused = intake(client, receipt_id, {**rows[0], "upd_name": name}, "20", **said)
        assert refused.status_code == 422 and refused.json()["detail"]["read_quantity"] == "20", (name, refused.text)
    assert intake(client, receipt_id, {**rows[0], "upd_name": "Совсем другое"}, "3").status_code == 200, "a number of his own"
    done = intake(client, receipt_id, {**rows[0], "upd_name": "Совсем другое"}, "20", upd_row={**key, "read_quantity": "20", "confirmed": True})
    assert done.status_code == 200, done.text


def test_a_delivery_that_only_names_the_document_is_held_by_the_registrys_rows(delivery):
    client, sessions, link, rows, receipt_id = delivery
    assert intake(client, receipt_id, rows[1], "6").status_code == 200  # the document is in the registry now
    typed = client.post("/api/stock/receipts", json={**RECEIPT, "supplier": "ООО «Элитан»", "upd_number": "771", "upd_date": "2026-10-20"})
    assert typed.status_code == 200, typed.text
    refused = intake(client, typed.json()["id"], rows[0], "20")
    assert refused.status_code == 422 and "подтвердите" in text_of(refused)
    said = {"upd_row": {"read_quantity": "20", "confirmed": True}}
    assert intake(client, typed.json()["id"], rows[0], "20", **said).status_code == 200
    [word] = upd_doubts.words_of(registry_rows(sessions, link)[0])
    assert ": 20, в разборе — 20" in word


def test_a_row_is_looked_up_in_the_scan_it_came_from(delivery):
    """The delivery's file is the last one scanned: a row of the first scan is not in its answer."""
    client, sessions, _link, rows, receipt_id = delivery
    other, _ = scanned(sessions, page(item("ZZ-9", 4), number="772"))
    saved = client.get(f"/api/stock/receipts/{receipt_id}").json()["receipt"]
    fields = {key: saved[key] for key in RECEIPT if key in saved}
    changed = client.put(f"/api/stock/receipts/{receipt_id}", json={**fields, "upd_number": "771", "upd_date": "2026-10-20",
                                                                     "scan_file": other, "version": saved["version"]})
    assert changed.status_code == 200, changed.text
    key = {"file_id": rows[0]["file_id"], "source_line_key": rows[0]["source_line_key"]}
    refused = intake(client, receipt_id, rows[0], "20", upd_row=key)
    assert refused.status_code == 422, refused.text
    assert intake(client, receipt_id, rows[0], "20", upd_row={**key, "read_quantity": "20", "confirmed": True}).status_code == 200
    with sessions() as session:
        readings = [details.get("reading") for details in session.scalars(select(AuditEventRow.details).where(
            AuditEventRow.event_type == "grn.receipt_accepted"))]
    assert readings[0]["confirmed"] is True


def test_a_number_a_suppliers_rule_made_of_a_doubtful_one_needs_the_word_too():
    row = {"upd_name": "Провод", "source_line_key": "line:1", "quantity": "3", "unit": "рул", "invoice_quantity": "3", "invoice_unit": "рул",
           "check": CHECK_QUANTITY}
    said = {"line_key": "line:1", "upd_name": "Провод", "actor": Actor(name="Кладовщик", department="Склад"), "unit": "м"}
    with pytest.raises(QuantityRefused, match="3 рул") as refused:
        check_intake([row], quantity=Decimal(300), read_quantity=None, confirmed=False, **said)
    assert refused.value.detail()["read_quantity"] == "300", "what the screen shows is what it asks to confirm"
    for quantity, confirmed in ((300, True), (250, False)):  # «Верно: 300 м» or a number of his own
        verdict = check_intake([row], quantity=Decimal(quantity), read_quantity=Decimal(300), confirmed=True, **said)
        [reading] = verdict.readings.values()
        assert (reading["confirmed"], reading["read"], verdict.decisions) == (confirmed, "3", ())


def test_of_two_rows_of_one_name_the_doubtful_number_is_held_and_its_own_row_confirmed():
    rows = [{"upd_name": "Разъём", "quantity": "7", "unit": "шт"}, {"upd_name": "Разъём", "quantity": "20", "unit": "шт", "check": CHECK_QUANTITY}]
    said = {"line_key": "", "upd_name": "разъём", "actor": Actor(name="Кладовщик", department="Склад"), "unit": "шт"}
    assert check_intake(rows, quantity=Decimal(7), read_quantity=None, confirmed=False, **said).readings == {}
    with pytest.raises(QuantityRefused):
        check_intake(rows, quantity=Decimal(20), read_quantity=None, confirmed=False, **said)
    verdict = check_intake(rows, quantity=Decimal(20), read_quantity=Decimal(20), confirmed=True, **said)
    assert verdict.decisions == (upd_scans.Decision("Разъём", 1, Decimal(20)),)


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
