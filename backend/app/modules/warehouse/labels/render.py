"""The one label renderer: a template (`template.py`) and a label's content → the 1-bit raster at the printer's dpi.
The preview PNG and the TSPL `BITMAP` both come from here, so the preview is exactly what prints.

Rules the designer relies on:
- every element is drawn inside its own box and cut at its edges — nothing spills onto a neighbour;
- text: the capital letters are `font_mm` high; lines stack from the box's top, `max_lines` at most and as many as the
  box's height holds; «shrink» lowers the size down to half to fit, then ends the last line with «…»;
- QR: whole dots per module and the light field (`quiet_modules`, 4 by default) inside the box, as big as the box's shorter side allows,
  centred vertically, placed by `align` horizontally; fewer than 2 dots a module → ValueError;
- Code128 (set B): bars the full height of the box, whole dots per module (0.25 mm at most, less when the box is
  narrow) and the 10-module light fields inside the box, placed by `align`; fewer than 2 dots a module → ValueError;
  a ГРН set B cannot carry (Cyrillic) leaves the box empty (`skipped`);
- line: the box filled, at least 2 dots thick (a zero side is drawn `STROKE_MM` thick); box: an outline
  `STROKE_MM` thick."""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

from .code128 import QUIET_MODULES as CODE128_QUIET_MODULES, encode_code128
from .layout import (
    MONO_BOLD, SANS, SANS_SEMIBOLD, LabelLayout, font, js_round, qr_matrix, text_width, wrap_text,
)
from .settings import PrintSettings
from .template import Element, LabelContent, LabelTemplate

# IBM Plex (Sans and Mono): capitals are 0.698 em; the ink of «Й» rises to 0.952 em, descenders reach 0.2 em.
CAP_HEIGHT_EM = 0.698
INK_TOP_EM = 0.96
INK_BOTTOM_EM = 0.21
SHRINK_FLOOR = 0.5
MIN_FONT_DOTS = 6
STROKE_MM = 0.3
MIN_MODULE_DOTS = 2
MIN_RULE_DOTS = 2
BAR_MODULE_MM = 0.25


def font_dots(font_mm: float, dots_per_mm: float) -> int:
    """The font size in dots whose capitals are `font_mm` high."""
    return max(MIN_FONT_DOTS, js_round(font_mm * dots_per_mm / CAP_HEIGHT_EM))


def line_metrics(size: int) -> tuple[int, int]:
    """(dots from a line's top to its baseline, dots from one line's top to the next)."""
    top = math.ceil(INK_TOP_EM * size)
    return top, top + math.ceil(INK_BOTTOM_EM * size)


def _face(element: Element) -> str:
    if element.mono:
        return MONO_BOLD  # the only monospace face shipped
    return SANS_SEMIBOLD if element.bold else SANS


def _lines_fit(lines: list[str], limit: int, width: int, face) -> bool:
    return len(lines) <= limit and all(text_width(line, face) <= width for line in lines)


def _set_text(text: str, element: Element, width: int, height: int, dots_per_mm: float, keep_spaces: bool = False):
    """(lines, size, overflow): the text broken into the box's lines at the size it gets."""
    name = _face(element)
    base = font_dots(element.font_mm, dots_per_mm)
    if keep_spaces:
        # One line exactly as given; shrink (down to the floor) until it is as wide as the box, never re-wrapped.
        size = base
        floor = max(MIN_FONT_DOTS, math.ceil(base * SHRINK_FLOOR))
        while size > floor and (text_width(text, font(name, size)) > width or height < line_metrics(size)[1]):
            size -= 1
        too_wide = text_width(text, font(name, size)) > width or height < line_metrics(size)[1]
        return [text], size, too_wide

    def capacity(size: int) -> int:
        return max(1, min(element.max_lines, height // line_metrics(size)[1]))

    def fits(size: int) -> bool:
        face = font(name, size)
        if height < line_metrics(size)[1]:
            return False
        # A word broken by letters does not count as fitting: shrink it first.
        if any(text_width(word, face) > width for word in text.split()):
            return False
        return _lines_fit(wrap_text(text, width, face, 10_000), capacity(size), width, face)

    size = base
    if element.fit == "shrink" and not fits(base):
        floor = max(MIN_FONT_DOTS, math.ceil(base * SHRINK_FLOOR))
        low, high = floor, base - 1  # the biggest size that fits, or the floor
        size = floor
        while low <= high:
            middle = (low + high) // 2
            if fits(middle):
                size, low = middle, middle + 1
            else:
                high = middle - 1
    face = font(name, size)
    lines = wrap_text(text, width, face, capacity(size))
    if element.field == "connector_line":
        # A short connector description may wrap or shrink, but a truncated word is not a connector.
        words, lines = text.split(), []
        while words and len(lines) < capacity(size):
            line = ""
            while words and text_width((line + " " + words[0]).strip(), face) <= width:
                line = (line + " " + words.pop(0)).strip()
            if not line:
                break
            lines.append(line)
        if words:
            last = lines.pop() if lines else ""
            while last and text_width(last + "…", face) > width:
                last = last.rsplit(" ", 1)[0] if " " in last else ""
            lines.append(last + "…")
        ends = text.split(" – ")
        if len(lines) > 1 and len(ends) == 2 and capacity(size) >= 2:
            paired = [ends[0] + " –", ends[1]]
            if all(text_width(line, face) <= width for line in paired):
                lines = paired
    pitch = line_metrics(size)[1]
    overflow = len(lines) * pitch > height or any(text_width(line, face) > width for line in lines)
    return lines, size, overflow


class _Canvas:
    def __init__(self, width: int, height: int, dots_per_mm: float):
        self.width, self.height, self.dots_per_mm = width, height, dots_per_mm
        self.image = Image.new("L", (width, height), 255)
        self.draw = ImageDraw.Draw(self.image)

    def box(self, element: Element) -> tuple[int, int, int, int]:
        """The element's box in dots, [x0, x1) × [y0, y1), cut to the label."""
        scale = self.dots_per_mm
        x0, y0 = min(self.width, js_round(element.x_mm * scale)), min(self.height, js_round(element.y_mm * scale))
        x1 = min(self.width, js_round((element.x_mm + element.w_mm) * scale))
        y1 = min(self.height, js_round((element.y_mm + element.h_mm) * scale))
        return x0, y0, x1, y1

    def fill(self, x0: int, y0: int, x1: int, y1: int) -> None:
        """Black over [x0, x1) × [y0, y1)."""
        if x1 > x0 and y1 > y0:
            self.draw.rectangle((x0, y0, x1 - 1, y1 - 1), fill=0)

    def paste_darker(self, piece: Image.Image, x0: int, y0: int) -> None:
        area = (x0, y0, x0 + piece.width, y0 + piece.height)
        self.image.paste(ImageChops.darker(self.image.crop(area), piece), area)


INVERT_PAD_MM = 0.5
CAPTION_SCALE = 0.64  # a caption's size to its value's (the approved 04.12.2026 mockup)
CAPTION_GAP_EM = 0.4  # the least air between a caption and its value, in the value's em


def _offset(align: str, room: int, used: int) -> int:
    if align == "center":
        return max(0, (room - used) // 2)
    if align == "right":
        return max(0, room - used)
    return 0


def _caption(element: Element, dots_per_mm: float) -> tuple[str, int, int]:
    """(caption, its size in dots, dots from the box's left to the value): the caption is regular and CAPTION_SCALE of
    the value's size; in a fixed column (`caption_mm`) it shrinks rather than touch the value."""
    caption = " ".join((element.caption or "").split())
    if not caption:
        return "", 0, 0
    base = font_dots(element.font_mm, dots_per_mm)
    size = font_dots(element.font_mm * CAPTION_SCALE, dots_per_mm)
    gap = max(2, js_round(CAPTION_GAP_EM * base))
    if not element.caption_mm:
        return caption, size, text_width(caption, font(SANS, size)) + gap
    shift = js_round(element.caption_mm * dots_per_mm)
    while size > MIN_FONT_DOTS and text_width(caption, font(SANS, size)) > shift - gap:
        size -= 1
    return caption, size, shift


def _draw_text(canvas: _Canvas, element: Element, text: str, texts: list[str], overflow: list[str], *, strict=False) -> None:
    x0, y0, x1, y1 = canvas.box(element)
    width, height = x1 - x0, y1 - y0
    if not text.strip() or width <= 0 or height <= 0:
        return
    # An inverted field keeps a margin of black around its text inside the box.
    pad = max(2, js_round(INVERT_PAD_MM * canvas.dots_per_mm)) if element.invert else 0
    caption, caption_size, shift = _caption(element, canvas.dots_per_mm)
    width -= 2 * pad + shift
    if width <= 0:
        return
    if element.mono and element.max_lines == 1 and "  " in text.rstrip():
        # A monospace table row: its padding IS the column alignment — never collapse or re-wrap it.
        lines, size, cut = _set_text(text.rstrip(), element, width, height, canvas.dots_per_mm, keep_spaces=True)
    else:
        lines, size, cut = _set_text(" ".join(text.split()), element, width, height, canvas.dots_per_mm)
    # The legacy ellipsis path reports geometry only. A GRN must also report lost characters.
    if strict and "".join("".join(lines).split()) != "".join(text.split()):
        cut = True
    if cut:
        overflow.append(element.id)
    face = font(_face(element), size)
    top, pitch = line_metrics(size)
    # Drawn on the element's own piece: whatever does not fit is cut at the box's edge.
    piece = Image.new("L", (width + 2 * pad + shift, height), 255)
    draw = ImageDraw.Draw(piece)
    if caption:
        # On the value's first baseline, at the box's left: the values of one column start at one x.
        draw.text((0, top), caption, font=font(SANS, caption_size), fill=0, anchor="ls")
        texts.append(caption)
    for index, line in enumerate(lines):
        if not line:
            continue
        used = text_width(line, face)
        x = shift + pad + _offset(element.align, width, used)
        if element.invert:   # the black box hugs the text: the full row height, `pad` either side
            draw.rectangle((x - pad, 0, x + used + pad - 1, height - 1), fill=0)
        draw.text((x, top + index * pitch), line, font=face, fill=255 if element.invert else 0, anchor="ls")
        texts.append(line)
    canvas.paste_darker(piece, x0, y0)


def _draw_qr(canvas: _Canvas, element: Element, code: str) -> tuple[int, int]:
    x0, y0, x1, y1 = canvas.box(element)
    matrix = qr_matrix(code)
    size = len(matrix)
    quiet = element.quiet_modules
    module = min(x1 - x0, y1 - y0) // (size + 2 * quiet)
    if module < MIN_MODULE_DOTS:
        raise ValueError(f"QR-код не помещается в элемент «{element.id}»: увеличьте его")
    side = module * (size + 2 * quiet)
    left = x0 + _offset(element.align, x1 - x0, side) + quiet * module
    upper = y0 + _offset("center", y1 - y0, side) + quiet * module
    for row, cells in enumerate(matrix):
        for column, dark in enumerate(cells):
            if dark:
                x, y = left + column * module, upper + row * module
                canvas.fill(x, y, x + module, y + module)
    return module, size


LOGO_FILE = Path(__file__).with_name("assets") / "fraxis-logo.png"


def _draw_logo(canvas: _Canvas, element: Element) -> None:
    """The Fraxis wordmark (vector trace rasterised once at high resolution), scaled to fit the box keeping its
    proportions and placed by `align`; black and white only, no dither (smoothed edges become a dot or not)."""
    x0, y0, x1, y1 = canvas.box(element)
    width, height = x1 - x0, y1 - y0
    if width < 8 or height < 3:
        return
    with Image.open(LOGO_FILE) as source:
        logo = source.convert("L")
    scale = min(width / logo.width, height / logo.height)
    size = (max(1, round(logo.width * scale)), max(1, round(logo.height * scale)))
    piece = Image.new("L", (width, height), 255)
    scaled = logo.resize(size, Image.LANCZOS).point(lambda value: 0 if value < 128 else 255)
    piece.paste(scaled, (_offset(element.align, width, size[0]), _offset("center", height, size[1])))
    canvas.paste_darker(piece, x0, y0)


def _draw_code128(canvas: _Canvas, element: Element, code: str) -> int | None:
    """Dots per module; None — set B cannot carry this ГРН, the box stays empty."""
    try:
        bars = encode_code128(code)
    except ValueError:
        return None
    x0, y0, x1, y1 = canvas.box(element)
    modules = sum(bars) + 2 * CODE128_QUIET_MODULES
    # A quarter-millimetre module (proven on the shop's scanners), narrower when the box is: the box is the most the
    # code may take, a short ГРН leaves it partly empty.
    module = min(js_round(BAR_MODULE_MM * canvas.dots_per_mm), (x1 - x0) // modules)
    if module < MIN_MODULE_DOTS:
        raise ValueError(f"Штрихкод не помещается в элемент «{element.id}»: расширьте его или выберите QR")
    x = x0 + _offset(element.align, x1 - x0, modules * module) + CODE128_QUIET_MODULES * module
    for index, bar in enumerate(bars):
        if index % 2 == 0:  # even — bars, odd — the spaces between them
            canvas.fill(x, y0, x + bar * module, y1)
        x += bar * module
    return module


# The round stamp, in units of a 100-unit square (the approved 04.12.2026 mockup's SVG): outer ring r 47.5 stroke 4,
# inner ring r 33 stroke 2, the ring text on r 36.3 centred at the top, the centre text 24 units on the baseline y 52,
# the line under it 10.5 units on y 68.
STAMP_SUPERSAMPLE = 8
STAMP_OUTER = (47.5, 4.0)
STAMP_INNER = (33.0, 2.0)
STAMP_RING_RADIUS = 36.3
STAMP_RING_EM = (9.6, 7.0)  # the ring text's size: as big as fits the arc, down to the second
STAMP_RING_ARC_DEG = 290  # the most of the circle the ring text may take (a gap stays at the bottom)
STAMP_RING_AIR = 1.2  # units kept clear between the ring text's ink and either ring
STAMP_CENTRE = (24.0, 52.0, 54.0)  # em, baseline y, the widest it may be
STAMP_SUB = (10.5, 68.0, 46.0)
STAMP_MIN_STROKE_DOTS = 2
STAMP_MIN_STEM_DOTS = 1.3
STEM_EM = 0.12  # IBM Plex Sans SemiBold's stem, in em
# The word printed instead of the stamp: bold, centred, the biggest that fits the box, capitals at most this high.
STAMP_WORD_MAX_MM = 2.4
STAMP_WORD_PAD_MM = 0.3


def _stamp_box(canvas: _Canvas, element: Element) -> tuple[int, int, int]:
    """(left, top, side) of the stamp's square in dots, centred in the element's box."""
    x0, y0, x1, y1 = canvas.box(element)
    side = min(x1 - x0, y1 - y0)
    return x0 + (x1 - x0 - side) // 2, y0 + (y1 - y0 - side) // 2, side


def _fitted(text: str, name: str, em: float, limit: float) -> ImageFont.FreeTypeFont:
    """The face of `name` at `em` (pixels), smaller until `text` is at most `limit` wide."""
    size = max(1, round(em))
    while size > 4 and text_width(text, font(name, size)) > limit:
        size -= 1
    return font(name, size)


def _stroke(units: float, unit: float) -> float:
    """A ring's stroke in supersampled pixels: as drawn, never under STAMP_MIN_STROKE_DOTS printer dots."""
    return max(units * unit, STAMP_MIN_STROKE_DOTS * STAMP_SUPERSAMPLE)


def _draw_ring_text(piece: Image.Image, text: str, unit: float, grow: int) -> None:
    """The text on a circle centred at the top of the stamp, reading clockwise, letters upright along it at their natural
    advance (never stretched to fill), its ink — thickened by `grow` pixels later — kept inside the band between the
    rings with at least a printer dot of air."""
    centre = piece.width / 2
    air = max(STAMP_RING_AIR * unit, grow + STAMP_SUPERSAMPLE)
    band_low = STAMP_INNER[0] * unit + _stroke(STAMP_INNER[1], unit) / 2 + air
    band_high = STAMP_OUTER[0] * unit - _stroke(STAMP_OUTER[1], unit) / 2 - air
    em, floor = STAMP_RING_EM
    size = round(em * unit)
    while True:
        face = font(SANS_SEMIBOLD, size)
        _left, top, _right, bottom = face.getbbox(text, anchor="ls")
        radius = min(STAMP_RING_RADIUS * unit, band_high + top)  # top < 0: the ink above the baseline
        radius = max(radius, band_low + max(0, bottom))
        length = face.getlength(text)
        if size <= round(floor * unit) or (
                length <= math.radians(STAMP_RING_ARC_DEG) * radius and radius - top <= band_high + 0.5):
            break
        size -= 1
    advance = 0.0
    for char in text:
        width = face.getlength(char)
        if char.strip():
            angle = (advance + width / 2 - length / 2) / radius  # radians clockwise from the top
            glyph = Image.new("L", (size * 3, size * 3), 255)
            ImageDraw.Draw(glyph).text((size * 1.5, size * 1.5), char, font=face, fill=0, anchor="ms")
            glyph = glyph.rotate(-math.degrees(angle), resample=Image.BICUBIC, center=(size * 1.5, size * 1.5),
                                 fillcolor=255)
            x = centre + radius * math.sin(angle) - size * 1.5
            y = centre - radius * math.cos(angle) - size * 1.5
            area = (round(x), round(y), round(x) + glyph.width, round(y) + glyph.height)
            piece.paste(ImageChops.darker(piece.crop(area), glyph), area)
        advance += width


def _draw_stamp(canvas: _Canvas, element: Element, content: LabelContent, texts: list[str]) -> None:
    """The round stamp, drawn big (STAMP_SUPERSAMPLE) and brought down to the printer's dots; rings at least
    STAMP_MIN_STROKE_DOTS thick so they never break up at 203 dpi."""
    left, top, side = _stamp_box(canvas, element)
    if side < 8:
        return
    big = side * STAMP_SUPERSAMPLE
    unit = big / 100
    piece = Image.new("L", (big, big), 255)
    draw = ImageDraw.Draw(piece)
    centre = big / 2
    for radius, stroke in (STAMP_OUTER, STAMP_INNER):
        width = _stroke(stroke, unit)
        outer = radius * unit + width / 2
        draw.ellipse((centre - outer, centre - outer, centre + outer, centre + outer), outline=0, width=round(width))
    # The ring text and the line under the centre are under a millimetre high: their strokes (~0.12 em) are thickened
    # to STAMP_MIN_STEM_DOTS on a layer of their own so a 203 dpi head still prints every letter whole.
    stem = STEM_EM * STAMP_RING_EM[0] * unit / STAMP_SUPERSAMPLE  # in printer dots
    grow = round(max(0.0, STAMP_MIN_STEM_DOTS - stem) / 2 * STAMP_SUPERSAMPLE)
    small_text = Image.new("L", (big, big), 255)
    ring = content.substitute(element.ring or "").strip()
    if ring:
        _draw_ring_text(small_text, ring, unit, grow)
        texts.append(ring)
    for text, (em, baseline, widest), layer in ((content.substitute(element.text or "").strip(), STAMP_CENTRE, piece),
                                                (content.substitute(element.sub or "").strip(), STAMP_SUB, small_text)):
        if text:
            face = _fitted(text, SANS_SEMIBOLD, em * unit, widest * unit)
            ImageDraw.Draw(layer).text((centre, baseline * unit), text, font=face, fill=0, anchor="ms")
            texts.append(text)
    if grow:
        small_text = small_text.filter(ImageFilter.MinFilter(2 * grow + 1))
    piece = ImageChops.darker(piece, small_text)
    small = piece.resize((side, side), Image.BOX)
    canvas.paste_darker(small.point(lambda value: 0 if value < 128 else 255), left, top)


def _draw_stamp_word(canvas: _Canvas, element: Element, word: str, texts: list[str]) -> None:
    """Instead of the stamp, the word («КАРАНТИН», «НЕ ГОДЕН») bold and centred in the stamp's box, wrapped at its spaces
    and as big as fits (capitals up to STAMP_WORD_MAX_MM)."""
    left, top, side = _stamp_box(canvas, element)
    pad = js_round(STAMP_WORD_PAD_MM * canvas.dots_per_mm)
    room = side - 2 * pad
    words = word.split()
    if room <= 0 or not words:
        return
    size = font_dots(STAMP_WORD_MAX_MM, canvas.dots_per_mm)
    while True:
        face = font(SANS_SEMIBOLD, size)
        lines = wrap_text(" ".join(words), room, face, 10)
        pitch = line_metrics(size)[1]
        whole = all(text_width(w, face) <= room for w in words)
        if size <= MIN_FONT_DOTS or (whole and len(lines) * pitch <= room):
            break
        size -= 1
    ascent = math.ceil(CAP_HEIGHT_EM * size)
    gap = pitch - ascent
    block = len(lines) * ascent + (len(lines) - 1) * gap
    y = top + (side - block) // 2 + ascent
    for line in lines:
        x = left + (side - text_width(line, face)) // 2
        canvas.draw.text((x, y), line, font=face, fill=0, anchor="ls")
        texts.append(line)
        y += pitch


def _draw_rule(canvas: _Canvas, element: Element) -> None:
    x0, y0, x1, y1 = canvas.box(element)
    stroke = max(1, js_round(STROKE_MM * canvas.dots_per_mm))
    if element.kind == "line":
        if x1 > x0 and y1 > y0:
            # Both sides given: a hairline rule as drawn (owner 18.11: thin rules), never thinner than 2 dots.
            stroke = MIN_RULE_DOTS
        canvas.fill(x0, y0, max(x1, x0 + stroke), max(y1, y0 + stroke))
        return
    for left, top, right, bottom in (
        (x0, y0, x1, y0 + stroke), (x0, y1 - stroke, x1, y1), (x0, y0, x0 + stroke, y1), (x1 - stroke, y0, x1, y1),
    ):
        canvas.fill(max(left, x0), max(top, y0), min(right, x1), min(bottom, y1))


def render(template: LabelTemplate, content: LabelContent, settings: PrintSettings) -> LabelLayout:
    """The label in printer dots, at the settings' size and dpi. ValueError — a code does not fit its element.
    A hidden element (the designer's «глаз») is neither drawn nor checked."""
    if any(element.hidden for element in template.elements):
        template = template.model_copy(update={"elements": [element for element in template.elements if not element.hidden]})
    if content.category:
        from .template import check_template
        from .template import format_key
        check_template(template, content.kind, format_key(settings.width_mm, settings.height_mm))
        # Owner 01.12: a ГРН template needs at least one code that carries the full ГРН (QR or Code128); every other
        # field is the user's choice. Whether a code fits is decided below, where it is drawn.
        if not any(element.kind in ("qr", "code128") for element in template.elements):
            raise ValueError("Этикетка ГРН требует хотя бы один код с полным номером: добавьте QR или Code128")
        for code in (element for element in template.elements if element.kind in ("qr", "code128")):
            for other in template.elements:
                if code is other:
                    continue
                if (code.x_mm < other.x_mm + other.w_mm and other.x_mm < code.x_mm + code.w_mm
                        and code.y_mm < other.y_mm + other.h_mm and other.y_mm < code.y_mm + code.h_mm):
                    raise ValueError(f"Элемент «{other.id}» перекрывает код или свободное поле «{code.id}»")
    dots_per_mm = settings.dpi / 25.4
    canvas = _Canvas(js_round(settings.width_mm * dots_per_mm), js_round(settings.height_mm * dots_per_mm), dots_per_mm)
    texts: list[str] = []
    overflow: list[str] = []
    skipped: list[str] = []
    qr_module_dots = qr_modules = bar_module_dots = None
    for element in template.elements:
        if content.category and element.kind in ("field", "text"):
            # New GRN designs never make required content unreadably small to fit a box.
            element = element.model_copy(update={"fit": "ellipsis"})
        if element.kind == "field":
            _draw_text(canvas, element, content.value(element.field or ""), texts, overflow, strict=bool(content.category))
        elif element.kind == "text":
            _draw_text(canvas, element, content.substitute(element.text or ""), texts, overflow, strict=bool(content.category))
        elif element.kind == "qr":
            module, size = _draw_qr(canvas, element, content.code)
            if qr_module_dots is None:
                qr_module_dots, qr_modules = module, size
        elif element.kind == "code128":
            try:
                module = _draw_code128(canvas, element, content.code)
            except ValueError:
                if not content.category:
                    raise
                module = None  # a category label prints without a bar that does not fit; the caller warns
            if module is None:
                skipped.append(element.id)
            elif bar_module_dots is None:
                bar_module_dots = module
        elif element.kind == "logo":
            _draw_logo(canvas, element)
        elif element.kind == "stamp":
            if content.stamp.word:
                _draw_stamp_word(canvas, element, content.stamp.word, texts)
            elif content.stamp.show:
                _draw_stamp(canvas, element, content, texts)
        elif not element.field or content.value(element.field):
            # A rule or box bound to a field is drawn only when the field has a value (an empty grid has no rules).
            _draw_rule(canvas, element)
    if content.category and overflow:
        raise ValueError("Данные ГРН не помещаются: " + ", ".join(overflow)
                         + ". Увеличьте элементы или выберите этикетку 100×50 мм")
    if content.category and qr_module_dots is None and bar_module_dots is None:
        raise ValueError("Штрихкод не помещается по ширине — уберите его или оставьте только QR")
    # Threshold in the middle: the label is black and white, the smoothed edges of letters become a dot or not.
    image = canvas.image.point(lambda value: 0 if value < 128 else 255).convert("1", dither=Image.Dither.NONE)
    return LabelLayout(
        image=image, width=canvas.width, height=canvas.height, qr_module_dots=qr_module_dots, qr_modules=qr_modules,
        bar_module_dots=bar_module_dots, texts=tuple(texts), overflow=tuple(overflow), skipped=tuple(skipped),
    )
