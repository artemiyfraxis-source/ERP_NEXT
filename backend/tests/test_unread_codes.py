"""A code of a PDF font without a known character never disappears from a text (`pdf_text` puts U+FFFD), and nobody takes
a number from such a text: a УПД is read as a scan, an invoice, a supplier's document and a КП say what was not read.

The document of these tests is electronic, but its font does not say what the glyph of «2» is: «25,000» without it would
be «5,000», «1 250,000» — «1 50,000», the row № 2 would vanish and УПД № 992177 would be № 99177."""

import pytest

from app.modules.procurement.document_items import read_supplier_document
from app.modules.procurement.invoice_file import recognise_invoice_file
from app.modules.purchasing import quote_import as qi
from app.modules.warehouse import receipt_llm, receipt_ocr
from app.modules.warehouse.receipt_scan import OCR_MISSING, recognise_upd_text
from app.modules.warehouse.scan_reading import read_scan
from app.modules.warehouse.upd_lines import parse_upd_lines
from app.shared import invoice_reading, pdf_layout
from app.shared.doc_reader import reader as doc_reader
from app.shared.pdf_text import UNREAD, has_unread, pdf_text
from tests.pdf_samples import _pdf, _stream, composite_fonts_pdf

UPD = [
    "Счет-фактура № 992177 от 25.09.2026 (1)",
    "Продавец: ООО «Пример Кабель» (2)",
    "ИНН/КПП продавца: 7701234560/770101001 (2б)",
    "Основание передачи: Счёт № 45 от 01.10.2026",
    "1 Контакт обжимной SHF-001T-0.8BS 796 шт 25,000",
    "2 Корпус разъёма XHP-4 796 шт 1 250,000",
    "3 Провод монтажный ПуГВ-0.5 006 м 300,000",
] + ["Товар передан, груз принял, претензий по количеству и качеству не имею"] * 4
INVOICE = ["ООО «Пример Кабель» ИНН 7701234567", "Счёт на оплату № 1245 от 02.10.2026",
           "Корпус разъёма XHP-4 250 шт 3,20 800,00", "Итого к оплате 1 200,00"]


def document(lines: list[str], lost: str = "") -> bytes:
    """One page, a line of text per line; the font's ToUnicode has no entry for the characters of `lost`."""
    known = {char for line in lines for char in line} - set(lost)
    return composite_fonts_pdf({"F1": {"unicode": sorted(known)}},
                               [("F1", 40, 800 - 16 * number, [line]) for number, line in enumerate(lines)])


def later_page(first: list[str], last: list[str], lost: str) -> bytes:
    """Six whole pages and a seventh with a font of its own that lacks `lost`: beyond the pages the layout reader takes."""
    from io import BytesIO

    from pypdf import PdfReader, PdfWriter

    writer = PdfWriter()
    for content in (document(first), *[document(["Условия поставки"])] * 5, document(last, lost)):
        writer.add_page(PdfReader(BytesIO(content + pdf_layout._NO_XREF_TAIL)).pages[0])
    buffer = BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


# --- the text itself ------------------------------------------------------------------------------------------------


def test_a_code_without_a_character_stays_in_the_text_as_unread():
    assert pdf_text(document(UPD)).splitlines()[4:6] == UPD[4:6]
    text = pdf_text(document(UPD, "2"))
    assert text.splitlines()[4] == UPD[4].replace("2", UNREAD) and text.splitlines()[5] == UPD[5].replace("2", UNREAD)
    # A composite font without ToUnicode at all: every code is there, none of them is a character.
    silent = pdf_text(composite_fonts_pdf({"F1": {"unicode": None}}, [("F1", 40, 700, ["25,000"])]))
    assert silent == UNREAD * 6
    named = composite_fonts_pdf({"F1": {"unicode": None, "encoding": "UniGB-UCS2-H"}}, [("F1", 40, 700, ["01"])])
    assert pdf_text(named) == "12", "a named Unicode CMap says the characters by itself"


def simple_font_pdf(font: bytes, shown: bytes, cmap: bytes | None = None) -> bytes:
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        _stream(b"BT /F1 10 Tf 40 700 Td (" + shown + b") Tj ET"), b"<< /Type /Font " + font + b" >>",
    ]
    if cmap is not None:
        objects.append(_stream(b"begincmap\n1 begincodespacerange\n<00> <FF>\nendcodespacerange\n1 beginbfchar\n" + cmap
                               + b"\nendbfchar\nendcmap\n"))
    return _pdf(objects)


@pytest.mark.parametrize(("font", "cmap", "expected"), [
    # 1С: no encoding, no ToUnicode, not a subset — cp1251 as before.
    (b"/Subtype /TrueType /BaseFont /Arial", None, "15 7"),
    # An embedded subset without either: its codes are its own, «5» may be drawn as anything.
    (b"/Subtype /TrueType /BaseFont /ABCDEF+Arial", None, None),
    # ToUnicode without /Encoding: a code outside the map is not the character of its number.
    (b"/Subtype /TrueType /BaseFont /Arial /ToUnicode 6 0 R", b"<31> <0031>\n<37> <0037>", None),
    (b"/Subtype /TrueType /BaseFont /Arial /ToUnicode 6 0 R", b"<31> <0031>\n<35> <0038>\n<37> <0037>", "18 7"),
    # …with a named encoding it is.
    (b"/Subtype /TrueType /BaseFont /Arial /Encoding /WinAnsiEncoding /ToUnicode 6 0 R", b"<31> <0031>", "15 7"),
    # Glyph names: known ones — whatever code they stand at, private ones — unread.
    (b"/Subtype /TrueType /BaseFont /Arial /Encoding << /Differences [49 /two 53 /uni0036 55 /afii10017] >>", None, "26 А"),
    (b"/Subtype /TrueType /BaseFont /Arial /Encoding << /Differences [53 /g48] >>", None, None),
])
def test_both_readers_agree_on_single_byte_fonts(font, cmap, expected):
    content = simple_font_pdf(font, b"15 7", cmap)
    text, layout = pdf_text(content), pdf_layout.pdf_layout(content)
    if expected is None:
        assert has_unread(text) and layout.unread == layout.unmapped == (1,) and layout.pages == [[]]
    else:
        assert (text, layout.text, layout.unread) == (expected, expected + "\n", ())


# --- УПД ------------------------------------------------------------------------------------------------------------


def test_a_upd_with_unread_codes_is_read_as_a_scan(monkeypatch):
    whole = read_scan(document(UPD), "application/pdf", None)
    assert whole.found.upd_number == "992177" and [str(line.quantity) for line in whole.lines] == ["25.000", "1250.000", "300.000"]

    holes = document(UPD, "2")
    scanned = []
    monkeypatch.setattr(receipt_ocr, "ocr_text", lambda content, kind: scanned.append(kind) or "\n".join(UPD))
    reading = read_scan(holes, "application/pdf", None)
    assert scanned == ["application/pdf"] and reading.engine == "tesseract"
    assert reading.found == whole.found and [line.quantity for line in reading.lines] == [line.quantity for line in whole.lines]


def test_without_tesseract_such_a_upd_gives_no_numbers_and_says_so(monkeypatch):
    def missing(content, kind):
        raise receipt_ocr.OcrUnavailable("tesseract")

    monkeypatch.setattr(receipt_ocr, "ocr_text", missing)
    found, note, text = recognise_upd_text(document(UPD, "2"), "application/pdf")
    assert found.empty and note == OCR_MISSING and text == ""
    assert read_scan(document(UPD, "2"), "application/pdf", None).lines == ()


def test_the_model_gets_the_pages_of_such_a_upd_not_its_text(monkeypatch):
    assert doc_reader.text_layer(document(UPD)) and doc_reader.text_layer(document(UPD, "2")) == ""
    asked = []
    monkeypatch.setattr(receipt_ocr, "page_images", lambda *args: asked.append("pictures") or [])
    monkeypatch.setattr(receipt_ocr, "ocr_text", lambda content, kind: "")
    config = receipt_llm.LlmConfig(base_url="https://llm.example.test/v1", api_key="sk-test")
    assert read_scan(document(UPD, "2"), "application/pdf", config).lines == () and asked == ["pictures"]


def test_a_row_with_an_unread_part_has_no_quantity():
    [row] = parse_upd_lines(f"1 Контакт {UNREAD}HF-001T 796 шт 25,000")
    assert row.quantity is None and row.invoice_quantity is None and row.check == "проверьте количество по документу"


# --- invoices, suppliers' documents, КП -----------------------------------------------------------------------------


def broken_layout(monkeypatch) -> None:
    def fail(content, max_pages):
        raise KeyError("a damaged file")

    monkeypatch.setattr(pdf_layout, "_pypdf_pages", fail)


def test_an_invoice_with_unread_codes_shows_no_number_of_theirs(monkeypatch):
    assert recognise_invoice_file(document(INVOICE)).info.number == "1245"
    holes = document(INVOICE, "2")
    for prepare in (lambda: None, lambda: broken_layout(monkeypatch)):  # the layout reader sees it / fails on the file
        prepare()
        found = recognise_invoice_file(holes)
        assert (found.info.number, found.info.date) == ("", "") and found.hint
        assert found.reading.unmapped and found.reading.header.number is None and found.reading.lines == ()
        assert found.reading.issues[-1].endswith("— сверьте с файлом")


def test_a_suppliers_document_with_unread_codes_shows_no_number_of_theirs(monkeypatch):
    holes = document(INVOICE, "2")
    for prepare in (lambda: None, lambda: broken_layout(monkeypatch)):
        prepare()
        found = read_supplier_document("счёт.pdf", holes)
        assert (found.items, found.number, found.totals.sum_with_vat) == ((), "", None)
        assert found.hint and found.remark.endswith("— сверьте с файлом")


def test_a_quote_with_unread_codes_is_not_read_by_its_text(monkeypatch):
    assert "250" in qi.text_layer(document(INVOICE))
    for prepare in (lambda: None, lambda: broken_layout(monkeypatch)):
        prepare()
        with pytest.raises(qi.UnreadText, match="Часть символов файла не читается — нужен разбор по картинке"):
            qi.text_layer(document(INVOICE, "2"))


def test_unread_codes_after_the_pages_of_the_layout_reader_are_noticed():
    content = later_page(INVOICE, ["Кабель UTP 25 шт 12,00 300,00"], "2")
    layout = pdf_layout.pdf_layout(content)
    assert layout.unread == () and not layout.whole and not layout.complete
    reading = invoice_reading.read_invoice(content)
    assert reading.unmapped and reading.header.number == "1245", "the first pages were read whole"
    assert reading.issues[-1] == invoice_reading.UNREAD_CODES
    found = read_supplier_document("счёт.pdf", content)
    assert found.number == "1245" and found.remark == "Часть символов файла не прочитана — сверьте с файлом"
    with pytest.raises(qi.UnreadText):
        qi.text_layer(content)


def test_a_number_beside_an_unread_string_is_left_out_whatever_its_place_and_order():
    known = {"unicode": "Цена шт 0123456789,"}
    lost = {"descendant": False, **known}  # its widths are not known: where it ends is a guess
    shows = [("F1", 40, 700, ["Цена"]), ("F1", 214, 700, ["50,00"]), ("F2", 200, 700, ["12"]), ("F1", 400, 700, ["77"])]
    for order in (shows, shows[::-1]):
        layout = pdf_layout.pdf_layout(composite_fonts_pdf({"F1": known, "F2": lost}, order))
        assert sorted(word.s for word in layout.pages[0]) == ["77", "Цена"] and layout.unread == (1,)
