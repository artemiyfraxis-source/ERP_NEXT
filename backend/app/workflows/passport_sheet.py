"""Общий лист паспорта изделия (ПС) по ГОСТ Р 2.610-2019 в фирменном виде Fraxis (владелец 03.12.2026: «всё, что
сделали, должно получить номер и типа паспорт»).

Здесь — то, что одинаково у паспорта коаксиальной сборки (`coax_passport_pdf.py`, КСВН и графики) и у паспорта любого
другого изделия, принятого ОТК (жгут, провод, сборка без замера КСВН; `item_passport_pdf` ниже): шапка «Паспорт» с
номером «ПС.<заводской № без FRX.>» и QR электронного паспорта, раздел 1 «Основные сведения», сетка раздела 2, раздел 3
«Свидетельство о приёмке» с таблицей чек-листа ОТК («Проверка — Норма / критерий — Результат — Средство контроля»),
разделы 4 (ресурсы и гарантии, 4.1–4.6) и 5 (утилизация), штамп ОТК и подписи. Текст разделов 3 и 4 у коаксиальной
сборки — редакция владельца 02.12.2026 слово в слово; у прочих изделий тот же текст говорит «изделие» вместо «сборка».
Рисует только то, что дал JSON паспорта: чего нет — того на листе нет.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, datetime, time
from io import BytesIO
import re
from typing import Any

from app.modules.production.traceability import otk_accepted_status
from app.shared.clock import SHOP_TZ
from app.shared.fraxis_document import COMPANY, FONT, HEAD_FILL, INK, LABEL_FILL, MUTED, RULE, SOFT, FraxisPdf, png_qr

DASH = "—"
NBSP = " "
BLANK = "____________"
STAMP_COLOR = (20, 50, 140)
SIGNS_HEIGHT = 25.0   # отступ, заголовок и три строки подписей
SECTION_HEAD = 6.6    # отступ и подпись раздела, мм
VERDICT_OPTIONS = ("Годно", "Не годно")

# Раздел 4 — редакция владельца 02.12.2026: подпункты с жирным заголовком; {designation} — обозначение сборки.
RESOURCES = (
    ("4.1 Гарантии изготовителя.",
     "{company} изготавливает кабельную сборку {designation} по чертежу и техническим характеристикам заказчика и отвечает "
     "за качество её изготовления."),
    ("4.2 Применение в аппаратуре заказчика.",
     "Если изготовителю неизвестны назначение аппаратуры заказчика или фактические режимы работы сборки в её составе, "
     "пригодность сборки для такого применения оценивает заказчик. В этом случае паспорт подтверждает характеристики "
     "сборки, проверенные при приёмке, и не устанавливает отдельной гарантии её работы в составе конкретной аппаратуры. "
     "Обязательства изготовителя по договору и закону сохраняются."),
    ("4.3 Ресурс и сроки.",
     "Ресурс сборки, в том числе допустимое число циклов сочленения соединителей, указывается в объёме, установленном "
     "чертежом или техническими характеристиками заказчика. Срок службы, срок хранения и гарантийный срок определяются "
     "договором поставки и указанной в нём технической документацией. Гарантийный срок исчисляется со дня приёмки ОТК, "
     "если это прямо предусмотрено договором. В ином случае он исчисляется с момента передачи сборки заказчику, если "
     "договором не установлена другая дата."),
    ("4.4 Повреждения и нарушения условий обращения.",
     "Гарантия не распространяется на недостаток, если изготовитель докажет, что он возник после передачи сборки "
     "заказчику вследствие нарушения установленных правил обращения с изделием либо действий третьих лиц. К таким случаям "
     "относятся повреждение соединителя, излом кабеля, изгиб с радиусом меньше допустимого по чертежу, вскрытие или "
     "переделка сборки, если установлена связь между таким воздействием и заявленным недостатком."),
    ("4.5 Транспортирование и хранение.",
     "Сборку транспортируют в закрытом транспорте, в упаковке, защищающей кабель и соединители от влаги и механических "
     "повреждений. Сборку хранят в упаковке изготовителя с соблюдением условий, указанных в документации заказа. Общие "
     "требования к сохранению продукции, включая упаковку, хранение и транспортирование, приведены в п. 8.5.4 "
     "ГОСТ Р ИСО 9001-2015."),
    ("4.6 Рекламации.",
     "Рекламацию направляют изготовителю в порядке, установленном договором поставки. В рекламации указывают обозначение "
     "сборки, заводской номер, номер заказа и описание выявленного несоответствия. При отклонении технического параметра "
     "указывают пункт чертежа или ТХ, требуемое значение и, при наличии, результат измерения."),
)

# Тот же раздел 4 для любого изделия (жгут, провод, сборка): «изделие» вместо «сборка», смысл и пункты те же.
ITEM_RESOURCES = (
    ("4.1 Гарантии изготовителя.",
     "{company} изготавливает изделие {designation} по чертежу и техническим характеристикам заказчика и отвечает за "
     "качество его изготовления."),
    ("4.2 Применение в аппаратуре заказчика.",
     "Если изготовителю неизвестны назначение аппаратуры заказчика или фактические режимы работы изделия в её составе, "
     "пригодность изделия для такого применения оценивает заказчик. В этом случае паспорт подтверждает характеристики "
     "изделия, проверенные при приёмке, и не устанавливает отдельной гарантии его работы в составе конкретной "
     "аппаратуры. Обязательства изготовителя по договору и закону сохраняются."),
    ("4.3 Ресурс и сроки.",
     "Ресурс изделия, в том числе допустимое число циклов сочленения соединителей, указывается в объёме, установленном "
     "чертежом или техническими характеристиками заказчика. Срок службы, срок хранения и гарантийный срок определяются "
     "договором поставки и указанной в нём технической документацией. Гарантийный срок исчисляется со дня приёмки ОТК, "
     "если это прямо предусмотрено договором. В ином случае он исчисляется с момента передачи изделия заказчику, если "
     "договором не установлена другая дата."),
    ("4.4 Повреждения и нарушения условий обращения.",
     "Гарантия не распространяется на недостаток, если изготовитель докажет, что он возник после передачи изделия "
     "заказчику вследствие нарушения установленных правил обращения с изделием либо действий третьих лиц. К таким случаям "
     "относятся повреждение соединителя, излом провода или кабеля, изгиб с радиусом меньше допустимого по чертежу, "
     "вскрытие или переделка изделия, если установлена связь между таким воздействием и заявленным недостатком."),
    ("4.5 Транспортирование и хранение.",
     "Изделие транспортируют в закрытом транспорте, в упаковке, защищающей провода и соединители от влаги и механических "
     "повреждений. Изделие хранят в упаковке изготовителя с соблюдением условий, указанных в документации заказа. Общие "
     "требования к сохранению продукции, включая упаковку, хранение и транспортирование, приведены в п. 8.5.4 "
     "ГОСТ Р ИСО 9001-2015."),
    ("4.6 Рекламации.",
     "Рекламацию направляют изготовителю в порядке, установленном договором поставки. В рекламации указывают обозначение "
     "изделия, заводской номер, номер заказа и описание выявленного несоответствия. При отклонении технического "
     "параметра указывают пункт чертежа или ТХ, требуемое значение и, при наличии, результат измерения."),
)
RESOURCES_TITLE = "4 Ресурсы, сроки службы и хранения, гарантии изготовителя"
DISPOSAL_TITLE = "5 Сведения об утилизации"
# Раздел 5 — ГОСТ Р 2.610-2019, 7.23: меры безопасности и способ утилизации.
DISPOSAL = ("Специальных мер безопасности не требуется. Изделие, непригодное для эксплуатации, утилизируют как лом цветных "
            "металлов и полимерных материалов (пункт сбора отработавшего электротехнического оборудования или вторичного "
            "сырья) в порядке, установленном у потребителя.")

# Раздел 3 любого изделия — редакция владельца 02.12.2026 для сборки, «изделие» вместо «сборка».
ITEM_ACCEPTANCE_TEXT = (
    "{company} изготовило изделие {name}, обозначение {designation}, заводской номер {factory}, по чертежу и техническим "
    "характеристикам заказчика. Изготовитель отвечает за качество изготовления изделия. {result} Управление производством "
    "и выпуск продукции осуществляются в соответствии с пп. 8.5.1 и 8.6 ГОСТ Р ИСО 9001-2015 и IPC/WHMA-A-620E, класс 3. "
    "Пригодность изделия для работы в конкретной аппаратуре при условиях эксплуатации, неизвестных изготовителю, "
    "настоящим паспортом не подтверждается."
)
ITEM_ACCEPTED_RESULT = ("По результатам приёмки ОТК подтверждает соответствие изделия требованиям чертежа и "
                        "согласованным техническим характеристикам.")
# Допуск «использовать как есть» (QUALITY-05, 08.12.2026): в СТО ФРАК-001/002/003 формулировки для паспорта нет —
# по решению координатора «Допущено с отклонением по решению … от …; отклонение: …», затем № решения о несоответствии
# и основание; соответствие в части отклонения не подтверждается («не соответствует» про допущенное не пишется).
CONCESSION_RESULT = ("Допущено с отклонением по решению {who} от {when}; отклонение: {defect}. Решение о несоответствии "
                     "№ {number} — «использовать как есть», основание: {act}. Соответствие требованиям чертежа в части "
                     "отклонения не подтверждается.")
# Ячейка «Результат» таблицы проверок словами вместо флажков «Годно / Не годно».
RESULT_WORDS = {"na": "не оценивается", "concession": "допущено с отклонением"}
ITEM_PENDING_RESULT = "Приёмка ОТК не завершена — документ паспортом не является."


# --- значения ------------------------------------------------------------------------------------------------------


def day(value: Any) -> str:
    """ISO-дата или дата-время → «22.09.2026»; нет — пусто."""
    if not value:
        return ""
    text = str(value)
    try:
        parsed = datetime.fromisoformat(text) if "T" in text else datetime.combine(date.fromisoformat(text[:10]), time())
    except ValueError:
        return ""
    return f"{parsed:%d.%m.%Y}"


def document_designation(factory_number: str) -> str:
    """Номер паспорта — свой у каждого изделия (владелец 01.12.2026): «ПС.» + заводской номер без «FRX.»:
    «FRX.831К.КБ2.1» → «ПС.831К.КБ2.1». Заводского номера нет — «ПС»."""
    number = factory_number.strip()
    number = number[4:] if number.upper().startswith("FRX.") else number
    return f"ПС.{number}" if number else "ПС"


def product_designation(factory_number: str) -> str:
    return re.sub(r"\.\d+$", "", factory_number.strip())


def resources_texts(designation: str, resources: Sequence[tuple[str, str]] = RESOURCES) -> tuple[str, ...]:
    """Подпункты раздела 4 абзацами «**4.n Заголовок.** текст» (жирное начало — `paragraph(markdown=True)`)."""
    return tuple(f"**{title}** " + body.format(company=COMPANY, designation=designation or DASH) for title, body in resources)


def short_name(name: str) -> str:
    """«Касаточкин Василий» → «Касаточкин В.», «Иванов Иван Петрович» → «Иванов И. П.»; уже с инициалами — как есть."""
    words = " ".join(str(name or "").split()).split(" ")
    if len(words) < 2 or any(word.endswith(".") for word in words[1:]):
        return " ".join(words).strip()
    return words[0] + " " + " ".join(f"{word[0]}." for word in words[1:] if word)


def approval_of(passport: Mapping[str, Any]) -> tuple[str, str]:
    """(ФИО начальника ОТК, дата приёмки) — вход генератора `approval` {head, date}; нет — («», «»): пустые строки."""
    approval = passport.get("approval") if isinstance(passport.get("approval"), Mapping) else {}
    return str(approval.get("head") or "").strip(), day(approval.get("date"))


def options(verdict: str | None) -> tuple[tuple[str, bool], ...]:
    """Флажки «☑ Годно ☐ Не годно» (владелец 01.12.2026): pass — первый, fail — второй, иначе ни один (на границе,
    норма не определена)."""
    return ((VERDICT_OPTIONS[0], verdict == "pass"), (VERDICT_OPTIONS[1], verdict == "fail"))


def created_of(passport: Mapping[str, Any]) -> datetime | None:
    """Дата создания PDF — дата решения ОТК (тот же паспорт — те же байты), иначе дата выдачи из `certificate`."""
    stamp = passport.get("inspected_at") or (passport.get("certificate") or {}).get("issued_on")
    if not stamp:
        return None
    try:
        created = datetime.fromisoformat(str(stamp)) if "T" in str(stamp) else datetime.combine(
            date.fromisoformat(str(stamp)[:10]), time())
    except ValueError:
        return None
    return created.replace(tzinfo=SHOP_TZ) if created.tzinfo is None else created


# --- блоки листа ---------------------------------------------------------------------------------------------------


def section_1(pdf: FraxisPdf, passport: Mapping[str, Any], factory: str, kit: str) -> None:
    """Раздел 1; `kit` — что поставляется («кабельная сборка», «изделие») в строке «Комплект поставки»."""
    product, etk = passport.get("product") or {}, passport.get("etk") or {}
    certificate = passport.get("certificate") or {}
    revision = etk.get("revision") if etk.get("revision") is not None else DASH
    pdf.section("1 Основные сведения об изделии")
    rows = [
        [("Наименование", product.get("name") or etk.get("product_name") or DASH)],
        [("Обозначение", product_designation(factory) or DASH), ("Заводской номер", factory or "не выдан")],
        [("Изготовитель", COMPANY), ("Дата изготовления", day(certificate.get("made_on")))],
        [("Заказ", certificate.get("order_number") or product.get("project") or ""),
         ("Получатель", certificate.get("customer") or "")],
    ]
    if etk.get("techcard_id"):
        rows.append([("Изготовлено по", f"ЭТК {etk.get('item_index')}, ред. {revision} (технологическая документация изготовителя)")])
    # Комплектность (ГОСТ Р 2.610-2019, 7.10) — строкой: изделие поставляется одно, с паспортом (как «Комплект поставки»
    # в паспортах Планара).
    rows.append([("Комплект поставки", f"{kit} — 1 шт.; паспорт {document_designation(factory)} — 1 экз.")])
    pdf.fields(rows)


def texts_height(pdf: FraxisPdf, texts: Sequence[str], size: float = 9.0) -> float:
    """Высота абзацев `paragraph` на листе, мм (строки считает сам fpdf, с жирным началом подпунктов)."""
    pdf.set_font(FONT, size=size)
    lines = sum(len(pdf.multi_cell(0, size * 0.44, text, dry_run=True, output="LINES", markdown=True)) for text in texts)
    return lines * size * 0.44 + 0.4 * len(texts)


def legal_blocks(pdf: FraxisPdf, designation: str = "", resources: Sequence[tuple[str, str]] = RESOURCES,
                 ) -> list[tuple[str, tuple[str, ...], float]]:
    """Разделы 4 (подпункты 4.1–4.6, редакция владельца 02.12.2026) и 5 (ГОСТ Р 2.610-2019, 7.23) с их высотой;
    упаковывание и «Особые отметки» владелец 01.12.2026 убрал («5 и 7 пункт убрать»)."""
    blocks = ((RESOURCES_TITLE, resources_texts(designation, resources)), (DISPOSAL_TITLE, (DISPOSAL,)))
    return [(title, texts, SECTION_HEAD + texts_height(pdf, texts)) for title, texts in blocks]


def legal(pdf: FraxisPdf, title: str, texts: Sequence[str], height: float) -> None:
    pdf.section(title, keep=height - SECTION_HEAD)
    for text in texts:
        pdf.paragraph(text, markdown=True)


def stamp(pdf: FraxisPdf, x: float, y: float, width: float, height: float, date_text: str) -> None:
    """Штамп ОТК «Принято» на месте «М.П.» (владелец 01.12.2026: «печать просто по ГОСТу, электронную»): прямоугольник
    одним цветом, «ОТК» / «ПРИНЯТО» / организация / дата; без фамилий и украшений."""
    pdf.set_draw_color(*STAMP_COLOR)
    pdf.set_text_color(*STAMP_COLOR)
    pdf.set_line_width(0.5)
    pdf.rect(x, y, width, height, round_corners=True, corner_radius=1.6)
    lines = (("B", 9.5, "ОТК"), ("B", 9.5, "ПРИНЯТО"), ("", 6.4, COMPANY), ("B", 7.6, date_text))
    baseline = y + 5.0
    for style, size, text in lines:
        pdf.set_font(FONT, style, size)
        pdf.text(x + (width - pdf.get_string_width(text)) / 2, baseline, text)
        baseline += size * 0.43 + 0.6
    pdf.set_text_color(*INK)


def signs(pdf: FraxisPdf, passport: Mapping[str, Any], accepted: bool, accepted_on: str) -> None:
    """Подписи приёмки по форме ГОСТ Р 2.610-2019 (7.14, рис. 4): контролёр ОТК и начальник ОТК — одинаково
    «ФИО / Подпись / Дата» (владелец 01.12.2026); подпись живая — линия пустая. Слева — место печати: штамп ОТК
    «Принято», когда изделие принято и известен начальник ОТК, иначе пустое «М.П.»."""
    if pdf.get_y() + SIGNS_HEIGHT > pdf.h - pdf.b_margin:
        pdf.add_page()
    pdf.ln(2)
    top = pdf.get_y()
    stamp_width = 32.0
    head, approved = approval_of(passport)
    if head and accepted:
        stamp(pdf, pdf.l_margin, top + 0.5, stamp_width, 19.0, approved or accepted_on)
    else:
        pdf.set_draw_color(*RULE)
        pdf.set_line_width(0.21)
        pdf.set_dash_pattern(dash=1, gap=1)
        pdf.rect(pdf.l_margin, top, stamp_width, 20)
        pdf.set_dash_pattern()
        pdf.set_font(FONT, size=8)
        pdf.set_text_color(*MUTED)
        pdf.text(pdf.l_margin + 2, top + 4, "М.П. (штамп ОТК)")
    inspector = short_name((passport.get("inspector") or {}).get("name") or "")
    head = short_name(head)
    pdf.set_y(top)
    pdf.signs([
        ("Контролёр ОТК", (("ФИО", inspector), ("Подпись", ""), ("Дата", accepted_on))),
        ("Начальник ОТК", (("ФИО", head), ("Подпись", ""), ("Дата", (approved or accepted_on) if head else ""))),
    ], first=stamp_width + 6, step=6.2)
    pdf.set_y(max(pdf.get_y(), top + 21))


def qr(pdf: FraxisPdf, url: str, top: float, size: float) -> None:
    x = pdf.w - pdf.r_margin - size
    pdf.image(BytesIO(png_qr(url)), x=x, y=top, w=size, h=size)
    pdf.set_font(FONT, size=5.6)
    pdf.set_text_color(*SOFT)
    caption = "Электронный паспорт"
    pdf.text(x + (size - pdf.get_string_width(caption)) / 2, top + size + 2.2, caption)
    pdf.set_text_color(*INK)


# --- чек-лист ОТК в разделе 3 --------------------------------------------------------------------------------------


CHECKLIST_HEADINGS = ("Проверка", "Норма / критерий", "Результат", "Средство контроля")
CHECKLIST_WIDTHS = (0.19, 0.36, 0.22, 0.23)   # доли ширины листа
CHECKLIST_SIZE = 8.4
CHECKLIST_LINE = 3.6


def checklist_height(pdf: FraxisPdf, rows: Sequence[Mapping[str, Any]]) -> float:
    """Высота таблицы чек-листа на листе, мм (для решения «поместится ли»)."""
    if not rows:
        return 0.0
    return sum(_row_height(pdf, _cells(row)) for row in rows) + _row_height(pdf, CHECKLIST_HEADINGS, bold=True)


_NORM = re.compile(
    r"ГОСТ(?:\s+Р)?(?:\s+МЭК)?\s+\d[\d.\-]*\d(?:\s*,?\s*(?:п|пп)\.\s*\d[\d.]*\d)?"
    r"|IPC(?:/WHMA)?[-\s]+[A-Z]?[-\s]?\d+[A-Z]?(?:-\d+)?"
    r"|СТО\s+ФРАК[-\s]?[\w.\-]*\w"
    r"|по\s+КД\b|по\s+документации\s+изготовителя(?:\s+разъ[её]ма)?|по\s+чертежу\b",
    re.IGNORECASE)
NORM_LIMIT = 120
TOOL_LIMIT = 90


def short_norm(text: Any) -> str:
    """Критерий для паспорта: ссылки на нормативные документы из текста ЭТК по порядку, без повторов, через «; ».
    Нет ни одной ссылки — первое предложение, обрезанное до ~120 знаков с «…». В базе текст остаётся полным."""
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    if not text:
        return DASH
    found: list[str] = []
    for match in _NORM.finditer(text):
        ref = match.group(0).strip()
        if ref.casefold() not in {item.casefold() for item in found}:
            found.append(ref)
    if found:
        return "; ".join(found)
    first = re.split(r"(?<=[.!?;])\s", text, maxsplit=1)[0]
    return first if len(first) <= NORM_LIMIT else first[:NORM_LIMIT - 1].rstrip(" ,;:") + "…"


def short_tools(text: Any) -> str:
    """Средства контроля для паспорта: уникальные, через «; », не длиннее ~90 знаков."""
    parts: list[str] = []
    for part in re.split(r"[;\n]+", str(text or "")):
        part = re.sub(r"\s+", " ", part).strip(" ,")
        if part and part.casefold() not in {item.casefold() for item in parts}:
            parts.append(part)
    joined = "; ".join(parts)
    if not joined:
        return DASH
    return joined if len(joined) <= TOOL_LIMIT else joined[:TOOL_LIMIT - 1].rstrip(" ,;:") + "…"


def _cells(row: Mapping[str, Any]) -> tuple[str, str, str, str]:
    # `full` — текст строки целиком (строка допуска: кто, когда, отклонение, № решения), без сокращения до ссылок на НД.
    criterion = " ".join(str(row.get("criterion") or "").split()) or DASH if row.get("full") else short_norm(row.get("criterion"))
    return (str(row.get("title") or DASH), criterion, RESULT_WORDS.get(str(row.get("result")), ""),
            short_tools(row.get("tool")))


def _capped(pdf: FraxisPdf, cells: tuple[str, str, str, str], limit: float) -> tuple[str, str, str, str]:
    """Строка выше свободной высоты листа: режем самый длинный текст с «…», пока строка не влезет."""
    cells = tuple(cells)  # type: ignore[assignment]
    while _row_height(pdf, cells) > limit:
        index = max(range(len(cells)), key=lambda i: len(cells[i]))
        if len(cells[index]) <= 12:
            break
        cells = cells[:index] + (cells[index][:int(len(cells[index]) * 0.8)].rstrip(" ,;:") + "…",) + cells[index + 1:]
    return cells  # type: ignore[return-value]


def _widths(pdf: FraxisPdf) -> list[float]:
    return [pdf.content_width * part for part in CHECKLIST_WIDTHS]


def _row_height(pdf: FraxisPdf, cells: Sequence[str], *, bold: bool = False) -> float:
    pdf.set_font(FONT, "B" if bold else "", CHECKLIST_SIZE)
    lines = 1
    for text, width in zip(cells, _widths(pdf)):
        if text:
            lines = max(lines, len(pdf.multi_cell(width - 2 * pdf.c_margin, CHECKLIST_LINE, text, dry_run=True,
                                                  output="LINES")))
    return lines * CHECKLIST_LINE + 1.2


def checklist_table(pdf: FraxisPdf, rows: Sequence[Mapping[str, Any]],
                    headings: Sequence[str] = CHECKLIST_HEADINGS) -> None:
    """Таблица результатов чек-листа ОТК: «Проверка — Норма / критерий — Результат — Средство контроля»; результат —
    флажками «☑ Годно ☐ Не годно», как строки КСВН (флажки рисуются линиями: в шрифте их может не быть). Шапка
    повторяется на новом листе. `headings` — свои подписи столбцов (паспорт на партию: «Заводской №» первым)."""
    if not rows:
        return
    widths = _widths(pdf)

    def heading() -> None:
        _row(pdf, tuple(headings), widths, None, bold=True)

    page = pdf.h - pdf.b_margin - pdf.t_margin
    head = _row_height(pdf, tuple(headings), bold=True)
    first = True
    for row in rows:
        cells = _capped(pdf, _cells(row), page - head - 1.0)
        need = _row_height(pdf, cells) + (head if first else 0.0)
        if pdf.get_y() + need > pdf.h - pdf.b_margin:
            pdf.add_page()
            if not first:
                heading()
        if first:
            heading()
            first = False
        _row(pdf, cells, widths, row.get("result"))
    pdf.set_x(pdf.l_margin)


def _row(pdf: FraxisPdf, cells: Sequence[str], widths: Sequence[float], result: str | None, *, bold: bool = False) -> None:
    height = _row_height(pdf, cells, bold=bold)
    x, y = pdf.l_margin, pdf.get_y()
    pdf.set_draw_color(*RULE)
    pdf.set_line_width(0.21)
    for index, (text, width) in enumerate(zip(cells, widths)):
        if bold:
            pdf.set_fill_color(*HEAD_FILL)
            pdf.rect(x, y, width, height, style="DF")
        elif index == 0:
            pdf.set_fill_color(*LABEL_FILL)
            pdf.rect(x, y, width, height, style="DF")
        else:
            pdf.rect(x, y, width, height)
        if index == 2 and not bold and result in RESULT_WORDS:
            # «не оценивается» (норма не определена), «допущено с отклонением» — словом, не пустыми флажками.
            pdf.set_font(FONT, "B", CHECKLIST_SIZE)
            pdf.set_text_color(*INK)
            pdf.set_xy(x, y + 0.6)
            pdf.multi_cell(width, CHECKLIST_LINE, RESULT_WORDS[result], align="L", new_x="RIGHT", new_y="TOP")
        elif index == 2 and not bold:
            _boxes(pdf, x + pdf.c_margin, y + height / 2, result)
        elif text:
            pdf.set_font(FONT, "B" if bold else "", CHECKLIST_SIZE)
            pdf.set_text_color(*(MUTED if index == 0 and not bold else INK))
            pdf.set_xy(x, y + 0.6)
            pdf.multi_cell(width, CHECKLIST_LINE, text, align="L", new_x="RIGHT", new_y="TOP")
        x += width
    pdf.set_fill_color(255, 255, 255)
    pdf.set_text_color(*INK)
    pdf.set_xy(pdf.l_margin, y + height)


def _boxes(pdf: FraxisPdf, left: float, middle: float, result: str | None) -> None:
    box, cursor = 2.8, left + 0.4
    for caption, checked in options(result):
        pdf.set_draw_color(*INK)
        pdf.set_line_width(0.25)
        pdf.rect(cursor, middle - box / 2, box, box)
        if checked:
            pdf.set_line_width(0.45)
            pdf.polyline([(cursor + 0.5, middle + 0.05), (cursor + 1.15, middle + 0.8), (cursor + 2.35, middle - 0.95)])
        pdf.set_font(FONT, "B" if checked else "", CHECKLIST_SIZE)
        pdf.set_text_color(*(INK if checked else MUTED))
        pdf.text(cursor + box + 1.0, middle + 1.0, caption)
        cursor += box + 1.0 + pdf.get_string_width(caption) + 3.0
    pdf.set_draw_color(*RULE)
    pdf.set_line_width(0.21)
    pdf.set_text_color(*INK)


def acceptance_fields(passport: Mapping[str, Any]) -> list[list[tuple[str, str]]]:
    """Строки обычным шрифтом под чек-листом: приёмка партией — коробка ОТК и дата (решения по изделию нет)."""
    acceptance = passport.get("acceptance") if isinstance(passport.get("acceptance"), Mapping) else {}
    if acceptance.get("mode") != "batch":
        return []
    box = acceptance.get("box") if isinstance(acceptance.get("box"), Mapping) else {}
    label = " ".join(part for part in ("коробка ОТК", str(box.get("number") or box.get("code") or "").strip()) if part)
    when = day(acceptance.get("decided_at"))
    return [[("Приёмка партией", ", ".join(part for part in (label, when) if part))]]


# --- паспорт любого изделия ----------------------------------------------------------------------------------------


def item_grid(passport: Mapping[str, Any], fits=None) -> list[list[tuple[str, str, bool]] | str]:
    """Раздел 2 изделия сеткой: группа (`technical` [{title, rows: [{label, value}]}]) — серый заголовок на всю
    ширину, под ним клетки по две пары в строке; длинное значение (не влезает в клетку) — строкой на всю ширину."""
    rows: list[list[tuple[str, str, bool]] | str] = []
    for group in passport.get("technical") or ():
        cells = [(str(row.get("label") or ""), " ".join(str(row.get("value") or "").split()), False)
                 for row in group.get("rows") or () if str(row.get("value") or "").strip()]
        if not cells:
            continue
        rows.append(str(group.get("title") or ""))
        pending: list[tuple[str, str, bool]] = []
        for cell in cells:
            if fits is not None and not fits(cell[1]):
                rows.append([cell])
                continue
            pending.append(cell)
            if len(pending) == 2:
                rows.append(pending)
                pending = []
        if pending:
            rows.append(pending)
    return rows


def sample_units(passport: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """Измеренные образцы выборки, по которым судят ЭТО изделие: образец его группы — свидетель изделия
    (`vswr_witness.position`, `qc_items.witness_of`); чужой негодный образец изделию не свидетель. Свидетеля в паспорте
    нет (построен без `item_passport.serial_passport`) — вся выборка."""
    units = [unit for unit in (passport.get("vswr_sample") or {}).get("units") or () if unit.get("verdict")]
    witness = passport.get("vswr_witness")
    if not isinstance(witness, Mapping) or witness.get("position") is None:
        return units
    if witness.get("own"):   # изделие мерили само: выборка о нём не говорит, пока его собственный замер не годен
        return units if witness.get("passes") else []
    return [unit for unit in units if unit.get("position") == witness["position"]]


def concession_of(passport: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """Решение о несоответствии «использовать как есть» из приёмки изделия (`acceptance.concession`) — иначе None."""
    acceptance = passport.get("acceptance") if isinstance(passport.get("acceptance"), Mapping) else {}
    concession = acceptance.get("concession")
    return concession if isinstance(concession, Mapping) and concession else None


def concession_text(concession: Mapping[str, Any]) -> str:
    """Строка допуска: кто и когда решил «использовать как есть», какое отклонение, № решения и основание."""
    return CONCESSION_RESULT.format(who=concession.get("disposed_by") or DASH, when=day(concession.get("disposed_at")) or DASH,
                                    defect=concession.get("defect") or DASH, number=concession.get("defect_number") or DASH,
                                    act=concession.get("act_reference") or DASH)


def otk_decided(passport: Mapping[str, Any]) -> bool:
    """ОТК приняло изделие: есть его приёмка (попытка ОТК, «использовать как есть», коробка ОТК) или статус «Принято
    ОТК» / «Сдано на ГП». До этого ни один лист не пишет «ОТК подтверждает соответствие» и фамилию контролёра (QUALITY-22)."""
    acceptance = passport.get("acceptance")
    status = str((passport.get("product") or {}).get("status") or "")
    return bool(acceptance) or otk_accepted_status(status, bool((passport.get("product") or {}).get("in_box")))


def item_accepted(passport: Mapping[str, Any]) -> bool:
    return bool(passport.get("acceptance"))


def item_result_text(passport: Mapping[str, Any]) -> str:
    concession = concession_of(passport)
    if concession is not None:
        return concession_text(concession)
    return ITEM_ACCEPTED_RESULT if item_accepted(passport) else ITEM_PENDING_RESULT


def item_acceptance_text(passport: Mapping[str, Any], factory: str) -> str:
    product, etk = passport.get("product") or {}, passport.get("etk") or {}
    name = " ".join(str(product.get("name") or etk.get("product_name") or "").split()) or DASH
    return ITEM_ACCEPTANCE_TEXT.format(
        company=COMPANY, name=f"«{name}»" if name != DASH else name, designation=product_designation(factory) or DASH,
        factory=factory or "не выдан", result=item_result_text(passport))


def item_decision_date(passport: Mapping[str, Any]) -> str:
    return day(passport.get("inspected_at")) or day((passport.get("certificate") or {}).get("issued_on"))


def item_passport_pdf(passport: Mapping[str, Any], *, public_url: str = "") -> bytes:
    """PDF паспорта любого изделия, принятого ОТК (JSON `item_passport.item_passport_data`): разделы 1–5 без КСВН и
    графиков; раздел 3 — свидетельство и таблица чек-листа ОТК."""
    product = passport.get("product") or {}
    factory = str(product.get("factory_number") or "").strip()
    designation = document_designation(factory)
    pdf = FraxisPdf(form="", created=created_of(passport))
    pdf.set_title(f"Паспорт {designation}")
    pdf.set_subject("Паспорт изделия, принятого ОТК")
    qr_size = 22.0 if public_url else 0.0
    meta = () if item_accepted(passport) else ("ЧЕРНОВИК: приёмка ОТК не завершена",)
    top = pdf.top("Паспорт", "Passport", designation, meta, aside_width=qr_size)
    if public_url:
        qr(pdf, public_url, top, qr_size)
    section_1(pdf, passport, factory, "изделие")
    grid = item_grid(passport, fits=pdf.grid_fits)
    if grid:
        pdf.section("2 Основные технические данные", keep=min(10 + 5.1 * len(grid), 40))
        pdf.grid(grid)
    else:
        pdf.section("2 Основные технические данные", keep=10)
        pdf.paragraph("Технические данные — по чертежу и техническим характеристикам заказчика.")
    rows = list(passport.get("checklist") or ())
    pdf.section("3 Свидетельство о приёмке", keep=min(40.0, 20 + checklist_height(pdf, rows[:2])))
    pdf.paragraph(item_acceptance_text(passport, factory))
    checklist_table(pdf, rows)
    plain = acceptance_fields(passport)
    if plain:
        pdf.fields(plain, bold=False)
    for title, texts, height in legal_blocks(pdf, product_designation(factory), ITEM_RESOURCES):
        legal(pdf, title, texts, height)
    pdf.ln(3)
    signs(pdf, passport, item_accepted(passport), item_decision_date(passport))
    return bytes(pdf.output())
