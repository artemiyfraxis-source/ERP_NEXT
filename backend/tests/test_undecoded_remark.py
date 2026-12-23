"""PDF, в шрифте которого у кода нет буквы: файл читается, как и раньше, а ответ говорит, на какой странице сверить цифры.

pypdf 7 вместо 6.19 не меняет ни одного чтения; что делать с непрочитанными знаками, решает отдельная работа."""

from __future__ import annotations

from io import BytesIO

import pytest
from pypdf import PdfReader, PdfWriter

from app.modules.procurement.document_items import read_supplier_document
from app.modules.procurement.invoice_file import recognise_invoice_file
from app.modules.purchasing import upd_scans
from app.modules.warehouse.scan_reading import model_view, read_scan, reading_from_json, reading_json
from app.shared.pdf_layout import _NO_XREF_TAIL
from app.shared.pdf_text import pdf_text, undecoded_pages, undecoded_remark
from tests.pdf_samples import composite_fonts_pdf, cp1251_pdf, flate_bomb_pdf

UPD = [
    "Счет-фактура № 992177 от 25.09.2026 (1)",
    "Продавец: ООО «Пример Кабель» (2)",
    "Основание передачи: Счёт № 45 от 01.10.2026",
    "1 Контакт обжимной SHF-001T-0.8BS 796 шт 25,000",
    "3 Провод монтажный ПуГВ-0.5 006 м 300,000",
]
REMARK = "В файле есть знаки без расшифровки (стр. 1) — сверьте цифры с документом"


def document(lines: list[str], lost: str = "") -> bytes:
    """One page, a line of text per line; the font's map has no entry for the characters of `lost`."""
    known = {char for line in lines for char in line} - set(lost)
    return composite_fonts_pdf({"F1": {"unicode": sorted(known)}},
                               [("F1", 40, 800 - 16 * number, [line]) for number, line in enumerate(lines)])


def pages(*contents: bytes) -> bytes:
    writer, buffer = PdfWriter(), BytesIO()
    for content in contents:
        writer.add_page(PdfReader(BytesIO(content + _NO_XREF_TAIL)).pages[0])
    writer.write(buffer)
    return buffer.getvalue()


def test_the_pages_are_named_in_the_order_of_the_document_and_the_text_stays_as_it_was():
    whole, lost = document(UPD), document(UPD, "2")
    assert undecoded_pages(whole) == () and undecoded_remark(whole) == ""
    assert undecoded_remark(lost) == REMARK
    assert pdf_text(lost) == "\n".join(line.replace("2", "") for line in UPD), "read as before: the remark changes no text"
    assert undecoded_pages(pages(whole, lost, whole, lost)) == (2, 4)


@pytest.mark.parametrize("content", [b"", b"no pdf", b"%PDF-1.4 cut", cp1251_pdf(["Счёт № 5"]), flate_bomb_pdf()],
                         ids=["empty", "not a pdf", "cut", "every code known", "too heavy"])
def test_a_file_without_such_codes_or_not_readable_says_nothing(content):
    assert undecoded_remark(content) == ""


def test_a_upd_is_read_as_before_with_the_remark_in_its_warning():
    whole, lost = (read_scan(document(UPD, chars), "application/pdf", None) for chars in ("", "ж"))
    assert whole.warning == "" and lost.warning == REMARK
    assert (lost.found, lost.engine) == (whole.found, whole.engine) == (whole.found, "текст PDF")
    assert [line.quantity for line in lost.lines] == [line.quantity for line in whole.lines]
    assert reading_from_json(reading_json(lost)) == lost


def test_the_remark_reaches_the_registry_beside_the_readers_own():
    reading = model_view([{"docKind": "UPD", "number": "7", "date": "20.10.2026", "sellerName": "ООО «Пример»",
                           "sellerInn": "7701234560", "totalGross": 60,
                           "lines": [{"seq": 1, "name": "Провод", "qty": 10, "unit": "м", "price": 5, "net": 50, "vatRate": "20%",
                                      "gross": 60}]}])
    from datetime import date, datetime

    def values(warning: str) -> dict:
        doc = upd_scans.ScanDocument(file_key="f", file_name="УПД.pdf", folder="Склад", number="7", day=date(2026, 10, 20),
                                     seller_name="ООО «Пример»", seller_inn="7701234560", basis="", warning=warning,
                                     pages=reading.pages)
        return upd_scans._values(doc, upd_scans.parsed_doc(doc, "7701234560"), "7701234560", "", None, datetime(2026, 10, 21))

    plain, marked = values("Модель не прочитала стр. 2"), values(f"Модель не прочитала стр. 2. {REMARK}")
    assert marked["issues"] == "; ".join(filter(None, (plain["issues"], REMARK))) and marked["status"] == "Требует проверки"
    assert {name: value for name, value in marked.items() if name not in ("issues", "status", "parser_updated")} == {
        name: value for name, value in plain.items() if name not in ("issues", "status", "parser_updated")}


def test_an_invoice_and_a_suppliers_document_are_read_as_before_with_the_remark():
    lines = ["ООО «Пример Кабель» ИНН 7701234567", "Счёт на оплату № 1245 от 02.10.2026", "Корпус XHP-4 250 шт 3,20 800,00"]
    whole, lost = (recognise_invoice_file(document(lines, chars)) for chars in ("", "б"))
    assert lost.info == whole.info and lost.reading.header.number == whole.reading.header.number == "1245"
    assert lost.reading.issues == (*whole.reading.issues, REMARK)
    first, second = (read_supplier_document("счёт.pdf", document(lines, chars)) for chars in ("", "б"))
    assert (first.remark, second.remark) == ("", REMARK)
    assert (second.number, second.date, second.totals) == (first.number, first.date, first.totals)
