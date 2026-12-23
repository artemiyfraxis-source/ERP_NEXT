"""Слова PDF с координатами (как pdf.js в Roller_Buyer) и полный разбор счёта: шапка, деньги, позиции, замечания."""

from datetime import date
from pathlib import Path

import pytest

from app.modules.procurement.document_items import parse_document_text
from app.modules.purchasing.quote_import import read_header, read_rows, text_layer
from app.shared.invoice_header import parse_invoice_text
from app.shared.invoice_reading import MAX_BYTES, NO_LINES, NO_SELLER, NO_TOTAL, read_invoice
from app.shared.pdf_layout import pdf_layout
from app.shared.pdf_text import PdfLimitExceeded, pdf_text
from tests.pdf_samples import _pdf, _stream, composite_fonts_pdf, flate_bomb_pdf, identity_pdf

_CODES = [code for code in range(32, 256) if code != 0x98]
_TO_UNICODE = (
    b"/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n1 begincodespacerange\n<00> <FF>\n"
    b"endcodespacerange\n%d beginbfchar\n" % len(_CODES)
    + b"".join(b"<%02X> <%s>\n" % (code, bytes([code]).decode("cp1251").encode("utf-16-be").hex().upper().encode())
               for code in _CODES)
    + b"endbfchar\nendcmap\nend\nend\n"
)


def cells_pdf(cells: list[tuple[float, float, str]], size: float = 10, wrap: bool = True) -> bytes:
    """A single-byte cp1251 font with a ToUnicode map, every glyph 500/1000 wide (a space 250): a glyph is 5 units at
    size 10. Each cell is its own `q BT … Tj ET Q`, the way 1С writes table cells (`wrap`), or a bare BT … ET."""
    content = b""
    for x, y, text in cells:
        escaped = text.encode("cp1251").replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")
        cell = b"BT /F1 %g Tf %g %g Td (%s) Tj ET\n" % (size, x, y, escaped)
        content += b"q " + cell + b"Q\n" if wrap else cell
    widths = b" ".join(b"250" if code == 32 else b"500" for code in range(32, 256))
    return _pdf([
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 5 0 R >> >> "
        b"/Contents 4 0 R >>",
        _stream(content),
        b"<< /Type /Font /Subtype /TrueType /BaseFont /Arial /FirstChar 32 /LastChar 255 /Widths [" + widths
        + b"] /Encoding /WinAnsiEncoding /ToUnicode 6 0 R >>",
        _stream(_TO_UNICODE),
    ])


def words(content: bytes) -> list[tuple[str, float, float, float]]:
    return [(w.s, w.x, w.y, w.w) for w in pdf_layout(content).pages[0]]


def test_glyphs_glue_into_items_as_pdf_js_does():
    content = cells_pdf([(40, 700, "Итого"), (68, 700, "100"), (100, 700, "шт"), (40, 680, "Счёт № 5")], wrap=False)
    # «Итого» ends at 65: a gap of 3 (≤ 0.6 of the size) joins with a space; «шт» 17 further is an item of its own;
    # another baseline is another item. Widths come from /Widths by the character code (a Cyrillic code ≥ 128 too).
    assert words(content) == [
        ("Итого 100", 40, 700, 43), ("шт", 100, 700, 10), ("Счёт № 5", 40, 680, 35),
    ]
    assert pdf_layout(content).text == "Итого 100 шт Счёт № 5\n"


def test_a_restore_that_drops_the_font_ends_the_item():
    # 1С wraps every cell in q … Q without a font outside: pdf.js starts a new item at each Q, however close the cells.
    assert [w[0] for w in words(cells_pdf([(40, 700, "500"), (57, 700, "м")]))] == ["500", "м"]
    assert [w[0] for w in words(cells_pdf([(40, 700, "500"), (57, 700, "м")], wrap=False))] == ["500 м"]


def test_budget_scans_and_broken_files():
    with pytest.raises(PdfLimitExceeded):
        read_invoice(flate_bomb_pdf())
    with pytest.raises(PdfLimitExceeded):
        read_invoice(b"%PDF-1.4\n" + b" " * MAX_BYTES)
    for content in (b"\xff\xd8\xff\xe0 jpeg", b"%PDF-1.4 broken", b"", b"%PDF-1.7 /Encrypt"):
        layout = pdf_layout(content)
        assert (layout.text, layout.pages) == ("", [])
        assert read_invoice(content).scan
    # a font pypdf can't read (Type0 without descendant fonts): the small reader's text for the header, no table
    reading = read_invoice(identity_pdf(["ООО Поставка ИНН 7701234567", "Счет на оплату № 58 от 14 сентября 2026 г."]))
    assert (reading.header.number, reading.header.seller_inn, reading.lines) == ("58", "7701234567", ())


INVOICE_CELLS = [
    (30, 800, 'ООО "Ромашка"'), (30, 790, "Получатель"),
    (30, 760, "Счет на оплату № 12 от 20 октября 2026 г."),
    (30, 740, 'Поставщик (Исполнитель): ООО "Ромашка", ИНН 7701234567, КПП 770101001, Москва'),
    (30, 728, 'Покупатель (Заказчик): ООО "ЗЭП "ФРАКСИС", ИНН 5040191181'),
    (30, 700, "№"), (60, 700, "Товары (работы, услуги)"), (300, 700, "Кол-во"), (340, 700, "Ед."),
    (380, 700, "Цена"), (450, 700, "Сумма"),
    (32, 685, "1"), (60, 685, "Разъём SMA-J"), (300, 685, "10"), (340, 685, "шт"), (380, 685, "50,00"),
    (450, 685, "500,00"),
    (32, 672, "2"), (60, 672, "Кабель RG-58"), (300, 672, "12"), (340, 672, "м"), (380, 672, "60,00"),
    (450, 672, "720,00"),
    (380, 650, "Итого:"), (450, 650, "1 220,00"),
    (300, 638, "В том числе НДС 22%:"), (450, 638, "220,00"),
    (30, 620, "Одна тысяча двести двадцать рублей 00 копеек"),
]


def test_a_whole_invoice_header_money_and_positions():
    reading = read_invoice(cells_pdf(INVOICE_CELLS))

    assert reading.as_json() == {
        "number": "12", "date": "2026-10-20", "seller_name": 'ООО "Ромашка"', "seller_inn": "7701234567",
        "total": 122000, "vat": 22000, "vat_free": False, "scan": False, "issues": [],
        "lines": [
            {"seq": 1, "name": "Разъём SMA-J", "article": "", "qty": 10, "unit": "шт", "price": 5000, "sum": 50000},
            {"seq": 2, "name": "Кабель RG-58", "article": "", "qty": 12, "unit": "м", "price": 6000, "sum": 72000},
        ],
    }
    assert "Счет на оплату № 12" in reading.text


def test_remarks_for_a_scan_and_for_a_text_without_table():
    assert read_invoice(b"\xff\xd8\xff\xe0 jpeg").issues == (NO_SELLER, NO_TOTAL)
    text_only = read_invoice(cells_pdf(INVOICE_CELLS[:5] + INVOICE_CELLS[-1:]))
    assert (text_only.header.seller_inn, text_only.lines, text_only.issues) == ("7701234567", (), (NO_LINES,))


# --- what the layout reader takes from inside pypdf (a new version must not empty the pages without a word) -------


DEJAVU = Path(__file__).resolve().parents[2] / "app" / "assets" / "fonts" / "DejaVuSans.ttf"


def composite_pdf(lines: list[str]) -> bytes:
    """An embedded TrueType font as every office program writes it: Type0, two-byte codes, /W widths, ToUnicode."""
    from fpdf import FPDF

    pdf = FPDF(format="A4")
    pdf.add_font("DejaVu", "", str(DEJAVU))
    pdf.set_font("DejaVu", "", 10)
    pdf.add_page()
    for number, line in enumerate(lines):
        pdf.text(20, 30 + 8 * number, line)
    return bytes(pdf.output())


INVOICE = ["Счёт на оплату № 45 от 01.10.2026", "Поставщик: ООО «Пример», ИНН 7701234567", "Итого 1 142,00"]


def test_the_layout_reader_stands_on_the_pinned_pypdf():
    """pypdf's private classes and every attribute of them the reader uses. They are imported with the module: a version
    that moved them stops the application at the start, never leaves the invoices to the other reader."""
    import inspect
    from importlib.metadata import version

    from pypdf import PdfReader
    from pypdf._text_extraction._layout_mode._text_state_manager import TextStateManager
    from pypdf.generic._font import Font

    from app.shared import pdf_layout as module

    assert (module.Font, module.TextStateManager) == (Font, TextStateManager)
    assert module.PINNED_PYPDF == version("pypdf")
    assert "import" not in inspect.getsource(module._pypdf_pages) + inspect.getsource(module.pdf_layout)
    backend = Path(__file__).resolve().parents[2]
    for name in ("requirements.txt", "requirements.lock.txt"):
        pins = dict(line.split("==") for line in (backend / name).read_text("utf-8").splitlines() if "==" in line)
        assert pins["pypdf"] == version("pypdf"), name

    from io import BytesIO

    page = PdfReader(BytesIO(composite_pdf(INVOICE))).pages[0]
    [font_resource] = page["/Resources"]["/Font"].values()
    font = Font.from_font_resource(font_resource.get_object())
    assert isinstance(font.encoding, str), "a composite font names its codec"
    for name in ("character_widths", "character_map", "encoding", "space_width", "space_char", "interpretable"):
        assert hasattr(font, name), name
    state = TextStateManager()
    for name in ("add_q", "remove_q", "add_cm", "add_tm", "add_trm", "reset_tm", "reset_trm", "set_font", "set_state_param",
                 "text_state_params", "font_size", "TL"):
        assert hasattr(state, name), name
    state.set_font(font, 10)
    params = state.text_state_params("А")
    for name in ("font", "font_size", "Tc", "Tw", "Tz", "transform", "rotated", "ty"):
        assert hasattr(params, name), name


def test_a_composite_font_and_a_simple_one_are_read_with_their_widths():
    layout = pdf_layout(composite_pdf(INVOICE))
    assert layout.text == " ".join(INVOICE) + "\n"
    assert [word.s for word in layout.pages[0]] == INVOICE
    from fpdf import FPDF

    ruler = FPDF(unit="pt")
    ruler.add_font("DejaVu", "", str(DEJAVU))
    ruler.set_font("DejaVu", "", 10)
    for word in layout.pages[0]:  # the /W widths of the font, not the default ones
        assert word.w == pytest.approx(ruler.get_string_width(word.s), abs=0.1), word.s
    simple = pdf_layout(cells_pdf([(40, 700, "Счёт № 5")]))
    assert simple.text == "Счёт № 5\n"


@pytest.mark.parametrize("width", [1000, 700, 500])
def test_a_width_kept_as_an_object_of_its_own_counts_like_one_written_in_place(width):
    """Every glyph is drawn by itself: with a made-up width each gap between them would become a space."""
    shows = [("F1", 20 + round(at * width / 100), 700 - 20 * row, [char])
             for row, line in enumerate(INVOICE) for at, char in enumerate(line)]
    fonts = {"F1": {"unicode": "".join(INVOICE), "width": width}}
    plain, apart = (composite_fonts_pdf({"F1": fonts["F1"] | {"apart": way}}, shows) for way in (False, True))
    assert read_invoice(apart) == read_invoice(plain) and pdf_layout(apart) == pdf_layout(plain)
    assert pdf_layout(apart).text == " ".join(INVOICE) + "\n" and read_invoice(apart).header.number == "45"
    assert text_layer(apart) == text_layer(plain)


def test_a_simple_fonts_numbers_kept_as_objects_count_too():
    cells = [(20 + 5 * at, 700, char) for at, char in enumerate("Итого1142,00")]
    content = cells_pdf(cells, wrap=False)
    apart = content.replace(b"/FirstChar 32 ", b"/FirstChar 7 0 R ").replace(b"\ntrailer", b"\n7 0 obj\n32\nendobj\ntrailer")
    assert apart != content and words(apart) == words(content) == [("Итого1142,00", 20, 700, 60)]


def test_blank_lines_and_trailing_spaces_change_nothing_in_the_reading():
    text = pdf_text(cells_pdf(INVOICE_CELLS))
    loose = "\n \n" + "".join(f"{line}   \n\n  \n" for line in text.split("\n"))
    assert parse_invoice_text(loose) == parse_invoice_text(text) and parse_invoice_text(text).number == "12"
    for kind in ("invoice", "kp"):
        assert parse_document_text(loose, kind) == parse_document_text(text, kind)
    assert read_rows(loose) == read_rows(text)
    assert read_header(loose, date(2026, 10, 21)) == read_header(text, date(2026, 10, 21))


def test_the_table_of_a_composite_font_without_its_widths_is_broken_as_before():
    """pypdf 6.19 stopped at such a font: the text drawn with it is the other reader's; made-up widths put spaces into words."""
    assert pdf_layout(identity_pdf(["Счёт № 5"])).text == "\n" and pdf_text(identity_pdf(["Счёт № 5"])) == "Счёт № 5"


def type3_pdf(shows: list[tuple[int, int, str]], matrix: bytes, digit: bytes, space: bytes) -> bytes:
    """A Type3 font (drawn glyphs) with a ToUnicode map; its widths are in the units of `matrix`. One text block."""
    known = "0123456789,Кол-во ценаштИг:"
    codes = {char: 33 + number for number, char in enumerate(sorted(set(known) - {" "}))} | {" ": 32}
    widths = b" ".join(space if code == 32 else digit for code in range(32, 33 + len(codes)))
    mapped = b"".join(b"<%02X> <%04X>\n" % (code, ord(char)) for char, code in codes.items())
    content = b"BT /F1 10 Tf " + b"".join(
        b"1 0 0 1 %d %d Tm <%s> Tj\n" % (x, y, b"".join(b"%02X" % codes[char] for char in text)) for x, y, text in shows) + b"ET"
    return _pdf([
        b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        _stream(content),
        b"<< /Type /Font /Subtype /Type3 /FontBBox [0 0 100 100] /FontMatrix [" + matrix + b"] /CharProcs << >> "
        b"/Encoding << /Type /Encoding /Differences [32 /space] >> /FirstChar 32 /LastChar %d /Widths [" % (32 + len(codes))
        + widths + b"] /ToUnicode 6 0 R >>",
        _stream(b"begincmap\n1 begincodespacerange\n<00> <FF>\nendcodespacerange\n1 beginbfchar\n" + mapped
                + b"endbfchar\nendcmap\n"),
    ])


@pytest.mark.parametrize(("matrix", "digit", "space"), [
    (b"0.01 0 0 0.01 0 0", b"60", b"30"), (b"0.001 0 0 0.001 0 0", b"600", b"300"), (b"0.01 0 0 0.01 0 0", b"60.7", b"30.4")])
def test_the_numbers_of_a_type3_font_stay_apart(matrix, digit, space):
    """Two cells fifty points apart in one text block: with its widths converted twice «200» covers «3,66» — 2003,66."""
    content = type3_pdf([(40, 700, "Кол-во"), (200, 700, "цена"), (40, 680, "200"), (90, 680, "3,66")], matrix, digit, space)
    assert [word.s for word in pdf_layout(content).pages[0]] == ["Кол-во", "цена", "200", "3,66"]
    lines = [line.split() for line in text_layer(content).split("\n") if line.strip()]
    assert lines == [["Кол-во", "цена"], ["200", "3,66"]]


def test_a_composite_font_of_an_unknown_cmap_is_skipped_as_before():
    named = {"F1": {"unicode": None, "encoding": "Shop-Own-H"}, "F2": {"unicode": "Счёт №5"}}
    content = composite_fonts_pdf(named, [("F1", 40, 700, ["9912"]), ("F2", 40, 680, ["Счёт №5"])])
    assert pdf_layout(content).text == "Счёт №5\n", "its codes are not characters"


def test_an_unsuitable_pypdf_stops_the_import_and_names_both_versions(monkeypatch):
    import importlib.util
    import sys

    from app.shared import pdf_layout as module

    monkeypatch.setitem(sys.modules, "pypdf.generic._font", None)  # «moved in a new version»
    monkeypatch.setattr("pypdf.__version__", "99.0")
    spec = importlib.util.spec_from_file_location("app.shared.pdf_layout_again", module.__file__)
    with pytest.raises(ImportError, match=r"pypdf 99\.0 is installed, ERP needs 7\.4\.2: pip install"):
        spec.loader.exec_module(importlib.util.module_from_spec(spec))
