"""Text layer of a PDF, without external libraries.

SUPPLYMAP recognises an uploaded invoice with Google Drive OCR (`Invoices.gs ocrToText_`). ERP has no OCR
service, so it reads the text layer the PDF already carries: invoices exported from 1С, bank clients and
supplier portals have one. A scan or a photo has none — the caller gets an empty string and the buyer types
№ and date, as SUPPLYMAP asks when OCR fails.

Deliberately small: indirect objects and object streams, Flate streams, fonts with a ToUnicode CMap (the
Identity-H fonts of Cyrillic PDFs) and single-byte fonts read as cp1251 (their /Differences by the glyph names). Text is
joined in content-stream order, one output line per baseline. Encrypted or damaged files give ''.

A code without a known character is UNREAD (U+FFFD), never skipped: «25,000» without its «2» would be «5,000». A caller
takes no number from a text that `has_unread`: it reads the document another way or says that it was not read. The text
of a form XObject (a block drawn by `Do`: the stamp of ЭДО on every page, sometimes the whole table) is not read here:
the page gets the mark FORM in its place, unread as well, and `pdf_layout.known_text` tells whether it matters.

Reading is budgeted (audit F05, 10.10): a 20 MB upload of compressed zeros must not unpack into gigabytes. Each Flate
stream unpacks to at most STREAM_LIMIT bytes, a document to DOCUMENT_LIMIT in all, at most OBJECT_LIMIT objects and
CMAP_LIMIT ToUnicode codes are read. Going over raises `PdfLimitExceeded` — «превышен лимит обработки», which the
caller tells apart from '' («нет текстового слоя»).
"""

from __future__ import annotations

import re
import zlib

_OBJECT = re.compile(rb"(\d+)\s+(\d+)\s+obj\b(.*?)\bendobj", re.S)
_REF = re.compile(rb"(\d+)\s+\d+\s+R")
_NAMED_REF = re.compile(rb"/([^\s/<>\[\]()]+)\s+(\d+)\s+\d+\s+R")
_HEX = re.compile(rb"<([0-9A-Fa-f\s]*)>")
_BASE_FONT = re.compile(rb"/BaseFont\s*/[A-Z]{6}\+")  # an embedded subset: its codes are often its own
_NAMED_ENCODING = re.compile(rb"/Encoding\s*/([^\s/<>\[\]()]+)")
_ENCODING_REF = re.compile(rb"/Encoding\s+(\d+)\s+\d+\s+R")
_DIFFERENCES = re.compile(rb"/Differences\s*\[(.*?)\]", re.S)
_CP1251 = {code: bytes([code]).decode("cp1251", "replace") for code in range(256)}
UNREAD = "\ufffd"  # a code without a known character
FORM = "\ufffc" + UNREAD  # the text of a form XObject
FORM_DEPTH = 4  # forms inside forms looked into; deeper — taken as text
_SHOWS_TEXT = re.compile(rb"(?:[)>\]]|\s)\s*(?:Tj|TJ|['\"])(?![A-Za-z0-9])")
_DO = re.compile(rb"/([^\s/<>\[\]()]+)\s+Do(?![A-Za-z0-9])")
_DELIMITERS = b"()<>[]{}/%"
_WHITESPACE = b" \t\r\n\f\x00"
MAX_TEXT = 200_000
STREAM_LIMIT = 4 * 1024 * 1024  # one unpacked Flate stream; a real invoice page is tens of KB
DOCUMENT_LIMIT = 16 * 1024 * 1024  # all unpacked streams of one file together
OBJECT_LIMIT = 50_000  # indirect objects, those inside object streams included
CMAP_LIMIT = 200_000  # ToUnicode codes over all fonts of the file


class PdfLimitExceeded(ValueError):
    """The file needs more unpacking than the budget allows — «превышен лимит обработки», not «нет текста»."""


def has_unread(text: str) -> bool:
    """The text has codes without a known character: its numbers may miss digits or have others."""
    return UNREAD in text


def without_forms(text: str) -> str:
    """The text without its FORM marks — for a caller that has read the forms themselves (`pdf_layout`)."""
    return _tidy(text.replace(FORM, ""))


def _tidy(text: str) -> str:
    return "\n".join(line.strip() for line in text.split("\n") if line.strip())


def glyph_character(name: str) -> str:
    """The character of a glyph name («five», «afii10017», «uni0035»); '' — a private name («g48»)."""
    from fontTools import agl

    return agl.toUnicode(name)


class _Font:
    """How one font's codes read: `width` bytes a code, `table` — code → text; `unicode` — a code is a UTF-16 unit."""

    __slots__ = ("width", "table", "unicode")

    def __init__(self, width: int, table: dict[int, str], unicode: bool = False) -> None:
        self.width, self.table, self.unicode = width, table, unicode


class _Budget:
    __slots__ = ("left", "codes")

    def __init__(self) -> None:
        self.left = DOCUMENT_LIMIT
        self.codes = CMAP_LIMIT

    def inflate(self, raw: bytes) -> bytes:
        limit = min(STREAM_LIMIT, self.left)
        out = zlib.decompressobj().decompress(raw, limit + 1)  # max_length: never unpacks past the budget
        if len(out) > limit:
            raise PdfLimitExceeded("PDF unpacks beyond the processing limit")
        self.left -= len(out)
        return out

    def spend_codes(self, count: int) -> None:
        self.codes -= count
        if self.codes < 0:
            raise PdfLimitExceeded("PDF fonts map more codes than the processing limit")


def pdf_text(data: bytes) -> str:
    """The text of every page, or '' when the file is not a readable PDF with a text layer.

    Raises `PdfLimitExceeded` when reading would go over the unpacking budget."""
    if not data.startswith(b"%PDF") and b"%PDF" not in data[:1024]:
        return ""
    if b"/Encrypt" in data:
        return ""
    try:
        return _extract(data, _Budget())[:MAX_TEXT]
    except PdfLimitExceeded:
        raise
    except Exception:  # noqa: BLE001 — a damaged file is a file without text, not an error for the buyer
        return ""


def _extract(data: bytes, budget: _Budget) -> str:
    objects = _objects(data, budget)
    fonts = _fonts(objects, budget)
    pages = [body for body in objects.values() if re.search(rb"/Type\s*/Page(?![a-zA-Z])", _head(body))]
    lines: list[str] = []
    size = 0
    for page in pages:
        names = _font_names(page, objects) or fonts["*"]
        for ref in _content_refs(page):
            stream = _stream(objects.get(ref, b""), budget)
            if stream:
                start = len(lines)
                _show(stream, names, fonts, lines)
                drawn = set(_DO.findall(stream))
                forms = _forms(page, objects) if drawn else {}
                if any(_form_shows_text(forms.get(name), objects) for name in drawn):
                    lines.append(FORM)  # breaks no line: without the mark the text is the same to a space
                size += sum(len(part) for part in lines[start:])
        if size > MAX_TEXT:
            break  # the rest would be cut off anyway
    return _tidy("".join(lines))


def one_byte_map(data: bytes) -> bool:
    """Whether a font of the file writes characters of its map in one byte («<30>» for «0»): without that the text had
    no digits and no Latin letters at all, so nothing read from them was known before."""
    try:
        budget = _Budget()
        objects = _objects(data, budget)
        for body in objects.values():
            ref = re.search(rb"/ToUnicode\s+(\d+)\s+\d+\s+R", _head(body))
            stream = _stream(objects.get(int(ref.group(1)), b""), budget) if ref else b""
            for block in re.findall(rb"beginbfchar(.*?)endbfchar", stream, re.S):
                if any(len(re.sub(rb"\s", b"", target)) == 2 for target in _HEX.findall(block)[1::2]):
                    return True
            if re.search(rb"beginbfrange(?:(?!endbfrange).)*?<[0-9A-Fa-f]+>\s*<[0-9A-Fa-f]+>\s*<[0-9A-Fa-f]{2}>", stream, re.S):
                return True
    except Exception:  # noqa: BLE001 — not a readable file: nothing was recovered from it
        return False
    return False


def _objects(data: bytes, budget: _Budget) -> dict[int, bytes]:
    objects: dict[int, bytes] = {}
    for match in _OBJECT.finditer(data):
        objects[int(match.group(1))] = match.group(3)
        if len(objects) > OBJECT_LIMIT:
            raise PdfLimitExceeded("PDF has more objects than the processing limit")
    for body in list(objects.values()):
        head = _head(body)
        if not re.search(rb"/Type\s*/ObjStm", head):
            continue
        content = _stream(body, budget)
        count = int(_number(head, b"N") or 0)
        first = int(_number(head, b"First") or 0)
        numbers = content[:first].split()
        pairs = [(int(numbers[i]), int(numbers[i + 1])) for i in range(0, min(len(numbers), count * 2) - 1, 2)]
        for index, (number, offset) in enumerate(pairs):
            end = pairs[index + 1][1] if index + 1 < len(pairs) else len(content) - first
            objects.setdefault(number, content[first + offset:first + end])
        if len(objects) > OBJECT_LIMIT:
            raise PdfLimitExceeded("PDF has more objects than the processing limit")
    return objects


def _head(body: bytes) -> bytes:
    position = body.find(b"stream")
    return body if position < 0 else body[:position]


def _number(head: bytes, key: bytes) -> bytes | None:
    match = re.search(rb"/" + key + rb"\s+(\d+)", head)
    return match.group(1) if match else None


def _stream(body: bytes, budget: _Budget) -> bytes:
    start = body.find(b"stream")
    end = body.rfind(b"endstream")
    if start < 0 or end < start:
        return b""
    raw = body[start + 6:end]
    if raw.startswith(b"\r\n"):
        raw = raw[2:]
    elif raw[:1] in (b"\n", b"\r"):
        raw = raw[1:]
    head = body[:start]
    if b"/FlateDecode" in head or b"/Fl " in head or b"/Fl]" in head:
        return budget.inflate(raw)
    if b"/Filter" in head:
        return b""  # images and exotic filters carry no text we can read
    return raw


def _fonts(objects: dict[int, bytes], budget: _Budget) -> dict:
    """Font object → (code width, code → text); '*' is the name → font map of the whole file."""
    fonts: dict = {"*": {}}
    for number, body in objects.items():
        head = _head(body)
        if not re.search(rb"/Type\s*/Font\b", head):
            continue
        cmap_ref = re.search(rb"/ToUnicode\s+(\d+)\s+\d+\s+R", head)
        width, table = _cmap(_stream(objects.get(int(cmap_ref.group(1)), b""), budget), budget) if cmap_ref else (2, {})
        named = _NAMED_ENCODING.search(head)
        if re.search(rb"/Subtype\s*/Type0", head):
            fonts[number] = _Font(width, table, bool(named and re.search(rb"UCS2|UTF16", named.group(1))))
        else:
            fonts[number] = _Font(1, {**_simple_codes(head, objects, bool(cmap_ref)), **table})
    for body in objects.values():
        fonts["*"].update(_font_names(body, objects))
    return fonts


def _simple_codes(head: bytes, objects: dict[int, bytes], mapped: bool) -> dict[int, str]:
    """What a single-byte font's codes say without its ToUnicode: cp1251 (1С names no encoding for it). With a ToUnicode
    — only the ASCII of its /Encoding (a name, or the base of its /Differences); with neither in an embedded subset — nothing but the space. /Differences say
    the rest by glyph names."""
    ref = _ENCODING_REF.search(head)
    encoding = _head(objects.get(int(ref.group(1)), b"")) if ref else head
    if mapped:
        codes = {code: _CP1251[code] for code in range(32, 127)} if b"/Encoding" in head else {32: " "}
    elif _BASE_FONT.search(head) and b"/Encoding" not in head:
        codes = {32: " "}
    else:
        codes = dict(_CP1251)
    differences = _DIFFERENCES.search(encoding)
    code = 0
    for token in re.findall(rb"/[^\s/\[\]<>()]+|\d+", differences.group(1)) if differences else ():
        if token.startswith(b"/"):
            codes[code] = glyph_character(token[1:].decode("latin-1"))
            code += 1
        else:
            code = int(token)
    return codes


def _font_names(body: bytes, objects: dict[int, bytes]) -> dict[bytes, int]:
    """`/F1 5 0 R` entries of the /Font dictionary reachable from a page or resources object."""
    head = _head(body)
    resources = re.search(rb"/Resources\s+(\d+)\s+\d+\s+R", head)
    if resources:
        head = _head(objects.get(int(resources.group(1)), b""))
    font = re.search(rb"/Font\s*(<<.*?>>|(\d+)\s+\d+\s+R)", head, re.S)
    if not font:
        return {}
    table = _head(objects.get(int(font.group(2)), b"")) if font.group(2) else font.group(1)
    return {name: int(ref) for name, ref in _NAMED_REF.findall(table)}


def _forms(body: bytes, objects: dict[int, bytes]) -> dict[bytes, int]:
    """`/X1 7 0 R` entries of the /XObject dictionary of a page's (or a form's) resources that are forms, not pictures."""
    head = _head(body)
    resources = re.search(rb"/Resources\s+(\d+)\s+\d+\s+R", head)
    scope = _head(objects.get(int(resources.group(1)), b"")) if resources else head
    if b"/Resources" not in head:  # inherited from the page tree: every named XObject of the file
        scope = b" ".join(_head(item) for item in objects.values() if b"/XObject" in item)
    found = {}
    for table in re.finditer(rb"/XObject\s*(<<.*?>>|(\d+)\s+\d+\s+R)", scope, re.S):
        entries = _head(objects.get(int(table.group(2)), b"")) if table.group(2) else table.group(1)
        found |= {name: int(ref) for name, ref in _NAMED_REF.findall(entries)}
    return {name: ref for name, ref in found.items() if re.search(rb"/Subtype\s*/Form\b", _head(objects.get(ref, b"")))}


def _form_shows_text(number: int | None, objects: dict[int, bytes], depth: int = 1) -> bool:
    """Whether a form (or a form in it) shows text: a drawn logo or a frame loses nothing. A form that does not unpack
    within a budget of its own is taken as text; it never spends the budget of the page."""
    if number is None:
        return False
    if depth > FORM_DEPTH:
        return True
    body = objects.get(number, b"")
    try:
        stream = _stream(body, _Budget())
    except (PdfLimitExceeded, zlib.error):
        return True
    if _SHOWS_TEXT.search(stream) or (not stream and b"/Filter" in _head(body)):  # or packed in a way not read here
        return True
    inner = _forms(body, objects)
    return any(_form_shows_text(inner.get(name), objects, depth + 1) for name in set(_DO.findall(stream)))


def _content_refs(page: bytes) -> list[int]:
    head = _head(page)
    match = re.search(rb"/Contents\s*(\[[^\]]*\]|\d+\s+\d+\s+R)", head)
    return [int(ref) for ref in _REF.findall(match.group(1))] if match else []


def _cmap(stream: bytes, budget: _Budget) -> tuple[int, dict[int, str]]:
    width = 2
    space = re.search(rb"begincodespacerange\s*<([0-9A-Fa-f]+)>", stream)
    if space:
        width = max(1, len(space.group(1)) // 2)
    table: dict[int, str] = {}
    for block in re.findall(rb"beginbfchar(.*?)endbfchar", stream, re.S):
        values = _HEX.findall(block)
        for source, target in zip(values[::2], values[1::2]):
            table[_int(source)] = _utf16(target)
    for block in re.findall(rb"beginbfrange(.*?)endbfrange", stream, re.S):
        for low, high, target in re.findall(rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(<[0-9A-Fa-f]+>|\[[^\]]*\])", block):
            start, stop = _int(low), _int(high)
            budget.spend_codes(min(max(stop - start, 0), 0xFFFF) + 1)
            if target.startswith(b"["):
                for offset, item in enumerate(_HEX.findall(target)):
                    table[start + offset] = _utf16(item)
                continue
            base = _utf16_bytes(target[1:-1])
            first, size = int.from_bytes(base, "big"), len(base)
            for offset in range(min(stop - start, 0xFFFF) + 1):
                # the whole target counts up, not its last byte alone: Tesseract's identity map <0000> <FFFF> <0000> crosses 0xFF
                shifted = ((first + offset) % (1 << (8 * size))).to_bytes(size, "big") if base else b""
                table[start + offset] = shifted.decode("utf-16-be", "ignore")
    return width, table


def _int(value: bytes) -> int:
    return int(re.sub(rb"\s", b"", value) or b"0", 16)


def _hex_bytes(value: bytes) -> bytes:
    digits = re.sub(rb"\s", b"", value)
    if len(digits) % 2:
        digits += b"0"
    return bytes.fromhex(digits.decode("ascii"))


def _utf16_bytes(value: bytes) -> bytes:
    """A character of the map, which some programs write in one byte: <30> is <0030>, «0»."""
    data = _hex_bytes(value)
    return b"\0" + data if len(data) == 1 else data


def _utf16(value: bytes) -> str:
    return _utf16_bytes(value).decode("utf-16-be", "ignore")


def _decode(raw: bytes, font: _Font | None) -> str:
    if font is None:  # the font is not found: single bytes, as 1С writes them, or — with zeros — two-byte codes
        return UNREAD * (len(raw) // 2) if b"\0" in raw else raw.decode("cp1251", "replace")
    out = []
    for i in range(0, len(raw), font.width):
        unit = raw[i:i + font.width]
        code = int.from_bytes(unit, "big")
        char = font.table.get(code) or (chr(code) if font.unicode else "")
        out.append(char if char and "\0" not in char and len(unit) == font.width else UNREAD)
    return "".join(out)


def _show(stream: bytes, names: dict[bytes, int], fonts: dict, out: list[str]) -> None:
    """Runs the text operators of one content stream; a new baseline starts a new line."""
    font = None
    operands: list = []
    last_y: float | None = None
    for token in _tokens(stream):
        if not isinstance(token, _Operator):
            operands.append(token)
            if len(operands) > 64:
                operands = operands[-64:]
            continue
        op = token.name
        if op == b"Tf" and len(operands) >= 2 and isinstance(operands[-2], _Name):
            font = fonts.get(names.get(operands[-2].name))
        elif op in (b"Tj", b"'", b'"') and operands and isinstance(operands[-1], bytes):
            if op != b"Tj":
                out.append("\n")
            out.append(_decode(operands[-1], font))
        elif op == b"TJ" and operands and isinstance(operands[-1], list):
            for item in operands[-1]:
                if isinstance(item, bytes):
                    out.append(_decode(item, font))
                elif isinstance(item, float) and item < -200:
                    out.append(" ")
        elif op in (b"Td", b"TD") and len(operands) >= 2 and isinstance(operands[-1], float):
            out.append("\n" if abs(operands[-1]) > 0.5 else " ")
        elif op == b"T*":
            out.append("\n")
        elif op == b"Tm" and len(operands) >= 6 and isinstance(operands[-1], float):
            y = operands[-1]
            out.append("\n" if last_y is not None and abs(y - last_y) > 0.5 else " ")
            last_y = y
        elif op == b"BT":
            out.append(" ")
        operands = []


class _Operator:
    __slots__ = ("name",)

    def __init__(self, name: bytes):
        self.name = name


class _Name:
    __slots__ = ("name",)

    def __init__(self, name: bytes):
        self.name = name


def _tokens(data: bytes):
    """PDF content tokens: floats, bytes (strings), lists (arrays), _Name, _Operator. Inline images skipped."""
    stack: list[list] = []
    i, n = 0, len(data)

    def emit(value):
        if stack:
            stack[-1].append(value)
            return None
        return value

    while i < n:
        c = data[i]
        if c in _WHITESPACE:
            i += 1
        elif c == 0x25:  # % comment
            while i < n and data[i] not in b"\r\n":
                i += 1
        elif c == 0x28:  # ( literal string
            value, i = _literal(data, i + 1)
            token = emit(value)
            if token is not None:
                yield token
        elif c == 0x3C and data[i + 1:i + 2] == b"<":
            i += 2
        elif c == 0x3E and data[i + 1:i + 2] == b">":
            i += 2
        elif c == 0x3C:  # <hex>
            end = data.find(b">", i)
            end = n if end < 0 else end
            token = emit(_hex_bytes(data[i + 1:end]))
            i = end + 1
            if token is not None:
                yield token
        elif c == 0x5B:
            stack.append([])
            i += 1
        elif c == 0x5D:
            i += 1
            if stack:
                array = stack.pop()
                token = emit(array)
                if token is not None:
                    yield token
        elif c == 0x2F:  # /Name
            j = i + 1
            while j < n and data[j] not in _WHITESPACE and data[j] not in _DELIMITERS:
                j += 1
            token = emit(_Name(data[i + 1:j]))
            i = j
            if token is not None:
                yield token
        else:
            j = i
            while j < n and data[j] not in _WHITESPACE and data[j] not in _DELIMITERS:
                j += 1
            if j == i:
                i += 1
                continue
            word = data[i:j]
            i = j
            try:
                token = emit(float(word))
            except ValueError:
                if word == b"BI":  # inline image: skip to EI
                    end = data.find(b"EI", i)
                    i = n if end < 0 else end + 2
                    continue
                token = None if stack else _Operator(word)
            if token is not None:
                yield token


_ESCAPES = {ord("n"): b"\n", ord("r"): b"\r", ord("t"): b"\t", ord("b"): b"\b", ord("f"): b"\f"}


def _literal(data: bytes, i: int) -> tuple[bytes, int]:
    out = bytearray()
    depth = 1
    n = len(data)
    while i < n:
        c = data[i]
        if c == 0x5C and i + 1 < n:  # backslash
            nxt = data[i + 1]
            if nxt in _ESCAPES:
                out += _ESCAPES[nxt]
                i += 2
            elif 0x30 <= nxt <= 0x37:
                j = i + 1
                while j < min(i + 4, n) and 0x30 <= data[j] <= 0x37:
                    j += 1
                out.append(int(data[i + 1:j], 8) & 0xFF)
                i = j
            elif nxt in b"\r\n":
                i += 2
                if nxt == 0x0D and data[i:i + 1] == b"\n":
                    i += 1
            else:
                out.append(nxt)
                i += 2
            continue
        if c == 0x28:
            depth += 1
        elif c == 0x29:
            depth -= 1
            if depth == 0:
                return bytes(out), i + 1
        out.append(c)
        i += 1
    return bytes(out), n
