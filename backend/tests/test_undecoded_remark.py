"""PDF, в шрифте которого у кода нет буквы: файл читается, как и раньше, а ответ говорит, на какой странице сверить цифры.

pypdf 7 вместо 6.19 не меняет ни одного чтения; что делать с непрочитанными знаками, решает отдельная работа."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime
from io import BytesIO

import pytest
from pypdf import PdfReader, PdfWriter

from app.modules.procurement.document_items import read_supplier_document
from app.modules.procurement.invoice_file import recognise_invoice_file
from app.modules.purchasing import upd_scans
from app.modules.purchasing.upd_parse import header_values
from app.modules.purchasing.upd_registry import _split
from app.modules.warehouse import receipt_ocr
from app.modules.warehouse.scan_reading import merge_readings, model_view, read_scan, reading_from_json, reading_json
from app.modules.warehouse.scan_recognition import ScanSources, scan_answer
from app.shared.doc_reader.reader import ClosingReading
from app.shared.doc_reader.transport import LlmConfig
from app.shared import pdf_text as pdf_text_module
from app.shared.pdf_layout import _NO_XREF_TAIL
from app.shared.pdf_remark import undecoded_remark, undecoded_text
from app.shared.pdf_text import pdf_text, undecoded_pages
from app.workflows import upd_pdf_parse
from tests.pdf_samples import composite_fonts_pdf, cp1251_pdf, flate_bomb_pdf

UPD = [
    "Счет-фактура № 992177 от 25.09.2026 (1)",
    "Продавец: ООО «Пример Кабель» (2)",
    "Основание передачи: Счёт № 45 от 01.10.2026",
    "1 Контакт обжимной SHF-001T-0.8BS 796 шт 25,000",
    "3 Провод монтажный ПуГВ-0.5 006 м 300,000",
]
REMARK = "В файле есть знаки без расшифровки (стр. 1) — сверьте количества и цены с документом"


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


def test_a_two_byte_space_without_a_character_is_no_loss_where_the_font_keeps_its_order():
    """`composite_fonts_pdf` numbers its glyphs in the order of the characters, as an Arial written whole does."""
    line = ["Кабель RG-174 25 м"]
    assert undecoded_remark(document(line, " ")) == "" and undecoded_remark(document(line, " 2")) == REMARK
    assert undecoded_remark(document(["Кабель белый"], " ")) == REMARK, "no Latin letter or digit tells where the space is"


def kids_pdf(references: int, packed: bool = False) -> bytes:
    """A tree whose one node names a page `references` times; `packed` — inside a compressed object stream."""
    from tests.pdf_samples import _pdf, _stream

    page = b"<< /Type /Page /Parent 2 0 R /Contents 4 0 R >>"
    tree = b"<< /Type /Pages /Count 1 /Kids [" + b"3 0 R 2 0 R " * (references // 2) + b"] >>"
    if not packed:
        return _pdf([b"<< /Type /Catalog /Pages 2 0 R >>", tree, page, _stream(b"BT ET")])
    packed_tree = _stream(b"9 0 " + tree).replace(b"<< ", b"<< /Type /ObjStm /N 1 /First 4 ", 1)
    return _pdf([b"<< /Type /Catalog /Pages 9 0 R >>", packed_tree, page, _stream(b"BT ET")])


@pytest.mark.parametrize("content", [kids_pdf(1_500_000), kids_pdf(300_000, packed=True)], ids=["plain", "packed"])
def test_a_page_tree_of_a_million_references_does_not_hold_the_request(content):
    from time import perf_counter

    objects = pdf_text_module._objects(content, pdf_text_module._Budget())
    [tree] = [body for body in objects.values() if b"/Kids" in body]
    assert len(tree) > 1_000_000, "the tree is there, unpacked"
    started = perf_counter()
    assert len(pdf_text_module._pages_in_order(objects)) == 1 and undecoded_pages(content) == ()
    assert perf_counter() - started < 10


def test_what_was_found_in_a_file_too_heavy_to_look_through_is_still_said(monkeypatch):
    heavy = pages(*[document(UPD, "2" if number == 1 else "") for number in range(8)])
    assert undecoded_remark(heavy) == REMARK.replace("стр. 1", "стр. 2")
    for limit in range(500, 100_000, 250):  # the budget runs out somewhere after the second page
        monkeypatch.setattr(pdf_text_module, "DOCUMENT_LIMIT", limit)
        remark = undecoded_remark(heavy)
        if remark:
            break
    assert remark.startswith("В файле есть знаки без расшифровки (стр. 2, после стр. ")
    assert remark.endswith(" не проверено) — сверьте количества и цены с документом") and undecoded_pages(heavy) == (2,)


def test_a_upd_is_read_as_before_and_says_where_its_text_has_such_codes():
    whole, lost = (read_scan(document(UPD, chars), "application/pdf", None) for chars in ("", "ж"))
    assert (whole.undecoded, lost.undecoded) == ("", "стр. 1") and lost.warning == whole.warning == ""
    assert replace(lost, undecoded="", lines=()) == replace(whole, lines=())
    assert [line.quantity for line in lost.lines] == [line.quantity for line in whole.lines]
    assert reading_from_json(reading_json(lost)) == lost and "undecoded" not in reading_json(whole)
    answers = [scan_answer(ScanSources(), "/scan/1", reading) for reading in (whole, lost)]
    assert "remark" not in answers[0] and answers[1]["remark"] == REMARK and "расшифровки" not in answers[1]["note"], "said once"
    joined = merge_readings([whole, lost, replace(lost, warning="Модель не ответила")])
    assert (joined.undecoded, joined.warning) == ("лист 2, стр. 1 и лист 3, стр. 1", "Модель не ответила")
    assert _split(f"сумма строк не равна итогу; {undecoded_text(joined.undecoded)}") == [
        "сумма строк не равна итогу",
        "В файле есть знаки без расшифровки (лист 2, стр. 1 и лист 3, стр. 1) — сверьте количества и цены с документом"]


def test_a_file_read_by_its_pictures_gets_no_remark(monkeypatch):
    """A font without a map gives no text at all: the model reads the pages, where every character is seen."""
    silent = composite_fonts_pdf({"F1": {"unicode": None}}, [("F1", 40, 700, ["Счёт № 992177"])])
    assert undecoded_pages(silent) == (1,) and pdf_text(silent) == ""
    monkeypatch.setattr(receipt_ocr, "ocr_text", lambda content, kind: "\n".join(UPD))
    assert read_scan(silent, "application/pdf", None).undecoded == ""

    answered = {"docKind": "UPD", "number": "7", "date": "20.10.2026", "sellerName": "ООО «Пример»", "sellerInn": "7701234560",
                "totalGross": 60, "lines": [{"seq": 1, "name": "Провод", "qty": 10, "unit": "м", "price": 5, "net": 50,
                                              "vatRate": "20%", "gross": 60}]}
    monkeypatch.setattr(upd_pdf_parse, "page_pictures", lambda content: [b"jpeg"])
    monkeypatch.setattr(upd_pdf_parse.doc_reader, "read_closing",
                        lambda config, *, text, **_: ClosingReading((answered,), "text" if text else "pages", ("m",)))
    config = LlmConfig(base_url="https://llm.example.test/v1", api_key="sk-test")
    by_text, clean, by_pictures = (upd_pdf_parse.read_pdf(content, "УПД.pdf", "", config)[0]
                                   for content in (document(UPD * 3, "ж"), document(UPD * 3), silent))
    assert (by_text.remark, clean.remark, by_pictures.remark) == (REMARK, "", "")
    assert by_text.status == clean.status == by_pictures.status == "Разобран", "the remark is no verdict"
    stored, plain = header_values(by_text), header_values(clean)
    assert stored.pop("issues") == REMARK and plain.pop("issues") == "" and stored == plain


def test_the_remark_stands_beside_the_registrys_own_and_changes_no_verdict():
    reading = model_view([{"docKind": "UPD", "number": "7", "date": "20.10.2026", "sellerName": "ООО «Пример»",
                           "sellerInn": "7701234560", "totalGross": 60,
                           "lines": [{"seq": 1, "name": "Провод", "qty": 10, "unit": "м", "price": 5, "net": 50, "vatRate": "20%",
                                      "gross": 60}]}])

    def values(undecoded: str, pages=reading.pages) -> dict:
        doc = upd_scans.ScanDocument(file_key="f", file_name="УПД.pdf", folder="Склад", number="7", day=date(2026, 10, 20),
                                     seller_name="ООО «Пример»", seller_inn="7701234560", basis="", pages=pages,
                                     undecoded=undecoded)
        return upd_scans._values(doc, upd_scans.parsed_doc(doc, "7701234560"), "7701234560", "", None, datetime(2026, 10, 21))

    for pages in (reading.pages, ()):
        plain, marked = values("", pages), values("стр. 1", pages)
        assert marked["issues"] == "; ".join(filter(None, (plain["issues"], REMARK)))
        for name in ("issues", "parser_updated"):
            plain.pop(name), marked.pop(name)
        assert marked == plain and plain["status"] == ("Разобран" if pages else "Требует проверки")


def test_an_invoice_and_a_suppliers_document_are_read_as_before_with_the_remark():
    lines = ["ООО «Пример Кабель» ИНН 7701234567", "Счёт на оплату № 1245 от 02.10.2026", "Корпус XHP-4 250 шт 3,20 800,00"]
    whole, lost = (recognise_invoice_file(document(lines, chars)) for chars in ("", "б"))
    assert lost.info == whole.info and lost.reading.header.number == whole.reading.header.number == "1245"
    assert lost.reading.issues == (*whole.reading.issues, REMARK)
    first, second = (read_supplier_document("счёт.pdf", document(lines, chars)) for chars in ("", "б"))
    assert (first.remark, second.remark) == ("", REMARK)
    assert (second.number, second.date, second.totals) == (first.number, first.date, first.totals)
