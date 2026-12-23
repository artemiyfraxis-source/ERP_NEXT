"""A code of a PDF font without a known character never disappears from a text (`pdf_text` puts U+FFFD), and nobody takes
a number from such a text: a УПД is read as a scan, an invoice, a supplier's document and a КП say what was not read.

The document of these tests is electronic, but its font does not say what the glyph of «2» is: «25,000» without it would
be «5,000», «1 250,000» — «1 50,000», the row № 2 would vanish and УПД № 992177 would be № 99177."""

from decimal import Decimal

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
from app.shared.pdf_text import UNREAD, has_unread, one_byte_map, pdf_text, without_forms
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


@pytest.mark.parametrize("cmap", [
    b"<31> <31>\n<35> <0035>\n<37> <37>\n<20> <20>",
    b"<31> <0031>\nendbfchar\n1 beginbfrange\n<35> <37> <35>\nendbfrange\n1 beginbfchar\n<20> <0020>"])
def test_a_character_the_map_writes_in_one_byte_is_that_character(cmap):
    """<30> is «0»: the digits and the Latin letters of a whole document were lost by it."""
    font = b"/Subtype /TrueType /BaseFont /Arial /Encoding << /Differences [49 /g1 53 /g5 55 /g7] >> /ToUnicode 6 0 R"
    content = simple_font_pdf(font, b"15 7", cmap)
    assert one_byte_map(content) and not one_byte_map(simple_font_pdf(font, b"15 7", b"<31> <0031>")) and not one_byte_map(b"x")
    assert pdf_text(content) == "15 7" and pdf_layout.pdf_layout(content).text == "15 7\n"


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
    # …and so is the base of an encoding with /Differences: only the letters are named there, the digits are its own.
    (b"/Subtype /TrueType /BaseFont /Arial /ToUnicode 6 0 R /Encoding << /BaseEncoding /WinAnsiEncoding "
     b"/Differences [192 /afii10017] >>", b"<C0> <0410>", "15 7"),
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
    assert row.quantity is None and row.invoice_quantity is None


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


def test_no_total_is_taken_from_the_number_behind_a_gap():
    known = {"unicode": "Счетнаогплу№т.ч.вИНДСО: 0123456789,.%КПрежя"}
    lost = {**known, "unicode": ""}
    rows = [("F1", 700, "Счет № 451 от 01.10.2026", ""), ("F1", 680, "Итого:", "1 220,00"), ("F1", 660, "в т.ч. НДС:", "220,00"),
            ("F1", 640, "№ 9", "")]
    shows = [show for font, y, label, amount in rows for show in (
        (font, 40, y, [label]), *([("F2", 300, y, [amount]), ("F1", 400, y, ["10"])] if amount else []))]
    content = composite_fonts_pdf({"F1": known, "F2": lost}, shows)
    layout = pdf_layout.pdf_layout(content)
    assert layout.lines == f"Счет № 451 от 01.10.2026\nИтого: {UNREAD} 10\nв т.ч. НДС: {UNREAD} 10\n№ 9"
    assert layout.text == layout.lines.replace("\n", " ") + "\n" and layout.unread == (1,)
    for kind in ("invoice", "kp"):
        found = read_supplier_document("счёт.pdf", content, kind)
        assert (found.number, found.date) == ("451", "01.10.2026")
        assert (found.totals.sum, found.totals.vat, found.totals.sum_with_vat) == (None, None, None) and found.remark


def test_the_vat_of_a_laid_out_invoice_is_its_own_never_the_nearest_number(monkeypatch):
    """A font only the layout reader reads: its lines say «НДС» beside other numbers than the small reader's would."""
    lines = ["Счет на оплату № 451 от 01.10.2026", "1 Корпус 4 шт 305,00 1 220,00", "Итого: 1 220,00 НДС 22%: 220,00 строк 3,14",
             "Одна тысяча двести двадцать рублей 00 копеек"]
    monkeypatch.setattr("app.modules.procurement.document_items.pdf_text", lambda content: UNREAD)
    found = read_supplier_document("счёт.pdf", document(lines))
    assert (found.totals.sum_with_vat, found.totals.vat, found.totals.sum) == (Decimal(1220), Decimal(220), Decimal(1000))
    # Three rows, each VAT rounded by itself: 220,02 is printed, the share of the total is 220,00.
    by_rows = [lines[0], "1 Корпус 4 шт 305,00 1 220,00", "Итого: 1 220,00 НДС по строкам 220,02 строк 3,14", lines[3]]
    printed = read_supplier_document("счёт.pdf", document(by_rows)).totals
    assert (printed.vat, printed.sum) == (Decimal("220.02"), Decimal("999.98"))
    without = [lines[0], lines[1], "Итого: 1 220,00 в т.ч. НДС строк 3,14", lines[3]]
    unsure = read_supplier_document("счёт.pdf", document(without)).totals
    assert (unsure.sum_with_vat, unsure.vat, unsure.sum) == (Decimal(1220), None, None), "not printed — not made up"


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


# --- text inside a form XObject (a block drawn by `Do`) --------------------------------------------------------------


def with_form(content: bytes, form: bytes, resources: bytes = b"") -> bytes:
    """`document(…)` whose page also draws the form `form`; the page's own text stays."""
    numbers = content.count(b" 0 obj\n")
    parts = [b"<< /Type /XObject /Subtype /Form /BBox [0 0 595 842]" + resources + b" /Length %d >>\nstream\n" % len(form)
             + form + b"\nendstream", _stream(b"/Fm Do")]
    objects = b"".join(b"%d 0 obj\n" % (numbers + n) + part + b"\nendobj\n" for n, part in enumerate(parts, start=1))
    content = content.replace(b"/Contents 4 0 R", b"/Contents [4 0 R %d 0 R]" % (numbers + 2))
    content = content.replace(b"/Resources <<", b"/Resources << /XObject << /Fm %d 0 R >>" % (numbers + 1), 1)
    return content.replace(b"trailer\n", objects + b"trailer\n")


LOGO = b"q 10 0 0 10 40 40 cm 0 0 m 1 1 l S Q"
FONT = b" /Resources << /Font << /F9 << /Type /Font /Subtype /TrueType /BaseFont /Arial >> >> >>"
ROW = b"BT /F9 10 Tf 40 500 Td (3 XHP-4 300,000) Tj ET"


def test_the_text_of_a_form_is_a_gap_of_the_text_and_a_drawing_is_none():
    whole = pdf_text(document(UPD))
    assert pdf_text(with_form(document(UPD), LOGO)) == whole
    text = pdf_text(with_form(document(UPD), ROW, FONT))
    assert has_unread(text) and text.replace("\ufffc" + UNREAD, "").strip() == whole
    # A form in a form, and one packed in a way the small reader does not unpack.
    inner = with_form(document(UPD), b"/Fm Do", b" /Resources << /XObject << /Fm 8 0 R >> >>")
    assert has_unread(pdf_text(inner)), "a form drawing itself without end is not looked into for ever"
    assert has_unread(pdf_text(with_form(document(UPD), b"~", b" /Filter /LZWDecode")))


STAMP = b"BT /F9 7 Tf 40 60 Td (Diadoc 7F3A9C 21.12.2026 10:33 GMT+03:00) Tj 0 -9 Td (1 / 3) Tj ET"
MONEY_ROW = b"BT /F9 10 Tf 40 500 Td (4 XHP-4 300,000 1,50 450,00) Tj ET"


def test_a_stamp_drawn_as_a_form_leaves_the_upd_as_it_is(monkeypatch):
    """ЭДО puts its stamp on every page as a form: the text is read as if it was not there, no picture is needed."""
    monkeypatch.setattr(receipt_ocr, "ocr_text", lambda content, kind: pytest.fail("the file is not a scan"))
    plain, stamped = document(UPD), with_form(document(UPD), STAMP, FONT)
    assert pdf_layout.known_text(stamped, pdf_text(stamped)) == pdf_text(plain)
    assert read_scan(stamped, "application/pdf", None) == read_scan(plain, "application/pdf", None)
    assert recognise_upd_text(stamped, "application/pdf") == recognise_upd_text(plain, "application/pdf")
    assert doc_reader.text_layer(stamped) == doc_reader.text_layer(plain) == pdf_text(plain)


def test_the_mark_of_a_form_moves_no_space_of_the_text_around_it():
    """The text goes to the model: another spacing is another question to it."""
    halves = (b"/F1 10 Tf BT 40 500 Td (Itogo ) Tj ET", b"BT (1 200,00) Tj 0 -12 Td (konec) Tj ET")
    texts = []
    for form in (b" ", b" /Fm Do ", b"\n/Fm Do\n/Fm Do "):
        content = simple_font_pdf(b"/Subtype /TrueType /BaseFont /Arial", b"")
        body = _stream(halves[0] + form + halves[1])
        content = content.replace(_stream(b"BT /F1 10 Tf 40 700 Td () Tj ET"), body)
        content = content.replace(b"/Resources <<", b"/Resources << /XObject << /Fm 6 0 R >>").replace(
            b"trailer\n", b"6 0 obj\n<< /Type /XObject /Subtype /Form" + FONT + b" /Length %d >>\nstream\n" % len(STAMP)
            + STAMP + b"\nendstream\nendobj\ntrailer\n")
        texts.append(pdf_text(content))
    assert has_unread(texts[1]) and texts[0].split("\n")[-1] == "konec"
    assert [without_forms(text) for text in texts] == [texts[0]] * 3


def test_rows_drawn_by_a_form_are_in_the_text_and_an_unknown_code_in_it_is_a_scan(monkeypatch):
    monkeypatch.setattr(receipt_ocr, "ocr_text", lambda content, kind: "\n".join(UPD))
    table = with_form(document(UPD), MONEY_ROW, FONT)
    assert read_scan(table, "application/pdf", None).engine == "текст PDF"
    assert "4 XHP-4 300,000 1,50 450,00" in doc_reader.text_layer(table).split("\n")
    private = with_form(document(UPD), STAMP, FONT.replace(b"/Arial", b"/ABCDEF+Arial"))  # its codes are its own
    assert read_scan(private, "application/pdf", None).engine == "tesseract" and doc_reader.text_layer(private) == ""


@pytest.mark.parametrize(("line", "row"), [
    ("Подписано 21.12.2026 10:33:05 GMT+03:00", False), ("Страница 1 из 3 · 7F3A9C-12.5", False), ("ИНН 7701234567 КПП 770101001", False),
    ("4 XHP-4 300,000 1,50 450,00", True), ("Итого 1 200,00 240,00", True), ("Всего 1200.00 x 240.00", True)])
def test_a_line_of_a_form_with_money_is_told_from_a_stamp(line, row):
    assert bool(pdf_layout._ROW_OF_MONEY.search(line)) is row


def test_an_invoice_with_text_in_a_form_loses_nothing_the_layout_reader_reads_forms():
    """A stamp or an electronic signature is often a form: the invoice is read as before, without a remark."""
    plain, stamped = document(INVOICE), with_form(document(INVOICE), b"BT /F9 8 Tf 40 60 Td (signed 7F3A) Tj ET", FONT)
    before, after = recognise_invoice_file(plain), recognise_invoice_file(stamped)
    assert (after.info, after.hint, after.reading.header, after.reading.lines) == (
        before.info, before.hint, before.reading.header, before.reading.lines)
    assert after.reading.issues == before.reading.issues and "signed 7F3A" in after.reading.text
    first, second = (read_supplier_document("счёт.pdf", content) for content in (plain, stamped))
    assert (second.items, second.number, second.totals, second.remark) == (first.items, first.number, first.totals, "")
    assert "250" in qi.text_layer(stamped)


def test_a_form_the_layout_reader_did_not_reach_is_said(monkeypatch):
    broken_layout(monkeypatch)
    stamped = with_form(document(INVOICE), ROW, FONT)
    assert recognise_invoice_file(stamped).reading.issues[-1] == invoice_reading.UNREAD_CODES
    assert read_supplier_document("счёт.pdf", stamped).remark == "Часть символов файла не прочитана — сверьте с файлом"
