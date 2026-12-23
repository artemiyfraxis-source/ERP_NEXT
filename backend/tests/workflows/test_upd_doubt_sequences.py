"""Сомнение в количестве — факт в строке реестра УПД: что бы ни происходило с документом и в каком порядке, сомнительная
строка без слова кладовщика остаётся сомнительной и не принимается, а подтверждённая остаётся с его числом.

Every ordered pair of the events and a fixed sample of longer sequences, each on a УПД of its own."""

from __future__ import annotations

import json
import random
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select, update

from app.modules.purchasing import upd_doubts, upd_pdf, upd_registry, upd_scans
from app.modules.purchasing.infrastructure import SqlAlchemyPurchasingUnitOfWork, UpdDocumentRow, UpdLineRow
from app.modules.purchasing.rb_import import Importer, Report
from app.modules.receiving.infrastructure import ReceivingLineRow
from app.modules.warehouse.infrastructure import WarehouseReceiptFileRow
from app.modules.warehouse.receipt_scan import RecognisedUpd
from app.modules.warehouse.scan_jobs import ScanJobRow
from app.modules.warehouse.scan_reading import ScanReading, merge_readings, model_view, reading_json
from app.modules.warehouse.scan_recognition import scan_answer
from app.modules.warehouse.upd_lines import parse_upd_lines
from app.shared.doc_reader import closing
from tests.factories import Actor
from tests.warehouse.test_receipts import NOW, stand  # noqa: F401 — fixture
from tests.workflows.test_receiving_by_upd import PDF, _as, _supplier, _waiting
from tests.workflows.test_upd_quantities import URL, item, page, sources

BUYER = Actor(name="Закупщик", department="Закупки")
DOUBT, CONFIRMED, PERSON = "doubt", "confirmed", "person"


class Shop:
    """One УПД of two rows: «XH…» read as 20 where the document says 10 (10 × 5 = 50), «PH…» read right."""

    def __init__(self, client, sessions, number: int) -> None:
        self.client, self.sessions, self.number = client, sessions, number
        self.bad, self.good = f"XH{number}A2", f"PH{number}B3"
        self.upd = f"77{number:03d}"
        self.content = page(item(self.bad, 20, net=50), item(self.good, 6), number=self.upd)
        self.scan: tuple[str, dict] | None = None
        self.state, self.quantity = DOUBT, Decimal(20)
        self.trail: list[str] = []

    # --- the events ---------------------------------------------------------------------------------------------

    def scan_by_model(self) -> None:
        self._scanned(model_view([self.content], engine="m"))

    def scan_by_fallback(self) -> None:
        text = (f"1 Разъём {self.bad} 796 шт 20,000 5,00 50,00 без акциза 20% 10,00 60,00\n"
                f"2 Разъём {self.good} 796 шт 6,000 5,00 30,00 без акциза 20% 6,00 36,00\n")
        lines = tuple(parse_upd_lines(text))
        assert lines[0].check and not lines[1].check
        self._scanned(ScanReading(RecognisedUpd(supplier="ООО «Элитан»", inn="7801234567", upd_number=self.upd,
                                                upd_date=NOW.date()), lines, engine="tesseract"))

    def page_added(self) -> None:
        second = {**page(item(f"KK{self.number}C4", 3), number=self.upd)}
        second["lines"][0]["seq"] = 3
        self._scanned(merge_readings([model_view([self.content], engine="m"), model_view([second], engine="m")]))

    def partial_accept(self) -> None:
        self._have_a_scan()
        self._waits(self.good, "6")
        done = self._accept(self.good, "6")
        assert done.status_code == 200, (self.trail, done.text)

    def pdf_read_again(self) -> None:
        document = self._document()
        with SqlAlchemyPurchasingUnitOfWork(self.sessions) as uow:
            if document is None or document.origin == "google":
                key = document.id if document else f"pdf-{self.number}"
                if document is None:
                    uow.session.add(UpdDocumentRow(
                        id=key, origin="google", file_name="УПД.pdf", folder="", md5=key, status="В очереди", kind="", tag="", issues="",
                        model="", line_count=0, drive_url="", parser_updated="", synced_at=NOW, created_at=NOW))
                    uow.session.flush()
                upd_pdf.store_parse(uow, key, closing.closing_doc([self.content]), "m", BUYER, NOW)
            else:
                upd_scans.import_scan(uow, upd_scans.ScanDocument(
                    file_key=document.id[3:], file_name="УПД.pdf", folder="Склад", number=self.upd, day=document.doc_date,
                    seller_name="ООО «Элитан»", seller_inn="7801234567", basis=str(uuid4()), pages=(self.content,)), lambda: PDF, BUYER, NOW)
            uow.commit()

    def rb_transfer(self) -> None:
        document = self._document()
        if document is None:
            return self.pdf_read_again()
        with SqlAlchemyPurchasingUnitOfWork(self.sessions) as uow:
            importer = Importer.__new__(Importer)
            importer.session, importer.now, importer.report = uow.session, NOW, Report()
            blank = dict.fromkeys(("product_type_code", "unit_code", "excise", "vat_rate", "vat", "gross", "country_code", "country",
                                   "declaration", "is_service", "issues", "fixes"))
            importer.import_lines(document.id, [
                {**blank, "id": f"{document.id}-{row['seq']}", "source": "google", "seq": row["seq"], "name": row["name"], "article": "",
                 "unit": "шт", "qty": row["qty"], "price": row["price"], "net": int(row["net"] * 100)} for row in self.content["lines"]])
            uow.commit()

    def card_saved_untouched(self) -> None:
        self._save_card(None)

    def card_saved_with_another_quantity(self) -> None:
        if self._save_card("12"):
            self.state, self.quantity = PERSON, Decimal(12)

    def confirmed_as_read(self) -> None:
        self._word(None)

    def confirmed_with_another_number(self) -> None:
        self._word("10")

    # --- what must hold after any of them ----------------------------------------------------------------------------

    def holds(self) -> None:
        for read in (self.scan_by_model, self.scan_by_fallback):
            read()
            row = self._row(self.bad)
            assert self._row(self.good).get("check") is None, self.trail
            if self.state != DOUBT:
                assert (row["quantity"], row.get("check")) == (str(self.quantity), None), (self.trail, self.state)
                continue
            assert row.get("check"), self.trail
            self._waits(self.bad, "10")
            # Without a scan the server has the registry's document to judge by, once there is one.
            named = [self.scan[0], *([""] if self._document() else [])]
            for said in ({}, {"confirmed": True}, {"read_quantity": row["quantity"]}, {"upd_rows": []},
                         {"upd_rows": [{"index": 0, "quantity": "10"}]}, {"confirmed": True, "read_quantity": "19"}):
                for scan_file in named:
                    refused = self._accept(self.bad, row["quantity"], scan_file=scan_file, **said)
                    assert refused.status_code == 422, (self.trail, said, scan_file, refused.text)
                    detail = refused.json()["detail"]
                    assert detail["code"] == "quantity_check" and detail["read_quantity"] == row["quantity"]

    # --- helpers -------------------------------------------------------------------------------------------------

    def _scanned(self, reading: ScanReading) -> None:
        file_id = uuid4()
        link = f"/api/stock/receipts/files/{file_id}"
        with self.sessions() as session:
            session.add(WarehouseReceiptFileRow(id=file_id, file_name="УПД.pdf", content_type="application/pdf", size=len(PDF), content=PDF,
                                                uploaded_by="Кладовщик", uploaded_at=NOW, recognition=reading_json(reading)))
            session.commit()
        answer = scan_answer(sources(self.sessions), link, reading)
        with self.sessions() as session:
            session.add(ScanJobRow(id=uuid4(), status="done", requested_by="Кладовщик", created_at=NOW, claimed_at=NOW, finished_at=NOW,
                                   file_id=file_id, result=json.dumps(answer, ensure_ascii=False)))
            session.commit()
        self.scan = link, answer

    def _have_a_scan(self) -> None:
        if self.scan is None:
            self.scan_by_model()

    def _row(self, article: str) -> dict:
        [row] = [row for row in self.scan[1]["lines"] if article in (row.get("upd_name") or row["name"])]
        return row

    def _document(self):
        with self.sessions() as session:
            found = session.scalars(select(UpdDocumentRow).where(UpdDocumentRow.number == self.upd, UpdDocumentRow.twin_of.is_(None))).first()
            return found and SimpleNamespace(id=found.id, origin=found.origin, doc_date=found.doc_date)

    def _waits(self, article: str, ordered: str) -> str:
        """The order's line that waits for this article; a new one when the last was accepted."""
        with self.sessions() as session:
            found = session.scalar(select(ReceivingLineRow.id).where(ReceivingLineRow.article == article, ReceivingLineRow.status == "В пути"))
            count = len(session.scalars(select(ReceivingLineRow.id)).all())
        return str(found or _waiting(self.sessions, count + 1, article=article, ordered=ordered))

    def _accept(self, article: str, quantity: str, *, scan_file: str | None = None, **said):
        link, answer = self.scan
        return self.client.post(URL, json={
            "lines": [{"grn_category": "PPM", "version": 1, "id": self._waits(article, "10"), "document_quantity": quantity, **said}],
            "document_number": self.upd, "document_date": "2026-10-20", "warehouse": "ЦАР",
            "scan_file": link if scan_file is None else scan_file, "recognised": answer["recognised"]})

    def _word(self, typed: str | None) -> None:
        if self.state != DOUBT:
            return
        self.scan_by_model()  # what the storekeeper sees now
        self._waits(self.bad, "10")
        read = self._row(self.bad)["quantity"]
        done = self._accept(self.bad, typed or read, read_quantity=read, confirmed=True, upd_rows=[{"index": 0}])
        assert done.status_code == 200, (self.trail, done.text)
        self.state, self.quantity = CONFIRMED, Decimal(typed or read)

    def _save_card(self, quantity: str | None) -> bool:
        document = self._document()
        if document is None:
            return False
        with SqlAlchemyPurchasingUnitOfWork(self.sessions) as uow:
            card = upd_registry.document_detail(uow.session, document.id)
            lines = [{**line, **({"quantity": quantity} if quantity and self.bad in line["name"] else {})} for line in card["lines"]]
            upd_registry.save_manual(uow, document.id, {**card["header"], "seller_kpp": "770101001"}, lines, card["parser_updated"],
                                     card["manual_saved_at"], BUYER, NOW, card["confirmed_version"])
            uow.commit()
        return True


EVENTS = ("scan_by_model", "scan_by_fallback", "partial_accept", "pdf_read_again", "rb_transfer", "card_saved_untouched",
          "card_saved_with_another_quantity", "confirmed_as_read", "confirmed_with_another_number", "page_added")
_random = random.Random(1656)
LONG = [tuple(_random.choice(EVENTS) for _ in range(6)) for _ in range(60)]


@pytest.fixture
def desk(stand):  # noqa: F811
    client, sessions = stand
    _as("edit")
    _supplier(sessions, "ООО «Элитан»", "7801234567", aliases=["Элитан СПб"])
    return client, sessions


@pytest.mark.parametrize("sequences", [
    *([(first, second) for second in EVENTS] for first in EVENTS), *(LONG[at:at + 15] for at in range(0, len(LONG), 15)),
], ids=[*EVENTS, *(f"six_events_{number}" for number in range(1, 5))])
def test_a_doubt_ends_only_with_a_persons_word(desk, sequences):
    for number, sequence in enumerate(sequences, start=1):
        shop = Shop(*desk, number)
        for event in sequence:
            shop.trail.append(event)
            getattr(shop, event)()
        shop.holds()


def test_the_doubt_does_not_depend_on_the_scan_job_that_is_kept_for_a_month(desk):
    client, sessions = desk
    shop = Shop(client, sessions, 1)
    for event in ("scan_by_fallback", "partial_accept", "scan_by_fallback"):
        getattr(shop, event)()
    with sessions() as session:
        session.execute(update(ScanJobRow).values(result=""))  # as after `scan_jobs.KEEP_FINISHED`
        session.commit()
    shop._waits(shop.bad, "10")
    for scan_file in (None, ""):
        assert shop._accept(shop.bad, "20", scan_file=scan_file).status_code == 422
    assert shop._accept(shop.bad, "20", read_quantity="20", confirmed=True).status_code == 200
    with sessions() as session:
        words = {row.document_id: upd_doubts.words_of(row) for row in session.scalars(select(UpdLineRow).where(UpdLineRow.seq == 1))}
    assert words and all(len(said) == 1 and ": 20, в разборе — 20" in said[0] and "2026" in said[0] for said in words.values())
