"""Text layer of a PDF with word positions — what an invoice's table is read from.

Port of Roller_Buyer `apps/api/src/pdf-text.ts` `pdfLayout` (26.10.2026). Roller_Buyer reads the PDF with pdf.js 4.10:
every text item of a page with its x, y (PDF user space, y up) and width, and the page's text as the items joined by
spaces. ERP has pypdf (already in the lock file): its fonts (ToUnicode, /Differences, glyph widths) and its text state
(`TextStateManager`) give where every glyph of the content stream starts and ends; this module glues the glyphs into
items by the rules of pdf.js `getTextContent` (`compareWithLastPosition`, `addFakeSpaces`, src/core/evaluator.js): a gap
up to 0.102 of the font size joins, up to 0.6 joins with a space, a wider gap, a step back, another baseline, another
font (Tf), a restore (Q) that changes the font, a form XObject (Do) or marked content (BDC/BMC/EMC) starts a new item.
So a 1С table cell («1 142,00», «Товары (работы, услуги)») is one word with its x, y and width, as
`app.shared.invoice_lines` expects. Measured on Roller_Buyer's 673 Kaiten invoices (27.10.2026): the same items as
pdf.js — identical header and positions on every one.

Two things pypdf does differently are done here by hand: the widths of a simple font are looked up by the character
CODE (pypdf keys them so but looks them up by the decoded character — every Cyrillic glyph of a single-byte font took
the default width), and a file without a usable startxref is read by scanning, as pdf.js does.

The first `max_pages` pages only (5, as Roller_Buyer), at most `MAX_STRINGS` shown strings a page, form XObjects
`MAX_FORM_DEPTH` deep. Never raises: a damaged, encrypted (with a real password) or exotic file gives an empty layout,
and the caller keeps its other reader. The caller runs the budgeted `app.shared.pdf_text` first (audit F05): a file that
unpacks past the budget never gets here. pypdf's text-state classes are private (`pypdf.generic._font`,
`pypdf._text_extraction._layout_mode`); requirements pin pypdf, and they are imported with this module: a pypdf that
moved them stops the start of the application and the tests, instead of leaving every invoice to the other reader.

A wrong digit is worse than an unread one. A shown string whose font did not load, whose codes do not decode or have no
known character (a composite font without that code in /ToUnicode, a glyph known by a private name only) is UNREAD: it
takes its place on the page, but the item it belongs to — a number it could be a part of — is left out, and the page is
named in `PdfLayout.unread`, which the callers show to the user, and in the log.
"""

from __future__ import annotations

import codecs
import io
import logging
import math
import re
from dataclasses import dataclass, field, replace
from typing import Any

import pypdf
from pypdf import PdfReader
from pypdf.constants import FontFlags
from pypdf.errors import PdfReadError
from pypdf.generic import (
    ArrayObject,
    ContentStream,
    DictionaryObject,
    FloatObject,
    IndirectObject,
    NameObject,
    NumberObject,
)

from .invoice_lines import PdfWord
from .pdf_text import UNREAD, glyph_character, has_unread, without_forms

PINNED_PYPDF = "7.4.2"  # as requirements.txt (a test compares them)
try:
    from pypdf._text_extraction._layout_mode._text_state_manager import TextStateManager
    from pypdf.generic._font import Font
except ImportError as error:
    raise ImportError(f"pypdf {pypdf.__version__} is installed, ERP needs {PINNED_PYPDF}: "
                      f"pip install -r requirements.lock.txt ({error})") from error

log = logging.getLogger(__name__)

MAX_PAGES = 5
MAX_FORM_DEPTH = 3
KNOWN_PAGES = 30  # pages looked at to tell whether a text is whole; a longer document is read by its pictures
MAX_STRINGS = 50_000  # shown strings per page; a real invoice page has hundreds
# pdf.js getTextContent factors, in font sizes (text space).
TRACKING_SPACE = 0.102
NOT_A_SPACE = 0.03
NEGATIVE_SPACE = -0.2
SPACE_IN_FLOW_MIN = 0.102
SPACE_IN_FLOW_MAX = 0.6
VERTICAL_SHIFT = 0.25
SAME_LINE = 0.5  # points between the baselines of one line, as in `pdf_text`
GLYPH_WIDTH_MAX = 0.7  # of the size: a digit's or a letter's width when the font's own is not known
# Predefined CMaps whose codec pypdf knows and whose codes are characters of a national charset.
_NATIONAL_CMAPS = frozenset({f"/{name}-{way}" for way in "HV" for name in (
    "GB-EUC", "GBpc-EUC", "GBK-EUC", "GBK2K", "ETen-B5", "ETenms-B5", "90ms-RKSJ")})
_SUBSET = re.compile(r"/[A-Z]{6}\+")
# «3,000 350,00 1 050,00»: two numbers with decimals on a line; no date and no time of an ЭДО stamp is one.
_ROW_OF_MONEY = re.compile(r"(?:(?<![\d.,:])\d[\d ]*[.,]\d{2,3}(?![\d.,:]).*?){2}")
_NO_XREF_TAIL = b"\nstartxref\n0\n%%EOF\n"


@dataclass(frozen=True)
class PdfLayout:
    # The items of a page joined by spaces, a line per page — what the header parsers read. UNREAD stands where an item
    # was left out, so that no label takes the number behind the gap.
    text: str = ""
    # Each page's items with their positions, for reading tables.
    pages: list[list[PdfWord]] = field(default_factory=list)
    # Numbers (from 1) of the pages with text that was not read, all of it or a part.
    unread: tuple[int, ...] = ()
    # Those of them where a code has no known character: no reader of the text layer can be trusted with their digits.
    unmapped: tuple[int, ...] = ()
    whole: bool = False  # every page of the file was looked at (not only the first `max_pages`)
    lines: str = ""  # the same text with a line per baseline, as `pdf_text` gives it
    form_lines: str = ""  # those of them that a form XObject draws

    @property
    def complete(self) -> bool:
        """The whole file was read, every character of it."""
        return self.whole and not self.unread and bool(self.text.strip())


def _joined(items: list[PdfWord]) -> tuple[str, str]:
    texts: list[str] = []
    lines: list[str] = []
    before: PdfWord | None = None
    for word in items:
        same = before is not None and abs(word.y - before.y) <= SAME_LINE
        if same and word.s == before.s == UNREAD:
            continue
        texts.append(word.s)
        if same:
            lines[-1] += " " + word.s
        else:
            lines.append(word.s)
        before = word
    return " ".join(texts), "\n".join(lines)


class _Items:
    """pdf.js text items of one page, in content-stream order (its `textContentItem` and `twoLastChars`)."""

    def __init__(self, view: tuple[float, float, float, float]) -> None:
        self.view = view
        self.items: list[PdfWord] = []  # UNREAD — an item that was left out
        self.form = 0  # how many forms deep the page is drawn now
        self.of_forms: list[PdfWord] = []
        self.parts: list[str] = []
        self.initialized = False
        self.x = self.y = 0.0
        self.height = 0.0
        self.size = 0.0  # Tf size of the item
        self.scale = 1.0  # pdf.js textAdvanceScale
        self.last: tuple[float, float] | None = None  # pdf.js prevTransform position: where the last glyph ended
        self.two = [" ", " "]
        self.pos = 0
        self.unread = False  # an item was left out: a part of it was not read
        # Items that touch each other (a font change splits a number into several) are read together or not at all.
        self.holes: list[tuple[float, float, float, float]] = []  # unread strings: x from, x to, y, size on the page
        self.chain = 0  # where in `items` the ones touching the current one begin
        self.chain_unread = False

    # twoLastChars: a real space glyph between two words.
    def _save(self, char: str) -> bool:
        nxt = (self.pos + 1) % 2
        found = self.two[self.pos] != " " and self.two[nxt] == " "
        self.two[self.pos] = char
        self.pos = nxt
        return found

    def _space_seen(self) -> bool:
        return self.two[self.pos] != " " and self.two[(self.pos + 1) % 2] == " "

    def _reset(self) -> None:
        self.two = [" ", " "]
        self.pos = 0

    def flush(self) -> None:
        if not self.initialized:
            return
        text = "".join(self.parts)
        if UNREAD in text or (self.chain_unread and text.strip()):
            self.unread = self.chain_unread = True
            del self.items[self.chain:]
            self.items.append(PdfWord(UNREAD, self.x, self.y))
        elif text.strip():
            end = self.last[0] if self.last is not None else self.x
            self.items.append(PdfWord(text, self.x, self.y, end - self.x))
            if self.form:
                self.of_forms.append(self.items[-1])
        self.initialized = False
        self.parts = []

    def space(self) -> None:
        self._save(" ")

    def drop_numbers_at_holes(self) -> None:
        """A number next to an unread string on the same line may be a part of one number with it, whatever font it is in
        and in whatever order they are drawn («1 2» unread, «50,00» read): left out too."""
        for index, word in enumerate(self.items):
            if any(char.isdigit() for char in word.s) and any(
                    abs(word.y - y) <= size * VERTICAL_SHIFT * 2 and word.x <= right + SPACE_IN_FLOW_MAX * size
                    and word.x + (word.w or 0.0) >= left - SPACE_IN_FLOW_MAX * size for left, right, y, size in self.holes):
                self.unread = True
                self.items[index] = PdfWord(UNREAD, word.x, word.y)

    def result(self) -> tuple[list[PdfWord], str, str]:
        """The words, their text in one line, their text with a line per baseline."""
        words = [word for word in self.items if word.s != UNREAD]
        return (words, *_joined(self.items)) if words else ([], "", "")

    def glyph(self, x: float, y: float, width: float, text: str, size: float, scale: float, height: float) -> None:
        """A visible glyph starting at (x, y), `width` user units wide."""
        x0, y0, x1, y1 = self.view
        if x + width < x0 or x > x1 or y < y0 or y > y1:
            return  # outside the page: pdf.js drops it
        # pdf.js compares with where the last glyph ended even after a flush (prevTransform survives it), with the
        # last item's size and height: only spaces and the space memory change then.
        last = self.last
        if last is not None and last != (x, y):
            advance_x = (x - last[0]) / (self.scale or 1.0)
            advance_y = y - last[1]
            if advance_x < NEGATIVE_SPACE * self.size or abs(advance_y) > self.height:
                self._reset()
                self.flush()
            else:
                if advance_x <= NOT_A_SPACE * self.size:
                    self._reset()
                if advance_x <= TRACKING_SPACE * self.size:
                    if self._space_seen():
                        self._reset()
                        self.flush()
                elif SPACE_IN_FLOW_MIN * self.size <= advance_x <= SPACE_IN_FLOW_MAX * self.size:
                    self._reset()
                    if self.initialized:
                        self.parts.append(" ")
                else:
                    self.flush()
                    self._reset()
                if abs(advance_y) > self.height * VERTICAL_SHIFT:
                    self.flush()
        if not self.initialized:
            if last is None or not (NEGATIVE_SPACE * size <= (x - last[0]) / (scale or 1.0) <= SPACE_IN_FLOW_MAX * size
                                    and abs(y - last[1]) <= height * VERTICAL_SHIFT):
                self.chain, self.chain_unread = len(self.items), False
            self.initialized = True
            self.parts = []
            self.x, self.y = x, y
            self.height, self.size, self.scale = height, size, scale
        if width:
            self.last = (x + width, y)
        if self._save(text[-1:] or " "):
            self.parts.append(" ")
        self.parts.append(text)


def incomplete_font(font: Any) -> bool:
    """A composite font without the descendant that holds its glyph widths: the file is damaged, its text is read by the
    other reader (`pdf_text`), never with made-up widths."""
    if font.get("/Subtype") != "/Type0":
        return False
    descendants = font.get("/DescendantFonts")
    descendants = descendants.get_object() if descendants is not None else None
    return not (isinstance(descendants, list) and descendants and isinstance(descendants[0].get_object(), dict))


def numbers_in_place(font: Any) -> None:
    """Numbers and names of a font that the file keeps as separate objects («/DW 12 0 R») are written into the font:
    pypdf passes over a default width or a first code given that way, and every gap between glyphs is then measured
    from a made-up width — «С ч е т» instead of «Счет»."""
    descendants = font.get("/DescendantFonts")
    descendants = descendants.get_object() if descendants is not None else None
    parts = [font]
    if isinstance(descendants, list):
        parts += [part for part in (item.get_object() for item in descendants) if isinstance(part, DictionaryObject)]
    for part in list(parts):
        descriptor = part.get("/FontDescriptor")
        descriptor = descriptor.get_object() if descriptor is not None else None
        if isinstance(descriptor, DictionaryObject):
            parts.append(descriptor)
    for part in parts:
        for key in list(part):
            if isinstance(part.raw_get(key), IndirectObject):
                value = part[key]
                if isinstance(value, (int, float, str)):
                    part[key] = value


def widths_by_character(font: Any) -> None:
    """The /Widths of a single-byte font as the laid out text has always counted them: by the CHARACTER a code stands
    for, not by the code. A Cyrillic letter has no width of its own then and takes the default one. The columns of that
    text are counted in such widths, and so are the names cut by them, which the shop's learned names are compared with;
    pypdf 7 takes the exact width and moves the columns."""
    if font.get("/Subtype") == "/Type0" or "/Widths" not in font:
        return
    read = Font.from_font_resource(font)
    if not read.interpretable or not isinstance(read.encoding, dict):
        return
    widths = read.character_widths
    default = widths.get("default", 500)
    font[NameObject("/FirstChar")] = NumberObject(0)
    font[NameObject("/Widths")] = ArrayObject(
        FloatObject(widths.get(read.encoding.get(code, chr(code)), default)) for code in range(256))


def _space_width(font: Any) -> float:
    """The width of the font's space code: its own, else a half of the default width the FONT states (pypdf takes a half
    of a default it worked out before it read the stated one)."""
    own = font.character_widths.get(font.space_char, 0)
    if own != 0:
        return own
    default = font.character_widths["default"]
    return default if font.font_descriptor.flags & FontFlags.FIXED_PITCH else default // 2


def codes_are_characters(font: Any) -> bool:
    """Whether the codes of a font say the characters by themselves: a simple font's by its encoding, a composite one's
    by a named Unicode or national CMap. Identity codes are glyph numbers: only /ToUnicode tells what they show. So are
    the codes of a simple font without /Encoding that has a /ToUnicode or is an embedded subset («ABCDEF+Arial»), unless
    the embedded font names them itself (Type1, read by pypdf)."""
    if font.get("/Subtype") != "/Type0":
        if font.get("/Encoding") is not None:
            return True
        descriptor = font.get("/FontDescriptor")
        own = font.get("/Subtype") == "/Type1" and descriptor is not None and "/FontFile" in descriptor.get_object()
        return own or not ("/ToUnicode" in font or _SUBSET.match(str(font.get("/BaseFont") or "")))
    encoding = font.get("/Encoding")
    encoding = encoding.get_object() if encoding is not None else None
    if not isinstance(encoding, str):
        return False
    return "UCS2" in encoding or "UTF16" in encoding or encoding in _NATIONAL_CMAPS


def _glyph_run(params: Any, value: bytes | str, characters: bool = True) -> tuple[list[tuple[str, float, float]], bool]:
    """Each glyph of a shown string: its text, its own width and its advance (Tc and Tw added), in text space with the
    font size and Tz applied. pdf.js measures gaps from the glyph's own width, the text position moves by the advance.
    And whether every glyph has a known character; if not, all of them are UNREAD. `characters` — the font's codes say
    the characters by themselves (`codes_are_characters`).

    pypdf keys the widths of a simple font by the character CODE (`chr(code)`) but looks them up by the DECODED
    character, so every glyph of a Cyrillic single-byte font (code ≥ 128, /Differences) would take the default width;
    simple fonts are therefore walked byte by byte here. Composite fonts (their `encoding` is a codec name) decode to
    `chr(CID)`, which is their width key.
    """
    font = params.font
    widths = font.character_widths
    default = widths.get("default", 500)
    size, spacing, word, scale = params.font_size, params.Tc, params.Tw, params.Tz / 100.0
    mapping = font.character_map
    readable = font.interpretable
    out: list[tuple[str, float, float]] = []
    if isinstance(value, bytes) and isinstance(font.encoding, dict):
        encoding = font.encoding
        for code in value:
            text = mapping.get(chr(code))
            if text is None:
                text = encoding.get(code, UNREAD) if characters else " " if code == 32 else UNREAD
            if len(text) > 1 and text.startswith("/"):  # the glyph's name of /Differences, not known to pypdf
                text = glyph_character(text[1:]) or UNREAD
            readable = readable and _known(text)
            glyph = size * widths.get(chr(code), default) / 1000 * scale
            out.append((text, glyph, glyph + (spacing + (word if code == 32 else 0.0)) * scale))
    else:
        decoded = value
        if isinstance(value, bytes):
            try:
                decoded = value.decode(font.encoding, "surrogatepass")
            except (LookupError, UnicodeDecodeError):  # an unknown codec, bytes that are not its text
                decoded = UNREAD * max(1, len(value) // 2)
        for char in decoded:
            text = mapping.get(char, char if characters else UNREAD)
            readable = readable and _known(text)
            glyph = size * (font.space_width if char == font.space_char else widths.get(char, default)) / 1000 * scale
            out.append((text, glyph, glyph + spacing * scale))
    if not readable:
        out = [(UNREAD, glyph, advance) for _, glyph, advance in out]
    return out, readable


def _known(text: str) -> bool:
    """Not a placeholder: U+FFFD, a NUL, nothing at all."""
    return bool(text) and UNREAD not in text and "\0" not in text


class _Page:
    """Runs the text operators of a page (and its form XObjects) through pypdf's text state."""

    def __init__(self, reader: Any, font_type: Any, state_type: Any, view: tuple[float, float, float, float]) -> None:
        self.reader = reader
        self.font_type = font_type
        self.state = state_type()
        self.items = _Items(view)
        self.rotated: list[str] = []
        self.depth = 0  # q nesting
        self.saved: list[tuple[Any, Any]] = []  # (font name, size) at each q — pdf.js flushes on a Q that changes them
        self.font_name: Any = None
        self.trm_dx = 0.0
        self.count = 0
        self.unread = self.unmapped = False  # text of the page was not read / a code of it has no known character
        self.lost_font = font_type(name="", encoding={}, interpretable=False)  # stands for a font that did not load
        self.characters: dict[int, bool] = {}  # font → `codes_are_characters`
        self.incomplete: set[int] = set()  # fonts without widths (`incomplete_font`): their text is left to `pdf_text`
        self.font_cache: dict[int, Any] = {}

    def fonts(self, resources: Any, inherited: dict[str, Any]) -> dict[str, Any]:
        out = dict(inherited)
        try:
            table = resources.get("/Font") if resources is not None else None
            if table is not None:
                table = table.get_object()
                for name in table:
                    out[name] = self.font(table, name)
        except Exception:  # noqa: BLE001 — a broken font table: its fonts are `lost_font` at their Tf
            log.debug("PDF layout: font table not read", exc_info=True)
        return out

    def font(self, table: Any, name: Any) -> Any:
        """One font of the table; `lost_font` — it did not load: only its own text is unread, the others load."""
        try:
            obj = table[name].get_object()
            key = id(obj)
            if key not in self.font_cache:
                numbers_in_place(obj)
                font = self.font_type.from_font_resource(obj)
                font = replace(font, space_width=_space_width(font))
                if isinstance(font.encoding, str):
                    codecs.lookup(font.encoding)  # LookupError here, not in the middle of the page
                self.font_cache[key] = font
                self.characters[id(font)] = codes_are_characters(obj)
                if incomplete_font(obj):
                    self.incomplete.add(id(font))
            return self.font_cache[key]
        except Exception:  # noqa: BLE001 — pypdf raises many types on a damaged font
            log.debug("PDF layout: font %s not read", name, exc_info=True)
            return self.lost_font

    def advance(self, dx: float) -> None:
        self.trm_dx += dx
        self.state.reset_trm()
        self.state.add_trm([1.0, 0.0, 0.0, 1.0, self.trm_dx, 0.0])

    def new_line(self) -> None:
        self.state.reset_trm()
        self.trm_dx = 0.0

    def push(self) -> None:
        self.state.add_q()
        self.saved.append((self.font_name, self.state.font_size))
        self.depth += 1

    def pop(self) -> None:
        if self.depth == 0:
            return
        before = (self.font_name, self.state.font_size)
        self.state.remove_q()
        self.font_name, _ = self.saved.pop()
        self.depth -= 1
        if before != (self.font_name, self.state.font_size):
            self.items.flush()

    def show(self, value: Any) -> None:
        if not isinstance(value, (bytes, str)) or not value:
            return
        try:
            params = self.state.text_state_params("")  # the place and the scale; the string is decoded below
        except Exception:  # noqa: BLE001 — no Tf before the text
            self.unread = True
            return
        self.count += 1
        font = params.font
        run, readable = _glyph_run(params, value, self.characters.get(id(font), True))
        self.unmapped = self.unmapped or not readable
        if id(font) in self.incomplete:
            run, readable = [(UNREAD, glyph, advance) for _, glyph, advance in run], False
        self.unread = self.unread or not readable
        transform = params.transform
        if params.rotated:
            text = "".join(text for text, _, _ in run)
            if readable and text.strip():
                self.rotated.append(text)
        else:
            a, x, y = transform[0], transform[4], params.ty
            size = params.font_size
            scale = math.hypot(transform[0], transform[1])
            height = size * math.hypot(transform[2], transform[3])
            start = x
            for text, glyph, advance in run:
                if text.isspace():
                    self.items.space()
                else:
                    self.items.glyph(x, y, glyph * a, text, size, scale, height)
                x += advance * a
            if not readable:
                width = abs(size * a)
                if font is self.lost_font or id(font) in self.incomplete:  # its glyph widths are not known
                    x = max(x, start + len(run) * GLYPH_WIDTH_MAX * width)
                self.items.holes.append((min(start, x), max(start, x), y, width))
        self.advance(sum(advance for _, _, advance in run))

    def run(self, operations: list, fonts: dict[str, Any], resources: Any, form_depth: int) -> None:
        state = self.state
        for operands, op in operations:
            if self.count > MAX_STRINGS:
                self.unread = True
                return
            if op == b"BT" or op == b"ET":
                state.reset_tm()
                self.trm_dx = 0.0
            elif op == b"q":
                self.push()
            elif op == b"Q":
                self.pop()
            elif op == b"cm" and len(operands) == 6:
                state.add_cm(*operands)
            elif op == b"Tf" and len(operands) >= 2:
                if (operands[0], operands[1]) != (self.font_name, state.font_size) or state.font is None:
                    self.items.flush()
                self.font_name = operands[0]
                # Never the font before it: its table would read these codes as other characters.
                state.set_font(fonts.get(operands[0], self.lost_font), operands[1])
            elif op == b"Tj" and operands:
                self.show(operands[0])
            elif op == b"TJ" and operands and isinstance(operands[0], list):
                for element in operands[0]:
                    if isinstance(element, (bytes, str)):
                        self.show(element)
                    elif isinstance(element, (int, float)) and state.font is not None:
                        try:
                            self.advance(state.text_state_params("").word_tx("", float(element)))
                        except Exception:  # noqa: BLE001
                            pass
            elif op in (b"'", b'"') and operands:
                self.new_line()
                if op == b'"' and len(operands) >= 3:
                    state.set_state_param(b"Tw", operands[0])
                    state.set_state_param(b"Tc", operands[1])
                state.add_tm([0, -state.TL])
                self.show(operands[-1])
            elif op in (b"Td", b"TD") and len(operands) >= 2:
                self.new_line()
                if op == b"TD":
                    state.set_state_param(b"TL", -operands[1])
                state.add_tm(list(operands[:2]))
            elif op == b"Tm" and len(operands) >= 6:
                self.new_line()
                state.reset_tm()
                state.add_tm(list(operands[:6]))
            elif op == b"T*":
                self.new_line()
                state.add_tm([0, -state.TL])
            elif op in (b"Tc", b"Tw", b"Tz", b"TL", b"Ts") and operands:
                state.set_state_param(op, operands)
            elif op in (b"BDC", b"BMC", b"EMC"):
                self.items.flush()
            elif op == b"Do" and operands:
                self.items.flush()
                self.form(operands[0], fonts, resources, form_depth)

    def form(self, name: Any, fonts: dict[str, Any], resources: Any, form_depth: int) -> None:
        """A form XObject's own content, under its /Matrix and with its own fonts."""
        try:
            xobjects = resources.get("/XObject").get_object() if resources is not None and "/XObject" in resources else None
            xobject = xobjects[name].get_object() if xobjects is not None and name in xobjects else None
            if xobject is None or xobject.get("/Subtype") != "/Form":
                return
            if form_depth >= MAX_FORM_DEPTH:  # nested deeper than is read: said, not dropped
                self.unread = True
                return
            own = xobject.get("/Resources")
            own = own.get_object() if own is not None else resources
            operations = ContentStream(xobject, self.reader, "bytes").operations
        except Exception:  # noqa: BLE001 — a broken form: the rest of the page is still read
            self.unread = True
            return
        matrix = xobject.get("/Matrix") or [1, 0, 0, 1, 0, 0]
        self.push()
        depth = self.depth
        self.state.add_cm(*[float(v) for v in matrix][:6])
        self.items.form += 1
        self.run(operations, self.fonts(own, fonts), own, form_depth + 1)
        self.items.flush()
        self.items.form -= 1
        while self.depth >= depth:
            self.pop()


def _pypdf_pages(content: bytes, max_pages: int) -> tuple[list[tuple[list[PdfWord], str, bool, bool, str, str]], int]:
    """Each of the first pages: its words, its text, whether text on it was not read, whether because a code has no known
    character, its text by lines, that of its forms. And how many pages the file has."""
    try:
        reader = PdfReader(io.BytesIO(content))
    except PdfReadError:
        # No usable startxref (a hand-made or cut file): pdf.js reads it by scanning, pypdf does that after a pointer
        # it can't follow.
        reader = PdfReader(io.BytesIO(content + _NO_XREF_TAIL))
    if reader.is_encrypted and not reader.decrypt(""):
        return [], 0
    out = []
    for page in reader.pages[:max_pages]:
        try:
            box = page.cropbox
            view = (float(min(box.left, box.right)), float(min(box.bottom, box.top)),
                    float(max(box.left, box.right)), float(max(box.bottom, box.top)))
        except Exception:  # noqa: BLE001
            view = (-math.inf, -math.inf, math.inf, math.inf)
        runner = _Page(reader, Font, TextStateManager, view)
        try:
            resources = page.get("/Resources")
            resources = resources.get_object() if resources is not None else None
            contents = page.get("/Contents")
            if contents is not None:
                operations = ContentStream(contents.get_object(), reader, "bytes").operations
                runner.run(operations, runner.fonts(resources, {}), resources, 0)
        except Exception:  # noqa: BLE001 — what was read before the damage stays
            log.info("invoice PDF: page text partly read", exc_info=True)
            runner.unread = True
        runner.items.flush()
        runner.items.drop_numbers_at_holes()
        unread = runner.unread or runner.items.unread
        if unread:
            log.warning("PDF layout: page %d has text that was not read", len(out) + 1)
        words, text, lines = runner.items.result()
        rotated = runner.rotated
        out.append((words, " ".join([text] * bool(text) + rotated), unread, runner.unmapped,
                    "\n".join([lines] * bool(lines) + rotated), _joined(runner.items.of_forms)[1]))
    return out, len(reader.pages)


def pdf_layout(content: bytes, max_pages: int = MAX_PAGES) -> PdfLayout:
    """The items of the first `max_pages` pages and the text for the header parser; empty when not readable."""
    if b"%PDF" not in content[:1024]:
        return PdfLayout()
    try:
        pages, total = _pypdf_pages(content, max_pages)
    except Exception:  # noqa: BLE001 — pypdf raises many types on damaged files; the other reader takes over
        log.info("invoice PDF: layout text failed", exc_info=True)
        return PdfLayout()
    whole = len(pages) == total
    return PdfLayout("".join(page[1] + "\n" for page in pages), [page[0] for page in pages],
                     tuple(number for number, page in enumerate(pages, start=1) if page[2]),
                     tuple(number for number, page in enumerate(pages, start=1) if page[3]), whole,
                     "\n".join(page[4] for page in pages), "\n".join(page[5] for page in pages if page[5]))


def known_text(content: bytes, plain: str) -> str:
    """The text of a file when every character of it is known: `plain` — what `pdf_text` made of it — with the marks of
    its forms gone, or this reader's lines when that one could not read a font or a form draws rows of the document.
    '' — a character is not known to either: the file is read by its pictures."""
    if not has_unread(plain):
        return plain
    layout = pdf_layout(content, KNOWN_PAGES)
    if not layout.complete:
        return ""
    text = without_forms(plain)
    return layout.lines if has_unread(text) or _ROW_OF_MONEY.search(layout.form_lines) else text
