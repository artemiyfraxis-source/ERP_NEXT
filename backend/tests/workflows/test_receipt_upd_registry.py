"""«Поставка» → «Реестр УПД» (owner 26.10.2026, relaying Витя): the УПД of every delivery the warehouse takes in lands in
the purchasing registry once a line is accepted — a paper scan as origin «scan» (header from the delivery, lines from
the model's reading), an ЭДО file as an ordinary «edo» document. Idempotent, the buyer's word stays, a copy of a
document the registry already holds becomes its twin, a failing push never costs the lot, and the backfill brings the
deliveries taken in before."""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import select

from app.modules.purchasing import upd_registry as repo
from app.modules.purchasing import upd_scans
from app.modules.purchasing.edo_xml import edo_document_id, parse_edo_xml
from app.modules.purchasing.infrastructure import (
    DocumentFileRow,
    SqlAlchemyPurchasingUnitOfWork,
    UpdDocumentRow,
    UpdLineRow,
)
from app.modules.warehouse.infrastructure import (
    SqlAlchemyWarehouseUnitOfWork,
    StockLotRow,
    WarehouseReceiptFileRow,
)
from app.modules.warehouse.receipt_scan import RecognisedUpd
from app.modules.warehouse.scan_reading import ScanReading, model_view, reading_json
from app.modules.warehouse.upd_lines import UpdLine
from app.shared.persistence import AuditEventRow
from app.workflows import receipt_upd_registry as flow
from app.modules.warehouse import receipts_api
from tests.factories import Actor
from tests.warehouse.test_receipts import HEADER, LINE, NOW, stand  # noqa: F401 — fixture

FIXTURES = Path(__file__).parents[1] / "purchasing" / "fixtures" / "edo"
UPD_XML = (FIXTURES / "upd-503.xml").read_bytes()
EDO_ID = edo_document_id(parse_edo_xml(UPD_XML.decode("cp1251"), "upd.xml").id_file)
PDF = b"%PDF-1.4\n% scan of a paper UPD\n"
READING = ScanReading(
    RecognisedUpd(supplier="ООО «Ромашка Электро»", inn="7701234560", upd_number="123", upd_date=date(2026, 10, 20),
                  invoice_number="СЧ-45", invoice_date=date(2026, 10, 1)),
    (
        UpdLine(article="CON-001", name="Разъём CON-001", quantity=Decimal("10"), unit="шт",
                invoice_quantity=Decimal("10"), invoice_unit="шт", supplier_code="RS-1", number="1"),
        UpdLine(article="", name="Провод 0,5 мм2", quantity=Decimal("300"), unit="м", invoice_quantity=Decimal("3"),
                invoice_unit="рул", supplier_code="W-05", number="2"),
    ),
    engine="gpt-test",
)


def _file(sessions, content: bytes = PDF, kind: str = "application/pdf", name: str = "УПД.pdf",
          reading: ScanReading | None = READING) -> str:
    file_id = uuid4()
    with sessions() as session:
        session.add(WarehouseReceiptFileRow(
            id=file_id, file_name=name, content_type=kind, size=len(content), content=content, uploaded_by="Кладовщик",
            uploaded_at=NOW, recognition=reading_json(reading) if reading is not None else "",
        ))
        session.commit()
    return f"/api/stock/receipts/files/{file_id}"


def _receipt(client, **fields) -> dict:
    response = client.post("/api/stock/receipts", json={**HEADER, **fields})
    assert response.status_code == 200, response.text
    return response.json()


def _accept(client, receipt_id, **fields):
    response = client.post(f"/api/stock/receipts/{receipt_id}/accept", json={**LINE, "acceptance_id": str(uuid4()), **fields})
    assert response.status_code == 200, response.text
    return response.json()


def _doc(sessions, document_id: str) -> UpdDocumentRow | None:
    with sessions() as session:
        return session.get(UpdDocumentRow, document_id)


def _lines(sessions, document_id: str, source: str = "google") -> list[UpdLineRow]:
    with sessions() as session:
        return list(session.scalars(select(UpdLineRow).where(
            UpdLineRow.document_id == document_id, UpdLineRow.source == source).order_by(UpdLineRow.seq)))


def _imports(sessions) -> int:
    with sessions() as session:
        return len(list(session.scalars(
            select(AuditEventRow).where(AuditEventRow.event_type == "purchasing.upd_scan_imported"))))


def _scan_id(link: str) -> str:
    return f"wh-{link.rsplit('/', 1)[1]}"


def test_migration_lets_the_scan_origin_in_and_its_downgrade_removes_only_scans(tmp_path, monkeypatch):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "erp.db"
    config = Config(str(Path(__file__).parents[2] / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", f"sqlite+pysqlite:///{path.as_posix()}")
    command.upgrade(config, "0153_upd_scan_origin")
    insert = ("INSERT INTO purchasing_upd_documents (id, origin, file_name, folder, md5, status, kind, tag, issues, model, "
              "number, seller_name, seller_inn, seller_kpp, buyer_inn, basis, payment_doc, line_count, drive_url, "
              "parser_updated, synced_at, created_at) VALUES (?, ?, 'f', '', '', 'Разобран', 'УПД', '', '', '', '1', '', "
              "'', '', '', '', '', 0, '', '', '2026-10-26', '2026-10-26')")
    with sqlite3.connect(path) as connection:
        connection.execute(insert, ("wh-1", "scan"))
        connection.execute(insert, ("edo-1", "edo"))
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(insert, ("x-1", "paper"))
    command.downgrade(config, "0151_upd_llm_recognition")
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT id FROM purchasing_upd_documents").fetchall() == [("edo-1",)]
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(insert, ("wh-2", "scan"))


def test_the_delivery_prd_goes_into_the_registry_as_the_payment_document(stand):  # noqa: F811
    client, sessions = stand
    link = _file(sessions)
    receipt = _receipt(client, scan_file=link, prd_number="916", prd_date="2026-10-19")
    _accept(client, receipt["id"])
    assert _doc(sessions, _scan_id(link)).payment_doc == "№ 916 от 19.10.2026"
    plain = _file(sessions)
    _accept(client, _receipt(client, scan_file=plain, upd_number="124")["id"])  # another УПД
    assert _doc(sessions, _scan_id(plain)).payment_doc == ""


def test_an_accepted_scan_lands_in_the_registry_as_a_scan_document_needing_a_check(stand):  # noqa: F811
    client, sessions = stand
    link = _file(sessions)
    receipt = _receipt(client, scan_file=link)
    _accept(client, receipt["id"])
    doc = _doc(sessions, _scan_id(link))
    assert doc is not None and doc.origin == "scan" and doc.kind == "УПД"
    assert (doc.number, doc.doc_date, doc.seller_name, doc.seller_inn) == (
        "123", date(2026, 10, 20), "ООО «Ромашка Электро»", "7701234560")
    assert doc.basis == "Счёт № СЧ-45 от 01.10.2026" and doc.folder == "Склад ЦАР" and doc.model == "Склад: gpt-test"
    assert doc.status == "Требует проверки" and doc.line_count == 2
    assert [(line.seq, line.name, line.article, line.quantity, line.unit) for line in _lines(sessions, doc.id)] == [
        (1, "Разъём CON-001", "CON-001", Decimal("10"), "шт"), (2, "Провод 0,5 мм2", "W-05", Decimal("3"), "рул"),
    ]
    with sessions() as session:
        assert session.get(DocumentFileRow, doc.file_id).content == PDF


def test_the_registry_lists_scans_apart_under_needs_review(stand):  # noqa: F811
    client, sessions = stand
    link = _file(sessions)
    _accept(client, _receipt(client, scan_file=link)["id"])
    with sessions() as session:
        listing = repo.list_documents(session, repo.ListFilter(origin="scan"))
    assert listing["origins"]["scan"] == 1 and listing["total"] == 1
    [card] = listing["items"]
    assert card["origin"] == "scan" and card["status"] == "needs_review"
    with sessions() as session:
        assert repo.list_documents(session, repo.ListFilter(review=True))["total"] == 1


def test_a_second_accept_writes_nothing_and_a_changed_header_updates_the_document(stand):  # noqa: F811
    client, sessions = stand
    link = _file(sessions)
    receipt = _receipt(client, scan_file=link)
    _accept(client, receipt["id"])
    before = _doc(sessions, _scan_id(link)).parser_updated
    _accept(client, receipt["id"], article="CON-002")
    assert _doc(sessions, _scan_id(link)).parser_updated == before and _imports(sessions) == 1
    edited = client.put(f"/api/stock/receipts/{receipt['id']}",
                        json={**HEADER, "scan_file": link, "upd_number": "123/1", "version": receipt["version"]})
    assert edited.status_code == 200, edited.text
    _accept(client, receipt["id"], article="CON-003")
    doc = _doc(sessions, _scan_id(link))
    assert doc.number == "123/1" and doc.parser_updated != before and _imports(sessions) == 2
    assert len(_lines(sessions, doc.id)) == 2


def test_the_buyers_saved_version_is_never_overwritten_and_the_change_is_flagged(stand):  # noqa: F811
    client, sessions = stand
    link = _file(sessions)
    receipt = _receipt(client, scan_file=link)
    _accept(client, receipt["id"])
    document_id = _scan_id(link)
    header = {"number": "123", "date": "2026-10-20", "seller_name": "ООО Ромашка", "seller_inn": "7701234560",
              "seller_kpp": "", "buyer_inn": "", "total_net": 100_00, "total_vat": 22_00, "total_gross": 122_00}
    uow = SqlAlchemyPurchasingUnitOfWork(sessions)
    with uow:
        repo.save_manual(uow, document_id, header, [{"seq": 1, "name": "Разъём", "quantity": "10", "price": "10"}],
                         _doc(sessions, document_id).parser_updated, None, Actor(name="Витя", department="Закупки"), NOW)
        uow.commit()
    client.put(f"/api/stock/receipts/{receipt['id']}",
               json={**HEADER, "scan_file": link, "upd_number": "124", "version": receipt["version"]})
    _accept(client, receipt["id"], article="CON-002")
    doc = _doc(sessions, document_id)
    assert doc.manual_header["number"] == "123" and doc.manual_header["total_gross"] == 122_00
    assert [line.name for line in _lines(sessions, document_id, "manual")] == ["Разъём"]
    assert doc.number == "124"  # the parser's side follows the delivery
    with sessions() as session:
        card = repo.document_detail(session, document_id)
    assert card["manual"] is True and card["changed_in_parser"] is True and card["number"] == "123"


def test_an_edo_file_of_a_delivery_lands_as_an_edo_document_once(stand):  # noqa: F811
    client, sessions = stand
    link = _file(sessions, UPD_XML, "application/xml", "upd.xml", reading=None)
    receipt = _receipt(client, scan_file=link, supplier='ООО "Ромашка Электро"', upd_number="РЭ-0915",
                       upd_date="2026-09-15")
    _accept(client, receipt["id"])
    doc = _doc(sessions, EDO_ID)
    assert doc is not None and doc.origin == "edo" and doc.number == "РЭ-0915"
    assert _doc(sessions, _scan_id(link)) is None
    result = flow.push_receipt(lambda: SqlAlchemyWarehouseUnitOfWork(sessions),
                               lambda: SqlAlchemyPurchasingUnitOfWork(sessions), UUID(receipt["id"]),
                               Actor(name="Кладовщик", department="Склад"), NOW)
    assert result["status"] == "unchanged" and result["origin"] == "edo" and result["document_id"] == EDO_ID


def test_a_scan_of_a_upd_the_registry_holds_from_edo_becomes_its_twin(stand):  # noqa: F811
    client, sessions = stand
    uow = SqlAlchemyPurchasingUnitOfWork(sessions)
    with uow:
        repo.import_edo(uow, [("upd.xml", UPD_XML)], Actor(name="Витя", department="Закупки"), NOW)
        uow.commit()
    reading = ScanReading(RecognisedUpd(supplier='ООО "Ромашка Электро"', inn="7701000019", upd_number="РЭ-0915",
                                        upd_date=date(2026, 9, 15)))
    link = _file(sessions, reading=reading)
    receipt = _receipt(client, scan_file=link, supplier='ООО "Ромашка Электро"', upd_number="РЭ-0915",
                       upd_date="2026-09-15")
    _accept(client, receipt["id"])
    scan = _doc(sessions, _scan_id(link))
    assert scan.seller_inn == "7701000019" and scan.twin_of == EDO_ID
    assert _doc(sessions, EDO_ID).twin_of is None


# The document reader's answer for a scan (app.shared.doc_reader, 26.10.2026): one reading gives the delivery its rows
# and the registry its money, basis and payments.
RAW = {
    "docKind": "UPD", "number": "123", "date": "2026-10-20", "sellerName": "ООО «Ромашка Электро»",
    "sellerInn": "7707083893", "sellerKpp": "770701001", "buyerInn": "5040191181",
    "basis": "Счет № СЧ-45 от 01.10.2026; Договор поставки № 7 от 01.01.2026",
    "paymentDoc": "№ 916 от 19.10.2026, № 917 от 20.10.2026", "totalNet": 1500, "totalVat": 330, "totalGross": 1830,
    "lines": [
        {"seq": 1, "article": "RS-1", "name": "Разъём CON-001", "unitCode": "796", "unit": "шт", "qty": 10,
         "price": 100, "net": 1000, "vatRate": "22%", "vat": 220, "gross": 1220},
        {"seq": 2, "article": "W-05", "name": "Провод 0,5 мм2 (в рулоне 100 м)", "unit": "рул", "qty": 5,
         "price": 100, "net": 500, "vatRate": "22%", "vat": 110, "gross": 610},
    ],
}
MODEL_READING = model_view([RAW], engine="gpt-test")


def test_a_scan_read_by_the_document_reader_lands_with_its_money_basis_payments_and_verdict(stand):  # noqa: F811
    client, sessions = stand
    link = _file(sessions, reading=MODEL_READING)
    receipt = _receipt(client, scan_file=link, prd_number="916, 917", prd_date="2026-10-19")
    _accept(client, receipt["id"])
    doc = _doc(sessions, _scan_id(link))
    assert (doc.origin, doc.kind, doc.status, doc.issues) == ("scan", "УПД", "Разобран", "")
    assert (doc.total_net, doc.total_vat, doc.total_gross) == (150_000, 33_000, 183_000)
    assert (doc.seller_inn, doc.seller_kpp, doc.buyer_inn) == ("7707083893", "770701001", "5040191181")
    assert doc.basis == RAW["basis"], "the invoice the scan gave is kept: the reading's whole basis"
    assert doc.payment_doc == "№ 916 от 19.10.2026, № 917 от 20.10.2026", "every payment with its date"
    assert doc.model == "Склад: gpt-test" and doc.line_count == 2
    rows = [(line.seq, line.name, line.article, line.quantity, line.unit, line.price, line.net, line.vat, line.gross,
             line.vat_rate) for line in _lines(sessions, doc.id)]
    assert rows == [
        (1, "Разъём CON-001", "RS-1", Decimal("10"), "шт", Decimal("100"), 100_000, 22_000, 122_000, "22"),
        (2, "Провод 0,5 мм2 (в рулоне 100 м)", "W-05", Decimal("5"), "рул", Decimal("100"), 50_000, 11_000, 61_000,
         "22"),
    ], "the invoiced quantity and unit, as the registry keeps a УПД (the warehouse put 500 м on stock)"
    with sessions() as session:
        listing = repo.list_documents(session, repo.ListFilter(origin="scan"))
    assert listing["items"][0]["status"] == "parsed"


def test_the_storekeepers_header_wins_and_the_checks_run_on_it(stand):  # noqa: F811
    client, sessions = stand
    short = model_view([{**RAW, "totalGross": 2000}, None], engine="gpt-test")
    link = _file(sessions, reading=replace(short, warning="Модель не прочитала стр. 2 — они прочитаны запасным способом"))
    receipt = _receipt(client, scan_file=link, upd_number="123/1", invoice_number="СЧ-46", prd_number="",
                       supplier="ООО «Василёк»")
    _accept(client, receipt["id"])
    doc = _doc(sessions, _scan_id(link))
    assert (doc.number, doc.seller_name, doc.basis, doc.payment_doc) == (
        "123/1", "ООО «Василёк»", "Счёт № СЧ-46 от 01.10.2026", ""), "what the storekeeper typed"
    assert (doc.seller_inn, doc.seller_kpp) == ("", ""), "another seller than the scan names: neither ИНН nor КПП"
    assert doc.status == "Требует проверки" and doc.total_gross == 200_000
    for issue in ("модель не прочитала стр. 2 — их строк в разборе нет", "сумма строк 1830 ≠ итог документа 2000",
                  "нет ИНН продавца"):
        assert issue in doc.issues, issue
    assert "запасным способом" not in doc.issues, "the warehouse's fallback note is not repeated"
    assert "нет номера документа" not in doc.issues


def test_the_inn_is_not_taken_from_a_scan_naming_another_seller():
    receipt = {"supplier": "ООО «Василёк»", "warehouse": "ЖУК", "upd_number": "7", "upd_date": None,
               "invoice_number": "", "invoice_date": None}
    file = flow.ReceiptFile(uuid4(), "УПД.pdf", "application/pdf", "")
    doc = flow.scan_document(receipt, file, READING)
    assert doc.seller_inn == "" and doc.basis == "" and doc.folder == "Склад ЖУК"
    assert flow.scan_document({**receipt, "supplier": "Ромашка Электро"}, file, READING).seller_inn == "7701234560"
    assert flow.scan_document(receipt, file, None).lines == ()


def test_a_failing_push_never_costs_the_accepted_lot(stand, monkeypatch):  # noqa: F811
    client, sessions = stand

    def broken(*args, **kwargs):
        raise RuntimeError("реестр недоступен")

    monkeypatch.setattr(upd_scans, "import_scan", broken)
    link = _file(sessions)
    receipt = _receipt(client, scan_file=link)
    body = _accept(client, receipt["id"])
    assert body["lot"]["article"] == "CON-001"
    with sessions() as session:
        assert session.scalar(select(StockLotRow).where(StockLotRow.receipt_id == UUID(receipt["id"]))) is not None
    assert _doc(sessions, _scan_id(link)) is None
    monkeypatch.undo()
    _accept(client, receipt["id"], article="CON-002")  # the next accept retries
    assert _doc(sessions, _scan_id(link)) is not None


def test_a_delivery_without_a_file_or_without_accepted_lines_is_skipped(stand):  # noqa: F811
    client, sessions = stand
    _accept(client, _receipt(client)["id"])
    with sessions() as session:
        assert session.scalar(select(UpdDocumentRow)) is None
    link = _file(sessions)
    receipt = _receipt(client, scan_file=link, upd_number="124")  # another УПД
    result = flow.push_receipt(lambda: SqlAlchemyWarehouseUnitOfWork(sessions),
                               lambda: SqlAlchemyPurchasingUnitOfWork(sessions), UUID(receipt["id"]),
                               Actor(name="Кладовщик", department="Склад"), NOW)
    assert result["status"] == "skipped" and result["reason"] == "ни одна строка поставки не принята"


def test_backfill_dry_run_writes_nothing_apply_pushes_each_delivery_once(stand, monkeypatch):  # noqa: F811
    client, sessions = stand
    monkeypatch.setattr(receipts_api, "push_after_accept", lambda *args, **kwargs: None)  # deliveries taken in before
    scan = _file(sessions)
    edo = _file(sessions, UPD_XML, "application/xml", "upd.xml", reading=None)
    _accept(client, _receipt(client, scan_file=scan)["id"])
    _accept(client, _receipt(client, scan_file=edo, upd_number="124")["id"])
    _receipt(client, scan_file=_file(sessions), upd_number="125")  # no line accepted
    _accept(client, _receipt(client, upd_number="—", scan_file="")["id"])  # no file
    with sessions() as session:
        assert session.scalar(select(UpdDocumentRow)) is None
    warehouse = lambda: SqlAlchemyWarehouseUnitOfWork(sessions)  # noqa: E731
    purchasing = lambda: SqlAlchemyPurchasingUnitOfWork(sessions)  # noqa: E731
    actor = Actor(name="перенос", department="")
    dry = flow.backfill(warehouse, purchasing, actor, NOW, apply=False)
    assert sorted(item["status"] for item in dry) == ["created", "created"]
    with sessions() as session:
        assert session.scalar(select(UpdDocumentRow)) is None
    applied = flow.backfill(warehouse, purchasing, actor, NOW, apply=True)
    assert sorted((item["origin"], item["status"]) for item in applied) == [("edo", "created"), ("scan", "created")]
    assert _doc(sessions, _scan_id(scan)) is not None and _doc(sessions, EDO_ID) is not None
    again = flow.backfill(warehouse, purchasing, actor, NOW, apply=True)
    assert sorted(item["status"] for item in again) == ["unchanged", "unchanged"]
    assert "Итого 2 — unchanged: 2." in flow.format_report(again, applied=True)


def test_a_scan_read_without_the_model_keeps_the_version_it_had_before_the_pages_were_kept():
    import hashlib
    import json
    from dataclasses import asdict

    doc = upd_scans.ScanDocument(file_key="f", file_name="УПД.pdf", folder="Склад ЦАР", number="123",
                                 day=date(2026, 10, 20), seller_name="ООО Пример", seller_inn="", basis="", engine="tesseract",
                                 lines=(upd_scans.ScanLine(name="Хомут", article="", unit="шт", quantity=Decimal("5")),))
    before = {name: value for name, value in asdict(doc).items() if name not in ("pages", "undecoded")}
    before["lines"] = [{name: line[name] for name in ("name", "article", "unit", "quantity", "number")} for line in before["lines"]]
    old = "wh|" + hashlib.sha1(json.dumps(before, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()
    assert upd_scans.version(doc) == old, "the merge alone must not flag checked scan documents as changed"
    assert upd_scans.version(replace(doc, pages=({"number": "123"},))) != old
    assert upd_scans.version(replace(doc, undecoded="стр. 1")) != old
    assert upd_scans.version(replace(doc, lines=(replace(doc.lines[0], check="проверьте количество по документу"),))) != old
