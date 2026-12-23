"""«Отсканировать УПД»: what a delivery's УПД says, read from the PDF text layer or, without one, by OCR.

A PDF's text layer is read first (`app.shared.pdf_text`); when nothing is recognised in it — a scan from the shop's
Pantum BM2300W, a photo, a PDF without text — the file goes through OCR (`receipt_ocr`: tesseract, rus+eng). Read here:
№ and date of the УПД (счёт-фактура, else «Документ об отгрузке»), the seller and its ИНН, and the invoice named in
«Основание». The patterns take OCR noise: № read as «N°» / «No» / «Ne», long dashes, Latin look-alikes in «Счет» and
«от», spaces and commas inside a date, a marker «(2)» read as «(2]», table rules «|» around the seller."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from app.shared.pdf_layout import known_text
from app.shared.pdf_text import PdfLimitExceeded, pdf_text

from . import receipt_ocr

NO_TEXT = "Текст не распознан — заполните вручную"
TOO_HEAVY = "Файл слишком тяжёлый для распознавания — заполните вручную"
PARTLY = "Распознано не всё — проверьте и дополните"
OCR_MISSING = "Распознавание недоступно на сервере — заполните вручную"
RECOGNISED_KINDS = ("application/pdf", "image/jpeg", "image/png")

_SPACES = re.compile("[\xa0   ]")
_DASHES = re.compile("[‐-―−]")
_NO = r"(?:№|N[°ºoOеe9]?\.?)"  # OCR reads «№» as N°, No, Ne, N9
_OT = r"\s*[оo]т\.?\s*"
_DATE = r"(\d{1,2}\s?[./,]\s?\d{1,2}\s?[./,]\s?\d{2,4}|\d{1,2}\s+[А-Яа-яЁё]+\s+\d{4})"
_NUMBER = r"([0-9A-Za-zА-Яа-яЁё/_\-]+)"
_SCHET = r"[СC]ч[еeё]т"
_UPD = (
    re.compile(_SCHET + r"\s*-\s*фактура\s*" + _NO + r"\s*" + _NUMBER + _OT + _DATE, re.I),
    re.compile(r"(?:УПД|передаточный\s+документ)[^\n№]{0,40}" + _NO + r"\s*" + _NUMBER + _OT + _DATE, re.I),
    # (5а) «Документ об отгрузке № п/п 1-3, № 992177 от 25.09.2026» — when the first line is not read.
    re.compile(r"Документ\s+об\s+отгрузке[^\n]{0,40}?" + _NO + r"\s*" + _NUMBER + _OT + _DATE, re.I),
)
# «Основание …: Счёт № 45 от 01.10.2026» — a «Счёт №» that is not «Счёт-фактура»; the one in «Основание» first.
_INVOICE_TAIL = (
    _SCHET + r"(?!\s*-\s*фактур)(?:\s+на\s+оплату)?\s*" + _NO + r"\s*" + _NUMBER + r"(?:" + _OT + _DATE + ")?"
)
_INVOICE = (
    re.compile(r"Основани[ея][^\n]{0,80}?" + _INVOICE_TAIL, re.I),
    re.compile(_INVOICE_TAIL, re.I),
)
# «К платёжно-расчётному документу № 916 от 19.10.2026, № 917 от 20.10.2026» (строка 5 of the УПД).
_PRD_LINE = re.compile(r"плат[её]жно\s*-?\s*расч[её]тному\s+документу([^\n]*)", re.I)
_PRD_REF = re.compile(_NO + r"\s*" + _NUMBER + r"(?:" + _OT + _DATE + ")?", re.I)
PRD_NUMBER_LIMIT = 255
_SELLER = re.compile(r"Продавец\s*:?\s*([^\n]+)", re.I)
_SELLER_INN = re.compile(r"ИН[НH]\s*/\s*КПП\s+продавца\s*:?\s*(\d{12}|\d{10})(?!\d)", re.I)
_ANY_INN = re.compile(r"ИН[НH]\s*:?\s*(\d{12}|\d{10})(?!\d)", re.I)
_MARK = re.compile(r"\s*[(\[{]\s*\d+\s*[а-яa-z]?\s*[)\]}]\s*$", re.I)
_EDGE_NOISE = re.compile(r"^[\s|_.,;:-]+|[\s|_,;:-]+$")  # a trailing dot stays: «ИП Иванов И.И.»
_MONTHS = (
    ("январ", 1), ("феврал", 2), ("март", 3), ("апрел", 4), ("ма[йя]", 5), ("июн", 6), ("июл", 7), ("август", 8),
    ("сентябр", 9), ("октябр", 10), ("ноябр", 11), ("декабр", 12),
)


@dataclass(frozen=True)
class RecognisedUpd:
    supplier: str = ""
    inn: str = ""
    upd_number: str = ""
    upd_date: date | None = None
    invoice_number: str = ""
    invoice_date: date | None = None
    # «К платёжно-расчётному документу № 916 от 19.10.2026» (owner 26.10.2026) — not the invoice; several ПРД — their
    # numbers joined by «, », the first one's date.
    prd_number: str = ""
    prd_date: date | None = None

    @property
    def empty(self) -> bool:
        return not (self.supplier or self.inn or self.upd_number or self.upd_date or self.invoice_number)


def scan_day(text: str | None) -> date | None:
    """«12.10.2026», «12/10/26», «12 октября 2026», OCR's «25 .09,2026» → the date; anything else None."""
    raw = re.sub(r"\s*([./,])\s*", r"\1", str(text or "").strip())
    numeric = re.fullmatch(r"(\d{1,2})[./,](\d{1,2})[./,](\d{2,4})", raw)
    try:
        if numeric:
            year = int(numeric[3]) + (2000 if len(numeric[3]) == 2 else 0)
            return date(year, int(numeric[2]), int(numeric[1]))
        worded = re.fullmatch(r"(\d{1,2})\s+([А-Яа-яЁё]+)\s+(\d{4})", raw)
        if worded:
            month = next((number for stem, number in _MONTHS if re.match(stem, worded[2], re.I)), 0)
            return date(int(worded[3]), month, int(worded[1])) if month else None
    except ValueError:
        return None
    return None


# A scanned УПД reads the seller and buyer columns as one line: «ООО "Сафетин" (2) Покупатель: ООО …» (23.10).
_NEXT_FIELD = re.compile(r"\s*(?:\(\s*\d+\s*[а-яa-z]?\s*\)|Покупатель|Адрес\b|ИН[НH]\s*/)", re.I)


def _supplier(raw: str) -> str:
    raw = _NEXT_FIELD.split(raw, maxsplit=1)[0]
    name = _EDGE_NOISE.sub("", _MARK.sub("", _EDGE_NOISE.sub("", raw)))
    return "" if not name or name.upper().startswith(("ИНН", "ИНH")) else name[:255]


def prd_refs(text: str | None) -> tuple[str, date | None]:
    """«№ 916 от 19.10.2026, № 917 от 20.10.2026» → («916, 917», 19.10.2026): the numbers that have a digit (a blank
    form's «№ ____» is none), the first date."""
    numbers: list[str] = []
    first: date | None = None
    for found in _PRD_REF.finditer(_DASHES.sub("-", _SPACES.sub(" ", str(text or "")))):
        number = found[1].strip("_-/")
        if not re.search(r"\d", number):
            continue
        if number not in numbers:
            numbers.append(number)
        if first is None and found[2]:
            first = scan_day(found[2])
    return ", ".join(numbers)[:PRD_NUMBER_LIMIT], first


def parse_upd_text(text: str) -> RecognisedUpd:
    text = _DASHES.sub("-", _SPACES.sub(" ", str(text or "")))
    prd_line = _PRD_LINE.search(text)
    prd_number, prd_date = prd_refs(prd_line[1]) if prd_line else ("", None)
    upd = next((match for pattern in _UPD if (match := pattern.search(text))), None)
    # A number of an invoice has a digit: «Счёт № б/н» and a stray letter after «Счёт №» are none.
    invoice = next((match for pattern in _INVOICE for match in pattern.finditer(text) if re.search(r"\d", match[1])), None)
    seller = _SELLER.search(text)
    inn = _SELLER_INN.search(text)
    if inn is None and seller is not None:
        inn = _ANY_INN.search(text, seller.end())
    return RecognisedUpd(
        supplier=_supplier(seller[1]) if seller else "",
        inn=inn[1] if inn else "",
        upd_number=upd[1][:64] if upd else "",
        upd_date=scan_day(upd[2]) if upd else None,
        invoice_number=invoice[1][:64] if invoice else "",
        invoice_date=scan_day(invoice[2]) if invoice and invoice[2] else None,
        prd_number=prd_number, prd_date=prd_date,
    )


def recognise_upd_text(content: bytes, kind: str | None) -> tuple[RecognisedUpd, str, str]:
    """What the file says, a note for the screen («» — everything that is looked for was found) and the text it was
    read from (its item rows are read by `upd_lines`). The text layer of a PDF first; nothing recognised in it, codes in
    it without a known character (its numbers may miss digits) or a picture — OCR; no OCR on this server — `OCR_MISSING`."""
    if kind not in RECOGNISED_KINDS:
        return RecognisedUpd(), NO_TEXT, ""
    text, heavy = "", False
    if kind == "application/pdf":
        try:
            text = known_text(content, pdf_text(content))
        except PdfLimitExceeded:
            heavy = True
    found = parse_upd_text(text)
    if found.empty:
        try:
            text = receipt_ocr.ocr_text(content, kind)
        except receipt_ocr.OcrUnavailable:
            return found, TOO_HEAVY if heavy else OCR_MISSING, text
        found = parse_upd_text(text)
    if found.empty:
        return found, NO_TEXT, text
    if not (found.supplier and found.upd_number and found.upd_date):
        return found, PARTLY, text
    return found, "", text


def recognise_upd(content: bytes, kind: str | None) -> tuple[RecognisedUpd, str]:
    """`recognise_upd_text` without the text."""
    found, note, _text = recognise_upd_text(content, kind)
    return found, note
