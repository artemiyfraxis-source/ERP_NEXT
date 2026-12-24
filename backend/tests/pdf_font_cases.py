"""One made-up document in every kind of PDF font, of its map and of the way a page uses it (`test_pdf_font_matrix.py`)."""

from __future__ import annotations

from itertools import product
from pathlib import Path

from tests.pdf_samples import _pdf, _stream, composite_fonts_pdf, cp1251_pdf

ROWS = [["Счет-фактура № 1250 от 02.10.2026"], ["Продавец: ООО «Пример Кабель»"], ["ИНН/КПП продавца 7701234560/770101001"],
        ["Счёт на оплату № 1250 от 02.10.2026"], ["№", "Наименование", "Кол-во", "Ед.", "Цена", "Сумма"],
        ["1", "Корпус XHP-4", "25", "шт", "3,60", "90,00"], ["2", "Клемма SXH-001T", "1 500", "шт", "0,40", "600,00"],
        ["Итого", "", "", "", "", "690,00"], ["1 Корпус разъёма XHP-4 796 шт 25,000 3,60 90,00"]]
# On the page when the table itself is in a block of it: an ordinary text of an ordinary font.
CAPTION = [["Документ подписан электронной подписью, оператор ООО «Пример»"]]

FONTS = (
    "Type0 Identity-H", "Type0 UniGB-UCS2-H", "Type0 UniGB-UTF16-H", "TrueType WinAnsi", "TrueType names", "TrueType names at other codes",
    "TrueType /g names", "TrueType MacRoman", "TrueType without /Encoding",
    "TrueType symbolic, without /Encoding", "Type1 names", "Type1 names at other codes", "Type3", "Helvetica",
)
MAPS = {  # what the font's map says of the characters; the rest of them it maps as it should
    "complete": {}, "no map": None, "control codes without a map": None, "a code is missing": {"5": b""},
    "digits in one byte": {digit: b"%02X" % ord(digit) for digit in "0123456789"}, "a range of digits in one byte": {"0123456789": b"30"},
    "U+0000": {"5": b"0000"}, "U+FFFD": {"5": b"FFFD"}, "a control character": {"5": b"0007"}, "a private digit": {"5": b"F035"},
    "a private space": {" ": b"F020"}, "a private comma": {",": b"F02C"}, "a private point": {".": b"F02E"},
    "a private hyphen": {"-": b"F02D"}, "another private digit": {"5": b"E035"}, "an old-style digit": {"5": b"F735"},
    "U+FFFE": {"5": b"FFFE"}, "U+FFFF": {"5": b"FFFF"}, "a space is missing": {" ": b""},
}
PLACES = ("page", "block")


def _codes(font: str, characters: list[str], low: bool) -> dict[str, int]:
    if font == "Type0 Identity-H":
        codes = {char: at for at, char in enumerate(characters, start=3)}
    elif font.startswith("Type0"):
        codes = {char: ord(char) for char in characters}
    elif "other codes" in font or "/g" in font or font == "Type3":
        # The digits stand together — a range of the map — and not where cp1251 has them.
        codes = {char: at for at, char in enumerate(characters, start=40)}
    else:
        codes = {char: char.encode("cp1251")[0] for char in characters}
    return {**codes, "5": 5} if low else codes


def _map(codes: dict[str, int], width: int, wrong: dict[str, bytes]) -> bytes:
    ranges = {chars: target for chars, target in wrong.items() if len(chars) > 1}
    single = {char: wrong.get(char, char.encode("utf-16-be").hex().upper().encode()) for char in codes if not any(char in chars for chars in ranges)}
    lines = [b"<%0*X> <%s>" % (width * 2, codes[char], target) for char, target in single.items() if target]
    out = b"1 begincodespacerange\n<%s> <%s>\nendcodespacerange\n%d beginbfchar\n%s\nendbfchar\n" % (
        b"00" * width, b"FF" * width, len(lines), b"\n".join(lines))
    for chars, target in ranges.items():
        out += b"1 beginbfrange\n<%0*X> <%0*X> <%s>\nendbfrange\n" % (width * 2, codes[chars[0]], width * 2, codes[chars[-1]], target)
    return b"begincmap\n" + out + b"endcmap\n"


def _names(codes: dict[str, int], own: bool) -> bytes:
    from fontTools.agl import LEGACY_AGL2UV

    named = {values[0]: name for name, values in LEGACY_AGL2UV.items() if len(values) == 1}
    return b"<< /Type /Encoding /Differences [" + b" ".join(
        b"%d /%s" % (code, b"g%d" % code if own else named[ord(char)].encode()) for char, code in codes.items()) + b"] >>"


def _font(font: str, codes: dict[str, int], at: int, mapped: bool) -> list[bytes]:
    """The font as object `at`, its descendant or glyph as `at` + 1; its map is `at` + 2."""
    tail = (b" /ToUnicode %d 0 R" % (at + 2) if mapped else b"") + b" >>"
    if font.startswith("Type0"):
        order = b"<< /Registry (Adobe) /Ordering (%s) /Supplement 0 >>" % (b"Identity" if "Identity" in font else b"GB1")
        return [b"<< /Type /Font /Subtype /Type0 /BaseFont /SimSun /Encoding /%s /DescendantFonts [%d 0 R]" % (font.split()[1].encode(), at + 1)
                + tail, b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /SimSun /DW 500 /CIDSystemInfo " + order + b" >>"]
    if font == "Helvetica":
        return [b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica" + tail, b"null"]
    if font == "Type3":
        glyphs = b" ".join(b"/g%d %d 0 R" % (code, at + 1) for code in codes.values())
        first, last = min(codes.values()), max(codes.values())
        return [b"<< /Type /Font /Subtype /Type3 /FontBBox [0 0 1000 1000] /FontMatrix [0.001 0 0 0.001 0 0] /FirstChar %d /LastChar %d /Widths ["
                % (first, last) + b" ".join([b"500"] * (last - first + 1)) + b"] /CharProcs << " + glyphs + b" >> /Encoding " + _names(codes, True)
                + tail, _stream(b"500 0 d0 0 0 400 700 re f")]
    if "without /Encoding" in font:  # a symbolic one is a subset embedded in the file; the program is not read here — any stream
        about = b"<< /Type /FontDescriptor /FontName /ABCDEF+ArialMT /Flags 4 /FontFile2 %d 0 R >>" % (at + 2)
        return [b"<< /Type /Font /Subtype /TrueType /BaseFont /ArialMT" + (b" /FontDescriptor %d 0 R" % (at + 1) if "symbolic" in font else b"") + tail,
                about if "symbolic" in font else b"null"]
    encoding = b"/WinAnsiEncoding" if "WinAnsi" in font else b"/MacRomanEncoding" if "MacRoman" in font else _names(codes, "/g" in font)
    return [b"<< /Type /Font /Subtype /" + font.split()[0].encode() + b" /BaseFont /ArialMT /Encoding " + encoding + tail, b"null"]


def _shown(rows: list[list[str]], codes: dict[str, int], width: int, top: int) -> bytes:
    return b"BT /F1 9 Tf\n" + b"".join(
        b"1 0 0 1 %d %d Tm <%s> Tj\n" % (30 + 90 * column, top - 18 * line, b"".join(b"%0*X" % (width * 2, codes[char]) for char in cell))
        for line, row in enumerate(rows) for column, cell in enumerate(row) if cell) + b"ET"


def font_case_pdf(font: str, mapping: str, place: str, encrypted: bool) -> bytes:
    characters = sorted({char for row in ROWS for cell in row for char in cell})
    codes, width = _codes(font, characters, mapping == "control codes without a map"), 2 if font.startswith("Type0") else 1
    wrong = MAPS[mapping]
    case = _shown(ROWS, codes, width, 780)
    if place == "page":
        page, extra, xobjects = case, _font(font, codes, 5, wrong is not None) + [_stream(_map(codes, width, wrong or {}))], b""
    else:
        caption = _codes("Type0 Identity-H", sorted({char for row in CAPTION for cell in row for char in cell}), False)
        page = _shown(CAPTION, caption, 2, 810) + b"\n/Fm1 Do"
        block = _stream(case).replace(b"<<", b"<< /Type /XObject /Subtype /Form /BBox [0 0 842 842] /Resources << /Font << /F1 9 0 R >> >>", 1)
        extra = [*_font("Type0 Identity-H", caption, 5, True), _stream(_map(caption, 2, {})), block, *_font(font, codes, 9, wrong is not None),
                 _stream(_map(codes, width, wrong or {}))]
        xobjects = b" /XObject << /Fm1 8 0 R >>"
    content = _pdf([b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
                    b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 842 842] /Resources << /Font << /F1 5 0 R >>" + xobjects + b" >> /Contents 4 0 R >>",
                    _stream(page), *extra])
    return saved_pdf(content, encrypted)


def saved_pdf(content: bytes, encrypted: bool = False) -> bytes:
    """The file as a program saves it, with a cross-reference table; `encrypted` — with an empty password of its reader: it opens
    without asking."""
    from io import BytesIO

    from pypdf import PdfReader, PdfWriter

    writer, buffer = PdfWriter(), BytesIO()
    for page in PdfReader(BytesIO(content + b"\nstartxref\n0\n%%EOF\n")).pages:
        writer.add_page(page)
    if encrypted:
        writer.encrypt("", "owner", algorithm="RC4-128")
    writer.write(buffer)
    return buffer.getvalue()


# --- the ways a page uses its fonts --------------------------------------------------------------------------------------

LOST = "a code is missing"


def pages_pdf(pages: list[list[tuple[str, list[list[str]]]]], fonts: dict[str, tuple[str, dict[str, bytes] | None]],
              split: bool = False, inherited: bool = False, depth: int = 0, unnamed: bool = False) -> bytes:
    """Pages of parts (a font, its rows), the fonts shared by all of them (kind, wrong entries of the map — None: no map).
    `split` — the page in two streams, the font chosen in the first only; `inherited` — the resources lie in the page tree;
    `depth` — the text lies in so many blocks, one inside another; `unnamed` — the resources have no font of the page's names."""
    names, at, objects = b"", 4, [b"<< /Type /Catalog /Pages 2 0 R >>", b"", b"null"]
    kept = {}
    for name, (kind, wrong) in fonts.items():
        codes = _codes(kind, sorted({char for page in pages for key, rows in page if key == name for row in rows for cell in row for char in cell}), False)
        width = 2 if kind.startswith("Type0") else 1
        kept[name] = codes, width
        objects += [*_font(kind, codes, at, wrong is not None), _stream(_map(codes, width, wrong or {}))]
        names += b"/%s %d 0 R " % ((b"X" if unnamed else b"") + name.encode(), at)
        at += 3
    resources = b"<< /Font << " + names + b">> >>"
    listed = []
    for page in pages:
        parts, top = [], 780
        for name, rows in page:
            parts.append(_shown(rows, *kept[name], top).replace(b"/F1 ", b"/%s " % name.encode(), 1))
            top -= 18 * len(rows)
        content, own = b"\n".join(parts), resources
        for level in range(depth):
            objects.append(_stream(content).replace(b"<<", b"<< /Type /XObject /Subtype /Form /BBox [0 0 842 842] /Resources " + own, 1))
            content, own = b"/Fm%d Do" % level, b"<< /XObject << /Fm%d %d 0 R >> >>" % (level, len(objects))
        cut = content.index(b"1 0 0 1", content.index(b"1 0 0 1") + 1) if split else len(content)
        streams = [content[:cut], content[cut:]] if split else [content]
        objects += [_stream(stream) for stream in streams]
        contents = b" ".join(b"%d 0 R" % (len(objects) - len(streams) + 1 + number) for number in range(len(streams)))
        objects.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 842 842] /Contents [" + contents + b"]"
                       + (b"" if inherited else b" /Resources " + own) + b" >>")
        listed.append(b"%d 0 R" % len(objects))
    objects[1] = b"<< /Type /Pages /Kids [" + b" ".join(listed) + b"] /Count %d" % len(pages) + (b" /Resources " + resources if inherited else b"") + b" >>"
    return _pdf(objects)


def whole_pdf(kind: str, wrong: dict[str, bytes] | None, pages: int = 1, **how) -> bytes:
    return pages_pdf([[("F1", ROWS)]] * pages, {"F1": (kind, wrong)}, **how)


def _tesseract() -> bytes:
    """Four pages of a scan with the text over them: one font of 65 536 codes, its map one range."""
    content = pages_pdf([[("F1", ROWS)]] * 4, {"F1": ("Type0 UniGB-UCS2-H", {})}).replace(b"/UniGB-UCS2-H", b"/Identity-H")
    codes = _codes("Type0 UniGB-UCS2-H", sorted({char for row in ROWS for cell in row for char in cell}), False)
    whole = (b"begincmap\n1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n1 beginbfrange\n<0000> <FFFF> <0000>\nendbfrange\nendcmap\n")
    assert _stream(_map(codes, 2, {})) in content
    return content.replace(_stream(_map(codes, 2, {})), _stream(whole))


IDENTITY, NAMES = "Type0 Identity-H", "TrueType /g names"
_FEW = [["Без лишних цифр"]]
SETUPS: dict[str, bytes] = {
    **{f"{what}, {kind}, {'one digit is lost' if wrong else 'whole'}": whole_pdf(kind, wrong, **how)
       for what, how in {"two streams, the font in the first": {"split": True}, "inherited resources": {"inherited": True},
                         "three blocks, one inside another": {"depth": 3}}.items()
       for kind, wrong in product((IDENTITY, NAMES), ({}, MAPS[LOST]))},
    "two fonts, the digits' one loses": pages_pdf([[("F1", ROWS[:4]), ("F2", ROWS[4:])]], {"F1": (IDENTITY, {}), "F2": (NAMES, MAPS[LOST])}),
    "two fonts, both whole": pages_pdf([[("F1", ROWS[:4]), ("F2", ROWS[4:])]], {"F1": (IDENTITY, {}), "F2": ("TrueType WinAnsi", None)}),
    "a marker is lost": pages_pdf([[("F1", ROWS), ("F2", [["•"]])]], {"F1": (IDENTITY, {}), "F2": (NAMES, {"•": b""})}),
    "Word's bullets": pages_pdf([[("F1", ROWS), ("F2", [["•", "▪"]])]], {"F1": (IDENTITY, {}), "F2": (NAMES, {"•": b"F0B7", "▪": b"F0A7"})}),
    "three pages of one font, whole": whole_pdf(IDENTITY, {}, 3),
    "three pages of one font, two lose": pages_pdf([[("F1", ROWS)], [("F1", _FEW)], [("F1", ROWS)]], {"F1": (IDENTITY, MAPS[LOST])}),
    "seven pages lose": whole_pdf(IDENTITY, MAPS[LOST], 7),
    "GBK-EUC-H without a map": whole_pdf("Type0 UniGB-UCS2-H", None).replace(b"/UniGB-UCS2-H", b"/GBK-EUC-H"),
    "an empty map of a one-byte font": whole_pdf("TrueType WinAnsi", dict.fromkeys(sorted({c for row in ROWS for cell in row for c in cell}), b"")),
    "a font missing from the resources": whole_pdf(IDENTITY, {}, unnamed=True),
    "Tesseract, four pages": _tesseract(),
}


def ordinary_files() -> dict[str, bytes]:
    """PDFs of the repository and two of the other samples."""
    root = Path(__file__).resolve().parents[2]
    names = ("backend/tests/fixtures/ocr/quote.pdf", "backend/tests/fixtures/ocr/upd.pdf",
             "docs/design/si-passport-2026-12-04/after/passport-sample.pdf", "backend/tests/fixtures/sto-sample.pdf",
             "docs/screens/coax-vswr-1022/passport-print.pdf")
    lines = [" ".join(cell for cell in row if cell) for row in ROWS]
    return {**{name: (root / name).read_bytes() for name in names}, "cp1251": cp1251_pdf(lines),
            "composite": composite_fonts_pdf({"F1": {"unicode": sorted({char for line in lines for char in line})}},
                                             [("F1", 40, 800 - 16 * number, [line]) for number, line in enumerate(lines)])}


CASES = tuple(product(FONTS, MAPS, PLACES, (False, True)))


def case_name(font: str, mapping: str, place: str, encrypted: bool) -> str:
    return " | ".join((font, mapping, place, "encrypted" if encrypted else "plain"))


def groups() -> tuple[str, ...]:
    return *FONTS, "setups", "files"


def group_files(group: str) -> dict[str, bytes]:
    if group == "files":
        return ordinary_files()
    if group == "setups":
        return {f"{name} | {'encrypted' if encrypted else 'plain'}": saved_pdf(content, encrypted)
                for name, content in SETUPS.items() for encrypted in (False, True)}
    return {case_name(*case): font_case_pdf(*case) for case in CASES if case[0] == group}
