"""PDF text layer under a budget (audit F05): a small file that unpacks huge is refused fast, normal files read as before."""

import time
from functools import lru_cache

import pytest

from app.modules.procurement.document_items import TOO_HEAVY, UNREADABLE, read_supplier_document
from app.modules.procurement.invoice_file import TOO_HEAVY_HINT, recognise_invoice
from app.shared import pdf_text as reader
from app.shared.pdf_text import PdfLimitExceeded, pdf_text
from tests.pdf_samples import _pdf, _stream, flate_bomb_pdf, identity_pdf

INVOICE = identity_pdf(["ООО Поставка", "Счет на оплату № 58 от 14 сентября 2026 г."])
OPEN = 40_000  # brackets in a row
CLOSED = pytest.mark.parametrize("closed", ["nowhere", "before them", "after them"])


@lru_cache(maxsize=1)
def bomb() -> bytes:
    return flate_bomb_pdf()


def test_flate_bomb_is_refused_quickly_without_unpacking_it():
    content = bomb()
    assert len(content) < 200_000  # small upload…

    started = time.perf_counter()
    with pytest.raises(PdfLimitExceeded):
        pdf_text(content)  # …that would unpack to 64 MB
    assert time.perf_counter() - started < 5


def test_document_budget_counts_every_stream_together(monkeypatch):
    monkeypatch.setattr(reader, "DOCUMENT_LIMIT", 100)
    page = b"BT /F1 10 Tf (" + b"x" * 80 + b") Tj ET"
    two_pages = _pdf([
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>",
        b"<< /Type /Page /Parent 2 0 R /Contents 5 0 R >>",
        b"<< /Type /Page /Parent 2 0 R /Contents 5 0 R >>",
        _stream(page),
    ])

    with pytest.raises(PdfLimitExceeded):
        pdf_text(two_pages)


def test_object_count_and_font_code_tables_are_capped():
    many = _pdf([b"null"] * (reader.OBJECT_LIMIT + 1))
    cmap = b"begincmap\n4 beginbfrange\n" + b"<0000> <FFFF> <0041>\n" * 4 + b"endbfrange\nendcmap"
    wide_font = _pdf([
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        _stream(b"BT /F1 10 Tf <0041> Tj ET"),
        b"<< /Type /Font /Subtype /Type0 /ToUnicode 6 0 R >>",
        _stream(cmap),
    ])

    with pytest.raises(PdfLimitExceeded):
        pdf_text(many)
    with pytest.raises(PdfLimitExceeded):
        pdf_text(wide_font)


@CLOSED
def test_a_font_map_of_unclosed_arrays_is_read_in_linear_time(closed):
    ranges, found = b"<00><01>[" * OPEN, {}
    if closed == "before them":
        ranges, found = b"<01><02>[<0041><0042>]" + ranges, {1: "A", 2: "B"}
    elif closed == "after them":  # one array from the first bracket on
        ranges, found = ranges + b"<0041>]", {**dict.fromkeys(range(2 * OPEN - 2), ""), 2 * OPEN - 2: "A"}

    started = time.perf_counter()
    assert reader._cmap(b"beginbfrange " + ranges + b" endbfrange", reader._Budget()) == (2, found)
    assert time.perf_counter() - started < 2


@CLOSED
def test_the_contents_of_a_page_are_found_in_linear_time(closed):
    page = b"/Contents [" * OPEN + b" /Contents 4 0 R "
    page = b"/Annots [9 0 R] " + page if closed == "before them" else page + b"]" if closed == "after them" else page

    started = time.perf_counter()
    assert reader._content_refs(b"<< /Type /Page " + page + b">>") == [4]
    assert time.perf_counter() - started < 2


def test_the_contents_of_a_page_are_one_stream_or_several():
    assert reader._content_refs(b"<< /Type /Page /Contents[4 0 R\n5 0 R ] /Rotate 0 >>") == [4, 5]


def test_a_long_number_among_the_contents_of_a_page_is_passed_in_linear_time():
    page = b"<< /Type /Page /Contents [4 0 R " + b"1" * 40_000 + b" ] >>"

    started = time.perf_counter()
    assert reader._content_refs(page) == [4]
    assert time.perf_counter() - started < 2


def test_objects_without_their_end_are_passed_in_linear_time():
    data = b"%PDF-1.4\n1 0 obj (first) endobj\n" + b"2 0 obj << >>\n" * 12_000

    started = time.perf_counter()
    assert reader._objects(data, reader._Budget()) == {1: b" (first) "}
    assert time.perf_counter() - started < 2


def test_objects_are_told_apart_by_their_words():
    data = b"12 0 obj a endobjx 7 0 obj b endobj 3  0\nobj c xendobj d endobj 40 obj e endobj 5 0 obj\nendobj 6 0 objf endobj"
    assert reader._objects(data, reader._Budget()) == {12: b" a ", 7: b" b ", 3: b" c xendobj d ", 5: b"\n"}


@pytest.mark.parametrize("name", [b"bfchar", b"bfrange"])
def test_a_font_map_of_unclosed_blocks_is_read_in_linear_time(name):
    started = time.perf_counter()
    assert reader._cmap((b"begin" + name + b" ") * 10_000, reader._Budget()) == (2, {})
    assert time.perf_counter() - started < 2


def test_the_fonts_of_a_page_are_found_in_linear_time():
    page = b"<< /Type /Page " + b"/Font << " * 15_000 + b"/Font 7 0 R "

    started = time.perf_counter()
    assert reader._font_names(page, {7: b"<< /F1 5 0 R >>"}) == {b"F1": 5}
    assert time.perf_counter() - started < 2


def test_a_table_of_fonts_shared_by_many_pages_is_read_once():
    fonts = b"<< /Font << " + b"".join(b"/F%d 4 0 R " % number for number in range(30_000)) + b">> >>"
    page = b"<< /Type /Page /Parent 2 0 R /Resources 5 0 R /Contents 3 0 R >>"
    content = _pdf([b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [] /Count 0 >>", _stream(b"BT /F7 10 Tf (12) Tj ET"),
                    b"<< /Type /Font /Subtype /Type1 >>", fonts, *[page] * 300])

    started = time.perf_counter()
    assert pdf_text(content) == " ".join(["12"] * 300)
    assert time.perf_counter() - started < 2


def test_the_last_object_of_the_file_names_a_font_of_the_whole_file():
    """A page without fonts of its own takes them by the names of all; of two objects the later one is heard."""
    objects = {1: b"<< /Font << /F1 5 0 R /F2 6 0 R >> >>", 2: b"<< /Resources 1 0 R >>", 3: b"<< /Font << /F1 7 0 R /F3 8 0 R >> >>"}
    assert reader._fonts(objects, reader._Budget())["*"] == {b"F1": 7, b"F2": 6, b"F3": 8}
    assert reader._fonts({**objects, 4: b"<< /Resources 1 0 R >>"}, reader._Budget())["*"] == {b"F1": 5, b"F2": 6, b"F3": 8}


def test_the_fonts_of_a_page_stand_in_it_or_in_an_object_of_their_own():
    for page in (b"<< /Resources << /Font << /F1 5 0 R\n/F2 6 0 R >> /XObject << /X 9 0 R >> >> >>", b"<< /Resources << /Font 7 0 R >> >>",
                 b"<< /Resources 8 0 R >>"):
        assert reader._font_names(page, {7: b"<< /F1 5 0 R /F2 6 0 R >>", 8: b"<< /Font << /F1 5 0 R /F2 6 0 R >> >>"}) == {b"F1": 5, b"F2": 6}


def test_the_arrays_of_a_font_map_are_read_whatever_stands_between_their_codes():
    stream = b"3 beginbfrange\n<0001> <0003> [<0041> <0042> <00430044>]\n<0010><0011>[<0045>\r\n<0046>]\n<0020> <0021> []\nendbfrange"
    assert reader._cmap(stream, reader._Budget()) == (2, {1: "A", 2: "B", 3: "CD", 0x10: "E", 0x11: "F"})


def test_ordinary_pdf_and_files_without_text_keep_their_behaviour():
    assert "Счет на оплату № 58" in pdf_text(INVOICE)
    assert pdf_text(b"%PDF-1.4\n%%EOF") == ""
    assert pdf_text(b"\xff\xd8\xff\xe0 scan") == ""


def test_recognition_tells_the_limit_apart_from_a_scan():
    info, hint = recognise_invoice(bomb())
    _, scan_hint = recognise_invoice(b"%PDF-1.4\n%%EOF")

    assert (info.number, info.date, hint) == ("", "", TOO_HEAVY_HINT)
    assert "превышен лимит обработки" in hint and "скан" in scan_hint
    assert read_supplier_document("счёт.pdf", bomb()).hint == TOO_HEAVY
    assert read_supplier_document("скан.pdf", b"%PDF-1.4\n%%EOF").hint == UNREADABLE
