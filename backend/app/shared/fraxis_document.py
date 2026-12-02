"""Фирменный лист Fraxis для документов, которые сервер отдаёт готовым PDF (владелец 01.12.2026: «дизайн как на PL / DN»).

Вид повторяет печать PL / DN (`frontend/src/fraxisDocument.ts`, общий для `shippingPrint.ts`): A4 книжный, слева логотип и
реквизиты, справа вид документа (по-русски и мелко по-английски) и крупный номер, под шапкой чёрная линия 1,5 pt; разделы —
мелкие заглавные подписи; данные — сетка «подпись — значение» с серыми клетками подписей; таблицы с серой шапкой и
полосами; подписи «кто — ФИО / подпись / дата»; внизу строка формы и «Стр. N из M». Только чёрный и серые — лист
печатается на любом принтере. Шрифт — DejaVu Sans из `app/assets/fonts` (в контейнере нет Segoe UI; кириллица целиком).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

from fpdf import FPDF
from fpdf.fonts import FontFace

ASSETS = Path(__file__).resolve().parents[1] / "assets"
FONTS = ASSETS / "fonts"
LOGO = ASSETS / "fraxis-logo.png"
FONT = "Fraxis"

# Реквизиты отправителя — те же строки, что в шапке PL / DN (`REQUISITES` во фронтенде).
REQUISITES = (
    "ИНН 5040191181 / КПП 504001001 · ОГРН 1245000065100",
    "140188, М.О., г. Жуковский, ул. Молодежная, д. 29",
    "+7 (495) 085-14-79 доб. 1 · +7 (910) 084-54-25",
    "order@fraxis.ru · fraxis.ru",
)
COMPANY = "ООО «ЗЭП «ФРАКСИС»"

INK = (17, 17, 17)
MUTED = (68, 68, 68)
SOFT = (85, 85, 85)
FAINT = (119, 119, 119)
RULE = (154, 154, 154)
LABEL_FILL = (241, 241, 241)
HEAD_FILL = (230, 230, 230)
STRIPE_FILL = (250, 250, 250)

PAGE_MARGIN = 11.0
GRID = (22.35, 27.65, 22.35, 27.65)
GRID_PADDING = 1.4   # поле текста в клетке сетки слева и справа, мм  # доли столбцов «подпись — значение — подпись — значение» у `fields` и `pairs`
BOTTOM_MARGIN = 16.0
LOGO_WIDTH = 46.0


class FraxisPdf(FPDF):
    """A4 лист Fraxis: шапка `top`, разделы `section`, сетка `fields`, таблица `rows`, текст `paragraph`, подписи `signs`."""

    def __init__(self, *, form: str, created: datetime | None = None) -> None:
        super().__init__(format="A4", unit="mm")
        self.form = form
        self.set_margins(PAGE_MARGIN, PAGE_MARGIN, PAGE_MARGIN)
        self.set_auto_page_break(True, margin=BOTTOM_MARGIN)
        self.add_font(FONT, fname=str(FONTS / "DejaVuSans.ttf"))
        self.add_font(FONT, "B", fname=str(FONTS / "DejaVuSans-Bold.ttf"))
        self.set_font(FONT, size=9)
        self.c_margin = 1.6
        if created is not None:
            # Один и тот же документ — те же байты: дата создания PDF — дата самого документа, а не минута печати.
            self.set_creation_date(created)
        self.set_creator("Fraxis ERP")
        self.set_producer("Fraxis ERP")
        self.add_page()

    @property
    def content_width(self) -> float:
        return self.w - self.l_margin - self.r_margin

    def footer(self) -> None:
        self.set_y(-11)
        self.set_font(FONT, size=7)
        self.set_text_color(*FAINT)
        # Пустая строка формы — внизу только «Стр. N из M» (паспорт, владелец 01.12.2026).
        self.cell(self.content_width / 2, 4, self.form, align="L")
        self.set_text_color(*SOFT)
        self.cell(self.content_width / 2, 4, f"Стр. {self.page_no()} из {{nb}}", align="R")

    # --- шапка -----------------------------------------------------------------------------------------------------

    def top(self, kind: str, kind_en: str, number: str, meta: Sequence[str] = (), *, aside_width: float = 0.0) -> float:
        """Логотип и реквизиты слева, вид документа и номер справа (правее — `aside_width` мм под QR); линия под шапкой.
        Возвращает y верха шапки, чтобы рядом положить QR."""
        top = self.get_y()
        self.image(str(LOGO), x=self.l_margin, y=top, w=LOGO_WIDTH)
        logo_height = LOGO_WIDTH * 376 / 1542
        self.set_xy(self.l_margin, top + logo_height + 2)
        self.set_font(FONT, size=6.8)
        self.set_text_color(*MUTED)
        for line in REQUISITES:
            self.cell(90, 3.1, line, new_x="LMARGIN", new_y="NEXT")
        left_bottom = self.get_y()
        right = self.w - self.r_margin - (aside_width + 4 if aside_width else 0)
        width = right - (self.l_margin + 92)
        self.set_xy(self.l_margin + 92, top)
        self.set_font(FONT, "B", 10.5)
        self.set_text_color(*INK)
        self.cell(width, 5, kind, align="R", new_x="LEFT", new_y="NEXT")
        self.set_font(FONT, size=7)
        self.set_text_color(*SOFT)
        self.cell(width, 3.5, kind_en.upper(), align="R", new_x="LEFT", new_y="NEXT")
        self.set_text_color(*INK)
        size = 19.0
        self.set_font(FONT, "B", size)
        while size > 11 and self.get_string_width(number) > width:
            size -= 1
            self.set_font(FONT, "B", size)
        self.cell(width, size * 0.42, number, align="R", new_x="LEFT", new_y="NEXT")
        self.set_font(FONT, size=8.5)
        for line in meta:
            self.cell(width, 4.4, line, align="R", new_x="LEFT", new_y="NEXT")
        bottom = max(left_bottom, self.get_y(), top + (aside_width + 4 if aside_width else 0)) + 1.5
        self.set_draw_color(*INK)
        self.set_line_width(0.53)
        self.line(self.l_margin, bottom, self.w - self.r_margin, bottom)
        self.set_xy(self.l_margin, bottom + 1)
        return top

    # --- разделы и блоки -------------------------------------------------------------------------------------------

    def section(self, title: str, *, keep: float = 18.0) -> None:
        """Подпись раздела мелкими заглавными; `keep` мм — сколько должно поместиться под ней, иначе с нового листа."""
        if self.get_y() + 6 + keep > self.h - self.b_margin:
            self.add_page()
        self.ln(1.8)
        self.set_font(FONT, "B", 8.4)
        self.set_text_color(51, 51, 51)
        self.set_char_spacing(0.35)
        self.cell(0, 4.4, title.upper(), new_x="LMARGIN", new_y="NEXT")
        self.set_char_spacing(0)
        self.ln(0.4)

    def paragraph(self, text: str, *, size: float = 9.0, bold: bool = False, markdown: bool = False) -> None:
        """Абзац; `markdown` — «**жирное начало.** текст» (подпункты с жирным заголовком)."""
        self.set_font(FONT, "B" if bold else "", size)
        self.set_text_color(*INK)
        self.multi_cell(0, size * 0.44, text, align="L", new_x="LMARGIN", new_y="NEXT", markdown=markdown)
        self.ln(0.4)

    def note(self, text: str, *, size: float = 9.0) -> None:
        self.set_font(FONT, size=size)
        self.set_text_color(*MUTED)
        self.multi_cell(0, size * 0.44, text, align="L", new_x="LMARGIN", new_y="NEXT")
        self.set_text_color(*INK)
        self.ln(0.4)

    def _table_style(self) -> None:
        self.set_draw_color(*RULE)
        self.set_line_width(0.21)
        self.set_text_color(*INK)

    def fields(self, rows: Sequence[Sequence[tuple[str, str]]], *, bold: bool = True) -> None:
        """Сетка «подпись — значение»: строка из двух пар или одной пары на всю ширину (как `.fields` PL / DN);
        `bold=False` — значения обычным шрифтом (поясняющий текст)."""
        self._table_style()
        self.set_font(FONT, "B" if bold else "", 9)
        label = FontFace(emphasis="", size_pt=9, color=MUTED, fill_color=LABEL_FILL)
        value = FontFace(emphasis="BOLD" if bold else "", size_pt=9, color=INK)
        with self.table(col_widths=GRID, first_row_as_headings=False, line_height=3.9,
                        padding=(0.6, 1.4), text_align="LEFT", v_align="MIDDLE") as table:
            for pairs in rows:
                row = table.row()
                if len(pairs) == 1:
                    caption, text = pairs[0]
                    row.cell(caption, style=label)
                    row.cell(text or " ", style=value, colspan=3)
                    continue
                for caption, text in pairs:
                    row.cell(caption, style=label)
                    row.cell(text or " ", style=value)

    def grid_fits(self, text: str, *, size: float = 8.5) -> bool:
        """Помещается ли значение в одну строку клетки значения `grid` обычным шрифтом."""
        self.set_font(FONT, size=size)
        return self.get_string_width(text) <= self.content_width * GRID[1] / sum(GRID) - 2 * GRID_PADDING - 0.1

    def grid(self, rows: Sequence[Sequence[tuple[str, str, bool]] | str], *, size: float = 8.5,
             smallest: float = 7.0) -> None:
        """Ровная сетка «подпись — значение — подпись — значение» (владелец 01.12.2026: «чтобы ровно было»): каждая
        строка в одну строчку — текст, не влезающий в клетку, набирается мельче (до `smallest` pt), а не переносится;
        строка из одной пары — значение на три столбца; строка-текст — заголовок группы на всю ширину (серая).
        Пара — (подпись, значение, жирное ли значение)."""
        self._table_style()
        total = sum(GRID)
        widths = [self.content_width * part / total - 2 * GRID_PADDING - 0.1 for part in GRID]

        def fitted(text: str, width: float, style: str) -> float:
            current = size
            self.set_font(FONT, style, current)
            while current > smallest and self.get_string_width(text) > width:
                current = round(current - 0.1, 1)
                self.set_font(FONT, style, current)
            return current

        self.set_font(FONT, size=size)
        with self.table(col_widths=GRID, first_row_as_headings=False, line_height=3.9, padding=(0.6, GRID_PADDING),
                        text_align="LEFT", v_align="MIDDLE") as table:
            for pairs in rows:
                row = table.row()
                if isinstance(pairs, str):
                    row.cell(pairs, colspan=4, style=FontFace(emphasis="BOLD", size_pt=size, color=INK, fill_color=HEAD_FILL))
                    continue
                spans = [1] if len(pairs) == 2 else [3]
                for index, (caption, text, bold) in enumerate(pairs):
                    label_width = widths[2 * index]
                    value_width = widths[2 * index + 1] if len(pairs) == 2 else sum(widths[1:]) + 4 * GRID_PADDING
                    row.cell(caption or " ", style=FontFace(emphasis="", size_pt=fitted(caption, label_width, ""),
                                                            color=MUTED, fill_color=LABEL_FILL))
                    style = "B" if bold else ""
                    row.cell(text or " ", colspan=spans[0] if len(pairs) == 1 else 1, style=FontFace(
                        emphasis="BOLD" if bold else "", size_pt=fitted(text, value_width, style), color=INK))

    def verdicts(self, rows: Sequence[tuple[str, str, Sequence[tuple[str, bool]]]]) -> None:
        """Строки «подпись — значение — варианты с флажками» (☑ Годно ☐ Не годно) в столбцах сетки `fields`: значение —
        во втором и третьем столбцах, варианты — в четвёртом; флажки рисуются линиями (в шрифте их может не быть)."""
        self._table_style()
        total = sum(GRID)
        label_w = self.content_width * GRID[0] / total
        value_w = self.content_width * (GRID[1] + GRID[2]) / total
        options_w = self.content_width - label_w - value_w
        pad_x, pad_y, line = self.c_margin, 0.6, 3.9  # как у `fields`
        for label, value, options in rows:
            self.set_font(FONT, "B", 9)
            lines = self.multi_cell(value_w, line, value, align="L", dry_run=True, output="LINES")
            height = max(1, len(lines)) * line + 2 * pad_y
            if self.get_y() + height > self.h - self.b_margin:
                self.add_page()
            x, y = self.l_margin, self.get_y()
            self.set_fill_color(*LABEL_FILL)
            self.rect(x, y, label_w, height, style="DF")
            self.set_fill_color(255, 255, 255)
            self.rect(x + label_w, y, value_w, height)
            self.rect(x + label_w + value_w, y, options_w, height)
            self.set_font(FONT, size=9)
            self.set_text_color(*MUTED)
            self.set_xy(x, y)
            self.cell(label_w, height, label)
            self.set_text_color(*INK)
            self.set_font(FONT, "B", 9)
            self.set_xy(x + label_w, y + pad_y)
            self.multi_cell(value_w, line, value, align="L")
            box, cursor = 3.0, x + label_w + value_w + pad_x + 0.6
            middle = y + height / 2
            for caption, checked in options:
                self.set_draw_color(*INK)
                self.set_line_width(0.25)
                self.rect(cursor, middle - box / 2, box, box)
                if checked:
                    self.set_line_width(0.45)
                    self.polyline([(cursor + 0.55, middle + 0.05), (cursor + 1.25, middle + 0.85),
                                   (cursor + 2.5, middle - 1.0)])
                self.set_font(FONT, "B" if checked else "", 9)
                self.set_text_color(*(INK if checked else MUTED))
                self.text(cursor + box + 1.4, middle + 1.05, caption)
                cursor += box + 1.4 + self.get_string_width(caption) + 5.0
            self._table_style()
            self.set_xy(self.l_margin, y + height)

    def rows(self, headings: Sequence[str], body: Sequence[Sequence[str]], widths: Sequence[float],
             *, align: Sequence[str] | None = None) -> None:
        """Плотная таблица с серой шапкой (повторяется на новом листе) и полосами через строку."""
        self._table_style()
        self.set_font(FONT, size=9)
        heading = FontFace(emphasis="BOLD", size_pt=9, color=INK, fill_color=HEAD_FILL)
        aligns = tuple(align or ("LEFT",) * len(widths))
        with self.table(col_widths=tuple(widths), headings_style=heading, line_height=3.9, padding=(0.6, 1.4),
                        text_align=aligns, cell_fill_color=STRIPE_FILL, cell_fill_mode="EVEN_ROWS",
                        v_align="TOP") as table:
            table.row(list(headings))
            for values in body:
                row = table.row()
                for text in values:
                    row.cell(text or " ")

    def signs(self, blocks: Sequence[tuple[str, Sequence[tuple[str, str]]]], *, first: float = 0.0,
              step: float = 7.0) -> None:
        """Подписи «кто — строки»; `first` мм слева оставлены (под штамп). Каждая строка — подпись и линия под руку."""
        top = self.get_y()
        left = self.l_margin + first
        gap = 6.0
        width = (self.w - self.r_margin - left - gap * (len(blocks) - 1)) / len(blocks)
        bottom = top
        for index, (who, lines) in enumerate(blocks):
            x = left + index * (width + gap)
            self.set_xy(x, top)
            self.set_font(FONT, "B", 8.4)
            self.set_text_color(51, 51, 51)
            self.set_char_spacing(0.25)
            self.cell(width, 4, who.upper())
            self.set_char_spacing(0)
            y = top + 4.6
            for caption, text in lines:
                self.set_xy(x, y)
                self.set_font(FONT, size=9)
                self.set_text_color(*SOFT)
                self.cell(23, 5, caption)
                self.set_font(FONT, "B", 9)
                self.set_text_color(*INK)
                self.cell(width - 23, 5, text)
                self.set_draw_color(*INK)
                self.set_line_width(0.21)
                self.line(x + 23, y + 5, x + width, y + 5)
                y += step
            bottom = max(bottom, y)
        self.set_xy(self.l_margin, bottom + 1)

    def blanks(self, captions: Sequence[str]) -> None:
        """Строка подписи по форме ГОСТ: линии под руку с мелкими подписями под ними («личная подпись» и т. п.)."""
        gap = 5.0
        width = (self.content_width - gap * (len(captions) - 1)) / len(captions)
        y = self.get_y() + 6
        self.set_draw_color(*INK)
        self.set_line_width(0.21)
        self.set_font(FONT, size=7.4)
        self.set_text_color(*SOFT)
        for index, caption in enumerate(captions):
            x = self.l_margin + index * (width + gap)
            self.line(x, y, x + width, y)
            self.text(x + (width - self.get_string_width(caption)) / 2, y + 3, caption)
        self.set_text_color(*INK)
        self.set_y(y + 4.5)

    def ruled(self, count: int) -> None:
        """Пустые строки под записи от руки (раздел «Особые отметки» бумажного паспорта)."""
        self.set_draw_color(*RULE)
        self.set_line_width(0.21)
        for _ in range(count):
            y = self.get_y() + 6
            self.line(self.l_margin, y, self.w - self.r_margin, y)
            self.set_y(y + 1)


def png_qr(data: str, *, scale: int = 8) -> bytes:
    """QR-код ссылки как PNG (segno, как у этикеток); ECC M, тихая зона 2 модуля — читается с бумаги телефоном."""
    from io import BytesIO

    import segno

    out = BytesIO()
    segno.make(data, error="m", micro=False).save(out, kind="png", scale=scale, border=2)
    return out.getvalue()
