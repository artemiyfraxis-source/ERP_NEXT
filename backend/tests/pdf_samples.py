"""Tiny hand-built PDFs for text-layer tests (no PDF library in the lock file)."""

import zlib


def _pdf(objects: list[bytes]) -> bytes:
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    for number, body in enumerate(objects, start=1):
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    out += b"trailer\n<< /Root 1 0 R >>\n%%EOF\n"
    return bytes(out)


def _stream(content: bytes, compress: bool = True) -> bytes:
    if compress:
        data = zlib.compress(content)
        return b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(data) + data + b"\nendstream"
    return b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream"


def identity_pdf(lines: list[str]) -> bytes:
    """Type0/Identity-H font with a ToUnicode CMap: glyph code = position in the alphabet of the text."""
    alphabet = sorted(set("".join(lines)))
    codes = {char: index + 1 for index, char in enumerate(alphabet)}
    bfchar = b"".join(
        b"<%04X> <%s>\n" % (codes[char], char.encode("utf-16-be").hex().upper().encode()) for char in alphabet
    )
    cmap = (
        b"/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n1 begincodespacerange\n<0000> <FFFF>\n"
        b"endcodespacerange\n%d beginbfchar\n" % len(alphabet) + bfchar + b"endbfchar\nendcmap\nend\nend\n"
    )
    content = b"BT\n/F1 10 Tf\n"
    y = 800
    for line in lines:
        x = 40
        # Every word is its own Tm on the same baseline, as 1С writes table cells.
        for word in line.split(" "):
            hexed = "".join(f"{codes[char]:04X}" for char in word)
            content += b"1 0 0 1 %d %d Tm\n[<%s>] TJ\n" % (x, y, hexed.encode())
            x += 10 * (len(word) + 1)
        y -= 14
    content += b"ET\n"
    return _pdf([
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        _stream(content),
        b"<< /Type /Font /Subtype /Type0 /BaseFont /Arial /Encoding /Identity-H /ToUnicode 6 0 R >>",
        _stream(cmap),
    ])


def cp1251_pdf(lines: list[str]) -> bytes:
    """Single-byte font, literal strings, Td line breaks, uncompressed content, indirect resources."""
    content = b"BT /F1 12 Tf 40 800 Td\n"
    for index, line in enumerate(lines):
        escaped = line.encode("cp1251").replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")
        content += (b"0 -14 Td\n" if index else b"") + b"(" + escaped + b") Tj\n"
    content += b"ET\n"
    return _pdf([
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /Resources 6 0 R /Contents 4 0 R >>",
        _stream(content, compress=False),
        b"<< /Type /Font /Subtype /TrueType /BaseFont /Arial /Encoding /WinAnsiEncoding >>",
        b"<< /Font << /F1 5 0 R >> >>",
    ])


def flate_bomb_pdf(unpacked: int = 64 * 1024 * 1024) -> bytes:
    """A page whose ~64 KB Flate content stream unpacks to `unpacked` bytes of spaces (audit F05 fixture)."""
    packer = zlib.compressobj(9)
    chunk = b" " * (1024 * 1024)
    data = b"".join(packer.compress(chunk) for _ in range(unpacked // len(chunk))) + packer.flush()
    return _pdf([
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /Contents 4 0 R >>",
        b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(data) + data + b"\nendstream",
    ])


def fpdf_pages_pdf(pages: list[list[tuple[float, float, str]]]) -> bytes:
    """A real PDF (fpdf2, DejaVu Sans 9 pt, with an xref table) of text pieces at (x, y from the top, text) in mm —
    each piece one text string, as 1С prints the cells of a table."""
    from pathlib import Path

    from fpdf import FPDF

    pdf = FPDF(format="A4")
    pdf.add_font("DejaVu", "", str(Path(__file__).resolve().parents[1] / "app" / "assets" / "fonts" / "DejaVuSans.ttf"))
    pdf.set_font("DejaVu", size=9)
    for pieces in pages:
        pdf.add_page()
        for x, y, text in pieces:
            pdf.text(x, y, text)
    return bytes(pdf.output())


def composite_fonts_pdf(fonts: dict[str, dict], shows: list[tuple[str, int, int, list[str]]]) -> bytes:
    """Composite (Type0) fonts, every glyph 500/1000 wide (`width` — another width; `apart` — the file keeps it as an
    object of its own), code = the character's own code + 1 (never the character).
    A font: `descendant` False — no glyph widths, `unicode` None — no ToUnicode, else the characters it maps,
    `encoding` — the CMap name. A show: font, x, y (0, 0 — goes on after the text before it) and the strings of its TJ."""
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>", b"", b""]
    table = b""
    for name, font in fonts.items():
        parts = b"<< /Type /Font /Subtype /Type0 /BaseFont /Arial /Encoding /%s" % font.get("encoding", "Identity-H").encode()
        if font.get("descendant", True):
            width = b"%d" % font.get("width", 500)
            if font.get("apart"):
                objects.append(width)
                width = b"%d 0 R" % len(objects)
            objects.append(b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /Arial /DW " + width + b" >>")
            parts += b" /DescendantFonts [%d 0 R]" % len(objects)
        if font.get("unicode") is not None:
            pairs = b"".join(b"<%04X> <%04X>\n" % (ord(char) + 1, ord(char)) for char in sorted(set(font["unicode"])))
            objects.append(_stream(b"begincmap\n1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n1 beginbfchar\n"
                                   + pairs + b"endbfchar\nendcmap\n"))
            parts += b" /ToUnicode %d 0 R" % len(objects)
        objects.append(parts + b" >>")
        table += b"/%s %d 0 R " % (name.encode(), len(objects))
    content = b"BT\n"
    for name, x, y, strings in shows:
        if x or y:
            content += b"1 0 0 1 %d %d Tm\n" % (x, y)
        shown = b" ".join(b"<" + b"".join(b"%04X" % (ord(char) + 1) for char in text) + b">" for text in strings)
        content += b"/%s 10 Tf [%s] TJ\n" % (name.encode(), shown)
    objects[2] = (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << " + table
                  + b">> >> /Contents 4 0 R >>")
    objects[3] = _stream(content + b"ET\n")
    return _pdf(objects)


SHEETS = ["Лист 1 сборочный чертёж", "Лист 2 схема соединений", "Лист 3 повёрнутый"]


def sheets_pdf() -> bytes:
    """A drawing as it comes from the design office: three sheets with text, a frame and a picture — A3 landscape, A4,
    and A4 whose page is turned by /Rotate 90. Blank pages take other ways through pypdf than these."""
    from io import BytesIO
    from pathlib import Path

    from fpdf import FPDF
    from PIL import Image
    from pypdf import PdfReader, PdfWriter

    pdf = FPDF(format="A4", unit="mm")
    pdf.add_font("DejaVu", "", str(Path(__file__).resolve().parents[1] / "app" / "assets" / "fonts" / "DejaVuSans.ttf"))
    stamp = Image.new("RGB", (40, 20), "navy")
    for text, size, turned in zip(SHEETS, ("A3", "A4", "A4"), ("L", "P", "P")):
        pdf.add_page(format=size, orientation=turned)
        pdf.set_font("DejaVu", size=12)
        pdf.rect(20, 5, pdf.w - 25, pdf.h - 10)
        pdf.text(30, 40, text)
        pdf.image(stamp, x=pdf.w - 60, y=pdf.h - 40, w=40)
    writer = PdfWriter()
    for page in PdfReader(BytesIO(bytes(pdf.output()))).pages:
        writer.add_page(page)
    writer.pages[2].rotate(90)
    buffer = BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def sheet_facts(pdf: bytes) -> list[tuple[str, int, tuple[int, int], int]]:
    """What a print keeps of every sheet: its text, its turn, its size in points and the pictures on it."""
    from io import BytesIO

    from pypdf import PdfReader

    def pictures(resources) -> int:
        found = 0
        for item in ((resources or {}).get("/XObject") or {}).values():
            item = item.get_object()
            found += 1 if item.get("/Subtype") == "/Image" else pictures(item.get("/Resources"))
        return found

    return [(" ".join(page.extract_text().split()), page.rotation,
             (round(float(page.mediabox.width)), round(float(page.mediabox.height))), pictures(page["/Resources"]))
            for page in PdfReader(BytesIO(pdf)).pages]
